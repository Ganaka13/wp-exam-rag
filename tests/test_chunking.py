"""Chunking: legal parent/child, deterministic ids, exam parts."""

from wpxr.ingestion.chunking import chunk_blocks, chunk_exam, chunk_law
from wpxr.ingestion.exam_parser import ExamPart
from wpxr.ingestion.html_parser import Block
from wpxr.models import StructureKind


def test_law_chunks_have_section_and_absatz(law_document, parsed_law):
    chunks = chunk_law(law_document, parsed_law, max_chars=200)
    subs = [c for c in chunks if c.structure_kind == StructureKind.ABSATZ]
    assert subs, "expected absatz-level child chunks for the long § 253"
    assert {c.section for c in subs} == {"253"}
    assert {c.absatz for c in subs} == {"1", "2", "3"}
    assert all(c.law_name == "HGB" for c in chunks)
    assert all(c.is_indexable for c in subs)
    assert all(c.valid_from is None and c.valid_to is None for c in chunks)


def test_law_parents_are_not_indexable(law_document, parsed_law):
    chunks = chunk_law(law_document, parsed_law, max_chars=200)
    parents = [c for c in chunks if c.structure_kind == StructureKind.PARAGRAPH]
    assert parents
    parent = next(p for p in parents if p.section == "253")
    assert parent.is_indexable is False
    children = [c for c in chunks if c.parent_chunk_id == parent.chunk_id]
    assert len(children) >= 3


def test_chunk_ids_are_deterministic(law_document, parsed_law):
    first = chunk_law(law_document, parsed_law, max_chars=400)
    second = chunk_law(law_document, parsed_law, max_chars=400)
    assert [c.chunk_id for c in first] == [c.chunk_id for c in second]
    assert len({c.chunk_id for c in first}) == len(first)


def test_short_norm_is_single_indexable_chunk(law_document, parsed_law):
    chunks = chunk_law(law_document, parsed_law, max_chars=10_000)
    assert len(chunks) == 2  # §§ 253, 254 (255 is "(weggefallen)", no text)
    assert all(c.is_indexable for c in chunks)
    assert all(c.structure_kind == StructureKind.PARAGRAPH for c in chunks)


def test_exam_chunking_numbers_questions(exam_document):
    parts = [
        ExamPart(number="1", kind="aufgabe", title="Kostenrechnung", text="Sachverhalt " * 40,
                 page_start=1, page_end=2),
        ExamPart(number="2", kind="aufgabe", title="Investition", text="Kurze Aufgabe.",
                 page_start=3, page_end=3),
    ]
    chunks = chunk_exam(exam_document, parts, header_text="Bitte bearbeiten Sie alle Aufgaben.")
    assert any(c.structural_path == "Klausurhinweise" for c in chunks)
    numbers = {c.question_number for c in chunks if c.question_number}
    assert numbers == {"1", "2"}
    q2 = [c for c in chunks if c.question_number == "2"]
    assert q2 and q2[0].is_indexable
    assert q2[0].page_start == 3
    assert all(c.module == "2" and c.exam_year == 2026 for c in chunks)


def test_generic_blocks_keep_heading_context(law_document):
    blocks = [
        Block("heading", "Kapitel 1: Grundlagen", 1),
        Block("paragraph", "Absatz eins " * 30),
        Block("heading", "1.1 Definitionen", 2),
        Block("paragraph", "Absatz zwei " * 30),
    ]
    chunks = chunk_blocks(law_document, blocks, max_chars=300, overlap=50)
    assert chunks
    assert any(c.structural_path.startswith("Kapitel 1: Grundlagen") for c in chunks)
    assert any("1.1 Definitionen" in c.text for c in chunks)


def test_canonical_law_name_overrides_jurabk(law_document, parsed_law):
    doc = law_document.model_copy(update={"law_name": "AO"})
    chunks = chunk_law(doc, parsed_law, max_chars=250)
    assert {c.law_name for c in chunks} == {"AO"}


def test_toc_norms_are_not_chunked(law_document):
    from wpxr.ingestion.xml_parser import LawNorm, ParsedLaw

    parsed = ParsedLaw(
        jurabk="AO",
        title="Abgabenordnung",
        slug="ao_1977",
        builddate="1",
        ausfertigung_datum=None,
        standangaben=[],
        source_file="x.xml",
        norms=[
            LawNorm(jurabk="AO", enbez="Inhaltsübersicht", text="§ 1 Anwendungsbereich ..."),
            LawNorm(jurabk="AO", enbez="§ 149", text="(1) Fristen ..."),
        ],
    )
    chunks = chunk_law(law_document, parsed)
    assert all(c.section == "149" for c in chunks)
    assert not any("Inhaltsübersicht" in c.text for c in chunks)
