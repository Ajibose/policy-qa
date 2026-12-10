from collections.abc import Iterable, Iterator

import numpy as np
import pytest

import app.retrieval as retrieval
from app.config import PROJECT_ROOT, ChunkingConfig, get_settings
from app.ingest import Chunk, build_chunks, load_corpus
from app.retrieval import DenseIndex, format_query, load_embedding_model

INSTRUCTION = "Represent this sentence for searching relevant passages: "
TOKEN_LIMIT = 512


@pytest.fixture(scope="module")
def chunks() -> list[Chunk]:
    corpus = load_corpus(PROJECT_ROOT / "policies")
    return build_chunks(corpus, ChunkingConfig(strategy="structure", prefix=True))


# ---------- query formatting ----------


def test_instruction_added_when_on():
    assert format_query("Can I work from home?", INSTRUCTION, True) == INSTRUCTION + "Can I work from home?"


def test_instruction_not_added_when_off():
    assert format_query("Can I work from home?", INSTRUCTION, False) == "Can I work from home?"


# ---------- index behaviour with a stand-in model (no download) ----------


class RecordingModel:
    """Stand-in for fastembed's TextEmbedding that records what it was asked to embed."""

    def __init__(self) -> None:
        self.passages: list[str] = []
        self.queries: list[str] = []

    def _vector(self, text: str) -> np.ndarray:
        rng = np.random.default_rng(sum(map(ord, text)))
        return rng.random(4, dtype=np.float32) + 0.01

    def passage_embed(self, texts: Iterable[str]) -> Iterator[np.ndarray]:
        for text in texts:
            self.passages.append(text)
            yield self._vector(text)

    def query_embed(self, query: str) -> Iterator[np.ndarray]:
        self.queries.append(query)
        yield self._vector(query)


def _fake_index(monkeypatch, chunks, model: RecordingModel, use_instruction: bool) -> DenseIndex:
    monkeypatch.setattr(retrieval, "load_embedding_model", lambda name, cache_dir: model)
    return DenseIndex(chunks, query_instruction=INSTRUCTION, use_query_instruction=use_instruction)


@pytest.mark.parametrize("use_instruction", [True, False])
def test_chunks_embedded_without_instruction(monkeypatch, chunks, use_instruction):
    model = RecordingModel()
    _fake_index(monkeypatch, chunks, model, use_instruction)
    assert model.passages == [chunk.search_text for chunk in chunks]


@pytest.mark.parametrize("use_instruction", [True, False])
def test_question_gets_instruction_only_when_on(monkeypatch, chunks, use_instruction):
    model = RecordingModel()
    index = _fake_index(monkeypatch, chunks, model, use_instruction)
    index.search("Can I work from home?", k=3)
    expected = INSTRUCTION + "Can I work from home?" if use_instruction else "Can I work from home?"
    assert model.queries == [expected]


def test_empty_index_rejected():
    with pytest.raises(ValueError):
        DenseIndex([])


def test_load_failure_raises_clear_error(tmp_path):
    with pytest.raises(retrieval.EmbeddingModelError, match="EMBEDDING_CACHE_DIR"):
        load_embedding_model("not-a/real-model", tmp_path)


# ---------- real model on the real corpus ----------


@pytest.fixture(scope="module")
def index(chunks) -> DenseIndex:
    return DenseIndex(chunks, query_instruction=INSTRUCTION, use_query_instruction=True)


def test_same_question_same_results(index: DenseIndex):
    question = "How many days of annual leave do I get after my probation ends?"
    assert index.search(question, k=10) == index.search(question, k=10)


def test_results_sorted_with_valid_chunk_ids(index: DenseIndex, chunks):
    results = index.search("Can I bring my dog to the office?", k=10)
    assert len(results) == 10
    scores = [score for _, score in results]
    assert scores == sorted(scores, reverse=True)
    assert {chunk_id for chunk_id, _ in results} <= {chunk.chunk_id for chunk in chunks}


def test_search_rejects_k_below_one(index: DenseIndex):
    with pytest.raises(ValueError):
        index.search("password", k=0)


@pytest.mark.parametrize(
    ("question", "expected_top"),
    [
        # "stole ... phone" vs "lost or stolen device"
        ("Someone stole my company phone on the bus.", "06_it_equipment_and_security_policy#2"),
        # "feeling unwell", "tell" vs "absence", "notify your line manager"; BM25 finds nothing here
        ("I'm feeling unwell and can't come in today. Who do I tell?", "02_sick_leave_policy#2"),
    ],
)
def test_paraphrase_top_result(index: DenseIndex, question: str, expected_top: str):
    assert index.search(question, k=5)[0][0] == expected_top


def test_lost_laptop_finds_loss_section(index: DenseIndex):
    # Section 1 ("Equipment", about company laptops) ranks first; the loss-or-theft section must follow
    # within the top 3.
    top = [chunk_id for chunk_id, _ in index.search("I lost my work laptop. What should I do?", k=3)]
    assert "06_it_equipment_and_security_policy#2" in top


# ---------- token limit ----------


@pytest.mark.parametrize(
    "config",
    [
        ChunkingConfig(strategy="structure", prefix=True),
        ChunkingConfig(strategy="structure", prefix=False),
        ChunkingConfig(strategy="size", prefix=True),
    ],
    ids=["structure-prefix", "structure-no-prefix", "size-prefix"],
)
def test_longest_search_text_within_token_limit(config: ChunkingConfig):
    settings = get_settings()
    model = load_embedding_model(settings.embedding_model, settings.embedding_cache_dir)
    texts = [chunk.search_text for chunk in build_chunks(load_corpus(PROJECT_ROOT / "policies"), config)]
    # The tokenizer truncates at 512, so a count of exactly 512 may hide a longer text; require fewer.
    assert max(model.token_count(text) for text in texts) < TOKEN_LIMIT
