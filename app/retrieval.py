"""Retrieval over chunks: BM25 keyword search, dense embedding search, both merged with RRF, then reranked."""

import argparse
import dataclasses
import logging
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import numpy as np
import snowballstemmer
from fastembed import TextEmbedding
from fastembed.rerank.cross_encoder import TextCrossEncoder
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


class ModelLoadError(RuntimeError):
    """A local model (embedding or reranker) could not be loaded or downloaded."""


def _load_model[M](factory: Callable[..., M], model_name: str, cache_dir: Path, kind: str, setting: str) -> M:
    """Build a fastembed model with factory, turning any failure into a ModelLoadError.

    Args:
        factory: The fastembed model class, called with model_name and cache_dir.
        model_name: The model to load.
        cache_dir: Folder holding downloaded models.
        kind: What the model is for ("embedding", "reranker"), used in the error message.
        setting: The environment variable that names the model, used in the error message.

    Returns:
        The loaded model.

    Raises:
        ModelLoadError: If the model is unknown, cannot be downloaded or cannot be loaded.
    """
    try:
        return factory(model_name=model_name, cache_dir=str(cache_dir))
    except Exception as exc:
        raise ModelLoadError(
            f"could not load {kind} model {model_name!r} into cache folder {cache_dir}: "
            f"{type(exc).__name__}: {str(exc).rstrip('.')}. "
            f"Check that {setting} is a model fastembed supports, that this machine has internet "
            "access for the first download (huggingface.co), and that EMBEDDING_CACHE_DIR is writable "
            "or already holds the model."
        ) from exc


def load_embedding_model(model_name: str, cache_dir: Path) -> TextEmbedding:
    """Load a fastembed embedding model, downloading it into cache_dir if it is not there yet.

    Args:
        model_name: A model name fastembed supports, e.g. "BAAI/bge-small-en-v1.5".
        cache_dir: Folder holding downloaded models. Created if missing.

    Returns:
        The loaded model.

    Raises:
        ModelLoadError: If the model is unknown, cannot be downloaded or cannot be loaded.
    """
    return _load_model(TextEmbedding, model_name, cache_dir, "embedding", "EMBEDDING_MODEL")


def load_reranker_model(model_name: str, cache_dir: Path) -> TextCrossEncoder:
    """Load a fastembed cross-encoder, downloading it into cache_dir if it is not there yet.

    Args:
        model_name: A cross-encoder fastembed supports, e.g. "Xenova/ms-marco-MiniLM-L-6-v2".
        cache_dir: Folder holding downloaded models. Created if missing.

    Returns:
        The loaded model.

    Raises:
        ModelLoadError: If the model is unknown, cannot be downloaded or cannot be loaded.
    """
    return _load_model(TextCrossEncoder, model_name, cache_dir, "reranker", "RERANKER_MODEL")


def format_query(query: str, instruction: str, use_instruction: bool) -> str:
    """Return the text that is embedded for a question.

    Chunks are always embedded as they are; only questions get the instruction.

    Args:
        query: The question.
        instruction: Text placed in front of the question, e.g. bge's retrieval instruction.
        use_instruction: Whether to add the instruction.

    Returns:
        instruction + query when use_instruction is true, otherwise query unchanged.
    """
    return instruction + query if use_instruction else query


def _normalise(vectors: np.ndarray) -> np.ndarray:
    """Scale a vector, or each row of a matrix, to unit length."""
    return vectors / np.linalg.norm(vectors, axis=-1, keepdims=True)


class DenseIndex:
    """Embedding search over the search_text of chunks, held in memory as a NumPy matrix.

    Row i holds the unit-length embedding of chunk i, so a dot product with a unit-length question vector
    is the cosine similarity. Nothing is written to disk except the downloaded model.
    """

    def __init__(
        self,
        chunks: Sequence[Chunk],
        *,
        model_name: str | None = None,
        cache_dir: Path | None = None,
        query_instruction: str | None = None,
        use_query_instruction: bool | None = None,
    ) -> None:
        """Load the embedding model, embed every chunk and store the vectors.

        Arguments left as None take their value from the settings (EMBEDDING_MODEL, EMBEDDING_CACHE_DIR,
        EMBEDDING_QUERY_INSTRUCTION, EMBEDDING_USE_QUERY_INSTRUCTION).

        Args:
            chunks: The chunks to index. Their order decides ties in search().
            model_name: fastembed model name.
            cache_dir: Folder for the downloaded model.
            query_instruction: Text placed in front of questions (never in front of chunks).
            use_query_instruction: Whether questions get the instruction.

        Raises:
            ValueError: If chunks is empty.
            ModelLoadError: If the model cannot be loaded or downloaded.
        """
        if not chunks:
            raise ValueError("cannot build a dense index from zero chunks")
        settings = get_settings()
        self.model_name = model_name or settings.embedding_model
        self.query_instruction = (
            settings.embedding_query_instruction if query_instruction is None else query_instruction
        )
        self.use_query_instruction = (
            settings.embedding_use_query_instruction
            if use_query_instruction is None
            else use_query_instruction
        )
        self._model = load_embedding_model(self.model_name, cache_dir or settings.embedding_cache_dir)

        self._chunk_ids = [chunk.chunk_id for chunk in chunks]
        self._vectors = _normalise(np.array(list(self._model.passage_embed([c.search_text for c in chunks]))))

    def query_text(self, query: str) -> str:
        """Return the text that search() embeds for a question, with or without the instruction."""
        return format_query(query, self.query_instruction, self.use_query_instruction)

    def search(self, query: str, k: int) -> list[tuple[str, float]]:
        """Return the chunks whose embeddings are closest to the question's.

        Args:
            query: The question. The query instruction is added first when enabled.
            k: Maximum number of results.

        Returns:
            Up to k (chunk_id, cosine similarity) pairs, highest first, ties in chunk order.

        Raises:
            ValueError: If k is less than 1.
        """
        if k < 1:
            raise ValueError("k must be at least 1")
        vector = _normalise(next(iter(self._model.query_embed(self.query_text(query)))))
        scores = self._vectors @ vector
        # A stable sort keeps equal scores in chunk order.
        ranked = np.argsort(-scores, kind="stable")[:k]
        return [(self._chunk_ids[i], float(scores[i])) for i in ranked]


def rrf_merge(
    keyword_ids: Sequence[str], dense_ids: Sequence[str], rrf_k: int, chunk_order: Mapping[str, int]
) -> list[tuple[str, float, int | None, int | None]]:
    """Merge two ranked lists of chunk_ids with Reciprocal Rank Fusion.

    Each chunk gets 1 / (rrf_k + position) for every list it appears in (positions start at 1), summed
    per chunk_id. Only positions count, so BM25 and cosine scores never need to be compared.

    Args:
        keyword_ids: chunk_ids from the keyword search, best first.
        dense_ids: chunk_ids from the embedding search, best first.
        rrf_k: The RRF constant.
        chunk_order: Position of every chunk_id in the index; equal scores keep this order.

    Returns:
        (chunk_id, score, keyword_position, dense_position) per distinct chunk_id, highest score first.
        A position is None when the chunk is absent from that list.
    """
    scores: dict[str, float] = {}
    positions: dict[str, list[int | None]] = {}
    for list_index, ids in enumerate((keyword_ids, dense_ids)):
        for position, chunk_id in enumerate(ids, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1 / (rrf_k + position)
            positions.setdefault(chunk_id, [None, None])[list_index] = position
    in_chunk_order = sorted(scores, key=chunk_order.__getitem__)
    ranked = sorted(in_chunk_order, key=lambda chunk_id: -scores[chunk_id])  # stable: ties keep chunk order
    return [(chunk_id, scores[chunk_id], *positions[chunk_id]) for chunk_id in ranked]


class HybridRetriever:
    """Keyword (BM25) and embedding search merged with Reciprocal Rank Fusion, optionally reranked."""

    def __init__(
        self,
        chunks: Sequence[Chunk],
        *,
        use_query_instruction: bool | None = None,
        rerank: bool | None = None,
    ) -> None:
        """Build both indexes from the chunks and, when reranking is on, load the cross-encoder.

        Args:
            chunks: The chunks to index. Their order decides ties in search().
            use_query_instruction: Passed to DenseIndex; None takes EMBEDDING_USE_QUERY_INSTRUCTION.
            rerank: Whether search() reranks; None takes RERANK_ENABLED.

        Raises:
            ValueError: If chunks is empty.
            ModelLoadError: If the embedding or reranker model cannot be loaded or downloaded.
        """
        settings = get_settings()
        self.chunk_order = {chunk.chunk_id: i for i, chunk in enumerate(chunks)}
        self.search_texts = {chunk.chunk_id: chunk.search_text for chunk in chunks}
        self.keyword_index = BM25Index(chunks)
        self.dense_index = DenseIndex(chunks, use_query_instruction=use_query_instruction)
        self.rerank = settings.rerank_enabled if rerank is None else rerank
        # The cross-encoder is only loaded when it will be used.
        self.reranker = (
            load_reranker_model(settings.reranker_model, settings.embedding_cache_dir)
            if self.rerank
            else None
        )

    def hybrid(self, query: str) -> list[tuple[str, float, int | None, int | None]]:
        """Run both searches, take RETRIEVAL_CANDIDATES results from each and merge them, without reranking.

        Args:
            query: The question.

        Returns:
            Every merged (chunk_id, score, keyword_position, dense_position) tuple, as from rrf_merge().
        """
        settings = get_settings()
        keyword_ids = [
            chunk_id for chunk_id, _ in self.keyword_index.search(query, settings.retrieval_candidates)
        ]
        dense_ids = [
            chunk_id for chunk_id, _ in self.dense_index.search(query, settings.retrieval_candidates)
        ]
        return rrf_merge(keyword_ids, dense_ids, settings.rrf_k, self.chunk_order)

    def search(
        self, query: str, k: int | None = None
    ) -> list[tuple[str, float, int | None, int | None, float | None]]:
        """Return the top k hybrid results, reranked by the cross-encoder when reranking is on.

        With reranking on, the top RERANK_CANDIDATES hybrid results are scored as (question, search_text)
        pairs and sorted by that score, highest first; equal scores keep their hybrid order. With
        reranking off, the hybrid order is kept.

        Args:
            query: The question.
            k: Maximum number of results; None takes TOP_K.

        Returns:
            Up to k (chunk_id, rrf_score, keyword_position, dense_position, rerank_score) tuples. The
            first four are as from rrf_merge(); rerank_score is None when reranking is off.
        """
        settings = get_settings()
        k = settings.top_k if k is None else k
        merged = self.hybrid(query)
        if self.reranker is None:
            return [(*result, None) for result in merged[:k]]
        candidates = merged[: settings.rerank_candidates]
        texts = [self.search_texts[chunk_id] for chunk_id, *_ in candidates]
        scores = [float(score) for score in self.reranker.rerank(query, texts)]
        ranked = sorted(range(len(candidates)), key=lambda i: -scores[i])  # stable: ties keep hybrid order
        return [(*candidates[i], scores[i]) for i in ranked[:k]]


def main(argv: list[str] | None = None) -> None:
    """Search the corpus in keyword, dense or hybrid mode and print a question's top k chunks.

    Command-line flags override the chunking and embedding settings from the environment for this run
    only.

    Args:
        argv: Command-line arguments without the program name. Defaults to sys.argv[1:].
    """
    settings = get_settings()
    arg_parser = argparse.ArgumentParser(prog="python -m app.retrieval", description=__doc__)
    arg_parser.add_argument("question")
    arg_parser.add_argument(
        "--k", type=int, default=settings.top_k, help=f"number of results (default TOP_K={settings.top_k})"
    )
    arg_parser.add_argument("--mode", choices=["keyword", "dense", "hybrid"], default="keyword")
    arg_parser.add_argument("--strategy", choices=["structure", "size"], default=None)
    arg_parser.add_argument("--no-prefix", action="store_true", help="search text without the prefix")
    arg_parser.add_argument(
        "--no-instruction", action="store_true", help="dense and hybrid modes: embed the question as is"
    )
    arg_parser.add_argument(
        "--rerank",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="hybrid mode: rerank with the cross-encoder (default RERANK_ENABLED)",
    )
    args = arg_parser.parse_args(argv)
    logging.basicConfig(level=settings.log_level.upper(), format="%(levelname)s %(name)s: %(message)s")

    overrides: dict[str, object] = {}
    if args.strategy:
        overrides["strategy"] = args.strategy
    if args.no_prefix:
        overrides["prefix"] = False
    config = dataclasses.replace(settings.chunking, **overrides)
    chunks = build_chunks(load_corpus(settings.policy_dir), config)
    print(f"config: {config.as_dict()}")

    if args.mode == "keyword":
        keyword_index = BM25Index(chunks)
        print(f"tokens: {tokenize(args.question)}")
        _print_scored(keyword_index.search(args.question, args.k))
        return

    use_instruction = False if args.no_instruction else None
    try:
        if args.mode == "dense":
            dense_index = DenseIndex(chunks, use_query_instruction=use_instruction)
        else:
            retriever = HybridRetriever(chunks, use_query_instruction=use_instruction, rerank=args.rerank)
            dense_index = retriever.dense_index
    except ModelLoadError as exc:
        sys.exit(f"error: {exc}")
    print(f"model: {dense_index.model_name}")
    print(f"embedded query: {dense_index.query_text(args.question)!r}")
    if args.mode == "dense":
        _print_scored(dense_index.search(args.question, args.k))
        return

    print(f"tokens: {tokenize(args.question)}")
    print(f"candidates per search: {settings.retrieval_candidates}, rrf_k: {settings.rrf_k}")
    if retriever.rerank:
        print(f"reranker: {settings.reranker_model}, candidates: {settings.rerank_candidates}")
    else:
        print("reranker: off")
    print(f"    {'chunk_id':<52} {'score':>8}  {'keyword':>7}  {'dense':>5}  {'rerank':>8}")
    for rank, (chunk_id, score, keyword, dense, rerank_score) in enumerate(
        retriever.search(args.question, args.k), start=1
    ):
        rerank_text = "-" if rerank_score is None else f"{rerank_score:.4f}"
        positions = f"{keyword or '-':>7}  {dense or '-':>5}"
        print(f"{rank:>2}. {chunk_id:<52} {score:8.5f}  {positions}  {rerank_text:>8}")


def _print_scored(results: list[tuple[str, float]]) -> None:
    """Print (chunk_id, score) results, one numbered line each."""
    if not results:
        print("no matching chunks")
    for rank, (chunk_id, score) in enumerate(results, start=1):
        print(f"{rank:>2}. {chunk_id:<52} {score:8.4f}")


if __name__ == "__main__":
    main()
