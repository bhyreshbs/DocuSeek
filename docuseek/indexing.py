"""Split pages into chunks and build the two search indexes: FAISS (meaning) and BM25 (keywords)."""

import re
from dataclasses import dataclass
from functools import lru_cache

import faiss
import numpy as np
from rank_bm25 import BM25Okapi
from sentence_transformers import SentenceTransformer

from docuseek import config
from docuseek.loaders import Page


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
def get_embedder() -> SentenceTransformer:
    """Load the embedding model once per process."""
    return SentenceTransformer(config.EMBEDDING_MODEL, device="cpu")


def tokenize(text: str) -> list[str]:
    """Split text into lowercase words for BM25."""
    return re.findall(r"\w+", text.lower())


def chunk_pages(pages: list[Page]) -> list[Chunk]:
    """Cut each page into overlapping chunks. A chunk never crosses pages, so its citation is exact."""
    tokenizer = get_embedder().tokenizer
    step = config.CHUNK_TOKENS - config.CHUNK_OVERLAP_TOKENS
    chunks = []
    for page in pages:
        # Offsets say where each token starts and ends, so we can cut the original text.
        offsets = tokenizer(
            page.text, add_special_tokens=False, return_offsets_mapping=True, verbose=False
        )["offset_mapping"]
        for start in range(0, len(offsets), step):
            window = offsets[start : start + config.CHUNK_TOKENS]
            chunks.append(Chunk(page.file_name, page.number, page.text[window[0][0] : window[-1][1]]))
            if start + config.CHUNK_TOKENS >= len(offsets):
                break  # this chunk already reached the end of the page
    return chunks


def embed_file(pages: list[Page]) -> EmbeddedFile:
    """Chunk one file and turn every chunk into a vector."""
    chunks = chunk_pages(pages)
    vectors = get_embedder().encode([c.text for c in chunks], normalize_embeddings=True)
    return EmbeddedFile(chunks, np.asarray(vectors, dtype="float32"))


def build_index(files: list[EmbeddedFile]) -> DocumentIndex:
    """Combine the embedded files into one searchable index."""
    chunks = [chunk for file in files for chunk in file.chunks]
    vectors = np.vstack([file.vectors for file in files])
    # Vectors have length 1, so the inner product equals cosine similarity.
    index = faiss.IndexFlatIP(vectors.shape[1])
    index.add(vectors)
    return DocumentIndex(chunks, index, BM25Okapi([tokenize(c.text) for c in chunks]))
