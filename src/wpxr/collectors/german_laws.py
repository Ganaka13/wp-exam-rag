"""Collector for consolidated German federal statutes (gesetze-im-internet.de).

Verified 2026-11-28:
  * https://www.gesetze-im-internet.de/gii-toc.xml  -> 200, XML index of all laws
  * https://www.gesetze-im-internet.de/{slug}/xml.zip -> 200, one gii-norm XML inside
  * robots.txt: no restrictions

Historical versions are NOT available here; only the currently consolidated text.
"""

from __future__ import annotations

from xml.etree import ElementTree as ET

from ..ingestion.metadata import law_slug_from_url
from ..models import DocumentType
from .base import BaseCollector, ResourceRef

DEFAULT_TEMPLATE = "https://www.gesetze-im-internet.de/{slug}/xml.zip"
TOC_URL = "https://www.gesetze-im-internet.de/gii-toc.xml"


class GermanLawsCollector(BaseCollector):
    source_id = "gesetze-im-internet"

    def __init__(self, ctx, laws: list[str] | None = None, include_all: bool = False):
        super().__init__(ctx)
        self.include_all = include_all
        self.law_filter = {law.strip().lower() for law in laws or [] if law and law.strip()}

    def discover(self) -> list[ResourceRef]:
        if self.include_all:
            entries = self._toc_entries()
        else:
            entries = self._registry_entries()
        refs: list[ResourceRef] = []
        for entry in entries:
            slug = entry["slug"]
            refs.append(
                ResourceRef(
                    url=DEFAULT_TEMPLATE.format(slug=slug),
                    title=entry.get("title") or entry.get("abbr") or slug,
                    document_type=DocumentType.LAW,
                    language="de",
                    extra={
                        "law_slug": slug,
                        "law_name": entry.get("abbr") or entry.get("title") or slug.upper(),
                        "format": "zip",
                    },
                )
            )
        return refs

    # ------------------------------------------------------------------ input
    def _registry_entries(self) -> list[dict]:
        entries = []
        for law in self.registry.laws:
            if not law.get("slug"):
                continue
            abbr = str(law.get("abbr") or "")
            if self.law_filter and abbr.lower() not in self.law_filter and law["slug"].lower() not in self.law_filter:
                continue
            entries.append(law)
        if self.law_filter:
            found = {
                str(e.get("abbr", "")).lower() for e in entries
            } | {str(e.get("slug", "")).lower() for e in entries}
            missing = self.law_filter - found
            if missing:
                raise ValueError(
                    f"Unknown law abbreviation(s) {sorted(missing)}; add them to sources/official_sources.yaml"
                )
        return entries

    def _toc_entries(self) -> list[dict]:
        result = self.ctx.fetcher.get(TOC_URL, self.source_id)
        try:
            root = ET.fromstring(result.content)
        except ET.ParseError as exc:
            raise ValueError(f"could not parse gii-toc.xml: {exc}") from exc
        entries: list[dict] = []
        for item in root.findall("item"):
            link = (item.findtext("link") or "").strip()
            title = " ".join((item.findtext("title") or "").split())
            slug = law_slug_from_url(link)
            if slug and title:
                entries.append({"slug": slug, "title": title})
        return entries
