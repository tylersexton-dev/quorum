from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Protocol

from quorum.rag.onnx import quiet_onnxruntime
from quorum.rag.registry import RerankerSpec, fetched_model_path, reranker_spec
from quorum.rag.types import Hit


class Reranker(Protocol):
    def rerank(self, query: str, texts: Sequence[str], /) -> list[float]: ...


class NoReranker:
    def rerank(self, _query: str, texts: Sequence[str], /) -> list[float]:
        return [float(-position) for position in range(len(texts))]


class FastReranker:
    def __init__(self, spec: RerankerSpec, model_dir: Path) -> None:
        path = fetched_model_path(model_dir, spec.artifact)
        quiet_onnxruntime()
        from fastembed.rerank.cross_encoder import TextCrossEncoder  # noqa: PLC0415

        self.model = TextCrossEncoder(
            model_name=spec.fastembed_name,
            specific_model_path=str(path),
            local_files_only=True,
        )

    def rerank(self, query: str, texts: Sequence[str], /) -> list[float]:
        return [float(score) for score in self.model.rerank(query, texts)]


def build_reranker(name: str, model_dir: Path) -> Reranker:
    return FastReranker(reranker_spec(name), model_dir)


def apply_rerank(hits: Sequence[Hit], scores: Sequence[float]) -> list[Hit]:
    scored = list(zip(hits, scores, strict=True))
    ordered = sorted(enumerate(scored), key=lambda item: (-item[1][1], item[0]))
    return [replace(hit, score=score, stage="reranked") for _, (hit, score) in ordered]
