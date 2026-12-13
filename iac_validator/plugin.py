"""pytest plugin that provides the target configuration and the parsed IaC
models to the generic validation suites, and runs the suites."""

import json
import sys
import warnings
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import MappingProxyType

import pytest
from loguru import logger

from iac_validator import render
from iac_validator.config import (
    ConnectionExpectation,
    KubernetesSource,
    Layer,
    ServiceExpectation,
    TargetConfig,
    load_target_config,
)
from iac_validator.helpers import resolve_executable
from iac_validator.structural_checks import Finding, ModelPart, Severity, TargetModel

SUITES_DIR = Path(__file__).resolve().parent / "suites"
SUITE_FILES = MappingProxyType(
    {
        Layer.STATIC: ("test_static.py",),
        Layer.STRUCTURAL: ("test_structural.py",),
        Layer.RUNTIME: ("test_runtime_compose.py", "test_runtime_k8s.py"),
    }
)
PYTEST_EXIT_SUCCESS = 0
# Target configuration loaded once at collection time to parametrize the tests
COLLECTION_CONFIG_KEY = pytest.StashKey[TargetConfig | None]()


class IacFindingWarning(UserWarning):
    """Finding with warning severity, reported without failing the test."""


@dataclass
class RenderedTarget:
    """Target model with the reasons why model parts are missing."""

    model: TargetModel
    failures: dict[ModelPart, str] = field(default_factory=dict)
    unavailable: dict[ModelPart, str] = field(default_factory=dict)


def pytest_addoption(parser: pytest.Parser) -> None:
    """Add the command line options of the validator to pytest."""
    group = parser.getgroup("iac-validator")
    group.addoption(
        "--iac-target",
        dest="iac_target",
        default="",
        help="Path of the target configuration YAML file.",
    )
    group.addoption(
        "--iac-work-dir",
        dest="iac_work_dir",
        default=".work",
        help="Directory the target repositories are cloned into.",
    )


def pytest_configure(config: pytest.Config) -> None:
    """Register a marker for every validation layer."""
    for layer in Layer:
        config.addinivalue_line(
            "markers", f"{layer}: tests of the {layer} validation layer."
        )


def get_collection_config(config: pytest.Config) -> TargetConfig | None:
    """Get the target configuration given with --iac-target, or None when it
    is missing or invalid."""
    if COLLECTION_CONFIG_KEY not in config.stash:
        target = config.getoption("iac_target")
        loaded = load_target_config(Path(target))[0] if target else None
        config.stash[COLLECTION_CONFIG_KEY] = loaded
    return config.stash[COLLECTION_CONFIG_KEY]


def _source_id(source: KubernetesSource) -> str:
    """Get the test ID of a Kubernetes source."""
    return f"{source.type}:{source.path}"


def _service_id(expectation: ServiceExpectation) -> str:
    """Get the test ID of a service expectation."""
    return f"{expectation.name}:{expectation.port}"


def _connection_id(expectation: ConnectionExpectation) -> str:
    """Get the test ID of a connection expectation."""
    return f"{expectation.source}->{expectation.target}:{expectation.port}"


# Fixture name -> target configuration items and test ID function
PARAMETERS = MappingProxyType(
    {
        "dockerfile_path": (lambda config: config.dockerfiles, str),
        "kubernetes_source": (lambda config: config.kubernetes, _source_id),
        "service_expectation": (lambda config: config.services, _service_id),
        "connection_expectation": (lambda config: config.connections, _connection_id),
    }
)


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    """Parametrize the static and runtime tests with the items of the target
    configuration."""
    for name, (get_items, get_id) in PARAMETERS.items():
        if name in metafunc.fixturenames:
            config = get_collection_config(metafunc.config)
            metafunc.parametrize(
                name, list(get_items(config)) if config else [], ids=get_id
            )


def require_tool(name: str) -> None:
    """Skip the test when the command line tool is not installed."""
    if not resolve_executable(name):
        pytest.skip(f"The {name} command line tool is not installed.")


def report_findings(
    findings: list[Finding], record_property: Callable[[str, object], None]
) -> None:
    """Record the findings in the JUnit XML report, emit the warnings and fail
    the test when there are errors."""
    record_property("findings", json.dumps([asdict(finding) for finding in findings]))
    for finding in findings:
        if finding.severity == Severity.WARNING:
            warnings.warn(IacFindingWarning(str(finding)))
    errors = [
        str(finding) for finding in findings if finding.severity == Severity.ERROR
    ]
    if errors:
        pytest.fail("\n".join(errors), pytrace=False)


@pytest.fixture(scope="session", name="work_dir")
def fixture_work_dir(pytestconfig: pytest.Config) -> Path:
    """Directory the target repositories and tool caches are kept in."""
    return Path(pytestconfig.getoption("iac_work_dir"))


@pytest.fixture(scope="session", name="target_config")
def fixture_target_config(pytestconfig: pytest.Config) -> TargetConfig:
    """Target configuration given with --iac-target."""
    target = pytestconfig.getoption("iac_target")
    if not target:
        pytest.skip("No target configuration is given with --iac-target.")
    config, success = load_target_config(Path(target))
    if not success or config is None:
        pytest.fail(f"Loading the target configuration {target} failed.", pytrace=False)
    return config


@pytest.fixture(scope="session", name="repository_dir")
def fixture_repository_dir(work_dir: Path, target_config: TargetConfig) -> Path:
    """Target repository checked out at the pinned commit."""
    path, success = render.prepare_repository(target_config, work_dir, dry_run=False)
    if not success or path is None:
        pytest.fail(
            f"Preparing the repository of {target_config.name} failed.", pytrace=False
        )
    return path


def render_target(config: TargetConfig, repo_dir: Path) -> RenderedTarget:
    """Parse the Dockerfiles, Compose files and Kubernetes manifests of the
    target into a model, recording why a part is missing."""
    rendered = RenderedTarget(
        model=TargetModel(
            connection_targets=tuple(
                connection.target for connection in config.connections
            )
        )
    )
    if not config.dockerfiles:
        rendered.unavailable[ModelPart.DOCKERFILE] = "No Dockerfiles are configured."
    else:
        dockerfiles, success = render.load_dockerfiles(config, repo_dir)
        rendered.model.dockerfiles = dockerfiles
        if not success:
            rendered.failures[ModelPart.DOCKERFILE] = "Reading a Dockerfile failed."

    if config.compose is None:
        rendered.unavailable[ModelPart.COMPOSE] = "No Compose files are configured."
    elif not resolve_executable("docker"):
        rendered.unavailable[ModelPart.COMPOSE] = "The docker CLI is not installed."
    else:
        compose, success = render.render_compose(config, repo_dir)
        rendered.model.compose = compose
        rendered.model.compose_source = ", ".join(config.compose.files)
        if not success:
            rendered.failures[ModelPart.COMPOSE] = "Resolving the Compose files failed."

    if not config.kubernetes:
        rendered.unavailable[ModelPart.KUBERNETES] = (
            "No Kubernetes sources are configured."
        )
    else:
        kubernetes, success = render.render_kubernetes(config, repo_dir)
        rendered.model.kubernetes = kubernetes
        if not success:
            rendered.failures[ModelPart.KUBERNETES] = (
                "Rendering the Kubernetes manifests failed."
            )
    return rendered


@pytest.fixture(scope="session", name="rendered_target")
def fixture_rendered_target(
    target_config: TargetConfig, repository_dir: Path
) -> RenderedTarget:
    """Parsed IaC model of the target repository."""
    return render_target(target_config, repository_dir)


def run_layers(
    target_path: Path, layers: Sequence[str], work_dir: Path, report_path: Path
) -> bool:
    """Run the suites of the selected layers against the target with pytest
    and write a JUnit XML report."""
    suite_paths = []
    for layer in (layer for layer in Layer if str(layer) in layers):
        suite_files = SUITE_FILES.get(layer, ())
        if not suite_files:
            logger.warning(f"Layer {layer} is not implemented yet and is skipped.")
        suite_paths += [str(SUITES_DIR / suite_file) for suite_file in suite_files]
    if not suite_paths:
        logger.error(
            "Running the validation failed. Cause: no implemented layer is selected."
        )
        return False

    logger.info(f"Running the {', '.join(layers)} layer(s) against {target_path}.")
    exit_code = pytest.main(
        [
            *suite_paths,
            "-c",
            str(SUITES_DIR / "pytest.ini"),
            "--rootdir",
            str(SUITES_DIR),
            f"--iac-target={target_path.resolve()}",
            f"--iac-work-dir={work_dir.resolve()}",
            f"--junitxml={report_path.resolve()}",
        ],
        plugins=[sys.modules[__name__]],
    )
    if exit_code != PYTEST_EXIT_SUCCESS:
        logger.error(
            f"Validation of {target_path} failed with pytest exit code {exit_code}."
        )
        return False
    logger.success(f"Validation of {target_path} passed.")
    return True
