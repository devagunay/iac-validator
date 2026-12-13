"""Logging setup with loguru for the console and a rotating log file."""

import argparse
import sys
from pathlib import Path

from loguru import logger

LOG_LEVELS = ("TRACE", "DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "CRITICAL")
# Rotate the log file when it reaches this size and keep the last five files
LOG_ROTATION = "10 MB"
LOG_RETENTION = 5


def add_logger_arguments(
    parser: argparse.ArgumentParser,
    console_level: str,
    file_level: str,
    log_path: str,
) -> None:
    """Add the console log level, file log level and log path arguments to the
    parser."""
    parser.add_argument(
        "--loglevel-cmdline",
        dest="loglevel_cmdline",
        choices=LOG_LEVELS,
        default=console_level,
        help="Log level of the console output.",
    )
    parser.add_argument(
        "--loglevel",
        dest="loglevel",
        choices=LOG_LEVELS,
        default=file_level,
        help="Log level of the log file.",
    )
    parser.add_argument(
        "--logpath",
        dest="logpath",
        default=log_path,
        help="Path of the log file.",
    )


def loguru_init(console_level: str, log_path: str, file_level: str) -> None:
    """Send log records to the console and to the log file with the given
    levels."""
    logger.remove()
    logger.add(sys.stderr, level=console_level)
    logger.add(
        Path(log_path),
        level=file_level,
        rotation=LOG_ROTATION,
        retention=LOG_RETENTION,
        encoding="utf-8",
    )
