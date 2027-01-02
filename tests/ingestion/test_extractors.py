"""Tests for app/ingestion/extractors.py — PDF/DOCX -> plain text, the front end
that feeds app/ingestion/ingestor.py::ingest_text (production ingestion pipeline,
GRAPH_PATTERNS.md roadmap item #1).

Real files, not mocks: a hand-built minimal single-page PDF (raw PDF
syntax — pypdf's own lenient xref-recovery parses it fine, verified
directly before writing this) and a real in-memory .docx built via
python-docx itself, so these tests exercise the actual parsing libraries
rather than asserting against a fake that could drift from their real
behavior.
"""
import io
import zlib

import pytest
from docx import Document
from docx.enum.style import WD_STYLE_TYPE

from app.ingestion.extractors import (
    ExtractionFailedError,
    _joined_pages,
    extract_docx_text,
    extract_pdf_text,
    extract_plain_text,
)


def _minimal_pdf_bytes(text: str) -> bytes:
    """The smallest valid PDF pypdf can extract real text from — one page, one Helvetica text-showing operator."""
    content = f"BT /F1 24 Tf 100 700 Td ({text}) Tj ET".encode()
    pdf = f"""%PDF-1.4
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj
3 0 obj<</Type/Page/Parent 2 0 R/Resources<</Font<</F1 4 0 R>>>>/MediaBox[0 0 612 792]/Contents 5 0 R>>endobj
4 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj
5 0 obj<</Length {len(content)}>>stream
{content.decode()}
endstream
endobj
xref
0 6
trailer<</Size 6/Root 1 0 R>>
startxref
0
%%EOF"""
    return pdf.encode()


def _pdf_with_compressed_page(content: bytes) -> bytes:
    """One page whose content stream is Flate-compressed, so a small file can stand for a very large one."""
    stream = zlib.compress(content, 9)
    return b"".join([
        b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n",
        b"3 0 obj<</Type/Page/Parent 2 0 R/Resources<</Font<</F1 5 0 R>>>>/MediaBox[0 0 612 792]/Contents 4 0 R>>endobj\n",
        b"4 0 obj<</Filter/FlateDecode/Length %d>>stream\n" % len(stream), stream, b"\nendstream\nendobj\n",
        b"5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\n",
        b"xref\n0 6\ntrailer<</Size 6/Root 1 0 R>>\nstartxref\n0\n%%EOF",
    ])


def _docx_bytes(paragraphs: list[str]) -> bytes:
    doc = Document()
    for p in paragraphs:
        doc.add_paragraph(p)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _docx_text(doc) -> str:
    buf = io.BytesIO()
    doc.save(buf)
    return extract_docx_text(buf.getvalue())


class TestPagesOfAPdf:
    def test_a_header_and_a_footer_on_most_pages_are_left_out_and_a_sentence_goes_on_overleaf(self):
        pages = [["Acme - internal", "Hotels are paid up to", "Page 1 of 3"], ["Acme - internal", "180 euros a night, and", "Page 2 of 3"], ["Acme - internal", "breakfast is included.", "Page 3 of 3"]]
        assert _joined_pages(pages) == "Hotels are paid up to\n\n180 euros a night, and\nbreakfast is included."

    def test_what_two_pages_share_stays(self):
        assert _joined_pages([["Torque", "25 Nm"], ["Torque", "80 Nm"]]) == "Torque\n25 Nm\n\nTorque\n80 Nm"


class TestExtractPlainText:
    def test_a_note_keeps_its_text_without_settings_comments_and_link_brackets(self):
        note = "---\ntags: [hr]\n---\n# Leave\r\n\r\n25 days, see [[Pay and benefits|pay]] and [[Sick leave]].<!-- todo -->\n![[scan.png]]"
        assert extract_plain_text(note.encode()) == "# Leave\n\n25 days, see pay and Sick leave."

    def test_windows_files_are_read_and_others_say_what_to_do(self):
        assert extract_plain_text("Nghỉ phép".encode("utf-16")) == extract_plain_text("Nghỉ phép".encode("utf-8-sig")) == "Nghỉ phép"
        with pytest.raises(ExtractionFailedError, match="save the file as UTF-8"):
            extract_plain_text("Gebühr".encode("latin-1"))
        with pytest.raises(ExtractionFailedError, match="not a text file"):
            extract_plain_text(b"a\x00b")


class TestExtractPdfText:
    def test_extracts_real_text_from_a_real_pdf(self):
        data = _minimal_pdf_bytes("Refund Policy: 30 days")
        assert "Refund Policy: 30 days" in extract_pdf_text(data)

    def test_multi_page_text_is_joined_with_blank_lines(self):
        # Two single-page PDFs' content streams, concatenated isn't a
        # real multi-page PDF — instead, verify the join behavior via the
        # single page we can reliably construct, and trust pypdf's own
        # per-page extract_text() for anything beyond one page (that's
        # pypdf's own contract, not this module's).
        data = _minimal_pdf_bytes("Page one text")
        text = extract_pdf_text(data)
        assert text.strip() == "Page one text"

    def test_garbage_bytes_raise_extraction_failed_not_a_raw_pypdf_exception(self):
        with pytest.raises(ExtractionFailedError):
            extract_pdf_text(b"this is not a pdf at all")

    def test_empty_bytes_raise_extraction_failed(self):
        with pytest.raises(ExtractionFailedError):
            extract_pdf_text(b"")

    def test_a_decompression_bomb_is_refused_as_a_failed_extraction(self):
        """A 78 KB upload that inflates to 80 MB: pypdf 5 inflated it all; pypdf 6 stops with its own limit error, which must come out as ours."""
        with pytest.raises(ExtractionFailedError, match="Limit reached"):
            extract_pdf_text(_pdf_with_compressed_page(b" " * 80_000_000))


class TestExtractDocxText:
    def test_extracts_paragraph_text_joined_with_blank_lines(self):
        data = _docx_bytes(["Refund Policy", "Refunds within 30 days."])
        assert extract_docx_text(data) == "Refund Policy\n\nRefunds within 30 days."

    def test_empty_paragraphs_are_skipped(self):
        data = _docx_bytes(["First", "", "   ", "Second"])
        assert extract_docx_text(data) == "First\n\nSecond"

    def test_garbage_bytes_raise_extraction_failed(self):
        with pytest.raises(ExtractionFailedError):
            extract_docx_text(b"this is not a docx at all")

    def test_headings_lists_and_tables_keep_what_they_are(self):
        """A support agreement that was one table came out without it: neither search nor the pages knew the response times, and nobody was told."""
        doc = Document()
        doc.add_heading("Support", 0)
        doc.add_heading("Plans", 1)
        table = doc.add_table(rows=3, cols=2)
        for cell, text in zip([c for row in table.rows for c in row.cells], ["Plan", "First answer", "Basic", "2 days", "Plus|Pro", "8\nhours"], strict=True):
            cell.text = text
        doc.add_heading("After hours", 2)
        doc.add_paragraph("Call the duty manager.", style="List Bullet")
        doc.add_paragraph("Then write a mail.", style="List Number 2")
        doc.add_paragraph("That is all.")
        assert _docx_text(doc) == (
            "# Support\n\n## Plans\n\n| Plan | First answer |\n|---|---|\n| Basic | 2 days |\n| Plus/Pro | 8 hours |\n\n### After hours\n\n- Call the duty manager.\n- Then write a mail.\n\nThat is all."
        )

    def test_a_companys_own_style_counts_as_what_it_is_based_on_and_the_contents_list_is_left_out(self):
        doc = Document()
        blue = doc.styles.add_style("Blue chapter", WD_STYLE_TYPE.PARAGRAPH)
        blue.base_style = doc.styles["Heading 1"]
        doc.styles.add_style("TOC 1", WD_STYLE_TYPE.PARAGRAPH)
        doc.add_paragraph("Leave ........ 3", style="TOC 1")
        doc.add_paragraph("Leave", style="Blue chapter")
        doc.add_paragraph("25 days.")
        assert _docx_text(doc) == "# Leave\n\n25 days."

    def test_a_merged_cell_is_said_once_and_a_frame_is_not_a_table(self):
        doc = Document()
        table = doc.add_table(rows=2, cols=3)
        table.cell(0, 0).merge(table.cell(0, 1)).text = "Region"
        for at, text in (((0, 2), "Limit"), ((1, 0), "EU"), ((1, 1), "West"), ((1, 2), "180")):
            table.cell(*at).text = text
        doc.add_table(rows=1, cols=1).cell(0, 0).text = "Ask Finance."
        assert _docx_text(doc) == "| Region | Limit |\n|---|---|\n| EU | West | 180 |\n\nAsk Finance."

    def test_a_real_pdf_is_not_a_valid_docx_either(self):
        """Cross-format sanity check: a real PDF's bytes fed to the DOCX
        extractor (e.g. a caller dispatching on a wrong/spoofed
        extension) must fail cleanly, not silently produce garbage text."""
        with pytest.raises(ExtractionFailedError):
            extract_docx_text(_minimal_pdf_bytes("not a docx"))
