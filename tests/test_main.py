from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

import pytest

from iac_validator.__main__ import EXIT_FAILURE, EXIT_SUCCESS, main
from tests.conftest import (
    MAIN_LOAD_TARGET_CONFIG,
    MAIN_PARSE_ARGS,
    MAIN_PREPARE_REPOSITORY,
    MAIN_RUN_LAYERS,
)


@pytest.fixture
def test_args():
    return {
        "target": Path("targets/test-project.yaml"),
        "layers": ["structural"],
        "work_dir": Path(".work"),
        "report_dir": Path("reports"),
        "dry_run": False,
    }


@patch(MAIN_RUN_LAYERS)
@patch(MAIN_PREPARE_REPOSITORY)
@patch(MAIN_LOAD_TARGET_CONFIG)
@patch(MAIN_PARSE_ARGS)
def test_main_success(
    mock_parse_args,
    mock_load_target_config,
    mock_prepare_repository,
    mock_run_layers,
    test_args,
    target_config,
):
    mock_parse_args.return_value = Namespace(**test_args)
    mock_load_target_config.return_value = (target_config, True)
    mock_prepare_repository.return_value = (Path(".work/test-project"), True)
    mock_run_layers.return_value = True

    exit_code = main()

    assert exit_code == EXIT_SUCCESS
    mock_run_layers.assert_called_once_with(
        Path("targets/test-project.yaml"),
        ["structural"],
        Path(".work"),
        Path("reports/test-project-junit.xml"),
    )


@patch(MAIN_RUN_LAYERS)
@patch(MAIN_PREPARE_REPOSITORY)
@patch(MAIN_LOAD_TARGET_CONFIG)
@patch(MAIN_PARSE_ARGS)
def test_main_success_when_dry_run_without_clone(
    mock_parse_args,
    mock_load_target_config,
    mock_prepare_repository,
    mock_run_layers,
    test_args,
    target_config,
):
    mock_parse_args.return_value = Namespace(**{**test_args, "dry_run": True})
    mock_load_target_config.return_value = (target_config, True)
    mock_prepare_repository.return_value = (None, True)

    exit_code = main()

    assert exit_code == EXIT_SUCCESS
    mock_run_layers.assert_not_called()


@patch(MAIN_RUN_LAYERS)
@patch(MAIN_PREPARE_REPOSITORY)
@patch(MAIN_LOAD_TARGET_CONFIG)
@patch(MAIN_PARSE_ARGS)
def test_main_fail_when_load_target_config_fails(
    mock_parse_args,
    mock_load_target_config,
    mock_prepare_repository,
    mock_run_layers,
    test_args,
):
    mock_parse_args.return_value = Namespace(**test_args)
    mock_load_target_config.return_value = (None, False)

    exit_code = main()

    assert exit_code == EXIT_FAILURE
    mock_prepare_repository.assert_not_called()
    mock_run_layers.assert_not_called()


@patch(MAIN_RUN_LAYERS)
@patch(MAIN_PREPARE_REPOSITORY)
@patch(MAIN_LOAD_TARGET_CONFIG)
@patch(MAIN_PARSE_ARGS)
def test_main_fail_when_prepare_repository_fails(
    mock_parse_args,
    mock_load_target_config,
    mock_prepare_repository,
    mock_run_layers,
    test_args,
    target_config,
):
    mock_parse_args.return_value = Namespace(**test_args)
    mock_load_target_config.return_value = (target_config, True)
    mock_prepare_repository.return_value = (None, False)

    exit_code = main()

    assert exit_code == EXIT_FAILURE
    mock_run_layers.assert_not_called()


@patch(MAIN_RUN_LAYERS)
@patch(MAIN_PREPARE_REPOSITORY)
@patch(MAIN_LOAD_TARGET_CONFIG)
@patch(MAIN_PARSE_ARGS)
def test_main_fail_when_run_layers_fails(
    mock_parse_args,
    mock_load_target_config,
    mock_prepare_repository,
    mock_run_layers,
    test_args,
    target_config,
):
    mock_parse_args.return_value = Namespace(**test_args)
    mock_load_target_config.return_value = (target_config, True)
    mock_prepare_repository.return_value = (Path(".work/test-project"), True)
    mock_run_layers.return_value = False

    exit_code = main()

    assert exit_code == EXIT_FAILURE
