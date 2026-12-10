"""FastAPI application."""

import logging

from fastapi import FastAPI

from app.config import get_settings

settings = get_settings()
logging.basicConfig(
    level=settings.log_level.upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

app = FastAPI(title="Company Policy Q&A Assistant", version="0.1.0")


@app.get("/health")
def health() -> dict[str, str]:
    """Report that the service is up.

    Returns:
        Always {"status": "ok"}; it does not check the index or the language model.
    """
    return {"status": "ok"}
