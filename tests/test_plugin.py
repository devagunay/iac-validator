from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
from unittest.mock import Mock, patch

import pytest

from iac_validator import plugin
from iac_validator.compose import ComposeProject
from iac_validator.config import KubernetesSource, KubernetesSourceType
from iac_validator.kubernetes import KubernetesModel
from iac_validator.structural_checks import Finding, ModelPart, Severity
from tests.conftest import (
    PLUGIN_LOAD_DOCKERFILES,
    PLUGIN_LOAD_TARGET_CONFIG,
    PLUGIN_PREPARE_REPOSITORY,
    PLUGIN_PYTEST_MAIN,
    PLUGIN_RENDER_COMPOSE,
    PLUGIN_RENDER_KUBERNETES,
    PLUGIN_RESOLVE_EXECUTABLE,
    PLUGIN_SUITE_FILES,
    PLUGIN_WARNINGS_WARN,
)


@pytest.fixture
def pytest_config():
    options = {"iac_target": "targets/test-project.yaml", "iac_work_dir": ".work"}
    config = Mock()
    config.getoption.side_effect = options.get
    config.stash = {}
    return config


def test_pytest_addoption_success():
    parser = Mock()

    plugin.pytest_addoption(parser)

    assert parser.getgroup.return_value.addoption.call_count == 2


def test_pytest_configure_success():
    config = Mock()

    plugin.pytest_configure(config)

    assert config.addinivalue_line.call_count == 3


@patch(PLUGIN_LOAD_TARGET_CONFIG)
def test_target_config_success(mock_load_target_config, pytest_config, target_config):
    mock_load_target_config.return_value = (target_config, True)

    config = plugin.fixture_target_config.__wrapped__(pytest_config)

    assert config is target_config
    mock_load_target_config.assert_called_once_with(Path("targets/test-project.yaml"))


def test_target_config_skip_when_target_missing():
    config = Mock()
    config.getoption.return_value = ""

    with pytest.raises(pytest.skip.Exception):
        plugin.fixture_target_config.__wrapped__(config)


@patch(PLUGIN_LOAD_TARGET_CONFIG)
def test_target_config_fail_when_load_target_config_fails(
    mock_load_target_config, pytest_config
):
    mock_load_target_config.return_value = (None, False)

    with pytest.raises(pytest.fail.Exception):
        plugin.fixture_target_config.__wrapped__(pytest_config)


@patch(PLUGIN_PREPARE_REPOSITORY)
def test_repository_dir_success(mock_prepare_repository, target_config):
    mock_prepare_repository.return_value = (Path(".work/test-project"), True)

    path = plugin.fixture_repository_dir.__wrapped__(Path(".work"), target_config)

    assert path == Path(".work/test-project")
    mock_prepare_repository.assert_called_once_with(
        target_config, Path(".work"), dry_run=False
    )


@patch(PLUGIN_PREPARE_REPOSITORY)
def test_repository_dir_fail_when_prepare_repository_fails(
    mock_prepare_repository, target_config
):
    mock_prepare_repository.return_value = (None, False)

    with pytest.raises(pytest.fail.Exception):
        plugin.fixture_repository_dir.__wrapped__(Path(".work"), target_config)


@patch(PLUGIN_RENDER_KUBERNETES)
@patch(PLUGIN_RENDER_COMPOSE)
@patch(PLUGIN_RESOLVE_EXECUTABLE)
@patch(PLUGIN_LOAD_DOCKERFILES)
def test_render_target_success(
    mock_load_dockerfiles,
    mock_resolve_executable,
    mock_render_compose,
    mock_render_kubernetes,
    target_config,
):
    mock_load_dockerfiles.return_value = ([], True)
    mock_resolve_executable.return_value = "/test-bin/docker"
    mock_render_compose.return_value = (
        ComposeProject(name="test-project", services=()),
        True,
    )
    mock_render_kubernetes.return_value = (KubernetesModel(), True)

    rendered = plugin.fixture_rendered_target.__wrapped__(
        target_config, Path("test-dir")
    )

    assert rendered.failures == {}
    assert rendered.unavailable == {}
    assert rendered.model.compose_source == "docker-compose.yml"
    assert rendered.model.connection_targets == ("test-db",)
    assert rendered.model.available_parts == frozenset(
        {ModelPart.COMPOSE, ModelPart.KUBERNETES}
    )


@patch(PLUGIN_RENDER_KUBERNETES)
@patch(PLUGIN_RENDER_COMPOSE)
@patch(PLUGIN_RESOLVE_EXECUTABLE)
@patch(PLUGIN_LOAD_DOCKERFILES)
def test_render_target_success_when_parts_fail(
    mock_load_dockerfiles,
    mock_resolve_executable,
    mock_render_compose,
    mock_render_kubernetes,
    target_config,
):
    mock_load_dockerfiles.return_value = ([], False)
    mock_resolve_executable.return_value = "/test-bin/docker"
    mock_render_compose.return_value = (None, False)
    mock_render_kubernetes.return_value = (None, False)

    rendered = plugin.render_target(target_config, Path("test-dir"))

    assert set(rendered.failures) == set(ModelPart)
    assert rendered.unavailable == {}


@patch(PLUGIN_RENDER_COMPOSE)
@patch(PLUGIN_RESOLVE_EXECUTABLE)
def test_render_target_success_when_parts_unavailable(
    mock_resolve_executable, mock_render_compose, target_config
):
    mock_resolve_executable.return_value = ""

    rendered = plugin.render_target(
        replace(target_config, dockerfiles=(), kubernetes=()), Path("test-dir")
    )
    unconfigured = plugin.render_target(
        replace(target_config, compose=None), Path("test-dir")
    )

    assert set(rendered.unavailable) == set(ModelPart)
    assert "docker CLI" in rendered.unavailable[ModelPart.COMPOSE]
    assert "No Compose files" in unconfigured.unavailable[ModelPart.COMPOSE]
    mock_render_compose.assert_not_called()


@pytest.mark.parametrize("exit_code, expected", [(0, True), (1, False)])
@patch(PLUGIN_PYTEST_MAIN)
def test_run_layers(mock_pytest_main, exit_code, expected):
    mock_pytest_main.return_value = exit_code

    success = plugin.run_layers(
        Path("targets/test-project.yaml"),
        ["static", "structural"],
        Path(".work"),
        Path("reports/test-project-junit.xml"),
    )

    assert success is expected
    arguments = mock_pytest_main.call_args.args[0]
    suite_paths = [argument for argument in arguments if argument.endswith(".py")]
    assert [Path(path).name for path in suite_paths] == [
        "test_static.py",
        "test_structural.py",
    ]
    assert mock_pytest_main.call_args.kwargs["plugins"] == [plugin]


@patch(PLUGIN_PYTEST_MAIN)
@patch(PLUGIN_SUITE_FILES, MappingProxyType({}))
def test_run_layers_fail_when_no_layer_implemented(mock_pytest_main):
    success = plugin.run_layers(
        Path("targets/test-project.yaml"),
        ["runtime"],
        Path(".work"),
        Path("reports/test-project-junit.xml"),
    )

    assert success is False
    mock_pytest_main.assert_not_called()


@patch(PLUGIN_LOAD_TARGET_CONFIG)
def test_get_collection_config_success(
    mock_load_target_config, pytest_config, target_config
):
    mock_load_target_config.return_value = (target_config, True)

    first = plugin.get_collection_config(pytest_config)
    second = plugin.get_collection_config(pytest_config)

    assert first is target_config
    assert second is target_config
    mock_load_target_config.assert_called_once_with(Path("targets/test-project.yaml"))


@patch(PLUGIN_LOAD_TARGET_CONFIG)
def test_get_collection_config_success_when_target_missing(mock_load_target_config):
    config = Mock(stash={})
    config.getoption.return_value = ""

    assert plugin.get_collection_config(config) is None
    mock_load_target_config.assert_not_called()


@patch(PLUGIN_LOAD_TARGET_CONFIG)
def test_pytest_generate_tests_success(
    mock_load_target_config, pytest_config, target_config
):
    mock_load_target_config.return_value = (target_config, True)
    metafunc = Mock(
        fixturenames=["dockerfile_path", "kubernetes_source"], config=pytest_config
    )

    plugin.pytest_generate_tests(metafunc)

    dockerfile_call, source_call = metafunc.parametrize.call_args_list
    assert dockerfile_call.args == ("dockerfile_path", ["test-app/Dockerfile"])
    assert source_call.args == ("kubernetes_source", list(target_config.kubernetes))
    assert (
        source_call.kwargs["ids"](
            KubernetesSource(KubernetesSourceType.HELM, "charts/test-chart")
        )
        == "helm:charts/test-chart"
    )


@patch(PLUGIN_LOAD_TARGET_CONFIG)
def test_pytest_generate_tests_success_when_config_invalid(
    mock_load_target_config, pytest_config
):
    mock_load_target_config.return_value = (None, False)
    metafunc = Mock(
        fixturenames=["dockerfile_path", "kubernetes_source"], config=pytest_config
    )

    plugin.pytest_generate_tests(metafunc)

    assert [call.args[1] for call in metafunc.parametrize.call_args_list] == [[], []]


def test_pytest_generate_tests_success_when_no_static_fixture():
    metafunc = Mock(fixturenames=["rendered_target"])

    plugin.pytest_generate_tests(metafunc)

    metafunc.parametrize.assert_not_called()


@patch(PLUGIN_RESOLVE_EXECUTABLE)
def test_require_tool_success(mock_resolve_executable):
    mock_resolve_executable.return_value = "/test-bin/test-tool"

    plugin.require_tool("test-tool")


@patch(PLUGIN_RESOLVE_EXECUTABLE)
def test_require_tool_skip_when_tool_missing(mock_resolve_executable):
    mock_resolve_executable.return_value = ""

    with pytest.raises(pytest.skip.Exception, match="test-tool"):
        plugin.require_tool("test-tool")


@patch(PLUGIN_WARNINGS_WARN)
def test_report_findings_success_when_findings_are_warnings(mock_warn):
    record_property = Mock()

    plugin.report_findings(
        [Finding("test-rule", Severity.WARNING, "test-file", "test-warning")],
        record_property,
    )

    mock_warn.assert_called_once()
    assert record_property.call_args.args[0] == "findings"
    assert "test-warning" in record_property.call_args.args[1]


@patch(PLUGIN_WARNINGS_WARN)
def test_report_findings_fail_when_findings_are_errors(mock_warn):
    with pytest.raises(pytest.fail.Exception, match=r"\[test-rule\] error"):
        plugin.report_findings(
            [Finding("test-rule", Severity.ERROR, "test-file", "test-error")], Mock()
        )

    mock_warn.assert_not_called()


def test_work_dir_success(pytest_config):
    assert plugin.fixture_work_dir.__wrapped__(pytest_config) == Path(".work")


@patch(PLUGIN_LOAD_TARGET_CONFIG)
def test_pytest_generate_tests_success_when_runtime_fixtures(
    mock_load_target_config, pytest_config, target_config
):
    mock_load_target_config.return_value = (target_config, True)
    metafunc = Mock(
        fixturenames=["service_expectation", "connection_expectation"],
        config=pytest_config,
    )

    plugin.pytest_generate_tests(metafunc)

    service_call, connection_call = metafunc.parametrize.call_args_list
    assert service_call.kwargs["ids"](target_config.services[0]) == "test-app:80"
    assert (
        connection_call.kwargs["ids"](target_config.connections[0])
        == "test-app->test-db:5432"
    )
