"""Questions about a file as a whole, such as "What is this document about?".

Search can't answer these: no passage says "this document is about ...". So instead of the best matches,
the LLM gets passages from the whole file, and for tables a list of their columns.
"""

import re
from pathlib import PurePath

from docuseek import config
from docuseek.indexing import Chunk
from docuseek.retrieval import Hit
from docuseek.tables import Table

FILE = re.compile(r"\b(this|the|my|our|these|those|each|uploaded|attached)\s+(\w+\s+)?(documents?|docs?|files?|pdfs?|spreadsheets?|workbooks?|csv|excel)\b", re.I)
# Words for a kind of document. "the Biology syllabus" can only mean a file that the user added.
KIND = re.compile(r"\b(this|the|my|our)\s+(\w+\s+)?(handbook|manual|syllabus|report|contract|resume|cv|invoice|thesis|slides|presentation|brochure)\b", re.I)
ASKS_ABOUT = re.compile(r"\bwhat\b.*\b(about|covers?|contains?|says?)\W*$|\bwhat('s| is| are)( there)? (in|inside)\b", re.I)
SUMMARY = re.compile(r"\b(summar(y|i[sz]e|i[sz]ation)|overview|gist|(main|key) (points?|topics?|ideas?)|tl;?dr|describe|explain)\b", re.I)
# "What is it about?" or only "Summarise": nothing else is named, so it must mean the files
NOTHING_NAMED = re.compile(r"^\W*(please |can you |could you |give me |tell me |write )*(what('s| is| are) (this|it|these|they) about|(a |an )?(short |brief |quick )?(summar(y|i[sz]e)|overview|gist|tl;?dr)( (of )?(this|it|these|them))?)( please)?\W*$", re.I)


def _plain(text: str) -> str:
    return f" {' '.join(re.findall(r'[^\W_]+', text.lower()))} "


def named_files(question: str, names: list[str]) -> list[str]:
    """Return the files that the question names, with or without the ending.

    One word of the name is enough after "the", "this", "my" or "our": "the handbook" means bluepeak_handbook.pdf.
    """
    asked = _plain(question)
    stems = {name: _plain(PurePath(name).stem) for name in names}
    pointed = set(re.findall(r"\b(?:the|this|my|our) ([a-z]{4,})\b", asked)) | {match[3].lower() for match in KIND.finditer(question)}
    return [name for name in names
            if _plain(name) in asked or (len(stems[name].split()) > 1 and stems[name] in asked) or pointed & set(stems[name].split())]


def is_about_files(question: str, names: list[str]) -> bool:
    """True if the question points at the user's own files, so the web can't know the answer."""
    return bool(FILE.search(question) or KIND.search(question) or named_files(question, names))


def is_overview(question: str, names: list[str], follow_up: bool) -> bool:
    """True if the question is about a whole file. In a follow-up, "summarise it" means the last answer instead."""
    if NOTHING_NAMED.search(question):
        return not follow_up
    return bool(ASKS_ABOUT.search(question) or SUMMARY.search(question)) and is_about_files(question, names)


def without_names(question: str, names: list[str]) -> str:
    """Replace file names, which only confuse the search, because they aren't in the text of the passages."""
    for name in sorted(names, key=len, reverse=True):
        question = re.sub(re.escape(name), "the document", question, flags=re.I)
    return question


def pick_passages(chunks: list[Chunk], best: list[Hit]) -> list[Hit]:
    """Choose passages from the start to the end of every file, plus the best matches for the question."""
    files: dict[str, list[Chunk]] = {}
    for chunk in chunks:
        files.setdefault(chunk.file_name, []).append(chunk)
    share = max(1, config.OVERVIEW_PASSAGES // (len(files) or 1))
    chosen: list[Chunk] = []
    for own in list(files.values())[: config.OVERVIEW_PASSAGES]:
        count = min(share, len(own))
        matches = [hit.chunk for hit in best if hit.chunk in own][: count // 4]
        spread = [own[i * len(own) // count] for i in range(count)]  # always includes the first one
        wanted = list(dict.fromkeys([spread[0], *matches, *spread[1:]]))[:count]
        chosen += sorted(wanted, key=own.index)
    return [Hit(chunk, 0.0) for chunk in chosen]


def tables_query(tables: list[Table]) -> str:
    """Write a query that lists the tables with their size and columns."""

    def text(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    return " UNION ALL ".join(
        f"SELECT {text(table.title)} AS table_title, COUNT(*) AS row_count, "
        f"{text(', '.join(column.label for column in table.columns)[:600])} AS column_names FROM {table.name}"
        for table in tables[:10]
    )
