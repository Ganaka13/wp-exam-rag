"""Legal version management.

Reality check (important, see docs/architecture.md):
  * gesetze-im-internet.de publishes only the *currently consolidated* text.
  * Its XML has no `valid_from`. We store `standangabe` verbatim and the GII
    `builddate` as version evidence; we never fabricate amendment dates.
  * When a newer snapshot is harvested, the older snapshot's `valid_to` is set to the
    retrieval timestamp and explicitly marked as inferred, not authoritative.
  * If a requested exam date has no archived version, the system must say so. It must
    never silently present the current law as the law applicable in the past.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from ..logging import get_logger
from ..models import DocumentRecord
from ..store.db import Database
from ..util import iso_now
from .xml_parser import ParsedLaw

log = get_logger(__name__)


@dataclass
class LegalContext:
    applicable_date: str | None = None
    basis: str = "current"
    warnings: list[str] = field(default_factory=list)


def parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def resolve_applicable_date(exam_year: int | None, exam_date: str | None) -> LegalContext:
    """An exam year alone does NOT determine the applicable law version."""
    ctx = LegalContext()
    parsed = parse_iso_date(exam_date)
    if parsed:
        ctx.applicable_date = parsed.isoformat()
        ctx.basis = "explicit_exam_date"
        return ctx
    if exam_year:
        ctx.basis = "unknown"
        ctx.warnings.append(
            f"Für das Prüfungsjahr {exam_year} wurde kein konkretes Prüfungsdatum angegeben. "
            "Das anwendbare Rechtsrecht ergibt sich nicht allein aus dem Jahr "
            "(siehe Prüfungsangaben/Rechtsvorschriften). Es werden die verfügbaren Fassungen "
            "verwendet; historische Fassungen können fehlen."
        )
    return ctx


def record_law_snapshot(db: Database, doc: DocumentRecord, parsed: ParsedLaw) -> dict:
    """Persist a law snapshot. Returns the version row (with coverage metadata)."""
    retrieved = doc.retrieved_at or iso_now()
    version = doc.version or parsed.version
    evidence_parts = [parsed.version_evidence] if parsed.version_evidence else []
    if parsed.builddate:
        evidence_parts.append(f"gii builddate {parsed.builddate}")
    evidence = " | ".join(p for p in evidence_parts if p)

    row = {
        "law_slug": doc.law_slug or "",
        "law_name": parsed.jurabk or doc.law_name,
        "version": version,
        "valid_from": doc.valid_from,
        "valid_to": doc.valid_to,
        "sha256": doc.sha256,
        "document_id": doc.document_id,
        "retrieved_at": retrieved,
        "evidence": evidence,
    }
    db.add_law_version(row)
    superseded = db.supersede_older_versions(doc.law_slug or "", retrieved, doc.sha256)
    if superseded:
        log.info("marked %s older snapshot(s) of %s as superseded", superseded, doc.law_slug)
    return row


def version_warnings(
    db: Database,
    law_slugs: list[str],
    legal_date: str | None,
) -> list[str]:
    """Warn when the requested date is not covered by an archived version."""
    warnings: list[str] = []
    for slug in sorted(set(slug for slug in law_slugs if slug)):
        if not legal_date:
            continue
        resolved = db.resolve_law_version(slug, legal_date)
        rows = db.law_versions(slug)
        if resolved is None:
            if rows:
                warnings.append(
                    f"Keine archivierte Fassung von '{slug}' für den Stichtag {legal_date} vorhanden. "
                    "Die verwendeten Auszüge können aus einer anderen Fassung stammen; "
                    "eine historische Fassung ist NICHT nachgewiesen."
                )
            else:
                warnings.append(
                    f"Für '{slug}' ist keine Versionshistorie vorhanden; der Rechtsstand ist nicht verifiziert."
                )
    return warnings


def compare_versions(db: Database, law_slug: str, date_a: str, date_b: str) -> dict:
    """Metadata-level comparison; no text diff without archived texts."""
    a = db.resolve_law_version(law_slug, date_a)
    b = db.resolve_law_version(law_slug, date_b)
    return {
        "law_slug": law_slug,
        "a": {"date": date_a, "version": a},
        "b": {"date": date_b, "version": b},
        "same_snapshot": bool(a and b and a["sha256"] == b["sha256"]),
        "note": (
            "Nur Metadaten-Vergleich. Ein Volltext-Diff ist erst möglich, wenn beide "
            "Fassungen als Dokument archiviert wurden (derzeit nur konsolidierte Fassung)."
        ),
    }
