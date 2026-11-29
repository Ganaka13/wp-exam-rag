"""Hybrid retrieval: exact legal lookup + BM25 (FTS5) + CJK substring + dense + RRF."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..config import Settings, get_settings
from ..legal.citations import ParsedCitation
from ..logging import get_logger
from ..models import Chunk, RetrievedChunk
from ..providers.base import EmbeddingProvider
from ..store.db import Database, SearchFilters
from ..store.vector_store import VectorStore
from .query import QueryPlan

log = get_logger(__name__)

CJK_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
RRF_K = 60
# Fusion weights (reciprocal rank fusion). BM25 is noisy on long German exam prompts
# (compound words, repeated headings); dense retrieval carries the concept. HYBRID_ALPHA
# scales the dense weight: 0.5 -> 2.0 (default), 1.0 -> 4.0.
BM25_WEIGHT = 1.0
DENSE_WEIGHT_AT_HALF_ALPHA = 2.0
SUBSTRING_WEIGHT = 0.5


@dataclass
class RetrievalDiagnostics:
    exact: int = 0
    bm25: int = 0
    substring: int = 0
    dense: int = 0
    dense_skipped_reason: str | None = None
    fused: int = 0


class HybridRetriever:
    def __init__(
        self,
        db: Database,
        embedding: EmbeddingProvider,
        vector_store: VectorStore,
        settings: Settings | None = None,
    ):
        self.db = db
        self.embedding = embedding
        self.store = vector_store
        self.settings = settings or get_settings()
        self.last_diagnostics = RetrievalDiagnostics()

    def retrieve(
        self,
        plan: QueryPlan,
        filters: SearchFilters | None = None,
        top_k: int | None = None,
        per_method_k: int = 40,
    ) -> list[RetrievedChunk]:
        filters = filters or SearchFilters()
        top_k = top_k or self.settings.retrieval_top_k
        diag = RetrievalDiagnostics()
        rankings: list[tuple[str, float, dict[str, float]]] = []
        allowed_ids = self.db.filter_chunk_ids(filters)

        # 1) exact legal citations (highest weight, structured match)
        for citation in plan.citations:
            for chunk_id, score in self._exact_lookup(citation, filters):
                rankings.append((chunk_id, score, {"exact": score}))
                diag.exact += 1

        # 2) BM25 / sparse
        bm25_hits = self.db.search_bm25(plan.fts_query or plan.original, filters, limit=per_method_k)
        diag.bm25 = len(bm25_hits)
        for rank, (chunk_id, score) in enumerate(bm25_hits):
            rankings.append((chunk_id, BM25_WEIGHT / (RRF_K + rank + 1), {"bm25": score}))

        # 3) CJK substring fallback (FTS5 tokenisation is not CJK-aware)
        cjk_terms = CJK_RE.findall(plan.original)
        if cjk_terms:
            substring_hits = self.db.search_substring(cjk_terms, filters, limit=per_method_k)
            diag.substring = len(substring_hits)
            for rank, (chunk_id, score) in enumerate(substring_hits):
                rankings.append((chunk_id, SUBSTRING_WEIGHT / (RRF_K + rank + 1), {"substring": score}))

        # 4) dense
        try:
            if self.store.count() == 0:
                diag.dense_skipped_reason = "vector index empty (run `wpxr index`)"
            else:
                encode_query = getattr(self.embedding, "embed_query", self.embedding.embed_one)
                vector = encode_query(plan.expanded_query)
                dense_hits = self.store.search(vector, limit=per_method_k, allowed_ids=allowed_ids)
                diag.dense = len(dense_hits)
                dense_weight = max(
                    0.5, DENSE_WEIGHT_AT_HALF_ALPHA * (self.settings.hybrid_alpha / 0.5)
                )
                for rank, (chunk_id, score) in enumerate(dense_hits):
                    rankings.append(
                        (chunk_id, dense_weight / (RRF_K + rank + 1), {"dense": score})
                    )
        except Exception as exc:  # noqa: BLE001 - retrieval must degrade, not crash
            diag.dense_skipped_reason = f"{type(exc).__name__}: {exc}"
            log.warning("dense retrieval skipped: %s", exc)

        # 5) fuse with weighted reciprocal rank fusion
        fused: dict[str, float] = {}
        methods: dict[str, dict[str, float]] = {}
        for chunk_id, score, detail in rankings:
            fused[chunk_id] = fused.get(chunk_id, 0.0) + score
            bucket = methods.setdefault(chunk_id, {})
            for key, value in detail.items():
                bucket[key] = max(bucket.get(key, float("-inf")), value)
        ordered = sorted(fused.items(), key=lambda pair: pair[1], reverse=True)
        diag.fused = len(ordered)
        self.last_diagnostics = diag
        if not ordered:
            return []

        chunk_ids = [cid for cid, _ in ordered[:top_k]]
        chunks = self.db.get_chunks(chunk_ids)
        result: list[RetrievedChunk] = []
        for chunk_id, score in ordered[:top_k]:
            chunk = chunks.get(chunk_id)
            if chunk is None:
                continue
            result.append(
                RetrievedChunk(chunk=chunk, score=score, scores=methods.get(chunk_id, {}))
            )
        return result

    def retrieve_multi(
        self,
        plans: list[QueryPlan],
        filters: SearchFilters | None = None,
        top_k: int | None = None,
        per_method_k: int = 40,
    ) -> list[RetrievedChunk]:
        """Retrieve for several sub-queries and merge with reciprocal-rank-style sums."""
        top_k = top_k or self.settings.retrieval_top_k
        merged: dict[str, RetrievedChunk] = {}
        for plan in plans:
            for item in self.retrieve(
                plan, filters, top_k=max(top_k, 20), per_method_k=per_method_k
            ):
                existing = merged.get(item.chunk.chunk_id)
                if existing is None:
                    merged[item.chunk.chunk_id] = item
                else:
                    existing.score += item.score
                    for key, value in item.scores.items():
                        existing.scores[key] = max(
                            existing.scores.get(key, float("-inf")), value
                        )
        ordered = sorted(merged.values(), key=lambda item: item.score, reverse=True)
        return ordered[:top_k]

    def _exact_lookup(self, citation: ParsedCitation, filters: SearchFilters) -> list[tuple[str, float]]:
        if not citation.law or not citation.sections:
            return []
        out: list[tuple[str, float]] = []
        for section in citation.sections:
            out.extend(
                self.db.exact_law_lookup(
                    citation.law, section=section, absatz=citation.absatz, limit=8
                )
            )
        return out

    def get_parent_chunks(self, chunks: list[RetrievedChunk]) -> dict[str, Chunk]:
        parent_ids = [c.chunk.parent_chunk_id for c in chunks if c.chunk.parent_chunk_id]
        return self.db.get_chunks(parent_ids)
