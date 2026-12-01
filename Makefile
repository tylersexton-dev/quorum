.DEFAULT_GOAL := help
SHELL := bash
.SHELLFLAGS := -euo pipefail -c
MAKEFLAGS += --no-builtin-rules

RUN := uv run --locked

.PHONY: help lint format typecheck test audit

help: ## List the targets
	@awk -F ':.*## ' '/^[a-z-]+:.*## / {printf "%-12s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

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

audit: ## Audit the locked dependencies for known vulnerabilities
	@mkdir -p build
	uv export --frozen --quiet --no-emit-project --output-file build/requirements.txt
	$(RUN) pip-audit --strict --require-hashes --disable-pip --progress-spinner off \
		--requirement build/requirements.txt
