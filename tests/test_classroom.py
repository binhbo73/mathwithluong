import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import insert, select

from apps.api import supabase_admin as admin
from apps.api.assignment_schema import versions
from apps.api.database import database_engine
from apps.api.grading_schema import grading_runs
from apps.api.main import app
from apps.api.review_schema import review_actions
from apps.api.submission_schema import submissions

NOW = datetime.now(timezone.utc)


class FakeAdmin:
    """Thay Supabase Admin API: giữ tài khoản trong bộ nhớ."""

    def __init__(self):
        self.users: dict[str, dict] = {}
        self.unavailable = False

    def create_student(self, username, password, full_name):
        if self.unavailable:
            raise admin.AdminUnavailable("Dịch vụ tài khoản tạm thời gián đoạn")
        if any(user["username"] == username for user in self.users.values()):
            raise admin.AdminRejected("Tên đăng nhập đã có người dùng")
        user_id = uuid4()
        self.users[str(user_id)] = {"username": username, "password": password, "name": full_name, "locked": False}
        return user_id

    def set_password(self, user_id, password):
        self.users[str(user_id)]["password"] = password

    def set_locked(self, user_id, locked):
        self.users[str(user_id)]["locked"] = locked

    def delete_student(self, user_id):
        del self.users[str(user_id)]


class Helpers(unittest.TestCase):
    def test_usernames_and_passwords(self):
        self.assertEqual(admin.suggest_username("Nguyễn Văn An"), "an.nguyen")
        self.assertEqual(admin.suggest_username("  Đặng   Thị Đào "), "dao.dang")
        self.assertEqual(admin.suggest_username("Lê"), "le.hs")
        self.assertEqual(admin.suggest_username("!!!"), "hocsinh")
        password = admin.new_password()
        self.assertEqual(len(password), 10)
        self.assertFalse(set(password) & set("0o1li"))
        with patch.dict(os.environ, {"STUDENT_EMAIL_DOMAIN": ""}):
            self.assertEqual(admin.email_for("an.nguyen"), "an.nguyen@hocsinh.invalid")
            self.assertEqual(admin.username_of("an.nguyen@hocsinh.invalid"), "an.nguyen")
            self.assertIsNone(admin.username_of("an@gmail.com"))

    def test_admin_requests_use_the_secret_key_and_map_errors(self):
        sent = []

        def reply(status, body):
            def handler(method, url, **options):
                sent.append((method, url, options))
                return httpx.Response(status, json=body, request=httpx.Request(method, url))
            return handler

        env = {"SUPABASE_URL": "https://demo.supabase.co/", "SUPABASE_SECRET_KEY": "sb_secret_x", "STUDENT_EMAIL_DOMAIN": ""}
        with patch.dict(os.environ, env):
            user_id = uuid4()
            with patch.object(admin.httpx, "request", side_effect=reply(200, {"id": str(user_id)})):
                self.assertEqual(admin.create_student("an.nguyen", "abcdefghjk", "Nguyễn Văn An"), user_id)
            method, url, options = sent[-1]
            self.assertEqual((method, url), ("POST", "https://demo.supabase.co/auth/v1/admin/users"))
            self.assertEqual(options["headers"]["apikey"], "sb_secret_x")
            self.assertEqual(options["json"]["email"], "an.nguyen@hocsinh.invalid")
            self.assertEqual(options["json"]["app_metadata"], {"math_role": "student"})
            self.assertTrue(options["json"]["email_confirm"])
            with patch.object(admin.httpx, "request", side_effect=reply(422, {"error_code": "email_exists", "msg": "x"})), \
                    self.assertRaisesRegex(admin.AdminRejected, "đã có"):
                admin.create_student("an.nguyen", "abcdefghjk", "An")
            with patch.object(admin.httpx, "request", side_effect=reply(403, {})), self.assertRaises(admin.AdminUnavailable):
                admin.set_locked(user_id, True)
            with patch.object(admin.httpx, "request", side_effect=reply(200, {})):
                admin.set_locked(user_id, True)
            self.assertEqual(sent[-1][2]["json"], {"ban_duration": "876000h"})
        with patch.dict(os.environ, {"SUPABASE_SECRET_KEY": ""}), self.assertRaises(admin.AdminUnavailable):
            admin.set_password(user_id, "x")


class ClassroomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.url = os.getenv("CATALOG_TEST_DATABASE_URL") or f"sqlite:///{Path(directory.name) / 'test.sqlite3'}"
        env = patch.dict(os.environ, {"DATABASE_URL": cls.url, "SUPABASE_URL": "https://demo.supabase.co",
                                      "SUPABASE_SECRET_KEY": "sb_secret_x"})
        env.start()
        cls.addClassCleanup(env.stop)
        cls.addClassCleanup(database_engine(cls.url).dispose)
        command.upgrade(Config("apps/api/alembic.ini"), "head")

    def setUp(self):
        self.client = TestClient(app)
        self.users = {name: {"id": str(uuid4()), "app_metadata": {"math_role": role}} for name, role in (
            ("teacher", "teacher"), ("other", "teacher"), ("an", "student"), ("binh", "student"), ("chi", "student"),
        )}
        self.users["binh"]["user_metadata"] = {"full_name": "Trần Bình"}
        auth = patch("apps.api.auth.fetch_auth_user", side_effect=lambda token: self.users[token])
        auth.start()
        self.addCleanup(auth.stop)
        self.fake = FakeAdmin()
        for name in ("create_student", "set_password", "set_locked", "delete_student"):
            mock = patch.object(admin, name, side_effect=getattr(self.fake, name))
            mock.start()
            self.addCleanup(mock.stop)
        self.room = self.api("POST", "/classes", {"name": "Toán 9A", "school_year": "2026-2027"}, status=201)
        self.base = f"/classes/{self.room['id']}"
        bank = self.api("POST", "/question-sets", {"title": "Ôn tập", "questions": [
            {"prompt_md": "Giải x+2=3", "answer_key": "x=1", "max_score": "10"},
        ]}, status=201)
        self.question_id = bank["questions"][0]["id"]

    def api(self, method, path, data=None, *, actor="teacher", status=200, **params):
        response = self.client.request(method, path, json=data, params=params, headers={"Authorization": f"Bearer {actor}"})
        self.assertEqual(response.status_code, status, response.text)
        return response.json() if response.content else None

    def join(self, actor, full_name=None):
        body = {"code": self.room["join_code"], **({"full_name": full_name} if full_name else {})}
        return self.api("POST", "/classes/join", body, actor=actor)

    def test_teacher_creates_and_manages_student_accounts(self):
        created = self.api("POST", f"{self.base}/students", {"students": [
            {"full_name": "Nguyễn  Văn An"}, {"full_name": "Nguyễn Văn An"}, {"full_name": "Lê Chi", "username": "Chi.Le"},
        ]}, status=201)
        self.assertEqual(created["failed"], [])
        self.assertEqual([item["username"] for item in created["created"]], ["an.nguyen", "an.nguyen2", "chi.le"])
        self.assertEqual(created["created"][0]["full_name"], "Nguyễn Văn An")
        self.assertTrue(all(len(item["password"]) == 10 for item in created["created"]))
        account = self.fake.users[created["created"][2]["user_id"]]
        self.assertEqual((account["username"], account["password"]), ("chi.le", created["created"][2]["password"]))

        again = self.api("POST", f"{self.base}/students", {"students": [
            {"full_name": "Lê Chi", "username": "chi.le"}, {"full_name": "Nguyễn Văn An"},
        ]}, status=201)
        self.assertEqual(again["failed"][0]["error"], "Tên đăng nhập đã có người dùng")
        self.assertEqual(again["created"][0]["username"], "an.nguyen3")
        self.api("POST", f"{self.base}/students", {"students": [{"full_name": "A", "username": "x"}]}, status=422)
        self.api("POST", f"{self.base}/students", {"students": [
            {"full_name": "A", "username": "abc"}, {"full_name": "B", "username": "ABC"}]}, status=422)
        self.api("POST", f"{self.base}/students", {"students": [{"full_name": "Lạ"}]}, actor="other", status=404)

        self.join("binh")
        students = self.api("GET", f"{self.base}/students")
        self.assertEqual([item["full_name"] for item in students],
                         ["Nguyễn Văn An"] * 3 + ["Trần Bình", "Lê Chi"])
        binh = next(item for item in students if item["full_name"] == "Trần Bình")
        self.assertFalse(binh["managed"])
        self.assertIsNone(binh["username"])

        an = created["created"][0]["user_id"]
        renamed = self.api("PATCH", f"{self.base}/students/{an}", {"full_name": "Nguyễn Văn Ân"})
        self.assertEqual(renamed["full_name"], "Nguyễn Văn Ân")
        reset = self.api("POST", f"{self.base}/students/{an}/password")
        self.assertEqual(self.fake.users[an]["password"], reset["password"])
        self.assertNotEqual(reset["password"], created["created"][0]["password"])
        self.assertEqual(self.api("POST", f"{self.base}/students/{an}/lock", {"locked": True}), {"user_id": an, "active": False})
        self.assertTrue(self.fake.users[an]["locked"])
        self.api("POST", f"{self.base}/students/{an}/lock", {"locked": False})
        self.assertFalse(self.fake.users[an]["locked"])
        # Tài khoản học sinh tự đăng ký: giáo viên đổi được tên nhưng không đổi mật khẩu, khoá hay xoá.
        self.api("POST", f"{self.base}/students/{binh['user_id']}/password", status=403)
        self.api("POST", f"{self.base}/students/{binh['user_id']}/lock", {"locked": True}, status=403)
        self.api("DELETE", f"{self.base}/students/{binh['user_id']}", delete_account=True, status=403)
        self.api("PATCH", f"{self.base}/students/{binh['user_id']}", {"full_name": "Trần Thanh Bình"})
        self.api("POST", f"{self.base}/students/{an}/password", actor="other", status=404)

        self.api("DELETE", f"{self.base}/students/{an}", delete_account=True, status=204)
        self.assertNotIn(an, self.fake.users)
        self.api("DELETE", f"{self.base}/students/{binh['user_id']}", status=204)
        remaining = {item["full_name"] for item in self.api("GET", f"{self.base}/students")}
        self.assertEqual(remaining, {"Nguyễn Văn An", "Lê Chi"})
        self.api("GET", f"{self.base}/students", actor="binh", status=403)

    def test_account_service_outage_is_reported(self):
        self.fake.unavailable = True
        self.api("POST", f"{self.base}/students", {"students": [{"full_name": "Nguyễn An"}]}, status=503)
        with patch.dict(os.environ, {"SUPABASE_SECRET_KEY": ""}):
            self.api("POST", f"{self.base}/students", {"students": [{"full_name": "Nguyễn An"}]}, status=503)

    def test_students_name_themselves_unless_the_teacher_did(self):
        self.join("an", "Phạm   An")
        self.assertEqual(self.api("GET", "/me/profile", actor="an")["full_name"], "Phạm An")
        self.api("PUT", "/me/profile", {"full_name": "Phạm Minh An"}, actor="an")
        self.join("binh")
        self.assertEqual(self.api("GET", "/me/profile", actor="binh")["full_name"], "Trần Bình")
        self.join("an")  # Vào lại không có tên: giữ tên cũ.
        names = {item["full_name"] for item in self.api("GET", f"{self.base}/students")}
        self.assertEqual(names, {"Phạm Minh An", "Trần Bình"})
        self.api("PUT", "/me/profile", {"full_name": "Thầy"}, status=403)

        created = self.api("POST", f"{self.base}/students", {"students": [{"full_name": "Võ Châu"}]}, status=201)["created"][0]
        self.users["managed"] = {"id": created["user_id"], "app_metadata": {"math_role": "student"}}
        self.assertTrue(self.api("GET", "/me/profile", actor="managed")["managed"])
        self.api("PUT", "/me/profile", {"full_name": "Tên khác"}, actor="managed", status=403)

    # ------------------------------------------------------------ bảng xếp hạng

    def assignment(self, title, open_at, due_at, allow_late=False):
        body = {"class_id": self.room["id"], "title": title, "open_at": open_at.isoformat(), "due_at": due_at.isoformat(),
                "pass_score": "5", "max_attempts": 3, "allow_late": allow_late,
                "questions": [{"question_id": self.question_id, "items": [
                    {"code": "A", "description": "Đúng", "points": "10"}]}]}
        created = self.api("POST", "/assignments", body, status=201)
        self.api("POST", f"/assignments/{created['id']}/publish", {"expected_revision": 1})
        return UUID(created["id"])

    def submission(self, assignment_id, actor, submitted_at, status="graded", total=None, reviewed=None):
        engine = database_engine(self.url)
        with engine.begin() as db:
            version = db.scalar(select(versions.c.id).where(versions.c.assignment_id == assignment_id))
            attempt = (db.scalar(select(submissions.c.attempt_no).where(
                submissions.c.assignment_id == assignment_id, submissions.c.student_id == UUID(self.users[actor]["id"]),
            ).order_by(submissions.c.attempt_no.desc()).limit(1)) or 0) + 1
            submission_id = uuid4()
            db.execute(insert(submissions).values(
                id=submission_id, assignment_id=assignment_id, rubric_version_id=version,
                student_id=UUID(self.users[actor]["id"]), request_id=uuid4(), attempt_no=attempt,
                submitted_at=submitted_at, status=status,
            ))
            if total is not None or reviewed is not None:
                run_id = uuid4()
                db.execute(insert(grading_runs).values(
                    id=run_id, submission_id=submission_id, rubric_version_id=version, status="succeeded", attempts=1,
                    total=total, passed=None, review_reasons=[], provider_calls=[], started_at=submitted_at,
                ))
                for revision, score in enumerate(reviewed or [], start=1):
                    db.execute(insert(review_actions).values(
                        id=uuid4(), submission_id=submission_id, grading_run_id=run_id, teacher_id=uuid4(),
                        revision=revision, request_id=uuid4(), action="approve", reason="",
                        before_result={}, after_result={"total": score}, request_body={}, created_at=submitted_at,
                    ))
        return submission_id

    def test_standings_scores_ranks_and_streaks(self):
        for name, full_name in (("an", "Nguyễn An"), ("binh", None), ("chi", "Lê Chi")):
            self.join(name, full_name)
        day = timedelta(days=1)
        first = self.assignment("Bài 1", NOW - 10 * day, NOW - 8 * day)
        second = self.assignment("Bài 2", NOW - 7 * day, NOW - 5 * day, allow_late=True)
        third = self.assignment("Bài 3", NOW - 4 * day, NOW - 2 * day)
        current = self.assignment("Bài 4", NOW - day, NOW + 3 * day)
        self.assignment("Bài 5 chưa mở", NOW + day, NOW + 5 * day)

        # An: đúng hạn cả 3 bài đã đóng (bài 1 chấm 2 lượt, lấy lượt cao; bài 2 giáo viên duyệt lại), bài 4 đã nộp chờ chấm.
        self.submission(first, "an", NOW - 9 * day, total="6")
        self.submission(first, "an", NOW - 8.5 * day, total="8.5")
        self.submission(second, "an", NOW - 6 * day, status="approved", total="5", reviewed=["7", "9"])
        self.submission(third, "an", NOW - 3 * day, total="10")
        self.submission(current, "an", NOW - day / 2, status="review")
        # Bình: bài 1 đúng hạn, bài 2 nộp trễ (được phép nhưng mất chuỗi), bài 3 đúng hạn.
        self.submission(first, "binh", NOW - 9 * day, total="9")
        self.submission(second, "binh", NOW - 4 * day, total="10")
        self.submission(third, "binh", NOW - 3 * day, total="8")
        # Chi: bỏ bài 1 và bài 3, bài 2 đúng hạn; bản nháp không được tính.
        self.submission(second, "chi", NOW - 6 * day, total="5")
        self.submission(third, "chi", None, status="draft")

        board = self.api("GET", f"{self.base}/standings")
        self.assertEqual([task["title"] for task in board["assignments"]], ["Bài 1", "Bài 2", "Bài 3", "Bài 4"])
        self.assertEqual(board["assignments"][0]["max_score"], "10")
        rows = {row["full_name"]: row for row in board["rows"]}
        an, binh, chi = rows["Nguyễn An"], rows["Trần Bình"], rows["Lê Chi"]
        self.assertEqual([row["full_name"] for row in board["rows"]], ["Nguyễn An", "Trần Bình", "Lê Chi"])
        self.assertEqual((an["rank"], an["points"], an["possible"], an["percent"]), (1, "27.5", "30", 91.7))
        self.assertEqual((an["streak"], an["best_streak"], an["completed"], an["on_time"]), (4, 4, 4, 4))
        self.assertEqual(an["cells"][str(second)], {"score": "9", "status": "scored", "late": False,
                                                    "submitted_at": an["cells"][str(second)]["submitted_at"]})
        self.assertEqual(an["cells"][str(current)]["status"], "pending")
        self.assertEqual((binh["rank"], binh["points"], binh["streak"], binh["best_streak"]), (2, "27", 1, 1))
        self.assertTrue(binh["cells"][str(second)]["late"])
        self.assertEqual(binh["cells"][str(current)]["status"], "open")
        self.assertEqual((chi["rank"], chi["points"], chi["possible"], chi["streak"], chi["best_streak"]), (3, "5", "30", 0, 1))
        self.assertEqual(chi["cells"][str(first)]["status"], "missing")
        self.assertEqual(chi["cells"][str(third)]["status"], "missing")

        # Học sinh thấy cả bảng khi bật, chỉ thấy dòng của mình khi giáo viên tắt.
        seen = self.api("GET", f"{self.base}/standings", actor="chi")
        self.assertTrue(seen["leaderboard_visible"])
        self.assertEqual(len(seen["rows"]), 3)
        self.assertEqual(seen["me"], self.users["chi"]["id"])
        self.assertFalse(self.api("PATCH", self.base, {"show_leaderboard": False})["show_leaderboard"])
        hidden = self.api("GET", f"{self.base}/standings", actor="chi")
        self.assertFalse(hidden["leaderboard_visible"])
        self.assertEqual([(row["full_name"], row["rank"], row["streak"]) for row in hidden["rows"]], [("Lê Chi", None, 0)])
        self.assertEqual(len(self.api("GET", f"{self.base}/standings")["rows"]), 3)
        self.api("PATCH", self.base, {"show_leaderboard": True}, actor="other", status=404)
        self.api("PATCH", self.base, {"show_leaderboard": True}, actor="an", status=403)
        self.users["outsider"] = {"id": str(uuid4()), "app_metadata": {"math_role": "student"}}
        self.api("GET", f"{self.base}/standings", actor="outsider", status=404)
        self.api("GET", f"{self.base}/standings", actor="other", status=404)

    def test_empty_class_has_an_empty_board(self):
        board = self.api("GET", f"{self.base}/standings")
        self.assertEqual((board["assignments"], board["rows"]), ([], []))
        self.assertTrue(board["class"]["show_leaderboard"])


if __name__ == "__main__":
    unittest.main()
