"""Machine-readable source/license registry + rights policy enforcement.

All collection and all external API calls pass through this module. The rules are
deliberately conservative and are covered by tests (tests/test_registry.py).
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, ConfigDict

from .config import Settings, get_settings
from .logging import get_logger
from .models import DocumentType, Rights, RightsStatus, SourceSpec

log = get_logger(__name__)

OPEN_RIGHTS = {RightsStatus.OFFICIAL_WORK, RightsStatus.OPEN_LICENSE, RightsStatus.PUBLIC_DOMAIN}


class PolicyError(RuntimeError):
    """Raised when an action would violate the source/license policy."""


class LicenseEntry(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str = ""
    rights_status: RightsStatus = RightsStatus.UNKNOWN
    redistribution_allowed: bool = False
    external_api_allowed: bool = False
    attribution_required: bool = False
    notes: str | None = None

    def as_rights(self) -> Rights:
        return Rights(
            license=self.id,
            rights_status=self.rights_status,
            redistribution_allowed=self.redistribution_allowed,
            external_api_allowed=self.external_api_allowed,
            attribution_required=self.attribution_required,
        )


class ManifestEntry(BaseModel):
    model_config = ConfigDict(extra="allow")

    url: str
    title: str
    document_type: DocumentType = DocumentType.OTHER
    language: str = "de"
    license: str | None = None
    verified_at: str | None = None
    exam_year: int | None = None
    exam_session: str | None = None
    module: str | None = None
    law_name: str | None = None
    notes: str | None = None


class SourceRegistry:
    def __init__(self, sources_dir: Path | str = "sources", settings: Settings | None = None):
        self.sources_dir = Path(sources_dir)
        self.settings = settings or get_settings()
        self.sources: dict[str, SourceSpec] = {}
        self.licenses: dict[str, LicenseEntry] = {}
        self.load()

    # ------------------------------------------------------------------ load
    def load(self) -> None:
        self.sources = {}
        self.licenses = {}
        for path in sorted(self.sources_dir.glob("*.yaml")):
            if path.name == "licenses.yaml":
                self._load_licenses(path)
            elif path.name in {"official_sources.yaml", "open_access.yaml", "textbooks.yaml"}:
                self._load_sources(path)
        if not self.licenses:
            log.warning("No license registry found at %s", self.sources_dir / "licenses.yaml")

    def _load_licenses(self, path: Path) -> None:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for item in data.get("licenses", []):
            entry = LicenseEntry.model_validate(item)
            self.licenses[entry.id] = entry

    def _load_sources(self, path: Path) -> None:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for item in data.get("sources", []) or []:
            spec = SourceSpec.model_validate(item)
            self.sources[spec.id] = spec
        # textbooks/open_access use different top-level keys; register metadata only
        for key in ("candidates", "repositories"):
            for item in data.get(key, []) or []:
                spec_id = item.get("id")
                if spec_id and spec_id not in self.sources:
                    self.sources[spec_id] = SourceSpec(
                        id=spec_id,
                        name=item.get("title") or item.get("name") or spec_id,
                        organization=item.get("publisher") or "",
                        homepage=item.get("homepage"),
                        kind="commercial" if key == "candidates" else "open_access",
                        status=item.get("status") or item.get("api_status") or "needs_verification",
                        license="unknown",
                        rights_status=RightsStatus.UNKNOWN,
                        redistribution_allowed=False,
                        external_api_allowed=False,
                        allowed_hosts=[],
                    )

    # --------------------------------------------------------------- access
    def source(self, source_id: str) -> SourceSpec:
        if source_id not in self.sources:
            raise PolicyError(f"Unknown source_id '{source_id}' (not in {self.sources_dir})")
        return self.sources[source_id]

    def license(self, license_id: str | None) -> LicenseEntry:
        if not license_id:
            return self.licenses.get("unknown", LicenseEntry(id="unknown"))
        entry = self.licenses.get(license_id)
        if entry is None:
            log.warning("Unknown license id '%s' -> treated as unknown rights", license_id)
            return LicenseEntry(id="unknown")
        return entry

    def rights(self, source_id: str, license_id: str | None = None) -> Rights:
        """Rights for a document. License registry wins over the source default."""
        src = self.source(source_id)
        effective_license = license_id or src.license
        if license_id and license_id != src.license:
            # A per-document license may grant more than the default, but the source
            # policy is still a hard ceiling (verified hosts, rights decisions).
            rights = self.license(license_id).as_rights()
            rights.redistribution_allowed = (
                rights.redistribution_allowed and src.redistribution_allowed
            )
            rights.external_api_allowed = rights.external_api_allowed and src.external_api_allowed
            if src.rights_status == RightsStatus.UNKNOWN:
                rights.redistribution_allowed = False
                rights.external_api_allowed = False
            return rights
        rights = self.license(effective_license).as_rights()
        # Never let a source entry be *less* restrictive than its license.
        rights.redistribution_allowed = rights.redistribution_allowed and src.redistribution_allowed
        rights.external_api_allowed = rights.external_api_allowed and src.external_api_allowed
        rights.rights_status = src.rights_status
        if src.rights_status == RightsStatus.UNKNOWN:
            rights.external_api_allowed = False
            rights.redistribution_allowed = False
        return rights

    # --------------------------------------------------------------- policy
    def check_host(self, url: str, source_id: str) -> None:
        src = self.source(source_id)
        host = (urlparse(url).hostname or "").lower()
        allowed = [h.lower() for h in src.allowed_hosts]
        if not allowed:
            raise PolicyError(
                f"Source '{source_id}' has no verified allowed_hosts; refusing to fetch {url}"
            )
        if not any(host == h or host.endswith("." + h) for h in allowed):
            raise PolicyError(f"Host '{host}' is not allowed for source '{source_id}' (allowed: {allowed})")

    def is_external_api_allowed(
        self,
        rights: Rights,
        per_document_override: bool | None = None,
        settings: Settings | None = None,
    ) -> bool:
        settings = settings or self.settings
        if settings.private_mode:
            return False
        if per_document_override is not None:
            return bool(per_document_override)
        if rights.rights_status in OPEN_RIGHTS and rights.external_api_allowed:
            return True
        return bool(settings.allow_external_api_by_default)

    def require_external_api_allowed(self, rights: Rights, per_document_override: bool | None = None) -> None:
        if not self.is_external_api_allowed(rights, per_document_override):
            raise PolicyError(
                f"Document under license '{rights.license}' (status={rights.rights_status}) may not be "
                "sent to an external API. Either use a local provider or opt in explicitly "
                "(`wpxr rights set <document_id> --external-api allow --acknowledge`)."
            )

    # ------------------------------------------------------------------ data
    @property
    def laws(self) -> list[dict]:
        out: list[dict] = []
        for src in self.sources.values():
            for law in src.laws:
                item = law.model_dump()
                item["source_id"] = src.id
                out.append(item)
        return out

    def law(self, abbr: str) -> dict | None:
        needle = abbr.strip().lower()
        for item in self.laws:
            if str(item.get("abbr", "")).lower() == needle or str(item.get("slug", "")).lower() == needle:
                return item
        return None

    def eurlex_acts(self) -> list[dict]:
        src = self.sources.get("eurlex")
        return list(src.acts) if src else []

    def manifest(self, path: Path | str, source_id: str | None = None) -> tuple[str, list[ManifestEntry]]:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        sid = source_id or data.get("source_id")
        if not sid:
            raise PolicyError(f"Manifest {path} has no source_id")
        self.source(sid)  # validates existence
        entries = [ManifestEntry.model_validate(item) for item in data.get("documents", []) or []]
        if not entries:
            raise PolicyError(f"Manifest {path} contains no documents")
        return sid, entries

    def summary(self) -> list[dict]:
        return [
            {
                "id": s.id,
                "name": s.name,
                "kind": s.kind,
                "status": s.status,
                "verified_at": s.verified_at,
                "license": s.license,
                "rights_status": s.rights_status,
                "redistribution_allowed": s.redistribution_allowed,
                "external_api_allowed": s.external_api_allowed,
                "endpoints": len(s.endpoints),
                "laws": len(s.laws),
                "notes": s.notes,
            }
            for s in sorted(self.sources.values(), key=lambda x: x.id)
        ]
