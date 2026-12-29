"""Shared test setup. No test calls a real LLM: `fake_gemini` stands in for it."""

import json
from pathlib import Path

import pytest

from docuseek import llm
from docuseek.indexing import build_index, embed_file
from docuseek.loaders import load_pdf

SAMPLE_PDF = Path(__file__).parent.parent / "sample_data" / "bluepeak_handbook.pdf"


@pytest.fixture(scope="session")
def index():
    return build_index([embed_file(load_pdf(SAMPLE_PDF.read_bytes(), SAMPLE_PDF.name))])


@pytest.fixture
def fake_gemini(monkeypatch):
    """Set the reply with fake_gemini.reply = {...}; prompts are recorded in fake_gemini.prompts."""

    class Fake:
        reply: dict = {}
        prompts: list[str] = []

        def __call__(self, prompt: str) -> str:
            self.prompts.append(prompt)
            return json.dumps(self.reply)

    fake = Fake()
    fake.prompts = []
    monkeypatch.setattr(llm, "call_gemini", fake)
    return fake
