"""Check that DocuSeek is ready to run. Prints pass or fail, and never prints a key."""

import importlib
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from docuseek import config  # noqa: E402

PACKAGES = ["streamlit", "google.genai", "groq", "pymupdf", "torch", "sentence_transformers", "faiss",
            "rank_bm25", "numpy", "duckdb", "pandas", "openpyxl", "ddgs", "dotenv", "pytest"]


class CheckFailed(Exception):
    """A failure with a message that is safe to print."""


def check_imports() -> None:
    for name in PACKAGES:
        importlib.import_module(name)


def check_models() -> None:
    from sentence_transformers import CrossEncoder, SentenceTransformer

    SentenceTransformer(config.EMBEDDING_MODEL, device="cpu").encode("hello")
    CrossEncoder(config.RERANKER_MODEL, device="cpu").predict([("hello", "world")])


def check_duckdb() -> None:
    import duckdb

    if duckdb.sql("SELECT 40 + 2").fetchall() != [(42,)]:
        raise CheckFailed("wrong result")


def check_web() -> None:
    from ddgs import DDGS

    if not DDGS(timeout=15).text("Python programming language", max_results=1):
        raise CheckFailed("no results")


def require_key(name: str) -> str:
    key = config.get_key(name)
    if not key:
        raise CheckFailed(f"{name} is empty: add it to .env")
    return key


def check_gemini() -> None:
    from google import genai
    from google.genai import types

    options = types.HttpOptions(timeout=30_000)
    client = genai.Client(api_key=require_key("GEMINI_API_KEY"), http_options=options)
    client.models.generate_content(model=config.GEMINI_MODEL, contents="Reply with: ok")


def check_groq() -> None:
    from groq import Groq

    client = Groq(api_key=require_key("GROQ_API_KEY"), timeout=30, max_retries=0)
    client.chat.completions.create(
        model=config.GROQ_MODEL, messages=[{"role": "user", "content": "Reply with: ok"}], max_completion_tokens=50
    )


def run(name: str, check) -> bool:
    try:
        check()
    except CheckFailed as error:
        result = f"FAIL  {name}: {error}"
    except Exception as error:  # API errors can echo the request, so show only the type and status
        status = getattr(error, "code", None) or getattr(error, "status_code", None) or ""
        result = f"FAIL  {name}: {type(error).__name__} {status}".rstrip()
    else:
        result = f"PASS  {name}"
    print(result, flush=True)
    return result.startswith("PASS")


if __name__ == "__main__":
    results = [run("Packages import", check_imports)]
    # The network checks wait on other servers, so they run beside the model check.
    with ThreadPoolExecutor() as pool:
        jobs = [
            pool.submit(run, "Embedding and reranker models", check_models),
            pool.submit(run, "DuckDB query", check_duckdb),
            pool.submit(run, "Web search", check_web),
            pool.submit(run, "Gemini key", check_gemini),
            pool.submit(run, "Groq key", check_groq),
        ]
        results += [job.result() for job in jobs]
    print(f"\n{sum(results)} of {len(results)} checks passed")
    sys.exit(0 if all(results) else 1)
