from collections import Counter
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from quorum.db import Connection, require_idle
from quorum.errors import QuorumError
from quorum.rag.chunk import ChunkPolicy
from quorum.rag.embed import Embedder
from quorum.rag.injection import InjectionDetector
from quorum.rag.load import is_loadable, load_file
from quorum.rag.manifest import read_manifest
from quorum.rag.prepare import Accepted, Action, Rejected, decide, prepare
from quorum.rag.store import (
    refresh_access,
    store_document,
    store_quarantine,
    stored_state,
)
from quorum.rag.types import AccessLevel


class IngestError(QuorumError):
    pass


class Outcome(StrEnum):
    INGESTED = "ingested"
    SKIPPED = "skipped"
    QUARANTINED = "quarantined"


@dataclass(frozen=True, slots=True)
class Pipeline:
    embedder: Embedder
    detector: InjectionDetector
    policy: ChunkPolicy


@dataclass(frozen=True, slots=True)
class IngestReport:
    ingested: int
    skipped: int
    quarantined: int

    def summary(self) -> str:
        return (
            f"ingest: ingested {self.ingested}, skipped {self.skipped}, "
            f"quarantined {self.quarantined}"
        )


def discover(root: Path) -> list[Path]:
    return sorted(path for path in root.rglob("*") if path.is_file() and is_loadable(path))


def apply(conn: Connection, prepared: Accepted | Rejected, embedder: Embedder) -> Outcome:
    with conn.transaction():
        action = decide(prepared, stored_state(conn, prepared.source_uri))
        if action is Action.SKIP:
            return Outcome.SKIPPED
        if isinstance(prepared, Rejected):
            store_quarantine(conn, prepared)
            return Outcome.QUARANTINED
        if action is Action.REFRESH_ACCESS:
            refresh_access(conn, prepared.document.id, prepared.document.access_level)
        else:
            texts = [chunk.text for chunk in prepared.chunks]
            vectors = embedder.embed_documents(texts) if texts else []
            store_document(conn, prepared, embedder, vectors)
        return Outcome.INGESTED


def ingest_directory(
    conn: Connection, root: Path, default_access: AccessLevel, pipeline: Pipeline
) -> IngestReport:
    if not root.is_dir():
        message = f"{root} is not a directory"
        raise IngestError(message)
    require_idle(conn)
    paths = discover(root)
    manifest = read_manifest(root, {path.relative_to(root).as_posix() for path in paths})
    outcomes = Counter[Outcome]()
    for path in paths:
        access = manifest.get(path.relative_to(root).as_posix(), default_access)
        raw = load_file(path, root)
        prepared = prepare(raw, access, pipeline.detector, pipeline.policy)
        outcomes[apply(conn, prepared, pipeline.embedder)] += 1
    return IngestReport(
        outcomes[Outcome.INGESTED], outcomes[Outcome.SKIPPED], outcomes[Outcome.QUARANTINED]
    )
