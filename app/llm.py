"""Model client: one structured Anthropic call, retried on transient errors within a request deadline.

Run `python -m app.llm` for a one-request smoke test (needs an ANTHROPIC_API_KEY).
"""

import asyncio
import logging
import random
import time

import anthropic
from anthropic import AsyncAnthropic
from pydantic import BaseModel, ValidationError

from app.config import (
    LLM_CALL_TIMEOUT_SECONDS,
    LLM_MAX_ATTEMPTS,
    LLM_MAX_OUTPUT_TOKENS,
    LLM_MIN_CALL_SECONDS,
    REQUEST_DEADLINE_SECONDS,
    Settings,
    get_settings,
)

log = logging.getLogger(__name__)

MISSING_KEY_MESSAGE = "ANTHROPIC_API_KEY is not set. This service needs an Anthropic API key."

_RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504, 529}

# Maximum random seconds added to a backoff wait, so that clients failing together do not retry together.
_JITTER_SECONDS = 0.25


class ModelReply(BaseModel):
    """The structured reply the model must return.

    Attributes:
        answered: Whether the sources contained the answer.
        answer: The answer text.
        citations: Labels of the cited sentences, such as "S7".
    """

    answered: bool
    answer: str
    citations: list[str]


class Deadline:
    """A point in time, on the monotonic clock, by which a request must be finished.

    Args:
        seconds: Seconds from now until the deadline.
    """

    def __init__(self, seconds: float) -> None:
        self._end = time.monotonic() + seconds

    def remaining(self) -> float:
        """Return the seconds left until the deadline; negative once it has passed."""
        return self._end - time.monotonic()


class LLMError(Exception):
    """A model call failed.

    Args:
        reason: A short reason code, such as "http_429" or "invalid_reply".

    Attributes:
        reason: The reason code.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class LLMTimeout(LLMError):
    """The request deadline left no time for another attempt."""


class LLMUnavailable(LLMError):
    """The model failed with a non-transient error, or transient errors used up every attempt."""


def _classify(exc: Exception) -> tuple[str, bool, float | None]:
    """Map a failed call to (reason code, retryable, retry-after seconds or None)."""
    if isinstance(exc, anthropic.APIStatusError):
        status = exc.status_code
        # The API can mark an error as not worth retrying even when its status usually is.
        retryable = status in _RETRYABLE_STATUS and exc.response.headers.get("x-should-retry") != "false"
        try:
            retry_after = max(0.0, float(exc.response.headers["retry-after"]))
        except (KeyError, ValueError):
            retry_after = None
        return f"http_{status}", retryable, retry_after
    # APITimeoutError is a subclass of APIConnectionError, so it is checked first.
    if isinstance(exc, anthropic.APITimeoutError | TimeoutError):
        return "timeout", True, None
    return "connection", True, None


def _read_reply(message: anthropic.types.Message) -> ModelReply:
    """Validate a finished message as a ModelReply, raising LLMUnavailable for a broken reply."""
    if message.stop_reason == "refusal":
        raise LLMUnavailable("refused")
    if message.stop_reason == "max_tokens":
        raise LLMUnavailable("truncated")
    # With thinking on, the content also holds thinking blocks; the reply is in the text blocks.
    text = "".join(block.text for block in message.content if block.type == "text")
    if not text.strip():
        raise LLMUnavailable("empty")
    try:
        return ModelReply.model_validate_json(text)
    except ValidationError as exc:
        raise LLMUnavailable("invalid_reply") from exc


class LLMClient:
    """Sends one system + user message pair and returns a ModelReply, retrying transient errors.

    Args:
        client: The Anthropic client, built with its own retries off.
        settings: The service settings; the model ID and effort are read from them.
    """

    def __init__(self, client: AsyncAnthropic, settings: Settings) -> None:
        self._client = client
        self._settings = settings
        self._format = {"type": "json_schema", "schema": anthropic.transform_schema(ModelReply)}

    async def generate(self, system: str, user: str, deadline: Deadline) -> ModelReply:
        """Ask the model and return its validated reply.

        Args:
            system: The system message.
            user: The user message.
            deadline: The request's deadline; no attempt starts with less than LLM_MIN_CALL_SECONDS left.

        Returns:
            The reply, validated against ModelReply.

        Raises:
            LLMTimeout: The deadline left no time for another attempt.
            LLMUnavailable: A non-transient error or broken reply, or transient errors on every attempt.
        """
        last_reason = "timeout"
        for attempt in range(1, LLM_MAX_ATTEMPTS + 1):
            remaining = deadline.remaining()
            if remaining < LLM_MIN_CALL_SECONDS:
                raise self._failure(LLMTimeout(last_reason), attempt - 1)
            try:
                # wait_for bounds the attempt by wall clock; the HTTP timeout only bounds each network wait.
                message = await asyncio.wait_for(
                    self._call(system, user), timeout=min(LLM_CALL_TIMEOUT_SECONDS, remaining)
                )
            except (anthropic.APIStatusError, anthropic.APIConnectionError, TimeoutError) as exc:
                reason, retryable, retry_after = _classify(exc)
            else:
                try:
                    return _read_reply(message)
                except LLMUnavailable as exc:
                    raise self._failure(exc, attempt) from exc

            last_reason = reason
            if not retryable or attempt == LLM_MAX_ATTEMPTS:
                raise self._failure(LLMUnavailable(reason), attempt)
            if retry_after is not None:
                wait = retry_after
            else:
                wait = 2 ** (attempt - 1) + random.uniform(0, _JITTER_SECONDS)
            # Sleeping is pointless if the next attempt could not get its minimum time afterwards.
            if wait + LLM_MIN_CALL_SECONDS > deadline.remaining():
                raise self._failure(LLMTimeout(reason), attempt)
            log.warning(
                "LLM attempt %d/%d failed (%s); retrying in %.2fs", attempt, LLM_MAX_ATTEMPTS, reason, wait
            )
            await asyncio.sleep(wait)
        raise AssertionError("unreachable: the last attempt always returns or raises")

    async def _call(self, system: str, user: str) -> anthropic.types.Message:
        """Make one API call."""
        # create + output_config.format rather than parse: parse validates the JSON inside the call, so a
        # cut-off or refused reply would surface only as a validation error.
        return await self._client.messages.create(
            model=self._settings.anthropic_model,
            max_tokens=LLM_MAX_OUTPUT_TOKENS,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": self._settings.anthropic_effort, "format": self._format},
        )

    def _failure(self, error: LLMError, attempts: int) -> LLMError:
        """Log a final failure at ERROR and return the error for raising."""
        log.error("LLM request failed after %d attempt(s): %s", attempts, error.reason)
        return error


def build_llm_client(settings: Settings) -> LLMClient:
    """Build the model client from the settings.

    Args:
        settings: The service settings; ANTHROPIC_API_KEY must be set.

    Returns:
        An LLMClient that makes every retry decision itself.

    Raises:
        RuntimeError: If ANTHROPIC_API_KEY is not set.
    """
    key = settings.anthropic_api_key
    if key is None or not key.get_secret_value():
        raise RuntimeError(MISSING_KEY_MESSAGE)
    # max_retries=0: the SDK must not retry on its own, so no retry can run past the request deadline.
    client = AsyncAnthropic(api_key=key.get_secret_value(), max_retries=0)
    return LLMClient(client, settings)


_SMOKE_SYSTEM = (
    "Answer the question using only the labelled sources. Set answered to false if they do not contain "
    "the answer. List the labels of the sentences you used in citations."
)
_SMOKE_USER = (
    "Source: Leave Policy\n"
    "[S1] Full-time employees receive 20 days of paid annual leave per year.\n"
    "[S2] Unused leave expires on 31 March of the following year.\n\n"
    "Question: How many days of paid annual leave do full-time employees get?"
)


async def _smoke() -> None:
    """Send the fixed smoke request and print the reply and the time taken."""
    settings = get_settings()
    client = build_llm_client(settings)
    start = time.monotonic()
    reply = await client.generate(_SMOKE_SYSTEM, _SMOKE_USER, Deadline(REQUEST_DEADLINE_SECONDS))
    print(reply.model_dump_json(indent=2))
    print(f"seconds: {time.monotonic() - start:.2f}")


if __name__ == "__main__":
    logging.basicConfig(level=get_settings().log_level)
    asyncio.run(_smoke())
