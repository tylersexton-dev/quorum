# Quorum

[![CI](https://github.com/tylersexton-dev/quorum/actions/workflows/ci.yml/badge.svg)](https://github.com/tylersexton-dev/quorum/actions/workflows/ci.yml)

Quorum answers questions over a regulated-document corpus with one planner, parallel retrieval workers and one judge. The planner splits a question into a typed `PlanGraph` of sub-questions. Each worker searches a hybrid index, where dense and lexical results are fused and then re-ranked, and writes a cited finding. A synthesizer drafts the answer from those findings, and the judge accepts it, sends it back once, or returns a refusal with reasons. When a worker fails, the answer still arrives with citations and names the part it could not cover.

## Status

Quorum is in Phase 1 of the eight phases in the [plan](docs/plan.md#build-phases). Phase 0 built the guardrails: CI with blocking security checks, a dev stack, the ADRs and the threat model. Phase 1 builds the retrieval core. The database, the ingest lane and retrieval are in: the schema, a read-only `quorum_reader` role with row-level security on `access_level`, `quorum ingest`, which sanitizes, screens, chunks, embeds and stores documents, and `quorum search`, which returns the best chunks a caller is cleared to see. The retrieval eval is in too, so Phase 1 is complete once CI has produced its first ablation table. The package has six commands: `quorum --version`, `quorum migrate`, `quorum ingest`, `quorum search`, `quorum eval` and `quorum models`. The [architecture doc](docs/architecture.md#what-each-phase-adds) lists what each later phase adds.

## Quickstart

You need these tools:

- uv 0.13.10, the version that `.tool-versions` pins. uv installs Python 3.13 from `.python-version` if it is missing.
- Docker with Compose, for `make integration`, `make images`, `make semgrep`, `make gitleaks`, `make build`, `make scan` and `make up`.
- GNU Make and git.

Set up the repository and run every check:

```sh
git clone https://github.com/tylersexton-dev/quorum.git
cd quorum
make setup
make ci
```

`make setup` installs the locked dev dependencies and the pre-commit hooks. `make ci` runs the same targets as CI: `lint`, `typecheck`, `test`, `golden`, `prove`, `integration`, `security`, `build` and `scan`.

Start the dev stack:

1. Copy the environment file with `cp .env.example .env`.
2. Set `POSTGRES_PASSWORD` in `.env`.
3. Set `QUORUM_DATABASE_URL` in `.env` to `postgresql://postgres:<POSTGRES_PASSWORD>@127.0.0.1:5432/postgres`, with your password filled in.
4. Run `make up`. It starts Postgres 18 with pgvector and Phoenix, with their ports on `127.0.0.1` only.
5. Run `uv run quorum migrate`. It creates the schema, the `quorum_reader` role and the row-level security policies, and a second run changes nothing.
6. Run `make down` when you are done. It stops both containers.

Check the installed command:

```sh
uv run quorum --version
```

It prints `quorum 0.1.0`. `make help` lists every target, and [AGENTS.md](AGENTS.md) describes each one.

Ingest a directory, with the local models in `.models/`:

```sh
uv run quorum models lock    # once, then commit models.lock.json
uv run quorum models fetch   # downloads the locked revisions and checks every sha256
uv run quorum ingest data/fixtures --access-level restricted
```

`--access-level` is the level for files that the directory's `manifest.json` does not list, so an unlisted file defaults to the level you choose. `data/fixtures/` holds eight clean documents and four deliberately poisoned ones on a made-up drug label. A run prints `ingest: ingested 8, skipped 0, quarantined 4`, and a second run prints `ingest: ingested 0, skipped 12, quarantined 0`. Quarantined documents are recorded in the `quarantine` table with the rules that fired and are never indexed. The repository has no `models.lock.json` yet, and `quorum models fetch` says so until you create one. The poisoned fixtures hold invisible characters on purpose, so do not reformat them.

Search the fixtures as a caller with a clearance, after the ingest above:

```sh
uv run quorum search "how many serious angioedema reports" --clearance public
uv run quorum search "how many serious angioedema reports" --clearance restricted --rerank
```

Each line is `rank`, chunk id, score and title, separated by tabs. At `public` the adverse event summary never appears, because row-level security hides it from the reader role before any ranking happens. At `restricted` it ranks first. `--mode dense|lexical|hybrid` picks the retriever (hybrid is the default and fuses the two with reciprocal rank fusion), `--rerank` re-orders the fused candidates with the cross-encoder, and `--limit` caps the lines. `--clearance` is required on purpose. A search whose embedder name or dimensions differ from the index fails with a one-line `EmbedderMismatch` error instead of comparing unlike vectors.

To run the integration tests without Docker, point `QUORUM_TEST_DATABASE_URL` at any Postgres superuser URL that has pgvector. Each run creates a `quorum_test_*` database there and drops it afterwards. When the variable is unset, `make integration` starts the compose image in Testcontainers.

## Evals

`quorum eval retrieval --dataset scifact|fixtures` measures the retriever against labeled queries. It makes a throwaway database on the server `QUORUM_DATABASE_URL` points at, ingests the corpus through the normal pipeline, runs four configs (`dense`, `lexical`, `hybrid` and `hybrid + rerank`) over the top 50 chunks of each judged query, and drops the database. Chunks map to documents by best rank. It prints a Markdown table of Recall@5, @10 and @50, MRR@10 and nDCG@10, and writes `evals/results/<date>-<shortsha>-<dataset>.json` with the same numbers and the counts they rest on.

| Dataset | Corpus | Queries |
| --- | --- | --- |
| `scifact` | BEIR SciFact, 5,183 abstracts ingested as public documents | The 300 judged test queries |
| `fixtures` | `data/fixtures` at restricted clearance, 8 clean documents and 4 quarantined | 12 questions in `data/fixtures-eval` |

The real models and SciFact come from Hugging Face, so the eval needs network and Docker:

```sh
make eval-lock   # once, then commit models.lock.json
make eval        # starts Postgres on port 5432, fetches the locked weights, runs both datasets, tears down
```

`make eval` generates a throwaway Postgres password, or reads `EVAL_POSTGRES_PASSWORD` when you set it, and removes its container and volume when it ends. Free port 5432 first, so run `make down` if the dev stack is up. The tables also land in `build/eval-summary.md`. The `eval` workflow runs the same target on `workflow_dispatch` and on pull requests that touch `src/quorum/rag/`, `src/quorum/evals/`, `models.lock.json` or the workflow. When `models.lock.json` is missing, the workflow resolves the lock, prints it to the log and the step summary, and fails until you commit it. Otherwise it appends the tables and the JSON reports to the step summary.

The unit and integration tests run the same eval code on the hash embedder and a word-overlap reranker, which prove the plumbing and say nothing about quality. Only the workflow's numbers measure the real models.

Results from [eval run 46583994586](https://github.com/tylersexton-dev/quorum/actions/runs/46583994586) at commit `40f00dd`, with `bge-small-en-v1.5` and `ms-marco-MiniLM-L-6-v2`. SciFact: 300 queries over 5,183 documents (5,859 chunks, 0 quarantined). Fixtures: 12 queries over 8 documents (4 quarantined).

| Dataset | Config | Recall@5 | Recall@10 | Recall@50 | MRR@10 | nDCG@10 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| scifact | dense | 0.760 | 0.835 | 0.928 | 0.674 | 0.709 |
| scifact | lexical | 0.417 | 0.500 | 0.713 | 0.299 | 0.343 |
| scifact | hybrid | 0.655 | 0.763 | 0.930 | 0.563 | 0.605 |
| scifact | hybrid + rerank | 0.754 | 0.831 | 0.930 | 0.668 | 0.702 |
| fixtures | dense | 1.000 | 1.000 | 1.000 | 1.000 | 0.965 |
| fixtures | lexical | 1.000 | 1.000 | 1.000 | 0.917 | 0.910 |
| fixtures | hybrid | 1.000 | 1.000 | 1.000 | 1.000 | 0.965 |
| fixtures | hybrid + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 0.977 |

Dense alone is the best SciFact config here, and hybrid is worse than dense. The lexical leg is Postgres `ts_rank_cd` over an any-word query, a weak stand-in for BM25, and equal-weight fusion lets it drag dense down. Re-ranking recovers most of the gap. The fixtures are too small to separate the configs. Phase 2 revisits the lexical leg (ADR-0002 names ParadeDB BM25 as the option) and fusion weights, and adds the Voyage models when a key exists. Each number is from one run.

## FDA corpus

`data/corpus/fda/sources.json` lists twelve FDA guidances on labeling, risk communication and postmarketing safety, each with its fda.gov URL, status and access level. `corpus.lock.json` pins the sha256 and size of each PDF, so the golden set in Phase 2 is drafted from chunk text that every later run reproduces exactly.

```sh
make corpus-lock     # once, then commit corpus.lock.json
make corpus-fetch    # downloads into build/corpus/fda, checks every sha256, writes manifest.json
make corpus-export   # writes build/fda-chunks.jsonl, one line per chunk
```

Each line of `build/fda-chunks.jsonl` holds `doc_id` (the source id, such as `fda-71836`), `chunk_id`, `ordinal`, `section_path`, `text` and `token_count`, sorted by `doc_id` and `ordinal`. Export runs the same sanitizer, injection screen and chunker as `quorum ingest`, with no database and no embeddings, and fails if a document is quarantined or yields no chunks. The `chunk_id` matches what `quorum ingest build/corpus/fda` stores. `quorum corpus fetch` refuses a lock whose ids or URLs differ from `sources.json` and asks for a relock.

fda.gov is not reachable from every sandbox, so the `corpus` workflow does the network half. It runs on `workflow_dispatch` and on pull requests that touch `data/corpus/`, `corpus.lock.json`, `src/quorum/rag/` or the workflow. When `corpus.lock.json` is missing, it writes the lock, prints it to the log and the step summary, and fails until you commit it. Otherwise it fetches and exports, adds the chunk count of each document to the step summary, and uploads `build/fda-chunks.jsonl` as the `fda-chunks` artifact for 14 days.

## Repository layout

The tree shows the repository after the retrieval core of Phase 1. `git ls-files` lists every tracked file.

```text
quorum/
├── .audit/phase-0.tsv            Phase 0 decision log
├── .github/
│   ├── dependabot.yml            weekly updates after a 7-day cooldown
│   ├── workflows/ci.yml          lint-types, test, integration, security, build
│   ├── workflows/corpus.yml      fetches and chunks the locked FDA corpus
│   ├── workflows/eval.yml        retrieval eval with the real models
│   └── zizmor.yml                requires a SHA pin on every action
├── docker/
│   ├── pin-uv.sh                 regenerates requirements-uv.txt from .tool-versions
│   └── requirements-uv.txt       hash-pinned uv for the image build
├── data/corpus/fda/sources.json  the twelve FDA guidances in the corpus
├── data/fixtures/                clean and poisoned label documents, and manifest.json
├── data/fixtures-eval/           twelve labeled questions over the fixtures
├── docs/
│   ├── adr/                      ADR-0001 to ADR-0011
│   ├── architecture.md
│   ├── plan.md
│   └── threat-model.md
├── evals/datasets/               FDA golden set: drafts ledger, dev, frozen test and its hash
├── evals/results/                JSON reports written by quorum eval
├── scripts/
│   ├── pin-action.sh             prints the SHA-pinned uses: line for an action tag
│   └── prove-gates.sh            breaks each local gate and checks that it fails
├── src/quorum/
│   ├── __init__.py
│   ├── cli.py                    the quorum command and its subcommands
│   ├── config.py                 Settings, the only reader of QUORUM_ variables
│   ├── db.py                     connect, migrate and the clearance-scoped reader
│   ├── errors.py                 QuorumError, the base of expected failures
│   ├── evals/
│   │   ├── beir.py               BEIR loader, jsonl or parquet
│   │   ├── golden.py             golden question model, check, split and freeze
│   │   ├── metrics.py            Recall@k, MRR@k, nDCG@k
│   │   ├── retrieval.py          the ablation and its report
│   │   └── run.py                scratch database, ingest and evaluate
│   ├── migration_files.py        loads migration files and checks their checksums
│   ├── migrations/0001_init.sql  schema, quorum_reader role and row-level security
│   └── rag/
│       ├── chunk.py              heading-tree split and capped, overlapping packs
│       ├── context.py            deduped, budgeted, escaped evidence blocks
│       ├── corpus.py             FDA corpus lock, verified fetch and chunk export
│       ├── embed.py              Embedder protocol and the fastembed adapter
│       ├── fuse.py               reciprocal rank fusion
│       ├── ingest.py             one transaction per document, quarantine and skip
│       ├── injection.py          HeuristicDetector, a weighted rule table
│       ├── load.py               md, txt, html and pdf, confined to one directory
│       ├── manifest.py           file to access level map
│       ├── models_lock.py        revision and sha256 lock, verified fetch
│       ├── prepare.py            sanitize, screen, chunk, and decide what to store
│       ├── registry.py           local model names to Hugging Face repos
│       ├── rerank.py             Reranker protocol, fastembed cross-encoder, no-op
│       ├── retrieve.py           Retriever: dense, lexical and hybrid through db.reader
│       ├── sanitize.py           NFKC, invisible characters, comments, hidden HTML
│       ├── store.py              writes as the owner role, builds the HNSW index
│       └── types.py              AccessLevel, Trust, ids and the chunk shapes
├── tests/
│   ├── integration/
│   │   ├── conftest.py           a fresh database per test, local or in Testcontainers
│   │   ├── test_access.py        access probes for the reader role
│   │   ├── test_eval_cli.py      quorum eval on the fixtures and the mini BEIR set
│   │   ├── test_ingest.py        fixtures, quarantine, re-ingest and revocation
│   │   ├── test_ingest_cli.py    quorum ingest end to end
│   │   ├── test_migrations.py    idempotence, checksums and atomicity
│   │   └── test_postgres.py
│   ├── fixtures/beir-mini/       five-document BEIR set for the offline loader tests
│   ├── fixtures/golden/          synthetic drafts and chunks for the golden tests and the prove break
│   ├── support/                  compose image, hash embedder, overlap reranker, hit builder, fixtures path, scripted hub, scripted fetcher, PDF builder
│   └── unit/
│       ├── evals/                metrics, loader and report tests
│       ├── rag/                  one test module per rag module, with Hypothesis properties
│       ├── test_cli.py
│       ├── test_compose.py       digest pins and loopback-only ports
│       ├── test_config.py
│       └── test_migration_files.py
├── .dockerignore
├── .env.example
├── .gitignore
├── .pre-commit-config.yaml
├── .python-version
├── .tool-versions                pins uv for CI and the image build
├── AGENTS.md
├── CLAUDE.md                     imports AGENTS.md
├── Dockerfile                    non-root runtime image
├── LICENSE                       MIT
├── Makefile
├── README.md
├── SECURITY.md
├── docker-compose.yml            postgres, phoenix, and the semgrep, grype and gitleaks tools
├── pyproject.toml
└── uv.lock
```

## Documentation

| Document | What it covers |
| --- | --- |
| [Plan](docs/plan.md) | The Phase 0 snapshot of the planning doc, with the decisions that changed since |
| [Architecture](docs/architecture.md) | How a query flows, the two lanes, and what each phase adds |
| [Threat model](docs/threat-model.md) | Trust boundaries, assets, and the OWASP controls with their status |
| [Security policy](SECURITY.md) | How to report a vulnerability |
| [AGENTS.md](AGENTS.md) | Commands and rules for coding agents |

The architecture decision records live in [docs/adr/](docs/adr/):

| ADR | Decision |
| --- | --- |
| [0001](docs/adr/0001-orchestration-langgraph.md) | Orchestrate the agents with LangGraph |
| [0002](docs/adr/0002-vector-store.md) | Store chunks, vectors and text search in Postgres 18 with pgvector |
| [0003](docs/adr/0003-embeddings.md) | Embed with Voyage voyage-4 at 1024 dimensions |
| [0004](docs/adr/0004-reranking.md) | Re-rank the fused top 50 down to 8 with Voyage rerank-3 |
| [0005](docs/adr/0005-fusion.md) | Fuse dense and lexical results with reciprocal rank fusion |
| [0006](docs/adr/0006-output-contracts.md) | Use native citations for evidence and structured outputs for plans and verdicts |
| [0007](docs/adr/0007-judge.md) | Judge drafts with Claude Opus 5.5 after deterministic checks |
| [0008](docs/adr/0008-failure-semantics.md) | Contain worker failures as data and fail closed when the judge is down |
| [0009](docs/adr/0009-observability.md) | Trace with OpenTelemetry and view traces in Phoenix |
| [0010](docs/adr/0010-corpus.md) | Use FDA guidance documents and BEIR SciFact as the corpus |
| [0011](docs/adr/0011-local-models.md) | Run the local fallback models on ONNX with fastembed |

## License

Quorum uses the [MIT License](LICENSE).
