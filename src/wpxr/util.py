"""Small shared helpers (no project-specific logic)."""

from __future__ import annotations

import hashlib
import re
import unicodedata
import uuid
from datetime import UTC, datetime
from pathlib import Path

_WS_RE = re.compile(r"[ \t\u00a0]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_NAMESPACE = uuid.UUID("6f1c2a6e-6f2a-4a3e-9d0b-2f5b7c1d8e44")


def utcnow() -> datetime:
    return datetime.now(UTC)


def iso_now() -> str:
    return utcnow().replace(microsecond=0).isoformat()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def stable_uuid(*parts: object) -> str:
    """Deterministic UUIDv5 for stable document/chunk ids."""
    raw = "\x1f".join(str(p) for p in parts)
    return str(uuid.uuid5(_NAMESPACE, raw))


def slugify(value: str, max_len: int = 80) -> str:
    value = unicodedata.normalize("NFKD", value)
    value = value.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    value = value.encode("ascii", "ignore").decode("ascii").lower()
    value = _SLUG_RE.sub("-", value).strip("-")
    return value[:max_len].rstrip("-")


def normalize_space(text: str) -> str:
    """Collapse horizontal whitespace, keep paragraph breaks."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _WS_RE.sub(" ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    return _MULTI_NL_RE.sub("\n\n", text).strip()


def estimate_tokens(text: str) -> int:
    """Cheap multilingual token estimate (no tokenizer dependency).

    German legal text is ~3.5-4 chars/token; Chinese is ~1.5-2 chars/token.
    Used only for context budgeting, always rounded up.
    """
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    latin = len(text) - cjk
    return max(1, int(cjk / 1.6 + latin / 3.8))


def guess_language(text: str) -> str:
    """Very small heuristic language guess: de / zh / en / unknown."""
    if not text:
        return "unknown"
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    if cjk >= max(2, len(text) * 0.05):
        return "zh"
    lowered = f" {text.lower()} "
    de_markers = (" der ", " die ", " das ", " und ", " nicht ", " ist ", " eine ", " gemäß ", " absatz ")
    en_markers = (" the ", " and ", " of ", " is ", " are ", " with ", " section ")
    de = sum(lowered.count(m) for m in de_markers)
    en = sum(lowered.count(m) for m in en_markers) + sum(lowered.count(f" {w} ") for w in ("shall", "may", "must"))
    if de > en:
        return "de"
    if en > de:
        return "en"
    return "unknown"


def truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "…"


def chunked(items: list, size: int):
    for start in range(0, len(items), size):
        yield items[start : start + size]
