import io
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import boto3
from botocore.client import BaseClient, Config
from botocore.exceptions import ClientError, EndpointConnectionError

from app.config import get_settings


class _LocalBody(io.BytesIO):
    """BytesIO with botocore StreamingBody-compatible iter_chunks()."""

    def iter_chunks(self, chunk_size: int = 65536):
        while chunk := self.read(chunk_size):
            yield chunk


class _LocalS3Shim:
    """Drop-in local filesystem replacement for boto3 S3 client in edge mode."""

    def __init__(self, root: str) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _key_path(self, Bucket: str, Key: str) -> Path:
        path = (self.root / Bucket / Key).resolve()
        if not str(path).startswith(str(self.root)):
            raise ValueError("Invalid storage key")
        return path

    def head_bucket(self, Bucket: str) -> dict[str, Any]:
        (self.root / Bucket).mkdir(parents=True, exist_ok=True)
        return {}

    def create_bucket(self, Bucket: str) -> dict[str, Any]:
        (self.root / Bucket).mkdir(parents=True, exist_ok=True)
        return {}

    def put_object(self, Bucket: str, Key: str, Body: bytes | Any, **_: Any) -> dict[str, Any]:
        path = self._key_path(Bucket, Key)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = Body.read() if hasattr(Body, "read") else Body
        path.write_bytes(data)
        return {}

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        path = self._key_path(Bucket, Key)
        if not path.exists():
            raise ClientError(
                {"Error": {"Code": "NoSuchKey", "Message": "Not found"}}, "GetObject"
            )
        return {"Body": _LocalBody(path.read_bytes())}

    def delete_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        path = self._key_path(Bucket, Key)
        if path.exists():
            path.unlink()
        return {}


@lru_cache
def get_s3() -> BaseClient | _LocalS3Shim:
    settings = get_settings()
    if settings.storage_backend == "local":
        return _LocalS3Shim(settings.local_storage_dir)
    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        region_name="us-east-1",
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def ensure_bucket(retries: int = 30, delay: float = 1.0) -> None:
    """Create the documents bucket (or local directory), waiting for S3 if remote."""
    settings = get_settings()
    if settings.storage_backend == "local":
        s3 = get_s3()
        s3.create_bucket(Bucket=settings.s3_bucket)
        return

    s3, bucket = get_s3(), settings.s3_bucket
    for attempt in range(retries):
        try:
            s3.head_bucket(Bucket=bucket)
            return
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("404", "NoSuchBucket"):
                s3.create_bucket(Bucket=bucket)
                return
            if attempt == retries - 1:
                raise
        except EndpointConnectionError:
            if attempt == retries - 1:
                raise
        time.sleep(delay)
