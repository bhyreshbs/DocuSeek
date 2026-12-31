"""A browser session: events in, screen state out."""

import base64
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from docuseek import config
from docuseek import session as session_module
from docuseek.llm import CLOUD, PRIVATE, LLMError
from docuseek.router import Answer
from docuseek.session import Session, Turn, suggest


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


def test_clearing_a_chat_keeps_its_documents(session):
    session.handle([{"n": 1, "type": "sample", "name": "bluepeak_handbook.pdf"}])
    finish(session)
    session.handle([{"n": 2, "type": "ask", "text": "What is the daily meal allowance?"}])
    finish(session)
    session.handle([{"n": 3, "type": "clear"}])
    view = finish(session)
    assert view["turns"] == [] and view["question"] is None and len(view["documents"]) == 1


def test_an_edited_question_replaces_the_old_one_and_everything_after_it(session, monkeypatch):
    seen = []
    monkeypatch.setattr(session.chat.workspace, "ask", lambda provider, text, history, report: seen.append((text, [q for q, _ in history])) or Answer("ok", True))
    for n, text in enumerate(["First?", "Second?", "Third?"], start=1):
        session.handle([{"n": n, "type": "ask", "text": text}])
        finish(session)
    session.handle([{"n": 4, "type": "ask", "text": "Second, edited?", "edit": 2}])
    assert [t["question"] for t in finish(session)["turns"]] == ["First?", "Second, edited?"]
    assert seen[-1] == ("Second, edited?", ["First?"])  # the old question isn't in the history


def test_an_edit_is_ignored_while_a_question_is_running(session, monkeypatch):
    release = threading.Event()
    session.chat.turns = [Turn(1, "First?", Answer("ok", True))]
    monkeypatch.setattr(session.chat.workspace, "ask", lambda *args: release.wait(10) and Answer("ok", True))
    session.handle([{"n": 2, "type": "ask", "text": "Second?"}, {"n": 3, "type": "ask", "text": "Edited?", "edit": 1}])
    release.set()
    assert [t["question"] for t in finish(session)["turns"]] == ["First?", "Second?"]


def test_bad_upload_shows_the_reason(session):
    session.handle([{"n": 1, "type": "upload", "name": "x.pdf", "data": base64.b64encode(b"nope").decode()}])
    view = finish(session)
    assert view["upload"]["state"] == "error" and "be opened" in view["upload"]["message"]


def test_stop_shows_stopped_and_drops_the_late_answer(session, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(session.chat.workspace, "ask", lambda *args: release.wait(10) and Answer("late", True))
    session.handle([{"n": 1, "type": "ask", "text": "Hi?"}])
    session.handle([{"n": 2, "type": "stop"}])
    release.set()
    time.sleep(0.1)
    assert [t["answer"]["text"] for t in finish(session)["turns"]] == ["Stopped."]


def test_llm_problem_is_shown_and_mode_never_changes_by_itself(session, monkeypatch):
    def fail(*args):
        raise LLMError("Ollama isn't running.")

    monkeypatch.setattr(session.chat.workspace, "ask", fail)
    session.handle([{"n": 1, "type": "mode", "mode": PRIVATE}, {"n": 2, "type": "ask", "text": "Hi?"}])
    view = finish(session)
    assert view["turns"][0]["answer"]["text"] == "Ollama isn't running."
    assert view["mode"] == PRIVATE


def test_problems_are_not_part_of_the_conversation(session):
    session.chat.turns = [Turn(1, "q1", Answer("a1", True)), Turn(2, "q2", Answer("Stopped.", False), problem=True)]
    assert session.chat.history() == [("q1", "a1")]


# Chats

HANDBOOK, SALES = "bluepeak_handbook.pdf", "bluepeak_sales_2025.csv"


def names(view: dict) -> list[str]:
    return [document["name"] for document in view["documents"]]


def send(session: Session, *events: dict) -> dict:
    """Send events one at a time, as the page does with uploads."""
    for event in events:
        session.handle([event])
        view = finish(session)
    return view


def record_asks(monkeypatch) -> list:
    """Replace the pipeline. Every question is noted with the files and history it was given."""
    seen = []

    def ask(workspace, provider, text, history, report):
        seen.append((text, [d.name for d in workspace.documents.values()], [q for q, _ in history]))
        return Answer("ok", True)

    monkeypatch.setattr("docuseek.pipeline.Workspace.ask", ask)
    return seen


def test_private_and_cloud_have_their_own_files_and_chats(session, monkeypatch):
    seen = record_asks(monkeypatch)
    session.handle([{"n": 1, "type": "mode", "mode": PRIVATE}, {"n": 2, "type": "sample", "name": HANDBOOK}, {"n": 3, "type": "ask", "text": "Secret?"}])
    finish(session)
    session.handle([{"n": 4, "type": "mode", "mode": CLOUD}])
    view = finish(session)
    assert names(view) == [] and view["turns"] == [] and view["chats"] == [] and view["otherChats"] == 1
    session.handle([{"n": 5, "type": "sample", "name": SALES}])
    finish(session)
    session.handle([{"n": 6, "type": "ask", "text": "Total?"}])
    assert names(finish(session)) == [SALES]
    assert seen[-1] == ("Total?", [SALES], [])  # nothing from Private
    session.handle([{"n": 7, "type": "mode", "mode": PRIVATE}])
    view = finish(session)
    assert names(view) == [HANDBOOK] and [t["question"] for t in view["turns"]] == ["Secret?"]


def test_each_chat_only_uses_its_own_files_and_history(session, monkeypatch):
    seen = record_asks(monkeypatch)
    first = session.chat.id
    send(session, {"n": 5, "type": "sample", "name": HANDBOOK}, {"n": 10, "type": "new"}, {"n": 11, "type": "sample", "chat": 10, "name": SALES})
    chats = [(20, first, "PDF one?"), (21, 10, "Sales one?"), (22, first, "PDF two?"), (23, 10, "Sales two?")]
    for n, chat, text in chats:  # switching back and forth
        session.handle([{"n": n * 10, "type": "switch", "chat": chat}, {"n": n * 10 + 1, "type": "ask", "chat": chat, "text": text}])
        assert finish(session)["chat"] == chat
    assert seen == [("PDF one?", [HANDBOOK], []), ("Sales one?", [SALES], []),
                    ("PDF two?", [HANDBOOK], ["PDF one?"]), ("Sales two?", [SALES], ["Sales one?"])]


def test_a_chat_can_have_several_files_and_a_summary(session):
    [line] = send(session, {"n": 1, "type": "sample", "name": HANDBOOK}, {"n": 2, "type": "sample", "name": SALES})["chats"]
    assert (line["files"], line["kinds"], line["questions"]) == (2, ["PDF", "TABLE"], 0)


def test_a_question_waits_for_the_other_chat_and_answers_land_in_their_own_chat(session, monkeypatch):
    release, started = threading.Event(), []

    def ask(workspace, provider, text, *args):
        started.append(text)
        release.wait(10)
        return Answer(f"Answer to {text}", True)

    monkeypatch.setattr("docuseek.pipeline.Workspace.ask", ask)
    first = session.chat.id
    session.handle([{"n": 5, "type": "ask", "text": "One?"}, {"n": 6, "type": "new"}, {"n": 7, "type": "ask", "chat": 6, "text": "Two?"}])
    time.sleep(0.3)
    assert started == ["One?"] and "Waiting" in session.view()["question"]["notice"]
    release.set()
    finish(session)
    assert [turn.answer.text for turn in session.chats[first].turns] == ["Answer to One?"]
    assert [turn.answer.text for turn in session.chats[6].turns] == ["Answer to Two?"]


def test_two_messages_at_the_same_moment_are_handled_one_after_the_other(session, monkeypatch):
    real = session_module.Chat

    def slow_chat(*args):
        time.sleep(0.3)
        return real(*args)

    monkeypatch.setattr(session_module, "Chat", slow_chat)
    new, upload = {"n": 5, "type": "new"}, {"n": 6, "type": "sample", "chat": 5, "name": SALES}
    first = threading.Thread(target=session.handle, args=([new],))
    first.start()
    time.sleep(0.1)
    session.handle([new, upload])  # the page repeats an event until it is confirmed
    first.join()
    assert names(finish(session)) == [SALES]


def test_deleting_a_chat_opens_another_of_the_same_mode_and_late_events_are_ignored(session):
    first = session.chat.id
    send(session, {"n": 5, "type": "sample", "name": HANDBOOK}, {"n": 6, "type": "new"}, {"n": 7, "type": "sample", "chat": 6, "name": SALES})
    session.handle([{"n": 8, "type": "delete", "chat": 6}])
    assert names(finish(session)) == [HANDBOOK] and session.chat.id == first
    session.handle([{"n": 9, "type": "sample", "chat": 6, "name": SALES}, {"n": 10, "type": "ask", "chat": 6, "text": "Late?"}])
    view = finish(session)
    assert view["upload"]["message"] == "This chat was deleted."
    assert names(view) == [HANDBOOK] and view["turns"] == []  # not put in the open chat instead
    session.handle([{"n": 11, "type": "delete", "chat": first}])
    view = finish(session)
    assert view["chats"] == [] and names(view) == [] and view["chat"] == 11


@pytest.mark.parametrize("name, key, mode", [("GEMINI_API_KEY", "", PRIVATE), ("GEMINI_API_KEY", "a-key", CLOUD), ("RAPIDROUTER_API_KEY", "a-key", CLOUD)])
def test_starts_in_private_mode_without_a_cloud_key(monkeypatch, llm, name, key, mode):
    monkeypatch.setenv(name, key)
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
    session.handle([{"n": 1, "type": "mode", "mode": mode}, {"n": 2, "type": "sample", "name": "bluepeak_handbook.pdf"}])
    finish(session)
    session.handle([{"n": 3, "type": "ask", "text": "What is the daily meal allowance?"}])
    turn = finish(session)["turns"][0]
    assert turn["answer"]["found"] == answered
    assert turn["note"] == ("Cloud failed, so the model on this laptop answered." if answered else "")
    assert bool(llm.prompts) == answered  # a Private question never reaches the other provider


def test_the_page_opens_without_waiting_for_the_model_library():
    code = "import sys, docuseek.ui; sys.exit('sentence_transformers' in sys.modules or 'torch' in sys.modules)"
    root = Path(__file__).parent.parent
    assert subprocess.run([sys.executable, "-c", code], cwd=root).returncode == 0


def test_a_suggestion_never_adds_up_book_numbers():
    column = lambda label, repeats, is_number: SimpleNamespace(label=label, repeats=repeats, is_number=is_number)
    table = SimpleNamespace(columns=[column("Department", True, False), column("Discount", False, True), column("ISBN", False, True)])
    document = SimpleNamespace(name="books.csv", tables=[table])
    assert suggest(document) == "Which department has the highest total discount?"
