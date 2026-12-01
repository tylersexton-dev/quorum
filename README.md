# Quorum

[![CI](https://github.com/tylersexton-dev/quorum/actions/workflows/ci.yml/badge.svg)](https://github.com/tylersexton-dev/quorum/actions/workflows/ci.yml)

Quorum answers questions over a regulated-document corpus with one planner, parallel retrieval workers and one judge. The planner splits a question into a typed `PlanGraph` of sub-questions. Each worker searches a hybrid index, where dense and lexical results are fused and then re-ranked, and writes a cited finding. A synthesizer drafts the answer from those findings, and the judge accepts it, sends it back once, or returns a refusal with reasons. When a worker fails, the answer still arrives with citations and names the part it could not cover.

## Status

Quorum is in Phase 1 of the eight phases in the [plan](docs/plan.md#build-phases). Phase 0 built the guardrails: CI with blocking security checks, a dev stack, the ADRs and the threat model. Phase 1 builds the retrieval core, and its first step is the database: the schema, a read-only `quorum_reader` role and row-level security on `access_level`. The package has two commands, `quorum --version` and `quorum migrate`. The [architecture doc](docs/architecture.md#what-each-phase-adds) lists what each later phase adds.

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

`make setup` installs the locked dev dependencies and the pre-commit hooks. `make ci` runs the same targets as CI: `lint`, `typecheck`, `test`, `prove`, `integration`, `security`, `build` and `scan`.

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

To run the integration tests without Docker, point `QUORUM_TEST_DATABASE_URL` at any Postgres superuser URL that has pgvector. Each run creates a `quorum_test_*` database there and drops it afterwards. When the variable is unset, `make integration` starts the compose image in Testcontainers.

## Repository layout

The tree shows the repository after the database step of Phase 1. `git ls-files` lists every tracked file.

```text
quorum/
├── .audit/phase-0.tsv            Phase 0 decision log
├── .github/
│   ├── dependabot.yml            weekly updates after a 7-day cooldown
│   ├── workflows/ci.yml          lint-types, test, integration, security, build
│   └── zizmor.yml                requires a SHA pin on every action
├── docker/
│   ├── pin-uv.sh                 regenerates requirements-uv.txt from .tool-versions
│   └── requirements-uv.txt       hash-pinned uv for the image build
├── docs/
│   ├── adr/                      ADR-0001 to ADR-0010
│   ├── architecture.md
│   ├── plan.md
│   └── threat-model.md
├── scripts/
│   ├── pin-action.sh             prints the SHA-pinned uses: line for an action tag
│   └── prove-gates.sh            breaks each local gate and checks that it fails
├── src/quorum/
│   ├── __init__.py
│   ├── cli.py                    quorum --version and quorum migrate
│   ├── config.py                 Settings, the only reader of QUORUM_ variables
│   ├── db.py                     connect, migrate and the clearance-scoped reader
│   ├── errors.py                 QuorumError, the base of expected failures
│   ├── migration_files.py        loads migration files and checks their checksums
│   ├── migrations/0001_init.sql  schema, quorum_reader role and row-level security
│   └── rag/types.py              AccessLevel, Trust, ids and the chunk shapes
├── tests/
│   ├── integration/
│   │   ├── conftest.py           a fresh database per test, local or in Testcontainers
│   │   ├── test_access.py        access probes for the reader role
│   │   ├── test_migrations.py    idempotence, checksums and atomicity
│   │   └── test_postgres.py
│   ├── support/compose.py        reads the compose Postgres image
│   └── unit/
│       ├── rag/test_types.py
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

## License

Quorum uses the [MIT License](LICENSE).
