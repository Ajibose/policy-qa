import pytest
from fastapi.testclient import TestClient

from app.answer import REFUSAL_ANSWER, Answer
from app.citations import Citation
from app.llm import LLMTimeout, LLMUnavailable
from app.main import INVALID_QUESTION, create_app
from tests.conftest import FakeAnswerer

CITATION = Citation("04_business_travel_policy", "4", "Domestic hotels: maximum **NGN 80,000 per night**.")
ANSWERED = Answer(answered=True, answer="Yes, it is within the limit.", citations=(CITATION,))


def _post(answerer: FakeAnswerer, **kwargs):
    with TestClient(create_app(answerer=answerer), raise_server_exceptions=False) as client:
        return client.post("/ask", **kwargs)


def test_answered_has_contract_shape_and_echoes_question():
    answerer = FakeAnswerer(ANSWERED)
    question = "  Is NGN 70,000 per night within the hotel limit?  "
    response = _post(answerer, json={"question": question, "extra": 1})

    assert response.status_code == 200
    body = response.json()
    assert list(body) == ["question", "answered", "answer", "citations"]
    assert body == {
        "question": question,
        "answered": True,
        "answer": "Yes, it is within the limit.",
        "citations": [{"doc_id": CITATION.doc_id, "section": CITATION.section, "quote": CITATION.quote}],
    }
    assert list(body["citations"][0]) == ["doc_id", "section", "quote"]
    assert answerer.questions == [question]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"json": {}},
        {"json": {"question": 42}},
        {"json": {"question": ""}},
        {"json": {"question": "   "}},
        {"json": {"question": "a" * 1001}},
        {"content": b"not json", "headers": {"Content-Type": "application/json"}},
    ],
    ids=["missing", "number", "empty", "whitespace", "too-long", "not-json"],
)
def test_invalid_input_is_422_without_answering(kwargs):
    answerer = FakeAnswerer(ANSWERED)
    response = _post(answerer, **kwargs)

    assert response.status_code == 422
    assert response.json() == {"error": INVALID_QUESTION}
    assert answerer.questions == []


def test_1000_characters_is_accepted():
    assert _post(FakeAnswerer(ANSWERED), json={"question": "a" * 1000}).status_code == 200


def test_refusal_is_200_with_no_citations():
    response = _post(FakeAnswerer(), json={"question": "Can I bring my dog to the office?"})

    assert response.status_code == 200
    assert response.json() == {
        "question": "Can I bring my dog to the office?",
        "answered": False,
        "answer": REFUSAL_ANSWER,
        "citations": [],
    }


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (LLMTimeout("timeout"), "The request timed out."),
        (LLMUnavailable("http_529"), "The answer service is unavailable."),
        (RuntimeError("boom"), "Internal error."),
    ],
    ids=["timeout", "unavailable", "unexpected"],
)
def test_failures_are_500(error, message):
    response = _post(FakeAnswerer(error), json={"question": "How much leave do I get?"})

    assert response.status_code == 500
    assert response.json() == {"error": message}


def test_unknown_route_is_404(client):
    response = client.get("/nope")
    assert response.status_code == 404
    assert response.json() == {"error": "Not Found"}


def test_get_ask_is_405(client):
    response = client.get("/ask")
    assert response.status_code == 405
    assert response.json() == {"error": "Method Not Allowed"}
