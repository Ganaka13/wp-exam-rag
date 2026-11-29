"""HTTP helpers shared by remote providers (retries, SSE parsing, redaction)."""

from __future__ import annotations

import json
import random
import time
from collections.abc import Iterator
from typing import Any

import httpx

from .base import ProviderError

RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


def post_json(
    client: httpx.Client,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
    max_retries: int = 3,
    provider: str = "provider",
) -> dict:
    last_error: str | None = None
    for attempt in range(1, max_retries + 2):
        try:
            resp = client.post(url, headers=headers, json=json_body)
        except httpx.HTTPError as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            _sleep(attempt)
            continue
        if resp.status_code in RETRY_STATUS and attempt <= max_retries:
            last_error = f"HTTP {resp.status_code}: {resp.text[:300]}"
            retry_after = resp.headers.get("Retry-After")
            _sleep(attempt, float(retry_after) if retry_after and retry_after.isdigit() else None)
            continue
        if resp.status_code >= 400:
            raise ProviderError(
                f"{provider} API error HTTP {resp.status_code}: {resp.text[:500]} "
                f"(url={url}, model present in request)"
            )
        try:
            return resp.json()
        except json.JSONDecodeError as exc:
            raise ProviderError(f"{provider} returned non-JSON response: {resp.text[:300]}") from exc
    raise ProviderError(f"{provider} request failed after {max_retries + 1} attempts: {last_error}")


def iter_sse_json(resp: httpx.Response) -> Iterator[dict]:
    """Yield JSON payloads from a `text/event-stream` response."""
    for line in resp.iter_lines():
        if not line:
            continue
        line = line.strip()
        if line.startswith("data:"):
            data = line[5:].strip()
        elif line.startswith("{"):
            data = line
        else:
            continue
        if data == "[DONE]":
            return
        try:
            yield json.loads(data)
        except json.JSONDecodeError:
            continue


def _sleep(attempt: int, retry_after: float | None = None) -> None:
    delay = retry_after if retry_after is not None else min(30.0, 0.8 * (2 ** (attempt - 1)))
    time.sleep(delay + random.uniform(0, 0.25))


def bearer_headers(api_key: str | None, extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if extra:
        headers.update(extra)
    return headers
