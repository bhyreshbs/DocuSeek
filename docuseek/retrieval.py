"""Find the best chunks for a question: search both indexes, merge the results, then rerank."""

from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING

import numpy as np

from docuseek import config
from docuseek.indexing import MODEL_LOCK, Chunk, DocumentIndex, get_embedder, tokenize

if TYPE_CHECKING:
    from sentence_transformers import CrossEncoder


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float  # raw reranker score: higher is better


@lru_cache(maxsize=1)
def _load_reranker() -> "CrossEncoder":
    from sentence_transformers import CrossEncoder  # slow to import, see _load_embedder

    return CrossEncoder(config.RERANKER_MODEL, device="cpu")


def get_reranker() -> "CrossEncoder":
    """Return the reranker, loading it the first time."""
    with MODEL_LOCK:
        return _load_reranker()


def vector_search(index: DocumentIndex, question: str) -> list[int]:
    """Return chunk positions, closest in meaning first."""
    query = get_embedder().encode([config.EMBEDDING_QUERY_PREFIX + question], normalize_embeddings=True)
    limit = min(config.CANDIDATES, len(index.chunks))
    _, positions = index.vectors.search(np.asarray(query, dtype="float32"), limit)
    return [int(p) for p in positions[0]]


def keyword_search(index: DocumentIndex, question: str) -> list[int]:
    """Return chunk positions, best keyword match first. Chunks with no match are left out."""
    scores = index.keywords.get_scores(tokenize(question))
    best = np.argsort(-scores)[: config.CANDIDATES]
    return [int(p) for p in best if scores[p] > 0]


def merge_rankings(rankings: list[list[int]]) -> list[int]:
    """Reciprocal rank fusion: a chunk scores 1 / (k + rank) in each list, and the scores add up.

    It uses only ranks, because FAISS and BM25 scores are on different scales.
    """
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, position in enumerate(ranking, start=1):
            scores[position] = scores.get(position, 0.0) + 1 / (config.RRF_K + rank)
    return sorted(scores, key=scores.get, reverse=True)[: config.CANDIDATES]


def rerank(question: str, chunks: list[Chunk]) -> list[Hit]:
    """Score each chunk against the question with the cross-encoder, best first."""
    scores = get_reranker().predict([(question, chunk.text) for chunk in chunks])
    hits = [Hit(chunk, float(score)) for chunk, score in zip(chunks, scores)]
    return sorted(hits, key=lambda hit: hit.score, reverse=True)


def mix_orders(hits: list[Hit], chunks: list[Chunk]) -> list[Hit]:
    """Merge the reranker's order with the order before it, so that a wrong guess is less likely to hide the answer."""
    by_chunk = {hit.chunk: hit for hit in hits}
    first = [chunks.index(hit.chunk) for hit in hits]
    return [by_chunk[chunks[i]] for i in merge_rankings([first, list(range(len(chunks)))])]


def fill_gaps(index: DocumentIndex, hits: list[Hit]) -> list[Hit]:
    """For a list that runs over several pages: if pages 13 and 15 match, read page 14 too, all in page order."""
    found = {hit.chunk: hit for hit in hits}
    pages = {(chunk.file_name, chunk.page) for chunk in found}
    pages |= {(name, page + 1) for name, page in pages if (name, page + 2) in pages}
    extra = [chunk for chunk in index.chunks if (chunk.file_name, chunk.page) in pages and chunk not in found]
    lowest = min((hit.score for hit in hits), default=0.0)
    found |= {chunk: Hit(chunk, lowest) for chunk in extra[: config.TOP_K_LIST - len(found)]}
    return [found[chunk] for chunk in index.chunks if chunk in found]


def search(index: DocumentIndex, question: str, is_list: bool = False) -> list[Hit]:
    """Run the full search for one question. is_list is for questions like "list every unit"."""
    merged = merge_rankings([vector_search(index, question), keyword_search(index, question)])
    chunks = [index.chunks[p] for p in merged]
    hits = rerank(question, chunks) if config.USE_RERANKER else [Hit(chunk, 0.0) for chunk in chunks]
    if is_list:
        return fill_gaps(index, hits[: config.TOP_K])
    if hits[0].score < config.RERANK_UNSURE:
        return mix_orders(hits, chunks)[: config.TOP_K_UNSURE]
    return hits[: config.TOP_K]
