"""Collector for EU legal acts via the official CELLAR interface.

Verified 2026-11-28:
  GET https://publications.europa.eu/resource/celex/32014R0537
      Accept: application/xhtml+xml
      Accept-Language: deu
  -> 200, application/xhtml+xml, 344,169 bytes

The browser-facing EUR-Lex endpoint answers 202 with an empty body to non-browser
clients and is therefore not scraped. CELLAR is the official machine interface.
"""

from __future__ import annotations

from ..models import DocumentType
from .base import BaseCollector, ResourceRef

CELLAR_TEMPLATE = "https://publications.europa.eu/resource/celex/{celex}"
DEFAULT_HEADERS = {"Accept": "application/xhtml+xml", "Accept-Language": "deu"}


class EurLexCollector(BaseCollector):
    source_id = "eurlex"

    def __init__(self, ctx, celex_ids: list[str] | None = None, include_unverified: bool = False):
        super().__init__(ctx)
        self.celex_ids = {c.strip().upper() for c in celex_ids or [] if c.strip()}
        self.include_unverified = include_unverified

    def discover(self) -> list[ResourceRef]:
        refs: list[ResourceRef] = []
        for act in self.registry.eurlex_acts():
            celex = str(act.get("celex") or "").upper()
            if not celex:
                continue
            if self.celex_ids and celex not in self.celex_ids:
                continue
            if not self.include_unverified and not act.get("verified"):
                self.log.warning("skipping unverified CELEX %s (use --include-unverified)", celex)
                continue
            refs.append(
                ResourceRef(
                    url=CELLAR_TEMPLATE.format(celex=celex),
                    title=f"EU {celex} - {act.get('title', '')}".strip(" -"),
                    document_type=DocumentType.EU_REGULATION,
                    language="de",
                    extra={
                        "celex": celex,
                        "abbr": act.get("abbr"),
                        "headers": dict(DEFAULT_HEADERS),
                    },
                )
            )
        return refs
