from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.answer import REFUSAL_ANSWER, Answer
from app.main import create_app

REFUSAL = Answer(answered=False, answer=REFUSAL_ANSWER, citations=())


class FakeAnswerer:
    """Stands in for Answerer: returns (or raises) a fixed outcome and records every question."""

    def __init__(self, outcome=REFUSAL):
        self.outcome = outcome
        self.questions: list[str] = []

    async def answer(self, question, deadline):
        self.questions.append(question)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


@pytest.fixture
def client() -> Iterator[TestClient]:
    # A fake answerer, so no test loads the models or needs an API key.
    with TestClient(create_app(answerer=FakeAnswerer())) as c:
        yield c
