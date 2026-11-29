"""Import locally acquired documents (BYOD). Never downloads anything."""

from __future__ import annotations

import shutil
from pathlib import Path

from .config import Settings, get_settings
from .models import DocumentRecord, DocumentType, RightsStatus
from .registry import SourceRegistry
from .store.db import Database
from .util import iso_now, sha256_file, slugify, stable_uuid

SUPPORTED_SUFFIXES = {".pdf", ".xml", ".zip", ".html", ".htm", ".xhtml", ".txt", ".md"}


class ImportError_(RuntimeError):
    pass


def import_file(
    path: Path | str,
    *,
    document_type: DocumentType = DocumentType.TEXTBOOK,
    title: str | None = None,
    language: str = "de",
    settings: Settings | None = None,
    db: Database | None = None,
    registry: SourceRegistry | None = None,
    external_api_allow: bool = False,
    acknowledge: bool = False,
) -> DocumentRecord:
    settings = settings or get_settings()
    settings.ensure_dirs()
    registry = registry or SourceRegistry(settings.sources_dir, settings)
    db = db or Database(settings.db_path)
    db.init_schema()

    path = Path(path)
    if not path.exists() or not path.is_file():
        raise ImportError_(f"file not found: {path}")
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ImportError_(f"unsupported file type '{suffix}' (supported: {sorted(SUPPORTED_SUFFIXES)})")
    if path.stat().st_size == 0:
        raise ImportError_("file is empty")

    sha = sha256_file(path)
    existing = db.find_document_by_sha(sha, "user-import")
    if existing:
        return DocumentRecord.model_validate(existing)

    rights = registry.rights("user-import", "byod-user")
    target_dir = settings.raw_dir / "user-import" / slugify(path.stem)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / path.name
    if target.resolve() != path.resolve():
        shutil.copy2(path, target)

    document_id = stable_uuid("user-import", path.name, sha)
    doc = DocumentRecord(
        document_id=document_id,
        title=title or path.stem.replace("_", " "),
        document_type=document_type,
        source_id="user-import",
        source_url=None,
        source_authority="user",
        language=language,
        retrieved_at=iso_now(),
        sha256=sha,
        local_path=str(target.resolve()),
        media_type=suffix.lstrip("."),
        license=rights.license,
        rights_status=rights.rights_status,
        redistribution_allowed=False,
        external_api_allowed=False,
        extra={"original_path": str(path.resolve()), "imported_at": iso_now()},
    )
    db.upsert_document(doc)
    if external_api_allow:
        if not acknowledge:
            raise ImportError_(
                "Refusing to allow external API transfer without --acknowledge. "
                "You must confirm that you hold the rights to send this document to a third-party API."
            )
        db.set_external_api_override(document_id, True, note="user acknowledged BYOD external API permission")
        doc.external_api_allowed = True
    return doc


def set_permission(
    document_id: str,
    allow: bool,
    *,
    acknowledge: bool = False,
    note: str | None = None,
    settings: Settings | None = None,
    db: Database | None = None,
) -> dict:
    settings = settings or get_settings()
    db = db or Database(settings.db_path)
    doc = db.get_document(document_id)
    if not doc:
        raise ImportError_(f"unknown document_id {document_id}")
    if allow and not acknowledge:
        raise ImportError_(
            "Refusing to enable external API transfer without --acknowledge. "
            "Public accessibility or personal copies do not automatically permit third-party processing."
        )
    if allow and str(doc.get("rights_status")) in {str(RightsStatus.LICENSED)}:
        # licensed material may still be allowed by the user's own license, but must be explicit
        note = (note or "") + " | licensed material: user confirmed their license permits this"
    db.set_external_api_override(document_id, allow, note=note)
    return db.get_document(document_id) or {}
