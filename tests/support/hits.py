from dataclasses import replace

from quorum.rag.types import AccessLevel, Chunk, ChunkId, DocumentId, Hit, Trust

DOCUMENT = DocumentId("doc_0123456789abcdef")


def make_hit(
    ordinal: int,
    text: str = "text",
    document: DocumentId = DOCUMENT,
    section: tuple[str, ...] = (),
    title: str = "Title",
) -> Hit:
    chunk = Chunk(
        id=ChunkId(f"{document}:{ordinal}"),
        document_id=document,
        ordinal=ordinal,
        section_path=section,
        text=text,
        token_count=1,
        access_level=AccessLevel.PUBLIC,
        trust=Trust.CLEAN,
    )
    return Hit(chunk=chunk, title=title, score=0.0, stage="dense")


def with_trust(hit: Hit, trust: Trust) -> Hit:
    return replace(hit, chunk=replace(hit.chunk, trust=trust))
