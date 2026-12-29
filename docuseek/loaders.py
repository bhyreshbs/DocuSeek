"""Read uploaded files. PDFs become a list of pages; CSV and Excel files become sheets of rows."""

import csv
import io
from dataclasses import dataclass
from statistics import median
from threading import Lock
from zipfile import BadZipFile

import openpyxl
import pymupdf
from openpyxl.utils.exceptions import InvalidFileException

from docuseek.progress import OnProgress, ignore

# PyMuPDF can't be used from two threads at once, so everything that opens a PDF takes this lock.
PDF_LOCK = Lock()

# Some PDFs store "fi" as one special character. Splitting it keeps keyword search working.
TEXT_FLAGS = pymupdf.TEXTFLAGS_TEXT & ~pymupdf.TEXT_PRESERVE_LIGATURES

REPORT_ROWS = 2_000  # how often reading a table reports progress
OLD_OFFICE_FILE = b"\xd0\xcf\x11\xe0"  # the first bytes of .xls files and of password-protected .xlsx files


class DocumentError(Exception):
    """A file problem, with a message that can be shown to the user."""


@dataclass(frozen=True)
class Page:
    file_name: str
    number: int  # starts at 1, as in a PDF viewer
    text: str


def load_pdf(data: bytes, file_name: str, on_progress: OnProgress = ignore) -> list[Page]:
    """Return the pages that contain text. Reports the "reading" stage, page by page."""
    with PDF_LOCK:
        pages = _read_pages(data, file_name, on_progress)
    pages = [page for page in pages if page.text]
    if not pages:
        raise DocumentError("No text found. This PDF looks like a scan.")
    return pages


def _read_pages(data: bytes, file_name: str, on_progress: OnProgress) -> list[Page]:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except (pymupdf.FileDataError, pymupdf.EmptyFileError) as error:
        raise DocumentError("This file couldn't be opened. It may be damaged.") from error

    with doc:
        if doc.needs_pass:
            raise DocumentError("This PDF is locked. Remove its password first.")
        pages = []
        for number, page in enumerate(doc, start=1):
            pages.append(Page(file_name, number, page.get_text(flags=TEXT_FLAGS).strip()))
            on_progress("reading", number, len(doc))
    return pages


@dataclass(frozen=True)
class Sheet:
    """One table exactly as it is in the file. columns.py finds out later what each column holds."""

    name: str  # empty for CSV
    header: list[str]
    rows: list[list]
    decimal_comma: bool = False  # True when the file writes 1.234,5 instead of 1,234.5


def load_sheets(data: bytes, file_name: str, on_progress: OnProgress = ignore) -> list[Sheet]:
    """Return one table for a CSV file, or one per filled Excel sheet. Reports the "reading" stage, row by row."""
    if file_name.lower().endswith(".csv"):
        sheets = [_read_csv(data, on_progress)]
    else:
        sheets = _read_excel(data, on_progress)
    sheets = [sheet for sheet in sheets if sheet]
    if not sheets:
        raise DocumentError("No rows found in this file.")
    return sheets


def _read_csv(data: bytes, on_progress: OnProgress) -> Sheet | None:
    text = _decode(data)
    sample = text[:20_000].splitlines()[:20]

    def widths(delimiter: str) -> tuple[int, float]:
        counts = [len(row) for row in csv.reader(sample, delimiter=delimiter) if row] or [0]
        return min(counts), median(counts)

    delimiter = max(",;\t|", key=widths)  # the one that splits every line into the most columns
    csv.field_size_limit(10_000_000)
    total, rows = text.count("\n") + 1, []
    try:
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter):
            rows.append(row)
            if len(rows) % REPORT_ROWS == 0:
                on_progress("reading", min(len(rows), total), total)
    except csv.Error as error:
        raise DocumentError("This file couldn't be opened. It may be damaged.") from error
    on_progress("reading", len(rows), len(rows) or 1)
    return _find_table("", rows, decimal_comma=delimiter == ";")


def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    if b"\0" in data[:10_000]:
        raise DocumentError("This file couldn't be opened. It may be damaged.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")  # older Excel versions on Windows


def _read_excel(data: bytes, on_progress: OnProgress) -> list[Sheet | None]:
    if data.startswith(OLD_OFFICE_FILE):
        raise DocumentError("Save this as .xlsx without a password first.")
    try:
        # data_only gives the results of formulas instead of the formulas
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        total, done, sheets = sum(sheet.max_row or 0 for sheet in book.worksheets), 0, []
        for sheet in book.worksheets:
            rows = []
            for row in sheet.iter_rows(values_only=True):
                rows.append(list(row))
                done += 1
                if done % REPORT_ROWS == 0:
                    on_progress("reading", done, max(done, total))
            sheets.append(_find_table(sheet.title, rows))
    except (InvalidFileException, BadZipFile, KeyError, ValueError, OSError) as error:
        raise DocumentError("This file couldn't be opened. It may be damaged.") from error
    on_progress("reading", done, done or 1)
    return sheets


def _find_table(name: str, rows: list[list], decimal_comma: bool = False) -> Sheet | None:
    """Skip empty rows, empty columns and title lines above the table, and find the header row."""

    def filled(value: object) -> bool:
        return value is not None and str(value).strip() != ""

    rows = [row for row in rows if any(filled(value) for value in row)]
    width = max((len(row) for row in rows), default=0)
    rows = [row + [None] * (width - len(row)) for row in rows]
    # A title line fills one or two cells. The header is the first line that fills most columns.
    most = max((sum(map(filled, row)) for row in rows), default=0)
    start = next((i for i, row in enumerate(rows[:10]) if sum(map(filled, row)) >= 0.6 * most), 0)
    rows = rows[start:]
    used = [i for i in range(width) if any(filled(row[i]) for row in rows)]
    rows = [[row[i] for i in used] for row in rows]
    if len(rows) < 2:
        return None
    header = [" ".join(str(value).split()) if filled(value) else f"Column {i}" for i, value in enumerate(rows[0], start=1)]
    return Sheet(name, header, rows[1:], decimal_comma)
