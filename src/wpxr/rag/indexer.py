"""Embedding indexer.

Rights gate: when the embedding provider is remote, only chunks with
`external_api_allowed=1` are embedded. Everything else stays BM25-searchable and is
reported back to the user instead of being silently uploaded.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..config import Settings, get_settings
from ..logging import get_logger
from ..providers.base import EmbeddingProvider
from ..providers.factory import create_embedding
from ..store.db import Database
from ..store.vector_store import VectorStore, build_vector_store

log = get_logger(__name__)

MAX_EMBED_CHARS = 6000


@dataclass
class IndexReport:
    embedded: int = 0
    skipped_rights: int = 0
    skipped_existing: int = 0
    batches: int = 0
    total_vectors: int = 0
    provider: str = ""
    model: str | None = None
    warnings: list[str] = field(default_factory=list)


class Indexer:
    def __init__(
        self,
        settings: Settings | None = None,
        db: Database | None = None,
        embedding: EmbeddingProvider | None = None,
        store: VectorStore | None = None,
    ):
        self.settings = settings or get_settings()
        self.db = db or Database(self.settings.db_path)
        self.db.init_schema()
        self.embedding = embedding or create_embedding(self.settings)
        self.store = store or build_vector_store(self.settings)

    @property
    def key(self) -> str:
        return f"{self.embedding.name}:{self.embedding.model or 'default'}"

    def index(self, force: bool = False, rebuild: bool = False, limit: int | None = None) -> IndexReport:
        report = IndexReport(provider=self.embedding.name, model=self.embedding.model)
        if not rebuild:
            marked = int(
                self.db.conn.execute(
                    "SELECT COUNT(*) FROM chunks WHERE embedding_model = ?", (self.key,)
                ).fetchone()[0]
            )
            if marked and marked != self.store.count():
                # Never silently mix a partially saved vector file with DB bookkeeping.
                report.warnings.append(
                    f"Vector index out of sync ({self.store.count()} vectors vs {marked} marked chunks); rebuilding."
                )
                rebuild = True
        if rebuild:
            self.store.clear()
            self.db.reset_embeddings()
        chunks = self.db.all_chunks_for_embedding(model=None if rebuild else self.key)
        if limit:
            chunks = chunks[:limit]
        if self.embedding.is_remote:
            allowed = [c for c in chunks if c.external_api_allowed]
            report.skipped_rights = len(chunks) - len(allowed)
            if report.skipped_rights:
                report.warnings.append(
                    f"{report.skipped_rights} chunks were not sent to the remote embedding provider "
                    "because their rights status does not allow external API transfer. "
                    "They remain searchable via BM25."
                )
            chunks = allowed
        else:
            report.skipped_rights = 0

        batch_size = self.settings.embedding_batch_size
        for start in range(0, len(chunks), batch_size):
            batch = chunks[start : start + batch_size]
            texts = [c.text[:MAX_EMBED_CHARS] for c in batch]
            try:
                encode_documents = getattr(self.embedding, "embed_documents", self.embedding.embed)
                vectors = encode_documents(texts)
            except Exception as exc:  # provider errors must be actionable
                raise RuntimeError(f"embedding failed at chunk {start}: {exc}") from exc
            self.store.upsert([c.chunk_id for c in batch], vectors)
            self.db.set_embedding_model([c.chunk_id for c in batch], self.key)
            report.embedded += len(batch)
            report.batches += 1
            if hasattr(self.store, "save") and report.batches % 50 == 0:
                self.store.save()
            log.info("embedded %s/%s chunks", report.embedded, len(chunks))

        report.total_vectors = self.store.count()
        if hasattr(self.store, "save"):
            self.store.save()
        return report


__all__ = ["IndexReport", "Indexer"]
