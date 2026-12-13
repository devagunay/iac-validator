"""Runtime layer on Kubernetes: deploys the manifests of the target into a
temporary kind cluster and checks its workloads, Services and connections with
ephemeral probe containers."""

import copy
import itertools
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from loguru import logger

from iac_validator.config import (
    ConnectionExpectation,
    ImageBuild,
    RuntimeSettings,
    ServiceExpectation,
    TargetConfig,
)
from iac_validator.helpers import (
    ROLLOUT_KINDS,
    DockerImageHelper,
    KindHelper,
    KubectlHelper,
)
from iac_validator.images import parse_image_reference
from iac_validator.kubernetes import (
    DEFAULT_NAMESPACE,
    KubernetesModel,
    ManifestDocument,
    Service,
    Workload,
    pod_template,
)
from iac_validator.runtime_checks import http_command, parse_http_status, port_command
from iac_validator.structural_checks import Finding, Severity

CLUSTER_NAME_PREFIX = "iacval"
# kind adds suffixes such as -control-plane to the cluster name
MAX_TARGET_NAME_LENGTH = 25
PROBE_POD_NAME = "iacval-probe"
PROBE_POD = (DEFAULT_NAMESPACE, PROBE_POD_NAME)
PROBE_CONTAINER_PREFIX = "iacval-probe"
# Time an ephemeral probe container gets to start and finish
PROBE_WAIT_IN_SEC = 60
POLL_INTERVAL_IN_SEC = 1
IF_NOT_PRESENT = "IfNotPresent"
WAITABLE_KINDS = ROLLOUT_KINDS | {"Job"}
DIGEST_LENGTH = 12


def cluster_name(target_name: str) -> str:
    """Get a unique cluster name for a target."""
    return (
        f"{CLUSTER_NAME_PREFIX}-{target_name[:MAX_TARGET_NAME_LENGTH]}"
        f"-{uuid.uuid4().hex[:6]}"
    )


def local_reference(reference: str) -> str:
    """Get the reference an image is loaded into the cluster with; an image
    referenced by digest gets a tag, because a loaded archive keeps only
    tagged names."""
    image = parse_image_reference(reference)
    if not image.digest:
        return reference
    digest = image.digest.partition(":")[2][:DIGEST_LENGTH]
    tag = f"{image.tag}-{digest}" if image.tag else digest
    return f"{CLUSTER_NAME_PREFIX}-local/{image.name.rsplit('/', 1)[-1]}:{tag}"


def build_tag(config: TargetConfig, build: ImageBuild) -> str:
    """Get the tag of an image built from the target repository."""
    name = parse_image_reference(build.image).name.rsplit("/", 1)[-1]
    return f"{CLUSTER_NAME_PREFIX}/{config.name}-{name}:{config.commit[:DIGEST_LENGTH]}"


def _pod_containers(content: dict[str, Any]) -> list[dict[str, Any]]:
    """Get the init and app containers of a resource with a pod template."""
    template = pod_template(content.get("kind", ""), content)
    if template is None:
        return []
    spec = template.get("spec") or {}
    return [*(spec.get("initContainers") or []), *(spec.get("containers") or [])]


def collect_images(documents: list[ManifestDocument]) -> list[str]:
    """Get the images the containers of the manifests use."""
    return sorted(
        {
            container["image"]
            for document in documents
            for container in _pod_containers(document.content)
            if container.get("image")
        }
    )


def rewrite_images(
    documents: list[ManifestDocument], replacements: dict[str, str]
) -> list[ManifestDocument]:
    """Get copies of the documents whose container images are replaced and
    taken from the node instead of being pulled."""
    rewritten = []
    for document in documents:
        content = copy.deepcopy(document.content)
        for container in _pod_containers(content):
            image = container.get("image", "")
            if image in replacements:
                container["image"] = replacements[image]
                container["imagePullPolicy"] = IF_NOT_PRESENT
        rewritten.append(ManifestDocument(source=document.source, content=content))
    return rewritten


def namespace_documents(documents: list[ManifestDocument]) -> list[dict[str, Any]]:
    """Get the Namespace resources the manifests use but do not define."""
    defined = {
        (document.content.get("metadata") or {}).get("name")
        for document in documents
        if document.content.get("kind") == "Namespace"
    }
    used = {
        (document.content.get("metadata") or {}).get("namespace")
        for document in documents
    }
    return [
        {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": namespace}}
        for namespace in sorted(used - defined - {None, "", DEFAULT_NAMESPACE})
    ]


def probe_pod(image: str) -> dict[str, Any]:
    """Get the idle pod ephemeral probe containers are attached to when a
    check is not run from a workload pod."""
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": PROBE_POD_NAME, "namespace": DEFAULT_NAMESPACE},
        "spec": {
            "terminationGracePeriodSeconds": 0,
            "containers": [
                {
                    "name": "idle",
                    "image": image,
                    "imagePullPolicy": IF_NOT_PRESENT,
                    "command": ["sleep", "86400"],
                }
            ],
        },
    }


def ephemeral_exit_code(pod: dict[str, Any], container: str) -> int | None:
    """Get the exit code of a finished ephemeral container of a pod, or None
    while it runs."""
    for status in (pod.get("status") or {}).get("ephemeralContainerStatuses") or []:
        if status.get("name") == container:
            terminated = (status.get("state") or {}).get("terminated")
            return int(terminated["exitCode"]) if terminated else None
    return None


def pod_problems(pods: list[dict[str, Any]]) -> list[str]:
    """Get the reasons why containers of the pods wait or terminated with an
    error, such as ImagePullBackOff."""
    problems = []
    for pod in pods:
        status = pod.get("status") or {}
        for container in [
            *(status.get("initContainerStatuses") or []),
            *(status.get("containerStatuses") or []),
        ]:
            state = container.get("state") or {}
            waiting = state.get("waiting") or {}
            terminated = state.get("terminated") or {}
            reason = waiting.get("reason") or (
                terminated.get("reason") if terminated.get("exitCode") else ""
            )
            if reason:
                problems.append(
                    f"{pod['metadata']['name']}/{container.get('name', '')}: {reason}"
                )
    return problems


@dataclass
class KindEnvironment:
    """Temporary kind cluster the manifests of a target are deployed into."""

    name: str
    work_dir: Path
    runtime: RuntimeSettings
    probe_image: str = ""
    probe_counter: itertools.count = field(default_factory=itertools.count)

    @property
    def kubeconfig(self) -> Path:
        """Kubeconfig file of the cluster, kept apart from the kubeconfig of
        the user."""
        return self.work_dir / f"{self.name}.kubeconfig"

    @property
    def archive(self) -> Path:
        """Temporary archive of the images loaded into the cluster."""
        return self.work_dir / f"{self.name}-images.tar"

    def create(self) -> bool:
        """Create the cluster."""
        self.work_dir.mkdir(parents=True, exist_ok=True)
        return KindHelper.create_cluster(
            self.name,
            self.runtime.kubernetes.node_image,
            self.kubeconfig,
            self.runtime.wait_timeout_in_sec,
        )

    def delete(self) -> bool:
        """Delete the cluster and its kubeconfig file."""
        success = KindHelper.delete_cluster(self.name, self.kubeconfig)
        return _remove(self.kubeconfig) and success

    def build_images(
        self, config: TargetConfig, repository_dir: Path
    ) -> tuple[dict[str, str], bool]:
        """Build the configured images from the target repository and get the
        tags that replace their references."""
        replacements = {}
        for build in self.runtime.kubernetes.builds:
            tag = build_tag(config, build)
            dockerfile = repository_dir / build.dockerfile if build.dockerfile else None
            if not DockerImageHelper.build(
                tag, repository_dir / build.context, dockerfile
            ):
                return {}, False
            replacements[build.image] = tag
        return replacements, True

    def load_images(self, images: list[str]) -> tuple[dict[str, str], bool]:
        """Load the images that are available locally into the cluster and get
        the references they are loaded with; the nodes pull the others."""
        replacements = {}
        for image in images:
            if not DockerImageHelper.exists(image):
                logger.info(f"Image {image} is not available locally, it is pulled.")
                continue
            reference = local_reference(image)
            if reference != image and not DockerImageHelper.tag(image, reference):
                return {}, False
            replacements[image] = reference
        if not replacements:
            return replacements, True
        platform, success = DockerImageHelper.get_platform()
        success = (
            success
            and DockerImageHelper.save(
                sorted(set(replacements.values())), self.archive, platform
            )
            and KindHelper.load_image_archive(self.name, self.archive)
        )
        _remove(self.archive)
        return replacements, success

    def deploy(
        self,
        documents: list[ManifestDocument],
        config: TargetConfig,
        repository_dir: Path,
    ) -> tuple[list[ManifestDocument], bool]:
        """Build and load the images, apply the manifests with the probe pod
        and get the deployed manifest documents."""
        replacements, success = self.build_images(config, repository_dir)
        if not success:
            return [], False
        documents = rewrite_images(documents, replacements)
        loaded, success = self.load_images(
            [*collect_images(documents), self.runtime.probe_image]
        )
        if not success:
            return [], False
        documents = rewrite_images(documents, loaded)
        self.probe_image = loaded.get(
            self.runtime.probe_image, self.runtime.probe_image
        )
        contents = [
            *namespace_documents(documents),
            *(document.content for document in documents),
            probe_pod(self.probe_image),
        ]
        if not KubectlHelper.apply(
            self.kubeconfig, yaml.safe_dump_all(contents, sort_keys=False)
        ):
            return [], False
        message, ready, success = KubectlHelper.wait_for_workload(
            self.kubeconfig,
            "Pod",
            PROBE_POD_NAME,
            DEFAULT_NAMESPACE,
            self.runtime.wait_timeout_in_sec,
        )
        if not success or not ready:
            logger.error(f"Starting the probe pod failed. Cause: {message}")
            return [], False
        return documents, True

    def get_pods(self, workload: Workload) -> tuple[list[dict[str, Any]], bool]:
        """Get the pods of a workload by its pod labels."""
        selector = ",".join(
            f"{key}={value}" for key, value in workload.pod_labels.items()
        )
        data, success = KubectlHelper.get_json(
            self.kubeconfig,
            ["pods", "--namespace", workload.namespace, "--selector", selector],
        )
        if not success or data is None:
            return [], False
        return data.get("items") or [], True

    def run_probe(
        self, pod: tuple[str, str], command: list[str]
    ) -> tuple[str, int | None, bool]:
        """Run a command in an ephemeral probe container in the network of a
        pod (namespace, name) and get its output, exit code and whether the
        probe could be run."""
        container = f"{PROBE_CONTAINER_PREFIX}-{next(self.probe_counter)}"
        if not KubectlHelper.debug(
            self.kubeconfig, pod, (container, self.probe_image), command
        ):
            return "", None, False
        deadline = time.monotonic() + PROBE_WAIT_IN_SEC
        while time.monotonic() < deadline:
            data, success = KubectlHelper.get_json(
                self.kubeconfig, ["pod", pod[1], "--namespace", pod[0]]
            )
            if not success or data is None:
                return "", None, False
            exit_code = ephemeral_exit_code(data, container)
            if exit_code is not None:
                output, success = KubectlHelper.logs(self.kubeconfig, pod, container)
                return output, exit_code, success
            time.sleep(POLL_INTERVAL_IN_SEC)
        logger.error(
            f"Running the probe {container} in {pod[1]} failed. Cause: it did not "
            f"finish in {PROBE_WAIT_IN_SEC} s."
        )
        return "", None, False


def _remove(path: Path) -> bool:
    """Remove a file when it exists."""
    try:
        path.unlink(missing_ok=True)
        return True
    except OSError as ex:
        logger.error(f"Removing {path} failed. Cause: {repr(ex)}")
        return False


def check_workloads(
    environment: KindEnvironment, model: KubernetesModel
) -> tuple[list[Finding], bool]:
    """Wait for the workloads and get those that are not rolled out, or Jobs
    that are not complete, as findings."""
    findings = []
    for workload in model.workloads:
        if workload.kind not in WAITABLE_KINDS:
            logger.info(f"{workload.kind} {workload.name} is not waited for.")
            continue
        message, ready, success = KubectlHelper.wait_for_workload(
            environment.kubeconfig,
            workload.kind,
            workload.name,
            workload.namespace,
            environment.runtime.wait_timeout_in_sec,
        )
        if not success:
            return [], False
        if ready:
            continue
        pods, success = environment.get_pods(workload)
        problems = "; ".join(pod_problems(pods)) if success else ""
        findings.append(
            Finding(
                rule_id="RK-01",
                severity=Severity.ERROR,
                file=workload.source,
                message=(
                    f"{workload.kind} {workload.name} is not ready: {message}"
                    f"{f' ({problems})' if problems else ''}"
                ),
            )
        )
    return findings, True


def _ready_endpoints(slices: dict[str, Any]) -> int:
    """Count the ready endpoints of the EndpointSlices of a Service."""
    return sum(
        1
        for endpoint_slice in slices.get("items") or []
        for endpoint in endpoint_slice.get("endpoints") or []
        if (endpoint.get("conditions") or {}).get("ready")
    )


def check_service_endpoints(
    environment: KindEnvironment, model: KubernetesModel
) -> tuple[list[Finding], bool]:
    """Get the Services with a selector that have no ready endpoint as
    findings."""
    findings = []
    for service in (service for service in model.services if service.selector):
        slices, success = KubectlHelper.get_json(
            environment.kubeconfig,
            [
                "endpointslices",
                "--namespace",
                service.namespace,
                "--selector",
                f"kubernetes.io/service-name={service.name}",
            ],
        )
        if not success or slices is None:
            return [], False
        if not _ready_endpoints(slices):
            findings.append(
                Finding(
                    rule_id="RK-02",
                    severity=Severity.ERROR,
                    file=service.source,
                    message=f"Service {service.name} has no ready endpoint.",
                )
            )
    return findings, True


def _forwards_to(
    model: KubernetesModel, service: Service, target_port: int | str, port: int
) -> bool:
    """Tell whether a Service target port is the container port, directly or
    through a named container port of the selected workloads."""
    if isinstance(target_port, int) or str(target_port).isdigit():
        return int(target_port) == port
    return any(
        container_port.name == target_port and container_port.port == port
        for workload in model.selected_workloads(service)
        for container in workload.app_containers
        for container_port in container.ports
    )


def service_port(model: KubernetesModel, service: Service, port: int) -> int | None:
    """Get the Service port that forwards to a container port."""
    return next(
        (
            service_port.port
            for service_port in service.ports
            if _forwards_to(model, service, service_port.target_port, port)
        ),
        None,
    )


def _service_finding(rule_id: str, source: str, message: str) -> list[Finding]:
    """Get an error finding of a Service check."""
    return [
        Finding(rule_id=rule_id, severity=Severity.ERROR, file=source, message=message)
    ]


def _resolve_service(
    model: KubernetesModel, expectation: ServiceExpectation
) -> tuple[Service | None, int, list[Finding]]:
    """Get the expected Service and its port that forwards to the expected
    container port, or a finding when there is none."""
    service = model.get_service(expectation.name)
    if service is None:
        return (
            None,
            0,
            _service_finding(
                "RK-03", expectation.name, f"No Service is named {expectation.name}."
            ),
        )
    port = service_port(model, service, expectation.port)
    if port is None:
        return (
            None,
            0,
            _service_finding(
                "RK-03",
                service.source,
                f"Service {service.name} does not forward to container port "
                f"{expectation.port}.",
            ),
        )
    return service, port, []


def _check_http(
    environment: KindEnvironment,
    service: Service,
    url: str,
    expectation: ServiceExpectation,
) -> tuple[list[Finding], bool]:
    """Get a finding when the HTTP endpoint of a Service does not return the
    expected status."""
    output, _, success = environment.run_probe(PROBE_POD, http_command(url))
    if not success:
        return [], False
    if (status := parse_http_status(output)) == expectation.http_status:
        return [], True
    return (
        _service_finding(
            "RK-04",
            service.source,
            f"GET {expectation.http_path} on Service {service.name} returned "
            f"{status or 'no response'}, expected {expectation.http_status}.",
        ),
        True,
    )


def check_service(
    environment: KindEnvironment,
    model: KubernetesModel,
    expectation: ServiceExpectation,
) -> tuple[list[Finding], bool]:
    """Get the findings of a Service that does not forward to the expected
    container port, whose port does not accept connections or whose HTTP
    endpoint does not return the expected status."""
    service, port, findings = _resolve_service(model, expectation)
    if service is None:
        return findings, True

    host = f"{service.name}.{service.namespace}.svc.cluster.local"
    _, exit_code, success = environment.run_probe(PROBE_POD, port_command(host, port))
    if not success:
        return [], False
    if exit_code != 0:
        return (
            _service_finding(
                "RK-03",
                service.source,
                f"Service {service.name} port {port} does not accept connections.",
            ),
            True,
        )
    if not expectation.http_path:
        return [], True
    return _check_http(
        environment,
        service,
        f"http://{host}:{port}{expectation.http_path}",
        expectation,
    )


def source_workloads(model: KubernetesModel, name: str) -> tuple[Workload, ...]:
    """Get the workloads named like the connection source, or else the
    workloads the Service of that name selects."""
    named = tuple(workload for workload in model.workloads if workload.name == name)
    if named:
        return named
    service = model.get_service(name)
    return model.selected_workloads(service) if service is not None else ()


def _running_pod(pods: list[dict[str, Any]]) -> str:
    """Get the name of the first running pod, or an empty string."""
    return next(
        (
            pod["metadata"]["name"]
            for pod in pods
            if (pod.get("status") or {}).get("phase") == "Running"
        ),
        "",
    )


def check_connection(
    environment: KindEnvironment,
    model: KubernetesModel,
    expectation: ConnectionExpectation,
) -> tuple[list[Finding], bool]:
    """Get a finding when a pod of the source workload cannot connect to the
    target Service port."""
    workloads = source_workloads(model, expectation.source)
    if not workloads:
        return (
            _service_finding(
                "RK-05",
                expectation.source,
                f"No workload runs the connection source {expectation.source}.",
            ),
            True,
        )
    workload = workloads[0]
    pods, success = environment.get_pods(workload)
    if not success:
        return [], False
    pod = _running_pod(pods)
    if not pod:
        return (
            _service_finding(
                "RK-05",
                workload.source,
                f"{workload.kind} {workload.name} has no running pod.",
            ),
            True,
        )
    _, exit_code, success = environment.run_probe(
        (workload.namespace, pod), port_command(expectation.target, expectation.port)
    )
    if not success:
        return [], False
    if exit_code == 0:
        return [], True
    return (
        _service_finding(
            "RK-05",
            workload.source,
            f"{workload.kind} {workload.name} cannot connect to "
            f"{expectation.target}:{expectation.port}.",
        ),
        True,
    )
