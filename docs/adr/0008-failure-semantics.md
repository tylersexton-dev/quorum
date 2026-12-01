# ADR-0008: Contain worker failures as data and fail closed when the judge is down

- Status: Accepted
- Date: 2026-11-30
- Deciders: Tyler Sexton

## Context

LangGraph runs parallel branches in a transactional superstep ([ADR-0001](0001-orchestration-langgraph.md)). If one branch raises, none of that superstep's updates apply, and every sibling's finished work is discarded. Workers call two external services, the model API and the database, so worker failures are expected, not exceptional. Quorum answers questions over regulated documents, where an unverified answer costs more than no answer.

## Decision

A worker never raises past its own boundary. Four mechanisms enforce that rule:

- `RetryPolicy(max_attempts=3, retry_on=is_transient)` retries HTTP 429, 5xx and timeouts only. Only the failing branch retries, and its siblings do not re-run.
- `TimeoutPolicy` bounds every async model node.
- `error_handler=worker_failed` turns an exhausted node into `WorkerResult(status="failed")` through `Command`, so the failure lands in state.
- A `@contained` decorator wraps the worker body as a second line of defense, and `set_node_defaults` applies the same policy to every node in the graph.

`gather` runs once after every branch finishes and computes coverage. When every required sub-question failed, it routes straight to a refusal and skips synthesis. Otherwise the synthesizer must list each failed sub-question in `not_covered`.

When the judge is down, Quorum fails closed. It withholds the answer and returns the evidence list with `verified=false`.

## Options considered

| Option | What the caller gets when a worker fails | Verdict |
| --- | --- | --- |
| Contain failures as typed results | A cited partial answer that names the gap | Chosen |
| Let exceptions propagate | Nothing. The run dies and every sibling's work is lost | Rejected |

| Option | What the caller gets when the judge is down | Verdict |
| --- | --- | --- |
| Fail closed | The evidence list with `verified=false`, and no prose | Chosen |
| Fail open | The unverified draft | Rejected for a regulated corpus |
| Flag and return | The unverified draft with a warning label | Rejected. A reader can skip the label, and the unverified prose still reaches the caller |

## Trade-offs

Containment trades completeness for honesty. A query with a failed worker returns less, and it says what it left out. Failing closed trades availability for verification. A judge outage means no prose answers until the judge is back.

Containment only holds if every node honors it. A unit test fails the build if any worker can raise.

## Consequences

- Each [failure scenario in the plan](../plan.md#failure-showcase) gets a fault switch, a test on recorded responses, and a trace.
- The naive graph keeps the propagating behavior on purpose, so the demo can run both graphs side by side.
- Phase 3 lands the graph with containment. Phase 4 adds `FaultPlan`, the naive graph and one test per failure scenario.

## Revisit when

- The product values availability over verification.
