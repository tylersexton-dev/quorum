import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
PINNED = re.compile(r"^[^@\s]+:[^@\s]+@sha256:[0-9a-f]{64}$")


def compose_services() -> dict[str, dict[str, object]]:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    services: dict[str, dict[str, object]] = compose["services"]
    return services


def dockerfile_bases() -> list[str]:
    lines = (ROOT / "Dockerfile").read_text().splitlines()
    return sorted({line.split()[1] for line in lines if line.startswith("FROM ")})


@pytest.mark.parametrize("service", sorted(compose_services()))
def test_compose_image_is_pinned_by_tag_and_digest(service: str) -> None:
    image = str(compose_services()[service]["image"])

    assert PINNED.match(image), image


@pytest.mark.parametrize("image", dockerfile_bases())
def test_dockerfile_base_is_pinned_by_tag_and_digest(image: str) -> None:
    assert PINNED.match(image), image


@pytest.mark.parametrize("service", sorted(compose_services()))
def test_compose_ports_bind_to_loopback_only(service: str) -> None:
    ports = compose_services()[service].get("ports", [])

    assert isinstance(ports, list)
    for port in ports:
        assert str(port).startswith("127.0.0.1:"), port
