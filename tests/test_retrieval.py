"""Hybrid retrieval and rights-aware context construction."""

import pytest

from wpxr.providers.embedding.hash_embedding import HashEmbedding
from wpxr.providers.reranker.rerankers import NoopReranker
from wpxr.rag.context_builder import build_context
from wpxr.rag.hybrid_search import HybridRetriever
from wpxr.rag.indexer import Indexer
from wpxr.rag.query import expand_query, plan_query
from wpxr.rag.reranking import rerank_chunks
from wpxr.store.vector_store import LocalVectorStore


@pytest.fixture
def retriever(settings, db, seeded_corpus):
    embedding = HashEmbedding(dim=settings.embedding_dim)
    store = LocalVectorStore(settings.vectors_path)
    Indexer(settings=settings, db=db, embedding=embedding, store=store).index(rebuild=True)
    return HybridRetriever(db, embedding, store, settings)


def test_exact_citation_ranks_first(retriever):
    plan = plan_query("Was sagt § 253 Abs. 3 HGB?")
    results = retriever.retrieve(plan, top_k=5)
    assert results
    top = results[0].chunk
    assert top.law_name == "HGB"
    assert top.section == "253"
    assert top.absatz == "3"


def test_bm25_only_when_no_vectors(settings, db, seeded_corpus):
    embedding = HashEmbedding(dim=settings.embedding_dim)
    store = LocalVectorStore(settings.vectors_path)  # empty
    retriever = HybridRetriever(db, embedding, store, settings)
    results = retriever.retrieve(plan_query("Rückstellungen"), top_k=3)
    assert results
    assert retriever.last_diagnostics.dense_skipped_reason


def test_cjk_substring_fallback(settings, db, seeded_corpus):
    embedding = HashEmbedding(dim=settings.embedding_dim)
    store = LocalVectorStore(settings.vectors_path)
    retriever = HybridRetriever(db, embedding, store, settings)
    # The fixture text is German, so a CJK query cannot match; it must not crash.
    assert retriever.retrieve(plan_query("资产负债表"), top_k=3) == []


def test_query_expansion_maps_chinese_terms():
    terms = expand_query("HGB 资产负债表 和 商誉")
    assert "Bilanz" in terms
    assert any("Firmenwert" in term for term in terms)
    plan = plan_query("§ 253 Abs. 3 HGB 资产负债表")
    assert plan.language == "zh"
    assert plan.citations[0].law == "HGB"


def test_rerank_noop_keeps_order(seeded_corpus, db):

    chunk = db.get_chunks([seeded_corpus[1][0].chunk_id])[seeded_corpus[1][0].chunk_id]
    retrieved = [
        type("R", (), {"chunk": chunk, "score": 1.0, "scores": {}})(),
        type("R", (), {"chunk": chunk, "score": 0.5, "scores": {}})(),
    ]
    out = rerank_chunks("q", retrieved, NoopReranker(), top_n=1)
    assert len(out) == 1


def test_context_filters_denied_chunks_for_remote_llm(seeded_corpus, db, exam_document):
    from wpxr.ingestion.chunking import chunk_exam
    from wpxr.ingestion.exam_parser import ExamPart
    from wpxr.models import RetrievedChunk

    db.upsert_document(exam_document)
    exam_chunks = chunk_exam(
        exam_document,
        [ExamPart(number="1", kind="aufgabe", title="Test", text="Sachverhalt " * 20)],
    )
    db.replace_chunks(exam_document.document_id, exam_chunks)
    law_chunks = [c for c in seeded_corpus[1] if c.is_indexable]

    retrieved = [
        RetrievedChunk(chunk=law_chunks[0], score=1.0),
        RetrievedChunk(chunk=exam_chunks[0], score=0.9),
    ]
    local_ctx = build_context(retrieved, db, remote_llm=False)
    assert len(local_ctx.used_chunks) == 2

    remote_ctx = build_context(retrieved, db, remote_llm=True)
    assert len(remote_ctx.used_chunks) == 1
    assert remote_ctx.used_chunks[0].source_id == "gesetze-im-internet"
    assert any("Rechtefreigabe" in warning for warning in remote_ctx.warnings)


def test_context_respects_token_budget(seeded_corpus, db):
    from wpxr.models import RetrievedChunk

    chunks = [c for c in seeded_corpus[1] if c.is_indexable]
    retrieved = [RetrievedChunk(chunk=chunk, score=1.0) for chunk in chunks]
    small = build_context(retrieved, db, max_tokens=100, expand_parents=False)
    large = build_context(retrieved, db, max_tokens=10_000, expand_parents=False)
    assert small.tokens <= 100
    assert small.tokens < large.tokens
    assert not small.text or small.text.startswith("[S1]")


def test_local_vector_store_roundtrip(tmp_path):
    store = LocalVectorStore(tmp_path / "v.npz")
    store.upsert(["a", "b"], [[1.0, 0.0], [0.0, 1.0]])
    store.save()
    reloaded = LocalVectorStore(tmp_path / "v.npz")
    assert reloaded.count() == 2
    hits = reloaded.search([1.0, 0.0], limit=1)
    assert hits[0][0] == "a"
    assert hits[0][1] == pytest.approx(1.0)
    reloaded.upsert(["a"], [[0.0, 1.0]])
    assert reloaded.count() == 2
    reloaded.delete(["b"])
    assert reloaded.count() == 1


def test_vector_store_dimension_mismatch(tmp_path):
    store = LocalVectorStore(tmp_path / "v.npz")
    store.upsert(["a"], [[1.0, 0.0, 0.0]])
    with pytest.raises(ValueError, match="dimension mismatch"):
        store.search([1.0, 0.0], limit=1)


def test_fuse_ranked_dedupes_and_orders(seeded_corpus):
    from wpxr.models import RetrievedChunk
    from wpxr.rag.reranking import fuse_ranked

    chunks = [c for c in seeded_corpus[1] if c.is_indexable]
    a = [RetrievedChunk(chunk=chunks[0], score=1.0), RetrievedChunk(chunk=chunks[1], score=0.9)]
    b = [RetrievedChunk(chunk=chunks[1], score=1.0)]
    fused = fuse_ranked([a, b], top_k=2)
    assert len(fused) == 2
    # chunks[1] appears in both lists -> should rank first
    assert fused[0].chunk.chunk_id == chunks[1].chunk_id
