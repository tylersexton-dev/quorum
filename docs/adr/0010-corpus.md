# ADR-0010: Use FDA guidance documents and BEIR SciFact as the corpus

- Status: Accepted
- Date: 2026-11-30
- Deciders: Tyler Sexton

## Context

Quorum answers questions over regulated documents, so its corpus should read like one: long, structured by headings, and written in regulatory language. Retrieval numbers carry more weight when labels made by someone else back them. Pull request CI needs a tiny corpus that it can ingest on every run.

## Decision

Use two datasets with different jobs:

- FDA guidance documents are the main corpus. They are US government work and mirror regulated life-sciences retrieval. Phase 2 builds the FDA golden set from them in this repository. Sonnet drafts questions from chunks, and a person reviews and edits every question before it counts. The set mixes single-hop, multi-hop, near-miss distractor and unanswerable questions, and it splits into `dev` and a held-out `test` that no tuning touches.
- BEIR SciFact is for retrieval evaluation only. It ships queries with published relevance labels, so Quorum's retrieval numbers line up with published baselines.

CI ingests a small fixture corpus under `data/fixtures/`, added in Phase 1. Ingestion takes any folder of PDFs or Markdown, so the choice of corpus does not lock in the code.

## Options considered

| Option | Verdict |
| --- | --- |
| FDA guidance plus BEIR SciFact | Chosen |
| FDA guidance only | Rejected. Its retrieval numbers would have no published baseline to compare against |
| SciFact only | Rejected. Its documents are short abstracts, so heading-aware chunking and parent-section expansion would go untested |
| A synthetic corpus | Rejected. It tests documents shaped like the generator's output, not real ones |

## Trade-offs

Two datasets mean two sources to keep current and two sets of numbers to report. The golden set costs hand-review time for every question. SciFact numbers measure the retriever only, not the agent pipeline.

## Consequences

- The retrieval report compares dense-only, hybrid, and hybrid with re-ranking on both datasets.
- The test split of the golden set is frozen, and its hash is committed in Phase 2.
- The FDA corpus is pinned in `corpus.lock.json` by the sha256 and size of each PDF listed in `data/corpus/fda/sources.json`. `quorum corpus fetch` refuses any download that differs, so golden questions drafted from `quorum corpus export` output keep pointing at the same text. Changing a source means relocking and reviewing the questions that cite it.

## Revisit when

- A different domain is chosen.
