"""Citation parsing must cover the forms used in WP exams."""

from wpxr.legal.citations import canonical_law, citation_from_chunk, parse_citations
from wpxr.models import Chunk


def test_paragraph_with_absatz_satz_nummer():
    [citation] = parse_citations("§ 253 Abs. 3 S. 1 Nr. 2 HGB")
    assert citation.law == "HGB"
    assert citation.sections == ["253"]
    assert citation.absatz == "3"
    assert citation.satz == "1"
    assert citation.nr == "2"


def test_law_first_form():
    citations = parse_citations("HGB § 253 Abs. 2")
    assert citations[0].law == "HGB"
    assert citations[0].sections == ["253"]
    assert citations[0].absatz == "2"


def test_grouped_paragraphs():
    citations = parse_citations("§§ 253, 254 HGB")
    assert [c.sections[0] for c in citations] == ["253", "254"]
    assert all(c.law == "HGB" for c in citations)


def test_standards_and_articles():
    text = "IAS 36.12 und IDW PS 200 Tz. 5 sowie Art. 5 Abs. 1 VO (EU) Nr. 537/2014"
    citations = parse_citations(text)
    standards = [c.standard for c in citations if c.kind == "standard"]
    assert any("IAS 36" in (s or "") for s in standards)
    assert any("IDW PS 200" in (s or "") for s in standards)
    assert any(c.kind == "article" for c in citations)


def test_canonical_law_handles_umlauts():
    assert canonical_law("WiPrPrüfV") == "WiPrPrüfV"
    assert canonical_law("hgb") == "HGB"
    assert canonical_law(None) is None


def test_citation_from_chunk_contains_version_and_pages():
    chunk = Chunk(
        chunk_id="c1",
        document_id="d1",
        text="(3) ...",
        law_name="HGB",
        section="253",
        absatz="3",
        valid_from="2024-01-01",
        page_start=7,
    )
    citation = citation_from_chunk(chunk)
    assert citation.label == "HGB § 253 Abs. 3"
    assert "Fassung 2024-01-01" in citation.format()
    assert citation.page_start == 7
