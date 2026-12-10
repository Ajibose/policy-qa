"""Inspection CLI: one line per chunk, then totals.

python -m app.ingest [--strategy structure|size] [--no-prefix] [--no-header] [--show-text]
"""

import argparse
import dataclasses
import logging
from collections import Counter

from app.config import get_settings
from app.ingest import build_chunks, load_corpus


def main(argv: list[str] | None = None) -> None:
    """Load the corpus, chunk it and print one line per chunk followed by per-document totals.

    Command-line flags override the chunking settings from the environment for this run only.

    Args:
        argv: Command-line arguments without the program name. Defaults to sys.argv[1:].
    """
    settings = get_settings()
    arg_parser = argparse.ArgumentParser(prog="python -m app.ingest", description=__doc__)
    arg_parser.add_argument("--strategy", choices=["structure", "size"], default=None)
    arg_parser.add_argument("--no-prefix", action="store_true", help="search text without the prefix")
    arg_parser.add_argument("--no-header", action="store_true", help="no section 0 header chunks")
    arg_parser.add_argument("--show-text", action="store_true", help="print text and search_text too")
    args = arg_parser.parse_args(argv)
    logging.basicConfig(level=settings.log_level.upper(), format="%(levelname)s %(name)s: %(message)s")

    config = settings.chunking
    overrides: dict[str, object] = {}
    if args.strategy:
        overrides["strategy"] = args.strategy
    if args.no_prefix:
        overrides["prefix"] = False
    if args.no_header:
        overrides["cite_header"] = False
    config = dataclasses.replace(config, **overrides)

    documents = load_corpus(settings.policy_dir)
    chunks = build_chunks(documents, config)
    print(f"config: {config.as_dict()}")
    print(f"{'chunk_id':<52} {'section':<8} {'part':>4} {'words':>5}  covered_sections  references")
    for chunk in chunks:
        print(
            f"{chunk.chunk_id:<52} {chunk.section!r:<8} {chunk.part:>4} {chunk.word_count:>5}  "
            f"{list(chunk.covered_sections)}  {list(chunk.references)}"
        )
        if args.show_text:
            print("  --- text ---\n" + _indent(chunk.text))
            print("  --- search_text ---\n" + _indent(chunk.search_text) + "\n")

    per_doc = Counter(chunk.doc_id for chunk in chunks)
    words = Counter()
    for chunk in chunks:
        words[chunk.doc_id] += chunk.word_count
    print("\ntotals per document:")
    for doc in documents:
        doc_id = doc.meta.doc_id
        print(f"  {doc_id:<42} {per_doc[doc_id]:>3} chunks {words[doc_id]:>5} words")
    print(f"overall: {len(documents)} documents, {len(chunks)} chunks ({config.strategy})")


def _indent(text: str) -> str:
    return "\n".join("    " + line for line in text.splitlines())


if __name__ == "__main__":
    main()
