"""The dependency-free PDF writer behind the Rolling Block Programme PDF (P18)."""

import re

import pytest

from app.services.pdf_writer import CELL_PAD, _pdf_text, _text_width, _wrap, render_table_pdf


def _objects(pdf: bytes):
    return re.findall(rb"(\d+) 0 obj\n", pdf)


def test_xref_offsets_point_at_their_objects():
    pdf = render_table_pdf("T", "sub", ["A", "B"], [1, 1], [["x", "y"]])
    startxref = int(re.search(rb"startxref\n(\d+)\n%%EOF", pdf).group(1))
    assert pdf[startxref:startxref + 4] == b"xref"
    offsets = [int(m) for m in re.findall(rb"(\d{10}) 00000 n ", pdf)]
    assert len(offsets) == len(_objects(pdf))
    for number, offset in enumerate(offsets, start=1):
        assert pdf[offset:].startswith(f"{number} 0 obj".encode())


def test_long_tables_flow_onto_more_pages_with_page_numbers():
    rows = [[str(i), "word " * 40] for i in range(120)]
    pdf = render_table_pdf("Title", "sub", ["No", "Text"], [1, 4], rows)
    count = int(re.search(rb"/Type /Pages /Kids \[[^\]]*\] /Count (\d+)", pdf).group(1))
    assert count > 1
    text = pdf.decode("latin-1")
    assert f"(Page {count} of {count})" in text
    # The header row is repeated on every page.
    assert text.count("(Text)") == count
    # Every row number is drawn.
    for i in (0, 60, 119):
        assert f"({i})" in text


def test_text_is_escaped_and_kept_to_latin1():
    assert _pdf_text("a(b)c\\d") == "a\\(b\\)c\\\\d"
    assert _pdf_text("Pune → Lonavala") == "Pune ? Lonavala"


def test_wrap_breaks_long_words_and_respects_width():
    text = "TASK-ENG-007 (SWITCH_EXPANSION_JOINT_GAP_ADJUSTMENT); " + "W" * 60 + " short"
    lines = _wrap(text, 80, 7.5)
    assert all(_text_width(line, 7.5) <= 80 - 2 * CELL_PAD for line in lines)
    assert "".join(lines).replace(" ", "") == text.replace(" ", "")
    # Long tokens are cut after "_" where possible, not mid-word.
    assert any(line.endswith("_") for line in lines)
    assert lines[-1].endswith("short")


def test_uppercase_is_measured_wider_than_lowercase():
    assert _text_width("WWWW", 10) > _text_width("iiii", 10) * 3
    assert _text_width("Ab", 10, bold=True) > _text_width("Ab", 10)


def test_empty_table_says_so():
    pdf = render_table_pdf("T", "s", ["A"], [1], [])
    assert b"No tasks are scheduled in this plan." in pdf


def test_widths_must_match_columns():
    with pytest.raises(ValueError):
        render_table_pdf("T", "s", ["A", "B"], [1], [])
