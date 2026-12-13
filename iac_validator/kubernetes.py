"""Model of Kubernetes workloads and Services built from plain manifests."""

from dataclasses import dataclass, field
from typing import Any

DEFAULT_NAMESPACE = "default"
# Workload kinds whose pod template defines containers
POD_TEMPLATE_KINDS = frozenset(
    {"Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "Job"}
)
PROBE_KINDS = ("livenessProbe", "readinessProbe", "startupProbe")
PROBE_HANDLERS = ("httpGet", "tcpSocket", "grpc")


@dataclass(frozen=True)
class ManifestDocument:
    """Kubernetes resource document and the file it was read from."""

    source: str
    content: dict[str, Any]


@dataclass(frozen=True)
class ContainerPort:
    """Port declared by a container."""

    port: int
    name: str = ""
    protocol: str = "TCP"


@dataclass(frozen=True)
class Probe:
    """Health probe of a container and the port it checks."""

    kind: str
    port: int | str


@dataclass(frozen=True)
class Container:
    """Container of a pod template."""

    name: str
    image: str
    ports: tuple[ContainerPort, ...] = ()
    probes: tuple[Probe, ...] = ()
    has_requests: bool = False
    has_limits: bool = False
    is_init: bool = False

    @property
    def port_numbers(self) -> frozenset[int]:
        """Get the declared container port numbers."""
        return frozenset(port.port for port in self.ports)

    @property
    def port_names(self) -> frozenset[str]:
        """Get the declared container port names."""
        return frozenset(port.name for port in self.ports if port.name)


@dataclass(frozen=True)
class Workload:
    """Resource that runs pods, such as a Deployment."""

    kind: str
    name: str
    namespace: str
    source: str
    pod_labels: dict[str, str] = field(default_factory=dict)
    containers: tuple[Container, ...] = ()

    @property
    def app_containers(self) -> tuple[Container, ...]:
        """Get the containers that are not init containers."""
        return tuple(
            container for container in self.containers if not container.is_init
        )


@dataclass(frozen=True)
class ServicePort:
    """Port of a Service and the pod port it forwards to."""

    port: int
    target_port: int | str
    name: str = ""


@dataclass(frozen=True)
class Service:
    """Kubernetes Service."""

    name: str
    namespace: str
    source: str
    type: str = "ClusterIP"
    selector: dict[str, str] = field(default_factory=dict)
    ports: tuple[ServicePort, ...] = ()

    def selects(self, workload: Workload) -> bool:
        """Tell whether the Service selector matches the pod labels of the
        workload."""
        if not self.selector or workload.namespace != self.namespace:
            return False
        return all(
            workload.pod_labels.get(key) == value
            for key, value in self.selector.items()
        )


@dataclass(frozen=True)
class KubernetesModel:
    """Workloads and Services of the rendered manifests."""

    workloads: tuple[Workload, ...] = ()
    services: tuple[Service, ...] = ()

    def selected_workloads(self, service: Service) -> tuple[Workload, ...]:
        """Get the workloads whose pods the Service selects."""
        return tuple(
            workload for workload in self.workloads if service.selects(workload)
        )

    def get_service(self, name: str) -> Service | None:
        """Get a Service by name."""
        return next(
            (service for service in self.services if service.name == name), None
        )


def pod_template(kind: str, content: dict[str, Any]) -> dict[str, Any] | None:
    """Get the pod template of a workload resource, or None for other
    resources."""
    spec = content.get("spec") or {}
    if kind == "Pod":
        return content
    if kind == "CronJob":
        return ((spec.get("jobTemplate") or {}).get("spec") or {}).get("template")
    if kind in POD_TEMPLATE_KINDS:
        return spec.get("template")
    return None


def _parse_probe(kind: str, data: dict[str, Any]) -> Probe | None:
    """Create a probe model, or None when the probe does not check a port."""
    for handler in PROBE_HANDLERS:
        if handler in data and "port" in data[handler]:
            return Probe(kind=kind, port=data[handler]["port"])
    return None


def _parse_container(data: dict[str, Any], is_init: bool) -> Container:
    """Create a container model from its pod template entry."""
    resources = data.get("resources") or {}
    probes = (
        _parse_probe(kind, data[kind])
        for kind in PROBE_KINDS
        if isinstance(data.get(kind), dict)
    )
    return Container(
        name=data.get("name", ""),
        image=data.get("image", ""),
        ports=tuple(
            ContainerPort(
                port=int(port["containerPort"]),
                name=port.get("name", ""),
                protocol=port.get("protocol", "TCP"),
            )
            for port in data.get("ports") or []
        ),
        probes=tuple(probe for probe in probes if probe is not None),
        has_requests=bool(resources.get("requests")),
        has_limits=bool(resources.get("limits")),
        is_init=is_init,
    )


def _parse_workload(document: ManifestDocument, template: dict[str, Any]) -> Workload:
    """Create a workload model from a resource with a pod template."""
    metadata = document.content.get("metadata") or {}
    pod_spec = template.get("spec") or {}
    containers = [
        _parse_container(container, is_init=True)
        for container in pod_spec.get("initContainers") or []
    ] + [
        _parse_container(container, is_init=False)
        for container in pod_spec.get("containers") or []
    ]
    return Workload(
        kind=document.content["kind"],
        name=metadata.get("name", ""),
        namespace=metadata.get("namespace") or DEFAULT_NAMESPACE,
        source=document.source,
        pod_labels=dict((template.get("metadata") or {}).get("labels") or {}),
        containers=tuple(containers),
    )


def _parse_service(document: ManifestDocument) -> Service:
    """Create a Service model from a Service resource."""
    metadata = document.content.get("metadata") or {}
    spec = document.content.get("spec") or {}
    return Service(
        name=metadata.get("name", ""),
        namespace=metadata.get("namespace") or DEFAULT_NAMESPACE,
        source=document.source,
        type=spec.get("type", "ClusterIP"),
        selector=dict(spec.get("selector") or {}),
        ports=tuple(
            ServicePort(
                port=int(port["port"]),
                target_port=port.get("targetPort", int(port["port"])),
                name=port.get("name", ""),
            )
            for port in spec.get("ports") or []
        ),
    )


def parse_manifests(documents: list[ManifestDocument]) -> KubernetesModel:
    """Create the Kubernetes model from the manifest documents, ignoring
    resource kinds the rules do not inspect."""
    workloads: list[Workload] = []
    services: list[Service] = []
    for document in documents:
        kind = document.content.get("kind", "")
        if kind == "Service":
            services.append(_parse_service(document))
            continue
        template = pod_template(kind, document.content)
        if template is not None:
            workloads.append(_parse_workload(document, template))
    return KubernetesModel(workloads=tuple(workloads), services=tuple(services))
