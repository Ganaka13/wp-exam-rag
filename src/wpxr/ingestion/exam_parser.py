"""Exam paper segmentation (WPK Klausuren).

WPK papers start a new Aufgabe with headings like "Aufgabe 1", "Aufgabe 2",
"Teilaufgabe 3" or "Frage 4". Segmentation is heuristic and always keeps the
full text: if no heading is found the whole document becomes one part.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .pdf_parser import PdfPage

HEADING_RE = re.compile(
    r"(?m)^\s*(?P<kind>Aufgabe|Teilaufgabe|Frage)\s*(?P<num>\d+(?:\.\d+)*)\s*[:.)]?\s*(?P<rest>.*)$",
    re.IGNORECASE,
)
SECTION_RE = re.compile(
    r"(?mi)^\s*(?P<kind>Sachverhalt|Aufgabenstellung|Hinweise?|Bearbeitungshinweise|Punkte)\b.*$"
)
# WPK papers usually number tasks as "1. Titel (60 Punkte)" rather than "Aufgabe 1".
NUM_HEADING_RE = re.compile(r"(?m)^[ \t]*(?P<num>\d{1,2})\.\s+(?P<title>[A-ZÄÖÜ][^\n]{3,160})[ \t]*$")

# Lines starting with these words are answer prompts, not task titles.
PROMPT_STARTS = {
    "nehmen",
    "gehen",
    "warum",
    "wie",
    "welche",
    "welcher",
    "welches",
    "nennen",
    "erläutern",
    "erlaeutern",
    "begründen",
    "begruenden",
    "beschreiben",
    "beurteilen",
    "ermitteln",
    "berechnen",
    "stellen",
    "zeigen",
    "geben",
    "prüfen",
}


@dataclass
class ExamPart:
    number: str | None
    kind: str | None
    title: str
    text: str
    page_start: int | None = None
    page_end: int | None = None
    sections: list[str] = field(default_factory=list)


def _page_for_offset(pages: list[PdfPage], offsets: list[int], offset: int) -> int | None:
    page = None
    for idx, start in enumerate(offsets):
        if start <= offset:
            page = pages[idx].number
        else:
            break
    return page


def _increasing_runs(matches: list[re.Match]) -> list[list[re.Match]]:
    """Group headings into runs of increasing task numbers (1,2,3,...)."""
    runs: list[list[re.Match]] = []
    current: list[re.Match] = []
    expected = 1
    for match in matches:
        raw = match.group("num")
        if not str(raw).isdigit():
            continue  # e.g. "Aufgabe 1.1" - sub-numbering is not a task sequence
        number = int(raw)
        if number == 1:
            if len(current) >= 2:
                runs.append(current)
            current = [match]
            expected = 2
        elif number == expected:
            current.append(match)
            expected += 1
        else:
            if len(current) >= 2:
                runs.append(current)
            current = []
            expected = 1
    if len(current) >= 2:
        runs.append(current)
    return runs


def _median_body(run: list[re.Match], full: str) -> float:
    bodies = []
    for index, match in enumerate(run):
        end = run[index + 1].start() if index + 1 < len(run) else len(full)
        bodies.append(max(0, end - match.end()))
    bodies.sort()
    return bodies[len(bodies) // 2] if bodies else 0.0


def _plausible_title(match: re.Match) -> bool:
    title = (match.groupdict().get("title") or match.groupdict().get("rest") or "").strip()
    if not title or len(title) > 130:
        return False
    if title.endswith((".", ",", ";", ":")):
        return False
    first = re.split(r"[\s,]", title, maxsplit=1)[0].lower()
    return first not in PROMPT_STARTS


def _filter_runs(runs: list[list[re.Match]], full: str) -> list[list[re.Match]]:
    return [
        run
        for run in runs
        if _median_body(run, full) >= 250 and all(_plausible_title(match) for match in run)
    ]


def _numeric_headings(full: str) -> list[re.Match]:
    """Best numbered-task run. Table-of-contents lists are filtered out."""
    matches = list(NUM_HEADING_RE.finditer(full))
    if len(matches) < 2:
        return []
    runs = _filter_runs(_increasing_runs(matches), full)
    if not runs:
        return []
    return max(runs, key=lambda run: run[-1].start() - run[0].start())


def _keyword_headings(full: str) -> list[re.Match]:
    """Best "Aufgabe N" / "Frage N" run (task overview pages are filtered out)."""
    matches = [
        m for m in HEADING_RE.finditer(full) if len(m.group(0)) <= 300 and m.group("num").isdigit()
    ]
    if len(matches) < 2:
        return []
    runs = _filter_runs(_increasing_runs(matches), full)
    if not runs:
        return []
    return max(runs, key=lambda run: run[-1].start() - run[0].start())


def _clean_heading(title: str) -> str:
    title = re.sub(r"\s*\(?\d{1,3}\s*Punkte\)?\s*$", "", title, flags=re.I)
    return " ".join(title.split()).strip(" -–—")


def segment_exam(pages: list[PdfPage]) -> list[ExamPart]:
    if not pages:
        return []
    offsets: list[int] = []
    parts_text: list[str] = []
    cursor = 0
    for page in pages:
        offsets.append(cursor)
        parts_text.append(page.text)
        cursor += len(page.text) + 2
    full = "\n\n".join(parts_text)

    keyword = _keyword_headings(full)
    numeric = _numeric_headings(full)
    if keyword and numeric:
        matches = keyword if keyword[0].start() <= numeric[0].start() and len(keyword) >= len(numeric) else numeric
    else:
        matches = keyword or numeric

    if not matches:
        return [
            ExamPart(
                number=None,
                kind=None,
                title="",
                text=full.strip(),
                page_start=pages[0].number,
                page_end=pages[-1].number,
            )
        ]

    result: list[ExamPart] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(full)
        body = full[match.end() : end].strip()
        heading_rest = " ".join(
            (match.groupdict().get("title") or match.groupdict().get("rest") or "").split()
        )
        heading_rest = _clean_heading(heading_rest)
        sections = [m.group("kind") for m in SECTION_RE.finditer(body)]
        result.append(
            ExamPart(
                number=match.group("num"),
                kind="aufgabe",
                title=heading_rest[:300],
                text=body,
                page_start=_page_for_offset(pages, offsets, match.start()),
                page_end=_page_for_offset(pages, offsets, end),
                sections=sections,
            )
        )
    return result


def exam_header_text(first_pages_text: str, max_chars: int = 4000) -> str:
    """Text before the first task heading (cover page, instructions).

    Returns "" when no heading is detected, so the header is not duplicated as a
    separate chunk (the whole document is then a single part anyway).
    """
    candidates = [m.start() for m in HEADING_RE.finditer(first_pages_text)]
    numeric = _numeric_headings(first_pages_text)
    if numeric:
        candidates.append(numeric[0].start())
    if not candidates:
        return ""
    return first_pages_text[: min(candidates)].strip()[:max_chars]
