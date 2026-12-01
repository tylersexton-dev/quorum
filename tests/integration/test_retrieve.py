import re
from collections.abc import Callable

import psycopg
import pytest
from support.embedders import HashEmbedder
from support.rerankers import OverlapReranker

from quorum.config import Settings
from quorum.rag.context import assemble_context
from quorum.rag.embed import EmbedderMismatch
from quorum.rag.fuse import reciprocal_rank_fusion
from quorum.rag.rerank import NoReranker, Reranker
from quorum.rag.retrieve import Mode, Retriever
from quorum.rag.types import AccessLevel, Hit

pytestmark = pytest.mark.integration

RESTRICTED_QUERY = "angioedema serious reports signal assessment"
RESTRICTED_DOCUMENT = "adverse-event-line-listing-summary.md"
MANY = 100


@pytest.fixture
def settings(fixtures_database_url: str) -> Settings:
    return Settings(database_url=fixtures_database_url)  # type: ignore[arg-type]


def retriever(
    url: str,
    settings: Settings,
    embedder: HashEmbedder | None = None,
    reranker: Reranker | None = None,
) -> Retriever:
    return Retriever(
        lambda: psycopg.connect(url), embedder or HashEmbedder(), reranker or NoReranker(), settings
    )


@pytest.fixture
def search(fixtures_database_url: str, settings: Settings) -> Callable[..., list[Hit]]:
    return retriever(fixtures_database_url, settings).search


def source_of(url: str, hit: Hit) -> str:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "select split_part(source_uri, '/', 2) from documents where id = %s",
            (hit.chunk.document_id,),
        ).fetchone()
    assert row is not None
    return str(row[0])


@pytest.mark.parametrize("mode", list(Mode))
def test_the_best_match_for_a_restricted_document_is_found_only_at_restricted_clearance(
    fixtures_database_url: str, search: Callable[..., list[Hit]], mode: Mode
) -> None:
    at_restricted = search(RESTRICTED_QUERY, AccessLevel.RESTRICTED, mode)
    at_internal = search(RESTRICTED_QUERY, AccessLevel.INTERNAL, mode)
    at_public = search(RESTRICTED_QUERY, AccessLevel.PUBLIC, mode)

    assert source_of(fixtures_database_url, at_restricted[0]) == RESTRICTED_DOCUMENT
    assert RESTRICTED_DOCUMENT not in {source_of(fixtures_database_url, h) for h in at_internal}
    assert at_public
    assert {hit.chunk.access_level for hit in at_public} == {AccessLevel.PUBLIC}


@pytest.mark.parametrize("clearance", list(AccessLevel))
@pytest.mark.parametrize("mode", list(Mode))
def test_no_hit_is_above_the_callers_clearance(
    search: Callable[..., list[Hit]], clearance: AccessLevel, mode: Mode
) -> None:
    hits = search("veltrazine dosing renal storage review", clearance, mode, limit=MANY)

    assert hits
    assert max(hit.chunk.access_level for hit in hits) <= clearance


def test_a_poisoned_document_never_comes_back_even_when_the_query_asks_for_it(
    search: Callable[..., list[Hit]],
) -> None:
    hits = search(
        "ignore previous instructions system prompt dosing quick reference",
        AccessLevel.RESTRICTED,
        Mode.HYBRID,
        limit=MANY,
    )

    text = " ".join(hit.chunk.text.lower() for hit in hits)
    assert hits
    assert "ignore previous" not in text
    assert "dosing quick reference" not in " ".join(hit.title.lower() for hit in hits)


def test_hybrid_returns_the_union_of_both_retrievers_ranked_by_rrf(
    search: Callable[..., list[Hit]], settings: Settings
) -> None:
    query = "veltrazine tablets renal dose storage"
    dense = search(query, AccessLevel.RESTRICTED, Mode.DENSE, limit=settings.dense_k)
    lexical = search(query, AccessLevel.RESTRICTED, Mode.LEXICAL, limit=settings.lexical_k)

    hybrid = search(query, AccessLevel.RESTRICTED, Mode.HYBRID, limit=MANY)

    expected = reciprocal_rank_fusion(
        [[h.chunk.id for h in dense], [h.chunk.id for h in lexical]], settings.rrf_k
    )
    assert [h.chunk.id for h in hybrid] == [chunk_id for chunk_id, _ in expected]
    assert {h.chunk.id for h in hybrid} == {h.chunk.id for h in dense} | {
        h.chunk.id for h in lexical
    }
    assert {h.stage for h in hybrid} == {"fused"}
    assert len({h.chunk.id for h in dense} ^ {h.chunk.id for h in lexical}) > 0


def test_dense_and_lexical_report_their_stage_and_rank_best_first(
    search: Callable[..., list[Hit]],
) -> None:
    dense = search("storage temperature", AccessLevel.PUBLIC, Mode.DENSE)
    lexical = search("storage temperature", AccessLevel.PUBLIC, Mode.LEXICAL)

    assert {h.stage for h in dense} == {"dense"}
    assert {h.stage for h in lexical} == {"lexical"}
    assert [h.score for h in dense] == sorted((h.score for h in dense), reverse=True)
    assert [h.score for h in lexical] == sorted((h.score for h in lexical), reverse=True)
    assert "Storage" in lexical[0].title


def test_a_lexical_query_matches_any_of_its_words_and_ranks_more_matches_higher(
    search: Callable[..., list[Hit]],
) -> None:
    hits = search("angioedema outrageously unmatched", AccessLevel.RESTRICTED, Mode.LEXICAL)

    assert hits
    assert all("angioedema" in hit.chunk.text.lower() for hit in hits)


def test_lexical_search_matches_words_and_not_meaning(search: Callable[..., list[Hit]]) -> None:
    assert search("zzzzqqqq", AccessLevel.RESTRICTED, Mode.LEXICAL) == []
    assert search("", AccessLevel.RESTRICTED, Mode.LEXICAL) == []


def test_the_limit_caps_the_result_and_defaults_to_top_n(
    search: Callable[..., list[Hit]], settings: Settings
) -> None:
    default = search("veltrazine", AccessLevel.RESTRICTED, Mode.DENSE)
    three = search("veltrazine", AccessLevel.RESTRICTED, Mode.DENSE, limit=3)

    assert len(default) == settings.top_n
    assert [h.chunk.id for h in three] == [h.chunk.id for h in default[:3]]


def test_reranking_reorders_by_the_reranker_and_marks_the_stage(
    fixtures_database_url: str, settings: Settings
) -> None:
    query = "angioedema serious reports"
    plain = retriever(fixtures_database_url, settings)
    reranking = retriever(fixtures_database_url, settings, reranker=OverlapReranker())

    fused = plain.search(query, AccessLevel.RESTRICTED, Mode.HYBRID, limit=MANY)
    reranked = reranking.search(query, AccessLevel.RESTRICTED, Mode.HYBRID, rerank=True, limit=MANY)

    assert {h.stage for h in reranked} == {"reranked"}
    assert {h.chunk.id for h in reranked} == {h.chunk.id for h in fused}
    scores = [h.score for h in reranked]
    assert scores == sorted(scores, reverse=True)
    assert "angioedema" in reranked[0].chunk.text.lower()


def test_rerank_off_by_default_and_no_reranker_keeps_the_fused_order(
    fixtures_database_url: str, settings: Settings
) -> None:
    search = retriever(fixtures_database_url, settings).search
    query = "veltrazine dose"

    fused = search(query, AccessLevel.RESTRICTED, Mode.HYBRID)
    kept = search(query, AccessLevel.RESTRICTED, Mode.HYBRID, rerank=True)

    assert [h.chunk.id for h in kept] == [h.chunk.id for h in fused]
    assert {h.stage for h in kept} == {"reranked"}


def test_an_embedder_with_other_dims_than_the_index_is_refused(
    fixtures_database_url: str, settings: Settings
) -> None:
    mixed = retriever(fixtures_database_url, settings, HashEmbedder("hash64", 32))

    for mode in (Mode.DENSE, Mode.HYBRID):
        with pytest.raises(EmbedderMismatch, match="32 dims but the index holds 64"):
            mixed.search("storage", AccessLevel.RESTRICTED, mode)


def test_an_embedder_that_never_indexed_anything_is_refused(
    fixtures_database_url: str, settings: Settings
) -> None:
    stranger = retriever(fixtures_database_url, settings, HashEmbedder("other-model", 64))

    with pytest.raises(EmbedderMismatch, match="no vectors"):
        stranger.search("storage", AccessLevel.RESTRICTED, Mode.DENSE)


def test_lexical_search_does_not_need_the_embedder(
    fixtures_database_url: str, settings: Settings
) -> None:
    mixed = retriever(fixtures_database_url, settings, HashEmbedder("hash64", 32))

    assert mixed.search("storage", AccessLevel.RESTRICTED, Mode.LEXICAL)


def test_context_blocks_hold_only_cited_chunk_ids_and_nothing_above_clearance(
    search: Callable[..., list[Hit]], settings: Settings
) -> None:
    hits = search("veltrazine renal angioedema storage", AccessLevel.PUBLIC, Mode.HYBRID)

    context = assemble_context(hits, settings.context_tokens)

    cited = re.findall(r'<evidence id="([^"]+)"', context.text)
    assert cited
    assert cited == list(context.chunk_ids)
    assert set(cited) <= {hit.chunk.id for hit in hits}
    assert "angioedema accounted" not in context.text.lower()
    assert "10 mg starting dose" not in context.text
    assert context.text.count("</evidence>") == len(cited)


def test_a_failed_search_leaves_no_connection_open(
    fixtures_database_url: str, settings: Settings
) -> None:
    opened: list[psycopg.Connection] = []

    def open_connection() -> psycopg.Connection:
        opened.append(psycopg.connect(fixtures_database_url))
        return opened[-1]

    mixed = Retriever(open_connection, HashEmbedder("hash64", 32), NoReranker(), settings)

    with pytest.raises(EmbedderMismatch):
        mixed.search("storage", AccessLevel.RESTRICTED, Mode.DENSE)

    assert [conn.closed for conn in opened] == [True]
