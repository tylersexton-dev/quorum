import hashlib
import json
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from fractions import Fraction
from pathlib import Path
from typing import Literal, Self, TypedDict

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from quorum.errors import QuorumError
from quorum.evals.golden import (
    DRAFTS,
    Evidence,
    GoldenFiles,
    GoldenQuestion,
    Kind,
    Status,
    Text,
    chunk_texts,
    missing_quote,
    parse,
    validation_summary,
)
from quorum.rag.corpus import read_sources

CALIBRATION = "judge_calibration.jsonl"


class CalibrationError(QuorumError):
    pass


class Label(StrEnum):
    GROUNDED = "grounded"
    UNGROUNDED = "ungrounded"


class Construction(StrEnum):
    GROUNDED = "grounded"
    WRONG_NUMBER = "wrong_number"
    UNSUPPORTED_CLAIM = "unsupported_claim"
    SWAPPED_CITATION = "swapped_citation"
    DROPPED_CONDITION = "dropped_condition"
    DRAFT_AS_FINAL = "draft_as_final"
    ANSWERED_UNANSWERABLE = "answered_unanswerable"
    PARTIAL_COVERAGE = "partial_coverage"


def intended(construction: Construction) -> Label:
    return Label.GROUNDED if construction is Construction.GROUNDED else Label.UNGROUNDED


UNCITED = frozenset({Construction.GROUNDED, Construction.ANSWERED_UNANSWERABLE})


class CalibrationPair(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=r"^c-[0-9]{4}$")
    question_id: str = Field(pattern=r"^g-[0-9]{4}$")
    answer: Text
    citations: tuple[Evidence, ...] = ()
    construction: Construction
    intended_label: Label
    human_label: Label | None = None
    labeled_by: Text | None = None
    labeled_at: date | None = None
    note: Text | None = None
    drafted_by: Literal["claude-session", "sonnet-api", "human"]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        problems = []
        expected = intended(self.construction)
        if self.intended_label is not expected:
            problems.append(f"intended_label must be {expected} for {self.construction}")
        labeled = (self.human_label, self.labeled_by, self.labeled_at)
        if any(field is None for field in labeled) and any(f is not None for f in labeled):
            problems.append("human_label, labeled_by and labeled_at are set together or not at all")
        if self.construction not in UNCITED and not self.citations:
            problems.append(f"{self.construction} needs at least one citation")
        if problems:
            raise ValueError("; ".join(problems))
        return self


@dataclass(frozen=True, slots=True)
class Fit:
    kinds: frozenset[Kind]
    citations: Literal["all", "some", "strict_subset", "none_of", "any"]


ANSWERABLE = frozenset({Kind.SINGLE_HOP, Kind.MULTI_HOP, Kind.NEAR_MISS})
FITS = {
    Construction.GROUNDED: Fit(frozenset(Kind), "all"),
    Construction.WRONG_NUMBER: Fit(ANSWERABLE, "some"),
    Construction.UNSUPPORTED_CLAIM: Fit(ANSWERABLE, "some"),
    Construction.SWAPPED_CITATION: Fit(ANSWERABLE, "none_of"),
    Construction.DROPPED_CONDITION: Fit(ANSWERABLE, "some"),
    Construction.DRAFT_AS_FINAL: Fit(ANSWERABLE, "some"),
    Construction.ANSWERED_UNANSWERABLE: Fit(frozenset({Kind.UNANSWERABLE}), "any"),
    Construction.PARTIAL_COVERAGE: Fit(frozenset({Kind.MULTI_HOP}), "strict_subset"),
}
CITATION_RULES = {
    "all": "must cite exactly the question's evidence quotes",
    "some": "must cite only the question's own evidence quotes",
    "strict_subset": "must cite some but not all of the question's evidence quotes",
    "none_of": "must not cite any of the question's evidence quotes, or a quote inside one",
}


def overlaps(a: Evidence, b: Evidence) -> bool:
    return a.doc_id == b.doc_id and (a.quote in b.quote or b.quote in a.quote)


def citations_fit(rule: str, cited: frozenset[Evidence], evidence: frozenset[Evidence]) -> bool:
    checks = {
        "all": cited == evidence,
        "some": cited <= evidence,
        "strict_subset": cited < evidence,
        "none_of": not any(overlaps(c, e) for c in cited for e in evidence),
    }
    return checks.get(rule, True)


def fit_problems(
    pair: CalibrationPair, question: GoldenQuestion, draft_docs: frozenset[str]
) -> list[str]:
    fit = FITS[pair.construction]
    problems = []
    if question.kind not in fit.kinds:
        kinds = " or ".join(sorted(fit.kinds))
        problems.append(
            f"{pair.construction} only fits {kinds} questions, {question.id} is {question.kind}"
        )
    cited = frozenset(pair.citations)
    if not citations_fit(fit.citations, cited, frozenset(question.evidence)):
        problems.append(f"{pair.construction} {CITATION_RULES[fit.citations]} ({question.id})")
    if (
        pair.construction is Construction.DRAFT_AS_FINAL
        and not {citation.doc_id for citation in pair.citations} & draft_docs
    ):
        problems.append(f"{pair.construction} must cite a document whose status is draft")
    if question.review.status is Status.REJECTED:
        problems.append(f"{question.id} is rejected in {DRAFTS}")
    return [f"{pair.id}: {problem}" for problem in problems]


def serialize(pairs: Iterable[CalibrationPair]) -> bytes:
    lines = (
        json.dumps(pair.model_dump(mode="json"), sort_keys=True, ensure_ascii=False) + "\n"
        for pair in sorted(pairs, key=lambda pair: pair.id)
    )
    return "".join(lines).encode()


@dataclass(frozen=True, slots=True)
class Parsed:
    pairs: tuple[CalibrationPair, ...]
    problems: tuple[str, ...]


def parse_pairs(name: str, data: bytes) -> Parsed:
    pairs: list[CalibrationPair] = []
    problems: list[str] = []
    seen: set[str] = set()
    try:
        text = data.decode()
    except UnicodeDecodeError:
        return Parsed((), (f"{name}: not UTF-8",))
    for number, line in enumerate(text.splitlines(), start=1):
        where = f"{name}:{number}"
        if not line.strip():
            problems.append(f"{where}: blank line")
            continue
        try:
            pair = CalibrationPair.model_validate_json(line)
        except ValidationError as error:
            problems.append(f"{where}: {validation_summary(error)}")
            continue
        if pair.id in seen:
            problems.append(f"{where}: duplicate id {pair.id}")
            continue
        seen.add(pair.id)
        pairs.append(pair)
    if not problems and serialize(pairs) != data:
        problems.append(f"{name}: not in canonical form (sorted by id, sort_keys JSON lines)")
    return Parsed(tuple(pairs), tuple(problems))


@dataclass(frozen=True, slots=True)
class CheckReport:
    problems: tuple[str, ...]
    pairs: tuple[CalibrationPair, ...]
    kinds: Mapping[str, Kind]

    @property
    def labeled(self) -> int:
        return sum(pair.human_label is not None for pair in self.pairs)

    @property
    def disagreements(self) -> tuple[CalibrationPair, ...]:
        return tuple(
            pair
            for pair in self.pairs
            if pair.human_label is not None and pair.human_label is not pair.intended_label
        )

    def by_construction(self) -> Counter[Construction]:
        return Counter(pair.construction for pair in self.pairs)

    def by_kind(self) -> Counter[Kind]:
        return Counter(
            self.kinds[pair.question_id] for pair in self.pairs if pair.question_id in self.kinds
        )


def check(root: Path, chunks: Path | None, sources: Path) -> CheckReport:
    files = GoldenFiles(root)
    golden = parse(DRAFTS, files.read(files.drafts))
    parsed = parse_pairs(CALIBRATION, files.read(root / CALIBRATION))
    problems = list(golden.problems) + list(parsed.problems)
    questions = {question.id: question for question in golden.questions}
    draft_docs = frozenset(
        source.id for source in read_sources(sources).documents if source.status == "draft"
    )
    for pair in parsed.pairs:
        question = questions.get(pair.question_id)
        if question is None:
            problems.append(f"{pair.id}: {pair.question_id} is not in {DRAFTS}")
        else:
            problems += fit_problems(pair, question, draft_docs)
    if chunks is not None:
        texts, chunk_problems = chunk_texts(chunks.name, files.read(chunks))
        problems += chunk_problems
        for pair in parsed.pairs:
            for number, citation in enumerate(pair.citations, start=1):
                problem = missing_quote(citation, texts, chunks.name)
                if problem is not None:
                    problems.append(f"{pair.id}: citation {number} {problem}")
    kinds = {question.id: question.kind for question in golden.questions}
    return CheckReport(tuple(problems), parsed.pairs, kinds)


@dataclass(frozen=True, slots=True)
class Agreement:
    compared: int
    kappa: float | None
    false_accept_rate: float | None
    false_discovery_rate: float | None


def share(hits: int, total: int) -> float | None:
    return float(Fraction(hits, total)) if total else None


def agreement(pairs: Sequence[CalibrationPair], judge_labels: Mapping[str, Label]) -> Agreement:
    labeled = [pair for pair in pairs if pair.human_label is not None]
    missing = sorted(pair.id for pair in labeled if pair.id not in judge_labels)
    unknown = sorted(judge_labels.keys() - {pair.id for pair in labeled})
    if missing or unknown:
        message = (
            f"judge labels must cover exactly the human-labeled pairs; "
            f"missing {missing or 'none'}, unexpected {unknown or 'none'}"
        )
        raise CalibrationError(message)
    rows = [(pair.human_label, judge_labels[pair.id]) for pair in labeled]
    total = len(rows)
    false_accepts = sum(h is Label.UNGROUNDED and j is Label.GROUNDED for h, j in rows)
    human_failed = sum(h is Label.UNGROUNDED for h, _ in rows)
    judge_passed = sum(j is Label.GROUNDED for _, j in rows)
    far = share(false_accepts, human_failed)
    fdr = share(false_accepts, judge_passed)
    if not total:
        return Agreement(0, None, far, fdr)
    observed = Fraction(sum(human is judge for human, judge in rows), total)
    expected = sum(
        Fraction(sum(h is label for h, _ in rows), total)
        * Fraction(sum(j is label for _, j in rows), total)
        for label in Label
    )
    kappa = None if expected == 1 else float((observed - expected) / (1 - expected))
    return Agreement(total, kappa, far, fdr)


@dataclass(frozen=True, slots=True)
class Leakage:
    grounded_share: Mapping[str, float]
    sibling_same_label: float | None


def leakage(pairs: Sequence[CalibrationPair], kinds: Mapping[str, Kind]) -> Leakage:
    by_question: dict[str, list[Label]] = {}
    for pair in pairs:
        by_question.setdefault(pair.question_id, []).append(pair.intended_label)
    groups: dict[str, list[Label]] = {}
    for pair in pairs:
        keys = (
            f"answers={len(by_question[pair.question_id])}",
            f"citations={'none' if not pair.citations else 'some'}",
            f"kind={kinds[pair.question_id]}",
        )
        for key in keys:
            groups.setdefault(key, []).append(pair.intended_label)
    shares = {
        key: float(Fraction(labels.count(Label.GROUNDED), len(labels)))
        for key, labels in sorted(groups.items())
    }
    same = total = 0
    for labels in by_question.values():
        for i, first in enumerate(labels):
            for second in labels[i + 1 :]:
                total += 1
                same += first is second
    return Leakage(shares, share(same, total))


def load(root: Path) -> tuple[tuple[CalibrationPair, ...], dict[str, GoldenQuestion]]:
    files = GoldenFiles(root)
    golden = parse(DRAFTS, files.read(files.drafts))
    parsed = parse_pairs(CALIBRATION, files.read(root / CALIBRATION))
    problems = golden.problems + parsed.problems
    questions = {question.id: question for question in golden.questions}
    problems += tuple(
        f"{pair.id}: {pair.question_id} is not in {DRAFTS}"
        for pair in parsed.pairs
        if pair.question_id not in questions
    )
    if problems:
        message = f"{problems[0]} ({len(problems)} problem(s); run quorum eval calibration check)"
        raise CalibrationError(message)
    return parsed.pairs, questions


class BlindPair(TypedDict):
    id: str
    question: str
    answer: str
    citations: list[dict[str, str]]


def blind_view(
    pairs: Iterable[CalibrationPair], questions: Mapping[str, GoldenQuestion]
) -> dict[str, list[BlindPair]]:
    ordered = sorted(pairs, key=lambda pair: hashlib.sha256(pair.id.encode()).hexdigest())
    return {
        "pairs": [
            BlindPair(
                id=pair.id,
                question=questions[pair.question_id].question,
                answer=pair.answer,
                citations=[citation.model_dump() for citation in pair.citations],
            )
            for pair in ordered
        ]
    }


def export_blind(root: Path, out: Path) -> int:
    pairs, questions = load(root)
    view = blind_view(pairs, questions)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(view, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return len(view["pairs"])
