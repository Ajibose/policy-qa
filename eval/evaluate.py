"""Evaluation: grade answers from the running API against a rubric, or compare retrieval configurations.

`python -m eval.evaluate` posts every question to /ask and writes results.csv, eval/extra_results.csv
and eval/review.md. `python -m eval.evaluate --search-only` runs retrieval in-process (no server, no key,
no model call) and writes eval/retrieval_comparison.csv and eval/retrieval_ranks.csv.
"""

import argparse
import csv
import dataclasses
import json
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from app.config import PROJECT_ROOT, RERANK_CANDIDATES, ChunkingConfig, get_settings
from app.ingest import Chunk, build_chunks, load_corpus

EVAL_DIR = Path(__file__).resolve().parent
RESULTS_COLUMNS = ["id", "question", "answered", "answer", "citations", "outcome", "notes"]
# Outcomes whose notes stay empty: nothing went wrong.
GOOD_OUTCOMES = {"correct", "correct_refusal"}
# How deep ranks are looked up: the reranker only reorders the top RERANK_CANDIDATES hybrid results, so
# a rank below that would not be a reranked rank.
UNRERANKED_DEPTH = 20
# Fixed retrieval cut-offs for the search-only table, so it does not change with TOP_K.
SEARCH_CUTOFFS = (3, 5, 7)


# --- Rubric and fact matching -------------------------------------------------------------------------


@dataclass(frozen=True)
class Expected:
    """One rubric row from eval/expected.csv.

    Attributes:
        id: The question id.
        refuse: Whether the documents do not answer the question.
        sections: Every "doc_id#section" the answer must cite.
        facts: Every required fact, each as its alternatives; one alternative per fact must match.
        override_outcome: If set, replaces the suggested outcome.
        override_reason: The note that goes with the override.
    """

    id: str
    refuse: bool
    sections: tuple[str, ...] = ()
    facts: tuple[tuple[str, ...], ...] = ()
    override_outcome: str = ""
    override_reason: str = ""


def _split(value: str, separator: str) -> list[str]:
    """Split a rubric cell and drop empty parts."""
    return [part.strip() for part in value.split(separator) if part.strip()]


def load_rubric(path: Path = EVAL_DIR / "expected.csv") -> dict[str, Expected]:
    """Read the rubric.

    Args:
        path: The rubric CSV. ";" separates requirements and "|" separates alternatives.

    Returns:
        The rubric rows by question id.
    """
    with path.open(newline="", encoding="utf-8") as f:
        return {
            row["id"]: Expected(
                id=row["id"],
                refuse=row["refuse"].strip().lower() == "true",
                sections=tuple(_split(row["expected_sections"], ";")),
                facts=tuple(tuple(_split(req, "|")) for req in _split(row["key_facts"], ";")),
                override_outcome=row["override_outcome"].strip(),
                override_reason=row["override_reason"].strip(),
            )
            for row in csv.DictReader(f)
        }


def normalise(text: str) -> str:
    """Normalise text for fact matching.

    Lowercases, removes Markdown symbols (* _ ` #), collapses whitespace and removes commas between digits
    ("80,000" -> "80000").
    """
    text = re.sub(r"[*_`#]", "", text.lower())
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"(?<=\d),(?=\d)", "", text)


def fact_matches(fact: str, answer: str) -> bool:
    """Whether a fact appears in the answer, starting at a word start.

    No letter or digit may come right before the match, so "5 days" does not match inside "15 days",
    while "declare" still matches "declared".
    """
    pattern = r"(?<![^\W_])" + re.escape(normalise(fact))
    return re.search(pattern, normalise(answer)) is not None


# --- Grading ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class AskResponse:
    """The outcome of one POST /ask.

    Attributes:
        status: The HTTP status, or 0 when no response arrived.
        body: The JSON body ({} when it could not be read).
        seconds: Time taken by the request.
        error: For a failed request, the error message.
    """

    status: int
    body: dict = field(default_factory=dict)
    seconds: float = 0.0
    error: str = ""


@dataclass(frozen=True)
class Judgement:
    """A suggested outcome.

    Attributes:
        outcome: One of the contract's outcome values.
        reasons: Why, as short phrases.
        overridden: Whether the outcome comes from the rubric's override.
    """

    outcome: str
    reasons: tuple[str, ...]
    overridden: bool = False

    @property
    def notes(self) -> str:
        """The notes column: the reasons, except for a good outcome the rubric did not override."""
        return "" if self.outcome in GOOD_OUTCOMES and not self.overridden else "; ".join(self.reasons)


def cited_sections(body: dict) -> list[str]:
    """The unique "doc_id#section" values of a response's citations, in order."""
    return list(dict.fromkeys(f"{c['doc_id']}#{c['section']}" for c in body.get("citations", [])))


def judge(
    expected: Expected, response: AskResponse, rank_of: Callable[[str], str] | None = None
) -> Judgement:
    """Suggest an outcome for one answer from the rubric.

    Args:
        expected: The rubric row.
        response: The API response.
        rank_of: Describes where retrieval ranked a section, for notes on missing sections.

    Returns:
        The suggested outcome and its reasons. An override in the rubric replaces both.
    """
    judgement = _judge(expected, response, rank_of)
    if expected.override_outcome:
        return Judgement(expected.override_outcome, (expected.override_reason,), overridden=True)
    return judgement


def _judge(expected: Expected, response: AskResponse, rank_of: Callable[[str], str] | None) -> Judgement:
    """The rubric's outcome rules, before any override."""
    if response.status != 200:
        status = f"HTTP {response.status} " if response.status else ""
        return Judgement("incorrect", (f"request failed: {status}{response.error}",))

    body = response.body
    cited = cited_sections(body)

    def where(section: str) -> str:
        return f"{section} not cited; {rank_of(section)}" if rank_of else f"{section} not cited"

    if expected.refuse:
        if not body["answered"]:
            return Judgement("correct_refusal", ("refused, as expected",))
        return Judgement(
            "missed_refusal",
            (f"answered, but the documents do not cover this; cited {', '.join(cited) or 'nothing'}",),
        )
    if not body["answered"]:
        return Judgement(
            "wrong_refusal", tuple(f"refused, but expected {where(section)}" for section in expected.sections)
        )

    missing_sections = [s for s in expected.sections if s not in cited]
    missing_facts = [
        alts for alts in expected.facts if not any(fact_matches(a, body["answer"]) for a in alts)
    ]
    if not missing_sections and not missing_facts:
        return Judgement("correct", ("all expected sections cited", "all key facts found"))
    reasons = tuple(where(s) for s in missing_sections) + tuple(
        f"missing fact: {' | '.join(alts)}" for alts in missing_facts
    )
    any_hit = len(missing_sections) < len(expected.sections) or len(missing_facts) < len(expected.facts)
    return Judgement("partially_correct" if any_hit else "incorrect", reasons)


def results_row(
    question_id: str, question: str, response: AskResponse, judgement: Judgement
) -> dict[str, str]:
    """One results.csv row in the contract's 7 columns.

    A failed request has no answer, so answered, answer and citations stay empty.
    """
    body = response.body if response.status == 200 else {}
    return {
        "id": question_id,
        "question": question,
        "answered": "" if not body else ("true" if body["answered"] else "false"),
        "answer": body.get("answer", ""),
        "citations": ";".join(cited_sections(body)),
        "outcome": judgement.outcome,
        "notes": judgement.notes,
    }


# --- Retrieval ranks ----------------------------------------------------------------------------------


def _ordinal(n: int) -> str:
    """1 -> "1st", 2 -> "2nd", 11 -> "11th"."""
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def chunk_sections(chunk: Chunk) -> set[str]:
    """The "doc_id#section" values a retrieved chunk counts for.

    A size window can cross sections, so it counts for every section it covers.
    """
    sections = chunk.covered_sections if chunk.strategy == "size" else (chunk.section,)
    return {f"{chunk.doc_id}#{section}" for section in sections}


def section_ranks(
    chunk_ids: Sequence[str], chunks_by_id: dict[str, Chunk], sections: Sequence[str]
) -> dict[str, int | None]:
    """The 1-based rank of the first retrieved chunk that counts for each section, or None if none does."""
    ranks: dict[str, int | None] = dict.fromkeys(sections)
    for rank, chunk_id in enumerate(chunk_ids, start=1):
        for section in chunk_sections(chunks_by_id[chunk_id]) & set(sections):
            if ranks[section] is None:
                ranks[section] = rank
    return ranks


def describe_rank(rank: int | None, depth: int, top_k: int) -> str:
    """A note on where retrieval ranked a section."""
    if rank is None:
        return f"not in the top {depth} retrieved"
    if rank > top_k:
        return f"retrieval ranked it {_ordinal(rank)}, only the top {top_k} are sent to the model"
    return f"retrieval ranked it {_ordinal(rank)}, so it was sent to the model"


class ProductionRanks:
    """Ranks sections with the retrieval configured in the local settings; models load on first use."""

    def __init__(self) -> None:
        """Defer loading: ranks are only needed when an answer misses a section."""
        self._retriever = None
        self._chunks_by_id: dict[str, Chunk] = {}

    def describer(self, question: str) -> Callable[[str], str]:
        """Return a function describing where retrieval ranked a section for this question."""

        def describe(section: str) -> str:
            from app.retrieval import HybridRetriever

            settings = get_settings()
            if self._retriever is None:
                chunks = build_chunks(load_corpus(settings.policy_dir), settings.chunking)
                self._chunks_by_id = {c.chunk_id: c for c in chunks}
                self._retriever = HybridRetriever(chunks)
            depth = RERANK_CANDIDATES if self._retriever.rerank else UNRERANKED_DEPTH
            ids = [r[0] for r in self._retriever.search(question, k=depth)]
            rank = section_ranks(ids, self._chunks_by_id, [section])[section]
            return describe_rank(rank, depth, settings.top_k)

        return describe


# --- Answers mode -------------------------------------------------------------------------------------


def _read_questions(path: Path) -> list[dict[str, str]]:
    """Read a questions CSV as dicts."""
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _write_csv(path: Path, columns: list[str], rows: list[dict[str, str]]) -> None:
    """Write rows to a CSV file with the given columns."""
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def ask(url: str, question: str) -> AskResponse:
    """POST one question to /ask and time it."""
    request = urllib.request.Request(
        f"{url}/ask",
        data=json.dumps({"question": question}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    start = time.perf_counter()
    try:
        # Above the service's 60 s limit, so a slow request is reported by the service, not cut off here.
        with urllib.request.urlopen(request, timeout=90) as reply:
            body = json.load(reply)
            return AskResponse(reply.status, body, time.perf_counter() - start)
    except urllib.error.HTTPError as exc:
        try:
            error = json.load(exc).get("error", "")
        except (ValueError, AttributeError):
            error = ""
        return AskResponse(exc.code, {}, time.perf_counter() - start, error)
    except (urllib.error.URLError, TimeoutError) as exc:
        return AskResponse(0, {}, time.perf_counter() - start, str(exc))


def _server_is_up(url: str) -> bool:
    """Whether GET /health answers 200."""
    try:
        with urllib.request.urlopen(f"{url}/health", timeout=5) as reply:
            return reply.status == 200
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        return False


def _review_entry(question_id: str, question: str, response: AskResponse, judgement: Judgement) -> str:
    """One question's section of review.md."""
    lines = [f"## {question_id}. {question}", ""]
    if response.status == 200:
        body = response.body
        lines.append(f"- answered: {str(body['answered']).lower()} ({response.seconds:.2f} s)")
        lines.append(f"- answer: {body['answer']}")
        lines.append("- citations:" if body["citations"] else "- citations: none")
        for c in body["citations"]:
            lines.append(f"  - `{c['doc_id']}#{c['section']}`: {c['quote']}")
    else:
        lines.append(f"- no answer ({response.seconds:.2f} s)")
    lines.append(f"- suggested outcome: **{judgement.outcome}**: {'; '.join(judgement.reasons)}")
    return "\n".join(lines) + "\n"


def run_answers(url: str) -> None:
    """Ask every question through the API, grade the answers and write the result files."""
    if not _server_is_up(url):
        sys.exit("Start the server first: make run")
    rubric = load_rubric()
    official = _read_questions(EVAL_DIR / "test_questions.csv")
    extras = _read_questions(EVAL_DIR / "extra_questions.csv")
    ranks = ProductionRanks()

    settings = get_settings()
    review = [
        "# Evaluation review",
        "",
        f"Date: {date.today().isoformat()}",
        "",
        "Settings below are read from the local settings of the machine running this script; the server "
        "uses its own environment.",
        "",
        f"- model: {settings.anthropic_model}, effort: {settings.anthropic_effort}",
        f"- TOP_K: {settings.top_k}, reranking: {settings.rerank_enabled}",
        f"- chunking: {settings.chunking.as_dict()}",
        "",
    ]
    rows: dict[str, list[dict[str, str]]] = {"official": [], "extra": []}
    outcomes: dict[str, Counter[str]] = {"official": Counter(), "extra": Counter()}
    seconds: list[float] = []
    for group, questions in (("official", official), ("extra", extras)):
        for q in questions:
            print(f"{q['id']}: {q['question']}", flush=True)
            response = ask(url, q["question"])
            judgement = judge(rubric[q["id"]], response, ranks.describer(q["question"]))
            row = results_row(q["id"], q["question"], response, judgement)
            if group == "extra":
                row["tests"] = q["tests"]
            rows[group].append(row)
            outcomes[group][judgement.outcome] += 1
            seconds.append(response.seconds)
            review.append(_review_entry(q["id"], q["question"], response, judgement))

    _write_csv(PROJECT_ROOT / "results.csv", RESULTS_COLUMNS, rows["official"])
    _write_csv(EVAL_DIR / "extra_results.csv", [*RESULTS_COLUMNS, "tests"], rows["extra"])
    (EVAL_DIR / "review.md").write_text("\n".join(review), encoding="utf-8")

    for group in ("official", "extra"):
        print(f"\n{group} ({sum(outcomes[group].values())} questions):")
        for outcome, count in outcomes[group].most_common():
            print(f"  {outcome}: {count}")
    print(
        f"\nresponse time: min {min(seconds):.2f} s, median {statistics.median(seconds):.2f} s, "
        f"max {max(seconds):.2f} s"
    )
    print("wrote results.csv, eval/extra_results.csv, eval/review.md")


# --- Search-only mode ---------------------------------------------------------------------------------


def run_search_only() -> None:
    """Compare retrieval configurations on the answerable official questions and write the tables."""
    from app.retrieval import HybridRetriever

    settings = get_settings()
    rubric = load_rubric()
    questions = [q for q in _read_questions(EVAL_DIR / "test_questions.csv") if not rubric[q["id"]].refuse]
    documents = load_corpus(settings.policy_dir)
    # Fixed definitions, independent of the local chunking settings, so the table is reproducible.
    base = ChunkingConfig(strategy="structure", prefix=True)

    def chunks_for(config: ChunkingConfig) -> tuple[list[Chunk], dict[str, Chunk]]:
        chunks = build_chunks(documents, config)
        return chunks, {c.chunk_id: c for c in chunks}

    base_chunks, base_by_id = chunks_for(base)
    size_chunks, size_by_id = chunks_for(dataclasses.replace(base, strategy="size"))
    flat_chunks, flat_by_id = chunks_for(dataclasses.replace(base, prefix=False))

    hybrid = HybridRetriever(base_chunks, use_query_instruction=True, rerank=False)
    keyword, dense = hybrid.keyword_index, hybrid.dense_index
    reranked = HybridRetriever(base_chunks, use_query_instruction=True, rerank=True)
    size_reranked = HybridRetriever(size_chunks, use_query_instruction=True, rerank=True)
    flat_reranked = HybridRetriever(flat_chunks, use_query_instruction=True, rerank=True)
    plain_reranked = HybridRetriever(base_chunks, use_query_instruction=False, rerank=True)

    def ids(results: Sequence[tuple]) -> list[str]:
        return [r[0] for r in results]

    configurations: list[tuple[str, Callable[[str], list[str]], dict[str, Chunk]]] = [
        ("keyword only", lambda q: ids(keyword.search(q, UNRERANKED_DEPTH)), base_by_id),
        ("embedding only", lambda q: ids(dense.search(q, UNRERANKED_DEPTH)), base_by_id),
        ("hybrid", lambda q: ids(hybrid.search(q, UNRERANKED_DEPTH)), base_by_id),
        ("hybrid + rerank (production)", lambda q: ids(reranked.search(q, RERANK_CANDIDATES)), base_by_id),
        (
            "hybrid + rerank, size chunking",
            lambda q: ids(size_reranked.search(q, RERANK_CANDIDATES)),
            size_by_id,
        ),
        ("hybrid + rerank, no prefix", lambda q: ids(flat_reranked.search(q, RERANK_CANDIDATES)), flat_by_id),
        (
            "hybrid + rerank, no query instruction",
            lambda q: ids(plain_reranked.search(q, RERANK_CANDIDATES)),
            base_by_id,
        ),
    ]

    table: list[dict[str, str]] = []
    rank_rows: list[dict[str, str]] = []
    for name, search, chunks_by_id in configurations:
        at_rank_1 = 0
        all_in_top = dict.fromkeys(SEARCH_CUTOFFS, 0)
        for q in questions:
            expected = rubric[q["id"]].sections
            ranks = section_ranks(search(q["question"]), chunks_by_id, expected)
            for n in SEARCH_CUTOFFS:
                all_in_top[n] += all(r is not None and r <= n for r in ranks.values())
            at_rank_1 += any(r == 1 for r in ranks.values())
            for section, rank in ranks.items():
                rank_rows.append(
                    {
                        "id": q["id"],
                        "configuration": name,
                        "section": section,
                        "rank": "" if rank is None else str(rank),
                    }
                )
        table.append(
            {
                "configuration": name,
                "expected_at_rank_1": str(at_rank_1),
                **{f"all_in_top_{n}": str(all_in_top[n]) for n in SEARCH_CUTOFFS},
                "questions": str(len(questions)),
            }
        )

    _write_csv(EVAL_DIR / "retrieval_comparison.csv", list(table[0]), table)
    _write_csv(EVAL_DIR / "retrieval_ranks.csv", ["id", "configuration", "section", "rank"], rank_rows)

    print(f"\nanswerable official questions: {len(questions)}\n")
    header = "".join(f"{'all in top ' + str(n):>13}" for n in SEARCH_CUTOFFS)
    print(f"{'configuration':<40} {'at rank 1':>10}{header}")
    for row in table:
        cells = "".join(f"{row[f'all_in_top_{n}']:>13}" for n in SEARCH_CUTOFFS)
        print(f"{row['configuration']:<40} {row['expected_at_rank_1']:>10}{cells}")
    print("\nwrote eval/retrieval_comparison.csv, eval/retrieval_ranks.csv")


def main(argv: list[str] | None = None) -> None:
    """Run the evaluation.

    Args:
        argv: Command-line arguments without the program name. Defaults to sys.argv[1:].
    """
    parser = argparse.ArgumentParser(prog="python -m eval.evaluate", description=__doc__)
    parser.add_argument("--url", default="http://localhost:8000", help="where the service runs")
    parser.add_argument("--search-only", action="store_true", help="compare retrieval only; no server")
    args = parser.parse_args(argv)
    if args.search_only:
        run_search_only()
    else:
        run_answers(args.url.rstrip("/"))


if __name__ == "__main__":
    main()
