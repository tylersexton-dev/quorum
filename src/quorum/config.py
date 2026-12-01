from pathlib import Path

from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from quorum.errors import QuorumError


class ConfigError(QuorumError):
    pass


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="QUORUM_",
        env_file=".env",
        env_ignore_empty=True,
        extra="ignore",
        frozen=True,
    )

    database_url: SecretStr
    embedder: str = "bge-small-en-v1.5"
    reranker: str = "ms-marco-minilm-l6"
    chunk_tokens: int = 512
    chunk_overlap: int = 64
    dense_k: int = 50
    lexical_k: int = 50
    rrf_k: int = 60
    top_n: int = 8
    context_tokens: int = 3000
    model_dir: Path = Path(".models")


def load_settings() -> Settings:
    try:
        return Settings()  # type: ignore[call-arg]
    except ValidationError as error:
        names = ", ".join(
            f"QUORUM_{'.'.join(str(part) for part in problem['loc']).upper()}"
            for problem in error.errors()
        )
        message = f"invalid or missing settings: {names}"
        raise ConfigError(message) from error
