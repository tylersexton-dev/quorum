import argparse
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

import psycopg

from quorum import __version__, db
from quorum.config import load_model_settings, load_settings
from quorum.errors import QuorumError
from quorum.rag.chunk import ChunkPolicy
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
type HubFactory = Callable[[], Hub]
type RerankerFactory = Callable[[str, Path], Reranker]


@dataclass(frozen=True, slots=True)
class Services:
    embedders: EmbedderFactory = build_embedder
    hub: HubFactory = HuggingFaceHub
    rerankers: RerankerFactory = build_reranker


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
    models = commands.add_parser("models", help="fetch or lock the local model weights")
    actions = models.add_subparsers(dest="action", required=True)
    for action, help_text in (
        ("fetch", "download the locked models and check their hashes"),
        ("lock", "resolve the registered models and write the lock file"),
    ):
        sub = actions.add_parser(action, help=help_text)
        sub.add_argument("--lock", type=Path, default=DEFAULT_LOCK)
    return parser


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


def main(argv: Sequence[str] | None = None, *, services: Services | None = None) -> int:
    services = services or Services()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "migrate":
            return run_migrate()
        if args.command == "ingest":
            return run_ingest(args, services)
        if args.command == "search":
            return run_search(args, services)
        if args.command == "models":
            return run_models(args, services)
    except (QuorumError, psycopg.Error) as error:
        say(f"quorum: {str(error).splitlines()[0]}", sys.stderr)
        return 1
    parser.print_help()
    return 0
