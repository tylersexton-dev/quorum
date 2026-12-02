import os
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo
from support.compose import compose_postgres_image
from support.embedders import HashEmbedder
from support.fixtures import ADVERSARIAL_DOCS, FIXTURES
from testcontainers.community.postgres import PostgresContainer

from quorum import db
from quorum.rag.chunk import ChunkPolicy
from quorum.rag.ingest import Pipeline, ingest_directory
from quorum.rag.injection import HeuristicDetector
from quorum.rag.types import AccessLevel


@pytest.fixture(scope="session")
def server_url() -> Iterator[str]:
    configured = os.environ.get("QUORUM_TEST_DATABASE_URL")
    if configured:
        yield configured
        return
    with PostgresContainer(compose_postgres_image(), driver=None) as postgres:
        yield postgres.get_connection_url()


@contextmanager
def temporary_database(server: str) -> Iterator[str]:
    name = f"quorum_test_{secrets.token_hex(6)}"
    with psycopg.connect(server, autocommit=True) as admin:
        admin.execute(sql.SQL("create database {}").format(sql.Identifier(name)))
        try:
            yield make_conninfo(server, dbname=name)
        finally:
            admin.execute(sql.SQL("drop database {} with (force)").format(sql.Identifier(name)))


@pytest.fixture(scope="session")
def database_url(server_url: str) -> Iterator[str]:
    with temporary_database(server_url) as url:
        yield url


@pytest.fixture
def scratch_database_url(server_url: str) -> Iterator[str]:
    with temporary_database(server_url) as url:
        yield url


@pytest.fixture
def migrated_database_url(scratch_database_url: str) -> str:
    with psycopg.connect(scratch_database_url) as conn:
        db.migrate(conn)
    return scratch_database_url


@contextmanager
def ingested(server: str, *roots: Path) -> Iterator[str]:
    with temporary_database(server) as url, psycopg.connect(url) as conn:
        db.migrate(conn)
        conn.commit()
        pipeline = Pipeline(HashEmbedder(), HeuristicDetector(), ChunkPolicy(512, 64))
        for root in roots:
            ingest_directory(conn, root, AccessLevel.RESTRICTED, pipeline)
        yield url


@pytest.fixture(scope="session")
def fixtures_database_url(server_url: str) -> Iterator[str]:
    with ingested(server_url, FIXTURES) as url:
        yield url


@pytest.fixture(scope="session")
def adversarial_database_url(server_url: str) -> Iterator[str]:
    with ingested(server_url, FIXTURES, ADVERSARIAL_DOCS) as url:
        yield url
