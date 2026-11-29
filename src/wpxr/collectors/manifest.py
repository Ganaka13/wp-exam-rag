"""Manifest-driven collector for sources without a verified crawlable index.

Used for BMF, BFH, recht.bund.de and university pages: each entry is an explicit
URL listed by the user. Nothing is discovered, nothing is guessed.
"""

from __future__ import annotations

from pathlib import Path

from .base import BaseCollector, ResourceRef


class ManifestCollector(BaseCollector):
    def __init__(self, ctx, manifest_path: Path | str, source_id: str | None = None):
        super().__init__(ctx)
        self.manifest_path = Path(manifest_path)
        sid, entries = self.registry.manifest(self.manifest_path, source_id)
        self.source_id = sid
        self.entries = entries

    def discover(self) -> list[ResourceRef]:
        refs: list[ResourceRef] = []
        for entry in self.entries:
            extra = entry.model_dump(exclude={"url", "title", "document_type", "language", "license"})
            if entry.license:
                extra["license"] = entry.license
            if not entry.verified_at:
                self.log.warning(
                    "manifest entry has no verified_at, fetching anyway (rights policy still applies): %s",
                    entry.url,
                )
            refs.append(
                ResourceRef(
                    url=entry.url,
                    title=entry.title,
                    document_type=entry.document_type,
                    language=entry.language,
                    extra=extra,
                )
            )
        return refs
