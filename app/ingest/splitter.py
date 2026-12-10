"""Sentence-aware, size-based splitter shared by the fallback, long-section splitting and the size baseline.

Everything works on offsets into one string (`raw`), so every unit and every window is an exact slice of
the source text: raw[start:end].

1. `split_units` cuts a span into units: heading lines, list items and paragraphs, then sentences within
   them.
2. `pack_windows` packs consecutive units into windows of at most `max_words` words, repeating trailing
   units of the previous window until at least `overlap_words` words overlap. A unit is never cut; a unit
   longer than `max_words` becomes its own window.
"""

import re

Span = tuple[int, int]

_HEADING_LINE = re.compile(r"[ \t]*#{1,6}[ \t]")
_LIST_ITEM = re.compile(r"[ \t]*(?:[-*+]|\d+[.)])[ \t]+\S")
_LIST_MARKER = re.compile(r"(?:[-*+]|\d+[.)])[ \t]+")

# A sentence ends at . ! or ?, optionally followed by a closing ** and closing quotes/brackets, when the
# next thing after whitespace is an upper-case letter, an opening quote or bracket, or **.
_SENTENCE_END = re.compile(r"""[.!?](?:\*\*)?[)\]"'”’]*(?=\s+(?:[A-Z"'“‘(\[]|\*\*))""")

# Lower-cased tokens whose final period is not a sentence end.
_ABBREVIATIONS = frozenset(
    {"e.g.", "i.e.", "etc.", "vs.", "cf.", "approx.", "incl.", "mr.", "mrs.", "ms.", "dr.", "st."}
)


def count_words(text: str) -> int:
    """Words are whitespace-separated tokens."""
    return len(text.split())


def _blocks(raw: str, start: int, end: int) -> list[tuple[int, int, bool]]:
    """(start, end, is_heading) for heading lines, list items (with continuation lines) and paragraphs."""
    blocks: list[tuple[int, int, bool]] = []
    current: list[int] | None = None
    pos = start
    for line in raw[start:end].splitlines(keepends=True):
        line_start = pos
        pos += len(line)
        content = line.rstrip("\r\n")
        if not content.strip():
            if current:
                blocks.append((current[0], current[1], False))
            current = None
            continue
        s = line_start + len(content) - len(content.lstrip())
        e = line_start + len(content.rstrip())
        if _HEADING_LINE.match(content):
            if current:
                blocks.append((current[0], current[1], False))
            blocks.append((s, e, True))
            current = None
        elif _LIST_ITEM.match(content) or current is None:
            if current:
                blocks.append((current[0], current[1], False))
            current = [s, e]
        else:
            current[1] = e  # continuation line of a paragraph or list item
    if current:
        blocks.append((current[0], current[1], False))
    return blocks


def _is_abbreviation(raw: str, unit_start: int, period: int) -> bool:
    token_start = period
    while token_start > unit_start and not raw[token_start - 1].isspace():
        token_start -= 1
    token = raw[token_start : period + 1].lstrip("*_([\"'“‘").lower()
    return token in _ABBREVIATIONS


def _sentences(raw: str, start: int, end: int) -> list[Span]:
    units: list[Span] = []
    cursor = start
    marker = _LIST_MARKER.match(raw, start, end)  # "1. " of an ordered list item is not a sentence end
    for match in _SENTENCE_END.finditer(raw, marker.end() if marker else start, end):
        if match.start() < cursor or _is_abbreviation(raw, cursor, match.start()):
            continue
        units.append((cursor, match.end()))
        cursor = match.end()
        while cursor < end and raw[cursor].isspace():
            cursor += 1
    if cursor < end:
        units.append((cursor, end))
    return units


def split_units(raw: str, start: int, end: int) -> list[Span]:
    """Cut raw[start:end] into units (exact, non-overlapping, ordered (start, end) spans)."""
    units: list[Span] = []
    for block_start, block_end, is_heading in _blocks(raw, start, end):
        if is_heading:
            units.append((block_start, block_end))  # a heading line is one unit
        else:
            units.extend(_sentences(raw, block_start, block_end))
    return units


def pack_windows(raw: str, units: list[Span], max_words: int, overlap_words: int) -> list[Span]:
    """Pack consecutive units into overlapping windows; returns (start, end) spans into raw."""
    if not units:
        return []
    words = [count_words(raw[s:e]) for s, e in units]
    windows: list[Span] = []
    i = 0
    while True:
        j, total = i, 0
        while j < len(units) and (j == i or total + words[j] <= max_words):
            total += words[j]
            j += 1
        windows.append((units[i][0], units[j - 1][1]))
        if j == len(units):
            return windows
        # Overlap: step back over trailing units until at least overlap_words overlap. Always move
        # forward (k > i), and drop overlap units again if they would leave no room for unit j.
        k, overlap = j, 0
        while k > i + 1 and overlap < overlap_words:
            k -= 1
            overlap += words[k]
        while k < j and overlap + words[j] > max_words:
            overlap -= words[k]
            k += 1
        i = k


def split_windows(raw: str, start: int, end: int, max_words: int, overlap_words: int) -> list[Span]:
    """split_units followed by pack_windows."""
    return pack_windows(raw, split_units(raw, start, end), max_words, overlap_words)
