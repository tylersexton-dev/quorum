import hashlib
import json
import shutil
from pathlib import Path

import httpx
import pytest
from support.fetcher import ScriptedFetcher
from support.pdfs import make_pdf

from quorum.rag import corpus
from quorum.rag.chunk import ChunkPolicy
from quorum.rag.corpus import (
    USER_AGENT,
    CorpusError,
    CorpusLock,
    CorpusUnreachableError,
    HttpFetcher,
    Sources,
    build_corpus_lock,
    export_chunks,
    fetch_corpus,
    read_corpus_lock,
    read_sources,
    write_jsonl,
)
from quorum.rag.injection import HeuristicDetector
from quorum.rag.manifest import parse_manifest
from quorum.rag.models_lock import IntegrityError, LockError, write_lock
from quorum.rag.types import AccessLevel

COMMITTED_SOURCES = Path(__file__).parents[3] / "data/corpus/fda/sources.json"
FIXTURES = Path(__file__).parents[3] / "data/fixtures"
POLICY = ChunkPolicy(512, 64)
FDA_NUMBERS = {
    "70768", "71836", "71866", "72139", "72142", "73593",
    "76269", "85520", "86734", "88674", "116594", "188793",
}  # fmt: skip
POISONED = ["poisoned-comment", "poisoned-hidden", "poisoned-system-tag", "poisoned-zero-width"]
DETECTOR = HeuristicDetector()
ALPHA = make_pdf(["Boxed warning text goes first in the label."], "Alpha")
BETA = make_pdf(["Adverse reactions are listed by frequency."], "Beta")
BODIES = {"https://example.test/a": ALPHA, "https://example.test/b": BETA}


def sources(**urls: str) -> Sources:
    pairs = urls or {"fda-a": "https://example.test/a", "fda-b": "https://example.test/b"}
    return Sources.model_validate(
        {
            "version": 1,
            "documents": [
                {"id": name, "url": url, "title": name, "status": "final", "access_level": 0}
                for name, url in pairs.items()
            ],
        }
    )


def locked(tmp_path: Path) -> CorpusLock:
    scratch = tmp_path / "scratch"
    scratch.mkdir(exist_ok=True)
    return build_corpus_lock(sources(), ScriptedFetcher(BODIES), scratch)


def test_the_committed_sources_list_twelve_public_fda_guidances() -> None:
    committed = read_sources(COMMITTED_SOURCES)

    assert {source.id.removeprefix("fda-") for source in committed.documents} == FDA_NUMBERS
    assert {source.access_level for source in committed.documents} == {AccessLevel.PUBLIC}
    for source in committed.documents:
        number = source.id.removeprefix("fda-")
        assert source.url == f"https://www.fda.gov/media/{number}/download"


def test_a_source_listed_twice_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "sources.json"
    data = sources().model_dump(mode="json")
    data["documents"].append(data["documents"][0])
    path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(LockError, match="fda-a more than once"):
        read_sources(path)


@pytest.mark.parametrize(
    "entry",
    [
        {"id": "fda-a", "url": "http://example.test/a", "title": "t", "status": "final"},
        {"id": "Fda A", "url": "https://example.test/a", "title": "t", "status": "final"},
        {"id": "fda-a", "url": "https://example.test/a", "title": "t", "status": "withdrawn"},
    ],
)
def test_a_malformed_source_is_a_lock_error(tmp_path: Path, entry: dict[str, str]) -> None:
    path = tmp_path / "sources.json"
    document = {"access_level": 0, **entry}
    path.write_text(json.dumps({"version": 1, "documents": [document]}), encoding="utf-8")

    with pytest.raises(LockError, match="is not valid"):
        read_sources(path)


def test_a_missing_lock_says_how_to_make_one(tmp_path: Path) -> None:
    with pytest.raises(LockError, match="run quorum corpus lock"):
        read_corpus_lock(tmp_path / "corpus.lock.json")


def test_the_lock_records_each_url_hash_and_size_and_reads_back(tmp_path: Path) -> None:
    lock = locked(tmp_path)
    write_lock(tmp_path / "corpus.lock.json", lock)

    entry = lock.documents["fda-a"]
    assert (entry.url, entry.sha256, entry.bytes) == (
        "https://example.test/a",
        hashlib.sha256(ALPHA).hexdigest(),
        len(ALPHA),
    )
    assert read_corpus_lock(tmp_path / "corpus.lock.json") == lock
    assert list((tmp_path / "scratch").iterdir()) == []


def test_locking_a_url_that_returns_html_fails(tmp_path: Path) -> None:
    fetcher = ScriptedFetcher({**BODIES, "https://example.test/b": b"<html>Not found</html>"})

    with pytest.raises(LockError, match=r"fda-b: https://example\.test/b did not return a PDF"):
        build_corpus_lock(sources(), fetcher, tmp_path)


def test_fetch_downloads_each_document_and_writes_an_ingest_manifest(tmp_path: Path) -> None:
    fetcher = ScriptedFetcher(BODIES)

    fetched = fetch_corpus(sources(), locked(tmp_path), fetcher, tmp_path / "fda")

    assert fetched == ["fda-a", "fda-b"]
    assert (tmp_path / "fda/fda-a.pdf").read_bytes() == ALPHA
    manifest = parse_manifest((tmp_path / "fda/manifest.json").read_text(encoding="utf-8"))
    assert manifest == {"fda-a.pdf": AccessLevel.PUBLIC, "fda-b.pdf": AccessLevel.PUBLIC}
    assert sorted(path.name for path in (tmp_path / "fda").iterdir()) == [
        "fda-a.pdf",
        "fda-b.pdf",
        "manifest.json",
    ]


def test_fetching_twice_downloads_once(tmp_path: Path) -> None:
    lock = locked(tmp_path)
    fetcher = ScriptedFetcher(BODIES)

    fetch_corpus(sources(), lock, fetcher, tmp_path / "fda")
    second = fetch_corpus(sources(), lock, fetcher, tmp_path / "fda")

    assert second == []
    assert fetcher.downloads == ["https://example.test/a", "https://example.test/b"]


def test_fetch_replaces_a_local_file_that_no_longer_matches(tmp_path: Path) -> None:
    lock = locked(tmp_path)
    fetch_corpus(sources(), lock, ScriptedFetcher(BODIES), tmp_path / "fda")
    (tmp_path / "fda/fda-b.pdf").write_bytes(b"corrupted")

    fetched = fetch_corpus(sources(), lock, ScriptedFetcher(BODIES), tmp_path / "fda")

    assert fetched == ["fda-b"]
    assert (tmp_path / "fda/fda-b.pdf").read_bytes() == BETA


def test_fetch_refuses_a_changed_document_and_leaves_no_partial_file(tmp_path: Path) -> None:
    lock = locked(tmp_path)
    tampered = ScriptedFetcher({**BODIES, "https://example.test/b": make_pdf(["revised"])})
    (tmp_path / "fda").mkdir()
    (tmp_path / "fda/.fda-a.pdf.part").write_bytes(b"left by a crashed run")

    with pytest.raises(IntegrityError, match="fda-b: sha256 does not match"):
        fetch_corpus(sources(), lock, tampered, tmp_path / "fda")

    assert sorted(path.name for path in (tmp_path / "fda").iterdir()) == ["fda-a.pdf"]


@pytest.mark.parametrize(
    "changed",
    [
        {"fda-a": "https://example.test/a"},
        {"fda-a": "https://example.test/a", "fda-b": "https://example.test/b2"},
        {
            "fda-a": "https://example.test/a",
            "fda-b": "https://example.test/b",
            "fda-c": "https://example.test/c",
        },
    ],
)
def test_fetch_refuses_a_lock_that_no_longer_matches_the_sources(
    tmp_path: Path, changed: dict[str, str]
) -> None:
    fetcher = ScriptedFetcher(BODIES)

    with pytest.raises(LockError, match=r"does not match sources\.json .*run quorum corpus lock"):
        fetch_corpus(sources(**changed), locked(tmp_path), fetcher, tmp_path / "fda")

    assert fetcher.downloads == []


def http_fetcher(handler: httpx.MockTransport) -> HttpFetcher:
    return HttpFetcher(httpx.Client(transport=handler, headers={"User-Agent": USER_AGENT}))


def test_the_http_fetcher_streams_the_body_with_a_descriptive_user_agent(tmp_path: Path) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["User-Agent"])
        return httpx.Response(200, content=ALPHA)

    http_fetcher(httpx.MockTransport(handler)).download("https://example.test/a", tmp_path / "a")

    assert (tmp_path / "a").read_bytes() == ALPHA
    assert seen == [USER_AGENT]
    assert USER_AGENT.startswith("quorum/")


def test_the_default_http_fetcher_sends_the_user_agent_and_follows_redirects() -> None:
    client = HttpFetcher().client

    assert client.headers["User-Agent"] == USER_AGENT
    assert client.follow_redirects


def test_an_http_error_is_reported_as_unreachable(tmp_path: Path) -> None:
    transport = httpx.MockTransport(lambda _request: httpx.Response(403))

    with pytest.raises(CorpusUnreachableError, match=r"GET https://example\.test/a failed"):
        http_fetcher(transport).download("https://example.test/a", tmp_path / "a")


def test_a_body_over_the_size_limit_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(corpus, "MAX_FILE_BYTES", 10)
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, content=b"x" * 11))

    with pytest.raises(IntegrityError, match="over the 10 byte limit"):
        http_fetcher(transport).download("https://example.test/a", tmp_path / "a")


def test_export_names_rows_by_file_stem_and_sorts_by_document_then_ordinal(
    tmp_path: Path,
) -> None:
    words = " ".join(f"word{index}" for index in range(200))
    (tmp_path / "fda-b.pdf").write_bytes(make_pdf([words]))
    (tmp_path / "fda-a.pdf").write_bytes(ALPHA)

    export = export_chunks(tmp_path, DETECTOR, ChunkPolicy(64, 8))

    assert export.counts == {"fda-a": 1, "fda-b": len(export.rows) - 1}
    assert [(row.doc_id, row.ordinal) for row in export.rows] == [
        ("fda-a", 0),
        *[("fda-b", ordinal) for ordinal in range(export.counts["fda-b"])],
    ]
    assert export.rows[0].text == "Boxed warning text goes first in the label."
    assert export.rows[0].chunk_id.endswith(":0")
    assert export.problems == []


def test_export_reports_quarantined_documents(tmp_path: Path) -> None:
    shutil.copytree(FIXTURES, tmp_path / "fixtures")

    export = export_chunks(tmp_path / "fixtures", DETECTOR, POLICY)

    assert sorted(export.quarantined) == POISONED
    assert [problem.split(" was quarantined: ")[0] for problem in export.problems] == POISONED
    assert {row.doc_id for row in export.rows}.isdisjoint(export.quarantined)


def test_export_reports_a_document_without_text(tmp_path: Path) -> None:
    (tmp_path / "fda-a.pdf").write_bytes(ALPHA)
    (tmp_path / "fda-blank.pdf").write_bytes(make_pdf([]))

    export = export_chunks(tmp_path, DETECTOR, POLICY)

    assert export.problems == ["fda-blank produced no chunks"]
    assert "| fda-blank | 0 |" in export.markdown()
    assert export.markdown().endswith("| **Total** | 1 |\n")


def test_export_needs_a_folder_with_documents(tmp_path: Path) -> None:
    with pytest.raises(CorpusError, match="is not a directory"):
        export_chunks(tmp_path / "missing", DETECTOR, POLICY)
    with pytest.raises(CorpusError, match="has no documents"):
        export_chunks(tmp_path, DETECTOR, POLICY)


def test_the_jsonl_has_one_object_per_chunk_with_the_agreed_keys(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/fda-a.pdf").write_bytes(ALPHA)
    export = export_chunks(tmp_path / "docs", DETECTOR, POLICY)

    write_jsonl(tmp_path / "out/chunks.jsonl", export.rows)

    lines = (tmp_path / "out/chunks.jsonl").read_text(encoding="utf-8").splitlines()
    assert [list(json.loads(line)) for line in lines] == [
        ["doc_id", "chunk_id", "ordinal", "section_path", "text", "token_count"]
    ]
    assert sorted(path.name for path in (tmp_path / "out").iterdir()) == ["chunks.jsonl"]
