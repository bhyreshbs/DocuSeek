"""Web search, used when the documents don't have the answer or the user asks for it. Only the question goes online, never document text.

1. ddgs asks several public search sites. It needs no key, but the sites can block it at any time.
2. If that fails, Wikipedia's official search is the backup. It is free and made for apps.
3. The top pages are opened, because previews often leave out the detail the user asked for.
"""

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, replace
from urllib.parse import urlsplit

import httpx
from ddgs import DDGS

from docuseek import config
from docuseek.retrieval import get_reranker

WIKIPEDIA = "https://en.wikipedia.org/w/api.php"
FOOTNOTE = re.compile(r"\^?\{?\[(\d+|[a-z]|note \d+|citation needed)\]\}?", re.I)  # would look like our own [1]

_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="web")


class WebSearchError(Exception):
    """The search didn't work. The message is written for the user."""


@dataclass(frozen=True)
class WebResult:
    title: str
    url: str
    site: str  # such as wikipedia.org
    text: str  # the preview, then the best parts of the page


def search_web(question: str) -> list[WebResult]:
    """Return the top web pages with the text that fits the question best, or raise WebSearchError."""
    for search in (_search_sites, _search_wikipedia):
        try:
            # The sites are tried one after another, so the whole search needs its own time limit.
            found = _pool.submit(search, question).result(config.WEB_TIMEOUT_SECONDS)
        except Exception as error:  # blocked, offline or too slow: ddgs reports these in many different ways
            logging.warning("%s failed: %s", search.__name__, type(error).__name__)
            continue
        if results := [result for result in map(_clean, found) if result]:
            return _add_page_text(question, results)
    raise WebSearchError("The search sites may be blocking the app or be offline. Check your internet connection, or try again in a few minutes.")


def _search_sites(question: str) -> list[dict]:
    """Ask one site at a time until one has results. Left to choose, ddgs mixes in sites that block it,
    and can stop at the first failure while a working site is still answering."""
    problem = None
    for site in config.WEB_SITES:
        try:
            if found := DDGS(timeout=config.WEB_SITE_TIMEOUT_SECONDS).text(question, max_results=config.WEB_RESULTS, backend=site):
                return found
        except Exception as error:  # ddgs also raises an error when a site has no results
            problem = error
    raise problem or WebSearchError("No results.")


def _search_wikipedia(question: str) -> list[dict]:
    """Return the best articles with their introductions."""
    params = {
        "action": "query", "format": "json", "formatversion": 2, "generator": "search", "gsrsearch": question[:300],
        "gsrlimit": 4, "prop": "extracts|info", "exintro": 1, "explaintext": 1, "exlimit": 4, "inprop": "url",
    }
    for attempt in range(2):  # it is sometimes too busy and sends an empty reply
        time.sleep(attempt)
        reply = httpx.get(WIKIPEDIA, params=params, headers={"User-Agent": "rag-demo/1.0"}, timeout=config.WEB_SITE_TIMEOUT_SECONDS)
        if pages := reply.raise_for_status().json().get("query", {}).get("pages", []):
            break
    pages.sort(key=lambda page: page["index"])
    return [{"title": page["title"], "href": page["fullurl"], "body": page.get("extract", "")} for page in pages]


def _clean(item: dict) -> WebResult | None:
    """Tidy one result. Leaves out results without text, and links that aren't normal web pages."""
    url, text = item.get("href") or "", " ".join(FOOTNOTE.sub("", item.get("body") or "").split())
    try:
        parts = urlsplit(url)
        site = (parts.hostname or "").removeprefix("www.")
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not site or not text:
        return None
    title = " ".join((item.get("title") or "").split())
    if not 0 < len(title) <= 120:  # ddgs sometimes glues the titles of several pages together
        title = site
    return WebResult(title, url, site, text[: config.WEB_PREVIEW_CHARS])


def _add_page_text(question: str, results: list[WebResult]) -> list[WebResult]:
    """Open the top pages and add the two parts of each one that the reranker likes best. Slow pages are skipped."""
    pages = {i: _pool.submit(_read_page, result.url) for i, result in enumerate(results[: config.WEB_PAGES])}
    wait(pages.values(), timeout=config.WEB_PAGE_TIMEOUT_SECONDS)
    parts = [(i, part) for i, page in pages.items() if page.done() for part in _split(page.result())]
    if not parts:
        return results
    scores = get_reranker().predict([(question, part) for _, part in parts])
    best: dict[int, list[str]] = {}
    for _, (i, part) in sorted(zip(scores, parts), key=lambda pair: pair[0], reverse=True):
        if len(chosen := best.setdefault(i, [])) < 2:
            chosen.append(part)
    return [replace(result, text=" ... ".join([result.text, *best.get(i, [])])) for i, result in enumerate(results)]


def _read_page(url: str) -> str:
    try:
        return DDGS(timeout=config.WEB_PAGE_TIMEOUT_SECONDS).extract(url, "text_plain")["content"]
    except Exception:  # many sites refuse apps; the preview is still there
        return ""


def _split(text: str) -> list[str]:
    """Cut a page into parts of about 120 words, and drop pages that aren't text, such as PDFs."""
    if text.startswith("%PDF") or "\0" in text:
        return []
    words = FOOTNOTE.sub("", text).split()[: config.WEB_PAGE_WORDS]
    return [" ".join(words[i : i + 120]) for i in range(0, len(words), 100)]
