"""Command line arguments of the IaC validator."""

import argparse
from collections.abc import Sequence
from pathlib import Path

from iac_validator import log_config
from iac_validator.config import Layer


class ValidateFile(argparse.Action):
    """Validate that the given path points to an existing file."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence | None,
        option_string: str | None = None,
    ) -> None:
        if not Path(str(values)).is_file():
            parser.error(f"Please enter the path of an existing file. Got: {values}")
        setattr(namespace, self.dest, Path(str(values)))


def parse_args(arguments: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse command line arguments."""
    parser_main = argparse.ArgumentParser(
        description="Validate the IaC files of a target repository with pytest."
    )
    parser_main.add_argument(
        "--target",
        dest="target",
        required=True,
        action=ValidateFile,
        help="Path of the target configuration YAML file.",
    )
    parser_main.add_argument(
        "--layer",
        dest="layers",
        action="append",
        choices=[str(layer) for layer in Layer],
        default=None,
        help="Validation layer to run; repeat the flag for several layers (default: all layers).",
    )
    parser_main.add_argument(
        "--work-dir",
        dest="work_dir",
        type=Path,
        default=Path(".work"),
        help="Directory the target repositories are cloned into.",
    )
    parser_main.add_argument(
        "--report-dir",
        dest="report_dir",
        type=Path,
        default=Path("reports"),
        help="Directory the JUnit XML report is written to.",
    )
    parser_main.add_argument(
        "--dry-run",
        dest="dry_run",
        action="store_const",
        const=True,
        default=False,
        help="do NOT apply changes (default: do apply)",
    )
    package_name = __package__.split(".", maxsplit=1)[0]
    log_config.add_logger_arguments(
        parser_main, "INFO", "DEBUG", f"log/{package_name}.log"
    )
    args = parser_main.parse_args(args=arguments)
    if args.layers is None:
        args.layers = [str(layer) for layer in Layer]
    log_config.loguru_init(args.loglevel_cmdline, args.logpath, args.loglevel)
    return args
