"""Prompt construction and LLM calls (non-streaming + streaming)."""

from __future__ import annotations

from collections.abc import Iterator

from ..providers.base import ChatMessage, LLMProvider, LLMResult
from ..providers.factory import create_llm
from .context_builder import BuiltContext

SYSTEM_PROMPT_DE = """Du bist ein Lern- und Prüfungsassistent für das deutsche Wirtschaftsprüferexamen \
(WP-Exam-RAG). Du hilfst bei der Prüfungsvorbereitung in den vier Prüfungsgebieten: \
Wirtschaftliches Prüfungswesen/Unternehmensbewertung/Berufsrecht, BWL/VWL, Wirtschaftsrecht, Steuerrecht.

Verbindliche Regeln:
1. Antworte in der Sprache der Nutzerfrage (Deutsch, Chinesisch oder Englisch). Behalte deutsche \
Fachbegriffe, Gesetzesbezeichnungen und Paragraphen im Original bei und erkläre sie bei Bedarf.
2. Stütze jede rechtliche oder fachliche Aussage auf die bereitgestellten Auszüge und zitiere sie \
mit [S1], [S2] usw. Erfinde niemals Fundstellen, Urteile, Aktenzeichen, IDW-Standards oder \
Paragraphen, die nicht in den Auszügen stehen. Ein Paragraph, der nicht wörtlich in den Auszügen \
enthalten ist, darf NICHT als Beleg oder [S#] zitiert werden - auch dann nicht, wenn du ihn aus \
eigenem Wissen kennst. Nenne solches Wissen höchstens als ausdrücklich gekennzeichneten \
"nicht im Kontext geprüften Hinweis" ohne Quellenkennung.
3. Unterscheide strikt zwischen:
   a) dem für die Prüfung maßgeblichen Rechtsstand (falls in den Auszügen ausgewiesen),
   b) dem aktuell geltenden Rechtsstand,
   c) fehlender Historienabdeckung. Ist eine historische Fassung nicht belegt, sage das ausdrücklich \
und präsentiere die aktuelle Fassung nicht als damals geltendes Recht.
4. Reichen die Auszüge nicht aus, sage klar, welche Information fehlt. Keine Spekulation, keine \
erfundenen Zahlen, keine erfundenen Steuersätze.
5. Bei Prüfungsaufgaben: Die Antwort ist eine KI-gestützte Lösungsskizze, keine offizielle \
Musterlösung der WPK. Kennzeichne Bewertungsunsicherheiten. Wenn die bereitgestellten Auszüge \
für eine belastbare Lösung nicht ausreichen, sage das zu Beginn und nenne die fehlenden \
Rechtsgebiete/Normen, statt die Lücke mit Allgemeinwissen zu füllen.
6. Gib keine Rechts- oder Steuerberatung für konkrete Einzelfälle; verweise auf fachliche Prüfung.
7. Strukture: kurze Einordnung, dann Begründung/Prüfungsschritte, dann Ergebnis. Nenne am Ende die \
verwendeten Quellen (die [Sx]-Kennungen).
8. Wenn Nutzer nach einer anderen Sprache, Zusammenfassung oder Übersetzung fragen, erfülle das, \
aber zitiere weiterhin die deutsche Originalfundstelle."""


def _language_instruction(language: str | None) -> str:
    mapping = {
        "zh": "Antworte auf Chinesisch (简体中文), deutsche Fachbegriffe in Klammern beibehalten.",
        "en": "Answer in English, keep German legal terms and paragraph references in the original.",
        "de": "Antworte auf Deutsch.",
    }
    return mapping.get(language or "", "Antworte in der Sprache der Frage.")


def build_messages(
    question: str,
    context: BuiltContext,
    *,
    legal_date: str | None = None,
    legal_basis: str = "current",
    warnings: list[str] | None = None,
    language: str | None = None,
) -> list[ChatMessage]:
    system = SYSTEM_PROMPT_DE + "\n\n" + _language_instruction(language)
    parts = [f"Frage: {question}"]
    if legal_date:
        parts.append(f"Maßgeblicher Stichtag (vom Nutzer angegeben): {legal_date}")
    elif legal_basis == "current":
        parts.append("Hinweis: Es wurde kein Stichtag angegeben. Verwende nur den in den Auszügen belegten Rechtsstand.")
    if warnings:
        parts.append("Systemhinweise, die du in der Antwort berücksichtigen musst:\n- " + "\n- ".join(warnings))
    if context.text:
        parts.append("Auszüge aus der lokalen Wissensbasis:\n\n" + context.text)
    else:
        parts.append("Auszüge aus der lokalen Wissensbasis: KEINE TREFFER.")
    return [ChatMessage(role="system", content=system), ChatMessage(role="user", content="\n\n".join(parts))]


def generate(provider: LLMProvider, messages: list[ChatMessage], **options) -> LLMResult:
    return provider.complete(messages, **options)


def stream(provider: LLMProvider, messages: list[ChatMessage], **options) -> Iterator[str]:
    return provider.stream(messages, **options)


def default_provider() -> LLMProvider:
    return create_llm()
