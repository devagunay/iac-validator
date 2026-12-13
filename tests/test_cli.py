from pathlib import Path
from unittest.mock import patch

import pytest

from iac_validator import cli
from tests.conftest import CLI_LOGURU_INIT


@pytest.fixture
def target_file(tmp_path):
    path = tmp_path / "test-target.yaml"
    path.write_text("name: test-project\n", encoding="utf-8")
    return path


@patch(CLI_LOGURU_INIT)
def test_parse_args_success(mock_loguru_init, target_file):
    args = cli.parse_args(["--target", str(target_file)])

    assert args.target == target_file
    assert args.layers == ["static", "structural", "runtime"]
    assert args.work_dir == Path(".work")
    assert args.report_dir == Path("reports")
    assert args.dry_run is False
    mock_loguru_init.assert_called_once_with("INFO", "log/iac_validator.log", "DEBUG")


@patch(CLI_LOGURU_INIT)
def test_parse_args_success_when_layers_and_dry_run_given(
    _mock_loguru_init, target_file
):
    args = cli.parse_args(
        [
            "--target",
            str(target_file),
            "--layer",
            "structural",
            "--layer",
            "static",
            "--dry-run",
        ]
    )

    assert args.layers == ["structural", "static"]
    assert args.dry_run is True


@patch(CLI_LOGURU_INIT)
def test_parse_args_fail_when_target_missing(_mock_loguru_init, tmp_path):
    with pytest.raises(SystemExit) as ex:
        cli.parse_args(["--target", str(tmp_path / "test-missing.yaml")])

    assert ex.value.code == 2


@patch(CLI_LOGURU_INIT)
def test_parse_args_fail_when_layer_unknown(_mock_loguru_init, target_file):
    with pytest.raises(SystemExit) as ex:
        cli.parse_args(["--target", str(target_file), "--layer", "test-layer"])

    assert ex.value.code == 2
