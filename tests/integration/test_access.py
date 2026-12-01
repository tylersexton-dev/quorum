from collections.abc import Iterator

import psycopg
import pytest

from quorum import db
from quorum.rag.types import AccessLevel

pytestmark = pytest.mark.integration

RLS_TABLES = ("documents", "chunks", "chunk_embeddings")
OWNER_ONLY_TABLES = ("quarantine", "schema_migrations")
READABLE_TABLES = {"documents", "chunks", "embedders", "chunk_embeddings"}
TABLE_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
ID_COLUMN = {"documents": "id", "chunks": "id", "chunk_embeddings": "chunk_id"}
LEVELS = {AccessLevel.PUBLIC: "pub", AccessLevel.INTERNAL: "int", AccessLevel.RESTRICTED: "res"}


@pytest.fixture
def conn(migrated_database_url: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(migrated_database_url) as connection:
        connection.execute("insert into embedders (name, dims) values ('probe', 2)")
        for level, label in LEVELS.items():
            connection.execute(
                "insert into documents (id, source_uri, title, sha256, access_level, trust) "
                "values (%s, %s, %s, 'x', %s, 'clean')",
                (f"doc_{label}", f"file:///{label}.md", label, int(level)),
            )
            connection.execute(
                "insert into chunks (id, document_id, ordinal, section_path, content, "
                "token_count, access_level, trust) values (%s, %s, 0, '{}', %s, 1, %s, 'clean')",
                (f"doc_{label}:0", f"doc_{label}", f"{label} text", int(level)),
            )
            connection.execute(
                "insert into chunk_embeddings (chunk_id, embedder, access_level, embedding) "
                "values (%s, 'probe', %s, '[0.1,0.2]'::vector)",
                (f"doc_{label}:0", int(level)),
            )
        connection.execute(
            "insert into quarantine (source_uri, sha256, reasons) "
            "values ('file:///bad.md', 'x', '{r}')"
        )
        connection.commit()
        yield connection


def visible_ids(connection: psycopg.Connection, table: str) -> set[str]:
    column = ID_COLUMN[table]
    query = f"select {column} from {table}"  # noqa: S608
    return {row[0] for row in connection.execute(query.encode()).fetchall()}


def test_a_reader_with_no_clearance_sees_nothing(conn: psycopg.Connection) -> None:
    with conn.transaction():
        conn.execute("set local role quorum_reader")

        assert {table: visible_ids(conn, table) for table in RLS_TABLES} == {
            table: set() for table in RLS_TABLES
        }


def test_a_public_reader_sees_only_public_rows_in_every_table(conn: psycopg.Connection) -> None:
    with db.reader(conn, AccessLevel.PUBLIC):
        seen = {table: visible_ids(conn, table) for table in RLS_TABLES}

    assert seen == {
        "documents": {"doc_pub"},
        "chunks": {"doc_pub:0"},
        "chunk_embeddings": {"doc_pub:0"},
    }


def test_an_internal_reader_sees_public_and_internal_rows(conn: psycopg.Connection) -> None:
    with db.reader(conn, AccessLevel.INTERNAL):
        seen = {table: visible_ids(conn, table) for table in RLS_TABLES}

    assert seen == {
        "documents": {"doc_pub", "doc_int"},
        "chunks": {"doc_pub:0", "doc_int:0"},
        "chunk_embeddings": {"doc_pub:0", "doc_int:0"},
    }


def test_a_restricted_reader_sees_every_row(conn: psycopg.Connection) -> None:
    with db.reader(conn, AccessLevel.RESTRICTED):
        seen = {table: visible_ids(conn, table) for table in RLS_TABLES}

    assert seen == {
        "documents": {"doc_pub", "doc_int", "doc_res"},
        "chunks": {"doc_pub:0", "doc_int:0", "doc_res:0"},
        "chunk_embeddings": {"doc_pub:0", "doc_int:0", "doc_res:0"},
    }


def test_clearance_does_not_outlive_its_transaction(conn: psycopg.Connection) -> None:
    with db.reader(conn, AccessLevel.RESTRICTED):
        pass
    with db.reader(conn, AccessLevel.PUBLIC):
        assert visible_ids(conn, "documents") == {"doc_pub"}

    leftover = conn.execute(
        "select current_user, current_setting('quorum.clearance', true)"
    ).fetchone()
    conn.rollback()

    assert leftover is not None
    assert leftover[0] != "quorum_reader"
    assert leftover[1] in (None, "")


def test_reader_refuses_a_connection_that_is_already_in_a_transaction(
    conn: psycopg.Connection,
) -> None:
    conn.execute("select 1")

    with pytest.raises(db.ConnectionBusyError), db.reader(conn, AccessLevel.RESTRICTED):
        pytest.fail("reader must not open inside a caller's transaction")
    conn.rollback()


WRITES = [
    (
        "insert into documents (id, source_uri, title, sha256, access_level, trust) "
        "values ('d', 'u', 't', 'x', 0, 'clean')"
    ),
    (
        "insert into chunks (id, document_id, ordinal, section_path, content, token_count, "
        "access_level, trust) values ('c', 'doc_pub', 9, '{}', 't', 1, 0, 'clean')"
    ),
    (
        "insert into chunk_embeddings (chunk_id, embedder, access_level, embedding) "
        "values ('doc_pub:0', 'probe', 0, '[1,2]'::vector)"
    ),
    "insert into embedders (name, dims) values ('rogue', 2)",
    "update documents set title = 'changed'",
    "update chunks set content = 'changed'",
    "delete from documents",
    "delete from chunk_embeddings",
    "truncate chunks",
]


@pytest.mark.parametrize("statement", WRITES)
def test_the_reader_cannot_write(conn: psycopg.Connection, statement: str) -> None:
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        db.reader(conn, AccessLevel.RESTRICTED),
    ):
        conn.execute(statement.encode())

    assert visible_as_owner(conn, "documents") == 3  # noqa: PLR2004


def visible_as_owner(conn: psycopg.Connection, table: str) -> int:
    query = f"select count(*) from {table}"  # noqa: S608
    row = conn.execute(query.encode()).fetchone()
    conn.rollback()
    assert row is not None
    return int(row[0])


@pytest.mark.parametrize("table", OWNER_ONLY_TABLES)
def test_the_reader_cannot_read_owner_only_tables(conn: psycopg.Connection, table: str) -> None:
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        db.reader(conn, AccessLevel.RESTRICTED),
    ):
        conn.execute(f"select * from {table}".encode())  # noqa: S608


def test_the_reader_holds_select_on_four_tables_and_nothing_else(conn: psycopg.Connection) -> None:
    tables = [
        row[0]
        for row in conn.execute("select tablename from pg_tables where schemaname = 'public'")
    ]
    granted = {
        (table, privilege)
        for table in tables
        for privilege in TABLE_PRIVILEGES
        if conn.execute(
            "select has_table_privilege('quorum_reader', %s, %s)", (table, privilege)
        ).fetchone()
        == (True,)
    }

    assert granted == {(table, "SELECT") for table in READABLE_TABLES}
