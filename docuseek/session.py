"""One browser session: its chats, the work running in the background, and the screen as plain data.

Every chat has its own files and history, and belongs to Cloud or Private for good. A question only
gets the data of its own chat, so chats never mix and a file added in Private never reaches the cloud.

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
from docuseek.llm import CLOUD, PRIVATE, LLMError, WithBackup, cloud_service, get_provider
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
NOT_AMOUNTS = words("id year month day date code number no phone zip price rate age unit isbn issn barcode serial edition volume")  # adding these up says little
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
    problem: bool = False  # an error or a stopped question, which isn't part of the conversation
    note: str = ""  # says when the backup model answered


@dataclass
class Chat:
    """One conversation and the files it can use."""

    id: int
    mode: str  # never changes
    workspace: Workspace = field(default_factory=Workspace)
    turns: list[Turn] = field(default_factory=list)
    question: Job | None = None

    def running(self) -> bool:
        return self.question is not None and self.question.state == "running"

    def history(self) -> list[tuple[str, str]]:
        """Earlier questions and answers, for follow-ups."""
        return [(turn.question, turn.answer.for_history()) for turn in self.turns if not turn.problem]

    def summary(self) -> dict | None:
        """One line of the chat list, or None while the chat is still empty."""
        documents = list(self.workspace.documents.values())
        questions = [turn.question for turn in self.turns] + ([self.question.name] if self.running() else [])
        if not documents and not questions:
            return None
        return {
            "id": self.id,
            "name": documents[0].name if documents else questions[0],
            "kinds": sorted({kind_of(document) for document in documents}),
            "files": len(documents),
            "questions": len(questions),
            "running": self.running(),
        }


def kind_of(document: Document) -> str:
    return "TABLE" if document.tables else "PDF"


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
        self.mode = CLOUD if any(map(config.get_key, config.CLOUD_KEYS)) else PRIVATE  # without a key, start with Ollama
        self.chats = {1: Chat(1, CLOUD), 2: Chat(2, PRIVATE)}  # later chats get the number of the event that made them
        self._open_chat = {CLOUD: 1, PRIVATE: 2}  # each mode remembers which chat was open
        self.upload: Job | None = None
        self.last_event = 0
        self.viewer: dict | None = None  # the open document
        self._parts: list[dict] = []  # drawn pages and table rows that the browser hasn't confirmed yet
        self._mode_problem = ""
        self._handling = Lock()
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="docuseek")
        self._pool.submit(lambda: (get_embedder(), get_reranker()))  # load the models before they are needed
        self._pool.submit(lambda: get_provider(PRIVATE).load())  # also in Cloud mode, where it is the backup; errors show up when it is used
        self._check: Future = self._pool.submit(self._check_mode, self.mode)

    @property
    def chat(self) -> Chat:
        """The chat on the screen."""
        return self.chats[self._open_chat[self.mode]]

    # What the page needs

    def busy(self) -> bool:
        """True while something is running, so the page knows to keep asking for updates."""
        uploading = self.upload is not None and self.upload.state == "running"
        return uploading or any(chat.running() for chat in list(self.chats.values())) or not self._check.done()

    def view(self) -> dict:
        """Describe the whole screen as plain data."""
        chat = self.chat
        documents = list(chat.workspace.documents.values())
        lists = {mode: [line for c in reversed(self.chats.values()) if c.mode == mode and (line := c.summary())] for mode in (CLOUD, PRIVATE)}
        return {
            "ack": self.last_event,
            "busy": self.busy(),
            "mode": self.mode,
            "cloud": {"name": cloud_service().name, "sentTo": cloud_service().sent_to},
            "modeProblem": self._mode_problem,
            "chat": chat.id,
            "chats": lists[self.mode],  # newest first
            "otherChats": len(lists[PRIVATE if self.mode == CLOUD else CLOUD]),
            "maxFileMb": config.MAX_FILE_MB,
            "documents": [
                {"id": d.id, "name": d.name, "kind": kind_of(d), "sheets": len(d.tables), "rows": sum(t.rows for t in d.tables),
                 "columns": sum(len(t.columns) for t in d.tables)}
                if d.tables
                else {"id": d.id, "name": d.name, "kind": kind_of(d), "pages": d.pages, "passages": len(d.content.chunks)}
                for d in documents
            ],
            "samples": list(SAMPLE_QUESTIONS),
            "suggestions": [suggest(document) for document in documents[-MAX_SUGGESTIONS:]],
            "upload": asdict(self.upload) if self.upload else None,
            "question": asdict(chat.question) if chat.question else None,
            "turns": [asdict(turn) for turn in chat.turns],
            "viewer": self.viewer,
            "parts": self._parts,
        }

    # What the page sends

    def handle(self, events: list[dict], parts_seen: int = 0) -> None:
        """Run each new event once. The page repeats an event until view() confirms it with "ack".

        Parts of an open document are large, so they are dropped as soon as the page says it has them.
        Streamlit can start on a message before the last one is finished, so each one waits for its turn.
        """
        with self._handling:
            self._parts = [part for part in self._parts if part["n"] > parts_seen]
            for event in [event for event in events if event["n"] > self.last_event]:
                self.last_event = event["n"]
                self._run(event)

    def _run(self, event: dict) -> None:
        number = event["n"]
        # The page names the chat it was showing. A deleted chat is never replaced by the open one, which would mix them.
        chat = self.chats.get(event.get("chat") or self.chat.id)
        match event["type"]:
            case "mode" if event["mode"] in (CLOUD, PRIVATE):
                self.mode = event["mode"]
                self._mode_problem = ""
                self._check = self._pool.submit(self._check_mode, self.mode)
            case "new":
                self._new_chat(number, self.mode)
            case "upload" | "sample" if not chat:
                self.upload = Job(number, event["name"], "error", "This chat was deleted.")
            case _ if not chat:
                pass
            case "switch":
                self._open_chat[chat.mode] = chat.id
            case "delete":
                self._delete_chat(number, chat)
            case "upload":
                self._start_upload(chat, number, event["name"], base64.b64decode(event["data"]))
            case "sample" if event["name"] in SAMPLE_QUESTIONS:
                self._start_upload(chat, number, event["name"], (SAMPLE_FOLDER / event["name"]).read_bytes())
            case "ask":
                self._start_question(chat, number, event["text"], event.get("edit"))
            case "stop":
                self._stop_question(chat)
            case "clear":
                self._stop_question(chat)
                chat.turns, chat.question = [], None
            case "open":
                self._open(chat, event)
            case "pages":
                self._draw_pages(chat, event)
            case "rows":
                self._read_rows(chat, event)
            case "remove":
                chat.workspace.remove(event["id"])
            case "restore":
                chat.workspace.restore(event["id"])
            case "forget":
                chat.workspace.forget(event["id"])

    # Chats

    def _new_chat(self, number: int, mode: str) -> None:
        self.chats = {**self.chats, number: Chat(number, mode)}  # a new dict, because other threads may be reading the old one
        self._open_chat[mode] = number

    def _delete_chat(self, number: int, chat: Chat) -> None:
        """Delete a chat with its files. If it was open, the newest chat of the same mode opens, or an empty one."""
        self._stop_question(chat)
        self.chats = {id: other for id, other in self.chats.items() if other is not chat}
        if self._open_chat[chat.mode] == chat.id:
            left = [other.id for other in self.chats.values() if other.mode == chat.mode and other.summary()]
            if left:
                self._open_chat[chat.mode] = left[-1]
            else:
                self._new_chat(number, chat.mode)

    # Document viewer

    def _open(self, chat: Chat, event: dict) -> None:
        """Open a PDF at a page, if asked with a sentence to highlight, or a table file at one of its sheets."""
        document = chat.workspace.documents.get(event["id"])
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

    def _draw_pages(self, chat: Chat, event: dict) -> None:
        if document := chat.workspace.documents.get(event["id"]):
            for page in event["pages"][:4]:
                if 1 <= page <= document.pages:
                    image = draw_page(document.data, page)
                    self._parts.append({"n": event["n"], "id": document.id, "page": page, "src": image})

    def _read_rows(self, chat: Chat, event: dict) -> None:
        document = chat.workspace.documents.get(event["id"])
        if document and 0 <= event["sheet"] < len(document.tables):
            rows = chat.workspace.database.rows(document.tables[event["sheet"]], event["offset"], config.VIEWER_ROWS)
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

    def _start_upload(self, chat: Chat, number: int, name: str, data: bytes) -> None:
        self.upload = job = Job(number, name)

        def work() -> None:
            try:
                job.result = chat.workspace.add(data, name, job.report).id
                job.state = "done"
            except DocumentError as error:
                job.message, job.state = str(error), "error"
            except Exception:
                logging.exception("Upload failed")
                job.message, job.state = UNEXPECTED, "error"

        self._pool.submit(work)

    def _start_question(self, chat: Chat, number: int, text: str, edit: int | None = None) -> None:
        """Answer a question in the background. edit is the ID of an earlier question that this one replaces."""
        if chat.running():
            return
        # Later turns go too: they followed the old question, and would mislead the next follow-up.
        place = next((i for i, turn in enumerate(chat.turns) if turn.id == edit), len(chat.turns))
        chat.turns = chat.turns[:place]
        chat.question = job = Job(number, text)
        history = chat.history()
        provider = get_provider(chat.mode)
        if chat.mode == CLOUD:  # only in this direction: Private never falls back to the cloud

            def on_backup() -> None:
                job.notice = "Gemini failed. Using this laptop"

            provider = WithBackup(provider, get_provider(PRIVATE), on_backup)

        def work() -> None:
            problem = True
            try:
                self._wait_for_other_chats(job)
                answer = chat.workspace.ask(provider, text, history, job.report)
                problem = False
            except Cancelled:
                return
            except LLMError as error:
                answer = Answer(str(error), found=False)
            except Exception:
                logging.exception("Question failed")
                answer = Answer(UNEXPECTED, found=False)
            if not job.cancelled:
                note = provider.note() if chat.mode == CLOUD and not problem else ""
                chat.turns.append(Turn(number, text, answer, problem, note))
                job.state = "done"

        self._pool.submit(work)

    def _wait_for_other_chats(self, job: Job) -> None:
        """Answer one question at a time, oldest first, because the laptop runs one model."""
        while any(chat.running() and chat.question.id < job.id for chat in list(self.chats.values())):
            job.notice = "Waiting for your other chat"
            if job.cancelled:
                raise Cancelled
            time.sleep(0.1)
        job.notice = ""

    def _stop_question(self, chat: Chat) -> None:
        if chat.running():
            job = chat.question
            job.cancelled = True
            chat.turns.append(Turn(job.id, job.name, Answer("Stopped.", found=False), problem=True))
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
