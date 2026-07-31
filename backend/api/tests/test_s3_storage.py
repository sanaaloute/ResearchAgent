"""Tests for app.services.storage.S3Storage and the get_storage factory.

boto3 is intentionally NOT installed in the dev/test venv.  S3Storage imports
boto3/botocore lazily inside ``__init__``, so these tests stub the ``boto3``,
``botocore.config`` and ``botocore.exceptions`` modules in ``sys.modules``
before instantiating S3Storage — no real S3 and no boto3 wheel required.
"""
from __future__ import annotations

import io
import sys
from types import ModuleType, SimpleNamespace

import pytest

from app.services import storage as storage_module
from app.services.storage import (
    InvalidKeyError,
    LocalStorage,
    S3Storage,
    StorageError,
    original_key,
    parsed_key,
)


class _FakeClientError(Exception):
    """Stand-in for botocore.exceptions.ClientError."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.response = {"Error": {"Code": code, "Message": message}}


class _FakeS3Client:
    """In-memory stand-in for boto3's S3 client."""

    def __init__(self) -> None:
        self.buckets: set[str] = set()
        self.objects: dict[str, bytes] = {}
        self.create_bucket_calls = 0
        self.create_bucket_error: str | None = None  # simulate create failures

    def create_bucket(self, Bucket: str) -> None:  # noqa: N803 (boto3 signature)
        self.create_bucket_calls += 1
        if self.create_bucket_error:
            raise _FakeClientError(self.create_bucket_error)
        if Bucket in self.buckets:
            raise _FakeClientError("BucketAlreadyOwnedByYou")
        self.buckets.add(Bucket)

    def put_object(self, Bucket: str, Key: str, Body: bytes) -> None:  # noqa: N803
        self.objects[Key] = bytes(Body)

    def get_object(self, Bucket: str, Key: str) -> dict:  # noqa: N803
        if Key not in self.objects:
            raise _FakeClientError("NoSuchKey")
        return {"Body": io.BytesIO(self.objects[Key])}

    def delete_object(self, Bucket: str, Key: str) -> None:  # noqa: N803
        self.objects.pop(Key, None)  # idempotent, like real S3

    def head_object(self, Bucket: str, Key: str) -> None:  # noqa: N803
        if Key not in self.objects:
            raise _FakeClientError("404")


@pytest.fixture()
def fake_s3(monkeypatch: pytest.MonkeyPatch) -> _FakeS3Client:
    """Install stub boto3/botocore modules and return the fake client."""
    client = _FakeS3Client()

    boto3_mod = ModuleType("boto3")
    boto3_mod.client = lambda service, **kwargs: client  # type: ignore[attr-defined]

    botocore_config_mod = ModuleType("botocore.config")

    class _Config:
        def __init__(self, **kwargs: object) -> None:
            self.kwargs = kwargs

    botocore_config_mod.Config = _Config  # type: ignore[attr-defined]

    botocore_exceptions_mod = ModuleType("botocore.exceptions")
    botocore_exceptions_mod.ClientError = _FakeClientError  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "boto3", boto3_mod)
    monkeypatch.setitem(sys.modules, "botocore", ModuleType("botocore"))
    monkeypatch.setitem(sys.modules, "botocore.config", botocore_config_mod)
    monkeypatch.setitem(sys.modules, "botocore.exceptions", botocore_exceptions_mod)
    return client


def _make_storage(**overrides: object) -> S3Storage:
    kwargs = {
        "endpoint_url": "http://localhost:9000",
        "bucket": "deepresearch",
        "access_key": "minioadmin",
        "secret_key": "minioadmin",
    }
    kwargs.update(overrides)
    return S3Storage(**kwargs)  # type: ignore[arg-type]


def test_save_open_exists_delete(fake_s3: _FakeS3Client) -> None:
    storage = _make_storage()
    key = "originals/org1/ws1/doc1/file.md"
    assert not storage.exists(key)
    assert storage.save(key, b"hello") == key
    assert storage.exists(key)
    with storage.open(key) as handle:
        assert handle.read() == b"hello"
    assert storage.read_bytes(key) == b"hello"
    storage.delete(key)
    assert not storage.exists(key)
    storage.delete(key)  # deleting twice is tolerated


def test_open_missing_raises(fake_s3: _FakeS3Client) -> None:
    storage = _make_storage()
    with pytest.raises(StorageError, match="not found"):
        storage.open("originals/org/ws/doc/missing.md")


def test_key_layout_matches_local_storage(fake_s3: _FakeS3Client) -> None:
    storage = _make_storage()
    key = original_key(org_id="o", workspace_id="w", document_id="d", filename="a.pdf")
    pkey = parsed_key(org_id="o", workspace_id="w", document_id="d", filename="a.pdf")
    assert key == "originals/o/w/d/a.pdf"
    assert pkey == "parsed/o/w/d/a.md"
    storage.save(key, b"x")
    storage.save(pkey, b"y")
    assert fake_s3.objects["originals/o/w/d/a.pdf"] == b"x"
    assert fake_s3.objects["parsed/o/w/d/a.md"] == b"y"


def test_path_prefix_prepended(fake_s3: _FakeS3Client) -> None:
    storage = _make_storage(path_prefix="/tenant-a/")
    storage.save("originals/o/w/d/a.pdf", b"x")
    assert fake_s3.objects["tenant-a/originals/o/w/d/a.pdf"] == b"x"
    assert storage.exists("originals/o/w/d/a.pdf")


def test_traversal_keys_rejected(fake_s3: _FakeS3Client) -> None:
    storage = _make_storage()
    for bad in ("../x", "a/../../b", "/abs/path", "a\\b", ""):
        with pytest.raises(InvalidKeyError):
            storage.save(bad, b"x")


def test_bucket_auto_created_once(fake_s3: _FakeS3Client) -> None:
    storage = _make_storage()
    storage.save("originals/o/w/d/a.md", b"x")
    storage.save("originals/o/w/d/b.md", b"y")
    storage.exists("originals/o/w/d/c.md")
    assert fake_s3.create_bucket_calls == 1
    assert fake_s3.buckets == {"deepresearch"}


def test_bucket_already_exists_tolerated(fake_s3: _FakeS3Client) -> None:
    fake_s3.create_bucket_error = "BucketAlreadyOwnedByYou"
    storage = _make_storage()
    assert storage.save("originals/o/w/d/a.md", b"x") == "originals/o/w/d/a.md"

    fake_s3.create_bucket_error = "409"
    storage = _make_storage()
    assert storage.save("originals/o/w/d/a.md", b"x") == "originals/o/w/d/a.md"


def test_bucket_create_failure_raises(fake_s3: _FakeS3Client) -> None:
    fake_s3.create_bucket_error = "AccessDenied"
    storage = _make_storage()
    with pytest.raises(StorageError, match="cannot create bucket"):
        storage.save("originals/o/w/d/a.md", b"x")


# ---------------------------------------------------------------------------
# get_storage() factory
# ---------------------------------------------------------------------------


def _settings(**overrides: object) -> SimpleNamespace:
    base = {
        "storage_backend": "local",
        "upload_dir": "unused",
        "s3_endpoint_url": "http://localhost:9000",
        "s3_bucket": "deepresearch",
        "s3_access_key": "",
        "s3_secret_key": "",
        "s3_region": "us-east-1",
        "s3_path_prefix": "",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_factory_returns_local_storage(
    monkeypatch: pytest.MonkeyPatch, tmp_path,
) -> None:
    settings = _settings(storage_backend="local", upload_dir=str(tmp_path))
    monkeypatch.setattr(storage_module, "get_settings", lambda: settings)
    backend = storage_module.get_storage()
    assert isinstance(backend, LocalStorage)
    assert backend.root == tmp_path.resolve()


def test_factory_returns_s3_storage(
    monkeypatch: pytest.MonkeyPatch, fake_s3: _FakeS3Client,
) -> None:
    settings = _settings(storage_backend="s3", s3_bucket="docs")
    monkeypatch.setattr(storage_module, "get_settings", lambda: settings)
    backend = storage_module.get_storage()
    assert isinstance(backend, S3Storage)
    assert backend.bucket == "docs"


def test_factory_unknown_backend_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(storage_backend="gcs")
    monkeypatch.setattr(storage_module, "get_settings", lambda: settings)
    with pytest.raises(StorageError, match="unknown storage_backend"):
        storage_module.get_storage()
