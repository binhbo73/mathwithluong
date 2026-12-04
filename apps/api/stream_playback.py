import os
import re
import time
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException


TOKEN_SECONDS = 3600


def stream_call(method: str, uid: str, *, suffix: str = "", payload: dict | None = None) -> dict:
    account = os.getenv("STREAM_ACCOUNT_ID", "")
    secret = os.getenv("STREAM_API_TOKEN")
    if not re.fullmatch(r"[0-9a-fA-F]{32}", account) or not secret:
        raise HTTPException(503, "Chưa cấu hình Cloudflare Stream")
    try:
        response = httpx.request(
            method, f"https://api.cloudflare.com/client/v4/accounts/{account}/stream/{uid}{suffix}",
            headers={"Authorization": f"Bearer {secret}"}, json=payload, timeout=8,
        )
        response.raise_for_status()
        body = response.json()
        result = body.get("result")
        if body.get("success") is True and isinstance(result, dict):
            return result
    except (httpx.HTTPError, AttributeError, ValueError) as error:
        raise HTTPException(502, "Chưa xác minh được video từ Cloudflare Stream") from error
    raise HTTPException(502, "Cloudflare Stream chưa trả về dữ liệu video")


def require_private_video(uid: str, start_seconds: int) -> None:
    details = stream_call("GET", uid)
    if details.get("requireSignedURLs") is not True:
        raise HTTPException(409, "Cần bật yêu cầu URL ký số cho video trong Cloudflare Stream")
    if details.get("readyToStream") is not True:
        raise HTTPException(409, "Video đang được Cloudflare xử lý")
    duration = details.get("duration")
    if type(duration) in (int, float) and start_seconds and start_seconds >= duration:
        raise HTTPException(422, "Mốc bắt đầu nằm ngoài thời lượng video")


def playback_for(uid: str, start_seconds: int) -> dict:
    customer = os.getenv("STREAM_CUSTOMER_CODE", "")
    if not re.fullmatch(r"[a-zA-Z0-9]{1,60}", customer):
        raise HTTPException(503, "Chưa cấu hình mã phát video Cloudflare")
    require_private_video(uid, start_seconds)
    expires = int(time.time()) + TOKEN_SECONDS
    signed = stream_call("POST", uid, suffix="/token", payload={"exp": expires, "downloadable": False})
    token = signed.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+){2}", token):
        raise HTTPException(502, "Cloudflare Stream chưa cấp mã phát hợp lệ")
    query = "?" + urlencode({"startTime": f"{start_seconds}s"}) if start_seconds else ""
    return {"url": f"https://customer-{customer}.cloudflarestream.com/{token}/iframe{query}", "expires": expires}
