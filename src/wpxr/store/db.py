"""SQLite metadata catalog (documents, chunks, FTS5 BM25 index, versions, usage)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from ..logging import get_logger
from ..models import Chunk, DocumentRecord, TokenUsage
from ..util import iso_now, sha256_text, stable_uuid

log = get_logger(__name__)

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS documents (
    document_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    document_type TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_url TEXT,
    source_authority TEXT,
    publisher TEXT,
    language TEXT,
    retrieved_at TEXT,
    publication_date TEXT,
    sha256 TEXT NOT NULL,
    local_path TEXT,
    media_type TEXT,
    license TEXT,
    rights_status TEXT,
    redistribution_allowed INTEGER DEFAULT 0,
    external_api_allowed INTEGER DEFAULT 0,
    law_name TEXT,
    law_slug TEXT,
    section TEXT,
    version TEXT,
    valid_from TEXT,
    valid_to TEXT,
    exam_year INTEGER,
    exam_session TEXT,
    module TEXT,
    page_count INTEGER,
    extra TEXT,
    chunk_count INTEGER DEFAULT 0,
    indexed_at TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_documents_source ON documents(source_id);
CREATE INDEX IF NOT EXISTS idx_documents_type ON documents(document_type);
CREATE INDEX IF NOT EXISTS idx_documents_law ON documents(law_slug);
CREATE INDEX IF NOT EXISTS idx_documents_sha ON documents(sha256);

CREATE TABLE IF NOT EXISTS chunks (
    chunk_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(document_id) ON DELETE CASCADE,
    parent_chunk_id TEXT,
    ordinal INTEGER DEFAULT 0,
    text TEXT NOT NULL,
    is_indexable INTEGER DEFAULT 1,
    structural_path TEXT,
    structure_kind TEXT,
    title TEXT,
    language TEXT,
    document_type TEXT,
    source_id TEXT,
    source_authority TEXT,
    source_url TEXT,
    module TEXT,
    exam_year INTEGER,
    exam_session TEXT,
    question_number TEXT,
    law_name TEXT,
    section TEXT,
    paragraph TEXT,
    absatz TEXT,
    page_start INTEGER,
    page_end INTEGER,
    valid_from TEXT,
    valid_to TEXT,
    version TEXT,
    license TEXT,
    rights_status TEXT,
    redistribution_allowed INTEGER DEFAULT 0,
    external_api_allowed INTEGER DEFAULT 0,
    sha256 TEXT,
    embedding_model TEXT,
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_chunks_document ON chunks(document_id);
CREATE INDEX IF NOT EXISTS idx_chunks_law ON chunks(law_name, section);
CREATE INDEX IF NOT EXISTS idx_chunks_exam ON chunks(exam_year, exam_session);
CREATE INDEX IF NOT EXISTS idx_chunks_module ON chunks(module);
CREATE INDEX IF NOT EXISTS idx_chunks_valid ON chunks(valid_from, valid_to);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_id UNINDEXED,
    text,
    law_name,
    section,
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS fetch_log (
    url TEXT PRIMARY KEY,
    source_id TEXT,
    document_id TEXT,
    status TEXT,
    http_status INTEGER,
    sha256 TEXT,
    etag TEXT,
    last_modified TEXT,
    content_type TEXT,
    bytes INTEGER,
    retrieved_at TEXT,
    error TEXT,
    attempts INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS law_versions (
    law_slug TEXT NOT NULL,
    law_name TEXT,
    version TEXT,
    valid_from TEXT,
    valid_to TEXT,
    sha256 TEXT NOT NULL,
    document_id TEXT,
    retrieved_at TEXT,
    evidence TEXT,
    PRIMARY KEY (law_slug, sha256)
);
CREATE INDEX IF NOT EXISTS idx_law_versions_slug ON law_versions(law_slug, valid_from);

CREATE TABLE IF NOT EXISTS document_permissions (
    document_id TEXT PRIMARY KEY,
    external_api_override INTEGER,
    acknowledged_at TEXT,
    note TEXT
);

CREATE TABLE IF NOT EXISTS usage_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT,
    provider TEXT,
    model TEXT,
    operation TEXT,
    prompt_tokens INTEGER DEFAULT 0,
    completion_tokens INTEGER DEFAULT 0,
    total_tokens INTEGER DEFAULT 0,
    cost_usd REAL,
    note TEXT
);

CREATE TABLE IF NOT EXISTS ingest_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id TEXT,
    ts TEXT,
    status TEXT,
    chunk_count INTEGER DEFAULT 0,
    error TEXT
);
"""


@dataclass
class SearchFilters:
    source_id: str | None = None
    document_type: str | None = None
    module: str | None = None
    exam_year: int | None = None
    exam_session: str | None = None
    language: str | None = None
    law_name: str | None = None
    valid_on: str | None = None
    document_ids: list[str] | None = None
    external_api_required: bool = False

    def is_empty(self) -> bool:
        return not any(
            [
                self.source_id,
                self.document_type,
                self.module,
                self.exam_year,
                self.exam_session,
                self.language,
                self.law_name,
                self.valid_on,
                self.document_ids,
                self.external_api_required,
            ]
        )


def _like_term(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_fts_query(query: str, max_terms: int = 24) -> str:
    """Turn a user question into a safe FTS5 OR query (no operator injection)."""
    import re

    tokens = re.findall(r"[0-9A-Za-z\u00c0-\u024f\u4e00-\u9fff]{2,}", query)
    seen: list[str] = []
    for token in tokens:
        low = token.lower()
        if low not in seen:
            seen.append(low)
    parts = []
    for token in seen[:max_terms]:
        if len(token) > 3 and not re.search(r"[\u4e00-\u9fff]", token):
            parts.append(f'"{token}"*')
        else:
            parts.append(f'"{token}"')
    return " OR ".join(parts)


class Database:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: sqlite3.Connection | None = None

    # ----------------------------------------------------------- connection
    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(self.path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
        return self._conn

    def init_schema(self) -> None:
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> Database:
        self.init_schema()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ------------------------------------------------------------ documents
    def upsert_document(self, doc: DocumentRecord) -> None:
        now = iso_now()
        payload = doc.model_dump()
        payload["extra"] = json.dumps(doc.extra, ensure_ascii=False)
        payload["created_at"] = now
        payload["updated_at"] = now
        payload["retrieved_at"] = doc.retrieved_at or now
        for flag in ("redistribution_allowed", "external_api_allowed"):
            payload[flag] = int(bool(payload[flag]))
        payload["rights_status"] = str(doc.rights_status)
        payload["document_type"] = str(doc.document_type)
        payload["extra"] = payload["extra"]
        cols = list(payload)
        self.conn.execute(
            f"""
            INSERT INTO documents ({", ".join(cols)})
            VALUES ({", ".join("?" for _ in cols)})
            ON CONFLICT(document_id) DO UPDATE SET
                {", ".join(f"{c}=excluded.{c}" for c in cols if c not in {"document_id", "created_at"})}
            """,
            [payload[c] for c in cols],
        )
        self.conn.commit()

    def get_document(self, document_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM documents WHERE document_id = ?", (document_id,)).fetchone()
        return self._doc_row(row) if row else None

    def find_document_by_sha(self, sha256: str, source_id: str | None = None) -> dict | None:
        sql = "SELECT * FROM documents WHERE sha256 = ?"
        params: list[Any] = [sha256]
        if source_id:
            sql += " AND source_id = ?"
            params.append(source_id)
        row = self.conn.execute(sql + " ORDER BY created_at DESC LIMIT 1", params).fetchone()
        return self._doc_row(row) if row else None

    def _doc_row(self, row: sqlite3.Row) -> dict:
        doc = dict(row)
        doc["extra"] = json.loads(doc["extra"]) if doc.get("extra") else {}
        doc["redistribution_allowed"] = bool(doc["redistribution_allowed"])
        doc["external_api_allowed"] = bool(doc["external_api_allowed"])
        return doc

    def list_documents(
        self,
        source_id: str | None = None,
        document_type: str | None = None,
        law_slug: str | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> list[dict]:
        sql = "SELECT * FROM documents WHERE 1=1"
        params: list[Any] = []
        if source_id:
            sql += " AND source_id = ?"
            params.append(source_id)
        if document_type:
            sql += " AND document_type = ?"
            params.append(document_type)
        if law_slug:
            sql += " AND law_slug = ?"
            params.append(law_slug)
        sql += " ORDER BY COALESCE(publication_date, retrieved_at) DESC LIMIT ? OFFSET ?"
        params += [limit, offset]
        return [self._doc_row(r) for r in self.conn.execute(sql, params).fetchall()]

    def delete_document(self, document_id: str) -> None:
        self.conn.execute("DELETE FROM chunks_fts WHERE chunk_id IN (SELECT chunk_id FROM chunks WHERE document_id = ?)", (document_id,))
        self.conn.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))
        self.conn.execute("DELETE FROM documents WHERE document_id = ?", (document_id,))
        self.conn.commit()

    # --------------------------------------------------------------- chunks
    def replace_chunks(self, document_id: str, chunks: Sequence[Chunk], embedding_model: str | None = None) -> int:
        now = iso_now()
        self.conn.execute("DELETE FROM chunks_fts WHERE chunk_id IN (SELECT chunk_id FROM chunks WHERE document_id = ?)", (document_id,))
        self.conn.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))
        rows = []
        fts_rows = []
        for chunk in chunks:
            data = chunk.model_dump()
            data["structure_kind"] = str(chunk.structure_kind)
            data["document_type"] = str(chunk.document_type)
            data["rights_status"] = str(chunk.rights_status)
            data["redistribution_allowed"] = int(chunk.redistribution_allowed)
            data["external_api_allowed"] = int(chunk.external_api_allowed)
            data["embedding_model"] = embedding_model
            data["created_at"] = now
            rows.append(data)
            if chunk.is_indexable:
                fts_rows.append((chunk.chunk_id, chunk.text, chunk.law_name or "", chunk.section or ""))
        if rows:
            cols = list(rows[0])
            self.conn.executemany(
                f"INSERT INTO chunks ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                [[r[c] for c in cols] for r in rows],
            )
            self.conn.executemany(
                "INSERT INTO chunks_fts (chunk_id, text, law_name, section) VALUES (?, ?, ?, ?)",
                fts_rows,
            )
        self.conn.execute(
            "UPDATE documents SET chunk_count = ?, indexed_at = ?, updated_at = ? WHERE document_id = ?",
            (len(rows), now, now, document_id),
        )
        self.conn.commit()
        self._log_ingest(document_id, "ok", len(rows))
        return len(rows)

    def _log_ingest(self, document_id: str, status: str, chunk_count: int, error: str | None = None) -> None:
        self.conn.execute(
            "INSERT INTO ingest_log (document_id, ts, status, chunk_count, error) VALUES (?, ?, ?, ?, ?)",
            (document_id, iso_now(), status, chunk_count, error),
        )
        self.conn.commit()

    def log_ingest_error(self, document_id: str, error: str) -> None:
        self._log_ingest(document_id, "error", 0, error)

    def get_chunks(self, chunk_ids: Sequence[str]) -> dict[str, Chunk]:
        if not chunk_ids:
            return {}
        placeholders = ",".join("?" for _ in chunk_ids)
        rows = self.conn.execute(f"SELECT * FROM chunks WHERE chunk_id IN ({placeholders})", list(chunk_ids)).fetchall()
        out = {}
        for row in rows:
            out[row["chunk_id"]] = self._chunk_row(row)
        return out

    def _chunk_row(self, row: sqlite3.Row) -> Chunk:
        data = dict(row)
        for key in ("redistribution_allowed", "external_api_allowed"):
            data[key] = bool(data.get(key))
        for key in ("embedding_model", "created_at"):
            data.pop(key, None)
        return Chunk.model_validate(data)

    def count_chunks(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0])

    # ------------------------------------------------------------- retrieval
    def _filter_sql(self, filters: SearchFilters | None) -> tuple[str, list[Any]]:
        sql = ""
        params: list[Any] = []
        if not filters:
            return sql, params
        if filters.source_id:
            sql += " AND c.source_id = ?"
            params.append(filters.source_id)
        if filters.document_type:
            sql += " AND c.document_type = ?"
            params.append(filters.document_type)
        if filters.module:
            sql += " AND c.module = ?"
            params.append(filters.module)
        if filters.exam_year:
            sql += " AND c.exam_year = ?"
            params.append(filters.exam_year)
        if filters.exam_session:
            sql += " AND c.exam_session = ?"
            params.append(filters.exam_session)
        if filters.language:
            sql += " AND c.language = ?"
            params.append(filters.language)
        if filters.law_name:
            sql += " AND UPPER(c.law_name) = UPPER(?)"
            params.append(filters.law_name)
        if filters.valid_on:
            sql += " AND (c.valid_from IS NULL OR c.valid_from <= ?) AND (c.valid_to IS NULL OR c.valid_to > ?)"
            params.extend([filters.valid_on, filters.valid_on])
        if filters.document_ids:
            sql += f" AND c.document_id IN ({','.join('?' for _ in filters.document_ids)})"
            params.extend(filters.document_ids)
        if filters.external_api_required:
            sql += " AND c.external_api_allowed = 1"
        return sql, params

    def filter_chunk_ids(self, filters: SearchFilters) -> set[str] | None:
        if filters.is_empty():
            return None
        sql, params = self._filter_sql(filters)
        rows = self.conn.execute(
            f"SELECT c.chunk_id FROM chunks c WHERE c.is_indexable = 1 {sql}", params
        ).fetchall()
        return {r["chunk_id"] for r in rows}

    def search_bm25(
        self,
        query: str,
        filters: SearchFilters | None = None,
        limit: int = 40,
    ) -> list[tuple[str, float]]:
        fts_query = build_fts_query(query)
        if not fts_query:
            return []
        sql, params = self._filter_sql(filters)
        sql = (
            "SELECT f.chunk_id AS chunk_id, bm25(chunks_fts, 1.0, 2.0, 4.0) AS score "
            "FROM chunks_fts f JOIN chunks c ON c.chunk_id = f.chunk_id "
            "WHERE chunks_fts MATCH ? AND c.is_indexable = 1 " + sql + " ORDER BY score LIMIT ?"
        )
        params = [fts_query, *params, limit]
        try:
            rows = self.conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError as exc:  # malformed FTS expression
            log.warning("BM25 query failed (%s); falling back to empty result", exc)
            return []
        return [(r["chunk_id"], -float(r["score"])) for r in rows]

    def search_substring(
        self,
        terms: Sequence[str],
        filters: SearchFilters | None = None,
        limit: int = 40,
    ) -> list[tuple[str, float]]:
        """CJK / exact-phrase fallback: chunk text contains the term."""
        terms = [t for t in terms if t and len(t) >= 2][:5]
        if not terms:
            return []
        sql, params = self._filter_sql(filters)
        like_clauses = " OR ".join("c.text LIKE ? ESCAPE '\\'" for _ in terms)
        like_params = [f"%{_like_term(t)}%" for t in terms]
        rows = self.conn.execute(
            f"SELECT c.chunk_id AS chunk_id FROM chunks c WHERE c.is_indexable = 1 AND ({like_clauses}) {sql} LIMIT ?",
            [*like_params, *params, limit],
        ).fetchall()
        return [(r["chunk_id"], 1.0) for r in rows]

    def exact_law_lookup(
        self,
        law_name: str,
        section: str | None = None,
        absatz: str | None = None,
        limit: int = 20,
    ) -> list[tuple[str, float]]:
        sql = (
            "SELECT c.chunk_id, c.ordinal FROM chunks c "
            "WHERE c.is_indexable = 1 AND UPPER(c.law_name) = UPPER(?)"
        )
        params: list[Any] = [law_name]
        if section:
            sql += " AND c.section = ?"
            params.append(section)
        if absatz:
            sql += " AND (c.absatz = ? OR c.structure_kind = 'paragraph')"
            params.append(absatz)
        sql += " ORDER BY c.ordinal LIMIT ?"
        params.append(limit)
        rows = self.conn.execute(sql, params).fetchall()
        return [(r["chunk_id"], 10.0) for r in rows]

    def chunks_for_documents(self, document_ids: Sequence[str], limit: int = 20_000) -> list[Chunk]:
        if not document_ids:
            return []
        placeholders = ",".join("?" for _ in document_ids)
        rows = self.conn.execute(
            f"SELECT * FROM chunks WHERE document_id IN ({placeholders}) ORDER BY ordinal LIMIT ?",
            [*document_ids, limit],
        ).fetchall()
        return [self._chunk_row(r) for r in rows]

    def all_chunks_for_embedding(self, model: str | None = None, external_only: bool = False) -> list[Chunk]:
        sql = "SELECT * FROM chunks WHERE is_indexable = 1"
        params: list[Any] = []
        if model is not None:
            sql += " AND (embedding_model IS NULL OR embedding_model != ?)"
            params.append(model)
        if external_only:
            sql += " AND external_api_allowed = 1"
        sql += " ORDER BY document_id, ordinal"
        return [self._chunk_row(r) for r in self.conn.execute(sql, params).fetchall()]

    def set_embedding_model(self, chunk_ids: Sequence[str], model: str) -> None:
        self.conn.executemany(
            "UPDATE chunks SET embedding_model = ? WHERE chunk_id = ?",
            [(model, cid) for cid in chunk_ids],
        )
        self.conn.commit()

    def reset_embeddings(self) -> None:
        self.conn.execute("UPDATE chunks SET embedding_model = NULL")
        self.conn.commit()

    # ---------------------------------------------------------------- fetch
    def record_fetch(self, **kwargs: Any) -> None:
        cols = {
            "url": kwargs["url"],
            "source_id": kwargs.get("source_id"),
            "document_id": kwargs.get("document_id"),
            "status": kwargs.get("status", "ok"),
            "http_status": kwargs.get("http_status"),
            "sha256": kwargs.get("sha256"),
            "etag": kwargs.get("etag"),
            "last_modified": kwargs.get("last_modified"),
            "content_type": kwargs.get("content_type"),
            "bytes": kwargs.get("bytes"),
            "retrieved_at": kwargs.get("retrieved_at") or iso_now(),
            "error": kwargs.get("error"),
            "attempts": kwargs.get("attempts", 1),
        }
        names = list(cols)
        self.conn.execute(
            f"INSERT INTO fetch_log ({', '.join(names)}) VALUES ({', '.join('?' for _ in names)}) "
            "ON CONFLICT(url) DO UPDATE SET "
            + ", ".join(f"{n}=excluded.{n}" for n in names if n != "url"),
            [cols[n] for n in names],
        )
        self.conn.commit()

    def get_fetch(self, url: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM fetch_log WHERE url = ?", (url,)).fetchone()
        return dict(row) if row else None

    # -------------------------------------------------------- law versions
    def add_law_version(self, version: dict) -> None:
        cols = ["law_slug", "law_name", "version", "valid_from", "valid_to", "sha256", "document_id", "retrieved_at", "evidence"]
        payload = {c: version.get(c) for c in cols}
        self.conn.execute(
            f"INSERT INTO law_versions ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)}) "
            "ON CONFLICT(law_slug, sha256) DO UPDATE SET version=excluded.version, "
            "valid_from=excluded.valid_from, valid_to=excluded.valid_to, evidence=excluded.evidence",
            [payload[c] for c in cols],
        )
        self.conn.commit()

    def supersede_older_versions(self, law_slug: str, new_retrieved_at: str, new_sha: str) -> int:
        """Inference, not fact: close open versions at the retrieval timestamp.

        The exact amendment date is unknown from the GII XML; we record this as
        `inferred_from_retrieval` in the version evidence instead of inventing a date.
        """
        cur = self.conn.execute(
            "UPDATE law_versions SET valid_to = ?, "
            "evidence = COALESCE(evidence,'') || ' | valid_to inferred from retrieval of newer snapshot' "
            "WHERE law_slug = ? AND sha256 != ? AND valid_to IS NULL AND (valid_from IS NULL OR valid_from < ?)",
            (new_retrieved_at, law_slug, new_sha, new_retrieved_at),
        )
        self.conn.commit()
        return cur.rowcount

    def law_versions(self, law_slug: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM law_versions WHERE law_slug = ? ORDER BY COALESCE(valid_from, retrieved_at) DESC",
            (law_slug,),
        ).fetchall()
        return [dict(r) for r in rows]

    def resolve_law_version(self, law_slug: str, on_date: str | date | None) -> dict | None:
        if on_date is None:
            rows = self.law_versions(law_slug)
            current = [r for r in rows if r["valid_to"] is None]
            return current[0] if current else (rows[0] if rows else None)
        day = on_date.isoformat() if isinstance(on_date, date) else str(on_date)
        rows = self.law_versions(law_slug)
        for row in rows:
            # A snapshot without a known valid_from cannot be asserted for dates
            # before it was retrieved; the retrieval date is a *lower bound*, not a
            # claim that the text was already in force then.
            start = row.get("valid_from") or (row.get("retrieved_at") or "")[:10] or None
            vt = row.get("valid_to")
            if start and start > day:
                continue
            if vt is None or vt > day:
                return row
        return None

    def latest_law_versions(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM law_versions WHERE valid_to IS NULL ORDER BY law_name"
        ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------ permissions
    def set_external_api_override(self, document_id: str, allowed: bool, note: str | None = None) -> None:
        self.conn.execute(
            "INSERT INTO document_permissions (document_id, external_api_override, acknowledged_at, note) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(document_id) DO UPDATE SET "
            "external_api_override=excluded.external_api_override, acknowledged_at=excluded.acknowledged_at, note=excluded.note",
            (document_id, int(allowed), iso_now(), note),
        )
        self.conn.execute(
            "UPDATE documents SET external_api_allowed = ? WHERE document_id = ?",
            (int(allowed), document_id),
        )
        self.conn.execute(
            "UPDATE chunks SET external_api_allowed = ? WHERE document_id = ?",
            (int(allowed), document_id),
        )
        self.conn.commit()

    def get_external_api_override(self, document_id: str) -> bool | None:
        row = self.conn.execute(
            "SELECT external_api_override FROM document_permissions WHERE document_id = ?", (document_id,)
        ).fetchone()
        if row is None or row["external_api_override"] is None:
            return None
        return bool(row["external_api_override"])

    # ---------------------------------------------------------------- usage
    def log_usage(
        self,
        provider: str,
        model: str | None,
        operation: str,
        usage: TokenUsage,
        cost_usd: float | None = None,
        note: str | None = None,
    ) -> None:
        self.conn.execute(
            "INSERT INTO usage_log (ts, provider, model, operation, prompt_tokens, completion_tokens, total_tokens, cost_usd, note) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                iso_now(),
                provider,
                model,
                operation,
                usage.prompt_tokens,
                usage.completion_tokens,
                usage.total_tokens,
                cost_usd,
                note,
            ),
        )
        self.conn.commit()

    def usage_stats(self) -> dict:
        row = self.conn.execute(
            "SELECT COUNT(*) AS calls, COALESCE(SUM(prompt_tokens),0) AS prompt_tokens, "
            "COALESCE(SUM(completion_tokens),0) AS completion_tokens, "
            "COALESCE(SUM(total_tokens),0) AS total_tokens, COALESCE(SUM(cost_usd),0) AS cost_usd "
            "FROM usage_log"
        ).fetchone()
        return dict(row)

    # ---------------------------------------------------------------- stats
    def stats(self) -> dict:
        docs = self.conn.execute(
            "SELECT document_type, COUNT(*) AS n FROM documents GROUP BY document_type ORDER BY n DESC"
        ).fetchall()
        sources = self.conn.execute(
            "SELECT source_id, COUNT(*) AS n FROM documents GROUP BY source_id ORDER BY n DESC"
        ).fetchall()
        chunks = self.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        embedded = self.conn.execute("SELECT COUNT(*) FROM chunks WHERE embedding_model IS NOT NULL").fetchone()[0]
        laws = self.conn.execute("SELECT COUNT(DISTINCT law_slug) FROM law_versions").fetchone()[0]
        return {
            "documents": self.conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
            "chunks": chunks,
            "embedded_chunks": embedded,
            "law_versions": laws,
            "by_document_type": {r["document_type"]: r["n"] for r in docs},
            "by_source": {r["source_id"]: r["n"] for r in sources},
            "usage": self.usage_stats(),
        }

    # ------------------------------------------------------------ dedupe/ids
    def chunk_id_for(self, document_id: str, structural_path: str, ordinal: int) -> str:
        return stable_uuid(document_id, structural_path, ordinal)

    def chunk_sha(self, chunk: Chunk) -> str:
        return chunk.sha256 or sha256_text(chunk.text)
