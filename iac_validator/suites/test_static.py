"""Static layer: checks the IaC files of the target with hadolint, kubeconform
and docker compose config."""

from collections.abc import Callable
from pathlib import Path
from types import MappingProxyType

import pytest

from iac_validator import static_checks
from iac_validator.config import KubernetesSource, KubernetesSourceType, TargetConfig
from iac_validator.plugin import report_findings, require_tool

pytestmark = pytest.mark.static

# Kubernetes schemas downloaded by kubeconform are cached below the work directory
SCHEMA_CACHE_DIR_NAME = "kubeconform-cache"
RENDER_TOOLS = MappingProxyType(
    {KubernetesSourceType.KUSTOMIZE: "kubectl", KubernetesSourceType.HELM: "helm"}
)


def test_hadolint(
    dockerfile_path: str,
    repository_dir: Path,
    target_config: TargetConfig,
    record_property: Callable[[str, object], None],
) -> None:
    """The Dockerfile has no hadolint violations at or above the configured
    failure threshold."""
    require_tool("hadolint")

    findings, success = static_checks.run_hadolint(
        repository_dir, dockerfile_path, target_config.static.hadolint_failure_threshold
    )

    if not success:
        pytest.fail(f"Running hadolint on {dockerfile_path} failed.", pytrace=False)
    report_findings(findings, record_property)


def test_kubeconform(
    kubernetes_source: KubernetesSource,
    repository_dir: Path,
    work_dir: Path,
    target_config: TargetConfig,
    record_property: Callable[[str, object], None],
) -> None:
    """The resources of the Kubernetes source conform to the Kubernetes API
    schemas."""
    require_tool("kubeconform")
    if kubernetes_source.type in RENDER_TOOLS:
        require_tool(RENDER_TOOLS[kubernetes_source.type])

    findings, success = static_checks.run_kubeconform(
        repository_dir,
        kubernetes_source,
        target_config.static,
        work_dir / SCHEMA_CACHE_DIR_NAME,
    )

    if not success:
        pytest.fail(
            f"Running kubeconform on {kubernetes_source.path} failed.", pytrace=False
        )
    report_findings(findings, record_property)


def test_compose_config(
    repository_dir: Path,
    target_config: TargetConfig,
    record_property: Callable[[str, object], None],
) -> None:
    """The Compose files are valid according to the Compose specification."""
    if target_config.compose is None:
        pytest.skip("No Compose files are configured.")
    require_tool("docker")

    findings, success = static_checks.run_compose_validation(
        repository_dir, target_config.compose
    )

    if not success:
        pytest.fail("Running docker compose config failed.", pytrace=False)
    report_findings(findings, record_property)
