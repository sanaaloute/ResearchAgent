"""Object-storage abstraction for document originals and parsed text.

Keys are namespaced per tenant as
``<prefix>/<org_id>/<workspace_id>/<document_id>/<filename>`` where ``prefix``
is ``originals`` for uploaded files and ``parsed`` for extracted markdown text.

``get_storage()`` is the factory: it builds a backend from settings
(``storage_backend``).  ``local`` stores files under ``settings.upload_dir``;
``s3`` targets any S3-compatible object store (MinIO in dev, AWS S3 in prod).
"""
from __future__ import annotations

import io
import re
from pathlib import Path
from typing import IO, Callable, Protocol, runtime_checkable

import structlog

from app.config import Settings, get_settings

logger = structlog.get_logger(__name__)

ORIGINALS_PREFIX = "originals"
PARSED_PREFIX = "parsed"

_SAFE_SEGMENT = re.compile(r"[^A-Za-z0-9._-]+")


class StorageError(RuntimeError):
    """Base error for storage operations."""


class InvalidKeyError(StorageError):
    """Raised when a storage key is empty or attempts path traversal."""


def sanitize_filename(filename: str) -> str:
    """Reduce an uploaded filename to a safe single path segment."""
    name = Path(filename).name.strip().replace(" ", "_")
    name = _SAFE_SEGMENT.sub("", name)
    name = name.lstrip(".")
    return name or "upload"


def _validate_segment(segment: str) -> str:
    if not segment or segment in {".", ".."} or "/" in segment or "\\" in segment:
        raise InvalidKeyError(f"invalid storage key segment: {segment!r}")
    return segment


def build_key(
    prefix: str,
    *,
    org_id: str,
    workspace_id: str,
    document_id: str,
    filename: str,
) -> str:
    """Build a namespaced storage key, validating every segment."""
    segments = (
        _validate_segment(prefix),
        _validate_segment(org_id),
        _validate_segment(workspace_id),
        _validate_segment(document_id),
        _validate_segment(sanitize_filename(filename)),
    )
    return "/".join(segments)


def original_key(*, org_id: str, workspace_id: str, document_id: str, filename: str) -> str:
    """Storage key for an uploaded original file."""
    return build_key(
        ORIGINALS_PREFIX,
        org_id=org_id,
        workspace_id=workspace_id,
        document_id=document_id,
        filename=filename,
    )


def parsed_key(*, org_id: str, workspace_id: str, document_id: str, filename: str) -> str:
    """Storage key for the parsed markdown text of a document."""
    base = Path(sanitize_filename(filename)).stem or "upload"
    return build_key(
        PARSED_PREFIX,
        org_id=org_id,
        workspace_id=workspace_id,
        document_id=document_id,
        filename=f"{base}.md",
    )


@runtime_checkable
class StorageBackend(Protocol):
    """Binary object storage keyed by namespaced string keys."""

    def save(self, key: str, data: bytes) -> str:
        """Persist ``data`` under ``key``; returns the key actually used."""
        ...

    def open(self, key: str) -> IO[bytes]:
        """Open the object stored under ``key`` for binary reading."""
        ...

    def read_bytes(self, key: str) -> bytes:
        """Convenience: read the whole object into memory."""
        ...

    def delete(self, key: str) -> None:
        """Delete the object; missing keys are tolerated silently."""
        ...

    def exists(self, key: str) -> bool:
        """Whether an object exists under ``key``."""
        ...


class LocalStorage:
    """Filesystem-backed storage rooted at ``settings.upload_dir``."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, key: str) -> Path:
        if not key or key.startswith(("/", "\\")):
            raise InvalidKeyError(f"invalid storage key: {key!r}")
        parts = key.split("/")
        for part in parts:
            _validate_segment(part)
        path = (self.root / Path(*parts)).resolve()
        if path != self.root and self.root not in path.parents:
            raise InvalidKeyError(f"storage key escapes storage root: {key!r}")
        return path

    def save(self, key: str, data: bytes) -> str:
        path = self._resolve(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        logger.debug("storage_saved", key=key, size_bytes=len(data))
        return key

    def open(self, key: str) -> IO[bytes]:
        path = self._resolve(key)
        if not path.is_file():
            raise StorageError(f"object not found: {key!r}")
        return path.open("rb")

    def read_bytes(self, key: str) -> bytes:
        with self.open(key) as handle:
            return handle.read()

    def delete(self, key: str) -> None:
        path = self._resolve(key)
        try:
            path.unlink()
            logger.debug("storage_deleted", key=key)
        except FileNotFoundError:
            pass
        # Prune now-empty parent directories up to the root.
        parent = path.parent
        while parent != self.root and parent.is_dir():
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent

    def exists(self, key: str) -> bool:
        return self._resolve(key).is_file()


class S3Storage:
    """S3-compatible object storage (MinIO in dev, any S3 in prod).

    Objects are stored as ``<path_prefix>/<key>`` in a single bucket using
    path-style addressing (required by MinIO).  The bucket is created lazily
    on first use and "already exists" errors are tolerated, mirroring
    ``LocalStorage``'s mkdir-on-init convenience.  All calls are synchronous
    boto3, matching how ``LocalStorage`` is already called from both async
    routers and sync Celery tasks.
    """

    def __init__(
        self,
        *,
        endpoint_url: str,
        bucket: str,
        access_key: str,
        secret_key: str,
        region: str = "us-east-1",
        path_prefix: str = "",
    ) -> None:
        # Imported lazily so boto3 is only required when the "s3" backend is
        # actually configured.
        import boto3
        from botocore.config import Config
        from botocore.exceptions import ClientError

        self._client_error: type[Exception] = ClientError
        self.bucket = bucket
        self.path_prefix = path_prefix.strip("/")
        self._client = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=region,
            config=Config(s3={"addressing_style": "path"}),
        )
        self._bucket_ready = False

    def _full_key(self, key: str) -> str:
        """Validate ``key`` like LocalStorage and prepend ``path_prefix``."""
        if not key or key.startswith(("/", "\\")):
            raise InvalidKeyError(f"invalid storage key: {key!r}")
        for part in key.split("/"):
            _validate_segment(part)
        return f"{self.path_prefix}/{key}" if self.path_prefix else key

    @staticmethod
    def _error_code(exc: Exception) -> str:
        response = getattr(exc, "response", None) or {}
        return str(response.get("Error", {}).get("Code", ""))

    def _ensure_bucket(self) -> None:
        if self._bucket_ready:
            return
        try:
            self._client.create_bucket(Bucket=self.bucket)
            logger.debug("storage_bucket_created", bucket=self.bucket)
        except self._client_error as exc:
            if self._error_code(exc) not in {
                "BucketAlreadyOwnedByYou",
                "BucketAlreadyExists",
                "409",
            }:
                raise StorageError(f"cannot create bucket {self.bucket!r}: {exc}") from exc
        self._bucket_ready = True

    def save(self, key: str, data: bytes) -> str:
        full_key = self._full_key(key)
        self._ensure_bucket()
        try:
            self._client.put_object(Bucket=self.bucket, Key=full_key, Body=data)
        except self._client_error as exc:
            raise StorageError(f"failed to save {key!r}: {exc}") from exc
        logger.debug("storage_saved", key=full_key, size_bytes=len(data))
        return key

    def open(self, key: str) -> IO[bytes]:
        full_key = self._full_key(key)
        self._ensure_bucket()
        try:
            response = self._client.get_object(Bucket=self.bucket, Key=full_key)
        except self._client_error as exc:
            if self._error_code(exc) in {"NoSuchKey", "NoSuchBucket", "404"}:
                raise StorageError(f"object not found: {key!r}") from exc
            raise StorageError(f"failed to read {key!r}: {exc}") from exc
        body = response["Body"]
        try:
            data = body.read()
        finally:
            body.close()
        # BytesIO so callers can use the handle as a context manager and
        # re-read it, matching the file-object contract of LocalStorage.open.
        return io.BytesIO(data)

    def read_bytes(self, key: str) -> bytes:
        with self.open(key) as handle:
            return handle.read()

    def delete(self, key: str) -> None:
        full_key = self._full_key(key)
        self._ensure_bucket()
        try:
            # S3 deletes are idempotent: missing keys are tolerated silently.
            self._client.delete_object(Bucket=self.bucket, Key=full_key)
        except self._client_error as exc:
            raise StorageError(f"failed to delete {key!r}: {exc}") from exc
        logger.debug("storage_deleted", key=full_key)

    def exists(self, key: str) -> bool:
        full_key = self._full_key(key)
        self._ensure_bucket()
        try:
            self._client.head_object(Bucket=self.bucket, Key=full_key)
        except self._client_error as exc:
            if self._error_code(exc) in {"NoSuchKey", "NotFound", "404"}:
                return False
            raise StorageError(f"failed to stat {key!r}: {exc}") from exc
        return True


_BACKENDS: dict[str, Callable[[Settings], StorageBackend]] = {
    "local": lambda settings: LocalStorage(settings.upload_dir),
    "s3": lambda settings: S3Storage(
        endpoint_url=settings.s3_endpoint_url,
        bucket=settings.s3_bucket,
        access_key=settings.s3_access_key,
        secret_key=settings.s3_secret_key,
        region=settings.s3_region,
        path_prefix=settings.s3_path_prefix,
    ),
}


def get_storage() -> StorageBackend:
    """Build a storage backend from settings (``storage_backend``)."""
    settings = get_settings()
    builder = _BACKENDS.get(settings.storage_backend)
    if builder is None:
        raise StorageError(
            f"unknown storage_backend {settings.storage_backend!r}; "
            f"available: {sorted(_BACKENDS)}"
        )
    return builder(settings)
