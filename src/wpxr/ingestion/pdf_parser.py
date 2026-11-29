"""PDF text extraction.

Primary backend: `pypdf` (pure Python, no compiled DLLs). Optional backend: PyMuPDF
(`.[pdf-mupdf]`) when available. OCR (PaddleOCR) is a documented roadmap item; scanned
PDFs without a text layer raise an explicit error instead of silently returning junk.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..logging import get_logger

log = get_logger(__name__)

_PAGE_NUMBER_RE = re.compile(
    r"^\s*(?:[-–—]\s*)?(?:Seite\s*)?\d{1,3}(?:\s*(?:von|/)\s*\d{1,3})?\s*(?:[-–—])?\s*$", re.I
)


class PdfUnavailableError(RuntimeError):
    pass


@dataclass
class PdfPage:
    number: int
    text: str


def _pypdf_available() -> bool:
    try:
        import pypdf  # noqa: F401
    except ImportError:
        return False
    return True


def _pymupdf_available() -> bool:
    try:
        import fitz  # noqa: F401
    except (ImportError, OSError):
        return False
    return True


def pdf_available() -> bool:
    return _pypdf_available() or _pymupdf_available()


def _extract_pypdf(path: Path) -> list[PdfPage]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    pages: list[PdfPage] = []
    for index, page in enumerate(reader.pages):
        try:
            text = page.extract_text() or ""
        except Exception as exc:  # noqa: BLE001 - malformed page must not kill the doc
            log.warning("pypdf failed on page %s of %s: %s", index + 1, path.name, exc)
            text = ""
        pages.append(PdfPage(number=index + 1, text=text))
    return pages


def _extract_pymupdf(path: Path) -> list[PdfPage]:
    import fitz

    with fitz.open(path) as doc:
        return [PdfPage(number=index + 1, text=page.get_text("text") or "") for index, page in enumerate(doc)]


def extract_pdf_pages(path: Path | str) -> list[PdfPage]:
    path = Path(path)
    if _pypdf_available():
        pages = _extract_pypdf(path)
    elif _pymupdf_available():
        pages = _extract_pymupdf(path)
    else:
        raise PdfUnavailableError(
            "PDF parsing requires pypdf: uv pip install -e '.[pdf]' (pure Python, recommended)."
        )
    if not pages:
        raise ValueError(f"PDF contains no pages: {path}")
    return pages


def strip_running_headers(pages: list[PdfPage]) -> list[PdfPage]:
    """Remove repeated header/footer lines and bare page numbers."""
    if len(pages) < 3:
        return pages
    counts: dict[str, int] = {}
    for page in pages:
        for line in {ln.strip() for ln in page.text.splitlines() if ln.strip()}:
            counts[line] = counts.get(line, 0) + 1
    threshold = max(3, int(len(pages) * 0.6))
    repeated = {line for line, n in counts.items() if n >= threshold and len(line) < 120}
    cleaned: list[PdfPage] = []
    for page in pages:
        lines = [
            line
            for line in page.text.splitlines()
            if line.strip() not in repeated and not _PAGE_NUMBER_RE.match(line)
        ]
        cleaned.append(PdfPage(number=page.number, text="\n".join(lines)))
    return cleaned


def _dehyphenate(text: str) -> str:
    """Join PDF line-broken words (`Konzernbilanz-\nansatz` -> `Konzernbilanzansatz`)."""
    text = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text)
    text = re.sub(r"\u00ad\s*\n\s*", "", text)
    return text


def extract_pdf(path: Path | str) -> tuple[str, list[PdfPage]]:
    pages = strip_running_headers(extract_pdf_pages(path))
    pages = [PdfPage(number=page.number, text=_dehyphenate(page.text)) for page in pages]
    text = "\n\n".join(page.text for page in pages).strip()
    if len(text) < 50:
        raise ValueError(
            "PDF has no usable text layer (scanned document?). OCR is not enabled in this version; "
            "see docs/roadmap.md (Phase 2)."
        )
    return text, pages
