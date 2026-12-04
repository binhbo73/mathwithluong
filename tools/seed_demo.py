"""Tạo 2 tài khoản thử (giáo viên, học sinh) trên Supabase và nạp dữ liệu mẫu qua API.

Cách dùng (từ thư mục gốc của repo, API đang chạy):

    SUPABASE_SECRET_KEY=... python -m tools.seed_demo

Biến môi trường (đọc thêm từ apps/api/.env và apps/web/.env.local nếu có):
    SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY   như cấu hình API
    SUPABASE_SECRET_KEY                      khóa bí mật (sb_secret_...) hoặc service_role, chỉ dùng trên máy này
    API_ORIGIN                               mặc định http://127.0.0.1:8000
    DEMO_TEACHER_PASSWORD, DEMO_STUDENT_PASSWORD   tùy chọn, nếu không có sẽ sinh ngẫu nhiên

Chạy lại nhiều lần được: tài khoản đã có sẽ được cập nhật mật khẩu và vai trò,
lớp thử đã có thì không tạo trùng dữ liệu.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

ROOT = Path(__file__).resolve().parents[1]
DATA_FILE = Path(__file__).with_name("demo_data.json")

# call(actor, method, path, payload) -> JSON đã giải mã; báo lỗi nếu mã trạng thái không phải 2xx.
Call = Callable[[str, str, str, Any], Any]


class SeedError(RuntimeError):
    pass


def load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_data(path: Path = DATA_FILE) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- Supabase

def admin_headers(secret_key: str) -> dict[str, str]:
    headers = {"apikey": secret_key}
    if secret_key.startswith("eyJ"):  # khóa service_role kiểu JWT cũ
        headers["Authorization"] = f"Bearer {secret_key}"
    return headers


def find_user_id(client: httpx.Client, url: str, secret_key: str, email: str) -> str | None:
    page = 1
    while True:
        response = client.get(f"{url}/auth/v1/admin/users", params={"page": page, "per_page": 200},
                              headers=admin_headers(secret_key))
        if not response.is_success:
            raise SeedError(f"Không đọc được danh sách tài khoản: {response.status_code} {response.text}")
        users = response.json().get("users", [])
        for user in users:
            if (user.get("email") or "").lower() == email.lower():
                return user["id"]
        if len(users) < 200:
            return None
        page += 1


def ensure_user(client: httpx.Client, url: str, secret_key: str, email: str, password: str, role: str) -> str:
    """Tạo tài khoản đã xác nhận email với vai trò cho trước; nếu đã có thì cập nhật. Trả về 'created' hoặc 'updated'."""
    body = {"email": email, "password": password, "email_confirm": True, "app_metadata": {"math_role": role}}
    response = client.post(f"{url}/auth/v1/admin/users", json=body, headers=admin_headers(secret_key))
    if response.is_success:
        return "created"
    if response.status_code not in (400, 409, 422):
        raise SeedError(f"Không tạo được {email}: {response.status_code} {response.text}")
    user_id = find_user_id(client, url, secret_key, email)
    if user_id is None:
        raise SeedError(f"Không tạo được {email}: {response.status_code} {response.text}")
    response = client.put(f"{url}/auth/v1/admin/users/{user_id}", json={
        "password": password, "email_confirm": True, "app_metadata": {"math_role": role},
    }, headers=admin_headers(secret_key))
    if not response.is_success:
        raise SeedError(f"Không cập nhật được {email}: {response.status_code} {response.text}")
    return "updated"


def sign_in(client: httpx.Client, url: str, publishable_key: str, email: str, password: str) -> str:
    response = client.post(f"{url}/auth/v1/token", params={"grant_type": "password"},
                           json={"email": email, "password": password}, headers={"apikey": publishable_key})
    if not response.is_success:
        raise SeedError(f"Không đăng nhập được {email}: {response.status_code} {response.text}")
    return response.json()["access_token"]


# ---------------------------------------------------------------- Dữ liệu mẫu

def seed(call: Call, data: dict, now: datetime | None = None) -> dict:
    """Nạp dữ liệu mẫu qua API. Không tạo trùng nếu lớp thử đã có."""
    now = now or datetime.now(timezone.utc)
    spec = data["class"]

    existing = next((room for room in call("teacher", "GET", "/classes", None) if room["name"] == spec["name"]), None)
    if existing is not None:
        call("student", "POST", "/classes/join", {"code": existing["join_code"]})
        return {"created": False, "class": existing, "assignments": [], "question_sets": [], "resources": []}

    topic_ids: dict[str, str] = {}
    known = {(topic["grade_level"], topic["slug"]): topic for topic in call("teacher", "GET", "/topics", None)}
    for topic in data["topics"]:
        row = known.get((topic["grade_level"], topic["slug"])) or call("teacher", "POST", "/topics", topic)
        topic_ids[topic["slug"]] = row["id"]

    room = call("teacher", "POST", "/classes", spec)
    call("student", "POST", "/classes/join", {"code": room["join_code"]})

    created_sets, created_assignments = [], []
    for question_set in data["question_sets"]:
        bank = call("teacher", "POST", "/question-sets", {
            "title": question_set["title"],
            "description": question_set.get("description", ""),
            "questions": [{
                "topic_id": topic_ids[question["topic"]],
                "prompt_md": question["prompt_md"],
                "answer_key": question.get("answer_key", ""),
                "max_score": question["max_score"],
            } for question in question_set["questions"]],
        })
        created_sets.append(bank)
        plan = question_set.get("assignment")
        if not plan:
            continue
        assignment = call("teacher", "POST", "/assignments", {
            "class_id": room["id"],
            "title": plan["title"],
            "open_at": (now - timedelta(days=plan.get("opens_days_ago", 0))).isoformat(),
            "due_at": (now + timedelta(days=plan["due_in_days"])).isoformat(),
            "pass_score": plan["pass_score"],
            "max_attempts": plan.get("max_attempts", 1),
            "allow_late": plan.get("allow_late", False),
            "questions": [{"question_id": saved["id"], "items": source.get("rubric", [])}
                          for saved, source in zip(bank["questions"], question_set["questions"], strict=True)],
        })
        if assignment["publication_errors"]:
            raise SeedError(f"Barem mẫu chưa hợp lệ: {assignment['publication_errors']}")
        call("teacher", "POST", f"/assignments/{assignment['id']}/publish",
             {"expected_revision": assignment["revision"]})
        created_assignments.append(assignment)

    resources = [call("teacher", "POST", "/learning-resources", {
        "class_id": room["id"], "topic_id": topic_ids[item["topic"]], "title": item["title"], "url": item["url"],
    }) for item in data.get("resources", [])]

    return {"created": True, "class": room, "assignments": created_assignments,
            "question_sets": created_sets, "resources": resources}


def http_caller(client: httpx.Client, api_origin: str, tokens: dict[str, str]) -> Call:
    def call(actor: str, method: str, path: str, payload: Any) -> Any:
        response = client.request(method, f"{api_origin}{path}", json=payload,
                                  headers={"Authorization": f"Bearer {tokens[actor]}"})
        if not response.is_success:
            raise SeedError(f"{method} {path} ({actor}) lỗi {response.status_code}: {response.text}")
        return response.json()
    return call


# ---------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--accounts-only", action="store_true", help="Chỉ tạo tài khoản, không nạp dữ liệu qua API")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")  # console Windows mặc định không in được tiếng Việt

    load_env_file(ROOT / "apps/api/.env")
    load_env_file(ROOT / "apps/web/.env.local")
    url = (os.getenv("SUPABASE_URL") or os.getenv("NEXT_PUBLIC_SUPABASE_URL") or "").rstrip("/")
    publishable = os.getenv("SUPABASE_PUBLISHABLE_KEY") or os.getenv("NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY")
    secret = os.getenv("SUPABASE_SECRET_KEY") or os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    api_origin = (os.getenv("API_ORIGIN") or "http://127.0.0.1:8000").rstrip("/")
    missing = [name for name, value in (("SUPABASE_URL", url), ("SUPABASE_PUBLISHABLE_KEY", publishable),
                                        ("SUPABASE_SECRET_KEY", secret)) if not value]
    if missing:
        print("Thiếu biến môi trường: " + ", ".join(missing), file=sys.stderr)
        return 2

    data = load_data()
    passwords = {
        "teacher": os.getenv("DEMO_TEACHER_PASSWORD") or secrets.token_urlsafe(9),
        "student": os.getenv("DEMO_STUDENT_PASSWORD") or secrets.token_urlsafe(9),
    }

    try:
        with httpx.Client(timeout=20) as client:
            for actor, account in data["accounts"].items():
                status = ensure_user(client, url, secret, account["email"], passwords[actor], account["role"])
                print(f"✓ Tài khoản {account['email']}: {'đã tạo' if status == 'created' else 'đã cập nhật'}")
            summary = None
            if not args.accounts_only:
                tokens = {actor: sign_in(client, url, publishable, account["email"], passwords[actor])
                          for actor, account in data["accounts"].items()}
                summary = seed(http_caller(client, api_origin, tokens), data)
    except (SeedError, httpx.HTTPError) as error:
        print(f"✗ {error}", file=sys.stderr)
        return 1

    print("\nTÀI KHOẢN THỬ")
    for actor, label in (("teacher", "Giáo viên"), ("student", "Học sinh")):
        print(f"  {label:<10} {data['accounts'][actor]['email']:<32} mật khẩu: {passwords[actor]}")
    if summary:
        room = summary["class"]
        print(f"\nLớp: {room['name']} · mã tham gia {room.get('join_code', '')}")
        if summary["created"]:
            print(f"Đã tạo {len(summary['question_sets'])} bộ đề, {len(summary['assignments'])} bài giao đã phát hành, "
                  f"{len(summary['resources'])} tài liệu.")
        else:
            print("Lớp thử đã có sẵn, không tạo thêm dữ liệu.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
