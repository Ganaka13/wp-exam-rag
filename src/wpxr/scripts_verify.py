"""Source inventory generation (Phase 0 deliverable).

Default: static validation of the registry. With `network=True`, each endpoint is
checked with a real HTTP request (no downloads: the response body is not read).
"""

from __future__ import annotations

from datetime import date
from urllib.parse import urlparse

import httpx

from .config import Settings
from .logging import get_logger
from .models import RightsStatus
from .registry import SourceRegistry

log = get_logger(__name__)

FIELDS = [
    "source_id",
    "source_name",
    "source_status",
    "endpoint_id",
    "url",
    "format",
    "document_type",
    "endpoint_verified_in_registry",
    "http_status",
    "live_ok",
    "license",
    "rights_status",
    "redistribution_allowed",
    "external_api_allowed",
    "verified_at",
    "checked_at",
    "notes",
]


def _check_url(client: httpx.Client, url: str, timeout: float) -> tuple[int | None, str]:
    try:
        with client.stream("GET", url, timeout=timeout) as resp:
            status = resp.status_code
            ctype = resp.headers.get("Content-Type", "")
            return status, ctype
    except httpx.HTTPError as exc:
        return None, f"{type(exc).__name__}: {exc}"


def verify_registry(settings: Settings, network: bool = False, timeout: float = 20.0) -> list[dict]:
    registry = SourceRegistry(settings.sources_dir, settings)
    rows: list[dict] = []
    client = (
        httpx.Client(
            headers={"User-Agent": settings.fetch_user_agent, "Accept-Language": "de,en;q=0.8"},
            follow_redirects=True,
        )
        if network
        else None
    )
    try:
        for source in sorted(registry.sources.values(), key=lambda s: s.id):
            endpoints = source.endpoints or []
            if not endpoints:
                rows.append(
                    {
                        "source_id": source.id,
                        "source_name": source.name,
                        "source_status": source.status,
                        "endpoint_id": "",
                        "url": source.homepage or "",
                        "format": "",
                        "document_type": "",
                        "endpoint_verified_in_registry": False,
                        "http_status": "",
                        "live_ok": "",
                        "license": source.license,
                        "rights_status": str(source.rights_status),
                        "redistribution_allowed": source.redistribution_allowed,
                        "external_api_allowed": source.external_api_allowed,
                        "verified_at": source.verified_at or "",
                        "checked_at": date.today().isoformat(),
                        "notes": "no verified endpoint; curated manifest or manual research required",
                    }
                )
                continue
            for endpoint in endpoints:
                url = endpoint.url or endpoint.url_template or ""
                http_status: int | None = None
                live_ok: bool | str = ""
                notes = ""
                if network and url and "{" not in url:
                    http_status, detail = _check_url(client, url, timeout)
                    live_ok = http_status is not None and http_status < 400
                    notes = detail
                elif network and "{" in url:
                    notes = "templated URL; not live-checked"
                rows.append(
                    {
                        "source_id": source.id,
                        "source_name": source.name,
                        "source_status": source.status,
                        "endpoint_id": endpoint.id,
                        "url": url,
                        "format": endpoint.format or "",
                        "document_type": endpoint.document_type or "",
                        "endpoint_verified_in_registry": endpoint.verified,
                        "http_status": http_status if http_status is not None else "",
                        "live_ok": live_ok,
                        "license": source.license,
                        "rights_status": str(source.rights_status),
                        "redistribution_allowed": source.redistribution_allowed,
                        "external_api_allowed": source.external_api_allowed,
                        "verified_at": source.verified_at or "",
                        "checked_at": date.today().isoformat(),
                        "notes": notes,
                    }
                )
        # Laws with verified slugs are individual, fetchable resources: list them too.
        for law in registry.laws:
            if not law.get("slug"):
                continue
            rows.append(
                {
                    "source_id": "gesetze-im-internet",
                    "source_name": "Gesetze im Internet",
                    "source_status": "verified",
                    "endpoint_id": f"law:{law['abbr']}",
                    "url": f"https://www.gesetze-im-internet.de/{law['slug']}/xml.zip",
                    "format": "zip",
                    "document_type": "law",
                    "endpoint_verified_in_registry": True,
                    "http_status": "",
                    "live_ok": "",
                    "license": "official-work-de",
                    "rights_status": str(RightsStatus.OFFICIAL_WORK),
                    "redistribution_allowed": True,
                    "external_api_allowed": True,
                    "verified_at": "2026-11-28",
                    "checked_at": date.today().isoformat(),
                    "notes": "slug verified by HTTP 200 on 2026-11-28",
                }
            )
    finally:
        if client:
            client.close()
    return rows


def endpoint_host(url: str) -> str:
    return urlparse(url).hostname or ""
