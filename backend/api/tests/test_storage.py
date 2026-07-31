"""Tests for app.services.storage."""
from __future__ import annotations

from pathlib import Path

import pytest

from app.services.storage import (
    InvalidKeyError,
    LocalStorage,
    StorageError,
    build_key,
    original_key,
    parsed_key,
    sanitize_filename,
)


def test_save_open_exists_delete(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path / "uploads")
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


def test_open_missing_raises(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path / "uploads")
    with pytest.raises(StorageError, match="not found"):
        storage.open("originals/org/ws/doc/missing.md")


def test_key_namespacing_layout(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path / "uploads")
    key = original_key(org_id="o", workspace_id="w", document_id="d", filename="a.pdf")
    assert key == "originals/o/w/d/a.pdf"
    pkey = parsed_key(org_id="o", workspace_id="w", document_id="d", filename="a.pdf")
    assert pkey == "parsed/o/w/d/a.md"
    storage.save(key, b"x")
    storage.save(pkey, b"y")
    assert (storage.root / "originals/o/w/d/a.pdf").is_file()
    assert (storage.root / "parsed/o/w/d/a.md").is_file()


def test_filename_sanitization() -> None:
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename("my file (final).pdf") == "my_file_final.pdf"
    assert sanitize_filename("") == "upload"
    assert sanitize_filename("..") == "upload"


def test_traversal_keys_rejected(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path / "uploads")
    for bad in ("../x", "a/../../b", "/abs/path", "a\\b", ""):
        with pytest.raises(InvalidKeyError):
            storage.save(bad, b"x")  # type: ignore[arg-type]
    with pytest.raises(InvalidKeyError):
        build_key("originals", org_id="..", workspace_id="w", document_id="d", filename="f")


def test_delete_prunes_empty_directories(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path / "uploads")
    key = "originals/o/w/d/f.md"
    storage.save(key, b"x")
    storage.delete(key)
    assert not (storage.root / "originals").exists()
