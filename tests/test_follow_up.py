"""Follow-up questions (fix after the 2026-11-29 live test): a short message that continues the previous question
becomes one complete question before search, so the search and the answer model see the right topic.

The model is replaced by fakes; eval/followup_eval.py runs the same chats against the real model."""
import time

import pytest

from app import pipeline
from app.answer.chain import Answer
from app.core import kb, safety_llm
from app.core.session import Session
from app.retrieval.rewrite import STANDALONE_PROMPT, standalone_question  # the real function, not the test stub

kb.load()


class FakeAnswerer:
    def __init__(self):
        self.calls = []

    def answer(self, question, lang=None):
        self.calls.append((question, lang))
        return Answer(question=question, language=lang or "en", text="Answer [1].", status="answered",
                      query=question, sources=[{"n": 1, "title": "Guideline", "publisher": "MoHFW", "page": 1,
                                                "url": "https://example.gov.in/g.pdf"}])


@pytest.fixture()
def chat(monkeypatch):
    """Send messages in one session; `chat.model` maps (previous, new) -> the fake model's complete question."""
    monkeypatch.setattr(safety_llm, "start", lambda text: None)
    answerer, session, seen = FakeAnswerer(), Session("follow-up-test"), []

    def fake_model(previous, new):
        seen.append((previous, new))
        return send.model.get((previous, new))

    monkeypatch.setattr(pipeline.rewrite, "standalone_question", fake_model)

    def send(text):
        return pipeline.process_message(text, session, answerer)

    send.answerer, send.session, send.seen, send.model = answerer, session, seen, {}
    return send


# --- the pipeline uses the complete question ----------------------------------------------------------------------

def test_follow_up_is_searched_as_the_complete_question(chat):
    chat("How is malaria spread?")
    chat.model[("How is malaria spread?", "how to prevent it?")] = "How can malaria be prevented?"
    reply = chat("how to prevent it?")
    assert chat.answerer.calls[-1] == ("How can malaria be prevented?", "en")
    assert reply["meta"]["follow_up"] is True


def test_hindi_follow_up_keeps_hindi_as_the_answer_language(chat):
    chat("डेंगू के लक्षण क्या हैं?")
    chat.model[("डेंगू के लक्षण क्या हैं?", "बच्चों में क्या अलग होता है?")] = \
        "How are dengue symptoms different in children?"
    chat("बच्चों में क्या अलग होता है?")
    assert chat.answerer.calls[-1] == ("How are dengue symptoms different in children?", "hi")


def test_the_topic_carries_through_a_chain_of_follow_ups(chat):
    chat("What is chikungunya?")
    chat.model[("What is chikungunya?", "iske lakshan kya hai?")] = "What are the symptoms of chikungunya?"
    chat("iske lakshan kya hai?")
    # the saved question is now the complete one, so the third message still knows the topic
    chat.model[("What are the symptoms of chikungunya?", "इससे बचाव कैसे करें?")] = "How to prevent chikungunya?"
    chat("इससे बचाव कैसे करें?")
    assert chat.answerer.calls[-1] == ("How to prevent chikungunya?", "hi")


def test_a_message_naming_a_new_disease_is_not_sent_to_the_model(chat):
    chat("What are the symptoms of dengue?")
    chat("What is malaria?")
    assert chat.answerer.calls[-1][0] == "What is malaria?"
    assert len(chat.seen) == 0


def test_a_new_disease_with_it_is_still_checked(chat):
    chat("What is dengue?")
    chat.model[("What is dengue?", "is it the same as malaria?")] = "Is dengue the same as malaria?"
    chat("is it the same as malaria?")
    assert chat.answerer.calls[-1][0] == "Is dengue the same as malaria?"


def test_long_messages_are_not_sent_to_the_model(chat):
    chat("What are the symptoms of dengue?")
    long = "my neighbour told me that drinking a lot of water every single day keeps all illness away forever"
    chat(long)
    assert chat.answerer.calls[-1][0] == long and not chat.seen


def test_first_message_and_old_questions_skip_the_model(chat):
    chat("how to prevent it?")
    assert chat.answerer.calls[-1][0] == "how to prevent it?" and not chat.seen
    chat.session.set("last_question_at", time.time() - pipeline.FOLLOW_UP_WINDOW_S - 1)
    chat("is it contagious?")
    assert chat.answerer.calls[-1][0] == "is it contagious?" and not chat.seen


def test_model_unavailable_falls_back_to_the_word_rule_new_question_first(chat):
    chat("How is malaria spread?")
    chat("how to prevent it?")  # chat.model has no entry -> None, like a timeout
    assert chat.answerer.calls[-1][0] == "how to prevent it? (previous question: How is malaria spread?)"


def test_model_unavailable_and_no_follow_up_words_keeps_the_message(chat):
    chat("How is malaria spread?")
    chat("What is ORS?")
    assert chat.answerer.calls[-1][0] == "What is ORS?"


def test_emergency_clears_the_topic(chat):
    chat("What is dengue?")
    chat("mere papa ko seene mein dard ho raha hai")
    chat("how to prevent it?")
    assert not chat.seen


# --- the fallback word rule knows more follow-up words -------------------------------------------------------------

@pytest.mark.parametrize("text", ["इससे बचाव कैसे करें?", "isse kaise bache?", "yahi bacche ko bhi dena hai?",
                                  "bacchon mein kya hota hai?", "बच्चों में क्या अलग होता है?"])
def test_new_follow_up_words(text):
    assert pipeline.is_follow_up(text) is True


# --- reading the model's reply -------------------------------------------------------------------------------------

def test_the_prompt_contains_both_messages():
    prompts = []
    standalone_question("What is malaria?", "how to prevent it?", ask=lambda p: prompts.append(p) or "How?")
    assert "Previous question: What is malaria?" in prompts[0] and "New message: how to prevent it?" in prompts[0]
    assert "{previous}" in STANDALONE_PROMPT


@pytest.mark.parametrize("reply, expected", [
    ("How can malaria be prevented?", "How can malaria be prevented?"),
    ('"How can malaria be prevented?"', "How can malaria be prevented?"),
    ("**Question:** How can malaria be prevented?\n", "How can malaria be prevented?"),
    ("\nHow can malaria be prevented?\nExtra line", "How can malaria be prevented?"),
    ("", None),
    ("malaria se kaise bache aur kya kare", None),  # still Hinglish: not usable for search
    ("x" * 400, None),
])
def test_reply_parsing(reply, expected):
    assert standalone_question("prev", "new", ask=lambda p: reply) == expected


def test_model_error_returns_none():
    def broken(prompt):
        raise TimeoutError("slow")
    assert standalone_question("prev", "new", ask=broken) is None
