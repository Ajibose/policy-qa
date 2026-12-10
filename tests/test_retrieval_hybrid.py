from collections.abc import Iterator

import pytest

from app.config import PROJECT_ROOT, ChunkingConfig, get_settings
from app.ingest import Chunk, build_chunks, load_corpus
from app.retrieval import HybridRetriever, rrf_merge

KEYWORD = ["a", "b", "c"]
DENSE = ["c", "a", "d"]
ORDER = {chunk_id: i for i, chunk_id in enumerate(["a", "b", "c", "d"])}


def test_fused_score_matches_hand_calculation():
    results = {
        chunk_id: (score, kw, dense) for chunk_id, score, kw, dense in rrf_merge(KEYWORD, DENSE, 60, ORDER)
    }
    # a: keyword position 1, dense position 2 -> 1/61 + 1/62 = 123/3782 = 0.0325225...
    assert results["a"] == (pytest.approx(0.0325225, abs=1e-7), 1, 2)


def test_chunk_found_by_one_search_is_kept():
    results = rrf_merge(KEYWORD, DENSE, 60, ORDER)
    assert ("b", pytest.approx(1 / 62), 2, None) in results  # keyword only
    assert ("d", pytest.approx(1 / 63), None, 3) in results  # dense only


def test_chunk_found_by_both_appears_once():
    ids = [chunk_id for chunk_id, *_ in rrf_merge(KEYWORD, DENSE, 60, ORDER)]
    assert sorted(ids) == ["a", "b", "c", "d"]


HOTEL = "I stayed in a hotel costing NGN 70,000 per night on a domestic work trip. Who approves?"


@pytest.fixture(scope="module")
def chunks() -> list[Chunk]:
    return build_chunks(
        load_corpus(PROJECT_ROOT / "policies"), ChunkingConfig(strategy="structure", prefix=True)
    )


@pytest.fixture(scope="module")
def reranking(chunks) -> HybridRetriever:
    return HybridRetriever(chunks, rerank=True)


def test_same_question_same_results(reranking: HybridRetriever):
    assert reranking.search(HOTEL, k=10) == reranking.search(HOTEL, k=10)


def test_rerank_only_reorders_candidates(reranking: HybridRetriever):
    candidates = get_settings().rerank_candidates
    reranked = {chunk_id for chunk_id, *_ in reranking.search(HOTEL, k=candidates)}
    hybrid = {chunk_id for chunk_id, *_ in reranking.hybrid(HOTEL)[:candidates]}
    assert reranked == hybrid


@pytest.fixture
def rerank_disabled(monkeypatch) -> Iterator[None]:
    monkeypatch.setenv("RERANK_ENABLED", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_rerank_disabled_keeps_hybrid_order(rerank_disabled, chunks):
    retriever = HybridRetriever(chunks)
    assert retriever.reranker is None
    results = retriever.search(HOTEL)
    assert [r[:4] for r in results] == retriever.hybrid(HOTEL)[: get_settings().top_k]
    assert all(r[4] is None for r in results)
