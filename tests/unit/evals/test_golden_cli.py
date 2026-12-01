import shutil
from pathlib import Path

import pytest

from quorum.cli import main

FIXTURES = Path(__file__).parents[2] / "fixtures" / "golden"
USAGE_ERROR = 2


@pytest.fixture
def datasets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "evals" / "datasets"
    root.mkdir(parents=True)
    shutil.copy(FIXTURES / "drafts.jsonl", root / "golden_drafts.jsonl")
    for name in ("golden_dev.jsonl", "golden_test.jsonl"):
        (root / name).write_bytes(b"")
    return root


def test_check_split_freeze_check_on_the_default_directory(
    datasets: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    codes = [
        main(["eval", "golden", "check"]),
        main(["eval", "golden", "split", "--test-fraction", "0.5"]),
        main(["eval", "golden", "freeze"]),
        main(["eval", "golden", "check", "--chunks", str(FIXTURES / "chunks.jsonl")]),
    ]

    out = capsys.readouterr()
    digest = (datasets / "golden_test.sha256").read_text().split()[0]
    assert codes == [0, 0, 0, 0]
    assert out.err == ""
    assert out.out.splitlines() == [
        "golden: ok, 10 drafts (8 accepted, 8 not split), 0 dev, 0 test, not frozen",
        "golden: 4 dev, 4 test",
        f"golden: froze golden_test.jsonl at {digest}",
        "golden: ok, 10 drafts (8 accepted, 0 not split), 4 dev, 4 test, frozen",
    ]


def test_check_lists_every_problem_on_stderr_and_exits_1(
    datasets: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    main(["eval", "golden", "split"])
    main(["eval", "golden", "freeze"])
    test = datasets / "golden_test.jsonl"
    test.write_text(test.read_text().replace("What fee does", "What charge does") + "\n")
    capsys.readouterr()

    code = main(["eval", "golden", "check"])

    err = capsys.readouterr().err.splitlines()
    assert code == 1
    assert err == [
        "golden: golden_test.jsonl:5: blank line",
        "golden: golden_test.jsonl: g-0007 differs from its record in golden_drafts.jsonl",
        "golden: golden_test.jsonl does not match golden_test.sha256: the frozen test set changed",
        "golden: 3 problem(s)",
    ]


def test_refreeze_prints_a_loud_warning(datasets: Path, capsys: pytest.CaptureFixture[str]) -> None:
    main(["eval", "golden", "split"])
    main(["eval", "golden", "freeze"])
    drafts = datasets / "golden_drafts.jsonl"
    drafts.write_text(drafts.read_text().replace("What fee does", "What charge does"))
    capsys.readouterr()

    refused = main(["eval", "golden", "split"])
    refused_err = capsys.readouterr().err
    split = main(["eval", "golden", "split", "--refreeze"])
    split_err = capsys.readouterr().err
    frozen = main(["eval", "golden", "freeze", "--refreeze"])
    freeze_err = capsys.readouterr().err

    assert (refused, split, frozen) == (1, 0, 0)
    assert refused_err.startswith("quorum: golden_test.jsonl is frozen")
    assert split_err.startswith("WARNING: golden_test.jsonl was refrozen.")
    assert freeze_err == split_err


def test_freeze_of_an_empty_test_set_fails_on_one_line(
    datasets: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["eval", "golden", "freeze", "--dir", str(datasets)])

    assert code == 1
    assert capsys.readouterr().err == (
        "quorum: golden_test.jsonl is empty; run quorum eval golden split before freezing\n"
    )


@pytest.mark.usefixtures("datasets")
@pytest.mark.parametrize("fraction", ["0", "1", "abc", "1/0"])
def test_split_rejects_a_bad_test_fraction(fraction: str) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["eval", "golden", "split", "--test-fraction", fraction])

    assert exit_info.value.code == USAGE_ERROR
