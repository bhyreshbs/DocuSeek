"""Search quality on the sample PDF, using the real local models."""

import pytest

from docuseek.retrieval import merge_rankings, search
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
