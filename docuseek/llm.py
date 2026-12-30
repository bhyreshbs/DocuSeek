"""One interface for all LLM calls, with three providers: RapidRouter or Gemini (cloud), and Ollama (this laptop).

The rest of the app only uses get_provider(), ask_text() and ask_json(), so it never needs to
know which LLM is answering. WithBackup lets the laptop step in when the cloud fails. Nothing ever
switches the other way, so a Private question is never sent to the cloud.
"""

import os
import shutil
import subprocess
import time
from collections.abc import Callable
from functools import lru_cache
from threading import Lock
from typing import Protocol, TypeVar

import httpx
from google import genai
from google.genai import types
from pydantic import BaseModel, ValidationError

from docuseek import config

CLOUD = "Cloud"
PRIVATE = "Private"

T = TypeVar("T", bound=BaseModel)


class LLMError(Exception):
    """An LLM problem, with a message that can be shown to the user."""


class Provider(Protocol):
    """What every provider must offer."""

    mode: str

    def check(self) -> None:
        """Raise LLMError if the provider clearly isn't ready. Makes no LLM call."""

    def generate(self, system: str, prompt: str, schema: dict | None = None) -> str:
        """Return the reply as text. With a JSON schema, the reply should be JSON that fits it."""


class GeminiProvider:
    """Google Gemini, through the Interactions API. If a model is overloaded or out of free requests, the next one is tried."""

    mode = CLOUD
    name, sent_to = "Gemini", "Google"  # shown on the page

    def __init__(self) -> None:
        self._paused: dict[str, tuple[float, LLMError]] = {}  # model -> when to try it again, and what went wrong

    def check(self) -> None:
        self._key()

    def generate(self, system: str, prompt: str, schema: dict | None = None) -> str:
        client = _gemini_client(self._key())
        problem: LLMError | None = None  # of the best model that failed
        for model in config.GEMINI_MODELS:
            until, last_problem = self._paused.get(model, (0, None))
            if time.monotonic() < until:
                problem = problem or last_problem
                continue
            try:
                return self._ask(client, model, system, prompt, schema)
            except LLMError as error:
                if _status(error.__cause__) in (400, 401, 403):
                    raise  # a problem with the key or the request, so another model won't help
                quick = _status(error.__cause__) is not None  # Google replied, so trying again soon costs little time
                pause = config.GEMINI_SHORT_PAUSE_SECONDS if quick else config.GEMINI_PAUSE_SECONDS
                self._paused[model] = (time.monotonic() + pause, error)
                problem = problem or error
        raise problem

    def _ask(self, client: genai.Client, model: str, system: str, prompt: str, schema: dict | None) -> str:
        request = {
            "model": model,
            "system_instruction": system,
            "input": prompt,
            "generation_config": {"thinking_level": config.GEMINI_THINKING_LEVEL},
            "store": False,  # Google keeps requests by default
        }
        if schema:
            request["response_format"] = {"type": "text", "mime_type": "application/json", "schema": schema}
        try:
            text = client.interactions.create(**request).output_text
        except Exception as error:  # the SDK's error classes for this API are private, so read the status instead
            raise LLMError(self._explain(error, model)) from error
        if not text:
            raise LLMError("Gemini returned an empty answer. Try rephrasing the question.")
        return text

    @staticmethod
    def _key() -> str:
        key = config.get_key("GEMINI_API_KEY")
        if not key:
            raise LLMError("No Gemini API key found. Add GEMINI_API_KEY to your .env file and refresh the page, or use Private mode.")
        return key

    @staticmethod
    def _explain(error: Exception, model: str) -> str:
        """Turn an SDK error into a clear message. It never includes the error text, which could hold private data."""
        status = _status(error)
        if status == 429:
            return "Gemini's free limit has been reached. Wait a minute and try again, or switch to Private mode."
        if status in (400, 401, 403):
            return f"Gemini rejected the request (error {status}). Check that GEMINI_API_KEY in .env is correct."
        if status == 404:
            return f"Gemini doesn't know the model {model}. Check GEMINI_MODELS in config.py."
        if status == 503:
            return "Gemini is overloaded. Try again in a moment, or switch to Private mode."
        if status:
            return f"Gemini is having problems (error {status}). Try again in a moment, or switch to Private mode."
        if "timeout" in type(error).__name__.lower():
            return "Gemini took too long to answer. Try again in a moment, or switch to Private mode."
        return "Could not reach Gemini. Check your internet connection, or switch to Private mode."


def _status(error: BaseException | None) -> int | None:
    """Return the HTTP status of an SDK error, or None for connection problems."""
    return getattr(error, "status_code", None) or getattr(error, "code", None)


@lru_cache(maxsize=1)
def _gemini_client(api_key: str) -> genai.Client:
    """Create the client once per key. By default the SDK sends 5 requests on a rate-limit error,
    which would use up the free limit, so retries are off."""
    options = types.HttpOptions(
        timeout=config.GEMINI_TIMEOUT_SECONDS * 1000, retry_options=types.HttpRetryOptions(attempts=1)
    )
    return genai.Client(api_key=api_key, http_options=options)


class RapidRouterProvider:
    """Claude Haiku through RapidRouter, a paid service with the same API format as OpenAI."""

    mode = CLOUD
    name, sent_to = "Claude Haiku", "RapidRouter, which passes them to Anthropic"  # shown on the page

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self.spent = 0.0  # US dollars since the app started
        self._http = httpx.Client(base_url=config.RAPIDROUTER_URL, timeout=config.RAPIDROUTER_TIMEOUT_SECONDS, transport=transport)

    def check(self) -> None:
        self._key()

    def generate(self, system: str, prompt: str, schema: dict | None = None) -> str:
        request = {
            "model": config.RAPIDROUTER_MODEL,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "reasoning_effort": config.RAPIDROUTER_EFFORT,
            "max_tokens": config.RAPIDROUTER_MAX_TOKENS,
        }
        if schema:
            request["response_format"] = {"type": "json_schema", "json_schema": {"name": "reply", "strict": True, "schema": schema}}
        try:
            response = self._http.post("/chat/completions", json=request, headers={"Authorization": f"Bearer {self._key()}"})
        except httpx.TimeoutException as error:
            raise LLMError("RapidRouter took too long to answer. Try again in a moment, or switch to Private mode.") from error
        except httpx.HTTPError as error:
            raise LLMError("Could not reach RapidRouter. Check your internet connection, or switch to Private mode.") from error
        if response.is_error:
            raise LLMError(self._explain(response.status_code))
        reply = response.json()
        self.spent += reply.get("usage", {}).get("cost") or 0
        text = reply["choices"][0]["message"]["content"]
        if not text:
            raise LLMError("Claude Haiku returned an empty answer. Try rephrasing the question.")
        return text

    @staticmethod
    def _key() -> str:
        key = config.get_key("RAPIDROUTER_API_KEY")
        if not key:
            raise LLMError("No RapidRouter API key found. Add RAPIDROUTER_API_KEY to your .env file and refresh the page, or use Private mode.")
        return key

    @staticmethod
    def _explain(status: int) -> str:
        """Turn an error status into a clear message."""
        if status == 402:
            return "The RapidRouter credit is used up. Add credit on rapidrouter.ai, or remove RAPIDROUTER_API_KEY from .env to use Gemini."
        if status in (400, 401, 403):
            return f"RapidRouter rejected the request (error {status}). Check that RAPIDROUTER_API_KEY in .env is correct."
        if status == 404:
            return f"RapidRouter doesn't know the model {config.RAPIDROUTER_MODEL}. Check RAPIDROUTER_MODEL in config.py."
        if status == 429:
            return "RapidRouter's limit per minute has been reached. Wait a minute and try again, or switch to Private mode."
        return f"RapidRouter is having problems (error {status}). Try again in a moment, or switch to Private mode."


_starting = Lock()  # several threads can need Ollama at the same moment


def start_ollama() -> bool:
    """Start Ollama in the background if it is installed. Returns True once it answers. It keeps running after the app stops."""
    program = shutil.which("ollama")
    if not program:
        return False
    with _starting:
        deadline, started = time.monotonic() + config.OLLAMA_START_SECONDS, False
        while time.monotonic() < deadline:
            try:
                return httpx.get(f"{config.OLLAMA_URL}/api/version", timeout=2, trust_env=False).is_success
            except httpx.HTTPError:
                if not started:
                    # No window on Windows, and Ctrl+C in the app's terminal doesn't stop it
                    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
                    subprocess.Popen([program, "serve"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)
                    started = True
                time.sleep(0.3)
    return False


class OllamaProvider:
    """A model running on this laptop through Ollama. Nothing is sent to the internet."""

    mode = PRIVATE

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        # trust_env=False ignores proxy settings, so requests always go straight to this laptop.
        self._http = httpx.Client(base_url=config.OLLAMA_URL, trust_env=False, transport=transport)

    def check(self) -> None:
        installed = [model["name"] for model in self._send("GET", "/api/tags", timeout=5).get("models", [])]
        if config.OLLAMA_MODEL not in installed:
            raise LLMError(self._missing_model())

    def load(self) -> None:
        """Load the model without asking anything. This can take over a minute, so it is done before the first question."""
        options = {"num_ctx": config.OLLAMA_NUM_CTX}  # must match generate(), or Ollama loads the model again
        self._send("POST", "/api/generate", {"model": config.OLLAMA_MODEL, "keep_alive": config.OLLAMA_KEEP_ALIVE, "options": options})

    def generate(self, system: str, prompt: str, schema: dict | None = None) -> str:
        request = {
            "model": config.OLLAMA_MODEL,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "stream": False,
            "think": False,
            "keep_alive": config.OLLAMA_KEEP_ALIVE,
            "options": {"num_ctx": config.OLLAMA_NUM_CTX, "num_predict": config.OLLAMA_MAX_TOKENS, "temperature": 0},
        }
        if schema:
            request["format"] = schema
        text = self._send("POST", "/api/chat", request)["message"]["content"]
        if not text.strip():
            raise LLMError("The private model returned an empty answer. Try rephrasing the question.")
        return text

    def _send(
        self, method: str, path: str, body: dict | None = None, timeout: float = config.OLLAMA_TIMEOUT_SECONDS
    ) -> dict:
        """Call Ollama and turn its errors into clear messages."""
        try:
            try:
                response = self._http.request(method, path, json=body, timeout=timeout)
            except httpx.ConnectError:
                if not start_ollama():
                    raise
                response = self._http.request(method, path, json=body, timeout=timeout)
        except httpx.ConnectError as error:
            raise LLMError("Ollama isn't running, and it couldn't be started. Install it from ollama.com, or open the Ollama app and try again.") from error
        except httpx.TimeoutException as error:
            raise LLMError("The private model took too long to answer. Close other heavy apps and try again.") from error
        except httpx.HTTPError as error:
            raise LLMError("Lost the connection to Ollama. Restart the Ollama app and try again.") from error
        if response.status_code == 404:
            raise LLMError(self._missing_model())
        if response.is_error:
            raise LLMError(f"Ollama had a problem (error {response.status_code}). Restart the Ollama app and try again.")
        return response.json()

    @staticmethod
    def _missing_model() -> str:
        return f"The private model isn't downloaded. Run this in a terminal: ollama pull {config.OLLAMA_MODEL}"


class WithBackup:
    """Use the main provider, and the backup for the rest of the question once the main one fails."""

    def __init__(self, main: Provider, backup: Provider, on_backup: Callable[[], None] = lambda: None) -> None:
        self.mode = main.mode
        self.problem = ""  # why the backup was needed
        self._main, self._backup, self._on_backup = main, backup, on_backup

    def check(self) -> None:
        self._main.check()

    def generate(self, system: str, prompt: str, schema: dict | None = None) -> str:
        if not self.problem:
            try:
                return self._main.generate(system, prompt, schema)
            except LLMError as error:
                self.problem = str(error)
                self._on_backup()
        try:
            return self._backup.generate(system, prompt, schema)
        except LLMError as error:
            raise LLMError(f"{self.problem} The backup on this laptop didn't work either: {error}") from error

    def note(self) -> str:
        """Tell the user when the backup wrote the answer, and why."""
        reason = self.problem.split(". ")[0].rstrip(".")
        return f"{reason}, so the model on this laptop answered." if self.problem else ""


def cloud_service() -> type[RapidRouterProvider] | type[GeminiProvider]:
    """Claude Haiku answers in Cloud mode when there is a RapidRouter key. Otherwise Gemini does."""
    return RapidRouterProvider if config.get_key("RAPIDROUTER_API_KEY") else GeminiProvider


def get_provider(mode: str) -> Provider:
    """Return the provider for the mode the user picked."""
    return _create(OllamaProvider if mode == PRIVATE else cloud_service())


@lru_cache(maxsize=None)
def _create(provider: type[Provider]) -> Provider:
    """Create each provider once, so it keeps its connection and remembers which models are paused."""
    return provider()


def ask_text(provider: Provider, system: str, prompt: str) -> str:
    """Ask for a plain text reply."""
    return provider.generate(system, prompt).strip()


def ask_json(provider: Provider, system: str, prompt: str, reply_type: type[T]) -> T:
    """Ask for JSON and check it against reply_type. If it is invalid, retry once with the same provider."""
    schema = reply_type.model_json_schema()
    try:
        return reply_type.model_validate_json(provider.generate(system, prompt, schema))
    except ValidationError:
        retry = f"{prompt}\n\nYour last reply was not valid. Reply with only JSON that fits this schema: {schema}"
    try:
        return reply_type.model_validate_json(provider.generate(system, retry, schema))
    except ValidationError as error:
        raise LLMError("The AI model gave an answer in the wrong format twice. Try rephrasing the question.") from error
