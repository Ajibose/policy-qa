import asyncio
import logging
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from app import llm
from app.config import LLM_MAX_ATTEMPTS, REQUEST_DEADLINE_SECONDS, Settings
from app.llm import (
    MISSING_KEY_MESSAGE,
    Deadline,
    LLMClient,
    LLMTimeout,
    LLMUnavailable,
    ModelReply,
    build_llm_client,
)

REPLY = ModelReply(answered=True, answer="20 days.", citations=["S1"])


def _settings(**overrides) -> Settings:
    # _env_file=None keeps a developer's .env out of the tests.
    return Settings(_env_file=None, **overrides)


def _status_error(status: int) -> anthropic.APIStatusError:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(status, request=request)
    return anthropic.APIStatusError("fake error", response=response, body=None)


def _message(reply: ModelReply) -> SimpleNamespace:
    return SimpleNamespace(
        stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text=reply.model_dump_json())],
    )


class FakeMessages:
    """Stands in for client.messages: each call takes the next outcome (exception or message)."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    async def create(self, **kwargs):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _client(outcomes) -> tuple[LLMClient, FakeMessages]:
    messages = FakeMessages(outcomes)
    return LLMClient(SimpleNamespace(messages=messages), _settings()), messages


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    async def instant(_seconds):
        return None

    monkeypatch.setattr(llm.asyncio, "sleep", instant)


def test_overloaded_then_success_retries_once(caplog):
    client, messages = _client([_status_error(529), _message(REPLY)])

    with caplog.at_level(logging.WARNING, logger="app.llm"):
        reply = asyncio.run(client.generate("system", "user", Deadline(50)))

    assert reply == REPLY
    assert messages.calls == 2
    retries = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(retries) == 1
    assert "http_529" in retries[0].getMessage()


def test_auth_error_is_not_retried():
    client, messages = _client([_status_error(401), _message(REPLY)])

    with pytest.raises(LLMUnavailable) as err:
        asyncio.run(client.generate("system", "user", Deadline(50)))

    assert err.value.reason == "http_401"
    assert messages.calls == 1


def test_transient_errors_stop_after_max_attempts():
    client, messages = _client([_status_error(503)] * 10)

    with pytest.raises(LLMUnavailable) as err:
        asyncio.run(client.generate("system", "user", Deadline(50)))

    assert err.value.reason == "http_503"
    assert messages.calls == LLM_MAX_ATTEMPTS


def test_too_little_time_left_makes_no_call():
    client, messages = _client([_message(REPLY)])

    with pytest.raises(LLMTimeout):
        asyncio.run(client.generate("system", "user", Deadline(1)))

    assert messages.calls == 0


def test_missing_key_refuses_to_build(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY") as err:
        build_llm_client(_settings())

    assert str(err.value) == MISSING_KEY_MESSAGE


def test_request_deadline_leaves_margin_under_contract_limit():
    # The contract allows 60 s per request.
    assert REQUEST_DEADLINE_SECONDS <= 55
