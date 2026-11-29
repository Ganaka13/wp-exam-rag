"""Query rewriting for long exam prompts.

The original question is always kept for answer generation; rewriting only builds
better retrieval queries. Three modes:

* ``none``      – use the question as-is
* ``heuristic`` – condensed query (heading + opening + frequent content words)
* ``llm``       – a small/cheap model returns structured sub-queries (cached)

Any LLM failure falls back to the heuristic, never to an error.
"""

from __future__ import annotations

import hashlib
import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

from ..config import Settings, get_settings
from ..logging import get_logger
from ..providers.base import ChatMessage, LLMProvider, ProviderError
from ..providers.llm.openai_compatible import OpenAICompatibleLLM
from ..util import iso_now
from .query import condense_query

log = get_logger(__name__)

PROMPT_VERSION = "v1"
MAX_SUBQUERY_CHARS = 220

SYSTEM_PROMPT = """Du bist ein Retrieval-Query-Rewriter für ein deutschsprachiges WP-Exam-RAG-System.
Aufgabe: Zerlege eine lange Prüfungsaufgabe in 2 bis {max_queries} kurze, suchbare Unterfragen
für die Suche in Gesetzestexten, BMF-Handbüchern, BFH-Urteilen und OER-Lehrbüchern.

Regeln:
- Gib ausschließlich valides JSON zurück, ohne Markdown.
- Übernimm §-Angaben, Gesetzesabkürzungen, Beträge, Prozentsätze, Fristen und Jahreszahlen wörtlich.
- Behalte Negationen ("nicht", "nur", "ausgenommen") bei.
- Erfinde keine Rechtsgebiete, Paragraphen oder Parteien, die nicht im Text stehen.
- Keine Antwort, keine Lösung, keine Rechtsberatung - nur Suchanfragen.
- Jede Suchanfrage ist maximal 200 Zeichen lang, deutsch, mit den wichtigsten Fachbegriffen.

Schema:
{{"issues": ["..."], "search_queries": ["...", "..."], "keywords": ["..."]}}"""


@dataclass
class RewriteResult:
    subqueries: list[str]
    issues: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    provider: str = "heuristic"
    cached: bool = False


class QueryRewriter(ABC):
    name = "none"

    @abstractmethod
    def rewrite(self, question: str) -> RewriteResult: ...


class NoopRewriter(QueryRewriter):
    name = "none"

    def rewrite(self, question: str) -> RewriteResult:
        return RewriteResult(subqueries=[question], provider=self.name)


class HeuristicRewriter(QueryRewriter):
    name = "heuristic"

    def rewrite(self, question: str) -> RewriteResult:
        return RewriteResult(subqueries=[condense_query(question)], provider=self.name)


def _clean_text(value: object) -> str:
    return " ".join(str(value).split()).strip()


class LLMRewriter(QueryRewriter):
    name = "llm"

    def __init__(
        self,
        settings: Settings | None = None,
        llm: LLMProvider | None = None,
        cache_path: Path | str | None = None,
        max_subqueries: int | None = None,
    ):
        self.settings = settings or get_settings()
        self.max_subqueries = max_subqueries or self.settings.query_rewrite_max_subqueries
        self.cache_path = Path(cache_path or (self.settings.index_dir / "query_rewrite_cache.json"))
        self._llm = llm
        self._cache: dict[str, dict] = {}
        self._load_cache()

    # ------------------------------------------------------------------ cache
    def _load_cache(self) -> None:
        if not self.cache_path.exists():
            return
        try:
            self._cache = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            log.warning("query-rewrite cache unreadable; starting empty")
            self._cache = {}

    def _save_cache(self) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._cache, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.cache_path)

    def _key(self, question: str) -> str:
        model = self.settings.query_rewrite_model or ""
        return hashlib.sha256(f"{PROMPT_VERSION}|{model}|{question}".encode()).hexdigest()

    # -------------------------------------------------------------------- llm
    def _provider(self) -> LLMProvider:
        if self._llm is not None:
            return self._llm
        model = self.settings.query_rewrite_model
        if not model:
            raise ProviderError("QUERY_REWRITE_MODEL is not configured")
        api_key = (
            self.settings.llm_api_key.get_secret_value() if self.settings.llm_api_key else None
        )
        self._llm = OpenAICompatibleLLM(
            self.settings.llm_base_url,
            api_key,
            model,
            label="query_rewrite",
            temperature=0.0,
            max_tokens=600,
            timeout=45.0,
            max_retries=1,
            extra_body=self.settings.llm_extra_body,
        )
        return self._llm

    @staticmethod
    def _parse(text: str) -> dict | None:
        text = text.strip()
        if text.startswith("```"):
            text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return None

    def rewrite(self, question: str) -> RewriteResult:
        key = self._key(question)
        cached = self._cache.get(key)
        if cached:
            return RewriteResult(
                subqueries=list(cached.get("subqueries") or []),
                issues=list(cached.get("issues") or []),
                keywords=list(cached.get("keywords") or []),
                provider=self.name,
                cached=True,
            )
        prompt = SYSTEM_PROMPT.format(max_queries=self.max_subqueries)
        try:
            result = self._provider().complete(
                [
                    ChatMessage("system", prompt),
                    ChatMessage("user", question[:8000]),
                ]
            )
            payload = self._parse(result.text) or {}
            subqueries = [
                _clean_text(q)[:MAX_SUBQUERY_CHARS]
                for q in (payload.get("search_queries") or [])
                if _clean_text(q)
            ]
            if not subqueries:
                raise ProviderError("rewriter returned no search_queries")
            subqueries = subqueries[: self.max_subqueries]
            issues = [_clean_text(x)[:160] for x in (payload.get("issues") or [])][:8]
            keywords = [_clean_text(x)[:80] for x in (payload.get("keywords") or [])][:20]
        except Exception as exc:  # noqa: BLE001 - rewrite must never break retrieval
            log.warning("LLM query rewrite failed (%s); falling back to heuristic", exc)
            return HeuristicRewriter().rewrite(question)

        self._cache[key] = {
            "subqueries": subqueries,
            "issues": issues,
            "keywords": keywords,
            "question_head": question[:200],
            "created_at": iso_now(),
        }
        try:
            self._save_cache()
        except OSError as exc:
            log.warning("could not save query-rewrite cache: %s", exc)
        return RewriteResult(
            subqueries=subqueries, issues=issues, keywords=keywords, provider=self.name
        )


def create_rewriter(settings: Settings | None = None, llm: LLMProvider | None = None) -> QueryRewriter:
    settings = settings or get_settings()
    provider = (settings.query_rewrite_provider or "heuristic").lower()
    if provider == "none":
        return NoopRewriter()
    if provider == "llm":
        return LLMRewriter(settings, llm=llm)
    return HeuristicRewriter()
