import os
import subprocess
import sysconfig
from importlib.metadata import version
from pathlib import Path

QUORUM = Path(sysconfig.get_path("scripts")) / "quorum"
UNREACHABLE_DATABASE = "postgresql://postgres@127.0.0.1:1/none"


def run_quorum(*args: str, **env: str) -> subprocess.CompletedProcess[str]:
    clean = {key: value for key, value in os.environ.items() if not key.startswith("QUORUM_")}
    return subprocess.run(
        [QUORUM, *args], capture_output=True, text=True, check=False, env={**clean, **env}
    )


def test_version_prints_the_installed_distribution_version() -> None:
    result = run_quorum("--version")

    assert result.returncode == 0
    assert result.stdout == f"quorum {version('quorum')}\n"


def test_no_arguments_prints_usage() -> None:
    result = run_quorum()

    assert result.returncode == 0
    assert result.stdout.startswith("usage: quorum ")


def test_migrate_without_a_database_url_fails_on_one_line() -> None:
    result = run_quorum("migrate")

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == "quorum: invalid or missing settings: QUORUM_DATABASE_URL\n"


def test_migrate_against_an_unreachable_database_fails_on_one_line_without_a_traceback() -> None:
    result = run_quorum("migrate", QUORUM_DATABASE_URL=UNREACHABLE_DATABASE)

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr.startswith("quorum: ")
    assert len(result.stderr.splitlines()) == 1
    assert "Traceback" not in result.stderr
