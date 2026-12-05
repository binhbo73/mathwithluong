import hmac
import os
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

import boto3
import httpx
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException


UPLOAD_TTL = 300


def staging_key(file_id: UUID) -> str:
    return f"staging/{file_id}"


def check_size(actual: int, expected: int) -> None:
    if actual != expected:
        raise HTTPException(422, "Kích thước tệp tải lên khác bản đăng ký")


@dataclass(frozen=True)
class LocalStorage:
    directory: Path
    secret: bytes

    def delete(self, key: str) -> None:
        try:
            (self.directory / key).unlink(missing_ok=True)
        except OSError as error:
            raise HTTPException(503, "Kho tệp tạm thời gián đoạn") from error

    def delete_sealed(self, submission_id: UUID) -> None:
        prefix = f"sealed/{submission_id}"
        try:
            folder = self.directory / prefix
            if folder.exists():
                for entry in folder.iterdir():
                    self.delete(f"{prefix}/{entry.name}")
                folder.rmdir()
        except OSError as error:
            raise HTTPException(503, "Kho tệp tạm thời gián đoạn") from error

    def signature(self, file_id: UUID, expires: int) -> str:
        return hmac.new(self.secret, f"{file_id}:{expires}".encode(), "sha256").hexdigest()

    def presign(self, file_id: UUID, mime: str, size: int) -> str:
        expires = int(time.time()) + UPLOAD_TTL
        return f"/submissions/upload/{file_id}?expires={expires}&signature={self.signature(file_id, expires)}"

    def get_uploaded(self, file_id: UUID, size: int) -> bytes:
        return self.read(staging_key(file_id), size)

    def read(self, key: str, size: int, *, exact: bool = True) -> bytes:
        try:
            with (self.directory / key).open("rb") as uploaded:
                content = uploaded.read(size + 1)
        except FileNotFoundError as error:
            raise HTTPException(409, "Có tệp chưa được tải lên") from error
        except OSError as error:
            raise HTTPException(503, "Kho tệp tạm thời gián đoạn") from error
        if exact or len(content) > size:
            check_size(len(content), size)
        return content

    def put(self, key: str, content: bytes, mime: str) -> None:
        target = self.directory / key
        temporary = None
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=target.parent, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(content)
            temporary.replace(target)
        except OSError as error:
            raise HTTPException(503, "Kho tệp tạm thời gián đoạn") from error
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


@lru_cache
def r2_client(account: str, access_key: str, secret: str):
    return boto3.client(
        "s3",
        endpoint_url=f"https://{account}.r2.cloudflarestorage.com",
        aws_access_key_id=access_key,
        aws_secret_access_key=secret,
        region_name="auto",
        config=Config(
            signature_version="s3v4", connect_timeout=3, read_timeout=10,
            retries={"total_max_attempts": 2}, request_checksum_calculation="when_required",
        ),
    )


@dataclass(frozen=True)
class R2Storage:
    account: str
    access_key: str
    secret: str
    bucket: str

    def delete(self, key: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=key)
        except (BotoCoreError, ClientError) as error:
            raise HTTPException(503, "Kho tệp tạm thời gián đoạn") from error

    def delete_sealed(self, submission_id: UUID) -> None:
        try:
            pages = self.client.get_paginator("list_objects_v2").paginate(
                Bucket=self.bucket, Prefix=f"sealed/{submission_id}/",
            )
            for page in pages:
                for item in page.get("Contents", ()):
                    self.delete(item["Key"])
        except (BotoCoreError, ClientError) as error:
            raise HTTPException(503, "Kho tệp tạm thời gián đoạn") from error

    @property
    def client(self):
        return r2_client(self.account, self.access_key, self.secret)

    def presign(self, file_id: UUID, mime: str, size: int) -> str:
        return self.client.generate_presigned_url(
            "put_object", Params={
                "Bucket": self.bucket, "Key": staging_key(file_id),
                "ContentType": mime, "ContentLength": size,
            }, ExpiresIn=UPLOAD_TTL,
        )

    def get_uploaded(self, file_id: UUID, size: int) -> bytes:
        return self.read(staging_key(file_id), size)

    def read(self, key: str, size: int, *, exact: bool = True) -> bytes:
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=key)
            with response["Body"] as stream:
                if exact or response["ContentLength"] > size:
                    check_size(response["ContentLength"], size)
                content = stream.read(size + 1)
        except ClientError as error:
            if error.response["Error"]["Code"] in ("NoSuchKey", "404", "NotFound"):
                raise HTTPException(409, "Có tệp chưa được tải lên") from error
            raise HTTPException(503, "Kho tệp tạm thời gián đoạn") from error
        except BotoCoreError as error:
            raise HTTPException(503, "Kho tệp tạm thời gián đoạn") from error
        if exact or len(content) > size:
            check_size(len(content), size)
        return content

    def put(self, key: str, content: bytes, mime: str) -> None:
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=content, ContentType=mime)
        except (BotoCoreError, ClientError) as error:
            raise HTTPException(503, "Kho tệp tạm thời gián đoạn") from error


@lru_cache
def supabase_client(url: str, key: str) -> httpx.Client:
    return httpx.Client(
        base_url=f"{url.rstrip('/')}/storage/v1",
        headers={"apikey": key, "Authorization": f"Bearer {key}"},
        timeout=httpx.Timeout(30, connect=5),
    )


@dataclass(frozen=True)
class SupabaseStorage:
    """Kho tệp Supabase Storage (bucket riêng tư), gọi bằng secret key của máy chủ."""

    url: str
    key: str
    bucket: str

    @property
    def client(self) -> httpx.Client:
        return supabase_client(self.url, self.key)

    def call(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            response = self.client.request(method, path, **kwargs)
        except httpx.HTTPError as error:
            raise HTTPException(503, "Kho tệp tạm thời gián đoạn") from error
        if response.status_code in (400, 404) and "not found" in response.text.lower():
            raise HTTPException(409, "Có tệp chưa được tải lên")
        if response.status_code >= 400:
            raise HTTPException(503, "Kho tệp tạm thời gián đoạn")
        return response

    def delete(self, key: str) -> None:
        self.call("DELETE", f"/object/{self.bucket}", json={"prefixes": [key]})

    def delete_sealed(self, submission_id: UUID) -> None:
        prefix = f"sealed/{submission_id}"
        while True:
            entries = self.call("POST", f"/object/list/{self.bucket}", json={
                "prefix": prefix, "limit": 1000, "offset": 0,
            }).json()
            keys = [f"{prefix}/{entry['name']}" for entry in entries if entry.get("id")]
            if not keys:
                return
            self.call("DELETE", f"/object/{self.bucket}", json={"prefixes": keys})

    def presign(self, file_id: UUID, mime: str, size: int) -> str:
        signed = self.call("POST", f"/object/upload/sign/{self.bucket}/{staging_key(file_id)}",
                           headers={"x-upsert": "true"}).json()
        return f"{self.url.rstrip('/')}/storage/v1{signed['url']}"

    def get_uploaded(self, file_id: UUID, size: int) -> bytes:
        return self.read(staging_key(file_id), size)

    def read(self, key: str, size: int, *, exact: bool = True) -> bytes:
        content = self.call("GET", f"/object/authenticated/{self.bucket}/{key}").content
        if exact or len(content) > size:
            check_size(len(content), size)
        return content

    def put(self, key: str, content: bytes, mime: str) -> None:
        self.call("POST", f"/object/{self.bucket}/{key}", content=content,
                  headers={"Content-Type": mime, "x-upsert": "true"})


def storage() -> LocalStorage | R2Storage | SupabaseStorage:
    provider = os.getenv("SUBMISSION_STORAGE")
    if provider == "supabase":
        url, key = os.getenv("SUPABASE_URL", ""), os.getenv("SUPABASE_SECRET_KEY", "")
        if url and key:
            return SupabaseStorage(url, key, os.getenv("SUBMISSION_BUCKET", "submissions"))
    if provider == "local":
        path = os.getenv("SUBMISSION_LOCAL_DIRECTORY")
        secret = os.getenv("SUBMISSION_SIGNING_SECRET", "")
        if path and len(secret) >= 32:
            return LocalStorage(Path(path), secret.encode())
    if provider == "r2":
        settings = [os.getenv(key, "") for key in (
            "R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET",
        )]
        if all(settings):
            return R2Storage(*settings)
    raise HTTPException(503, "Chưa cấu hình kho bài nộp")
