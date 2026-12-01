# ADR-0003: Embed with Voyage voyage-4 at 1024 dimensions

- Status: Accepted
- Date: 2026-11-30
- Deciders: Tyler Sexton

## Context

Anthropic has no embedding model, so Quorum needs one from another provider. Pull request CI must run with no API keys. Retrieval quality is measured, not asserted, so the embedder must be swappable and every vector must record which model made it.

## Decision

Embed with Voyage `voyage-4` at 1024 dimensions. Ingest calls it with `input_type=document`, and the query path calls it with `input_type=query`. Every chunk row records `embedder`, `dims` and `embedder_version`, and the query path refuses to compare vectors from different embedders.

CI embeds the fixture corpus with `voyage-4-nano`, which has open weights, at 512 dimensions. The embedder is an adapter behind one interface, so a model swap touches one module.

## Options considered

Prices are per million tokens, from [Voyage models and pricing](https://www.mongodb.com/docs/voyageai/models/).

| Option | Price | Verdict |
| --- | --- | --- |
| `voyage-4`, 1024 dimensions | $0.06 | Chosen. Voyage's own recommendation for balanced quality and cost |
| `voyage-4-lite` | $0.02 | Kept as the cost ablation |
| `voyage-4-large` | Not compared yet | Challenger. Adopted only if it beats `voyage-4` by more than run-to-run noise |
| `voyage-context-4` | Not compared yet | Challenger, under the same rule as `voyage-4-large` |
| `voyage-4-nano`, open weights, 512 dimensions | None, runs locally | Chosen as the offline CI fallback |
| An open BGE-class model | None, runs locally | Rejected. It sits outside the 4-series family, so the CI fallback would no longer share a model family with production |

## Trade-offs

The primary embedder is an external API. Voyage's free tier covers 200 million tokens on the current models, which is far more than this corpus needs.

Voyage states that all 4-series embeddings are compatible with each other. Quorum does not rely on that claim. The retrieval eval tests it on Quorum's data, and until then the query path refuses to mix embedders.

## Consequences

- Changing the embedder means re-embedding the corpus, because rows from different embedders never mix.
- Pull request CI spends nothing on embeddings.
- Phase 1 adds the embedder adapter, the ingest step that calls it, and a test that the query path rejects a mixed embedder.

## Revisit when

- `voyage-context-4` or `voyage-4-large` beats `voyage-4` by more than run-to-run noise on the retrieval eval.
