from pathlib import Path
from unittest.mock import patch

import pytest

from iac_validator import kind_runtime
from iac_validator.config import (
    ConnectionExpectation,
    ImageBuild,
    KubernetesRuntimeSettings,
    RuntimeSettings,
    ServiceExpectation,
)
from iac_validator.kubernetes import ManifestDocument, parse_manifests
from tests.conftest import (
    KIND_CREATE_CLUSTER,
    KIND_DELETE_CLUSTER,
    KIND_DOCKER_IMAGE_BUILD,
    KIND_DOCKER_IMAGE_EXISTS,
    KIND_DOCKER_IMAGE_GET_PLATFORM,
    KIND_DOCKER_IMAGE_SAVE,
    KIND_DOCKER_IMAGE_TAG,
    KIND_KUBECTL_APPLY,
    KIND_KUBECTL_DEBUG,
    KIND_KUBECTL_GET_JSON,
    KIND_KUBECTL_LOGS,
    KIND_KUBECTL_WAIT_FOR_WORKLOAD,
    KIND_LOAD_IMAGE_ARCHIVE,
    KIND_PATH_UNLINK,
    KIND_TIME_MONOTONIC,
    KIND_TIME_SLEEP,
    TEST_COMMIT,
)

TEST_DIGEST = "sha256:" + "a" * 64
TEST_PROBE_IMAGE = f"test-probe:1.0@{TEST_DIGEST}"
TEST_PROBE_ALIAS = "iacval-local/test-probe:1.0-aaaaaaaaaaaa"
TEST_RUNTIME = RuntimeSettings(
    wait_timeout_in_sec=60,
    probe_image=TEST_PROBE_IMAGE,
    kubernetes=KubernetesRuntimeSettings(
        node_image="test-node:1.0",
        builds=(ImageBuild(image="test-group/test-app", context="test-app"),),
    ),
)


def _deployment(name, image, labels=None, ports=None, init_image=""):
    container = {"name": name, "image": image, "ports": ports or []}
    spec = {"containers": [container]}
    if init_image:
        spec["initContainers"] = [{"name": "init", "image": init_image}]
    return ManifestDocument(
        source=f"k8s/{name}.yaml",
        content={
            "kind": "Deployment",
            "metadata": {"name": name},
            "spec": {
                "template": {
                    "metadata": {"labels": labels or {"app": name}},
                    "spec": spec,
                }
            },
        },
    )


def _service(name, ports, selector=None, namespace=None):
    metadata = {"name": name}
    if namespace:
        metadata["namespace"] = namespace
    return ManifestDocument(
        source=f"k8s/{name}-service.yaml",
        content={
            "kind": "Service",
            "metadata": metadata,
            "spec": {"selector": selector, "ports": ports},
        },
    )


TEST_DOCUMENTS = [
    _deployment(
        "test-app",
        "test-group/test-app",
        ports=[{"containerPort": 80, "name": "http"}],
        init_image="test-init:1.0",
    ),
    _deployment("test-db", "test-db:17"),
    _deployment("test-worker", "test-group/test-app", labels={"app": "test-worker"}),
    _service("test-app", [{"port": 8080, "targetPort": "http"}], {"app": "test-app"}),
    _service("test-db", [{"port": 5432}], {"app": "test-db"}),
    _service("test-external", [{"port": 443}]),
]
TEST_MODEL = parse_manifests(TEST_DOCUMENTS)


@pytest.fixture(name="environment")
def fixture_environment(tmp_path):
    return kind_runtime.KindEnvironment("iacval-test", tmp_path, TEST_RUNTIME)


def _pod(name, phase="Running", statuses=None, ephemeral=None):
    return {
        "metadata": {"name": name},
        "status": {
            "phase": phase,
            "containerStatuses": statuses or [],
            "ephemeralContainerStatuses": ephemeral or [],
        },
    }


def test_cluster_name_success():
    first = kind_runtime.cluster_name("test-project-with-a-very-long-target-name")
    second = kind_runtime.cluster_name("test-project")

    assert first.startswith("iacval-test-project-with-a-very-")
    assert len(first) == len("iacval-") + 25 + 7
    assert second.startswith("iacval-test-project-")
    assert first[-6:] != second[-6:]


@pytest.mark.parametrize(
    "reference, expected",
    [
        ("test-db:17", "test-db:17"),
        (TEST_PROBE_IMAGE, TEST_PROBE_ALIAS),
        (
            f"registry.example/team/test-app@{TEST_DIGEST}",
            "iacval-local/test-app:aaaaaaaaaaaa",
        ),
    ],
)
def test_local_reference_success(reference, expected):
    assert kind_runtime.local_reference(reference) == expected


def test_build_tag_success(target_config):
    tag = kind_runtime.build_tag(
        target_config, ImageBuild(image="test-group/test-app", context="test-app")
    )

    assert tag == f"iacval/test-project-test-app:{TEST_COMMIT[:12]}"


def test_collect_images_success():
    assert kind_runtime.collect_images(TEST_DOCUMENTS) == [
        "test-db:17",
        "test-group/test-app",
        "test-init:1.0",
    ]


def test_rewrite_images_success():
    documents = kind_runtime.rewrite_images(
        TEST_DOCUMENTS, {"test-group/test-app": "iacval/test-app:1"}
    )

    container = documents[0].content["spec"]["template"]["spec"]["containers"][0]
    assert container["image"] == "iacval/test-app:1"
    assert container["imagePullPolicy"] == "IfNotPresent"
    assert "imagePullPolicy" not in str(documents[1].content)
    assert documents[3] == TEST_DOCUMENTS[3]
    assert "imagePullPolicy" not in str(TEST_DOCUMENTS[0].content)


def test_namespace_documents_success():
    documents = [
        _service("test-a", [], namespace="test-namespace"),
        _service("test-b", [], namespace="test-defined"),
        _service("test-c", [], namespace="default"),
        ManifestDocument(
            source="ns.yaml",
            content={"kind": "Namespace", "metadata": {"name": "test-defined"}},
        ),
    ]

    assert kind_runtime.namespace_documents(documents) == [
        {
            "apiVersion": "v1",
            "kind": "Namespace",
            "metadata": {"name": "test-namespace"},
        }
    ]


def test_probe_pod_success():
    pod = kind_runtime.probe_pod("test-probe:1.0")

    assert pod["metadata"] == {"name": "iacval-probe", "namespace": "default"}
    assert pod["spec"]["containers"][0]["image"] == "test-probe:1.0"


@pytest.mark.parametrize(
    "statuses, expected",
    [
        ([{"name": "test-probe-0", "state": {"terminated": {"exitCode": 1}}}], 1),
        ([{"name": "test-probe-0", "state": {"running": {}}}], None),
        ([{"name": "test-probe-1", "state": {"terminated": {"exitCode": 0}}}], None),
        ([], None),
    ],
)
def test_ephemeral_exit_code(statuses, expected):
    pod = _pod("test-pod", ephemeral=statuses)

    assert kind_runtime.ephemeral_exit_code(pod, "test-probe-0") == expected


def test_pod_problems_success():
    pods = [
        _pod(
            "test-pod",
            statuses=[
                {"name": "app", "state": {"waiting": {"reason": "ImagePullBackOff"}}},
                {
                    "name": "ok",
                    "state": {"terminated": {"exitCode": 0, "reason": "Done"}},
                },
                {
                    "name": "bad",
                    "state": {"terminated": {"exitCode": 2, "reason": "Error"}},
                },
                {"name": "run", "state": {"running": {}}},
            ],
        )
    ]

    assert kind_runtime.pod_problems(pods) == [
        "test-pod/app: ImagePullBackOff",
        "test-pod/bad: Error",
    ]


def test_environment_paths_success(environment, tmp_path):
    assert environment.kubeconfig == tmp_path / "iacval-test.kubeconfig"
    assert environment.archive == tmp_path / "iacval-test-images.tar"


@patch(KIND_CREATE_CLUSTER)
def test_environment_create_success(mock_create_cluster, tmp_path):
    environment = kind_runtime.KindEnvironment(
        "iacval-test", tmp_path / "work", TEST_RUNTIME
    )
    mock_create_cluster.return_value = True

    assert environment.create() is True
    assert (tmp_path / "work").is_dir()
    mock_create_cluster.assert_called_once_with(
        "iacval-test", "test-node:1.0", environment.kubeconfig, 60
    )


@patch(KIND_DELETE_CLUSTER)
def test_environment_delete_success(mock_delete_cluster, environment):
    mock_delete_cluster.return_value = True
    environment.kubeconfig.write_text("test", encoding="utf-8")

    assert environment.delete() is True
    assert not environment.kubeconfig.exists()


@patch(KIND_PATH_UNLINK)
@patch(KIND_DELETE_CLUSTER)
def test_environment_delete_fail_when_kubeconfig_not_removed(
    mock_delete_cluster, mock_unlink, environment
):
    mock_delete_cluster.return_value = True
    mock_unlink.side_effect = OSError("test-error")

    assert environment.delete() is False


@pytest.mark.parametrize(
    "dockerfile, expected_dockerfile",
    [("", None), ("test-app/Dockerfile.k8s", "test-app/Dockerfile.k8s")],
)
@patch(KIND_DOCKER_IMAGE_BUILD)
def test_environment_build_images_success(
    mock_build, dockerfile, expected_dockerfile, target_config, tmp_path
):
    runtime = RuntimeSettings(
        kubernetes=KubernetesRuntimeSettings(
            builds=(ImageBuild("test-group/test-app", "test-app", dockerfile),)
        )
    )
    environment = kind_runtime.KindEnvironment("iacval-test", tmp_path, runtime)
    mock_build.return_value = True

    replacements, success = environment.build_images(target_config, Path("repo"))

    assert success is True
    tag = f"iacval/test-project-test-app:{TEST_COMMIT[:12]}"
    assert replacements == {"test-group/test-app": tag}
    expected_path = Path("repo") / expected_dockerfile if expected_dockerfile else None
    mock_build.assert_called_once_with(tag, Path("repo") / "test-app", expected_path)


@patch(KIND_DOCKER_IMAGE_BUILD)
def test_environment_build_images_fail(mock_build, environment, target_config):
    mock_build.return_value = False

    assert environment.build_images(target_config, Path("repo")) == ({}, False)


@patch(KIND_LOAD_IMAGE_ARCHIVE)
@patch(KIND_DOCKER_IMAGE_SAVE)
@patch(KIND_DOCKER_IMAGE_GET_PLATFORM)
@patch(KIND_DOCKER_IMAGE_TAG)
@patch(KIND_DOCKER_IMAGE_EXISTS)
def test_environment_load_images_success(
    mock_exists, mock_tag, mock_get_platform, mock_save, mock_load, environment
):
    mock_exists.side_effect = lambda image: image != "test-remote:1.0"
    mock_tag.return_value = True
    mock_get_platform.return_value = ("linux/amd64", True)
    mock_save.return_value = True
    mock_load.return_value = True

    replacements, success = environment.load_images(
        ["test-db:17", "test-remote:1.0", TEST_PROBE_IMAGE]
    )

    assert success is True
    assert replacements == {
        "test-db:17": "test-db:17",
        TEST_PROBE_IMAGE: TEST_PROBE_ALIAS,
    }
    mock_tag.assert_called_once_with(TEST_PROBE_IMAGE, TEST_PROBE_ALIAS)
    mock_save.assert_called_once_with(
        [TEST_PROBE_ALIAS, "test-db:17"], environment.archive, "linux/amd64"
    )
    mock_load.assert_called_once_with("iacval-test", environment.archive)


@patch(KIND_DOCKER_IMAGE_SAVE)
@patch(KIND_DOCKER_IMAGE_EXISTS)
def test_environment_load_images_success_when_nothing_local(
    mock_exists, mock_save, environment
):
    mock_exists.return_value = False

    assert environment.load_images(["test-remote:1.0"]) == ({}, True)
    mock_save.assert_not_called()


@patch(KIND_DOCKER_IMAGE_TAG)
@patch(KIND_DOCKER_IMAGE_EXISTS)
def test_environment_load_images_fail_when_tag_fails(
    mock_exists, mock_tag, environment
):
    mock_exists.return_value = True
    mock_tag.return_value = False

    assert environment.load_images([TEST_PROBE_IMAGE]) == ({}, False)


@patch(KIND_LOAD_IMAGE_ARCHIVE)
@patch(KIND_DOCKER_IMAGE_SAVE)
@patch(KIND_DOCKER_IMAGE_GET_PLATFORM)
@patch(KIND_DOCKER_IMAGE_EXISTS)
def test_environment_load_images_fail_when_save_fails(
    mock_exists, mock_get_platform, mock_save, mock_load, environment
):
    mock_exists.return_value = True
    mock_get_platform.return_value = ("linux/amd64", True)
    mock_save.return_value = False

    _, success = environment.load_images(["test-db:17"])

    assert success is False
    mock_load.assert_not_called()


def _patch_deploy(build=True, load=True, apply=True, wait=("", True, True)):
    """Patch the steps of KindEnvironment.deploy."""
    return (
        patch.object(
            kind_runtime.KindEnvironment,
            "build_images",
            return_value=({"test-group/test-app": "iacval/test-app:1"}, build),
        ),
        patch.object(
            kind_runtime.KindEnvironment,
            "load_images",
            return_value=({TEST_PROBE_IMAGE: TEST_PROBE_ALIAS}, load),
        ),
        patch(KIND_KUBECTL_APPLY, return_value=apply),
        patch(KIND_KUBECTL_WAIT_FOR_WORKLOAD, return_value=wait),
    )


def test_environment_deploy_success(environment, target_config):
    build, load, apply, wait = _patch_deploy()
    documents = [_service("test-x", [], namespace="test-namespace"), TEST_DOCUMENTS[0]]
    with build, load as mock_load, apply as mock_apply, wait as mock_wait:
        deployed, success = environment.deploy(documents, target_config, Path("repo"))

    assert success is True
    assert environment.probe_image == TEST_PROBE_ALIAS
    container = deployed[1].content["spec"]["template"]["spec"]["containers"][0]
    assert container["image"] == "iacval/test-app:1"
    assert mock_load.call_args.args[0] == [
        "iacval/test-app:1",
        "test-init:1.0",
        TEST_PROBE_IMAGE,
    ]
    manifest_text = mock_apply.call_args.args[1]
    assert manifest_text.index("kind: Namespace") < manifest_text.index("test-x")
    assert f"image: {TEST_PROBE_ALIAS}" in manifest_text
    assert mock_wait.call_args.args[1:4] == ("Pod", "iacval-probe", "default")


@pytest.mark.parametrize(
    "steps",
    [
        {"build": False},
        {"load": False},
        {"apply": False},
        {"wait": ("timed out", False, True)},
        {"wait": ("", False, False)},
    ],
)
def test_environment_deploy_fail(environment, target_config, steps):
    build, load, apply, wait = _patch_deploy(**steps)
    with build, load, apply, wait:
        assert environment.deploy(TEST_DOCUMENTS, target_config, Path("repo")) == (
            [],
            False,
        )


@patch(KIND_KUBECTL_GET_JSON)
def test_environment_get_pods_success(mock_get_json, environment):
    mock_get_json.return_value = ({"items": [_pod("test-pod")]}, True)

    pods, success = environment.get_pods(TEST_MODEL.workloads[0])

    assert success is True
    assert pods == [_pod("test-pod")]
    assert mock_get_json.call_args.args[1] == [
        "pods",
        "--namespace",
        "default",
        "--selector",
        "app=test-app",
    ]


@patch(KIND_KUBECTL_GET_JSON)
def test_environment_get_pods_fail(mock_get_json, environment):
    mock_get_json.return_value = (None, False)

    assert environment.get_pods(TEST_MODEL.workloads[0]) == ([], False)


@patch(KIND_TIME_SLEEP)
@patch(KIND_KUBECTL_LOGS)
@patch(KIND_KUBECTL_GET_JSON)
@patch(KIND_KUBECTL_DEBUG)
def test_environment_run_probe_success(
    mock_debug, mock_get_json, mock_logs, mock_sleep, environment
):
    environment.probe_image = TEST_PROBE_ALIAS
    mock_debug.return_value = True
    finished = {"name": "iacval-probe-0", "state": {"terminated": {"exitCode": 1}}}
    mock_get_json.side_effect = [
        (_pod("test-pod"), True),
        (_pod("test-pod", ephemeral=[finished]), True),
    ]
    mock_logs.return_value = ("test-output", True)

    result = environment.run_probe(("default", "test-pod"), ["nc"])

    assert result == ("test-output", 1, True)
    mock_debug.assert_called_once_with(
        environment.kubeconfig,
        ("default", "test-pod"),
        ("iacval-probe-0", TEST_PROBE_ALIAS),
        ["nc"],
    )
    mock_sleep.assert_called_once()


@patch(KIND_KUBECTL_DEBUG)
def test_environment_run_probe_fail_when_debug_fails(mock_debug, environment):
    mock_debug.return_value = False

    assert environment.run_probe(("default", "test-pod"), ["nc"]) == ("", None, False)


@patch(KIND_KUBECTL_GET_JSON)
@patch(KIND_KUBECTL_DEBUG)
def test_environment_run_probe_fail_when_pod_not_read(
    mock_debug, mock_get_json, environment
):
    mock_debug.return_value = True
    mock_get_json.return_value = (None, False)

    assert environment.run_probe(("default", "test-pod"), ["nc"]) == ("", None, False)


@patch(KIND_TIME_MONOTONIC)
@patch(KIND_TIME_SLEEP)
@patch(KIND_KUBECTL_GET_JSON)
@patch(KIND_KUBECTL_DEBUG)
def test_environment_run_probe_fail_when_probe_does_not_finish(
    mock_debug, mock_get_json, mock_sleep, mock_monotonic, environment
):
    mock_debug.return_value = True
    mock_get_json.return_value = (_pod("test-pod"), True)
    mock_monotonic.side_effect = [0, 1, 61]

    assert environment.run_probe(("default", "test-pod"), ["nc"]) == ("", None, False)
    mock_sleep.assert_called_once()


@patch(KIND_KUBECTL_WAIT_FOR_WORKLOAD)
def test_check_workloads_success(mock_wait, environment):
    mock_wait.return_value = ("rolled out", True, True)
    model = parse_manifests(
        [
            TEST_DOCUMENTS[0],
            ManifestDocument(
                source="pod.yaml",
                content={"kind": "Pod", "metadata": {"name": "test-pod"}, "spec": {}},
            ),
        ]
    )

    assert kind_runtime.check_workloads(environment, model) == ([], True)
    mock_wait.assert_called_once_with(
        environment.kubeconfig, "Deployment", "test-app", "default", 60
    )


@pytest.mark.parametrize(
    "pods, expected_suffix",
    [
        (
            (
                [
                    _pod(
                        "test-pod",
                        statuses=[
                            {
                                "name": "app",
                                "state": {"waiting": {"reason": "ErrImagePull"}},
                            }
                        ],
                    )
                ],
                True,
            ),
            "timed out (test-pod/app: ErrImagePull)",
        ),
        (([], False), "timed out"),
    ],
)
@patch(KIND_KUBECTL_WAIT_FOR_WORKLOAD)
def test_check_workloads_success_when_not_ready(
    mock_wait, environment, pods, expected_suffix
):
    mock_wait.return_value = ("timed out", False, True)
    model = parse_manifests([TEST_DOCUMENTS[0]])

    with patch.object(kind_runtime.KindEnvironment, "get_pods", return_value=pods):
        findings, success = kind_runtime.check_workloads(environment, model)

    assert success is True
    assert [finding.rule_id for finding in findings] == ["RK-01"]
    assert findings[0].file == "k8s/test-app.yaml"
    assert findings[0].message == f"Deployment test-app is not ready: {expected_suffix}"


@patch(KIND_KUBECTL_WAIT_FOR_WORKLOAD)
def test_check_workloads_fail(mock_wait, environment):
    mock_wait.return_value = ("", False, False)

    assert kind_runtime.check_workloads(environment, TEST_MODEL) == ([], False)


@patch(KIND_KUBECTL_GET_JSON)
def test_check_service_endpoints_success(mock_get_json, environment):
    ready = {"items": [{"endpoints": [{"conditions": {"ready": True}}]}]}
    not_ready = {"items": [{"endpoints": [{"conditions": {"ready": False}}]}, {}]}
    mock_get_json.side_effect = [(ready, True), (not_ready, True)]

    findings, success = kind_runtime.check_service_endpoints(environment, TEST_MODEL)

    assert success is True
    assert [(finding.rule_id, finding.file) for finding in findings] == [
        ("RK-02", "k8s/test-db-service.yaml")
    ]
    assert mock_get_json.call_count == 2
    assert mock_get_json.call_args.args[1][-1] == "kubernetes.io/service-name=test-db"


@patch(KIND_KUBECTL_GET_JSON)
def test_check_service_endpoints_fail(mock_get_json, environment):
    mock_get_json.return_value = (None, False)

    assert kind_runtime.check_service_endpoints(environment, TEST_MODEL) == ([], False)


@pytest.mark.parametrize(
    "service_name, port, expected",
    [
        ("test-app", 80, 8080),
        ("test-app", 81, None),
        ("test-db", 5432, 5432),
        ("test-db", 5433, None),
    ],
)
def test_service_port(service_name, port, expected):
    service = TEST_MODEL.get_service(service_name)

    assert kind_runtime.service_port(TEST_MODEL, service, port) == expected


def test_service_port_success_when_target_port_is_digit_string():
    model = parse_manifests([_service("test-x", [{"port": 80, "targetPort": "8080"}])])

    assert kind_runtime.service_port(model, model.services[0], 8080) == 80


@pytest.mark.parametrize(
    "expectation, message",
    [
        (ServiceExpectation("test-missing", 80), "No Service is named test-missing."),
        (
            ServiceExpectation("test-app", 81),
            "Service test-app does not forward to container port 81.",
        ),
    ],
)
def test_check_service_success_when_service_not_resolved(
    environment, expectation, message
):
    findings, success = kind_runtime.check_service(environment, TEST_MODEL, expectation)

    assert success is True
    assert [(finding.rule_id, finding.message) for finding in findings] == [
        ("RK-03", message)
    ]


TEST_HTTP_OK = "  HTTP/1.1 302 Found\n  HTTP/1.1 200 OK\n"


@pytest.mark.parametrize(
    "expectation, probes, expected",
    [
        (ServiceExpectation("test-db", 5432), [("", 0, True)], ([], True)),
        (
            ServiceExpectation("test-app", 80, "/"),
            [("", 0, True), (TEST_HTTP_OK, 0, True)],
            ([], True),
        ),
        (ServiceExpectation("test-db", 5432), [("", None, False)], ([], False)),
        (
            ServiceExpectation("test-app", 80, "/"),
            [("", 0, True), ("", None, False)],
            ([], False),
        ),
    ],
)
def test_check_service(environment, expectation, probes, expected):
    with patch.object(
        kind_runtime.KindEnvironment, "run_probe", side_effect=probes
    ) as mock_run_probe:
        result = kind_runtime.check_service(environment, TEST_MODEL, expectation)

    assert result == expected
    pod, command = mock_run_probe.call_args_list[0].args
    assert pod == ("default", "iacval-probe")
    assert command[-2] == f"{expectation.name}.default.svc.cluster.local"


@pytest.mark.parametrize(
    "probes, rule_id, message",
    [
        (
            [("", 1, True)],
            "RK-03",
            "Service test-app port 8080 does not accept connections.",
        ),
        (
            [("", 0, True), ("  HTTP/1.1 500 Error\n", 1, True)],
            "RK-04",
            "GET / on Service test-app returned 500, expected 200.",
        ),
        (
            [("", 0, True), ("", 1, True)],
            "RK-04",
            "GET / on Service test-app returned no response, expected 200.",
        ),
    ],
)
def test_check_service_success_when_findings(environment, probes, rule_id, message):
    with patch.object(kind_runtime.KindEnvironment, "run_probe", side_effect=probes):
        findings, success = kind_runtime.check_service(
            environment, TEST_MODEL, ServiceExpectation("test-app", 80, "/")
        )

    assert success is True
    assert [(finding.rule_id, finding.message) for finding in findings] == [
        (rule_id, message)
    ]


@pytest.mark.parametrize(
    "name, expected",
    [
        ("test-worker", ("test-worker",)),
        ("test-db", ("test-db",)),
        ("test-missing", ()),
    ],
)
def test_source_workloads(name, expected):
    model = parse_manifests(
        [
            TEST_DOCUMENTS[1],
            TEST_DOCUMENTS[2],
            _service("test-db-alias", [], {"app": "test-db"}),
        ]
    )
    alias = "test-db-alias" if name == "test-db" else name

    workloads = kind_runtime.source_workloads(model, alias)

    assert tuple(workload.name for workload in workloads) == expected


TEST_CONNECTION = ConnectionExpectation("test-app", "test-db", 5432)


@pytest.mark.parametrize("exit_code, expected_findings", [(0, 0), (1, 1)])
def test_check_connection_success(environment, exit_code, expected_findings):
    pods = [_pod("test-pending", phase="Pending"), _pod("test-pod")]
    with (
        patch.object(
            kind_runtime.KindEnvironment, "get_pods", return_value=(pods, True)
        ),
        patch.object(
            kind_runtime.KindEnvironment,
            "run_probe",
            return_value=("", exit_code, True),
        ) as mock_run_probe,
    ):
        findings, success = kind_runtime.check_connection(
            environment, TEST_MODEL, TEST_CONNECTION
        )

    assert success is True
    assert len(findings) == expected_findings
    assert all(finding.rule_id == "RK-05" for finding in findings)
    pod, command = mock_run_probe.call_args.args
    assert pod == ("default", "test-pod")
    assert command[-2:] == ["test-db", "5432"]


@pytest.mark.parametrize(
    "expectation, pods, message",
    [
        (
            ConnectionExpectation("test-missing", "test-db", 5432),
            ([], True),
            "No workload runs the connection source test-missing.",
        ),
        (
            TEST_CONNECTION,
            ([_pod("test-pod", phase="Pending")], True),
            "Deployment test-app has no running pod.",
        ),
    ],
)
def test_check_connection_success_when_no_source(
    environment, expectation, pods, message
):
    with patch.object(kind_runtime.KindEnvironment, "get_pods", return_value=pods):
        findings, success = kind_runtime.check_connection(
            environment, TEST_MODEL, expectation
        )

    assert success is True
    assert [(finding.rule_id, finding.message) for finding in findings] == [
        ("RK-05", message)
    ]


@pytest.mark.parametrize(
    "pods, probe",
    [(([], False), ("", 0, True)), (([_pod("test-pod")], True), ("", None, False))],
)
def test_check_connection_fail(environment, pods, probe):
    with (
        patch.object(kind_runtime.KindEnvironment, "get_pods", return_value=pods),
        patch.object(kind_runtime.KindEnvironment, "run_probe", return_value=probe),
    ):
        result = kind_runtime.check_connection(environment, TEST_MODEL, TEST_CONNECTION)

    assert result == ([], False)
