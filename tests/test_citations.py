import re

import pytest

from app.citations import Citation, LabelledSources, label_sources, resolve_labels
from app.config import PROJECT_ROOT, ChunkingConfig
from app.ingest import Document, build_chunks, load_corpus
from app.ingest.chunkers import section_spans

LIST_MARKER = re.compile(r"(?:[-*+]|\d+[.)])[ \t]")


@pytest.fixture(scope="module")
def docs() -> dict[str, Document]:
    return {doc.meta.doc_id: doc for doc in load_corpus(PROJECT_ROOT / "policies")}


@pytest.mark.parametrize("strategy", ["structure", "size"])
def test_every_quote_is_exact_and_in_its_section(docs, strategy):
    chunks = build_chunks(list(docs.values()), ChunkingConfig(strategy=strategy))
    labelled = label_sources(chunks, docs, cite_header=True)
    assert labelled.labels
    per_quote: dict[tuple[str, str], int] = {}
    for citation in labelled.labels.values():
        doc = docs[citation.doc_id]
        starts = [m.start() for m in re.finditer(re.escape(citation.quote), doc.raw)]
        assert starts  # an exact slice of the file
        assert not LIST_MARKER.match(citation.quote)
        spans = section_spans(doc)
        assert any(
            section == citation.section and s <= start and start + len(citation.quote) <= e
            for start in starts
            for section, s, e in spans
        )
        key = (citation.doc_id, citation.quote)
        per_quote[key] = per_quote.get(key, 0) + 1
    # A sentence is labelled at most once: a quote never has more labels than places in the file.
    for (doc_id, quote), count in per_quote.items():
        assert count <= docs[doc_id].raw.count(quote)


def test_bullet_with_two_sentences_gives_two_labels(docs):
    chunks = build_chunks([docs["09_code_of_conduct_gifts_policy"]], ChunkingConfig(strategy="structure"))
    section_2 = [chunk for chunk in chunks if chunk.section == "2"]
    quotes = [c.quote for c in label_sources(section_2, docs, cite_header=True).labels.values()]
    i = next(i for i, quote in enumerate(quotes) if quote.startswith("Gifts above"))
    assert quotes[i + 1] == "Compliance decides whether the gift may be kept, returned or donated."


@pytest.fixture
def labelled() -> LabelledSources:
    return LabelledSources(
        prompt_text="",
        labels={f"S{n}": Citation("doc", "1", f"quote {n}") for n in range(1, 8)},
    )


def test_resolve_labels_normalises(labelled):
    citations, dropped = resolve_labels(["[s7]"], labelled)
    assert citations == [labelled.labels["S7"]] and dropped == []
    citations, dropped = resolve_labels([" S7 "], labelled)
    assert citations == [labelled.labels["S7"]] and dropped == []


def test_resolve_labels_drops_unknown(labelled, caplog):
    citations, dropped = resolve_labels(["S1", "S99"], labelled)
    assert citations == [labelled.labels["S1"]]
    assert dropped == ["S99"]
    assert "S99" in caplog.text


def test_resolve_labels_removes_duplicates_and_keeps_order(labelled):
    citations, _ = resolve_labels(["S3", "S1", "[s3]", "S2", "S1"], labelled)
    assert [c.quote for c in citations] == ["quote 3", "quote 1", "quote 2"]
