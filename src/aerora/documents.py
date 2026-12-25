"""Writes one list of blocks as both a Word and a PDF file.

Blocks: ("h", text), ("p", text), ("missing", text), ("table", heads, rows).
"""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.text import WD_COLOR_INDEX
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from fpdf import FPDF
from fpdf.fonts import FontFace

FONTS = Path(__file__).parent / "fonts"


def _plain(text) -> str:
    return "".join(c for c in str(text if text is not None else "") if c in "\n\t" or ord(c) >= 32)


def write(folder: Path, name: str, title: str, notice: str, facts: list, blocks: list) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    out = [folder / f"{name}.docx", folder / f"{name}.pdf"]
    facts, notice = [(k, _plain(v)) for k, v in facts], _plain(notice)
    _word(out[0], _plain(title), notice, facts, blocks)
    _pdf(out[1], _plain(title), notice, facts, blocks)
    return out


def _word(path, title, notice, facts, blocks):
    doc = Document()
    doc.styles["Normal"].font.name, doc.styles["Normal"].font.size = "Calibri", Pt(10.5)
    doc.core_properties.author, doc.core_properties.title = "Aerora Dynamics", title
    doc.sections[0].header.paragraphs[0].text = notice
    foot = doc.sections[0].footer.paragraphs[0]
    foot.add_run("Page ")
    for kind, text in (("begin", None), (None, "PAGE"), ("end", None)):
        run = foot.add_run()
        el = OxmlElement("w:fldChar" if kind else "w:instrText")
        if kind:
            el.set(qn("w:fldCharType"), kind)
        else:
            el.text = text
        run._r.append(el)
    doc.add_heading(title, 0)

    def table(heads, rows):
        t = doc.add_table(rows=0, cols=len(heads or rows[0]))
        t.style = "Table Grid"
        for i, row in enumerate([heads, *rows] if heads else rows):
            for cell, text in zip(t.add_row().cells, row):
                run = cell.paragraphs[0].add_run(_plain(text))
                run.font.size, run.bold = Pt(9), bool(heads) and i == 0
        if heads:
            mark = OxmlElement("w:tblHeader")
            t.rows[0]._tr.get_or_add_trPr().append(mark)
        doc.add_paragraph()

    table(None, facts)
    for b in blocks:
        if b[0] == "h":
            doc.add_heading(_plain(b[1]), 1)
        elif b[0] == "table":
            table(b[1], b[2])
        else:
            run = doc.add_paragraph().add_run(f"[MISSING: {_plain(b[1])}]" if b[0] == "missing" else _plain(b[1]))
            if b[0] == "missing":
                run.bold, run.font.highlight_color = True, WD_COLOR_INDEX.YELLOW
    doc.save(path)


class _Page(FPDF):
    notice = ""

    def header(self):
        self.set_font("D", size=7.5)
        self.set_text_color(150, 30, 30)
        self.multi_cell(0, 3.6, self.notice, new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0)
        self.ln(3)

    def footer(self):
        self.set_y(-12)
        self.set_font("D", size=8)
        self.cell(0, 5, f"Page {self.page_no()} of {{nb}}", align="C")


def _pdf(path, title, notice, facts, blocks):
    pdf = _Page(format="A4")
    pdf.notice = notice
    pdf.add_font("D", "", FONTS / "DejaVuSans.ttf")
    pdf.add_font("D", "B", FONTS / "DejaVuSans-Bold.ttf")
    pdf.set_title(title)
    pdf.set_author("Aerora Dynamics")
    pdf.set_auto_page_break(True, 16)
    pdf.add_page()

    def text(value, size=9.5, bold=False, fill=False):
        pdf.set_font("D", "B" if bold else "", size)
        pdf.set_fill_color(*((255, 240, 150) if fill else (255, 255, 255)))
        pdf.multi_cell(0, size * 0.5, _plain(value), fill=fill, new_x="LMARGIN", new_y="NEXT", align="L")
        pdf.set_fill_color(255, 255, 255)

    def table(heads, rows):
        rows = [[_plain(c) for c in r] for r in ([heads, *rows] if heads else rows)]
        # width follows the content, but no column gets too narrow or takes the whole page
        want = [min(max(max(len(r[i]) for r in rows), 12), 45) for i in range(len(rows[0]))]
        pdf.set_font("D", size=7.5)
        with pdf.table(col_widths=want, first_row_as_headings=bool(heads), line_height=4, text_align="LEFT",
                       headings_style=FontFace(emphasis="BOLD", fill_color=(232, 238, 240))) as t:
            for r in rows:
                t.row(r)
        pdf.ln(3)

    text(title, 17, True)
    pdf.ln(3)
    table(None, facts)
    for b in blocks:
        if b[0] == "h":
            pdf.ln(2)
            if pdf.will_page_break(24):
                pdf.add_page()
            text(b[1], 12.5, True)
            pdf.ln(1)
        elif b[0] == "table":
            table(b[1], b[2])
        else:
            text(f"[MISSING: {b[1]}]" if b[0] == "missing" else b[1], fill=b[0] == "missing", bold=b[0] == "missing")
            pdf.ln(2)
    pdf.output(str(path))
