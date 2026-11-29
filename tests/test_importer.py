"""BYOD import + per-document rights override."""

import pytest

from wpxr.importer import ImportError_, import_file, set_permission
from wpxr.ingestion.pipeline import IngestionPipeline
from wpxr.models import DocumentType


@pytest.fixture
def textbook(tmp_path):
    path = tmp_path / "skript.txt"
    path.write_text("Kapitel 1\n\nRückstellungen nach § 253 HGB sind zu bilden.\n", encoding="utf-8")
    return path


def test_import_denies_external_api_by_default(settings, db, registry, textbook):
    doc = import_file(
        textbook,
        document_type=DocumentType.TEXTBOOK,
        settings=settings,
        db=db,
        registry=registry,
    )
    assert doc.source_id == "user-import"
    assert doc.external_api_allowed is False
    assert doc.redistribution_allowed is False
    assert doc.rights_status.value == "user_declared"
    stored = db.get_document(doc.document_id)
    assert stored and stored["license"] == "byod-user"


def test_import_requires_acknowledgement_for_external_api(settings, db, registry, textbook):
    with pytest.raises(ImportError_, match="acknowledge"):
        import_file(
            textbook,
            settings=settings,
            db=db,
            registry=registry,
            external_api_allow=True,
            acknowledge=False,
        )


def test_acknowledged_override_updates_chunks(settings, db, registry, textbook):
    doc = import_file(textbook, settings=settings, db=db, registry=registry)
    pipeline = IngestionPipeline(settings=settings, db=db, registry=registry)
    pipeline.ingest_document(doc.document_id)
    assert all(
        not chunk["external_api_allowed"]
        for chunk in db.conn.execute("SELECT external_api_allowed FROM chunks")
    )
    updated = set_permission(
        doc.document_id, True, acknowledge=True, settings=settings, db=db, note="test"
    )
    assert updated["external_api_allowed"] is True
    assert all(
        chunk["external_api_allowed"]
        for chunk in db.conn.execute("SELECT external_api_allowed FROM chunks")
    )
    assert db.get_external_api_override(doc.document_id) is True


def test_import_duplicate_is_idempotent(settings, db, registry, textbook):
    first = import_file(textbook, settings=settings, db=db, registry=registry)
    second = import_file(textbook, settings=settings, db=db, registry=registry)
    assert first.document_id == second.document_id
    assert len(db.list_documents()) == 1


def test_import_rejects_unsupported_file(settings, db, registry, tmp_path):
    path = tmp_path / "x.exe"
    path.write_bytes(b"MZ")
    with pytest.raises(ImportError_, match="unsupported"):
        import_file(path, settings=settings, db=db, registry=registry)
