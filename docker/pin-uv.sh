#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
version="$(sed -n 's/^required-version = "==\(.*\)"$/\1/p' pyproject.toml)"
if [ -z "$version" ]; then
	printf 'no required-version = "==X.Y.Z" under [tool.uv] in pyproject.toml\n' >&2
	exit 1
fi

curl -fsSL "https://pypi.org/pypi/uv/${version}/json" | python3 -I -c '
import json
import sys

release = json.load(sys.stdin)
version = release["info"]["version"]
hashes = sorted(
    f["digests"]["sha256"]
    for f in release["urls"]
    if f["packagetype"] == "bdist_wheel" and "linux" in f["filename"]
)
print(" \\\n".join([f"uv=={version}", *(f"    --hash=sha256:{h}" for h in hashes)]))
' >docker/requirements-uv.txt
