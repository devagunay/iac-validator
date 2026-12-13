from pathlib import Path
from unittest.mock import Mock, patch

import pytest
import yaml

from iac_validator import runtime_checks
from iac_validator.config import (
    ComposeSettings,
    ConnectionExpectation,
    RuntimeSettings,
    ServiceExpectation,
)
from tests.conftest import (
    RUNTIME_DOWN,
    RUNTIME_GET_CONTAINERS,
    RUNTIME_RUN_PROBE,
    RUNTIME_UP,
)

TEST_RUNTIME = RuntimeSettings(
    wait_timeout_in_sec=60,
    probe_image="test-probe:1.0",
    base_image_overrides=(("test-base:1.0", "test-base:2.0"),),
)
TEST_SERVICE = ServiceExpectation(name="test-app", port=80, http_path="/")
TEST_CONNECTION = ConnectionExpectation(source="test-app", target="test-db", port=5432)


@pytest.fixture
def environment(tmp_path):
    repository_dir = tmp_path / "test-project"
    repository_dir.mkdir()
    return runtime_checks.ComposeEnvironment(
        repository_dir,
        ComposeSettings(files=("docker-compose.yml",), profiles=("test-profile",)),
        "iacval-test-project",
        ("test-app",),
    )


@patch(RUNTIME_GET_CONTAINERS)
@patch(RUNTIME_DOWN)
@patch(RUNTIME_UP)
def test_compose_environment_success(
    mock_up, mock_down, mock_get_containers, environment
):
    mock_up.return_value = True
    mock_down.return_value = True
    mock_get_containers.return_value = (
        [{"Service": "test-app", "ID": "test-id"}],
        True,
    )

    started = environment.up(TEST_RUNTIME)
    containers, success = environment.get_containers()
    removed = environment.down()

    assert started is True
    assert removed is True
    assert success is True
    assert containers == {"test-app": {"Service": "test-app", "ID": "test-id"}}
    override = yaml.safe_load(environment.override_path.read_text(encoding="utf-8"))
    assert override == {
        "services": {
            "test-app": {
                "build": {
                    "additional_contexts": {
                        "test-base:1.0": "docker-image://test-base:2.0"
                    }
                }
            }
        }
    }
    files = mock_up.call_args.args[0]
    assert files == [
        environment.repository_dir / "docker-compose.yml",
        environment.override_path,
    ]
    assert mock_up.call_args.args[2:] == (("test-profile",), "iacval-test-project", 60)
    assert mock_down.call_args.args[0] == files


@patch(RUNTIME_UP)
def test_compose_environment_up_success_without_overrides(mock_up, environment):
    mock_up.return_value = True

    assert environment.up(RuntimeSettings()) is True
    assert environment.override_path.exists() is False
    assert mock_up.call_args.args[0] == [
        environment.repository_dir / "docker-compose.yml"
    ]


@patch(RUNTIME_UP)
def test_compose_environment_up_fail_when_override_not_written(mock_up, tmp_path):
    environment = runtime_checks.ComposeEnvironment(
        tmp_path / "test-missing" / "test-project",
        ComposeSettings(files=("docker-compose.yml",)),
        "iacval-test-project",
        ("test-app",),
    )

    assert environment.up(TEST_RUNTIME) is False
    mock_up.assert_not_called()


def test_check_container_states_success():
    findings = runtime_checks.check_container_states(
        {
            "test-app": {"State": "running", "Health": ""},
            "test-db": {"State": "running", "Health": "healthy"},
            "test-cache": {"State": "running", "Health": "unhealthy", "Status": "Up"},
            "test-worker": {"State": "exited", "Health": "", "Status": "Exited (1)"},
        }
    )

    assert [(finding.file, finding.message) for finding in findings] == [
        ("test-cache", "Container is running and unhealthy: Up"),
        ("test-worker", "Container is exited: Exited (1)"),
    ]


@patch(RUNTIME_RUN_PROBE)
def test_check_service_success(mock_run_probe):
    mock_run_probe.side_effect = [
        (Mock(returncode=0, stdout="", stderr=""), True),
        (
            Mock(
                returncode=0,
                stdout="",
                stderr="  HTTP/1.1 302 Found\n  HTTP/1.1 200 OK\n",
            ),
            True,
        ),
    ]

    findings, success = runtime_checks.check_service(
        TEST_SERVICE, "test-id", TEST_RUNTIME
    )

    assert success is True
    assert findings == []
    assert mock_run_probe.call_args_list[0].args[:2] == ("test-id", "test-probe:1.0")
    assert mock_run_probe.call_args.args[2][-1] == "http://127.0.0.1:80/"


@pytest.mark.parametrize(
    "probes, rule_id, message",
    [
        ([(Mock(returncode=1, stdout="", stderr=""), True)], "RT-02", "Port 80"),
        (
            [
                (Mock(returncode=0, stdout="", stderr=""), True),
                (Mock(returncode=1, stdout="", stderr="HTTP/1.1 500 Error"), True),
            ],
            "RT-03",
            "returned 500, expected 200",
        ),
        (
            [
                (Mock(returncode=0, stdout="", stderr=""), True),
                (Mock(returncode=1, stdout="", stderr="test-timeout"), True),
            ],
            "RT-03",
            "returned no response",
        ),
    ],
)
@patch(RUNTIME_RUN_PROBE)
def test_check_service_success_when_findings(mock_run_probe, probes, rule_id, message):
    mock_run_probe.side_effect = probes

    findings, success = runtime_checks.check_service(
        TEST_SERVICE, "test-id", TEST_RUNTIME
    )

    assert success is True
    assert findings[0].rule_id == rule_id
    assert message in findings[0].message


@patch(RUNTIME_RUN_PROBE)
def test_check_service_success_without_http(mock_run_probe):
    mock_run_probe.return_value = (Mock(returncode=0, stdout="", stderr=""), True)

    findings, success = runtime_checks.check_service(
        ServiceExpectation(name="test-db", port=5432), "test-id", TEST_RUNTIME
    )

    assert success is True
    assert findings == []
    mock_run_probe.assert_called_once()


@pytest.mark.parametrize(
    "probes",
    [
        [(None, False)],
        [(Mock(returncode=0, stdout="", stderr=""), True), (None, False)],
    ],
)
@patch(RUNTIME_RUN_PROBE)
def test_check_service_fail_when_probe_fails(mock_run_probe, probes):
    mock_run_probe.side_effect = probes

    findings, success = runtime_checks.check_service(
        TEST_SERVICE, "test-id", TEST_RUNTIME
    )

    assert success is False
    assert findings == []


@pytest.mark.parametrize(
    "probe, expected_findings, expected_success",
    [
        ((Mock(returncode=0, stdout="", stderr=""), True), 0, True),
        ((Mock(returncode=1, stdout="", stderr=""), True), 1, True),
        ((None, False), 0, False),
    ],
)
@patch(RUNTIME_RUN_PROBE)
def test_check_connection(mock_run_probe, probe, expected_findings, expected_success):
    mock_run_probe.return_value = probe

    findings, success = runtime_checks.check_connection(
        TEST_CONNECTION, "test-id", TEST_RUNTIME
    )

    assert success is expected_success
    assert len(findings) == expected_findings
    assert mock_run_probe.call_args.args[2][-2:] == ["test-db", "5432"]


def test_compose_environment_files_success(environment):
    assert environment.files == [Path(environment.repository_dir, "docker-compose.yml")]
