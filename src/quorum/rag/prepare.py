import hashlib
from dataclasses import dataclass
from enum import StrEnum

from quorum.rag.chunk import ChunkPolicy, chunk_text
from quorum.rag.injection import InjectionDetector
from quorum.rag.load import RawDocument
from quorum.rag.sanitize import sanitize
from quorum.rag.types import AccessLevel, Chunk, Document, Trust, document_id_for


class StoredKind(StrEnum):
    DOCUMENT = "document"
    QUARANTINE = "quarantine"


class Action(StrEnum):
    STORE = "store"
    REFRESH_ACCESS = "refresh_access"
    SKIP = "skip"


@dataclass(frozen=True, slots=True)
class Accepted:
    document: Document
    chunks: tuple[Chunk, ...]

    @property
    def source_uri(self) -> str:
        return self.document.source_uri


@dataclass(frozen=True, slots=True)
class Rejected:
    source_uri: str
    sha256: str
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class StoredState:
    kind: StoredKind
    sha256: str
    access_level: AccessLevel | None
    trust: Trust | None


def prepare(
    raw: RawDocument, access_level: AccessLevel, detector: InjectionDetector, policy: ChunkPolicy
) -> Accepted | Rejected:
    sanitized = sanitize(raw.text, raw.format)
    sha256 = hashlib.sha256(sanitized.text.encode()).hexdigest()
    verdict = detector.inspect(sanitized.text, [removal.text for removal in sanitized.removals])
    if verdict.trust is Trust.QUARANTINED:
        removed = sorted({f"removed_{removal.kind}" for removal in sanitized.removals})
        return Rejected(raw.source_uri, sha256, (*verdict.rules, *removed))
    document_id = document_id_for(raw.source_uri)
    document = Document(
        id=document_id,
        source_uri=raw.source_uri,
        title=raw.title,
        sha256=sha256,
        access_level=access_level,
        trust=verdict.trust,
        text=sanitized.text,
    )
    chunks = chunk_text(
        sanitized.text, raw.format, policy, (document_id, access_level, verdict.trust)
    )
    return Accepted(document, tuple(chunks))


def decide(prepared: Accepted | Rejected, stored: StoredState | None) -> Action:
    if stored is None:
        return Action.STORE
    if isinstance(prepared, Rejected):
        same = stored.kind is StoredKind.QUARANTINE and stored.sha256 == prepared.sha256
        return Action.SKIP if same else Action.STORE
    document = prepared.document
    if stored.kind is not StoredKind.DOCUMENT or stored.sha256 != document.sha256:
        return Action.STORE
    if stored.trust is not document.trust:
        return Action.STORE
    if stored.access_level is not document.access_level:
        return Action.REFRESH_ACCESS
    return Action.SKIP
