"""Search quality on the sample PDF, using the real local models."""

import pytest

from docuseek import config
from docuseek.indexing import Chunk, DocumentIndex
from docuseek.retrieval import Hit, fill_gaps, merge_rankings, mix_orders, search
from docuseek.router import is_relevant, search_text


@pytest.mark.parametrize("question, page", [
    ("Who founded the company?", 1),
    ("How many days of annual leave do I get?", 2),
    ("dad time off for new baby", 2),
    ("Can I fly business class?", 3),
    ("What do I do if my laptop is stolen?", 4),
    ("What was wrong with batch E-417?", 5),
])
def test_best_result_is_the_right_page(index, question, page):
    hits = search(index, question)
    assert hits[0].chunk.page == page
    assert is_relevant(hits)


@pytest.mark.parametrize("question", ["Who won the 2022 World Cup?", "How do I install Python?"])
def test_unrelated_question_is_filtered_out(index, question):
    assert not is_relevant(search(index, question))


def test_chunk_found_by_both_searches_wins():
    assert merge_rankings([[1, 2], [2, 3]])[0] == 2


def test_follow_up_searches_with_the_previous_question(index):
    history = [("What is the daily meal allowance?", "It is $55 for domestic trips [1].")]
    text = search_text("And for international ones?", history)
    assert "meal allowance" in text
    assert search(index, text)[0].chunk.page == 3
    assert search_text("Who founded Bluepeak?", history) == "Who founded Bluepeak?"


def _index(pages):
    return DocumentIndex([Chunk("long.pdf", page, f"text of page {page}") for page in pages], None, None)


def test_a_list_also_reads_the_pages_between_the_matches():
    index = _index(range(1, 21))
    hits = [Hit(index.chunks[page - 1], 1.0) for page in (17, 13, 15, 2)]
    assert [hit.chunk.page for hit in fill_gaps(index, hits)] == [2, 13, 14, 15, 16, 17]


def test_a_list_never_reads_more_than_the_limit():
    chunks = [Chunk("long.pdf", page, f"part {part} of page {page}") for page in range(1, 12) for part in range(5)]
    hits = [Hit(chunk, 1.0) for chunk in chunks[::10][: config.TOP_K]]
    assert len(fill_gaps(DocumentIndex(chunks, None, None), hits)) == config.TOP_K_LIST


def test_an_unsure_reranker_rarely_hides_the_first_match():
    chunks = _index(range(1, 21)).chunks
    ranked = [Hit(chunk, -5.0) for chunk in [*chunks[1:12], chunks[0], *chunks[12:]]]  # the first match drops to 12th
    assert chunks[0] in [hit.chunk for hit in mix_orders(ranked, chunks)[: config.TOP_K_UNSURE]]


def test_more_passages_are_read_only_when_the_reranker_is_unsure(monkeypatch):
    index = _index(range(1, 21))
    monkeypatch.setattr("docuseek.retrieval.vector_search", lambda *_: list(range(20)))
    monkeypatch.setattr("docuseek.retrieval.keyword_search", lambda *_: [])
    for score, count in ((3.0, config.TOP_K), (-3.0, config.TOP_K_UNSURE)):
        monkeypatch.setattr("docuseek.retrieval.get_reranker", lambda: type("Fake", (), {"predict": lambda self, pairs: [score] * len(pairs)})())
        assert len(search(index, "Anything")) == count


def test_reranker_can_be_turned_off(index, monkeypatch):
    monkeypatch.setattr(config, "USE_RERANKER", False)
    monkeypatch.setattr("docuseek.retrieval.get_reranker", lambda: pytest.fail("the reranker was used"))
    assert search(index, "What is the daily meal allowance?")[0].chunk.page == 3
