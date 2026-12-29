"""Web search with ddgs, used when the documents have no answer. (Build step 3)"""

from dataclasses import dataclass


@dataclass(frozen=True)
class WebResult:
    title: str
    url: str
    snippet: str


def search_web(query: str) -> list[WebResult]:
    """Return the top web results, or raise an error if the search fails."""
    raise NotImplementedError("Build step 3")
