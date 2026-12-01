import hashlib
from dataclasses import dataclass
from enum import IntEnum, StrEnum
from typing import Literal, NewType

DocumentId = NewType("DocumentId", str)
ChunkId = NewType("ChunkId", str)

DOCUMENT_ID_HEX_LENGTH = 16


class AccessLevel(IntEnum):
    PUBLIC = 0
    INTERNAL = 1
    RESTRICTED = 2


class Trust(StrEnum):
    CLEAN = "clean"
    SUSPECT = "suspect"
    QUARANTINED = "quarantined"


def document_id_for(source_uri: str) -> DocumentId:
    digest = hashlib.sha256(source_uri.encode()).hexdigest()
    return DocumentId(f"doc_{digest[:DOCUMENT_ID_HEX_LENGTH]}")


def chunk_id_for(document_id: DocumentId, ordinal: int) -> ChunkId:
    return ChunkId(f"{document_id}:{ordinal}")


@dataclass(frozen=True, slots=True)
class Document:
    id: DocumentId
    source_uri: str
    title: str
    sha256: str
    access_level: AccessLevel
    trust: Trust
    text: str


@dataclass(frozen=True, slots=True)
class Section:
    path: tuple[str, ...]
    text: str


@dataclass(frozen=True, slots=True)
class Chunk:
    id: ChunkId
    document_id: DocumentId
    ordinal: int
    section_path: tuple[str, ...]
    text: str
    token_count: int
    access_level: AccessLevel
    trust: Trust


@dataclass(frozen=True, slots=True)
class Hit:
    chunk: Chunk
    title: str
    score: float
    stage: Literal["dense", "lexical", "fused", "reranked"]
