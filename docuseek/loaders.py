"""Read uploaded files. PDFs become a list of pages; CSV and Excel come in build step 2."""

from dataclasses import dataclass
from threading import Lock

import pandas as pd
import pymupdf

from docuseek.progress import OnProgress, ignore

# PyMuPDF can't be used from two threads at once, so everything that opens a PDF takes this lock.
PDF_LOCK = Lock()

# Some PDFs store "fi" as one special character. Splitting it keeps keyword search working.
TEXT_FLAGS = pymupdf.TEXTFLAGS_TEXT & ~pymupdf.TEXT_PRESERVE_LIGATURES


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


def load_tables(data: bytes, file_name: str) -> dict[str, pd.DataFrame]:
    """Return one table per CSV file or Excel sheet, keyed by table name."""
    raise NotImplementedError("Build step 2")
