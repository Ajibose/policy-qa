"""Application settings, read from environment variables and an optional .env file."""

from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent

ChunkingStrategy = Literal["structure", "size"]
Effort = Literal["low", "medium", "high", "xhigh", "max"]

# Fixed values. These are not environment settings: they do not differ between deployments, the
# evaluation does not compare them, and they name no outside model that could be retired.

# Time budget for one /ask request; the contract allows 60 s, so this leaves a margin.
REQUEST_DEADLINE_SECONDS = 50.0
# Longest single model call, so a slow attempt still leaves time for a retry within the deadline.
LLM_CALL_TIMEOUT_SECONDS = 20.0
# No attempt starts with less time than this. A typical call takes about 3 s, so this is a margin above it.
LLM_MIN_CALL_SECONDS = 5.0
# Model calls per request: the first try and up to two retries of transient errors.
LLM_MAX_ATTEMPTS = 3
# Covers the model's thinking as well as the short JSON reply; set with headroom so replies are not cut off.
LLM_MAX_OUTPUT_TOKENS = 2048
# Longer sections are split into windows; must stay under the embedding model's 512-token limit.
MAX_SECTION_WORDS = 300
# Window size for the size-based baseline and for documents without sections.
CHUNK_WINDOW_WORDS = 120
# Words repeated between consecutive windows, so sentences near a window boundary appear in both windows
# with their neighbours. Windows never cut a sentence.
CHUNK_OVERLAP_WORDS = 20
# Local embedding model (fastembed, ONNX), pinned so the index does not change under us.
EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
# Prepended to questions only, never to chunks: bge models are trained with it on the query side.
EMBEDDING_QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "
# Local cross-encoder (fastembed, ONNX) that reranks the hybrid results.
RERANKER_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"
# Results each search (keyword and embedding) contributes to the merge.
RETRIEVAL_CANDIDATES = 20
# RRF constant k in 1 / (k + position); a larger k flattens the gap between high and low positions.
RRF_K = 60
# Hybrid results the cross-encoder scores; kept above TOP_K so reranking still filters as well as orders.
# Not tuned; more candidates add reranking time per request.
RERANK_CANDIDATES = 10


@dataclass(frozen=True)
class ChunkingConfig:
    """Every setting that changes the chunks.

    as_dict() covers all of them, so a fingerprint built from it changes whenever the chunks can change.

    Attributes:
        strategy: "structure" (one chunk per section) or "size" (fixed word windows, a baseline).
        prefix: Whether search_text starts with the document title, policy code and heading.
        cite_header: Whether the header block becomes its own citable chunk (section "0").
        max_section_words: Sections longer than this are split into windows of at most this many words.
        window_words: Window size for the size strategy and for documents without sections.
        overlap_words: Words repeated between consecutive windows.
    """

    strategy: ChunkingStrategy = "structure"
    prefix: bool = True
    cite_header: bool = True
    max_section_words: int = MAX_SECTION_WORDS
    window_words: int = CHUNK_WINDOW_WORDS
    overlap_words: int = CHUNK_OVERLAP_WORDS

    def __post_init__(self) -> None:
        """Reject settings that cannot produce chunks.

        Raises:
            ValueError: If the strategy is unknown, a window size is below 1, or the overlap is negative
                or not smaller than both window sizes.
        """
        if self.strategy not in ("structure", "size"):
            raise ValueError(f"unknown chunking strategy: {self.strategy!r}")
        if self.max_section_words < 1 or self.window_words < 1:
            raise ValueError("max_section_words and window_words must be at least 1")
        if not 0 <= self.overlap_words < min(self.max_section_words, self.window_words):
            raise ValueError("overlap_words must be >= 0 and smaller than the window sizes")

    def as_dict(self) -> dict[str, object]:
        """Return every field as a plain dict, suitable for logging and fingerprinting."""
        return asdict(self)


class Settings(BaseSettings):
    """Service settings, read from environment variables, then from .env in the project root.

    Field names map to upper-case variable names (port -> PORT). Unknown variables are ignored.
    Relative paths are not resolved here; the defaults are absolute paths under the project root.
    """

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Deployment: differ between machines.
    host: str = "0.0.0.0"
    port: int = 8000
    log_level: str = "INFO"
    policy_dir: Path = PROJECT_ROOT / "policies"
    # Downloaded embedding and reranker models.
    embedding_cache_dir: Path = PROJECT_ROOT / ".cache" / "fastembed"

    # Model. The key is optional here so that settings, retrieval, ingestion and tests work without it;
    # building the model client refuses to start without one. The model ID is a setting because
    # Anthropic retires models.
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-haiku-5-5"
    anthropic_effort: Effort = "low"

    # Compared by the evaluation. "structure" is the production chunking strategy; "size" is a
    # fixed-window baseline. top_k is how many results retrieval returns, reranked or not.
    chunking_strategy: ChunkingStrategy = "structure"
    chunk_prefix: bool = True
    cite_header: bool = True
    rerank_enabled: bool = True
    embedding_use_query_instruction: bool = True
    top_k: int = 7

    @property
    def chunking(self) -> ChunkingConfig:
        """The chunking settings as a validated ChunkingConfig; window sizes keep their defaults.

        Raises:
            ValueError: If the combination of chunking settings is invalid.
        """
        return ChunkingConfig(
            strategy=self.chunking_strategy,
            prefix=self.chunk_prefix,
            cite_header=self.cite_header,
        )


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings, read from the environment on the first call and cached."""
    return Settings()
