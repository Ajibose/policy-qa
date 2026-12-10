"""Chunkers and the search-text builder.

The structure-first chunker makes one chunk per section. The size-based chunker cuts fixed windows that
ignore section boundaries and serves as a comparison baseline.
"""

import logging
import re
from dataclasses import dataclass

from app.config import ChunkingConfig
from app.ingest.models import HEADER_HEADING, HEADER_SECTION, Chunk, Document
from app.ingest.parser import strip_inline_markdown
from app.ingest.references import ReferenceResolver
from app.ingest.splitter import count_words, split_windows

log = logging.getLogger(__name__)

_LINE_MARKERS = re.compile(r"^[ \t]*(?:#{1,6}[ \t]+|>[ \t]?|[-*+][ \t]+)", re.MULTILINE)


@dataclass(frozen=True)
class _Draft:
    base_id: str
    section: str
    heading: str
    part: int
    start: int
    end: int
    covered_sections: tuple[str, ...]


def strip_markdown(text: str) -> str:
    """Text with Markdown markers removed (heading #s, blockquote >, bullets, emphasis, links)."""
    lines = _LINE_MARKERS.sub("", text).splitlines()
    return "\n".join(strip_inline_markdown(line) for line in lines)


def build_search_text(doc: Document, heading: str, text: str, prefix: bool) -> str:
    """Prefix (title, code, heading) + de-Markdowned text. The prefix never goes into chunk.text."""
    body = strip_markdown(text)
    if not prefix:
        return body
    label = doc.meta.title
    if doc.meta.policy_code:
        label += f" ({doc.meta.policy_code})"
    if heading:
        label += f" › {heading}"
    return f"{label}\n{body}"


def _slug(section: str) -> str:
    if section == "":
        return "body"
    if section.isdigit():
        return section
    return re.sub(r"[^a-z0-9]+", "-", section.lower()).strip("-") or "section"


def _windows_as_drafts(
    doc: Document, start: int, end: int, section: str, heading: str, max_words: int, overlap: int
) -> list[_Draft]:
    windows = split_windows(doc.raw, start, end, max_words, overlap)
    numbered = len(windows) > 1
    return [
        _Draft(_slug(section), section, heading, n if numbered else 0, s, e, (section,))
        for n, (s, e) in enumerate(windows, start=1)
    ]


def _structure_drafts(doc: Document, config: ChunkingConfig) -> list[_Draft]:
    drafts: list[_Draft] = []
    if config.cite_header and doc.header_span:
        s, e = doc.header_span
        drafts.append(_Draft(HEADER_SECTION, HEADER_SECTION, HEADER_HEADING, 0, s, e, (HEADER_SECTION,)))
    for sec in doc.sections:
        if sec.end <= sec.start:
            log.warning("%s section %r has no body; no chunk made", doc.meta.doc_id, sec.section)
            continue
        if count_words(doc.raw[sec.start : sec.end]) > config.max_section_words:
            drafts += _windows_as_drafts(
                doc,
                sec.start,
                sec.end,
                sec.section,
                sec.heading,
                config.max_section_words,
                config.overlap_words,
            )
        else:
            drafts.append(
                _Draft(_slug(sec.section), sec.section, sec.heading, 0, sec.start, sec.end, (sec.section,))
            )
    if doc.body_span:
        s, e = doc.body_span
        drafts += _windows_as_drafts(doc, s, e, "", "", config.window_words, config.overlap_words)
    return drafts


def _section_spans(doc: Document) -> list[tuple[str, int, int]]:
    spans: list[tuple[str, int, int]] = []
    if doc.header_span:
        spans.append((HEADER_SECTION, *doc.header_span))
    spans += [(sec.section, sec.start, sec.end) for sec in doc.sections]
    if doc.body_span:
        spans.append(("", *doc.body_span))
    return spans


def _size_drafts(doc: Document, config: ChunkingConfig) -> list[_Draft]:
    spans = _section_spans(doc)
    windows = split_windows(
        doc.raw, doc.content_start, len(doc.raw), config.window_words, config.overlap_words
    )
    drafts = []
    for n, (s, e) in enumerate(windows, start=1):
        covered: list[str] = []
        for section, span_start, span_end in spans:
            if span_start < e and s < span_end and section not in covered:
                covered.append(section)
        # Size windows get no heading: the prefix is title + code only, so the baseline stays
        # structure-unaware.
        drafts.append(_Draft(f"w{n}", covered[0] if covered else "", "", 0, s, e, tuple(covered)))
    return drafts


def build_chunks(documents: list[Document], config: ChunkingConfig) -> list[Chunk]:
    """Chunks for all documents, using config.strategy. Deterministic for the same input and config."""
    resolver = ReferenceResolver(documents)
    chunks: list[Chunk] = []
    for doc in documents:
        drafts = (
            _structure_drafts(doc, config) if config.strategy == "structure" else _size_drafts(doc, config)
        )
        used_ids: set[str] = set()
        for draft in drafts:
            chunk_id = f"{doc.meta.doc_id}#{draft.base_id}"
            if draft.part:
                chunk_id += f"#p{draft.part}"
            unique_id, k = chunk_id, 2
            while unique_id in used_ids:  # e.g. two "## Notes" headings in one document
                unique_id, k = f"{chunk_id}-{k}", k + 1
            used_ids.add(unique_id)
            text = doc.raw[draft.start : draft.end]
            chunks.append(
                Chunk(
                    chunk_id=unique_id,
                    doc_id=doc.meta.doc_id,
                    section=draft.section,
                    heading=draft.heading,
                    part=draft.part,
                    text=text,
                    start=draft.start,
                    end=draft.end,
                    search_text=build_search_text(doc, draft.heading, text, config.prefix),
                    covered_sections=draft.covered_sections,
                    references=resolver.find(doc.meta.doc_id, text),
                    strategy=config.strategy,
                )
            )
    return chunks
