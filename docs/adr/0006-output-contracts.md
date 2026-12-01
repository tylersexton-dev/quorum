# ADR-0006: Use native citations for evidence and structured outputs for plans and verdicts

- Status: Accepted
- Date: 2026-11-30
- Deciders: Tyler Sexton

## Context

Workers and the synthesizer write prose from retrieved chunks, and every claim must trace back to a chunk. The planner and the judge produce objects that code consumes, a `PlanGraph` and a `Verdict`. Claude offers two output contracts that fit these two jobs. Citations and structured outputs (`output_config.format`) cannot share a request ([Claude structured outputs docs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)).

## Decision

Split the contract by role:

- Workers and the synthesizer receive evidence as `search_result` content blocks with citations on. Each block's `source` is the chunk URI, and every citation returns the exact `cited_text` ([Claude search results docs](https://platform.claude.com/docs/en/build-with-claude/search-results)).
- The planner and the judge use structured outputs with a JSON schema.

Code parses every response into a Pydantic model at the node boundary. A `stop_reason` of `refusal` or `max_tokens` counts as a failed call and is never parsed as JSON.

## Options considered

| Option | Citation check | Verdict |
| --- | --- | --- |
| `search_result` citations for evidence roles, structured outputs for the planner and the judge | Deterministic. Each citation carries a chunk URI and its exact text | Chosen |
| Chunk-ID tags in free text | A parser reads IDs out of prose, and the model can invent or misplace an ID | Rejected |
| Structured outputs for every role | Not possible with citations in the same request, so the evidence roles lose `cited_text` | Rejected |

## Trade-offs

Two output modes mean two parsing paths. In return, citation precision starts as a string and ID check that runs before any model grades anything.

## Consequences

- The judge's first check compares every cited chunk ID with the evidence set, with no model call.
- The `worker_fabricate` failure scenario, where a worker cites a chunk it never retrieved, proves that check in Phase 4.
- Phase 3 lands both contracts with the agent graph.

## Revisit when

- The API supports citations and structured outputs in one request.
