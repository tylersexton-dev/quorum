import subprocess
import sysconfig
from importlib.metadata import version
from pathlib import Path

QUORUM = Path(sysconfig.get_path("scripts")) / "quorum"


def run_quorum(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([QUORUM, *args], capture_output=True, text=True, check=False)


def test_version_prints_the_installed_distribution_version() -> None:
    result = run_quorum("--version")

    assert result.returncode == 0
    assert result.stdout == f"quorum {version('quorum')}\n"


def test_no_arguments_prints_usage() -> None:
    result = run_quorum()

    assert result.returncode == 0
    assert result.stdout.startswith("usage: quorum ")
