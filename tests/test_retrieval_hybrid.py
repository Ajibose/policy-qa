import pytest

from app.config import PROJECT_ROOT, ChunkingConfig
from app.ingest import build_chunks, load_corpus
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


def test_same_question_same_results():
    chunks = build_chunks(
        load_corpus(PROJECT_ROOT / "policies"), ChunkingConfig(strategy="structure", prefix=True)
    )
    retriever = HybridRetriever(chunks)
    question = "I stayed in a hotel costing NGN 70,000 per night on a domestic work trip. Who approves?"
    assert retriever.search(question, k=10) == retriever.search(question, k=10)
