import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from apps.api.database import database_engine
from apps.api.main import app
from tools.seed_demo import SeedError, ensure_user, load_data, seed


class SeedDemoTests(unittest.TestCase):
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
        self.data = load_data()
        # Tên lớp riêng cho mỗi bài kiểm thử để chạy được trên cùng một cơ sở dữ liệu.
        self.data["class"]["name"] = f"Lớp thử {uuid4().hex[:8]}"
        self.data["topics"] = [{**topic, "slug": f"{topic['slug']}-{uuid4().hex[:6]}"} for topic in self.data["topics"]]
        renamed = {old["slug"].rsplit("-", 1)[0]: old["slug"] for old in self.data["topics"]}
        for question_set in self.data["question_sets"]:
            for question in question_set["questions"]:
                question["topic"] = renamed[question["topic"]]
        for resource in self.data["resources"]:
            resource["topic"] = renamed[resource["topic"]]
        users = {name: {"id": str(uuid4()), "app_metadata": {"math_role": name}} for name in ("teacher", "student")}
        auth = patch("apps.api.auth.fetch_auth_user", side_effect=users.__getitem__)
        auth.start()
        self.addCleanup(auth.stop)

    def call(self, actor, method, path, payload):
        response = self.client.request(method, path, json=payload, headers={"Authorization": f"Bearer {actor}"})
        self.assertTrue(response.is_success, f"{method} {path}: {response.status_code} {response.text}")
        return response.json()

    def test_seed_creates_published_assignment_visible_to_student(self):
        summary = seed(self.call, self.data)
        self.assertTrue(summary["created"])

        student_classes = self.call("student", "GET", "/classes", None)
        self.assertEqual([room["name"] for room in student_classes], [self.data["class"]["name"]])

        assignments = self.call("student", "GET", "/assignments", None)
        self.assertEqual(len(assignments), 1)
        self.assertEqual(assignments[0]["title"], "Kiểm tra 15 phút: Phương trình bậc hai")
        self.assertEqual(len(assignments[0]["questions"]), 3)
        self.assertNotIn("answer_key", assignments[0]["questions"][0])

        self.assertEqual(len(self.call("teacher", "GET", "/question-sets", None)), 2)
        self.assertEqual(len(self.call("teacher", "GET", "/learning-resources", None)), 1)
        teacher_view = self.call("teacher", "GET", f"/assignments/{assignments[0]['id']}", None)
        self.assertEqual(teacher_view["published_version"], 1)
        self.assertEqual(teacher_view["publication_errors"], [])

    def test_seed_twice_does_not_duplicate(self):
        seed(self.call, self.data)
        again = seed(self.call, self.data)
        self.assertFalse(again["created"])
        self.assertEqual(len(self.call("teacher", "GET", "/classes", None)), 1)
        self.assertEqual(len(self.call("student", "GET", "/assignments", None)), 1)

    def test_demo_rubrics_match_question_scores(self):
        for question_set in load_data()["question_sets"]:
            if not question_set.get("assignment"):
                continue
            total = sum(float(question["max_score"]) for question in question_set["questions"])
            self.assertLessEqual(float(question_set["assignment"]["pass_score"]), total)
            for question in question_set["questions"]:
                rubric_total = sum(float(item["points"]) for item in question["rubric"])
                self.assertEqual(rubric_total, float(question["max_score"]), question["prompt_md"])


class EnsureUserTests(unittest.TestCase):
    def run_with(self, handler):
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            return ensure_user(client, "https://demo.supabase.co", "sb_secret_x", "a@example.com", "pw", "teacher")

    def test_creates_confirmed_user_with_role(self):
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(200, json={"id": "u1"})

        self.assertEqual(self.run_with(handler), "created")
        body = json.loads(seen[0].content)
        self.assertEqual(body["app_metadata"], {"math_role": "teacher"})
        self.assertTrue(body["email_confirm"])
        self.assertEqual(seen[0].headers["apikey"], "sb_secret_x")
        self.assertNotIn("authorization", seen[0].headers)

    def test_updates_existing_user(self):
        def handler(request):
            if request.method == "POST":
                return httpx.Response(422, json={"error_code": "email_exists"})
            if request.method == "GET":
                return httpx.Response(200, json={"users": [{"id": "u1", "email": "A@example.com"}]})
            self.assertEqual(request.url.path, "/auth/v1/admin/users/u1")
            self.assertEqual(json.loads(request.content)["app_metadata"], {"math_role": "teacher"})
            return httpx.Response(200, json={"id": "u1"})

        self.assertEqual(self.run_with(handler), "updated")

    def test_reports_other_failures(self):
        with self.assertRaises(SeedError):
            self.run_with(lambda request: httpx.Response(401, json={"msg": "invalid key"}))
