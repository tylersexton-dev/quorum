import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib import resources

from quorum.errors import QuorumError

MIGRATION_FILE = re.compile(r"^(?P<version>\d{4})_(?P<slug>[a-z0-9_]+)\.sql$")


class MigrationError(QuorumError):
    pass


class MigrationChecksumError(MigrationError):
    pass


@dataclass(frozen=True, slots=True)
class Migration:
    version: str
    name: str
    sql: str
    checksum: str


def parse_migration(filename: str, sql: str) -> Migration:
    match = MIGRATION_FILE.match(filename)
    if match is None:
        message = f"migration file {filename!r} does not match NNNN_slug.sql"
        raise MigrationError(message)
    checksum = hashlib.sha256(sql.encode()).hexdigest()
    return Migration(match["version"], filename.removesuffix(".sql"), sql, checksum)


def load_migrations() -> list[Migration]:
    folder = resources.files("quorum") / "migrations"
    files = [entry for entry in folder.iterdir() if entry.name.endswith(".sql")]
    migrations = [parse_migration(entry.name, entry.read_text(encoding="utf-8")) for entry in files]
    return sorted(migrations, key=lambda migration: migration.version)


def pending_migrations(
    available: Sequence[Migration], applied: Mapping[str, str]
) -> list[Migration]:
    pending: list[Migration] = []
    for migration in available:
        recorded = applied.get(migration.version)
        if recorded is None:
            pending.append(migration)
        elif recorded != migration.checksum:
            message = f"migration {migration.name} changed after it was applied"
            raise MigrationChecksumError(message)
    return pending
