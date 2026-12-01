#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
version="$(awk '$1 == "uv" {print $2}' .tool-versions)"
if [ -z "$version" ]; then
	printf 'no "uv X.Y.Z" line in .tool-versions\n' >&2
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
