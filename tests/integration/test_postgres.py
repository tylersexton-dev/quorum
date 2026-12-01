import re
from pathlib import Path

import psycopg
import pytest
import yaml
from testcontainers.community.postgres import PostgresContainer

pytestmark = pytest.mark.integration

COMPOSE_FILE = Path(__file__).parents[2] / "docker-compose.yml"
IMAGE_TAG = re.compile(r":(?P<pgvector>\d+\.\d+\.\d+)-pg(?P<postgres>\d+)-")


def compose_postgres_image() -> str:
    compose = yaml.safe_load(COMPOSE_FILE.read_text())
    return str(compose["services"]["postgres"]["image"])


def test_compose_postgres_image_runs_the_versions_its_tag_names() -> None:
    image = compose_postgres_image()
    tag = IMAGE_TAG.search(image)
    assert tag is not None, image

    with (
        PostgresContainer(image, driver=None) as postgres,
        psycopg.connect(postgres.get_connection_url()) as conn,
    ):
        conn.execute("CREATE EXTENSION vector")
        extversion = conn.execute(
            "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
        ).fetchone()
        server_major = conn.info.server_version // 10000

    assert extversion == (tag["pgvector"],)
    assert server_major == int(tag["postgres"])
