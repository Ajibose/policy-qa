"""Data model of the ingest pipeline. All offsets are character offsets into Document.raw."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

HEADER_SECTION = "0"
HEADER_HEADING = "Document header"


@dataclass(frozen=True)
class DocumentMeta:
    """Identity and header metadata of one policy document.

    doc_id is the file name without ".md". title is the H1 text, or a readable form of doc_id when the
    file has no H1. policy_code, version, effective_date (kept as written) and owner come from the header
    block and are None when not found. header_text is the header block exactly as in the file, or None.
    """

    doc_id: str
    title: str
    policy_code: str | None
    version: str | None
    effective_date: str | None
    owner: str | None
    header_text: str | None
    source_path: Path


@dataclass(frozen=True)
class Section:
    """A top-level "## " section.

    section is the number of a numbered heading ("4" for "## 4. Title") or the heading text otherwise.
    heading is the heading text without Markdown. start and end delimit the section body only: the
    heading line is excluded, and leading blank lines and trailing whitespace are trimmed.
    """

    doc_id: str
    section: str
    heading: str
    start: int
    end: int


@dataclass(frozen=True)
class Document:
    """A parsed policy file.

    raw is the full decoded file text; every offset points into it. content_start is the offset just
    after the H1 line, or 0 when there is no H1. header_span is the (start, end) of the header block, so
    raw[start:end] == meta.header_text, or None when there is none. body_span is set only for documents
    without "## " sections: it is the text that is split into size-based windows.
    """

    meta: DocumentMeta
    raw: str
    sections: tuple[Section, ...]
    content_start: int
    header_span: tuple[int, int] | None
    body_span: tuple[int, int] | None

    @property
    def has_h1(self) -> bool:
        """Whether the file has an H1 line, i.e. the title was read from the file, not from doc_id."""
        return self.content_start > 0


@dataclass(frozen=True)
class Chunk:
    """A unit of retrieval.

    text is an exact slice of the source, raw[start:end], so quotes taken from it match the file.
    search_text is what gets searched: text without Markdown, optionally prefixed with title, policy code
    and heading. part is 0 when the section was not split, otherwise 1..n. covered_sections lists every
    section whose span overlaps the chunk; references lists the other documents the chunk points to.
    """

    chunk_id: str
    doc_id: str
    section: str
    heading: str
    part: int
    text: str
    start: int
    end: int
    search_text: str
    covered_sections: tuple[str, ...]
    references: tuple[str, ...]
    strategy: Literal["structure", "size"]

    @property
    def word_count(self) -> int:
        """Number of whitespace-separated tokens in text (not in search_text)."""
        return len(self.text.split())
