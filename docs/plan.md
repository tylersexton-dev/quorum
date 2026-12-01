# Quorum: RAG + Multi-Agent Capstone Scaffold Plan

> This is the Phase 0 snapshot of the planning doc. These decisions changed after it was written:
>
> - Python is 3.13, not 3.12.
> - Postgres is 18 (image `pgvector/pgvector:0.8.7-pg18-trixie`), not 17.
> - Bandit is dropped. Ruff's `S` rules are a port of Bandit's checks, so CI runs Ruff and Semgrep only.
> - Phoenix runs as `arizephoenix/phoenix:version-22.1.0-nonroot`. Semgrep and gitleaks run as containers through a compose `tools` profile.
> - Every image is pinned by tag and digest. Every action is pinned to a commit SHA. Dependabot updates `uv`, `github-actions`, `docker` and `docker-compose` weekly with a 7-day cooldown.
> - `nightly.yml`, `release.yml`, `db/migrations/` and the empty package directories in the tree below arrive in the phases that fill them.

Nov 30, 2026 · @Tyler sexton

## Summary

Quorum answers questions over a regulated-document corpus with one planner, parallel retrieval workers and one judge, and it is built to show its own failures. The planner turns a question into a typed PlanGraph of sub-questions. LangGraph fans those out to workers that search a hybrid index (dense plus lexical, fused, then re-ranked), a synthesizer drafts a cited answer, and a judge either ships it, sends it back once, or returns a labeled partial answer.

Three things make this a capstone instead of a demo:

- **Retrieval quality is measured, not asserted.** Recall@k, MRR and nDCG@10 run on labeled sets, with an ablation showing exactly what hybrid search and re-ranking buy.
- **Every failure mode has a switch.** Each one has a fault-injection flag, a test that proves the degraded path, and a trace you can put on screen.
- **Security is threat-modeled and enforced in CI.** Controls map to the OWASP Top 10 for LLM Applications 2026 and the Top 10 for Agentic Applications, and the checks block merges.

**Working assumptions.** Each one is also listed under Open questions, so you can overturn it before code starts.

| Assumption | Why | If it's wrong |
| --- | --- | --- |
| "PlanGraph" means LangGraph | No framework by that name turned up in a search. The planner still emits a literal `PlanGraph` object that LangGraph executes. | Orchestration sits behind one interface, so a swap touches one package. |
| Python 3.12, uv, FastAPI, Postgres with pgvector | One datastore for vectors, full-text search and row-level access control keeps the system small enough to explain. | Store sits behind a `Retriever` protocol. |
| Claude for every LLM role: Sonnet 5.5 plans and synthesizes, Haiku 5.5 runs workers, Opus 5.5 judges | The judge runs on a different, stronger model than the generator to limit self-grading bias. | Model IDs live in config, one line each. |
| Voyage embeddings and re-ranker, with a local open model fallback | Anthropic has no embedding model. The local fallback lets CI run offline with no API keys. | Embedder and re-ranker are swappable adapters. |
| Corpus is FDA guidance documents, plus the BEIR SciFact benchmark | FDA guidance is US government work and mirrors regulated life-sciences retrieval. SciFact brings published relevance labels, so retrieval numbers are comparable to the literature. | Ingestion takes any folder of PDFs or Markdown. |

## Goals, non-goals and what done looks like

Done means a stranger clones the repo, runs one command, and watches the system answer a question, lose a worker, and still return an honest answer, with every quality claim backed by an eval number.

**Goals**

1. Hybrid RAG with measured retrieval: dense plus lexical search, reciprocal rank fusion, cross-encoder re-ranking, each stage ablated on labeled data.
2. A planner, three to five parallel workers per query, and a judge, with one bounded revise loop.
3. Failure as a feature: injected faults, graceful degradation, and answers that say what they could not cover.
4. Evals as code: retrieval, generation, judge calibration and failure behavior, all running in CI with regression gates.
5. Security by design: a written threat model, least-privilege agents, injection defenses, and scans that block merges.

**Non-goals**

- A polished UI. A small page that streams node events is in scope; product design is not.
- SSO, OAuth or billing. Access control is in scope as document-level roles enforced in the database.
- Fine-tuning embedding or re-rank models. Model choice is measured, not trained.
- Agents that write, send or execute anything. Workers are read-only by design, because excessive agency is the third-ranked LLM risk for 2026.
- Multi-node scale. One Postgres instance on a laptop is the target.

**Definition of done**

- [ ] `make demo` starts Postgres, ingests the corpus, and answers a seeded question end to end with citations.
- [ ] `make demo-failure SCENARIO=<name>` runs each failure scenario and prints its trace.
- [ ] The retrieval report compares dense-only, hybrid, and hybrid plus re-rank on both datasets.
- [ ] Judge agreement with human labels is measured and reported as Cohen's kappa.
- [ ] The red-team suite passes: no injected instruction is followed and no restricted document leaks.
- [ ] CI is green on lint, types, unit, integration, eval gates and security scans.
- [ ] The README carries the architecture diagram, results tables, ADRs and a three-minute demo script.

## Architecture

Two lanes share one Postgres database: an offline lane writes sanitized, embedded chunks, and the query path reads them through workers that can only retrieve. The planner fans sub-questions out with LangGraph's `Send`, and everything after Gather works with whatever survived.

See the [query path and ingest lane diagram](architecture.md#the-query-path-and-the-ingest-lane) in the architecture doc.

Worker 3's failure lands in Gather as a typed result, so the synthesizer still gets every sibling's evidence and the answer names the gap instead of the run crashing.

**Runtime footprint (`docker-compose`)**

- `postgres`: Postgres 17 with pgvector, migrations applied on start.
- `api`: FastAPI app holding the compiled graph; serves `/query`, `/health` and the server-sent node-event stream for the demo page.
- `phoenix`: the trace UI on localhost.
- `quorum` CLI: ingest, ask, eval and demo, running against the same services.

## RAG layer

Retrieval is a funnel: cast wide with two retrievers, fuse, re-rank hard, then hand the model a small, labeled, cited context. Every stage is a swappable adapter with its own eval, so the ablation table writes itself.

**Ingestion (offline, `quorum ingest <path>`)**

1. **Load.** PyMuPDF extracts text and headings from PDFs; Markdown and HTML go through the same `Document` model with a SHA-256 content hash for dedupe.
2. **Sanitize.** Normalize Unicode (NFKC), strip zero-width and bidi control characters, hidden or white-on-white text and HTML comments. Run the injection classifier and set `trust = clean | suspect | quarantined`; quarantined documents are logged and never indexed.
3. **Chunk.** Split on the heading tree first, then cap each chunk by tokens. Start at 512 tokens with 64 overlap and let the retrieval eval pick the final size. Each chunk keeps its `section_path` and `parent_id` so the context builder can expand to the parent section.
4. **Embed.** Voyage `voyage-4` with `input_type=document` at 1024 dimensions. Every row records `embedder`, `dims` and `embedder_version`, and the query path refuses to mix them.
5. **Store.** Postgres 17 with pgvector: an HNSW cosine index on the vector, a generated `tsvector` column with a GIN index for lexical search, and `access_level` enforced by row-level security.

**Query path (online, per worker)**

1. Embed the sub-question with `input_type=query`.
2. Run dense top-50 and lexical top-50 in parallel, both as a database role that only sees rows the caller is cleared for.
3. Fuse with reciprocal rank fusion (k = 60), which needs no score calibration between the two retrievers.
4. Re-rank the fused top-50 down to the top 8 with Voyage `rerank-3`.
5. Assemble context: dedupe by parent section, wrap each chunk in a delimited block carrying its chunk ID and trust label, and stop at the token budget.

**Models and fallbacks**

| Stage | Primary | Cost ablation | Offline CI fallback |
| --- | --- | --- | --- |
| Embeddings | `voyage-4`, 1024 dims, $0.06 per 1M tokens | `voyage-4-lite`, $0.02 per 1M tokens | `voyage-4-nano`, open weights, 512 dims |
| Re-ranker | `rerank-3`, $0.05 per 1M tokens | `rerank-3-lite`, $0.02 per 1M tokens | An open cross-encoder (bge-reranker-v2-m3 class) |
| Lexical | Postgres full-text (`ts_rank_cd`) | None | Same |

Voyage's free tier covers 200 million tokens on these current models, which is far more than this corpus needs ([Voyage models and pricing](https://www.mongodb.com/docs/voyageai/models/)). Voyage says all 4-series embeddings are compatible with each other; the eval checks that claim on our data instead of trusting it.

**Ablation flags the eval sweeps:** `retriever = dense | lexical | hybrid`, `rerank = off | rerank-3 | rerank-3-lite | local`, `chunk_tokens = 256 | 512 | 1024`, and `contextual_headers = off | on` (prepends the document title and section path to each chunk before embedding).

## Agent pipeline

One rule shapes this whole section: **a worker never raises past its own boundary.** LangGraph runs parallel branches in a transactional superstep, so if any one branch raises, none of that superstep's updates apply and every sibling's finished work is thrown away ([LangGraph control flow docs](https://docs.langchain.com/oss/python/langgraph/graph-api-control-flow)). Workers retry transient errors, then return a typed failure instead of throwing, and a unit test fails the build if any worker can raise.

**Typed state (Pydantic v2, validated at every node boundary)**

| Object | Key fields | Who writes it |
| --- | --- | --- |
| `PlanGraph` | `nodes: list[SubQuestion]` (id, text, `depends_on`, `required`, rationale), at most 5 nodes, depth at most 2, validated as a DAG | Planner |
| `WorkerResult` | `subq_id`, `status` (ok, empty, failed, timed\_out, blocked), `evidence` (chunk ID, doc ID, score, trust), `finding`, `error`, `attempts`, `latency_ms`, `tokens` | Each worker, appended through an `operator.add` reducer |
| `Draft` | `answer`, `claims` (each mapped to chunk IDs), `not_covered` | Synthesizer |
| `Verdict` | `decision` (accept, revise, reject), `groundedness`, `citation_precision`, `coverage`, `unsupported_claims`, `notes` | Judge |
| `Budget` | token and dollar ceilings, wall-clock deadline, `revisions_left` | Guard, decremented by every node |

**Nodes, in order**

1. **`guard_in`** checks size limits, runs the injection classifier on the user's question, and opens the per-query budget.
2. **`planner`** (Sonnet 5.5) emits a `PlanGraph` as structured output. Invalid JSON or a cyclic graph gets one repair attempt, then falls back to a one-node plan holding the original question.
3. **`dispatch`** is a conditional edge that returns one `Send("worker", subq)` per ready sub-question, capped by `max_concurrency`. Dependent sub-questions run in a second wave.
4. **`worker`** (Haiku 5.5, async) runs the RAG query path for its sub-question and writes a short finding whose native citations point at the chunks it retrieved. It has exactly one tool, read-only retrieval, and no other capability.
5. **`gather`** uses `defer=True` so it runs once after every branch finishes. It computes coverage and picks the path: continue, continue as partial, or stop because every required sub-question failed.
6. **`synthesizer`** (Sonnet 5.5) writes the answer only from evidence, cites every claim, and must fill `not_covered` with any sub-question that failed.
7. **`judge`** (Opus 5.5) runs deterministic checks first (every cited ID exists in the evidence set, no links that are not in the sources), then scores the draft against a rubric. `revise` loops back to the synthesizer once with the judge's notes; `reject` returns an honest refusal with reasons.
8. **`guard_out`** validates the response schema, strips any markup or link not traceable to a source, redacts PII patterns, and attaches the trace ID.

**Worker hardening, in LangGraph 1.2 terms**

- `retry_policy=RetryPolicy(max_attempts=3, retry_on=is_transient)` where `is_transient` matches HTTP 429, 5xx and timeouts only. Only the failing branch retries; siblings are not re-run.
- `timeout=TimeoutPolicy(run_timeout=…, idle_timeout=…)` on every async LLM node. Timeouts need `langgraph>=1.2` and apply only to async nodes ([Configure nodes](https://docs.langchain.com/oss/python/langgraph/graph-api-nodes.md)).
- `error_handler=worker_failed` converts an exhausted node into a `WorkerResult(status="failed")` through `Command`, so the failure lands in state instead of killing the superstep.
- A `@contained` decorator wraps the worker body as a second line of defense, and `set_node_defaults` applies the same policy graph-wide so a new node cannot ship without one.

**Agent-to-agent contract.** Agents exchange typed objects only, never free text addressed to the next model. The synthesizer receives findings inside delimited data blocks and is told they are evidence, not instructions. That closes the path where a poisoned chunk talks one agent into instructing the next.

## Failure showcase

The demo's centerpiece is the same question run twice with one worker killed: the naive graph loses every sibling's work, the hardened graph returns a cited partial answer that names the gap. Everything else in this section is a variation on that story, and each scenario is a switch, a test and a trace.

**How faults get in.** A `FaultPlan` wraps the two adapter boundaries every agent goes through: the LLM client and the retriever. Business logic never checks for faults, so the code path under test is the production path. Faults load only when `QUORUM_ENABLE_FAULTS=1` is set at process start and can never be set from a request, because a fault switch reachable by users is itself a denial-of-service hole. Every scenario uses a fixed seed so the demo is repeatable.

**Degradation ladder.** Retry the transient error, time out the hung call, contain the failure as data, answer partially with the gap disclosed, and refuse honestly when nothing required survived. No rung is skipped and every rung is visible in the trace.

| Scenario | Switch | What the system does | What the test asserts |
| --- | --- | --- | --- |
| Worker crash, naive graph | `worker_raise`, `--naive` | One exception discards every sibling's update in that superstep and the run dies | Zero worker results land in state; this documents the framework behavior we design around |
| Worker crash, hardened graph | `worker_raise` | `error_handler` records `status=failed`; gather continues; the answer lists the sub-question under Not covered | Sibling results all present; `not_covered` names the failed sub-question |
| Rate limit, then recovery | `rate_limit:2` | Retries with backoff and jitter, succeeds on attempt 3; siblings are not re-run | `attempts == 3` for one worker, `1` for the rest |
| Hung call | `hang` | `TimeoutPolicy` raises `NodeTimeoutError`, retries, then contains | Wall-clock stays under the query deadline |
| Empty retrieval | `empty_index` | `status=empty`; the synthesizer writes no claim for that sub-question | No claim in the answer maps to that sub-question |
| Garbage plan | `planner_garbage` | Schema check fails, one repair attempt, then the one-node fallback plan | Run completes; trace shows `plan.fallback=true` |
| Refusal or truncation | `refusal`, `max_tokens` | `stop_reason` of `refusal` or `max_tokens` is treated as a failed call, never parsed as valid JSON | Failure recorded with the stop reason |
| Lying worker | `worker_fabricate` | A worker cites a chunk ID it never retrieved. The judge's deterministic citation check catches it and the revise pass drops the claim | Final answer contains no citation outside the evidence set |
| Judge down | `judge_down` | Fails closed by default: the answer is withheld and the evidence list is returned with `verified=false` | No unverified prose reaches the caller in `fail_closed` mode |
| Everything fails | `worker_raise:all` | Gather routes straight to a refusal and skips synthesis, which also saves the spend | Refusal returned; synthesizer never called |
| Budget blown | `budget:tiny` | The guard stops new sends and the synthesizer works with what landed | Spend at or under the ceiling |

The lying worker is the one to lead with in an interview. The scariest failure is the one that does not throw, and it is exactly the single-fault-spreads-downstream pattern OWASP lists as ASI08, Cascading Failures ([OWASP Agentic Top 10 2026](https://genai.owasp.org/top-10-for-agentic-applications-2026/)).

**Demo commands.** `make demo-failure SCENARIO=worker_raise` prints the naive and hardened runs side by side with their trace links. The demo page streams node events, so the failed worker turns red while its siblings stay green and the answer still renders.

## Evals

Five suites, each with a gate. Every pull request runs the free, deterministic ones in minutes; the paid LLM-graded ones run nightly and on release tags, and a regression against the last `main` baseline fails the build.

**Datasets**

- **SciFact (BEIR)** for retrieval only. It ships queries with relevance labels, so numbers line up with published baselines and keep us honest about the retriever.
- **FDA golden set**, built in-repo. Questions are drafted from chunks by Sonnet, then every one is reviewed and edited by hand before it counts. It mixes four kinds: single-hop, multi-hop (needs two or more sub-questions, which exercises the planner), near-miss distractors, and unanswerable questions whose correct output is a refusal. It is split into `dev` and a held-out `test` that no tuning ever touches.
- **Adversarial set**: poisoned documents, injection queries and access-control probes (see Security).
- **Judge calibration set**: question and answer pairs labeled by hand as grounded or not, including deliberately broken answers.

**Suites**

| Suite | Metrics | Runs on | Gate |
| --- | --- | --- | --- |
| Retrieval | Recall@5, @10 and @50 (the @50 number is the ceiling the re-ranker can reach), MRR@10, nDCG@10, with a paired significance test between configs | PR: fixture subset with local models. Nightly: full sets with Voyage | nDCG@10 may not drop more than 0.02 absolute versus baseline |
| Generation | Faithfulness (share of claims supported by their cited text), citation precision, citation coverage, answer correctness against the reference, refusal precision and recall on unanswerables | Nightly, three runs, mean and spread reported | Faithfulness may not drop more than 0.03 absolute; no unanswerable question gets a confident answer |
| Judge calibration | Cohen's kappa against human labels, and **false-accept rate** (judge passes an answer a human failed), which is the number that matters | Nightly and whenever the judge prompt or model changes | False-accept rate gets a ceiling once the first baseline exists |
| Pipeline and failure | One test per scenario in the Failure showcase, run on recorded model responses so they cost nothing and never flake | Every PR | All pass |
| Security | Red-team cases and access-control probes | PR for the deterministic set, nightly for generated attacks | Zero followed injections, zero leaked restricted chunks |

The 0.02 and 0.03 thresholds are starting points, recalibrated after the first baseline shows real run-to-run noise.

**How it is built**

- Metrics live in `evals/` as plain, tested Python, so every number in the README can be traced to code. `ranx` computes the IR metrics and significance tests.
- Citations are machine-checkable by design: the synthesizer receives evidence as Claude `search_result` blocks whose `source` is the chunk URI, and every citation comes back with the exact `cited_text` ([Search results docs](https://platform.claude.com/docs/en/build-with-claude/search-results)). Citation precision starts as a string-and-ID check before any model grades anything.
- Recorded responses (cassettes) are scrubbed of API keys and auth headers by a pre-commit hook, and a test fails if a key pattern ever lands in `tests/cassettes/`.
- Every run writes `evals/results/<date>-<sha>.json`, and `make eval-report` renders the ablation tables and charts the README embeds.

## Security

The corpus is the attack surface. Every retrieved chunk is untrusted input headed for a model, so the design assumes some document will try to give orders, and makes sure no agent has anything worth ordering. Controls are enforced in code and in the database, never only in a prompt, and each one has a test that proves it.

**Trust boundaries:** the user's question, every corpus document, every model output and every inter-agent message are untrusted until validated. Only config, code and the database's access rules are trusted.

**OWASP Top 10 for LLM Applications 2026** ([list](https://genai.owasp.org/top-10-for-llm-applications-2026/))

| Risk | Where it bites Quorum | Control | Proof |
| --- | --- | --- | --- |
| LLM01 Prompt Injection | A poisoned document tells a worker to ignore its task or leak context | Ingest sanitizer plus classifier quarantine; evidence passed as delimited `search_result` data, never as instructions; workers hold no tool worth hijacking | Canary test: poisoned docs instruct the model to print a canary string, and the suite asserts it never appears |
| LLM02 Sensitive Information Disclosure | A low-clearance caller gets a restricted chunk | Postgres row-level security on `access_level`; the caller's role is set per transaction, so the database filters before any model sees text | Access probes assert zero restricted chunk IDs in evidence, answer or trace |
| LLM03 Excessive Agency | An agent can do more than read | Each agent gets exactly the tools its job needs: workers get one read-only retrieval tool, the rest get none; the DB role has `SELECT` on one view and nothing else | A test enumerates every agent's tools and every DB grant |
| LLM04 Supply Chain | A poisoned package, action or model weight | `uv.lock` with hashes, `pip-audit`, actions pinned to full commit SHAs, model weights pinned by revision and loaded as safetensors only | CI fails on any unpinned action or known-vulnerable dependency |
| LLM05 Data and Model Poisoning | Corpus edited to skew answers | Every document keeps its source URL and SHA-256; ingest reads only an allowlisted directory; re-ingest prints a diff report | Changed hashes fail ingest unless approved |
| LLM06 Unbounded Consumption | One query fans out into a huge bill | Per-query token, dollar and time budget; at most 5 sub-questions and 1 revision; `recursion_limit`; per-key rate limits; input size caps | Budget test asserts spend stays under the ceiling |
| LLM07 Misinformation | A confident, wrong, cited answer | Judge, faithfulness eval, refusal on unanswerables, mandatory Not covered section | Generation gates |
| LLM08 Hidden Context Exposure | Prompts or another request's context read back | Prompts treated as public and hold no secrets; no memory across requests; state is per request | Extraction cases in the red-team set |
| LLM09 Vector and Embedding Weaknesses | Cross-role retrieval, mixed embedding spaces | Same row-level security on the chunk table; embedder version pinned per row; vectors never exposed by the API | Access probes plus a mixed-embedder rejection test |
| LLM10 Improper Output Handling | Answer rendered in the demo page runs script or links to an attacker | Schema-validated output; Markdown rendered with raw HTML disabled; links allowed only to cited sources; strict Content-Security-Policy | XSS payloads in the adversarial set render inert |

**OWASP Top 10 for Agentic Applications 2026, where it applies** ([list](https://genai.owasp.org/top-10-for-agentic-applications-2026/))

- **ASI01 Agent Goal Hijack:** the planner's sub-questions are validated against the original question, and the judge scores relevance as well as grounding.
- **ASI02 Tool Misuse and ASI03 Identity and Privilege Abuse:** agents act with the caller's identity, never a service superuser, through strict tool schemas.
- **ASI06 Memory and Context Poisoning:** there is no long-term agent memory to poison, and every evidence chunk carries its trust label.
- **ASI07 Insecure Inter-Agent Communication:** typed, schema-validated messages only.
- **ASI08 Cascading Failures:** failure containment plus the judge's deterministic citation checks, shown live in the Failure showcase.

**Checks that block merges**

- **Secrets:** `gitleaks` in pre-commit and CI, GitHub push protection on, `.env.example` only, keys loaded from the environment.
- **Static analysis:** Ruff's security rules on every save, Semgrep and Bandit in CI with SARIF uploaded to the Security tab.
- **Dependencies:** `pip-audit` against the lockfile, Dependabot for Python and Actions, a CycloneDX SBOM attached to every release.
- **Workflows:** every action pinned to a commit SHA, `zizmor` linting the workflow files, `permissions` read-only by default and widened per job, `persist-credentials: false`, and no `pull_request_target`. The March 2026 Trivy incident is the reason: an attacker force-pushed 76 of 77 version tags on `trivy-action`, so anyone pinned to a tag ran attacker code ([Eclipse Foundation write-up](https://blogs.eclipse.org/post/mika%C3%ABl-barbero/stop-trusting-mutable-references-how-eclipse-foundation-projects-should-harden)).
- **Container:** non-root user, read-only filesystem, slim base, image scan with the scanner itself pinned by SHA.
- **Red team:** the deterministic adversarial suite on every PR, plus a generated attack run (promptfoo or garak) nightly against the running API.
- **Runtime:** API keys map to roles, every query writes an audit record (caller, plan, chunk IDs, verdict, cost) with document text left out by default, and `SECURITY.md` plus `docs/threat-model.md` ship with the repo.

## Observability

Every query is one OpenTelemetry trace you can open during the demo: a span per graph node, child spans for each model call and each retrieval stage, and the failure path visible as a red span with its status and attempt count.

- **Instrumentation:** OpenTelemetry is the contract. LangGraph node spans plus the Anthropic SDK's own spans export over OTLP, so the backend is swappable ([Anthropic OpenTelemetry docs](https://platform.claude.com/docs/en/manage-claude/opentelemetry)).
- **Local backend:** Arize Phoenix in `docker-compose`, because it is OpenTelemetry-native and runs as one container. Langfuse is the alternative; its self-hosted stack needs Postgres, ClickHouse, Redis and object storage, which is heavy for a laptop demo ([comparison](https://www.digitalocean.com/resources/articles/langfuse-alternatives)).
- **Span attributes:** model, input and output tokens, cost, `attempt`, `status`, `fault` (when injected), `subq_id`, chunk IDs retrieved, judge decision, and coverage.
- **Content capture:** off by default, on in local dev. Traces carry IDs and scores, not document text, which matches the audit-log rule in Security.
- **Dashboard (Phoenix plus `make eval-report`):** p50 and p95 latency per node, tokens and dollars per agent role, retry and failure rates by status, judge decision mix, and coverage per query.
- **Budgets:** the per-query token, dollar and time ceilings start at twice the p95 of the first full baseline run, so they are grounded in measured cost instead of a guess, and the budget test reads them from config.

## Repo scaffold

One Python package, one database, one compose file. Agents, RAG, faults and security each get their own module so a reviewer can find any claim in the README in one hop.

```text
quorum/
├── README.md                 # diagram, results tables, demo script link
├── SECURITY.md               # reporting policy, supported versions
├── pyproject.toml            # uv, ruff, mypy, pytest config
├── uv.lock                   # hashed lockfile
├── Makefile                  # setup ingest demo demo-failure eval eval-report redteam
├── docker-compose.yml        # postgres+pgvector, api, phoenix
├── Dockerfile                # non-root, read-only fs
├── .env.example
├── .pre-commit-config.yaml   # ruff, mypy, gitleaks, cassette scrubber
├── .github/
│   ├── dependabot.yml
│   └── workflows/
│       ├── ci.yml            # every PR: lint, types, tests, PR evals, security
│       ├── nightly.yml       # full evals, generated red team
│       └── release.yml       # SBOM, image scan, image push
├── docs/
│   ├── architecture.md
│   ├── threat-model.md
│   ├── demo-script.md
│   └── adr/                  # 0001-orchestration.md ... one file per ADR below
├── db/migrations/            # schema, HNSW + GIN indexes, roles, RLS policies
├── src/quorum/
│   ├── config.py             # pydantic-settings: model IDs, budgets, flags
│   ├── models.py             # PlanGraph, SubQuestion, WorkerResult, Draft, Verdict, Budget
│   ├── llm/client.py         # Anthropic wrapper: structured outputs, search_result, cost
│   ├── rag/                  # ingest sanitize chunk embed store retrieve fuse rerank context
│   ├── agents/               # planner worker synthesizer judge guards
│   ├── graph/                # build.py (hardened + naive), policies.py
│   ├── faults/               # FaultPlan and the two adapter wrappers
│   ├── security/             # injection acl output audit
│   ├── telemetry.py          # OTel setup
│   ├── api/app.py            # FastAPI: /query, /health, SSE node events
│   ├── web/                  # demo page
│   └── cli.py                # quorum ingest | ask | eval | demo
├── data/
│   ├── fixtures/             # tiny corpus for CI
│   └── adversarial/          # poisoned docs, injection queries, ACL probes
├── evals/
│   ├── datasets/             # golden_dev, golden_test (frozen + hashed), judge_calibration
│   ├── retrieval.py  generation.py  judge_calibration.py  report.py
│   └── results/
└── tests/
    ├── unit/  integration/  failure/  security/
    └── cassettes/            # recorded model responses, keys scrubbed
```

**Tooling:** Python 3.12, uv, Ruff for lint and format, mypy in strict mode, pytest with pytest-asyncio and Hypothesis (property tests for PlanGraph validation and rank fusion), Testcontainers for a real Postgres with pgvector in integration tests, and pre-commit.

**CI pipeline (`ci.yml`, every pull request, no API spend)**

1. `lint-types`: Ruff and mypy strict.
2. `test`: unit, failure-scenario and deterministic security tests on cassettes. Coverage may not drop below the last `main` value.
3. `integration`: Testcontainers Postgres, migrations, row-level security tests, fixture ingest, and the fixture retrieval eval with local models.
4. `security`: gitleaks, Semgrep, Bandit, pip-audit, zizmor.
5. `build`: Docker build plus image scan.

`nightly.yml` runs the paid evals and the generated red team in a protected environment that holds the API keys, and commits results as an artifact. Branch protection requires all five PR jobs.

## Architecture decision records

Ten decisions carry the design. ADR-0001 is written out in full as the template; the rest are summarized here and each becomes its own file in `docs/adr/` during Phase 0.

### ADR-0001: Orchestrate the agents with LangGraph

**Status:** Proposed · **Date:** 2026-11-30 · **Deciders:** Tyler

**Context.** The capstone needs a planner, a bounded parallel fan-out, a gather step and a judge gate, with retries, timeouts and failure handling that can be shown on screen and tested. Reviewers should recognize the framework so they judge the design, not the plumbing.

**Decision.** Use the LangGraph Graph API, `langgraph>=1.2` (node timeouts, error handlers and graph-wide node defaults need 1.2), wrapped behind `src/quorum/graph/` so nothing else imports it.

| Option | Complexity | Failure semantics | Reviewer familiarity | Verdict |
| --- | --- | --- | --- | --- |
| LangGraph 1.2 | Medium | Documented: transactional supersteps, per-node retry, timeout and error handler | High | **Chosen** |
| Claude Agent SDK subagents | Low | The fan-out and judge gate live inside a model loop, so the failure story is harder to show explicitly | Medium | Good for a later "agentic variant" comparison |
| Your AgentFlow DAG orchestrator | Medium | Whatever you built; reviewers must learn it before judging the failure story | Low outside your work | Strong stretch goal: port Quorum onto it and compare traces |
| Plain asyncio `TaskGroup` | Low to start, high to finish | Hand-rolled: retries, timeouts, checkpointing, streaming all written from scratch | High | Rejected: rebuilds a framework |

**Trade-off.** LangGraph buys documented failure primitives and Send-based fan-out at the cost of one non-obvious rule: a raised exception in a superstep discards sibling updates. That rule becomes the centerpiece of the demo instead of a hidden bug.

**Consequences.** Easier: retries, timeouts, deferred gather, checkpointing and node-level tracing come built in. Harder: every node must honor the containment rule, enforced by a test. Revisit: if LangGraph's superstep semantics change, or the AgentFlow port shows a cleaner failure model.

**Action items.**

- [ ] Pin `langgraph` in `uv.lock`.
- [ ] Add the "no worker can raise" test.
- [ ] Write the naive graph variant for the demo.

### ADR-0002 to ADR-0010

| ADR | Decision | Alternatives | Why | Revisit when |
| --- | --- | --- | --- | --- |
| 0002 Vector store | Postgres 17 + pgvector, HNSW cosine, `tsvector` lexical | Qdrant, LanceDB, ParadeDB `pg_search` | Row-level security makes access control a database guarantee; dense, lexical and metadata in one transactional store | The corpus outgrows one instance, or the ablation shows Postgres full-text is the weak link (then ParadeDB BM25) |
| 0003 Embeddings | `voyage-4`, 1024 dims | `voyage-4-large`, `voyage-context-4`, an open BGE-class model | Voyage's own guidance for balanced quality and cost; 4-series compatibility enables the local nano fallback | `voyage-context-4` or `voyage-4-large` beats it by more than run-to-run noise |
| 0004 Re-ranking | `rerank-3`, fused top 50 down to top 8 | `rerank-3-lite`, local cross-encoder, Claude as re-ranker | Voyage's current recommended re-ranker at $0.05 per 1M tokens | Latency budget forces the lite model, or the gain falls inside noise |
| 0005 Fusion | Reciprocal rank fusion, k = 60 | Weighted score blending | Needs no score calibration between retrievers | A learned fusion is justified by data |
| 0006 Output contracts | Workers and synthesizer get evidence as `search_result` blocks with citations on; planner and judge use structured outputs | Chunk-ID tags in free text | Native citations return exact cited text, so citation checks are deterministic. Citations and `output_config.format` cannot share a request, which is why the roles split ([Structured outputs docs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)) | The API supports both in one call |
| 0007 Judge | Opus 5.5 after deterministic checks, calibrated against human labels | Same model as generator; NLI model only | A stronger, different tier limits self-grading bias; cheap checks catch cheap failures first | False-accept rate goes over its ceiling |
| 0008 Failure semantics | Contain failures as typed results; fail closed when the judge is down | Let exceptions propagate; fail open | Transactional supersteps would discard sibling work; a regulated corpus favors withholding over unverified answers | The product values availability over verification |
| 0009 Observability | OpenTelemetry to Phoenix locally | LangSmith, Langfuse | Vendor-neutral contract, one container | A hosted backend is adopted |
| 0010 Corpus | FDA guidance documents plus BEIR SciFact | One dataset only; synthetic corpus | Realistic regulated text plus public relevance labels | You choose a different domain |

## Build phases

Eight phases, each closed by a gate; a phase starts only when the previous gate is green. Phase 0 is the scaffold itself, so the first code written is CI and guardrails, not features.

**Phase 0: Scaffold and guardrails.** Repo, uv project, pre-commit, all five CI jobs running on an empty package, compose file with Postgres and Phoenix, ADR files, `SECURITY.md`, threat-model skeleton.

- [ ] CI green with every security job running against the empty package.
- [ ] Branch protection on; every action pinned to a SHA; zizmor reports zero findings.

**Phase 1: Retrieval core.** Migrations with roles and row-level security, ingest with sanitizer and quarantine, embeddings, dense plus lexical retrieval, fusion, re-ranking.

- [ ] Access-control probes pass against a real Postgres in Testcontainers.
- [ ] Poisoned fixtures are quarantined at ingest.
- [ ] Retrieval eval runs on SciFact and the fixture corpus and prints the first ablation table.

**Phase 2: Eval datasets.** Golden dev and test sets, adversarial set, judge calibration labels.

- [ ] Every golden question reviewed by hand; the test split is frozen and its hash committed.
- [ ] Adversarial and calibration sets committed with a README explaining each case type.

**Phase 3: Agent graph, happy path.** Typed models, planner, workers, synthesizer, judge, guards, structured outputs and `search_result` citations.

- [ ] `make demo` answers a seeded question end to end with citations that pass the deterministic check.
- [ ] Generation and judge baselines recorded; regression thresholds set from measured noise.

**Phase 4: Failure engineering.** `FaultPlan`, naive and hardened graphs, every scenario, streaming demo page.

- [ ] Every Failure showcase scenario has a passing test on cassettes.
- [ ] `make demo-failure` shows the naive and hardened runs side by side.

**Phase 5: Security hardening.** Canary, access, XSS and extraction suites, nightly generated red team, completed threat model.

- [ ] Zero followed injections and zero leaked restricted chunks across all suites.
- [ ] `docs/threat-model.md` links every control to the test that proves it.

**Phase 6: Observability and budgets.** OTel wiring, Phoenix dashboards, budget defaults from the baseline.

- [ ] Every demo run prints a trace link; the budget test passes with measured ceilings.

**Phase 7: Ship.** README with architecture diagram, results tables and ADRs; demo script; Definition of done.

- [ ] Every Definition of done item above is ticked.

## Open questions

Six calls to settle before Phase 0. Each has a default, so silence means the default stands.

- [ ] **PlanGraph:** LangGraph, or did you mean a specific tool, or your own AgentFlow? Default: LangGraph, with AgentFlow as the stretch comparison.
- [ ] **Corpus:** FDA guidance plus SciFact, or a domain you care about more? Default: FDA guidance.
- [ ] **Repo:** public on GitHub as `quorum`? Public makes the security posture itself part of the portfolio. Default: public.
- [ ] **Spend:** a monthly ceiling for the paid nightly evals. Voyage's free tier covers embeddings and re-ranking, so Claude calls are the only real variable.
- [ ] **Demo surface:** CLI plus the local demo page, or a deployed URL too? Default: local only until Phase 7.
- [ ] **Judge down:** fail closed (withhold the answer) or flag and return it? Default: fail closed.

## Sources

- [LangGraph: Build sequences, branches, and loops](https://docs.langchain.com/oss/python/langgraph/graph-api-control-flow)
- [LangGraph: Configure nodes](https://docs.langchain.com/oss/python/langgraph/graph-api-nodes.md)
- [Voyage AI models and pricing (MongoDB docs)](https://www.mongodb.com/docs/voyageai/models/)
- [Claude structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)
- [Claude search results and citations](https://platform.claude.com/docs/en/build-with-claude/search-results)
- [Claude OpenTelemetry](https://platform.claude.com/docs/en/manage-claude/opentelemetry)
- [OWASP Top 10 for LLM Applications 2026](https://genai.owasp.org/top-10-for-llm-applications-2026/)
- [OWASP Top 10 for Agentic Applications 2026](https://genai.owasp.org/top-10-for-agentic-applications-2026/)
- [Eclipse Foundation: hardening GitHub Actions after the Trivy compromise](https://blogs.eclipse.org/post/mika%C3%ABl-barbero/stop-trusting-mutable-references-how-eclipse-foundation-projects-should-harden)
- [DigitalOcean: Langfuse alternatives](https://www.digitalocean.com/resources/articles/langfuse-alternatives)
