"""Collector framework: policy checks, rate limiting, robots.txt, retries, dedupe.

No collector may fetch without going through `Fetcher`: it enforces the
source host allowlist, robots.txt, rate limits and rights metadata.
"""

from __future__ import annotations

import random
import time
import urllib.robotparser
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from ..config import Settings, get_settings
from ..logging import get_logger
from ..models import CollectReport, DocumentRecord, DocumentType, RightsStatus
from ..registry import PolicyError, SourceRegistry
from ..store.db import Database
from ..util import iso_now, sha256_bytes, slugify, stable_uuid, utcnow

log = get_logger(__name__)

RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}

CONTENT_TYPE_EXTENSIONS = (
    ("application/pdf", ".pdf"),
    ("application/zip", ".zip"),
    ("application/xhtml+xml", ".xhtml"),
    ("text/html", ".html"),
    ("application/xml", ".xml"),
    ("text/xml", ".xml"),
    ("application/json", ".json"),
    ("text/plain", ".txt"),
)


def _extension_for(content_type: str | None) -> str:
    ctype = (content_type or "").split(";")[0].strip().lower()
    for prefix, ext in CONTENT_TYPE_EXTENSIONS:
        if ctype == prefix:
            return ext
    return ".bin"


@dataclass
class FetchResult:
    url: str
    status_code: int
    content: bytes = b""
    content_type: str | None = None
    etag: str | None = None
    last_modified: str | None = None
    from_cache: bool = False
    sha256: str = ""
    attempts: int = 1

    @property
    def ok(self) -> bool:
        return self.status_code in (200, 206, 304)


@dataclass
class ResourceRef:
    url: str
    title: str = ""
    document_type: DocumentType = DocumentType.OTHER
    language: str = "de"
    extra: dict[str, Any] = field(default_factory=dict)


class RobotsCache:
    """robots.txt cache. Fails open only when robots.txt is unreachable (logged)."""

    def __init__(self, client: httpx.Client, user_agent: str, enabled: bool = True):
        self.client = client
        self.user_agent = user_agent
        self.enabled = enabled
        self._cache: dict[str, urllib.robotparser.RobotFileParser | None] = {}

    def fetch_parser(self, host: str, scheme: str) -> urllib.robotparser.RobotFileParser | None:
        if host in self._cache:
            return self._cache[host]
        url = f"{scheme}://{host}/robots.txt"
        parser: urllib.robotparser.RobotFileParser | None = None
        try:
            resp = self.client.get(url, timeout=20.0)
            if resp.status_code == 200:
                parser = urllib.robotparser.RobotFileParser()
                parser.parse(resp.text.splitlines())
            elif resp.status_code in (401, 403):
                parser = urllib.robotparser.RobotFileParser()
                parser.disallow_all = True
            else:
                parser = urllib.robotparser.RobotFileParser()
                parser.allow_all = True
        except httpx.HTTPError as exc:
            log.warning("robots.txt for %s unreachable (%s); proceeding without robots data", host, exc)
            parser = urllib.robotparser.RobotFileParser()
            parser.allow_all = True
        self._cache[host] = parser
        return parser

    def allowed(self, url: str) -> bool:
        if not self.enabled:
            return True
        parsed = urlparse(url)
        host = parsed.hostname or ""
        parser = self.fetch_parser(host, parsed.scheme or "https")
        if parser is None:
            return True
        return parser.can_fetch(self.user_agent, url)


class RateLimiter:
    def __init__(self, requests_per_second: float):
        self.min_interval = 1.0 / requests_per_second if requests_per_second > 0 else 0.0
        self._last: dict[str, float] = {}

    def wait(self, host: str) -> None:
        if self.min_interval <= 0:
            return
        now = time.monotonic()
        last = self._last.get(host, 0.0)
        delay = self.min_interval - (now - last)
        if delay > 0:
            time.sleep(delay)
        self._last[host] = time.monotonic()


class Fetcher:
    def __init__(self, settings: Settings, registry: SourceRegistry, db: Database | None = None):
        self.settings = settings
        self.registry = registry
        self.db = db
        self.limiter = RateLimiter(settings.fetch_rate_limit_rps)
        self.client = httpx.Client(
            headers={"User-Agent": settings.fetch_user_agent, "Accept-Language": "de,en;q=0.8"},
            follow_redirects=True,
            timeout=httpx.Timeout(settings.fetch_timeout_seconds, connect=30.0),
        )
        self.robots = RobotsCache(self.client, settings.fetch_user_agent, settings.fetch_respect_robots)
        self.request_count = 0
        self.bytes_total = 0

    def close(self) -> None:
        self.client.close()

    def get(
        self,
        url: str,
        source_id: str,
        headers: dict[str, str] | None = None,
        conditional: bool = True,
    ) -> FetchResult:
        self.registry.check_host(url, source_id)
        if not self.robots.allowed(url):
            raise PolicyError(f"robots.txt disallows fetching {url}")
        parsed = urlparse(url)
        host = parsed.hostname or ""
        req_headers = dict(headers or {})
        cached = self.db.get_fetch(url) if (self.db and conditional) else None
        if cached and cached.get("sha256"):
            if cached.get("etag"):
                req_headers["If-None-Match"] = cached["etag"]
            if cached.get("last_modified"):
                req_headers["If-Modified-Since"] = cached["last_modified"]

        attempts = 0
        last_error: Exception | None = None
        for attempt in range(1, self.settings.fetch_max_retries + 2):
            attempts = attempt
            self.limiter.wait(host)
            try:
                resp = self.client.get(url, headers=req_headers)
            except httpx.HTTPError as exc:
                last_error = exc
                self._backoff(attempt)
                continue
            self.request_count += 1
            if resp.status_code == 304:
                return FetchResult(
                    url=url,
                    status_code=304,
                    from_cache=True,
                    sha256=cached.get("sha256") if cached else "",
                    content_type=cached.get("content_type") if cached else None,
                    etag=cached.get("etag") if cached else None,
                    last_modified=cached.get("last_modified") if cached else None,
                    attempts=attempt,
                )
            if resp.status_code in RETRY_STATUS and attempt <= self.settings.fetch_max_retries:
                retry_after = resp.headers.get("Retry-After")
                self._backoff(attempt, float(retry_after) if retry_after and retry_after.isdigit() else None)
                last_error = httpx.HTTPStatusError(f"HTTP {resp.status_code}", request=resp.request, response=resp)
                continue
            content = resp.content
            self.bytes_total += len(content)
            result = FetchResult(
                url=url,
                status_code=resp.status_code,
                content=content,
                content_type=resp.headers.get("Content-Type"),
                etag=resp.headers.get("ETag"),
                last_modified=resp.headers.get("Last-Modified"),
                sha256=sha256_bytes(content),
                attempts=attempt,
            )
            if resp.status_code >= 400:
                raise httpx.HTTPStatusError(f"HTTP {resp.status_code} for {url}", request=resp.request, response=resp)
            return result
        raise httpx.HTTPError(f"fetch failed after {attempts} attempts: {url} ({last_error})")

    @staticmethod
    def _backoff(attempt: int, retry_after: float | None = None) -> None:
        delay = retry_after if retry_after is not None else min(30.0, 0.8 * (2 ** (attempt - 1)))
        time.sleep(delay + random.uniform(0, 0.3))


class CollectorContext:
    def __init__(
        self,
        settings: Settings | None = None,
        registry: SourceRegistry | None = None,
        db: Database | None = None,
    ):
        self.settings = settings or get_settings()
        self.settings.ensure_dirs()
        self.registry = registry or SourceRegistry(self.settings.sources_dir, self.settings)
        self.db = db or Database(self.settings.db_path)
        self.db.init_schema()
        self.fetcher = Fetcher(self.settings, self.registry, self.db)

    def close(self) -> None:
        self.fetcher.close()

    def __enter__(self) -> CollectorContext:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


class BaseCollector(ABC):
    source_id: str = ""
    subdir: str = ""
    eval_only: bool = False

    def __init__(self, ctx: CollectorContext):
        self.ctx = ctx
        self.settings = ctx.settings
        self.registry = ctx.registry
        self.db = ctx.db
        self.log = get_logger(f"wpxr.collectors.{self.__class__.__name__}")

    # ------------------------------------------------------------- interface
    @abstractmethod
    def discover(self) -> list[ResourceRef]:
        """Return documents that should exist locally (no downloads in dry-run)."""

    def collect(
        self,
        dry_run: bool = False,
        limit: int | None = None,
        force: bool = False,
        eval_only: bool = False,
    ) -> CollectReport:
        self.eval_only = eval_only
        report = CollectReport(source_id=self.source_id, dry_run=dry_run)
        refs = self.discover()
        report.discovered = len(refs)
        if limit is not None:
            refs = refs[:limit]
        for ref in refs:
            self._collect_one(ref, report, dry_run=dry_run, force=force)
        self.write_report(report)
        return report

    # ----------------------------------------------------------------- steps
    def _collect_one(self, ref: ResourceRef, report: CollectReport, dry_run: bool, force: bool) -> None:
        item: dict[str, Any] = {"url": ref.url, "title": ref.title}
        try:
            rights = self.registry.rights(self.source_id, ref.extra.get("license"))
            if dry_run:
                item["status"] = "planned"
                item["rights_status"] = str(rights.rights_status)
                report.items.append(item)
                return

            result = self.ctx.fetcher.get(
                ref.url,
                self.source_id,
                headers=ref.extra.get("headers"),
                conditional=not force and not self.eval_only,
            )
            if result.from_cache:
                report.unchanged += 1
                item.update(status="unchanged", sha256=result.sha256, http_status=result.status_code)
                existing = self.db.find_document_by_sha(result.sha256, self.source_id)
                if existing:
                    item["document_id"] = existing["document_id"]
                report.items.append(item)
                return

            doc = self.build_document(ref, result, rights)
            if self.eval_only:
                local_path = self.store_eval(ref, result)
                self._append_eval_manifest(doc, ref, local_path)
                self.db.record_fetch(
                    url=ref.url,
                    source_id=self.source_id,
                    document_id=None,
                    status="eval",
                    http_status=result.status_code,
                    sha256=doc.sha256,
                    etag=result.etag,
                    last_modified=result.last_modified,
                    content_type=result.content_type,
                    bytes=len(result.content),
                    attempts=result.attempts,
                )
                report.downloaded += 1
                report.bytes_total += len(result.content)
                item.update(
                    status="eval_downloaded",
                    bytes=len(result.content),
                    sha256=doc.sha256,
                    local_path=str(local_path),
                )
                self.log.info("stored eval-only %s -> %s", ref.url, local_path)
                report.items.append(item)
                return
            local_path = self.store(ref, result, doc)
            doc.local_path = str(local_path)
            self.db.upsert_document(doc)
            self.db.record_fetch(
                url=ref.url,
                source_id=self.source_id,
                document_id=doc.document_id,
                status="ok",
                http_status=result.status_code,
                sha256=doc.sha256,
                etag=result.etag,
                last_modified=result.last_modified,
                content_type=result.content_type,
                bytes=len(result.content),
                attempts=result.attempts,
            )
            report.downloaded += 1
            report.bytes_total += len(result.content)
            item.update(
                status="downloaded",
                document_id=doc.document_id,
                bytes=len(result.content),
                sha256=doc.sha256,
                http_status=result.status_code,
            )
            self.log.info("stored %s (%s bytes) -> %s", ref.url, len(result.content), doc.document_id)
        except PolicyError as exc:
            report.skipped_policy += 1
            item.update(status="skipped_policy", error=str(exc))
            self.log.warning("policy skip %s: %s", ref.url, exc)
        except (httpx.HTTPError, OSError, ValueError) as exc:
            report.failed += 1
            item.update(status="failed", error=str(exc))
            self.db.record_fetch(url=ref.url, source_id=self.source_id, status="error", error=str(exc))
            self.log.warning("failed %s: %s", ref.url, exc)
        report.items.append(item)

    def build_document(self, ref: ResourceRef, result: FetchResult, rights) -> DocumentRecord:
        extra = dict(ref.extra)
        extra.pop("headers", None)
        law_slug = extra.get("law_slug")
        media_type = (result.content_type or "").split(";")[0].strip() or None
        if ref.document_type == DocumentType.LAW and law_slug:
            document_id = stable_uuid(self.source_id, law_slug, result.sha256)
        else:
            document_id = stable_uuid(self.source_id, ref.url)
        title = ref.title or extra.get("title") or Path(urlparse(ref.url).path).stem
        return DocumentRecord(
            document_id=document_id,
            title=title,
            document_type=ref.document_type,
            source_id=self.source_id,
            source_url=ref.url,
            source_authority=self.registry.source(self.source_id).organization,
            language=ref.language,
            retrieved_at=iso_now(),
            sha256=result.sha256,
            media_type=media_type,
            license=rights.license,
            rights_status=rights.rights_status,
            redistribution_allowed=rights.redistribution_allowed,
            external_api_allowed=rights.external_api_allowed,
            law_name=extra.get("law_name"),
            law_slug=law_slug,
            section=extra.get("section"),
            version=extra.get("version") or result.etag,
            valid_from=extra.get("valid_from"),
            valid_to=extra.get("valid_to"),
            exam_year=extra.get("exam_year"),
            exam_session=extra.get("exam_session"),
            module=extra.get("module"),
            extra={
                k: v
                for k, v in extra.items()
                if k
                not in {
                    "law_name",
                    "law_slug",
                    "section",
                    "version",
                    "valid_from",
                    "valid_to",
                    "exam_year",
                    "exam_session",
                    "module",
                    "license",
                }
            },
        )

    def store(self, ref: ResourceRef, result: FetchResult, doc: DocumentRecord) -> Path:
        parsed = urlparse(ref.url)
        name = Path(parsed.path).name or "index"
        if not Path(name).suffix:
            name += _extension_for(result.content_type)
        base = self.settings.raw_dir / self.source_id / (self.subdir or "")
        law_slug = ref.extra.get("law_slug")
        if law_slug:
            base = base / law_slug
        base.mkdir(parents=True, exist_ok=True)
        target = base / self._safe_name(name)
        if target.suffix.lower() in {".html", ".htm", ".xhtml"}:
            # Many sources use generic filenames (inhalt.html, index.html) in different
            # directories; keep them apart with a short URL hash.
            target = base / f"{target.stem}-{sha256_bytes(ref.url.encode())[:8]}{target.suffix}"
        target.write_bytes(result.content)
        return target

    def store_eval(self, ref: ResourceRef, result: FetchResult) -> Path:
        """Store outside the knowledge base: data/eval/<source_id>/..."""
        parsed = urlparse(ref.url)
        name = Path(parsed.path).name or "index"
        if not Path(name).suffix:
            name += _extension_for(result.content_type)
        base = self.settings.eval_dir / self.source_id / (self.subdir or "")
        base.mkdir(parents=True, exist_ok=True)
        target = base / self._safe_name(name)
        if target.suffix.lower() in {".html", ".htm", ".xhtml"}:
            # Many sources use generic filenames (inhalt.html, index.html) in different
            # directories; keep them apart with a short URL hash.
            target = base / f"{target.stem}-{sha256_bytes(ref.url.encode())[:8]}{target.suffix}"
        target.write_bytes(result.content)
        return target

    def _append_eval_manifest(self, doc: DocumentRecord, ref: ResourceRef, local_path: Path) -> None:
        import json

        manifest = self.settings.eval_dir / self.source_id / "manifest.jsonl"
        payload = doc.model_dump()
        payload["local_path"] = str(local_path)
        payload["eval_only"] = True
        payload["source_url"] = ref.url
        payload["collected_at"] = iso_now()
        with manifest.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, ensure_ascii=False) + "\n")

    @staticmethod
    def _safe_name(name: str) -> str:
        name = name.replace("\\", "_").replace("/", "_")
        stem, _, suffix = name.rpartition(".")
        if not stem:
            return slugify(name) or "document"
        return f"{slugify(stem, 120) or 'document'}.{slugify(suffix, 10) or 'bin'}"

    def write_report(self, report: CollectReport) -> Path:
        out_dir = self.settings.reports_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = utcnow().strftime("%Y%m%dT%H%M%SZ")
        path = out_dir / f"collect_{self.source_id}_{stamp}.json"
        path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
        return path


def rights_summary(rights) -> dict[str, Any]:
    return {
        "license": rights.license,
        "rights_status": str(rights.rights_status),
        "redistribution_allowed": rights.redistribution_allowed,
        "external_api_allowed": rights.external_api_allowed,
    }


__all__ = [
    "BaseCollector",
    "CollectorContext",
    "FetchResult",
    "Fetcher",
    "ResourceRef",
    "RightsStatus",
    "rights_summary",
]
