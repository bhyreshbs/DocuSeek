"""The Cloud / Private switch."""

from docuseek.llm import CLOUD, PRIVATE
from docuseek.router import Answer
from docuseek.ui import Turn, history_for


def test_private_turns_are_never_sent_to_the_cloud():
    turns = [Turn("q1", Answer("a1", True), CLOUD), Turn("q2", Answer("secret", True), PRIVATE)]
    assert history_for(CLOUD, turns) == [("q1", "a1")]
    assert history_for(PRIVATE, turns) == [("q1", "a1"), ("q2", "secret")]
