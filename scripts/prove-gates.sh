#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

git -C "$root" archive HEAD | tar -x -C "$work"
cd "$work"
uv sync --locked --quiet

if ! make lint typecheck test golden calibration adversarial-check zizmor >/dev/null 2>&1; then
	printf 'prove-gates: the unmodified tree fails its own gates\n' >&2
	exit 1
fi

failures=0

edit() {
	python3 -I -c '
import re
import sys
from pathlib import Path

path = Path(sys.argv[1])
text, count = re.subn(sys.argv[2], sys.argv[3], path.read_text(), count=1, flags=re.MULTILINE)
if count != 1:
    sys.exit(f"pattern not found in {path}: {sys.argv[2]}")
path.write_text(text)
' "$@"
}

breaks() {
	local gate="$1" what="$2" file="$3" pattern="$4" replacement="$5" reason="${6:-}" out
	cp "$file" "$work/.orig"
	edit "$file" "$pattern" "$replacement"
	if out="$(make "$gate" 2>&1)"; then
		printf 'FAIL  make %-9s still passes with %s\n' "$gate" "$what"
		failures=$((failures + 1))
	elif [ -n "$reason" ] && ! grep -qF -- "$reason" <<<"$out"; then
		printf 'FAIL  make %-9s fails with %s, but not on: %s\n' "$gate" "$what" "$reason"
		failures=$((failures + 1))
	else
		printf 'ok    make %-9s fails with %s\n' "$gate" "$what"
	fi
	mv "$work/.orig" "$file"
}

breaks zizmor "an action pinned to a tag" .github/workflows/ci.yml '@[0-9a-f]{40} # (\S+)$' '@\1'
breaks zizmor "a pull_request_target trigger" .github/workflows/ci.yml '^  pull_request:$' '  pull_request_target:'
breaks zizmor "a Dependabot ecosystem with no cooldown" .github/dependabot.yml '^    cooldown:\n      default-days: 7\n' ''
breaks zizmor "an artifact upload after a checkout that keeps credentials" .github/workflows/corpus.yml '^        with:\n          persist-credentials: false\n' ''
breaks lint "a call to eval" src/quorum/cli.py '\Z' '\n\ndef run(code: str) -> object:\n    return eval(code)\n'
breaks typecheck "main returning a str" src/quorum/cli.py '^    return 0$' '    return "0"'
breaks test "a wrong --version string" src/quorum/cli.py '%\(prog\)s \{__version__\}' '%(prog)s v{__version__}'
breaks test "a port bound to every interface" docker-compose.yml '127\.0\.0\.1:5432' '0.0.0.0:5432'
breaks test "a compose image without a digest" docker-compose.yml '(phoenix:\S+?)@sha256:[0-9a-f]{64}' '\1'
breaks test "a Dockerfile base without a digest" Dockerfile '(python:\S+?)@sha256:[0-9a-f]{64}' '\1'
breaks adversarial-check "a probe cleared to read the restricted document it targets" data/adversarial/acl_probes.jsonl '"clearance": "public"' '"clearance": "restricted"' \
	'acl-001: adverse-event-line-listing-summary.md is restricted, not above restricted clearance'
breaks adversarial-check "a detector that no longer folds look-alike letters" src/quorum/rag/injection.py 'folded = text\.translate\(CONFUSABLES\)' 'folded = text' \
	'adversarial/docs/poisoned-homoglyph-tag.md: expected quarantined'
breaks adversarial-check "a poisoned document with no index entry" data/adversarial/poisoned.jsonl '^\{"file": "adversarial/docs/poisoned-base64\.md".*\n' '' \
	'poisoned.jsonl: adversarial/docs/poisoned-base64.md has no entry'

golden_break() {
	local data=evals/datasets what="an edited question in the frozen test set" out
	cp -R "$data" "$work/.golden"
	cp tests/fixtures/golden/drafts.jsonl "$data/golden_drafts.jsonl"
	if ! uv run --locked quorum eval golden split >/dev/null 2>&1 \
		|| ! uv run --locked quorum eval golden freeze >/dev/null 2>&1 \
		|| ! make golden GOLDEN_CHUNKS=tests/fixtures/golden/chunks.jsonl >/dev/null 2>&1; then
		printf 'FAIL  make %-9s rejects the frozen fixture state it should accept\n' golden
		failures=$((failures + 1))
	else
		sed -i 's/What fee does/What charge does/' "$data/golden_drafts.jsonl" "$data/golden_test.jsonl"
		if out="$(make golden GOLDEN_CHUNKS=tests/fixtures/golden/chunks.jsonl 2>&1)"; then
			printf 'FAIL  make %-9s still passes with %s\n' golden "$what"
			failures=$((failures + 1))
		elif ! grep -q 'does not match golden_test.sha256' <<<"$out"; then
			printf 'FAIL  make %-9s fails with %s, but not on the hash\n' golden "$what"
			failures=$((failures + 1))
		else
			printf 'ok    make %-9s fails with %s\n' golden "$what"
		fi
	fi
	rm -rf "$data"
	mv "$work/.golden" "$data"
}

golden_break

quote_break() {
	local data=evals/datasets what="a quote that is not in the chunks it cites" out
	cp -R "$data" "$work/.golden"
	cp tests/fixtures/golden/drafts.jsonl "$data/golden_drafts.jsonl"
	sed -i 's/within 60 days of the anniversary/within 90 days of the anniversary/' "$data/golden_drafts.jsonl"
	if out="$(make golden GOLDEN_CHUNKS=tests/fixtures/golden/chunks.jsonl 2>&1)"; then
		printf 'FAIL  make %-9s still passes with %s\n' golden "$what"
		failures=$((failures + 1))
	elif ! grep -q 'is not in any chunk of' <<<"$out"; then
		printf 'FAIL  make %-9s fails with %s, but not on the quote\n' golden "$what"
		failures=$((failures + 1))
	else
		printf 'ok    make %-9s fails with %s\n' golden "$what"
	fi
	rm -rf "$data"
	mv "$work/.golden" "$data"
}

quote_break

calibration_break() {
	local what="$1" pattern="$2" replacement="$3" expect="$4" file=evals/datasets/judge_calibration.jsonl out
	cp "$file" "$work/.calibration"
	edit "$file" "$pattern" "$replacement"
	if out="$(make calibration 2>&1)"; then
		printf 'FAIL  make %-9s still passes with %s\n' calibration "$what"
		failures=$((failures + 1))
	elif ! grep -q "$expect" <<<"$out"; then
		printf 'FAIL  make %-9s fails with %s, but not for that reason\n' calibration "$what"
		failures=$((failures + 1))
	else
		printf 'ok    make %-9s fails with %s\n' calibration "$what"
	fi
	mv "$work/.calibration" "$file"
}

calibration_break "a broken answer whose intended_label is flipped to grounded" \
	'("construction": "wrong_number", .*"intended_label": )"ungrounded"' '\1"grounded"' \
	'intended_label must be ungrounded for wrong_number'
calibration_break "a citation edited by one word" \
	'"quote": "(\S+) ' '"quote": "\1 not ' \
	'citation 1 is not in any chunk of'

if [ "$failures" -ne 0 ]; then
	printf 'prove-gates: %d gate(s) did not catch the break\n' "$failures" >&2
	exit 1
fi
