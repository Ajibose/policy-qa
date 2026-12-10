.PHONY: install hooks run dev test lint fmt check clean

install:
	uv sync

hooks:
	uv run pre-commit install

run:
	uv run python -m app

dev:
	uv run uvicorn app.main:app --reload --host $${HOST:-0.0.0.0} --port $${PORT:-8000}

test:
	uv run pytest -q

lint:
	uv run ruff check .
	uv run ruff format --check .

fmt:
	uv run ruff check --fix .
	uv run ruff format .

check: lint test

clean:
	rm -rf .pytest_cache .ruff_cache
	find . -type d -name __pycache__ -not -path "./.venv/*" -prune -exec rm -rf {} +
