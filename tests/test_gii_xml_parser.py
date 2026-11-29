"""gii-norm XML parsing (stdlib based, no lxml)."""

from wpxr.ingestion.xml_parser import _absaetze, parse_gii_law


def test_metadata(parsed_law):
    assert parsed_law.jurabk == "HGB"
    assert parsed_law.title == "Handelsgesetzbuch"
    assert parsed_law.builddate == "20260101000000"
    assert parsed_law.version == "gii-build-20260101000000"
    assert "Stand: Zuletzt geaendert" in parsed_law.version_evidence


def test_paragraphs_and_absaetze(parsed_law):
    by_section = {norm.section: norm for norm in parsed_law.norms if norm.enbez}
    assert set(by_section) == {"253", "254", "255"}
    norm = by_section["253"]
    assert norm.titel == "Zugangs- und Folgebewertung"
    assert [a["label"] for a in norm.absaetze] == ["1", "2", "3"]
    assert "Vermögensgegenstände" in norm.absaetze[0]["text"]
    assert norm.gliederung_path == "Erstes Buch Handelsstand"
    assert "Test-Fußnote" in " ".join(norm.fussnoten)


def test_list_items_are_not_glued(parsed_law):
    norm = [n for n in parsed_law.norms if n.section == "253"][0]
    absatz_3 = [a for a in norm.absaetze if a["label"] == "3"][0]["text"]
    assert "dauernden Wertminderung" in absatz_3
    assert "Wertaufholung" in absatz_3
    assert "1." in absatz_3 or "1. " in absatz_3


def test_structural_headings_without_text_are_not_norms_with_content(parsed_law):
    # The "Erstes Buch" heading has no enbez and no text body -> skipped by chunking
    headings = [n for n in parsed_law.norms if n.enbez is None]
    assert all(not n.text for n in headings)


def test_absatz_splitter_ignores_numbered_references():
    text = "(1) Frist nach § 5 Abs. 2 (2007) ist zu beachten. (2) Zweiter Absatz."
    labels = [a["label"] for a in _absaetze(text)]
    assert labels == ["1", "2"]


def test_invalid_xml_raises():
    import pytest


    with pytest.raises(ValueError):
        parse_gii_law(b"<not-xml")
