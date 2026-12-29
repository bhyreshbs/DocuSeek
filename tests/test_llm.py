"""The LLM layer: JSON checking, and a clear message for every common problem."""

import json

import httpx
import pytest
from pydantic import BaseModel

from docuseek import config
from docuseek.llm import CLOUD, PRIVATE, GeminiProvider, LLMError, OllamaProvider, ask_json, ask_text, get_provider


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
    (503, "having problems"), (None, "internet connection"),
])
def test_gemini_errors_are_clear_and_never_show_the_original_text(status, message):
    error = RuntimeError("secret-key-123")
    error.status_code = status
    text = GeminiProvider._explain(error)
    assert message in text
    assert "secret-key-123" not in text


# Ollama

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


def test_ollama_model_not_downloaded():
    with pytest.raises(LLMError, match="ollama pull"):
        ollama(lambda request: httpx.Response(200, json={"models": [{"name": "other:1b"}]})).check()
    with pytest.raises(LLMError, match="ollama pull"):
        ollama(lambda request: httpx.Response(404, json={"error": "not found"})).generate("s", "p")


def test_private_mode_only_talks_to_this_laptop():
    assert httpx.URL(config.OLLAMA_URL).host == "127.0.0.1"
    assert isinstance(get_provider(PRIVATE), OllamaProvider)
    assert isinstance(get_provider(CLOUD), GeminiProvider)
