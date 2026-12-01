from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from quorum.evals.beir import BeirError, load_beir

MINI = Path(__file__).parents[2] / "fixtures" / "beir-mini"


def test_the_mini_fixture_loads_corpus_queries_and_qrels() -> None:
    dataset = load_beir(MINI)

    assert [doc.id for doc in dataset.corpus] == ["d1", "d2", "d3", "d4", "d5"]
    assert dataset.corpus[2].title == ""
    assert dataset.queries["q1"] == "Do statins reduce LDL cholesterol?"
    assert set(dataset.queries) == {"q1", "q2", "q3", "q4"}
    assert dataset.qrels == {"q1": {"d1": 1}, "q2": {"d3": 1, "d2": 0}, "q3": {"d5": 2}}


def write_parquet(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows), path)


def test_the_hugging_face_parquet_layout_loads_the_same_way(tmp_path: Path) -> None:
    write_parquet(
        tmp_path / "corpus" / "corpus-00000-of-00001.parquet",
        [{"_id": "1", "title": "T", "text": "body"}],
    )
    write_parquet(
        tmp_path / "queries" / "queries-00000-of-00001.parquet",
        [{"_id": "9", "title": "", "text": "a question"}],
    )
    qrels = tmp_path / "other" / "test.tsv"
    qrels.parent.mkdir()
    qrels.write_text("query-id\tcorpus-id\tscore\n9\t1\t1\n", encoding="utf-8")

    dataset = load_beir(tmp_path, qrels)

    assert [(d.id, d.title, d.text) for d in dataset.corpus] == [("1", "T", "body")]
    assert dataset.queries == {"9": "a question"}
    assert dataset.qrels == {"9": {"1": 1}}


def test_a_directory_with_no_corpus_names_what_it_expected(tmp_path: Path) -> None:
    with pytest.raises(BeirError, match=r"neither corpus\.jsonl nor corpus/\*\.parquet"):
        load_beir(tmp_path)


def test_a_record_without_text_is_refused(tmp_path: Path) -> None:
    (tmp_path / "corpus.jsonl").write_text('{"_id": "a"}\n', encoding="utf-8")
    (tmp_path / "queries.jsonl").write_text('{"_id": "q", "text": "x"}\n', encoding="utf-8")

    with pytest.raises(BeirError, match="without _id or text"):
        load_beir(tmp_path)


def test_broken_json_names_the_line(tmp_path: Path) -> None:
    (tmp_path / "corpus.jsonl").write_text('{"_id": "a", "text": "ok"}\n{nope\n', encoding="utf-8")

    with pytest.raises(BeirError, match=r"corpus\.jsonl:2 is not valid JSON"):
        load_beir(tmp_path)


def test_a_non_object_line_is_refused(tmp_path: Path) -> None:
    (tmp_path / "corpus.jsonl").write_text("[1]\n", encoding="utf-8")

    with pytest.raises(BeirError, match=r"corpus\.jsonl:1 is not a JSON object"):
        load_beir(tmp_path)


def test_a_malformed_qrels_line_names_the_line(tmp_path: Path) -> None:
    (tmp_path / "corpus.jsonl").write_text('{"_id": "a", "text": "ok"}\n', encoding="utf-8")
    (tmp_path / "queries.jsonl").write_text('{"_id": "q", "text": "x"}\n', encoding="utf-8")
    (tmp_path / "qrels").mkdir()
    (tmp_path / "qrels" / "test.tsv").write_text("q\ta\tnot-a-number\n", encoding="utf-8")

    with pytest.raises(BeirError, match=r"test\.tsv:1 is not query-id"):
        load_beir(tmp_path)


def test_qrels_that_name_an_unknown_query_are_refused(tmp_path: Path) -> None:
    (tmp_path / "corpus.jsonl").write_text('{"_id": "a", "text": "ok"}\n', encoding="utf-8")
    (tmp_path / "queries.jsonl").write_text('{"_id": "q", "text": "x"}\n', encoding="utf-8")
    (tmp_path / "qrels").mkdir()
    (tmp_path / "qrels" / "test.tsv").write_text("ghost\ta\t1\n", encoding="utf-8")

    with pytest.raises(BeirError, match="not in queries: ghost"):
        load_beir(tmp_path)


def test_a_missing_qrels_file_is_named(tmp_path: Path) -> None:
    (tmp_path / "corpus.jsonl").write_text('{"_id": "a", "text": "ok"}\n', encoding="utf-8")
    (tmp_path / "queries.jsonl").write_text('{"_id": "q", "text": "x"}\n', encoding="utf-8")

    with pytest.raises(BeirError, match=r"test\.tsv is missing"):
        load_beir(tmp_path)
