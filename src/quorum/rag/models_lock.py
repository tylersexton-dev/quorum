import hashlib
import json
import shutil
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Literal, Protocol

import httpx
from huggingface_hub import HfApi, snapshot_download
from pydantic import BaseModel, ConfigDict, ValidationError

from quorum.errors import QuorumError
from quorum.rag.registry import HubArtifact

DEFAULT_LOCK = Path("models.lock.json")
HASH_BLOCK_BYTES = 1024 * 1024
LOCK_VERSION: Literal[1] = 1


class LockError(QuorumError):
    pass


class IntegrityError(QuorumError):
    pass


class LockedArtifact(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    repo_id: str
    repo_type: Literal["model", "dataset"]
    revision: str
    files: dict[str, str]


class Lock(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal[1]
    artifacts: dict[str, LockedArtifact]


class Hub(Protocol):
    def resolve_revision(self, artifact: HubArtifact) -> str: ...

    def download(self, artifact: HubArtifact, revision: str, target: Path) -> None: ...


class HubUnreachableError(QuorumError):
    pass


@contextmanager
def hub_errors(artifact: HubArtifact) -> Iterator[None]:
    try:
        yield
    except (OSError, httpx.HTTPError) as error:
        message = f"Hugging Face request for {artifact.repo_id} failed: {error}"
        raise HubUnreachableError(message) from error


class HuggingFaceHub:
    def resolve_revision(self, artifact: HubArtifact) -> str:
        api = HfApi()
        with hub_errors(artifact):
            info = (
                api.dataset_info(artifact.repo_id)
                if artifact.repo_type == "dataset"
                else api.model_info(artifact.repo_id)
            )
        if not info.sha:
            message = f"{artifact.repo_id} has no resolvable revision"
            raise LockError(message)
        return info.sha

    def download(self, artifact: HubArtifact, revision: str, target: Path) -> None:
        with hub_errors(artifact):
            snapshot_download(
                repo_id=artifact.repo_id,
                repo_type=artifact.repo_type,
                revision=revision,
                allow_patterns=list(artifact.files),
                local_dir=target,
            )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(HASH_BLOCK_BYTES):
            digest.update(block)
    return digest.hexdigest()


def read_lock(path: Path) -> Lock:
    if not path.is_file():
        message = f"{path} is missing; run quorum models lock to create it, then commit it"
        raise LockError(message)
    try:
        return Lock.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError as error:
        message = f"{path} is not a valid lock file: {error.error_count()} problem(s)"
        raise LockError(message) from error


def write_lock(path: Path, lock: BaseModel) -> None:
    text = json.dumps(lock.model_dump(), indent=2, sort_keys=True) + "\n"
    with tempfile.NamedTemporaryFile(
        "w", dir=path.parent, prefix=f".{path.name}.", delete=False, encoding="utf-8"
    ) as handle:
        handle.write(text)
    Path(handle.name).replace(path)


def hash_files(artifact: HubArtifact, folder: Path) -> dict[str, str]:
    missing = [name for name in artifact.files if not (folder / name).is_file()]
    if missing:
        message = f"{artifact.name}: the download is missing {', '.join(missing)}"
        raise IntegrityError(message)
    return {name: sha256_file(folder / name) for name in artifact.files}


def build_lock(artifacts: Sequence[HubArtifact], hub: Hub) -> Lock:
    locked: dict[str, LockedArtifact] = {}
    with tempfile.TemporaryDirectory(prefix="quorum-lock-") as scratch:
        for artifact in artifacts:
            revision = hub.resolve_revision(artifact)
            folder = Path(scratch) / artifact.name
            hub.download(artifact, revision, folder)
            locked[artifact.name] = LockedArtifact(
                repo_id=artifact.repo_id,
                repo_type=artifact.repo_type,
                revision=revision,
                files=hash_files(artifact, folder),
            )
    return Lock(version=LOCK_VERSION, artifacts=locked)


def locked_entry(lock: Lock, artifact: HubArtifact) -> LockedArtifact:
    entry = lock.artifacts.get(artifact.name)
    if entry is None:
        message = f"{artifact.name} is not in the lock; run quorum models lock"
        raise LockError(message)
    if (entry.repo_id, entry.repo_type, set(entry.files)) != (
        artifact.repo_id,
        artifact.repo_type,
        set(artifact.files),
    ):
        message = f"{artifact.name} in the lock does not match the registry; run quorum models lock"
        raise LockError(message)
    return entry


def mismatches(entry: LockedArtifact, folder: Path) -> list[str]:
    found: list[str] = []
    for name, expected in entry.files.items():
        path = folder / name
        if not path.is_file() or sha256_file(path) != expected:
            found.append(name)
    return found


def fetch_artifact(artifact: HubArtifact, entry: LockedArtifact, hub: Hub, model_dir: Path) -> bool:
    target = model_dir / artifact.name
    if target.is_dir() and not mismatches(entry, target):
        return False
    staging = model_dir / f".fetch-{artifact.name}"
    shutil.rmtree(staging, ignore_errors=True)
    hub.download(artifact, entry.revision, staging)
    bad = mismatches(entry, staging)
    if bad:
        shutil.rmtree(staging, ignore_errors=True)
        message = f"{artifact.name}: sha256 does not match the lock for {', '.join(sorted(bad))}"
        raise IntegrityError(message)
    shutil.rmtree(staging / ".cache", ignore_errors=True)
    shutil.rmtree(target, ignore_errors=True)
    staging.replace(target)
    return True


def fetch_models(
    artifacts: Sequence[HubArtifact], lock: Lock, hub: Hub, model_dir: Path
) -> list[str]:
    entries = [(artifact, locked_entry(lock, artifact)) for artifact in artifacts]
    model_dir.mkdir(parents=True, exist_ok=True)
    return [
        artifact.name
        for artifact, entry in entries
        if fetch_artifact(artifact, entry, hub, model_dir)
    ]
