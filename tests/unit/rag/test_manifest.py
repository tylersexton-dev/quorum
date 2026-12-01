from pathlib import Path

import pytest

from quorum.rag.manifest import ManifestError, parse_manifest, read_manifest
from quorum.rag.types import AccessLevel


def test_manifest_maps_files_to_access_levels() -> None:
    parsed = parse_manifest('{"a.md": "public", "b/c.md": "restricted"}')

    assert parsed == {"a.md": AccessLevel.PUBLIC, "b/c.md": AccessLevel.RESTRICTED}


@pytest.mark.parametrize("text", ["[]", '{"a.md": "secret"}', '{"a.md": 1}', "nope"])
def test_a_malformed_manifest_is_refused(text: str) -> None:
    with pytest.raises(ManifestError):
        parse_manifest(text)


def test_a_missing_manifest_is_empty(tmp_path: Path) -> None:
    assert read_manifest(tmp_path, ["a.md"]) == {}


def test_a_manifest_naming_a_missing_file_is_refused(tmp_path: Path) -> None:
    (tmp_path / "manifest.json").write_text('{"gone.md": "public"}', encoding="utf-8")

    with pytest.raises(ManifestError, match=r"gone\.md"):
        read_manifest(tmp_path, ["a.md"])
