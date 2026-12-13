from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call, patch

import pytest

from iac_validator.config import KubernetesSource, KubernetesSourceType
from iac_validator.structural_checks import Finding, Severity
from iac_validator.suites import test_static as suite
from tests.conftest import (
    PLUGIN_WARNINGS_WARN,
    STATIC_SUITE_REQUIRE_TOOL,
    STATIC_SUITE_RUN_COMPOSE_VALIDATION,
    STATIC_SUITE_RUN_HADOLINT,
    STATIC_SUITE_RUN_KUBECONFORM,
)

TEST_REPOSITORY_DIR = Path("test-dir")
TEST_ERROR = Finding("test-rule", Severity.ERROR, "test-file", "test-error")
TEST_WARNING = Finding("test-rule", Severity.WARNING, "test-file", "test-warning")


@patch(PLUGIN_WARNINGS_WARN)
@patch(STATIC_SUITE_RUN_HADOLINT)
@patch(STATIC_SUITE_REQUIRE_TOOL)
def test_hadolint_success(
    mock_require_tool, mock_run_hadolint, mock_warn, target_config
):
    mock_run_hadolint.return_value = ([TEST_WARNING], True)

    suite.test_hadolint(
        "test-app/Dockerfile", TEST_REPOSITORY_DIR, target_config, Mock()
    )

    mock_require_tool.assert_called_once_with("hadolint")
    mock_run_hadolint.assert_called_once_with(
        TEST_REPOSITORY_DIR, "test-app/Dockerfile", "error"
    )
    mock_warn.assert_called_once()


@pytest.mark.parametrize(
    "result, message",
    [(([], False), "Running hadolint"), (([TEST_ERROR], True), "test-error")],
)
@patch(STATIC_SUITE_RUN_HADOLINT)
@patch(STATIC_SUITE_REQUIRE_TOOL)
def test_hadolint_fail(
    _mock_require_tool, mock_run_hadolint, target_config, result, message
):
    mock_run_hadolint.return_value = result

    with pytest.raises(pytest.fail.Exception, match=message):
        suite.test_hadolint(
            "test-app/Dockerfile", TEST_REPOSITORY_DIR, target_config, Mock()
        )


@pytest.mark.parametrize(
    "source_type, expected_tools",
    [
        (KubernetesSourceType.PLAIN, [call("kubeconform")]),
        (KubernetesSourceType.KUSTOMIZE, [call("kubeconform"), call("kubectl")]),
        (KubernetesSourceType.HELM, [call("kubeconform"), call("helm")]),
    ],
)
@patch(STATIC_SUITE_RUN_KUBECONFORM)
@patch(STATIC_SUITE_REQUIRE_TOOL)
def test_kubeconform_success(
    mock_require_tool, mock_run_kubeconform, target_config, source_type, expected_tools
):
    mock_run_kubeconform.return_value = ([], True)
    source = KubernetesSource(source_type, "test-source")

    suite.test_kubeconform(
        source, TEST_REPOSITORY_DIR, Path(".work"), target_config, Mock()
    )

    assert mock_require_tool.call_args_list == expected_tools
    mock_run_kubeconform.assert_called_once_with(
        TEST_REPOSITORY_DIR,
        source,
        target_config.static,
        Path(".work") / "kubeconform-cache",
    )


@pytest.mark.parametrize(
    "result, message",
    [(([], False), "Running kubeconform"), (([TEST_ERROR], True), "test-error")],
)
@patch(STATIC_SUITE_RUN_KUBECONFORM)
@patch(STATIC_SUITE_REQUIRE_TOOL)
def test_kubeconform_fail(
    _mock_require_tool, mock_run_kubeconform, target_config, result, message
):
    mock_run_kubeconform.return_value = result

    with pytest.raises(pytest.fail.Exception, match=message):
        suite.test_kubeconform(
            KubernetesSource(KubernetesSourceType.PLAIN, "k8s"),
            TEST_REPOSITORY_DIR,
            Path(".work"),
            target_config,
            Mock(),
        )


@patch(STATIC_SUITE_RUN_COMPOSE_VALIDATION)
@patch(STATIC_SUITE_REQUIRE_TOOL)
def test_compose_config_success(
    mock_require_tool, mock_run_compose_validation, target_config
):
    mock_run_compose_validation.return_value = ([], True)

    suite.test_compose_config(TEST_REPOSITORY_DIR, target_config, Mock())

    mock_require_tool.assert_called_once_with("docker")
    mock_run_compose_validation.assert_called_once_with(
        TEST_REPOSITORY_DIR, target_config.compose
    )


@pytest.mark.parametrize(
    "result, message",
    [(([], False), "Running docker compose"), (([TEST_ERROR], True), "test-error")],
)
@patch(STATIC_SUITE_RUN_COMPOSE_VALIDATION)
@patch(STATIC_SUITE_REQUIRE_TOOL)
def test_compose_config_fail(
    _mock_require_tool, mock_run_compose_validation, target_config, result, message
):
    mock_run_compose_validation.return_value = result

    with pytest.raises(pytest.fail.Exception, match=message):
        suite.test_compose_config(TEST_REPOSITORY_DIR, target_config, Mock())


@patch(STATIC_SUITE_RUN_COMPOSE_VALIDATION)
def test_compose_config_skip_when_compose_missing(
    mock_run_compose_validation, target_config
):
    with pytest.raises(pytest.skip.Exception, match="No Compose files"):
        suite.test_compose_config(
            TEST_REPOSITORY_DIR, replace(target_config, compose=None), Mock()
        )

    mock_run_compose_validation.assert_not_called()
