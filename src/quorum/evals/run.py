import secrets
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr

from quorum import db
from quorum.config import Settings
from quorum.db import Connection
from quorum.evals.beir import BeirDataset, load_beir, load_judgments
from quorum.evals.retrieval import CorpusCounts, EvalReport, evaluate
from quorum.rag.chunk import ChunkPolicy
from quorum.rag.embed import Embedder
from quorum.rag.ingest import IngestReport, Outcome, Pipeline, apply, ingest_directory
from quorum.rag.injection import HeuristicDetector
from quorum.rag.load import RawDocument, SourceFormat
from quorum.rag.prepare import prepare
from quorum.rag.rerank import Reranker
from quorum.rag.retrieve import Retriever
from quorum.rag.types import AccessLevel, DocumentId


class Dataset(StrEnum):
    SCIFACT = "scifact"
    FIXTURES = "fixtures"


@dataclass(frozen=True, slots=True)
class Models:
    embedder: Embedder
    reranker: Reranker


@dataclass(frozen=True, slots=True)
class Provenance:
    date: str
    commit: str


@contextmanager
def scratch_database(server_url: str) -> Iterator[str]:
    name = f"quorum_eval_{secrets.token_hex(6)}"
    with psycopg.connect(server_url, autocommit=True) as admin:
        admin.execute(sql.SQL("create database {}").format(sql.Identifier(name)))
        try:
            yield make_conninfo(server_url, dbname=name)
        finally:
            admin.execute(sql.SQL("drop database {} with (force)").format(sql.Identifier(name)))


def ingest_beir(
    conn: Connection, dataset: BeirDataset, name: str, pipeline: Pipeline
) -> IngestReport:
    outcomes = Counter[Outcome]()
    for document in dataset.corpus:
        text = f"# {document.title}\n\n{document.text}" if document.title else document.text
        raw = RawDocument(f"{name}/{document.id}", document.title, text, SourceFormat.MARKDOWN)
        prepared = prepare(raw, AccessLevel.PUBLIC, pipeline.detector, pipeline.policy)
        outcomes[apply(conn, prepared, pipeline.embedder)] += 1
    return IngestReport(
        outcomes[Outcome.INGESTED], outcomes[Outcome.SKIPPED], outcomes[Outcome.QUARANTINED]
    )


def source_ids(conn: Connection) -> dict[DocumentId, str]:
    rows = conn.execute("select id, source_uri from documents").fetchall()
    return {DocumentId(row[0]): str(row[1]).split("/", 1)[1] for row in rows}


def count_chunks(conn: Connection) -> int:
    row = conn.execute("select count(*) from chunks").fetchone()
    return int(row[0]) if row else 0


def run_eval(
    dataset: Dataset,
    data_dir: Path,
    settings: Settings,
    models: Models,
    provenance: Provenance,
) -> EvalReport:
    pipeline = Pipeline(
        models.embedder,
        HeuristicDetector(),
        ChunkPolicy(settings.chunk_tokens, settings.chunk_overlap),
    )
    with scratch_database(settings.database_url.get_secret_value()) as url:
        with psycopg.connect(url, autocommit=True) as conn:
            db.migrate(conn)
            if dataset is Dataset.SCIFACT:
                beir = load_beir(data_dir / "scifact", data_dir / "scifact-qrels" / "test.tsv")
                ingested = ingest_beir(conn, beir, dataset.value, pipeline)
                queries, qrels = beir.queries, beir.qrels
            else:
                judgments = load_judgments(data_dir / "fixtures-eval")
                ingested = ingest_directory(
                    conn, data_dir / "fixtures", AccessLevel.RESTRICTED, pipeline
                )
                queries, qrels = judgments.queries, judgments.qrels
            sources = source_ids(conn)
            counts = CorpusCounts(len(sources), count_chunks(conn), ingested.quarantined)
        scratch = settings.model_copy(update={"database_url": SecretStr(url)})
        retriever = Retriever(
            lambda: psycopg.connect(url), models.embedder, models.reranker, scratch
        )
        clearance = AccessLevel.PUBLIC if dataset is Dataset.SCIFACT else AccessLevel.RESTRICTED
        results = evaluate(retriever, queries, qrels, sources, clearance)
    judged = sum(1 for judgments in qrels.values() if any(g > 0 for g in judgments.values()))
    return EvalReport(
        dataset=dataset.value,
        date=provenance.date,
        commit=provenance.commit,
        embedder=models.embedder.name,
        reranker=settings.reranker,
        queries=judged,
        corpus=counts,
        results=results,
    )
