"""Runtime layer: starts the Compose services of the target and checks their
state, ports and connections with probe containers."""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from loguru import logger

from iac_validator.config import (
    ComposeSettings,
    ConnectionExpectation,
    RuntimeSettings,
    ServiceExpectation,
)
from iac_validator.helpers import ComposeProjectHelper
from iac_validator.structural_checks import Finding, Severity

PROBE_TIMEOUT_IN_SEC = 5
LOCALHOST = "127.0.0.1"
RUNNING_STATE = "running"
HEALTHY_STATUS = "healthy"
HTTP_STATUS_PATTERN = re.compile(r"HTTP/\S+\s+(\d{3})")


@dataclass(frozen=True)
class ComposeEnvironment:
    """Running Compose project of a target."""

    repository_dir: Path
    settings: ComposeSettings
    project_name: str
    built_services: tuple[str, ...] = ()
    override_files: list[Path] = field(default_factory=list)

    @property
    def override_path(self) -> Path:
        """Path of the generated Compose override file, kept next to the
        repository so that the repository is not modified."""
        return self.repository_dir.parent / f"{self.project_name}.override.yml"

    @property
    def files(self) -> list[Path]:
        """Paths of the Compose files and the generated override file."""
        return [
            *(
                self.repository_dir / compose_file
                for compose_file in self.settings.files
            ),
            *self.override_files,
        ]

    def write_override(self, runtime: RuntimeSettings) -> bool:
        """Write a Compose override file that replaces the configured base
        images with BuildKit named contexts when the services are built."""
        if not runtime.base_image_overrides or not self.built_services:
            return True
        contexts = {
            image: f"docker-image://{replacement}"
            for image, replacement in runtime.base_image_overrides
        }
        override = {
            "services": {
                service: {"build": {"additional_contexts": contexts}}
                for service in self.built_services
            }
        }
        try:
            self.override_path.write_text(
                yaml.safe_dump(override, sort_keys=False), encoding="utf-8"
            )
        except OSError as ex:
            logger.error(
                f"Writing the Compose override {self.override_path} failed. "
                f"Cause: {repr(ex)}"
            )
            return False
        self.override_files.append(self.override_path)
        logger.info(f"Base images are replaced: {contexts}")
        return True

    def up(self, runtime: RuntimeSettings) -> bool:
        """Build and start the services and wait until they are healthy."""
        if not self.write_override(runtime):
            return False
        return ComposeProjectHelper.up(
            self.files,
            self.repository_dir,
            self.settings.profiles,
            self.project_name,
            runtime.wait_timeout_in_sec,
        )

    def down(self) -> bool:
        """Remove the containers, networks and volumes of the project."""
        return ComposeProjectHelper.down(
            self.files, self.repository_dir, self.settings.profiles, self.project_name
        )

    def get_containers(self) -> tuple[dict[str, dict[str, Any]], bool]:
        """Get the containers of the project by service name."""
        containers, success = ComposeProjectHelper.get_containers(
            self.files, self.repository_dir, self.settings.profiles, self.project_name
        )
        return {
            container.get("Service", ""): container for container in containers
        }, success


def check_container_states(containers: dict[str, dict[str, Any]]) -> list[Finding]:
    """Get the containers that are not running, or not healthy when they
    define a healthcheck, as findings."""
    findings = []
    for service, container in sorted(containers.items()):
        state = container.get("State", "")
        health = container.get("Health", "")
        if state != RUNNING_STATE or health not in ("", HEALTHY_STATUS):
            findings.append(
                Finding(
                    rule_id="RT-01",
                    severity=Severity.ERROR,
                    file=service,
                    message=(
                        f"Container is {state or 'missing'}"
                        f"{f' and {health}' if health else ''}: "
                        f"{container.get('Status', '')}"
                    ),
                )
            )
    return findings


def port_command(host: str, port: int) -> list[str]:
    """Get the probe command that checks whether a port accepts
    connections."""
    return ["nc", "-z", "-w", str(PROBE_TIMEOUT_IN_SEC), host, str(port)]


def http_command(url: str) -> list[str]:
    """Get the probe command that prints the HTTP response headers of a
    URL."""
    return ["wget", "-q", "-S", "-O", "/dev/null", "-T", str(PROBE_TIMEOUT_IN_SEC), url]


def parse_http_status(output: str) -> int:
    """Get the last HTTP status code of the probe output, following
    redirects, or 0 when there was no response."""
    statuses = HTTP_STATUS_PATTERN.findall(output)
    return int(statuses[-1]) if statuses else 0


def _probe(
    container_id: str, runtime: RuntimeSettings, command: list[str]
) -> tuple[str, bool, bool]:
    """Run a probe command in the network of a container and get its output,
    whether the command succeeded and whether the probe could be run."""
    result, success = ComposeProjectHelper.run_probe(
        container_id, runtime.probe_image, command
    )
    if not success or result is None:
        return "", False, False
    return f"{result.stdout}{result.stderr}", result.returncode == 0, True


def check_service(
    expectation: ServiceExpectation, container_id: str, runtime: RuntimeSettings
) -> tuple[list[Finding], bool]:
    """Get the findings of a service whose port does not accept connections
    or whose HTTP endpoint does not return the expected status."""
    _, listening, success = _probe(
        container_id, runtime, port_command(LOCALHOST, expectation.port)
    )
    if not success:
        return [], False
    if not listening:
        return [
            Finding(
                rule_id="RT-02",
                severity=Severity.ERROR,
                file=expectation.name,
                message=f"Port {expectation.port} does not accept connections.",
            )
        ], True
    if not expectation.http_path:
        return [], True

    url = f"http://{LOCALHOST}:{expectation.port}{expectation.http_path}"
    output, _, success = _probe(container_id, runtime, http_command(url))
    if not success:
        return [], False
    status = parse_http_status(output)
    if status == expectation.http_status:
        return [], True
    return [
        Finding(
            rule_id="RT-03",
            severity=Severity.ERROR,
            file=expectation.name,
            message=(
                f"GET {expectation.http_path} returned {status or 'no response'}, "
                f"expected {expectation.http_status}."
            ),
        )
    ], True


def check_connection(
    expectation: ConnectionExpectation, container_id: str, runtime: RuntimeSettings
) -> tuple[list[Finding], bool]:
    """Get a finding when the source service cannot connect to the target
    service port."""
    _, connected, success = _probe(
        container_id, runtime, port_command(expectation.target, expectation.port)
    )
    if not success:
        return [], False
    if connected:
        return [], True
    return [
        Finding(
            rule_id="RT-04",
            severity=Severity.ERROR,
            file=expectation.source,
            message=f"Cannot connect to {expectation.target}:{expectation.port}.",
        )
    ], True
