"""Chunking strategies.

* Laws: one chunk per norm/absatz, with a non-indexed parent chunk holding the full
  norm (small-to-big retrieval + precise paragraph citations).
* Exams: one chunk per Aufgabe/Teilaufgabe, split into overlapping windows if long.
* Everything else: heading-aware windowing with overlap.

Chunk ids are deterministic (uuid5 over document id + structural path), so
re-ingestion is idempotent.
"""

from __future__ import annotations

import re

from ..models import Chunk, DocumentRecord, StructureKind
from ..util import normalize_space, sha256_text, stable_uuid
from .exam_parser import ExamPart
from .html_parser import Block
from .xml_parser import ParsedLaw

DEFAULT_MAX_CHARS = 1600
DEFAULT_OVERLAP = 150

# Only numbered provisions are searchable content. Tables of contents
# ("Inhaltsübersicht"), annexes and cover pages are skipped.
SECTION_NUMBER_RE = re.compile(r"^\d+[a-z]?$")


def _meta(doc: DocumentRecord | dict) -> dict:
    if isinstance(doc, DocumentRecord):
        data = doc.model_dump()
    else:
        data = dict(doc)
    return {
        "document_id": data["document_id"],
        "language": data.get("language") or "unknown",
        "document_type": data.get("document_type"),
        "source_id": data.get("source_id") or "unknown",
        "source_authority": data.get("source_authority"),
        "source_url": data.get("source_url"),
        "module": data.get("module"),
        "exam_year": data.get("exam_year"),
        "exam_session": data.get("exam_session"),
        "law_name": data.get("law_name"),
        "valid_from": data.get("valid_from"),
        "valid_to": data.get("valid_to"),
        "version": data.get("version"),
        "license": data.get("license") or "unknown",
        "rights_status": data.get("rights_status"),
        "redistribution_allowed": bool(data.get("redistribution_allowed")),
        "external_api_allowed": bool(data.get("external_api_allowed")),
    }


def _make(
    doc: DocumentRecord | dict,
    *,
    text: str,
    path: str,
    kind: StructureKind,
    ordinal: int,
    key: str,
    is_indexable: bool = True,
    parent_chunk_id: str | None = None,
    title: str | None = None,
    **overrides,
) -> Chunk:
    meta = _meta(doc)
    meta.update(overrides)
    text = normalize_space(text)
    return Chunk(
        chunk_id=stable_uuid(meta["document_id"], path, key),
        parent_chunk_id=parent_chunk_id,
        ordinal=ordinal,
        text=text,
        structural_path=path,
        structure_kind=kind,
        is_indexable=is_indexable,
        title=title,
        sha256=sha256_text(text),
        **meta,
    )


def _windows(text: str, max_chars: int, overlap: int) -> list[str]:
    text = text.strip()
    if len(text) <= max_chars:
        return [text] if text else []
    out: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + max_chars)
        if end < len(text):
            # prefer a sentence/paragraph boundary in the last 40% of the window
            zone_start = int(start + max_chars * 0.6)
            boundary_zone = text[zone_start:end]
            cut = max(boundary_zone.rfind(". "), boundary_zone.rfind("\n"), boundary_zone.rfind("。"))
            if cut != -1:
                end = zone_start + cut + 1
            else:
                space = boundary_zone.rfind(" ")
                if space != -1:
                    end = zone_start + space + 1
        start = max(end - overlap, start + 1)
        while start < len(text) and start > 0 and text[start - 1].isalnum() and text[start].isalnum():
            start += 1  # never begin a chunk in the middle of a word
        piece = text[start:end].strip()
        if piece and (not out or piece != out[-1]):
            out.append(piece)
        if end >= len(text):
            break
    return out


# --------------------------------------------------------------------- laws
def chunk_law(
    doc: DocumentRecord | dict,
    parsed: ParsedLaw,
    max_chars: int = DEFAULT_MAX_CHARS,
    overlap: int = DEFAULT_OVERLAP,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    ordinal = 0
    doc_law_name = _meta(doc).get("law_name")
    for norm in parsed.norms:
        if not norm.text.strip() or not norm.enbez:
            continue  # headings/cover pages without text are not searchable content
        if not norm.section or not SECTION_NUMBER_RE.match(norm.section):
            continue  # e.g. "Inhaltsübersicht", "Anlage", "Inhalt"
        heading = " ".join(p for p in (doc_law_name or parsed.jurabk, norm.enbez or "") if p)
        if norm.titel:
            heading = f"{heading} – {norm.titel}"
        path = " > ".join(p for p in (norm.gliederung_path, heading) if p)
        body = norm.text
        footnotes = " ".join(norm.fussnoten)
        full_text = f"{heading}\n{body}"
        if footnotes and len(footnotes) < 1200:
            full_text += f"\n\n[Fussnoten] {footnotes}"

        parent_key = stable_uuid(str(_meta(doc)["document_id"]), path, "norm")
        law_meta = {
            "law_name": doc_law_name or parsed.jurabk,
            "section": norm.section,
        }

        if len(full_text) <= max_chars:
            chunks.append(
                _make(
                    doc,
                    text=full_text,
                    path=path,
                    kind=StructureKind.PARAGRAPH,
                    ordinal=ordinal,
                    key="norm",
                    title=heading,
                    **law_meta,
                )
            )
            ordinal += 1
            continue

        chunks.append(
            _make(
                doc,
                text=full_text,
                path=path,
                kind=StructureKind.PARAGRAPH,
                ordinal=ordinal,
                key="norm",
                title=heading,
                is_indexable=False,
                **law_meta,
            )
        )
        ordinal += 1

        absaetze = [a for a in norm.absaetze if a.get("text")]
        if not absaetze:
            absaetze = [{"label": None, "text": body}]
        for abs_index, absatz in enumerate(absaetze):
            label = absatz.get("label")
            prefix = f"{heading}\n" + (f"({label}) " if label else "")
            pieces = _windows(absatz["text"], max_chars - len(heading) - 20, overlap)
            for piece_index, piece in enumerate(pieces):
                key = f"abs-{label or abs_index}-{piece_index}"
                chunks.append(
                    _make(
                        doc,
                        text=prefix + piece,
                        path=path,
                        kind=StructureKind.ABSATZ,
                        ordinal=ordinal,
                        key=key,
                        parent_chunk_id=parent_key,
                        title=heading,
                        absatz=str(label) if label else None,
                        **law_meta,
                    )
                )
                ordinal += 1
    return chunks


# --------------------------------------------------------------------- exams
def chunk_exam(
    doc: DocumentRecord | dict,
    parts: list[ExamPart],
    header_text: str = "",
    max_chars: int = 1800,
    overlap: int = DEFAULT_OVERLAP,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    ordinal = 0
    meta = _meta(doc)
    if header_text.strip():
        for index, piece in enumerate(_windows(header_text, max_chars, overlap)):
            chunks.append(
                _make(
                    doc,
                    text=piece,
                    path="Klausurhinweise",
                    kind=StructureKind.SECTION,
                    ordinal=ordinal,
                    key=f"header-{index}",
                    title="Klausurhinweise",
                )
            )
            ordinal += 1

    for part in parts:
        if not part.text.strip():
            continue
        heading = " ".join(p for p in (f"Aufgabe {part.number}" if part.number else "", part.title) if p)
        label = f"Aufgabe {part.number}" if part.number else "Aufgabe"
        path = f"{label}" + (f" – {part.title}" if part.title else "")
        full = f"{heading}\n{part.text}" if heading else part.text
        question_number = part.number
        page_kwargs = {"page_start": part.page_start, "page_end": part.page_end}
        if len(full) <= max_chars:
            chunks.append(
                _make(
                    doc,
                    text=full,
                    path=path,
                    kind=StructureKind.QUESTION,
                    ordinal=ordinal,
                    key="part",
                    title=heading or label,
                    question_number=question_number,
                    **page_kwargs,
                )
            )
            ordinal += 1
            continue

        parent_key = stable_uuid(meta["document_id"], path, "part")
        chunks.append(
            _make(
                doc,
                text=full,
                path=path,
                kind=StructureKind.QUESTION,
                ordinal=ordinal,
                key="part",
                title=heading or label,
                question_number=question_number,
                is_indexable=False,
                **page_kwargs,
            )
        )
        ordinal += 1
        for index, piece in enumerate(_windows(part.text, max_chars, overlap)):
            chunks.append(
                _make(
                    doc,
                    text=f"{heading}\n{piece}" if heading else piece,
                    path=path,
                    kind=StructureKind.SUBQUESTION,
                    ordinal=ordinal,
                    key=f"seg-{index}",
                    parent_chunk_id=parent_key,
                    title=heading or label,
                    question_number=question_number,
                    **page_kwargs,
                )
            )
            ordinal += 1
    return chunks


# ------------------------------------------------------------------- generic
def chunk_blocks(
    doc: DocumentRecord | dict,
    blocks: list[Block],
    max_chars: int = DEFAULT_MAX_CHARS,
    overlap: int = DEFAULT_OVERLAP,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    ordinal = 0
    heading_stack: list[tuple[int, str]] = []
    buffer: list[str] = []
    buffer_len = 0
    section_title = ""

    def flush() -> None:
        nonlocal buffer, buffer_len, ordinal
        if not buffer:
            return
        text = "\n".join(buffer).strip()
        if text:
            path = " > ".join(title for _, title in heading_stack) or section_title or "Dokument"
            for index, piece in enumerate(_windows(text, max_chars, overlap)):
                chunks.append(
                    _make(
                        doc,
                        text=piece,
                        path=path,
                        kind=StructureKind.BLOCK,
                        ordinal=ordinal,
                        key=f"blk-{index}",
                        title=heading_stack[-1][1] if heading_stack else None,
                    )
                )
                ordinal += 1
        buffer = []
        buffer_len = 0

    for block in blocks:
        if block.kind == "heading":
            if buffer_len >= max_chars * 0.4:
                flush()
            heading_stack = [(level, title) for level, title in heading_stack if level < block.level]
            heading_stack.append((block.level, block.text))
            chapter = " > ".join(title for _, title in heading_stack)
            buffer.append(chapter)
            buffer_len += len(chapter)
            continue
        while heading_stack and buffer_len + len(block.text) > max_chars and buffer:
            flush()
        buffer.append(block.text)
        buffer_len += len(block.text) + 1
        if buffer_len >= max_chars:
            flush()
    flush()
    return chunks


def chunk_plain_text(
    doc: DocumentRecord | dict,
    text: str,
    max_chars: int = DEFAULT_MAX_CHARS,
    overlap: int = DEFAULT_OVERLAP,
) -> list[Chunk]:
    blocks = [Block("paragraph", piece) for piece in normalize_space(text).split("\n\n") if piece.strip()]
    if not blocks:
        blocks = [Block("paragraph", text)]
    return chunk_blocks(doc, blocks, max_chars=max_chars, overlap=overlap)
