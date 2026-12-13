import json

import pytest

from iac_validator.compose import ComposePort, parse_compose
from tests.conftest import DATA_DIR


@pytest.fixture
def compose_data(tmp_path):
    text = (DATA_DIR / "compose-config.json").read_text(encoding="utf-8")
    return json.loads(text.replace("REPOSITORY_DIR", tmp_path.as_posix()))


def test_parse_compose_success(compose_data, tmp_path):
    project = parse_compose(compose_data, tmp_path)
    app = project.get_service("test-app")
    database = project.get_service("test-db")
    cache = project.get_service("test-cache")

    assert project.name == "test-project"
    assert [service.name for service in project.services] == [
        "test-app",
        "test-cache",
        "test-db",
    ]
    assert app.dockerfile == "test-app/Dockerfile"
    assert app.build_target == "dev"
    assert app.is_built is True
    assert app.ports[1] == ComposePort(
        target=9229, published="9229", host_ip="127.0.0.1"
    )
    assert app.expose == (8000, 8001)
    assert app.container_ports == frozenset({80, 9229, 8000, 8001})
    assert app.depends_on == (("test-db", "service_healthy"),)
    assert app.has_healthcheck is False
    assert database.is_built is False
    assert database.has_healthcheck is True
    assert cache.has_healthcheck is False
    assert project.get_service("test-missing") is None


def test_parse_compose_success_when_build_is_outside_repository(tmp_path):
    data = {"services": {"test-app": {"build": {"context": "/test-outside"}}}}

    project = parse_compose(data, tmp_path / "test-repository")

    assert project.services[0].dockerfile.endswith("test-outside/Dockerfile")
    assert project.name == ""
