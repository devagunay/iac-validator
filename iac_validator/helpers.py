"""Helper classes for the command line tools the validator runs.

The tools are command line programs without a client object, so the helpers
are flat classes of class methods instead of API helpers.
"""

import json
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from loguru import logger

# Tools downloaded by scripts/install-tools.sh take precedence over the PATH
TOOLS_DIR = Path(__file__).resolve().parent.parent / ".tools"
# Cloning or rendering a large repository can take minutes
COMMAND_TIMEOUT_IN_SEC = 600
# Docker reports the machine architecture, image platforms use the Go names
ARCHITECTURE_PLATFORMS = {"x86_64": "amd64", "aarch64": "arm64"}
# Workload kinds kubectl rollout status can wait for
ROLLOUT_KINDS = frozenset({"Deployment", "StatefulSet", "DaemonSet"})


def resolve_executable(name: str) -> str:
    """Get the path of a command line tool from the local tools directory or
    the PATH, or an empty string when the tool is not installed."""
    for candidate in (TOOLS_DIR / f"{name}.exe", TOOLS_DIR / name):
        if candidate.is_file():
            return str(candidate)
    return shutil.which(name) or ""


def run_process(
    command: Sequence[str], cwd: Path | None = None, input_text: str | None = None
) -> tuple[subprocess.CompletedProcess[str] | None, bool]:
    """Run a command line tool and get the completed process with its return
    code and output, whatever the return code is."""
    executable = resolve_executable(command[0])
    if not executable:
        logger.error(f"Running {command[0]} failed. Cause: the tool is not installed.")
        return None, False
    logger.debug(f"Running the command: {' '.join(command)}")
    try:
        return (
            subprocess.run(
                [executable, *command[1:]],
                cwd=cwd,
                input=input_text,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
                timeout=COMMAND_TIMEOUT_IN_SEC,
            ),
            True,
        )
    except (OSError, subprocess.TimeoutExpired) as ex:
        logger.error(f"Running {command[0]} failed. Cause: {repr(ex)}")
        return None, False


def run_command(
    command: Sequence[str],
    cwd: Path | None = None,
    allowed_return_codes: tuple[int, ...] = (0,),
    input_text: str | None = None,
) -> tuple[str, bool]:
    """Run a command line tool and get its standard output.

    A return code outside allowed_return_codes counts as a failure.
    """
    result, success = run_process(command, cwd, input_text)
    if not success or result is None:
        return "", False
    if result.returncode not in allowed_return_codes:
        logger.error(
            f"Running {command[0]} failed. Cause: return code {result.returncode}, "
            f"{result.stderr.strip()}"
        )
        return "", False
    return result.stdout, True


class GitHelper:
    """Helper class for Git operations."""

    @classmethod
    def clone(cls, repository: str, destination: Path) -> bool:
        """Clone a repository into the destination directory."""
        logger.info(f"Cloning {repository} into {destination}.")
        _, success = run_command(
            ["git", "clone", "--quiet", repository, str(destination)]
        )
        if success:
            logger.success(f"Cloned {repository}.")
        return success

    @classmethod
    def checkout(cls, repository_dir: Path, commit: str) -> bool:
        """Check out a commit in detached HEAD state."""
        logger.info(f"Checking out commit {commit} in {repository_dir}.")
        _, success = run_command(
            [
                "git",
                "-C",
                str(repository_dir),
                "checkout",
                "--quiet",
                "--detach",
                commit,
            ]
        )
        return success

    @classmethod
    def get_head_commit(cls, repository_dir: Path) -> tuple[str, bool]:
        """Get the commit SHA the repository HEAD points to."""
        output, success = run_command(
            ["git", "-C", str(repository_dir), "rev-parse", "HEAD"]
        )
        return output.strip(), success


def _compose_command(
    compose_files: Sequence[Path],
    project_dir: Path,
    profiles: Sequence[str],
    project_name: str = "",
) -> list[str]:
    """Get the docker compose command prefix for the files and profiles."""
    command = ["docker", "compose", "--project-directory", str(project_dir)]
    if project_name:
        command += ["--project-name", project_name]
    for compose_file in compose_files:
        command += ["-f", str(compose_file)]
    for profile in profiles:
        command += ["--profile", profile]
    return command


class DockerHelper:
    """Helper class for Docker and Docker Compose operations."""

    @classmethod
    def get_compose_config(
        cls, compose_files: Sequence[Path], project_dir: Path, profiles: Sequence[str]
    ) -> tuple[dict[str, Any] | None, bool]:
        """Get the resolved Compose application model as a dictionary."""
        command = _compose_command(compose_files, project_dir, profiles)
        output, success = run_command([*command, "config", "--format", "json"])
        if not success:
            return None, False
        try:
            return json.loads(output), True
        except json.JSONDecodeError as ex:
            logger.error(f"Parsing the Compose configuration failed. Cause: {repr(ex)}")
            return None, False

    @classmethod
    def validate_compose(
        cls, compose_files: Sequence[Path], project_dir: Path, profiles: Sequence[str]
    ) -> tuple[str, bool]:
        """Get the validation error Compose reports for the files, or an empty
        string when the files are valid."""
        logger.info("Validating the Compose files with docker compose config.")
        command = _compose_command(compose_files, project_dir, profiles)
        result, success = run_process([*command, "config", "--quiet"])
        if not success or result is None:
            return "", False
        if result.returncode != 0:
            return result.stderr.strip() or f"return code {result.returncode}", True
        return "", True


class ComposeProjectHelper:
    """Helper class for the lifecycle of a running Compose project."""

    @classmethod
    def is_daemon_running(cls) -> bool:
        """Check that the Docker daemon answers."""
        _, success = run_command(["docker", "info", "--format", "{{.ServerVersion}}"])
        return success

    @classmethod
    def up(
        cls,
        compose_files: Sequence[Path],
        project_dir: Path,
        profiles: Sequence[str],
        project_name: str,
        wait_timeout_in_sec: int,
    ) -> bool:
        """Build and start the services and wait until they are running and
        healthy."""
        logger.info(f"Starting the Compose project {project_name}.")
        command = _compose_command(compose_files, project_dir, profiles, project_name)
        _, success = run_command(
            [
                *command,
                "up",
                "--detach",
                "--build",
                "--wait",
                "--wait-timeout",
                str(wait_timeout_in_sec),
            ]
        )
        if success:
            logger.success(f"Started the Compose project {project_name}.")
        return success

    @classmethod
    def down(
        cls,
        compose_files: Sequence[Path],
        project_dir: Path,
        profiles: Sequence[str],
        project_name: str,
    ) -> bool:
        """Stop and remove the containers, networks and volumes of the
        project."""
        logger.info(f"Removing the Compose project {project_name}.")
        command = _compose_command(compose_files, project_dir, profiles, project_name)
        _, success = run_command([*command, "down", "--volumes", "--remove-orphans"])
        return success

    @classmethod
    def get_containers(
        cls,
        compose_files: Sequence[Path],
        project_dir: Path,
        profiles: Sequence[str],
        project_name: str,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Get the containers of the project with their state and health."""
        command = _compose_command(compose_files, project_dir, profiles, project_name)
        output, success = run_command([*command, "ps", "--all", "--format", "json"])
        if not success:
            return [], False
        try:
            text = output.strip()
            if text.startswith("["):
                return json.loads(text), True
            return [json.loads(line) for line in text.splitlines() if line], True
        except json.JSONDecodeError as ex:
            logger.error(f"Parsing the Compose containers failed. Cause: {repr(ex)}")
            return [], False

    @classmethod
    def run_probe(
        cls, container_id: str, probe_image: str, command: Sequence[str]
    ) -> tuple[subprocess.CompletedProcess[str] | None, bool]:
        """Run a command in a temporary probe container that shares the network
        namespace of a service container."""
        return run_process(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                f"container:{container_id}",
                probe_image,
                *command,
            ]
        )


class DockerImageHelper:
    """Helper class for local Docker images."""

    @classmethod
    def exists(cls, reference: str) -> bool:
        """Tell whether the image is in the local image store."""
        result, success = run_process(["docker", "image", "inspect", reference])
        return success and result is not None and result.returncode == 0

    @classmethod
    def tag(cls, source: str, target: str) -> bool:
        """Give a local image another reference."""
        _, success = run_command(["docker", "tag", source, target])
        return success

    @classmethod
    def build(cls, tag: str, context_dir: Path, dockerfile: Path | None) -> bool:
        """Build an image from a build context."""
        logger.info(f"Building the image {tag} from {context_dir}.")
        command = ["docker", "build", "--tag", tag]
        if dockerfile is not None:
            command += ["--file", str(dockerfile)]
        _, success = run_command([*command, str(context_dir)])
        if success:
            logger.success(f"Built the image {tag}.")
        return success

    @classmethod
    def get_platform(cls) -> tuple[str, bool]:
        """Get the platform of the Docker daemon, such as linux/amd64."""
        output, success = run_command(
            ["docker", "info", "--format", "{{.OSType}}/{{.Architecture}}"]
        )
        if not success:
            return "", False
        os_type, _, architecture = output.strip().partition("/")
        return (
            f"{os_type}/{ARCHITECTURE_PLATFORMS.get(architecture, architecture)}",
            True,
        )

    @classmethod
    def save(cls, references: Sequence[str], archive: Path, platform: str) -> bool:
        """Save the images of one platform into a tar archive; a platform is
        needed because the containerd image store keeps multi-platform
        images whose other platforms are not available locally."""
        logger.info(f"Saving {len(references)} image(s) into {archive}.")
        _, success = run_command(
            [
                "docker",
                "save",
                "--platform",
                platform,
                "--output",
                str(archive),
                *references,
            ]
        )
        return success


class KindHelper:
    """Helper class for kind cluster operations."""

    @classmethod
    def create_cluster(
        cls, name: str, node_image: str, kubeconfig: Path, wait_in_sec: int
    ) -> bool:
        """Create a cluster and write its credentials into the kubeconfig
        file instead of the kubeconfig of the user."""
        logger.info(f"Creating the kind cluster {name}.")
        _, success = run_command(
            [
                "kind",
                "create",
                "cluster",
                "--name",
                name,
                "--image",
                node_image,
                "--kubeconfig",
                str(kubeconfig),
                "--wait",
                f"{wait_in_sec}s",
            ]
        )
        if success:
            logger.success(f"Created the kind cluster {name}.")
        return success

    @classmethod
    def delete_cluster(cls, name: str, kubeconfig: Path) -> bool:
        """Delete a cluster and its node containers."""
        logger.info(f"Deleting the kind cluster {name}.")
        _, success = run_command(
            [
                "kind",
                "delete",
                "cluster",
                "--name",
                name,
                "--kubeconfig",
                str(kubeconfig),
            ]
        )
        return success

    @classmethod
    def load_image_archive(cls, name: str, archive: Path) -> bool:
        """Load the images of a tar archive into the nodes of a cluster."""
        logger.info(f"Loading {archive} into the kind cluster {name}.")
        _, success = run_command(
            ["kind", "load", "image-archive", "--name", name, str(archive)]
        )
        return success


class HadolintHelper:
    """Helper class for hadolint operations."""

    @classmethod
    def lint(
        cls, dockerfile: str, repository_dir: Path
    ) -> tuple[list[dict[str, Any]], bool]:
        """Get the rule violations hadolint reports for a Dockerfile, using the
        hadolint configuration and inline ignores of the repository."""
        logger.info(f"Linting {dockerfile} with hadolint.")
        output, success = run_command(
            ["hadolint", "--no-fail", "--no-color", "--format", "json", dockerfile],
            cwd=repository_dir,
        )
        if not success:
            return [], False
        try:
            return json.loads(output or "[]"), True
        except json.JSONDecodeError as ex:
            logger.error(f"Parsing the hadolint output failed. Cause: {repr(ex)}")
            return [], False


class KubeconformHelper:
    """Helper class for kubeconform operations."""

    @classmethod
    def validate(
        cls,
        targets: Sequence[str],
        options: Sequence[str],
        repository_dir: Path,
        manifest_text: str | None = None,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Get the resources kubeconform does not report as valid against the
        Kubernetes schemas; manifest_text is validated from standard input."""
        logger.info(
            f"Validating {', '.join(targets) or 'rendered'} manifests with kubeconform."
        )
        result, success = run_process(
            ["kubeconform", "-output", "json", *options, *targets],
            cwd=repository_dir,
            input_text=manifest_text,
        )
        if not success or result is None:
            return [], False
        try:
            return json.loads(result.stdout or "{}").get("resources") or [], True
        except json.JSONDecodeError as ex:
            logger.error(
                f"Parsing the kubeconform output failed. Cause: {repr(ex)} "
                f"{result.stderr.strip()}"
            )
            return [], False


class HelmHelper:
    """Helper class for Helm operations."""

    @classmethod
    def template(
        cls, chart_dir: Path, release_name: str, values: Sequence[Path], namespace: str
    ) -> tuple[str, bool]:
        """Get the Kubernetes manifests a Helm chart renders to."""
        logger.info(f"Rendering the Helm chart {chart_dir}.")
        command = ["helm", "template", release_name, str(chart_dir)]
        for values_file in values:
            command += ["--values", str(values_file)]
        if namespace:
            command += ["--namespace", namespace]
        return run_command(command)


class KubectlHelper:
    """Helper class for kubectl operations."""

    @classmethod
    def kustomize(cls, kustomization_dir: Path) -> tuple[str, bool]:
        """Get the Kubernetes manifests a kustomization builds to."""
        logger.info(f"Building the kustomization {kustomization_dir}.")
        return run_command(["kubectl", "kustomize", str(kustomization_dir)])

    @classmethod
    def apply(cls, kubeconfig: Path, manifest_text: str) -> bool:
        """Create or update the resources of a manifest text."""
        logger.info("Applying the Kubernetes manifests.")
        _, success = run_command(
            ["kubectl", "--kubeconfig", str(kubeconfig), "apply", "--filename", "-"],
            input_text=manifest_text,
        )
        return success

    @classmethod
    def wait_for_workload(
        cls, kubeconfig: Path, kind: str, name: str, namespace: str, timeout_in_sec: int
    ) -> tuple[str, bool, bool]:
        """Wait until a workload is rolled out, a Job is complete or a Pod is
        ready, and get the kubectl message, whether the workload is ready and
        whether the command could be run."""
        command = ["kubectl", "--kubeconfig", str(kubeconfig), "--namespace", namespace]
        resource = f"{kind.lower()}/{name}"
        timeout = f"--timeout={timeout_in_sec}s"
        if kind in ROLLOUT_KINDS:
            command += ["rollout", "status", resource, timeout]
        else:
            condition = "Ready" if kind == "Pod" else "complete"
            command += ["wait", f"--for=condition={condition}", resource, timeout]
        result, success = run_process(command)
        if not success or result is None:
            return "", False, False
        message = (result.stderr.strip() or result.stdout.strip()).splitlines()
        return (message[-1] if message else ""), result.returncode == 0, True

    @classmethod
    def get_json(
        cls, kubeconfig: Path, arguments: Sequence[str]
    ) -> tuple[dict[str, Any] | None, bool]:
        """Get resources with kubectl get as a dictionary."""
        output, success = run_command(
            [
                "kubectl",
                "--kubeconfig",
                str(kubeconfig),
                "get",
                *arguments,
                "--output",
                "json",
            ]
        )
        if not success:
            return None, False
        try:
            return json.loads(output), True
        except json.JSONDecodeError as ex:
            logger.error(f"Parsing the kubectl output failed. Cause: {repr(ex)}")
            return None, False

    @classmethod
    def debug(
        cls,
        kubeconfig: Path,
        pod: tuple[str, str],
        container: tuple[str, str],
        command: Sequence[str],
    ) -> bool:
        """Start an ephemeral container (name, image) that shares the network
        namespace of a pod (namespace, name) and runs a command."""
        namespace, pod_name = pod
        name, image = container
        _, success = run_command(
            [
                "kubectl",
                "--kubeconfig",
                str(kubeconfig),
                "--namespace",
                namespace,
                "debug",
                pod_name,
                "--image",
                image,
                "--container",
                name,
                "--image-pull-policy",
                "IfNotPresent",
                "--quiet",
                "--",
                *command,
            ]
        )
        return success

    @classmethod
    def logs(
        cls, kubeconfig: Path, pod: tuple[str, str], container: str
    ) -> tuple[str, bool]:
        """Get the output of a container of a pod (namespace, name)."""
        namespace, pod_name = pod
        return run_command(
            [
                "kubectl",
                "--kubeconfig",
                str(kubeconfig),
                "--namespace",
                namespace,
                "logs",
                pod_name,
                "--container",
                container,
            ]
        )
