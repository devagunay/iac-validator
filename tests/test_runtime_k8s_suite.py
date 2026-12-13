from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from iac_validator.kubernetes import KubernetesModel, ManifestDocument
from iac_validator.structural_checks import Finding, Severity
from iac_validator.suites import test_runtime_k8s as suite
from tests.conftest import (
    K8S_SUITE_CHECK_CONNECTION,
    K8S_SUITE_CHECK_SERVICE,
    K8S_SUITE_CHECK_SERVICE_ENDPOINTS,
    K8S_SUITE_CHECK_WORKLOADS,
    K8S_SUITE_ENVIRONMENT,
    K8S_SUITE_IS_DAEMON_RUNNING,
    K8S_SUITE_RENDER_DOCUMENTS,
    K8S_SUITE_REQUIRE_TOOL,
)

TEST_REPOSITORY_DIR = Path("test-dir")
TEST_WORK_DIR = Path("test-work")
TEST_DOCUMENTS = [
    ManifestDocument(
        source="k8s/test-app.yaml",
        content={"kind": "Service", "metadata": {"name": "test-app"}, "spec": {}},
    )
]
TEST_ERROR = Finding("RK-05", Severity.ERROR, "test-app", "test-error")
TEST_DEPLOYMENT = suite.KindDeployment(Mock(), KubernetesModel())


def _start(target_config):
    fixture = suite.fixture_kind_deployment.__wrapped__(
        TEST_REPOSITORY_DIR, TEST_WORK_DIR, target_config
    )
    return fixture, next(fixture)


def _patch_fixture(render=(TEST_DOCUMENTS, True), daemon=True):
    """Patch the tools, rendering and kind environment of the fixture."""
    return (
        patch(K8S_SUITE_REQUIRE_TOOL),
        patch(K8S_SUITE_IS_DAEMON_RUNNING, return_value=daemon),
        patch(K8S_SUITE_RENDER_DOCUMENTS, return_value=render),
        patch(K8S_SUITE_ENVIRONMENT),
        patch(K8S_SUITE_CHECK_WORKLOADS, return_value=([TEST_ERROR], True)),
    )


def test_kind_deployment_success(target_config):
    tools, daemon, render, environment_class, check_workloads = _patch_fixture()
    with tools as mock_require_tool, daemon, render, environment_class as mock_class:
        with check_workloads:
            environment = mock_class.return_value
            environment.create.return_value = True
            environment.deploy.return_value = (TEST_DOCUMENTS, True)

            fixture, deployment = _start(target_config)
            with pytest.raises(StopIteration):
                next(fixture)

    assert deployment.environment is environment
    assert deployment.model.services[0].name == "test-app"
    assert deployment.workload_findings == [TEST_ERROR]
    assert [call.args[0] for call in mock_require_tool.call_args_list] == [
        "docker",
        "kind",
        "kubectl",
    ]
    name, work_dir, runtime = mock_class.call_args.args
    assert name.startswith("iacval-test-project-")
    assert work_dir == TEST_WORK_DIR.resolve()
    assert runtime == target_config.runtime
    environment.deploy.assert_called_once_with(
        TEST_DOCUMENTS, target_config, TEST_REPOSITORY_DIR
    )
    environment.delete.assert_called_once()


@pytest.mark.parametrize(
    "create, deploy, workloads, message",
    [
        (False, ([], True), ([], True), "Creating the kind cluster"),
        (True, ([], False), ([], True), "Deploying the Kubernetes manifests"),
        (True, ([], True), ([], False), "Waiting for the workloads"),
    ],
)
def test_kind_deployment_fail(target_config, create, deploy, workloads, message):
    tools, daemon, render, environment_class, _ = _patch_fixture()
    with tools, daemon, render, environment_class as mock_class:
        with patch(K8S_SUITE_CHECK_WORKLOADS, return_value=workloads):
            environment = mock_class.return_value
            environment.create.return_value = create
            environment.deploy.return_value = deploy

            with pytest.raises(pytest.fail.Exception, match=message):
                _start(target_config)

    environment.delete.assert_called_once()


def test_kind_deployment_fail_when_render_fails(target_config):
    tools, daemon, render, environment_class, _ = _patch_fixture(render=([], False))
    with tools, daemon, render, environment_class as mock_class:
        with pytest.raises(pytest.fail.Exception, match="Rendering the Kubernetes"):
            _start(target_config)

    mock_class.assert_not_called()


def test_kind_deployment_skip_when_daemon_not_running(target_config):
    tools, daemon, render, environment_class, _ = _patch_fixture(daemon=False)
    with tools, daemon, render, environment_class:
        with pytest.raises(pytest.skip.Exception, match="Docker daemon"):
            _start(target_config)


def test_kind_deployment_skip_when_kubernetes_missing(target_config):
    with pytest.raises(pytest.skip.Exception, match="No Kubernetes sources"):
        _start(replace(target_config, kubernetes=()))


def test_workloads_ready_fail_when_findings():
    deployment = suite.KindDeployment(Mock(), KubernetesModel(), [TEST_ERROR])

    with pytest.raises(pytest.fail.Exception, match="test-error"):
        suite.test_workloads_ready(deployment, Mock())


@patch(K8S_SUITE_CHECK_SERVICE_ENDPOINTS)
def test_service_endpoints_success(mock_check_service_endpoints):
    mock_check_service_endpoints.return_value = ([], True)

    suite.test_service_endpoints(TEST_DEPLOYMENT, Mock())

    mock_check_service_endpoints.assert_called_once_with(
        TEST_DEPLOYMENT.environment, TEST_DEPLOYMENT.model
    )


@pytest.mark.parametrize(
    "result, message",
    [(([], False), "Listing the EndpointSlices"), (([TEST_ERROR], True), "test-error")],
)
@patch(K8S_SUITE_CHECK_SERVICE_ENDPOINTS)
def test_service_endpoints_fail(mock_check_service_endpoints, result, message):
    mock_check_service_endpoints.return_value = result

    with pytest.raises(pytest.fail.Exception, match=message):
        suite.test_service_endpoints(TEST_DEPLOYMENT, Mock())


@patch(K8S_SUITE_CHECK_SERVICE)
def test_service_success(mock_check_service, target_config):
    mock_check_service.return_value = ([], True)

    suite.test_service(target_config.services[0], TEST_DEPLOYMENT, Mock())

    mock_check_service.assert_called_once_with(
        TEST_DEPLOYMENT.environment, TEST_DEPLOYMENT.model, target_config.services[0]
    )


@pytest.mark.parametrize(
    "result, message",
    [(([], False), "Running the probe"), (([TEST_ERROR], True), "test-error")],
)
@patch(K8S_SUITE_CHECK_SERVICE)
def test_service_fail(mock_check_service, target_config, result, message):
    mock_check_service.return_value = result

    with pytest.raises(pytest.fail.Exception, match=message):
        suite.test_service(target_config.services[0], TEST_DEPLOYMENT, Mock())


@patch(K8S_SUITE_CHECK_CONNECTION)
def test_connection_success(mock_check_connection, target_config):
    mock_check_connection.return_value = ([], True)

    suite.test_connection(target_config.connections[0], TEST_DEPLOYMENT, Mock())

    mock_check_connection.assert_called_once_with(
        TEST_DEPLOYMENT.environment, TEST_DEPLOYMENT.model, target_config.connections[0]
    )


@pytest.mark.parametrize(
    "result, message",
    [(([], False), "Running the probe"), (([TEST_ERROR], True), "test-error")],
)
@patch(K8S_SUITE_CHECK_CONNECTION)
def test_connection_fail(mock_check_connection, target_config, result, message):
    mock_check_connection.return_value = result

    with pytest.raises(pytest.fail.Exception, match=message):
        suite.test_connection(target_config.connections[0], TEST_DEPLOYMENT, Mock())
