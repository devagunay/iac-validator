"""Model of a resolved Docker Compose application.

The model is built from the output of `docker compose config --format json`,
in which ports, dependencies and build settings are already normalized.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_DOCKERFILE = "Dockerfile"


@dataclass(frozen=True)
class ComposePort:
    """Container port of a service and the host port it is published on."""

    target: int
    published: str = ""
    host_ip: str = ""
    protocol: str = "tcp"


@dataclass(frozen=True)
class ComposeService:
    """Service of the Compose application."""

    name: str
    image: str = ""
    dockerfile: str = ""
    build_target: str = ""
    ports: tuple[ComposePort, ...] = ()
    expose: tuple[int, ...] = ()
    depends_on: tuple[tuple[str, str], ...] = ()
    has_healthcheck: bool = False

    @property
    def is_built(self) -> bool:
        """Tell whether the image of the service is built from a Dockerfile."""
        return bool(self.dockerfile)

    @property
    def container_ports(self) -> frozenset[int]:
        """Get the container ports the service publishes or exposes."""
        return frozenset(port.target for port in self.ports) | frozenset(self.expose)


@dataclass(frozen=True)
class ComposeProject:
    """Resolved Compose application with its services."""

    name: str
    services: tuple[ComposeService, ...]

    def get_service(self, name: str) -> ComposeService | None:
        """Get a service by name."""
        return next(
            (service for service in self.services if service.name == name), None
        )


def _relative_path(path: Path, repository_dir: Path) -> str:
    """Get the path relative to the repository in POSIX form, or the absolute
    path when it is outside the repository."""
    try:
        return path.resolve().relative_to(repository_dir.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _parse_expose_entry(entry: str) -> range:
    """Get the ports of an expose entry such as 80, 80/tcp or 8000-8002."""
    start, _, end = entry.split("/", maxsplit=1)[0].partition("-")
    return range(int(start), int(end or start) + 1)


def _parse_service(
    name: str, data: dict[str, Any], repository_dir: Path
) -> ComposeService:
    """Create a service model from its resolved Compose definition."""
    build = data.get("build") or {}
    dockerfile = ""
    if build:
        dockerfile = _relative_path(
            Path(build.get("context", "."))
            / build.get("dockerfile", DEFAULT_DOCKERFILE),
            repository_dir,
        )
    ports = tuple(
        ComposePort(
            target=int(port["target"]),
            published=str(port.get("published", "")),
            host_ip=port.get("host_ip", ""),
            protocol=port.get("protocol", "tcp"),
        )
        for port in data.get("ports", [])
    )
    healthcheck = data.get("healthcheck") or {}
    return ComposeService(
        name=name,
        image=data.get("image", ""),
        dockerfile=dockerfile,
        build_target=build.get("target", ""),
        ports=ports,
        expose=tuple(
            port
            for entry in data.get("expose", [])
            for port in _parse_expose_entry(str(entry))
        ),
        depends_on=tuple(
            (dependency, settings.get("condition", "service_started"))
            for dependency, settings in (data.get("depends_on") or {}).items()
        ),
        has_healthcheck=bool(healthcheck) and not healthcheck.get("disable", False),
    )


def parse_compose(data: dict[str, Any], repository_dir: Path) -> ComposeProject:
    """Create the Compose application model from the resolved configuration."""
    return ComposeProject(
        name=data.get("name", ""),
        services=tuple(
            _parse_service(name, service, repository_dir)
            for name, service in sorted((data.get("services") or {}).items())
        ),
    )
