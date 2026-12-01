import hashlib

import pytest

from quorum import migration_files


def test_a_migration_checksum_is_the_sha256_of_its_sql() -> None:
    migration = migration_files.parse_migration("0007_things.sql", "select 1;")

    assert migration.checksum == hashlib.sha256(b"select 1;").hexdigest()
    assert (migration.version, migration.name) == ("0007", "0007_things")


@pytest.mark.parametrize("filename", ["init.sql", "1_init.sql", "0001_Init.sql", "0001-init.sql"])
def test_a_migration_file_must_be_named_number_then_slug(filename: str) -> None:
    with pytest.raises(migration_files.MigrationError):
        migration_files.parse_migration(filename, "select 1;")


def test_shipped_migrations_load_in_version_order_with_unique_versions() -> None:
    versions = [migration.version for migration in migration_files.load_migrations()]

    assert versions[0] == "0001"
    assert versions == sorted(set(versions))


def test_every_shipped_migration_is_pending_on_an_empty_database() -> None:
    available = migration_files.load_migrations()

    assert migration_files.pending_migrations(available, {}) == available


def test_nothing_is_pending_once_every_checksum_is_recorded() -> None:
    available = migration_files.load_migrations()
    applied = {migration.version: migration.checksum for migration in available}

    assert migration_files.pending_migrations(available, applied) == []


def test_only_migrations_after_the_applied_ones_are_pending() -> None:
    first = migration_files.parse_migration("0001_a.sql", "select 1;")
    second = migration_files.parse_migration("0002_b.sql", "select 2;")

    pending = migration_files.pending_migrations([first, second], {"0001": first.checksum})

    assert pending == [second]


def test_an_applied_migration_whose_file_changed_is_refused() -> None:
    original = migration_files.parse_migration("0001_a.sql", "select 1;")
    edited = migration_files.parse_migration("0001_a.sql", "select 2;")

    with pytest.raises(migration_files.MigrationChecksumError):
        migration_files.pending_migrations([edited], {"0001": original.checksum})
