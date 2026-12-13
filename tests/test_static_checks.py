from pathlib import Path
from unittest.mock import patch

import pytest

from iac_validator import static_checks
from iac_validator.config import (
    ComposeSettings,
    KubernetesSource,
    KubernetesSourceType,
    StaticSettings,
)
from iac_validator.structural_checks import Finding, Severity
from tests.conftest import (
    STATIC_HADOLINT_LINT,
    STATIC_KUBECONFORM_VALIDATE,
    STATIC_PATH_MKDIR,
    STATIC_RENDER_PACKAGED_SOURCE,
    STATIC_VALIDATE_COMPOSE,
)

TEST_VIOLATIONS = [
    {"code": "DL3006", "level": "error", "line": 1, "message": "test-error-message"},
    {"code": "DL3008", "level": "warning", "line": 3, "message": "test-warning"},
    {"code": "DL3059", "level": "info", "line": 5, "message": "test-info"},
]
TEST_RESOURCES = [
    {
        "filename": "stdin",
        "kind": "Service",
        "name": "test-app",
        "status": "statusValid",
    },
    {
        "filename": "stdin",
        "kind": "Deployment",
        "name": "test-app",
        "status": "statusInvalid",
        "msg": "test-invalid",
    },
    {
        "filename": "k8s\\test.yaml",
        "kind": "",
        "name": "",
        "status": "statusError",
        "msg": "test-error",
    },
    {"filename": "k8s/test.yaml", "kind": "Secret", "status": "statusSkipped"},
]


@pytest.mark.parametrize(
    "threshold, expected",
    [
        ("error", [Severity.ERROR, Severity.WARNING, Severity.WARNING]),
        ("warning", [Severity.ERROR, Severity.ERROR, Severity.WARNING]),
        ("style", [Severity.ERROR, Severity.ERROR, Severity.ERROR]),
    ],
)
@patch(STATIC_HADOLINT_LINT)
def test_run_hadolint_success(mock_lint, threshold, expected):
    mock_lint.return_value = (TEST_VIOLATIONS, True)

    findings, success = static_checks.run_hadolint(
        Path("test-dir"), "test-app/Dockerfile", threshold
    )

    assert success is True
    assert [finding.severity for finding in findings] == expected
    assert findings[0] == Finding(
        rule_id="hadolint:DL3006",
        severity=Severity.ERROR,
        file="test-app/Dockerfile",
        message="test-error-message (error)",
        line=1,
    )


@patch(STATIC_HADOLINT_LINT)
def test_run_hadolint_fail_when_lint_fails(mock_lint):
    mock_lint.return_value = ([], False)

    findings, success = static_checks.run_hadolint(
        Path("test-dir"), "test-app/Dockerfile", "error"
    )

    assert success is False
    assert findings == []


def test_kubeconform_options_success():
    options = static_checks.kubeconform_options(
        StaticSettings(
            kubernetes_version="1.33.0",
            schema_locations=("default", "test-schemas"),
            ignore_missing_schemas=True,
        ),
        Path("test-cache"),
    )

    assert options == [
        "-strict",
        "-cache",
        "test-cache",
        "-kubernetes-version",
        "1.33.0",
        "-schema-location",
        "default",
        "-schema-location",
        "test-schemas",
        "-ignore-missing-schemas",
    ]


def test_kubeconform_options_success_when_defaults():
    options = static_checks.kubeconform_options(StaticSettings(), Path("test-cache"))

    assert options == ["-strict", "-cache", "test-cache"]


@patch(STATIC_RENDER_PACKAGED_SOURCE)
@patch(STATIC_KUBECONFORM_VALIDATE)
def test_run_kubeconform_success_when_plain(mock_validate, mock_render, tmp_path):
    mock_validate.return_value = (TEST_RESOURCES, True)

    findings, success = static_checks.run_kubeconform(
        tmp_path,
        KubernetesSource(KubernetesSourceType.PLAIN, "k8s"),
        StaticSettings(),
        tmp_path / "test-cache",
    )

    assert success is True
    assert findings == [
        Finding(
            rule_id="kubeconform",
            severity=Severity.ERROR,
            file="k8s",
            message="Deployment test-app: test-invalid",
        ),
        Finding(
            rule_id="kubeconform",
            severity=Severity.ERROR,
            file=Path("k8s\\test.yaml").as_posix(),
            message="Resource : test-error",
        ),
    ]
    assert (tmp_path / "test-cache").is_dir()
    assert mock_validate.call_args.args[0] == ["k8s"]
    assert mock_validate.call_args.args[3] is None
    mock_render.assert_not_called()


@patch(STATIC_RENDER_PACKAGED_SOURCE)
@patch(STATIC_KUBECONFORM_VALIDATE)
def test_run_kubeconform_success_when_packaged(mock_validate, mock_render, tmp_path):
    mock_render.return_value = ("test-manifest", True)
    mock_validate.return_value = ([], True)

    findings, success = static_checks.run_kubeconform(
        tmp_path,
        KubernetesSource(KubernetesSourceType.HELM, "charts/test-chart"),
        StaticSettings(),
        tmp_path / "test-cache",
    )

    assert success is True
    assert findings == []
    assert mock_validate.call_args.args[0] == []
    assert mock_validate.call_args.args[3] == "test-manifest"


@patch(STATIC_RENDER_PACKAGED_SOURCE)
@patch(STATIC_KUBECONFORM_VALIDATE)
def test_run_kubeconform_fail_when_render_fails(mock_validate, mock_render, tmp_path):
    mock_render.return_value = ("", False)

    findings, success = static_checks.run_kubeconform(
        tmp_path,
        KubernetesSource(KubernetesSourceType.KUSTOMIZE, "test-kustomize"),
        StaticSettings(),
        tmp_path / "test-cache",
    )

    assert success is False
    assert findings == []
    mock_validate.assert_not_called()


@patch(STATIC_KUBECONFORM_VALIDATE)
def test_run_kubeconform_fail_when_validate_fails(mock_validate, tmp_path):
    mock_validate.return_value = ([], False)

    findings, success = static_checks.run_kubeconform(
        tmp_path,
        KubernetesSource(KubernetesSourceType.PLAIN, "k8s"),
        StaticSettings(),
        tmp_path / "test-cache",
    )

    assert success is False
    assert findings == []


@patch(STATIC_KUBECONFORM_VALIDATE)
@patch(STATIC_PATH_MKDIR)
def test_run_kubeconform_fail_when_cache_not_created(mock_mkdir, mock_validate):
    mock_mkdir.side_effect = OSError("test-error")

    findings, success = static_checks.run_kubeconform(
        Path("test-dir"),
        KubernetesSource(KubernetesSourceType.PLAIN, "k8s"),
        StaticSettings(),
        Path("test-cache"),
    )

    assert success is False
    assert findings == []
    mock_validate.assert_not_called()


@pytest.mark.parametrize(
    "result, expected",
    [
        (("", True), ([], True)),
        (("", False), ([], False)),
        (
            ("test-compose-error", True),
            (
                [
                    Finding(
                        rule_id="compose-config",
                        severity=Severity.ERROR,
                        file="docker-compose.yml, docker-compose.test.yml",
                        message="test-compose-error",
                    )
                ],
                True,
            ),
        ),
    ],
)
@patch(STATIC_VALIDATE_COMPOSE)
def test_run_compose_validation(mock_validate_compose, result, expected):
    mock_validate_compose.return_value = result

    output = static_checks.run_compose_validation(
        Path("test-dir"),
        ComposeSettings(
            files=("docker-compose.yml", "docker-compose.test.yml"),
            profiles=("test-profile",),
        ),
    )

    assert output == expected
    assert mock_validate_compose.call_args.args == (
        [Path("test-dir/docker-compose.yml"), Path("test-dir/docker-compose.test.yml")],
        Path("test-dir"),
        ("test-profile",),
    )
