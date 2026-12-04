import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from alembic import command
from alembic.config import Config
from celery import Celery
from fastapi import HTTPException
from fastapi.testclient import TestClient
from httpx import Response
from PIL import Image
from pypdf import PdfWriter
from sqlalchemy import select

from apps.api.database import database_engine
from apps.api.grading_schema import grading_runs
from apps.api.main import app
from apps.api.submission_schema import grading_jobs, submission_files, submissions
from apps.api.submission_scan import scan_upload
from apps.api.submission_storage import LocalStorage, R2Storage
from workers.grading.dispatch import QUEUE_NAME, TASK_NAME, dispatch_one, enqueue
from workers.grading.providers import Extraction, ProviderError, ProviderOutput
from workers.grading.worker import claim, process, process_submission
from tools.pilot_health import snapshot as pilot_snapshot
from tools.export_pilot_predictions import predictions as pilot_predictions
from tools.privacy import purge, schedule


def image():
    output = BytesIO()
    with Image.new("RGB", (14, 8), "white") as source:
        exif = source.getexif()
        exif[274] = 6
        exif[270] = "private metadata"
        source.save(output, "JPEG", exif=exif)
    return output.getvalue()


def pdf(pages=1):
    output = BytesIO()
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=100, height=100)
    writer.write(output)
    return output.getvalue()


class SubmissionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.url = os.getenv("CATALOG_TEST_DATABASE_URL") or f"sqlite:///{Path(directory.name) / 'submissions.sqlite3'}"
        cls.storage = Path(directory.name) / "files"
        cls.secret = "test-secret-kept-only-in-the-test-process"
        env = patch.dict(os.environ, {
            "DATABASE_URL": cls.url, "SUBMISSION_STORAGE": "local",
            "SUBMISSION_LOCAL_DIRECTORY": str(cls.storage), "SUBMISSION_SIGNING_SECRET": cls.secret,
        })
        env.start()
        cls.addClassCleanup(env.stop)
        cls.engine = database_engine(cls.url)
        cls.addClassCleanup(cls.engine.dispose)
        command.upgrade(Config("apps/api/alembic.ini"), "head")

    def setUp(self):
        self.client = TestClient(app)
        self.users = {name: {"id": str(uuid4()), "app_metadata": {"math_role": role}} for name, role in (
            ("teacher", "teacher"), ("other_teacher", "teacher"),
            ("student", "student"), ("outsider", "student"),
        )}
        auth = patch("apps.api.auth.fetch_auth_user", side_effect=self.users.__getitem__)
        auth.start()
        self.addCleanup(auth.stop)
        room = self.api("POST", "/classes", {"name": "Toán 9", "school_year": "2026-2027"},
                        actor="teacher", status=201)
        self.api("POST", "/classes/join", {"code": room["join_code"]})
        self.topic = self.api("POST", "/topics", {"name": "Phương trình", "grade_level": 9, "slug": str(uuid4())},
                              actor="teacher", status=201)
        bank = self.api("POST", "/question-sets", {
            "title": "Bộ đề",
            "questions": [{"prompt_md": "Giải x+2=3", "answer_key": "x=1", "max_score": "2", "topic_id": self.topic["id"]}],
        }, actor="teacher", status=201)
        self.rubric = [{"question_id": bank["questions"][0]["id"],
                        "items": [{"code": "A", "description": "Đúng", "points": "2"}]}]
        self.due = datetime(2099, 1, 2, tzinfo=timezone.utc)
        self.settings = {
            "class_id": room["id"], "title": "Bài tập", "open_at": "2020-01-01T00:00:00Z",
            "due_at": self.due.isoformat(), "pass_score": "1", "questions": self.rubric,
        }
        self.assignment_id, self.version = self.create_assignment()

    def api(self, method, path, body=None, *, actor="student", status=200):
        response = self.client.request(method, path, headers={"Authorization": f"Bearer {actor}"}, json=body)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def create_assignment(self, **settings):
        assignment = self.api("POST", "/assignments", {**self.settings, **settings}, actor="teacher", status=201)
        version = self.api("POST", f"/assignments/{assignment['id']}/publish",
                           {"expected_revision": 1}, actor="teacher")
        return assignment["id"], version

    def start(self, request_id=None, assignment_id=None, **kwargs):
        return self.api("POST", "/submissions", {
            "assignment_id": assignment_id or self.assignment_id, "request_id": request_id or str(uuid4()),
        }, **kwargs)

    def reserve(self, attempt, content, mime, client_id=None, **kwargs):
        return self.api("POST", f"/submissions/{attempt['id']}/files/presign", {
            "client_id": client_id or str(uuid4()), "mime": mime, "size_bytes": len(content),
        }, **kwargs)

    def upload(self, reservation, content, expected=204, **kwargs):
        response = self.client.put(reservation["upload_url"], content=content,
                                   headers={"Content-Type": reservation["mime"]}, **kwargs)
        self.assertEqual(response.status_code, expected, response.text)

    def submit(self, attempt, *files, **kwargs):
        return self.api("POST", f"/submissions/{attempt['id']}/submit",
                        {"file_ids": [file["id"] for file in files]}, **kwargs)

    def test_concurrent_retry_keeps_one_attempt_and_job_with_pinned_version(self):
        key = str(uuid4())
        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = list(pool.map(lambda _: self.start(key), range(2)))
        attempt = attempts[0]
        self.assertEqual(attempt, attempts[1])
        self.assertEqual(attempt["rubric_version_id"], self.version["id"])
        self.start(status=409)
        path = f"/assignments/{self.assignment_id}"
        self.api("POST", f"{path}/rubric/versions", {
            "expected_revision": 1, "pass_score": "1.1", "questions": self.rubric,
        }, actor="teacher")
        self.api("POST", f"{path}/publish", {"expected_revision": 2}, actor="teacher")
        content = image()
        first = self.reserve(attempt, content, "image/jpeg")
        document = pdf()
        second = self.reserve(attempt, document, "application/pdf")
        self.upload(first, content)
        self.upload(second, document)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.submit(attempt, second, first), range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0]["rubric_version_id"], self.version["id"])
        self.assertEqual(results[0]["files"][0]["mime"], "application/pdf")
        self.api("GET", f"/submissions/{attempt['id']}/status", actor="teacher")
        self.assertEqual(self.start(key)["status"], "queued")
        self.start(status=409)
        self.submit(attempt, first, second, status=409)
        with self.engine.connect() as db:
            self.assertEqual(db.scalar(select(grading_jobs.c.submission_id).where(
                grading_jobs.c.submission_id == UUID(attempt["id"]),
            )), UUID(attempt["id"]))
            stored = db.execute(select(submission_files).where(
                submission_files.c.id == UUID(first["id"]),
            )).mappings().one()
        self.assertEqual(stored["sha256"], sha256(content).hexdigest())
        with Image.open(self.storage / stored["storage_key"]) as sealed:
            self.assertEqual(sealed.size, (8, 14))
            self.assertEqual(len(sealed.getexif()), 0)

    def test_rejects_unowned_files_forged_or_expired_urls_and_wrong_bytes(self):
        self.start(actor="outsider", status=404)
        attempt = self.start()
        path = f"/submissions/{attempt['id']}/status"
        self.api("GET", path, actor="outsider", status=404)
        self.api("GET", path, actor="other_teacher", status=404)
        self.api("GET", path, actor="teacher", status=404)
        content = b"not a true image"
        self.reserve(attempt, content, "text/plain", status=422)
        self.reserve(attempt, b"x" * (10 * 1024 * 1024 + 1), "image/jpeg", status=422)
        self.submit(attempt, {"id": str(uuid4())}, status=422)
        client_id = str(uuid4())
        reservation = self.reserve(attempt, content, "image/jpeg", client_id)
        retry = self.reserve(attempt, content, "image/jpeg", client_id)
        self.assertEqual(retry["id"], reservation["id"])
        self.reserve(attempt, content + b"x", "image/jpeg", client_id, status=409)
        self.submit(attempt, reservation, status=409)
        self.upload({**reservation, "upload_url": reservation["upload_url"] + "0"}, content, 403)
        store = LocalStorage(self.storage, self.secret.encode())
        file_id = UUID(reservation["id"])
        expired = f"/submissions/upload/{file_id}?expires=1&signature={store.signature(file_id, 1)}"
        self.upload({**reservation, "upload_url": expired}, content, 403)
        self.upload({**reservation, "mime": "text/plain"}, content, 415)
        self.upload(reservation, content + b"x", 413)
        self.upload(reservation, content[:-1], 422)
        self.upload(reservation, content)
        self.submit(attempt, reservation, status=422)
        self.assertEqual(self.api("GET", path)["status"], "draft")

    def test_duplicate_and_page_limit_leave_draft_resumable(self):
        attempt = self.start()
        content = pdf(30)
        first = self.reserve(attempt, content, "application/pdf")
        second = self.reserve(attempt, content, "application/pdf")
        third = self.reserve(attempt, image(), "image/jpeg")
        self.upload(first, content)
        self.upload(second, content)
        self.upload(third, image())
        self.submit(attempt, first, second, status=422)
        self.submit(attempt, first, third, status=413)
        self.assertEqual(self.submit(attempt, first)["files"][0]["page_count"], 30)

    def test_deadline_is_inclusive_and_late_policy_is_applied_at_submit(self):
        attempt = self.start()
        file = self.reserve(attempt, image(), "image/jpeg")
        self.upload(file, image())
        with patch("apps.api.submissions.now", return_value=self.due + timedelta(microseconds=1)):
            self.submit(attempt, file, status=409)
        with patch("apps.api.submissions.now", return_value=self.due):
            self.submit(attempt, file)

        late_id, _ = self.create_assignment(allow_late=True)
        with patch("apps.api.submissions.now", return_value=self.due + timedelta(days=1)):
            late = self.start(assignment_id=late_id)
            file = self.reserve(late, pdf(), "application/pdf")
            self.upload(file, pdf())
            self.submit(late, file)

    def test_storage_failure_does_not_commit_and_outbox_retries_broker_failure(self):
        attempt = self.start()
        reservation = self.reserve(attempt, image(), "image/jpeg")
        self.upload(reservation, image())
        with patch.object(LocalStorage, "put", side_effect=HTTPException(503, "Failure")):
            self.submit(attempt, reservation, status=503)
        with self.engine.connect() as db:
            self.assertIsNone(db.scalar(select(grading_jobs.c.submission_id).where(
                grading_jobs.c.submission_id == UUID(attempt["id"]),
            )))
        clock = datetime(2020, 1, 1, tzinfo=timezone.utc)
        with patch("apps.api.submissions.now", return_value=clock):
            result = self.submit(attempt, reservation)
        self.assertEqual(result["queue_status"], "pending")

        tried = []

        def unavailable(job_id):
            tried.append(job_id)
            raise OSError("broker down")

        self.assertTrue(dispatch_one(self.engine, unavailable, clock))
        self.assertFalse(dispatch_one(self.engine, unavailable, clock + timedelta(seconds=1)))
        celery = Celery("check", broker=os.getenv("TEST_CELERY_BROKER_URL", "memory://"))
        self.assertTrue(dispatch_one(self.engine, lambda job: enqueue(celery, job), clock + timedelta(seconds=2)))
        self.assertEqual(tried, [UUID(attempt["id"])])
        with celery.connection_for_read() as broker:
            queue = broker.SimpleQueue(QUEUE_NAME)
            message = queue.get(timeout=5)
            try:
                self.assertEqual(message.headers["task"], TASK_NAME)
                self.assertEqual(message.headers["id"], attempt["id"])
                self.assertEqual(message.payload[0], [attempt["id"]])
            finally:
                message.ack()
                queue.close()
        self.assertEqual(self.api("GET", f"/submissions/{attempt['id']}/status")["queue_status"], "dispatched")

    def prepare_grading(self, *documents):
        attempt = self.start()
        files = []
        for content, mime in documents or ((image(), "image/jpeg"),):
            reservation = self.reserve(attempt, content, mime)
            self.upload(reservation, content)
            files.append(reservation)
        self.submit(attempt, *files)
        return attempt

    def test_worker_scores_against_snapshot_and_persists_evidence_once(self):
        attempt = self.prepare_grading()
        provider = FakeOCR()
        task_id = UUID(attempt["id"])
        with (
            patch("workers.grading.pipeline.configured_providers", return_value=[provider]),
            patch.dict(os.environ, {"GRADING_REDACT_TOP_FRACTION": "0.25"}),
        ):
            # Exercise the registered task entry point and repeat delivery.
            process_submission.apply(args=[str(task_id)], throw=True)
            process(self.engine, task_id)
        self.assertEqual(provider.calls, 1)
        path = f"/submissions/{attempt['id']}/result"
        result = self.api("GET", path)
        self.assertEqual(result["total"], "2.00")
        self.assertEqual(result["rubric_version_id"], self.version["id"])
        self.assertNotIn("evidence", result)
        self.api("GET", path, actor="outsider", status=404)
        teacher = self.api("GET", path, actor="teacher")
        self.assertEqual(teacher["evidence"][0]["item_code"], "A")
        self.assertAlmostEqual(teacher["evidence"][0]["bbox"][1], 3 / 14 + .1 * (1 - 3 / 14))
        self.assertEqual(teacher["audit"]["model"], "fake-v1")
        self.assertEqual(len(teacher["audit"]["input_hash"]), 64)
        self.assertEqual(teacher["audit"]["provider_calls"][0]["usage"]["totalTokenCount"], 3)
        self.assertNotIn("score", provider.criteria[0]["items"][0])

    def test_duplicate_pdf_page_and_untrusted_instructions_hold_result(self):
        attempt = self.prepare_grading((pdf(2), "application/pdf"))
        provider = FakeOCR(warnings=["instruction_in_image"])
        with patch("workers.grading.pipeline.configured_providers", return_value=[provider]):
            process(self.engine, UUID(attempt["id"]))
        path = f"/submissions/{attempt['id']}"
        self.assertEqual(self.api("GET", f"{path}/status")["status"], "review")
        self.api("GET", f"{path}/result", status=409)
        review = self.api("GET", f"{path}/result", actor="teacher")
        self.assertIn("duplicate_page:2", review["review_reasons"])
        self.assertIn("instruction_in_image", review["review_reasons"])
        self.assertIsNone(review["passed"])
        self.assertEqual(provider.page_numbers, [1])

    def test_timeout_requeues_with_backoff_then_holds_after_three_attempts(self):
        attempt = self.prepare_grading()
        task_id = UUID(attempt["id"])
        provider = FakeOCR(error=ProviderError("ocr_unavailable", retryable=True))
        base = datetime(2028, 1, 1, tzinfo=timezone.utc)
        with (
            patch("workers.grading.pipeline.configured_providers", return_value=[provider]),
            patch("workers.grading.worker.now") as clock,
        ):
            clock.return_value = base
            process(self.engine, task_id)
            process(self.engine, task_id)
            self.assertEqual(provider.calls, 1)
            self.assertEqual(self.api("GET", f"/submissions/{task_id}/status")["status"], "queued")
            clock.return_value = base + timedelta(seconds=30)
            process(self.engine, task_id)
            clock.return_value = base + timedelta(seconds=90)
            process(self.engine, task_id)
        result = self.api("GET", f"/submissions/{task_id}/result", actor="teacher")
        self.assertEqual(result["review_reasons"], ["ocr_unavailable"])
        self.assertEqual(result["audit"]["attempts"], 3)
        self.assertEqual(len(result["audit"]["provider_calls"]), 3)
        self.assertEqual(self.api("GET", f"/submissions/{task_id}/status")["files"][0]["page_count"], 1)

    def test_worker_lease_recovers_and_invalid_model_reference_is_hidden(self):
        attempt = self.prepare_grading()
        task_id = UUID(attempt["id"])
        base = datetime(2028, 1, 1, tzinfo=timezone.utc)
        with patch("workers.grading.worker.now", return_value=base):
            self.assertIsNotNone(claim(self.engine, task_id))
            self.assertIsNone(claim(self.engine, task_id))
        with (
            patch("workers.grading.worker.now", return_value=base + timedelta(minutes=11)),
            patch("workers.grading.pipeline.configured_providers", return_value=[FakeOCR(item=2)]),
        ):
            process(self.engine, task_id)
        path = f"/submissions/{task_id}/result"
        self.api("GET", path, status=409)
        result = self.api("GET", path, actor="teacher")
        self.assertEqual(result["review_reasons"], ["ocr_invalid_reference"])
        self.assertEqual(result["audit"]["attempts"], 2)
        with self.engine.connect() as db:
            self.assertIsNone(db.scalar(select(grading_runs.c.lease_token).where(grading_runs.c.submission_id == task_id)))

    def test_fallback_disagreement_is_reviewed_and_adjustments_are_deterministic(self):
        self.rubric[0]["adjustments"] = [{"item_code": "A", "when": "met", "kind": "cap", "points": "1.40"}]
        assignment_id, _ = self.create_assignment()
        self.assignment_id = assignment_id
        attempt = self.prepare_grading()
        providers = [FakeOCR(recognition=.25, status="not_met"), FakeOCR()]
        with patch("workers.grading.pipeline.configured_providers", return_value=providers):
            process(self.engine, UUID(attempt["id"]))
        result = self.api("GET", f"/submissions/{attempt['id']}/result", actor="teacher")
        self.assertEqual(Decimal(result["total"]), Decimal("1.40"))
        self.assertEqual(result["review_reasons"], ["ocr_disagreement"])
        self.assertIsNone(result["passed"])

    def review_request(self, *, score="1.50", revision=0, reason="Đã đối chiếu bài gốc", **kwargs):
        return {
            "expected_revision": revision, "request_id": str(uuid4()), "reason": reason,
            "questions": [{"question_id": self.rubric[0]["question_id"], "score": score, "error_code": "algebra"}],
            **kwargs,
        }

    def test_review_pages_audit_and_final_score_keep_automatic_run(self):
        attempt = self.prepare_grading((pdf(2), "application/pdf"))
        with patch("workers.grading.pipeline.configured_providers", return_value=[FakeOCR()]):
            process(self.engine, UUID(attempt["id"]))
        path = f"/submissions/{attempt['id']}"
        pending = self.api("GET", "/review-queue", actor="teacher")
        self.assertIn(attempt["id"], [item["id"] for item in pending["items"]])
        self.assertEqual(self.api("GET", "/review-queue", actor="other_teacher")["items"], [])
        self.api("GET", "/review-queue", status=403)
        self.api("GET", f"{path}/result", status=409)
        self.api("GET", f"{path}/review", actor="other_teacher", status=404)
        detail = self.api("GET", f"{path}/review", actor="teacher")
        self.assertEqual(detail["result"]["total"], "2.00")
        self.assertEqual(detail["history"], [])
        page = self.client.get(f"{path}/pages/2", headers={"Authorization": "Bearer teacher"})
        self.assertEqual(page.headers["content-type"], "image/jpeg")
        self.assertEqual(page.headers["cache-control"], "private, no-store")
        with Image.open(BytesIO(page.content)) as preview:
            self.assertEqual(preview.size, (200, 200))
        self.api("GET", f"{path}/pages/2", actor="other_teacher", status=404)
        self.api("GET", f"{path}/pages/2", actor="outsider", status=404)
        self.api("GET", f"{path}/pages/3", actor="teacher", status=404)
        self.api("POST", f"{path}/review", self.review_request(score="2.01"), actor="teacher", status=422)
        self.api("POST", f"{path}/review", self.review_request(reason=""), actor="teacher", status=422)
        first_payload = self.review_request()
        self.api("POST", f"{path}/review", first_payload, actor="other_teacher", status=404)
        first = self.api("POST", f"{path}/review", first_payload, actor="teacher")
        self.assertEqual(first, self.api("POST", f"{path}/review", first_payload, actor="teacher"))
        self.assertEqual(first["teacher_id"], self.users["teacher"]["id"])
        self.assertEqual((first["action"], first["before_result"]["total"], first["after_result"]["total"]),
                         ("adjust", "2.00", "1.50"))
        self.api("POST", f"{path}/review", self.review_request(), actor="teacher", status=409)
        final = self.api("GET", f"{path}/result")
        self.assertEqual((final["status"], final["total"], final["passed"]), ("approved", "1.50", True))
        self.assertNotIn("review", final)
        second = self.api("POST", f"{path}/review", self.review_request(revision=1, score=".5"), actor="teacher")
        self.assertFalse(second["after_result"]["passed"])
        detail = self.api("GET", f"{path}/review", actor="teacher")
        self.assertEqual([item["revision"] for item in detail["history"]], [2, 1])
        confirmed = self.api("POST", f"{path}/review", self.review_request(revision=2, score=".50"), actor="teacher")
        self.assertEqual(confirmed["action"], "confirm")
        with self.engine.connect() as db:
            total = db.scalar(select(grading_runs.c.total).where(grading_runs.c.submission_id == UUID(attempt["id"])))
            self.assertEqual(total, Decimal("2.00"))

    def test_review_requires_mandatory_confirmation_and_serializes_conflicting_updates(self):
        self.rubric[0]["items"][0]["required"] = True
        self.assignment_id, _ = self.create_assignment()
        attempt = self.prepare_grading()
        path = f"/submissions/{attempt['id']}/review"
        with patch("workers.grading.pipeline.configured_providers", return_value=[FakeOCR()]):
            process(self.engine, UUID(attempt["id"]))
        self.api("POST", path, self.review_request(), actor="teacher", status=422)

        def decide(score):
            return self.client.post(path, json=self.review_request(score=score, required_met=False),
                                    headers={"Authorization": "Bearer teacher"})

        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(decide, ("1.50", "1.75")))
        self.assertEqual(sorted(response.status_code for response in replies), [200, 409])
        result = self.api("GET", f"/submissions/{attempt['id']}/result")
        self.assertFalse(result["passed"])

    def test_recommendations_and_signed_playback_are_scoped_to_class(self):
        attempt = self.prepare_grading()
        with patch("workers.grading.pipeline.configured_providers", return_value=[FakeOCR()]):
            process(self.engine, UUID(attempt["id"]))
        path = f"/submissions/{attempt['id']}"
        item = {"class_id": self.settings["class_id"], "topic_id": self.topic["id"], "title": "Luyện phương trình"}
        link = self.api("POST", "/learning-resources", {**item, "url": "https://example.test/algebra"},
                        actor="teacher", status=201)
        self.api("POST", "/learning-resources", {**item, "url": "https://example.test/other", "error_code": "notation"},
                 actor="teacher", status=201)
        self.api("POST", "/learning-resources", {**item, "url": "https://example.test/algebra"},
                 actor="other_teacher", status=404)
        self.assertEqual(self.api("GET", f"{path}/recommendations"), [])
        env = {"STREAM_ACCOUNT_ID": "a" * 32, "STREAM_API_TOKEN": "fake", "STREAM_CUSTOMER_CODE": "abc"}
        uid = "b" * 32
        video = {**item, "stream_uid": uid, "start_seconds": 12, "error_code": "algebra", "title": "Video sửa lỗi"}
        with patch.dict(os.environ, env), patch("apps.api.stream_playback.httpx.request") as cloud:
            cloud.return_value = Response(200, request=self.cloud_request(), json={"success": True, "result": {
                "requireSignedURLs": False, "readyToStream": True, "duration": 90,
            }})
            self.api("POST", "/learning-resources", video, actor="teacher", status=409)
            secure = Response(200, request=self.cloud_request(), json={"success": True, "result": {
                "requireSignedURLs": True, "readyToStream": True, "duration": 90,
            }})
            cloud.return_value = secure
            created = self.api("POST", "/learning-resources", video, actor="teacher", status=201)
            self.assertNotIn("stream_uid", created)
            self.api("POST", f"{path}/review", self.review_request(), actor="teacher")
            rec = self.api("GET", f"{path}/recommendations")
            self.assertEqual([resource["id"] for resource in rec], [created["id"], link["id"]])
            self.assertEqual(rec[0]["positions"], [1])
            playback_path = f"/learning-resources/{created['id']}/playback"
            cloud.reset_mock()
            self.api("GET", playback_path, actor="outsider", status=404)
            self.api("GET", playback_path, actor="other_teacher", status=404)
            cloud.assert_not_called()
            cloud.side_effect = [secure, Response(200, request=self.cloud_request(),
                                                   json={"success": True, "result": {"token": "aaa.bbb.ccc"}})]
            signed = self.client.get(playback_path, headers={"Authorization": "Bearer student"})
            self.assertEqual(signed.status_code, 200, signed.text)
            self.assertEqual(signed.headers["cache-control"], "private, no-store")
            self.assertEqual(signed.json()["url"], "https://customer-abc.cloudflarestream.com/aaa.bbb.ccc/iframe?startTime=12s")
            self.assertFalse(cloud.call_args.kwargs["json"]["downloadable"])
        self.api("GET", f"{path}/recommendations", actor="outsider", status=404)

    def test_export_is_scoped_and_erasure_retries_after_storage_failure(self):
        attempt = self.prepare_grading()
        with patch("workers.grading.pipeline.configured_providers", return_value=[FakeOCR()]):
            process(self.engine, UUID(attempt["id"]))
        path = f"/submissions/{attempt['id']}"
        self.api("POST", f"{path}/review", self.review_request(), actor="teacher")
        response = self.client.get("/me/export", headers={"Authorization": "Bearer student"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.assertTrue(response.headers["x-request-id"])
        exported = response.json()["submissions"][0]
        self.assertEqual(exported["result"]["total"], "1.50")
        self.assertEqual(exported["page_paths"], [f"{path}/pages/1"])
        self.assertNotIn("answer_key", response.text)
        prediction = pilot_predictions(self.engine, {"non-identifying-example": UUID(attempt["id"])}, False)[0]
        self.assertEqual(prediction["score"], "2.00")
        self.assertEqual(prediction["rubric_items"], {"q1:A": True})
        self.assertNotIn("formulas", prediction)
        self.assertEqual(self.api("GET", "/me/export", actor="outsider")["submissions"], [])
        self.assertEqual(self.client.get("/me/export").status_code, 401)
        self.api("GET", "/ready")
        owner = UUID(self.users["student"]["id"])
        clock = datetime(2080, 1, 1, tzinfo=timezone.utc)
        args = {"student": owner, "days": None, "limit": 100, "clock": clock}
        self.assertEqual(schedule(self.engine, **args, apply=False), 1)
        self.api("GET", f"{path}/result")
        self.assertEqual(schedule(self.engine, **args, apply=True), 1)
        self.assertEqual(schedule(self.engine, **args, apply=True), 0)
        self.api("GET", f"{path}/status", status=404)
        self.api("GET", f"{path}/pages/1", actor="teacher", status=404)
        self.assertEqual(self.api("GET", "/classes"), [])
        self.assertEqual(purge(self.engine, None, clock=clock, limit=100, apply=False), (0, 0))
        with self.assertRaisesRegex(RuntimeError, "Finish pending submission deletions"):
            command.downgrade(Config("apps/api/alembic.ini"), "0006_review")
        # Các bản sau 0007 đã được hạ trước khi 0007 chặn lại: nâng lại để các bước sau dùng đúng lược đồ.
        command.upgrade(Config("apps/api/alembic.ini"), "head")

        later = clock + timedelta(minutes=5)
        self.assertEqual(pilot_snapshot(self.engine, later)["deletions_due"], 1)
        bucket = LocalStorage(self.storage, self.secret.encode())
        with patch.object(LocalStorage, "delete_sealed", side_effect=HTTPException(503)):
            self.assertEqual(purge(self.engine, bucket, clock=later, limit=100, apply=True), (0, 1))
        self.assertTrue((self.storage / "sealed" / attempt["id"]).exists())
        self.assertEqual(purge(self.engine, bucket, clock=later, limit=100, apply=True), (1, 0))
        self.assertFalse((self.storage / "sealed" / attempt["id"]).exists())
        with self.engine.connect() as db:
            self.assertIsNone(db.scalar(select(submissions.c.id).where(submissions.c.id == UUID(attempt["id"]))))

    def test_retention_only_selects_closed_assignments(self):
        due = datetime(2021, 1, 4, tzinfo=timezone.utc)
        clock = due - timedelta(days=1)
        closed_id, _ = self.create_assignment(due_at=due.isoformat())
        late_id, _ = self.create_assignment(due_at=due.isoformat(), allow_late=True)
        with patch("apps.api.submissions.now", return_value=clock):
            old = self.start(assignment_id=closed_id)
            self.start(assignment_id=late_id)
        args = {"student": None, "days": 30, "limit": 50, "clock": due + timedelta(days=31)}
        self.assertEqual(schedule(self.engine, **args, apply=False), 1)
        self.assertEqual(schedule(self.engine, **args, apply=True), 1)
        self.api("GET", f"/submissions/{old['id']}/status", status=404)
        # Clear this synthetic queue item so other scenarios can share a PostgreSQL fixture.
        self.assertEqual(purge(self.engine, LocalStorage(self.storage, self.secret.encode()),
                               clock=args["clock"] + timedelta(minutes=5), limit=50, apply=True), (1, 0))

    @staticmethod
    def cloud_request():
        from httpx import Request

        return Request("GET", "https://api.cloudflare.com")


class FakeOCR:
    name = "fake"
    model = "fixture"

    def __init__(self, *, recognition=.98, status="met", item=1, warnings=(), error=None):
        self.calls = 0
        self.error = error
        self.payload = Extraction.model_validate({
            "questions": [{
                "question": 1, "recognition": recognition,
                "items": [{
                    "item": item, "status": status, "confidence": .98,
                    "page": 1, "bbox": [.1, .1, .8, .3], "excerpt": "x=1",
                }],
            }],
            "warnings": list(warnings),
        })

    def extract(self, pages, criteria):
        self.calls += 1
        self.page_numbers = [page.number for page in pages]
        self.criteria = criteria
        if self.error is not None:
            raise self.error
        return ProviderOutput(self.payload, {"totalTokenCount": 3}, "fake-v1")


class R2SigningTests(unittest.TestCase):
    def test_presigned_r2_put_signs_type_and_length(self):
        file_id = uuid4()
        url = R2Storage("example-account", "example-key", "example-secret", "private-bucket").presign(
            file_id, "image/jpeg", 100,
        )
        parsed = urlsplit(url)
        query = parse_qs(parsed.query)
        self.assertEqual(parsed.hostname, "example-account.r2.cloudflarestorage.com")
        self.assertIn(f"/private-bucket/staging/{file_id}", parsed.path)
        self.assertEqual(query["X-Amz-Expires"], ["300"])
        self.assertEqual(query["X-Amz-SignedHeaders"], ["content-length;content-type;host"])


class ScanTests(unittest.TestCase):
    def test_scanner_accepts_only_a_complete_clean_reply(self):
        for chunks, status in (
            ([b"stream: ", b"OK\0"], None),
            ([b"stream: example FOUND\0"], 422),
            ([b"stream: OK", b""], 503),
        ):
            with self.subTest(status=status):
                stream = MagicMock()
                stream.__enter__.return_value = stream
                stream.recv.side_effect = chunks
                with patch.dict(os.environ, {"CLAMAV_HOST": "scanner.test"}), patch(
                    "apps.api.submission_scan.socket.create_connection", return_value=stream,
                ):
                    if status is None:
                        scan_upload(b"abc")
                    else:
                        with self.assertRaises(HTTPException) as error:
                            scan_upload(b"abc")
                        self.assertEqual(error.exception.status_code, status)
                self.assertEqual([args.args[0] for args in stream.sendall.call_args_list], [
                    b"zINSTREAM\0", b"\0\0\0\x03abc", bytes(4),
                ])
