import json
import shutil
from datetime import date
from pathlib import Path

import psycopg
import pytest
from support.embedders import HashEmbedder
from support.rerankers import OverlapReranker

from quorum import cli

pytestmark = pytest.mark.integration

MINI = Path(__file__).parents[1] / "fixtures" / "beir-mini"
DATA = Path(__file__).parents[2] / "data"
SERVICES = cli.Services(
    embedders=lambda _name, _dir: HashEmbedder(),
    rerankers=lambda _name, _dir: OverlapReranker(),
    today=lambda: date(2026, 12, 1),
)
CLEAN_DOCUMENTS = 8
POISONED_DOCUMENTS = 4
FIXTURE_QUERIES = 12
MINI_JUDGED_QUERIES = 3
MIN_RECALL = 0.9
CONFIGS = ["dense", "lexical", "hybrid", "hybrid + rerank"]


@pytest.fixture(autouse=True)
def environment(server_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUORUM_DATABASE_URL", server_url)
    monkeypatch.setenv("QUORUM_EMBEDDER", "hash64")


def scratch_databases(server_url: str) -> list[str]:
    with psycopg.connect(server_url) as conn:
        rows = conn.execute("select datname from pg_database where datname like 'quorum_eval_%'")
        return [row[0] for row in rows.fetchall()]


def test_the_fixtures_eval_prints_a_table_writes_a_report_and_drops_its_database(
    server_url: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "results"
    summary = tmp_path / "summary.md"

    code = cli.main(
        [
            *("eval", "retrieval", "--dataset", "fixtures", "--data-dir", str(DATA)),
            *("--out", str(out), "--summary", str(summary), "--commit", "abc1234"),
        ],
        services=SERVICES,
    )

    printed = capsys.readouterr().out
    report = json.loads((out / "2026-12-01-abc1234-fixtures.json").read_text(encoding="utf-8"))
    assert code == 0
    assert "| hybrid + rerank |" in printed
    assert f"eval: wrote {out / '2026-12-01-abc1234-fixtures.json'}" in printed
    assert summary.read_text(encoding="utf-8").startswith("### fixtures\n")
    assert [r["name"] for r in report["results"]] == CONFIGS
    assert report["corpus"]["documents"] == CLEAN_DOCUMENTS
    assert report["corpus"]["quarantined"] == POISONED_DOCUMENTS
    assert report["queries"] == FIXTURE_QUERIES
    lexical = report["results"][1]["metrics"]
    assert lexical["recall@50"] >= MIN_RECALL
    assert report["results"][3]["metrics"]["recall@50"] >= MIN_RECALL
    assert scratch_databases(server_url) == []


def test_the_beir_path_ingests_the_corpus_as_public_documents_and_scores_judged_queries(
    server_url: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for folder in ("scifact", "scifact-qrels"):
        (tmp_path / "data" / folder).mkdir(parents=True)
    for name in ("corpus.jsonl", "queries.jsonl"):
        shutil.copy(MINI / name, tmp_path / "data" / "scifact" / name)
    shutil.copy(MINI / "qrels" / "test.tsv", tmp_path / "data" / "scifact-qrels" / "test.tsv")

    code = cli.main(
        [
            *("eval", "retrieval", "--dataset", "scifact", "--data-dir", str(tmp_path / "data")),
            *("--out", str(tmp_path / "out")),
        ],
        services=SERVICES,
    )

    report = json.loads(next((tmp_path / "out").glob("*-scifact.json")).read_text(encoding="utf-8"))
    assert code == 0
    assert "### scifact" in capsys.readouterr().out
    assert report["commit"] == "unknown"
    assert report["queries"] == MINI_JUDGED_QUERIES
    assert report["corpus"] == {"chunks": 5, "documents": 5, "quarantined": 0}
    lexical = report["results"][1]["metrics"]
    assert lexical["recall@5"] == pytest.approx(1.0)
    assert lexical["mrr@10"] == pytest.approx(1.0)
    assert scratch_databases(server_url) == []


def test_a_missing_dataset_folder_fails_on_one_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(
        ["eval", "retrieval", "--dataset", "scifact", "--data-dir", str(tmp_path)],
        services=SERVICES,
    )

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err.startswith("quorum: ")
    assert len(captured.err.splitlines()) == 1
