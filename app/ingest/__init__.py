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
    """Parse the policy documents in a folder.

    Args:
        policy_dir: Folder holding the *.md policy files. Defaults to the POLICY_DIR setting.

    Returns:
        One Document per .md file, sorted by file name.

    Raises:
        CorpusError: If the folder does not exist or holds no .md files.
    """
    return parser.load_corpus(policy_dir if policy_dir is not None else get_settings().policy_dir)


def build_chunks(documents: list[Document], config: ChunkingConfig | None = None) -> list[Chunk]:
    """Cut documents into chunks.

    Args:
        documents: Parsed documents, as returned by load_corpus().
        config: Chunking settings. Defaults to the chunking settings from the environment.

    Returns:
        The chunks of all documents, in document order. Every chunk's text is an exact slice of its
        document's raw text, chunk_ids are unique, and the result is the same for the same input.
    """
    return chunkers.build_chunks(documents, config if config is not None else get_settings().chunking)
