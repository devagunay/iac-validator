from dataclasses import replace

import pytest

from iac_validator.compose import ComposePort, ComposeProject, ComposeService
from iac_validator.dockerfile import parse_dockerfile
from iac_validator.kubernetes import (
    Container,
    ContainerPort,
    KubernetesModel,
    Probe,
    Service,
    ServicePort,
    Workload,
)
from iac_validator.structural_checks import (
    RULES,
    DefectCategory,
    Finding,
    ModelPart,
    Severity,
    TargetModel,
)

TEST_DOCKERFILE = (
    "FROM python:3.13-slim AS base\nFROM base AS final\nEXPOSE 80\n"
    "USER test-user\nHEALTHCHECK CMD true\n"
)


def make_container(name, image, port, port_name):
    return Container(
        name=name,
        image=image,
        ports=(ContainerPort(port=port, name=port_name),),
        probes=(Probe(kind="readinessProbe", port=port_name),),
        has_requests=True,
        has_limits=True,
    )


@pytest.fixture
def app_service():
    return ComposeService(
        name="test-app",
        dockerfile="test-app/Dockerfile",
        ports=(ComposePort(target=80, published="8080"),),
        depends_on=(("test-db", "service_healthy"),),
    )


@pytest.fixture
def database_service():
    return ComposeService(
        name="test-db", image="postgres:17-alpine", expose=(5432,), has_healthcheck=True
    )


@pytest.fixture
def app_workload():
    return Workload(
        kind="Deployment",
        name="test-app",
        namespace="default",
        source="k8s/test-app.yaml",
        pod_labels={"app": "test-app"},
        containers=(make_container("test-app", "test-app:1.0.0", 80, "http"),),
    )


@pytest.fixture
def database_workload():
    return Workload(
        kind="Deployment",
        name="test-db",
        namespace="default",
        source="k8s/test-db.yaml",
        pod_labels={"app": "test-db"},
        containers=(
            make_container("postgres", "postgres:17-alpine", 5432, "postgres"),
        ),
    )


@pytest.fixture
def app_kubernetes_service():
    return Service(
        name="test-app",
        namespace="default",
        source="k8s/test-app.yaml",
        selector={"app": "test-app"},
        ports=(ServicePort(port=80, target_port="http"),),
    )


@pytest.fixture
def database_kubernetes_service():
    return Service(
        name="test-db",
        namespace="default",
        source="k8s/test-db.yaml",
        selector={"app": "test-db"},
        ports=(ServicePort(port=5432, target_port=5432),),
    )


@pytest.fixture
def model(
    app_service,
    database_service,
    app_workload,
    database_workload,
    app_kubernetes_service,
    database_kubernetes_service,
):
    return TargetModel(
        dockerfiles=[parse_dockerfile(TEST_DOCKERFILE, "test-app/Dockerfile")],
        compose=ComposeProject(
            name="test-project", services=(app_service, database_service)
        ),
        compose_source="docker-compose.yml",
        kubernetes=KubernetesModel(
            workloads=(app_workload, database_workload),
            services=(app_kubernetes_service, database_kubernetes_service),
        ),
        connection_targets=("test-db",),
    )


def with_compose_services(model, *services):
    return replace(
        model, compose=ComposeProject(name="test-project", services=services)
    )


def with_kubernetes(model, workloads=None, services=None):
    kubernetes = model.kubernetes
    return replace(
        model,
        kubernetes=KubernetesModel(
            workloads=kubernetes.workloads if workloads is None else workloads,
            services=kubernetes.services if services is None else services,
        ),
    )


def with_dockerfile(model, text):
    return replace(model, dockerfiles=[parse_dockerfile(text, "test-app/Dockerfile")])


def severities(findings):
    return [finding.severity for finding in findings]


@pytest.mark.parametrize("rule_id", list(RULES))
def test_rule_success_when_model_is_consistent(rule_id, model):
    assert RULES[rule_id].check(model) == []


@pytest.mark.parametrize("rule_id", list(RULES))
def test_rule_success_when_model_is_empty(rule_id):
    assert RULES[rule_id].check(TargetModel()) == []


def test_rules_registry():
    assert list(RULES) == [
        "DF-01",
        "DF-02",
        "DF-03",
        "DF-04",
        "CO-01",
        "CO-02",
        "CO-03",
        "CO-04",
        "K8-01",
        "K8-02",
        "K8-03",
        "K8-04",
        "K8-05",
        "X-01",
        "X-02",
    ]
    assert RULES["DF-03"].category == DefectCategory.SECURITY
    assert RULES["X-02"].requires == frozenset(
        {ModelPart.COMPOSE, ModelPart.KUBERNETES}
    )
    assert str(Severity.ERROR) == "error"
    assert str(DefectCategory.SERVICE) == "service"
    assert str(ModelPart.COMPOSE) == "compose"


def test_finding_str():
    assert (
        str(Finding("DF-01", Severity.ERROR, "test-app/Dockerfile", "test-message", 3))
        == "[DF-01] error: test-app/Dockerfile:3: test-message"
    )
    assert (
        str(Finding("CO-01", Severity.WARNING, "docker-compose.yml", "test-message"))
        == "[CO-01] warning: docker-compose.yml: test-message"
    )


def test_target_model_available_parts(model):
    assert model.available_parts == frozenset(ModelPart)
    assert TargetModel().available_parts == frozenset()


def test_target_model_kubernetes_containers_for(model):
    assert [
        container.name for container in model.kubernetes_containers_for("test-app")
    ] == ["test-app"]
    assert [
        container.name for container in model.kubernetes_containers_for("postgres")
    ] == ["postgres"]
    assert model.kubernetes_containers_for("test-missing") == []
    assert TargetModel().kubernetes_containers_for("test-app") == []


@pytest.mark.parametrize(
    "text, expected",
    [
        ("FROM python\n", [Severity.ERROR]),
        ("FROM python:latest AS build\n", [Severity.ERROR]),
        ("ARG TEST_TAG\nFROM python:${TEST_TAG}\n", [Severity.WARNING]),
        ("FROM python@sha256:abc\nFROM scratch\n", []),
    ],
)
def test_check_base_image_pinned(model, text, expected):
    findings = RULES["DF-01"].check(with_dockerfile(model, text))

    assert severities(findings) == expected
    assert all(finding.line > 0 for finding in findings)


def test_check_expose_declared_fail_when_expose_missing(model):
    findings = RULES["DF-02"].check(
        with_dockerfile(model, "FROM python:3.13\nUSER test-user\n")
    )

    assert severities(findings) == [Severity.ERROR]
    assert "80" in findings[0].message


def test_check_expose_declared_success_when_image_serves_no_ports(model, app_service):
    model = replace(
        with_compose_services(model, replace(app_service, ports=())), kubernetes=None
    )

    assert RULES["DF-02"].check(with_dockerfile(model, "FROM python:3.13\n")) == []


@pytest.mark.parametrize("user", ["", "USER root\n", "USER 0:0\n"])
def test_check_non_root_user_fail_when_user_is_root(model, user):
    findings = RULES["DF-03"].check(with_dockerfile(model, f"FROM python:3.13\n{user}"))

    assert severities(findings) == [Severity.ERROR]


@pytest.mark.parametrize("healthcheck", ["", "HEALTHCHECK NONE\n"])
def test_check_healthcheck_defined_fail_when_healthcheck_missing(model, healthcheck):
    findings = RULES["DF-04"].check(
        with_dockerfile(model, f"FROM python:3.13\n{healthcheck}")
    )

    assert severities(findings) == [Severity.WARNING]


def test_check_dependencies_exist_fail_when_dependency_undefined(model, app_service):
    findings = RULES["CO-01"].check(with_compose_services(model, app_service))

    assert severities(findings) == [Severity.ERROR]
    assert "test-db" in findings[0].message


@pytest.mark.parametrize(
    "host_ip, other_host_ip, expected",
    [
        ("", "", [Severity.ERROR]),
        ("127.0.0.1", "0.0.0.0", [Severity.ERROR]),
        ("127.0.0.1", "127.0.0.1", [Severity.ERROR]),
        ("127.0.0.1", "127.0.0.2", []),
    ],
)
def test_check_host_ports_unique(
    model, app_service, database_service, host_ip, other_host_ip, expected
):
    app = replace(
        app_service, ports=(ComposePort(target=80, published="8080", host_ip=host_ip),)
    )
    database = replace(
        database_service,
        ports=(
            ComposePort(target=5432, published="8079-8080", host_ip=other_host_ip),
            ComposePort(target=5433),
        ),
    )

    findings = RULES["CO-02"].check(with_compose_services(model, app, database))

    assert severities(findings) == expected


def test_check_host_ports_unique_success_when_protocols_differ(
    model, app_service, database_service
):
    database = replace(
        database_service,
        ports=(ComposePort(target=53, published="8080", protocol="udp"),),
    )

    assert (
        RULES["CO-02"].check(with_compose_services(model, app_service, database)) == []
    )


def test_check_healthy_dependency_has_healthcheck_fail_when_healthcheck_missing(
    model, app_service, database_service
):
    database = replace(database_service, has_healthcheck=False)

    findings = RULES["CO-03"].check(with_compose_services(model, app_service, database))

    assert severities(findings) == [Severity.ERROR]


def test_check_healthy_dependency_has_healthcheck_success_when_image_defines_healthcheck(
    model, app_service
):
    database = ComposeService(name="test-db", dockerfile="test-app/Dockerfile")

    assert (
        RULES["CO-03"].check(with_compose_services(model, app_service, database)) == []
    )


def test_check_healthy_dependency_has_healthcheck_success_when_condition_is_started(
    model, app_service, database_service
):
    app = replace(app_service, depends_on=(("test-db", "service_started"),))
    database = replace(database_service, has_healthcheck=False)

    assert RULES["CO-03"].check(with_compose_services(model, app, database)) == []


@pytest.mark.parametrize(
    "image, expected",
    [
        ("", [Severity.ERROR]),
        ("postgres", [Severity.ERROR]),
        ("postgres:${TEST_TAG}", [Severity.WARNING]),
    ],
)
def test_check_service_image_pinned(
    model, app_service, database_service, image, expected
):
    database = replace(database_service, image=image)

    findings = RULES["CO-04"].check(with_compose_services(model, app_service, database))

    assert severities(findings) == expected


def test_check_selector_matches_workload_fail_when_selector_matches_nothing(
    model, app_kubernetes_service
):
    service = replace(app_kubernetes_service, selector={"app": "test-other"})

    findings = RULES["K8-01"].check(with_kubernetes(model, services=(service,)))

    assert severities(findings) == [Severity.ERROR]


def test_check_selector_matches_workload_success_when_selector_missing(
    model, app_kubernetes_service
):
    service = replace(app_kubernetes_service, selector={})

    assert RULES["K8-01"].check(with_kubernetes(model, services=(service,))) == []


@pytest.mark.parametrize(
    "target_port, expected",
    [("test-other", [Severity.ERROR]), (81, [Severity.ERROR]), ("80", [])],
)
def test_check_target_port_matches_container(
    model, app_kubernetes_service, target_port, expected
):
    service = replace(
        app_kubernetes_service, ports=(ServicePort(port=80, target_port=target_port),)
    )

    findings = RULES["K8-02"].check(with_kubernetes(model, services=(service,)))

    assert severities(findings) == expected


def test_check_target_port_matches_container_warn_when_ports_undeclared(
    model, app_workload, app_kubernetes_service
):
    workload = replace(
        app_workload, containers=(Container(name="test-app", image="test-app:1.0.0"),)
    )
    service = replace(
        app_kubernetes_service, ports=(ServicePort(port=80, target_port=80),)
    )

    findings = RULES["K8-02"].check(
        with_kubernetes(model, workloads=(workload,), services=(service,))
    )

    assert severities(findings) == [Severity.WARNING]


def test_check_target_port_matches_container_success_when_no_workload_selected(
    model, app_kubernetes_service
):
    service = replace(app_kubernetes_service, selector={"app": "test-other"})

    assert RULES["K8-02"].check(with_kubernetes(model, services=(service,))) == []


@pytest.mark.parametrize(
    "port, expected",
    [("test-other", [Severity.ERROR]), (8080, [Severity.ERROR]), (80, [])],
)
def test_check_probe_port_declared(model, app_workload, port, expected):
    container = replace(
        app_workload.containers[0], probes=(Probe(kind="livenessProbe", port=port),)
    )
    workload = replace(app_workload, containers=(container,))

    findings = RULES["K8-03"].check(with_kubernetes(model, workloads=(workload,)))

    assert severities(findings) == expected


@pytest.mark.parametrize(
    "image, expected",
    [
        ("test-app", [Severity.ERROR]),
        ("test-app:latest", [Severity.ERROR]),
        ("{{ .Values.image }}", [Severity.WARNING]),
    ],
)
def test_check_container_image_pinned(model, app_workload, image, expected):
    workload = replace(
        app_workload, containers=(replace(app_workload.containers[0], image=image),)
    )

    findings = RULES["K8-04"].check(with_kubernetes(model, workloads=(workload,)))

    assert severities(findings) == expected


@pytest.mark.parametrize(
    "has_requests, has_limits, missing",
    [
        (False, True, "requests"),
        (True, False, "limits"),
        (False, False, "requests and limits"),
    ],
)
def test_check_resources_defined_warn_when_resources_missing(
    model, app_workload, has_requests, has_limits, missing
):
    container = replace(
        app_workload.containers[0], has_requests=has_requests, has_limits=has_limits
    )
    workload = replace(app_workload, containers=(container,))

    findings = RULES["K8-05"].check(with_kubernetes(model, workloads=(workload,)))

    assert severities(findings) == [Severity.WARNING]
    assert f"no resource {missing}." in findings[0].message


@pytest.mark.parametrize(
    "compose_ports, expected",
    [
        ((80, 9229), [Severity.WARNING, Severity.WARNING]),
        ((8080,), [Severity.ERROR, Severity.ERROR]),
    ],
)
def test_check_ports_consistent_compose_ports(
    model, app_service, compose_ports, expected
):
    app = replace(
        app_service, ports=tuple(ComposePort(target=port) for port in compose_ports)
    )

    findings = RULES["X-01"].check(with_compose_services(model, app))

    assert severities(findings) == expected


def test_check_ports_consistent_warn_when_build_stage_exposes_nothing(
    model, app_service
):
    app = replace(app_service, build_target="base")

    findings = RULES["X-01"].check(with_compose_services(model, app))

    assert severities(findings) == [Severity.WARNING]
    assert "Stage base" in findings[0].message


def test_check_ports_consistent_fail_when_dockerfile_exposes_other_port(model):
    findings = RULES["X-01"].check(
        with_dockerfile(model, "FROM python:3.13\nEXPOSE 8080\n")
    )

    assert severities(findings) == [Severity.ERROR, Severity.ERROR]


def test_check_ports_consistent_success_when_build_stage_missing(model, app_service):
    app = replace(app_service, build_target="test-missing")

    assert RULES["X-01"].check(with_compose_services(model, app)) == []


def test_check_hostnames_defined_fail_when_hostname_missing(model, app_service):
    findings = RULES["X-02"].check(
        with_kubernetes(
            replace(
                with_compose_services(model, app_service),
                connection_targets=("test-cache",),
            ),
            services=(),
        )
    )

    assert severities(findings) == [Severity.ERROR] * 4
    assert {finding.message.split()[2] for finding in findings} == {
        "test-cache",
        "test-db",
    }


def test_check_expose_declared_success_when_compose_missing(model):
    model = replace(with_dockerfile(model, "FROM python:3.13\n"), compose=None)

    assert RULES["DF-02"].check(model) == []
