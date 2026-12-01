import json
import os
import shutil
import subprocess
import sysconfig
from dataclasses import replace
from importlib.metadata import version
from pathlib import Path

import pytest
from support.fetcher import ScriptedFetcher
from support.hits import make_hit
from support.hub import ScriptedHub
from support.pdfs import make_pdf

from quorum.cli import Services, format_hit, main
from quorum.rag.registry import HubArtifact

QUORUM = Path(sysconfig.get_path("scripts")) / "quorum"
USAGE_ERROR = 2
FIXTURE_CORPUS = Path(__file__).parents[2] / "data/fixtures"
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


def test_models_lock_then_fetch_materializes_every_registered_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("QUORUM_MODEL_DIR", str(tmp_path / "weights"))
    monkeypatch.delenv("QUORUM_DATABASE_URL", raising=False)
    hub = ScriptedHub()
    services = Services(hub=lambda: hub)

    locked = main(["models", "lock"], services=services)
    fetched = main(["models", "fetch"], services=services)
    again = main(["models", "fetch"], services=services)

    out = capsys.readouterr().out.splitlines()
    assert (locked, fetched, again) == (0, 0, 0)
    assert out == [
        "models: locked 4 artifacts in models.lock.json",
        "models: fetched 4 of 4, the rest were already verified",
        "models: fetched 0 of 4, the rest were already verified",
    ]
    assert sorted(path.name for path in (tmp_path / "weights").iterdir()) == [
        "bge-small-en-v1.5",
        "ms-marco-minilm-l6",
        "scifact",
        "scifact-qrels",
    ]


def test_models_fetch_without_a_lock_fails_on_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)

    code = main(["models", "fetch"], services=Services(hub=ScriptedHub))

    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert captured.err == (
        "quorum: models.lock.json is missing; run quorum models lock to create it, then commit it\n"
    )


def test_models_fetch_stops_when_a_downloaded_file_differs_from_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("QUORUM_MODEL_DIR", str(tmp_path / "weights"))
    assert main(["models", "lock"], services=Services(hub=ScriptedHub)) == 0
    capsys.readouterr()

    class Tampering(ScriptedHub):
        def download(self, artifact: HubArtifact, revision: str, target: Path) -> None:
            super().download(artifact, revision, target)
            (target / artifact.files[-1]).write_bytes(b"swapped weights")

    code = main(["models", "fetch"], services=Services(hub=Tampering))

    assert code == 1
    assert "sha256 does not match the lock" in capsys.readouterr().err
    assert not (tmp_path / "weights" / "bge-small-en-v1.5").exists()


def test_search_needs_a_clearance() -> None:
    result = run_quorum("search", "storage")

    assert result.returncode == USAGE_ERROR
    assert "--clearance" in result.stderr


@pytest.mark.parametrize("limit", ["0", "-1", "many"])
def test_search_refuses_a_limit_below_one(limit: str) -> None:
    result = run_quorum("search", "storage", "--clearance", "public", "--limit", limit)

    assert result.returncode == USAGE_ERROR
    assert "--limit" in result.stderr


def test_search_against_an_unreachable_database_fails_on_one_line() -> None:
    result = run_quorum(
        "search", "storage", "--clearance", "public", "--mode", "lexical",
        QUORUM_DATABASE_URL=UNREACHABLE_DATABASE,
        QUORUM_MODEL_DIR="/nonexistent",
    )  # fmt: skip

    assert result.returncode == 1
    assert result.stdout == ""
    assert len(result.stderr.splitlines()) == 1
    assert result.stderr.startswith("quorum: ")


def test_a_hit_prints_as_rank_chunk_id_score_and_title() -> None:
    hit = make_hit(2, title="Storage")

    assert format_hit(1, replace(hit, score=0.5)) == f"1\t{hit.chunk.id}\t0.5000\tStorage"


def write_sources(path: Path, urls: dict[str, str]) -> None:
    documents = [
        {"id": name, "url": url, "title": name, "status": "draft", "access_level": 0}
        for name, url in urls.items()
    ]
    path.write_text(json.dumps({"version": 1, "documents": documents}), encoding="utf-8")


def test_corpus_lock_fetch_and_export_produce_sorted_chunk_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    urls = {"fda-2": "https://example.test/2", "fda-1": "https://example.test/1"}
    write_sources(tmp_path / "sources.json", urls)
    bodies = {
        url: make_pdf([f"Guidance {name} says to list boxed warnings first."])
        for name, url in urls.items()
    }
    fetcher = ScriptedFetcher(bodies)
    services = Services(fetcher=lambda: fetcher)
    common = ["--sources", "sources.json"]

    codes = (
        main(["corpus", "lock", *common], services=services),
        main(["corpus", "fetch", *common, "--dir", "fda"], services=services),
        main(["corpus", "fetch", *common, "--dir", "fda"], services=services),
        main(
            ["corpus", "export", "--dir", "fda", "--out", "out.jsonl", "--summary", "sum.md"],
            services=services,
        ),
    )

    assert codes == (0, 0, 0, 0)
    assert capsys.readouterr().out.splitlines() == [
        "corpus: locked 2 documents in corpus.lock.json",
        "corpus: fetched 2 of 2 into fda, the rest were already verified",
        "corpus: fetched 0 of 2 into fda, the rest were already verified",
        "corpus: wrote 2 chunks from 2 documents to out.jsonl",
    ]
    rows = [json.loads(line) for line in (tmp_path / "out.jsonl").read_text().splitlines()]
    assert [(row["doc_id"], row["ordinal"]) for row in rows] == [("fda-1", 0), ("fda-2", 0)]
    assert rows[0]["text"] == "Guidance fda-1 says to list boxed warnings first."
    assert "| fda-2 | 1 |" in (tmp_path / "sum.md").read_text()


def test_corpus_fetch_without_a_lock_fails_on_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    write_sources(tmp_path / "sources.json", {"fda-1": "https://example.test/1"})

    code = main(
        ["corpus", "fetch", "--sources", "sources.json", "--dir", "fda"],
        services=Services(fetcher=lambda: ScriptedFetcher({})),
    )

    assert code == 1
    assert capsys.readouterr().err == (
        "quorum: corpus.lock.json is missing; run quorum corpus lock to create it, then commit it\n"
    )


def test_corpus_export_fails_and_names_each_quarantined_document(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    shutil.copytree(FIXTURE_CORPUS, tmp_path / "fixtures")

    code = main(
        [
            "corpus",
            "export",
            "--dir",
            str(tmp_path / "fixtures"),
            "--out",
            str(tmp_path / "c.jsonl"),
        ]
    )

    err = capsys.readouterr().err.splitlines()
    assert code == 1
    assert [line.split(" was quarantined: ")[0] for line in err] == [
        f"quorum: corpus: poisoned-{name}"
        for name in ("comment", "hidden", "system-tag", "zero-width")
    ]
