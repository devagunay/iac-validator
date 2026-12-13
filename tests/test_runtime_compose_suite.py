from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from iac_validator.compose import ComposeProject, ComposeService
from iac_validator.structural_checks import Finding, Severity
from iac_validator.suites import test_runtime_compose as suite
from tests.conftest import (
    COMPOSE_SUITE_CHECK_CONNECTION,
    COMPOSE_SUITE_CHECK_SERVICE,
    COMPOSE_SUITE_ENVIRONMENT,
    COMPOSE_SUITE_IS_DAEMON_RUNNING,
    COMPOSE_SUITE_RENDER_COMPOSE,
    COMPOSE_SUITE_REQUIRE_TOOL,
)

TEST_REPOSITORY_DIR = Path("test-dir")
TEST_CONTAINERS = {"test-app": {"Service": "test-app", "ID": "test-id"}}
TEST_PROJECT = ComposeProject(
    name="test-project",
    services=(
        ComposeService(name="test-app", image="", dockerfile="test-app/Dockerfile"),
        ComposeService(name="test-db", image="postgres:17"),
    ),
)
TEST_ERROR = Finding("RT-04", Severity.ERROR, "test-app", "test-error")


def _start(target_config):
    fixture = suite.fixture_compose_containers.__wrapped__(
        TEST_REPOSITORY_DIR, target_config
    )
    return fixture, next(fixture)


@patch(COMPOSE_SUITE_ENVIRONMENT)
@patch(COMPOSE_SUITE_RENDER_COMPOSE)
@patch(COMPOSE_SUITE_IS_DAEMON_RUNNING)
@patch(COMPOSE_SUITE_REQUIRE_TOOL)
def test_compose_containers_success(
    mock_require_tool,
    mock_is_daemon_running,
    mock_render_compose,
    mock_environment,
    target_config,
):
    mock_is_daemon_running.return_value = True
    mock_render_compose.return_value = (TEST_PROJECT, True)
    environment = mock_environment.return_value
    environment.up.return_value = True
    environment.get_containers.return_value = (TEST_CONTAINERS, True)

    fixture, containers = _start(target_config)
    with pytest.raises(StopIteration):
        next(fixture)

    assert containers == TEST_CONTAINERS
    mock_require_tool.assert_called_once_with("docker")
    assert mock_environment.call_args.args[2:] == (
        "iacval-test-project",
        ("test-app",),
    )
    environment.up.assert_called_once_with(target_config.runtime)
    environment.down.assert_called_once()


@pytest.mark.parametrize(
    "started, containers, message",
    [
        (False, ({}, True), "Starting the Compose project failed"),
        (True, ({}, False), "Listing the Compose containers failed"),
    ],
)
@patch(COMPOSE_SUITE_ENVIRONMENT)
@patch(COMPOSE_SUITE_RENDER_COMPOSE)
@patch(COMPOSE_SUITE_IS_DAEMON_RUNNING)
@patch(COMPOSE_SUITE_REQUIRE_TOOL)
def test_compose_containers_fail_when_start_fails(
    _mock_require_tool,
    mock_is_daemon_running,
    mock_render_compose,
    mock_environment,
    target_config,
    started,
    containers,
    message,
):
    mock_is_daemon_running.return_value = True
    mock_render_compose.return_value = (TEST_PROJECT, True)
    environment = mock_environment.return_value
    environment.up.return_value = started
    environment.get_containers.return_value = containers

    with pytest.raises(pytest.fail.Exception, match=message):
        _start(target_config)

    environment.down.assert_called_once()


@patch(COMPOSE_SUITE_ENVIRONMENT)
@patch(COMPOSE_SUITE_RENDER_COMPOSE)
@patch(COMPOSE_SUITE_IS_DAEMON_RUNNING)
@patch(COMPOSE_SUITE_REQUIRE_TOOL)
def test_compose_containers_fail_when_render_fails(
    _mock_require_tool,
    mock_is_daemon_running,
    mock_render_compose,
    mock_environment,
    target_config,
):
    mock_is_daemon_running.return_value = True
    mock_render_compose.return_value = (None, False)

    with pytest.raises(pytest.fail.Exception, match="Resolving the Compose files"):
        _start(target_config)

    mock_environment.assert_not_called()


@patch(COMPOSE_SUITE_IS_DAEMON_RUNNING)
@patch(COMPOSE_SUITE_REQUIRE_TOOL)
def test_compose_containers_skip_when_daemon_not_running(
    _mock_require_tool, mock_is_daemon_running, target_config
):
    mock_is_daemon_running.return_value = False

    with pytest.raises(pytest.skip.Exception, match="Docker daemon"):
        _start(target_config)


def test_compose_containers_skip_when_compose_missing(target_config):
    with pytest.raises(pytest.skip.Exception, match="No Compose files"):
        _start(replace(target_config, compose=None))


def test_containers_running_fail_when_container_unhealthy():
    with pytest.raises(pytest.fail.Exception, match="RT-01"):
        suite.test_containers_running(
            {"test-app": {"State": "exited", "Health": ""}}, Mock()
        )


@pytest.mark.parametrize(
    "result, message",
    [(([], False), "Running the probe"), (([TEST_ERROR], True), "test-error")],
)
@patch(COMPOSE_SUITE_CHECK_SERVICE)
def test_service_fail(mock_check_service, target_config, result, message):
    mock_check_service.return_value = result

    with pytest.raises(pytest.fail.Exception, match=message):
        suite.test_service(
            target_config.services[0], TEST_CONTAINERS, target_config, Mock()
        )

    assert mock_check_service.call_args.args[1:] == ("test-id", target_config.runtime)


@patch(COMPOSE_SUITE_CHECK_CONNECTION)
def test_connection_success(mock_check_connection, target_config):
    mock_check_connection.return_value = ([], True)

    suite.test_connection(
        target_config.connections[0], TEST_CONTAINERS, target_config, Mock()
    )

    assert mock_check_connection.call_args.args[1] == "test-id"


@pytest.mark.parametrize(
    "result, message",
    [(([], False), "Running the probe"), (([TEST_ERROR], True), "test-error")],
)
@patch(COMPOSE_SUITE_CHECK_CONNECTION)
def test_connection_fail(mock_check_connection, target_config, result, message):
    mock_check_connection.return_value = result

    with pytest.raises(pytest.fail.Exception, match=message):
        suite.test_connection(
            target_config.connections[0], TEST_CONTAINERS, target_config, Mock()
        )


def test_service_fail_when_container_missing(target_config):
    with pytest.raises(pytest.fail.Exception, match="has no container"):
        suite.test_service(target_config.services[0], {}, target_config, Mock())
