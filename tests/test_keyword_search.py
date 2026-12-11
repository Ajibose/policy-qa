import pytest

from app.config import PROJECT_ROOT, ChunkingConfig
from app.ingest import build_chunks, load_corpus
from app.keyword_search import BM25Index, tokenize

# ---------- tokenize ----------


def test_lowercases_and_stems():
    assert tokenize("Finance") == ["financ"]


def test_removes_thousands_separators():
    assert "80000" in tokenize("NGN 80,000")


def test_policy_code_is_one_token():
    assert tokenize("FIN-01") == ["fin-01"]
    assert tokenize("see IT-01") == ["see", "it-01"]


def test_word_forms_share_a_stem():
    stems = {tokenize(word)[0] for word in ["approve", "approval", "approvals", "approved"]}
    assert len(stems) == 1


def test_function_words_removed_negations_kept():
    assert tokenize("the") == []
    assert tokenize("my") == []
    assert tokenize("not") == ["not"]


def test_question_words_and_weak_modals_removed_obligations_kept():
    assert tokenize("how can") == []
    assert tokenize("not must") == ["not", "must"]


def test_decimal_and_time_stay_whole():
    assert tokenize("1.5") == ["1.5"]
    assert tokenize("10:00") == ["10:00"]


def test_other_hyphens_split_words():
    assert tokenize("Wi-Fi") == ["wi", "fi"]


def test_single_letters_dropped():
    assert tokenize("x y z") == []


def test_tokenize_is_deterministic():
    text = "The company paid NGN 300,000 for my FIN-01 approved Wi-Fi at 10:00 (1.5x)."
    assert all(tokenize(text) == tokenize(text) for _ in range(5))


# ---------- BM25 on the real corpus ----------


@pytest.fixture(scope="module")
def index() -> BM25Index:
    corpus = load_corpus(PROJECT_ROOT / "policies")
    return BM25Index(build_chunks(corpus, ChunkingConfig(strategy="structure", prefix=True)))


@pytest.mark.parametrize(
    ("question", "expected_top"),
    [
        ("What is the per diem for international travel?", "04_business_travel_policy#5"),
        ("What is the minimum password length?", "06_it_equipment_and_security_policy#3"),
        ("How long do I have to use my TOIL?", "10_working_hours_and_overtime_policy#3"),
    ],
)
def test_top_result(index: BM25Index, question: str, expected_top: str):
    results = index.search(question, k=5)
    assert results[0][0] == expected_top


def test_unknown_words_give_no_results(index: BM25Index):
    assert index.search("zxqv blorf", k=5) == []


@pytest.mark.parametrize(
    "question",
    [
        "What is the per diem for international travel?",
        "How long do I have to use my TOIL?",
        "Can I bring my dog to the office?",
    ],
)
def test_scores_positive_and_sorted(index: BM25Index, question: str):
    results = index.search(question, k=10)
    assert results
    assert len(results) <= 10
    scores = [score for _, score in results]
    assert all(score > 0 for score in scores)
    assert scores == sorted(scores, reverse=True)


def test_search_rejects_k_below_one(index: BM25Index):
    with pytest.raises(ValueError):
        index.search("password", k=0)


def test_empty_index_rejected():
    with pytest.raises(ValueError):
        BM25Index([])
