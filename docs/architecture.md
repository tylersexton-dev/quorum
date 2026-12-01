# Architecture

Quorum answers a question over a regulated-document corpus with one planner, parallel retrieval workers and one judge. Most of this page describes the target design. [What exists in Phase 0](#what-exists-in-phase-0) lists the parts that run today, and the [ADRs](adr/) record each decision with its alternatives.

## Two lanes share one database

The ingest lane runs offline, as `quorum ingest <path>` from Phase 1. It loads documents, sanitizes them, splits them into chunks, embeds the chunks and writes them to Postgres. The query path runs online and reads those chunks through workers that can only retrieve.

The split keeps every write in one lane. Sanitizing and quarantine happen before text reaches an index, and nothing on the query path can change the corpus. A poisoned document can still come back from a search, but only as data, and no agent on the query path holds a tool worth hijacking.

Both lanes use one Postgres database with pgvector. It holds the vectors, the full-text index and the access rules. Row-level security enforces the caller's clearance before any model sees text ([ADR-0002](adr/0002-vector-store.md)).

## The query path and the ingest lane

```mermaid
flowchart TB
	subgraph ingest["Ingest lane, offline"]
		corpus["Corpus folder<br/>PDF, Markdown, HTML"] --> load[Load]
		load --> sanitize["Sanitize and classify"]
		sanitize -->|quarantined| qlog["Quarantine log<br/>never indexed"]
		sanitize -->|"clean or suspect"| chunk[Chunk]
		chunk --> embed["Embed<br/>voyage-4"]
	end

	embed --> pg[("Postgres 18 with pgvector<br/>row-level security")]

	subgraph query["Query path, online"]
		question(["Question"]) --> guard_in
		guard_in --> planner["planner<br/>emits a PlanGraph"]
		planner --> dispatch{{"dispatch<br/>one Send per sub-question"}}
		dispatch --> w1["worker 1"]
		dispatch --> w2["worker 2"]
		dispatch --> w3["worker 3<br/>failed"]
		w1 -->|"WorkerResult ok"| gather
		w2 -->|"WorkerResult ok"| gather
		w3 -.->|"WorkerResult failed, as data"| gather
		gather -->|"enough coverage"| synthesizer
		gather -->|"every required sub-question failed"| refusal["Refusal with reasons"]
		synthesizer --> judge
		judge -->|"revise, once"| synthesizer
		judge -->|accept| guard_out
		judge -->|reject| refusal
		refusal --> guard_out
		guard_out --> response(["Response with citations<br/>and Not covered"])
	end

	pg -.->|"read-only retrieval<br/>as the caller's role"| w1
	pg -.-> w2
	pg -.-> w3

	classDef today stroke-width:4px
	classDef failed stroke-dasharray:6 4
	class pg today
	class w3 failed
```

Worker 3 failed. Its failure reaches `gather` as a `WorkerResult` with `status="failed"`, the same type a success uses, so the synthesizer still gets every sibling's evidence and the answer names the gap.

The thick border marks the one component that runs in Phase 0. Postgres starts in the dev stack with `make up` and has no schema yet.

## How a query flows

1. `guard_in` checks size limits, runs the injection classifier on the question, and opens the per-query budget of tokens, dollars and wall-clock time.
2. `planner` (Claude Sonnet 5.5) emits a `PlanGraph` of at most five sub-questions, validated as a DAG of depth two or less. Invalid output gets one repair attempt, then falls back to a one-node plan that holds the original question.
3. `dispatch` returns one `Send("worker", subq)` per ready sub-question, capped by `max_concurrency`. A sub-question that depends on another runs in a second wave.
4. Each `worker` (Claude Haiku 5.5) embeds its sub-question, runs dense and lexical search in parallel, fuses the two lists, re-ranks to the top 8 chunks, and writes a short finding with citations. Its only tool is read-only retrieval.
5. `gather` runs once, after every branch finishes. It computes coverage and picks the path: continue, continue as a partial answer, or refuse because every required sub-question failed.
6. `synthesizer` (Claude Sonnet 5.5) writes the answer from evidence only, cites every claim, and lists each failed sub-question under `not_covered`.
7. `judge` (Claude Opus 5.5) runs deterministic citation checks, then scores the draft. It accepts the draft, sends it back to the synthesizer once, or rejects it with reasons.
8. `guard_out` validates the response schema, strips any markup or link that does not trace to a source, redacts PII patterns, and attaches the trace ID.

Retrieval inside a worker narrows the candidates in measured stages. Dense top 50 and lexical top 50 go into reciprocal rank fusion ([ADR-0005](adr/0005-fusion.md)), and Voyage `rerank-3` cuts the fused top 50 to 8 ([ADR-0004](adr/0004-reranking.md)). Each stage is an adapter with its own eval, so the ablation table shows what each stage adds.

## Why a failed worker becomes data

LangGraph runs the workers as parallel branches of one superstep. If any branch raises, LangGraph applies none of that superstep's updates, and every sibling's finished work is lost. Quorum therefore never lets a worker raise. Retries cover transient errors, timeouts bound hung calls, and an error handler turns an exhausted worker into a typed failure ([ADR-0008](adr/0008-failure-semantics.md)).

Every failure goes through the same steps in order. Quorum retries a transient error, times out a hung call, contains the failure as data, answers partially with the gap named, and refuses when nothing required survived. Each step shows up in the trace.

The failure that matters most is the one that does not raise. A worker that cites a chunk it never retrieved still returns a valid `WorkerResult`. The judge catches it before any model call, because every cited ID must exist in the evidence set ([ADR-0006](adr/0006-output-contracts.md), [ADR-0007](adr/0007-judge.md)).

When the judge itself is down, Quorum fails closed. It withholds the answer and returns the evidence list with `verified=false`.

## Why agents exchange typed objects

No agent sends free text addressed to the next model. Each node reads and writes Pydantic models that are validated at the node boundary: `PlanGraph`, `WorkerResult`, `Draft`, `Verdict` and `Budget`. The synthesizer receives findings inside delimited data blocks and is told they are evidence, not instructions. The data blocks keep a poisoned chunk from turning one agent's output into instructions for the next agent.

The judge runs on a different and stronger model than the generator. A judge on the generator's own model tends to pass the generator's own kind of mistake.

## What exists in Phase 0

Phase 0 builds the guardrails before any feature. The repository has these parts:

- The `quorum` package, with one command, `quorum --version`.
- Five CI jobs: `lint-types`, `test`, `integration`, `security` and `build`. Branch protection on `main` requires all five.
- A dev stack in `docker-compose.yml` with Postgres 18 and pgvector, and Phoenix. Both publish their ports on `127.0.0.1` only.
- A `Dockerfile` that builds a non-root image. `make build` runs it with a read-only root filesystem as a smoke test, and `make scan` checks it with grype.
- The ADRs and the threat model.

No component of the query path or the ingest lane exists yet. Postgres runs, and it is empty.

## What each phase adds

The plan's [build phases](plan.md#build-phases) list the gate that closes each phase.

| Phase | Name | Adds |
| --- | --- | --- |
| 1 | Retrieval core | Migrations with roles and row-level security, the ingest lane with sanitizer and quarantine, embeddings, dense and lexical retrieval, fusion and re-ranking |
| 2 | Eval datasets | The golden, adversarial and judge calibration sets that the later gates measure against. No new components |
| 3 | Agent graph, happy path | The typed models, `guard_in`, `planner`, `dispatch`, `worker`, `gather`, `synthesizer`, `judge` and `guard_out`, with structured outputs and `search_result` citations |
| 4 | Failure engineering | `FaultPlan` around the model client and the retriever, the naive graph, one test per failure scenario, and the streaming demo page |
| 5 | Security hardening | The canary, access, XSS and extraction suites, and a nightly generated red team |
| 6 | Observability and budgets | OpenTelemetry spans for every node, model call and retrieval stage, exported to Phoenix, and per-query budgets set from the first baseline |
| 7 | Ship | The results tables and the demo script |
