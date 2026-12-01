from pathlib import Path

import pytest

from quorum.rag.embed import build_embedder
from quorum.rag.registry import (
    ModelNotFetchedError,
    UnknownModelError,
    embedder_spec,
    fetched_model_path,
    registered_artifacts,
    reranker_spec,
)


def test_the_registry_maps_our_names_to_the_pinned_hub_repos() -> None:
    embedder = embedder_spec("bge-small-en-v1.5")
    reranker = reranker_spec("ms-marco-minilm-l6")

    assert (embedder.artifact.repo_id, embedder.fastembed_name, embedder.dims) == (
        "Qdrant/bge-small-en-v1.5-onnx-Q",
        "BAAI/bge-small-en-v1.5",
        384,
    )
    assert (reranker.artifact.repo_id, reranker.fastembed_name) == (
        "Xenova/ms-marco-MiniLM-L-6-v2",
        "Xenova/ms-marco-MiniLM-L-6-v2",
    )


def test_every_registered_model_lists_its_tokenizer_and_weight_files() -> None:
    for artifact in registered_artifacts():
        if artifact.repo_type == "dataset":
            continue
        assert {"config.json", "tokenizer.json"} <= set(artifact.files)
        assert any(name.endswith(".onnx") for name in artifact.files)


def test_an_unknown_model_name_lists_the_registered_ones() -> None:
    with pytest.raises(UnknownModelError, match=r"bge-small-en-v1\.5"):
        embedder_spec("voyage-4")
    with pytest.raises(UnknownModelError, match="ms-marco-minilm-l6"):
        reranker_spec("rerank-3")


def test_an_embedder_name_is_not_a_reranker_name() -> None:
    with pytest.raises(UnknownModelError):
        reranker_spec("bge-small-en-v1.5")


def test_a_model_that_was_never_fetched_says_to_run_fetch(tmp_path: Path) -> None:
    artifact = embedder_spec("bge-small-en-v1.5").artifact

    with pytest.raises(ModelNotFetchedError, match="quorum models fetch"):
        fetched_model_path(tmp_path, artifact)


def test_building_the_embedder_before_fetching_never_downloads(tmp_path: Path) -> None:
    with pytest.raises(ModelNotFetchedError):
        build_embedder("bge-small-en-v1.5", tmp_path)

    assert list(tmp_path.iterdir()) == []


def test_scifact_is_registered_as_two_dataset_repos() -> None:
    datasets = {a.name: a for a in registered_artifacts() if a.repo_type == "dataset"}

    assert {name: (a.repo_id, a.files) for name, a in datasets.items()} == {
        "scifact": (
            "BeIR/scifact",
            (
                "corpus/corpus-00000-of-00001.parquet",
                "queries/queries-00000-of-00001.parquet",
            ),
        ),
        "scifact-qrels": ("BeIR/scifact-qrels", ("test.tsv",)),
    }
