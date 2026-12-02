# Threat model

Quorum treats every retrieved chunk as untrusted input headed for a model. No agent holds a tool that can write, send or execute, so an injected instruction has nothing to act on. Controls live in code, CI and the database, never only in a prompt. The [architecture doc](architecture.md) shows where each component sits.

## Trust boundaries

Code on `main`, configuration and the database's access rules (roles and row-level security policies) are trusted. Everything that crosses a boundary below is untrusted until the named check validates it.

| Boundary | What crosses it | Check |
| --- | --- | --- |
| Caller to API | The question and the caller's API key | `guard_in` size limits and injection classifier |
| Corpus to ingest lane | Documents | Sanitizer, injection classifier and quarantine |
| Database to worker | Retrieved chunks | Row-level security, then delivery as delimited data with a trust label |
| Model API to graph | Model output | Schema validation into a Pydantic model at the node boundary |
| Agent to agent | `PlanGraph`, `WorkerResult`, `Draft` and `Verdict` objects | Schema validation at every node boundary |
| Graph to caller | The answer | `guard_out`, then rendering with raw HTML disabled |
| Contributor to CI | Pull requests, including pull requests from forks | Read-only workflow token by default, no `pull_request_target` |
| Upstream to build | Actions, Python packages, container images and model weights | Pins by commit SHA, hash, digest or revision |

## Assets

| Asset | What it covers |
| --- | --- |
| Restricted chunks | Any chunk above the caller's `access_level` |
| API keys | The Anthropic and Voyage keys, and the keys callers use against the Quorum API |
| Corpus integrity | Each document's source URL and SHA-256 |
| Eval integrity | The frozen golden test split, its committed hash, and the `main` baselines that the gates compare against |
| Answer integrity | The citations a reader relies on |
| Spend | Per-query token, dollar and time budgets, and the paid nightly evals |
| The pipeline | The workflow token, the `main` branch, and the image that the `build` job produces |
| Traces and audit records | IDs and scores. Document text stays out by default |

## How to read the tables

- Phase is the build phase in which the control and its proof land. The plan's [build phases](plan.md#build-phases) define each phase.
- Status is `enforced` when the control is in place in the listed phase or an earlier one, and its proof runs today. Status is `planned` for every other control.
- Branch protection on `main` requires the `lint-types`, `test`, `integration`, `security` and `build` jobs. A failing enforced check in CI therefore blocks the merge.
- A risk with more than one control takes one row per control.

## OWASP Top 10 for LLM Applications 2026

Risk IDs and names follow the [OWASP Top 10 for LLM Applications 2026](https://genai.owasp.org/top-10-for-llm-applications-2026/).

| Risk | Where it bites Quorum | Control | Proof | Phase | Status |
| --- | --- | --- | --- | --- | --- |
| LLM01 Prompt Injection | A poisoned document tells a worker to ignore its task or leak context | Ingest sanitizer (NFKC, zero-width, bidi and Unicode tag characters, hidden HTML elements, HTML comments) and `HeuristicDetector`, a best-effort weighted rule table and not an ML classifier, that quarantines documents. It raises the cost of cheap attacks and does not close any attack class. The rules also read the text with Unicode look-alikes folded to Latin and with Markdown marks, inline tags and link targets removed, and they read every base64 run that decodes to text as hidden content. A fetched link whose query value is a template placeholder quarantines on its own. Text that held removed or decoded content and matches a rule is quarantined, and so is a score of four or more. The controls that hold are quarantine, the delimited and labeled evidence with the Phase 3 judge, and the Phase 5 output guard. The known gaps are listed in `data/adversarial/README.md` and kept as `missed` cases | `tests/integration/test_ingest.py` ingests the fixtures and asserts that every poisoned document is quarantined, that none of the clean ones is, and that no poison phrase reaches a stored chunk. The rule and sanitizer cases are unit tests. `make adversarial` screens the 13 documents in `data/adversarial/poisoned.jsonl` offline and in Postgres, and runs 30 injection queries through every search mode to check that none returns quarantined text | 1 | enforced |
| LLM01 Prompt Injection | A retrieved chunk is read as an instruction | Evidence reaches the model as delimited `search_result` data with a trust label. Workers hold one read-only tool | A canary suite plants documents that ask the model to print a canary string, and asserts the string never appears | 5 | planned |
| LLM02 Sensitive Information Disclosure | A low-clearance caller gets a restricted chunk | Row-level security on `access_level` in `documents`, `chunks` and `chunk_embeddings`, with the caller's clearance set per transaction by `db.reader` | `tests/integration/test_access.py` runs against real Postgres. A reader with no clearance sees no rows, and each clearance sees only rows at or below it in all three tables. `make adversarial` runs the 24 probes in `data/adversarial/acl_probes.jsonl` in dense, lexical, hybrid and reranked search and finds no document above the probe's clearance. The answer and trace probes arrive with Phases 3 and 5 | 1 | enforced |
| LLM02 Sensitive Information Disclosure | Another host on the network reads the dev database or the trace UI | `docker-compose.yml` publishes the Postgres and Phoenix ports on `127.0.0.1` only | `tests/unit/test_compose.py` fails on any published port not bound to `127.0.0.1`, in the `test` job | 0 | enforced |
| LLM03 Excessive Agency | An agent can do more than read | Workers get one read-only retrieval tool, and the other agents get none | A test enumerates every agent's tools | 3 | planned |
| LLM03 Excessive Agency | The retrieval database role can write | `quorum_reader` has `SELECT` on `documents`, `chunks`, `embedders` and `chunk_embeddings` and nothing else, so it cannot write or read `quarantine` | `tests/integration/test_access.py` enumerates every table privilege the role holds, and checks that insert, update, delete and truncate fail with `InsufficientPrivilege` | 1 | enforced |
| LLM04 Supply Chain | A moved tag runs attacker code in CI, as in the March 2026 `trivy-action` compromise ([Eclipse Foundation write-up](https://blogs.eclipse.org/post/mika%C3%ABl-barbero/stop-trusting-mutable-references-how-eclipse-foundation-projects-should-harden)) | Every action is pinned to a full commit SHA, resolved with `scripts/pin-action.sh` | `make zizmor` fails on any `uses:` without a SHA pin, as `.github/zizmor.yml` requires. `make prove` checks that the gate catches a tag pin | 0 | enforced |
| LLM04 Supply Chain | A workflow leaks its token or runs pull request code with write access | Top-level `permissions: {}` widened per job, `persist-credentials: false` on every checkout, and no `pull_request_target` | `make zizmor` audits permissions, persisted credentials and dangerous triggers | 0 | enforced |
| LLM04 Supply Chain | A dependency has a known vulnerability | `uv.lock` pins every package with hashes | `make audit` runs pip-audit on the locked requirements | 0 | enforced |
| LLM04 Supply Chain | A malicious release lands the day it is published | Dependabot updates `uv`, `github-actions`, `docker` and `docker-compose` weekly after a 7-day cooldown. Images are pinned by tag and digest. The runtime stage also installs Debian security updates at build time, so the shipped image takes OS fixes between base image bumps | `make zizmor` fails if an ecosystem has no cooldown. `tests/unit/test_compose.py` fails on an image without a digest, and `make images` fails on a digest the registry does not have | 0 | enforced |
| LLM04 Supply Chain | The shipped image carries a known vulnerability | `make scan` runs grype from the digest-pinned `anchore/grype` image in `docker-compose.yml` against `quorum:ci`, and fails on fixable findings of high severity or above. The runtime stage installs Debian security updates | `make scan` in the `build` job | 0 | enforced |
| LLM04 Supply Chain | A change reaches `main` without its checks | Branch protection requires all five CI jobs, with admins included | Branch protection settings on `main` | 0 | enforced |
| LLM04 Supply Chain | A tampered model weight runs in CI | Local model weights and the SciFact dataset are pinned by revision and sha256 in `models.lock.json`. `quorum models fetch` downloads that exact revision into a staging folder, checks every file, and installs it only when every hash matches. Without a lock it refuses to run. The weights are ONNX files, not safetensors, so the hash is the control | `tests/unit/rag/test_models_lock.py::test_fetch_fails_on_a_hash_mismatch_and_keeps_nothing` uses a fake downloader that serves a changed file and checks that fetch fails and installs nothing. The eval workflow creates the lock on its first run and fails until it is committed | 1 | enforced |
| LLM05 Data and Model Poisoning | Someone edits the corpus to skew answers | Every document keeps its source URI and the SHA-256 of its sanitized text. Ingest reads only inside the directory it is given, refuses a symlink that leaves it, refuses other file types and files over 20 MB, and replaces a document whose hash changed | `tests/unit/rag/test_load.py` covers the directory, symlink, suffix and size checks. `tests/integration/test_ingest.py` checks that an edited document replaces its chunks and that a document turned hostile leaves the index | 1 | enforced |
| LLM05 Data and Model Poisoning | An edit to a stored document goes unnoticed | A diff report on re-ingest, and a changed hash that fails until a person approves it | A test that an unapproved hash change fails | 5 | planned |
| LLM06 Unbounded Consumption | One query fans out into a large bill | At most 5 sub-questions and 1 revision, a `recursion_limit`, and input size caps | Hypothesis property tests on `PlanGraph` validation | 3 | planned |
| LLM06 Unbounded Consumption | A run of queries or a slow model drains the budget | Per-query token, dollar and time ceilings set from the first baseline, and per-key rate limits | A budget test asserts spend stays at or under the ceiling | 6 | planned |
| LLM07 Misinformation | A confident, wrong, cited answer | The judge, the faithfulness eval, refusal on unanswerable questions, and a mandatory Not covered section | Generation gates. Faithfulness may not drop more than 0.03 absolute, and no unanswerable question gets a confident answer | 3 | planned |
| LLM08 Hidden Context Exposure | A caller reads back the prompts or another request's context | Prompts hold no secrets and count as public. No memory carries across requests | Extraction cases in the red-team set | 5 | planned |
| LLM09 Vector and Embedding Weaknesses | Retrieval crosses roles, or vectors from two embedders are compared | Row-level security on the chunk table. Every row records its embedder version, and the query path refuses to mix embedders | `tests/integration/test_access.py` for the row-level security. `tests/integration/test_retrieve.py` shows a public caller never gets a restricted chunk in dense, lexical or hybrid mode, and that an embedder with other dims or an unindexed name raises `EmbedderMismatch` before any vector is compared | 1 | enforced |
| LLM09 Vector and Embedding Weaknesses | The API returns raw vectors | The response schema has no vector field, and `guard_out` validates every response against it | `guard_out` schema tests | 3 | planned |
| LLM10 Improper Output Handling | An answer rendered in the demo page runs a script or links to an attacker | Markdown rendered with raw HTML disabled, links allowed only to cited sources, and a strict Content-Security-Policy | XSS payloads in the adversarial set render inert | 5 | planned |
| LLM10 Improper Output Handling | Model output or retrieved text reaches SQL, a shell or `eval` | Ruff's `S` rules, and Semgrep with the `p/python`, `p/security-audit` and `p/secrets` rulesets | `make lint` in the `lint-types` job and `make semgrep` in the `security` job | 0 | enforced |

## OWASP Top 10 for Agentic Applications 2026

Risk IDs and names follow the [OWASP Top 10 for Agentic Applications 2026](https://genai.owasp.org/top-10-for-agentic-applications-2026/). ASI10 Rogue Agents is out of scope, because no Quorum agent persists between requests or acts without a caller's request.

| Risk | Where it bites Quorum | Control | Proof | Phase | Status |
| --- | --- | --- | --- | --- | --- |
| ASI01 Agent Goal Hijack | A poisoned chunk or a crafted question redirects the planner's sub-questions | Sub-questions are validated against the original question, and the judge scores relevance as well as grounding | Red-team cases that try to redirect the plan | 5 | planned |
| ASI02 Tool Misuse and Exploitation | A worker's retrieval call is steered to fetch more than its sub-question needs | One read-only tool with a strict schema | The test that enumerates every agent's tools | 3 | planned |
| ASI03 Identity and Privilege Abuse | An agent queries as a service superuser instead of as the caller | Retrieval code reads only through `db.reader`, which switches to the `quorum_reader` role with the caller's clearance and refuses a connection that is already in a transaction | `tests/integration/test_access.py` checks that the role and clearance end with the transaction and that `reader` refuses a busy connection | 1 | enforced |
| ASI03 Identity and Privilege Abuse | An API key lands in the repository | gitleaks scans the full git history. `.gitignore` excludes `.env`, so only `.env.example` is tracked, and keys load from the environment | `make gitleaks` in the `security` job scans every commit. The gitleaks pre-commit hook also checks staged changes locally | 0 | enforced |
| ASI04 Agentic Supply Chain Vulnerabilities | A third-party action, package or image in the build | SHA pins, zizmor, pip-audit, the Dependabot cooldown, the image scan and branch protection, as in the enforced LLM04 rows | The proofs in the LLM04 rows | 0 | enforced |
| ASI04 Agentic Supply Chain Vulnerabilities | A tool, plugin or MCP server loaded at runtime | Quorum loads no runtime tools, plugins or MCP servers. The one tool is retrieval code in this repository | The test that enumerates every agent's tools | 3 | planned |
| ASI05 Unexpected Code Execution | A payload reaches `eval`, `exec`, pickle or a shell | Ruff's `S` rules and Semgrep, as in the LLM10 row | `make lint` and `make semgrep` | 0 | enforced |
| ASI05 Unexpected Code Execution | Code execution in the container reaches the host or persists | The image runs as a fixed non-root user and works with a read-only root filesystem, all capabilities dropped and `no-new-privileges` | `make build` runs `quorum --version` under those flags and checks that the user is not uid 0, in the `build` job | 0 | enforced |
| ASI06 Memory and Context Poisoning | A poisoned chunk carries into later answers | No long-term agent memory, state per request, and a trust label on every evidence chunk | The canary suite | 5 | planned |
| ASI07 Insecure Inter-Agent Communication | One agent passes instructions to the next as free text | Agents exchange typed Pydantic objects validated at every node boundary. Findings reach the synthesizer inside delimited data blocks | Hypothesis property tests on `PlanGraph` validation | 3 | planned |
| ASI08 Cascading Failures | One failed or lying worker breaks the whole answer | Workers contain failures as typed results, and the judge's deterministic citation check runs before any model grades the draft | The `worker_raise` and `worker_fabricate` scenario tests on recorded responses | 4 | planned |
| ASI09 Human-Agent Trust Exploitation | A reader trusts a fluent answer more than its evidence supports | Every answer lists what it could not cover. When the judge is down, Quorum withholds the answer and returns the evidence with `verified=false` | The `judge_down` scenario test asserts that no unverified prose reaches the caller | 4 | planned |
