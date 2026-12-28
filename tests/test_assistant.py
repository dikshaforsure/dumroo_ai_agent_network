"""The personal assistant: it may greet, ask and explain the app. Everything else is passed on, whatever its AI would like to do."""
import ast
from pathlib import Path

import pytest

from assistant import mind


class Ai:
    """Gives the prepared choices, one after the other, and then the last one again."""

    def __init__(self, *choices):
        self.choices, self.talks = list(choices), []

    def act(self, model, messages, tools):
        self.talks.append(messages)
        name, arguments = self.choices.pop(0) if len(self.choices) > 1 else self.choices[0]
        return {"name": name, "arguments": arguments}


def say(text, kind="greeting"):
    return "reply", {"kind": kind, "text": text}


PASS_ON = ("pass_on", {"goal": " Work out 15% of 80 ", "use_last_result": False})
PASSED = {"goal": "Work out 15% of 80", "use_last_result": False}


@pytest.mark.parametrize("choice", [say("Hello! What do you need?"), say("For which class is the quiz?", "question"), say("यह किस कक्षा के लिए है?", "question"),
                                    say("Your main agent gets the first look at each request.", "about_app")])
def test_what_it_may_say_itself(choice):
    ai = Ai(choice)
    assert mind.decide(ai, "Hi", []) == {"reply": choice[1]["text"]} and len(ai.talks) == 1


@pytest.mark.parametrize("answer", [say("It is 12.", "about_app"), say("Is it 12?", "question"), say("Here is a poem about rain", "question"), say("Once upon a time " * 30), say("Twelve", "answer"),
                                    say(""), ("reply", {}), ("pass_on", {"goal": ""}), ("something", {})])
def test_an_answer_of_its_own_is_refused_and_the_request_is_passed_on(answer):
    ai = Ai(answer, PASS_ON)
    assert mind.decide(ai, "What is 15% of 80?", []) == PASSED
    assert "refused" in ai.talks[1][-1]["content"] and ai.talks[1][-1]["content"].startswith("What is 15% of 80?")


def test_if_it_insists_the_words_of_the_person_are_passed_on_unchanged():
    ai = Ai(say("It is 12."))
    assert mind.decide(ai, "What is 15% of 80?", []) == {"goal": "What is 15% of 80?", "use_last_result": False} and len(ai.talks) == mind.TRIES


def test_it_may_repeat_a_number_from_the_chat():
    earlier = [{"role": "user", "content": "Make a quiz for class 6"}]
    assert "reply" in mind.decide(Ai(say("Shall class 6 get easier questions?", "question")), "Hmm", earlier)


def test_a_short_solution_in_words_still_gets_through():
    """The honest limit: code can't tell every answer from small talk. The prompt forbids it, but this is not a guarantee."""
    assert mind.decide(Ai(say("Paris, of course!")), "What is the capital of France?", []) == {"reply": "Paris, of course!"}


def test_it_knows_nothing_of_the_network():
    names = set()
    for node in ast.walk(ast.parse(Path(mind.__file__).read_text(encoding="utf-8"))):
        names |= {alias.name for alias in node.names} if isinstance(node, ast.Import) else {node.module} if isinstance(node, ast.ImportFrom) else set()
    assert names == {"re", "llm"}
