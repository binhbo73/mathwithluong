import os
import socket
import struct

from fastapi import HTTPException


def scan_upload(content: bytes) -> None:
    host = os.getenv("CLAMAV_HOST")
    if not host:
        return
    reply = bytearray()
    try:
        port = int(os.getenv("CLAMAV_PORT", "3310"))
        with socket.create_connection((host, port), timeout=6) as clamd:
            clamd.sendall(b"zINSTREAM\0")
            for offset in range(0, len(content), 65536):
                chunk = content[offset:offset + 65536]
                clamd.sendall(struct.pack("!I", len(chunk)) + chunk)
            clamd.sendall(bytes(4))
            while b"\0" not in reply and len(reply) < 4096:
                chunk = clamd.recv(1024)
                if not chunk:
                    break
                reply.extend(chunk)
    except (OSError, ValueError, OverflowError) as error:
        raise HTTPException(503, "Dịch vụ quét tệp tạm thời gián đoạn") from error

    result, ended, _ = bytes(reply).partition(b"\0")
    if ended and result == b"stream: OK":
        return
    if ended and result.startswith(b"stream: ") and result.endswith(b" FOUND"):
        raise HTTPException(422, "Tệp bị dịch vụ quét từ chối")
    raise HTTPException(503, "Dịch vụ quét chưa xác nhận được tệp")
