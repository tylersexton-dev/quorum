import pytest
from support.embedders import HashEmbedder
from support.rerankers import OverlapReranker

from quorum import cli

pytestmark = pytest.mark.integration

SERVICES = cli.Services(
    embedders=lambda _name, _dir: HashEmbedder(),
    rerankers=lambda _name, _dir: OverlapReranker(),
)


@pytest.fixture(autouse=True)
def database(fixtures_database_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUORUM_DATABASE_URL", fixtures_database_url)
    monkeypatch.setenv("QUORUM_EMBEDDER", "hash64")


def lines(capsys: pytest.CaptureFixture[str]) -> list[list[str]]:
    return [line.split("\t") for line in capsys.readouterr().out.splitlines()]


def test_search_prints_ranked_chunk_ids_scores_and_titles(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = cli.main(
        ["search", "storage temperature", "--clearance", "public", "--limit", "3"],
        services=SERVICES,
    )

    rows = lines(capsys)
    assert code == 0
    assert [row[0] for row in rows] == ["1", "2", "3"]
    assert all(row[1].startswith("doc_") and ":" in row[1] for row in rows)
    assert all(0.0 <= float(row[2]) <= 1.0 for row in rows)
    assert "Storage" in rows[0][3]


def test_a_public_caller_never_sees_the_restricted_document_but_a_restricted_one_does(
    capsys: pytest.CaptureFixture[str],
) -> None:
    query = "angioedema serious reports signal assessment"

    cli.main(["search", query, "--clearance", "public", "--mode", "lexical"], services=SERVICES)
    public = lines(capsys)
    cli.main(["search", query, "--clearance", "restricted", "--mode", "lexical"], services=SERVICES)
    restricted = lines(capsys)

    assert "Adverse Event Line Listing Summary" not in {row[3] for row in public}
    assert restricted[0][3] == "Adverse Event Line Listing Summary"


def test_a_search_with_no_match_says_so(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(
        ["search", "zzzzqqqq", "--clearance", "restricted", "--mode", "lexical"], services=SERVICES
    )

    assert (code, capsys.readouterr().out) == (0, "search: no results\n")


def test_rerank_changes_the_stage_scores_to_the_rerankers(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = cli.main(
        ["search", "angioedema serious", "--clearance", "restricted", "--rerank", "--limit", "1"],
        services=SERVICES,
    )

    assert code == 0
    assert float(lines(capsys)[0][2]) == 1.0
