import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from fractions import Fraction
from math import floor
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from quorum.errors import QuorumError

DEFAULT_DIR = Path("evals/datasets")
DRAFTS = "golden_drafts.jsonl"
DEV = "golden_dev.jsonl"
TEST = "golden_test.jsonl"
TEST_HASH = "golden_test.sha256"
QUOTE_MIN = 20
QUOTE_MAX = 600
MULTI_HOP_MIN = 2
HASH_LINE = re.compile(rf"([0-9a-f]{{64}})  {re.escape(TEST)}\n?")

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class GoldenError(QuorumError):
    pass


class Kind(StrEnum):
    SINGLE_HOP = "single_hop"
    MULTI_HOP = "multi_hop"
    NEAR_MISS = "near_miss"
    UNANSWERABLE = "unanswerable"


class Status(StrEnum):
    DRAFT = "draft"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


def normalize(text: str) -> str:
    return " ".join(text.split())


class Evidence(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    doc_id: str = Field(pattern=r"^fda-[0-9]+$")
    quote: str

    @field_validator("quote")
    @classmethod
    def normalized_span(cls, quote: str) -> str:
        span = normalize(quote)
        if not QUOTE_MIN <= len(span) <= QUOTE_MAX:
            message = f"must be {QUOTE_MIN} to {QUOTE_MAX} characters, got {len(span)}"
            raise ValueError(message)
        return span


class Review(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Status
    reviewer: Text | None = None
    reviewed_at: date | None = None
    note: Text | None = None

    @model_validator(mode="after")
    def decided_by_someone(self) -> Self:
        if self.status is not Status.DRAFT and (self.reviewer is None or self.reviewed_at is None):
            message = f"a {self.status} review needs reviewer and reviewed_at"
            raise ValueError(message)
        return self


class GoldenQuestion(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=r"^g-[0-9]{4}$")
    kind: Kind
    question: Text
    reference_answer: Text | None = None
    evidence: tuple[Evidence, ...] = ()
    sub_questions: tuple[Text, ...] = ()
    distractor: Evidence | None = None
    drafted_by: Literal["claude-session", "sonnet-api", "human"]
    review: Review

    @model_validator(mode="after")
    def fits_its_kind(self) -> Self:
        problems = kind_problems(self)
        if problems:
            raise ValueError("; ".join(problems))
        return self


MIN_EVIDENCE = {Kind.SINGLE_HOP: 1, Kind.MULTI_HOP: 2, Kind.NEAR_MISS: 1, Kind.UNANSWERABLE: 0}


def kind_problems(question: GoldenQuestion) -> list[str]:
    kind, evidence, distractor = question.kind, question.evidence, question.distractor
    unanswerable = kind is Kind.UNANSWERABLE
    rules = (
        (
            unanswerable and question.reference_answer is not None,
            f"{kind} needs reference_answer null",
        ),
        (
            not unanswerable and question.reference_answer is None,
            f"{kind} needs a reference_answer",
        ),
        (unanswerable and bool(evidence), f"{kind} takes no evidence"),
        (
            len(evidence) < MIN_EVIDENCE[kind],
            f"{kind} needs at least {MIN_EVIDENCE[kind]} evidence",
        ),
        (
            kind is Kind.MULTI_HOP and len(question.sub_questions) < MULTI_HOP_MIN,
            f"{kind} needs at least 2 sub_questions",
        ),
        (
            kind is not Kind.MULTI_HOP and bool(question.sub_questions),
            f"{kind} takes no sub_questions",
        ),
        (kind is Kind.NEAR_MISS and distractor is None, f"{kind} needs a distractor"),
        (kind is not Kind.NEAR_MISS and distractor is not None, f"{kind} takes no distractor"),
        (
            distractor is not None and distractor in evidence,
            "the distractor repeats an evidence quote",
        ),
    )
    return [message for broken, message in rules if broken]


def serialize(questions: Iterable[GoldenQuestion]) -> bytes:
    lines = (
        json.dumps(question.model_dump(mode="json"), sort_keys=True, ensure_ascii=False) + "\n"
        for question in sorted(questions, key=lambda question: question.id)
    )
    return "".join(lines).encode()


def hash_line(test_bytes: bytes) -> str:
    return f"{hashlib.sha256(test_bytes).hexdigest()}  {TEST}\n"


def validation_summary(error: ValidationError) -> str:
    parts = []
    for detail in error.errors(include_url=False):
        where = ".".join(str(part) for part in detail["loc"])
        parts.append(f"{where}: {detail['msg']}" if where else detail["msg"])
    return "; ".join(parts)


@dataclass(frozen=True, slots=True)
class Parsed:
    questions: tuple[GoldenQuestion, ...]
    problems: tuple[str, ...]


def parse(name: str, data: bytes) -> Parsed:
    questions: list[GoldenQuestion] = []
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
            question = GoldenQuestion.model_validate_json(line)
        except ValidationError as error:
            problems.append(f"{where}: {validation_summary(error)}")
            continue
        if question.id in seen:
            problems.append(f"{where}: duplicate id {question.id}")
            continue
        seen.add(question.id)
        questions.append(question)
    return Parsed(tuple(questions), tuple(problems))


@dataclass(frozen=True, slots=True)
class GoldenFiles:
    root: Path

    @property
    def drafts(self) -> Path:
        return self.root / DRAFTS

    @property
    def dev(self) -> Path:
        return self.root / DEV

    @property
    def test(self) -> Path:
        return self.root / TEST

    @property
    def test_hash(self) -> Path:
        return self.root / TEST_HASH

    def read(self, path: Path) -> bytes:
        if not path.is_file():
            message = f"{path} is missing"
            raise GoldenError(message)
        return path.read_bytes()

    def load(self, path: Path) -> tuple[GoldenQuestion, ...]:
        parsed = parse(path.name, self.read(path))
        if parsed.problems:
            message = f"{parsed.problems[0]} ({len(parsed.problems)} problem(s); run check)"
            raise GoldenError(message)
        return parsed.questions

    def frozen_hash(self) -> str | None:
        if not self.test_hash.is_file():
            return None
        return self.test_hash.read_text(encoding="utf-8")


def write_atomic(path: Path, data: bytes) -> None:
    partial = path.with_name(f"{path.name}.partial")
    partial.write_bytes(data)
    partial.replace(path)


def chunk_texts(name: str, data: bytes) -> tuple[dict[str, list[str]], list[str]]:
    texts: dict[str, list[str]] = defaultdict(list)
    problems: list[str] = []
    try:
        lines = data.decode().splitlines()
    except UnicodeDecodeError:
        return texts, [f"{name}: not UTF-8"]
    for number, line in enumerate(lines, start=1):
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            problems.append(f"{name}:{number}: not valid JSON")
            continue
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("doc_id"), str)
            or not isinstance(row.get("text"), str)
        ):
            problems.append(f"{name}:{number}: needs string doc_id and text")
            continue
        texts[row["doc_id"]].append(normalize(row["text"]))
    return texts, problems


def missing_quote(evidence: Evidence, texts: dict[str, list[str]], name: str) -> str | None:
    chunks = texts.get(evidence.doc_id)
    if not chunks:
        return f"cites {evidence.doc_id}, which has no chunks in {name}"
    if not any(evidence.quote in chunk for chunk in chunks):
        return f"is not in any chunk of {evidence.doc_id}"
    return None


def quote_problems(
    questions: Iterable[GoldenQuestion], texts: dict[str, list[str]], name: str
) -> list[str]:
    problems = []
    for question in questions:
        quotes = [(f"evidence {n}", e) for n, e in enumerate(question.evidence, start=1)]
        if question.distractor is not None:
            quotes.append(("distractor", question.distractor))
        for label, evidence in quotes:
            problem = missing_quote(evidence, texts, name)
            if problem is not None:
                problems.append(f"{question.id}: {label} {problem}")
    return problems


@dataclass(frozen=True, slots=True)
class CheckReport:
    problems: tuple[str, ...]
    drafts: int
    accepted: int
    dev: int
    test: int
    unsplit: int
    frozen: bool


def split_problems(
    name: str, data: bytes, parsed: Parsed, ledger: dict[str, GoldenQuestion]
) -> list[str]:
    problems = []
    for question in parsed.questions:
        if question.review.status is not Status.ACCEPTED:
            problems.append(f"{name}: {question.id} is {question.review.status}, not accepted")
        elif ledger.get(question.id) != question:
            problems.append(f"{name}: {question.id} differs from its record in {DRAFTS}")
    if not parsed.problems and serialize(parsed.questions) != data:
        problems.append(f"{name}: not in canonical form (sorted by id, sort_keys JSON lines)")
    return problems


def hash_problems(test_bytes: bytes, frozen: str | None, test_count: int) -> list[str]:
    if frozen is None:
        if test_count or test_bytes:
            return [
                f"{TEST} is not empty but {TEST_HASH} is missing; run quorum eval golden freeze"
            ]
        return []
    if not HASH_LINE.fullmatch(frozen):
        return [f"{TEST_HASH} is not one sha256sum line for {TEST}"]
    if frozen.rstrip("\n") != hash_line(test_bytes).rstrip("\n"):
        return [f"{TEST} does not match {TEST_HASH}: the frozen test set changed"]
    return []


def check(files: GoldenFiles, chunks: Path | None = None) -> CheckReport:
    raw = {path.name: files.read(path) for path in (files.drafts, files.dev, files.test)}
    parsed = {name: parse(name, data) for name, data in raw.items()}
    problems = [problem for result in parsed.values() for problem in result.problems]
    drafts, dev, test = parsed[DRAFTS].questions, parsed[DEV].questions, parsed[TEST].questions
    ledger = {question.id: question for question in drafts}
    for name in (DEV, TEST):
        problems += split_problems(name, raw[name], parsed[name], ledger)
    both = sorted({q.id for q in dev} & {q.id for q in test})
    problems += [f"{question_id} is in both {DEV} and {TEST}" for question_id in both]
    frozen = files.frozen_hash()
    problems += hash_problems(raw[TEST], frozen, len(test))
    if chunks is not None:
        texts, chunk_problems = chunk_texts(chunks.name, files.read(chunks))
        live = [q for q in drafts if q.review.status is not Status.REJECTED]
        live += [q for q in (*dev, *test) if q.id not in ledger]
        problems += chunk_problems + quote_problems(live, texts, chunks.name)
    accepted = {q.id for q in drafts if q.review.status is Status.ACCEPTED}
    return CheckReport(
        problems=tuple(problems),
        drafts=len(drafts),
        accepted=len(accepted),
        dev=len(dev),
        test=len(test),
        unsplit=len(accepted - {q.id for q in (*dev, *test)}),
        frozen=frozen is not None,
    )


@dataclass(frozen=True, slots=True)
class Split:
    dev: tuple[GoldenQuestion, ...]
    test: tuple[GoldenQuestion, ...]


def id_hash(question: GoldenQuestion) -> str:
    return hashlib.sha256(question.id.encode()).hexdigest()


def plan_split(
    drafts: Sequence[GoldenQuestion],
    dev_ids: frozenset[str],
    test_ids: frozenset[str],
    fraction: Fraction,
    *,
    test_open: bool,
) -> Split:
    accepted = [q for q in drafts if q.review.status is Status.ACCEPTED]
    test = [q for q in accepted if q.id in test_ids]
    dev = [q for q in accepted if q.id in dev_ids and q.id not in test_ids]
    new = sorted((q for q in accepted if q.id not in dev_ids | test_ids), key=id_hash)
    if not test_open:
        return Split(tuple(dev + new), tuple(test))
    in_dev = Counter(q.kind for q in dev)
    in_test = Counter(q.kind for q in test)
    for question in new:
        total = in_dev[question.kind] + in_test[question.kind] + 1
        if in_test[question.kind] < floor(fraction * total + Fraction(1, 2)):
            test.append(question)
            in_test[question.kind] += 1
        else:
            dev.append(question)
            in_dev[question.kind] += 1
    return Split(tuple(dev), tuple(test))


@dataclass(frozen=True, slots=True)
class SplitResult:
    dev: int
    test: int
    refrozen: bool


def changed_ids(before: Sequence[GoldenQuestion], after: Sequence[GoldenQuestion]) -> list[str]:
    old = {q.id: q for q in before}
    new = {q.id: q for q in after}
    return sorted(i for i in old.keys() | new.keys() if old.get(i) != new.get(i))


def split(files: GoldenFiles, fraction: Fraction, *, refreeze: bool = False) -> SplitResult:
    if not 0 < fraction < 1:
        message = f"the test fraction must be between 0 and 1, got {fraction}"
        raise GoldenError(message)
    drafts = files.load(files.drafts)
    dev = files.load(files.dev)
    test_bytes = files.read(files.test)
    test = files.load(files.test)
    frozen = files.frozen_hash()
    locked = frozen is not None and not refreeze
    if locked and hash_problems(test_bytes, frozen, len(test)):
        message = f"{TEST} does not match {TEST_HASH}; run quorum eval golden check"
        raise GoldenError(message)
    plan = plan_split(
        drafts,
        frozenset(q.id for q in dev),
        frozenset(q.id for q in test),
        fraction,
        test_open=not locked,
    )
    new_test = serialize(plan.test)
    if locked and new_test != test_bytes:
        ids = ", ".join(changed_ids(test, plan.test))
        message = f"{TEST} is frozen but its ledger records changed ({ids}); pass --refreeze"
        raise GoldenError(message)
    write_atomic(files.dev, serialize(plan.dev))
    write_atomic(files.test, new_test)
    refrozen = frozen is not None and refreeze
    if refrozen:
        write_atomic(files.test_hash, hash_line(new_test).encode())
    return SplitResult(len(plan.dev), len(plan.test), refrozen)


def freeze(files: GoldenFiles, *, refreeze: bool = False) -> tuple[str, bool]:
    existed = files.frozen_hash() is not None
    if existed and not refreeze:
        message = f"{TEST_HASH} already exists; pass --refreeze to replace it"
        raise GoldenError(message)
    test_bytes = files.read(files.test)
    if not files.load(files.test):
        message = f"{TEST} is empty; run quorum eval golden split before freezing"
        raise GoldenError(message)
    line = hash_line(test_bytes)
    write_atomic(files.test_hash, line.encode())
    return line.split()[0], existed
