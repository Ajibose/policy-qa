"""FastAPI application: GET /health and POST /ask, with every error returned as {"error": "..."}."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.answer import Answerer
from app.config import REQUEST_DEADLINE_SECONDS, get_settings
from app.llm import Deadline, LLMTimeout, LLMUnavailable

settings = get_settings()
logging.basicConfig(
    level=settings.log_level.upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
# The HTTP clients log one INFO line per request: httpx2 for every model call (the answer step already
# logs one line per question) and httpx for every file fetched during the model download on first start.
logging.getLogger("httpx2").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)

log = logging.getLogger(__name__)

INVALID_QUESTION = "question must be a non-empty string of at most 1000 characters"


class AskRequest(BaseModel):
    """The body of POST /ask. Extra fields are ignored.

    Attributes:
        question: 1-1000 characters, not only whitespace. Kept exactly as received.
    """

    question: str = Field(min_length=1, max_length=1000)

    @field_validator("question")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        """Reject a question of only whitespace, without changing the value."""
        if not value.strip():
            raise ValueError("question is blank")
        return value


def _error(status: int, message: str, headers: dict[str, str] | None = None) -> JSONResponse:
    """A JSON error response in the contract's {"error": "..."} shape."""
    return JSONResponse(status_code=status, content={"error": message}, headers=headers)


def create_app(answerer: Answerer | None = None) -> FastAPI:
    """Build the application.

    Args:
        answerer: The answerer to serve. None builds the real one from the settings at startup, so a
            missing key or a model that cannot load stops startup before any request is accepted.

    Returns:
        The FastAPI application.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.answerer = answerer if answerer is not None else Answerer.from_settings(settings)
        yield

    app = FastAPI(title="Company Policy Q&A Assistant", version="0.1.0", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Covers a missing or invalid question and a body that is not a JSON object.
        return _error(422, INVALID_QUESTION)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        # Headers are kept: a 405 must still say which methods are allowed.
        return _error(exc.status_code, str(exc.detail), exc.headers)

    @app.get("/health")
    def health() -> dict[str, str]:
        """Report that the service is up.

        The answerer is built before the server accepts requests, so a response here means /ask is ready.

        Returns:
            Always {"status": "ok"}.
        """
        return {"status": "ok"}

    @app.post("/ask")
    async def ask(body: AskRequest, request: Request) -> JSONResponse:
        """Answer a policy question with citations.

        Args:
            body: The validated request body.
            request: The request, for the answerer on app.state.

        Returns:
            200 with question, answered, answer and citations; 500 with {"error": ...} on any failure,
            never a 200 refusal.
        """
        deadline = Deadline(REQUEST_DEADLINE_SECONDS)
        try:
            result = await request.app.state.answerer.answer(body.question, deadline)
        except LLMTimeout:
            return _error(500, "The request timed out.")
        except LLMUnavailable:
            return _error(500, "The answer service is unavailable.")
        except Exception:
            log.exception("unexpected error while answering")
            return _error(500, "Internal error.")
        return JSONResponse(
            {
                "question": body.question,
                "answered": result.answered,
                "answer": result.answer,
                "citations": [
                    {"doc_id": c.doc_id, "section": c.section, "quote": c.quote} for c in result.citations
                ],
            }
        )

    return app


app = create_app()
