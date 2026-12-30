"""The LLM layer: JSON checking, and a clear message for every common problem."""

import time
import json

import httpx
import pytest
from pydantic import BaseModel

from docuseek import config
from docuseek.llm import CLOUD, PRIVATE, GeminiProvider, LLMError, OllamaProvider, RapidRouterProvider, WithBackup, ask_json, ask_text, get_provider, start_ollama


class Reply(BaseModel):
    ok: bool


def ollama(handler) -> OllamaProvider:
    return OllamaProvider(httpx.MockTransport(handler))


# JSON

def test_valid_json_needs_one_call(llm):
    llm.replies = ['{"ok": true}']
    assert ask_json(llm, "s", "p", Reply).ok
    assert len(llm.prompts) == 1


def test_invalid_json_is_retried_once(llm):
    llm.replies = ["not json", '{"ok": true}']
    assert ask_json(llm, "s", "p", Reply).ok
    assert len(llm.prompts) == 2


def test_invalid_json_twice_gives_a_clear_message(llm):
    llm.replies = ["not json", '{"wrong": 1}', '{"ok": true}']
    with pytest.raises(LLMError, match="wrong format twice"):
        ask_json(llm, "s", "p", Reply)
    assert len(llm.prompts) == 2


# Gemini

def test_gemini_missing_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "")
    with pytest.raises(LLMError, match="No Gemini API key"):
        GeminiProvider().check()


@pytest.mark.parametrize("status, message", [
    (429, "free limit"), (400, "GEMINI_API_KEY"), (403, "GEMINI_API_KEY"), (404, "doesn't know the model"),
    (503, "overloaded"), (500, "having problems"), (None, "internet connection"),
])
def test_gemini_errors_are_clear_and_never_show_the_original_text(status, message):
    error = RuntimeError("secret-key-123")
    error.status_code = status
    text = GeminiProvider._explain(error, "some-model")
    assert message in text
    assert "secret-key-123" not in text


# RapidRouter

def test_rapidrouter_sends_the_right_request_and_adds_up_the_cost(monkeypatch):
    monkeypatch.setenv("RAPIDROUTER_API_KEY", "a-key")
    sent = []

    def handler(request):
        sent.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok": true}'}}], "usage": {"cost": 0.002}})

    provider = RapidRouterProvider(httpx.MockTransport(handler))
    assert ask_json(provider, "s", "p", Reply).ok and ask_text(provider, "s", "p") == '{"ok": true}'
    bodies = [json.loads(request.content) for request in sent]
    assert str(sent[0].url) == "https://rapidrouter.ai/api/v1/chat/completions"
    assert sent[0].headers["Authorization"] == "Bearer a-key"
    assert bodies[0]["model"] == "anthropic/claude-haiku-5-5"
    assert bodies[0]["response_format"]["json_schema"]["schema"] == Reply.model_json_schema()
    assert "response_format" not in bodies[1]
    assert provider.spent == pytest.approx(0.004)


@pytest.mark.parametrize("status, message", [
    (402, "credit is used up"), (401, "RAPIDROUTER_API_KEY"), (404, "doesn't know the model"), (429, "limit per minute"), (502, "having problems"),
])
def test_rapidrouter_errors_are_clear_and_never_show_the_original_text(monkeypatch, status, message):
    monkeypatch.setenv("RAPIDROUTER_API_KEY", "a-key")
    provider = RapidRouterProvider(httpx.MockTransport(lambda request: httpx.Response(status, json={"error": {"message": "secret-123"}})))
    with pytest.raises(LLMError, match=message) as problem:
        provider.generate("s", "p")
    assert "secret-123" not in str(problem.value)


@pytest.mark.parametrize("error, message", [(httpx.ReadTimeout("x"), "too long"), (httpx.ConnectError("x"), "Could not reach")])
def test_rapidrouter_connection_problems_are_clear(monkeypatch, error, message):
    monkeypatch.setenv("RAPIDROUTER_API_KEY", "a-key")

    def handler(request):
        raise error

    with pytest.raises(LLMError, match=message):
        RapidRouterProvider(httpx.MockTransport(handler)).generate("s", "p")


def test_the_key_decides_who_answers_in_cloud_mode_but_never_in_private(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "a-key")
    assert isinstance(get_provider(CLOUD), GeminiProvider)
    monkeypatch.setenv("RAPIDROUTER_API_KEY", "a-key")
    assert isinstance(get_provider(CLOUD), RapidRouterProvider)
    assert isinstance(get_provider(PRIVATE), OllamaProvider)


# Ollama

def test_ollama_loads_with_the_settings_that_questions_use():
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": "hello"}})

    provider = ollama(handler)
    provider.load()
    provider.generate("s", "p")
    assert "prompt" not in sent[0]
    assert [r["model"] for r in sent] == [config.OLLAMA_MODEL] * 2 and sent[0]["keep_alive"] == sent[1]["keep_alive"]
    assert sent[0]["options"]["num_ctx"] == sent[1]["options"]["num_ctx"]


def test_ollama_sends_the_right_settings():
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": " hello "}})

    assert ask_text(ollama(handler), "s", "p") == "hello"
    assert sent[0]["model"] == config.OLLAMA_MODEL
    assert sent[0]["think"] is False
    assert sent[0]["options"]["num_ctx"] == 8192


def test_ollama_not_running(monkeypatch):
    monkeypatch.setattr(config, "OLLAMA_URL", "http://127.0.0.1:9")  # nothing listens here
    with pytest.raises(LLMError, match="isn't running"):
        OllamaProvider().check()


def test_ollama_is_started_and_the_request_sent_again(monkeypatch):
    running = []
    monkeypatch.setattr("docuseek.llm.start_ollama", lambda: running.append(1) or True)

    def handler(request):
        if not running:
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json={"message": {"content": "hello"}})

    assert ask_text(ollama(handler), "s", "p") == "hello"
    assert ask_text(ollama(handler), "s", "p") == "hello"
    assert running == [1]


def test_start_ollama_runs_it_once_and_waits(monkeypatch):
    started, checks = [], []

    def version(url, **options):
        checks.append(url)
        if len(checks) < 4:
            raise httpx.ConnectError("refused")
        return httpx.Response(200)

    monkeypatch.setattr("docuseek.llm.shutil.which", lambda name: "ollama")
    monkeypatch.setattr("docuseek.llm.subprocess.Popen", lambda command, **options: started.append(command))
    monkeypatch.setattr("docuseek.llm.httpx.get", version)
    monkeypatch.setattr("docuseek.llm.time.sleep", lambda seconds: None)
    assert start_ollama()
    assert started == [["ollama", "serve"]]


def test_start_ollama_when_it_is_not_installed(monkeypatch):
    monkeypatch.setattr("docuseek.llm.shutil.which", lambda name: None)
    assert not start_ollama()


def test_ollama_model_not_downloaded():
    with pytest.raises(LLMError, match="ollama pull"):
        ollama(lambda request: httpx.Response(200, json={"models": [{"name": "other:1b"}]})).check()
    with pytest.raises(LLMError, match="ollama pull"):
        ollama(lambda request: httpx.Response(404, json={"error": "not found"})).generate("s", "p")


def test_private_mode_only_talks_to_this_laptop():
    assert httpx.URL(config.OLLAMA_URL).host == "127.0.0.1"
    assert isinstance(get_provider(PRIVATE), OllamaProvider)
    assert isinstance(get_provider(CLOUD), GeminiProvider)


class Fails:
    mode = CLOUD
    calls = 0

    def generate(self, *args):
        self.calls += 1
        raise LLMError("Gemini's free limit has been reached. Wait a minute and try again.")


def test_backup_takes_over_for_the_rest_of_the_question_and_says_so(llm):
    main, switched = Fails(), []
    provider = WithBackup(main, llm, lambda: switched.append(1))
    llm.replies = ["one", "two"]
    assert [provider.generate("", "a"), provider.generate("", "b")] == ["one", "two"]
    assert main.calls == 1 and switched == [1]
    assert provider.note() == "Gemini's free limit has been reached, so the model on this laptop answered."


def test_backup_isnt_used_when_the_main_provider_works(llm):
    backup = Fails()
    provider = WithBackup(llm, backup)
    llm.replies = ["fine"]
    assert provider.generate("", "a") == "fine" and backup.calls == 0 and provider.note() == ""


def test_both_providers_failing_explains_both():
    with pytest.raises(LLMError, match="free limit.*didn't work either"):
        WithBackup(Fails(), Fails()).generate("", "a")


def test_key_added_while_running_is_found():
    config.ENV_FILE.write_text("GEMINI_API_KEY=\n")
    assert config.get_key("GEMINI_API_KEY") is None
    config.ENV_FILE.write_text("GEMINI_API_KEY=abc\n")
    assert config.get_key("GEMINI_API_KEY") == "abc"


def gemini_with(monkeypatch, replies: dict[str, object]) -> tuple[GeminiProvider, list[str]]:
    """A GeminiProvider whose models give a reply (text) or fail with a status (number), and a list of the calls."""
    calls = []

    def ask(self, client, model, *args):
        calls.append(model)
        if isinstance(replies[model], str):
            return replies[model]
        cause = RuntimeError()
        cause.status_code = replies[model]
        raise LLMError(f"{model} failed") from cause

    monkeypatch.setenv("GEMINI_API_KEY", "a-key")
    monkeypatch.setattr(config, "GEMINI_MODELS", ("best", "light"))
    monkeypatch.setattr(GeminiProvider, "_ask", ask)
    return GeminiProvider(), calls


@pytest.mark.parametrize("status", [503, 429, 404, None])
def test_next_gemini_model_answers_and_the_failed_one_is_skipped_for_a_while(monkeypatch, status):
    gemini, calls = gemini_with(monkeypatch, {"best": status, "light": "hello"})
    assert [gemini.generate("", "a"), gemini.generate("", "b")] == ["hello", "hello"]
    assert calls == ["best", "light", "light"]
    monkeypatch.setattr("docuseek.llm.time.monotonic", lambda: 10**9)  # much later
    gemini.generate("", "c")
    assert calls[3:] == ["best", "light"]


def test_wrong_key_stops_at_once(monkeypatch):
    gemini, calls = gemini_with(monkeypatch, {"best": 403, "light": "hello"})
    with pytest.raises(LLMError, match="best failed"):
        gemini.generate("", "a")
    assert calls == ["best"]


def test_when_every_gemini_model_fails_the_first_problem_is_reported(monkeypatch):
    gemini, calls = gemini_with(monkeypatch, {"best": 429, "light": 503})
    for _ in range(2):
        with pytest.raises(LLMError, match="best failed"):
            gemini.generate("", "a")
    assert calls == ["best", "light"]  # the second time, both are still paused


@pytest.mark.parametrize("status, skipped", [(503, False), (None, True)])
def test_a_timeout_pauses_a_model_for_longer_than_a_quick_error(monkeypatch, status, skipped):
    gemini, calls = gemini_with(monkeypatch, {"best": status, "light": "hello"})
    gemini.generate("", "a")
    now = time.monotonic()
    monkeypatch.setattr("docuseek.llm.time.monotonic", lambda: now + 60)
    gemini.generate("", "b")
    assert ("best" not in calls[2:]) == skipped
