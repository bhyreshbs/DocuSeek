"""The pipeline without a UI: progress, removing documents, and showing evidence."""

import pytest

from docuseek.answering import excerpt, renumber
from docuseek.loaders import DocumentError
from docuseek.pipeline import Workspace
from docuseek.progress import Cancelled
from tests.conftest import SAMPLE_PDF

LEAVE = "How many days of annual leave do I get?"


@pytest.fixture(scope="module")
def loaded():
    workspace, seen = Workspace(), []
    document = workspace.add(SAMPLE_PDF.read_bytes(), SAMPLE_PDF.name, lambda *update: seen.append(update))
    return workspace, document, seen


def test_progress_has_stage_current_and_total(loaded):
    _, document, seen = loaded
    assert list(dict.fromkeys(stage for stage, _, _ in seen)) == ["reading", "splitting", "indexing"]
    assert [u for u in seen if u[0] == "reading"] == [("reading", i, 5) for i in range(1, 6)]
    assert seen[-1] == ("indexing", len(document.content.chunks), len(document.content.chunks))


def test_same_file_is_not_indexed_twice(loaded):
    with pytest.raises(DocumentError, match="already"):
        loaded[0].add(SAMPLE_PDF.read_bytes(), SAMPLE_PDF.name)


def test_removed_document_is_not_searched_and_undo_brings_it_back(loaded, llm):
    workspace, document, _ = loaded
    llm.replies = [{"answerable": True, "answer": "24 days [1].", "sources": [1]}]
    workspace.remove(document.id)
    assert "Add a document" in workspace.ask(llm, LEAVE, []).text
    assert llm.prompts == []
    workspace.restore(document.id)
    assert workspace.ask(llm, LEAVE, []).found


def test_stopping_prevents_the_llm_call(loaded, llm):
    def stop(stage, current, total):
        if stage == "checking":
            raise Cancelled

    with pytest.raises(Cancelled):
        loaded[0].ask(llm, LEAVE, [], stop)
    assert llm.prompts == []


def test_unsupported_file_gets_a_clear_message():
    with pytest.raises(DocumentError, match="PDF"):
        Workspace().add(b"a,b", "table.docx")


def test_citations_are_renumbered_to_match_the_source_list():
    assert renumber("A [2]. B [5][2]. C [2, 5]. D [9].", [2, 5]) == "A [1]. B [2] [1]. C [1][2]. D."


def test_excerpt_marks_the_sentence_behind_the_answer():
    passage = "Economy is standard. The meal allowance is $55 for domestic trips.\nAlcohol is not covered. Hotels cost more."
    before, key, after = excerpt(passage, "It is $55 for domestic trips [1].")
    assert key == "The meal allowance is $55 for domestic trips."
    assert (before, after) == ("Economy is standard.", "Alcohol is not covered.")
