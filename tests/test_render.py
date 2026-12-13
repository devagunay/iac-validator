from dataclasses import replace
from unittest.mock import patch

import pytest

from iac_validator import render
from iac_validator.config import KubernetesSource, KubernetesSourceType
from tests.conftest import (
    DATA_DIR,
    RENDER_DOCKER_HELPER_GET_COMPOSE_CONFIG,
    RENDER_GIT_HELPER_CHECKOUT,
    RENDER_GIT_HELPER_CLONE,
    RENDER_GIT_HELPER_GET_HEAD_COMMIT,
    RENDER_HELM_HELPER_TEMPLATE,
    RENDER_KUBECTL_HELPER_KUSTOMIZE,
    TEST_COMMIT,
)

TEST_SERVICE = "apiVersion: v1\nkind: Service\nmetadata:\n  name: test-app\n"


@pytest.fixture
def repository_dir(tmp_path):
    path = tmp_path / "test-project"
    (path / "test-app").mkdir(parents=True)
    (path / "test-app" / "Dockerfile").write_text(
        "FROM test-image:1.0\n", encoding="utf-8"
    )
    (path / "k8s" / "test-sub").mkdir(parents=True)
    (path / "k8s" / "service.yaml").write_text(TEST_SERVICE, encoding="utf-8")
    (path / "k8s" / "test-sub" / "manifests.yml").write_text(
        (DATA_DIR / "manifests.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (path / "k8s" / "README.md").write_text("test-readme", encoding="utf-8")
    return path


@patch(RENDER_GIT_HELPER_CHECKOUT)
@patch(RENDER_GIT_HELPER_GET_HEAD_COMMIT)
def test_prepare_repository_success_when_at_pinned_commit(
    mock_get_head_commit, mock_checkout, target_config, repository_dir
):
    mock_get_head_commit.return_value = (TEST_COMMIT, True)

    path, success = render.prepare_repository(
        target_config, repository_dir.parent, False
    )

    assert success is True
    assert path == repository_dir
    mock_checkout.assert_not_called()


@pytest.mark.parametrize("dry_run, checkout_calls", [(False, 1), (True, 0)])
@patch(RENDER_GIT_HELPER_CHECKOUT)
@patch(RENDER_GIT_HELPER_GET_HEAD_COMMIT)
def test_prepare_repository_success_when_at_other_commit(
    mock_get_head_commit,
    mock_checkout,
    target_config,
    repository_dir,
    dry_run,
    checkout_calls,
):
    mock_get_head_commit.return_value = ("test-other-commit", True)
    mock_checkout.return_value = True

    path, success = render.prepare_repository(
        target_config, repository_dir.parent, dry_run
    )

    assert success is True
    assert path == repository_dir
    assert mock_checkout.call_count == checkout_calls


@pytest.mark.parametrize(
    "head_result, checkout_result",
    [(("", False), True), (("test-other-commit", True), False)],
)
@patch(RENDER_GIT_HELPER_CHECKOUT)
@patch(RENDER_GIT_HELPER_GET_HEAD_COMMIT)
def test_prepare_repository_fail_when_existing_repository_fails(
    mock_get_head_commit,
    mock_checkout,
    target_config,
    repository_dir,
    head_result,
    checkout_result,
):
    mock_get_head_commit.return_value = head_result
    mock_checkout.return_value = checkout_result

    path, success = render.prepare_repository(
        target_config, repository_dir.parent, False
    )

    assert success is False
    assert path is None


@patch(RENDER_GIT_HELPER_CHECKOUT)
@patch(RENDER_GIT_HELPER_CLONE)
def test_prepare_repository_success_when_cloned(
    mock_clone, mock_checkout, target_config, tmp_path
):
    mock_clone.return_value = True
    mock_checkout.return_value = True

    path, success = render.prepare_repository(target_config, tmp_path, False)

    assert success is True
    assert path == tmp_path / "test-project"
    mock_checkout.assert_called_once_with(tmp_path / "test-project", TEST_COMMIT)


@patch(RENDER_GIT_HELPER_CLONE)
def test_prepare_repository_success_when_dry_run_without_clone(
    mock_clone, target_config, tmp_path
):
    path, success = render.prepare_repository(target_config, tmp_path, True)

    assert success is True
    assert path is None
    mock_clone.assert_not_called()


@pytest.mark.parametrize(
    "clone_result, checkout_result", [(False, True), (True, False)]
)
@patch(RENDER_GIT_HELPER_CHECKOUT)
@patch(RENDER_GIT_HELPER_CLONE)
def test_prepare_repository_fail_when_clone_or_checkout_fails(
    mock_clone, mock_checkout, target_config, tmp_path, clone_result, checkout_result
):
    mock_clone.return_value = clone_result
    mock_checkout.return_value = checkout_result

    path, success = render.prepare_repository(target_config, tmp_path, False)

    assert success is False
    assert path is None


def test_load_dockerfiles_success(target_config, repository_dir):
    dockerfiles, success = render.load_dockerfiles(target_config, repository_dir)

    assert success is True
    assert [dockerfile.path for dockerfile in dockerfiles] == ["test-app/Dockerfile"]


def test_load_dockerfiles_fail_when_file_missing(target_config, tmp_path):
    dockerfiles, success = render.load_dockerfiles(target_config, tmp_path)

    assert success is False
    assert dockerfiles == []


@patch(RENDER_DOCKER_HELPER_GET_COMPOSE_CONFIG)
def test_render_compose_success(mock_get_compose_config, target_config, repository_dir):
    mock_get_compose_config.return_value = (
        {"name": "test-project", "services": {}},
        True,
    )

    project, success = render.render_compose(target_config, repository_dir)

    assert success is True
    assert project.name == "test-project"
    mock_get_compose_config.assert_called_once_with(
        [repository_dir / "docker-compose.yml"], repository_dir, ("test-profile",)
    )


@patch(RENDER_DOCKER_HELPER_GET_COMPOSE_CONFIG)
def test_render_compose_success_when_not_configured(
    mock_get_compose_config, target_config, repository_dir
):
    project, success = render.render_compose(
        replace(target_config, compose=None), repository_dir
    )

    assert success is True
    assert project is None
    mock_get_compose_config.assert_not_called()


@patch(RENDER_DOCKER_HELPER_GET_COMPOSE_CONFIG)
def test_render_compose_fail_when_get_compose_config_fails(
    mock_get_compose_config, target_config, repository_dir
):
    mock_get_compose_config.return_value = (None, False)

    project, success = render.render_compose(target_config, repository_dir)

    assert success is False
    assert project is None


def test_parse_manifest_text_success_when_list():
    text = f"kind: ServiceList\nitems:\n  - kind: Service\n---\n{TEST_SERVICE}"

    documents, success = render.parse_manifest_text(text, "test-source")

    assert success is True
    assert [document.content["kind"] for document in documents] == [
        "Service",
        "Service",
    ]
    assert documents[0].source == "test-source"


@pytest.mark.parametrize("text", ["kind: [Service", "- test-item\n"])
def test_parse_manifest_text_fail_when_text_invalid(text):
    documents, success = render.parse_manifest_text(text, "test-source")

    assert success is False
    assert documents == []


@patch(RENDER_HELM_HELPER_TEMPLATE)
@patch(RENDER_KUBECTL_HELPER_KUSTOMIZE)
def test_render_kubernetes_success(
    mock_kustomize, mock_template, target_config, repository_dir
):
    mock_kustomize.return_value = (TEST_SERVICE, True)
    mock_template.return_value = (TEST_SERVICE, True)

    model, success = render.render_kubernetes(target_config, repository_dir)

    assert success is True
    assert len(model.services) == 4
    assert {service.source for service in model.services} == {
        "k8s/service.yaml",
        "k8s/test-sub/manifests.yml",
        "kustomize",
        "charts/test-chart",
    }
    mock_template.assert_called_once_with(
        repository_dir / "charts/test-chart",
        "test-release",
        [repository_dir / "values-test.yaml"],
        "test-namespace",
    )


@patch(RENDER_HELM_HELPER_TEMPLATE)
def test_render_kubernetes_success_when_plain_file_and_helm_without_release(
    mock_template, target_config, repository_dir
):
    mock_template.return_value = (TEST_SERVICE, True)
    sources = (
        KubernetesSource(type=KubernetesSourceType.PLAIN, path="k8s/service.yaml"),
        KubernetesSource(type=KubernetesSourceType.HELM, path="charts/test-chart"),
    )

    model, success = render.render_kubernetes(
        replace(target_config, kubernetes=sources), repository_dir
    )

    assert success is True
    assert len(model.services) == 2
    assert mock_template.call_args.args[1] == "test-chart"


def test_render_kubernetes_success_when_not_configured(target_config, repository_dir):
    model, success = render.render_kubernetes(
        replace(target_config, kubernetes=()), repository_dir
    )

    assert success is True
    assert model is None


@patch(RENDER_HELM_HELPER_TEMPLATE)
@patch(RENDER_KUBECTL_HELPER_KUSTOMIZE)
def test_render_kubernetes_fail_when_kustomize_fails(
    mock_kustomize, mock_template, target_config, repository_dir
):
    mock_kustomize.return_value = ("", False)
    mock_template.return_value = (TEST_SERVICE, True)

    model, success = render.render_kubernetes(target_config, repository_dir)

    assert success is False
    assert model is None


def test_render_kubernetes_fail_when_manifest_unreadable(target_config, tmp_path):
    sources = (
        KubernetesSource(type=KubernetesSourceType.PLAIN, path="test-missing.yaml"),
    )

    model, success = render.render_kubernetes(
        replace(target_config, kubernetes=sources), tmp_path
    )

    assert success is False
    assert model is None


@patch(RENDER_HELM_HELPER_TEMPLATE)
@patch(RENDER_KUBECTL_HELPER_KUSTOMIZE)
def test_render_packaged_source_success(mock_kustomize, mock_template, tmp_path):
    mock_kustomize.return_value = ("test-kustomize-manifest", True)
    mock_template.return_value = ("test-helm-manifest", True)

    kustomized = render.render_packaged_source(
        KubernetesSource(KubernetesSourceType.KUSTOMIZE, "test-kustomize"), tmp_path
    )
    templated = render.render_packaged_source(
        KubernetesSource(KubernetesSourceType.HELM, "charts/test-chart"), tmp_path
    )

    assert kustomized == ("test-kustomize-manifest", True)
    assert templated == ("test-helm-manifest", True)
    mock_kustomize.assert_called_once_with(tmp_path / "test-kustomize")
    mock_template.assert_called_once_with(
        tmp_path / "charts/test-chart", "test-chart", [], ""
    )
