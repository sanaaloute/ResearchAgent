"""Virus-scan hook for uploaded files.

When ``clamav_host`` is configured the file is streamed to a ClamAV daemon
over a TCP socket using the ``INSTREAM`` protocol (no extra dependency).
When no host is configured the hook is a deliberate no-op, so deployments
without ClamAV still work and the call sites stay identical.
"""
from __future__ import annotations

import socket
import struct
from pathlib import Path

import structlog

from app.config import get_settings

logger = structlog.get_logger(__name__)

_CHUNK_SIZE = 64 * 1024
_TIMEOUT_SECONDS = 30.0


class VirusDetected(Exception):
    """The scanned file is infected."""

    def __init__(self, filename: str, signature: str) -> None:
        self.filename = filename
        self.signature = signature
        super().__init__(f"virus detected in {filename!r}: {signature}")


class VirusScanError(RuntimeError):
    """The scanner itself failed (connection, protocol)."""


def _scan_with_clamd(path: Path, host: str, port: int) -> None:
    try:
        with socket.create_connection((host, port), timeout=_TIMEOUT_SECONDS) as sock:
            sock.sendall(b"zINSTREAM\0")
            with path.open("rb") as handle:
                while chunk := handle.read(_CHUNK_SIZE):
                    sock.sendall(struct.pack("!I", len(chunk)) + chunk)
            sock.sendall(struct.pack("!I", 0))
            response = b""
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                response += data
    except OSError as exc:
        raise VirusScanError(f"cannot reach ClamAV at {host}:{port}: {exc}") from exc

    verdict = response.decode("utf-8", errors="replace").strip()
    if "FOUND" in verdict:
        signature = verdict.rsplit(":", 1)[-1].replace("FOUND", "").strip()
        raise VirusDetected(path.name, signature or verdict)
    if "OK" not in verdict:
        raise VirusScanError(f"unexpected ClamAV response for {path.name!r}: {verdict!r}")


def scan_file(path: str | Path) -> None:
    """Scan ``path`` for viruses.

    No-op when ``clamav_host`` is empty.  Raises :class:`VirusDetected` when
    infected and :class:`VirusScanError` when the scanner is unreachable.
    """
    settings = get_settings()
    file_path = Path(path)
    if not settings.clamav_host:
        logger.debug("virus_scan_skipped", filename=file_path.name, reason="clamav_host not set")
        return
    logger.info("virus_scan_started", filename=file_path.name, host=settings.clamav_host)
    _scan_with_clamd(file_path, settings.clamav_host, settings.clamav_port)
    logger.info("virus_scan_clean", filename=file_path.name)
