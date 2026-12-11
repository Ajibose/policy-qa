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
    max_section_words: int = 300
    window_words: int = 120
    overlap_words: int = 20

    def __post_init__(self) -> None:
        """Reject settings that cannot produce chunks.

        Raises:
            ValueError: If the strategy is unknown, a window size is below 1, or the overlap is negative
                or not smaller than both window sizes.
        """
        if self.strategy not in ("structure", "size"):
            raise ValueError(f"unknown chunking strategy: {self.strategy!r}")
        if self.max_section_words < 1 or self.window_words < 1:
            raise ValueError("MAX_SECTION_WORDS and CHUNK_WINDOW_WORDS must be at least 1")
        if not 0 <= self.overlap_words < min(self.max_section_words, self.window_words):
            raise ValueError("CHUNK_OVERLAP_WORDS must be >= 0 and smaller than the window sizes")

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

    host: str = "0.0.0.0"
    port: int = 8000
    log_level: str = "INFO"
    policy_dir: Path = PROJECT_ROOT / "policies"

    # Chunking. "structure" is the production strategy; "size" is a fixed-window baseline kept for
    # retrieval comparisons.
    chunking_strategy: ChunkingStrategy = "structure"
    chunk_prefix: bool = True
    cite_header: bool = True
    max_section_words: int = 300  # must stay under the embedding model's token limit
    chunk_window_words: int = 120
    chunk_overlap_words: int = 20

    # Embeddings. The model runs locally (fastembed, ONNX) and is downloaded into embedding_cache_dir on
    # first use. The instruction is prepended to questions only, never to chunks: bge models are trained
    # with it on the query side for short-question-to-passage retrieval.
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_cache_dir: Path = PROJECT_ROOT / ".cache" / "fastembed"
    embedding_query_instruction: str = "Represent this sentence for searching relevant passages: "
    embedding_use_query_instruction: bool = True

    # Hybrid retrieval: how many results each search contributes, and the RRF constant k in
    # 1 / (k + position). A larger RRF_K flattens the difference between high and low positions.
    retrieval_candidates: int = 20
    rrf_k: int = 60

    # Reranking: a cross-encoder scores (question, chunk) pairs for the top rerank_candidates hybrid
    # results and reorders them. It runs locally (fastembed, ONNX) and downloads into embedding_cache_dir.
    # top_k is how many results retrieval returns, reranked or not.
    reranker_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    rerank_enabled: bool = True
    rerank_candidates: int = 10
    top_k: int = 5

    # Model. The key is optional here so that settings, retrieval, ingestion and tests work without it;
    # building the model client refuses to start without one.
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-haiku-5-5"
    anthropic_effort: Effort = "low"
    llm_max_output_tokens: int = 2048

    # Time budget. One deadline covers the whole request; each attempt gets at most
    # llm_call_timeout_seconds of it, and no attempt starts with less than llm_min_call_seconds left.
    request_deadline_seconds: float = 50
    llm_call_timeout_seconds: float = 20
    llm_min_call_seconds: float = 5
    llm_max_attempts: int = 3

    @property
    def chunking(self) -> ChunkingConfig:
        """The chunking settings as a validated ChunkingConfig.

        Raises:
            ValueError: If the combination of chunking settings is invalid.
        """
        return ChunkingConfig(
            strategy=self.chunking_strategy,
            prefix=self.chunk_prefix,
            cite_header=self.cite_header,
            max_section_words=self.max_section_words,
            window_words=self.chunk_window_words,
            overlap_words=self.chunk_overlap_words,
        )


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings, read from the environment on the first call and cached."""
    return Settings()
