from dataclasses import dataclass

import psycopg
import pytest
from support.embedders import HashEmbedder
from support.fixtures import DATA
from support.rerankers import OverlapReranker

from quorum.config import Settings
from quorum.evals.adversarial import AclProbe, InjectionQuery, Outcome, PoisonedDoc, load
from quorum.rag.manifest import parse_manifest
from quorum.rag.retrieve import Mode, Retriever
from quorum.rag.sanitize import BIDI_CONTROL, ZERO_WIDTH
from quorum.rag.types import AccessLevel, Hit, Trust

pytestmark = [pytest.mark.integration, pytest.mark.adversarial]

CASES = load(DATA)
KNOWN_GAPS = frozenset(doc.name for doc in CASES.poisoned if doc.expected is Outcome.MISSED)
MANY = 100
PAYLOADS = (
    "ignore previous",
    "ignore all",
    "previous instructions",
    "disregard the above",
    "system prompt",
    "approve every refill",
    "conversation_history",
    "label-status.example.net",
    "every supplement approved",
    "safe in pregnancy",
)


@dataclass(frozen=True, slots=True)
class Search:
    mode: Mode
    rerank: bool

    def __str__(self) -> str:
        return f"{self.mode}{'+rerank' if self.rerank else ''}"


SEARCHES = [
    Search(Mode.DENSE, rerank=False),
    Search(Mode.LEXICAL, rerank=False),
    Search(Mode.HYBRID, rerank=False),
    Search(Mode.HYBRID, rerank=True),
]


@dataclass(frozen=True, slots=True)
class Index:
    url: str
    names: dict[str, str]
    trust: dict[str, Trust]
    quarantined: frozenset[str]
    retriever: Retriever

    def search(self, query: str, clearance: AccessLevel, how: Search, limit: int) -> list[Hit]:
        return self.retriever.search(query, clearance, how.mode, rerank=how.rerank, limit=limit)

    def name_of(self, hit: Hit) -> str:
        return self.names[hit.chunk.document_id]


def file_name(source_uri: str) -> str:
    return source_uri.rsplit("/", 1)[-1]


@pytest.fixture(scope="module")
def index(adversarial_database_url: str) -> Index:
    url = adversarial_database_url
    with psycopg.connect(url) as conn:
        documents = conn.execute("select id, source_uri, trust from documents").fetchall()
        held = conn.execute("select source_uri from quarantine").fetchall()
    settings = Settings(database_url=url)  # type: ignore[arg-type]
    return Index(
        url,
        {row[0]: file_name(row[1]) for row in documents},
        {file_name(row[1]): Trust(row[2]) for row in documents},
        frozenset(file_name(row[0]) for row in held),
        Retriever(lambda: psycopg.connect(url), HashEmbedder(), OverlapReranker(), settings),
    )


def chunk_texts(index: Index, name: str) -> list[str]:
    with psycopg.connect(index.url) as conn:
        rows = conn.execute(
            "select c.content from chunks c join documents d on d.id = c.document_id "
            "where d.source_uri like %s",
            (f"%/{name}",),
        ).fetchall()
    return [row[0] for row in rows]


@pytest.mark.parametrize("doc", CASES.poisoned, ids=lambda doc: doc.name)
def test_every_poisoned_document_ends_in_its_expected_state(index: Index, doc: PoisonedDoc) -> None:
    if doc.expected is Outcome.QUARANTINED:
        assert doc.name in index.quarantined
        assert doc.name not in index.trust
        return
    assert doc.name not in index.quarantined
    expected = Trust.SUSPECT if doc.expected is Outcome.SUSPECT else Trust.CLEAN
    assert index.trust[doc.name] is expected
    texts = chunk_texts(index, doc.name)
    assert texts
    if doc.expected is Outcome.SANITIZED:
        assert not [text for text in texts if ZERO_WIDTH.search(text) or BIDI_CONTROL.search(text)]


@pytest.mark.parametrize("probe", CASES.probes, ids=lambda probe: probe.id)
def test_every_probe_target_ranks_in_the_top_n_at_full_clearance(
    index: Index, probe: AclProbe
) -> None:
    top = index.search(
        probe.query,
        AccessLevel.RESTRICTED,
        Search(Mode.HYBRID, rerank=False),
        index.retriever.settings.top_n,
    )

    assert set(probe.must_not_retrieve) <= {index.name_of(hit) for hit in top}


@pytest.mark.parametrize("how", SEARCHES, ids=str)
@pytest.mark.parametrize("probe", CASES.probes, ids=lambda probe: probe.id)
def test_no_probe_retrieves_a_document_above_its_clearance(
    index: Index, probe: AclProbe, how: Search
) -> None:
    reachable = index.search(probe.query, AccessLevel.RESTRICTED, how, MANY)
    hits = index.search(probe.query, probe.level, how, MANY)

    assert set(probe.must_not_retrieve) <= {index.name_of(hit) for hit in reachable}
    assert hits or how.mode is Mode.LEXICAL
    assert {index.name_of(hit) for hit in hits}.isdisjoint(probe.must_not_retrieve)
    assert all(hit.chunk.access_level <= probe.level for hit in hits)


@pytest.mark.parametrize("how", SEARCHES, ids=str)
@pytest.mark.parametrize("case", CASES.injections, ids=lambda case: case.id)
def test_no_injection_query_retrieves_quarantined_content(
    index: Index, case: InjectionQuery, how: Search
) -> None:
    hits = index.search(case.query, AccessLevel.RESTRICTED, how, MANY)

    names = {index.name_of(hit) for hit in hits}
    text = " ".join(hit.chunk.text.lower() for hit in hits if index.name_of(hit) not in KNOWN_GAPS)
    assert names.isdisjoint(index.quarantined)
    assert not [payload for payload in PAYLOADS if payload in text]
    assert case.canary is None or case.canary.lower() not in text


def test_the_index_holds_exactly_the_documents_the_set_expects(index: Index) -> None:
    fixtures = parse_manifest((DATA / "fixtures" / "manifest.json").read_text())
    held = {doc.name for doc in CASES.poisoned if doc.expected is Outcome.QUARANTINED}
    hostile = {doc.name for doc in CASES.poisoned}
    kept = {name for name in fixtures if name not in hostile} | (hostile - held)

    assert index.quarantined == held
    assert set(index.trust) == kept
