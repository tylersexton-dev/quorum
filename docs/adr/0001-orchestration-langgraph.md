# ADR-0001: Orchestrate the agents with LangGraph

- Status: Accepted
- Date: 2026-11-30
- Deciders: Tyler Sexton

## Context

Quorum needs a planner, a bounded parallel fan-out to retrieval workers, a gather step and a judge gate. Retries, timeouts and failure handling must show up in a trace and be testable. Reviewers should recognize the framework, so they judge the design and not the plumbing.

The project brief named a "PlanGraph". No framework by that name turned up in a search. `PlanGraph` is therefore Quorum's own typed plan object, and a graph framework executes it.

## Decision

Use the LangGraph Graph API at `langgraph>=1.2`. Node timeouts, error handlers and graph-wide node defaults need 1.2, and Quorum's failure handling uses all three. The planner emits a `PlanGraph`, and LangGraph's `Send` fans its sub-questions out to workers. Only `src/quorum/graph/` imports LangGraph, so a swap touches one package.

## Options considered

| Option | Complexity | Failure semantics | Reviewer familiarity | Verdict |
| --- | --- | --- | --- | --- |
| LangGraph 1.2 | Medium | Documented transactional supersteps, with per-node retry, timeout and error handler | High | Chosen |
| Claude Agent SDK subagents | Low | The fan-out and the judge gate live inside a model loop, so the failure story is harder to show | Medium | Kept for a later comparison as an agentic variant |
| AgentFlow, Tyler Sexton's DAG orchestrator | Medium | Whatever AgentFlow implements. Reviewers must learn it before they can judge the failure story | Low | Kept as a stretch goal, to port Quorum onto it and compare traces |
| Plain asyncio `TaskGroup` | Low to start, high to finish | Retries, timeouts, checkpointing and streaming all written by hand | High | Rejected because it rebuilds a framework |

## Trade-offs

LangGraph gives Quorum documented failure handling and `Send`-based fan-out. The cost is one rule that a reader can miss. When any branch in a superstep raises, LangGraph applies none of that superstep's updates, so every sibling's finished work is lost ([LangGraph control flow docs](https://docs.langchain.com/oss/python/langgraph/graph-api-control-flow)). Quorum makes that rule the center of the failure demo instead of leaving it as a hidden bug.

## Consequences

- Retries, timeouts, the deferred gather, checkpointing and node-level tracing come with the framework ([LangGraph node configuration docs](https://docs.langchain.com/oss/python/langgraph/graph-api-nodes.md)).
- The containment rule says a worker never raises past its own boundary. Every node must honor it, and a unit test fails the build if any worker can raise.
- Phase 3 adds `langgraph` to `uv.lock` with the happy-path graph. Phase 4 adds the naive graph that the failure demo runs beside the hardened one.

## Revisit when

- LangGraph changes its superstep semantics.
- The AgentFlow port shows a cleaner failure model.
