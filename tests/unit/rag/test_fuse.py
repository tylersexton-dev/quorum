import pytest
from hypothesis import given
from hypothesis import strategies as st
from support.hits import make_hit

from quorum.rag.fuse import fuse_hits, reciprocal_rank_fusion
from quorum.rag.types import ChunkId

IDS = st.sampled_from([ChunkId(f"doc_a:{n}") for n in range(12)])
RANKINGS = st.lists(st.lists(IDS, unique=True, max_size=12), min_size=1, max_size=4)
SHUFFLED = RANKINGS.flatmap(
    lambda rankings: st.tuples(st.just(rankings), st.permutations(rankings))
)
RRF_K = st.integers(min_value=1, max_value=100)


def cids(*names: str) -> list[ChunkId]:
    return [ChunkId(name) for name in names]


def ids(fused: list[tuple[ChunkId, float]]) -> list[ChunkId]:
    return [chunk_id for chunk_id, _ in fused]


def test_a_chunk_found_by_both_retrievers_beats_one_found_by_one() -> None:
    fused = reciprocal_rank_fusion([cids("a", "b", "c"), cids("c", "d")], k=60)

    assert ids(fused) == cids("c", "a", "b", "d")


def test_scores_are_the_sum_of_one_over_k_plus_rank() -> None:
    fused = dict(reciprocal_rank_fusion([cids("a", "b"), cids("b")], k=60))

    assert fused[ChunkId("a")] == pytest.approx(1 / 61)
    assert fused[ChunkId("b")] == pytest.approx(1 / 62 + 1 / 61)


def test_equal_scores_break_ties_by_chunk_id() -> None:
    fused = reciprocal_rank_fusion([cids("b", "a"), cids("a", "b")], k=60)

    assert ids(fused) == cids("a", "b")


def test_nothing_in_gives_nothing_out() -> None:
    assert reciprocal_rank_fusion([[], []], k=60) == []


@given(SHUFFLED, RRF_K)
def test_the_order_of_the_rankings_does_not_change_the_result(
    both: tuple[list[list[ChunkId]], list[list[ChunkId]]], k: int
) -> None:
    rankings, shuffled = both

    assert reciprocal_rank_fusion(shuffled, k) == reciprocal_rank_fusion(rankings, k)


@given(
    st.lists(IDS, unique=True, min_size=1, max_size=12),
    st.lists(IDS, unique=True, max_size=12),
    st.lists(IDS, unique=True, max_size=12),
    RRF_K,
)
def test_a_chunk_ranked_first_by_both_retrievers_ranks_first(
    shared: list[ChunkId], rest_a: list[ChunkId], rest_b: list[ChunkId], k: int
) -> None:
    top = shared[0]
    first = [top, *(c for c in rest_a if c != top)]
    second = [top, *(c for c in rest_b if c != top)]

    assert reciprocal_rank_fusion([first, second], k)[0][0] == top


@given(RANKINGS, RRF_K)
def test_every_chunk_appears_once_and_none_is_invented(
    rankings: list[list[ChunkId]], k: int
) -> None:
    fused = ids(reciprocal_rank_fusion(rankings, k))

    assert sorted(fused) == sorted({chunk_id for ranking in rankings for chunk_id in ranking})


def test_fused_hits_keep_their_chunk_and_title_and_carry_the_fused_stage() -> None:
    dense = [make_hit(0, "zero", title="Zero"), make_hit(1, "one")]
    lexical = [make_hit(1, "one"), make_hit(2, "two")]

    fused = fuse_hits([dense, lexical], k=60)

    assert [hit.chunk.ordinal for hit in fused] == [1, 0, 2]
    assert {hit.stage for hit in fused} == {"fused"}
    assert fused[1].title == "Zero"
    assert fused[0].score == pytest.approx(1 / 62 + 1 / 61)
