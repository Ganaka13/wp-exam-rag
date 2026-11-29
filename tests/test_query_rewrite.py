"""Query rewriting: JSON parsing, cache, fallback, multi-query retrieval."""

from __future__ import annotations

import json

import pytest

from wpxr.providers.base import LLMProvider, LLMResult, ProviderError
from wpxr.rag.query import plan_query
from wpxr.rag.rewrite import (
    HeuristicRewriter,
    LLMRewriter,
    NoopRewriter,
    create_rewriter,
)


class FakeLLM(LLMProvider):
    name = "fake"
    is_remote = False

    def __init__(self, text: str | None = None, error: Exception | None = None):
        super().__init__(model="fake")
        self.text = text
        self.error = error
        self.calls = 0

    def complete(self, messages, **options):
        self.calls += 1
        if self.error:
            raise self.error
        return LLMResult(text=self.text or "", provider=self.name, model="fake")

    def stream(self, messages, **options):
        yield self.text or ""


def _settings(settings, **kwargs):
    return settings.model_copy(update=kwargs)


def test_noop_and_heuristic():
    question = "Wie ist § 253 Abs. 3 HGB anzuwenden? " + "Sachverhalt " * 100
    assert NoopRewriter().rewrite(question).subqueries == [question]
    heuristic = HeuristicRewriter().rewrite(question)
    assert heuristic.subqueries and len(heuristic.subqueries[0]) < len(question)


def test_create_rewriter_modes(settings):
    assert create_rewriter(_settings(settings, query_rewrite_provider="none")).name == "none"
    assert create_rewriter(_settings(settings, query_rewrite_provider="heuristic")).name == "heuristic"
    assert create_rewriter(_settings(settings, query_rewrite_provider="llm")).name == "llm"


def test_llm_rewrite_parses_fenced_json(settings, tmp_path):
    payload = {
        "issues": ["Schuldenkonsolidierung"],
        "search_queries": ["HGB § 303 Schuldenkonsolidierung", "HGB § 300 Konsolidierungsgrundsätze"],
        "keywords": ["Buche AG", "31.12.2023"],
    }
    fake = FakeLLM(text="```json\n" + json.dumps(payload) + "\n```")
    rewriter = LLMRewriter(settings, llm=fake, cache_path=tmp_path / "cache.json")
    result = rewriter.rewrite("Lange Aufgabe ... " * 100)
    assert result.subqueries == payload["search_queries"]
    assert result.issues == ["Schuldenkonsolidierung"]
    assert result.provider == "llm"


def test_llm_rewrite_cache_avoids_second_call(settings, tmp_path):
    fake = FakeLLM(text=json.dumps({"search_queries": ["HGB § 253"]}))
    rewriter = LLMRewriter(settings, llm=fake, cache_path=tmp_path / "cache.json")
    first = rewriter.rewrite("Frage " * 300)
    second = rewriter.rewrite("Frage " * 300)
    assert first.cached is False and second.cached is True
    assert fake.calls == 1
    assert second.subqueries == first.subqueries


def test_llm_rewrite_falls_back_on_invalid_json(settings, tmp_path):
    fake = FakeLLM(text="das ist kein JSON")
    rewriter = LLMRewriter(settings, llm=fake, cache_path=tmp_path / "cache.json")
    question = "Sehr lange Aufgabe " * 100
    result = rewriter.rewrite(question)
    assert result.provider == "heuristic"
    assert result.subqueries


def test_llm_rewrite_falls_back_on_provider_error(settings, tmp_path):
    fake = FakeLLM(error=ProviderError("quota"))
    rewriter = LLMRewriter(settings, llm=fake, cache_path=tmp_path / "cache.json")
    result = rewriter.rewrite("Sehr lange Aufgabe " * 100)
    assert result.provider == "heuristic"


def test_invalid_rewrite_provider_rejected(settings):
    from pydantic import ValidationError

    from wpxr.config import Settings

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            query_rewrite_provider="magic",
            data_dir=settings.data_dir,
            sources_dir=settings.sources_dir,
        )


def test_multi_query_merges_results(settings, db, seeded_corpus):
    from wpxr.providers.embedding.hash_embedding import HashEmbedding
    from wpxr.rag.hybrid_search import HybridRetriever
    from wpxr.store.vector_store import LocalVectorStore

    embedding = HashEmbedding(dim=settings.embedding_dim)
    retriever = HybridRetriever(db, embedding, LocalVectorStore(settings.vectors_path), settings)
    plans = [plan_query("§ 253 HGB"), plan_query("§ 254 HGB")]
    results = retriever.retrieve_multi(plans, top_k=10)
    sections = {item.chunk.section for item in results}
    assert {"253", "254"} <= sections
    chunk_ids = [item.chunk.chunk_id for item in results]
    assert len(chunk_ids) == len(set(chunk_ids))


def test_pipeline_reranks_per_subquery(settings, db, registry, seeded_corpus):
    from wpxr.providers.embedding.hash_embedding import HashEmbedding
    from wpxr.providers.reranker.rerankers import NoopReranker
    from wpxr.rag.pipeline import RAGPipeline
    from wpxr.rag.rewrite import QueryRewriter, RewriteResult
    from wpxr.store.vector_store import LocalVectorStore

    class FixedRewriter(QueryRewriter):
        name = "llm"

        def rewrite(self, question: str) -> RewriteResult:
            return RewriteResult(subqueries=["§ 253 HGB", "§ 254 HGB"], provider=self.name)

    settings = settings.model_copy(
        update={"retrieval_fusion_mode": "rerank_per_query", "query_rewrite_min_chars": 10}
    )
    settings.ensure_dirs()
    pipeline = RAGPipeline(
        settings=settings,
        db=db,
        registry=registry,
        embedding=HashEmbedding(dim=settings.embedding_dim),
        reranker=NoopReranker(),
        vector_store=LocalVectorStore(settings.vectors_path),
        rewriter=FixedRewriter(),
    )
    results = pipeline.search("sehr lange aufgabe " * 80, use_rerank=True)
    sections = {item.chunk.section for item in results}
    assert {"253", "254"} <= sections
