"""Data model of the ingest pipeline. All offsets are character offsets into Document.raw."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

HEADER_SECTION = "0"
HEADER_HEADING = "Document header"


@dataclass(frozen=True)
class DocumentMeta:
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
    doc_id: str
    section: str
    heading: str
    start: int  # body only: the heading line is excluded
    end: int


@dataclass(frozen=True)
class Document:
    meta: DocumentMeta
    raw: str
    sections: list[Section]
    # Not in the Step 1 spec's field list; needed to keep every chunk an exact slice of raw.
    content_start: int  # just after the H1 line (0 if there is no H1)
    header_span: tuple[int, int] | None  # the header block, raw[start:end] == meta.header_text
    body_span: tuple[int, int] | None  # fallback body, only for documents without "## " sections

    @property
    def has_h1(self) -> bool:
        return self.content_start > 0


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    section: str
    heading: str
    part: int  # 0 = not split
    text: str  # exact slice raw[start:end]
    start: int
    end: int
    search_text: str
    covered_sections: tuple[str, ...]
    references: tuple[str, ...]
    strategy: Literal["structure", "size"]

    @property
    def word_count(self) -> int:
        return len(self.text.split())
