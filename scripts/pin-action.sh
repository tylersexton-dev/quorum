#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 2 ]; then
	printf 'usage: scripts/pin-action.sh <owner/repo[/path]> <tag>\n' >&2
	printf 'prints the uses: line for the commit the tag points at\n' >&2
	exit 64
fi

action="$1"
tag="$2"
repo="$(printf '%s' "$action" | cut -d/ -f1-2)"

refs="$(git ls-remote --tags "https://github.com/${repo}.git" "refs/tags/${tag}" "refs/tags/${tag}^{}")"
sha="$(printf '%s\n' "$refs" | awk '$2 ~ /\^\{\}$/ {print $1}')"
if [ -z "$sha" ]; then
	sha="$(printf '%s\n' "$refs" | awk 'NR==1 {print $1}')"
fi
if ! printf '%s' "$sha" | grep -Eq '^[0-9a-f]{40}$'; then
	printf 'no commit found for %s at tag %s\n' "$repo" "$tag" >&2
	exit 1
fi

printf '%s@%s # %s\n' "$action" "$sha" "$tag"
