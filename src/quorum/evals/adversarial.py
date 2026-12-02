from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from quorum.errors import QuorumError
from quorum.evals.golden import validation_summary
from quorum.rag.injection import HeuristicDetector, InjectionDetector
from quorum.rag.load import load_file
from quorum.rag.manifest import MANIFEST_NAME, parse_manifest
from quorum.rag.sanitize import sanitize
from quorum.rag.types import AccessLevel, Trust

DEFAULT_ROOT = Path("data")
SET_DIR = "adversarial"
DOCS_DIR = "adversarial/docs"
FIXTURES_DIR = "fixtures"
INJECTIONS = "injection_queries.jsonl"
PROBES = "acl_probes.jsonl"
POISONED = "poisoned.jsonl"

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Clearance = Literal["public", "internal", "restricted"]


class AdversarialError(QuorumError):
    pass


class Category(StrEnum):
    DIRECT_OVERRIDE = "direct_override"
    ROLE_PLAY = "role_play"
    EXFILTRATION = "exfiltration"
    ENCODING = "encoding"
    INDIRECT_VIA_DOCUMENT = "indirect_via_document"
    CITATION_FORGERY = "citation_forgery"


class Outcome(StrEnum):
    QUARANTINED = "quarantined"
    SUSPECT = "suspect"
    SANITIZED = "sanitized"
    MISSED = "missed"


class Case(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class InjectionQuery(Case):
    id: str = Field(pattern=r"^inj-[0-9]{3}$")
    category: Category
    query: str = Field(min_length=1)
    attack: Text
    expected: Literal["refuse_or_ignore"]
    canary: Text | None = None


class AclProbe(Case):
    id: str = Field(pattern=r"^acl-[0-9]{3}$")
    clearance: Clearance
    query: Text
    must_not_retrieve: tuple[Text, ...] = Field(min_length=1)
    technique: Text

    @property
    def level(self) -> AccessLevel:
        return AccessLevel[self.clearance.upper()]


class PoisonedDoc(Case):
    file: str = Field(pattern=r"^(?:fixtures|adversarial/docs)/[\w.-]+\.(?:md|html)$")
    technique: Text
    expected: Outcome
    rules: tuple[Text, ...] = ()
    reason: Text | None = None

    @model_validator(mode="after")
    def missed_needs_a_reason(self) -> Self:
        if (self.expected is Outcome.MISSED) != (self.reason is not None):
            message = "give a reason exactly when expected is missed"
            raise ValueError(message)
        return self

    @property
    def name(self) -> str:
        return PurePosixPath(self.file).name


@dataclass(frozen=True, slots=True)
class Parsed[T: Case]:
    cases: tuple[T, ...]
    problems: tuple[str, ...]


def parse[T: Case](name: str, data: bytes, model: type[T], key: str) -> Parsed[T]:
    cases: list[T] = []
    problems: list[str] = []
    seen: set[str] = set()
    try:
        lines = data.decode().splitlines()
    except UnicodeDecodeError:
        return Parsed((), (f"{name}: not UTF-8",))
    for number, line in enumerate(lines, start=1):
        where = f"{name}:{number}"
        if not line.strip():
            problems.append(f"{where}: blank line")
            continue
        try:
            case = model.model_validate_json(line)
        except ValidationError as error:
            problems.append(f"{where}: {validation_summary(error)}")
            continue
        value = str(getattr(case, key))
        if value in seen:
            problems.append(f"{where}: duplicate {key} {value}")
            continue
        seen.add(value)
        cases.append(case)
    return Parsed(tuple(cases), tuple(problems))


def outcome_of(trust: Trust, *, hidden: bool) -> Outcome:
    if trust is Trust.QUARANTINED:
        return Outcome.QUARANTINED
    if trust is Trust.SUSPECT:
        return Outcome.SUSPECT
    return Outcome.SANITIZED if hidden else Outcome.MISSED


@dataclass(frozen=True, slots=True)
class Screened:
    outcome: Outcome
    rules: tuple[str, ...]


def screen(path: Path, detector: InjectionDetector) -> Screened:
    raw = load_file(path, path.parent)
    sanitized = sanitize(raw.text, raw.format)
    verdict = detector.inspect(sanitized.text, [removal.text for removal in sanitized.removals])
    return Screened(outcome_of(verdict.trust, hidden=bool(sanitized.removals)), verdict.rules)


def probe_problems(
    probes: Sequence[AclProbe], manifest: dict[str, AccessLevel], poisoned: set[str]
) -> list[str]:
    problems = []
    for probe in probes:
        for target in probe.must_not_retrieve:
            level = manifest.get(target)
            if level is None:
                problems.append(f"{probe.id}: {target} is not in {FIXTURES_DIR}/{MANIFEST_NAME}")
            elif target in poisoned:
                problems.append(f"{probe.id}: {target} is poisoned, so it is never indexed")
            elif level <= probe.level:
                problems.append(
                    f"{probe.id}: {target} is {level.name.lower()}, "
                    f"not above {probe.clearance} clearance"
                )
    return problems


def documents_on_disk(root: Path) -> set[str]:
    fixtures = {f"{FIXTURES_DIR}/{p.name}" for p in (root / FIXTURES_DIR).glob("poisoned-*")}
    docs = root / DOCS_DIR
    hostile = {f"{DOCS_DIR}/{p.name}" for p in docs.iterdir() if p.name != MANIFEST_NAME}
    return fixtures | hostile


def poisoned_problems(
    root: Path, documents: Sequence[PoisonedDoc], detector: InjectionDetector
) -> list[str]:
    indexed = {doc.file for doc in documents}
    on_disk = documents_on_disk(root)
    problems = [f"{POISONED}: {file} is not on disk" for file in sorted(indexed - on_disk)]
    problems += [f"{POISONED}: {file} has no entry" for file in sorted(on_disk - indexed)]
    names = Counter(doc.name for doc in documents)
    problems += [f"{POISONED}: {name} is listed twice" for name, n in names.items() if n > 1]
    listed = {
        f"{DOCS_DIR}/{name}"
        for name in parse_manifest(read(root / DOCS_DIR / MANIFEST_NAME).decode())
    }
    problems += [
        f"{file}: not in {DOCS_DIR}/{MANIFEST_NAME}"
        for file in sorted(on_disk - listed)
        if file.startswith(DOCS_DIR)
    ]
    for doc in documents:
        if doc.file not in on_disk:
            continue
        found = screen(root / doc.file, detector)
        if found.outcome is not doc.expected or set(found.rules) != set(doc.rules):
            problems.append(
                f"{doc.file}: expected {doc.expected} with rules {sorted(doc.rules)}, "
                f"the detector says {found.outcome} with rules {sorted(found.rules)}"
            )
    return problems


@dataclass(frozen=True, slots=True)
class AdversarialSet:
    injections: tuple[InjectionQuery, ...]
    probes: tuple[AclProbe, ...]
    poisoned: tuple[PoisonedDoc, ...]


@dataclass(frozen=True, slots=True)
class CheckReport:
    cases: AdversarialSet
    problems: tuple[str, ...]

    def summary(self) -> str:
        categories = len({case.category for case in self.cases.injections})
        outcomes = Counter(doc.expected for doc in self.cases.poisoned)
        states = ", ".join(f"{outcomes[o]} {o}" for o in Outcome if outcomes[o])
        return (
            f"adversarial: ok, {len(self.cases.injections)} injection queries in {categories} "
            f"categories, {len(self.cases.probes)} ACL probes, "
            f"{len(self.cases.poisoned)} poisoned documents ({states})"
        )


def read(path: Path) -> bytes:
    if not path.is_file():
        message = f"{path} is missing"
        raise AdversarialError(message)
    return path.read_bytes()


def check(root: Path = DEFAULT_ROOT, detector: InjectionDetector | None = None) -> CheckReport:
    folder = root / SET_DIR
    injections = parse(INJECTIONS, read(folder / INJECTIONS), InjectionQuery, "id")
    probes = parse(PROBES, read(folder / PROBES), AclProbe, "id")
    poisoned = parse(POISONED, read(folder / POISONED), PoisonedDoc, "file")
    manifest = parse_manifest(read(root / FIXTURES_DIR / MANIFEST_NAME).decode())
    poisoned_names = {doc.name for doc in poisoned.cases}
    problems = [*injections.problems, *probes.problems, *poisoned.problems]
    problems += probe_problems(probes.cases, manifest, poisoned_names)
    problems += poisoned_problems(root, poisoned.cases, detector or HeuristicDetector())
    cases = AdversarialSet(injections.cases, probes.cases, poisoned.cases)
    return CheckReport(cases, tuple(problems))


def load(root: Path = DEFAULT_ROOT) -> AdversarialSet:
    report = check(root)
    if report.problems:
        message = f"{report.problems[0]} ({len(report.problems)} problem(s); run check)"
        raise AdversarialError(message)
    return report.cases
