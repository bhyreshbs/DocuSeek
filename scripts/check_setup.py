"""Check that DocuSeek is ready to run. Prints pass or fail, and never prints a key."""

import importlib
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from docuseek import config  # noqa: E402
from docuseek.llm import CLOUD, PRIVATE, LLMError, ask_text, cloud_service, get_provider  # noqa: E402

PACKAGES = ["streamlit", "google.genai", "httpx", "pymupdf", "torch", "sentence_transformers", "faiss",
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


def check_llm(mode: str) -> None:
    """Send one tiny request. For Ollama this also loads the model, which can take over a minute."""
    provider = get_provider(mode)
    try:
        provider.check()
        ask_text(provider, "Be brief.", "Reply with: ok")
    except LLMError as error:  # these messages are written by us and never contain a key
        raise CheckFailed(str(error)) from error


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
            pool.submit(run, f"{cloud_service().name} (Cloud mode)", lambda: check_llm(CLOUD)),
            pool.submit(run, "Ollama (Private mode)", lambda: check_llm(PRIVATE)),
        ]
        results += [job.result() for job in jobs]
    print(f"\n{sum(results)} of {len(results)} checks passed")
    sys.exit(0 if all(results) else 1)
