# ADR-0009: Trace with OpenTelemetry and view traces in Phoenix

- Status: Accepted
- Date: 2026-11-30
- Deciders: Tyler Sexton

## Context

The demo shows a failed worker as a red span beside its green siblings. Every latency, cost and failure-rate claim needs a trace behind it. The trace backend should be swappable, and the local stack has to run on a laptop.

## Decision

OpenTelemetry is the tracing contract. LangGraph node spans and the Anthropic SDK's spans export over OTLP ([Claude OpenTelemetry docs](https://platform.claude.com/docs/en/manage-claude/opentelemetry)). Each query is one trace, with a span per graph node and child spans for each model call and each retrieval stage.

Locally, traces go to Arize Phoenix, which runs as one container. The dev stack runs `arizephoenix/phoenix:version-22.1.0-nonroot`, pinned by digest in `docker-compose.yml`, with its ports bound to `127.0.0.1`.

Content capture is off by default and on only in local dev. Traces carry IDs and scores, not document text.

## Options considered

| Option | What it needs locally | Verdict |
| --- | --- | --- |
| OpenTelemetry to Phoenix | One container | Chosen |
| Langfuse, self-hosted | Postgres, ClickHouse, Redis and object storage ([DigitalOcean comparison](https://www.digitalocean.com/resources/articles/langfuse-alternatives)) | Rejected as too heavy for a laptop demo |
| LangSmith | A hosted account | Rejected while traces stay on the laptop |

## Trade-offs

OpenTelemetry keeps the backend swappable, so Phoenix is a local viewer and not a dependency of the code. The cost is that Quorum sets its own span attributes instead of relying on a vendor SDK to pick them. Those attributes are model, input and output tokens, cost, `attempt`, `status`, `fault`, `subq_id`, retrieved chunk IDs, judge decision and coverage.

## Consequences

- Phase 0 ships Phoenix in the dev stack, started with `make up`.
- Phase 6 wires the OpenTelemetry exporter, builds the Phoenix views, and sets the per-query budgets from the first baseline run.
- Traces leave document text out by default, the same rule the audit log follows.

## Revisit when

- A hosted tracing backend is adopted.
