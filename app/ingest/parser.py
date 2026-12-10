"""Read policy files and find their title, header metadata and top-level sections, with exact offsets."""

import logging
import re
from pathlib import Path

from app.ingest.models import Document, DocumentMeta, Section
from app.ingest.references import POLICY_CODE

log = logging.getLogger(__name__)

_H1 = re.compile(r"^#[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*\r?$", re.MULTILINE)
_H2 = re.compile(r"^##[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*\r?$", re.MULTILINE)
_NUMBERED = re.compile(r"^(\d+)[.)](?:\s|$)")
_BLANK_LINE = re.compile(r"\n[ \t]*\r?\n")

_FIELD_END = r"(?=\s*(?:[·|•;]|\*\*|$))"
_CODE = re.compile(r"\bPolicy\s*:?\s*(" + POLICY_CODE.pattern + ")")
_VERSION = re.compile(r"\bVersion\s*:?\s*(\d[\w.\-]*\w)", re.IGNORECASE)
_EFFECTIVE = re.compile(r"\bEffective(?:\s+date)?\s*:?\s*([^·|•;*\n]+?)" + _FIELD_END, re.IGNORECASE | re.M)
_OWNER = re.compile(r"\bOwner\s*:?\s*([^·|•;*\n]+?)" + _FIELD_END, re.IGNORECASE | re.MULTILINE)


class CorpusError(RuntimeError):
    """The policy folder cannot be used (missing, or no policy documents in it)."""


def strip_inline_markdown(text: str) -> str:
    """Remove inline Markdown markers: links/images keep their text; **, __, `, * and _ emphasis go.

    Args:
        text: One line of Markdown.

    Returns:
        The text without the markers, stripped of surrounding whitespace.
    """
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\*\*|__|`", "", text)
    text = re.sub(r"(?<!\w)[*_](?=\S)|(?<=\S)[*_](?!\w)", "", text)
    return text.strip()


def _trim(raw: str, start: int, end: int) -> tuple[int, int]:
    """Drop leading blank lines and trailing whitespace from raw[start:end]."""
    while start < end:
        newline = raw.find("\n", start, end)
        line_end = end if newline == -1 else newline
        if raw[start:line_end].strip():
            break
        start = end if newline == -1 else newline + 1
    while end > start and raw[end - 1].isspace():
        end -= 1
    return start, end


def readable_title(doc_id: str) -> str:
    """Turn a doc_id into a title, for documents without an H1.

    Example: '01_annual_leave_policy' -> 'Annual Leave Policy'.

    Args:
        doc_id: The file name without ".md".

    Returns:
        The words without a leading number, each capitalised; doc_id itself if no words remain.
    """
    words = re.sub(r"^\d+[_\-\s]*", "", doc_id).replace("_", " ").replace("-", " ").split()
    return " ".join(word[:1].upper() + word[1:] for word in words) or doc_id


def _field(pattern: re.Pattern[str], text: str) -> str | None:
    """Group 1 of the first match of pattern in text, stripped, or None."""
    match = pattern.search(text)
    return match.group(1).strip() if match else None


def parse_metadata(header_text: str) -> dict[str, str | None]:
    """Extract policy code, version, effective date and owner from a header block.

    Matching is tolerant of separators (·, |, •, ;) and bold markers, and fields may appear in any order.

    Args:
        header_text: The header block as written in the file.

    Returns:
        A dict with keys policy_code, version, effective_date and owner. A value is None when the field
        is not found; effective_date is kept as written, not parsed into a date.
    """
    return {
        "policy_code": _field(_CODE, header_text),
        "version": _field(_VERSION, header_text),
        "effective_date": _field(_EFFECTIVE, header_text),
        "owner": _field(_OWNER, header_text),
    }


def parse_document(raw: str, doc_id: str, source_path: Path) -> Document:
    """Find the title, header block, metadata and top-level sections of one policy file.

    The title is the first H1; each "## " heading after it starts a section. With sections, the header
    is everything between the H1 and the first section. Without sections, the first paragraph is the
    header only if it contains recognisable metadata, and the rest becomes body_span.

    Args:
        raw: The full decoded file text.
        doc_id: The file name without ".md".
        source_path: Where the file was read from.

    Returns:
        The parsed Document. Every span in it is an offset pair into raw.
    """
    h1 = _H1.search(raw)
    if h1:
        title = strip_inline_markdown(h1.group(1)) or readable_title(doc_id)
        content_start = h1.end()
    else:
        title, content_start = readable_title(doc_id), 0

    h2s = list(_H2.finditer(raw, content_start))
    sections: list[Section] = []
    for i, match in enumerate(h2s):
        heading = strip_inline_markdown(match.group(1))
        numbered = _NUMBERED.match(heading)
        body_end = h2s[i + 1].start() if i + 1 < len(h2s) else len(raw)
        start, end = _trim(raw, match.end(), body_end)
        sections.append(
            Section(doc_id, numbered.group(1) if numbered else heading, heading, start, end),
        )

    region_start, region_end = _trim(raw, content_start, h2s[0].start() if h2s else len(raw))
    header_span: tuple[int, int] | None = None
    body_span: tuple[int, int] | None = None
    if h2s:
        # Header block: everything between the H1 and the first "## " heading.
        if region_end > region_start:
            header_span = (region_start, region_end)
    else:
        # No sections: the first paragraph is the header only if it holds recognisable metadata;
        # the rest of the body goes to the size-based fallback.
        blank = _BLANK_LINE.search(raw, region_start, region_end)
        first_end = blank.start() if blank else region_end
        first = raw[region_start:first_end]
        if first.strip() and any(parse_metadata(first).values()):
            header_span = (region_start, first_end)
            body = _trim(raw, first_end, region_end)
        else:
            body = (region_start, region_end)
        if body[1] > body[0]:
            body_span = body

    header_text = raw[header_span[0] : header_span[1]] if header_span else None
    meta = DocumentMeta(
        doc_id=doc_id,
        title=title,
        header_text=header_text,
        source_path=source_path,
        **parse_metadata(header_text or ""),
    )
    return Document(meta, raw, tuple(sections), content_start, header_span, body_span)


def load_corpus(policy_dir: Path) -> list[Document]:
    """Parse every *.md file directly in policy_dir. Other files are logged and ignored.

    Args:
        policy_dir: Folder holding the policy files. Subfolders are not searched.

    Returns:
        One Document per .md file, sorted by file name.

    Raises:
        CorpusError: If the folder does not exist or holds no .md files.
        UnicodeDecodeError: If a policy file is not valid UTF-8.
    """
    policy_dir = Path(policy_dir)
    if not policy_dir.is_dir():
        raise CorpusError(f"policy directory not found: {policy_dir}")
    documents = []
    for path in sorted(policy_dir.iterdir(), key=lambda p: p.name):
        if not (path.is_file() and path.suffix == ".md"):
            log.info("ignoring %s: not a .md policy file", path.name)
            continue
        raw = path.read_bytes().decode("utf-8")
        documents.append(parse_document(raw, path.stem, path))
    if not documents:
        raise CorpusError(f"no .md policy documents found in {policy_dir}")
    log.info("loaded %d policy documents from %s", len(documents), policy_dir)
    return documents
