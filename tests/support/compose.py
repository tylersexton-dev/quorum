from pathlib import Path

import yaml

COMPOSE_FILE = Path(__file__).parents[2] / "docker-compose.yml"


def compose_postgres_image() -> str:
    compose = yaml.safe_load(COMPOSE_FILE.read_text())
    return str(compose["services"]["postgres"]["image"])
