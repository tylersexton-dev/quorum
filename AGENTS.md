# AGENTS.md

Rules for coding agents in this repository, in Cursor and Claude Code. The design lives in [docs/architecture.md](docs/architecture.md), the decisions in [docs/adr/](docs/adr/), and the security controls in [docs/threat-model.md](docs/threat-model.md).

## Commands

| Command | What it does |
| --- | --- |
| `make setup` | Installs the locked dev dependencies and the pre-commit hooks |
| `make lint` | Runs `ruff check` and `ruff format --check` |
| `make format` | Applies Ruff fixes and formatting |
| `make typecheck` | Runs mypy in strict mode over `src` and `tests` |
| `make test` | Runs unit tests with coverage, failing under 90 percent |
| `make golden` | Runs `quorum eval golden check` on `evals/datasets/` with `--chunks data/corpus/fda/chunks.jsonl`, offline. Fails on an invalid question, a quote that is not in the chunks it cites, a dev or test question that is not accepted or differs from the ledger, or a test file that does not match `golden_test.sha256` |
| `make calibration` | Runs `quorum eval calibration check` on `evals/datasets/judge_calibration.jsonl` with `--chunks data/corpus/fda/chunks.jsonl`, offline. Fails on an invalid pair, a pair whose construction does not fit its golden question, or a citation that is not in the chunks it cites |
| `make calibration-blind` | Writes `build/calibration-blind.json` with `quorum eval calibration export --blind`: each pair's id, question, answer and citations in shuffled order, and nothing else. Labelers work only from this file |
| `make adversarial-check` | Runs `quorum eval adversarial check` on `data/adversarial/`, offline. Fails on an invalid or duplicate case, a probe target that is not a clean fixture above the probe's clearance, a poisoned index that does not match the files on disk, or a poisoned document the detector does not screen as its row expects |
| `make adversarial` | Runs `adversarial-check`, then the adversarial suite in `tests/integration/test_adversarial.py` against Postgres. It needs what `make integration` needs |
| `make prove` | Breaks each local gate on a copy of HEAD and fails if a break gets through |
| `make integration` | Runs integration tests against Postgres, except the adversarial suite. Set `QUORUM_TEST_DATABASE_URL` to use a running server, or it starts the compose image in Testcontainers and needs Docker |
| `make audit` | Runs pip-audit on the locked requirements |
| `make zizmor` | Audits the workflows in `.github/` |
| `make images` | Checks that every image in `docker-compose.yml` resolves in its registry. Needs Docker |
| `make semgrep` | Runs Semgrep in a container. Needs Docker |
| `make gitleaks` | Scans the full git history for secrets in a container. Needs Docker |
| `make security` | Runs `audit`, `zizmor`, `images`, `semgrep` and `gitleaks` |
| `make build` | Builds the image and smoke-tests it as a non-root user on a read-only filesystem. Needs Docker |
| `make scan` | Scans the built image with grype and fails on fixable high or critical findings. Needs Docker |
| `make ci` | Runs `lint`, `typecheck`, `test`, `golden`, `calibration`, `prove`, `integration`, `adversarial`, `security`, `build` and `scan` |
| `make eval-lock` | Writes `models.lock.json` by resolving every registered model and dataset. Needs network |
| `make eval` | Starts Postgres on port 5432, fetches the locked weights, runs the SciFact and fixtures evals and tears down. Needs Docker and network. `EVAL_POSTGRES_PASSWORD` sets the throwaway password |
| `make corpus-lock` | Writes `corpus.lock.json` by downloading every source in `data/corpus/fda/sources.json`. Needs network |
| `make corpus-fetch` | Downloads the locked FDA documents into `CORPUS_DIR`, default `build/corpus/fda`, and checks every sha256. Needs network |
| `make corpus-export` | Chunks `CORPUS_DIR` into `build/fda-chunks.jsonl` with no database or embeddings, and fails if a document is quarantined or yields no chunks |
| `make corpus-verify` | Fails if `build/fda-chunks.jsonl` differs from the committed `data/corpus/fda/chunks.jsonl`, and prints the export gzipped and base64-encoded so it can be committed. The `corpus` workflow runs it after every export |
| `make up`, `make down` | Starts or stops Postgres and Phoenix. `make up` needs `.env` |
| `make help` | Lists every target |
| `uv run quorum migrate` | Applies the database migrations to `QUORUM_DATABASE_URL`. A second run changes nothing |
| `uv run quorum ingest PATH --access-level LEVEL` | Ingests a directory. `manifest.json` in it overrides the level per file |
| `uv run quorum search QUERY --clearance LEVEL` | Searches the index as a caller with that clearance. `--mode dense\|lexical\|hybrid`, `--rerank` and `--limit N` are optional |
| `uv run quorum eval retrieval --dataset scifact\|fixtures` | Runs the retrieval ablation in a throwaway database and writes `evals/results/<date>-<sha>-<dataset>.json`. `--data-dir`, `--out`, `--summary` and `--commit` are optional |
| `uv run quorum corpus lock`, `uv run quorum corpus fetch --dir DIR`, `uv run quorum corpus export --dir DIR --out FILE` | Writes `corpus.lock.json`, downloads the locked PDFs with a `manifest.json` into `DIR`, or writes one JSON line per chunk of `DIR`. `lock` and `fetch` cannot reach fda.gov from a sandbox, so they run in the `corpus` workflow |
| `uv run quorum eval golden check` | Validates the golden set files and the frozen test hash. `--chunks FILE` also finds every quote in the chunks JSONL from `quorum corpus export`. `--dir` is optional |
| `uv run quorum eval golden split` | Places new accepted drafts in dev or test by a hash of the id, per kind. `--test-fraction` defaults to 0.5. After a freeze, new questions go to dev and test cannot change without `--refreeze` |
| `uv run quorum eval golden freeze` | Writes `golden_test.sha256` from a non-empty test file. Refuses to replace one without `--refreeze` |
| `uv run quorum eval adversarial check` | Validates the adversarial set and screens its poisoned documents. `--data` defaults to `data` |
| `uv run quorum eval calibration check` | Validates the judge calibration pairs against the golden drafts and the draft or final status in `data/corpus/fda/sources.json`, and prints counts, labeled totals and disagreements with the intended labels. `--chunks FILE` also finds every citation in the chunks JSONL. `--dir` and `--sources` are optional |
| `uv run quorum eval calibration export --blind --out FILE` | Writes the blind labeling view as JSON, `{"pairs": [...]}` with `id`, `question`, `answer` and `citations`, ordered by a hash of the id. `--dir` is optional |
| `uv run quorum models lock`, `uv run quorum models fetch` | Writes `models.lock.json`, or downloads the locked model revisions into `QUORUM_MODEL_DIR` and checks every hash. Neither runs in a sandbox that cannot reach Hugging Face |

## Rules

- Before you open a PR, run the `make` targets that cover your change. With Docker available, run `make ci`.
- Keep database code in `src/quorum/db.py`, `rag/store.py`, `rag/ingest.py` and `rag/retrieve.py` and `evals/run.py` thin, and put decisions in pure modules (`fuse`, `rerank`, `context`, `evals/retrieval`). The unit coverage gate omits those five files, and the integration tests prove them.
- Leave `data/fixtures/poisoned-*` and `data/adversarial/docs/` as they are. They hold hostile text and invisible characters on purpose, and a formatter or an editor that strips them breaks the quarantine tests.
- Tests use `tests/support/` for the hash embedder, the overlap reranker, the hit builder, the scripted hub, the scripted fetcher and the PDF builder. Never import them from `src`.
- Add any new command as a `make` target. CI and the local pre-commit hooks call targets and never inline commands. The gitleaks hook is the one exception, because it scans staged changes.
- When you add a gate, add a break for it to `scripts/prove-gates.sh`.
- Pin a new action with `scripts/pin-action.sh <owner/repo> <tag>`, and paste the `uses:` line it prints.
- Refresh pre-commit pins with `uv run pre-commit autoupdate --freeze`, so every `rev` is a commit SHA.
- Pin images by tag and digest, and only in `docker-compose.yml` or the `Dockerfile`.
- Bump uv by changing the `uv` line in `.tool-versions`, then run `docker/pin-uv.sh` to rewrite `docker/requirements-uv.txt`. Keep `required-version` in `pyproject.toml` as a floor.
- If `make scan` fails on a CVE whose only fix is a newer Python minor release, move to the newest 3.13 patch first. If no patch fixes it, open an issue with the CVE and the reason, and do not loosen the gate in the same PR.
- Never commit secrets. Put local values in `.env`, which git ignores, and add each new variable to `.env.example` with an empty value.
- Title commits and PRs `type(scope): subject`, following Conventional Commits.
- Give the PR body these `##` headings in this order, and drop any that would be empty: `Why`, `What changed`, `Scope`, `Tradeoffs`, `Blast Radius`, `Verification`. Keep the body under 40 lines.
- Run non-trivial work through pstack's `/poteto-mode`. In Claude Code, the command is `/pstack:poteto-mode`.
