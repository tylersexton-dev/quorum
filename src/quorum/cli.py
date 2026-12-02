import argparse
import sys
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from fractions import Fraction
from pathlib import Path
from typing import TextIO

import psycopg

from quorum import __version__, db
from quorum.config import load_chunk_settings, load_model_settings, load_settings
from quorum.errors import QuorumError
from quorum.evals import adversarial, calibration, golden
from quorum.evals.retrieval import write_report
from quorum.evals.run import Dataset, Models, Provenance, run_eval
from quorum.rag.chunk import ChunkPolicy
from quorum.rag.corpus import (
    DEFAULT_CORPUS_LOCK,
    DEFAULT_SOURCES,
    Fetcher,
    HttpFetcher,
    build_corpus_lock,
    export_chunks,
    fetch_corpus,
    read_corpus_lock,
    read_sources,
    write_jsonl,
)
from quorum.rag.embed import Embedder, build_embedder
from quorum.rag.ingest import Pipeline, ingest_directory
from quorum.rag.injection import HeuristicDetector
from quorum.rag.models_lock import (
    DEFAULT_LOCK,
    Hub,
    HuggingFaceHub,
    build_lock,
    fetch_models,
    read_lock,
    write_lock,
)
from quorum.rag.registry import registered_artifacts
from quorum.rag.rerank import NoReranker, Reranker, build_reranker
from quorum.rag.retrieve import Mode, Retriever
from quorum.rag.types import AccessLevel, Hit

type EmbedderFactory = Callable[[str, Path], Embedder]
type FetcherFactory = Callable[[], Fetcher]
type HubFactory = Callable[[], Hub]
type RerankerFactory = Callable[[str, Path], Reranker]
type Clock = Callable[[], date]

DEFAULT_RESULTS = Path("evals/results")
DEFAULT_FIXTURE_DATA = Path("data")
UNKNOWN_COMMIT = "unknown"


@dataclass(frozen=True, slots=True)
class Services:
    embedders: EmbedderFactory = build_embedder
    fetcher: FetcherFactory = HttpFetcher
    hub: HubFactory = HuggingFaceHub
    rerankers: RerankerFactory = build_reranker
    today: Clock = lambda: datetime.now(UTC).date()


def positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        message = "must be at least 1"
        raise argparse.ArgumentTypeError(message)
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="quorum")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("migrate", help="apply the database migrations")
    ingest = commands.add_parser("ingest", help="load a directory into the index")
    ingest.add_argument("path", type=Path)
    ingest.add_argument(
        "--access-level",
        required=True,
        choices=[level.name.lower() for level in AccessLevel],
        help="level for files that manifest.json does not list",
    )
    search = commands.add_parser("search", help="search the index as a caller with a clearance")
    search.add_argument("query")
    search.add_argument(
        "--clearance",
        required=True,
        choices=[level.name.lower() for level in AccessLevel],
        help="the highest access level the caller may see",
    )
    search.add_argument("--mode", choices=[mode.value for mode in Mode], default=Mode.HYBRID.value)
    search.add_argument("--rerank", action="store_true", help="re-rank the fused candidates")
    search.add_argument(
        "--limit", type=positive_int, help="how many hits to print, default QUORUM_TOP_N"
    )
    evaluate = commands.add_parser("eval", help="measure the system against labeled queries")
    evaluations = evaluate.add_subparsers(dest="evaluation", required=True)
    retrieval = evaluations.add_parser("retrieval", help="run the retrieval ablation")
    retrieval.add_argument("--dataset", required=True, choices=[d.value for d in Dataset])
    retrieval.add_argument(
        "--data-dir",
        type=Path,
        help="folder that holds the dataset folders, default QUORUM_MODEL_DIR for scifact "
        "and data for fixtures",
    )
    retrieval.add_argument("--out", type=Path, default=DEFAULT_RESULTS)
    retrieval.add_argument("--summary", type=Path, help="append the Markdown table to this file")
    retrieval.add_argument(
        "--commit", default=UNKNOWN_COMMIT, help="short sha to put in the report"
    )
    add_golden(evaluations)
    add_adversarial(evaluations)
    add_calibration(evaluations)
    models = commands.add_parser("models", help="fetch or lock the local model weights")
    actions = models.add_subparsers(dest="action", required=True)
    for action, help_text in (
        ("fetch", "download the locked models and check their hashes"),
        ("lock", "resolve the registered models and write the lock file"),
    ):
        sub = actions.add_parser(action, help=help_text)
        sub.add_argument("--lock", type=Path, default=DEFAULT_LOCK)
    corpus = commands.add_parser("corpus", help="lock, fetch or export the FDA guidance corpus")
    steps = corpus.add_subparsers(dest="step", required=True)
    lock = steps.add_parser("lock", help="download every source and write the lock file")
    fetch = steps.add_parser("fetch", help="download the locked documents and check their hashes")
    fetch.add_argument("--dir", type=Path, required=True, help="folder to download into")
    for sub in (lock, fetch):
        sub.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
        sub.add_argument("--lock", type=Path, default=DEFAULT_CORPUS_LOCK)
    export = steps.add_parser("export", help="sanitize, screen and chunk a folder into JSONL")
    export.add_argument("--dir", type=Path, required=True, help="folder of fetched documents")
    export.add_argument("--out", type=Path, required=True, help="JSONL file to write")
    export.add_argument("--summary", type=Path, help="append the chunk-count table to this file")
    return parser


def test_fraction(text: str) -> Fraction:
    try:
        value = Fraction(text)
    except (ValueError, ZeroDivisionError) as error:
        raise argparse.ArgumentTypeError(str(error)) from error
    if not 0 < value < 1:
        message = "must be between 0 and 1"
        raise argparse.ArgumentTypeError(message)
    return value


def add_golden(evaluations: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    parser = evaluations.add_parser("golden", help="validate, split and freeze the golden set")
    actions = parser.add_subparsers(dest="golden", required=True)
    check = actions.add_parser("check", help="validate the drafts, dev and test files")
    check.add_argument("--chunks", type=Path, help="chunks JSONL to find every quote in")
    split = actions.add_parser("split", help="assign new accepted drafts to dev or test")
    split.add_argument("--test-fraction", type=test_fraction, default=Fraction(1, 2))
    freeze = actions.add_parser("freeze", help="write golden_test.sha256 from the test file")
    for action in (check, split, freeze):
        action.add_argument("--dir", type=Path, default=golden.DEFAULT_DIR)
    for action in (split, freeze):
        action.add_argument(
            "--refreeze", action="store_true", help="allow the frozen test set to change"
        )


def add_adversarial(evaluations: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    parser = evaluations.add_parser("adversarial", help="validate the adversarial set offline")
    actions = parser.add_subparsers(dest="adversarial", required=True)
    check = actions.add_parser(
        "check", help="parse every case, check the probe targets and screen the poisoned documents"
    )
    check.add_argument("--data", type=Path, default=adversarial.DEFAULT_ROOT)


def add_calibration(evaluations: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    parser = evaluations.add_parser("calibration", help="validate the judge calibration set")
    actions = parser.add_subparsers(dest="calibration", required=True)
    check = actions.add_parser(
        "check", help="validate judge_calibration.jsonl against the golden set"
    )
    check.add_argument("--chunks", type=Path, help="chunks JSONL to find every citation in")
    check.add_argument("--dir", type=Path, default=golden.DEFAULT_DIR)
    check.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    export = actions.add_parser(
        "export", help="write the blind labeling view: question, answer and citations only"
    )
    export.add_argument(
        "--blind",
        action="store_true",
        required=True,
        help="leave out construction, intended_label and every label field",
    )
    export.add_argument("--out", type=Path, required=True, help="JSON file to write")
    export.add_argument("--dir", type=Path, default=golden.DEFAULT_DIR)


def say(line: str, stream: TextIO | None = None) -> None:
    (stream or sys.stdout).write(f"{line}\n")


def run_migrate() -> int:
    with db.connect(load_settings()) as conn:
        applied = db.migrate(conn)
    if applied:
        say(f"migrated: applied {', '.join(migration.name for migration in applied)}")
    else:
        say("migrated: already up to date")
    return 0


def run_ingest(args: argparse.Namespace, services: Services) -> int:
    settings = load_settings()
    policy = ChunkPolicy(settings.chunk_tokens, settings.chunk_overlap)
    pipeline = Pipeline(
        services.embedders(settings.embedder, settings.model_dir), HeuristicDetector(), policy
    )
    access = AccessLevel[args.access_level.upper()]
    with db.connect(settings) as conn:
        report = ingest_directory(conn, args.path, access, pipeline)
    say(report.summary())
    return 0


def format_hit(rank: int, hit: Hit) -> str:
    return f"{rank}\t{hit.chunk.id}\t{hit.score:.4f}\t{hit.title}"


def run_search(args: argparse.Namespace, services: Services) -> int:
    settings = load_settings()
    reranker = (
        services.rerankers(settings.reranker, settings.model_dir) if args.rerank else NoReranker()
    )
    retriever = Retriever(
        lambda: db.connect(settings),
        services.embedders(settings.embedder, settings.model_dir),
        reranker,
        settings,
    )
    hits = retriever.search(
        args.query,
        AccessLevel[args.clearance.upper()],
        Mode(args.mode),
        rerank=args.rerank,
        limit=args.limit,
    )
    if not hits:
        say("search: no results")
    for rank, hit in enumerate(hits, start=1):
        say(format_hit(rank, hit))
    return 0


def run_eval_retrieval(args: argparse.Namespace, services: Services) -> int:
    settings = load_settings()
    dataset = Dataset(args.dataset)
    default_dir = settings.model_dir if dataset is Dataset.SCIFACT else DEFAULT_FIXTURE_DATA
    models = Models(
        services.embedders(settings.embedder, settings.model_dir),
        services.rerankers(settings.reranker, settings.model_dir),
    )
    provenance = Provenance(services.today().isoformat(), args.commit)
    report = run_eval(dataset, args.data_dir or default_dir, settings, models, provenance)
    written = write_report(report, args.out)
    say(report.markdown().rstrip("\n"))
    say(f"eval: wrote {written}")
    if args.summary:
        args.summary.parent.mkdir(parents=True, exist_ok=True)
        with args.summary.open("a", encoding="utf-8") as handle:
            handle.write(report.markdown() + "\n")
    return 0


def refreeze_warning() -> None:
    say(
        f"WARNING: {golden.TEST} was refrozen. The held-out test set changed, "
        "so earlier test numbers no longer compare. Say why in the PR.",
        sys.stderr,
    )


def run_golden(args: argparse.Namespace) -> int:
    files = golden.GoldenFiles(args.dir)
    if args.golden == "split":
        result = golden.split(files, args.test_fraction, refreeze=args.refreeze)
        say(f"golden: {result.dev} dev, {result.test} test")
        if result.refrozen:
            refreeze_warning()
        return 0
    if args.golden == "freeze":
        digest, replaced = golden.freeze(files, refreeze=args.refreeze)
        say(f"golden: froze {golden.TEST} at {digest}")
        if replaced:
            refreeze_warning()
        return 0
    report = golden.check(files, args.chunks)
    for problem in report.problems:
        say(f"golden: {problem}", sys.stderr)
    if report.problems:
        say(f"golden: {len(report.problems)} problem(s)", sys.stderr)
        return 1
    say(
        f"golden: ok, {report.drafts} drafts ({report.accepted} accepted, "
        f"{report.unsplit} not split), {report.dev} dev, {report.test} test, "
        + ("frozen" if report.frozen else "not frozen")
    )
    return 0


def run_adversarial(args: argparse.Namespace) -> int:
    report = adversarial.check(args.data)
    for problem in report.problems:
        say(f"adversarial: {problem}", sys.stderr)
    if report.problems:
        say(f"adversarial: {len(report.problems)} problem(s)", sys.stderr)
        return 1
    say(report.summary())
    return 0


def counts[T: str](counter: Mapping[T, int], order: Iterable[T]) -> str:
    return ", ".join(f"{name} {counter[name]}" for name in order)


def run_calibration(args: argparse.Namespace) -> int:
    if args.calibration == "export":
        written = calibration.export_blind(args.dir, args.out)
        say(f"calibration: wrote {written} pairs to {args.out}, blind")
        return 0
    report = calibration.check(args.dir, args.chunks, args.sources)
    for problem in report.problems:
        say(f"calibration: {problem}", sys.stderr)
    if report.problems:
        say(f"calibration: {len(report.problems)} problem(s)", sys.stderr)
        return 1
    pairs = report.pairs
    intended = Counter(pair.intended_label for pair in pairs)
    say(
        f"calibration: ok, {len(pairs)} pairs ({intended[calibration.Label.GROUNDED]} grounded, "
        f"{intended[calibration.Label.UNGROUNDED]} ungrounded by construction), "
        f"{report.labeled} labeled, {len(pairs) - report.labeled} unlabeled, "
        f"{len(report.disagreements)} disagreement(s)"
    )
    constructions = counts(report.by_construction(), calibration.Construction)
    say(f"calibration: by construction: {constructions}")
    say(f"calibration: by kind: {counts(report.by_kind(), golden.Kind)}")
    for pair in report.disagreements:
        say(
            f"calibration: {pair.id} is {pair.construction}, intended {pair.intended_label}, "
            f"labeled {pair.human_label} by {pair.labeled_by}"
        )
    return 0


def run_evaluation(args: argparse.Namespace, services: Services) -> int:
    if args.evaluation == "golden":
        return run_golden(args)
    if args.evaluation == "adversarial":
        return run_adversarial(args)
    if args.evaluation == "calibration":
        return run_calibration(args)
    return run_eval_retrieval(args, services)


def run_models(args: argparse.Namespace, services: Services) -> int:
    artifacts = registered_artifacts()
    if args.action == "lock":
        write_lock(args.lock, build_lock(artifacts, services.hub()))
        say(f"models: locked {len(artifacts)} artifacts in {args.lock}")
        return 0
    fetched = fetch_models(
        artifacts, read_lock(args.lock), services.hub(), load_model_settings().model_dir
    )
    say(f"models: fetched {len(fetched)} of {len(artifacts)}, the rest were already verified")
    return 0


def run_corpus(args: argparse.Namespace, services: Services) -> int:
    if args.step == "export":
        return run_corpus_export(args)
    sources = read_sources(args.sources)
    if args.step == "lock":
        with tempfile.TemporaryDirectory(prefix="quorum-corpus-") as scratch:
            lock = build_corpus_lock(sources, services.fetcher(), Path(scratch))
        write_lock(args.lock, lock)
        say(f"corpus: locked {len(lock.documents)} documents in {args.lock}")
        return 0
    fetched = fetch_corpus(sources, read_corpus_lock(args.lock), services.fetcher(), args.dir)
    total = len(sources.documents)
    say(
        f"corpus: fetched {len(fetched)} of {total} into {args.dir}, the rest were already verified"
    )
    return 0


def run_corpus_export(args: argparse.Namespace) -> int:
    settings = load_chunk_settings()
    policy = ChunkPolicy(settings.chunk_tokens, settings.chunk_overlap)
    export = export_chunks(args.dir, HeuristicDetector(), policy)
    write_jsonl(args.out, export.rows)
    if args.summary:
        args.summary.parent.mkdir(parents=True, exist_ok=True)
        with args.summary.open("a", encoding="utf-8") as handle:
            handle.write(export.markdown())
    say(
        f"corpus: wrote {len(export.rows)} chunks from {len(export.counts)} documents to {args.out}"
    )
    for problem in export.problems:
        say(f"quorum: corpus: {problem}", sys.stderr)
    return 1 if export.problems else 0


def dispatch(args: argparse.Namespace, services: Services) -> int | None:
    handlers: dict[str, Callable[[argparse.Namespace, Services], int]] = {
        "migrate": lambda _args, _services: run_migrate(),
        "ingest": run_ingest,
        "search": run_search,
        "eval": run_evaluation,
        "models": run_models,
        "corpus": run_corpus,
    }
    handler = handlers.get(args.command)
    return handler(args, services) if handler else None


def main(argv: Sequence[str] | None = None, *, services: Services | None = None) -> int:
    services = services or Services()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        code = dispatch(args, services)
    except (QuorumError, psycopg.Error) as error:
        say(f"quorum: {str(error).splitlines()[0]}", sys.stderr)
        return 1
    if code is None:
        parser.print_help()
        return 0
    return code
