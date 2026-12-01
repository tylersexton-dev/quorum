# ADR-0005: Fuse dense and lexical results with reciprocal rank fusion

- Status: Accepted
- Date: 2026-11-30
- Deciders: Tyler Sexton

## Context

Each worker runs dense top 50 and lexical top 50 in parallel. Dense search returns cosine distances. Postgres full-text search returns `ts_rank_cd` scores. The two scales are unrelated, so adding raw scores would weight one retriever over the other by accident.

## Decision

Fuse the two lists with reciprocal rank fusion (RRF) at k = 60. A chunk's fused score is the sum, over both lists, of one divided by k plus the chunk's 1-based rank in that list:

```text
score(chunk) = sum over lists of 1 / (60 + rank)
```

A chunk missing from a list gets nothing from that list. The fused top 50 goes to the re-ranker.

## Options considered

| Option | Needs | Verdict |
| --- | --- | --- |
| RRF, k = 60 | Ranks only | Chosen |
| Weighted score blending | Score normalization and a weight tuned per corpus | Rejected. The weight is one more number to tune, and it needs retuning whenever either retriever changes |
| Learned fusion | Labeled training data | Deferred until data justifies it |

## Trade-offs

RRF needs no score calibration between the two retrievers. It also ignores how far apart the scores are. A chunk that dense search ranks first by a wide margin gets the same credit as one that wins by a small margin. k = 60 is the constant from the original RRF paper (Cormack, Clarke and Büttcher, SIGIR 2009). Quorum has not tuned it on its own data.

## Consequences

- Fusion is a pure function of two ranked lists. Hypothesis property tests cover it.
- The `retriever` ablation flag takes `dense`, `lexical` or `hybrid`, so the eval shows what fusion adds over either list alone.
- Phase 1 adds fusion with the rest of the retrieval core.

## Revisit when

- Labeled data shows a learned or weighted fusion beats RRF by more than run-to-run noise.
