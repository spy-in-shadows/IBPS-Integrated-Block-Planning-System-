"""
A small dependency-free PDF writer for tabular reports.

It draws one table on landscape A4 pages with the built-in Helvetica fonts (no font
embedding), wraps long cells, repeats the header row on every page and numbers the
pages. Text outside Latin-1 is replaced with "?" because the standard PDF fonts only
cover WinAnsi. Good enough for a printable Rolling Block Programme without adding a
PDF library to the runtime requirements.
"""

from typing import List, Sequence

PAGE_WIDTH = 842.0  # A4 landscape, points
PAGE_HEIGHT = 595.0
MARGIN = 36.0
FONT_SIZE = 7.5
LINE_HEIGHT = 9.5
CELL_PAD = 3.0
# Helvetica glyph widths (1/1000 em) for ASCII 32..126, from the standard AFM metrics.
_HELVETICA_WIDTHS = [
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,  # space .. /
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556,  # 0-9
    278, 278, 584, 584, 584, 556, 1015,  # : ; < = > ? @
    667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833,  # A-M
    722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611,  # N-Z
    278, 278, 278, 469, 556, 333,  # [ \ ] ^ _ `
    556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833,  # a-m
    556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500,  # n-z
    334, 260, 334, 584,  # { | } ~
]
# Bold glyphs are a little wider; scale up rather than carry a second table.
BOLD_FACTOR = 1.08


def _text_width(text: str, font_size: float, bold: bool = False) -> float:
    units = sum(
        _HELVETICA_WIDTHS[ord(ch) - 32] if 32 <= ord(ch) <= 126 else 667 for ch in text
    )
    return units * font_size / 1000.0 * (BOLD_FACTOR if bold else 1.0)


def _pdf_text(value: str) -> str:
    """Escape for a PDF string literal and keep to Latin-1."""
    value = value.encode("latin-1", "replace").decode("latin-1")
    return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap(text: str, width_pts: float, font_size: float, bold: bool = False) -> List[str]:
    """Split text into lines that fit ``width_pts`` (minus cell padding) at ``font_size``."""
    limit = max(width_pts - 2 * CELL_PAD, font_size)

    def fits(value: str) -> bool:
        return _text_width(value, font_size, bold) <= limit

    lines: List[str] = []
    for paragraph in str(text).split("\n"):
        current = ""
        for word in paragraph.split(" "):
            candidate = f"{current} {word}" if current else word
            if fits(candidate):
                current = candidate
                continue
            if current:
                lines.append(current)
                current = ""
            # Hard-break a token wider than the column, preferring a cut after "_" or "-".
            while not fits(word):
                cut = 1
                while cut < len(word) and fits(word[: cut + 1]):
                    cut += 1
                soft = max(word.rfind("_", 0, cut), word.rfind("-", 0, cut))
                if soft >= cut // 2:
                    cut = soft + 1
                lines.append(word[:cut])
                word = word[cut:]
            current = word
        lines.append(current)
    return lines or [""]


class _Page:
    def __init__(self) -> None:
        self.ops: List[str] = []

    def text(self, x: float, y: float, value: str, size: float, bold: bool = False) -> None:
        font = "F2" if bold else "F1"
        self.ops.append(f"BT /{font} {size:.2f} Tf {x:.2f} {y:.2f} Td ({_pdf_text(value)}) Tj ET")

    def line(self, x1: float, y1: float, x2: float, y2: float, width: float = 0.5) -> None:
        self.ops.append(f"{width:.2f} w {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S")

    def fill_rect(self, x: float, y: float, w: float, h: float, gray: float) -> None:
        self.ops.append(f"{gray:.2f} g {x:.2f} {y:.2f} {w:.2f} {h:.2f} re f 0 g")


def render_table_pdf(
    title: str,
    subtitle: str,
    columns: Sequence[str],
    widths: Sequence[float],
    rows: Sequence[Sequence[str]],
    footer: str = "",
) -> bytes:
    """Render a titled table as PDF bytes. ``widths`` are relative column weights."""
    if len(widths) != len(columns):
        raise ValueError("widths must have one entry per column")
    usable = PAGE_WIDTH - 2 * MARGIN
    total = float(sum(widths))
    col_w = [usable * w / total for w in widths]
    col_x = [MARGIN + sum(col_w[:i]) for i in range(len(col_w))]

    pages: List[_Page] = []
    page: _Page
    y = 0.0

    def draw_row(cells: Sequence[str], bold: bool, shade: bool) -> None:
        nonlocal y
        wrapped = [_wrap(cell, col_w[i], FONT_SIZE, bold) for i, cell in enumerate(cells)]
        height = max(len(w) for w in wrapped) * LINE_HEIGHT + 2 * CELL_PAD
        if shade:
            page.fill_rect(MARGIN, y - height, usable, height, 0.9)
        for i, lines in enumerate(wrapped):
            ty = y - CELL_PAD - FONT_SIZE
            for text_line in lines:
                page.text(col_x[i] + CELL_PAD, ty, text_line, FONT_SIZE, bold)
                ty -= LINE_HEIGHT
        y -= height
        page.line(MARGIN, y, MARGIN + usable, y, 0.3)

    def row_height(cells: Sequence[str]) -> float:
        return max(len(_wrap(c, col_w[i], FONT_SIZE)) for i, c in enumerate(cells)) * LINE_HEIGHT + 2 * CELL_PAD

    def new_page() -> None:
        nonlocal page, y
        page = _Page()
        pages.append(page)
        y = PAGE_HEIGHT - MARGIN
        page.text(MARGIN, y - 14, title, 14, bold=True)
        y -= 24
        for sub_line in _wrap(subtitle, usable, 8):
            page.text(MARGIN, y - 8, sub_line, 8)
            y -= 11
        y -= 6
        page.line(MARGIN, y, MARGIN + usable, y, 0.8)
        draw_row(list(columns), bold=True, shade=True)

    new_page()
    bottom = MARGIN + 20
    if not rows:
        page.text(MARGIN + CELL_PAD, y - 14, "No tasks are scheduled in this plan.", FONT_SIZE)
    for cells in rows:
        cells = [str(c) for c in cells]
        if y - row_height(cells) < bottom:
            new_page()
        draw_row(cells, bold=False, shade=False)

    # Footer and page numbers once the page count is known.
    for number, pg in enumerate(pages, start=1):
        if footer:
            pg.text(MARGIN, MARGIN - 6, footer, 7)
        pg.text(PAGE_WIDTH - MARGIN - 60, MARGIN - 6, f"Page {number} of {len(pages)}", 7)

    # Assemble objects: 1 catalog, 2 pages tree, 3/4 fonts, then (page, content) pairs.
    objects: List[bytes] = []
    page_ids = [5 + 2 * i for i in range(len(pages))]
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    for pid, pg in zip(page_ids, pages):
        stream = "\n".join(pg.ops).encode("latin-1")
        objects.append(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_WIDTH:.0f} {PAGE_HEIGHT:.0f}] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {pid + 1} 0 R >>"
            ).encode()
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n".encode()
    return bytes(out)
