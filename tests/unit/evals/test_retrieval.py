import json
from pathlib import Path

import pytest
from support.hits import make_hit

from quorum.evals.retrieval import (
    ABLATIONS,
    ConfigResult,
    CorpusCounts,
    EvalReport,
    documents_ranked,
    evaluate,
    write_report,
)
from quorum.rag.retrieve import Mode
from quorum.rag.types import AccessLevel, DocumentId, Hit

A = DocumentId("doc_a")
B = DocumentId("doc_b")
C = DocumentId("doc_c")
QUERIES = 300
SOURCES = {A: "alpha", B: "beta", C: "gamma"}


def test_a_document_ranks_where_its_best_chunk_ranks() -> None:
    hits = [make_hit(0, document=B), make_hit(0, document=A), make_hit(1, document=B)]

    assert documents_ranked(hits, SOURCES) == ["beta", "alpha"]


class Scripted:
    def __init__(self, answers: dict[tuple[Mode, bool], list[Hit]]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, AccessLevel, Mode, bool, int | None]] = []

    def search(
        self,
        query: str,
        clearance: AccessLevel,
        mode: Mode = Mode.HYBRID,
        *,
        rerank: bool = False,
        limit: int | None = None,
    ) -> list[Hit]:
        self.calls.append((query, clearance, mode, rerank, limit))
        return self.answers[mode, rerank]


def test_every_ablation_runs_every_judged_query_at_the_given_clearance_and_depth() -> None:
    right = [make_hit(0, document=A)]
    wrong = [make_hit(0, document=B)]
    searcher = Scripted(
        {
            (Mode.DENSE, False): wrong,
            (Mode.LEXICAL, False): right,
            (Mode.HYBRID, False): right,
            (Mode.HYBRID, True): right,
        }
    )

    results = evaluate(
        searcher,
        {"q1": "first", "q2": "second", "unjudged": "never asked"},
        {"q1": {"alpha": 1}, "q2": {"alpha": 1}},
        SOURCES,
        AccessLevel.RESTRICTED,
    )

    assert [r.name for r in results] == [a.name for a in ABLATIONS]
    scores = {r.name: r.metrics for r in results}
    assert scores["dense"]["recall@50"] == 0.0
    assert scores["lexical"]["mrr@10"] == 1.0
    assert scores["hybrid + rerank"]["ndcg@10"] == 1.0
    assert sorted({call[0] for call in searcher.calls}) == ["first", "second"]
    assert {call[1] for call in searcher.calls} == {AccessLevel.RESTRICTED}
    assert {call[4] for call in searcher.calls} == {50}
    assert len(searcher.calls) == 2 * len(ABLATIONS)


def report() -> EvalReport:
    metrics = {
        "recall@5": 0.5,
        "recall@10": 0.6,
        "recall@50": 0.9,
        "mrr@10": 0.4,
        "ndcg@10": 0.55,
    }
    return EvalReport(
        dataset="scifact",
        date="2026-12-01",
        commit="abc1234",
        embedder="bge-small-en-v1.5",
        reranker="ms-marco-minilm-l6",
        queries=QUERIES,
        corpus=CorpusCounts(documents=5183, chunks=5200, quarantined=0),
        results=(ConfigResult("dense", metrics), ConfigResult("hybrid + rerank", metrics)),
    )


def test_the_markdown_table_has_one_row_per_config_and_says_what_was_measured() -> None:
    assert report().markdown().splitlines() == [
        "### scifact",
        "",
        (
            "300 queries over 5183 documents (5200 chunks, 0 quarantined). "
            "Embedder bge-small-en-v1.5, reranker ms-marco-minilm-l6, commit abc1234."
        ),
        "",
        "| config | Recall@5 | Recall@10 | Recall@50 | MRR@10 | nDCG@10 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
        "| dense | 0.500 | 0.600 | 0.900 | 0.400 | 0.550 |",
        "| hybrid + rerank | 0.500 | 0.600 | 0.900 | 0.400 | 0.550 |",
    ]


def test_the_report_is_written_under_date_commit_and_dataset(tmp_path: Path) -> None:
    path = write_report(report(), tmp_path / "nested" / "results")

    assert path.name == "2026-12-01-abc1234-scifact.json"
    written = json.loads(path.read_text(encoding="utf-8"))
    assert written["queries"] == QUERIES
    assert written["results"][0]["metrics"]["ndcg@10"] == pytest.approx(0.55)
    assert written["corpus"] == {"chunks": 5200, "documents": 5183, "quarantined": 0}
