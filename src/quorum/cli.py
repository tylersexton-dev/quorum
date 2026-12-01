import argparse
import sys
from collections.abc import Sequence
from typing import TextIO

import psycopg

from quorum import __version__, db
from quorum.config import load_settings
from quorum.errors import QuorumError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="quorum")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("migrate", help="apply the database migrations")
    return parser


def say(line: str, stream: TextIO = sys.stdout) -> None:
    stream.write(f"{line}\n")


def run_migrate() -> int:
    with db.connect(load_settings()) as conn:
        applied = db.migrate(conn)
    if applied:
        say(f"migrated: applied {', '.join(migration.name for migration in applied)}")
    else:
        say("migrated: already up to date")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "migrate":
            return run_migrate()
    except (QuorumError, psycopg.Error) as error:
        say(f"quorum: {str(error).splitlines()[0]}", sys.stderr)
        return 1
    parser.print_help()
    return 0
