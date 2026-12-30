"""All settings in one place, so nothing is hardcoded in the other modules."""

import os
from pathlib import Path

from dotenv import dotenv_values

ENV_FILE = Path(__file__).parent.parent / ".env"

APP_NAME = "DocuSeek"

# Cloud LLM. With a RAPIDROUTER_API_KEY in .env, Claude Haiku answers through RapidRouter (paid). Without it, Gemini does (free).
CLOUD_KEYS = ("RAPIDROUTER_API_KEY", "GEMINI_API_KEY")
RAPIDROUTER_URL = "https://rapidrouter.ai/api/v1"
RAPIDROUTER_MODEL = "anthropic/claude-haiku-5-5"
RAPIDROUTER_EFFORT = "low"  # how much the model thinks before it answers
RAPIDROUTER_MAX_TOKENS = 4096  # thinking and reply together, which also limits what one request can cost
RAPIDROUTER_TIMEOUT_SECONDS = 25

# Gemini
# Tried in this order. On 29 and 30 December 2026 the free 3.8 Flash only gave errors and timeouts, while Flash-Lite
# answered in seconds, so Flash-Lite comes first. Each model has its own free limit.
GEMINI_MODELS = ("gemini-3.5-flash-lite", "gemini-3.8-flash")
GEMINI_THINKING_LEVEL = "low"
GEMINI_TIMEOUT_SECONDS = 12  # per model
GEMINI_PAUSE_SECONDS = 300  # how long a model that timed out is skipped, so the wait above isn't repeated
GEMINI_SHORT_PAUSE_SECONDS = 20  # after a quick error such as "overloaded", which often passes soon

# Private LLM, on this laptop. The first request also loads the model, which can take over a minute.
OLLAMA_URL = "http://127.0.0.1:11434"
OLLAMA_START_SECONDS = 15  # if Ollama isn't running, the app starts it and waits this long
OLLAMA_MODEL = "qwen3.5:4b-q4_K_M"
OLLAMA_NUM_CTX = 8192  # tokens the model can read and write in one request
OLLAMA_MAX_TOKENS = 1024  # longest reply
OLLAMA_KEEP_ALIVE = "30m"  # how long the model stays loaded after a question
OLLAMA_TIMEOUT_SECONDS = 300

# Search models. They run on the CPU, which leaves the graphics memory to the private LLM.
EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
# The bge authors recommend this prefix on questions (not on document text).
EMBEDDING_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
EMBEDDING_BATCH = 8  # chunks per step, so progress is reported often
RERANKER_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"

# Chunking, in embedding-model tokens. The reranker reads at most 512 tokens
# for question + chunk together, so chunks must stay well below that.
CHUNK_TOKENS = 350
CHUNK_OVERLAP_TOKENS = 50

# Retrieval
CANDIDATES = 20  # merged FAISS + BM25 results sent to the reranker
TOP_K = 5  # chunks sent to the LLM
TOP_K_RETRY = 3  # for a second look when the answer wasn't found: fewer passages distract a small model less
TOP_K_UNSURE = 8  # when even the best chunk scores below RERANK_UNSURE
TOP_K_LIST = 12  # at most, for "list every..." questions, which also read the pages between the best ones
USE_RERANKER = True  # evaluation/run.py turns it off to measure what the reranker adds
RRF_K = 60  # standard constant for reciprocal rank fusion

# The reranker gives raw scores, not 0-1. Below this, passages probably don't fit, so tables are tried first.
# Vague but fair questions can score this low too, so a low score never means "not in the documents":
# the LLM evidence check decides that.
RERANK_THRESHOLD = -10.0
# Below this, the reranker is guessing (it is weak on lists and tables of contents), so its order is mixed with the first one.
RERANK_UNSURE = 0.0
OVERVIEW_PASSAGES = 8  # for questions about a whole file, such as "What is this document about?"

# Chat
HISTORY_TURNS = 3  # earlier question/answer pairs shown to the LLM

# Tables
SQL_MAX_ROWS = 50  # rows of a result shown to the LLM and the user
SQL_TIMEOUT_SECONDS = 10
SQL_MEMORY_LIMIT = "1GB"
TABLE_PROMPT_CHARS = 10_000  # room for table descriptions, so they fit in OLLAMA_NUM_CTX

# Web search
WEB_SITES = ("google", "mojeek", "yandex", "duckduckgo", "brave")  # tried in this order; on 30 December 2026 only the first three answered
WEB_RESULTS = 6
WEB_SITE_TIMEOUT_SECONDS = 6  # per search site
WEB_TIMEOUT_SECONDS = 15  # for the whole search
WEB_PREVIEW_CHARS = 1800  # long enough for a Wikipedia introduction, which holds the main facts
WEB_PAGES = 3  # pages to open
WEB_PAGE_TIMEOUT_SECONDS = 4
WEB_PAGE_WORDS = 2000  # how far to read each page

# Uploads
MAX_FILE_MB = 50

# Sessions, kept in memory so that refreshing the page doesn't lose anything
MAX_SESSIONS = 10
SESSION_HOURS = 12  # without use

# Document viewer
VIEWER_ROWS = 200  # table rows sent at a time
VIEWER_PAGE_WIDTH = 1400  # pixels, sharp enough to zoom in


def get_key(name: str) -> str | None:
    """Return an API key from the environment or .env, or None if it is empty."""
    # .env is read every time, so a key added while the app is running works after a page refresh.
    return (os.getenv(name) or dotenv_values(ENV_FILE).get(name) or "").strip() or None
