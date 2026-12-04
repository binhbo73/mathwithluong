import io
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from apps.api.database import database_engine
from apps.api.document_import import read_document
from apps.api.main import app


class ReportTests(unittest.TestCase):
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
        users = {name: {"id": str(uuid4()), "app_metadata": {"math_role": name}} for name in ("teacher", "student")}
        auth = patch("apps.api.auth.fetch_auth_user", side_effect=users.__getitem__)
        auth.start()
        self.addCleanup(auth.stop)

    def api(self, method, path, data=None, actor="teacher"):
        response = self.client.request(method, path, json=data, headers={"Authorization": f"Bearer {actor}"})
        self.assertTrue(response.is_success, response.text)
        return response

    def test_teacher_report_and_word_file(self):
        room = self.api("POST", "/classes", {"name": "Lớp 9A & <thử>", "school_year": "2026-2027"}).json()
        self.api("POST", "/classes/join", {"code": room["join_code"]}, actor="student")
        bank = self.api("POST", "/question-sets", {"title": "Ôn tập", "questions": [
            {"prompt_md": "Tính 1+1", "answer_key": "2", "max_score": "2"},
            {"prompt_md": "Tính 2+2", "answer_key": "4", "max_score": "1.5"},
        ]}).json()
        self.api("POST", "/assignments", {
            "class_id": room["id"], "title": "Bài 1", "open_at": "2020-01-01T00:00:00Z", "due_at": "2099-01-01T00:00:00Z",
            "pass_score": "1", "questions": [{"question_id": bank["questions"][0]["id"], "items": []}],
        })

        report = self.api("GET", "/me/report").json()
        sections = {section["title"]: section for section in report["sections"]}
        self.assertEqual(sections["Lớp học"]["rows"][0], ["Lớp 9A & <thử>", "2026-2027", room["join_code"], "1"])
        self.assertEqual(sections["Bộ đề"]["rows"][0][2:], ["2", "3.5"])
        self.assertEqual(sections["Bài giao"]["rows"][0][:3], ["Bài 1", "Lớp 9A & <thử>", "Nháp"])

        response = self.api("GET", "/me/export.docx")
        self.assertIn("wordprocessingml", response.headers["content-type"])
        self.assertIn("attachment", response.headers["content-disposition"])
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            self.assertIn("word/document.xml", archive.namelist())
        text = read_document(response.content, "bao-cao.docx").text
        self.assertIn("Báo cáo dữ liệu của tôi", text)
        self.assertIn("Lớp 9A & <thử>", text)

    def test_student_report(self):
        room = self.api("POST", "/classes", {"name": "Lớp 8B", "school_year": "2026-2027"}).json()
        self.api("POST", "/classes/join", {"code": room["join_code"]}, actor="student")
        report = self.api("GET", "/me/report", actor="student").json()
        titles = [section["title"] for section in report["sections"]]
        self.assertEqual(titles, ["Lớp đã tham gia", "Bài đã nộp"])
        self.assertEqual(report["sections"][0]["rows"][0][0], "Lớp 8B")
        self.assertEqual(self.api("GET", "/me/export.docx", actor="student").status_code, 200)
