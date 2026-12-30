"""Ask questions with known answers, then report how many are right and how long they take.

    python evaluation/run.py private --out results.json
    python evaluation/run.py private --no-rerank --out results.json
    python evaluation/run.py cloud --out results.json

All files are loaded together, as a real user would do. The marks come from simple text rules in the
question file, so read the answers too: a rule can miss a wrong sentence around a right number.
"""

import argparse
import json
import re
import sys
import time
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from docuseek import config, router  # noqa: E402
from docuseek.llm import CLOUD, PRIVATE, GeminiProvider, LLMError, get_provider  # noqa: E402
from docuseek.pipeline import Workspace  # noqa: E402
from docuseek.router import Answer, TableSource, WebSource  # noqa: E402
from docuseek.web_search import WebResult, search_web  # noqa: E402

FOLDERS = [ROOT / "sample_data", ROOT / "evaluation" / "data"]
GEMINI_WAIT_SECONDS = 12  # between questions, because free requests are limited per minute


class Recorder:
    """Passes every request on to the real provider, and notes how many there were and which model answered."""

    def __init__(self, provider) -> None:
        self.mode, self._provider = provider.mode, provider
        self.calls, self.models = 0, []
        if isinstance(provider, GeminiProvider):  # it can answer with either of two models
            ask = provider._ask

            def noted(client, model, *rest):
                text = ask(client, model, *rest)
                self.models.append(model)
                return text

            provider._ask = noted

    def generate(self, system: str, prompt: str, schema: dict | None = None) -> str:
        self.calls += 1
        text = self._provider.generate(system, prompt, schema)
        if not isinstance(self._provider, GeminiProvider):
            self.models.append(config.OLLAMA_MODEL if self.mode == PRIVATE else config.RAPIDROUTER_MODEL)
        return text


def keep_searches(path: Path) -> None:
    """Search the web once per question and reuse the result, so every setup sees the same pages and no site is asked too often."""
    saved = json.loads(path.read_text("utf-8")) if path.exists() else {}

    def search(question: str) -> list[WebResult]:
        if question not in saved:
            saved[question] = [vars(result) for result in search_web(question)]
            path.write_text(json.dumps(saved), "utf-8")
        return [WebResult(**result) for result in saved[question]]

    router.search_web = search


def places(answer: Answer) -> list[str]:
    """The files, pages and sites that an answer cites."""
    found = []
    for source in answer.sources:
        if isinstance(source, WebSource):
            found.append(f"web: {source.site}")
        elif isinstance(source, TableSource):
            found += [place.title for place in source.places]
        else:
            found.append(f"{source.file_name} p{source.page}")
    return found


def mark(item: dict, answer: Answer) -> list[str]:
    """Return what is wrong with an answer. An empty list means it is right."""
    if not item.get("found", True):
        return ["answered, but the documents don't say this"] if answer.found else []
    if not answer.found:
        return ["not found"]
    text = re.sub(r"(?<=\d),(?=\d{3})", "", answer.text)  # 430,914 and 430914 are the same number
    text = re.sub(r"\s*\[\d+\]", "", text)
    problems = [f"missing: {rule}" for rule in item.get("must", []) if not re.search(rule, text, re.I)]
    problems += [f"should not say: {rule}" for rule in item.get("must_not", []) if re.search(rule, text, re.I)]
    wanted = f"{item['source']} p{item['page']}" if "page" in item else item["source"]
    if not any(place == wanted or ("page" not in item and place.startswith(wanted)) for place in places(answer)):
        problems.append(f"does not cite {wanted}")
    return problems


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=["private", "cloud"])
    parser.add_argument("--no-rerank", action="store_true")
    parser.add_argument("--questions", type=Path, default=ROOT / "evaluation" / "questions.json")
    parser.add_argument("--only", nargs="*", help="IDs of the questions to ask")
    parser.add_argument("--out", type=Path, required=True, help="where to write the answers")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    config.USE_RERANKER = not args.no_rerank
    keep_searches(args.out.parent / "web_searches.json")
    workspace, names = Workspace(), set()
    for path in sorted(path for folder in FOLDERS for path in folder.iterdir()):
        start = time.perf_counter()
        workspace.add(path.read_bytes(), path.name)
        names.add(path.name)
        print(f"Added {path.name} in {time.perf_counter() - start:.1f} s")

    provider = get_provider(CLOUD if args.mode == "cloud" else PRIVATE)
    provider.check()
    if args.mode == "private":
        provider.load()
    # The search models load on first use, which would make the first question look slow
    from docuseek.indexing import get_embedder
    from docuseek.retrieval import get_reranker
    get_embedder().encode(["warm up"])
    get_reranker().predict([("warm", "up")])

    items = json.loads(args.questions.read_text("utf-8"))
    turns, report = {}, []
    for item in items:
        if args.only and item["id"] not in args.only and not any(i.get("follows") == item["id"] and i["id"] in args.only for i in items):
            continue
        if item.get("source", "").endswith((".pdf", ".csv", ".xlsx")) and item["source"] not in names:
            print(f"SKIP  {item['id']}: {item['source']} is missing")
            continue
        history = [turns[item["follows"]]] if item.get("follows") in turns else []
        recorder, start = Recorder(provider), time.perf_counter()
        try:
            answer = workspace.ask(recorder, item["question"], history)
            turns[item["id"]] = (item["question"], answer.for_history())
            problems, text, error = mark(item, answer), answer.text, False
        except LLMError as problem:
            answer, problems, text, error = None, [str(problem)], "", True
        seconds = time.perf_counter() - start
        report.append({
            "id": item["id"], "type": item["type"], "question": item["question"], "expected": item["expected"],
            "answer": text, "right": not problems, "error": error, "problems": problems, "seconds": round(seconds, 1),
            "calls": recorder.calls, "models": sorted(set(recorder.models)), "cites": places(answer) if answer else [],
            "sql": [source.sql for source in answer.sources if isinstance(source, TableSource)] if answer else [],
        })
        row = report[-1]
        print(f"{'ERROR' if error else 'ok   ' if row['right'] else 'WRONG'} {seconds:5.1f} s  {item['id']}: {text or problems}\n"
              f"               {row['cites']} {row['models']} {'' if row['right'] else problems}", flush=True)
        args.out.write_text(json.dumps(report, indent=1, ensure_ascii=False), "utf-8")
        if isinstance(provider, GeminiProvider):
            time.sleep(GEMINI_WAIT_SECONDS)

    answered = [row for row in report if not row["error"]]
    print(f"\n{sum(row['right'] for row in answered)} of {len(answered)} right, {len(report) - len(answered)} without an answer from the model")
    if answered:
        times = [row["seconds"] for row in answered]
        print(f"Time per question: median {median(times):.1f} s, slowest {max(times):.1f} s")
    if spent := getattr(provider, "spent", 0):
        print(f"Cost: ${spent:.4f}")


if __name__ == "__main__":
    main()
