from pathlib import Path

import pytest
from support.hits import make_hit
from support.rerankers import OverlapReranker

from quorum.rag.registry import ModelNotFetchedError
from quorum.rag.rerank import NoReranker, apply_rerank, build_reranker


def test_the_reranker_puts_the_best_scored_hit_first_and_marks_the_stage() -> None:
    hits = [make_hit(0, "a"), make_hit(1, "b"), make_hit(2, "c")]

    ranked = apply_rerank(hits, [0.1, 0.9, 0.5])

    assert [hit.chunk.ordinal for hit in ranked] == [1, 2, 0]
    assert [hit.score for hit in ranked] == [0.9, 0.5, 0.1]
    assert {hit.stage for hit in ranked} == {"reranked"}


def test_equal_scores_keep_the_fused_order() -> None:
    hits = [make_hit(n) for n in range(4)]

    ranked = apply_rerank(hits, [1.0, 1.0, 1.0, 1.0])

    assert [hit.chunk.ordinal for hit in ranked] == [0, 1, 2, 3]


def test_a_score_list_of_the_wrong_length_is_an_error_not_a_silent_truncation() -> None:
    with pytest.raises(ValueError, match="zip"):
        apply_rerank([make_hit(0), make_hit(1)], [1.0])


def test_no_reranker_keeps_the_fused_order() -> None:
    hits = [make_hit(n) for n in range(5)]

    scores = NoReranker().rerank("anything", ["x"] * len(hits))

    assert [hit.chunk.ordinal for hit in apply_rerank(hits, scores)] == [0, 1, 2, 3, 4]


def test_the_overlap_reranker_scores_the_text_that_shares_the_most_query_words_highest() -> None:
    scores = OverlapReranker().rerank(
        "storage temperature", ["store at room temperature", "storage temperature range", "dosing"]
    )

    assert scores[1] > scores[0] > scores[2]


def test_the_fast_reranker_refuses_to_load_weights_that_were_never_fetched(
    tmp_path: Path,
) -> None:
    with pytest.raises(ModelNotFetchedError, match="quorum models fetch"):
        build_reranker("ms-marco-minilm-l6", tmp_path)
