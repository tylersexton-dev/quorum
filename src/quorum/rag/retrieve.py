from collections.abc import Callable, Sequence
from enum import StrEnum
from typing import Any, Literal

from psycopg import sql

from quorum import db
from quorum.config import Settings
from quorum.db import Connection
from quorum.rag.embed import Embedder, require_registered
from quorum.rag.fuse import fuse_hits
from quorum.rag.rerank import Reranker, apply_rerank
from quorum.rag.store import vector_literal
from quorum.rag.types import AccessLevel, Chunk, ChunkId, DocumentId, Hit, Trust

EF_SEARCH_FLOOR = 100
EF_SEARCH_CEILING = 1000

CHUNK_COLUMNS = (
    "c.id, c.document_id, c.ordinal, c.section_path, c.content, c.token_count, "
    "c.access_level, c.trust, d.title"
)


class Mode(StrEnum):
    DENSE = "dense"
    LEXICAL = "lexical"
    HYBRID = "hybrid"


def hit_from_row(row: Sequence[Any], stage: Literal["dense", "lexical"]) -> Hit:
    chunk = Chunk(
        id=ChunkId(row[0]),
        document_id=DocumentId(row[1]),
        ordinal=row[2],
        section_path=tuple(row[3]),
        text=row[4],
        token_count=row[5],
        access_level=AccessLevel(row[6]),
        trust=Trust(row[7]),
    )
    return Hit(chunk=chunk, title=row[8], score=float(row[9]), stage=stage)


def registered_dims(conn: Connection, embedder_name: str) -> int | None:
    row = conn.execute("select dims from embedders where name = %s", (embedder_name,)).fetchone()
    return None if row is None else int(row[0])


def dense_hits(conn: Connection, embedder: Embedder, vector: Sequence[float], k: int) -> list[Hit]:
    require_registered(embedder, registered_dims(conn, embedder.name))
    conn.execute(
        "select set_config('hnsw.ef_search', %s, true)",
        (str(min(EF_SEARCH_CEILING, max(k, EF_SEARCH_FLOOR))),),
    )
    query = sql.SQL(
        "with nearest as ("
        "select e.chunk_id, e.embedding::vector({dims}) <=> %(vector)s::vector({dims}) as distance "
        "from chunk_embeddings e where e.embedder = {name} "
        "order by e.embedding::vector({dims}) <=> %(vector)s::vector({dims}) limit %(k)s) "
        "select {columns}, 1 - n.distance from nearest n "
        "join chunks c on c.id = n.chunk_id join documents d on d.id = c.document_id "
        "order by n.distance, c.id"
    ).format(
        dims=sql.Literal(int(embedder.dims)),
        name=sql.Literal(embedder.name),
        columns=sql.SQL(CHUNK_COLUMNS),
    )
    rows = conn.execute(query, {"vector": vector_literal(vector), "k": k}).fetchall()
    return [hit_from_row(row, "dense") for row in rows]


def lexical_hits(conn: Connection, query: str, k: int) -> list[Hit]:
    statement = sql.SQL(
        "select {columns}, ts_rank_cd(c.tsv, q.query) as score "
        "from chunks c join documents d on d.id = c.document_id, "
        "(select replace(websearch_to_tsquery('english', %s)::text, '&', '|')::tsquery as query) q "
        "where c.tsv @@ q.query order by score desc, c.id limit %s"
    ).format(columns=sql.SQL(CHUNK_COLUMNS))
    return [hit_from_row(row, "lexical") for row in conn.execute(statement, (query, k)).fetchall()]


class Retriever:
    def __init__(
        self,
        open_connection: Callable[[], Connection],
        embedder: Embedder,
        reranker: Reranker,
        settings: Settings,
    ) -> None:
        self.open_connection = open_connection
        self.embedder = embedder
        self.reranker = reranker
        self.settings = settings

    def search(
        self,
        query: str,
        clearance: AccessLevel,
        mode: Mode = Mode.HYBRID,
        *,
        rerank: bool = False,
        limit: int | None = None,
    ) -> list[Hit]:
        wanted = self.settings.top_n if limit is None else limit
        vector = None if mode is Mode.LEXICAL else self.embedder.embed_query(query)
        dense_k = (
            max(self.settings.dense_k, wanted) if mode is Mode.DENSE else self.settings.dense_k
        )
        lexical_k = (
            max(self.settings.lexical_k, wanted)
            if mode is Mode.LEXICAL
            else self.settings.lexical_k
        )
        dense: list[Hit] = []
        lexical: list[Hit] = []
        conn = self.open_connection()
        try:
            with db.reader(conn, clearance):
                if vector is not None:
                    dense = dense_hits(conn, self.embedder, vector, dense_k)
                if mode is not Mode.DENSE:
                    lexical = lexical_hits(conn, query, lexical_k)
        finally:
            conn.close()
        if mode is Mode.HYBRID:
            ranked = fuse_hits([dense, lexical], self.settings.rrf_k)
        else:
            ranked = dense if mode is Mode.DENSE else lexical
        if rerank and ranked:
            candidates = ranked[: max(wanted, self.settings.dense_k)]
            scores = self.reranker.rerank(query, [hit.chunk.text for hit in candidates])
            ranked = apply_rerank(candidates, scores)
        return ranked[:wanted]
