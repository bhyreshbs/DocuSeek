"""Take a question from start to finish: choose PDFs, tables or both, check the evidence, and search the web if they have no answer or the user asks for it."""

import re
from dataclasses import dataclass, field, replace

from docuseek import config
from docuseek.answering import answer_from_evidence, answer_from_web, excerpt, group_digits, renumber
from docuseek.indexing import DocumentIndex
from docuseek.llm import Provider
from docuseek.overview import is_about_files, is_overview, named_files, pick_passages, tables_query, without_names
from docuseek.progress import OnProgress, ignore
from docuseek.retrieval import Hit, search
from docuseek.table_search import is_about_tables, search_tables, split_question
from docuseek.tables import Database, Result, Table
from docuseek.web_request import split_web_request
from docuseek.web_search import WebSearchError, search_web

FOLLOW_UP = re.compile(r"^(and|but|so|also|what about|how about|why)\b|\b(it|its|they|them|their|that|those|this|these|one|ones|same|he|she|his|her|him|there|instead)\b", re.I)

# The answer can run over several pages, so the pages between the best ones are read too
LIST = re.compile(r"\b(list|every|all)\b", re.I)

EXCERPT_CHARS = 400  # text from web pages doesn't always have full stops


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
class WebSource:
    """A web page, with the part of it that supports the answer."""

    number: int
    title: str
    url: str
    site: str
    excerpt: tuple[str, str, str]
    kind: str = "web"


@dataclass(frozen=True)
class Answer:
    text: str
    found: bool
    sources: list[Source | TableSource | WebSource] = field(default_factory=list)

    def for_history(self) -> str:
        """The text plus any SQL, so that a follow-up like "and the lowest?" can build on the last query."""
        queries = [source.sql for source in self.sources if isinstance(source, TableSource)]
        return "\n".join([self.text, *(f"(SQL used: {sql})" for sql in queries)])


NOT_FOUND = Answer("I couldn't find the answer in your documents.", found=False)
NOT_ON_WEB = Answer("I couldn't find the answer in your documents or on the web.", found=False)
ONLY_WIKIPEDIA = Answer("I couldn't find the answer in your documents or on Wikipedia. Other search sites are blocking the app right now, so try again in a few minutes.", found=False)


def search_text(question: str, history: list[tuple[str, str]]) -> str:
    """Add the previous question to a follow-up like "and for part-time staff?".

    On its own a follow-up has too few useful words to search with. This rule avoids an extra LLM call.
    """
    if history and FOLLOW_UP.search(question):
        return f"{history[-1][0]} {question}"
    return question


def is_relevant(hits: list[Hit]) -> bool:
    """False when even the best chunk probably doesn't fit, so tables are worth trying first."""
    return bool(hits) and max(hit.score for hit in hits) >= config.RERANK_THRESHOLD


def answer_question(
    provider: Provider,
    question: str,
    index: DocumentIndex | None,
    database: Database,
    tables: list[Table],
    history: list[tuple[str, str]],
    on_progress: OnProgress = ignore,
) -> Answer:
    """Answer from the documents, or from the web if they don't have the answer or the user asks for it. Every answer has sources.

    Reports "searching", "querying" (only for tables), "checking", then "web" (only if it is needed).
    """
    history = history[-config.HISTORY_TURNS :]
    text = search_text(question, history)
    names = list(dict.fromkeys([*(chunk.file_name for chunk in (index.chunks if index else [])), *(table.file_name for table in tables)]))
    if request := split_web_request(question, names, history[-1][0] if history else ""):
        for_web, rest = request
        halves = [answer_question(provider, rest, index, database, tables, history, on_progress)] if rest else []
        halves.append(_answer_from_web(provider, for_web, search_text(for_web, history), history, on_progress, requested=True))
        return _join(halves, [half.text for half in halves])
    if is_overview(question, names, follow_up=bool(history)):
        return _describe_files(provider, question, names, index, database, tables, on_progress)
    found = _answer_from_documents(provider, question, without_names(text, names), index, database, tables, history, on_progress)
    if is_about_files(question, names):
        return found  # the web knows nothing about the user's files
    return found if found.found else _answer_from_web(provider, question, text, history, on_progress)


def _answer_from_documents(
    provider: Provider,
    question: str,
    text: str,
    index: DocumentIndex | None,
    database: Database,
    tables: list[Table],
    history: list[tuple[str, str]],
    on_progress: OnProgress,
) -> Answer:
    """Search the PDFs, the tables or both, and check the evidence."""
    on_progress("searching", 0, 1)
    hits = search(index, text, is_list=bool(LIST.search(question))) if index else []
    relevant = is_relevant(hits)

    def query() -> Result | None:
        on_progress("querying", 0, 1)
        # Earlier questions can mislead a small model, so they are only included when this one refers back to them.
        earlier = history if history and FOLLOW_UP.search(question) else []
        return search_tables(provider, question, database, tables, earlier)

    def answer(hits: list[Hit], result: Result | None) -> Answer:
        if not hits and not result:
            return NOT_FOUND
        on_progress("checking", 0, 1)
        found = _write_answer(provider, question, hits, result, history)
        if not found.found and len(hits) > config.TOP_K_RETRY:
            hits = sorted(hits, key=lambda hit: hit.score, reverse=True)[: config.TOP_K_RETRY]
            found = _write_answer(provider, question, hits, result, history)
        if found.found and index and LIST.search(question) and _is_partly_read(found, hits, index):
            return replace(found, text=f"{found.text} (I read the {len(hits)} best passages, not the whole file, so check that nothing is missing.)")
        return found

    if tables and (not relevant or is_about_tables(text, tables)):
        result = query()
        if result and history and FOLLOW_UP.search(question) and "(SQL used:" in history[-1][1]:
            hits = []  # "And in Europe?" after a table answer is about the table, so passages only distract
        found = answer(hits if relevant or not result else [], result)
        for_pdf, for_table = split_question(question, tables)
        if result and hits and not found.found and for_pdf != for_table:  # too much at once, so answer each half on its own
            on_progress("checking", 0, 1)
            halves = [_write_answer(provider, for_pdf, search(index, for_pdf), None, []), _write_answer(provider, for_table, [], result, [])]
            if not any(half.found for half in halves):
                return NOT_FOUND
            return _join(halves, [f'I couldn\'t find this part in your documents: "{part.strip(" ?")}".' for part in (for_pdf, for_table)])
        if result and hits and not found.found:  # passages that don't fit can hide a good table result
            return answer([], result)
        return found
    found = answer(hits, None)
    if tables and not found.found:  # the PDFs only looked relevant, so try the tables too
        return answer([], query())
    return found


def _join(halves: list[Answer], not_found: list[str]) -> Answer:
    """Put answers into one and number their sources again. not_found has the text to show for each one that wasn't found."""
    texts, sources = [], []
    for half, problem in zip(halves, not_found):
        if not half.found:
            texts.append(problem)
            continue
        shift = len(sources)
        text = re.sub(r"\[(\d+)\]", lambda match: f"[{int(match[1]) + shift}]", half.text)
        texts.append(text if text.endswith((".", "!", "?")) else f"{text}.")
        sources += [replace(source, number=source.number + shift) for source in half.sources]
    return Answer(" ".join(texts), found=any(half.found for half in halves), sources=sources)


def _is_partly_read(answer: Answer, hits: list[Hit], index: DocumentIndex) -> bool:
    """True if a cited file has passages that the LLM didn't see."""
    cited = {source.file_name for source in answer.sources if isinstance(source, Source)}
    return sum(chunk.file_name in cited for chunk in index.chunks) > sum(hit.chunk.file_name in cited for hit in hits)


def _describe_files(
    provider: Provider,
    question: str,
    names: list[str],
    index: DocumentIndex | None,
    database: Database,
    tables: list[Table],
    on_progress: OnProgress,
) -> Answer:
    """Say what the files are about: the ones that the question names, or else all of them."""
    on_progress("searching", 0, 1)
    wanted = named_files(question, names) or names
    chunks = [chunk for chunk in index.chunks if chunk.file_name in wanted] if index else []
    hits = pick_passages(chunks, search(index, without_names(question, names)) if chunks else [])
    tables = [table for table in tables if table.file_name in wanted]
    result = None
    if tables:
        on_progress("querying", 0, 1)
        result = database.query(tables_query(tables), tables)
    on_progress("checking", 0, 1)
    return _write_answer(provider, question, hits, result, [], overview=True)


def _write_answer(
    provider: Provider,
    question: str,
    hits: list[Hit],
    result: Result | None,
    history: list[tuple[str, str]],
    overview: bool = False,
) -> Answer:
    if result and not (history and FOLLOW_UP.search(question)):
        history = []
    reply = answer_from_evidence(provider, question, hits, history, result, overview)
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


def _answer_from_web(
    provider: Provider, question: str, text: str, history: list[tuple[str, str]], on_progress: OnProgress, requested: bool = False
) -> Answer:
    """Search the web. If that fails, say so: the LLM is never asked to answer from memory.

    requested means that the user asked for a web search, so the documents weren't searched for this.
    """
    on_progress("web", 0, 1)
    try:
        results = search_web(text)
    except WebSearchError as error:
        problem = "I couldn't search the web." if requested else f"{NOT_FOUND.text} I tried the web too, but that didn't work."
        return Answer(f"{problem} {error}", found=False)
    on_progress("web", 1, 1)  # also stops here if the user pressed Stop during the search
    reply = answer_from_web(provider, question, results, history if text != question else [])
    if not reply.answerable:
        missing = ONLY_WIKIPEDIA if all(result.site == "en.wikipedia.org" for result in results) else NOT_ON_WEB
        return replace(missing, text=missing.text.replace("in your documents or ", "")) if requested else missing
    sources = [
        WebSource(number, result.title, result.url, result.site, tuple(part[:EXCERPT_CHARS] for part in excerpt(result.text, reply.answer)))
        for number, result in enumerate((results[n - 1] for n in reply.sources), start=1)
    ]
    return Answer(renumber(reply.answer, reply.sources), found=True, sources=sources)
