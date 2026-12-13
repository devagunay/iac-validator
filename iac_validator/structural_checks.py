"""Structural rules that check the consistency of Dockerfile, Compose and
Kubernetes models.

Every rule is a function of the target model that returns findings, so the
rules run without Docker and are independent of pytest. Each rule is mapped to
a defect category of the Gang of Eight taxonomy for IaC scripts.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType

from iac_validator.compose import ComposeProject, ComposeService
from iac_validator.dockerfile import Dockerfile, Stage
from iac_validator.images import parse_image_reference
from iac_validator.kubernetes import Container, KubernetesModel

WILDCARD_HOST_IPS = frozenset({"", "0.0.0.0", "::"})


class Severity(str, Enum):
    """Severity of a finding; errors fail the quality gate, warnings do not."""

    ERROR = "error"
    WARNING = "warning"

    def __str__(self) -> str:
        return str.__str__(self)


class DefectCategory(str, Enum):
    """Gang of Eight defect categories of IaC scripts."""

    CONFIGURATION_DATA = "configuration data"
    DEPENDENCY = "dependency"
    SECURITY = "security"
    SERVICE = "service"

    def __str__(self) -> str:
        return str.__str__(self)


class ModelPart(str, Enum):
    """Parts of the target model a rule inspects."""

    DOCKERFILE = "dockerfile"
    COMPOSE = "compose"
    KUBERNETES = "kubernetes"

    def __str__(self) -> str:
        return str.__str__(self)


@dataclass(frozen=True)
class Finding:
    """Violation of a structural rule."""

    rule_id: str
    severity: Severity
    file: str
    message: str
    line: int = 0

    def __str__(self) -> str:
        location = f"{self.file}:{self.line}" if self.line else self.file
        return f"[{self.rule_id}] {self.severity}: {location}: {self.message}"


@dataclass
class TargetModel:
    """Parsed IaC files of one target repository."""

    dockerfiles: list[Dockerfile] = field(default_factory=list)
    compose: ComposeProject | None = None
    compose_source: str = ""
    kubernetes: KubernetesModel | None = None
    connection_targets: tuple[str, ...] = ()

    @property
    def available_parts(self) -> frozenset[ModelPart]:
        """Get the model parts that were parsed."""
        parts = set()
        if self.dockerfiles:
            parts.add(ModelPart.DOCKERFILE)
        if self.compose is not None:
            parts.add(ModelPart.COMPOSE)
        if self.kubernetes is not None:
            parts.add(ModelPart.KUBERNETES)
        return frozenset(parts)

    def dockerfile_for(self, service: ComposeService) -> Dockerfile | None:
        """Get the Dockerfile a Compose service is built from."""
        return next(
            (
                dockerfile
                for dockerfile in self.dockerfiles
                if dockerfile.path == service.dockerfile
            ),
            None,
        )

    def kubernetes_containers_for(self, name: str) -> list[Container]:
        """Get the Kubernetes containers that run the service with the given
        name: the containers of the workload with that name, otherwise the
        containers with that name."""
        if self.kubernetes is None:
            return []
        workload_containers = [
            container
            for workload in self.kubernetes.workloads
            if workload.name == name
            for container in workload.app_containers
        ]
        if workload_containers:
            return workload_containers
        return [
            container
            for workload in self.kubernetes.workloads
            for container in workload.app_containers
            if container.name == name
        ]


@dataclass(frozen=True)
class Rule:
    """Structural rule with its description, defect category and the model
    parts it needs."""

    rule_id: str
    description: str
    category: DefectCategory
    requires: frozenset[ModelPart]
    check: Callable[[TargetModel], list[Finding]]


def _stage_label(stage: Stage) -> str:
    """Get the name of a build stage, or its index when it has no name."""
    return stage.name or f"#{stage.index}"


def _format_ports(ports: frozenset[int]) -> str:
    """Get the ports as a sorted, comma-separated text."""
    return ", ".join(str(port) for port in sorted(ports))


def _normalize_port(port: int | str) -> int | str:
    """Get a port number from a numeric text, or the port name otherwise."""
    if isinstance(port, str) and port.isdigit():
        return int(port)
    return port


def check_base_image_pinned(model: TargetModel) -> list[Finding]:
    """DF-01: Every external base image has a fixed tag or a digest."""
    findings = []
    for dockerfile in model.dockerfiles:
        for stage in dockerfile.stages:
            image = stage.base_image
            if image is None:
                continue
            line = stage.instructions[0].line
            if image.is_unresolved:
                findings.append(
                    Finding(
                        "DF-01",
                        Severity.WARNING,
                        dockerfile.path,
                        f"Base image {stage.base} of stage {_stage_label(stage)} contains a "
                        "variable that cannot be resolved.",
                        line,
                    )
                )
            elif not image.is_pinned:
                findings.append(
                    Finding(
                        "DF-01",
                        Severity.ERROR,
                        dockerfile.path,
                        f"Base image {stage.base} of stage {_stage_label(stage)} has no fixed "
                        "tag or digest.",
                        line,
                    )
                )
    return findings


def _network_ports(model: TargetModel, dockerfile: Dockerfile) -> frozenset[int]:
    """Get the container ports that Compose and Kubernetes use for the images
    built from the Dockerfile."""
    ports: set[int] = set()
    if model.compose is None:
        return frozenset()
    for service in model.compose.services:
        if service.dockerfile != dockerfile.path:
            continue
        ports.update(service.container_ports)
        for container in model.kubernetes_containers_for(service.name):
            ports.update(container.port_numbers)
    return frozenset(ports)


def check_expose_declared(model: TargetModel) -> list[Finding]:
    """DF-02: The final stage of an image that serves network ports declares
    them with EXPOSE."""
    findings = []
    for dockerfile in model.dockerfiles:
        final_stage = dockerfile.final_stage
        network_ports = _network_ports(model, dockerfile)
        if final_stage is not None and network_ports and not final_stage.exposed_ports:
            findings.append(
                Finding(
                    "DF-02",
                    Severity.ERROR,
                    dockerfile.path,
                    f"Final stage {_stage_label(final_stage)} declares no EXPOSE although the "
                    f"image serves port(s) {_format_ports(network_ports)}.",
                )
            )
    return findings


def check_non_root_user(model: TargetModel) -> list[Finding]:
    """DF-03: The final stage does not run as the root user."""
    findings = []
    for dockerfile in model.dockerfiles:
        final_stage = dockerfile.final_stage
        if final_stage is not None and final_stage.runs_as_root:
            findings.append(
                Finding(
                    "DF-03",
                    Severity.ERROR,
                    dockerfile.path,
                    f"Final stage {_stage_label(final_stage)} runs as root "
                    f"(USER: {final_stage.user or 'not set'}).",
                )
            )
    return findings


def check_healthcheck_defined(model: TargetModel) -> list[Finding]:
    """DF-04: The final stage defines a HEALTHCHECK."""
    findings = []
    for dockerfile in model.dockerfiles:
        final_stage = dockerfile.final_stage
        if final_stage is not None and not final_stage.has_healthcheck:
            findings.append(
                Finding(
                    "DF-04",
                    Severity.WARNING,
                    dockerfile.path,
                    f"Final stage {_stage_label(final_stage)} defines no HEALTHCHECK.",
                )
            )
    return findings


def check_dependencies_exist(model: TargetModel) -> list[Finding]:
    """CO-01: Every depends_on entry refers to a defined service."""
    compose = model.compose
    if compose is None:
        return []
    return [
        Finding(
            "CO-01",
            Severity.ERROR,
            model.compose_source,
            f"Service {service.name} depends on the undefined service {dependency}.",
        )
        for service in compose.services
        for dependency, _ in service.depends_on
        if compose.get_service(dependency) is None
    ]


def _published_ports(published: str) -> range:
    """Get the host ports of a published port or port range."""
    start, _, end = published.partition("-")
    return range(int(start), int(end or start) + 1)


def check_host_ports_unique(model: TargetModel) -> list[Finding]:
    """CO-02: No two services publish the same host port."""
    if model.compose is None:
        return []
    bindings: list[tuple[str, int, str, str]] = []
    findings = []
    for service in model.compose.services:
        for port in service.ports:
            if not port.published:
                continue
            for host_port in _published_ports(port.published):
                for other_service, other_port, other_protocol, other_ip in bindings:
                    same_address = (
                        port.host_ip == other_ip
                        or port.host_ip in WILDCARD_HOST_IPS
                        or other_ip in WILDCARD_HOST_IPS
                    )
                    if (
                        host_port == other_port
                        and port.protocol == other_protocol
                        and same_address
                    ):
                        findings.append(
                            Finding(
                                "CO-02",
                                Severity.ERROR,
                                model.compose_source,
                                f"Services {other_service} and {service.name} both publish "
                                f"host port {host_port}/{port.protocol}.",
                            )
                        )
                bindings.append((service.name, host_port, port.protocol, port.host_ip))
    return findings


def check_healthy_dependency_has_healthcheck(model: TargetModel) -> list[Finding]:
    """CO-03: A service that another service waits for with condition
    service_healthy defines a healthcheck."""
    compose = model.compose
    if compose is None:
        return []
    findings = []
    for service in compose.services:
        for dependency, condition in service.depends_on:
            target = compose.get_service(dependency)
            if (
                condition != "service_healthy"
                or target is None
                or target.has_healthcheck
            ):
                continue
            dockerfile = model.dockerfile_for(target)
            stage = dockerfile.get_stage(target.build_target) if dockerfile else None
            if stage is not None and stage.has_healthcheck:
                continue
            findings.append(
                Finding(
                    "CO-03",
                    Severity.ERROR,
                    model.compose_source,
                    f"Service {service.name} waits for {dependency} to be healthy, but "
                    f"{dependency} defines no healthcheck.",
                )
            )
    return findings


def check_service_image_pinned(model: TargetModel) -> list[Finding]:
    """CO-04: Every service has an image or a build definition, and an image
    that is pulled has a fixed tag or digest."""
    if model.compose is None:
        return []
    findings = []
    for service in model.compose.services:
        if service.is_built:
            continue
        if not service.image:
            findings.append(
                Finding(
                    "CO-04",
                    Severity.ERROR,
                    model.compose_source,
                    f"Service {service.name} has neither an image nor a build definition.",
                )
            )
            continue
        image = parse_image_reference(service.image)
        if image.is_unresolved:
            findings.append(
                Finding(
                    "CO-04",
                    Severity.WARNING,
                    model.compose_source,
                    f"Image {service.image} of service {service.name} contains an unresolved "
                    "variable.",
                )
            )
        elif not image.is_pinned:
            findings.append(
                Finding(
                    "CO-04",
                    Severity.ERROR,
                    model.compose_source,
                    f"Image {service.image} of service {service.name} has no fixed tag or "
                    "digest.",
                )
            )
    return findings


def check_selector_matches_workload(model: TargetModel) -> list[Finding]:
    """K8-01: The selector of every Service matches the pod labels of at least
    one workload."""
    kubernetes = model.kubernetes
    if kubernetes is None:
        return []
    return [
        Finding(
            "K8-01",
            Severity.ERROR,
            service.source,
            f"Selector {service.selector} of Service {service.name} matches no workload in "
            f"namespace {service.namespace}.",
        )
        for service in kubernetes.services
        if service.selector and not kubernetes.selected_workloads(service)
    ]


def _port_status(port: int | str, containers: list[Container]) -> Severity | None:
    """Get None when a container declares the port, a warning when the port is
    numeric and no container declares ports at all, and an error otherwise."""
    if isinstance(port, int):
        if any(port in container.port_numbers for container in containers):
            return None
        if not any(container.ports for container in containers):
            return Severity.WARNING
        return Severity.ERROR
    if any(port in container.port_names for container in containers):
        return None
    return Severity.ERROR


def check_target_port_matches_container(model: TargetModel) -> list[Finding]:
    """K8-02: The targetPort of every Service port is a containerPort, or the
    name of one, in the selected pods."""
    kubernetes = model.kubernetes
    if kubernetes is None:
        return []
    findings = []
    for service in kubernetes.services:
        workloads = kubernetes.selected_workloads(service)
        if not workloads:
            continue
        containers = [
            container for workload in workloads for container in workload.app_containers
        ]
        for service_port in service.ports:
            target_port = _normalize_port(service_port.target_port)
            severity = _port_status(target_port, containers)
            if severity is not None:
                findings.append(
                    Finding(
                        "K8-02",
                        severity,
                        service.source,
                        f"targetPort {target_port} of Service {service.name} is not declared by "
                        f"the containers of {', '.join(workload.name for workload in workloads)}.",
                    )
                )
    return findings


def check_probe_port_declared(model: TargetModel) -> list[Finding]:
    """K8-03: The port of every liveness, readiness and startup probe is
    declared by its container."""
    if model.kubernetes is None:
        return []
    findings = []
    for workload in model.kubernetes.workloads:
        for container in workload.app_containers:
            for probe in container.probes:
                port = _normalize_port(probe.port)
                severity = _port_status(port, [container])
                if severity is not None:
                    findings.append(
                        Finding(
                            "K8-03",
                            severity,
                            workload.source,
                            f"{probe.kind} of container {container.name} in {workload.kind} "
                            f"{workload.name} checks port {port}, which the container does not "
                            "declare.",
                        )
                    )
    return findings


def check_container_image_pinned(model: TargetModel) -> list[Finding]:
    """K8-04: Every container image has a fixed tag or digest."""
    if model.kubernetes is None:
        return []
    findings = []
    for workload in model.kubernetes.workloads:
        for container in workload.containers:
            image = parse_image_reference(container.image)
            if image.is_unresolved:
                severity, problem = Severity.WARNING, "contains an unresolved variable"
            elif not image.is_pinned:
                severity, problem = Severity.ERROR, "has no fixed tag or digest"
            else:
                continue
            findings.append(
                Finding(
                    "K8-04",
                    severity,
                    workload.source,
                    f"Image {container.image} of container {container.name} in {workload.kind} "
                    f"{workload.name} {problem}.",
                )
            )
    return findings


def check_resources_defined(model: TargetModel) -> list[Finding]:
    """K8-05: Every container defines resource requests and limits."""
    if model.kubernetes is None:
        return []
    findings = []
    for workload in model.kubernetes.workloads:
        for container in workload.containers:
            missing = [
                name
                for name, present in (
                    ("requests", container.has_requests),
                    ("limits", container.has_limits),
                )
                if not present
            ]
            if missing:
                findings.append(
                    Finding(
                        "K8-05",
                        Severity.WARNING,
                        workload.source,
                        f"Container {container.name} in {workload.kind} {workload.name} defines "
                        f"no resource {' and '.join(missing)}.",
                    )
                )
    return findings


def _compare_ports(
    service_name: str,
    first: tuple[str, frozenset[int]],
    second: tuple[str, frozenset[int]],
    file: str,
) -> list[Finding]:
    """Compare two port sets of the same service: an error when they have no
    port in common, a warning when they differ partly."""
    (first_label, first_ports), (second_label, second_ports) = first, second
    if not first_ports or not second_ports or first_ports == second_ports:
        return []
    severity = Severity.WARNING if first_ports & second_ports else Severity.ERROR
    return [
        Finding(
            "X-01",
            severity,
            file,
            f"Ports of {service_name} differ: {first_label} [{_format_ports(first_ports)}], "
            f"{second_label} [{_format_ports(second_ports)}].",
        )
    ]


def check_ports_consistent(model: TargetModel) -> list[Finding]:
    """X-01: Dockerfile EXPOSE, Compose ports and Kubernetes containerPort
    declare the same ports for a service."""
    if model.compose is None:
        return []
    findings = []
    for service in model.compose.services:
        kubernetes_ports = frozenset(
            port
            for container in model.kubernetes_containers_for(service.name)
            for port in container.port_numbers
        )
        compose_ports = ("Compose", service.container_ports)
        findings += _compare_ports(
            service.name,
            compose_ports,
            ("Kubernetes containerPort", kubernetes_ports),
            model.compose_source,
        )
        dockerfile = model.dockerfile_for(service)
        if dockerfile is None:
            continue
        build_stage = dockerfile.get_stage(service.build_target)
        final_stage = dockerfile.final_stage
        if (
            build_stage is not None
            and service.container_ports
            and not build_stage.exposed_ports
        ):
            findings.append(
                Finding(
                    "X-01",
                    Severity.WARNING,
                    dockerfile.path,
                    f"Stage {_stage_label(build_stage)} used by Compose service {service.name} "
                    f"declares no EXPOSE, but Compose uses port(s) "
                    f"{_format_ports(service.container_ports)}.",
                )
            )
        if build_stage is not None:
            findings += _compare_ports(
                service.name,
                compose_ports,
                (
                    f"Dockerfile EXPOSE (stage {_stage_label(build_stage)})",
                    build_stage.exposed_ports,
                ),
                dockerfile.path,
            )
        if final_stage is not None:
            findings += _compare_ports(
                service.name,
                ("Kubernetes containerPort", kubernetes_ports),
                (
                    f"Dockerfile EXPOSE (stage {_stage_label(final_stage)})",
                    final_stage.exposed_ports,
                ),
                dockerfile.path,
            )
    return findings


def check_hostnames_defined(model: TargetModel) -> list[Finding]:
    """X-02: Every host name the services connect to, from depends_on and the
    expected connections, is a Compose service and a Kubernetes Service."""
    compose, kubernetes = model.compose, model.kubernetes
    if compose is None or kubernetes is None:
        return []
    hostnames = {
        dependency
        for service in compose.services
        for dependency, _ in service.depends_on
    }
    hostnames.update(model.connection_targets)
    findings = []
    for hostname in sorted(hostnames):
        if compose.get_service(hostname) is None:
            findings.append(
                Finding(
                    "X-02",
                    Severity.ERROR,
                    model.compose_source,
                    f"Host name {hostname} is not a Compose service.",
                )
            )
        if kubernetes.get_service(hostname) is None:
            findings.append(
                Finding(
                    "X-02",
                    Severity.ERROR,
                    model.compose_source,
                    f"Host name {hostname} is used in Compose but no Kubernetes Service has "
                    "this name.",
                )
            )
    return findings


_DOCKERFILE = frozenset({ModelPart.DOCKERFILE})
_COMPOSE = frozenset({ModelPart.COMPOSE})
_KUBERNETES = frozenset({ModelPart.KUBERNETES})

RULES = MappingProxyType(
    {
        rule.rule_id: rule
        for rule in (
            Rule(
                "DF-01",
                "Base image is pinned",
                DefectCategory.DEPENDENCY,
                _DOCKERFILE,
                check_base_image_pinned,
            ),
            Rule(
                "DF-02",
                "Served ports are exposed",
                DefectCategory.CONFIGURATION_DATA,
                _DOCKERFILE,
                check_expose_declared,
            ),
            Rule(
                "DF-03",
                "Image does not run as root",
                DefectCategory.SECURITY,
                _DOCKERFILE,
                check_non_root_user,
            ),
            Rule(
                "DF-04",
                "Image defines a healthcheck",
                DefectCategory.SERVICE,
                _DOCKERFILE,
                check_healthcheck_defined,
            ),
            Rule(
                "CO-01",
                "Dependencies exist",
                DefectCategory.DEPENDENCY,
                _COMPOSE,
                check_dependencies_exist,
            ),
            Rule(
                "CO-02",
                "Host ports are unique",
                DefectCategory.CONFIGURATION_DATA,
                _COMPOSE,
                check_host_ports_unique,
            ),
            Rule(
                "CO-03",
                "Healthy dependency has a healthcheck",
                DefectCategory.SERVICE,
                _COMPOSE,
                check_healthy_dependency_has_healthcheck,
            ),
            Rule(
                "CO-04",
                "Service image is pinned",
                DefectCategory.DEPENDENCY,
                _COMPOSE,
                check_service_image_pinned,
            ),
            Rule(
                "K8-01",
                "Service selector matches a workload",
                DefectCategory.CONFIGURATION_DATA,
                _KUBERNETES,
                check_selector_matches_workload,
            ),
            Rule(
                "K8-02",
                "Service targetPort matches a containerPort",
                DefectCategory.CONFIGURATION_DATA,
                _KUBERNETES,
                check_target_port_matches_container,
            ),
            Rule(
                "K8-03",
                "Probe port is declared",
                DefectCategory.SERVICE,
                _KUBERNETES,
                check_probe_port_declared,
            ),
            Rule(
                "K8-04",
                "Container image is pinned",
                DefectCategory.DEPENDENCY,
                _KUBERNETES,
                check_container_image_pinned,
            ),
            Rule(
                "K8-05",
                "Container resources are defined",
                DefectCategory.CONFIGURATION_DATA,
                _KUBERNETES,
                check_resources_defined,
            ),
            Rule(
                "X-01",
                "Ports are consistent across files",
                DefectCategory.CONFIGURATION_DATA,
                _COMPOSE,
                check_ports_consistent,
            ),
            Rule(
                "X-02",
                "Host names are defined in Compose and Kubernetes",
                DefectCategory.SERVICE,
                _COMPOSE | _KUBERNETES,
                check_hostnames_defined,
            ),
        )
    }
)
