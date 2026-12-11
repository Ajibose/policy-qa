"""Model client: one structured Anthropic call, retried on transient errors within a request deadline.

The SDK's own retries are turned off (max_retries=0) so that this module decides every retry and no
retry can run past the request's deadline. Only transient failures (rate limits, overload, server errors,
timeouts, connection errors) are retried; every other failure, including a reply that is empty, cut off,
refused or not valid against ModelReply, fails at once.

Run `python -m app.llm` for a one-request smoke test (needs ANTHROPIC_API_KEY).
"""

import asyncio
import logging
import random
import time

import anthropic
from anthropic import AsyncAnthropic
from pydantic import BaseModel, ValidationError

from app.config import Settings, get_settings

log = logging.getLogger(__name__)

MISSING_KEY_MESSAGE = "ANTHROPIC_API_KEY is not set. This service needs an Anthropic API key (see README)."

# HTTP statuses worth retrying, with their reason codes.
_TRANSIENT_STATUS = {
    408: "timeout",
    429: "rate_limited",
    500: "server_error",
    502: "server_error",
    503: "server_error",
    504: "server_error",
    529: "overloaded",
}
# Statuses that fail at once. 400 also covers spend-limit hits.
_PERMANENT_STATUS = {
    400: "bad_request",
    401: "auth",
    402: "billing",
    403: "permission",
    404: "not_found",
    409: "conflict",
    413: "too_large",
}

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
    """A point in time, on the monotonic clock, by which a request must be finished."""

    def __init__(self, seconds: float) -> None:
        """Start the deadline.

        Args:
            seconds: Seconds from now until the deadline.
        """
        self._end = time.monotonic() + seconds

    def remaining(self) -> float:
        """Return the seconds left until the deadline; negative once it has passed."""
        return self._end - time.monotonic()


class LLMError(Exception):
    """A model call failed.

    Attributes:
        reason: A short reason code, such as "rate_limited" or "invalid_reply".
    """

    def __init__(self, reason: str) -> None:
        """Store the reason code.

        Args:
            reason: A short reason code.
        """
        super().__init__(reason)
        self.reason = reason


class LLMTimeout(LLMError):
    """The request deadline left no time for another attempt."""


class LLMUnavailable(LLMError):
    """The model failed with a non-transient error, or transient errors used up every attempt."""


def _retry_after(exc: anthropic.APIStatusError) -> float | None:
    """The retry-after header in seconds, or None when it is absent or not a number."""
    value = exc.response.headers.get("retry-after")
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


def _classify(exc: Exception) -> tuple[str, bool, float | None]:
    """Map a failed call to (reason code, transient, retry-after seconds).

    Args:
        exc: An SDK status, connection or timeout error, or the TimeoutError of the per-attempt limit.

    Returns:
        The reason code, whether the error may be retried, and the server's requested wait if it sent one.
    """
    if isinstance(exc, anthropic.APIStatusError):
        status = exc.status_code
        if status in _TRANSIENT_STATUS:
            # The API can mark an error as not worth retrying even when its status usually is.
            transient = exc.response.headers.get("x-should-retry") != "false"
            return _TRANSIENT_STATUS[status], transient, _retry_after(exc)
        if status in _PERMANENT_STATUS:
            return _PERMANENT_STATUS[status], False, None
        return ("server_error" if status >= 500 else "client_error"), False, None
    # APITimeoutError is a subclass of APIConnectionError, so it is checked first.
    if isinstance(exc, anthropic.APITimeoutError | TimeoutError):
        return "timeout", True, None
    return "connection", True, None


def _read_reply(message: anthropic.types.Message) -> ModelReply:
    """Validate a finished message as a ModelReply.

    Stop reasons are checked before the text: a cut-off or refused reply is reported as such, not as
    invalid JSON.

    Raises:
        LLMUnavailable: With reason "refused", "truncated", "empty" or "invalid_reply".
    """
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
    """Sends one system + user message pair and returns a ModelReply, retrying transient errors."""

    def __init__(self, client: AsyncAnthropic, settings: Settings) -> None:
        """Wrap an SDK client.

        Args:
            client: The Anthropic client, built with max_retries=0.
            settings: Model, effort, output-token and retry settings.
        """
        self._client = client
        self._model = settings.anthropic_model
        self._effort = settings.anthropic_effort
        self._max_output_tokens = settings.llm_max_output_tokens
        self._call_timeout = settings.llm_call_timeout_seconds
        self._min_call = settings.llm_min_call_seconds
        self._max_attempts = settings.llm_max_attempts
        # The JSON schema the API constrains the reply to, in the form the SDK's parse() would send.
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
        reply, _ = await self._generate(system, user, deadline)
        return reply

    async def _generate(self, system: str, user: str, deadline: Deadline) -> tuple[ModelReply, int]:
        """Run generate() and also return the number of attempts made."""
        last_reason = "timeout"
        for attempt in range(1, self._max_attempts + 1):
            remaining = deadline.remaining()
            if remaining < self._min_call:
                raise self._failure(LLMTimeout(last_reason), attempt - 1)
            try:
                # wait_for bounds the whole attempt by wall clock; the HTTP timeout alone only bounds each
                # network wait, so a slow but steady response could outlive it.
                message = await asyncio.wait_for(
                    self._call(system, user), timeout=min(self._call_timeout, remaining)
                )
            except (anthropic.APIStatusError, anthropic.APIConnectionError, TimeoutError) as exc:
                reason, transient, retry_after = _classify(exc)
            else:
                try:
                    return _read_reply(message), attempt
                except LLMUnavailable as exc:
                    raise self._failure(exc, attempt) from exc

            last_reason = reason
            if not transient or attempt == self._max_attempts:
                raise self._failure(LLMUnavailable(reason), attempt)
            if retry_after is not None:
                wait = retry_after
            else:
                wait = 2 ** (attempt - 1) + random.uniform(0, _JITTER_SECONDS)
            # Sleeping is pointless if the next attempt could not get its minimum time afterwards.
            if wait + self._min_call > deadline.remaining():
                raise self._failure(LLMTimeout(reason), attempt)
            log.warning(
                "LLM attempt %d/%d failed (%s); retrying in %.2fs", attempt, self._max_attempts, reason, wait
            )
            await asyncio.sleep(wait)
        raise AssertionError("unreachable: the last attempt always returns or raises")

    async def _call(self, system: str, user: str) -> anthropic.types.Message:
        """Make one API call.

        messages.create with output_config.format is used instead of messages.parse: parse validates the
        JSON inside the call, so a cut-off or refused reply would surface only as a validation error.
        """
        return await self._client.messages.create(
            model=self._model,
            max_tokens=self._max_output_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": self._effort, "format": self._format},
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
        An LLMClient whose SDK client has its own retries turned off.

    Raises:
        RuntimeError: If ANTHROPIC_API_KEY is not set.
    """
    key = settings.anthropic_api_key
    if key is None or not key.get_secret_value():
        raise RuntimeError(MISSING_KEY_MESSAGE)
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
    """Send the fixed smoke request and print the reply, attempts and time taken."""
    settings = get_settings()
    client = build_llm_client(settings)
    start = time.monotonic()
    reply, attempts = await client._generate(
        _SMOKE_SYSTEM, _SMOKE_USER, Deadline(settings.request_deadline_seconds)
    )
    print(reply.model_dump_json(indent=2))
    print(f"attempts: {attempts}")
    print(f"seconds: {time.monotonic() - start:.2f}")


if __name__ == "__main__":
    logging.basicConfig(level=get_settings().log_level)
    asyncio.run(_smoke())
