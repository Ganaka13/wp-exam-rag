"""WPK filename metadata derivation."""

from wpxr.ingestion.metadata import parse_wpk_filename


def test_regular_paper():
    meta = parse_wpk_filename("WPK-Klausuren--2019--Termin_1--Wirtschaftliches_Pruefungswesen_2.pdf")
    assert meta["exam_year"] == 2019
    assert meta["exam_session"] == "Termin 1"
    assert meta["module"] == "1"
    assert meta["paper"] == "2"
    assert meta["exam_method"] == "WP"
    assert "Wirtschaftliches Pruefungswesen" in meta["title"]


def test_termin_two_variant_and_vbp():
    meta = parse_wpk_filename(
        "WPK-Klausuren--2020--Termin_2--Wirtschaftliches_Pruefungswesen_vBP_1_August.pdf"
    )
    assert meta["exam_session"] == "Termin 2 August"
    assert meta["exam_method"] == "vBP"
    assert meta["paper"] == "1"
    assert meta["module"] == "1"


def test_each_subject_maps_to_its_module():
    expected = {
        "Wirtschaftliches_Pruefungswesen": "1",
        "BWL-VWL": "2",
        "Wirtschaftsrecht": "3",
        "Steuerrecht": "4",
    }
    for subject, module in expected.items():
        meta = parse_wpk_filename(f"WPK-Klausuren--2024--Termin_1--{subject}.pdf")
        assert meta["module"] == module


def test_unknown_filename_returns_empty():
    assert parse_wpk_filename("irgendwas.pdf") == {}


def test_exam_segmentation_ignores_sub_numbered_headings():
    from wpxr.ingestion.exam_parser import segment_exam
    from wpxr.ingestion.pdf_parser import PdfPage

    text = "Aufgabe 1.1: Teilfrage\nAntworttext\n\nAufgabe 1.2: Noch eine Teilfrage\nMehr Text"
    parts = segment_exam([PdfPage(number=1, text=text)])
    assert len(parts) == 1  # no crash, no fake task sequence
