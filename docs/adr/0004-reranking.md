# ADR-0004: Re-rank the fused top 50 down to 8 with Voyage rerank-3

- Status: Accepted
- Date: 2026-11-30
- Deciders: Tyler Sexton

## Context

Fusion returns up to 50 candidate chunks per sub-question. A worker's context budget holds far fewer. Both first-stage retrievers score the query and the chunk separately. A cross-encoder reads them together, so it can rank on relevance that a vector distance or a term match misses.

## Decision

Re-rank the fused top 50 down to the top 8 with Voyage `rerank-3`. The re-ranker is an adapter behind one interface. CI uses an open cross-encoder in the bge-reranker-v2-m3 class, so pull requests need no API key. The `rerank` ablation flag takes `off`, `rerank-3`, `rerank-3-lite` or `local`.

## Options considered

Prices are per million tokens, from [Voyage models and pricing](https://www.mongodb.com/docs/voyageai/models/).

| Option | Price | Verdict |
| --- | --- | --- |
| `rerank-3` | $0.05 | Chosen. Voyage's current recommended re-ranker |
| `rerank-3-lite` | $0.02 | Kept as the cost ablation |
| A local cross-encoder in the bge-reranker-v2-m3 class | None, runs locally | Chosen as the offline CI fallback |
| Claude as the re-ranker | A model call per candidate list | Rejected. A generative call per worker adds cost and latency for a job that a dedicated re-ranker does |
| No re-ranking | None | Kept as the ablation baseline |

## Trade-offs

Re-ranking adds one external call per worker, which costs latency and money. The retrieval eval reports recall at 50 next to the re-ranked metrics. A low recall at 50 points at the first stage, not the re-ranker, because the re-ranker can only reorder what fusion handed it.

## Consequences

- The ablation table compares dense-only, hybrid, and hybrid with re-ranking, so the gain from re-ranking is a measured number.
- Phase 1 adds the re-ranker adapter and the local fallback.

## Revisit when

- The latency budget forces `rerank-3-lite`.
- The measured gain from re-ranking falls inside run-to-run noise.
