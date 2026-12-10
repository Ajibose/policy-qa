"""Tests on synthetic policy files written to tmp_path."""

import logging

import pytest

from app.config import ChunkingConfig
from app.ingest import CorpusError, build_chunks, load_corpus

HEADER = "**Acme · Policy HR-09 · Version 1.0 · Effective 2 May 2026 · Owner: HR**"


def _chunks(folder, **config):
    docs = load_corpus(folder)
    chunks = build_chunks(docs, ChunkingConfig(**config))
    raw = {d.meta.doc_id: d.raw for d in docs}
    for chunk in chunks:
        assert raw[chunk.doc_id][chunk.start : chunk.end] == chunk.text
    return docs, chunks


def test_unnumbered_headings_use_heading_text(write_policies):
    folder = write_policies(
        **{"a.md": f"# Alpha\n{HEADER}\n\n## Scope\nApplies to all.\n\n## **Who** pays\nWe do.\n"}
    )
    _, chunks = _chunks(folder)
    assert [(c.section, c.heading, c.chunk_id) for c in chunks] == [
        ("0", "Document header", "a#0"),
        ("Scope", "Scope", "a#scope"),
        ("Who pays", "Who pays", "a#who-pays"),
    ]


def test_no_sections_falls_back_to_windows(write_policies):
    body = " ".join(f"Sentence number {i} is here." for i in range(60))  # 300 words
    folder = write_policies(**{"b.md": f"# Beta\n\nIntro paragraph without metadata.\n\n{body}\n"})
    docs, chunks = _chunks(folder)
    assert docs[0].sections == [] and docs[0].meta.header_text is None
    assert len(chunks) > 1
    assert all(c.section == "" and c.covered_sections == ("",) for c in chunks)
    assert [c.part for c in chunks] == list(range(1, len(chunks) + 1))
    assert chunks[0].chunk_id == "b#body#p1"
    assert chunks[0].text.startswith("Intro paragraph")
    assert all(c.word_count <= 120 for c in chunks)


def test_no_sections_with_metadata_paragraph_gets_header_chunk(write_policies):
    folder = write_policies(**{"b.md": f"# Beta\n{HEADER}\n\nJust one paragraph of rules.\n"})
    docs, chunks = _chunks(folder)
    assert docs[0].meta.policy_code == "HR-09"
    assert [(c.section, c.text) for c in chunks] == [("0", HEADER), ("", "Just one paragraph of rules.")]
    _, no_header = _chunks(folder, cite_header=False)
    assert [c.section for c in no_header] == [""]


def test_subheadings_roll_up(write_policies):
    text = f"# Gamma\n{HEADER}\n\n## 1. Main\nIntro.\n\n### Sub\nDetail.\n\n## 2. Next\nMore.\n"
    docs, chunks = _chunks(write_policies(**{"c.md": text}))
    assert [s.section for s in docs[0].sections] == ["1", "2"]
    one = next(c for c in chunks if c.section == "1")
    assert one.text == "Intro.\n\n### Sub\nDetail."
    assert "Sub\nDetail." in one.search_text and "###" not in one.search_text


def test_long_section_is_split_into_parts(write_policies):
    sentences = " ".join(f"Rule {i} says that staff must do thing {i} today." for i in range(40))  # 400 words
    folder = write_policies(**{"d.md": f"# Delta\n{HEADER}\n\n## 3. Long\n{sentences}\n\n## 4. Short\nOk.\n"})
    _, chunks = _chunks(folder, max_section_words=150, overlap_words=20)
    parts = [c for c in chunks if c.section == "3"]
    assert len(parts) >= 3
    assert [c.part for c in parts] == list(range(1, len(parts) + 1))
    assert [c.chunk_id for c in parts][:2] == ["d#3#p1", "d#3#p2"]
    assert all(c.word_count <= 150 and c.heading == "3. Long" for c in parts)
    assert next(c for c in chunks if c.section == "4").part == 0


def test_parenthesis_numbering(write_policies):
    docs, chunks = _chunks(write_policies(**{"e.md": f"# Eps\n{HEADER}\n\n## 4) Title\nBody.\n"}))
    assert docs[0].sections[0].section == "4"
    assert chunks[-1].chunk_id == "e#4"


def test_no_h1_title_from_file_name(write_policies):
    folder = write_policies(**{"07_remote_work_rules.md": "## 1. Only\nBody text.\n"})
    docs, chunks = _chunks(folder)
    assert docs[0].meta.title == "Remote Work Rules"
    assert docs[0].content_start == 0
    assert [c.section for c in chunks] == ["1"]
    assert chunks[0].search_text.startswith("Remote Work Rules › 1. Only\n")


def test_unknown_policy_code_warns_and_is_ignored(write_policies, caplog):
    folder = write_policies(
        **{
            "f.md": f"# Foxtrot\n{HEADER}\n\n## 1. Links\nSee ZZ-99 and the Golf Rules (GO-01).\n",
            "g.md": "# Golf Rules\n**Policy GO-01 · Version 2**\n\n## 1. Play\nSee Foxtrot.\n",
        }
    )
    with caplog.at_level(logging.WARNING):
        _, chunks = _chunks(folder)
    assert "unknown policy code ZZ-99" in caplog.text
    refs = {c.chunk_id: c.references for c in chunks}
    assert refs["f#1"] == ("g",)
    assert refs["g#1"] == ("f",)  # by title, case-insensitive exact match
    assert refs["f#0"] == () and refs["g#0"] == ()  # header self-codes are not links


def test_non_md_files_are_ignored(write_policies):
    folder = write_policies(**{"a.md": "# A\n\n## 1. X\nY.\n", "notes.txt": "# Not a policy\n"})
    (folder / "sub.md").mkdir()
    assert [d.meta.doc_id for d in load_corpus(folder)] == ["a"]


def test_empty_folder_raises(tmp_path):
    with pytest.raises(CorpusError, match="no .md policy documents"):
        load_corpus(tmp_path)
    with pytest.raises(CorpusError, match="not found"):
        load_corpus(tmp_path / "missing")


def test_missing_metadata_is_none(write_policies):
    docs = load_corpus(write_policies(**{"h.md": "# Hotel\nJust an intro.\n\n## 1. X\nY.\n"}))
    meta = docs[0].meta
    assert (meta.policy_code, meta.version, meta.effective_date, meta.owner) == (None,) * 4
    assert meta.header_text == "Just an intro."
