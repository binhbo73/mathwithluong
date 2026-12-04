import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import func, select

from apps.api.catalog_schema import memberships
from apps.api.database import database_engine
from apps.api.main import app


class CatalogTests(unittest.TestCase):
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
        self.users = {
            "teacher": {"id": str(uuid4()), "app_metadata": {"math_role": "teacher"}},
            "other": {"id": str(uuid4()), "app_metadata": {"math_role": "teacher"}},
            "student": {"id": str(uuid4()), "user_metadata": {"math_role": "teacher"}},
        }
        auth = patch("apps.api.auth.fetch_auth_user", side_effect=self.users.__getitem__)
        auth.start()
        self.addCleanup(auth.stop)

    def request(self, method, path, user, **kwargs):
        return self.client.request(method, path, headers={"Authorization": f"Bearer {user}"}, **kwargs)

    def create_class(self, user="teacher"):
        response = self.request("POST", "/classes", user, json={"name": "Toán 9A", "school_year": "2026-2027"})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_unauthenticated_and_untrusted_metadata(self):
        self.assertEqual(self.client.get("/classes").status_code, 401)
        self.assertEqual(self.request("GET", "/me", "student").json()["role"], "student")
        self.assertEqual(self.request("POST", "/classes", "student", json={
            "name": "Toán 9A", "school_year": "2026-2027",
        }).status_code, 403)

    def test_postgres_rls_denies_direct_reads(self):
        if not self.url.startswith("postgresql"):
            self.skipTest("PostgreSQL only")
        self.create_class()
        with database_engine(self.url).connect() as db, db.begin():
            db.exec_driver_sql("CREATE ROLE catalog_test_client NOLOGIN")
            db.exec_driver_sql(
                "GRANT SELECT ON classes, class_memberships, topics, question_sets, questions TO catalog_test_client"
            )
            db.exec_driver_sql("SET LOCAL ROLE catalog_test_client")
            self.assertEqual(db.exec_driver_sql("SELECT count(*) FROM classes").scalar_one(), 0)
            self.assertEqual(db.exec_driver_sql(
                "SELECT count(*) FROM pg_class WHERE relname IN "
                "('classes', 'class_memberships', 'topics', 'question_sets', 'questions') AND relrowsecurity"
            ).scalar_one(), 5)
            db.rollback()

    def test_join_and_retry_keep_one_membership_and_hide_code(self):
        classroom = self.create_class()
        path = f"/classes/{classroom['id']}"
        self.assertEqual(self.request("GET", path, "student").status_code, 404)
        self.assertEqual(self.request("POST", f"{path}/join", "student", json={
            "code": "0" * 16,
        }).status_code, 404)
        for _ in range(2):
            result = self.request("POST", "/classes/join", "student", json={
                "code": classroom["join_code"].lower(),
            })
            self.assertEqual(result.status_code, 200, result.text)
            self.assertNotIn("join_code", result.json())
        result = self.request("GET", path, "student")
        self.assertEqual(result.status_code, 200)
        self.assertNotIn("join_code", result.json())
        with database_engine(self.url).connect() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(memberships).where(
                memberships.c.user_id == UUID(self.users["student"]["id"])
            )), 1)
        self.assertEqual(self.request("GET", path, "other").status_code, 404)
        self.assertEqual(self.request("GET", "/classes", "other").json(), [])

    def test_question_sets_keep_answers_private(self):
        slug = str(uuid4())
        topic = self.request("POST", "/topics", "teacher", json={
            "name": "Phương trình", "grade_level": 9, "slug": slug,
        })
        self.assertEqual(topic.status_code, 201, topic.text)
        payload = {"title": "Đề Toán 9", "questions": [{
            "topic_id": topic.json()["id"], "prompt_md": "Giải x+2=3", "answer_key": "x=1", "max_score": "2.50",
        }]}
        result = self.request("POST", "/question-sets", "teacher", json=payload)
        self.assertEqual(result.status_code, 201, result.text)
        path = f"/question-sets/{result.json()['id']}"
        self.assertEqual(self.request("GET", path, "teacher").json()["questions"][0]["answer_key"], "x=1")
        self.assertEqual(self.request("GET", path, "other").status_code, 404)
        self.assertEqual(self.request("GET", path, "student").status_code, 403)
        self.assertEqual(self.request("GET", "/question-sets", "other").json(), [])


class SupabaseVerificationTests(unittest.TestCase):
    def test_invalid_bearer_rejected_by_auth_service(self):
        with (
            patch.dict(os.environ, {"SUPABASE_URL": "https://example.test", "SUPABASE_PUBLISHABLE_KEY": "test-key"}),
            patch("apps.api.auth.httpx.get", return_value=Response(401)) as get,
            TestClient(app) as client,
        ):
            result = client.get("/me", headers={"Authorization": "Bearer invalid"})
        self.assertEqual(result.status_code, 401)
        self.assertEqual(get.call_args.args, ("https://example.test/auth/v1/user",))
        self.assertEqual(get.call_args.kwargs["headers"]["Authorization"], "Bearer invalid")
