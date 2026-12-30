"""A browser session: events in, screen state out."""

import base64
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from docuseek import config
from docuseek import session as session_module
from docuseek.llm import CLOUD, PRIVATE, LLMError
from docuseek.router import Answer
from docuseek.session import Session, Turn, history_for


def finish(session: Session) -> dict:
    end = time.time() + 30
    while session.busy():
        assert time.time() < end, "timed out"
        time.sleep(0.02)
    return session.view()


@pytest.fixture
def session(monkeypatch, llm):
    llm.replies = [{"answerable": True, "answer": "It is $55 [1].", "sources": [1]}]
    monkeypatch.setattr(session_module, "get_provider", lambda mode: llm)
    return Session()


def test_upload_then_question(session):
    session.handle([{"n": 1, "type": "sample", "name": "bluepeak_handbook.pdf"}])
    view = finish(session)
    assert view["upload"]["state"] == "done"
    assert view["documents"][0]["pages"] == 5
    session.handle([{"n": 2, "type": "ask", "text": "What is the daily meal allowance?"}])
    view = finish(session)
    turn = view["turns"][0]
    assert turn["answer"]["found"] and turn["answer"]["sources"][0]["page"] == 3
    assert list(view["question"]["stages"]) == ["searching", "checking"]
    json.dumps(view)  # everything can be sent to the page


def test_each_event_runs_once(session):
    event = {"n": 5, "type": "ask", "text": "Hi?"}
    session.handle([event])
    assert finish(session)["ack"] == 5
    session.handle([event])
    assert len(finish(session)["turns"]) == 1


def test_refresh_finds_the_same_session(monkeypatch, llm):
    monkeypatch.setattr(session_module, "get_provider", lambda mode: llm)
    monkeypatch.setattr(session_module, "_sessions", {})
    first = session_module.get_session("a")
    first.handle([{"n": 1, "type": "ask", "text": "Hi?"}])
    finish(first)
    assert session_module.get_session("a") is first and len(first.view()["turns"]) == 1
    assert session_module.get_session("b") is not first


def test_old_sessions_are_dropped_but_never_a_busy_or_the_current_one(monkeypatch, llm):
    monkeypatch.setattr(session_module, "get_provider", lambda mode: llm)
    monkeypatch.setattr(session_module, "_sessions", {})
    monkeypatch.setattr(config, "MAX_SESSIONS", 2)
    busy, idle = session_module.get_session("busy"), session_module.get_session("idle")
    finish(idle)
    monkeypatch.setattr(busy, "busy", lambda: True)
    session_module.get_session("new")
    session_module.get_session("newer")
    assert "busy" in session_module._sessions and "idle" not in session_module._sessions and "newer" in session_module._sessions


def test_new_chat_keeps_the_documents(session):
    session.handle([{"n": 1, "type": "sample", "name": "bluepeak_handbook.pdf"}])
    finish(session)
    session.handle([{"n": 2, "type": "ask", "text": "What is the daily meal allowance?"}])
    finish(session)
    session.handle([{"n": 3, "type": "clear"}])
    view = finish(session)
    assert view["turns"] == [] and view["question"] is None and len(view["documents"]) == 1


def test_an_edited_question_replaces_the_old_one_and_everything_after_it(session, monkeypatch):
    seen = []
    monkeypatch.setattr(session.workspace, "ask", lambda provider, text, history, report: seen.append((text, [q for q, _ in history])) or Answer("ok", True))
    for n, text in enumerate(["First?", "Second?", "Third?"], start=1):
        session.handle([{"n": n, "type": "ask", "text": text}])
        finish(session)
    session.handle([{"n": 4, "type": "ask", "text": "Second, edited?", "edit": 2}])
    assert [t["question"] for t in finish(session)["turns"]] == ["First?", "Second, edited?"]
    assert seen[-1] == ("Second, edited?", ["First?"])  # the old question isn't in the history


def test_an_edit_is_ignored_while_a_question_is_running(session, monkeypatch):
    release = threading.Event()
    session.turns = [Turn(1, "First?", Answer("ok", True), PRIVATE)]
    monkeypatch.setattr(session.workspace, "ask", lambda *args: release.wait(10) and Answer("ok", True))
    session.handle([{"n": 2, "type": "ask", "text": "Second?"}, {"n": 3, "type": "ask", "text": "Edited?", "edit": 1}])
    release.set()
    assert [t["question"] for t in finish(session)["turns"]] == ["First?", "Second?"]


def test_bad_upload_shows_the_reason(session):
    session.handle([{"n": 1, "type": "upload", "name": "x.pdf", "data": base64.b64encode(b"nope").decode()}])
    view = finish(session)
    assert view["upload"]["state"] == "error" and "be opened" in view["upload"]["message"]


def test_stop_shows_stopped_and_drops_the_late_answer(session, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(session.workspace, "ask", lambda *args: release.wait(10) and Answer("late", True))
    session.handle([{"n": 1, "type": "ask", "text": "Hi?"}])
    session.handle([{"n": 2, "type": "stop"}])
    release.set()
    time.sleep(0.1)
    assert [t["answer"]["text"] for t in finish(session)["turns"]] == ["Stopped."]


def test_llm_problem_is_shown_and_mode_never_changes_by_itself(session, monkeypatch):
    def fail(*args):
        raise LLMError("Ollama isn't running.")

    monkeypatch.setattr(session.workspace, "ask", fail)
    session.handle([{"n": 1, "type": "mode", "mode": PRIVATE}, {"n": 2, "type": "ask", "text": "Hi?"}])
    view = finish(session)
    assert view["turns"][0]["answer"]["text"] == "Ollama isn't running."
    assert view["mode"] == PRIVATE


def test_private_turns_and_problems_are_never_sent_to_the_cloud():
    turns = [Turn(1, "q1", Answer("a1", True), CLOUD), Turn(2, "q2", Answer("secret", True), PRIVATE),
             Turn(3, "q3", Answer("Stopped.", False), CLOUD, problem=True)]
    assert history_for(CLOUD, turns) == [("q1", "a1")]
    assert history_for(PRIVATE, turns) == [("q1", "a1"), ("q2", "secret")]


@pytest.mark.parametrize("key, mode", [("", PRIVATE), ("a-key", CLOUD)])
def test_starts_in_private_mode_without_a_gemini_key(monkeypatch, llm, key, mode):
    monkeypatch.setenv("GEMINI_API_KEY", key)
    monkeypatch.setattr(session_module, "get_provider", lambda mode: llm)
    assert session_module.Session().view()["mode"] == mode


@pytest.mark.parametrize("mode, answered", [(CLOUD, True), (PRIVATE, False)])
def test_backup_only_works_from_cloud_to_private(monkeypatch, llm, mode, answered):
    class Broken:
        def __init__(self, mode):
            self.mode = mode

        def check(self):
            pass

        def generate(self, *args):
            raise LLMError(f"{self.mode} failed. Try again.")

    llm.replies = [{"answerable": True, "answer": "It is $55 [1].", "sources": [1]}]
    monkeypatch.setattr(session_module, "get_provider", lambda asked: Broken(asked) if asked == mode else llm)
    session = session_module.Session()
    session.handle([{"n": 1, "type": "sample", "name": "bluepeak_handbook.pdf"}, {"n": 2, "type": "mode", "mode": mode}])
    finish(session)
    session.handle([{"n": 3, "type": "ask", "text": "What is the daily meal allowance?"}])
    turn = finish(session)["turns"][0]
    assert turn["answer"]["found"] == answered and turn["mode"] == mode
    assert turn["note"] == ("Cloud failed, so the model on this laptop answered." if answered else "")
    assert bool(llm.prompts) == answered  # a Private question never reaches the other provider


def test_the_page_opens_without_waiting_for_the_model_library():
    code = "import sys, docuseek.ui; sys.exit('sentence_transformers' in sys.modules or 'torch' in sys.modules)"
    root = Path(__file__).parent.parent
    assert subprocess.run([sys.executable, "-c", code], cwd=root).returncode == 0
