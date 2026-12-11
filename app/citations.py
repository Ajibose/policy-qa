"""Citation labels: number the retrieved sentences and turn labels back into exact quotes.

The model is shown the retrieved text with a label such as [S7] in front of every sentence and answers
with labels only. Each label maps to a Citation whose quote is an exact slice of the policy file, so a
quote can never be reworded by the model.
"""

import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from app.config import get_settings
from app.ingest.chunkers import section_spans
from app.ingest.models import HEADER_HEADING, HEADER_SECTION, Chunk, Document
from app.ingest.splitter import split_units

log = logging.getLogger(__name__)

# A list marker at the start of a list item's first sentence. The quote starts after it, as the item's
# text does in the API contract example.
_LIST_MARKER = re.compile(r"(?:[-*+]|\d+[.)])[ \t]+")


@dataclass(frozen=True)
class Citation:
    """One cited sentence.

    Attributes:
        doc_id: The policy file name without ".md".
        section: The section the sentence sits in: its number, its heading text, "0" for the header or
            "" for a document without sections.
        quote: The sentence exactly as in the file (Markdown kept), without a leading list marker.
    """

    doc_id: str
    section: str
    quote: str


@dataclass(frozen=True)
class LabelledSources:
    """Retrieved sentences with their labels.

    Attributes:
        prompt_text: The sentences, one "[Sn] sentence" line each, grouped under "Source:" lines.
        labels: Label ("S1".."Sn") to the citation it stands for, in label order.
    """

    prompt_text: str
    labels: dict[str, Citation]


def _section_of(spans: Sequence[tuple[str, int, int]], position: int) -> str | None:
    """The section whose span contains position, or None when it sits in no span."""
    for section, start, end in spans:
        if start <= position < end:
            return section
    return None


def _source_line(doc: Document, section: str) -> str:
    """The "Source:" line that introduces sentences of one document section."""
    line = f"Source: {doc.meta.title} ({doc.meta.doc_id})"
    if section == HEADER_SECTION:
        return f"{line}, section {section}: {HEADER_HEADING}"
    if section == "":
        return line  # a document without sections has no section to name
    heading = next(sec.heading for sec in doc.sections if sec.section == section)
    # Numbered headings keep their number ("4. Accommodation"); it is already given as the section.
    heading = heading.removeprefix(f"{section}. ")
    return f"{line}, section {section}: {heading}"


def label_sources(
    chunks: Sequence[Chunk], documents: Mapping[str, Document], cite_header: bool | None = None
) -> LabelledSources:
    """Label every sentence of the retrieved chunks S1..Sn.

    Sentences come from split_units(), so each one is an exact slice of Document.raw. Heading lines are
    skipped. A sentence's section is the section span it sits in, not chunk.section, because a size
    window can cross sections. A sentence shared by two chunks (overlapping windows) is labelled once.

    Args:
        chunks: Retrieved chunks in rank order, best first.
        documents: The parsed documents by doc_id.
        cite_header: Whether header sentences are labelled (as section "0"); None takes CITE_HEADER.

    Returns:
        The prompt text and the label map. Labels are numbered in presentation order: chunks in rank
        order, sentences in document order within a chunk.
    """
    if cite_header is None:
        cite_header = get_settings().cite_header
    labels: dict[str, Citation] = {}
    lines: list[str] = []
    seen: set[tuple[str, int]] = set()
    previous: tuple[str, str] | None = None
    for chunk in chunks:
        doc = documents[chunk.doc_id]
        spans = section_spans(doc)
        for start, end in split_units(doc.raw, chunk.start, chunk.end):
            if doc.raw.startswith("#", start):
                continue
            section = _section_of(spans, start)
            if section is None or (section == HEADER_SECTION and not cite_header):
                continue
            marker = _LIST_MARKER.match(doc.raw, start, end)
            if marker:
                start = marker.end()
            if (doc.meta.doc_id, start) in seen:
                continue
            seen.add((doc.meta.doc_id, start))
            if previous != (doc.meta.doc_id, section):
                lines.append(_source_line(doc, section))
                previous = (doc.meta.doc_id, section)
            label = f"S{len(labels) + 1}"
            labels[label] = Citation(doc.meta.doc_id, section, doc.raw[start:end])
            lines.append(f"[{label}] {doc.raw[start:end]}")
    log.debug("labels: %s", {label: f"{c.doc_id}#{c.section}" for label, c in labels.items()})
    return LabelledSources(prompt_text="\n".join(lines), labels=labels)


def _normalise_label(label: str) -> str:
    """Normalise a label: "[s7]", " S7 " and "S7" all become "S7"."""
    return label.strip().removeprefix("[").removesuffix("]").strip().upper()


def resolve_labels(
    labels_from_model: Iterable[str], labelled: LabelledSources
) -> tuple[list[Citation], list[str]]:
    """Turn the labels the model returned into citations.

    Args:
        labels_from_model: Labels as the model wrote them, in its order.
        labelled: The labels shown to the model, from label_sources().

    Returns:
        (citations, dropped). citations follow the model's order, one per distinct known label (a
        repeated label keeps its first place). dropped lists, once each, the normalised labels that
        were not shown to the model.
    """
    citations: list[Citation] = []
    dropped: list[str] = []
    seen: set[str] = set()
    for raw_label in labels_from_model:
        label = _normalise_label(raw_label)
        if label in seen:
            continue
        seen.add(label)
        citation = labelled.labels.get(label)
        if citation is None:
            dropped.append(label)
        else:
            citations.append(citation)
    if dropped:
        log.warning("dropped unknown labels: %s", dropped)
    return citations, dropped
