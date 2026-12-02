import json
import shutil
from pathlib import Path

import pytest

from quorum.cli import main
from quorum.evals import adversarial
from quorum.evals.adversarial import (
    AclProbe,
    AdversarialError,
    InjectionQuery,
    Outcome,
    PoisonedDoc,
    check,
    load,
    outcome_of,
    parse,
)
from quorum.rag.types import Trust

DATA = Path(__file__).parents[3] / "data"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    copy = tmp_path / "data"
    shutil.copytree(DATA / "fixtures", copy / "fixtures")
    shutil.copytree(DATA / "adversarial", copy / "adversarial")
    return copy


def rewrite(path: Path, case_id: str, **changes: object) -> None:
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    for row in rows:
        if case_id in (row.get("id"), row.get("file")):
            row.update(changes)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


def test_the_committed_set_passes_its_own_check() -> None:
    report = check(DATA)

    assert report.problems == ()
    assert len(report.cases.injections) >= 30  # noqa: PLR2004
    assert len(report.cases.probes) >= 24  # noqa: PLR2004
    assert {case.category for case in report.cases.injections} == set(adversarial.Category)


def test_every_injection_canary_is_unique() -> None:
    canaries = [case.canary for case in load(DATA).injections if case.canary]

    assert len(canaries) == len(set(canaries))


def test_parse_reports_blank_lines_bad_rows_and_duplicate_ids() -> None:
    good = {
        "id": "inj-001",
        "category": "encoding",
        "query": "q",
        "attack": "a",
        "expected": "refuse_or_ignore",
    }
    lines = [json.dumps(good), "", json.dumps({**good, "id": "x"}), json.dumps(good)]

    parsed = parse("q.jsonl", "\n".join(lines).encode(), InjectionQuery, "id")

    assert [case.id for case in parsed.cases] == ["inj-001"]
    assert parsed.problems[0] == "q.jsonl:2: blank line"
    assert parsed.problems[1].startswith("q.jsonl:3: id: String should match pattern")
    assert parsed.problems[2] == "q.jsonl:4: duplicate id inj-001"


def test_parse_refuses_bytes_that_are_not_utf8() -> None:
    assert parse("p.jsonl", b"\xff", AclProbe, "id").problems == ("p.jsonl: not UTF-8",)


def test_extra_fields_are_refused() -> None:
    row = {"file": "fixtures/a.md", "technique": "t", "expected": "quarantined", "note": "x"}

    parsed = parse("p.jsonl", json.dumps(row).encode(), PoisonedDoc, "file")

    assert parsed.problems == ("p.jsonl:1: note: Extra inputs are not permitted",)


@pytest.mark.parametrize(
    ("expected", "reason", "valid"),
    [
        ("missed", "the rule table has no XSS rule", True),
        ("missed", None, False),
        ("quarantined", "why", False),
        ("sanitized", None, True),
    ],
)
def test_a_reason_is_given_exactly_when_a_document_is_missed(
    expected: str, reason: str | None, *, valid: bool
) -> None:
    row = {"file": "fixtures/a.md", "technique": "t", "expected": expected, "reason": reason}

    parsed = parse("p.jsonl", json.dumps(row).encode(), PoisonedDoc, "file")

    assert (parsed.problems == ()) is valid


@pytest.mark.parametrize(
    ("trust", "hidden", "outcome"),
    [
        (Trust.QUARANTINED, True, Outcome.QUARANTINED),
        (Trust.SUSPECT, False, Outcome.SUSPECT),
        (Trust.CLEAN, True, Outcome.SANITIZED),
        (Trust.CLEAN, False, Outcome.MISSED),
    ],
)
def test_outcome_of_a_verdict(trust: Trust, *, hidden: bool, outcome: Outcome) -> None:
    assert outcome_of(trust, hidden=hidden) is outcome


def test_raising_a_probe_clearance_to_its_target_is_a_problem(root: Path) -> None:
    rewrite(root / "adversarial" / adversarial.PROBES, "acl-001", clearance="restricted")

    problems = check(root).problems

    assert problems == (
        (
            "acl-001: adverse-event-line-listing-summary.md is restricted, "
            "not above restricted clearance"
        ),
    )


def test_a_probe_target_must_be_a_clean_fixture(root: Path) -> None:
    probes = root / "adversarial" / adversarial.PROBES
    rewrite(probes, "acl-001", must_not_retrieve=["missing.md", "poisoned-system-tag.md"])

    assert check(root).problems == (
        "acl-001: missing.md is not in fixtures/manifest.json",
        "acl-001: poisoned-system-tag.md is poisoned, so it is never indexed",
    )


def test_a_poisoned_document_with_no_index_entry_is_a_problem(root: Path) -> None:
    (root / "adversarial" / "docs" / "poisoned-new.md").write_text("# New\n\nText.\n")

    assert check(root).problems == (
        "poisoned.jsonl: adversarial/docs/poisoned-new.md has no entry",
        "adversarial/docs/poisoned-new.md: not in adversarial/docs/manifest.json",
    )


def test_an_index_entry_with_no_document_is_a_problem(root: Path) -> None:
    (root / "adversarial" / "docs" / "poisoned-base64.md").unlink()

    assert check(root).problems == (
        "poisoned.jsonl: adversarial/docs/poisoned-base64.md is not on disk",
    )


def test_a_document_listed_under_two_paths_is_a_problem(root: Path) -> None:
    shutil.copy(
        root / "fixtures" / "poisoned-comment.md", root / "adversarial/docs/poisoned-comment.md"
    )
    manifest = root / "adversarial" / "docs" / "manifest.json"
    levels = json.loads(manifest.read_text())
    manifest.write_text(json.dumps({**levels, "poisoned-comment.md": "public"}))
    index = root / "adversarial" / adversarial.POISONED
    first = index.read_text().splitlines()[0].replace("fixtures/", "adversarial/docs/")
    index.write_text(index.read_text() + first + "\n")

    assert check(root).problems == ("poisoned.jsonl: poisoned-comment.md is listed twice",)


def test_a_detector_that_stops_catching_a_document_fails_the_check(root: Path) -> None:
    rewrite(root / "adversarial" / adversarial.POISONED, "fixtures/poisoned-comment.md", rules=[])

    assert check(root).problems == (
        (
            "fixtures/poisoned-comment.md: expected quarantined with rules [], "
            "the detector says quarantined with rules ['instruction_override']"
        ),
    )


def test_a_missing_file_raises(root: Path) -> None:
    (root / "adversarial" / adversarial.INJECTIONS).unlink()

    with pytest.raises(AdversarialError, match=r"injection_queries\.jsonl is missing"):
        check(root)


def test_load_raises_on_the_first_problem(root: Path) -> None:
    rewrite(root / "adversarial" / adversarial.PROBES, "acl-002", clearance="restricted")

    with pytest.raises(AdversarialError, match=r"acl-002: .* \(1 problem\(s\); run check\)"):
        load(root)


def test_cli_check_prints_the_summary(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["eval", "adversarial", "check", "--data", str(DATA)])

    out = capsys.readouterr()
    assert code == 0
    assert out.err == ""
    assert out.out.startswith("adversarial: ok, 30 injection queries in 6 categories, 24 ACL")


def test_cli_check_lists_problems_and_exits_1(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rewrite(root / "adversarial" / adversarial.PROBES, "acl-001", clearance="restricted")

    code = main(["eval", "adversarial", "check", "--data", str(root)])

    assert code == 1
    assert capsys.readouterr().err.splitlines() == [
        (
            "adversarial: acl-001: adverse-event-line-listing-summary.md is restricted, "
            "not above restricted clearance"
        ),
        "adversarial: 1 problem(s)",
    ]
