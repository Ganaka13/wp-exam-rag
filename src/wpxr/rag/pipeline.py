"""End-to-end RAG pipeline: question -> retrieval -> context -> cited answer."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field

from ..config import Settings, get_settings
from ..ingestion.versioning import resolve_applicable_date, version_warnings
from ..legal.citations import parse_citations
from ..logging import get_logger
from ..models import Answer, DocumentType, RetrievedChunk, TokenUsage
from ..providers.base import EmbeddingProvider, LLMProvider, ProviderError, Reranker
from ..providers.factory import create_embedding, create_llm, create_reranker
from ..providers.llm.offline import OfflineLLM
from ..registry import SourceRegistry
from ..store.db import Database, SearchFilters
from ..store.vector_store import VectorStore, build_vector_store
from ..util import estimate_tokens
from .context_builder import BuiltContext, build_context
from .generator import build_messages, generate
from .hybrid_search import HybridRetriever
from .query import plan_query
from .reranking import fuse_ranked, rerank_chunks
from .rewrite import QueryRewriter, create_rewriter

log = get_logger(__name__)


@dataclass
class PreparedQuery:
    question: str
    provider: LLMProvider
    context: BuiltContext
    messages: list
    warnings: list[str]
    legal_date: str | None
    subqueries: list[str] = field(default_factory=list)


class RAGPipeline:
    def __init__(
        self,
        settings: Settings | None = None,
        db: Database | None = None,
        registry: SourceRegistry | None = None,
        llm: LLMProvider | None = None,
        embedding: EmbeddingProvider | None = None,
        reranker: Reranker | None = None,
        vector_store: VectorStore | None = None,
        rewriter: QueryRewriter | None = None,
    ):
        self.settings = settings or get_settings()
        self.settings.ensure_dirs()
        self.registry = registry or SourceRegistry(self.settings.sources_dir, self.settings)
        self.db = db or Database(self.settings.db_path)
        self.db.init_schema()
        self._llm = llm
        self._llm_error: str | None = None
        self.embedding = embedding or create_embedding(self.settings)
        self.reranker = reranker or create_reranker(self.settings)
        self.store = vector_store or build_vector_store(self.settings)
        self.retriever = HybridRetriever(self.db, self.embedding, self.store, self.settings)
        self.rewriter = rewriter or create_rewriter(self.settings)
        self.last_context: BuiltContext | None = None

    # ------------------------------------------------------------------- llm
    @property
    def llm(self) -> LLMProvider:
        if self._llm is None:
            try:
                self._llm = create_llm(self.settings)
            except ProviderError as exc:
                self._llm_error = str(exc)
                log.warning("LLM provider unavailable (%s); falling back to offline extractive mode", exc)
                self._llm = OfflineLLM()
        return self._llm

    # ------------------------------------------------------------------ search
    def search(
        self,
        question: str,
        filters: SearchFilters | None = None,
        top_k: int | None = None,
        use_rerank: bool = True,
        exam_year: int | None = None,
        exam_date: str | None = None,
    ) -> list[RetrievedChunk]:
        plan, plans, _subqueries = self._plans(question)
        legal = resolve_applicable_date(exam_year, exam_date)
        filters = self._prepare_filters(filters, legal.applicable_date)
        chunks = self.retriever.retrieve_multi(plans, filters, top_k=top_k)
        if use_rerank:
            chunks = rerank_chunks(
                plan.expanded_query, chunks, self.reranker, top_n=self.settings.rerank_top_k
            )
        return chunks

    # ------------------------------------------------------------------ prepare
    def _prepare(
        self,
        question: str,
        filters: SearchFilters | None,
        exam_year: int | None,
        exam_date: str | None,
        language: str | None,
        use_rerank: bool,
    ) -> PreparedQuery:
        provider = self.llm
        if provider.is_remote and self.settings.private_mode:
            raise ProviderError(
                "PRIVATE_MODE=true verhindert die Nutzung eines externen LLM-Providers. "
                "Konfigurieren Sie einen lokalen Provider oder deaktivieren Sie PRIVATE_MODE bewusst."
            )
        plan, plans, subqueries = self._plans(question)
        legal = resolve_applicable_date(exam_year, exam_date)
        remote = provider.is_remote
        filters = self._prepare_filters(filters, legal.applicable_date)

        if (
            use_rerank
            and len(plans) > 1
            and self.settings.retrieval_fusion_mode == "rerank_per_query"
        ):
            per_query: list[list[RetrievedChunk]] = []
            for subplan in plans:
                candidates = self.retriever.retrieve(
                    subplan, filters, top_k=self.settings.retrieval_top_k
                )
                per_query.append(
                    rerank_chunks(
                        subplan.expanded_query,
                        candidates,
                        self.reranker,
                        top_n=self.settings.rerank_top_k,
                    )
                )
            retrieved = fuse_ranked(per_query, top_k=self.settings.rerank_top_k)
        else:
            retrieved = self.retriever.retrieve_multi(plans, filters)
            if use_rerank:
                retrieved = rerank_chunks(
                    plan.expanded_query, retrieved, self.reranker, top_n=self.settings.rerank_top_k
                )
        ctx = build_context(
            retrieved,
            self.db,
            max_tokens=self.settings.max_context_tokens,
            remote_llm=remote,
        )
        self.last_context = ctx

        warnings = list(legal.warnings) + list(ctx.warnings)
        warnings += self._citation_version_warnings(ctx, legal.applicable_date)
        warnings += self._exam_warnings(ctx)
        warnings = list(dict.fromkeys(warnings))
        if self._llm_error:
            warnings.append(
                "Kein LLM konfiguriert; die Antwort ist eine extraktive Offline-Zusammenstellung, keine KI-Analyse."
            )
        if not ctx.used_chunks:
            warnings.append("Keine passenden Auszüge in der lokalen Wissensbasis gefunden.")

        messages = build_messages(
            question,
            ctx,
            legal_date=legal.applicable_date,
            legal_basis=legal.basis,
            warnings=warnings,
            language=language or plan.language,
        )
        return PreparedQuery(
            question=question,
            provider=provider,
            context=ctx,
            messages=messages,
            warnings=warnings,
            legal_date=legal.applicable_date,
            subqueries=subqueries,
        )

    # --------------------------------------------------------------------- ask
    def ask(
        self,
        question: str,
        filters: SearchFilters | None = None,
        *,
        exam_year: int | None = None,
        exam_date: str | None = None,
        language: str | None = None,
        use_rerank: bool = True,
    ) -> Answer:
        prepared = self._prepare(question, filters, exam_year, exam_date, language, use_rerank)
        result = generate(prepared.provider, prepared.messages)
        prepared.warnings = list(dict.fromkeys(
            prepared.warnings + self._unsupported_citation_warnings(result.text, prepared.context)
        ))
        self.db.log_usage(
            provider=prepared.provider.name,
            model=result.model,
            operation="ask",
            usage=result.usage,
            cost_usd=result.cost_usd,
            note=question[:200],
        )
        return self._to_answer(prepared, result.text, result.usage, result.model, result.cost_usd)

    def ask_stream(
        self,
        question: str,
        filters: SearchFilters | None = None,
        *,
        exam_year: int | None = None,
        exam_date: str | None = None,
        language: str | None = None,
        use_rerank: bool = True,
    ) -> Iterator[dict]:
        """Yield {'type': 'token'|'done'|'error'} events with real provider streaming."""
        try:
            prepared = self._prepare(question, filters, exam_year, exam_date, language, use_rerank)
            yield {
                "type": "sources",
                "citations": [c.model_dump() for c in prepared.context.citations],
                "warnings": prepared.warnings,
                "subqueries": prepared.subqueries,
            }
            collected: list[str] = []
            for token in prepared.provider.stream(prepared.messages):  # type: ignore[attr-defined]
                collected.append(token)
                yield {"type": "token", "text": token}
            text = "".join(collected)
            prepared.warnings = list(dict.fromkeys(
                prepared.warnings + self._unsupported_citation_warnings(text, prepared.context)
            ))
            usage = getattr(prepared.provider, "last_usage", None) or TokenUsage(
                completion_tokens=estimate_tokens(text)
            )
            model = getattr(prepared.provider, "last_model", None) or prepared.provider.model
            cost = None
            if hasattr(prepared.provider, "_cost"):
                cost = prepared.provider._cost(usage)  # type: ignore[attr-defined]
            self.db.log_usage(
                provider=prepared.provider.name,
                model=model,
                operation="ask_stream",
                usage=usage,
                cost_usd=cost,
                note=question[:200],
            )
            answer = self._to_answer(prepared, text, usage, model, cost)
            yield {"type": "done", "answer": answer.model_dump()}
        except ProviderError as exc:
            yield {"type": "error", "error": str(exc)}
        except Exception as exc:  # noqa: BLE001 - streaming endpoint must not crash
            log.exception("streaming failed")
            yield {"type": "error", "error": f"{type(exc).__name__}: {exc}"}

    # ------------------------------------------------------------------ helpers
    def _to_answer(
        self,
        prepared: PreparedQuery,
        text: str,
        usage: TokenUsage,
        model: str | None,
        cost: float | None,
    ) -> Answer:
        return Answer(
            question=prepared.question,
            answer=text,
            citations=prepared.context.citations,
            sources_markdown=prepared.context.sources_markdown,
            warnings=prepared.warnings,
            legal_date=prepared.legal_date,
            provider=prepared.provider.name,
            model=model,
            usage=usage,
            cost_usd=cost,
            context_chunk_ids=[c.chunk_id for c in prepared.context.used_chunks],
            query_subqueries=prepared.subqueries,
            external_api_used=prepared.provider.is_remote,
        )

    def _plans(self, question: str) -> tuple[object, list, list[str]]:
        """Original plan + optional rewritten sub-query plans (deduplicated)."""
        plan = plan_query(question)
        plans = [plan]
        texts = [plan.retrieval_text or question]
        if self.rewriter.name != "none" and len(question) >= self.settings.query_rewrite_min_chars:
            rewritten = self.rewriter.rewrite(question)
            for subquery in rewritten.subqueries:
                if not subquery.strip():
                    continue
                subplan = plan_query(subquery)
                text = subplan.retrieval_text or subquery
                if text in texts:
                    continue
                texts.append(text)
                plans.append(subplan)
        return plan, plans, texts

    def _prepare_filters(self, filters: SearchFilters | None, legal_date: str | None) -> SearchFilters:
        # Rights are enforced in the context builder, not by dropping candidates:
        # the user must see *that* something was withheld, not silently get less.
        filters = filters or SearchFilters()
        if legal_date:
            filters.valid_on = legal_date
        return filters

    def _citation_version_warnings(self, ctx: BuiltContext, legal_date: str | None) -> list[str]:
        if not legal_date:
            return []
        slugs: list[str] = []
        for citation in ctx.citations:
            if citation.law_name:
                law = self.registry.law(citation.law_name)
                if law and law.get("slug"):
                    slugs.append(str(law["slug"]))
        return version_warnings(self.db, slugs, legal_date)

    def _unsupported_citation_warnings(self, answer_text: str, ctx: BuiltContext) -> list[str]:
        """Flag legal citations in the answer that are absent from the retrieved excerpts.

        LLMs happily cite paragraphs from parametric knowledge. Faithfulness metrics do not
        catch that; this guard makes it visible instead of silently trusting the answer.
        """
        allowed = {
            (chunk.law_name.upper(), chunk.section)
            for chunk in ctx.used_chunks
            if chunk.law_name and chunk.section
        }
        if not ctx.used_chunks:
            return []
        missing: list[str] = []
        for citation in parse_citations(answer_text):
            if not citation.law or not citation.sections:
                continue
            for section in citation.sections:
                if (citation.law.upper(), section) not in allowed:
                    missing.append(f"{citation.law} § {section}")
        unique = sorted(set(missing))
        if not unique:
            return []
        return [
            "Die Antwort zitiert Fundstellen, die in den bereitgestellten Auszügen NICHT enthalten sind: "
            + ", ".join(unique[:10])
            + ". Diese Angaben sind nicht durch den lokalen Kontext belegt und müssen an der amtlichen "
            "Quelle geprüft werden."
        ]

    def _exam_warnings(self, ctx: BuiltContext) -> list[str]:
        exam_docs = [
            chunk for chunk in ctx.used_chunks if chunk.document_type == DocumentType.EXAM_QUESTION
        ]
        if not exam_docs:
            return []
        years = sorted({chunk.exam_year for chunk in exam_docs if chunk.exam_year})
        suffix = f" ({', '.join(str(y) for y in years)})" if years else ""
        return [
            "Die Antwort bezieht sich auf WPK-Prüfungsaufgaben"
            + suffix
            + ". Es handelt sich um eine KI-Lösungsskizze, nicht um eine offizielle Musterlösung; "
            "offizielle Lösungen sind auf den WPK-Archivseiten nicht veröffentlicht."
        ]
