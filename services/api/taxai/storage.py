"""Encrypted object storage. Callers only ever see plaintext bytes; storage only ever sees ciphertext."""
import uuid
from pathlib import Path

from taxai.config import get_settings
from taxai.security import decrypt_blob, encrypt_blob


class LocalStore:
    def __init__(self, root: str):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root.resolve() not in p.parents:
            raise ValueError("invalid storage key")
        return p

    def put(self, key: str, data: bytes) -> None:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(encrypt_blob(data))

    def get(self, key: str) -> bytes:
        return decrypt_blob(self._path(key).read_bytes())

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


class S3Store:
    def __init__(self, bucket: str, endpoint: str | None, sse: str = "aws:kms"):
        import boto3
        self.bucket = bucket
        self.s3 = boto3.client("s3", endpoint_url=endpoint)
        self.extra = {"ServerSideEncryption": sse} if sse else {}

    def put(self, key: str, data: bytes) -> None:
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=encrypt_blob(data), **self.extra)

    def get(self, key: str) -> bytes:
        return decrypt_blob(self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read())

    def delete(self, key: str) -> None:
        self.s3.delete_object(Bucket=self.bucket, Key=key)


_store = None


def store():
    global _store
    if _store is None:
        s = get_settings()
        _store = S3Store(s.s3_bucket, s.s3_endpoint, s.s3_sse) if s.storage_backend == "s3" else LocalStore(s.storage_dir)
    return _store


def object_key(firm_id: uuid.UUID, kind: str, name: str | None = None) -> str:
    return f"{firm_id}/{kind}/{name or uuid.uuid4().hex}"


def upload_chunk_key(firm_id: uuid.UUID, upload_id: uuid.UUID, n: int) -> str:
    """Chunk n of a resumable upload (F-003)."""
    return f"{firm_id}/uploads/{upload_id}/{n:06d}"
