"""Shared test setup. No test here calls a real LLM: `llm` is a fake provider."""

import json
from pathlib import Path

import pytest

from docuseek import config
from docuseek.indexing import build_index, embed_file
from docuseek.loaders import load_pdf

SAMPLE_PDF = Path(__file__).parent.parent / "sample_data" / "bluepeak_handbook.pdf"


class FakeProvider:
    """Returns the given replies in order (the last one repeats) and records every prompt."""

    mode = "Cloud"

    def __init__(self) -> None:
        self.replies: list = [{}]
        self.prompts: list[str] = []

    def check(self) -> None:
        pass

    def generate(self, system: str, prompt: str, schema: dict | None = None) -> str:
        self.prompts.append(prompt)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return reply if isinstance(reply, str) else json.dumps(reply)


@pytest.fixture(autouse=True)
def no_real_key(monkeypatch, tmp_path):
    """Tests never see the real .env, so they can't use up the free limit."""
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


@pytest.fixture(scope="session")
def index():
    return build_index([embed_file(load_pdf(SAMPLE_PDF.read_bytes(), SAMPLE_PDF.name))])


@pytest.fixture
def llm():
    return FakeProvider()
