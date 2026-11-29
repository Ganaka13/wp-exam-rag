"""Query understanding: language, citations and cross-lingual expansion."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ..legal.citations import ParsedCitation, parse_citations
from ..util import normalize_space

DEFAULT_GLOSSARY = Path("resources/glossary.yaml")

STOPWORDS = {
    "aber", "alle", "allen", "aller", "alles", "also", "andere", "anderen", "auch", "auf",
    "aus", "bei", "beim", "bitte", "das", "dass", "dem", "den", "der", "des", "die", "dies",
    "diese", "dieser", "dieses", "durch", "ein", "eine", "einem", "einen", "einer", "eines",
    "für", "gegen", "haben", "hat", "hier", "ich", "ihre", "im", "in", "ist", "kann", "mit",
    "nach", "nicht", "noch", "nur", "oder", "sich", "sie", "sind", "sowie", "über", "und",
    "unter", "vom", "von", "vor", "war", "was", "welche", "wenn", "werden", "wie", "wird",
    "wirden", "zu", "zum", "zur", "zwischen", "the", "and", "for", "with", "that", "this",
}

MAX_RETRIEVAL_CHARS = 700


def condense_query(text: str, max_chars: int = MAX_RETRIEVAL_CHARS) -> str:
    """Build a retrieval query for long exam prompts.

    A full 4-8k character WPK task is dominated by narrative preamble; embedding and
    BM25 then drift away from the legal issue. We keep the task heading, the opening
    sentences and the most frequent content words (German nouns are usually long).
    """
    import re

    text = normalize_space(text)
    if len(text) <= max_chars:
        return text
    import re as _re

    # Strip our own eval-set wrapper ("WPK-Prüfungsaufgabe 2026 Termin 1 Modul 2 – Aufgabe 1:")
    # so that words like "Prüfung"/"Modul" do not dominate retrieval.
    text = _re.sub(
        r"^WPK-Pr[uü]fungsaufgabe[^:]{0,120}:\s*", "", text, flags=_re.IGNORECASE
    ).strip()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    heading = ""
    for line in lines:
        if "Aufgabe" in line or "Modul" in line or "Prüfungsaufgabe" in line:
            heading = line[:220]
            break
    body = text[len(heading) :] if heading else text
    opening = body[:320].strip()
    words = re.findall(r"[A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß\-]{4,}", body.lower())
    counts: dict[str, int] = {}
    for word in words:
        if word in STOPWORDS:
            continue
        counts[word] = counts.get(word, 0) + 1
    keywords = [w for w, _ in sorted(counts.items(), key=lambda kv: (-kv[1], -len(kv[0])))[:14]]
    query = " ".join(part for part in (heading, opening, " ".join(keywords)) if part)
    return query[:max_chars]


def _long_text(question: str) -> bool:
    return len(question) > 900


@dataclass
class QueryPlan:
    original: str
    language: str = "unknown"
    expansion_terms: list[str] = field(default_factory=list)
    citations: list[ParsedCitation] = field(default_factory=list)
    fts_query: str = ""
    retrieval_text: str = ""
    subqueries: list[str] = field(default_factory=list)

    @property
    def expanded_query(self) -> str:
        base = self.retrieval_text or self.original
        if not self.expansion_terms:
            return base
        return base + " " + " ".join(self.expansion_terms)


def load_glossary(path: Path | str | None = None) -> list[dict]:
    path = Path(path or DEFAULT_GLOSSARY)
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data.get("terms", []) or []


def expand_query(
    question: str, glossary: list[dict] | None = None, max_terms: int = 12
) -> list[str]:
    glossary = glossary if glossary is not None else load_glossary()
    lowered = question.lower()
    expansions: list[str] = []
    for entry in glossary:
        matched = False
        for key in ("zh", "en"):
            value = (entry.get(key) or "").strip().lower()
            if value and value in lowered:
                matched = True
                break
        if matched:
            for term in (entry.get("de") or "").split():
                if len(term) > 2 and term.lower() not in lowered:
                    expansions.append(term)
    # de-duplicate, keep order, cap length
    seen: set[str] = set()
    unique = []
    for term in expansions:
        key = term.lower()
        if key not in seen:
            seen.add(key)
            unique.append(term)
    return unique[:max_terms]


def plan_query(question: str, glossary: list[dict] | None = None) -> QueryPlan:
    from ..util import guess_language

    question = normalize_space(question)
    plan = QueryPlan(original=question, language=guess_language(question))
    retrieval_text = condense_query(question) if _long_text(question) else question
    plan.retrieval_text = retrieval_text
    plan.citations = parse_citations(question)
    plan.expansion_terms = expand_query(question, glossary)
    plan.fts_query = (retrieval_text + " " + " ".join(plan.expansion_terms)).strip()
    return plan
