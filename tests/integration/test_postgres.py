import re

import psycopg
import pytest
from support.compose import compose_postgres_image
from testcontainers.community.postgres import PostgresContainer

pytestmark = pytest.mark.integration

IMAGE_TAG = re.compile(r":(?P<pgvector>\d+\.\d+\.\d+)-pg(?P<postgres>\d+)-")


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
