from collections.abc import Collection
from pathlib import Path
from typing import Literal

from pydantic import RootModel, ValidationError

from quorum.errors import QuorumError
from quorum.rag.types import AccessLevel

MANIFEST_NAME = "manifest.json"

type Manifest = dict[str, AccessLevel]


class ManifestError(QuorumError):
    pass


class ManifestFile(RootModel[dict[str, Literal["public", "internal", "restricted"]]]):
    pass


def parse_manifest(text: str) -> Manifest:
    try:
        parsed = ManifestFile.model_validate_json(text)
    except ValidationError as error:
        message = f"{MANIFEST_NAME} must map file paths to public, internal or restricted"
        raise ManifestError(message) from error
    return {path: AccessLevel[level.upper()] for path, level in parsed.root.items()}


def read_manifest(root: Path, files: Collection[str]) -> Manifest:
    path = root / MANIFEST_NAME
    if not path.is_file():
        return {}
    manifest = parse_manifest(path.read_text(encoding="utf-8"))
    unknown = sorted(set(manifest) - set(files))
    if unknown:
        message = f"{MANIFEST_NAME} lists files that are not there: {', '.join(unknown)}"
        raise ManifestError(message)
    return manifest
