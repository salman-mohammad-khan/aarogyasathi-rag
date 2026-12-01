"""Shared test setup: no test reaches Amazon Bedrock.

The pipeline asks a model (app.retrieval.rewrite.standalone_question) to turn a short follow-up into a complete
question. Tests replace it with "model unavailable" (None), so the word-rule fallback runs; tests/test_follow_up.py
tests the model path with fake model replies.
"""
import pytest

from app.retrieval import rewrite


@pytest.fixture(autouse=True)
def no_standalone_model(monkeypatch):
    monkeypatch.setattr(rewrite, "standalone_question", lambda previous, new: None)
