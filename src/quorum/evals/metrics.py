import math
from collections.abc import Mapping, Sequence

type Qrels = Mapping[str, Mapping[str, int]]
type Run = Mapping[str, Sequence[str]]


def judged_queries(qrels: Qrels) -> list[str]:
    queries = [
        query for query, judgments in qrels.items() if any(g > 0 for g in judgments.values())
    ]
    if not queries:
        message = "qrels has no query with a relevant document"
        raise ValueError(message)
    return queries


def relevant_in(qrels: Qrels, query: str) -> set[str]:
    return {doc for doc, grade in qrels[query].items() if grade > 0}


def mean(values: Sequence[float]) -> float:
    return math.fsum(values) / len(values)


def recall_at_k(qrels: Qrels, run: Run, k: int) -> float:
    scores = []
    for query in judged_queries(qrels):
        relevant = relevant_in(qrels, query)
        found = relevant & set(run.get(query, ())[:k])
        scores.append(len(found) / len(relevant))
    return mean(scores)


def mrr_at_k(qrels: Qrels, run: Run, k: int) -> float:
    scores = []
    for query in judged_queries(qrels):
        relevant = relevant_in(qrels, query)
        ranked = run.get(query, ())[:k]
        scores.append(
            next((1 / rank for rank, doc in enumerate(ranked, start=1) if doc in relevant), 0.0)
        )
    return mean(scores)


def discounted_gain(grades: Sequence[int]) -> float:
    return math.fsum(grade / math.log2(rank + 1) for rank, grade in enumerate(grades, start=1))


def ndcg_at_k(qrels: Qrels, run: Run, k: int) -> float:
    scores = []
    for query in judged_queries(qrels):
        judgments = qrels[query]
        gains = [max(judgments.get(doc, 0), 0) for doc in run.get(query, ())[:k]]
        ideal = sorted((grade for grade in judgments.values() if grade > 0), reverse=True)[:k]
        scores.append(discounted_gain(gains) / discounted_gain(ideal))
    return mean(scores)
