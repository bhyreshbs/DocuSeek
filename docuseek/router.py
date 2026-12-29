"""Take a question from start to finish. Only PDF search for now; tables and web come next."""

import re
from dataclasses import dataclass, field

from docuseek import config
from docuseek.answering import answer_from_passages
from docuseek.indexing import DocumentIndex
from docuseek.llm import Provider
from docuseek.retrieval import Hit, search

FOLLOW_UP = re.compile(r"^(and|but|so|also|what about|how about|why)\b|\b(it|its|they|them|their|that|those|this|these)\b", re.I)


@dataclass(frozen=True)
class Source:
    number: int  # matches [1], [2]... in the answer text
    file_name: str
    page: int
    text: str


@dataclass(frozen=True)
class Answer:
    text: str
    found: bool
    sources: list[Source] = field(default_factory=list)


NOT_FOUND = Answer("I couldn't find the answer in your documents.", found=False)


def search_text(question: str, history: list[tuple[str, str]]) -> str:
    """Add the previous question to a follow-up like "and for part-time staff?".

    On its own a follow-up has too few useful words to search with. This rule avoids an extra LLM call.
    """
    if history and FOLLOW_UP.search(question):
        return f"{history[-1][0]} {question}"
    return question


def is_relevant(hits: list[Hit]) -> bool:
    """False when even the best chunk is a clear miss, so no LLM call is needed."""
    return bool(hits) and hits[0].score >= config.RERANK_THRESHOLD


def answer_question(
    provider: Provider, question: str, index: DocumentIndex, history: list[tuple[str, str]]
) -> Answer:
    """Search the PDFs, check the evidence, and return a cited answer."""
    history = history[-config.HISTORY_TURNS :]
    hits = search(index, search_text(question, history))
    if not is_relevant(hits):
        return NOT_FOUND

    result = answer_from_passages(provider, question, hits, history)
    if not result.answerable:
        return NOT_FOUND
    sources = [Source(n, hits[n - 1].chunk.file_name, hits[n - 1].chunk.page, hits[n - 1].chunk.text) for n in result.sources]
    return Answer(result.answer, found=True, sources=sources)
