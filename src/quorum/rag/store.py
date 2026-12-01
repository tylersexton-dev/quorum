import re
from collections.abc import Sequence

from psycopg import sql

from quorum.db import Connection
from quorum.errors import QuorumError
from quorum.rag.embed import Embedder, EmbedderMismatch
from quorum.rag.prepare import Accepted, Rejected, StoredKind, StoredState
from quorum.rag.types import AccessLevel, DocumentId, Trust

INDEX_SUFFIX = re.compile(r"^[a-z0-9_]+$")


class StoreError(QuorumError):
    pass


def vector_literal(values: Sequence[float]) -> str:
    return "[" + ",".join(repr(float(value)) for value in values) + "]"


def index_name(embedder_name: str) -> str:
    suffix = embedder_name.replace("-", "_").replace(".", "_")
    if not INDEX_SUFFIX.match(suffix):
        message = f"embedder name {embedder_name!r} cannot name an index"
        raise StoreError(message)
    return f"chunk_embeddings_hnsw_{suffix}"


def stored_state(conn: Connection, source_uri: str) -> StoredState | None:
    row = conn.execute(
        "select sha256, access_level, trust from documents where source_uri = %s", (source_uri,)
    ).fetchone()
    if row is not None:
        return StoredState(StoredKind.DOCUMENT, row[0], AccessLevel(row[1]), Trust(row[2]))
    row = conn.execute(
        "select sha256 from quarantine where source_uri = %s", (source_uri,)
    ).fetchone()
    if row is not None:
        return StoredState(StoredKind.QUARANTINE, row[0], None, None)
    return None


def register_embedder(conn: Connection, embedder: Embedder) -> None:
    conn.execute(
        "insert into embedders (name, dims) values (%s, %s) on conflict do nothing",
        (embedder.name, embedder.dims),
    )
    row = conn.execute("select dims from embedders where name = %s", (embedder.name,)).fetchone()
    if row is None or row[0] != embedder.dims:
        message = f"embedder {embedder.name!r} is registered with other dims than {embedder.dims}"
        raise EmbedderMismatch(message)
    conn.execute(
        sql.SQL(
            "create index if not exists {index} on chunk_embeddings "
            "using hnsw ((embedding::vector({dims})) vector_cosine_ops) "
            "where embedder = {name}"
        ).format(
            index=sql.Identifier(index_name(embedder.name)),
            dims=sql.Literal(int(embedder.dims)),
            name=sql.Literal(embedder.name),
        )
    )


def store_document(
    conn: Connection, accepted: Accepted, embedder: Embedder, vectors: Sequence[Sequence[float]]
) -> None:
    document = accepted.document
    register_embedder(conn, embedder)
    conn.execute("delete from quarantine where source_uri = %s", (document.source_uri,))
    conn.execute(
        "insert into documents (id, source_uri, title, sha256, access_level, trust) "
        "values (%s, %s, %s, %s, %s, %s) "
        "on conflict (id) do update set title = excluded.title, sha256 = excluded.sha256, "
        "access_level = excluded.access_level, trust = excluded.trust, ingested_at = now()",
        (
            document.id,
            document.source_uri,
            document.title,
            document.sha256,
            int(document.access_level),
            document.trust.value,
        ),
    )
    conn.execute("delete from chunks where document_id = %s", (document.id,))
    with conn.cursor() as cursor:
        cursor.executemany(
            "insert into chunks (id, document_id, ordinal, section_path, content, token_count, "
            "access_level, trust) values (%s, %s, %s, %s, %s, %s, %s, %s)",
            [
                (
                    chunk.id,
                    chunk.document_id,
                    chunk.ordinal,
                    list(chunk.section_path),
                    chunk.text,
                    chunk.token_count,
                    int(chunk.access_level),
                    chunk.trust.value,
                )
                for chunk in accepted.chunks
            ],
        )
        cursor.executemany(
            "insert into chunk_embeddings (chunk_id, embedder, access_level, embedding) "
            "values (%s, %s, %s, %s::vector)",
            [
                (chunk.id, embedder.name, int(chunk.access_level), vector_literal(vector))
                for chunk, vector in zip(accepted.chunks, vectors, strict=True)
            ],
        )


def store_quarantine(conn: Connection, rejected: Rejected) -> None:
    conn.execute("delete from documents where source_uri = %s", (rejected.source_uri,))
    conn.execute(
        "insert into quarantine (source_uri, sha256, reasons) values (%s, %s, %s) "
        "on conflict (source_uri) do update set sha256 = excluded.sha256, "
        "reasons = excluded.reasons, detected_at = now()",
        (rejected.source_uri, rejected.sha256, list(rejected.reasons)),
    )


def refresh_access(conn: Connection, document_id: DocumentId, access_level: AccessLevel) -> None:
    level = int(access_level)
    conn.execute("update documents set access_level = %s where id = %s", (level, document_id))
    conn.execute("update chunks set access_level = %s where document_id = %s", (level, document_id))
    conn.execute(
        "update chunk_embeddings set access_level = %s "
        "where chunk_id in (select id from chunks where document_id = %s)",
        (level, document_id),
    )
