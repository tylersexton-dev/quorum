# ADR-0002: Store chunks, vectors and text search in Postgres 18 with pgvector

- Status: Accepted
- Date: 2026-11-30
- Deciders: Tyler Sexton

## Context

Every worker runs dense and lexical retrieval over the same chunks. A caller must see only the chunks they are cleared for, and that rule has to hold before any model reads text. The corpus fits on one laptop, and multi-node scale is a non-goal. The system should stay small enough to explain in a demo.

## Decision

Use Postgres 18 with pgvector, from the image `pgvector/pgvector:0.8.7-pg18-trixie` pinned by digest in `docker-compose.yml`. The chunk table has these parts:

- An HNSW index with cosine distance on the embedding column.
- A generated `tsvector` column with a GIN index, ranked with `ts_rank_cd`, for lexical search.
- An `access_level` column enforced by row-level security.

Workers query as a database role that sees only the rows the caller is cleared for. The caller's role is set per transaction, so the database filters rows before any model sees text.

## Options considered

| Option | What it offers | Verdict |
| --- | --- | --- |
| Postgres 18 with pgvector | Dense search, lexical search and metadata in one transactional store, with row-level security | Chosen |
| Qdrant | A dedicated vector database with payload filtering | Rejected. It adds a second service, and access control stops being one database guarantee |
| LanceDB | An embedded, file-based vector store | Rejected. It has no database roles, so per-caller filtering moves into application code |
| ParadeDB `pg_search` | BM25 full-text search inside Postgres | Deferred. It is the upgrade path if lexical search turns out to be the weak link |

## Trade-offs

Row-level security makes access control a property of the database, not of every query the application writes. A bug in a retriever cannot leak a restricted chunk, because the database never returns that row.

The cost is lexical ranking. `ts_rank_cd` is not BM25, so Postgres full-text search may trail a dedicated engine. The retrieval ablation measures that gap instead of assuming it. HNSW is approximate and can miss a relevant chunk. Recall at 50 in the retrieval eval shows what the first stage found, which is the ceiling the re-ranker can reach.

## Consequences

- The dev stack runs one database. Phase 0 starts it with `make up`, and `tests/integration/test_postgres.py` runs the same image.
- Phase 1 adds `src/quorum/migrations/` with the schema, the GIN index, the roles and the row-level security policies. The HNSW index is created per embedder when the first vectors are stored.
- Access-control probes run against a real Postgres in Testcontainers, never a mock.

## Revisit when

- The corpus outgrows one instance.
- The ablation shows Postgres full-text search is the weak link. Then evaluate ParadeDB BM25.
