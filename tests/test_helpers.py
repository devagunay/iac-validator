import subprocess
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from iac_validator.helpers import (
    ComposeProjectHelper,
    DockerHelper,
    DockerImageHelper,
    GitHelper,
    HadolintHelper,
    HelmHelper,
    KindHelper,
    KubeconformHelper,
    KubectlHelper,
    resolve_executable,
    run_command,
)
from tests.conftest import (
    HELPERS_RESOLVE_EXECUTABLE,
    HELPERS_RUN_COMMAND,
    HELPERS_RUN_PROCESS,
    HELPERS_SHUTIL_WHICH,
    HELPERS_SUBPROCESS_RUN,
    PATH_IS_FILE,
)


@patch(HELPERS_SHUTIL_WHICH)
@patch(PATH_IS_FILE)
def test_resolve_executable_success(mock_is_file, mock_which):
    mock_is_file.side_effect = [False, True]

    executable = resolve_executable("test-tool")

    assert executable.endswith("test-tool")
    mock_which.assert_not_called()


@patch(HELPERS_SHUTIL_WHICH)
@patch(PATH_IS_FILE)
def test_resolve_executable_success_when_tool_on_path(mock_is_file, mock_which):
    mock_is_file.return_value = False
    mock_which.return_value = "/test-bin/test-tool"

    assert resolve_executable("test-tool") == "/test-bin/test-tool"


@patch(HELPERS_SHUTIL_WHICH)
@patch(PATH_IS_FILE)
def test_resolve_executable_fail_when_tool_missing(mock_is_file, mock_which):
    mock_is_file.return_value = False
    mock_which.return_value = None

    assert resolve_executable("test-tool") == ""


@pytest.mark.parametrize(
    "return_code, allowed_return_codes, expected",
    [
        (0, (0,), ("test-output", True)),
        (1, (0, 1), ("test-output", True)),
        (2, (0,), ("", False)),
    ],
)
@patch(HELPERS_SUBPROCESS_RUN)
@patch(HELPERS_RESOLVE_EXECUTABLE)
def test_run_command(
    mock_resolve_executable, mock_run, return_code, allowed_return_codes, expected
):
    mock_resolve_executable.return_value = "/test-bin/test-tool"
    mock_run.return_value = Mock(
        returncode=return_code, stdout="test-output", stderr="test-error"
    )

    result = run_command(
        ["test-tool", "test-arg"], allowed_return_codes=allowed_return_codes
    )

    assert result == expected
    assert mock_run.call_args.args[0] == ["/test-bin/test-tool", "test-arg"]


@pytest.mark.parametrize(
    "side_effect", [OSError("test-error"), subprocess.TimeoutExpired("test-tool", 1)]
)
@patch(HELPERS_SUBPROCESS_RUN)
@patch(HELPERS_RESOLVE_EXECUTABLE)
def test_run_command_fail_when_subprocess_fails(
    mock_resolve_executable, mock_run, side_effect
):
    mock_resolve_executable.return_value = "/test-bin/test-tool"
    mock_run.side_effect = side_effect

    output, success = run_command(["test-tool"])

    assert success is False
    assert output == ""


@patch(HELPERS_SUBPROCESS_RUN)
@patch(HELPERS_RESOLVE_EXECUTABLE)
def test_run_command_fail_when_tool_missing(mock_resolve_executable, mock_run):
    mock_resolve_executable.return_value = ""

    output, success = run_command(["test-tool"])

    assert success is False
    assert output == ""
    mock_run.assert_not_called()


@pytest.mark.parametrize("result", [("", True), ("", False)])
@patch(HELPERS_RUN_COMMAND)
def test_git_helper_clone(mock_run_command, result):
    mock_run_command.return_value = result

    success = GitHelper.clone(
        "https://test-git.example.com/test-project", Path("test-dir")
    )

    assert success is result[1]
    assert mock_run_command.call_args.args[0][:3] == ["git", "clone", "--quiet"]


@patch(HELPERS_RUN_COMMAND)
def test_git_helper_checkout_success(mock_run_command):
    mock_run_command.return_value = ("", True)

    success = GitHelper.checkout(Path("test-dir"), "test-commit")

    assert success is True
    assert mock_run_command.call_args.args[0][-1] == "test-commit"


@patch(HELPERS_RUN_COMMAND)
def test_git_helper_get_head_commit_success(mock_run_command):
    mock_run_command.return_value = ("test-commit\n", True)

    commit, success = GitHelper.get_head_commit(Path("test-dir"))

    assert success is True
    assert commit == "test-commit"


@patch(HELPERS_RUN_COMMAND)
def test_docker_helper_get_compose_config_success(mock_run_command):
    mock_run_command.return_value = ('{"name": "test-project"}', True)

    data, success = DockerHelper.get_compose_config(
        [Path("test-compose.yml")], Path("test-dir"), ["test-profile"]
    )

    assert success is True
    assert data == {"name": "test-project"}
    command = mock_run_command.call_args.args[0]
    assert command[-3:] == ["config", "--format", "json"]
    assert "--profile" in command


@pytest.mark.parametrize("result", [("", False), ("test-invalid-json", True)])
@patch(HELPERS_RUN_COMMAND)
def test_docker_helper_get_compose_config_fail_when_output_invalid(
    mock_run_command, result
):
    mock_run_command.return_value = result

    data, success = DockerHelper.get_compose_config([], Path("test-dir"), [])

    assert success is False
    assert data is None


@pytest.mark.parametrize("namespace", ["test-namespace", ""])
@patch(HELPERS_RUN_COMMAND)
def test_helm_helper_template_success(mock_run_command, namespace):
    mock_run_command.return_value = ("test-manifest", True)

    output, success = HelmHelper.template(
        Path("test-chart"), "test-release", [Path("values-test.yaml")], namespace
    )

    assert success is True
    assert output == "test-manifest"
    command = mock_run_command.call_args.args[0]
    assert command[:3] == ["helm", "template", "test-release"]
    assert ("--namespace" in command) is bool(namespace)


@patch(HELPERS_RUN_COMMAND)
def test_kubectl_helper_kustomize_success(mock_run_command):
    mock_run_command.return_value = ("test-manifest", True)

    output, success = KubectlHelper.kustomize(Path("test-kustomize"))

    assert success is True
    assert output == "test-manifest"
    assert mock_run_command.call_args.args[0][:2] == ["kubectl", "kustomize"]


@pytest.mark.parametrize(
    "process, expected",
    [
        (Mock(returncode=0, stderr=""), ("", True)),
        (Mock(returncode=15, stderr="test-error\n"), ("test-error", True)),
        (Mock(returncode=15, stderr=""), ("return code 15", True)),
        (None, ("", False)),
    ],
)
@patch(HELPERS_RUN_PROCESS)
def test_docker_helper_validate_compose(mock_run_process, process, expected):
    mock_run_process.return_value = (process, process is not None)

    result = DockerHelper.validate_compose(
        [Path("test-compose.yml")], Path("test-dir"), []
    )

    assert result == expected
    assert mock_run_process.call_args.args[0][-2:] == ["config", "--quiet"]


@pytest.mark.parametrize(
    "output, expected",
    [
        ('[{"code": "DL3008"}]', [{"code": "DL3008"}]),
        ("", []),
    ],
)
@patch(HELPERS_RUN_COMMAND)
def test_hadolint_helper_lint_success(mock_run_command, output, expected):
    mock_run_command.return_value = (output, True)

    violations, success = HadolintHelper.lint("test-app/Dockerfile", Path("test-dir"))

    assert success is True
    assert violations == expected
    assert mock_run_command.call_args.args[0][-1] == "test-app/Dockerfile"
    assert mock_run_command.call_args.kwargs["cwd"] == Path("test-dir")


@pytest.mark.parametrize("result", [("", False), ("test-invalid-json", True)])
@patch(HELPERS_RUN_COMMAND)
def test_hadolint_helper_lint_fail_when_output_invalid(mock_run_command, result):
    mock_run_command.return_value = result

    violations, success = HadolintHelper.lint("test-app/Dockerfile", Path("test-dir"))

    assert success is False
    assert violations == []


@pytest.mark.parametrize(
    "stdout, expected",
    [
        ('{"resources": [{"status": "statusInvalid"}]}', [{"status": "statusInvalid"}]),
        ('{"resources": null}', []),
        ("", []),
    ],
)
@patch(HELPERS_RUN_PROCESS)
def test_kubeconform_helper_validate_success(mock_run_process, stdout, expected):
    mock_run_process.return_value = (Mock(stdout=stdout, stderr=""), True)

    resources, success = KubeconformHelper.validate(
        [], ["-strict"], Path("test-dir"), "test-manifest"
    )

    assert success is True
    assert resources == expected
    assert mock_run_process.call_args.args[0] == [
        "kubeconform",
        "-output",
        "json",
        "-strict",
    ]
    assert mock_run_process.call_args.kwargs["input_text"] == "test-manifest"


@pytest.mark.parametrize(
    "result",
    [(None, False), (Mock(stdout="test-invalid-json", stderr="test-error"), True)],
)
@patch(HELPERS_RUN_PROCESS)
def test_kubeconform_helper_validate_fail_when_output_invalid(mock_run_process, result):
    mock_run_process.return_value = result

    resources, success = KubeconformHelper.validate(["k8s"], [], Path("test-dir"))

    assert success is False
    assert resources == []


@pytest.mark.parametrize("result", [("29.0.0", True), ("", False)])
@patch(HELPERS_RUN_COMMAND)
def test_compose_project_helper_is_daemon_running(mock_run_command, result):
    mock_run_command.return_value = result

    assert ComposeProjectHelper.is_daemon_running() is result[1]


@pytest.mark.parametrize("result", [("", True), ("", False)])
@patch(HELPERS_RUN_COMMAND)
def test_compose_project_helper_up(mock_run_command, result):
    mock_run_command.return_value = result

    success = ComposeProjectHelper.up(
        [Path("test-compose.yml")], Path("test-dir"), [], "test-project", 60
    )

    assert success is result[1]
    command = mock_run_command.call_args.args[0]
    assert command[command.index("--project-name") + 1] == "test-project"
    assert command[-6:] == [
        "up",
        "--detach",
        "--build",
        "--wait",
        "--wait-timeout",
        "60",
    ]


@patch(HELPERS_RUN_COMMAND)
def test_compose_project_helper_down_success(mock_run_command):
    mock_run_command.return_value = ("", True)

    success = ComposeProjectHelper.down([], Path("test-dir"), [], "test-project")

    assert success is True
    assert mock_run_command.call_args.args[0][-3:] == [
        "down",
        "--volumes",
        "--remove-orphans",
    ]


@pytest.mark.parametrize(
    "output",
    [
        '{"Service": "test-app"}\n{"Service": "test-db"}\n',
        '[{"Service": "test-app"}, {"Service": "test-db"}]',
    ],
)
@patch(HELPERS_RUN_COMMAND)
def test_compose_project_helper_get_containers_success(mock_run_command, output):
    mock_run_command.return_value = (output, True)

    containers, success = ComposeProjectHelper.get_containers(
        [], Path("test-dir"), [], "test-project"
    )

    assert success is True
    assert [container["Service"] for container in containers] == ["test-app", "test-db"]


@pytest.mark.parametrize("result", [("", False), ("test-invalid-json", True)])
@patch(HELPERS_RUN_COMMAND)
def test_compose_project_helper_get_containers_fail(mock_run_command, result):
    mock_run_command.return_value = result

    containers, success = ComposeProjectHelper.get_containers(
        [], Path("test-dir"), [], "test-project"
    )

    assert success is False
    assert containers == []


@patch(HELPERS_RUN_PROCESS)
def test_compose_project_helper_run_probe_success(mock_run_process):
    mock_run_process.return_value = (Mock(returncode=0), True)

    _, success = ComposeProjectHelper.run_probe(
        "test-id", "test-probe:1.0", ["nc", "-z", "test-db", "5432"]
    )

    assert success is True
    assert mock_run_process.call_args.args[0] == [
        "docker",
        "run",
        "--rm",
        "--network",
        "container:test-id",
        "test-probe:1.0",
        "nc",
        "-z",
        "test-db",
        "5432",
    ]


@pytest.mark.parametrize(
    "result, expected",
    [
        ((Mock(returncode=0), True), True),
        ((Mock(returncode=1), True), False),
        ((None, False), False),
    ],
)
@patch(HELPERS_RUN_PROCESS)
def test_docker_image_helper_exists(mock_run_process, result, expected):
    mock_run_process.return_value = result

    assert DockerImageHelper.exists("test-image:1.0") is expected
    assert mock_run_process.call_args.args[0] == [
        "docker",
        "image",
        "inspect",
        "test-image:1.0",
    ]


@patch(HELPERS_RUN_COMMAND)
def test_docker_image_helper_tag_success(mock_run_command):
    mock_run_command.return_value = ("", True)

    assert DockerImageHelper.tag("test-image:1.0", "test-alias:1.0") is True
    assert mock_run_command.call_args.args[0] == [
        "docker",
        "tag",
        "test-image:1.0",
        "test-alias:1.0",
    ]


@pytest.mark.parametrize(
    "dockerfile, expected_file_args",
    [
        (None, []),
        (Path("test-dir/Dockerfile"), ["--file", str(Path("test-dir/Dockerfile"))]),
    ],
)
@pytest.mark.parametrize("result", [("", True), ("", False)])
@patch(HELPERS_RUN_COMMAND)
def test_docker_image_helper_build(
    mock_run_command, result, dockerfile, expected_file_args
):
    mock_run_command.return_value = result

    success = DockerImageHelper.build("test-image:1.0", Path("test-dir"), dockerfile)

    assert success is result[1]
    assert mock_run_command.call_args.args[0] == [
        "docker",
        "build",
        "--tag",
        "test-image:1.0",
        *expected_file_args,
        "test-dir",
    ]


@pytest.mark.parametrize(
    "output, expected",
    [
        ("linux/x86_64\n", "linux/amd64"),
        ("linux/aarch64", "linux/arm64"),
        ("linux/s390x", "linux/s390x"),
    ],
)
@patch(HELPERS_RUN_COMMAND)
def test_docker_image_helper_get_platform_success(mock_run_command, output, expected):
    mock_run_command.return_value = (output, True)

    assert DockerImageHelper.get_platform() == (expected, True)


@patch(HELPERS_RUN_COMMAND)
def test_docker_image_helper_get_platform_fail(mock_run_command):
    mock_run_command.return_value = ("", False)

    assert DockerImageHelper.get_platform() == ("", False)


@patch(HELPERS_RUN_COMMAND)
def test_docker_image_helper_save_success(mock_run_command):
    mock_run_command.return_value = ("", True)

    success = DockerImageHelper.save(
        ["test-a:1.0", "test-b:1.0"], Path("test.tar"), "linux/amd64"
    )

    assert success is True
    assert mock_run_command.call_args.args[0] == [
        "docker",
        "save",
        "--platform",
        "linux/amd64",
        "--output",
        "test.tar",
        "test-a:1.0",
        "test-b:1.0",
    ]


@pytest.mark.parametrize("result", [("", True), ("", False)])
@patch(HELPERS_RUN_COMMAND)
def test_kind_helper_create_cluster(mock_run_command, result):
    mock_run_command.return_value = result

    success = KindHelper.create_cluster(
        "test-cluster", "test-node:1.0", Path("test.kubeconfig"), 60
    )

    assert success is result[1]
    assert mock_run_command.call_args.args[0] == [
        "kind",
        "create",
        "cluster",
        "--name",
        "test-cluster",
        "--image",
        "test-node:1.0",
        "--kubeconfig",
        "test.kubeconfig",
        "--wait",
        "60s",
    ]


@patch(HELPERS_RUN_COMMAND)
def test_kind_helper_delete_cluster_success(mock_run_command):
    mock_run_command.return_value = ("", True)

    assert KindHelper.delete_cluster("test-cluster", Path("test.kubeconfig")) is True
    assert mock_run_command.call_args.args[0][:5] == [
        "kind",
        "delete",
        "cluster",
        "--name",
        "test-cluster",
    ]


@patch(HELPERS_RUN_COMMAND)
def test_kind_helper_load_image_archive_success(mock_run_command):
    mock_run_command.return_value = ("", True)

    assert KindHelper.load_image_archive("test-cluster", Path("test.tar")) is True
    assert mock_run_command.call_args.args[0] == [
        "kind",
        "load",
        "image-archive",
        "--name",
        "test-cluster",
        "test.tar",
    ]


@patch(HELPERS_RUN_COMMAND)
def test_kubectl_helper_apply_success(mock_run_command):
    mock_run_command.return_value = ("", True)

    assert KubectlHelper.apply(Path("test.kubeconfig"), "kind: Pod") is True
    assert mock_run_command.call_args.args[0][-3:] == ["apply", "--filename", "-"]
    assert mock_run_command.call_args.kwargs["input_text"] == "kind: Pod"


@pytest.mark.parametrize(
    "kind, expected_command",
    [
        ("Deployment", ["rollout", "status", "deployment/test-app", "--timeout=60s"]),
        ("Job", ["wait", "--for=condition=complete", "job/test-app", "--timeout=60s"]),
        ("Pod", ["wait", "--for=condition=Ready", "pod/test-app", "--timeout=60s"]),
    ],
)
@pytest.mark.parametrize(
    "process, expected",
    [
        (
            Mock(returncode=0, stdout="rolled out\n", stderr=""),
            ("rolled out", True, True),
        ),
        (
            Mock(returncode=1, stdout="", stderr="waiting\ntimed out\n"),
            ("timed out", False, True),
        ),
        (Mock(returncode=1, stdout="", stderr=""), ("", False, True)),
    ],
)
@patch(HELPERS_RUN_PROCESS)
def test_kubectl_helper_wait_for_workload_success(
    mock_run_process, process, expected, kind, expected_command
):
    mock_run_process.return_value = (process, True)

    result = KubectlHelper.wait_for_workload(
        Path("test.kubeconfig"), kind, "test-app", "test-namespace", 60
    )

    assert result == expected
    command = mock_run_process.call_args.args[0]
    assert command[3:5] == ["--namespace", "test-namespace"]
    assert command[5:] == expected_command


@patch(HELPERS_RUN_PROCESS)
def test_kubectl_helper_wait_for_workload_fail(mock_run_process):
    mock_run_process.return_value = (None, False)

    result = KubectlHelper.wait_for_workload(
        Path("test.kubeconfig"), "Deployment", "test-app", "default", 60
    )

    assert result == ("", False, False)


@patch(HELPERS_RUN_COMMAND)
def test_kubectl_helper_get_json_success(mock_run_command):
    mock_run_command.return_value = ('{"items": []}', True)

    data, success = KubectlHelper.get_json(Path("test.kubeconfig"), ["pods"])

    assert (data, success) == ({"items": []}, True)
    assert mock_run_command.call_args.args[0][3:] == ["get", "pods", "--output", "json"]


@pytest.mark.parametrize("result", [("", False), ("test-invalid-json", True)])
@patch(HELPERS_RUN_COMMAND)
def test_kubectl_helper_get_json_fail(mock_run_command, result):
    mock_run_command.return_value = result

    assert KubectlHelper.get_json(Path("test.kubeconfig"), ["pods"]) == (None, False)


@patch(HELPERS_RUN_COMMAND)
def test_kubectl_helper_debug_success(mock_run_command):
    mock_run_command.return_value = ("", True)

    success = KubectlHelper.debug(
        Path("test.kubeconfig"),
        ("test-namespace", "test-pod"),
        ("test-probe-0", "test-probe:1.0"),
        ["nc", "-z", "test-db", "5432"],
    )

    assert success is True
    command = mock_run_command.call_args.args[0]
    assert command[3:7] == ["--namespace", "test-namespace", "debug", "test-pod"]
    assert command[command.index("--image") + 1] == "test-probe:1.0"
    assert command[command.index("--container") + 1] == "test-probe-0"
    assert command[-5:] == ["--", "nc", "-z", "test-db", "5432"]


@patch(HELPERS_RUN_COMMAND)
def test_kubectl_helper_logs_success(mock_run_command):
    mock_run_command.return_value = ("test-output", True)

    result = KubectlHelper.logs(
        Path("test.kubeconfig"), ("test-namespace", "test-pod"), "test-probe-0"
    )

    assert result == ("test-output", True)
    assert mock_run_command.call_args.args[0][3:] == [
        "--namespace",
        "test-namespace",
        "logs",
        "test-pod",
        "--container",
        "test-probe-0",
    ]
