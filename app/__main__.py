"""Entry point: `python -m app` starts the API server."""

import uvicorn

from app.config import get_settings


def main() -> None:
    """Start the API server with uvicorn, using HOST, PORT and LOG_LEVEL from the settings."""
    settings = get_settings()
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()
