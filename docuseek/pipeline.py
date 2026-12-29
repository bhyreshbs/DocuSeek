"""The whole app without any screen: add documents, remove them, ask questions.

A UI only needs this class. Progress comes back through callbacks (see progress.py).
"""

import hashlib
from dataclasses import dataclass, field
from pathlib import PurePath

from docuseek import config
from docuseek.indexing import DocumentIndex, EmbeddedFile, build_index, embed_file
from docuseek.llm import Provider
from docuseek.loaders import DocumentError, load_pdf, load_sheets
from docuseek.progress import OnProgress, ignore
from docuseek.router import Answer, answer_question
from docuseek.tables import Database, Table
from docuseek.viewer import page_sizes


@dataclass(frozen=True)
class Document:
    """A PDF has content, data and page sizes. A CSV or Excel file only has tables, which live in the database."""

    id: str
    name: str
    content: EmbeddedFile | None = None
    data: bytes = b""  # the original PDF, for the viewer
    sizes: list[tuple[float, float]] = field(default_factory=list)  # width and height of every page
    tables: list[Table] = field(default_factory=list)

    @property
    def pages(self) -> int:
        return len(self.sizes)


class Workspace:
    """One user's documents, with a search index for the PDFs and a database for the tables."""

    def __init__(self) -> None:
        self.documents: dict[str, Document] = {}
        self.database = Database()
        self._removed: dict[str, Document] = {}  # kept for a short time so that "undo" is instant
        self._index: tuple[tuple[str, ...], DocumentIndex] | None = None

    def add(self, data: bytes, name: str, on_progress: OnProgress = ignore) -> Document:
        """Read and index one file. Stages: reading, splitting, indexing."""
        if len(data) > config.MAX_FILE_MB * 1024 * 1024:
            raise DocumentError(f"This file is larger than {config.MAX_FILE_MB} MB.")
        if not name.lower().endswith((".pdf", ".csv", ".xlsx")):
            raise DocumentError("Use a PDF, CSV or .xlsx file.")
        # The ID comes from the content, so the same file is never indexed twice.
        doc_id = hashlib.sha256(data).hexdigest()[:16]
        if doc_id in self.documents:
            raise DocumentError("This file is already in your documents.")
        self.forget(doc_id)  # it may have been deleted a moment ago

        name = self._unique_name(name)
        if name.lower().endswith(".pdf"):
            pages = load_pdf(data, name, on_progress)
            document = Document(doc_id, name, embed_file(pages, on_progress), data, page_sizes(data))
        else:
            sheets = load_sheets(data, name, on_progress)
            document = Document(doc_id, name, tables=self.database.add(name, sheets, on_progress))
        self.documents[doc_id] = document
        return document

    def _unique_name(self, name: str) -> str:
        """Number a second file with the same name, so that a citation always points to one file."""
        taken = {document.name for document in (*self.documents.values(), *self._removed.values())}
        path, number, result = PurePath(name), 2, name
        while result in taken:
            result, number = f"{path.stem} ({number}){path.suffix}", number + 1
        return result

    def remove(self, doc_id: str) -> None:
        """Stop using a document. restore() can bring it back until forget() is called."""
        if document := self.documents.pop(doc_id, None):
            self._removed[doc_id] = document

    def restore(self, doc_id: str) -> None:
        if document := self._removed.pop(doc_id, None):
            self.documents[doc_id] = document

    def forget(self, doc_id: str) -> None:
        if document := self._removed.pop(doc_id, None):
            self.database.drop(document.tables)

    def ask(
        self, provider: Provider, question: str, history: list[tuple[str, str]], on_progress: OnProgress = ignore
    ) -> Answer:
        """Answer from the documents, or else the web. Stages: searching, querying (only for tables), checking, web."""
        documents = dict(self.documents)  # a copy, in case one is added or removed meanwhile
        if not documents:
            return Answer("Add a document first, then ask again.", found=False)
        tables = [table for document in documents.values() for table in document.tables]
        return answer_question(
            provider, question, self._index_for(documents), self.database, tables, history, on_progress
        )

    def _index_for(self, documents: dict[str, Document]) -> DocumentIndex | None:
        """Rebuild the search index only when the set of PDFs has changed."""
        key = tuple(doc_id for doc_id, document in documents.items() if document.content)
        if not key:
            return None
        if self._index is None or self._index[0] != key:
            self._index = (key, build_index([documents[doc_id].content for doc_id in key]))
        return self._index[1]
