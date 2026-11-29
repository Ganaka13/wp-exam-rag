"""Optional reranking stage."""

from __future__ import annotations

from ..logging import get_logger
from ..models import RetrievedChunk
from ..providers.base import Reranker

log = get_logger(__name__)


def fuse_ranked(
    ranked_lists: list[list[RetrievedChunk]],
    k: int = 60,
    top_k: int | None = None,
) -> list[RetrievedChunk]:
    """Reciprocal-rank fusion over already-reranked lists (one per sub-query)."""
    items: dict[str, RetrievedChunk] = {}
    scores: dict[str, float] = {}
    for ranked in ranked_lists:
        for rank, item in enumerate(ranked):
            chunk_id = item.chunk.chunk_id
            items.setdefault(chunk_id, item)
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + rank + 1)
    ordered = sorted(scores.items(), key=lambda pair: pair[1], reverse=True)
    out = [
        items[chunk_id].model_copy(update={"score": score})
        for chunk_id, score in ordered
    ]
    return out[:top_k] if top_k else out


def rerank_chunks(
    query: str,
    chunks: list[RetrievedChunk],
    reranker: Reranker,
    top_n: int = 8,
    max_chars: int = 3000,
) -> list[RetrievedChunk]:
    if not chunks:
        return []
    if reranker.name == "none" or len(chunks) == 1:
        return chunks[:top_n]
    documents = [chunk.chunk.text[:max_chars] for chunk in chunks]
    try:
        ranked = reranker.rerank(query, documents, top_n=top_n)
    except Exception as exc:  # noqa: BLE001 - reranking is optional
        log.warning("reranking failed (%s); keeping fusion order", exc)
        return chunks[:top_n]
    out: list[RetrievedChunk] = []
    for index, score in ranked:
        if index < 0 or index >= len(chunks):
            continue
        original = chunks[index]
        out.append(original.model_copy(update={"rerank_score": score}))
    return out or chunks[:top_n]
