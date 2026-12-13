from pathlib import Path

import pytest

from iac_validator.config import TargetConfig

DATA_DIR = Path(__file__).parent / "data"

# Paths from external packages
PATH_IS_FILE = "pathlib.Path.is_file"

# Paths from main module
MAIN_PARSE_ARGS = "iac_validator.__main__.cli.parse_args"
MAIN_LOAD_TARGET_CONFIG = "iac_validator.__main__.load_target_config"
MAIN_PREPARE_REPOSITORY = "iac_validator.__main__.render.prepare_repository"
MAIN_RUN_LAYERS = "iac_validator.__main__.plugin.run_layers"

# Paths from cli module
CLI_LOGURU_INIT = "iac_validator.cli.log_config.loguru_init"

# Paths from helpers module
HELPERS_SUBPROCESS_RUN = "iac_validator.helpers.subprocess.run"
HELPERS_SHUTIL_WHICH = "iac_validator.helpers.shutil.which"
HELPERS_RESOLVE_EXECUTABLE = "iac_validator.helpers.resolve_executable"
HELPERS_RUN_COMMAND = "iac_validator.helpers.run_command"
HELPERS_RUN_PROCESS = "iac_validator.helpers.run_process"

# Paths from render module
RENDER_GIT_HELPER_CLONE = "iac_validator.render.GitHelper.clone"
RENDER_GIT_HELPER_CHECKOUT = "iac_validator.render.GitHelper.checkout"
RENDER_GIT_HELPER_GET_HEAD_COMMIT = "iac_validator.render.GitHelper.get_head_commit"
RENDER_DOCKER_HELPER_GET_COMPOSE_CONFIG = (
    "iac_validator.render.DockerHelper.get_compose_config"
)
RENDER_HELM_HELPER_TEMPLATE = "iac_validator.render.HelmHelper.template"
RENDER_KUBECTL_HELPER_KUSTOMIZE = "iac_validator.render.KubectlHelper.kustomize"

# Paths from plugin module
PLUGIN_LOAD_TARGET_CONFIG = "iac_validator.plugin.load_target_config"
PLUGIN_PREPARE_REPOSITORY = "iac_validator.plugin.render.prepare_repository"
PLUGIN_LOAD_DOCKERFILES = "iac_validator.plugin.render.load_dockerfiles"
PLUGIN_RENDER_COMPOSE = "iac_validator.plugin.render.render_compose"
PLUGIN_RENDER_KUBERNETES = "iac_validator.plugin.render.render_kubernetes"
PLUGIN_RESOLVE_EXECUTABLE = "iac_validator.plugin.resolve_executable"
PLUGIN_PYTEST_MAIN = "iac_validator.plugin.pytest.main"
PLUGIN_WARNINGS_WARN = "iac_validator.plugin.warnings.warn"
PLUGIN_SUITE_FILES = "iac_validator.plugin.SUITE_FILES"

# Paths from helpers module used by the runtime layer
RUNTIME_UP = "iac_validator.runtime_checks.ComposeProjectHelper.up"
RUNTIME_DOWN = "iac_validator.runtime_checks.ComposeProjectHelper.down"
RUNTIME_GET_CONTAINERS = (
    "iac_validator.runtime_checks.ComposeProjectHelper.get_containers"
)
RUNTIME_RUN_PROBE = "iac_validator.runtime_checks.ComposeProjectHelper.run_probe"

# Paths from suites.test_runtime_compose module
COMPOSE_SUITE_REQUIRE_TOOL = "iac_validator.suites.test_runtime_compose.require_tool"
COMPOSE_SUITE_RENDER_COMPOSE = (
    "iac_validator.suites.test_runtime_compose.render.render_compose"
)
COMPOSE_SUITE_IS_DAEMON_RUNNING = (
    "iac_validator.suites.test_runtime_compose.ComposeProjectHelper.is_daemon_running"
)
COMPOSE_SUITE_ENVIRONMENT = (
    "iac_validator.suites.test_runtime_compose.runtime_checks.ComposeEnvironment"
)
COMPOSE_SUITE_CHECK_SERVICE = (
    "iac_validator.suites.test_runtime_compose.runtime_checks.check_service"
)
COMPOSE_SUITE_CHECK_CONNECTION = (
    "iac_validator.suites.test_runtime_compose.runtime_checks.check_connection"
)

# Paths from kind_runtime module
KIND_DOCKER_IMAGE_EXISTS = "iac_validator.kind_runtime.DockerImageHelper.exists"
KIND_DOCKER_IMAGE_TAG = "iac_validator.kind_runtime.DockerImageHelper.tag"
KIND_DOCKER_IMAGE_BUILD = "iac_validator.kind_runtime.DockerImageHelper.build"
KIND_DOCKER_IMAGE_GET_PLATFORM = (
    "iac_validator.kind_runtime.DockerImageHelper.get_platform"
)
KIND_DOCKER_IMAGE_SAVE = "iac_validator.kind_runtime.DockerImageHelper.save"
KIND_CREATE_CLUSTER = "iac_validator.kind_runtime.KindHelper.create_cluster"
KIND_DELETE_CLUSTER = "iac_validator.kind_runtime.KindHelper.delete_cluster"
KIND_LOAD_IMAGE_ARCHIVE = "iac_validator.kind_runtime.KindHelper.load_image_archive"
KIND_KUBECTL_APPLY = "iac_validator.kind_runtime.KubectlHelper.apply"
KIND_KUBECTL_WAIT_FOR_WORKLOAD = (
    "iac_validator.kind_runtime.KubectlHelper.wait_for_workload"
)
KIND_KUBECTL_GET_JSON = "iac_validator.kind_runtime.KubectlHelper.get_json"
KIND_KUBECTL_DEBUG = "iac_validator.kind_runtime.KubectlHelper.debug"
KIND_KUBECTL_LOGS = "iac_validator.kind_runtime.KubectlHelper.logs"
KIND_TIME_SLEEP = "iac_validator.kind_runtime.time.sleep"
KIND_TIME_MONOTONIC = "iac_validator.kind_runtime.time.monotonic"
KIND_PATH_UNLINK = "iac_validator.kind_runtime.Path.unlink"

# Paths from suites.test_runtime_k8s module
K8S_SUITE_REQUIRE_TOOL = "iac_validator.suites.test_runtime_k8s.require_tool"
K8S_SUITE_IS_DAEMON_RUNNING = (
    "iac_validator.suites.test_runtime_k8s.ComposeProjectHelper.is_daemon_running"
)
K8S_SUITE_RENDER_DOCUMENTS = (
    "iac_validator.suites.test_runtime_k8s.render.render_kubernetes_documents"
)
K8S_SUITE_ENVIRONMENT = (
    "iac_validator.suites.test_runtime_k8s.kind_runtime.KindEnvironment"
)
K8S_SUITE_CHECK_WORKLOADS = (
    "iac_validator.suites.test_runtime_k8s.kind_runtime.check_workloads"
)
K8S_SUITE_CHECK_SERVICE_ENDPOINTS = (
    "iac_validator.suites.test_runtime_k8s.kind_runtime.check_service_endpoints"
)
K8S_SUITE_CHECK_SERVICE = (
    "iac_validator.suites.test_runtime_k8s.kind_runtime.check_service"
)
K8S_SUITE_CHECK_CONNECTION = (
    "iac_validator.suites.test_runtime_k8s.kind_runtime.check_connection"
)

# Paths from static_checks module
STATIC_HADOLINT_LINT = "iac_validator.static_checks.HadolintHelper.lint"
STATIC_KUBECONFORM_VALIDATE = "iac_validator.static_checks.KubeconformHelper.validate"
STATIC_RENDER_PACKAGED_SOURCE = (
    "iac_validator.static_checks.render.render_packaged_source"
)
STATIC_VALIDATE_COMPOSE = "iac_validator.static_checks.DockerHelper.validate_compose"
STATIC_PATH_MKDIR = "iac_validator.static_checks.Path.mkdir"

# Paths from suites.test_static module
STATIC_SUITE_RUN_HADOLINT = (
    "iac_validator.suites.test_static.static_checks.run_hadolint"
)
STATIC_SUITE_RUN_KUBECONFORM = (
    "iac_validator.suites.test_static.static_checks.run_kubeconform"
)
STATIC_SUITE_RUN_COMPOSE_VALIDATION = (
    "iac_validator.suites.test_static.static_checks.run_compose_validation"
)
STATIC_SUITE_REQUIRE_TOOL = "iac_validator.suites.test_static.require_tool"

TEST_COMMIT = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture
def target_config_data():
    return {
        "name": "test-project",
        "repo": "https://test-git.example.com/test-group/test-project",
        "commit": TEST_COMMIT,
        "dockerfiles": ["test-app/Dockerfile"],
        "compose": {"files": ["docker-compose.yml"], "profiles": ["test-profile"]},
        "kubernetes": {
            "sources": [
                {"type": "plain", "path": "k8s"},
                {"type": "kustomize", "path": "kustomize"},
                {
                    "type": "helm",
                    "path": "charts/test-chart",
                    "values": ["values-test.yaml"],
                    "release_name": "test-release",
                    "namespace": "test-namespace",
                },
            ]
        },
        "structural": {"ignore": ["DF-04"]},
        "expect": {
            "services": [
                {"name": "test-app", "port": 80, "http": {"path": "/", "status": 200}},
                {"name": "test-db", "port": 5432},
            ],
            "connections": [{"from": "test-app", "to": "test-db", "port": 5432}],
        },
    }


@pytest.fixture
def target_config(target_config_data):
    return TargetConfig.from_dict(target_config_data)
