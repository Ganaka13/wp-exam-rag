"""Structured logging with secret redaction."""

from __future__ import annotations

import json
import logging
import re
import sys
from typing import Any

_SECRET_PATTERNS = [
    re.compile(r"\b(sk-[A-Za-z0-9_\-]{8,})\b"),
    re.compile(r"\b(sk-ant-[A-Za-z0-9_\-]{8,})\b"),
    re.compile(r"\b(AIza[0-9A-Za-z_\-]{20,})\b"),
    re.compile(r"(?i)\b(authorization\s*:\s*bearer\s+)(\S+)"),
    re.compile(r"(?i)\b(api[_-]?key[\"'=:\s]+)([^\s\"',]{6,})"),
]

_registered: set[str] = set()


def register_secret(value: str | None) -> None:
    if value and len(value) >= 4:
        _registered.add(value)


def redact(text: str) -> str:
    for secret in _registered:
        if secret in text:
            text = text.replace(secret, "***REDACTED***")
    for pattern in _SECRET_PATTERNS:
        if pattern.groups == 2:
            text = pattern.sub(lambda m: m.group(1) + "***REDACTED***", text)
        else:
            text = pattern.sub("***REDACTED***", text)
    return text


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:  # noqa: A003
        return redact(super().format(record))


class JsonFormatter(RedactingFormatter):
    def format(self, record: logging.LogRecord) -> str:  # noqa: A003
        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return redact(json.dumps(payload, ensure_ascii=False))


def setup_logging(level: str = "INFO", json_mode: bool = False, secrets: list[str] | None = None) -> None:
    for secret in secrets or []:
        register_secret(secret)
    root = logging.getLogger()
    root.setLevel(level.upper())
    for handler in list(root.handlers):
        root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        JsonFormatter() if json_mode else RedactingFormatter("%(levelname)s %(name)s: %(message)s")
    )
    root.addHandler(handler)
    for noisy in (
        "httpx",
        "httpx2",
        "httpcore",
        "sentence_transformers",
        "huggingface_hub",
        "transformers",
        "filelock",
        "urllib3",
    ):
        logging.getLogger(noisy).setLevel("WARNING")


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
