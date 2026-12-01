from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from quorum.errors import QuorumError


class UnknownModelError(QuorumError):
    pass


class ModelNotFetchedError(QuorumError):
    pass


@dataclass(frozen=True, slots=True)
class HubArtifact:
    name: str
    repo_id: str
    repo_type: Literal["model", "dataset"]
    files: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class EmbedderSpec:
    artifact: HubArtifact
    fastembed_name: str
    dims: int


@dataclass(frozen=True, slots=True)
class RerankerSpec:
    artifact: HubArtifact
    fastembed_name: str


TOKENIZER_FILES = (
    "config.json",
    "special_tokens_map.json",
    "tokenizer.json",
    "tokenizer_config.json",
)

EMBEDDERS: dict[str, EmbedderSpec] = {
    "bge-small-en-v1.5": EmbedderSpec(
        artifact=HubArtifact(
            name="bge-small-en-v1.5",
            repo_id="Qdrant/bge-small-en-v1.5-onnx-Q",
            repo_type="model",
            files=(*TOKENIZER_FILES, "model_optimized.onnx"),
        ),
        fastembed_name="BAAI/bge-small-en-v1.5",
        dims=384,
    ),
}

RERANKERS: dict[str, RerankerSpec] = {
    "ms-marco-minilm-l6": RerankerSpec(
        artifact=HubArtifact(
            name="ms-marco-minilm-l6",
            repo_id="Xenova/ms-marco-MiniLM-L-6-v2",
            repo_type="model",
            files=(*TOKENIZER_FILES, "onnx/model.onnx"),
        ),
        fastembed_name="Xenova/ms-marco-MiniLM-L-6-v2",
    ),
}


DATASETS: dict[str, HubArtifact] = {
    "scifact": HubArtifact(
        name="scifact",
        repo_id="BeIR/scifact",
        repo_type="dataset",
        files=(
            "corpus/corpus-00000-of-00001.parquet",
            "queries/queries-00000-of-00001.parquet",
        ),
    ),
    "scifact-qrels": HubArtifact(
        name="scifact-qrels",
        repo_id="BeIR/scifact-qrels",
        repo_type="dataset",
        files=("test.tsv",),
    ),
}


def registered_artifacts() -> list[HubArtifact]:
    return [
        *(spec.artifact for spec in EMBEDDERS.values()),
        *(spec.artifact for spec in RERANKERS.values()),
        *DATASETS.values(),
    ]


def embedder_spec(name: str) -> EmbedderSpec:
    spec = EMBEDDERS.get(name)
    if spec is None:
        message = f"unknown embedder {name!r}; registered: {', '.join(sorted(EMBEDDERS))}"
        raise UnknownModelError(message)
    return spec


def reranker_spec(name: str) -> RerankerSpec:
    spec = RERANKERS.get(name)
    if spec is None:
        message = f"unknown reranker {name!r}; registered: {', '.join(sorted(RERANKERS))}"
        raise UnknownModelError(message)
    return spec


def fetched_model_path(model_dir: Path, artifact: HubArtifact) -> Path:
    path = model_dir / artifact.name
    if not path.is_dir():
        message = f"model {artifact.name!r} is not in {model_dir}; run quorum models fetch"
        raise ModelNotFetchedError(message)
    return path
