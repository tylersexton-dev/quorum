import json
import shutil
from pathlib import Path

import pytest

from quorum.cli import main

FIXTURES = Path(__file__).parents[2] / "fixtures"
USAGE_ERROR = 2


@pytest.fixture
def args(tmp_path: Path) -> list[str]:
    shutil.copy(FIXTURES / "golden" / "drafts.jsonl", tmp_path / "golden_drafts.jsonl")
    shutil.copy(FIXTURES / "calibration" / "judge_calibration.jsonl", tmp_path)
    return [
        "eval",
        "calibration",
        "check",
        "--dir",
        str(tmp_path),
        "--sources",
        str(FIXTURES / "calibration" / "sources.json"),
        "--chunks",
        str(FIXTURES / "golden" / "chunks.jsonl"),
    ]


def test_check_prints_counts_and_disagreements(
    args: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(args)

    out = capsys.readouterr()
    assert code == 0
    assert out.err == ""
    assert out.out.splitlines() == [
        (
            "calibration: ok, 9 pairs (2 grounded, 7 ungrounded by construction), "
            "1 labeled, 8 unlabeled, 1 disagreement(s)"
        ),
        (
            "calibration: by construction: grounded 2, wrong_number 1, unsupported_claim 1, "
            "swapped_citation 1, dropped_condition 1, draft_as_final 1, answered_unanswerable 1, "
            "partial_coverage 1"
        ),
        "calibration: by kind: single_hop 4, multi_hop 2, near_miss 2, unanswerable 1",
        (
            "calibration: c-0009 is grounded, intended grounded, labeled ungrounded "
            "by fixture-reviewer"
        ),
    ]


def test_check_lists_every_problem_on_stderr_and_exits_1(
    args: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "judge_calibration.jsonl"
    text = path.read_text()
    broken = text.replace('"intended_label": "ungrounded"', '"intended_label": "grounded"', 1)
    path.write_text(broken.replace("report within 60 days", "report within 90 days", 1))

    code = main(args)

    err = capsys.readouterr().err.splitlines()
    assert code == 1
    assert err == [
        (
            "calibration: judge_calibration.jsonl:2: Value error, "
            "intended_label must be ungrounded for wrong_number"
        ),
        "calibration: c-0001: grounded must cite exactly the question's evidence quotes (g-0001)",
        "calibration: c-0001: citation 1 is not in any chunk of fda-1001",
        "calibration: 3 problem(s)",
    ]


def test_export_blind_writes_the_view_and_says_so(
    args: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "blind.json"

    code = main(["eval", "calibration", "export", "--blind", "--out", str(out), *args[3:5]])

    assert code == 0
    assert capsys.readouterr().out == f"calibration: wrote 9 pairs to {out}, blind\n"
    assert [entry["id"] for entry in json.loads(out.read_text())["pairs"]].count("c-0009") == 1


def test_export_needs_the_blind_flag(args: list[str], tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["eval", "calibration", "export", "--out", str(tmp_path / "x.json"), *args[3:5]])

    assert exit_info.value.code == USAGE_ERROR
