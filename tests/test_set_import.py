import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import insert, update

from apps.api import ai_import, set_import, study_notes
from apps.api.assignment_schema import assignments
from apps.api.catalog_schema import classes, question_sets
from apps.api.database import database_engine
from apps.api.main import app


NO_AI = {"IMPORT_AI": "", "GEMINI_API_KEY": ""}
QUESTIONS = "ĐỀ KIỂM TRA CHƯƠNG 1\nCâu 1 (2 điểm). Giải x + 1 = 2\nCâu 2 (1 điểm). Tính 2 + 3".encode()
RUBRIC = "Câu 1\n- Chuyển vế được x = 2 − 1 … 1đ\n- Kết luận x = 1 … 1đ\nCâu 2. 5".encode()


class SetImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.url = f"sqlite:///{Path(directory.name) / 'test.sqlite3'}"
        env = patch.dict(os.environ, {"DATABASE_URL": cls.url, **NO_AI})
        env.start()
        cls.addClassCleanup(env.stop)
        cls.addClassCleanup(database_engine(cls.url).dispose)
        command.upgrade(Config("apps/api/alembic.ini"), "head")

    def setUp(self):
        self.client = TestClient(app)
        self.user = {"id": str(uuid4()), "app_metadata": {"math_role": "teacher"}}
        self.student = {"id": str(uuid4()), "app_metadata": {"math_role": "student"}}
        self.outsider = {"id": str(uuid4()), "app_metadata": {"math_role": "student"}}
        auth = patch("apps.api.auth.fetch_auth_user", side_effect=lambda token: {
            "teacher": self.user, "other": {"id": str(uuid4()), "app_metadata": {"math_role": "teacher"}},
            "student": self.student, "outsider": self.outsider,
        }[token])
        auth.start()
        self.addCleanup(auth.stop)
        # Chạy phân tích ngay trong yêu cầu (sau khi ghi xong) thay vì trên luồng nền.
        sync = patch("apps.api.set_import.enqueue", side_effect=set_import.run)
        sync.start()
        self.addCleanup(sync.stop)

    def call(self, method, path, status=200, actor="teacher", **kwargs):
        response = self.client.request(method, path, headers={"Authorization": f"Bearer {actor}"}, **kwargs)
        self.assertEqual(response.status_code, status, response.text)
        return response.json() if response.content and response.headers.get("content-type", "").startswith("application/json") else response

    def upload(self, set_id, kind, content, filename, status=204, actor="teacher"):
        return self.call("PUT", f"/question-sets/{set_id}/sources/{kind}?filename={filename}", status, actor, content=content)

    def test_saved_at_once_then_read_in_background_with_rubric(self):
        created = self.call("POST", "/question-sets/imports", 201, json={"title": "", "description": ""})
        self.upload(created["id"], "questions", QUESTIONS, "de.txt")
        self.upload(created["id"], "rubric", RUBRIC, "barem.txt")
        self.assertNotIn(created["id"], [row["id"] for row in self.call("GET", "/question-sets")])  # nháp: ẩn
        self.assertEqual(self.call("POST", f"/question-sets/{created['id']}/analyse", 202)["status"], "processing")

        listed = next(row for row in self.call("GET", "/question-sets") if row["id"] == created["id"])
        self.assertEqual((listed["status"], listed["question_count"]), ("ready", 2))
        self.assertEqual(listed["title"], "ĐỀ KIỂM TRA CHƯƠNG 1")  # để trống tên: lấy tên trong tệp
        detail = self.call("GET", f"/question-sets/{created['id']}")
        first, second = detail["questions"]
        self.assertEqual([item["points"] for item in first["rubric"]], ["1", "1"])
        self.assertEqual(second["rubric"][0]["description"], "Ra đúng kết quả: 5")
        self.assertTrue(any("chưa có barem chi tiết" in warning for warning in listed["import_warnings"]))
        original = self.call("GET", f"/question-sets/{created['id']}/sources/rubric")
        self.assertEqual(original.content, RUBRIC)

        # Phân tích lại thay câu cũ, không nhân đôi.
        self.call("POST", f"/question-sets/{created['id']}/analyse", 202)
        self.assertEqual(len(self.call("GET", f"/question-sets/{created['id']}")["questions"]), 2)

    def test_teacher_title_is_kept_and_other_teachers_are_refused(self):
        created = self.call("POST", "/question-sets/imports", 201, json={"title": "Ôn tập HK1"})
        self.upload(created["id"], "questions", QUESTIONS, "de.txt", status=404, actor="other")
        self.call("POST", f"/question-sets/{created['id']}/analyse", 422)  # chưa có tệp đề
        self.upload(created["id"], "questions", QUESTIONS, "de.txt")
        self.call("POST", f"/question-sets/{created['id']}/analyse", 404, actor="other")
        self.call("POST", f"/question-sets/{created['id']}/analyse", 202)
        detail = self.call("GET", f"/question-sets/{created['id']}")
        self.assertEqual((detail["title"], detail["status"]), ("Ôn tập HK1", "ready"))

    def test_unreadable_file_and_busy_ai_fail_with_a_message(self):
        created = self.call("POST", "/question-sets/imports", 201, json={"title": "Hỏng"})
        self.upload(created["id"], "questions", b"\x00\x01", "de.bin")
        self.call("POST", f"/question-sets/{created['id']}/analyse", 202)
        detail = self.call("GET", f"/question-sets/{created['id']}")
        self.assertEqual(detail["status"], "failed")
        self.assertTrue(detail["import_error"])

        self.upload(created["id"], "questions", QUESTIONS, "de.txt")
        with patch("apps.api.set_import.busy_wait", side_effect=ai_import.AIBusy(30)):
            self.call("POST", f"/question-sets/{created['id']}/analyse", 202)
        self.assertEqual(self.call("GET", f"/question-sets/{created['id']}")["import_error"], set_import.BUSY_MESSAGE)

    def test_interrupted_run_resumes_only_after_its_lease(self):
        created = self.call("POST", "/question-sets/imports", 201, json={"title": "Dở dang"})
        self.upload(created["id"], "questions", QUESTIONS, "de.txt")
        engine = database_engine(self.url)
        set_id = UUID(created["id"])
        future = datetime.now(timezone.utc) + timedelta(minutes=5)
        with engine.begin() as db:
            db.execute(update(question_sets).where(question_sets.c.id == set_id).values(
                status="processing", import_attempts=1, import_lease_until=future))
        self.call("GET", "/question-sets")  # lease còn hạn: không chạy chồng
        self.assertEqual(self.call("GET", f"/question-sets/{created['id']}")["status"], "processing")
        with engine.begin() as db:
            db.execute(update(question_sets).where(question_sets.c.id == set_id).values(
                import_lease_until=datetime.now(timezone.utc) - timedelta(minutes=1)))
        self.call("GET", "/question-sets")
        self.assertEqual(self.call("GET", f"/question-sets/{created['id']}")["status"], "ready")

    def test_answer_table_before_numbered_rubric_is_shared_without_losing_pairing(self):
        questions = "Câu 1. Chọn A hoặc B\nCâu 9 (1 điểm). Giải x + 1 = 2".encode()
        rubric = "I. TRẮC NGHIỆM\nCâu | 1\nĐáp án | B\nCâu 9. Chuyển vế x = 1 … 1đ".encode()
        seen = []

        def fake_extract(parts, catalog, shared=""):
            seen.append((parts, shared))
            return {"questions": [], "warnings": [], "generated_rubrics": 0, "engine": "ai", "model": "m"}

        env = {"IMPORT_AI": "gemini", "GEMINI_API_KEY": "k", "IMPORT_AI_MODEL": "m"}
        with patch.dict(os.environ, env), patch("apps.api.ai_import.extract", side_effect=fake_extract):
            with self.assertRaises(Exception):  # AI giả không trả câu nào
                set_import.analyse({"questions": ("de.txt", questions), "rubric": ("barem.txt", rubric)}, [])
        parts, shared = seen[0]
        self.assertIn("Đáp án | B", shared)
        self.assertEqual([part["rubric"] for part in parts], ["", "Câu 9. Chuyển vế x = 1 … 1đ"])

    def test_bold_question_heads_from_ocr_are_split(self):
        from apps.api.document_import import ocr_images
        from PIL import Image

        class Reply:
            status_code, is_success = 200, True

            def json(self):
                return {"candidates": [{"content": {"parts": [{"text": "**Câu 1.** Tính 1+1\n**Câu 2.** Tính 2+2"}]}}]}

        with patch.dict(os.environ, {"IMPORT_AI": "gemini", "GEMINI_API_KEY": "k"}), \
                patch("apps.api.document_import.httpx.post", return_value=Reply()):
            text = ocr_images([Image.new("RGB", (20, 20), "white")])
        self.assertEqual(text, "Câu 1. Tính 1+1\nCâu 2. Tính 2+2")

    def ready_set(self):
        created = self.call("POST", "/question-sets/imports", 201, json={"title": "Đề ôn", "description": ""})
        self.upload(created["id"], "questions", QUESTIONS, "de.txt")
        self.upload(created["id"], "rubric", RUBRIC, "barem.txt")
        self.call("POST", f"/question-sets/{created['id']}/analyse", 202)
        return created["id"]

    def test_study_notes_are_prepared_per_question(self):
        set_id = self.ready_set()
        replies = [{"index": 1, "formulas": [{"name": "Chuyển vế", "latex": "$a + b = c \\Rightarrow a = c - b$",
                                             "note": "Đổi dấu khi chuyển"}],
                    "concepts": ["Phương trình bậc nhất"], "mistakes": ["Quên đổi dấu"], "advanced": "Giải ax + b = 0"},
                   {"index": 2, "formulas": [], "concepts": [], "mistakes": [], "advanced": ""},  # rỗng: bỏ qua
                   {"index": 9, "concepts": ["ngoài phạm vi"]}]
        with patch.dict(os.environ, {"IMPORT_AI": "gemini", "GEMINI_API_KEY": "key"}), \
                patch("apps.api.study_notes.call", return_value=replies) as call, \
                patch("apps.api.set_import.enqueue_notes", side_effect=set_import.prepare_notes):
            self.assertEqual(self.call("POST", f"/question-sets/{set_id}/notes", 202)["notes_status"], "pending")
        self.assertEqual(len(call.call_args.args[1]), 2)
        detail = self.call("GET", f"/question-sets/{set_id}")
        self.assertEqual(detail["notes_status"], "ready")
        first, second = detail["questions"]
        self.assertEqual(first["study_notes"]["formulas"][0]["latex"], "a + b = c \\Rightarrow a = c - b")
        self.assertEqual(first["study_notes"]["mistakes"], ["Quên đổi dấu"])
        self.assertIsNone(second["study_notes"])

    def test_notes_need_ai_and_busy_ai_marks_failed(self):
        set_id = self.ready_set()
        self.call("POST", f"/question-sets/{set_id}/notes", 409)  # máy chủ chưa bật AI
        with patch.dict(os.environ, {"IMPORT_AI": "gemini", "GEMINI_API_KEY": "key"}), \
                patch("apps.api.study_notes.call", side_effect=ai_import.AIUnavailable("hỏng")), \
                patch("apps.api.set_import.enqueue_notes", side_effect=set_import.prepare_notes):
            self.call("POST", f"/question-sets/{set_id}/notes", 202)
        self.assertEqual(self.call("GET", f"/question-sets/{set_id}")["notes_status"], "failed")
        self.assertEqual(study_notes.clean({"formulas": [{"latex": " "}], "concepts": [""]}), None)

    def test_publishing_an_assignment_prepares_missing_study_notes(self):
        set_id = self.ready_set()
        question_id = self.call("GET", f"/question-sets/{set_id}")["questions"][0]["id"]
        room = self.call("POST", "/classes", 201, json={"name": "9B", "school_year": "2026-2027"})
        assignment = self.call("POST", "/assignments", 201, json={
            "class_id": room["id"], "title": "Bài 2", "open_at": "2020-01-01T00:00:00Z",
            "due_at": "2099-01-01T00:00:00Z", "pass_score": "1",
            "questions": [{"question_id": question_id, "items": [{"code": "A", "description": "Đúng", "points": "2"}]}],
        })
        with patch.dict(os.environ, {"IMPORT_AI": "gemini", "GEMINI_API_KEY": "key"}), \
                patch("apps.api.set_import.enqueue_notes") as enqueue:
            self.call("POST", f"/assignments/{assignment['id']}/publish", json={"expected_revision": 1})
        enqueue.assert_called_once_with(UUID(set_id))

    def test_serverless_mode_defers_notes_to_the_jobs_endpoint(self):
        set_id = self.ready_set()
        question_id = self.call("GET", f"/question-sets/{set_id}")["questions"][0]["id"]
        room = self.call("POST", "/classes", 201, json={"name": "9C", "school_year": "2026-2027"})
        assignment = self.call("POST", "/assignments", 201, json={
            "class_id": room["id"], "title": "Bài 3", "open_at": "2020-01-01T00:00:00Z",
            "due_at": "2099-01-01T00:00:00Z", "pass_score": "1",
            "questions": [{"question_id": question_id, "items": [{"code": "A", "description": "Đúng", "points": "2"}]}],
        })
        replies = [{"index": 1, "concepts": ["Phương trình bậc nhất"]}, {"index": 2, "concepts": ["Phép cộng"]}]
        with patch.dict(os.environ, {"IMPORT_AI": "gemini", "GEMINI_API_KEY": "key", "JOBS_INLINE": "1",
                                     "JOBS_SECRET": "s" * 32}),                 patch("apps.api.study_notes.call", return_value=replies) as call:
            self.call("POST", f"/assignments/{assignment['id']}/publish", json={"expected_revision": 1})
            call.assert_not_called()  # yêu cầu giao bài không phải chờ AI
            self.assertEqual(self.call("GET", f"/question-sets/{set_id}")["notes_status"], "pending")
            self.assertEqual(self.client.post("/jobs/kick").status_code, 401)  # chưa đăng nhập
            self.assertEqual(self.client.post("/jobs/run", headers={"Authorization": "Bearer sai"}).status_code, 401)
            done = self.client.post("/jobs/run", headers={"Authorization": f"Bearer {'s' * 32}"}).json()
            self.assertEqual(done["notes"], 1)
            self.assertEqual(self.call("POST", "/jobs/kick", actor="student")["notes"], 0)
        self.assertEqual(self.call("GET", f"/question-sets/{set_id}")["notes_status"], "ready")

    def test_teacher_edits_and_deletes_sets_topics_classes_assignments_and_resources(self):
        set_id = self.ready_set()
        question_id = self.call("GET", f"/question-sets/{set_id}")["questions"][0]["id"]
        # Chủ đề: sửa, xoá (câu hỏi đang gắn được bỏ gắn).
        topic = self.call("POST", "/topics", 201, json={"name": "Phương trình", "grade_level": 9, "slug": "phuong-trinh"})
        renamed = self.call("PUT", f"/topics/{topic['id']}", json={"name": "Phương trình bậc nhất", "grade_level": 9,
                                                                   "slug": "pt-bac-nhat"})
        self.assertEqual(renamed["slug"], "pt-bac-nhat")
        self.call("PUT", f"/topics/{topic['id']}", 422, json={"name": "A", "grade_level": 9, "slug": "a",
                                                              "parent_id": topic["id"]})
        # Lớp: đổi tên, năm học.
        room = self.call("POST", "/classes", 201, json={"name": "9D", "school_year": "2026-2027"})
        changed = self.call("PATCH", f"/classes/{room['id']}", json={"name": "9D1", "school_year": "2027-2028"})
        self.assertEqual((changed["name"], changed["school_year"]), ("9D1", "2027-2028"))
        self.call("PATCH", f"/classes/{room['id']}", 422, json={"school_year": "2027-2029"})
        resource = self.call("POST", "/learning-resources", 201, json={
            "class_id": room["id"], "topic_id": topic["id"], "title": "Bài giảng", "url": "https://example.com/a"})
        self.call("DELETE", f"/topics/{topic['id']}", 409)  # còn tài liệu
        edited = self.call("PUT", f"/learning-resources/{resource['id']}", json={
            "class_id": room["id"], "topic_id": topic["id"], "title": "Bài giảng mới", "url": "https://example.com/b"})
        self.assertEqual(edited["title"], "Bài giảng mới")
        self.call("DELETE", f"/learning-resources/{resource['id']}", 404, actor="other")  # không phải của mình
        self.call("DELETE", f"/learning-resources/{resource['id']}", 204)
        self.call("DELETE", f"/topics/{topic['id']}", 204)
        self.assertNotIn(topic["id"], [item["id"] for item in self.call("GET", "/topics")])
        # Bài giao: phát hành rồi đổi hạn nộp; lớp và bộ đề còn bài giao thì chưa xoá được.
        assignment = self.call("POST", "/assignments", 201, json={
            "class_id": room["id"], "title": "Bài 4", "open_at": "2020-01-01T00:00:00Z",
            "due_at": "2099-01-01T00:00:00Z", "pass_score": "1",
            "questions": [{"question_id": question_id, "items": [{"code": "A", "description": "Đúng", "points": "2"}]}],
        })
        self.call("POST", f"/assignments/{assignment['id']}/publish", json={"expected_revision": 1})
        revised = self.call("POST", f"/assignments/{assignment['id']}/rubric/versions", json={
            "expected_revision": 1, "pass_score": "1", "title": "Bài 4 (gia hạn)", "due_at": "2099-06-01T00:00:00Z",
            "questions": [{"question_id": question_id, "items": [{"code": "A", "description": "Đúng", "points": "2"}]}],
        })
        self.assertEqual(revised["draft"]["title"], "Bài 4 (gia hạn)")
        self.assertTrue(revised["draft"]["due_at"].startswith("2099-06-01"))
        self.call("POST", f"/assignments/{assignment['id']}/rubric/versions", 422, json={
            "expected_revision": 2, "pass_score": "1", "open_at": "2099-07-01T00:00:00Z",
            "questions": [{"question_id": question_id, "items": [{"code": "A", "description": "Đúng", "points": "2"}]}],
        })
        self.call("DELETE", f"/classes/{room['id']}", 409)
        self.call("DELETE", f"/question-sets/{set_id}", 409)
        self.call("DELETE", f"/assignments/{assignment['id']}", 404, actor="other")
        self.call("DELETE", f"/assignments/{assignment['id']}", 204)
        self.call("DELETE", f"/classes/{room['id']}", 204)
        self.call("DELETE", f"/question-sets/{set_id}", 404, actor="other")
        self.call("DELETE", f"/question-sets/{set_id}", 204)
        self.call("GET", f"/question-sets/{set_id}", 404)

    def test_teacher_edits_reorders_adds_and_removes_questions(self):
        set_id = self.ready_set()
        first, second = self.call("GET", f"/question-sets/{set_id}")["questions"]
        rubric = [{"code": "B1", "description": "Ra $x = 1$", "points": "2", "required": True}]
        edited = self.call("PUT", f"/question-sets/{set_id}", json={
            "title": "Đề ôn cuối kỳ I", "description": "Toán 9",
            "questions": [
                {"id": second["id"], "prompt_md": second["prompt_md"], "answer_key": "5", "max_score": "1",
                 "rubric": second["rubric"]},
                {"id": first["id"], "prompt_md": "Giải $x + 1 = 2$", "answer_key": "x = 1", "max_score": "2",
                 "rubric": rubric},
                {"prompt_md": "Câu mới: tính $3 \\cdot 4$", "answer_key": "12", "max_score": "1", "rubric": []},
            ],
        })
        self.assertEqual((edited["title"], edited["description"]), ("Đề ôn cuối kỳ I", "Toán 9"))
        self.assertEqual([item["position"] for item in edited["questions"]], [1, 2, 3])
        self.assertEqual([item["id"] for item in edited["questions"][:2]], [second["id"], first["id"]])
        self.assertEqual(edited["questions"][1]["rubric"][0]["description"], "Ra $x = 1$")
        self.assertEqual(edited["questions"][2]["answer_key"], "12")

        # Bỏ một câu (không dùng trong bài giao): được xoá.
        kept = edited["questions"][:2]
        after = self.call("PUT", f"/question-sets/{set_id}", json={
            "title": "Đề ôn cuối kỳ I", "description": "",
            "questions": [{key: item[key] for key in ("id", "prompt_md", "answer_key", "max_score", "rubric")}
                          for item in kept],
        })
        self.assertEqual(len(after["questions"]), 2)
        self.call("PUT", f"/question-sets/{set_id}", 422, json={"title": "X", "questions": [
            {"id": str(uuid4()), "prompt_md": "a", "max_score": "1"}]})
        self.call("PUT", f"/question-sets/{set_id}", 404, actor="other", json={"title": "X", "questions": [
            {"prompt_md": "a", "max_score": "1"}]})

        # Câu đang dùng trong bài giao thì không xoá được.
        room = self.call("POST", "/classes", 201, json={"name": "9C", "school_year": "2026-2027"})
        self.call("POST", "/assignments", 201, json={
            "class_id": room["id"], "title": "Bài 3", "open_at": "2020-01-01T00:00:00Z",
            "due_at": "2099-01-01T00:00:00Z", "pass_score": "1",
            "questions": [{"question_id": kept[1]["id"], "items": [{"code": "A", "description": "Đúng", "points": "2"}]}],
        })
        failure = self.call("PUT", f"/question-sets/{set_id}", 409, json={"title": "X", "questions": [
            {key: kept[0][key] for key in ("id", "prompt_md", "answer_key", "max_score", "rubric")}]})
        self.assertIn("Câu 2", failure["detail"])

    def test_original_files_are_viewable_inline(self):
        set_id = self.ready_set()
        self.upload(set_id, "questions", b"%PDF-1.4 de", "de.pdf")
        viewed = self.call("GET", f"/question-sets/{set_id}/sources/questions/view")
        self.assertEqual((viewed.content, viewed.headers["content-type"]), (b"%PDF-1.4 de", "application/pdf"))
        self.assertEqual(viewed.headers["content-disposition"], "inline")
        self.call("GET", f"/question-sets/{set_id}/sources/rubric/view", 415)  # barem.txt: tải về, không xem trực tiếp
        self.call("GET", f"/question-sets/{set_id}/sources/questions/view", 404, actor="other")

    def test_set_in_use_is_not_reanalysed(self):
        set_id = self.ready_set()
        question_id = self.call("GET", f"/question-sets/{set_id}")["questions"][0]["id"]
        class_id = uuid4()
        with database_engine(self.url).begin() as db:
            db.execute(insert(classes).values(id=class_id, teacher_id=UUID(self.user["id"]), name="9A",
                                              school_year="2026-2027", join_code=uuid4().hex[:12]))
            db.execute(insert(assignments).values(id=uuid4(), class_id=class_id, revision=1, published_version=1,
                                                  draft={"questions": [{"question_id": question_id}]}))
        failure = self.call("POST", f"/question-sets/{set_id}/analyse", 409)
        self.assertIn("đã được giao", failure["detail"])

    def test_leftovers_of_the_original_file_are_removed_from_prompts(self):
        self.assertEqual(set_import.clean_prompt(
            "Câu 13. (0,5 điểm). Cho $x \\ge 9$. Tìm GTLN.\n\nThuvienhoclieu.com\nTrang 2"), "Cho $x \\ge 9$. Tìm GTLN.")
        self.assertEqual(set_import.clean_prompt("Câu 12. (3,0 điểm).\n1) Máy bay\nTrang 1/3\n2) Đường tròn"),
                         "1) Máy bay\n2) Đường tròn")
        self.assertEqual(set_import.clean_prompt("Tính 2 + 3"), "Tính 2 + 3")

    def test_student_sees_the_original_question_file_but_never_the_rubric(self):
        set_id = self.ready_set()
        pdf = b"%PDF-1.4 de goc"
        self.upload(set_id, "questions", pdf, "de.pdf")
        self.upload(set_id, "rubric", b"%PDF-1.4 barem", "barem.pdf")
        question_id = self.call("GET", f"/question-sets/{set_id}")["questions"][0]["id"]
        room = self.call("POST", "/classes", 201, json={"name": "9A", "school_year": "2026-2027"})
        self.call("POST", "/classes/join", actor="student", json={"code": room["join_code"]})
        assignment = self.call("POST", "/assignments", 201, json={
            "class_id": room["id"], "title": "Bài 1", "open_at": "2020-01-01T00:00:00Z",
            "due_at": "2099-01-01T00:00:00Z", "pass_score": "1",
            "questions": [{"question_id": question_id, "items": [{"code": "A", "description": "Đúng", "points": "2"}]}],
        })
        self.call("POST", f"/assignments/{assignment['id']}/publish", json={"expected_revision": 1})

        listed = self.call("GET", "/assignments", actor="student")
        self.assertTrue(listed[0]["has_source"])
        source = self.call("GET", f"/assignments/{assignment['id']}/source", actor="student")
        self.assertEqual((source.content, source.headers["content-type"]), (pdf, "application/pdf"))
        self.assertEqual(self.call("GET", f"/assignments/{assignment['id']}/source").content, pdf)  # giáo viên
        self.call("GET", f"/assignments/{assignment['id']}/source", 404, actor="outsider")

        self.upload(set_id, "questions", b"Cau 1", "de.txt")  # tệp chữ thường: không có bản xem
        self.assertFalse(self.call("GET", f"/assignments/{assignment['id']}", actor="student")["has_source"])
        self.call("GET", f"/assignments/{assignment['id']}/source", 404, actor="student")

    def test_pairing_and_chunking(self):
        blocks = [{"number": 1, "text": "a"}, {"number": 2, "text": "b"}]
        by_number = set_import.pairing(blocks, [{"number": 2, "text": "B"}, {"number": 1, "text": "A"}])
        self.assertEqual([by_number(0), by_number(1)], ["A", "B"])
        by_order = set_import.pairing(blocks, [{"number": 1, "text": "x"}, {"number": 1, "text": "y"}])
        self.assertEqual([by_order(0), by_order(1)], ["x", "y"])
        parts = [{"number": index, "question": "q" * 5000, "rubric": ""} for index in range(7)]
        self.assertEqual([len(group) for group in set_import.chunk(parts)], [1, 1, 1, 1, 1, 1, 1])
        small = [{"number": index, "question": "q", "rubric": ""} for index in range(12)]
        self.assertEqual([len(group) for group in set_import.chunk(small)], [5, 5, 2])


if __name__ == "__main__":
    unittest.main()
