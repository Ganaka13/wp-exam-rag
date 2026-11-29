"""Legal citation parsing and formatting.

Handles the citation forms that matter for the WP exam:
  § 253 Abs. 3 S. 1 HGB
  §§ 253, 254 HGB
  HGB § 253
  Art. 5 Abs. 1 VO (EU) Nr. 537/2014
  IAS 36.12 / IFRS 15
  IDW PS 200 Tz. 5
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..models import Chunk, Citation

# Known law abbreviations (normalised keys) -> canonical display form
LAW_ALIASES: dict[str, str] = {
    "hgb": "HGB",
    "bgb": "BGB",
    "gmbhg": "GmbHG",
    "aktg": "AktG",
    "geng": "GenG",
    "publg": "PublG",
    "ao": "AO",
    "estg": "EStG",
    "estdv": "EStDV",
    "kstg": "KStG",
    "kstdv": "KStDV",
    "ustg": "UStG",
    "ustdv": "UStDV",
    "gewstg": "GewStG",
    "gewstdv": "GewStDV",
    "astg": "AStG",
    "umwstg": "UmwStG",
    "umwg": "UmwG",
    "erbstg": "ErbStG",
    "bewg": "BewG",
    "grestg": "GrEStG",
    "fgo": "FGO",
    "wpo": "WPO",
    "wiprpruefv": "WiPrPrüfV",
    "inso": "InsO",
    "starug": "StaRUG",
    "ias": "IAS",
    "ifrs": "IFRS",
    "idw ps": "IDW PS",
    "idw rs": "IDW RS",
    "idw es": "IDW ES",
}

PARAGRAPH_RE = re.compile(
    r"(?:§{1,2})\s*(?P<sections>\d+[a-z]?(?:\s*(?:,|und|bis)\s*\d+[a-z]?)*)"
    r"(?:\s*Abs\.?\s*(?P<absatz>\d+[a-z]?))?"
    r"(?:\s*(?:S\.|Satz)\s*(?P<satz>\d+))?"
    r"(?:\s*(?:Nr\.|Nummer)\s*(?P<nr>\d+[a-z]?))?"
    r"\s*(?P<law>[A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-]{1,20})?",
)

LAW_FIRST_RE = re.compile(
    r"(?P<law>[A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-]{1,20})\s*§{1,2}\s*(?P<section>\d+[a-z]?)"
    r"(?:\s*Abs\.?\s*(?P<absatz>\d+[a-z]?))?",
)

ARTICLE_RE = re.compile(
    r"Art\.?\s*(?P<article>\d+[a-z]?)\s*(?:Abs\.?\s*(?P<absatz>\d+))?\s*"
    r"(?P<act>(?:VO|RL|Richtlinie|Verordnung)\s*\(?(?:EU|EG|EWG)?\)?\s*(?:Nr\.?\s*)?[\d/]+)?",
    re.IGNORECASE,
)

STANDARD_RE = re.compile(
    r"(?P<standard>IDW\s+(?:PS|RS|ES)\s*\d+(?:\.\d+)?|IAS\s*\d+(?:\.\d+)?|IFRS\s*\d+(?:\.\d+)?)"
    r"(?:\s*(?:Tz\.|Rn\.|Ziffer)\s*(?P<tz>\d+(?:\.\d+)?))?",
    re.IGNORECASE,
)

SECTION_SPLIT_RE = re.compile(r"\s*(?:,|und|bis)\s*")


@dataclass
class ParsedCitation:
    law: str | None = None
    sections: list[str] | None = None
    absatz: str | None = None
    satz: str | None = None
    nr: str | None = None
    article: str | None = None
    standard: str | None = None
    tz: str | None = None
    kind: str = "paragraph"

    def keys(self) -> list[str]:
        return self.sections or []


def canonical_law(token: str | None) -> str | None:
    if not token:
        return None
    key = token.strip().lower()
    key = key.replace(".", "").replace(" ", " ")
    return LAW_ALIASES.get(key, token.strip())


def parse_citations(text: str, limit: int = 8) -> list[ParsedCitation]:
    results: list[ParsedCitation] = []
    seen: set[tuple] = set()

    for match in LAW_FIRST_RE.finditer(text):
        law = canonical_law(match.group("law"))
        key = ("law_first", law, match.group("section"), match.group("absatz"))
        if key in seen:
            continue
        seen.add(key)
        results.append(
            ParsedCitation(
                law=law,
                sections=[match.group("section")],
                absatz=match.group("absatz"),
                kind="paragraph",
            )
        )

    for match in PARAGRAPH_RE.finditer(text):
        raw_sections = match.group("sections")
        sections = [s.strip() for s in SECTION_SPLIT_RE.split(raw_sections) if s.strip()]
        law = canonical_law(match.group("law"))
        for section in sections[:4]:
            key = ("paragraph", law, section, match.group("absatz"))
            if key in seen:
                continue
            seen.add(key)
            results.append(
                ParsedCitation(
                    law=law,
                    sections=[section],
                    absatz=match.group("absatz"),
                    satz=match.group("satz"),
                    nr=match.group("nr"),
                    kind="paragraph",
                )
            )

    for match in ARTICLE_RE.finditer(text):
        act = match.group("act")
        key = ("article", act, match.group("article"))
        if key in seen:
            continue
        seen.add(key)
        results.append(
            ParsedCitation(
                standard=f"Art. {match.group('article')} {act or ''}".strip(),
                absatz=match.group("absatz"),
                kind="article",
            )
        )

    for match in STANDARD_RE.finditer(text):
        key = ("standard", match.group("standard").upper())
        if key in seen:
            continue
        seen.add(key)
        results.append(
            ParsedCitation(
                standard=match.group("standard").upper(),
                tz=match.group("tz"),
                kind="standard",
            )
        )
    return results[:limit]


def citation_from_chunk(chunk: Chunk, quote_chars: int = 400) -> Citation:
    if chunk.law_name and chunk.section:
        label = f"{chunk.law_name} § {chunk.section}"
        if chunk.absatz:
            label += f" Abs. {chunk.absatz}"
    elif chunk.question_number:
        label = f"{chunk.title or 'Aufgabe'} ({chunk.exam_year or '?'})"
    else:
        label = chunk.title or chunk.structural_path or "Dokument"
    return Citation(
        label=label,
        title=chunk.title,
        law_name=chunk.law_name,
        section=chunk.section,
        absatz=chunk.absatz,
        page_start=chunk.page_start,
        page_end=chunk.page_end,
        document_id=chunk.document_id,
        chunk_id=chunk.chunk_id,
        source_url=chunk.source_url,
        valid_from=chunk.valid_from,
        valid_to=chunk.valid_to,
        quote=chunk.text[:quote_chars],
    )
