"""Runtime layer on Docker Compose: starts the services of the target and
checks their state, ports and connections."""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from iac_validator import render, runtime_checks
from iac_validator.config import ConnectionExpectation, ServiceExpectation, TargetConfig
from iac_validator.helpers import ComposeProjectHelper
from iac_validator.plugin import report_findings, require_tool

pytestmark = pytest.mark.runtime

PROJECT_NAME_PREFIX = "iacval"


@pytest.fixture(scope="module", name="compose_containers")
def fixture_compose_containers(
    repository_dir: Path, target_config: TargetConfig
) -> Iterator[dict[str, dict[str, Any]]]:
    """Containers of the running Compose project by service name; the
    project is removed after the tests of the module."""
    if target_config.compose is None:
        pytest.skip("No Compose files are configured.")
    require_tool("docker")
    if not ComposeProjectHelper.is_daemon_running():
        pytest.skip("The Docker daemon is not running.")

    project, success = render.render_compose(target_config, repository_dir)
    if not success or project is None:
        pytest.fail("Resolving the Compose files failed.", pytrace=False)
    environment = runtime_checks.ComposeEnvironment(
        repository_dir,
        target_config.compose,
        f"{PROJECT_NAME_PREFIX}-{target_config.name}",
        tuple(service.name for service in project.services if service.is_built),
    )
    try:
        started = environment.up(target_config.runtime)
        containers, success = environment.get_containers()
        if not success:
            pytest.fail("Listing the Compose containers failed.", pytrace=False)
        if not started and not containers:
            pytest.fail("Starting the Compose project failed.", pytrace=False)
        yield containers
    finally:
        environment.down()


def _container_id(containers: dict[str, dict[str, Any]], service: str) -> str:
    """Get the container ID of a service or fail the test."""
    if service not in containers:
        pytest.fail(f"Service {service} has no container.", pytrace=False)
    return str(containers[service].get("ID", ""))


def test_containers_running(
    compose_containers: dict[str, dict[str, Any]],
    record_property: Callable[[str, object], None],
) -> None:
    """Every container is running, and healthy when it has a healthcheck."""
    report_findings(
        runtime_checks.check_container_states(compose_containers), record_property
    )


def test_service(
    service_expectation: ServiceExpectation,
    compose_containers: dict[str, dict[str, Any]],
    target_config: TargetConfig,
    record_property: Callable[[str, object], None],
) -> None:
    """The service port accepts connections and its HTTP endpoint returns the
    expected status."""
    container_id = _container_id(compose_containers, service_expectation.name)

    findings, success = runtime_checks.check_service(
        service_expectation, container_id, target_config.runtime
    )

    if not success:
        pytest.fail("Running the probe container failed.", pytrace=False)
    report_findings(findings, record_property)


def test_connection(
    connection_expectation: ConnectionExpectation,
    compose_containers: dict[str, dict[str, Any]],
    target_config: TargetConfig,
    record_property: Callable[[str, object], None],
) -> None:
    """The source service can connect to the target service port."""
    container_id = _container_id(compose_containers, connection_expectation.source)

    findings, success = runtime_checks.check_connection(
        connection_expectation, container_id, target_config.runtime
    )

    if not success:
        pytest.fail("Running the probe container failed.", pytrace=False)
    report_findings(findings, record_property)
