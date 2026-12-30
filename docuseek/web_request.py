"""Notice when the user asks for a web search, as in "What is this file about, and search online for Venom Tech".

Without such a request, the web is only used when the documents don't have the answer (see router.py).
"""

import re

from docuseek.overview import is_about_files

ONLINE = r"(?:(?:in|on|from|through|via|using)\s+)?(?:online|(?:the\s+)?(?:web|internet|google))"
REQUEST = re.compile(
    rf"""\b(?:
        (?:search|look|check|browse|find)(?:\s+(?:it|this|that|them|him|her))?(?:\s+up)?\s+{ONLINE}(?=\W*$|\s+(?:for|about|to|and|please|who|what|when|where|which|how)\b)
        | google\s+(?:it|this|that|for|about)
        | (?:(?:do|run|make|use)\s+)?(?:an?\s+|the\s+)?(?:web|internet|online|google)\s+search(?=\W*$|\s+(?:for|about|on)\b)
    )""", re.I | re.X)
# "look up Venom Tech online". After "find" or "check", "online" could be a word in the data ("find the units sold online"), so the web must be named.
REQUEST_AROUND = re.compile(
    r"\b(?:(?:search(?:\s+for)?|look\s+up)\s+(?P<a>\S.*?)\s+(?:online|(?:in|on)\s+(?:the\s+)?(?:web|internet|google|online))"
    r"|(?:find|check|get)\s+(?P<b>\S.*?)\s+(?:on|from)\s+(?:the\s+)?(?:web|internet|google))\W*$", re.I)
REFUSED = re.compile(r"\b(?:don'?t|do\s+not|never|without|not)\s+(?:\w+\s+)?(?:search|look|check|browse|find|google|us)", re.I)
CLAUSE = re.compile(r"[?!.,;]+(?:\s+|$)|\s+and\s+(?=(?:also|then|please|search|look|check|browse|find|google|do|get|who|what|when|where|which|how|why|is|are|does)\b)", re.I)
FILLER = re.compile(r"^(?:\W|\b(?:and|also|then|please|can you|could you|for|about|to|find|tell me)\b)+", re.I)


def _names(text: str) -> set[str]:
    """The words that say what a text is about."""
    return set(re.findall(r"[^\W_]{4,}", text.lower())) - {"what", "when", "where", "which", "does", "about", "tell", "details", "information"}


def _topic(clause: str) -> str | None:
    """Return what a clause wants from the web, which can be empty ("search online"), or None if it doesn't ask for the web."""
    if around := REQUEST_AROUND.search(clause):
        return FILLER.sub("", around["a"] or around["b"])
    if REQUEST.search(clause):
        return FILLER.sub("", REQUEST.sub(" ", clause)).strip()
    return None


def split_web_request(question: str, names: list[str], previous: str = "") -> tuple[str, str] | None:
    """Return (the part to search online, the rest of the question), or None if the user didn't ask for the web.

    "Who is Venom Tech? Search online" doesn't say what to search, so it means the part before it, or the previous question.
    Parts about the user's own files are never searched online.
    """
    if REFUSED.search(question):
        return None
    clauses = [clause.strip() for clause in CLAUSE.split(question) if clause.strip()]
    topics = {clause: topic for clause in clauses if (topic := _topic(clause)) is not None}
    if not topics:
        return None
    rest = [clause for clause in clauses if clause not in topics]
    online = [topic for topic in topics.values() if topic and not is_about_files(topic, names)]
    if not any(topics.values()):
        before = rest or [_topic(clause) or clause for clause in CLAUSE.split(previous) if clause.strip()]
        online = [clause for clause in before if not is_about_files(clause, names)][-1:]
        rest = [clause for clause in rest if clause not in online]
    else:  # "who is Venom Tech, search online for details of Venom Tech": both parts want the same thing
        same = [clause for clause in rest if _names(clause) and _names(clause) <= _names(" ".join(online)) and not is_about_files(clause, names)]
        online = same + online if online else []
        rest = [clause for clause in rest if clause not in same]
    return (" and ".join(online), " and ".join(rest)) if online else None
