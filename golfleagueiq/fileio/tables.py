"""Generic table export used by roster export and every report (architecture section 15).

Formats: csv, xlsx (Microsoft Excel), txt (tab-delimited, aligned), pdf.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from datetime import datetime

MEDIA_TYPES = {
    "csv": "text/csv",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "txt": "text/plain",
    "pdf": "application/pdf",
}
FORMATS = tuple(MEDIA_TYPES)


def _cell(v) -> str:
    return "" if v is None else str(v)


def to_csv(headers: Sequence[str], rows: Sequence[Sequence]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(headers)
    w.writerows([[_cell(v) for v in r] for r in rows])
    return buf.getvalue().encode("utf-8-sig")  # BOM so Excel opens UTF-8 correctly


def to_txt(title: str, headers: Sequence[str], rows: Sequence[Sequence]) -> bytes:
    """Tab-delimited (re-importable) with a title line."""
    lines = [title, ""] if title else []
    lines.append("\t".join(headers))
    lines += ["\t".join(_cell(v) for v in r) for r in rows]
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def to_xlsx(title: str, headers: Sequence[str], rows: Sequence[Sequence]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = (title or "Sheet1")[:31].replace("/", "-")
    ws.append(list(headers))
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F5130")
    for r in rows:
        ws.append([v for v in r])
    for i, h in enumerate(headers, start=1):
        width = max([len(str(h))] + [len(_cell(r[i - 1])) for r in rows]) + 2
        ws.column_dimensions[ws.cell(1, i).column_letter].width = min(width, 50)
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def to_pdf(title: str, headers: Sequence[str], rows: Sequence[Sequence], subtitle: str = "") -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    pagesize = landscape(letter) if len(headers) > 6 else letter
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=pagesize, leftMargin=0.5 * inch, rightMargin=0.5 * inch,
                            topMargin=0.5 * inch, bottomMargin=0.5 * inch, title=title)
    styles = getSampleStyleSheet()
    story = [Paragraph(title, styles["Title"])]
    sub = subtitle or f"GolfLeagueIQ · generated {datetime.now():%b %d, %Y %I:%M %p}"
    story += [Paragraph(sub, styles["Normal"]), Spacer(1, 0.15 * inch)]
    data = [list(headers)] + [[_cell(v) for v in r] for r in rows]
    table = Table(data, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F5130")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#EEF4EF")]),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#B0B8B2")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story.append(table)
    doc.build(story)
    return buf.getvalue()


def export_table(fmt: str, title: str, headers: Sequence[str], rows: Sequence[Sequence], subtitle: str = "") -> tuple[bytes, str]:
    fmt = fmt.lower()
    if fmt == "csv":
        data = to_csv(headers, rows)
    elif fmt == "txt":
        data = to_txt(title, headers, rows)
    elif fmt == "xlsx":
        data = to_xlsx(title, headers, rows)
    elif fmt == "pdf":
        data = to_pdf(title, headers, rows, subtitle)
    else:
        raise ValueError(f"Unsupported format {fmt!r}; choose from {FORMATS}")
    return data, MEDIA_TYPES[fmt]
