"""The whole app without any screen: add documents, remove them, ask questions.

A UI only needs this class. Progress comes back through callbacks (see progress.py).
"""

import hashlib
from dataclasses import dataclass
from pathlib import PurePath

from docuseek import config
from docuseek.indexing import DocumentIndex, EmbeddedFile, build_index, embed_file
from docuseek.llm import Provider
from docuseek.loaders import DocumentError, load_pdf
from docuseek.progress import OnProgress, ignore
from docuseek.router import Answer, answer_question
from docuseek.viewer import page_sizes


@dataclass(frozen=True)
class Document:
    id: str
    name: str
    pages: int
    content: EmbeddedFile
    data: bytes  # the original file, for the viewer
    sizes: list[tuple[float, float]]  # width and height of every page


class Workspace:
    """One user's documents and the search index over them."""

    def __init__(self) -> None:
        self.documents: dict[str, Document] = {}
        self._removed: dict[str, Document] = {}  # kept for a short time so that "undo" is instant
        self._index: tuple[tuple[str, ...], DocumentIndex] | None = None

    def add(self, data: bytes, name: str, on_progress: OnProgress = ignore) -> Document:
        """Read and index one file. Stages: reading, splitting, indexing."""
        if len(data) > config.MAX_FILE_MB * 1024 * 1024:
            raise DocumentError(f"This file is larger than {config.MAX_FILE_MB} MB.")
        if not name.lower().endswith(".pdf"):
            raise DocumentError("Only PDFs work for now. CSV and Excel come next.")
        # The ID comes from the content, so the same file is never indexed twice.
        doc_id = hashlib.sha256(data).hexdigest()[:16]
        if doc_id in self.documents:
            raise DocumentError("This file is already in your documents.")

        name = self._unique_name(name)
        pages = load_pdf(data, name, on_progress)
        sizes = page_sizes(data)
        document = Document(doc_id, name, len(sizes), embed_file(pages, on_progress), data, sizes)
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
        self._removed.pop(doc_id, None)

    def ask(
        self, provider: Provider, question: str, history: list[tuple[str, str]], on_progress: OnProgress = ignore
    ) -> Answer:
        """Answer from the documents. Stages: searching, checking."""
        documents = dict(self.documents)  # a copy, in case one is added or removed meanwhile
        if not documents:
            return Answer("Add a document first, then ask again.", found=False)
        return answer_question(provider, question, self._index_for(documents), history, on_progress)

    def _index_for(self, documents: dict[str, Document]) -> DocumentIndex:
        """Rebuild the search index only when the set of documents has changed."""
        key = tuple(documents)
        if self._index is None or self._index[0] != key:
            self._index = (key, build_index([document.content for document in documents.values()]))
        return self._index[1]
