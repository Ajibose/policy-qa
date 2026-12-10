from collections.abc import Callable
from pathlib import Path

import pytest

from app.config import PROJECT_ROOT, ChunkingConfig
from app.ingest import Document, load_corpus

POLICY_DIR = PROJECT_ROOT / "policies"


@pytest.fixture(scope="session")
def corpus() -> list[Document]:
    return load_corpus(POLICY_DIR)


@pytest.fixture(scope="session")
def docs_by_id(corpus: list[Document]) -> dict[str, Document]:
    return {doc.meta.doc_id: doc for doc in corpus}


@pytest.fixture
def structure() -> ChunkingConfig:
    return ChunkingConfig(strategy="structure")


@pytest.fixture
def size() -> ChunkingConfig:
    return ChunkingConfig(strategy="size")


@pytest.fixture
def write_policies(tmp_path: Path) -> Callable[..., Path]:
    """Write synthetic policy files into tmp_path and return the folder."""

    def write(**files: str) -> Path:
        for name, text in files.items():
            (tmp_path / name).write_text(text, encoding="utf-8")
        return tmp_path

    return write
