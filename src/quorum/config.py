from pathlib import Path
from typing import Self

from pydantic import SecretStr, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from quorum.errors import QuorumError


class ConfigError(QuorumError):
    pass


class ModelSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="QUORUM_",
        env_file=".env",
        env_ignore_empty=True,
        extra="ignore",
        frozen=True,
    )

    model_dir: Path = Path(".models")


class ChunkSettings(ModelSettings):
    chunk_tokens: int = 512
    chunk_overlap: int = 64

    @model_validator(mode="after")
    def overlap_fits_inside_a_chunk(self) -> Self:
        if not 0 <= self.chunk_overlap < self.chunk_tokens:
            message = "chunk_overlap must be at least 0 and below chunk_tokens"
            raise ValueError(message)
        return self


class Settings(ChunkSettings):
    database_url: SecretStr
    embedder: str = "bge-small-en-v1.5"
    reranker: str = "ms-marco-minilm-l6"
    dense_k: int = 50
    lexical_k: int = 50
    rrf_k: int = 60
    top_n: int = 8
    context_tokens: int = 3000


def load_settings() -> Settings:
    return load(Settings)


def load_model_settings() -> ModelSettings:
    return load(ModelSettings)


def load_chunk_settings() -> ChunkSettings:
    return load(ChunkSettings)


def load[T: BaseSettings](settings_type: type[T]) -> T:
    try:
        return settings_type()
    except ValidationError as error:
        names = ", ".join(
            f"QUORUM_{'.'.join(str(part) for part in problem['loc']).upper()}"
            if problem["loc"]
            else "QUORUM_CHUNK_OVERLAP and QUORUM_CHUNK_TOKENS"
            for problem in error.errors()
        )
        message = f"invalid or missing settings: {names}"
        raise ConfigError(message) from error
