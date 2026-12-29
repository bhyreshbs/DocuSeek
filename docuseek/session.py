"""One browser session: it runs the pipeline in the background and describes the screen as plain data.

It knows nothing about Streamlit or HTML. The page sends events in through handle(), and view()
returns everything the page needs to draw itself.
"""

import base64
import logging
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path

from docuseek import config
from docuseek.indexing import get_embedder
from docuseek.llm import CLOUD, PRIVATE, LLMError, get_provider
from docuseek.loaders import DocumentError
from docuseek.pipeline import Workspace
from docuseek.progress import Cancelled
from docuseek.retrieval import get_reranker
from docuseek.router import Answer
from docuseek.viewer import draw_page, find_text

SAMPLE = Path(__file__).parent.parent / "sample_data" / "bluepeak_handbook.pdf"
SAMPLE_QUESTIONS = [
    "What is the daily meal allowance?",
    "How long is the Ember stove warranty?",
    "Can I work from abroad?",
]
UNEXPECTED = "Something went wrong. Please try again."


@dataclass
class Job:
    """Work running in the background. stages holds the latest (current, total) of each stage reached."""

    id: int
    name: str = ""
    state: str = "running"  # running, done or error
    message: str = ""
    result: str = ""  # the new document's ID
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
    mode: str  # the mode that wrote the answer
    problem: bool = False  # an error or a stopped question, which isn't part of the conversation


def history_for(mode: str, turns: list[Turn]) -> list[tuple[str, str]]:
    """Return the earlier turns this mode may see. Private turns are never sent to the cloud."""
    return [(t.question, t.answer.text) for t in turns if not t.problem and (mode == PRIVATE or t.mode == CLOUD)]


class Session:
    def __init__(self) -> None:
        self.workspace = Workspace()
        self.mode = CLOUD if config.get_key("GEMINI_API_KEY") else PRIVATE  # without a key, start with Ollama
        self.turns: list[Turn] = []
        self.upload: Job | None = None
        self.question: Job | None = None
        self.last_event = 0
        self.viewer: dict | None = None  # the open document
        self._images: list[dict] = []  # drawn pages the browser hasn't confirmed yet
        self._mode_problem = ""
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="docuseek")
        self._pool.submit(lambda: (get_embedder(), get_reranker()))  # load the models before they are needed
        self._check: Future = self._pool.submit(self._check_mode, self.mode)

    # What the page needs

    def busy(self) -> bool:
        """True while something is running, so the page knows to keep asking for updates."""
        jobs = [job for job in (self.upload, self.question) if job]
        return any(job.state == "running" for job in jobs) or not self._check.done()

    def view(self) -> dict:
        """Describe the whole screen as plain data."""
        documents = list(self.workspace.documents.values())
        has_sample = any(d.name == SAMPLE.name for d in documents)
        suggestions = SAMPLE_QUESTIONS if has_sample else ["What is this document about?"] if documents else []
        return {
            "ack": self.last_event,
            "busy": self.busy(),
            "mode": self.mode,
            "modeProblem": self._mode_problem,
            "maxFileMb": config.MAX_FILE_MB,
            "documents": [
                {"id": d.id, "name": d.name, "kind": "PDF", "a": d.pages, "b": len(d.content.chunks)} for d in documents
            ],
            "hasSample": has_sample,
            "suggestions": suggestions,
            "upload": asdict(self.upload) if self.upload else None,
            "question": asdict(self.question) if self.question else None,
            "turns": [asdict(turn) for turn in self.turns],
            "viewer": self.viewer,
            "images": self._images,
        }

    # What the page sends

    def handle(self, events: list[dict], images_seen: int = 0) -> None:
        """Run each new event once. The page repeats an event until view() confirms it with "ack".

        Page images are large, so they are dropped as soon as the page says it has them.
        """
        self._images = [image for image in self._images if image["n"] > images_seen]
        for event in [event for event in events if event["n"] > self.last_event]:
            self.last_event = event["n"]
            match event["type"]:
                case "upload":
                    self._start_upload(event["n"], event["name"], base64.b64decode(event["data"]))
                case "sample":
                    self._start_upload(event["n"], SAMPLE.name, SAMPLE.read_bytes())
                case "ask":
                    self._start_question(event["n"], event["text"])
                case "stop":
                    self._stop_question()
                case "mode" if event["mode"] in (CLOUD, PRIVATE):
                    self.mode = event["mode"]
                    self._mode_problem = ""
                    self._check = self._pool.submit(self._check_mode, self.mode)
                case "open":
                    self._open(event)
                case "pages":
                    self._draw_pages(event)
                case "remove":
                    self.workspace.remove(event["id"])
                case "restore":
                    self.workspace.restore(event["id"])
                case "forget":
                    self.workspace.forget(event["id"])

    # Document viewer

    def _open(self, event: dict) -> None:
        """Open a document, if asked at a page and with a sentence to highlight."""
        if document := self.workspace.documents.get(event["id"]):
            page, text = event.get("page", 1), event.get("text", "")
            boxes = find_text(document.data, page, text) if text else []
            self.viewer = {"n": event["n"], "id": document.id, "sizes": document.sizes, "page": page, "boxes": boxes}

    def _draw_pages(self, event: dict) -> None:
        if document := self.workspace.documents.get(event["id"]):
            for page in event["pages"][:4]:
                if 1 <= page <= document.pages:
                    image = draw_page(document.data, page)
                    self._images.append({"n": event["n"], "id": document.id, "page": page, "src": image})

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

    def _start_question(self, number: int, text: str) -> None:
        if self.question and self.question.state == "running":
            return
        self.question = job = Job(number, text)
        mode, history = self.mode, history_for(self.mode, self.turns)

        def work() -> None:
            problem = True
            try:
                answer = self.workspace.ask(get_provider(mode), text, history, job.report)
                problem = False
            except Cancelled:
                return
            except LLMError as error:
                answer = Answer(str(error), found=False)
            except Exception:
                logging.exception("Question failed")
                answer = Answer(UNEXPECTED, found=False)
            if not job.cancelled:
                self.turns.append(Turn(number, text, answer, mode, problem))
                job.state = "done"

        self._pool.submit(work)

    def _stop_question(self) -> None:
        job = self.question
        if job and job.state == "running":
            job.cancelled = True
            self.turns.append(Turn(job.id, job.name, Answer("Stopped.", found=False), self.mode, problem=True))
            job.state = "done"
