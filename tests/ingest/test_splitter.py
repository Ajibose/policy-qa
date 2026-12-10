"""Tests for the shared sentence-aware splitter."""

import pytest

from app.ingest.splitter import pack_windows, split_units, split_windows


def units(text: str) -> list[str]:
    spans = split_units(text, 0, len(text))
    for (_, e), (s, _) in zip(spans, spans[1:], strict=False):
        assert e <= s
    return [text[s:e] for s, e in spans]


def test_no_split_inside_abbreviations_or_numbers():
    text = (
        "Bring documents, e.g. Passports. Use i.e. Visa forms, etc. Then go. "
        "Version 4.1 applies. Pay 1.5 days."
    )
    assert units(text) == [
        "Bring documents, e.g. Passports.",
        "Use i.e. Visa forms, etc. Then go.",
        "Version 4.1 applies.",
        "Pay 1.5 days.",
    ]


def test_closing_bold_stays_with_its_sentence():
    text = '**This is the rule.** Next sentence here. **Bold start** follows! And "quoted" ends?'
    assert units(text) == [
        "**This is the rule.**",
        "Next sentence here.",
        "**Bold start** follows!",
        'And "quoted" ends?',
    ]


def test_split_before_quote_and_bracket():
    assert units('One. "Two." (Three.) [Four.]') == ["One.", '"Two."', "(Three.)", "[Four.]"]


def test_no_split_before_lower_case():
    assert units("It costs USD 60. per day in total.") == ["It costs USD 60. per day in total."]


def test_blocks_list_items_headings_and_paragraphs():
    text = (
        "## 2. Title\nFirst para line one\ncontinues here. Second sentence.\n\n"
        "- item one\n  wraps on.\n- item two\n\nLast."
    )
    assert units(text) == [
        "## 2. Title",
        "First para line one\ncontinues here.",
        "Second sentence.",
        "- item one\n  wraps on.",
        "- item two",
        "Last.",
    ]


def test_units_respect_span_bounds():
    text = "Skip this. Keep this one. And this. Skip again."
    start = text.index("Keep")
    end = text.index(" Skip again")
    assert [text[s:e] for s, e in split_units(text, start, end)] == ["Keep this one.", "And this."]


def _sentences(n: int, words: int = 5) -> str:
    return " ".join(("Word " * (words - 1)).replace("Word", f"S{i}") + "end." for i in range(n))


def test_windows_pack_with_overlap():
    text = _sentences(20)  # 20 units of 5 words
    windows = split_windows(text, 0, len(text), max_words=20, overlap_words=6)
    for (s1, e1), (s2, _) in zip(windows, windows[1:], strict=False):
        assert s1 < s2 < e1  # overlapping and progressing
        assert len(text[s2:e1].split()) >= 6
    assert all(len(text[s:e].split()) <= 20 for s, e in windows)
    assert windows[0][0] == 0 and windows[-1][1] == len(text)


def test_oversize_unit_is_its_own_window():
    long = "Long " * 30 + "sentence."
    text = f"Short one here. {long} Another short one."
    windows = split_windows(text, 0, len(text), max_words=10, overlap_words=3)
    assert text[slice(*windows[1])] == long
    assert [text[slice(*w)] for w in windows] == ["Short one here.", long, "Another short one."]


def test_zero_overlap_and_empty_input():
    text = _sentences(6)
    windows = split_windows(text, 0, len(text), max_words=10, overlap_words=0)
    assert all(e1 <= s2 for (_, e1), (s2, _) in zip(windows, windows[1:], strict=False))
    assert pack_windows(text, [], 10, 2) == []
    assert split_windows("   \n\n ", 0, 7, 10, 2) == []


@pytest.mark.parametrize("overlap", [0, 5, 19])
def test_windows_always_progress(overlap):
    text = _sentences(30, words=7)
    windows = split_windows(text, 0, len(text), max_words=20, overlap_words=overlap)
    assert [s for s, _ in windows] == sorted({s for s, _ in windows})


def test_ordered_list_marker_is_not_a_sentence_end():
    assert units("1. Submit the form. Then wait.\n2) Second step.") == [
        "1. Submit the form.",
        "Then wait.",
        "2) Second step.",
    ]
