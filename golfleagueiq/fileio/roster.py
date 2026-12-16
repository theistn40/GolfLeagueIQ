"""Player and handicap import/export for initial setup and ongoing maintenance.

Reads .csv, .xlsx, .txt and .pdf files into normalized roster rows. Column headers are
matched flexibly ("GHIN #", "Handicap Index", "HI", "Quota", "Name", ...). PDF text
is extracted with pypdfium2; tabular PDFs (such as a roster exported by GolfLeagueIQ or
a GHIN roster report) are parsed by header detection with a pattern fallback.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import asdict, dataclass, field

ROSTER_COLUMNS = [
    "first_name", "last_name", "email", "phone", "ghin_number", "handicap_index",
    "league_handicap", "points_quota", "division", "member_category", "status",
]

HEADER_ALIASES = {
    "first_name": ["first name", "first", "firstname", "given name"],
    "last_name": ["last name", "last", "lastname", "surname", "family name"],
    "full_name": ["name", "player", "golfer", "player name", "golfer name", "full name"],
    "email": ["email", "e-mail", "email address"],
    "phone": ["phone", "telephone", "mobile", "cell", "phone number"],
    "ghin_number": ["ghin", "ghin number", "ghin #", "ghin no", "ghin id", "ghin no."],
    "handicap_index": ["handicap index", "hi", "index", "hcp index", "handicap", "hcp", "ghin index", "h.i."],
    "league_handicap": ["league handicap", "league hcp", "league hi"],
    "points_quota": ["quota", "points quota", "dogfight quota", "points", "required points"],
    "division": ["division", "flight", "div"],
    "member_category": ["category", "member category", "membership"],
    "status": ["status", "member status"],
}

_ALIAS_LOOKUP = {alias: canon for canon, aliases in HEADER_ALIASES.items() for alias in aliases}
for _c in list(HEADER_ALIASES):
    _ALIAS_LOOKUP.setdefault(_c.replace("_", " "), _c)


def _norm_header(h: str) -> str:
    return re.sub(r"\s+", " ", str(h or "").strip().lower().replace("_", " "))


def canonical(header: str) -> str | None:
    return _ALIAS_LOOKUP.get(_norm_header(header))


class ImportFormatError(ValueError):
    pass


@dataclass
class RosterRow:
    line: int
    first_name: str = ""
    last_name: str = ""
    email: str | None = None
    phone: str | None = None
    ghin_number: str | None = None
    handicap_index: float | None = None
    league_handicap: float | None = None
    points_quota: int | None = None
    division: str | None = None
    member_category: str | None = None
    status: str | None = None
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def parse_handicap(value) -> float | None:
    """'12.4' -> 12.4, '+2.1' -> -2.1 (plus handicap), 'NH'/'' -> None."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().upper().rstrip("*").replace("R", "").strip()  # GHIN marks e.g. "12.4R"
    if s in ("", "NH", "N/A", "-", "NA"):
        return None
    plus = s.startswith("+")
    try:
        v = float(s.lstrip("+"))
    except ValueError as exc:
        raise ValueError(f"invalid handicap {value!r}") from exc
    if v < -10 or v > 54:
        raise ValueError(f"handicap {value!r} outside -10..54")
    return -v if plus else v


def _split_name(full: str) -> tuple[str, str]:
    full = full.strip()
    if "," in full:  # "Johnson, John"
        last, first = [p.strip() for p in full.split(",", 1)]
        return first, last
    parts = full.split()
    if len(parts) == 1:
        return parts[0], ""
    return " ".join(parts[:-1]), parts[-1]


def _clean(v) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def rows_from_records(records: list[dict], start_line: int = 2) -> list[RosterRow]:
    """Turn raw header->value dicts into validated RosterRows."""
    if not records:
        return []
    mapping = {h: canonical(h) for h in records[0].keys()}
    if not any(c in ("first_name", "last_name", "full_name", "ghin_number", "email") for c in mapping.values()):
        raise ImportFormatError(
            "Could not find a name, GHIN or email column. Use headers like 'First Name' + 'Last Name', "
            "'Name', or 'GHIN Number'.")
    out: list[RosterRow] = []
    for i, rec in enumerate(records):
        data = {mapping[k]: v for k, v in rec.items() if mapping.get(k)}
        if not any(_clean(v) for v in data.values()):
            continue  # blank line
        row = RosterRow(line=start_line + i)
        if _clean(data.get("full_name")) and not _clean(data.get("first_name")):
            row.first_name, row.last_name = _split_name(str(data["full_name"]))
        else:
            row.first_name = _clean(data.get("first_name")) or ""
            row.last_name = _clean(data.get("last_name")) or ""
        row.email = (_clean(data.get("email")) or None) and str(data["email"]).strip().lower()
        row.phone = _clean(data.get("phone"))
        ghin = _clean(data.get("ghin_number"))
        if ghin:
            ghin = ghin.split(".")[0] if re.fullmatch(r"\d+\.0", ghin) else ghin  # Excel floats
            if not re.fullmatch(r"\d{5,10}", ghin):
                row.errors.append(f"GHIN number {ghin!r} should be 5-10 digits")
        row.ghin_number = ghin
        for fld in ("handicap_index", "league_handicap"):
            try:
                setattr(row, fld, parse_handicap(data.get(fld)))
            except ValueError as exc:
                row.errors.append(str(exc))
        q = _clean(data.get("points_quota"))
        if q is not None:
            try:
                row.points_quota = int(float(q))
            except ValueError:
                row.errors.append(f"invalid points quota {q!r}")
        row.division = _clean(data.get("division"))
        row.member_category = _clean(data.get("member_category"))
        row.status = (_clean(data.get("status")) or "").lower() or None
        if row.email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", row.email):
            row.errors.append(f"invalid email {row.email!r}")
        if not row.first_name and not row.last_name and not row.ghin_number and not row.email:
            row.errors.append("missing name, GHIN number and email")
        out.append(row)
    return out


# ---------------- readers ----------------

def _read_delimited_text(text: str) -> list[dict]:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    # skip a title line(s) above the header (e.g. our own .txt export)
    header_idx = next((i for i, ln in enumerate(lines) if _looks_like_header(ln)), 0)
    lines = lines[header_idx:]
    sample = "\n".join(lines[:20])
    if any(d in sample for d in "\t,;|"):
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters="\t,;|")
        except csv.Error:
            dialect = csv.excel_tab if "\t" in sample else csv.excel
        reader = csv.reader(lines, dialect)
        table = [r for r in reader]
    else:  # fixed-width / space-aligned columns
        table = [re.split(r"\s{2,}", ln.strip()) for ln in lines]
    return _table_to_records(table)


def _looks_like_header(line: str) -> bool:
    cells = [c for c in re.split(r"\t|,|;|\||\s{2,}", line) if c.strip()]
    hits = sum(1 for c in cells if canonical(c))
    return hits >= 2


def _table_to_records(table: list[list]) -> list[dict]:
    table = [r for r in table if any(_clean(c) for c in r)]
    if not table:
        return []
    header = [str(h or "").strip() for h in table[0]]
    return [dict(zip(header, list(r) + [None] * (len(header) - len(r)))) for r in table[1:]]


def read_csv(data: bytes) -> list[dict]:
    return _read_delimited_text(data.decode("utf-8-sig", errors="replace"))


def read_txt(data: bytes) -> list[dict]:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return _read_delimited_text(data.decode(enc))
        except UnicodeDecodeError:
            continue
    raise ImportFormatError("Could not decode text file")


def read_xlsx(data: bytes) -> list[dict]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    ws = wb.worksheets[0]
    table = [list(r) for r in ws.iter_rows(values_only=True)]
    # header may not be the first row (title rows above it)
    idx = next((i for i, r in enumerate(table) if sum(1 for c in r if c and canonical(str(c))) >= 2), 0)
    return _table_to_records(table[idx:])


_PDF_ROW = re.compile(
    r"^(?P<name>[A-Za-z][A-Za-z.'\- ]+?(?:,\s*[A-Za-z.'\- ]+?)?)\s+"
    r"(?:(?P<ghin>\d{5,10})\s+)?(?P<hi>\+?\d{1,2}\.\d|NH)\b"
)


def pdf_text(data: bytes) -> str:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(data)
    try:
        pages = []
        for page in pdf:
            tp = page.get_textpage()
            pages.append(tp.get_text_range())
            tp.close()
            page.close()
        return "\n".join(pages)
    finally:
        pdf.close()


def _pdf_segments(data: bytes) -> list[list[tuple[float, float, str]]]:
    """Per page: text runs as (left_x, center_y, text) using pypdfium2 text rectangles."""
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(data)
    pages = []
    try:
        for page in pdf:
            tp = page.get_textpage()
            segs = []
            for i in range(tp.count_rects()):
                left, bottom, right, top = tp.get_rect(i)
                text = tp.get_text_bounded(left, bottom, right, top).strip()
                if text:
                    segs.append((left, (top + bottom) / 2, text))
            tp.close()
            page.close()
            pages.append(segs)
    finally:
        pdf.close()
    return pages


def _read_pdf_positional(data: bytes) -> list[dict]:
    """Rebuild table rows from text positions, so empty cells stay empty.

    Rows are text runs sharing a baseline; each run is assigned to the header column
    whose left edge is nearest. Works for GolfLeagueIQ exports and most tabular PDFs.
    """
    records: list[dict] = []
    columns: list[tuple[float, str]] | None = None
    for segs in _pdf_segments(data):
        lines: list[list[tuple[float, float, str]]] = []
        for seg in sorted(segs, key=lambda s: (-s[1], s[0])):
            if lines and abs(lines[-1][0][1] - seg[1]) <= 4:
                lines[-1].append(seg)
            else:
                lines.append([seg])
        for line in lines:
            line.sort(key=lambda s: s[0])
            if sum(1 for s in line if canonical(s[2])) >= 2:
                columns = [(s[0], s[2]) for s in line]  # header (repeats on each page)
                continue
            if not columns:
                continue
            rec = {name: None for _, name in columns}
            for left, _, text in line:
                _, name = min(columns, key=lambda c: abs(c[0] - left))
                rec[name] = f"{rec[name]} {text}" if rec[name] else text
            records.append(rec)
    return records


def read_pdf(data: bytes) -> list[dict]:
    try:
        records = _read_pdf_positional(data)
    except Exception:  # noqa: BLE001 - fall back to plain text heuristics
        records = []
    if records:
        return records
    text = pdf_text(data).replace("\r", "")
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
    header_idx = next((i for i, ln in enumerate(lines) if _looks_like_header(ln)), None)
    if header_idx is not None:
        header = [c for c in re.split(r"\t|\s{2,}", lines[header_idx]) if c.strip()]
        # single-space separated header: tokenize against known aliases
        if len(header) < 2:
            header = _tokenize_header(lines[header_idx])
        records = []
        for ln in lines[header_idx + 1 :]:
            if _looks_like_header(ln):  # repeated header on later pages
                continue
            cells = [c for c in re.split(r"\t|\s{2,}", ln) if c.strip()]
            if len(cells) != len(header):
                cells = _align_cells(ln, header)
            if cells and len(cells) == len(header):
                records.append(dict(zip(header, cells)))
        if records:
            return records
    # fallback: "Name [GHIN] Index" lines
    records = []
    for ln in lines:
        m = _PDF_ROW.match(ln)
        if m:
            records.append({"Name": m.group("name"), "GHIN": m.group("ghin") or "", "Handicap Index": m.group("hi")})
    if not records:
        raise ImportFormatError(
            "No roster table found in the PDF. Use a PDF with a header row such as "
            "'First Name  Last Name  GHIN  Handicap Index', or import .csv/.xlsx instead.")
    return records


def _tokenize_header(line: str) -> list[str]:
    """Split a single-spaced header like 'First Name Last Name GHIN Handicap Index'."""
    words, out, i = line.split(), [], 0
    while i < len(words):
        for size in (3, 2, 1):
            chunk = " ".join(words[i : i + size])
            if canonical(chunk):
                out.append(chunk)
                i += size
                break
        else:
            out.append(words[i])
            i += 1
    return out


def _align_cells(line: str, header: list[str]) -> list[str]:
    """Best effort for single-spaced PDF rows: map tokens by column type from the right."""
    tokens = line.split()
    canon = [canonical(h) for h in header]
    if len(tokens) < len(header):
        return []
    # name columns absorb the extra tokens
    if canon[:2] == ["first_name", "last_name"]:
        extra = len(tokens) - len(header)
        first = " ".join(tokens[: 1 + extra])
        return [first] + tokens[1 + extra :]
    if canon[0] == "full_name":
        extra = len(tokens) - len(header)
        return [" ".join(tokens[: 1 + extra])] + tokens[1 + extra :]
    return tokens if len(tokens) == len(header) else []


READERS = {"csv": read_csv, "txt": read_txt, "xlsx": read_xlsx, "pdf": read_pdf}


def parse_roster_file(filename: str, data: bytes) -> list[RosterRow]:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext == "xls":
        raise ImportFormatError("Legacy .xls is not supported; save the file as .xlsx")
    if ext not in READERS:
        raise ImportFormatError(f"Unsupported file type .{ext}; use .csv, .xlsx, .txt or .pdf")
    records = READERS[ext](data)
    if not records:
        raise ImportFormatError("The file contains no player rows")
    return rows_from_records(records)


def template_rows() -> tuple[list[str], list[list]]:
    headers = ["First Name", "Last Name", "Email", "Phone", "GHIN Number", "Handicap Index",
               "League Handicap", "Points Quota", "Division", "Member Category", "Status"]
    rows = [["John", "Johnson", "john@example.com", "555-0100", "1234567", "12.4", "", "24", "A Division", "Regular", "active"],
            ["Bob", "Williams", "", "", "7654321", "+1.2", "", "34", "", "Senior", "active"]]
    return headers, rows
