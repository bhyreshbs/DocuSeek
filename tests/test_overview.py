"""Questions about a whole file, such as "What is this document about?"."""

import pytest

from docuseek import config
from docuseek.indexing import Chunk
from docuseek.loaders import Sheet
from docuseek.overview import is_about_files, is_overview, named_files, pick_passages, without_names
from docuseek.retrieval import Hit
from docuseek.router import answer_question
from docuseek.tables import Database

NAMES = ["Syllabus -portions_highlighted.pdf", "sales.csv"]
NOT_THERE = {"answerable": False, "answer": "", "sources": []}


@pytest.mark.parametrize("question", [
    "What is Syllabus -portions_highlighted.pdf about?", "what is syllabus portions highlighted about", "What is sales.csv about?",
    "what is the document about", "What is this about?", "what's it about", "What does this PDF cover?", "summarize", "Summarise it please",
    "give me a summary", "Can you give me a short overview of this document?", "explain this file", "What is in the document?", "main topics of the pdf",
])
def test_questions_about_a_whole_file(question):
    assert is_overview(question, NAMES, follow_up=False)


@pytest.mark.parametrize("question", [
    "What is the daily meal allowance?", "What does the document say about remote work?", "What is the average sales amount?",
    "Summarize the leave policy", "What is module 2 about?", "How many rows are in sales.csv?", "Explain Turing machines",
])
def test_other_questions_are_searched_as_usual(question):
    assert not is_overview(question, NAMES, follow_up=False)


def test_summarise_it_in_a_follow_up_means_the_last_answer():
    assert not is_overview("Summarise it", NAMES, follow_up=True)
    assert is_overview("Summarise this document", NAMES, follow_up=True)


def test_file_names_are_kept_out_of_the_search():
    assert without_names("What are the modules in syllabus -portions_highlighted.pdf?", NAMES) == "What are the modules in the document?"


def test_passages_come_from_the_whole_file_and_every_file():
    long, short = [Chunk("a.pdf", n, f"a{n}") for n in range(1, 41)], [Chunk("b.pdf", 1, "b1")]
    picked = [hit.chunk for hit in pick_passages(long + short, [Hit(long[34], 5.0)])]
    pages = [chunk.page for chunk in picked if chunk.file_name == "a.pdf"]
    assert pages[0] == 1 and 35 in pages and pages == sorted(pages) and any(10 < page < 30 for page in pages)
    assert short[0] in picked and len(picked) <= config.OVERVIEW_PASSAGES


def test_overview_reads_the_file_and_never_goes_online(index, llm, web):
    llm.replies = [{"answerable": True, "answer": "It is a handbook [1].", "sources": [1]}]
    answer = answer_question(llm, "What is bluepeak_handbook.pdf about?", index, Database(), [], [])
    assert answer.found and answer.sources[0].page == 1
    assert llm.prompts[0].count("<passage ") == len(index.chunks) and "one single document" in llm.prompts[0]
    llm.replies = [NOT_THERE]
    assert not answer_question(llm, "What is this document about?", index, Database(), [], []).found
    assert web.queries == []


def test_questions_that_point_at_the_files_never_go_online(index, llm, web):
    llm.replies = [NOT_THERE]
    answer = answer_question(llm, "Does this document mention Mars?", index, Database(), [], [])
    assert answer.text == "I couldn't find the answer in your documents." and web.queries == []
    assert not is_about_files("Who won the 2022 World Cup?", NAMES)


def test_overview_of_tables_lists_every_sheet(llm, web):
    database = Database()
    tables = database.add("staff's.xlsx", [Sheet("People", ["name", "city"], [["Ana", "Porto"], ["Bo", "Pune"]], False), Sheet("Budgets", ["team", "budget"], [["Sales", "5"]], False)])
    llm.replies = [{"answerable": True, "answer": "Staff and budgets [1].", "sources": [1]}]
    source = answer_question(llm, "What is this file about?", None, database, tables, []).sources[0]
    assert source.rows == [["staff's.xlsx, People", 2, "name, city"], ["staff's.xlsx, Budgets", 1, "team, budget"]]
    assert [place.sheet for place in source.places] == [0, 1]


@pytest.mark.parametrize("question", [
    "Is there any lab work in the syllabus?", "is there any lab in the Biology syllabus", "Summarise the handbook", "What does my contract say about notice?",
])
def test_the_syllabus_means_the_users_file(question):
    assert is_about_files(question, ["bluepeak_handbook.pdf", "scan0042.pdf"])


@pytest.mark.parametrize("question", ["Who won the 2022 FIFA World Cup?", "What is the capital of France?", "How do I write a report?"])
def test_general_questions_may_go_online(question):
    assert not is_about_files(question, ["bluepeak_handbook.pdf", "sales.csv"])


def test_one_word_of_the_name_picks_the_right_file():
    assert named_files("Summarise the handbook", ["bluepeak_handbook.pdf", "NEET-UG-Syllabus.pdf"]) == ["bluepeak_handbook.pdf"]
    assert named_files("How do I get a handbook?", ["bluepeak_handbook.pdf"]) == []


def test_an_empty_answer_is_asked_for_again(index, llm):
    llm.replies = [{"answerable": True, "answer": "", "sources": []}, {"answerable": True, "answer": "It is a handbook [1].", "sources": [1]}]
    assert answer_question(llm, "Summarise the handbook", index, Database(), [], []).found
    assert len(llm.prompts) == 2
