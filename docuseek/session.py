"""One browser session: it runs the pipeline in the background and describes the screen as plain data.

It knows nothing about Streamlit or HTML. The page sends events in through handle(), and view()
returns everything the page needs to draw itself.
"""

import base64
import logging
import re
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from threading import Lock

from docuseek import config
from docuseek.indexing import get_embedder
from docuseek.llm import CLOUD, PRIVATE, LLMError, WithBackup, get_provider
from docuseek.loaders import DocumentError
from docuseek.pipeline import Document, Workspace
from docuseek.progress import Cancelled
from docuseek.retrieval import get_reranker
from docuseek.router import Answer
from docuseek.table_search import words
from docuseek.viewer import draw_page, find_text

SAMPLE_FOLDER = Path(__file__).parent.parent / "sample_data"
SAMPLE_QUESTIONS = {
    "bluepeak_handbook.pdf": "What is the daily meal allowance?",
    "bluepeak_sales_2025.csv": "Which region had the highest revenue?",
    "bluepeak_staff.xlsx": "What is the average salary in each department?",
}
MAX_SUGGESTIONS = 4
NOT_AMOUNTS = words("id year month day date code number no phone zip price rate age unit")  # adding these up says little
UNEXPECTED = "Something went wrong. Please try again."


@dataclass
class Job:
    """Work running in the background. stages holds the latest (current, total) of each stage reached."""

    id: int
    name: str = ""
    state: str = "running"  # running, done or error
    message: str = ""
    result: str = ""  # the new document's ID
    notice: str = ""  # shown instead of the stage name while the question runs
    stages: dict[str, tuple[int, int]] = field(default_factory=dict)
    cancelled: bool = False

    def report(self, stage: str, current: int, total: int) -> None:
        """The progress callback that is given to the pipeline."""
        if self.cancelled:
            raise Cancelled
        self.stages[stage] = (current, total)


@dataclass(frozen=True)
class Turn:
    id: int
    question: str
    answer: Answer
    mode: str  # the mode the user had picked
    problem: bool = False  # an error or a stopped question, which isn't part of the conversation
    note: str = ""  # says when the backup model answered


def history_for(mode: str, turns: list[Turn]) -> list[tuple[str, str]]:
    """Return the earlier turns this mode may see. Private turns are never sent to the cloud."""
    return [(t.question, t.answer.for_history()) for t in turns if not t.problem and (mode == PRIVATE or t.mode == CLOUD)]


def suggest(document: Document) -> str:
    """Return a question that this document can probably answer, without asking the LLM."""
    if document.name in SAMPLE_QUESTIONS:
        return SAMPLE_QUESTIONS[document.name]
    if not document.tables:
        return f"What is {document.name} about?"
    for table in document.tables:
        groups = [c for c in table.columns if c.repeats and not c.label.endswith("?")]
        amounts = [c for c in table.columns if c.is_number and not words(c.label) & NOT_AMOUNTS]
        if groups and amounts:
            group, amount = (re.sub(r"\s*\(.*?\)|_", lambda m: " " if m[0] == "_" else "", c.label).lower() for c in (groups[0], amounts[-1]))
            return f"Which {group} has the highest total {amount}?"
    return f"How many rows are in {document.name}?"


class Session:
    def __init__(self) -> None:
        self.workspace = Workspace()
        self.mode = CLOUD if config.get_key("GEMINI_API_KEY") else PRIVATE  # without a key, start with Ollama
        self.turns: list[Turn] = []
        self.upload: Job | None = None
        self.question: Job | None = None
        self.last_event = 0
        self.viewer: dict | None = None  # the open document
        self._parts: list[dict] = []  # drawn pages and table rows that the browser hasn't confirmed yet
        self._mode_problem = ""
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="docuseek")
        self._pool.submit(lambda: (get_embedder(), get_reranker()))  # load the models before they are needed
        self._pool.submit(lambda: get_provider(PRIVATE).load())  # also in Cloud mode, where it is the backup; errors show up when it is used
        self._check: Future = self._pool.submit(self._check_mode, self.mode)

    # What the page needs

    def busy(self) -> bool:
        """True while something is running, so the page knows to keep asking for updates."""
        jobs = [job for job in (self.upload, self.question) if job]
        return any(job.state == "running" for job in jobs) or not self._check.done()

    def view(self) -> dict:
        """Describe the whole screen as plain data."""
        documents = list(self.workspace.documents.values())
        return {
            "ack": self.last_event,
            "busy": self.busy(),
            "mode": self.mode,
            "modeProblem": self._mode_problem,
            "maxFileMb": config.MAX_FILE_MB,
            "documents": [
                {"id": d.id, "name": d.name, "kind": "TABLE", "sheets": len(d.tables), "rows": sum(t.rows for t in d.tables),
                 "columns": sum(len(t.columns) for t in d.tables)}
                if d.tables
                else {"id": d.id, "name": d.name, "kind": "PDF", "pages": d.pages, "passages": len(d.content.chunks)}
                for d in documents
            ],
            "samples": list(SAMPLE_QUESTIONS),
            "suggestions": [suggest(document) for document in documents[-MAX_SUGGESTIONS:]],
            "upload": asdict(self.upload) if self.upload else None,
            "question": asdict(self.question) if self.question else None,
            "turns": [asdict(turn) for turn in self.turns],
            "viewer": self.viewer,
            "parts": self._parts,
        }

    # What the page sends

    def handle(self, events: list[dict], parts_seen: int = 0) -> None:
        """Run each new event once. The page repeats an event until view() confirms it with "ack".

        Parts of an open document are large, so they are dropped as soon as the page says it has them.
        """
        self._parts = [part for part in self._parts if part["n"] > parts_seen]
        for event in [event for event in events if event["n"] > self.last_event]:
            self.last_event = event["n"]
            match event["type"]:
                case "upload":
                    self._start_upload(event["n"], event["name"], base64.b64decode(event["data"]))
                case "sample" if event["name"] in SAMPLE_QUESTIONS:
                    self._start_upload(event["n"], event["name"], (SAMPLE_FOLDER / event["name"]).read_bytes())
                case "ask":
                    self._start_question(event["n"], event["text"], event.get("edit"))
                case "stop":
                    self._stop_question()
                case "clear":
                    self._stop_question()
                    self.turns, self.question = [], None
                case "mode" if event["mode"] in (CLOUD, PRIVATE):
                    self.mode = event["mode"]
                    self._mode_problem = ""
                    self._check = self._pool.submit(self._check_mode, self.mode)
                case "open":
                    self._open(event)
                case "pages":
                    self._draw_pages(event)
                case "rows":
                    self._read_rows(event)
                case "remove":
                    self.workspace.remove(event["id"])
                case "restore":
                    self.workspace.restore(event["id"])
                case "forget":
                    self.workspace.forget(event["id"])

    # Document viewer

    def _open(self, event: dict) -> None:
        """Open a PDF at a page, if asked with a sentence to highlight, or a table file at one of its sheets."""
        document = self.workspace.documents.get(event["id"])
        if document and document.tables:
            sheets = [
                {"name": t.sheet, "rows": t.rows, "columns": [{"label": c.label, "number": c.is_number} for c in t.columns]}
                for t in document.tables
            ]
            sheet = min(event.get("sheet", 0), len(sheets) - 1)
            self.viewer = {"n": event["n"], "id": document.id, "kind": "TABLE", "sheets": sheets, "sheet": sheet}
        elif document:
            page, text = event.get("page", 1), event.get("text", "")
            boxes = find_text(document.data, page, text) if text else []
            self.viewer = {"n": event["n"], "id": document.id, "kind": "PDF", "sizes": document.sizes, "page": page, "boxes": boxes}

    def _draw_pages(self, event: dict) -> None:
        if document := self.workspace.documents.get(event["id"]):
            for page in event["pages"][:4]:
                if 1 <= page <= document.pages:
                    image = draw_page(document.data, page)
                    self._parts.append({"n": event["n"], "id": document.id, "page": page, "src": image})

    def _read_rows(self, event: dict) -> None:
        document = self.workspace.documents.get(event["id"])
        if document and 0 <= event["sheet"] < len(document.tables):
            rows = self.workspace.database.rows(document.tables[event["sheet"]], event["offset"], config.VIEWER_ROWS)
            self._parts.append({"n": event["n"], "id": document.id, "rows": rows})

    # Background work

    def _check_mode(self, mode: str) -> None:
        try:
            get_provider(mode).check()
            problem = ""
        except LLMError as error:
            problem = str(error)
        if mode == self.mode:  # the user may have switched again meanwhile
            self._mode_problem = problem

    def _start_upload(self, number: int, name: str, data: bytes) -> None:
        self.upload = job = Job(number, name)

        def work() -> None:
            try:
                job.result = self.workspace.add(data, name, job.report).id
                job.state = "done"
            except DocumentError as error:
                job.message, job.state = str(error), "error"
            except Exception:
                logging.exception("Upload failed")
                job.message, job.state = UNEXPECTED, "error"

        self._pool.submit(work)

    def _start_question(self, number: int, text: str, edit: int | None = None) -> None:
        """Answer a question in the background. edit is the ID of an earlier question that this one replaces."""
        if self.question and self.question.state == "running":
            return
        # Later turns go too: they followed the old question, and would mislead the next follow-up.
        place = next((i for i, turn in enumerate(self.turns) if turn.id == edit), len(self.turns))
        self.turns = self.turns[:place]
        self.question = job = Job(number, text)
        mode, history = self.mode, history_for(self.mode, self.turns)
        provider = get_provider(mode)
        if mode == CLOUD:  # only in this direction: Private never falls back to the cloud

            def on_backup() -> None:
                job.notice = "Gemini failed. Using this laptop"

            provider = WithBackup(provider, get_provider(PRIVATE), on_backup)

        def work() -> None:
            problem = True
            try:
                answer = self.workspace.ask(provider, text, history, job.report)
                problem = False
            except Cancelled:
                return
            except LLMError as error:
                answer = Answer(str(error), found=False)
            except Exception:
                logging.exception("Question failed")
                answer = Answer(UNEXPECTED, found=False)
            if not job.cancelled:
                note = provider.note() if mode == CLOUD and not problem else ""
                self.turns.append(Turn(number, text, answer, mode, problem, note))
                job.state = "done"

        self._pool.submit(work)

    def _stop_question(self) -> None:
        job = self.question
        if job and job.state == "running":
            job.cancelled = True
            self.turns.append(Turn(job.id, job.name, Answer("Stopped.", found=False), self.mode, problem=True))
            job.state = "done"


_sessions: dict[str, tuple[float, Session]] = {}  # the page's ID -> last use, session
_sessions_lock = Lock()


def get_session(key: str) -> Session:
    """Return the session with this ID, or start one. The browser remembers the ID, so a refresh finds its session again.

    Sessions are only in memory: nothing is written to disk, and they end when the app stops.
    """
    now = time.time()
    with _sessions_lock:
        session = _sessions[key][1] if key in _sessions else Session()
        _sessions[key] = (now, session)
        oldest_first = sorted(_sessions, key=lambda k: _sessions[k][0])
        for i, old in enumerate(oldest_first[:-1]):  # never the current one
            too_many = len(oldest_first) - i > config.MAX_SESSIONS
            if (too_many or now - _sessions[old][0] > config.SESSION_HOURS * 3600) and not _sessions[old][1].busy():
                del _sessions[old]
    return session
