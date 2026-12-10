"""Application settings, read from environment variables and an optional .env file."""

from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent

ChunkingStrategy = Literal["structure", "size"]


@dataclass(frozen=True)
class ChunkingConfig:
    """Every setting that changes the chunks.

    as_dict() covers all of them, so a fingerprint built from it changes whenever the chunks can change.
    """

    strategy: ChunkingStrategy = "structure"
    prefix: bool = True
    cite_header: bool = True
    max_section_words: int = 300
    window_words: int = 120
    overlap_words: int = 20

    def __post_init__(self) -> None:
        if self.strategy not in ("structure", "size"):
            raise ValueError(f"unknown chunking strategy: {self.strategy!r}")
        if self.max_section_words < 1 or self.window_words < 1:
            raise ValueError("MAX_SECTION_WORDS and CHUNK_WINDOW_WORDS must be at least 1")
        if not 0 <= self.overlap_words < min(self.max_section_words, self.window_words):
            raise ValueError("CHUNK_OVERLAP_WORDS must be >= 0 and smaller than the window sizes")

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


class Settings(BaseSettings):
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

    @property
    def chunking(self) -> ChunkingConfig:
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
    return Settings()
