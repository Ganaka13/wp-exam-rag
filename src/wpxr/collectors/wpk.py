"""WPK collectors: past exam papers and exam framework documents.

Verified 2026-11-28 against https://www.wpk.de/karriere/examen/klausuren/{range}/
and https://www.wpk.de/karriere/examen/rechtsvorschriften/
The PDFs carry no reuse license -> rights_status=unknown, external API denied.
"""

from __future__ import annotations

from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..ingestion.metadata import parse_wpk_filename
from ..models import DocumentType
from .base import BaseCollector, ResourceRef

EXAM_ARCHIVES: dict[str, str] = {
    "2004-2008": "https://www.wpk.de/karriere/examen/klausuren/2004-2008/",
    "2009-2013": "https://www.wpk.de/karriere/examen/klausuren/2009-2013/",
    "2014-2018": "https://www.wpk.de/karriere/examen/klausuren/2014-2018/",
    "2019-2023": "https://www.wpk.de/karriere/examen/klausuren/2019-2023/",
    "2024-2028": "https://www.wpk.de/karriere/examen/klausuren/2024-2028/",
}

REGULATIONS_URL = "https://www.wpk.de/karriere/examen/rechtsvorschriften/"

EXAM_PDF_PREFIX = "/fileadmin/documents/Karriere/Examen/"


def _soup(html: bytes) -> BeautifulSoup:
    return BeautifulSoup(html, "html.parser")


class WpkExamCollector(BaseCollector):
    source_id = "wpk-exams"

    def __init__(self, ctx, ranges: list[str] | None = None):
        super().__init__(ctx)
        self.ranges = ranges or list(EXAM_ARCHIVES)

    def discover(self) -> list[ResourceRef]:
        refs: list[ResourceRef] = []
        seen: set[str] = set()
        for range_name in self.ranges:
            archive = EXAM_ARCHIVES.get(range_name)
            if not archive:
                raise ValueError(
                    f"Unknown WPK archive range '{range_name}' (choose from {sorted(EXAM_ARCHIVES)})"
                )
            page = self.ctx.fetcher.get(archive, self.source_id)
            soup = _soup(page.content)
            for anchor in soup.find_all("a", href=True):
                href = str(anchor["href"])
                if ".pdf" not in href.lower():
                    continue
                if "klausuren" not in href.lower():
                    continue
                url = urljoin(archive, href).split("#")[0]
                if url in seen:
                    continue
                seen.add(url)
                filename = url.rsplit("/", 1)[-1]
                meta = parse_wpk_filename(filename)
                refs.append(
                    ResourceRef(
                        url=url,
                        title=meta.get("title") or filename,
                        document_type=DocumentType.EXAM_QUESTION,
                        language="de",
                        extra={
                            "exam_year": meta.get("exam_year"),
                            "exam_session": meta.get("exam_session"),
                            "subject": meta.get("subject"),
                            "paper": meta.get("paper"),
                            "module": meta.get("module"),
                            "exam_method": meta.get("exam_method"),
                            "archive_range": range_name,
                            "filename": filename,
                            "link_text": " ".join(anchor.get_text(" ", strip=True).split())[:300],
                        },
                    )
                )
        return refs


class WpkRegulationsCollector(BaseCollector):
    source_id = "wpk-regulations"

    def discover(self) -> list[ResourceRef]:
        page = self.ctx.fetcher.get(REGULATIONS_URL, self.source_id)
        soup = _soup(page.content)
        refs: list[ResourceRef] = []
        seen: set[str] = set()
        for anchor in soup.find_all("a", href=True):
            href = str(anchor["href"])
            if ".pdf" not in href.lower():
                continue
            url = urljoin(REGULATIONS_URL, href).split("#")[0]
            if url in seen:
                continue
            seen.add(url)
            filename = url.rsplit("/", 1)[-1]
            label = " ".join(anchor.get_text(" ", strip=True).split()) or filename
            is_framework = any(
                token in filename.lower()
                for token in ("curricula", "referenzrahmen", "konkretisierung")
            )
            refs.append(
                ResourceRef(
                    url=url,
                    title=f"WPK: {label}",
                    document_type=DocumentType.CURRICULUM if is_framework else DocumentType.OTHER,
                    language="de",
                    extra={
                        "filename": filename,
                        "link_text": label,
                        "note": (
                            "Official statute copy on wpk.de; prefer the gesetze-im-internet XML when available."
                            if not is_framework
                            else "WPK exam framework document."
                        ),
                    },
                )
            )
        return refs
