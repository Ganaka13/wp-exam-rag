"""Metadata derivation: exam filenames, module mapping, document identity."""

from __future__ import annotations

import re
from pathlib import Path

from ..models import MODULE_LABELS, DocumentType
from ..util import slugify, stable_uuid

# Subject token in WPK filenames -> exam module
SUBJECT_MODULES: dict[str, str] = {
    "Wirtschaftliches_Pruefungswesen": "1",
    "BWL-VWL": "2",
    "Wirtschaftsrecht": "3",
    "Steuerrecht": "4",
}

SUBJECT_LABELS: dict[str, str] = {
    "Wirtschaftliches_Pruefungswesen": "Wirtschaftliches Pruefungswesen",
    "BWL-VWL": "BWL/VWL",
    "Wirtschaftsrecht": "Wirtschaftsrecht",
    "Steuerrecht": "Steuerrecht",
}

_WPK_NAME_RE = re.compile(
    r"^WPK-Klausuren--(?P<year>\d{4})--Termin_(?P<termin>\d)--(?P<rest>.+)\.pdf$", re.I
)


def parse_wpk_filename(filename: str) -> dict:
    """Parse `WPK-Klausuren--2019--Termin_2--BWL-VWL_1_Juni.pdf`.

    Only facts actually encoded in the filename are returned; everything else is
    None. Never infer the applicable law version from the exam year (see
    docs/architecture.md, section "Legal versioning").
    """
    name = Path(filename).name
    match = _WPK_NAME_RE.match(name)
    if not match:
        return {}
    year = int(match.group("year"))
    termin = int(match.group("termin"))
    rest = match.group("rest")

    subject: str | None = None
    suffix = ""
    for candidate in sorted(SUBJECT_MODULES, key=len, reverse=True):
        if rest == candidate or rest.startswith(candidate + "_"):
            subject = candidate
            suffix = rest[len(candidate) :].lstrip("_")
            break

    paper: str | None = None
    variant: str | None = None
    vbp = False
    for token in suffix.split("_") if suffix else []:
        low = token.lower()
        if low == "vbp":
            vbp = True
        elif token.isdigit():
            paper = token
        elif token in {"Juni", "August"}:
            variant = token

    session = f"Termin {termin}" + (f" {variant}" if variant else "")
    subject_label = SUBJECT_LABELS.get(subject or "", subject)
    title_parts = [f"WPK Examensklausur {year}", session]
    if subject_label:
        title_parts.append(subject_label)
    if paper:
        title_parts.append(f"Aufgabe {paper}")
    if vbp:
        title_parts.append("(vBP)")

    return {
        "exam_year": year,
        "exam_session": session,
        "exam_termin": termin,
        "exam_variant": variant,
        "subject": subject,
        "subject_label": subject_label,
        "module": SUBJECT_MODULES.get(subject or ""),
        "module_label": MODULE_LABELS.get(SUBJECT_MODULES.get(subject or "", ""), None),
        "paper": paper,
        "exam_method": "vBP" if vbp else "WP",
        "language": "de",
        "document_type": DocumentType.EXAM_QUESTION,
        "title": " - ".join(title_parts),
    }


def module_for_subject(subject: str | None) -> str | None:
    return SUBJECT_MODULES.get(subject or "")


def document_type_for_suffix(suffix: str, hint: str | None = None) -> DocumentType:
    if hint:
        try:
            return DocumentType(hint)
        except ValueError:
            pass
    suffix = suffix.lower().lstrip(".")
    if suffix in {"xml", "zip"}:
        return DocumentType.OTHER
    if suffix in {"pdf", "xhtml"}:
        return DocumentType.OTHER
    return DocumentType.OTHER


def derive_document_id(
    source_id: str,
    url: str,
    sha256: str,
    document_type: DocumentType,
    law_slug: str | None = None,
) -> str:
    """Laws are immutable per snapshot (sha); other docs are stable per URL."""
    if document_type == DocumentType.LAW and law_slug:
        return stable_uuid(source_id, law_slug, sha256)
    return stable_uuid(source_id, url)


def law_slug_from_url(url: str) -> str | None:
    """`https://www.gesetze-im-internet.de/hgb/xml.zip` -> `hgb`."""
    match = re.search(r"gesetze-im-internet\.de/([^/]+)/", url)
    return match.group(1) if match else None


def title_from_url(url: str) -> str:
    name = Path(url.split("?")[0]).stem or url
    return re.sub(r"[_\-]+", " ", name).strip()


def normalized_abbr(abbr: str) -> str:
    """`WiPrPrüfV` -> `wiprpruefv` for comparison (keeps display form separate)."""
    return slugify(abbr.replace("ü", "ue").replace("Ü", "Ue"))


def subject_from_wpk_link(link_text: str | None, filename: str) -> str | None:
    parsed = parse_wpk_filename(filename)
    if parsed:
        return parsed.get("subject")
    if link_text:
        low = link_text.lower()
        for subject in SUBJECT_MODULES:
            if subject.replace("_", " ").lower() in low:
                return subject
    return None
