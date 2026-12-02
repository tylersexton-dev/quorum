.DEFAULT_GOAL := help
SHELL := bash
.SHELLFLAGS := -euo pipefail -c
MAKEFLAGS += --no-builtin-rules

RUN := uv run --locked
ZIZMOR_FLAGS ?= --offline
EVAL_RESULTS ?= evals/results
EVAL_SUMMARY ?= build/eval-summary.md
EVAL_PROJECT := quorum-eval
CORPUS_DIR ?= build/corpus/fda
CORPUS_CHUNKS ?= build/fda-chunks.jsonl
CORPUS_SUMMARY ?= build/corpus-summary.md
CORPUS_COMMITTED := data/corpus/fda/chunks.jsonl
GOLDEN_CHUNKS ?= $(CORPUS_COMMITTED)

.PHONY: help setup lint format typecheck test golden calibration calibration-blind adversarial-check adversarial integration audit zizmor images semgrep gitleaks security build scan prove ci up down eval eval-lock corpus-lock corpus-fetch corpus-export corpus-verify

help: ## List the targets
	@awk -F ':.*## ' '/^[a-z-]+:.*## / {printf "%-14s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

setup: ## Install the locked toolchain and the git hooks
	uv sync --locked
	$(RUN) pre-commit install

lint: ## Check lint rules and formatting
	$(RUN) ruff check
	$(RUN) ruff format --check

format: ## Fix lint findings and format the code
	$(RUN) ruff check --fix
	$(RUN) ruff format

typecheck: ## Type-check src and tests with mypy in strict mode
	$(RUN) mypy

test: ## Run the unit tests with coverage
	$(RUN) pytest --cov

golden: ## Check the golden set files, the frozen test hash and every quote against the committed chunks, offline
	$(RUN) quorum eval golden check --chunks $(GOLDEN_CHUNKS)

calibration: ## Check the judge calibration pairs against the golden set and every citation against the committed chunks, offline
	$(RUN) quorum eval calibration check --chunks $(GOLDEN_CHUNKS)

calibration-blind: ## Write build/calibration-blind.json, the only view a labeler sees: question, answer and citations
	@mkdir -p build
	$(RUN) quorum eval calibration export --blind --out build/calibration-blind.json


adversarial-check: ## Check the adversarial set offline: parse every case, check probe targets, screen poisoned documents
	$(RUN) quorum eval adversarial check

adversarial: adversarial-check ## Run the adversarial check, then the ACL, poisoning and injection suite against Postgres
	$(RUN) pytest -m adversarial

integration: ## Run the integration tests against real containers, except the adversarial suite
	$(RUN) pytest -m "integration and not adversarial"

audit: ## Audit the locked dependencies for known vulnerabilities
	@mkdir -p build
	uv export --frozen --quiet --no-emit-project --output-file build/requirements.txt
	$(RUN) pip-audit --strict --require-hashes --disable-pip --progress-spinner off \
		--requirement build/requirements.txt

zizmor: ## Audit the GitHub workflows and Dependabot config with zizmor
	$(RUN) zizmor $(ZIZMOR_FLAGS) .github/

images: ## Check that every image pinned in docker-compose.yml resolves in its registry
	docker compose --profile tools config --images | sort -u | xargs -n1 docker buildx imagetools inspect --raw >/dev/null

semgrep: ## Scan the code with semgrep and write build/semgrep.sarif
	@mkdir -p build
	docker compose --profile tools run --rm semgrep

gitleaks: ## Scan the full git history for secrets
	docker compose --profile tools run --rm gitleaks

security: audit zizmor images semgrep gitleaks ## Run every security scan

HARDENED := --read-only --cap-drop ALL --security-opt no-new-privileges

build: ## Build quorum:ci and smoke-test it read-only, without capabilities, as non-root
	docker build -t quorum:ci .
	docker run --rm $(HARDENED) quorum:ci --version
	docker run --rm $(HARDENED) --entrypoint id quorum:ci -u | grep -vx 0

scan: ## Scan quorum:ci with grype and fail on fixable high or critical findings
	@mkdir -p build
	docker save quorum:ci --output build/quorum.tar
	docker compose --profile tools run --rm grype

prove: ## Break each local gate on a copy of HEAD and fail if any break gets through
	scripts/prove-gates.sh

ci: lint typecheck test golden calibration prove integration adversarial security build scan ## Run every check that CI runs

up: ## Start postgres and phoenix
	@test -f .env || { echo 'make up: .env is missing. Copy .env.example to .env and set POSTGRES_PASSWORD.' >&2; exit 1; }
	docker compose up --detach --wait

down: ## Stop postgres and phoenix
	docker compose down

eval-lock: ## Resolve the model and dataset revisions and write models.lock.json. Needs network
	$(RUN) quorum models lock

eval: ## Run the retrieval eval on SciFact and the fixtures with the real models. Needs Docker, network and port 5432
	@mkdir -p build $(EVAL_RESULTS)
	@rm -f $(EVAL_SUMMARY)
	export POSTGRES_PASSWORD="$${EVAL_POSTGRES_PASSWORD:-$$(openssl rand -hex 16)}"; \
	export QUORUM_DATABASE_URL="postgresql://postgres:$$POSTGRES_PASSWORD@127.0.0.1:5432/postgres"; \
	commit="$$(git rev-parse --short=7 HEAD)"; \
	trap 'docker compose --project-name $(EVAL_PROJECT) down --volumes' EXIT; \
	docker compose --project-name $(EVAL_PROJECT) up --detach --wait postgres; \
	$(RUN) quorum models fetch; \
	for dataset in scifact fixtures; do \
		$(RUN) quorum eval retrieval --dataset "$$dataset" --out $(EVAL_RESULTS) \
			--summary $(EVAL_SUMMARY) --commit "$$commit"; \
	done

corpus-lock: ## Download every FDA source and write corpus.lock.json. Needs network
	$(RUN) quorum corpus lock

corpus-fetch: ## Download the locked FDA documents into CORPUS_DIR and check every sha256. Needs network
	$(RUN) quorum corpus fetch --dir $(CORPUS_DIR)

corpus-export: ## Chunk CORPUS_DIR into build/fda-chunks.jsonl with no database or embeddings
	@mkdir -p build
	@rm -f $(CORPUS_SUMMARY)
	$(RUN) quorum corpus export --dir $(CORPUS_DIR) --out $(CORPUS_CHUNKS) --summary $(CORPUS_SUMMARY)

corpus-verify: ## Fail if the fresh export differs from data/corpus/fda/chunks.jsonl, and print the export gzipped and base64-encoded to commit
	@if cmp -s $(CORPUS_CHUNKS) $(CORPUS_COMMITTED); then \
		echo "corpus-verify: $(CORPUS_COMMITTED) matches the fresh export"; \
	else \
		echo "corpus-verify: $(CORPUS_COMMITTED) is missing or differs from the fresh export" >&2; \
		echo "Decode the block below with: base64 -d | gunzip > $(CORPUS_COMMITTED)" >&2; \
		echo "----- BEGIN CHUNKS ($$(sha256sum < $(CORPUS_CHUNKS) | cut -c1-64)) -----"; \
		gzip -9 --no-name --stdout $(CORPUS_CHUNKS) | base64 --wrap=76; \
		echo "----- END CHUNKS -----"; \
		exit 1; \
	fi
