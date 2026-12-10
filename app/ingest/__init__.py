"""Ingest: parse the policy files and cut them into chunks with exact source offsets.

Public API: load_corpus() and build_chunks(). Every chunk satisfies
document.raw[chunk.start:chunk.end] == chunk.text.
"""

from pathlib import Path

from app.config import ChunkingConfig, get_settings
from app.ingest import chunkers, parser
from app.ingest.models import Chunk, Document, DocumentMeta, Section
from app.ingest.parser import CorpusError

__all__ = ["Chunk", "CorpusError", "Document", "DocumentMeta", "Section", "build_chunks", "load_corpus"]


def load_corpus(policy_dir: Path | None = None) -> list[Document]:
    """Parse the policy documents in policy_dir (default: POLICY_DIR)."""
    return parser.load_corpus(policy_dir if policy_dir is not None else get_settings().policy_dir)


def build_chunks(documents: list[Document], config: ChunkingConfig | None = None) -> list[Chunk]:
    """Chunk the documents with config (default: the chunking settings from the environment)."""
    return chunkers.build_chunks(documents, config if config is not None else get_settings().chunking)
