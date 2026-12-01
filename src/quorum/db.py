from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.pq import TransactionStatus

from quorum.config import Settings
from quorum.errors import QuorumError
from quorum.migration_files import Migration, load_migrations, pending_migrations
from quorum.rag.types import AccessLevel

MIGRATION_LOCK_KEY = 7_262_026

type Connection = psycopg.Connection[Any]


class ConnectionBusyError(QuorumError):
    pass


def connect(settings: Settings) -> Connection:
    return psycopg.connect(settings.database_url.get_secret_value())


def migrate(conn: Connection) -> list[Migration]:
    with conn.transaction():
        conn.execute("select pg_advisory_xact_lock(%s)", (MIGRATION_LOCK_KEY,))
        conn.execute(
            "create table if not exists schema_migrations ("
            "version text primary key, "
            "checksum text not null, "
            "applied_at timestamptz not null default now())"
        )
        applied = dict(conn.execute("select version, checksum from schema_migrations").fetchall())
        pending = pending_migrations(load_migrations(), applied)
        for migration in pending:
            conn.execute(migration.sql.encode())
            conn.execute(
                "insert into schema_migrations (version, checksum) values (%s, %s)",
                (migration.version, migration.checksum),
            )
    return pending


def require_idle(conn: Connection) -> None:
    if conn.info.transaction_status != TransactionStatus.IDLE:
        message = "this needs a connection with no open transaction"
        raise ConnectionBusyError(message)


@contextmanager
def reader(conn: Connection, clearance: AccessLevel) -> Iterator[Connection]:
    require_idle(conn)
    level = AccessLevel(clearance)
    with conn.transaction():
        conn.execute("set local role quorum_reader")
        conn.execute("select set_config('quorum.clearance', %s, true)", (str(int(level)),))
        yield conn
