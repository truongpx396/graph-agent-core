"""PDF, Word, Markdown and text files → one text with Markdown's marks for what a file says
about its structure (RETRIEVAL_AND_MODEL_PATTERNS.md 228). Deliberately not
wired into `ingestor.py::ingest_file`'s `.txt`/`.md` gate — these are a new
front end (one per format) feeding the same chunk/embed/upsert core every
ingest path shares, per that function's own documented scope line.

Both extractors work on in-memory bytes, never a filesystem path — the
upload flow's document lives in MinIO (`object_store.py::download_bytes`),
not on the ingest worker's local disk.
"""
import io
import logging
import re
from collections import Counter
from collections.abc import Sequence

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader
from pypdf.errors import PyPdfError

logger = logging.getLogger(__name__)


# Lines looked at from each end of a page for a header or a footer, and the fewest pages that show one is repeated.
_EDGE_LINES = 2
_REPEATED_ON = 3


class ExtractionFailedError(Exception):
    """A file that claims to be a PDF/DOCX but isn't valid (encrypted,
    corrupt, unreadable) — an expected, caller-facing outcome
    (`ingest_worker.py` reports it as a normal job failure), not a bug."""


def _joined_pages(pages: Sequence[list[str]]) -> str:
    """The pages as one text, without the header and footer that most of them repeat ("Internal - page 3 of 12"): each would stand in the middle of a sentence that goes on overleaf."""

    def shape(line: str) -> str:
        return re.sub(r"\d+", "#", " ".join(line.split()))

    def edges(lines: list[str]) -> set[int]:
        return {*range(min(_EDGE_LINES, len(lines))), *range(max(0, len(lines) - _EDGE_LINES), len(lines))}

    seen = Counter(s for lines in pages for s in {shape(lines[i]) for i in edges(lines)})
    repeated = {s for s, n in seen.items() if n >= _REPEATED_ON and 2 * n > len(pages)}
    text = ""
    for lines in pages:
        at_edge = edges(lines)
        body = "\n".join(line for i, line in enumerate(lines) if not (i in at_edge and shape(line) in repeated)).strip()
        goes_on = body[:1].islower() and not text.endswith((".", "!", "?", ":"))
        text += ("\n" if goes_on else "\n\n") * bool(text and body) + body
    return text


def extract_pdf_text(data: bytes) -> str:
    """Page text joined with blank lines (the separator `chunking.py`'s
    paragraph-aware splitter expects between sections). `pypdf.extract_text()`
    is best-effort/layout-approximate, not perfect — good enough for
    retrievable, citable chunks, same scope as `ingestor.py`'s HTML stripping."""
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ExtractionFailedError("PDF is password-protected")
        return _joined_pages([(page.extract_text() or "").strip().splitlines() for page in reader.pages])
    except ExtractionFailedError:
        raise
    # The base class, not just PdfReadError: pypdf 6 stops a decompression bomb with LimitReachedError, which is not one.
    except (PyPdfError, ValueError) as exc:
        raise ExtractionFailedError(f"could not parse PDF: {exc}") from exc


def _style_names(paragraph: Paragraph) -> list[str]:
    """Its style and those it is based on: a company's own "Heading blue" is based on "Heading 2"."""
    names: list[str] = []
    style = paragraph.style
    while style is not None and len(names) < 10:
        names.append(style.name or "")
        style = style.base_style
    return names


def _paragraph_text(paragraph: Paragraph, *, has_title: bool) -> str:
    """One paragraph with the mark Markdown has for its style; empty for the table of contents, which says every heading a second time."""
    text, names = " ".join(paragraph.text.split()), _style_names(paragraph)
    if not text or any(n.lower().startswith("toc") for n in names):
        return ""
    if "Title" in names:
        return f"# {text}"
    level = next((int(m[1]) for n in names if (m := re.fullmatch(r"Heading (\d)", n))), None)
    if level is not None:
        return f"{'#' * min(6, level + has_title)} {text}"
    properties = paragraph._p.pPr  # the numbering is in no public property of python-docx
    listed = any(n.startswith("List ") and n != "List Paragraph" for n in names) or (properties is not None and properties.numPr is not None)
    return f"- {text}" if listed else text


def _table_text(table: Table) -> str:
    """A table as Markdown rows, the first as its heading. One column or one row is a frame around text, not a table."""
    rows: list[list[str]] = []
    for row in table.rows:
        cells = [c for n, c in enumerate(row.cells) if n == 0 or c._tc is not row.cells[n - 1]._tc]  # a merged cell is given once for each column it covers
        texts = [" ".join(c.text.split()).replace("|", "/") for c in cells]
        if any(texts):
            rows.append(texts)
    if len(rows) < 2 or max(map(len, rows)) < 2:
        return "\n\n".join(t for r in rows for t in r if t)
    lines = [f"| {' | '.join(r)} |" for r in rows]
    return "\n".join([lines[0], "|" + "---|" * len(rows[0]), *lines[1:]])


def extract_docx_text(data: bytes) -> str:
    """Paragraphs, headings, lists and tables in the document's order. Headers, footers, text boxes and pictures are left out."""
    try:
        doc = Document(io.BytesIO(data))
        content = list(doc.iter_inner_content())
        has_title = any("Title" in _style_names(p) for p in doc.paragraphs)
        blocks = [_table_text(c) if isinstance(c, Table) else _paragraph_text(c, has_title=has_title) for c in content]
    except Exception as exc:  # python-docx raises a mix of
        # exception types for "not a real docx"; all mean the same thing here.
        raise ExtractionFailedError(f"could not parse DOCX: {exc}") from exc
    text = ""
    for block in filter(None, blocks):
        in_list = block.startswith("- ") and text.rsplit("\n", 1)[-1].startswith("- ")
        text += ("\n" if in_list else "\n\n") * bool(text) + block
    return text


def extract_plain_text(data: bytes) -> str:
    """A Markdown or text file: its own text, without the settings block notes applications put on top, comments, and the brackets of their links between notes."""
    try:
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ExtractionFailedError("the text is not UTF-8: save the file as UTF-8 and upload it again") from exc
    if "\x00" in text:
        raise ExtractionFailedError("this is not a text file")
    text = re.sub(r"\A---\n.*?\n---\n", "", text.replace("\r\n", "\n"), flags=re.DOTALL)
    text = re.sub(r"<!--.*?-->|!\[\[[^\]\n]*\]\]", "", text, flags=re.DOTALL)
    return re.sub(r"\[\[(?:[^\]|\n]*\|)?([^\]|\n]+)\]\]", r"\1", text).strip()


EXTRACTORS_BY_SUFFIX = {
    ".pdf": extract_pdf_text,
    ".docx": extract_docx_text,
    ".md": extract_plain_text,
    ".txt": extract_plain_text,
}
