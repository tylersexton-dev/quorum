import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Annotated, Literal, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from quorum import __version__
from quorum.errors import QuorumError
from quorum.rag.chunk import ChunkPolicy
from quorum.rag.ingest import discover
from quorum.rag.injection import InjectionDetector
from quorum.rag.load import MAX_FILE_BYTES, load_file
from quorum.rag.manifest import MANIFEST_NAME, read_manifest
from quorum.rag.models_lock import (
    HASH_BLOCK_BYTES,
    IntegrityError,
    LockError,
    sha256_file,
)
from quorum.rag.prepare import Rejected, prepare
from quorum.rag.types import AccessLevel

DEFAULT_SOURCES = Path("data/corpus/fda/sources.json")
DEFAULT_CORPUS_LOCK = Path("corpus.lock.json")
PDF_MAGIC = b"%PDF-"
USER_AGENT = f"quorum/{__version__} (FDA guidance corpus fetcher; python-httpx)"
TIMEOUT = httpx.Timeout(60.0, connect=15.0)

type SourceId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]*$")]
type Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
type HttpsUrl = Annotated[str, StringConstraints(pattern=r"^https://\S+$")]


class CorpusUnreachableError(QuorumError):
    pass


class CorpusError(QuorumError):
    pass


class Source(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: SourceId
    url: HttpsUrl
    title: Annotated[str, StringConstraints(min_length=1)]
    status: Literal["final", "draft"]
    access_level: AccessLevel


class Sources(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal[1]
    documents: tuple[Source, ...] = Field(min_length=1)


class LockedDocument(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    url: HttpsUrl
    sha256: Sha256
    bytes: Annotated[int, Field(gt=0)]


class CorpusLock(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal[1]
    documents: dict[SourceId, LockedDocument]


class Fetcher(Protocol):
    def download(self, url: str, target: Path) -> None: ...


class HttpFetcher:
    def __init__(self, client: httpx.Client | None = None) -> None:
        self.client = client or httpx.Client(
            headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, follow_redirects=True
        )

    def download(self, url: str, target: Path) -> None:
        try:
            with self.client.stream("GET", url) as response:
                response.raise_for_status()
                with target.open("wb") as handle:
                    for block in response.iter_bytes(HASH_BLOCK_BYTES):
                        handle.write(block)
                        if handle.tell() > MAX_FILE_BYTES:
                            message = f"{url} is over the {MAX_FILE_BYTES} byte limit"
                            raise IntegrityError(message)
        except httpx.HTTPError as error:
            message = f"GET {url} failed: {error}"
            raise CorpusUnreachableError(message) from error


def parse_file[T: BaseModel](model: type[T], path: Path, missing: str) -> T:
    if not path.is_file():
        message = f"{path} is missing; {missing}"
        raise LockError(message)
    try:
        return model.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError as error:
        message = f"{path} is not valid: {error.error_count()} problem(s)"
        raise LockError(message) from error


def read_sources(path: Path) -> Sources:
    sources = parse_file(Sources, path, "it lists the documents to lock")
    ids = [source.id for source in sources.documents]
    duplicates = sorted({name for name in ids if ids.count(name) > 1})
    if duplicates:
        message = f"{path} lists {', '.join(duplicates)} more than once"
        raise LockError(message)
    return sources


def read_corpus_lock(path: Path) -> CorpusLock:
    missing = "run quorum corpus lock to create it, then commit it"
    return parse_file(CorpusLock, path, missing)


def locked_document(source: Source, target: Path) -> LockedDocument:
    with target.open("rb") as handle:
        if handle.read(len(PDF_MAGIC)) != PDF_MAGIC:
            message = f"{source.id}: {source.url} did not return a PDF"
            raise LockError(message)
    return LockedDocument(url=source.url, sha256=sha256_file(target), bytes=target.stat().st_size)


def build_corpus_lock(sources: Sources, fetcher: Fetcher, scratch: Path) -> CorpusLock:
    locked: dict[str, LockedDocument] = {}
    for source in sources.documents:
        target = scratch / f"{source.id}.pdf"
        fetcher.download(source.url, target)
        locked[source.id] = locked_document(source, target)
        target.unlink()
    return CorpusLock(version=1, documents=locked)


def locked_sources(sources: Sources, lock: CorpusLock) -> list[tuple[Source, LockedDocument]]:
    wanted = {source.id: source.url for source in sources.documents}
    have = {name: entry.url for name, entry in lock.documents.items()}
    if wanted != have:
        changed = sorted(
            name for name in wanted.keys() | have.keys() if wanted.get(name) != have.get(name)
        )
        message = (
            f"corpus.lock.json does not match sources.json for {', '.join(changed)}; "
            "run quorum corpus lock"
        )
        raise LockError(message)
    return [(source, lock.documents[source.id]) for source in sources.documents]


def matches(path: Path, entry: LockedDocument) -> bool:
    return path.is_file() and sha256_file(path) == entry.sha256


def fetch_document(source: Source, entry: LockedDocument, fetcher: Fetcher, folder: Path) -> bool:
    target = folder / f"{source.id}.pdf"
    if matches(target, entry):
        return False
    staging = folder / f".{source.id}.pdf.part"
    staging.unlink(missing_ok=True)
    try:
        fetcher.download(source.url, staging)
        if not matches(staging, entry):
            message = f"{source.id}: sha256 does not match corpus.lock.json"
            raise IntegrityError(message)
        staging.replace(target)
    finally:
        staging.unlink(missing_ok=True)
    return True


def manifest_for(sources: Sources) -> dict[str, str]:
    return {f"{source.id}.pdf": source.access_level.name.lower() for source in sources.documents}


def fetch_corpus(sources: Sources, lock: CorpusLock, fetcher: Fetcher, folder: Path) -> list[str]:
    pairs = locked_sources(sources, lock)
    folder.mkdir(parents=True, exist_ok=True)
    fetched = [
        source.id for source, entry in pairs if fetch_document(source, entry, fetcher, folder)
    ]
    manifest = json.dumps(manifest_for(sources), indent=2, sort_keys=True) + "\n"
    staging = folder / f".{MANIFEST_NAME}.part"
    staging.write_text(manifest, encoding="utf-8")
    staging.replace(folder / MANIFEST_NAME)
    return fetched


@dataclass(frozen=True, slots=True)
class ChunkRow:
    doc_id: str
    chunk_id: str
    ordinal: int
    section_path: tuple[str, ...]
    text: str
    token_count: int

    def json_line(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, sort_keys=False)


@dataclass(frozen=True, slots=True)
class Export:
    rows: tuple[ChunkRow, ...]
    counts: dict[str, int]
    quarantined: dict[str, tuple[str, ...]]

    @property
    def problems(self) -> list[str]:
        found = [
            f"{doc_id} was quarantined: {', '.join(reasons)}"
            for doc_id, reasons in self.quarantined.items()
        ]
        found += [
            f"{doc_id} produced no chunks"
            for doc_id, count in self.counts.items()
            if count == 0 and doc_id not in self.quarantined
        ]
        return sorted(found)

    def markdown(self) -> str:
        lines = ["| Document | Chunks |", "| --- | ---: |"]
        lines += [f"| {doc_id} | {count} |" for doc_id, count in self.counts.items()]
        lines.append(f"| **Total** | {len(self.rows)} |")
        return "\n".join(lines) + "\n"


def export_chunks(root: Path, detector: InjectionDetector, policy: ChunkPolicy) -> Export:
    if not root.is_dir():
        message = f"{root} is not a directory"
        raise CorpusError(message)
    paths = discover(root)
    if not paths:
        message = f"{root} has no documents; run quorum corpus fetch first"
        raise CorpusError(message)
    manifest = read_manifest(root, {path.relative_to(root).as_posix() for path in paths})
    rows: list[ChunkRow] = []
    counts: dict[str, int] = {}
    quarantined: dict[str, tuple[str, ...]] = {}
    for path in paths:
        relative = path.relative_to(root)
        doc_id = relative.with_suffix("").as_posix()
        access = manifest.get(relative.as_posix(), AccessLevel.RESTRICTED)
        prepared = prepare(load_file(path, root), access, detector, policy)
        if isinstance(prepared, Rejected):
            quarantined[doc_id] = prepared.reasons
            counts[doc_id] = 0
            continue
        counts[doc_id] = len(prepared.chunks)
        rows += [
            ChunkRow(
                doc_id, chunk.id, chunk.ordinal, chunk.section_path, chunk.text, chunk.token_count
            )
            for chunk in prepared.chunks
        ]
    rows.sort(key=lambda row: (row.doc_id, row.ordinal))
    return Export(tuple(rows), dict(sorted(counts.items())), quarantined)


def write_jsonl(path: Path, rows: Sequence[ChunkRow]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(f".{path.name}.part")
    staging.write_text("".join(row.json_line() + "\n" for row in rows), encoding="utf-8")
    staging.replace(path)
