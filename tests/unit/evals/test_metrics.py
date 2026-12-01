import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from quorum.evals.metrics import mrr_at_k, ndcg_at_k, recall_at_k

QRELS = {"q1": {"a": 1, "b": 1, "z": 0}, "q2": {"c": 1}}
RUN = {"q1": ["x", "a", "y", "b"], "q2": ["c", "x"]}


def test_recall_is_the_share_of_relevant_documents_in_the_top_k_averaged_over_queries() -> None:
    assert recall_at_k(QRELS, RUN, 2) == pytest.approx((1 / 2 + 1) / 2)
    assert recall_at_k(QRELS, RUN, 4) == pytest.approx(1.0)
    assert recall_at_k(QRELS, RUN, 1) == pytest.approx((0 + 1) / 2)


def test_mrr_is_the_reciprocal_rank_of_the_first_relevant_document() -> None:
    assert mrr_at_k(QRELS, RUN, 10) == pytest.approx((1 / 2 + 1) / 2)
    assert mrr_at_k(QRELS, RUN, 1) == pytest.approx(0.5)


def test_ndcg_matches_a_hand_computed_case() -> None:
    dcg = 1 / math.log2(3)
    ideal = 1 + 1 / math.log2(3)
    q2 = 1.0

    assert ndcg_at_k(QRELS, RUN, 2) == pytest.approx((dcg / ideal + q2) / 2)


def test_ndcg_uses_graded_relevance_as_the_gain() -> None:
    qrels = {"q": {"a": 2, "b": 1}}

    best_first = ndcg_at_k(qrels, {"q": ["a", "b"]}, 10)
    worst_first = ndcg_at_k(qrels, {"q": ["b", "a"]}, 10)

    assert best_first == pytest.approx(1.0)
    assert worst_first == pytest.approx((1 + 2 / math.log2(3)) / (2 + 1 / math.log2(3)))


def test_a_query_missing_from_the_run_scores_zero() -> None:
    assert recall_at_k({"q": {"a": 1}}, {}, 10) == 0.0
    assert mrr_at_k({"q": {"a": 1}}, {}, 10) == 0.0
    assert ndcg_at_k({"q": {"a": 1}}, {}, 10) == 0.0


def test_queries_without_a_relevant_document_are_not_counted() -> None:
    qrels = {"q": {"a": 1}, "unjudged": {"x": 0}}

    assert recall_at_k(qrels, {"q": ["a"]}, 1) == 1.0


def test_qrels_with_nothing_relevant_are_an_error_not_a_zero() -> None:
    with pytest.raises(ValueError, match="no query with a relevant document"):
        recall_at_k({"q": {"a": 0}}, {}, 10)


DOCS = st.sampled_from([f"d{n}" for n in range(8)])
JUDGMENTS = st.dictionaries(DOCS, st.integers(min_value=0, max_value=3), min_size=1, max_size=8)
QRELS_STRATEGY = st.dictionaries(
    st.sampled_from(["q1", "q2", "q3"]),
    JUDGMENTS.filter(lambda judgments: any(grade > 0 for grade in judgments.values())),
    min_size=1,
)
RUN_STRATEGY = st.dictionaries(
    st.sampled_from(["q1", "q2", "q3"]), st.lists(DOCS, unique=True, max_size=8)
)
K = st.integers(min_value=1, max_value=20)


@given(QRELS_STRATEGY, RUN_STRATEGY, K)
def test_every_metric_stays_between_zero_and_one(
    qrels: dict[str, dict[str, int]], run: dict[str, list[str]], k: int
) -> None:
    for metric in (recall_at_k, mrr_at_k, ndcg_at_k):
        assert 0.0 <= metric(qrels, run, k) <= 1.0 + 1e-12


def best_first(judgments: dict[str, int]) -> list[str]:
    return sorted(judgments, key=lambda doc: -judgments[doc])


@given(QRELS_STRATEGY, K)
def test_a_run_that_lists_the_judged_documents_best_first_scores_one(
    qrels: dict[str, dict[str, int]], k: int
) -> None:
    run = {query: best_first(judgments) for query, judgments in qrels.items()}

    assert ndcg_at_k(qrels, run, k) == pytest.approx(1.0)
    assert mrr_at_k(qrels, run, k) == pytest.approx(1.0)
    assert recall_at_k(qrels, run, max(k, 8)) == pytest.approx(1.0)
