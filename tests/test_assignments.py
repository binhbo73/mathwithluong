import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import update

from apps.api.catalog_schema import questions
from apps.api.database import database_engine
from apps.api.main import app


class AssignmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.url = os.getenv("CATALOG_TEST_DATABASE_URL") or f"sqlite:///{Path(directory.name) / 'test.sqlite3'}"
        env = patch.dict(os.environ, {"DATABASE_URL": cls.url})
        env.start()
        cls.addClassCleanup(env.stop)
        cls.addClassCleanup(database_engine(cls.url).dispose)
        command.upgrade(Config("apps/api/alembic.ini"), "head")

    def setUp(self):
        self.client = TestClient(app)
        users = {name: {"id": str(uuid4()), "app_metadata": {"math_role": role}} for name, role in (
            ("teacher", "teacher"), ("other", "teacher"), ("student", "student"), ("outsider", "student"),
        )}
        auth = patch("apps.api.auth.fetch_auth_user", side_effect=users.__getitem__)
        auth.start()
        self.addCleanup(auth.stop)
        room = self.api("POST", "/classes", {"name": "Toán 9", "school_year": "2026-2027"}, status=201)
        self.api("POST", "/classes/join", {"code": room["join_code"]}, actor="student")
        bank = self.api("POST", "/question-sets", {
            "title": "Phương trình", "questions": [
                {"prompt_md": "Giải x+2=3", "answer_key": "x=1", "max_score": "2"},
            ],
        }, status=201)
        self.question_id = bank["questions"][0]["id"]
        self.payload = {
            "class_id": room["id"], "title": "Bài số 1", "open_at": "2020-01-01T00:00:00Z",
            "due_at": "2099-01-02T00:00:00Z", "pass_score": "1", "max_attempts": 2,
            "questions": [{"question_id": self.question_id, "items": [
                {"code": "A", "description": "Biến đổi", "points": "1.25", "required": True},
                {"code": "B", "description": "Kết luận", "points": "0.75"},
            ]}],
        }

    def api(self, method, path, data=None, *, actor="teacher", status=200):
        response = self.client.request(method, path, json=data, headers={"Authorization": f"Bearer {actor}"})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def create(self):
        assignment = self.api("POST", "/assignments", self.payload, status=201)
        return f"/assignments/{assignment['id']}"

    def publish(self, path, revision=1, *, status=200):
        return self.api("POST", f"{path}/publish", {"expected_revision": revision}, status=status)

    def test_invalid_barem_and_stale_draft_are_rejected(self):
        self.payload["questions"][0]["items"][1]["points"] = "0.70"
        path = self.create()
        invalid = self.publish(path, status=422)
        self.assertIn("tổng barem", invalid["detail"][0])
        self.assertEqual(self.api("GET", f"{path}/rubric/versions"), [])
        self.payload["questions"][0]["items"][1]["points"] = "0.75"
        draft = {key: value for key, value in self.payload.items() if key != "class_id"}
        self.api("PUT", path, {**draft, "expected_revision": 1})
        self.publish(path, status=409)
        self.assertEqual(self.publish(path, 2)["version_no"], 1)
        self.api("PUT", path, {**draft, "expected_revision": 2}, status=409)

    def test_draft_and_answer_key_are_private(self):
        path = self.create()
        self.api("GET", path, actor="student", status=404)
        self.api("GET", path, actor="other", status=404)
        self.api("POST", f"{path}/publish", {"expected_revision": 1}, actor="other", status=404)
        self.publish(path)
        student = self.api("GET", path, actor="student")
        self.assertEqual(self.api("GET", "/assignments", actor="student"), [student])
        self.assertEqual(student["questions"][0]["prompt_md"], "Giải x+2=3")
        self.assertNotIn("items", student["questions"][0])
        self.assertNotIn("answer_key", student["questions"][0])
        self.api("GET", path, actor="outsider", status=404)
        self.api("GET", f"{path}/rubric/versions", actor="student", status=403)
        self.assertEqual(self.api("GET", "/assignments", actor="outsider"), [])

    def test_concurrent_publication_of_same_draft_creates_one_version(self):
        path = self.create()
        with ThreadPoolExecutor(max_workers=2) as pool:
            published = list(pool.map(lambda _: self.publish(path), range(2)))
        self.assertEqual(published[0]["id"], published[1]["id"])
        self.assertEqual(len(self.api("GET", f"{path}/rubric/versions")), 1)

    def test_new_version_keeps_previous_snapshot_and_source_question(self):
        path = self.create()
        first = self.publish(path)
        with database_engine(self.url).begin() as db:
            db.execute(update(questions).where(questions.c.id == UUID(self.question_id))
                       .values(prompt_md="Nội dung bộ đề đã đổi", answer_key="Đáp án đã đổi"))
        self.payload["questions"][0]["items"][0]["description"] = "Giải thích phép biến đổi"
        self.api("POST", f"{path}/rubric/versions", {
            "expected_revision": 1, "pass_score": "1.2", "questions": self.payload["questions"],
        })
        self.assertEqual(self.api("GET", path, actor="student")["version_no"], 1)
        second = self.publish(path, 2)
        self.assertEqual(second["version_no"], 2)
        snapshots = self.api("GET", f"{path}/rubric/versions")
        self.assertEqual(snapshots[0]["snapshot"], first["snapshot"])
        self.assertEqual(snapshots[1]["snapshot"]["questions"][0]["answer_key"], "x=1")
        self.assertEqual(self.api("GET", path, actor="student")["version_no"], 2)

    def test_validation_and_manual_preview(self):
        path = self.create()
        output = self.api("POST", f"{path}/rubric/preview", {
            "expected_revision": 1, "met_items": [f"{self.question_id}:A"],
        })
        self.assertEqual(output["total"], "1.25")
        self.assertTrue(output["passed"])
        self.api("POST", f"{path}/rubric/preview", {
            "expected_revision": 1, "met_items": [f"{self.question_id}:unknown"],
        }, status=422)
        self.api("POST", "/assignments", {**self.payload, "due_at": self.payload["open_at"]}, status=422)
        self.payload["questions"][0]["items"][1]["code"] = "a"
        self.api("POST", "/assignments", self.payload, status=422)

    def test_future_assignment_is_not_visible_before_opening(self):
        self.payload["open_at"] = "2099-01-01T00:00:00+07:00"
        path = self.create()
        self.publish(path)
        self.api("GET", path, actor="student", status=404)
        self.assertEqual(self.api("GET", "/assignments", actor="student"), [])

    def test_postgres_blocks_direct_read_of_drafts_and_snapshots(self):
        if not self.url.startswith("postgresql"):
            self.skipTest("PostgreSQL only")
        self.publish(self.create())
        with database_engine(self.url).connect() as db, db.begin():
            db.exec_driver_sql("CREATE ROLE assignment_test_client NOLOGIN")
            db.exec_driver_sql("GRANT SELECT ON assignments, rubric_versions TO assignment_test_client")
            db.exec_driver_sql("SET LOCAL ROLE assignment_test_client")
            self.assertEqual(db.exec_driver_sql("SELECT count(*) FROM assignments").scalar_one(), 0)
            self.assertEqual(db.exec_driver_sql("SELECT count(*) FROM rubric_versions").scalar_one(), 0)
            db.rollback()
