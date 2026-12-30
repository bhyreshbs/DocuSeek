"""When the user asks for a web search: which part of the question goes online, and how both answers are put together."""

import pytest

from docuseek.router import answer_question
from docuseek.tables import Database
from docuseek.web_request import split_web_request
from docuseek.web_search import WebResult

NAMES = ["bluepeak_handbook.pdf", "sales.csv"]
WHO = "Who is Venom Tech?"


@pytest.mark.parametrize("question, online, rest", [
    ("What is this doc about and who is venom tech , search in online for details of venom tech", "who is venom tech and details of venom tech", "What is this doc about"),
    ("How much is the hotel limit in Porto, and search online for hotels in Porto", "hotels in Porto", "How much is the hotel limit in Porto"),
    ("What is this doc about and who is venom tech, search online", "who is venom tech", "What is this doc about"),
    ("Who is Venom Tech? Search online.", "Who is Venom Tech", ""),
    ("search the web for Venom Tech", "Venom Tech", ""),
    ("Can you search online who is Venom Tech?", "who is Venom Tech", ""),
    ("look up Venom Tech online", "Venom Tech", ""),
    ("Find details of Venom Tech on the internet", "details of Venom Tech", ""),
    ("do a web search for Venom Tech", "Venom Tech", ""),
    ("Summarise the handbook and search online for travel rules in Portugal", "travel rules in Portugal", "Summarise the handbook"),
])
def test_the_question_is_split(question, online, rest):
    assert split_web_request(question, NAMES) == (online, rest)


@pytest.mark.parametrize("question", [
    "What is the daily meal allowance?", "How many units were sold online?", "Find the online revenue in India", "Check how many units we sold online",
    "What does the handbook say about internet use?", "What is the web team's budget?", "Don't search online, what is Mars?", "Search the handbook for Mars",
    "search online for a summary of this document",  # only about the user's own file
])
def test_other_questions_dont_ask_for_the_web(question):
    assert split_web_request(question, NAMES) is None


@pytest.mark.parametrize("question", ["search online", "Search it online please", "google it", "Can you search the web?"])
def test_a_bare_request_means_the_previous_question_without_its_file_part(question):
    assert split_web_request(question, NAMES, f"What is this doc about and {WHO}") == ("Who is Venom Tech", "")
    assert split_web_request(question, NAMES) is None


def ask(llm, index, question, history=()):
    return answer_question(llm, question, index, Database(), [], list(history))


def reply(text):
    return {"answerable": True, "answer": text, "sources": [1]}


def test_file_and_web_answers_are_joined_with_their_own_sources(index, llm, web):
    web.results = [WebResult("Venom", "https://a.example", "a.example", "Venom Tech is a channel.")]
    llm.replies = [reply("It is a handbook [1]."), reply("Venom Tech is a channel [1].")]
    answer = ask(llm, index, "What is this doc about, and search online for Venom Tech")
    assert answer.found and answer.text == "It is a handbook [1]. Venom Tech is a channel [2]."
    assert [(source.kind, source.number) for source in answer.sources] == [("pdf", 1), ("web", 2)]
    assert web.queries == ["Venom Tech"]


def test_only_the_web_is_used_when_the_whole_question_asks_for_it(index, llm, web):
    web.results = [WebResult("Venom", "https://a.example", "a.example", "Venom Tech is a channel.")]
    llm.replies = [reply("A channel [1].")]
    assert ask(llm, index, "Search online for Venom Tech").sources[0].kind == "web" and len(llm.prompts) == 1
    ask(llm, index, "Search online for his YouTube channel", [(WHO, "A private answer")])
    assert web.queries[-1] == f"{WHO} his YouTube channel"


def test_the_file_answer_is_kept_when_the_web_search_fails(index, llm, web):
    llm.replies = [reply("It is a handbook [1].")]
    answer = ask(llm, index, "What is this doc about, and search online for Venom Tech")
    assert answer.found and answer.text.startswith("It is a handbook [1]. I couldn't search the web.")
