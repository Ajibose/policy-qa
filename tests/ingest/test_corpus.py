"""Tests against the real policy corpus."""

import re

import pytest

from app.config import ChunkingConfig
from app.ingest import build_chunks
from tests.ingest.conftest import POLICY_DIR


def test_ten_documents_with_file_name_doc_ids(corpus):
    assert [doc.meta.doc_id for doc in corpus] == sorted(p.stem for p in POLICY_DIR.glob("*.md"))
    assert len(corpus) == 10


def test_header_metadata_parsed_for_all(corpus, docs_by_id):
    for doc in corpus:
        meta = doc.meta
        assert meta.policy_code and meta.version and meta.effective_date and meta.owner, meta.doc_id
        assert meta.header_text and meta.title
    travel = docs_by_id["04_business_travel_policy"].meta
    assert (travel.policy_code, travel.version, travel.effective_date, travel.owner) == (
        "FIN-03",
        "4.1",
        "1 January 2026",
        "Finance",
    )
    assert travel.title == "Business Travel Policy"
    assert docs_by_id["05_expense_reimbursement_policy"].meta.policy_code == "FIN-01"
    assert docs_by_id["06_it_equipment_and_security_policy"].meta.policy_code == "IT-01"
    assert docs_by_id["03_remote_and_hybrid_work_policy"].meta.owner == "People & Culture"


@pytest.mark.parametrize("cite_header", [True, False])
def test_structure_sections_match_files(corpus, cite_header):
    chunks = build_chunks(corpus, ChunkingConfig(strategy="structure", cite_header=cite_header))
    for doc in corpus:
        expected = re.findall(r"^## (\d+)\. ", doc.raw, flags=re.MULTILINE)
        sections = [c.section for c in chunks if c.doc_id == doc.meta.doc_id]
        assert [s for s in sections if s != "0"] == expected
        assert ("0" in sections) is cite_header
    assert all(c.part == 0 and c.covered_sections == (c.section,) for c in chunks)
    assert len(chunks) == (58 if cite_header else 48)


@pytest.mark.parametrize("strategy", ["structure", "size"])
def test_every_chunk_is_an_exact_slice(corpus, docs_by_id, strategy):
    for chunk in build_chunks(corpus, ChunkingConfig(strategy=strategy)):
        assert docs_by_id[chunk.doc_id].raw[chunk.start : chunk.end] == chunk.text
        assert chunk.strategy == strategy


@pytest.mark.parametrize("strategy", ["structure", "size"])
def test_fictional_banner_is_not_content(corpus, strategy):
    for chunk in build_chunks(corpus, ChunkingConfig(strategy=strategy)):
        assert "FICTIONAL DOCUMENT" not in chunk.text
        assert "FICTIONAL DOCUMENT" not in chunk.search_text


def _travel_4(chunks):
    [chunk] = [c for c in chunks if c.chunk_id == "04_business_travel_policy#4"]
    return chunk


def test_accommodation_chunk_is_verbatim(corpus, structure):
    chunk = _travel_4(build_chunks(corpus, structure))
    assert "Domestic hotels: maximum **NGN 80,000 per night**." in chunk.text
    assert chunk.heading == "4. Accommodation"


def test_prefix_on_and_off(corpus):
    prefix = "Business Travel Policy (FIN-03) › 4. Accommodation"
    on = _travel_4(build_chunks(corpus, ChunkingConfig(prefix=True)))
    off = _travel_4(build_chunks(corpus, ChunkingConfig(prefix=False)))
    assert on.search_text.startswith(prefix + "\n")
    assert "**" not in on.search_text
    assert off.search_text.startswith("Domestic hotels: maximum NGN 80,000 per night.")
    assert "›" not in off.search_text and "Business Travel Policy" not in off.search_text
    for strategy in ("structure", "size"):
        for chunk in build_chunks(corpus, ChunkingConfig(strategy=strategy, prefix=True)):
            assert "›" not in chunk.text
            first_line = chunk.search_text.splitlines()[0]
            assert first_line not in chunk.text


def test_size_prefix_is_title_and_code_only(corpus, size):
    chunk = next(c for c in build_chunks(corpus, size) if c.doc_id == "04_business_travel_policy")
    assert chunk.heading == ""
    assert chunk.search_text.startswith("Business Travel Policy (FIN-03)\n")


def test_exactly_the_two_expected_references(corpus, structure):
    links = {(c.doc_id, c.section, ref) for c in build_chunks(corpus, structure) for ref in c.references}
    assert links == {
        ("03_remote_and_hybrid_work_policy", "4", "06_it_equipment_and_security_policy"),
        ("04_business_travel_policy", "6", "05_expense_reimbursement_policy"),
    }


@pytest.mark.parametrize("strategy", ["structure", "size"])
def test_deterministic(corpus, strategy):
    from app.ingest import load_corpus

    config = ChunkingConfig(strategy=strategy)
    assert build_chunks(corpus, config) == build_chunks(load_corpus(POLICY_DIR), config)
    ids = [c.chunk_id for c in build_chunks(corpus, config)]
    assert len(ids) == len(set(ids))


def test_size_strategy_windows(corpus, docs_by_id, size):
    from app.ingest.splitter import split_units

    chunks = build_chunks(corpus, size)
    for doc in corpus:
        windows = [c for c in chunks if c.doc_id == doc.meta.doc_id]
        assert windows
        units = split_units(doc.raw, doc.content_start, len(doc.raw))
        starts, ends = {s for s, _ in units}, {e for _, e in units}
        # Covers everything after the H1, from the first unit to the last.
        assert windows[0].start == units[0][0] and windows[-1].end == units[-1][1]
        for window in windows:
            # Never cuts inside a unit (sentence, list item, heading line).
            assert window.start in starts and window.end in ends
            unit_words = [
                len(doc.raw[s:e].split()) for s, e in units if window.start <= s and e <= window.end
            ]
            assert window.word_count <= size.window_words or len(unit_words) == 1
        for prev, nxt in zip(windows, windows[1:], strict=False):
            assert nxt.start < prev.end, "consecutive windows must overlap"
            assert nxt.start > prev.start
    # covered_sections checked against the section offsets.
    travel = docs_by_id["04_business_travel_policy"]
    spans = {"0": travel.header_span} | {s.section: (s.start, s.end) for s in travel.sections}
    for window in (c for c in chunks if c.doc_id == travel.meta.doc_id):
        expected = tuple(k for k, (s, e) in spans.items() if s < window.end and window.start < e)
        assert window.covered_sections == expected
        assert window.section == expected[0]
    first = next(c for c in chunks if c.chunk_id == "04_business_travel_policy#w1")
    assert first.covered_sections[:2] == ("0", "1")
