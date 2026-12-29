"""Find the best chunks for a question: search both indexes, merge the results, then rerank."""

from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from sentence_transformers import CrossEncoder

from docuseek import config
from docuseek.indexing import MODEL_LOCK, Chunk, DocumentIndex, get_embedder, tokenize


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float  # raw reranker score: higher is better


@lru_cache(maxsize=1)
def _load_reranker() -> CrossEncoder:
    return CrossEncoder(config.RERANKER_MODEL, device="cpu")


def get_reranker() -> CrossEncoder:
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
    """Score each chunk against the question with the cross-encoder and keep the best ones."""
    scores = get_reranker().predict([(question, chunk.text) for chunk in chunks])
    hits = [Hit(chunk, float(score)) for chunk, score in zip(chunks, scores)]
    return sorted(hits, key=lambda hit: hit.score, reverse=True)[: config.TOP_K]


def search(index: DocumentIndex, question: str) -> list[Hit]:
    """Run the full search for one question."""
    merged = merge_rankings([vector_search(index, question), keyword_search(index, question)])
    return rerank(question, [index.chunks[p] for p in merged])
