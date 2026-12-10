"""Keyword retrieval: a tokenizer for policy text and a BM25 index over chunks."""

import argparse
import dataclasses
import logging
import re
from collections.abc import Sequence

import snowballstemmer
from rank_bm25 import BM25Okapi

from app.config import get_settings
from app.ingest import Chunk, build_chunks, load_corpus

# Function words that carry no topic, including question words and the weak modals "can" and "could".
# Negations (no, not, never, nor) are deliberately absent: they can flip the meaning of a question.
# "must", "may" and "should" are also kept, because policies use them to separate obligations from
# permissions.
STOP_WORDS: frozenset[str] = frozenset(
    """
    a an the
    i me my mine myself we us our ours ourselves you your yours yourself yourselves
    he him his himself she her hers herself it its itself they them their theirs themselves
    this that these those what which who whom whose how when where why
    am is are was were be been being
    have has had having do does did doing can could
    about above after against along among around at before behind below between by down during
    for from in inside into near of off on onto out over per since through to toward towards under
    until up upon via with within without
    and or but if many much
    """.split()
)

# Thousands separator: a comma between a digit and a group of exactly three digits ("80,000").
_THOUSANDS_SEPARATOR = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")

# Alternatives are tried left to right at each position, so a policy code wins over its letter part and
# a decimal or time wins over its leading digits. Anything not matched (punctuation, other hyphens,
# apostrophes) separates tokens.
_TOKEN = re.compile(
    r"(?P<code>(?<![^\W\d_])[^\W\d_]{2,}-\d+(?!\w))"  # policy code: fin-01, it-01
    r"|(?P<number>\d+(?:[.:]\d+)*)"  # 80000, 1.5, 10:00
    r"|(?P<word>[^\W\d_]+)"  # a run of letters
)


def tokenize(text: str) -> list[str]:
    """Turn text into BM25 terms.

    The rules, in order: lowercase; drop thousands separators ("80,000" -> "80000"); keep policy codes
    ("fin-01"), decimals ("1.5") and times ("10:00") as single tokens; otherwise take runs of letters, so
    other hyphens split words ("wi-fi" -> "wi", "fi"); drop single-letter words and the words in
    STOP_WORDS; stem the remaining words with the English Snowball stemmer. Numbers and policy codes are
    not stemmed.

    Args:
        text: Any text, a question or a chunk's search_text.

    Returns:
        The tokens in the order they appear. The same text always gives the same tokens.
    """
    text = _THOUSANDS_SEPARATOR.sub("", text.lower())
    stemmer = snowballstemmer.stemmer("english")
    tokens: list[str] = []
    for match in _TOKEN.finditer(text):
        word = match.group("word")
        if word is None:
            tokens.append(match.group())
        elif len(word) > 1 and word not in STOP_WORDS:
            tokens.append(stemmer.stemWord(word))
    return tokens


class BM25Index:
    """An in-memory BM25 (Okapi) index over the search_text of chunks.

    Uses rank_bm25.BM25Okapi with its default parameters. Nothing is written to disk.
    """

    def __init__(self, chunks: Sequence[Chunk]) -> None:
        """Tokenize every chunk's search_text and build the index.

        Args:
            chunks: The chunks to index. Their order decides ties in search().

        Raises:
            ValueError: If chunks is empty.
        """
        if not chunks:
            raise ValueError("cannot build a BM25 index from zero chunks")
        self._chunk_ids = [chunk.chunk_id for chunk in chunks]
        self._bm25 = BM25Okapi([tokenize(chunk.search_text) for chunk in chunks])

    def search(self, query: str, k: int) -> list[tuple[str, float]]:
        """Return the chunks that best match a query.

        Args:
            query: The question, tokenized with tokenize().
            k: Maximum number of results.

        Returns:
            Up to k (chunk_id, score) pairs, highest score first, ties in chunk order. Only chunks with a
            score above 0 are returned, so a query sharing no terms with any chunk gives an empty list.

        Raises:
            ValueError: If k is less than 1.
        """
        if k < 1:
            raise ValueError("k must be at least 1")
        terms = tokenize(query)
        if not terms:
            return []
        scores = self._bm25.get_scores(terms)
        ranked = sorted(range(len(scores)), key=lambda i: (-scores[i], i))
        return [(self._chunk_ids[i], float(scores[i])) for i in ranked[:k] if scores[i] > 0]


def main(argv: list[str] | None = None) -> None:
    """Build a BM25 index over the corpus and print a question's tokens and top k chunks.

    Command-line flags override the chunking settings from the environment for this run only.

    Args:
        argv: Command-line arguments without the program name. Defaults to sys.argv[1:].
    """
    settings = get_settings()
    arg_parser = argparse.ArgumentParser(prog="python -m app.retrieval", description=__doc__)
    arg_parser.add_argument("question")
    arg_parser.add_argument("--k", type=int, default=5, help="number of results (default 5)")
    arg_parser.add_argument("--strategy", choices=["structure", "size"], default=None)
    arg_parser.add_argument("--no-prefix", action="store_true", help="search text without the prefix")
    args = arg_parser.parse_args(argv)
    logging.basicConfig(level=settings.log_level.upper(), format="%(levelname)s %(name)s: %(message)s")

    overrides: dict[str, object] = {}
    if args.strategy:
        overrides["strategy"] = args.strategy
    if args.no_prefix:
        overrides["prefix"] = False
    config = dataclasses.replace(settings.chunking, **overrides)

    index = BM25Index(build_chunks(load_corpus(settings.policy_dir), config))
    print(f"config: {config.as_dict()}")
    print(f"tokens: {tokenize(args.question)}")
    results = index.search(args.question, args.k)
    if not results:
        print("no matching chunks")
    for rank, (chunk_id, score) in enumerate(results, start=1):
        print(f"{rank:>2}. {chunk_id:<52} {score:8.4f}")


if __name__ == "__main__":
    main()
