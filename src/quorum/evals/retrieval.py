import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol

from quorum.evals.metrics import Qrels, Run, judged_queries, mrr_at_k, ndcg_at_k, recall_at_k
from quorum.rag.retrieve import Mode
from quorum.rag.types import AccessLevel, DocumentId, Hit

RECALL_KS = (5, 10, 50)
RANK_K = 10
RUN_DEPTH = max(RECALL_KS)


@dataclass(frozen=True, slots=True)
class Ablation:
    name: str
    mode: Mode
    rerank: bool


ABLATIONS = (
    Ablation("dense", Mode.DENSE, rerank=False),
    Ablation("lexical", Mode.LEXICAL, rerank=False),
    Ablation("hybrid", Mode.HYBRID, rerank=False),
    Ablation("hybrid + rerank", Mode.HYBRID, rerank=True),
)


class Searcher(Protocol):
    def search(
        self,
        query: str,
        clearance: AccessLevel,
        mode: Mode = ...,
        *,
        rerank: bool = ...,
        limit: int | None = ...,
    ) -> list[Hit]: ...


@dataclass(frozen=True, slots=True)
class ConfigResult:
    name: str
    metrics: dict[str, float]


@dataclass(frozen=True, slots=True)
class CorpusCounts:
    documents: int
    chunks: int
    quarantined: int


@dataclass(frozen=True, slots=True)
class EvalReport:
    dataset: str
    date: str
    commit: str
    embedder: str
    reranker: str
    queries: int
    corpus: CorpusCounts
    results: tuple[ConfigResult, ...]

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, sort_keys=True) + "\n"

    def file_name(self) -> str:
        return f"{self.date}-{self.commit}-{self.dataset}.json"

    def markdown(self) -> str:
        columns = [f"Recall@{k}" for k in RECALL_KS] + [f"MRR@{RANK_K}", f"nDCG@{RANK_K}"]
        keys = [f"recall@{k}" for k in RECALL_KS] + [f"mrr@{RANK_K}", f"ndcg@{RANK_K}"]
        lines = [
            f"### {self.dataset}",
            "",
            (
                f"{self.queries} queries over {self.corpus.documents} documents "
                f"({self.corpus.chunks} chunks, {self.corpus.quarantined} quarantined). "
                f"Embedder {self.embedder}, reranker {self.reranker}, commit {self.commit}."
            ),
            "",
            "| config | " + " | ".join(columns) + " |",
            "| --- | " + " | ".join("---:" for _ in columns) + " |",
        ]
        lines.extend(
            f"| {result.name} | " + " | ".join(f"{result.metrics[key]:.3f}" for key in keys) + " |"
            for result in self.results
        )
        return "\n".join(lines) + "\n"


def write_report(report: EvalReport, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / report.file_name()
    path.write_text(report.to_json(), encoding="utf-8")
    return path


def documents_ranked(hits: Sequence[Hit], source_of: Mapping[DocumentId, str]) -> list[str]:
    ranked = (source_of[hit.chunk.document_id] for hit in hits)
    return list(dict.fromkeys(ranked))


def metrics_for(qrels: Qrels, run: Run) -> dict[str, float]:
    metrics = {f"recall@{k}": recall_at_k(qrels, run, k) for k in RECALL_KS}
    metrics[f"mrr@{RANK_K}"] = mrr_at_k(qrels, run, RANK_K)
    metrics[f"ndcg@{RANK_K}"] = ndcg_at_k(qrels, run, RANK_K)
    return metrics


def evaluate(
    searcher: Searcher,
    queries: Mapping[str, str],
    qrels: Qrels,
    source_of: Mapping[DocumentId, str],
    clearance: AccessLevel,
) -> tuple[ConfigResult, ...]:
    asked = judged_queries(qrels)
    results = []
    for ablation in ABLATIONS:
        run = {
            query_id: documents_ranked(
                searcher.search(
                    queries[query_id],
                    clearance,
                    ablation.mode,
                    rerank=ablation.rerank,
                    limit=RUN_DEPTH,
                ),
                source_of,
            )
            for query_id in asked
        }
        results.append(ConfigResult(ablation.name, metrics_for(qrels, run)))
    return tuple(results)
