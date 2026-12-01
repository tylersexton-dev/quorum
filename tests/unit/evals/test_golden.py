import json
import shutil
from fractions import Fraction
from pathlib import Path
from random import Random
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from quorum.evals.golden import (
    DEV,
    DRAFTS,
    QUOTE_MIN,
    TEST,
    TEST_HASH,
    Evidence,
    GoldenError,
    GoldenFiles,
    GoldenQuestion,
    Kind,
    check,
    freeze,
    hash_line,
    parse,
    plan_split,
    serialize,
    split,
)

FIXTURES = Path(__file__).parents[2] / "fixtures" / "golden"
HALF = Fraction(1, 2)
ACCEPTED = {"status": "accepted", "reviewer": "a reviewer", "reviewed_at": "2026-12-01"}
QUOTE_A = {"doc_id": "fda-1", "quote": "a quote that is long enough to count"}
QUOTE_B = {"doc_id": "fda-2", "quote": "another quote that is long enough"}
VALID: dict[Kind, dict[str, Any]] = {
    Kind.SINGLE_HOP: {"reference_answer": "an answer", "evidence": [QUOTE_A]},
    Kind.MULTI_HOP: {
        "reference_answer": "an answer",
        "evidence": [QUOTE_A, QUOTE_B],
        "sub_questions": ["first?", "second?"],
    },
    Kind.NEAR_MISS: {"reference_answer": "an answer", "evidence": [QUOTE_A], "distractor": QUOTE_B},
    Kind.UNANSWERABLE: {},
}


def row(kind: Kind, question_id: str = "g-0001", **fields: object) -> dict[str, Any]:
    base = {
        "id": question_id,
        "kind": kind.value,
        "question": "a question?",
        "drafted_by": "claude-session",
        "review": ACCEPTED,
        **VALID[kind],
    }
    return {**base, **fields}


def make(kind: Kind, question_id: str = "g-0001", **fields: object) -> GoldenQuestion:
    return GoldenQuestion.model_validate(row(kind, question_id, **fields))


words = st.text(st.characters(categories=["L", "N", "P"]), min_size=1, max_size=12)
texts = st.lists(words, min_size=1, max_size=6).map(" ".join)
quotes = (
    st.lists(words, min_size=2, max_size=40).map(" ".join).filter(lambda q: len(q) >= QUOTE_MIN)
)
evidence = st.fixed_dictionaries(
    {"doc_id": st.integers(0, 99999).map(lambda n: f"fda-{n}"), "quote": quotes}
)


@st.composite
def questions(draw: st.DrawFn) -> GoldenQuestion:
    kind = draw(st.sampled_from(Kind))
    fields: dict[str, Any] = {"question": draw(texts)}
    if kind is not Kind.UNANSWERABLE:
        fields["reference_answer"] = draw(texts)
        fields["evidence"] = draw(st.lists(evidence, min_size=1, max_size=3))
    if kind is Kind.MULTI_HOP:
        fields["evidence"] = draw(st.lists(evidence, min_size=2, max_size=3))
        fields["sub_questions"] = draw(st.lists(texts, min_size=2, max_size=3))
    if kind is Kind.NEAR_MISS:
        fields["distractor"] = draw(evidence.filter(lambda e: e not in fields["evidence"]))
    number = draw(st.integers(0, 9999))
    return GoldenQuestion.model_validate({**row(kind, f"g-{number:04d}"), **fields})


question_sets = st.lists(questions(), max_size=12, unique_by=lambda q: q.id)


@given(question_sets)
def test_serialized_questions_parse_back_to_the_same_models(qs: list[GoldenQuestion]) -> None:
    parsed = parse("x.jsonl", serialize(qs))

    assert parsed.problems == ()
    assert parsed.questions == tuple(sorted(qs, key=lambda q: q.id))


@given(question_sets, st.randoms())
def test_serialization_and_its_hash_ignore_input_order(
    qs: list[GoldenQuestion], rng: Random
) -> None:
    shuffled = list(qs)
    rng.shuffle(shuffled)

    assert serialize(shuffled) == serialize(qs)
    assert hash_line(serialize(shuffled)) == hash_line(serialize(qs))
    assert serialize(parse("x.jsonl", serialize(qs)).questions) == serialize(qs)


def test_a_line_is_sorted_keys_json_with_no_trailing_whitespace() -> None:
    line = serialize([make(Kind.UNANSWERABLE)]).decode()

    assert line.endswith("}\n")
    assert list(json.loads(line)) == sorted(json.loads(line))


def test_quotes_are_stored_whitespace_normalized() -> None:
    spaced = {"doc_id": "fda-1", "quote": "  a quote\n that   is long enough  "}

    assert Evidence.model_validate(spaced).quote == "a quote that is long enough"


@pytest.mark.parametrize("kind", list(Kind))
def test_each_kind_has_a_valid_shape(kind: Kind) -> None:
    assert make(kind).kind is kind


@pytest.mark.parametrize(
    ("kind", "fields", "message"),
    [
        (Kind.UNANSWERABLE, {"reference_answer": "x"}, "needs reference_answer null"),
        (Kind.UNANSWERABLE, {"evidence": [QUOTE_A]}, "takes no evidence"),
        (Kind.UNANSWERABLE, {"distractor": QUOTE_A}, "takes no distractor"),
        (Kind.SINGLE_HOP, {"reference_answer": None}, "needs a reference_answer"),
        (Kind.SINGLE_HOP, {"evidence": []}, "needs at least 1 evidence"),
        (Kind.SINGLE_HOP, {"sub_questions": ["a?"]}, "takes no sub_questions"),
        (Kind.SINGLE_HOP, {"distractor": QUOTE_B}, "takes no distractor"),
        (Kind.MULTI_HOP, {"evidence": [QUOTE_A]}, "needs at least 2 evidence"),
        (Kind.MULTI_HOP, {"sub_questions": ["a?"]}, "needs at least 2 sub_questions"),
        (Kind.NEAR_MISS, {"distractor": None}, "needs a distractor"),
        (Kind.NEAR_MISS, {"distractor": QUOTE_A}, "repeats an evidence quote"),
        (Kind.SINGLE_HOP, {"id": "g-1"}, "id"),
        (Kind.SINGLE_HOP, {"evidence": [{"doc_id": "fda-x", "quote": "q" * 30}]}, "doc_id"),
        (Kind.SINGLE_HOP, {"evidence": [{"doc_id": "fda-1", "quote": " short "}]}, "got 5"),
        (Kind.SINGLE_HOP, {"evidence": [{"doc_id": "fda-1", "quote": "q" * 601}]}, "got 601"),
        (Kind.SINGLE_HOP, {"question": "   "}, "question"),
        (Kind.SINGLE_HOP, {"drafted_by": "gpt"}, "drafted_by"),
        (Kind.SINGLE_HOP, {"extra": 1}, "extra"),
        (Kind.SINGLE_HOP, {"review": {"status": "accepted"}}, "needs reviewer and reviewed_at"),
        (Kind.SINGLE_HOP, {"review": {"status": "rejected", "reviewer": "a"}}, "reviewed_at"),
    ],
)
def test_illegal_states_are_rejected(kind: Kind, fields: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        GoldenQuestion.model_validate(row(kind, **fields))


def test_questions_are_immutable() -> None:
    question = make(Kind.UNANSWERABLE)

    with pytest.raises(ValidationError):
        question.question = "changed?"


def test_parse_reports_each_bad_line_and_keeps_the_good_ones() -> None:
    good = serialize([make(Kind.UNANSWERABLE, "g-0001")]).decode()
    data = f"{good}\n{{not json\n{good}{json.dumps(row(Kind.SINGLE_HOP, evidence=[]))}\n"

    parsed = parse("f.jsonl", data.encode())

    assert [q.id for q in parsed.questions] == ["g-0001"]
    assert parsed.problems[0] == "f.jsonl:2: blank line"
    assert parsed.problems[1].startswith("f.jsonl:3: ")
    assert parsed.problems[2] == "f.jsonl:4: duplicate id g-0001"
    assert "needs at least 1 evidence" in parsed.problems[3]


def test_parse_rejects_bytes_that_are_not_utf8() -> None:
    assert parse("f.jsonl", b"\xff").problems == ("f.jsonl: not UTF-8",)


def ids(qs: tuple[GoldenQuestion, ...]) -> set[str]:
    return {q.id for q in qs}


@given(st.lists(questions(), max_size=40, unique_by=lambda q: q.id), st.sampled_from([1, 3, 5]))
def test_a_fresh_split_is_a_stratified_deterministic_partition(
    qs: list[GoldenQuestion], tenths: int
) -> None:
    fraction = Fraction(tenths, 10)
    plan = plan_split(qs, frozenset(), frozenset(), fraction, test_open=True)
    again = plan_split(list(reversed(qs)), frozenset(), frozenset(), fraction, test_open=True)

    assert ids(plan.dev) | ids(plan.test) == ids(tuple(qs))
    assert not ids(plan.dev) & ids(plan.test)
    assert (ids(again.dev), ids(again.test)) == (ids(plan.dev), ids(plan.test))
    for kind in Kind:
        total = sum(q.kind is kind for q in qs)
        in_test = sum(q.kind is kind for q in plan.test)
        assert in_test == int(fraction * total + HALF)


@given(question_sets)
def test_resplitting_its_own_output_changes_nothing(qs: list[GoldenQuestion]) -> None:
    plan = plan_split(qs, frozenset(), frozenset(), HALF, test_open=True)
    again = plan_split(
        qs, frozenset(ids(plan.dev)), frozenset(ids(plan.test)), HALF, test_open=True
    )

    assert serialize(again.dev) == serialize(plan.dev)
    assert serialize(again.test) == serialize(plan.test)


def test_a_closed_split_sends_new_questions_to_dev_and_drops_unaccepted_ones() -> None:
    rejected = {"status": "rejected", "reviewer": "a", "reviewed_at": "2026-12-01"}
    old = make(Kind.SINGLE_HOP, "g-0001")
    gone = make(Kind.SINGLE_HOP, "g-0002", review=rejected)
    new = make(Kind.SINGLE_HOP, "g-0003")

    plan = plan_split([old, gone, new], frozenset(), frozenset({"g-0001"}), HALF, test_open=False)

    assert (ids(plan.dev), ids(plan.test)) == ({"g-0003"}, {"g-0001"})


@pytest.fixture
def files(tmp_path: Path) -> GoldenFiles:
    shutil.copy(FIXTURES / "drafts.jsonl", tmp_path / DRAFTS)
    (tmp_path / DEV).write_bytes(b"")
    (tmp_path / TEST).write_bytes(b"")
    return GoldenFiles(tmp_path)


def test_the_committed_datasets_pass_the_check() -> None:
    report = check(GoldenFiles(Path(__file__).parents[3] / "evals" / "datasets"))

    assert report.problems == ()


def test_empty_files_pass_and_report_drafts_waiting_for_a_split(files: GoldenFiles) -> None:
    report = check(files)

    assert report.problems == ()
    assert (report.drafts, report.accepted, report.unsplit, report.frozen) == (10, 8, 8, False)


def test_split_then_freeze_passes_and_is_byte_stable(files: GoldenFiles) -> None:
    first = split(files, HALF)
    digest, replaced = freeze(files)
    before = {path.name: path.read_bytes() for path in files.root.iterdir()}
    second = split(files, HALF)

    assert (first.dev, first.test, first.refrozen) == (4, 4, False)
    assert {q.kind for q in parse(TEST, files.test.read_bytes()).questions} == set(Kind)
    assert (digest, replaced) == (hash_line(files.test.read_bytes()).split()[0], False)
    assert second == first
    assert {path.name: path.read_bytes() for path in files.root.iterdir()} == before
    report = check(files, FIXTURES / "chunks.jsonl")
    assert report.problems == ()
    assert (report.dev, report.test, report.unsplit, report.frozen) == (4, 4, 0, True)


def test_a_non_empty_test_file_without_a_hash_fails(files: GoldenFiles) -> None:
    split(files, HALF)

    assert check(files).problems == (
        f"{TEST} is not empty but {TEST_HASH} is missing; run quorum eval golden freeze",
    )


def frozen(files: GoldenFiles) -> GoldenFiles:
    split(files, HALF)
    freeze(files)
    return files


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))


def test_editing_the_frozen_test_set_fails_on_the_hash_alone(files: GoldenFiles) -> None:
    frozen(files)
    for path in (files.drafts, files.test):
        edit(path, "What fee does", "What charge does")

    assert check(files).problems == (
        f"{TEST} does not match {TEST_HASH}: the frozen test set changed",
    )


def test_a_test_question_that_drifts_from_its_draft_fails(files: GoldenFiles) -> None:
    frozen(files)
    edit(files.drafts, "What fee does", "What charge does")

    assert check(files).problems == (f"{TEST}: g-0007 differs from its record in {DRAFTS}",)


@pytest.mark.parametrize(
    ("content", "problem"),
    [
        ("0" * 64 + "  golden_test.jsonl\n", "the frozen test set changed"),
        ("not a hash\n", "is not one sha256sum line"),
    ],
)
def test_a_bad_hash_file_fails(files: GoldenFiles, content: str, problem: str) -> None:
    frozen(files).test_hash.write_text(content)

    assert len(check(files).problems) == 1
    assert problem in check(files).problems[0]


def test_dev_and_test_hold_only_accepted_canonical_disjoint_questions(files: GoldenFiles) -> None:
    drafts = parse(DRAFTS, files.drafts.read_bytes()).questions
    by_id = {q.id: q for q in drafts}
    files.dev.write_bytes(serialize([by_id["g-0010"], by_id["g-0001"]]))
    files.test.write_bytes(serialize([by_id["g-0001"]]) + serialize([by_id["g-0002"]])[:-1])

    problems = check(files).problems

    assert f"{DEV}: g-0010 is draft, not accepted" in problems
    assert f"g-0001 is in both {DEV} and {TEST}" in problems
    assert f"{TEST}: not in canonical form (sorted by id, sort_keys JSON lines)" in problems


def test_a_split_question_missing_from_the_ledger_fails(files: GoldenFiles) -> None:
    files.dev.write_bytes(serialize([make(Kind.UNANSWERABLE, "g-0099")]))

    assert check(files).problems == (f"{DEV}: g-0099 differs from its record in {DRAFTS}",)


def test_a_missing_file_is_an_error(files: GoldenFiles) -> None:
    files.dev.unlink()

    with pytest.raises(GoldenError, match=r"golden_dev\.jsonl is missing"):
        check(files)


def test_chunks_report_every_quote_that_is_not_in_its_document(
    files: GoldenFiles, tmp_path: Path
) -> None:
    chunks = tmp_path / "chunks.jsonl"
    lines = (FIXTURES / "chunks.jsonl").read_text().splitlines()
    chunks.write_text("\n".join([lines[0], "[1]", "{oops", lines[2]]) + "\n")

    problems = check(files, chunks).problems

    assert problems == (
        "chunks.jsonl:2: needs string doc_id and text",
        "chunks.jsonl:3: not valid JSON",
        "g-0002: evidence 1 is not in any chunk of fda-1002",
        "g-0004: evidence 1 is not in any chunk of fda-1002",
        "g-0005: distractor is not in any chunk of fda-1002",
    )


def test_chunks_report_a_document_with_no_chunks(files: GoldenFiles, tmp_path: Path) -> None:
    chunks = tmp_path / "chunks.jsonl"
    chunks.write_bytes(b"\xff")

    problems = check(files, chunks).problems

    assert problems[0] == "chunks.jsonl: not UTF-8"
    assert "g-0001: evidence 1 cites fda-1001, which has no chunks in chunks.jsonl" in problems


def test_split_refuses_to_change_a_frozen_test_set(files: GoldenFiles) -> None:
    frozen(files)
    edit(files.drafts, "What fee does", "What charge does")
    before = files.test.read_bytes()

    with pytest.raises(GoldenError, match=r"ledger records changed \(g-0007\); pass --refreeze"):
        split(files, HALF)
    assert files.test.read_bytes() == before


def test_split_refuses_a_tampered_frozen_test_set(files: GoldenFiles) -> None:
    frozen(files)
    edit(files.test, "What fee does", "What charge does")

    with pytest.raises(GoldenError, match=r"does not match golden_test\.sha256"):
        split(files, HALF)


def test_after_freeze_new_accepted_questions_go_to_dev_only(files: GoldenFiles) -> None:
    frozen(files)
    test_before = files.test.read_bytes()
    edit(files.drafts, '"status": "draft"', '"status": "accepted"')
    edit(
        files.drafts,
        '"reviewed_at": null, "reviewer": null',
        '"reviewed_at": "2026-12-01", "reviewer": "r"',
    )

    result = split(files, HALF)

    assert (result.dev, result.test, result.refrozen) == (5, 4, False)
    assert files.test.read_bytes() == test_before
    assert check(files).problems == ()


def test_refreeze_rewrites_the_test_set_and_its_hash(files: GoldenFiles) -> None:
    frozen(files)
    edit(files.drafts, "What fee does", "What charge does")

    result = split(files, HALF, refreeze=True)

    assert result.refrozen
    assert check(files).problems == ()
    assert "What charge does" in files.test.read_text()


def test_split_without_a_freeze_never_writes_a_hash(files: GoldenFiles) -> None:
    assert not split(files, HALF, refreeze=True).refrozen
    assert not files.test_hash.exists()


@pytest.mark.parametrize("fraction", [Fraction(0), Fraction(1)])
def test_split_needs_a_fraction_strictly_between_0_and_1(
    files: GoldenFiles, fraction: Fraction
) -> None:
    with pytest.raises(GoldenError, match="between 0 and 1"):
        split(files, fraction)


def test_split_stops_on_an_invalid_ledger(files: GoldenFiles) -> None:
    files.drafts.write_text("{}\n")

    with pytest.raises(GoldenError, match=r"golden_drafts.jsonl:1: .*run check\)"):
        split(files, HALF)


def test_freeze_refuses_an_empty_test_set(files: GoldenFiles) -> None:
    with pytest.raises(GoldenError, match="is empty"):
        freeze(files)
    assert not files.test_hash.exists()


def test_freeze_refuses_to_replace_a_hash_without_refreeze(files: GoldenFiles) -> None:
    frozen(files)
    edit(files.test, "What fee does", "What charge does")

    with pytest.raises(GoldenError, match="already exists"):
        freeze(files)
    digest, replaced = freeze(files, refreeze=True)

    assert replaced
    assert digest in files.test_hash.read_text()
    assert check(files).problems == (f"{TEST}: g-0007 differs from its record in {DRAFTS}",)
