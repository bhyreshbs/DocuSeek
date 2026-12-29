"""Read uploaded files. PDFs become a list of pages; CSV and Excel come in build step 2."""

from dataclasses import dataclass

import pandas as pd
import pymupdf


class DocumentError(Exception):
    """A file problem, with a message that can be shown to the user."""


@dataclass(frozen=True)
class Page:
    file_name: str
    number: int  # starts at 1, as in a PDF viewer
    text: str


def load_pdf(data: bytes, file_name: str) -> list[Page]:
    """Return the pages that contain text."""
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except (pymupdf.FileDataError, pymupdf.EmptyFileError) as error:
        raise DocumentError(f"{file_name} could not be opened. It may be damaged or not a real PDF.") from error

    with doc:
        if doc.needs_pass:
            raise DocumentError(f"{file_name} is password protected. Remove the password and upload it again.")
        # Some PDFs store "fi" as one special character. Splitting it keeps keyword search working.
        flags = pymupdf.TEXTFLAGS_TEXT & ~pymupdf.TEXT_PRESERVE_LIGATURES
        pages = [Page(file_name, i, page.get_text(flags=flags).strip()) for i, page in enumerate(doc, start=1)]

    pages = [page for page in pages if page.text]
    if not pages:
        raise DocumentError(f"{file_name} has no readable text. It looks like a scanned PDF, which isn't supported yet.")
    return pages


def load_tables(data: bytes, file_name: str) -> dict[str, pd.DataFrame]:
    """Return one table per CSV file or Excel sheet, keyed by table name."""
    raise NotImplementedError("Build step 2")
