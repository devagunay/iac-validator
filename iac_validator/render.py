"""Preparation of the target repository and rendering of its IaC files into
models."""

from pathlib import Path

import yaml
from loguru import logger

from iac_validator.compose import ComposeProject, parse_compose
from iac_validator.config import KubernetesSource, KubernetesSourceType, TargetConfig
from iac_validator.dockerfile import Dockerfile, load_dockerfile
from iac_validator.helpers import DockerHelper, GitHelper, HelmHelper, KubectlHelper
from iac_validator.kubernetes import KubernetesModel, ManifestDocument, parse_manifests

MANIFEST_SUFFIXES = (".yaml", ".yml")


def _update_repository(
    config: TargetConfig, repository_dir: Path, dry_run: bool
) -> tuple[Path | None, bool]:
    """Get the directory of an existing clone after checking out the pinned
    commit when HEAD points elsewhere."""
    head, success = GitHelper.get_head_commit(repository_dir)
    if not success:
        return None, False
    if head == config.commit:
        logger.info(f"Repository {repository_dir} is at the pinned commit.")
    elif dry_run:
        logger.info(
            f"[DRY-RUN] Would check out commit {config.commit} in {repository_dir}."
        )
    elif not GitHelper.checkout(repository_dir, config.commit):
        return None, False
    return repository_dir, True


def prepare_repository(
    config: TargetConfig, work_dir: Path, dry_run: bool
) -> tuple[Path | None, bool]:
    """Get the directory of the target repository checked out at the pinned
    commit, cloning it first when it is missing."""
    repository_dir = work_dir / config.name
    if repository_dir.is_dir():
        return _update_repository(config, repository_dir, dry_run)
    if dry_run:
        logger.info(f"[DRY-RUN] Would clone {config.repo} into {repository_dir}.")
        return None, True
    if not GitHelper.clone(config.repo, repository_dir):
        return None, False
    if not GitHelper.checkout(repository_dir, config.commit):
        return None, False
    return repository_dir, True


def load_dockerfiles(
    config: TargetConfig, repository_dir: Path
) -> tuple[list[Dockerfile], bool]:
    """Read and parse the Dockerfiles listed in the target configuration."""
    dockerfiles: list[Dockerfile] = []
    success = True
    for relative_path in config.dockerfiles:
        dockerfile, loaded = load_dockerfile(
            repository_dir / relative_path, relative_path
        )
        if dockerfile is not None:
            dockerfiles.append(dockerfile)
        success = loaded and success
    return dockerfiles, success


def render_compose(
    config: TargetConfig, repository_dir: Path
) -> tuple[ComposeProject | None, bool]:
    """Get the resolved Compose application model; None with success when the
    target has no Compose files."""
    if config.compose is None:
        return None, True
    logger.info(f"Resolving the Compose files {', '.join(config.compose.files)}.")
    data, success = DockerHelper.get_compose_config(
        [repository_dir / compose_file for compose_file in config.compose.files],
        repository_dir,
        config.compose.profiles,
    )
    if not success or data is None:
        return None, False
    return parse_compose(data, repository_dir), True


def parse_manifest_text(text: str, source: str) -> tuple[list[ManifestDocument], bool]:
    """Split a multi-document YAML text into Kubernetes resource documents,
    expanding List resources."""
    try:
        contents = [content for content in yaml.safe_load_all(text) if content]
    except yaml.YAMLError as ex:
        logger.error(
            f"Parsing the Kubernetes manifests of {source} failed. Cause: {repr(ex)}"
        )
        return [], False
    documents: list[ManifestDocument] = []
    for content in contents:
        if not isinstance(content, dict):
            logger.error(
                f"Parsing the Kubernetes manifests of {source} failed. Cause: not a mapping."
            )
            return [], False
        items = (
            content.get("items")
            if content.get("kind", "").endswith("List")
            else [content]
        )
        documents += [
            ManifestDocument(source=source, content=item) for item in items or []
        ]
    return documents, True


def _read_plain_manifests(
    source: KubernetesSource, repository_dir: Path
) -> tuple[list[ManifestDocument], bool]:
    """Read the manifest files of a plain manifest file or directory."""
    path = repository_dir / source.path
    files = (
        sorted(file for file in path.rglob("*") if file.suffix in MANIFEST_SUFFIXES)
        if path.is_dir()
        else [path]
    )
    documents: list[ManifestDocument] = []
    success = True
    for file in files:
        display_path = file.relative_to(repository_dir).as_posix()
        try:
            text = file.read_text(encoding="utf-8")
        except OSError as ex:
            logger.error(
                f"Reading the manifest {display_path} failed. Cause: {repr(ex)}"
            )
            success = False
            continue
        file_documents, parsed = parse_manifest_text(text, display_path)
        documents += file_documents
        success = parsed and success
    return documents, success


def render_packaged_source(
    source: KubernetesSource, repository_dir: Path
) -> tuple[str, bool]:
    """Get the manifest text a kustomization builds or a Helm chart renders
    to."""
    if source.type == KubernetesSourceType.KUSTOMIZE:
        return KubectlHelper.kustomize(repository_dir / source.path)
    return HelmHelper.template(
        repository_dir / source.path,
        source.release_name or Path(source.path).name,
        [repository_dir / values_file for values_file in source.values],
        source.namespace,
    )


def _render_source(
    source: KubernetesSource, repository_dir: Path
) -> tuple[list[ManifestDocument], bool]:
    """Get the manifest documents of one Kubernetes source."""
    if source.type == KubernetesSourceType.PLAIN:
        return _read_plain_manifests(source, repository_dir)
    text, success = render_packaged_source(source, repository_dir)
    if not success:
        return [], False
    return parse_manifest_text(text, source.path)


def render_kubernetes_documents(
    config: TargetConfig, repository_dir: Path
) -> tuple[list[ManifestDocument], bool]:
    """Get the manifest documents of all Kubernetes sources."""
    documents: list[ManifestDocument] = []
    success = True
    for source in config.kubernetes:
        source_documents, rendered = _render_source(source, repository_dir)
        documents += source_documents
        success = rendered and success
    return documents, success


def render_kubernetes(
    config: TargetConfig, repository_dir: Path
) -> tuple[KubernetesModel | None, bool]:
    """Get the Kubernetes model of all sources; None with success when the
    target has no Kubernetes sources."""
    if not config.kubernetes:
        return None, True
    documents, success = render_kubernetes_documents(config, repository_dir)
    if not success:
        return None, False
    return parse_manifests(documents), True
