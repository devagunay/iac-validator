"""Static analysis layer: hadolint, kubeconform and docker compose config
results converted into findings."""

from pathlib import Path

from loguru import logger

from iac_validator import render
from iac_validator.config import (
    HADOLINT_LEVELS,
    ComposeSettings,
    KubernetesSource,
    KubernetesSourceType,
    StaticSettings,
)
from iac_validator.helpers import DockerHelper, HadolintHelper, KubeconformHelper
from iac_validator.structural_checks import Finding, Severity

KUBECONFORM_FAILED_STATUSES = frozenset({"statusInvalid", "statusError"})
KUBECONFORM_STDIN = "stdin"


def run_hadolint(
    repository_dir: Path, dockerfile: str, failure_threshold: str
) -> tuple[list[Finding], bool]:
    """Get the hadolint violations of a Dockerfile as findings; violations at
    or above the failure threshold are errors, the others warnings."""
    violations, success = HadolintHelper.lint(dockerfile, repository_dir)
    if not success:
        return [], False
    failing_levels = HADOLINT_LEVELS[: HADOLINT_LEVELS.index(failure_threshold) + 1]
    return [
        Finding(
            rule_id=f"hadolint:{violation.get('code', '')}",
            severity=(
                Severity.ERROR
                if violation.get("level") in failing_levels
                else Severity.WARNING
            ),
            file=dockerfile,
            message=f"{violation.get('message', '')} ({violation.get('level', '')})",
            line=int(violation.get("line", 0)),
        )
        for violation in violations
    ], True


def kubeconform_options(settings: StaticSettings, cache_dir: Path) -> list[str]:
    """Get the kubeconform options for the static analysis settings."""
    options = ["-strict", "-cache", str(cache_dir)]
    if settings.kubernetes_version:
        options += ["-kubernetes-version", settings.kubernetes_version]
    for location in settings.schema_locations:
        options += ["-schema-location", location]
    if settings.ignore_missing_schemas:
        options.append("-ignore-missing-schemas")
    return options


def run_kubeconform(
    repository_dir: Path,
    source: KubernetesSource,
    settings: StaticSettings,
    cache_dir: Path,
) -> tuple[list[Finding], bool]:
    """Get the resources of a Kubernetes source that do not conform to the
    Kubernetes schemas as findings."""
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
    except OSError as ex:
        logger.error(f"Creating the schema cache {cache_dir} failed. Cause: {repr(ex)}")
        return [], False
    targets: list[str] = []
    manifest_text = None
    if source.type == KubernetesSourceType.PLAIN:
        targets = [source.path]
    else:
        manifest_text, success = render.render_packaged_source(source, repository_dir)
        if not success:
            return [], False
    resources, success = KubeconformHelper.validate(
        targets, kubeconform_options(settings, cache_dir), repository_dir, manifest_text
    )
    if not success:
        return [], False
    return [
        Finding(
            rule_id="kubeconform",
            severity=Severity.ERROR,
            file=(
                source.path
                if resource.get("filename", KUBECONFORM_STDIN) == KUBECONFORM_STDIN
                else Path(resource["filename"]).as_posix()
            ),
            message=(
                f"{resource.get('kind') or 'Resource'} {resource.get('name', '')}: "
                f"{resource.get('msg', '')}"
            ),
        )
        for resource in resources
        if resource.get("status") in KUBECONFORM_FAILED_STATUSES
    ], True


def run_compose_validation(
    repository_dir: Path, settings: ComposeSettings
) -> tuple[list[Finding], bool]:
    """Get the Compose validation error as a finding."""
    error, success = DockerHelper.validate_compose(
        [repository_dir / compose_file for compose_file in settings.files],
        repository_dir,
        settings.profiles,
    )
    if not success:
        return [], False
    if not error:
        return [], True
    return [
        Finding(
            rule_id="compose-config",
            severity=Severity.ERROR,
            file=", ".join(settings.files),
            message=error,
        )
    ], True
