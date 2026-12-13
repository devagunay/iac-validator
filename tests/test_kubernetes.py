import pytest
import yaml

from iac_validator.kubernetes import ManifestDocument, Probe, parse_manifests
from tests.conftest import DATA_DIR


@pytest.fixture
def model():
    contents = yaml.safe_load_all(
        (DATA_DIR / "manifests.yaml").read_text(encoding="utf-8")
    )
    return parse_manifests(
        [ManifestDocument("k8s/test.yaml", content) for content in contents]
    )


def test_parse_manifests_success(model):
    app, cron, pod = model.workloads
    service = model.services[0]

    assert [workload.kind for workload in model.workloads] == [
        "Deployment",
        "CronJob",
        "Pod",
    ]
    assert app.namespace == "test-namespace"
    assert app.pod_labels == {"app": "test-app"}
    assert [container.name for container in app.containers] == ["test-init", "test-app"]
    assert [container.name for container in app.app_containers] == ["test-app"]
    assert app.app_containers[0].probes == (
        Probe(kind="livenessProbe", port="http"),
        Probe(kind="readinessProbe", port=80),
    )
    assert app.app_containers[0].port_numbers == frozenset({80})
    assert app.app_containers[0].port_names == frozenset({"http"})
    assert app.app_containers[0].has_requests is True
    assert app.app_containers[0].has_limits is True
    assert app.source == "k8s/test.yaml"
    assert cron.namespace == "default"
    assert cron.containers[0].image == "busybox"
    assert pod.pod_labels == {"app": "test-pod"}
    assert service.type == "NodePort"
    assert [port.target_port for port in service.ports] == ["http", 80]


def test_kubernetes_model_selection(model):
    service = model.services[0]

    assert model.selected_workloads(service) == (model.workloads[0],)
    assert model.get_service("test-app") is service
    assert model.get_service("test-missing") is None
    assert service.selects(model.workloads[2]) is False
