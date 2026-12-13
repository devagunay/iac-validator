"""Target configuration that describes how an IaC repository is validated."""

import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

import yaml
from loguru import logger

COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")
REPOSITORY_PATTERN = re.compile(r"^https://[\w.-]+/[\w./-]+$")
DEFAULT_HTTP_STATUS = 200
# Severity levels of hadolint, most severe first
HADOLINT_LEVELS = ("error", "warning", "info", "style")
# Building the images of a target can take minutes before the services start
DEFAULT_WAIT_TIMEOUT_IN_SEC = 300
# Probe container that checks ports and connections inside service networks
DEFAULT_PROBE_IMAGE = (
    "busybox:1.37.0"
    "@sha256:a7dbc319b1438115a207e11930dc4bb3e643dcb3ec0bdd694bb36cd8fad289ec"
)
# Node image of the kind clusters, the default of kind v0.33.0
DEFAULT_KIND_NODE_IMAGE = (
    "kindest/node:v1.37.0"
    "@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5"
)


class Layer(str, Enum):
    """Validation layers of the tool."""

    STATIC = "static"
    STRUCTURAL = "structural"
    RUNTIME = "runtime"

    def __str__(self) -> str:
        return str.__str__(self)


class KubernetesSourceType(str, Enum):
    """Packaging formats of Kubernetes resources."""

    PLAIN = "plain"
    KUSTOMIZE = "kustomize"
    HELM = "helm"

    def __str__(self) -> str:
        return str.__str__(self)


@dataclass(frozen=True)
class KubernetesSource:
    """Location and packaging format of Kubernetes resources."""

    type: KubernetesSourceType
    path: str
    values: tuple[str, ...] = ()
    release_name: str = ""
    namespace: str = ""


@dataclass(frozen=True)
class ComposeSettings:
    """Compose files and profiles that make up the Compose application."""

    files: tuple[str, ...]
    profiles: tuple[str, ...] = ()


@dataclass(frozen=True)
class ServiceExpectation:
    """Port and HTTP endpoint a service is expected to serve."""

    name: str
    port: int
    http_path: str = ""
    http_status: int = DEFAULT_HTTP_STATUS


@dataclass(frozen=True)
class ConnectionExpectation:
    """Network connection one service is expected to open to another."""

    source: str
    target: str
    port: int


@dataclass(frozen=True)
class StaticSettings:
    """Settings of the static analysis layer."""

    hadolint_failure_threshold: str = "error"
    kubernetes_version: str = ""
    schema_locations: tuple[str, ...] = ()
    ignore_missing_schemas: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StaticSettings":
        """Create the static analysis settings from the static block of the
        target configuration; an unknown hadolint level raises ValueError."""
        threshold = str(data.get("hadolint_failure_threshold", "error"))
        if threshold not in HADOLINT_LEVELS:
            raise ValueError(
                f"hadolint_failure_threshold must be one of {', '.join(HADOLINT_LEVELS)}."
                f" Got: {threshold}"
            )
        return cls(
            hadolint_failure_threshold=threshold,
            kubernetes_version=str(data.get("kubernetes_version", "")),
            schema_locations=tuple(data.get("schema_locations", [])),
            ignore_missing_schemas=bool(data.get("ignore_missing_schemas", False)),
        )


@dataclass(frozen=True)
class ImageBuild:
    """Build context of an image that the Kubernetes manifests reference and
    that is built from the target repository instead of being pulled."""

    image: str
    context: str
    dockerfile: str = ""


@dataclass(frozen=True)
class KubernetesRuntimeSettings:
    """Settings of the Kubernetes runtime layer on a kind cluster."""

    node_image: str = DEFAULT_KIND_NODE_IMAGE
    builds: tuple[ImageBuild, ...] = ()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "KubernetesRuntimeSettings":
        """Create the Kubernetes runtime settings from the runtime.kubernetes
        block of the target configuration."""
        return cls(
            node_image=str(data.get("node_image", DEFAULT_KIND_NODE_IMAGE)),
            builds=tuple(
                ImageBuild(
                    image=str(image),
                    context=str(build["context"]),
                    dockerfile=str(build.get("dockerfile", "")),
                )
                for image, build in (data.get("builds") or {}).items()
            ),
        )


@dataclass(frozen=True)
class RuntimeSettings:
    """Settings of the runtime layer."""

    wait_timeout_in_sec: int = DEFAULT_WAIT_TIMEOUT_IN_SEC
    probe_image: str = DEFAULT_PROBE_IMAGE
    # Base image -> replacement used when building the service images
    base_image_overrides: tuple[tuple[str, str], ...] = ()
    kubernetes: KubernetesRuntimeSettings = KubernetesRuntimeSettings()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RuntimeSettings":
        """Create the runtime settings from the runtime block of the target
        configuration."""
        return cls(
            wait_timeout_in_sec=int(
                data.get("wait_timeout_in_sec", DEFAULT_WAIT_TIMEOUT_IN_SEC)
            ),
            probe_image=str(data.get("probe_image", DEFAULT_PROBE_IMAGE)),
            base_image_overrides=tuple(
                (str(image), str(replacement))
                for image, replacement in (
                    data.get("base_image_overrides") or {}
                ).items()
            ),
            kubernetes=KubernetesRuntimeSettings.from_dict(
                data.get("kubernetes") or {}
            ),
        )


@dataclass(frozen=True)
class TargetConfig:
    """Validation settings of one target repository."""

    name: str
    repo: str
    commit: str
    dockerfiles: tuple[str, ...]
    compose: ComposeSettings | None
    kubernetes: tuple[KubernetesSource, ...]
    ignored_rules: frozenset[str]
    services: tuple[ServiceExpectation, ...]
    connections: tuple[ConnectionExpectation, ...]
    static: StaticSettings = StaticSettings()
    runtime: RuntimeSettings = RuntimeSettings()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TargetConfig":
        """Create the target configuration from the parsed YAML document and
        validate its values.

        A missing required key raises KeyError and an invalid value raises
        ValueError.
        """
        if not COMMIT_PATTERN.match(str(data["commit"])):
            raise ValueError(
                f"Commit must be a full 40 character SHA. Got: {data['commit']}"
            )
        if not REPOSITORY_PATTERN.match(str(data["repo"])):
            raise ValueError(f"Repository must be an HTTPS URL. Got: {data['repo']}")

        compose_data = data.get("compose")
        compose = None
        if compose_data:
            compose = ComposeSettings(
                files=tuple(compose_data["files"]),
                profiles=tuple(compose_data.get("profiles", [])),
            )
        kubernetes = tuple(
            KubernetesSource(
                type=KubernetesSourceType(source["type"]),
                path=source["path"],
                values=tuple(source.get("values", [])),
                release_name=source.get("release_name", ""),
                namespace=source.get("namespace", ""),
            )
            for source in data.get("kubernetes", {}).get("sources", [])
        )
        expect = data.get("expect", {})
        services = tuple(
            ServiceExpectation(
                name=service["name"],
                port=int(service["port"]),
                http_path=service.get("http", {}).get("path", ""),
                http_status=int(
                    service.get("http", {}).get("status", DEFAULT_HTTP_STATUS)
                ),
            )
            for service in expect.get("services", [])
        )
        connections = tuple(
            ConnectionExpectation(
                source=connection["from"],
                target=connection["to"],
                port=int(connection["port"]),
            )
            for connection in expect.get("connections", [])
        )
        return cls(
            name=data["name"],
            repo=data["repo"],
            commit=data["commit"],
            dockerfiles=tuple(data.get("dockerfiles", [])),
            compose=compose,
            kubernetes=kubernetes,
            ignored_rules=frozenset(data.get("structural", {}).get("ignore", [])),
            static=StaticSettings.from_dict(data.get("static") or {}),
            runtime=RuntimeSettings.from_dict(data.get("runtime") or {}),
            services=services,
            connections=connections,
        )


def load_target_config(config_path: Path) -> tuple[TargetConfig | None, bool]:
    """Load and validate the target configuration from a YAML file."""
    logger.info(f"Loading the target configuration from {config_path}.")
    try:
        data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        return TargetConfig.from_dict(data), True
    except (OSError, yaml.YAMLError) as ex:
        logger.error(
            f"Reading the target configuration {config_path} failed. Cause: {repr(ex)}"
        )
    except (KeyError, ValueError, TypeError, AttributeError) as ex:
        logger.error(
            f"Validating the target configuration {config_path} failed. Cause: {repr(ex)}"
        )
    return None, False
