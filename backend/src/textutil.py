"""Shared text helpers."""
from __future__ import annotations

import re

_WS = re.compile(r"\s+")


def normalize_ws(text: str) -> str:
    """Collapse every whitespace run to a single space and strip the ends.

    Citation verification allows ONLY this normalization: an excerpt is
    authentic iff its normalized form is an exact contiguous substring of the
    normalized source document.
    """
    return _WS.sub(" ", text).strip()


def normalize_document(raw: str) -> str:
    """Normalize a whole document while preserving line structure.

    Each line is whitespace-collapsed individually and lines are re-joined
    with "\n".  This is the canonical form stored in ``Document.normalized_text``
    and used to compute section/chunk offsets.
    """
    return "\n".join(normalize_ws(line) for line in raw.splitlines())


# Tokenizer shared by BM25: latin words/numbers plus individual CJK characters.
_TOKEN = re.compile(r"[a-z0-9_\.\-%]+|[一-鿿]")


def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())
