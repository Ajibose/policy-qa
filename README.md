# Company Policy Q&A Assistant

## Overview

A small REST service that answers employee questions using only the company policy documents in
`policies/`. Every answer cites the document and section it came from; if the documents do not contain
the answer, the service says so instead of guessing. The API follows
[`docs/API_CONTRACT.md`](docs/API_CONTRACT.md).

> Status: scaffolding. Only `GET /health` is implemented so far; `POST /ask` comes in later steps.

## Quick start

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/) (it installs Python 3.12 for you).

```bash
uv sync
cp .env.example .env
uv run python -m app
```

In another terminal:

```bash
curl localhost:8000/health
# {"status":"ok"}
```

## Running without make

Every `make` target is a plain command:

| make target    | Plain command |
| :------------- | :------------ |
| `make install` | `uv sync` |
| `make hooks`   | `uv run pre-commit install` |
| `make run`     | `uv run python -m app` |
| `make dev`     | `uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000` |
| `make test`    | `uv run pytest -q` |
| `make lint`    | `uv run ruff check .` and `uv run ruff format --check .` |
| `make fmt`     | `uv run ruff check --fix .` and `uv run ruff format .` |
| `make check`   | lint commands, then `uv run pytest -q` |
| `make clean`   | delete `.pytest_cache/`, `.ruff_cache/` and `__pycache__/` folders |

The service can also be started from the virtualenv without uv: `.venv/bin/python -m app`
(Windows: `.venv\Scripts\python -m app`).

## Configuration

All configuration comes from environment variables (or a `.env` file in the project root).
See [`.env.example`](.env.example).

| Variable     | Default                    | Description |
| :----------- | :------------------------- | :---------- |
| `HOST`       | `0.0.0.0`                  | Interface the server binds to |
| `PORT`       | `8000`                     | Port the server listens on |
| `LOG_LEVEL`  | `INFO`                     | Logging level |
| `POLICY_DIR` | `<project_root>/policies`  | Directory containing the policy `.md` files |

## Project layout

```
app/                 FastAPI service (python -m app)
  config.py          settings from environment variables
  main.py            FastAPI app and routes
policies/            the 10 policy documents (unchanged originals)
eval/                evaluation inputs (test_questions.csv)
tests/               pytest suite
docs/                API contract and project brief
```

## Design choices

Full reasoning for every design decision: [`DESIGN.md`](DESIGN.md).

TBD: document splitting, embedding model, number of chunks retrieved, refusal mechanism.

## Models used

TBD.

## Evaluation results

TBD: correct answers, correct refusals and failures on the 15 test questions.

## Known limitations

TBD.
