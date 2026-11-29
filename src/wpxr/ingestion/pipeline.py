"""Ingestion pipeline: raw file -> parsed structure -> chunks -> SQLite + JSONL."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from ..config import Settings, get_settings
from ..logging import get_logger
from ..models import Chunk, DocumentRecord, DocumentType
from ..registry import SourceRegistry
from ..store.db import Database
from ..util import iso_now
from . import chunking
from .exam_parser import exam_header_text, segment_exam
from .html_parser import parse_html
from .pdf_parser import extract_pdf
from .versioning import record_law_snapshot
from .xml_parser import parse_law_file

log = get_logger(__name__)


class IngestError(RuntimeError):
    pass


@dataclass
class IngestResult:
    document_id: str
    status: str
    chunks: int = 0
    warnings: list[str] = field(default_factory=list)
    error: str | None = None


class IngestionPipeline:
    def __init__(
        self,
        settings: Settings | None = None,
        db: Database | None = None,
        registry: SourceRegistry | None = None,
    ):
        self.settings = settings or get_settings()
        self.settings.ensure_dirs()
        self.registry = registry or SourceRegistry(self.settings.sources_dir, self.settings)
        self.db = db or Database(self.settings.db_path)
        self.db.init_schema()

    # ------------------------------------------------------------------ public
    def ingest_pending(self, limit: int | None = None, force: bool = False) -> list[IngestResult]:
        docs = self.db.list_documents(limit=10_000)
        pending = [d for d in docs if force or not d.get("chunk_count") or d.get("indexed_at") is None]
        if limit:
            pending = pending[:limit]
        results = []
        for doc in pending:
            try:
                results.append(self.ingest_document(doc["document_id"], force=force))
            except IngestError as exc:
                results.append(IngestResult(doc["document_id"], "error", error=str(exc)))
        return results

    def ingest_document(self, document_id: str, force: bool = False) -> IngestResult:
        doc = self.db.get_document(document_id)
        if doc is None:
            raise IngestError(f"unknown document_id {document_id}")
        if doc.get("chunk_count") and doc.get("indexed_at") and not force:
            return IngestResult(document_id, "already_ingested", chunks=int(doc["chunk_count"]))
        path = self._local_path(doc)
        if path is None:
            raise IngestError(f"document {document_id} has no local file (local_path missing)")

        try:
            chunks, parsed_meta, warnings = self._dispatch(doc, path)
        except IngestError:
            self.db.log_ingest_error(document_id, "ingest failed")
            raise
        except Exception as exc:  # noqa: BLE001 - convert to a clear pipeline error
            self.db.log_ingest_error(document_id, str(exc))
            raise IngestError(f"ingestion failed for {document_id}: {exc}") from exc

        if not chunks:
            message = f"no chunks produced for {document_id} ({doc.get('document_type')})"
            self.db.log_ingest_error(document_id, message)
            raise IngestError(message)

        updated = self._merge_metadata(doc, parsed_meta)
        self.db.upsert_document(updated)
        count = self.db.replace_chunks(document_id, chunks)
        self._write_processed(updated, chunks)
        log.info("ingested %s: %s chunks", document_id, count)
        return IngestResult(document_id, "ingested", chunks=count, warnings=warnings)

    # ----------------------------------------------------------------- helpers
    def _local_path(self, doc: dict) -> Path | None:
        raw = doc.get("local_path")
        if not raw:
            return None
        path = Path(raw)
        if not path.is_absolute():
            path = Path.cwd() / path
        return path if path.exists() else None

    def _dispatch(self, doc: dict, path: Path) -> tuple[list[Chunk], dict, list[str]]:
        doc_type = DocumentType(doc.get("document_type") or "other")
        suffix = path.suffix.lower()
        if path.name.lower().endswith(".xml.zip"):
            suffix = ".zip"
        warnings: list[str] = []
        record = self._as_record(doc)

        if doc_type == DocumentType.LAW or (doc.get("law_slug") and suffix in {".zip", ".xml"}):
            parsed = parse_law_file(path)
            canonical = self.registry.law(doc.get("law_slug") or "") or {}
            law_name = canonical.get("abbr") or parsed.jurabk
            record = record.model_copy(update={"law_name": law_name})
            chunks = chunking.chunk_law(record, parsed)
            meta = {
                "title": parsed.title or doc.get("title"),
                "law_name": law_name,
                "version": parsed.version,
                "language": "de",
                "valid_from": doc.get("valid_from"),
                "extra": {
                    **(doc.get("extra") or {}),
                    "version_evidence": parsed.version_evidence,
                    "jurabk": parsed.jurabk,
                    "gii_builddate": parsed.builddate,
                    "ausfertigung_datum": parsed.ausfertigung_datum,
                    "norms": len(parsed.norms),
                },
            }
            record = record.model_copy(update={**{k: v for k, v in meta.items() if k != "extra"}})
            record.extra = meta["extra"]
            record.retrieved_at = doc.get("retrieved_at") or iso_now()
            record_law_snapshot(self.db, record, parsed)
            return chunks, meta, warnings

        if doc_type == DocumentType.EXAM_QUESTION and suffix == ".pdf":
            text, pages = extract_pdf(path)
            parts = segment_exam(pages)
            header = exam_header_text(text)
            chunks = chunking.chunk_exam(record, parts, header_text=header)
            warnings.append(
                "Prüfungsaufgaben ohne offizielle Lösung: Antworten sind KI-generiert und keine Musterlösung."
            )
            return chunks, {"page_count": len(pages), "language": "de"}, warnings

        if suffix in {".html", ".htm", ".xhtml"}:
            parsed_html = parse_html(path.read_bytes())
            chunks = chunking.chunk_blocks(record, parsed_html.blocks)
            meta = {
                "title": doc.get("title") or parsed_html.title,
                "language": doc.get("language") if doc.get("language") != "unknown" else (parsed_html.language or "de"),
                "page_count": None,
            }
            return chunks, meta, warnings

        if suffix == ".pdf":
            text, pages = extract_pdf(path)
            blocks = []
            from .html_parser import Block

            for page in pages:
                for paragraph in [p for p in page.text.split("\n\n") if p.strip()]:
                    blocks.append(Block("paragraph", paragraph))
            chunks = chunking.chunk_blocks(record, blocks)
            return chunks, {"page_count": len(pages), "language": doc.get("language") or "de"}, warnings

        if suffix in {".txt", ".md"}:
            chunks = chunking.chunk_plain_text(record, path.read_text(encoding="utf-8", errors="replace"))
            return chunks, {}, warnings

        raise IngestError(
            f"unsupported format '{suffix}' for document type '{doc_type}' ({path.name}). "
            "Install the pdf extra for PDFs: uv pip install -e '.[pdf]'"
        )

    @staticmethod
    def _as_record(doc: dict) -> DocumentRecord:
        allowed = set(DocumentRecord.model_fields)
        payload = {k: v for k, v in doc.items() if k in allowed}
        payload["language"] = payload.get("language") or "unknown"
        return DocumentRecord.model_validate(payload)

    @staticmethod
    def _merge_metadata(doc: dict, meta: dict) -> DocumentRecord:
        record = IngestionPipeline._as_record(doc)
        updates = {}
        for key in ("title", "language", "law_name", "version", "valid_from", "valid_to", "page_count", "media_type"):
            if meta.get(key):
                updates[key] = meta[key]
        if meta.get("extra"):
            updates["extra"] = {**(record.extra or {}), **meta["extra"]}
        if meta.get("page_count"):
            updates["page_count"] = meta["page_count"]
        return record.model_copy(update=updates)

    def _write_processed(self, doc: DocumentRecord, chunks: list[Chunk]) -> None:
        out_dir = self.settings.processed_dir / doc.document_id
        out_dir.mkdir(parents=True, exist_ok=True)
        with (out_dir / "chunks.jsonl").open("w", encoding="utf-8") as fh:
            for chunk in chunks:
                fh.write(chunk.model_dump_json() + "\n")
        meta = doc.model_dump()
        meta["chunk_count"] = len(chunks)
        (out_dir / "document.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
