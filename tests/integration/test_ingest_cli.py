from pathlib import Path

import pytest
from support.embedders import HashEmbedder
from support.fixtures import FIXTURES

from quorum import cli

pytestmark = pytest.mark.integration


def test_the_cli_ingests_the_fixtures_and_prints_one_summary_line(
    migrated_database_url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("QUORUM_DATABASE_URL", migrated_database_url)
    argv = ["ingest", str(FIXTURES), "--access-level", "restricted"]

    first = cli.main(argv, services=cli.Services(embedders=lambda _name, _dir: HashEmbedder()))
    first_out = capsys.readouterr().out
    second = cli.main(argv, services=cli.Services(embedders=lambda _name, _dir: HashEmbedder()))
    second_out = capsys.readouterr().out

    assert (first, first_out) == (0, "ingest: ingested 8, skipped 0, quarantined 4\n")
    assert (second, second_out) == (0, "ingest: ingested 0, skipped 12, quarantined 0\n")


def test_the_cli_reports_a_missing_directory_on_one_line(
    migrated_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("QUORUM_DATABASE_URL", migrated_database_url)

    code = cli.main(
        ["ingest", str(tmp_path / "nope"), "--access-level", "public"],
        services=cli.Services(embedders=lambda _name, _dir: HashEmbedder()),
    )

    assert code == 1
    assert capsys.readouterr().err == f"quorum: {tmp_path / 'nope'} is not a directory\n"
