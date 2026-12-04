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

from apps.api import ai_import
from apps.api.database import database_engine
from apps.api.document_import import Document
from apps.api.main import app

AI_ENV = {"IMPORT_AI": "gemini", "GEMINI_API_KEY": "k", "IMPORT_AI_MODEL": "gemini-test"}
NO_AI = {"IMPORT_AI": "", "GEMINI_API_KEY": ""}


def gemini_reply(questions, status=200, finish="STOP"):
    body = {"candidates": [{"finishReason": finish, "content": {"parts": [{"text": json.dumps({"questions": questions})}]}}]}
    return httpx.Response(status, json=body, request=httpx.Request("POST", "https://example.test"))


class SegmentTests(unittest.TestCase):
    def test_splits_questions_and_trailing_answer_section(self):
        text = ("ĐỀ ÔN TẬP CHƯƠNG 1\nThời gian 45 phút\nCâu 1 (2 điểm). Giải x + 1 = 2\nCâu 2. Tính 2 + 3\n"
                "ĐÁP ÁN\nCâu 1. x = 1\nCâu 2. 5")
        with patch.dict(os.environ, NO_AI):
            result = ai_import.segment(Document(text=text), "questions", [])
        self.assertEqual(result["title"], "ĐỀ ÔN TẬP CHƯƠNG 1")
        self.assertEqual([block["number"] for block in result["blocks"]], [1, 2])
        self.assertTrue(result["blocks"][0]["text"].startswith("Câu 1 (2 điểm)"))
        self.assertEqual([block["text"] for block in result["answers"]], ["Câu 1. x = 1", "Câu 2. 5"])
        self.assertFalse(result["ai"])

    def test_tables_are_read_without_ai(self):
        rows = [["Đề bài", "Đáp án", "Điểm"], ["Tính 1+1", "2", "1"]]
        result = ai_import.segment(Document(rows=rows), "questions", [])
        self.assertEqual(result["parsed"][0]["prompt_md"], "Tính 1+1")
        rubric = ai_import.segment(Document(rows=[["Câu", "Tiêu chí", "Điểm"], ["1", "Ra 2", "1"]]), "rubric", [])
        self.assertEqual(rubric["parsed"][0]["items"][0]["description"], "Ra 2")

    def test_unnumbered_text_becomes_loose_chunks(self):
        text = "\n\n".join(f"Tính giá trị biểu thức số {i} thật dài " * 20 for i in range(30))
        with patch.dict(os.environ, AI_ENV):
            result = ai_import.segment(Document(text=text), "questions", [])
        self.assertGreater(len(result["blocks"]), 1)
        self.assertTrue(all(block["number"] is None for block in result["blocks"]))


class RulesTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, NO_AI)
        env.start()
        self.addCleanup(env.stop)

    def test_pairs_question_with_rubric(self):
        result = ai_import.extract([{
            "number": 3, "question": "Câu 3 (2 điểm). Giải x + 1 = 2",
            "rubric": "Câu 3\n- Chuyển vế được x = 2 − 1 … 1đ\n- Kết luận x = 1 … 1đ (bắt buộc)",
        }], [])
        question = result["questions"][0]
        self.assertEqual(result["engine"], "rules")
        self.assertEqual((question["number"], question["max_score"]), (3, "2"))
        self.assertEqual([item["points"] for item in question["rubric"]], ["1", "1"])
        self.assertTrue(question["rubric"][1]["required"])
        self.assertEqual(result["warnings"], [])

    def test_answer_only_gets_a_single_full_mark_item(self):
        result = ai_import.extract([{"number": 1, "question": "Câu 1. Tính 2 + 3", "rubric": "Câu 1. 5"}], [])
        question = result["questions"][0]
        self.assertEqual(question["answer_key"], "5")
        self.assertEqual(question["rubric"], [{"code": "B1", "description": "Ra đúng kết quả: 5", "points": "1", "required": True}])
        self.assertEqual(result["generated_rubrics"], 1)

    def test_mismatched_total_is_reported(self):
        result = ai_import.extract([{"number": 1, "question": "Câu 1 (3 điểm). Tính",
                                     "rubric": "Câu 1\n- Bước một 1đ"}], [])
        self.assertIn("tổng điểm barem là 1", result["warnings"][0])


class GeminiTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, AI_ENV)
        env.start()
        self.addCleanup(env.stop)

    def test_maps_ai_output_to_questions(self):
        reply = gemini_reply([
            {"part": 1, "prompt": "Giải x² = 4", "answer": "x = ±2", "max_score": None, "topic": "Phương trình",
             "rubric": [{"description": "Lấy căn", "points": 0.5, "required": False},
                        {"description": "Đủ hai nghiệm", "points": 0.5, "required": True}]},
        ])
        topics = [{"id": "t1", "name": "Phương trình", "slug": "phuong-trinh"}]
        with patch("apps.api.ai_import.httpx.post", return_value=reply) as post:
            result = ai_import.extract([{"number": 7, "question": "Câu 7. Giải x² = 4", "rubric": "..."},
                                        {"number": 8, "question": "Câu 8. ...", "rubric": ""}], topics)
        question = result["questions"][0]
        self.assertEqual((result["engine"], question["number"], question["max_score"], question["topic_id"]), ("ai", 7, "1", "t1"))
        self.assertEqual([item["code"] for item in question["rubric"]], ["B1", "B2"])
        self.assertIn("câu 8", result["warnings"][0])
        self.assertIn("gemini-test", post.call_args.args[0])
        sent = json.loads(post.call_args.kwargs["json"]["contents"][0]["parts"][0]["text"])
        self.assertEqual(sent["parts"][0]["part"], 1)

    def test_rate_limit_asks_browser_to_wait(self):
        response = httpx.Response(429, json={"error": {"details": [{"retryDelay": "17s"}]}},
                                  request=httpx.Request("POST", "https://example.test"))
        with patch("apps.api.ai_import.httpx.post", return_value=response):
            with self.assertRaises(ai_import.AIBusy) as caught:
                ai_import.extract([{"number": 1, "question": "Câu 1. x"}], [])
        self.assertEqual(caught.exception.retry_after, 18)

    def test_long_output_is_split_in_half(self):
        replies = [gemini_reply([], finish="MAX_TOKENS"),
                   gemini_reply([{"part": 1, "prompt": "A", "answer": "", "max_score": 1, "topic": "", "rubric": []}]),
                   gemini_reply([{"part": 1, "prompt": "B", "answer": "", "max_score": 1, "topic": "", "rubric": []}])]
        with patch("apps.api.ai_import.httpx.post", side_effect=replies):
            result = ai_import.extract([{"number": 1, "question": "Câu 1. A"}, {"number": 2, "question": "Câu 2. B"}], [])
        self.assertEqual([(q["number"], q["prompt_md"]) for q in result["questions"]], [(1, "A"), (2, "B")])


class EndpointTests(unittest.TestCase):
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
        user = {"id": str(uuid4()), "app_metadata": {"math_role": "teacher"}}
        auth = patch("apps.api.auth.fetch_auth_user", return_value=user)
        auth.start()
        self.addCleanup(auth.stop)
        self.headers = {"Authorization": "Bearer teacher"}

    def test_thousand_question_set_keeps_rubrics(self):
        rubric = [{"code": "B1", "description": "Đúng kết quả", "points": "0.5", "required": True},
                  {"code": "B2", "description": "Trình bày", "points": "0.5"}]
        payload = {"title": "Ngân hàng lớn", "questions": [
            {"prompt_md": f"Câu số {i}", "answer_key": str(i), "max_score": "1", "rubric": rubric} for i in range(1000)
        ]}
        response = self.client.post("/question-sets", json=payload, headers=self.headers)
        self.assertEqual(response.status_code, 201, response.text)
        saved = self.client.get(f"/question-sets/{response.json()['id']}", headers=self.headers).json()
        self.assertEqual(len(saved["questions"]), 1000)
        self.assertEqual(saved["questions"][999]["rubric"][0],
                         {"code": "B1", "description": "Đúng kết quả", "points": "0.5", "required": True})

    def test_duplicate_rubric_codes_are_rejected(self):
        item = {"code": "B1", "description": "x", "points": "1"}
        response = self.client.post("/question-sets", json={"title": "x", "questions": [
            {"prompt_md": "a", "max_score": "1", "rubric": [item, item]}]}, headers=self.headers)
        self.assertEqual(response.status_code, 422)

    def test_prepare_and_extract_without_ai(self):
        with patch.dict(os.environ, NO_AI):
            self.assertEqual(self.client.get("/imports/ai", headers=self.headers).json()["enabled"], False)
            prepared = self.client.post("/imports/prepare?filename=de.txt&kind=questions",
                                        content="Câu 1 (1 điểm). Tính 1 + 1\nĐáp án: 2".encode(), headers=self.headers)
            self.assertEqual(prepared.status_code, 200, prepared.text)
            block = prepared.json()["blocks"][0]
            extracted = self.client.post("/imports/extract", json={"parts": [
                {"number": block["number"], "question": block["text"]}]}, headers=self.headers)
        self.assertEqual(extracted.status_code, 200, extracted.text)
        self.assertEqual(extracted.json()["questions"][0]["answer_key"], "2")

    def test_busy_ai_returns_retry_after(self):
        with patch.dict(os.environ, AI_ENV), patch("apps.api.ai_import.call_gemini", side_effect=ai_import.AIBusy(25)):
            response = self.client.post("/imports/extract", json={"parts": [{"question": "Câu 1. x"}]}, headers=self.headers)
        self.assertEqual((response.status_code, response.headers["retry-after"]), (429, "25"))
