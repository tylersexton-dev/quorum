from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from quorum.errors import QuorumError
from quorum.rag.onnx import quiet_onnxruntime
from quorum.rag.registry import EmbedderSpec, embedder_spec, fetched_model_path


class EmbedderMismatch(QuorumError):
    pass


class Embedder(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def dims(self) -> int: ...

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


def require_registered(embedder: Embedder, registered_dims: int | None) -> None:
    if registered_dims is None:
        message = f"embedder {embedder.name!r} has no vectors in this index; run quorum ingest"
        raise EmbedderMismatch(message)
    if registered_dims != embedder.dims:
        message = (
            f"embedder {embedder.name!r} has {embedder.dims} dims "
            f"but the index holds {registered_dims}"
        )
        raise EmbedderMismatch(message)


class FastEmbedder:
    def __init__(self, spec: EmbedderSpec, model_dir: Path) -> None:
        path = fetched_model_path(model_dir, spec.artifact)
        self.name = spec.artifact.name
        self.dims = spec.dims
        quiet_onnxruntime()
        from fastembed import TextEmbedding  # noqa: PLC0415

        self.model = TextEmbedding(
            model_name=spec.fastembed_name,
            specific_model_path=str(path),
            local_files_only=True,
        )

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = [v.tolist() for v in self.model.passage_embed(texts)]
        return vectors

    def embed_query(self, text: str) -> list[float]:
        vector: list[float] = next(iter(self.model.query_embed(text))).tolist()
        return vector


def build_embedder(name: str, model_dir: Path) -> Embedder:
    return FastEmbedder(embedder_spec(name), model_dir)
