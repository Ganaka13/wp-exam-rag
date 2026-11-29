"""Legal version handling: snapshots, supersession, honest warnings."""


from wpxr.ingestion.versioning import (
    compare_versions,
    record_law_snapshot,
    resolve_applicable_date,
    version_warnings,
)
from wpxr.ingestion.xml_parser import parse_gii_law
from wpxr.models import DocumentRecord


def _doc(document_id: str, sha: str, retrieved: str) -> DocumentRecord:
    return DocumentRecord(
        document_id=document_id,
        title="Handelsgesetzbuch",
        document_type="law",
        source_id="gesetze-im-internet",
        sha256=sha,
        retrieved_at=retrieved,
        law_name="HGB",
        law_slug="hgb",
        license="official-work-de",
        rights_status="official_work",
        redistribution_allowed=True,
        external_api_allowed=True,
    )


def test_snapshot_supersession_is_marked_inferred(db):
    first = _doc("d1", "a" * 64, "2025-01-01T00:00:00+00:00")
    second = _doc("d2", "b" * 64, "2026-01-01T00:00:00+00:00")
    parsed = parse_gii_law(b'<dokumente builddate="1"><norm><metadaten><jurabk>HGB</jurabk></metadaten></norm></dokumente>')
    record_law_snapshot(db, first, parsed)
    record_law_snapshot(db, second, parsed)

    versions = db.law_versions("hgb")
    assert len(versions) == 2
    old = [v for v in versions if v["document_id"] == "d1"][0]
    new = [v for v in versions if v["document_id"] == "d2"][0]
    assert old["valid_to"] == "2026-01-01T00:00:00+00:00"
    assert "inferred" in (old["evidence"] or "")
    assert new["valid_to"] is None


def test_resolve_by_date_matches_snapshot(db):
    parsed = parse_gii_law(b'<dokumente builddate="1"><norm><metadaten><jurabk>HGB</jurabk></metadaten></norm></dokumente>')
    record_law_snapshot(db, _doc("d1", "a" * 64, "2025-01-01T00:00:00+00:00"), parsed)
    record_law_snapshot(db, _doc("d2", "b" * 64, "2026-01-01T00:00:00+00:00"), parsed)

    assert db.resolve_law_version("hgb", "2024-06-01") is None
    resolved = db.resolve_law_version("hgb", "2025-06-01")
    assert resolved and resolved["document_id"] == "d1"
    resolved = db.resolve_law_version("hgb", "2026-06-01")
    assert resolved and resolved["document_id"] == "d2"


def test_exam_year_alone_does_not_set_a_legal_date():
    ctx = resolve_applicable_date(2012, None)
    assert ctx.applicable_date is None
    assert ctx.basis == "unknown"
    assert ctx.warnings and "Prüfungsjahr 2012" in ctx.warnings[0]

    ctx = resolve_applicable_date(2012, "2012-11-28")
    assert ctx.applicable_date == "2012-11-28"
    assert ctx.basis == "explicit_exam_date"
    assert not ctx.warnings


def test_missing_history_produces_warning(db):
    parsed = parse_gii_law(b'<dokumente builddate="1"><norm><metadaten><jurabk>HGB</jurabk></metadaten></norm></dokumente>')
    record_law_snapshot(db, _doc("d2", "b" * 64, "2026-01-01T00:00:00+00:00"), parsed)
    warnings = version_warnings(db, ["hgb"], "2012-11-28")
    assert warnings and "Keine archivierte Fassung" in warnings[0]
    assert version_warnings(db, ["hgb"], None) == []


def test_compare_versions_reports_metadata_only(db):
    parsed = parse_gii_law(b'<dokumente builddate="1"><norm><metadaten><jurabk>HGB</jurabk></metadaten></norm></dokumente>')
    record_law_snapshot(db, _doc("d2", "b" * 64, "2026-01-01T00:00:00+00:00"), parsed)
    result = compare_versions(db, "hgb", "2020-01-01", "2026-06-01")
    assert result["same_snapshot"] is False
    assert "Metadaten" in result["note"]
