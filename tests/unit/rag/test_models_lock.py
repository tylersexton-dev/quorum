import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from quorum.rag import models_lock
from quorum.rag.models_lock import (
    IntegrityError,
    LockError,
    build_lock,
    fetch_models,
    read_lock,
    write_lock,
)
from quorum.rag.registry import HubArtifact

ARTIFACT = HubArtifact("tiny", "acme/tiny", "model", ("config.json", "onnx/model.onnx"))
CONTENT = {"config.json": b'{"dims": 3}', "onnx/model.onnx": b"weights-v1"}
REVISION = "t" * 40


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class FakeHub:
    def __init__(self, content: dict[str, bytes] | None = None) -> None:
        self.content = content or dict(CONTENT)
        self.downloads: list[tuple[str, str]] = []

    def resolve_revision(self, artifact: HubArtifact) -> str:
        return artifact.name[0] * 40

    def download(self, artifact: HubArtifact, revision: str, target: Path) -> None:
        self.downloads.append((artifact.name, revision))
        for name, data in self.content.items():
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            (target / name).write_bytes(data)


def test_build_lock_records_the_revision_and_every_file_hash() -> None:
    lock = build_lock([ARTIFACT], FakeHub())

    entry = lock.artifacts["tiny"]
    assert entry.revision == REVISION
    assert entry.files == {name: sha(data) for name, data in CONTENT.items()}


def test_build_lock_fails_when_a_listed_file_is_not_downloaded() -> None:
    hub = FakeHub({"config.json": CONTENT["config.json"]})

    with pytest.raises(IntegrityError, match=r"onnx/model\.onnx"):
        build_lock([ARTIFACT], hub)


def test_a_written_lock_reads_back_the_same(tmp_path: Path) -> None:
    lock = build_lock([ARTIFACT], FakeHub())

    write_lock(tmp_path / "models.lock.json", lock)

    assert read_lock(tmp_path / "models.lock.json") == lock
    assert [path.name for path in tmp_path.iterdir()] == ["models.lock.json"]


def test_a_missing_lock_says_how_to_make_one(tmp_path: Path) -> None:
    with pytest.raises(LockError, match="quorum models lock"):
        read_lock(tmp_path / "models.lock.json")


@pytest.mark.parametrize("text", ["not json", '{"version": 2, "artifacts": {}}', '{"version": 1}'])
def test_a_malformed_lock_is_a_lock_error(tmp_path: Path, text: str) -> None:
    (tmp_path / "models.lock.json").write_text(text, encoding="utf-8")

    with pytest.raises(LockError):
        read_lock(tmp_path / "models.lock.json")


def test_fetch_downloads_the_locked_revision_into_a_folder_named_for_the_model(
    tmp_path: Path,
) -> None:
    lock = build_lock([ARTIFACT], FakeHub())
    hub = FakeHub()

    fetched = fetch_models([ARTIFACT], lock, hub, tmp_path / "models")

    assert fetched == ["tiny"]
    assert hub.downloads == [("tiny", REVISION)]
    assert (tmp_path / "models/tiny/onnx/model.onnx").read_bytes() == CONTENT["onnx/model.onnx"]
    assert sorted(path.name for path in (tmp_path / "models").iterdir()) == ["tiny"]


def test_fetching_twice_downloads_once(tmp_path: Path) -> None:
    lock = build_lock([ARTIFACT], FakeHub())
    hub = FakeHub()

    fetch_models([ARTIFACT], lock, hub, tmp_path)
    second = fetch_models([ARTIFACT], lock, hub, tmp_path)

    assert second == []
    assert len(hub.downloads) == 1


def test_fetch_fails_on_a_hash_mismatch_and_keeps_nothing(tmp_path: Path) -> None:
    lock = build_lock([ARTIFACT], FakeHub())
    tampered = FakeHub({**CONTENT, "onnx/model.onnx": b"weights-EVIL"})

    with pytest.raises(IntegrityError, match=r"onnx/model\.onnx"):
        fetch_models([ARTIFACT], lock, tampered, tmp_path)

    assert list(tmp_path.iterdir()) == []


def test_fetch_replaces_a_local_file_that_no_longer_matches(tmp_path: Path) -> None:
    lock = build_lock([ARTIFACT], FakeHub())
    fetch_models([ARTIFACT], lock, FakeHub(), tmp_path)
    (tmp_path / "tiny/onnx/model.onnx").write_bytes(b"corrupted on disk")

    fetched = fetch_models([ARTIFACT], lock, FakeHub(), tmp_path)

    assert fetched == ["tiny"]
    assert (tmp_path / "tiny/onnx/model.onnx").read_bytes() == CONTENT["onnx/model.onnx"]


def test_fetch_recovers_from_a_crashed_earlier_run(tmp_path: Path) -> None:
    lock = build_lock([ARTIFACT], FakeHub())
    (tmp_path / ".fetch-tiny").mkdir()
    (tmp_path / ".fetch-tiny/leftover.bin").write_bytes(b"half a download")

    fetch_models([ARTIFACT], lock, FakeHub(), tmp_path)

    assert sorted(path.name for path in tmp_path.iterdir()) == ["tiny"]
    assert not (tmp_path / "tiny/leftover.bin").exists()


def test_fetch_refuses_a_model_that_is_not_in_the_lock(tmp_path: Path) -> None:
    other = HubArtifact("other", "acme/other", "model", ("config.json",))
    lock = build_lock([ARTIFACT], FakeHub())

    with pytest.raises(LockError, match="other"):
        fetch_models([other], lock, FakeHub(), tmp_path)


def test_fetch_refuses_a_lock_that_disagrees_with_the_registry(tmp_path: Path) -> None:
    lock = build_lock([ARTIFACT], FakeHub())
    renamed = HubArtifact("tiny", "acme/tiny", "model", ("config.json",))
    hub = FakeHub()

    with pytest.raises(LockError, match="does not match"):
        fetch_models([renamed], lock, hub, tmp_path)

    assert hub.downloads == []


def test_the_hugging_face_hub_downloads_the_locked_revision_and_only_the_listed_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(models_lock, "snapshot_download", lambda **kwargs: calls.append(kwargs))

    models_lock.HuggingFaceHub().download(ARTIFACT, REVISION, tmp_path / "tiny")

    assert calls == [
        {
            "repo_id": "acme/tiny",
            "repo_type": "model",
            "revision": REVISION,
            "allow_patterns": ["config.json", "onnx/model.onnx"],
            "local_dir": tmp_path / "tiny",
        }
    ]


def test_the_hugging_face_hub_reports_an_unreachable_host_as_one_expected_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(**_: object) -> None:
        message = "403 Forbidden"
        raise OSError(message)

    monkeypatch.setattr(models_lock, "snapshot_download", refuse)

    with pytest.raises(models_lock.HubUnreachableError, match="acme/tiny"):
        models_lock.HuggingFaceHub().download(ARTIFACT, REVISION, tmp_path)


def test_the_hugging_face_hub_resolves_a_dataset_through_the_dataset_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeApi:
        def model_info(self, repo_id: str) -> SimpleNamespace:
            return SimpleNamespace(sha=f"model:{repo_id}")

        def dataset_info(self, repo_id: str) -> SimpleNamespace:
            return SimpleNamespace(sha=f"dataset:{repo_id}")

    monkeypatch.setattr(models_lock, "HfApi", FakeApi)
    dataset = HubArtifact("facts", "acme/facts", "dataset", ("corpus.jsonl",))
    hub = models_lock.HuggingFaceHub()

    assert hub.resolve_revision(ARTIFACT) == "model:acme/tiny"
    assert hub.resolve_revision(dataset) == "dataset:acme/facts"


def test_a_repo_with_no_revision_cannot_be_locked(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeApi:
        def model_info(self, repo_id: str) -> SimpleNamespace:
            return SimpleNamespace(sha=None, repo=repo_id)

    monkeypatch.setattr(models_lock, "HfApi", FakeApi)

    with pytest.raises(LockError):
        models_lock.HuggingFaceHub().resolve_revision(ARTIFACT)
