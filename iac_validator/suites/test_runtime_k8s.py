"""Runtime layer on Kubernetes: deploys the manifests of the target into a
temporary kind cluster and checks its workloads, Services and connections."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from iac_validator import kind_runtime, render
from iac_validator.config import ConnectionExpectation, ServiceExpectation, TargetConfig
from iac_validator.helpers import ComposeProjectHelper
from iac_validator.kubernetes import KubernetesModel, parse_manifests
from iac_validator.plugin import report_findings, require_tool
from iac_validator.structural_checks import Finding

pytestmark = pytest.mark.runtime

REQUIRED_TOOLS = ("docker", "kind", "kubectl")


@dataclass
class KindDeployment:
    """Manifests deployed into a kind cluster and the result of waiting for
    their workloads."""

    environment: kind_runtime.KindEnvironment
    model: KubernetesModel
    workload_findings: list[Finding] = field(default_factory=list)


@pytest.fixture(scope="module", name="kind_deployment")
def fixture_kind_deployment(
    repository_dir: Path, work_dir: Path, target_config: TargetConfig
) -> Iterator[KindDeployment]:
    """Manifests of the target deployed into a temporary kind cluster whose
    workloads were waited for; the cluster is deleted after the tests of the
    module."""
    if not target_config.kubernetes:
        pytest.skip("No Kubernetes sources are configured.")
    for tool in REQUIRED_TOOLS:
        require_tool(tool)
    if not ComposeProjectHelper.is_daemon_running():
        pytest.skip("The Docker daemon is not running.")

    documents, success = render.render_kubernetes_documents(
        target_config, repository_dir
    )
    if not success:
        pytest.fail("Rendering the Kubernetes manifests failed.", pytrace=False)
    environment = kind_runtime.KindEnvironment(
        kind_runtime.cluster_name(target_config.name),
        work_dir.resolve(),
        target_config.runtime,
    )
    try:
        if not environment.create():
            pytest.fail("Creating the kind cluster failed.", pytrace=False)
        deployed, success = environment.deploy(documents, target_config, repository_dir)
        if not success:
            pytest.fail("Deploying the Kubernetes manifests failed.", pytrace=False)
        deployment = KindDeployment(environment, parse_manifests(deployed))
        deployment.workload_findings, success = kind_runtime.check_workloads(
            environment, deployment.model
        )
        if not success:
            pytest.fail("Waiting for the workloads failed.", pytrace=False)
        yield deployment
    finally:
        environment.delete()


def test_workloads_ready(
    kind_deployment: KindDeployment,
    record_property: Callable[[str, object], None],
) -> None:
    """Every workload is rolled out and every Job is complete."""
    report_findings(kind_deployment.workload_findings, record_property)


def test_service_endpoints(
    kind_deployment: KindDeployment,
    record_property: Callable[[str, object], None],
) -> None:
    """Every Service with a selector has a ready endpoint."""
    findings, success = kind_runtime.check_service_endpoints(
        kind_deployment.environment, kind_deployment.model
    )

    if not success:
        pytest.fail("Listing the EndpointSlices failed.", pytrace=False)
    report_findings(findings, record_property)


def test_service(
    service_expectation: ServiceExpectation,
    kind_deployment: KindDeployment,
    record_property: Callable[[str, object], None],
) -> None:
    """The Service forwards to the expected container port, accepts
    connections and its HTTP endpoint returns the expected status."""
    findings, success = kind_runtime.check_service(
        kind_deployment.environment, kind_deployment.model, service_expectation
    )

    if not success:
        pytest.fail("Running the probe container failed.", pytrace=False)
    report_findings(findings, record_property)


def test_connection(
    connection_expectation: ConnectionExpectation,
    kind_deployment: KindDeployment,
    record_property: Callable[[str, object], None],
) -> None:
    """A pod of the source workload can connect to the target Service port."""
    findings, success = kind_runtime.check_connection(
        kind_deployment.environment, kind_deployment.model, connection_expectation
    )

    if not success:
        pytest.fail("Running the probe container failed.", pytrace=False)
    report_findings(findings, record_property)
