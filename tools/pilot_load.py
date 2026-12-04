"""Exercise the API, private files and grading with isolated synthetic users."""

import argparse
import asyncio
import json
import os
from io import BytesIO
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch
from uuid import UUID, uuid4

from alembic import command
from alembic.config import Config
from fastapi import Depends
from httpx import ASGITransport, AsyncClient
from PIL import Image, ImageDraw

from apps.api.auth import User, bearer, current_user
from apps.api.database import database_engine
from apps.api.main import app
from workers.grading.providers import Extraction, ProviderOutput
from workers.grading.worker import process


class FixtureOCR:
    name = "fixture"
    model = "load"

    def extract(self, pages, criteria):
        return ProviderOutput(Extraction.model_validate({
            "questions": [{"question": 1, "recognition": .99, "items": [{
                "item": 1, "status": "met", "confidence": .99, "page": 1, "bbox": None, "excerpt": "x=2",
            }]}], "warnings": [],
        }), {}, self.model)


def fixture_image() -> bytes:
    data = BytesIO()
    with Image.new("RGB", (600, 800), "white") as image:
        ImageDraw.Draw(image).text((40, 60), "2x = 4\nx = 2", fill="black")
        image.save(data, "JPEG")
    return data.getvalue()


async def request(client, role, method, path, body=None):
    response = await client.request(method, path, json=body, headers={"Authorization": f"Bearer {role}"})
    response.raise_for_status()
    return response.json()


async def measure(engine, students: int, concurrency: int) -> dict:
    image = fixture_image()
    slots = asyncio.Semaphore(concurrency)
    async with AsyncClient(transport=ASGITransport(app), base_url="http://pilot.test") as client:
        room = await request(client, "teacher", "POST", "/classes", {"name": "Synthetic pilot", "school_year": "2026-2027"})
        bank = await request(client, "teacher", "POST", "/question-sets", {
            "title": "Synthetic bank", "questions": [{"prompt_md": "2x=4", "answer_key": "x=2", "max_score": "2"}],
        })
        assignment = await request(client, "teacher", "POST", "/assignments", {
            "class_id": room["id"], "title": "Synthetic test", "pass_score": "1",
            "open_at": "2020-01-01T00:00:00Z", "due_at": "2099-01-01T00:00:00Z",
            "questions": [{"question_id": bank["questions"][0]["id"],
                           "items": [{"code": "A", "description": "Find x", "points": "2"}]}],
        })
        version = await request(client, "teacher", "POST", f"/assignments/{assignment['id']}/publish", {"expected_revision": 1})

        async def attempt(index):
            role = f"student-{index}"
            async with slots:
                started = perf_counter()
                await request(client, role, "POST", "/classes/join", {"code": room["join_code"]})
                submission = await request(client, role, "POST", "/submissions", {
                    "assignment_id": assignment["id"], "request_id": str(uuid4()),
                })
                path = f"/submissions/{submission['id']}"
                file = await request(client, role, "POST", f"{path}/files/presign", {
                    "client_id": str(uuid4()), "mime": "image/jpeg", "size_bytes": len(image),
                })
                uploaded = await client.put(file["upload_url"], content=image, headers={"Content-Type": "image/jpeg"})
                uploaded.raise_for_status()
                await request(client, role, "POST", f"{path}/submit", {"file_ids": [file["id"]]})
                await asyncio.to_thread(process, engine, UUID(submission["id"]))
                result = await request(client, role, "GET", f"{path}/result")
                if (result["total"], result["rubric_version_id"]) != ("2.00", version["id"]):
                    raise ValueError("unexpected scoring result")
                return (perf_counter() - started) * 1000

        started = perf_counter()
        outcomes = await asyncio.gather(*(attempt(index) for index in range(students)), return_exceptions=True)
    elapsed = perf_counter() - started
    times = sorted(value for value in outcomes if isinstance(value, float))
    return {
        "students": students, "concurrency": concurrency, "completed": len(times),
        "failures": [type(value).__name__ for value in outcomes if isinstance(value, Exception)],
        "elapsed_seconds": round(elapsed, 2),
        "p50_ms": round(times[ceil(len(times) * .50) - 1]) if times else None,
        "p95_ms": round(times[ceil(len(times) * .95) - 1]) if times else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--students", type=int, default=50)
    parser.add_argument("--concurrency", type=int, default=8)
    options = parser.parse_args()
    if not 1 <= options.concurrency <= min(options.students, 32) or options.students > 500:
        parser.error("Use 1–500 students and no more than 32 concurrent attempts")
    users = {"teacher": User(uuid4(), "teacher"), **{
        f"student-{index}": User(uuid4(), "student") for index in range(options.students)
    }}

    def fixture_user(credentials=Depends(bearer)):
        return users[credentials.credentials]

    with TemporaryDirectory() as directory:
        url = f"sqlite:///{Path(directory) / 'pilot.sqlite3'}"
        engine = database_engine(url)
        app.dependency_overrides[current_user] = fixture_user
        try:
            with patch.dict(os.environ, {
                "DATABASE_URL": url, "SUBMISSION_STORAGE": "local",
                "SUBMISSION_LOCAL_DIRECTORY": str(Path(directory) / "files"),
                "SUBMISSION_SIGNING_SECRET": "isolated-synthetic-pilot-storage-secret",
                "CLAMAV_HOST": "", "GRADING_REDACT_TOP_FRACTION": "0",
            }), patch("workers.grading.pipeline.configured_providers", return_value=[FixtureOCR()]):
                command.upgrade(Config("apps/api/alembic.ini"), "head")
                report = asyncio.run(asyncio.wait_for(measure(engine, options.students, options.concurrency), timeout=180))
        finally:
            app.dependency_overrides.pop(current_user, None)
            engine.dispose()
    print(json.dumps(report, indent=2))
    if report["failures"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
