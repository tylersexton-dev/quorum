import os
import subprocess
import sysconfig
from pathlib import Path

import psycopg
import pytest

from quorum import db, migration_files

pytestmark = pytest.mark.integration

QUORUM = Path(sysconfig.get_path("scripts")) / "quorum"


def recorded_versions(conn: psycopg.Connection) -> list[str]:
    rows = conn.execute("select version from schema_migrations order by version").fetchall()
    return [row[0] for row in rows]


def table_exists(conn: psycopg.Connection, name: str) -> bool:
    row = conn.execute("select to_regclass(%s)", (name,)).fetchone()
    return row is not None and row[0] is not None


def test_first_run_applies_every_migration_and_records_it(scratch_database_url: str) -> None:
    with psycopg.connect(scratch_database_url) as conn:
        applied = db.migrate(conn)

        assert [migration.version for migration in applied] == ["0001"]
        assert recorded_versions(conn) == ["0001"]
        assert table_exists(conn, "chunks")


def test_second_run_changes_nothing(scratch_database_url: str) -> None:
    with psycopg.connect(scratch_database_url) as conn:
        db.migrate(conn)
        conn.execute("insert into embedders (name, dims) values ('kept', 3)")
        conn.commit()

        applied = db.migrate(conn)

        assert applied == []
        assert recorded_versions(conn) == ["0001"]
        assert conn.execute("select name from embedders").fetchall() == [("kept",)]


def test_a_changed_checksum_stops_the_run(migrated_database_url: str) -> None:
    with psycopg.connect(migrated_database_url) as conn:
        conn.execute("update schema_migrations set checksum = 'edited after apply'")
        conn.commit()

        with pytest.raises(migration_files.MigrationChecksumError):
            db.migrate(conn)


def test_a_failing_migration_leaves_no_trace(
    scratch_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    good = migration_files.load_migrations()
    broken = migration_files.parse_migration(
        "0002_broken.sql", "create table half_done (id int); select 1/0;"
    )
    monkeypatch.setattr(db, "load_migrations", lambda: [*good, broken])

    with psycopg.connect(scratch_database_url) as conn:
        with pytest.raises(psycopg.errors.DivisionByZero):
            db.migrate(conn)
        conn.rollback()

        assert not table_exists(conn, "schema_migrations")
        assert not table_exists(conn, "documents")
        assert not table_exists(conn, "half_done")


def run_cli(database_url: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "QUORUM_DATABASE_URL": database_url}
    return subprocess.run([QUORUM, *args], capture_output=True, text=True, check=False, env=env)


def test_cli_migrate_applies_then_reports_up_to_date(database_url: str) -> None:
    first = run_cli(database_url, "migrate")
    second = run_cli(database_url, "migrate")

    assert (first.returncode, first.stdout) == (0, "migrated: applied 0001_init\n")
    assert (second.returncode, second.stdout) == (0, "migrated: already up to date\n")


def test_cli_migrate_reports_a_tampered_migration_on_one_line(migrated_database_url: str) -> None:
    with psycopg.connect(migrated_database_url) as conn:
        conn.execute("update schema_migrations set checksum = 'edited after apply'")
        conn.commit()

    result = run_cli(migrated_database_url, "migrate")

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == "quorum: migration 0001_init changed after it was applied\n"
