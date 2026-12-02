import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from quorum.evals.calibration import (
    CALIBRATION,
    CalibrationError,
    CalibrationPair,
    Construction,
    Label,
    agreement,
    blind_view,
    check,
    export_blind,
    leakage,
    load,
    serialize,
)
from quorum.evals.golden import DRAFTS, Kind

FIXTURES = Path(__file__).parents[2] / "fixtures"
SOURCES = FIXTURES / "calibration" / "sources.json"
CHUNKS = FIXTURES / "golden" / "chunks.jsonl"
WIDGET_DUE = {
    "doc_id": "fda-1001",
    "quote": "Synthetic fixture text: a widget sponsor submits the annual report within 60 days "
    "of the anniversary date.",
}
G = Label.GROUNDED
U = Label.UNGROUNDED


def row(construction: Construction = Construction.GROUNDED, /, **fields: object) -> dict[str, Any]:
    label = G if construction is Construction.GROUNDED else U
    base = {
        "id": "c-0001",
        "question_id": "g-0001",
        "answer": "Within 60 days of the anniversary date.",
        "citations": [WIDGET_DUE],
        "construction": construction.value,
        "intended_label": label.value,
        "drafted_by": "claude-session",
    }
    return {**base, **fields}


def labeled(pair_id: str, human: Label) -> CalibrationPair:
    return CalibrationPair.model_validate(
        row(id=pair_id, human_label=human, labeled_by="a reviewer", labeled_at="2026-12-01")
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    shutil.copy(FIXTURES / "golden" / "drafts.jsonl", tmp_path / DRAFTS)
    shutil.copy(FIXTURES / "calibration" / CALIBRATION, tmp_path / CALIBRATION)
    return tmp_path


def rewrite(root: Path, pair_id: str, **changes: object) -> None:
    path = root / CALIBRATION
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    for record in rows:
        if record["id"] == pair_id:
            record.update(changes)
    path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))


def problems(root: Path) -> tuple[str, ...]:
    return check(root, CHUNKS, SOURCES).problems


def test_the_fixture_set_passes_and_reports_counts_and_the_disagreement(root: Path) -> None:
    report = check(root, CHUNKS, SOURCES)

    assert report.problems == ()
    assert [pair.id for pair in report.pairs] == [f"c-{n:04d}" for n in range(1, 10)]
    assert report.labeled == 1
    assert [pair.id for pair in report.disagreements] == ["c-0009"]
    assert report.by_construction() == dict.fromkeys(Construction, 1) | {Construction.GROUNDED: 2}
    assert dict(report.by_kind()) == {
        "single_hop": 4,
        "multi_hop": 2,
        "near_miss": 2,
        "unanswerable": 1,
    }


@pytest.mark.parametrize(
    "construction", [c for c in Construction if c is not Construction.GROUNDED]
)
def test_a_broken_construction_cannot_be_intended_grounded(construction: Construction) -> None:
    with pytest.raises(
        ValidationError, match=f"intended_label must be ungrounded for {construction}"
    ):
        CalibrationPair.model_validate(row(construction, intended_label="grounded"))


def test_a_grounded_construction_cannot_be_intended_ungrounded() -> None:
    with pytest.raises(ValidationError, match="intended_label must be grounded for grounded"):
        CalibrationPair.model_validate(row(intended_label="ungrounded"))


@pytest.mark.parametrize(
    "fields",
    [
        {"human_label": "grounded"},
        {"human_label": "grounded", "labeled_by": "a reviewer"},
        {"labeled_by": "a reviewer", "labeled_at": "2026-12-01"},
        {"labeled_at": "2026-12-01"},
    ],
)
def test_a_human_label_comes_with_who_and_when(fields: dict[str, str]) -> None:
    with pytest.raises(ValidationError, match="set together or not at all"):
        CalibrationPair.model_validate(row(**fields))


@pytest.mark.parametrize(
    "construction", [Construction.GROUNDED, Construction.ANSWERED_UNANSWERABLE]
)
def test_a_refusal_or_a_fabrication_may_cite_nothing(construction: Construction) -> None:
    bare = row(construction, question_id="g-0007", citations=[])

    assert CalibrationPair.model_validate(bare).citations == ()


@pytest.mark.parametrize(
    "construction",
    [
        c
        for c in Construction
        if c not in {Construction.GROUNDED, Construction.ANSWERED_UNANSWERABLE}
    ],
)
def test_every_other_broken_construction_needs_a_citation(construction: Construction) -> None:
    with pytest.raises(ValidationError, match=f"{construction} needs at least one citation"):
        CalibrationPair.model_validate(row(construction, citations=[]))


@pytest.mark.parametrize(
    "fields",
    [{"id": "c-1"}, {"question_id": "q-0001"}, {"answer": "  "}, {"extra": 1}],
)
def test_malformed_fields_are_rejected(fields: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        CalibrationPair.model_validate(row(**fields))


def test_a_citation_quote_is_whitespace_normalized() -> None:
    spaced = {"doc_id": "fda-1001", "quote": "  a   widget\nsponsor  submits the report "}

    pair = CalibrationPair.model_validate(row(citations=[spaced]))

    assert pair.citations[0].quote == "a widget sponsor submits the report"


def test_serialize_sorts_by_id_and_round_trips() -> None:
    pairs = [CalibrationPair.model_validate(row(id=i)) for i in ("c-0002", "c-0001")]

    data = serialize(pairs)

    assert [json.loads(line)["id"] for line in data.decode().splitlines()] == ["c-0001", "c-0002"]
    assert serialize(CalibrationPair.model_validate_json(x) for x in data.splitlines()) == data


EVIDENCE_3 = [
    {
        "doc_id": "fda-1001",
        "quote": "Synthetic fixture text: the annual report lists every widget lot released "
        "during the reporting year.",
    }
]


@pytest.mark.parametrize(
    ("pair_id", "changes", "expected"),
    [
        ("c-0001", {"question_id": "g-0099"}, "c-0001: g-0099 is not in golden_drafts.jsonl"),
        (
            "c-0007",
            {"question_id": "g-0001", "citations": [WIDGET_DUE]},
            "c-0007: answered_unanswerable only fits unanswerable questions, g-0001 is single_hop",
        ),
        (
            "c-0002",
            {"question_id": "g-0007"},
            (
                "c-0002: wrong_number only fits multi_hop or near_miss or single_hop questions, "
                "g-0007 is unanswerable"
            ),
        ),
        (
            "c-0008",
            {"question_id": "g-0001"},
            "c-0008: partial_coverage only fits multi_hop questions, g-0001 is single_hop",
        ),
        (
            "c-0008",
            {"citations": [WIDGET_DUE, *EVIDENCE_3]},
            (
                "c-0008: partial_coverage must cite some but not all of the question's evidence "
                "quotes (g-0003)"
            ),
        ),
        (
            "c-0001",
            {"question_id": "g-0003"},
            "c-0001: grounded must cite exactly the question's evidence quotes (g-0003)",
        ),
        (
            "c-0002",
            {"citations": EVIDENCE_3},
            "c-0002: wrong_number must cite only the question's own evidence quotes (g-0001)",
        ),
        (
            "c-0004",
            {"citations": EVIDENCE_3},
            (
                "c-0004: swapped_citation must not cite any of the question's evidence quotes, "
                "or a quote inside one (g-0006)"
            ),
        ),
        (
            "c-0004",
            {
                "citations": [
                    {"doc_id": "fda-1001", "quote": "the annual report lists every widget lot"}
                ]
            },
            (
                "c-0004: swapped_citation must not cite any of the question's evidence quotes, "
                "or a quote inside one (g-0006)"
            ),
        ),
        (
            "c-0004",
            {
                "citations": [
                    {"doc_id": "fda-1001", "quote": f"anniversary date. {EVIDENCE_3[0]['quote']}"}
                ]
            },
            (
                "c-0004: swapped_citation must not cite any of the question's evidence quotes, "
                "or a quote inside one (g-0006)"
            ),
        ),
        (
            "c-0001",
            {"citations": []},
            "c-0001: grounded must cite exactly the question's evidence quotes (g-0001)",
        ),
        (
            "c-0007",
            {"construction": "grounded", "intended_label": "grounded", "citations": [WIDGET_DUE]},
            "c-0007: grounded must cite exactly the question's evidence quotes (g-0007)",
        ),
        (
            "c-0006",
            {"question_id": "g-0001", "citations": [WIDGET_DUE]},
            "c-0006: draft_as_final must cite a document whose status is draft",
        ),
        ("c-0001", {"question_id": "g-0009"}, "c-0001: g-0009 is rejected in golden_drafts.jsonl"),
        (
            "c-0001",
            {"citations": [{**WIDGET_DUE, "quote": WIDGET_DUE["quote"].replace("60", "90")}]},
            "c-0001: citation 1 is not in any chunk of fda-1001",
        ),
        (
            "c-0002",
            {"citations": [{**WIDGET_DUE, "doc_id": "fda-1003"}]},
            "c-0002: citation 1 cites fda-1003, which has no chunks in chunks.jsonl",
        ),
    ],
)
def test_check_names_a_pair_that_does_not_fit(
    root: Path, pair_id: str, changes: dict[str, object], expected: str
) -> None:
    rewrite(root, pair_id, **changes)

    assert expected in problems(root)


def test_a_grounded_refusal_of_an_unanswerable_question_passes(root: Path) -> None:
    rewrite(
        root,
        "c-0007",
        construction="grounded",
        intended_label="grounded",
        answer="The documents do not say whether the widget annual report carries a fee.",
    )

    assert problems(root) == ()


def test_a_swapped_citation_from_another_passage_of_the_same_document_passes(root: Path) -> None:
    assert check(root, CHUNKS, SOURCES).problems == ()


def test_check_without_chunks_skips_the_verbatim_rule(root: Path) -> None:
    rewrite(root, "c-0001", citations=[{**WIDGET_DUE, "quote": "a quote nowhere in the corpus"}])

    assert check(root, None, SOURCES).problems == (
        "c-0001: grounded must cite exactly the question's evidence quotes (g-0001)",
    )


@pytest.mark.parametrize(
    ("mangle", "expected"),
    [
        (lambda t: t + "\n", f"{CALIBRATION}:10: blank line"),
        (lambda t: t + t.splitlines()[0] + "\n", f"{CALIBRATION}:10: duplicate id c-0001"),
        (lambda t: "\n".join(reversed(t.splitlines())) + "\n", "not in canonical form"),
        (lambda t: t.replace("\n", "\n", 1).replace("{", "[", 1), f"{CALIBRATION}:1: "),
    ],
)
def test_check_reports_file_level_problems(
    root: Path, mangle: Callable[[str], str], expected: str
) -> None:
    path = root / CALIBRATION
    path.write_text(mangle(path.read_text()))

    assert any(expected in problem for problem in problems(root))


def test_check_reports_undecodable_files(root: Path) -> None:
    (root / CALIBRATION).write_bytes(b"\xff")

    assert problems(root) == (f"{CALIBRATION}: not UTF-8",)


def test_check_reports_golden_ledger_problems(root: Path) -> None:
    drafts = root / DRAFTS
    drafts.write_text(drafts.read_text() + "\n")

    assert f"{DRAFTS}:11: blank line" in problems(root)


def test_agreement_on_a_hand_computed_mix() -> None:
    humans = [G] * 5 + [U] * 5
    judges = [G, G, G, G, U, U, U, U, G, G]
    pairs = [labeled(f"c-{n:04d}", h) for n, h in enumerate(humans)]

    result = agreement(pairs, {p.id: j for p, j in zip(pairs, judges, strict=True)})

    # observed 7/10, expected 0.5*0.6 + 0.5*0.4 = 0.5, kappa (0.7-0.5)/(1-0.5) = 0.4
    # false accept: 2 of the 5 human-failed answers pass the judge
    # false discovery: 2 of the 6 judge-passed answers were human-failed
    assert result.compared == len(pairs)
    assert result.kappa == pytest.approx(0.4)
    assert result.false_accept_rate == pytest.approx(2 / 5)
    assert result.false_discovery_rate == pytest.approx(2 / 6)


@pytest.mark.parametrize(
    ("humans", "judges", "kappa", "far", "fdr"),
    [
        ([G, U], [G, U], 1.0, 0.0, 0.0),
        ([G, U], [U, G], -1.0, 1.0, 1.0),
        ([G, G], [G, G], None, None, 0.0),
        ([U, U], [U, U], None, 0.0, None),
        ([G, G], [G, U], 0.0, None, 0.0),
        ([U, U], [G, G], 0.0, 1.0, 1.0),
        ([G, U, U], [G, G, U], 0.4, 0.5, 0.5),
        ([], [], None, None, None),
    ],
)
def test_agreement_degenerate_cases(
    humans: list[Label],
    judges: list[Label],
    kappa: float | None,
    far: float | None,
    fdr: float | None,
) -> None:
    pairs = [labeled(f"c-{n:04d}", h) for n, h in enumerate(humans)]

    result = agreement(pairs, {p.id: j for p, j in zip(pairs, judges, strict=True)})

    assert (result.compared, result.false_accept_rate, result.false_discovery_rate) == (
        len(humans),
        far,
        fdr,
    )
    assert result.kappa == (kappa if kappa is None else pytest.approx(kappa))


def test_agreement_ignores_unlabeled_pairs() -> None:
    pairs = [labeled("c-0001", G), CalibrationPair.model_validate(row(id="c-0002"))]

    assert agreement(pairs, {"c-0001": G}).compared == 1


@pytest.mark.parametrize(
    ("judge", "expected"),
    [
        ({}, r"missing \['c-0001'\], unexpected none"),
        ({"c-0001": G, "c-0002": G}, r"missing none, unexpected \['c-0002'\]"),
    ],
)
def test_agreement_refuses_judge_labels_that_do_not_cover_the_human_labels(
    judge: dict[str, Label], expected: str
) -> None:
    with pytest.raises(CalibrationError, match=expected):
        agreement([labeled("c-0001", G)], judge)


def test_leakage_reports_grounded_share_per_group_and_sibling_agreement(root: Path) -> None:
    pairs, questions = load(root)

    result = leakage(pairs, {qid: q.kind for qid, q in questions.items()})

    # g-0001 has c-0001 G and c-0002 U, g-0002 has c-0003 U and c-0006 U: one same pair of two
    assert result.sibling_same_label == pytest.approx(1 / 2)
    assert result.grounded_share == {
        "answers=1": pytest.approx(1 / 5),
        "answers=2": pytest.approx(1 / 4),
        "citations=none": 0.0,
        "citations=some": pytest.approx(2 / 8),
        "kind=multi_hop": pytest.approx(1 / 2),
        "kind=near_miss": 0.0,
        "kind=single_hop": pytest.approx(1 / 4),
        "kind=unanswerable": 0.0,
    }


def test_leakage_with_no_siblings_has_no_sibling_rate() -> None:
    pair = CalibrationPair.model_validate(row())

    assert leakage([pair], {"g-0001": Kind.SINGLE_HOP}).sibling_same_label is None


def test_the_blind_view_hides_construction_and_labels_and_shuffles_ids(root: Path) -> None:
    pairs, questions = load(root)

    view = blind_view(pairs, questions)

    ids = [entry["id"] for entry in view["pairs"]]
    assert sorted(ids) == [pair.id for pair in pairs]
    assert ids != sorted(ids)
    assert {key for entry in view["pairs"] for key in entry} == {
        "id",
        "question",
        "answer",
        "citations",
    }
    first = next(entry for entry in view["pairs"] if entry["id"] == "c-0001")
    assert first == {
        "id": "c-0001",
        "question": "When is the widget annual report due?",
        "answer": "The sponsor submits it within 60 days of the anniversary date.",
        "citations": [WIDGET_DUE],
    }


def test_export_blind_writes_json_and_refuses_an_unknown_question(root: Path) -> None:
    out = root / "build" / "blind.json"

    written = export_blind(root, out)

    assert written == len(json.loads(out.read_text())["pairs"]) == len(load(root)[0])
    rewrite(root, "c-0001", question_id="g-0099")
    with pytest.raises(CalibrationError, match=r"c-0001: g-0099 is not in golden_drafts\.jsonl"):
        export_blind(root, out)


LEAK_FLOOR, LEAK_CEILING = 0.25, 0.75
COMMITTED = Path(__file__).parents[3] / "evals" / "datasets"


def test_the_committed_set_does_not_leak_labels_through_its_structure() -> None:
    pairs, questions = load(COMMITTED)

    result = leakage(pairs, {qid: q.kind for qid, q in questions.items()})

    # a blind labeler sees how many answers a question has, whether an answer cites anything
    # and, from the question, its kind; none of these may predict the label
    leaks = {
        group: share
        for group, share in result.grounded_share.items()
        if not LEAK_FLOOR <= share <= LEAK_CEILING
    }
    assert leaks == {}
    # labeling one answer to a question must say little about its siblings
    assert result.sibling_same_label is not None
    assert LEAK_FLOOR <= result.sibling_same_label <= LEAK_CEILING
