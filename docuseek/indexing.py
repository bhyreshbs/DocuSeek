"""Split pages into chunks and build the two search indexes: FAISS (meaning) and BM25 (keywords)."""

import re
from dataclasses import dataclass
from functools import lru_cache
from threading import Lock
from typing import TYPE_CHECKING

import faiss
import numpy as np
from rank_bm25 import BM25Okapi

from docuseek import config
from docuseek.loaders import Page
from docuseek.progress import OnProgress, ignore

if TYPE_CHECKING:
    from sentence_transformers import SentenceTransformer

# Loading two models at the same moment from different threads can fail, so they take turns.
MODEL_LOCK = Lock()


@dataclass(frozen=True)
class Chunk:
    file_name: str
    page: int
    text: str


@dataclass(frozen=True)
class EmbeddedFile:
    """One file's chunks and their vectors. This is the slow part, so the UI caches it."""

    chunks: list[Chunk]
    vectors: np.ndarray


@dataclass(frozen=True)
class DocumentIndex:
    """Both indexes over all files. Position i means the same chunk in each of them."""

    chunks: list[Chunk]
    vectors: faiss.IndexFlatIP
    keywords: BM25Okapi


@lru_cache(maxsize=1)
def _load_embedder() -> "SentenceTransformer":
    # Imported here because it takes several seconds, and the page would stay blank until it is done
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(config.EMBEDDING_MODEL, device="cpu")


def get_embedder() -> "SentenceTransformer":
    """Return the embedding model, loading it the first time."""
    with MODEL_LOCK:
        return _load_embedder()


def tokenize(text: str) -> list[str]:
    """Split text into lowercase words for BM25."""
    return re.findall(r"\w+", text.lower())


def chunk_pages(pages: list[Page], on_progress: OnProgress = ignore) -> list[Chunk]:
    """Cut each page into overlapping chunks. A chunk never crosses pages, so its citation is exact."""
    tokenizer = get_embedder().tokenizer
    step = config.CHUNK_TOKENS - config.CHUNK_OVERLAP_TOKENS
    spans = []  # (page, first character, last character) of every chunk
    for page in pages:
        # Offsets say where each token starts and ends, so we can cut the original text.
        offsets = tokenizer(
            page.text, add_special_tokens=False, return_offsets_mapping=True, verbose=False
        )["offset_mapping"]
        for start in range(0, len(offsets), step):
            window = offsets[start : start + config.CHUNK_TOKENS]
            spans.append((page, window[0][0], window[-1][1]))
            if start + config.CHUNK_TOKENS >= len(offsets):
                break  # this chunk already reached the end of the page

    chunks = []
    for page, start, end in spans:
        chunks.append(Chunk(page.file_name, page.number, page.text[start:end]))
        on_progress("splitting", len(chunks), len(spans))
    return chunks


def embed_file(pages: list[Page], on_progress: OnProgress = ignore) -> EmbeddedFile:
    """Chunk one file and turn every chunk into a vector. Reports "splitting", then "indexing"."""
    chunks = chunk_pages(pages, on_progress)
    batches = []
    for start in range(0, len(chunks), config.EMBEDDING_BATCH):
        texts = [chunk.text for chunk in chunks[start : start + config.EMBEDDING_BATCH]]
        batches.append(get_embedder().encode(texts, normalize_embeddings=True))
        on_progress("indexing", start + len(texts), len(chunks))
    return EmbeddedFile(chunks, np.vstack(batches).astype("float32"))


def build_index(files: list[EmbeddedFile]) -> DocumentIndex:
    """Combine the embedded files into one searchable index."""
    chunks = [chunk for file in files for chunk in file.chunks]
    vectors = np.vstack([file.vectors for file in files])
    # Vectors have length 1, so the inner product equals cosine similarity.
    index = faiss.IndexFlatIP(vectors.shape[1])
    index.add(vectors)
    return DocumentIndex(chunks, index, BM25Okapi([tokenize(c.text) for c in chunks]))
