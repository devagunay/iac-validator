import argparse

import pytest
from loguru import logger

from iac_validator import log_config


@pytest.fixture(autouse=True)
def reset_logger():
    yield
    logger.remove()


def test_add_logger_arguments_success():
    parser = argparse.ArgumentParser()

    log_config.add_logger_arguments(parser, "INFO", "DEBUG", "test-log/test.log")
    args = parser.parse_args([])

    assert args.loglevel_cmdline == "INFO"
    assert args.loglevel == "DEBUG"
    assert args.logpath == "test-log/test.log"


def test_loguru_init_success(tmp_path):
    log_path = tmp_path / "test.log"

    log_config.loguru_init("WARNING", str(log_path), "DEBUG")
    logger.debug("test-message")

    assert "test-message" in log_path.read_text(encoding="utf-8")
