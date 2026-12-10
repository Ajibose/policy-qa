"""Policy-code and title detection, and resolution of cross-references to doc_ids.

A section that points to another policy instead of stating a rule gets a link to that policy's doc_id.
"""

import logging
import re
from collections.abc import Iterable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.ingest.models import Document

log = logging.getLogger(__name__)

# A policy code such as FIN-01 or IT-01.
POLICY_CODE = re.compile(r"\b[A-Z]{2,5}-\d{1,4}\b")


def _title_pattern(title: str) -> re.Pattern[str]:
    """Case-insensitive whole-phrase pattern for title, allowing any whitespace between words."""
    words = [re.escape(word) for word in title.split()]
    return re.compile(r"(?<!\w)" + r"\s+".join(words) + r"(?!\w)", re.IGNORECASE)


class ReferenceResolver:
    """Maps policy codes (from header metadata) and H1 titles to doc_ids, and finds them in text."""

    def __init__(self, documents: Iterable["Document"]) -> None:
        """Index the policy codes and H1 titles of documents.

        When two documents share a policy code, the first keeps it and a warning is logged. Documents
        without an H1 are not matched by title, since their title is derived from the file name.

        Args:
            documents: Every document that may be referenced.
        """
        self._by_code: dict[str, str] = {}
        self._titles: list[tuple[re.Pattern[str], str]] = []
        self._warned: set[tuple[str, str]] = set()
        for doc in documents:
            code = doc.meta.policy_code
            if code:
                if code in self._by_code:
                    log.warning(
                        "policy code %s is used by %s and %s; keeping the first",
                        code,
                        self._by_code[code],
                        doc.meta.doc_id,
                    )
                else:
                    self._by_code[code] = doc.meta.doc_id
            if doc.has_h1 and doc.meta.title.strip():
                self._titles.append((_title_pattern(doc.meta.title), doc.meta.doc_id))

    @property
    def codes(self) -> dict[str, str]:
        """A copy of the policy code -> doc_id map."""
        return dict(self._by_code)

    def find(self, doc_id: str, text: str) -> tuple[str, ...]:
        """Find the documents that text refers to by policy code or exact title.

        Titles match case-insensitively as whole words, with any whitespace between words. Unknown codes
        are ignored, with one warning per (doc_id, code).

        Args:
            doc_id: The document text belongs to; it is never returned.
            text: The text to search.

        Returns:
            Distinct doc_ids in order of first mention.
        """
        hits: list[tuple[int, str]] = []
        for match in POLICY_CODE.finditer(text):
            code = match.group()
            target = self._by_code.get(code)
            if target is None:
                if (doc_id, code) not in self._warned:
                    self._warned.add((doc_id, code))
                    log.warning("unknown policy code %s in %s; ignored", code, doc_id)
                continue
            hits.append((match.start(), target))
        for pattern, target in self._titles:
            if target == doc_id:
                continue
            hits.extend((match.start(), target) for match in pattern.finditer(text))
        found: list[str] = []
        for _, target in sorted(hits):
            if target != doc_id and target not in found:
                found.append(target)
        return tuple(found)
