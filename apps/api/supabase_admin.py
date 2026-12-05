"""Quản lý tài khoản học sinh qua Supabase Auth Admin API (chỉ chạy trên máy chủ, cần khoá bí mật).

Học sinh không cần email thật: tài khoản dùng email nội bộ ``{tên đăng nhập}@{STUDENT_EMAIL_DOMAIN}``.
Tên miền mặc định ``hocsinh.invalid`` thuộc nhóm tên miền dành riêng (RFC 2606) nên không thư nào gửi đi được.
"""

from __future__ import annotations

import os
import re
import secrets
import unicodedata
from uuid import UUID

import httpx

USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{2,39}$")
DEFAULT_DOMAIN = "hocsinh.invalid"
# Không có ký tự dễ nhầm (0/o, 1/l/i) để học sinh gõ lại từ giấy.
PASSWORD_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
LOCKED = "876000h"  # khoảng 100 năm


class AdminUnavailable(RuntimeError):
    """Máy chủ chưa có khoá bí mật Supabase hoặc Supabase không trả lời."""


class AdminRejected(ValueError):
    """Supabase từ chối yêu cầu (tên đăng nhập đã có, mật khẩu yếu…)."""


def email_domain() -> str:
    return (os.getenv("STUDENT_EMAIL_DOMAIN") or DEFAULT_DOMAIN).strip().lower()


def email_for(username: str) -> str:
    return f"{username}@{email_domain()}"


def username_of(email: str | None) -> str | None:
    if not email:
        return None
    local, _, domain = email.rpartition("@")
    return local if domain.lower() == email_domain() else None


def new_password() -> str:
    return "".join(secrets.choice(PASSWORD_ALPHABET) for _ in range(10))


def ascii_fold(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def suggest_username(full_name: str) -> str:
    """“Nguyễn Văn An” → “an.nguyen”: tên rồi họ, không dấu."""
    words = [word for word in re.split(r"[^a-z0-9]+", ascii_fold(full_name).lower()) if word]
    if not words:
        return "hocsinh"
    base = words[-1] if len(words) == 1 else f"{words[-1]}.{words[0]}"
    base = base[:32]
    return base if len(base) >= 3 else f"{base}.hs"


def configuration() -> tuple[str, str]:
    url, key = os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_SECRET_KEY")
    if not url or not key:
        raise AdminUnavailable("Máy chủ chưa có SUPABASE_SECRET_KEY nên chưa tạo được tài khoản học sinh")
    return url.rstrip("/"), key


def call(method: str, path: str, body: dict | None = None) -> dict:
    url, key = configuration()
    try:
        response = httpx.request(method, f"{url}/auth/v1/admin/{path}", json=body, timeout=10,
                                 headers={"apikey": key, "Authorization": f"Bearer {key}"})
    except httpx.RequestError as error:
        raise AdminUnavailable("Không kết nối được dịch vụ tài khoản, hãy thử lại") from error
    if response.status_code in (401, 403):
        raise AdminUnavailable("Khoá SUPABASE_SECRET_KEY không có quyền quản trị tài khoản")
    if response.status_code == 404:
        raise AdminRejected("Không tìm thấy tài khoản")
    if response.status_code in (400, 409, 422):
        try:
            data = response.json()
        except ValueError:
            data = {}
        message = str(data.get("msg") or data.get("message") or data.get("error_description") or "")
        code = str(data.get("error_code") or data.get("code") or "")
        if "already" in message.lower() or code in ("email_exists", "user_already_exists"):
            raise AdminRejected("Tên đăng nhập đã có người dùng")
        if "password" in message.lower() or code == "weak_password":
            raise AdminRejected("Mật khẩu chưa đủ mạnh theo cấu hình Supabase")
        raise AdminRejected("Dịch vụ tài khoản từ chối yêu cầu")
    if not response.is_success:
        raise AdminUnavailable("Dịch vụ tài khoản tạm thời gián đoạn")
    try:
        return response.json() if response.content else {}
    except ValueError:
        return {}


def create_student(username: str, password: str, full_name: str) -> UUID:
    data = call("POST", "users", {
        "email": email_for(username), "password": password, "email_confirm": True,
        "app_metadata": {"math_role": "student"}, "user_metadata": {"full_name": full_name, "username": username},
    })
    try:
        return UUID(str(data["id"]))
    except (KeyError, ValueError) as error:
        raise AdminUnavailable("Phản hồi của dịch vụ tài khoản không hợp lệ") from error


def set_password(user_id: UUID, password: str) -> None:
    call("PUT", f"users/{user_id}", {"password": password})


def set_locked(user_id: UUID, locked: bool) -> None:
    call("PUT", f"users/{user_id}", {"ban_duration": LOCKED if locked else "none"})


def rename(user_id: UUID, full_name: str, username: str | None) -> None:
    metadata = {"full_name": full_name, **({"username": username} if username else {})}
    call("PUT", f"users/{user_id}", {"user_metadata": metadata})


def delete_student(user_id: UUID) -> None:
    call("DELETE", f"users/{user_id}")
