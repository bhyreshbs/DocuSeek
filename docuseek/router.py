"""Take a question from start to finish: choose PDFs, tables or both, and check the evidence. Web search comes next."""

import re
from dataclasses import dataclass, field

from docuseek import config
from docuseek.answering import answer_from_evidence, excerpt, group_digits, renumber
from docuseek.indexing import DocumentIndex
from docuseek.llm import Provider
from docuseek.progress import OnProgress, ignore
from docuseek.retrieval import Hit, search
from docuseek.table_search import is_about_tables, search_tables
from docuseek.tables import Database, Result, Table

FOLLOW_UP = re.compile(r"^(and|but|so|also|what about|how about|why)\b|\b(it|its|they|them|their|that|those|this|these|one|ones|same|he|she|his|her|him|there|instead)\b", re.I)


@dataclass(frozen=True)
class Source:
    """A passage from a PDF."""

    number: int  # matches [1], [2]... in the answer text
    file_name: str
    page: int
    excerpt: tuple[str, str, str]  # text before the key sentence, the key sentence, text after
    kind: str = "pdf"


@dataclass(frozen=True)
class Place:
    """Where a table comes from, so the page can open it."""

    title: str
    file_name: str
    sheet: int


@dataclass(frozen=True)
class TableSource:
    """A query that was run on one or more tables, with its result."""

    number: int
    places: list[Place]
    sql: str
    columns: list[str]
    rows: list[list]
    more: bool  # True when only the first rows are included
    kind: str = "table"


@dataclass(frozen=True)
class Answer:
    text: str
    found: bool
    sources: list[Source | TableSource] = field(default_factory=list)

    def for_history(self) -> str:
        """The text plus any SQL, so that a follow-up like "and the lowest?" can build on the last query."""
        queries = [source.sql for source in self.sources if isinstance(source, TableSource)]
        return "\n".join([self.text, *(f"(SQL used: {sql})" for sql in queries)])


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
    provider: Provider,
    question: str,
    index: DocumentIndex | None,
    database: Database,
    tables: list[Table],
    history: list[tuple[str, str]],
    on_progress: OnProgress = ignore,
) -> Answer:
    """Search the PDFs, the tables or both, check the evidence, and return a cited answer.

    Reports "searching", "querying" (only for tables), then "checking".
    """
    on_progress("searching", 0, 1)
    history = history[-config.HISTORY_TURNS :]
    text = search_text(question, history)
    hits = search(index, text) if index else []
    if not is_relevant(hits):
        hits = []

    def query() -> Result | None:
        on_progress("querying", 0, 1)
        # Earlier questions can mislead a small model, so they are only included when this one refers back to them.
        earlier = history if text != question else []
        return search_tables(provider, question, database, tables, earlier)

    def answer(hits: list[Hit], result: Result | None) -> Answer:
        if not hits and not result:
            return NOT_FOUND
        on_progress("checking", 0, 1)
        return _write_answer(provider, question, hits, result, history)

    if tables and (not hits or is_about_tables(text, tables)):
        return answer(hits, query())
    found = answer(hits, None)
    if tables and not found.found:  # the PDFs only looked relevant, so try the tables too
        return answer([], query())
    return found


def _write_answer(
    provider: Provider, question: str, hits: list[Hit], result: Result | None, history: list[tuple[str, str]]
) -> Answer:
    if result and not (history and FOLLOW_UP.search(question)):
        history = []
    reply = answer_from_evidence(provider, question, hits, history, result)
    if not reply.answerable:
        return NOT_FOUND
    sources: list[Source | TableSource] = []
    for number, n in enumerate(reply.sources, start=1):
        if n <= len(hits):
            chunk = hits[n - 1].chunk
            sources.append(Source(number, chunk.file_name, chunk.page, excerpt(chunk.text, reply.answer)))
        else:
            places = [Place(table.title, table.file_name, table.sheet_number) for table in result.tables]
            sources.append(TableSource(number, places, result.sql, result.columns, result.rows, result.more))
    text = renumber(reply.answer, reply.sources)
    return Answer(group_digits(text, result) if result else text, found=True, sources=sources)
