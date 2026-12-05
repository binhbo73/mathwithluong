import os
from dataclasses import dataclass, field
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer


@dataclass(frozen=True)
class User:
    id: UUID
    role: Literal["teacher", "student"]
    email: str | None = field(default=None, compare=False)
    name: str | None = field(default=None, compare=False)


bearer = HTTPBearer(auto_error=False)


def fetch_auth_user(token: str) -> dict:
    url = os.getenv("SUPABASE_URL")
    key = os.getenv("SUPABASE_PUBLISHABLE_KEY")
    if not url or not key:
        raise HTTPException(503, "Chưa cấu hình xác thực")
    try:
        response = httpx.get(
            f"{url.rstrip('/')}/auth/v1/user",
            headers={"apikey": key, "Authorization": f"Bearer {token}"},
            timeout=5,
        )
    except httpx.RequestError as error:
        raise HTTPException(503, "Dịch vụ xác thực tạm thời gián đoạn") from error
    if response.status_code in (400, 401, 403):
        raise HTTPException(401, "Phiên đăng nhập không hợp lệ", {"WWW-Authenticate": "Bearer"})
    if not response.is_success:
        raise HTTPException(503, "Dịch vụ xác thực tạm thời gián đoạn")
    try:
        return response.json()
    except ValueError as error:
        raise HTTPException(503, "Phản hồi xác thực không hợp lệ") from error


def current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> User:
    if credentials is None:
        raise HTTPException(401, "Cần đăng nhập", {"WWW-Authenticate": "Bearer"})
    data = fetch_auth_user(credentials.credentials)
    try:
        user_id = UUID(data["id"])
        role = data.get("app_metadata", {}).get("math_role", "student")
        if data.get("is_anonymous") or role not in ("teacher", "student"):
            raise HTTPException(403, "Tài khoản chưa được cấp quyền")
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise HTTPException(503, "Phản hồi xác thực không hợp lệ") from error
    metadata = data.get("user_metadata") if isinstance(data.get("user_metadata"), dict) else {}
    name = metadata.get("full_name") or metadata.get("name")
    email = data.get("email") if isinstance(data.get("email"), str) else None
    return User(user_id, role, email, name.strip()[:120] if isinstance(name, str) and name.strip() else None)


Actor = Annotated[User, Depends(current_user)]


def teacher_only(actor: Actor) -> User:
    if actor.role != "teacher":
        raise HTTPException(403, "Cần quyền giáo viên")
    return actor


Teacher = Annotated[User, Depends(teacher_only)]
