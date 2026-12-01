import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from quorum.errors import QuorumError

QRELS_HEADER = ("query-id", "corpus-id", "score")


class BeirError(QuorumError):
    pass


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore", populate_by_name=True)

    id: str = Field(alias="_id")
    title: str = ""
    text: str


@dataclass(frozen=True, slots=True)
class BeirDocument:
    id: str
    title: str
    text: str


@dataclass(frozen=True, slots=True)
class BeirDataset:
    corpus: tuple[BeirDocument, ...]
    queries: dict[str, str]
    qrels: dict[str, dict[str, int]]


def read_json_lines(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                message = f"{path}:{number} is not valid JSON"
                raise BeirError(message) from error
            if not isinstance(row, dict):
                message = f"{path}:{number} is not a JSON object"
                raise BeirError(message)
            yield row


def read_parquet(folder: Path) -> Iterator[dict[str, Any]]:
    for path in sorted(folder.glob("*.parquet")):
        yield from pq.read_table(path).to_pylist()


def read_records(root: Path, stem: str) -> list[Record]:
    plain = root / f"{stem}.jsonl"
    if plain.is_file():
        rows = read_json_lines(plain)
    elif (root / stem).is_dir() and any((root / stem).glob("*.parquet")):
        rows = read_parquet(root / stem)
    else:
        message = f"{root} has neither {stem}.jsonl nor {stem}/*.parquet"
        raise BeirError(message)
    try:
        return [Record.model_validate(row) for row in rows]
    except ValidationError as error:
        message = (
            f"{root}/{stem} has a record without _id or text: {error.error_count()} problem(s)"
        )
        raise BeirError(message) from error


def read_qrels(path: Path) -> dict[str, dict[str, int]]:
    if not path.is_file():
        message = f"{path} is missing"
        raise BeirError(message)
    qrels: dict[str, dict[str, int]] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        parts = line.split("\t")
        if number == 1 and tuple(parts) == QRELS_HEADER:
            continue
        if not line.strip():
            continue
        try:
            query, document, grade = parts
            qrels.setdefault(query, {})[document] = int(grade)
        except ValueError as error:
            message = f"{path}:{number} is not query-id, corpus-id and an integer score"
            raise BeirError(message) from error
    return qrels


@dataclass(frozen=True, slots=True)
class Judgments:
    queries: dict[str, str]
    qrels: dict[str, dict[str, int]]


def load_judgments(root: Path, qrels: Path | None = None) -> Judgments:
    queries = {record.id: record.text for record in read_records(root, "queries")}
    judged = read_qrels(qrels or root / "qrels" / "test.tsv")
    missing = sorted(set(judged) - set(queries))
    if missing:
        message = f"qrels name queries that are not in queries: {', '.join(missing[:3])}"
        raise BeirError(message)
    return Judgments(queries, judged)


def load_beir(root: Path, qrels: Path | None = None) -> BeirDataset:
    corpus = tuple(BeirDocument(r.id, r.title, r.text) for r in read_records(root, "corpus"))
    judgments = load_judgments(root, qrels)
    return BeirDataset(corpus, judgments.queries, judgments.qrels)
