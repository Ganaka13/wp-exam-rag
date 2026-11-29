"""Context construction with citation numbers and rights filtering."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..legal.citations import citation_from_chunk
from ..logging import get_logger
from ..models import Chunk, Citation, RetrievedChunk
from ..store.db import Database
from ..util import estimate_tokens

log = get_logger(__name__)


@dataclass
class BuiltContext:
    text: str = ""
    citations: list[Citation] = field(default_factory=list)
    used_chunks: list[Chunk] = field(default_factory=list)
    tokens: int = 0
    warnings: list[str] = field(default_factory=list)

    @property
    def sources_markdown(self) -> str:
        lines = []
        for index, citation in enumerate(self.citations, start=1):
            parts = [f"[S{index}] {citation.label}"]
            if citation.source_url:
                parts.append(citation.source_url)
            if citation.valid_from or citation.valid_to:
                parts.append(f"Fassung: {citation.valid_from or '?'} – {citation.valid_to or 'aktuell'}")
            lines.append(" – ".join(parts))
        return "\n".join(lines)


def build_context(
    retrieved: list[RetrievedChunk],
    db: Database,
    *,
    max_tokens: int = 16_000,
    remote_llm: bool = False,
    max_quote_chars: int = 1400,
    expand_parents: bool = True,
) -> BuiltContext:
    ctx = BuiltContext()
    parents: dict[str, Chunk] = {}
    if expand_parents:
        parent_ids = [r.chunk.parent_chunk_id for r in retrieved if r.chunk.parent_chunk_id]
        parents = db.get_chunks(parent_ids)

    seen_text: set[str] = set()
    seen_labels: set[str] = set()
    for item in retrieved:
        chunk = item.chunk
        if remote_llm and not chunk.external_api_allowed:
            ctx.warnings.append(
                "Mindestens ein Treffer wurde wegen fehlender Rechtefreigabe nicht an die externe API "
                "übermittelt (siehe `wpxr rights`)."
            )
            continue
        quote = chunk.text
        parent = parents.get(chunk.parent_chunk_id or "")
        if parent and len(parent.text) > len(quote) and len(quote) < 600:
            if not remote_llm or parent.external_api_allowed:
                quote = parent.text
        quote = quote[:max_quote_chars].strip()
        if not quote:
            continue
        fingerprint = quote[:200].lower()
        if fingerprint in seen_text:
            continue
        citation = citation_from_chunk(chunk, quote_chars=max_quote_chars)
        label_key = f"{citation.label}|{citation.page_start}|{citation.quote[:80]}"
        if label_key in seen_labels:
            continue
        block = _format_block(len(ctx.citations) + 1, citation, quote)
        tokens = estimate_tokens(block)
        if ctx.tokens + tokens > max_tokens:
            break
        ctx.text += ("\n\n" if ctx.text else "") + block
        ctx.tokens += tokens
        ctx.citations.append(citation)
        ctx.used_chunks.append(chunk)
        seen_text.add(fingerprint)
        seen_labels.add(label_key)
    return ctx


def _format_block(number: int, citation: Citation, quote: str) -> str:
    header = f"[S{number}] {citation.label}"
    meta = []
    if citation.source_url:
        meta.append(citation.source_url)
    if citation.valid_from or citation.valid_to:
        meta.append(f"Fassung {citation.valid_from or '?'} – {citation.valid_to or 'aktuell'}")
    if meta:
        header += " (" + "; ".join(meta) + ")"
    return f"{header}\n{quote}"
