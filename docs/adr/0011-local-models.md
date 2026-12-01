# ADR-0011: Run the local fallback models on ONNX with fastembed

- Status: Accepted
- Date: 2026-11-30
- Deciders: Tyler Sexton

## Context

There is no Voyage key yet, so Phase 1 has to embed and re-rank with models that run locally. Pull request CI carries no API keys, and the container image should stay small. [ADR-0003](0003-embeddings.md) names `voyage-4-nano` as the offline embedder and [ADR-0004](0004-reranking.md) names an open cross-encoder, but both assumed a PyTorch-class runtime. That runtime adds gigabytes to the CI cache and the image.

## Decision

Use [fastembed](https://github.com/qdrant/fastembed), which runs ONNX models through onnxruntime with no PyTorch. The local fallback models are:

| Stage | Model | Source repo | Size |
| --- | --- | --- | --- |
| Embeddings | `BAAI/bge-small-en-v1.5`, 384 dimensions | `Qdrant/bge-small-en-v1.5-onnx-Q` | About 67 MB, quantized |
| Re-ranking | `Xenova/ms-marco-MiniLM-L-6-v2` | `Xenova/ms-marco-MiniLM-L-6-v2` | About 80 MB |

This replaces `voyage-4-nano` as the offline embedder. Our own names for them, `bge-small-en-v1.5` and `ms-marco-minilm-l6`, are what `QUORUM_EMBEDDER` and `QUORUM_RERANKER` take and what `embedders.name` stores.

Weights are never downloaded implicitly. `FastEmbedder` loads from `QUORUM_MODEL_DIR` with `local_files_only=True` and fails with a message that says to run `quorum models fetch`. `models.lock.json` pins each repo by revision and each file by SHA-256, and `quorum models fetch` rejects any file whose hash differs. Voyage adapters arrive behind the same `Embedder` and `Reranker` interfaces when the key does.

## Options considered

| Option | Verdict |
| --- | --- |
| fastembed with the two ONNX models above | Chosen. Small, CPU-only, pinned by hash |
| `sentence-transformers` with PyTorch | Rejected. It pulls PyTorch into CI and the image |
| `voyage-4-nano` | Deferred. It is the production-family fallback, but it needs a PyTorch-class runtime |
| A hashing embedder in the package | Rejected. Tests use one under `tests/support/`, and it never ships |

## Trade-offs

The local models are weaker than Voyage's, so the ablation table measures a floor and not the final quality. `bge-small-en-v1.5` is quantized, which costs a little accuracy for size. Its vectors are 384 dimensions and not 1024, so the embedder name and dimensions are recorded per row and the query path refuses to mix embedders.

## Consequences

- Unit and integration tests use a deterministic hash embedder and a word-overlap re-ranker from `tests/support/`. Real weights run only in the eval workflow on GitHub Actions, because Hugging Face is not reachable from every build environment.
- The lock file is created with `quorum models lock` and committed. Until it exists, `quorum models fetch` fails with that instruction.
- A new model is a registry entry plus a lock refresh, and rows from a different embedder never share an index.
