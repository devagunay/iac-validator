"""Dockerfile parser and model of build stages."""

import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path

from loguru import logger

from iac_validator.images import ImageReference, parse_image_reference

ESCAPE_DIRECTIVE_PATTERN = re.compile(r"^#\s*escape\s*=\s*([\\`])\s*$", re.IGNORECASE)
HEREDOC_PATTERN = re.compile(r"<<(-?)([\"']?)([A-Za-z_][A-Za-z0-9_]*)\2")
VARIABLE_PATTERN = re.compile(
    r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::?[-+]([^}]*))?\}|\$([A-Za-z_][A-Za-z0-9_]*)"
)
PORT_PATTERN = re.compile(r"^(\d+)(?:-(\d+))?(?:/(tcp|udp|sctp))?$", re.IGNORECASE)
ROOT_USERS = frozenset({"root", "0"})


@dataclass(frozen=True)
class Instruction:
    """Dockerfile instruction with its keyword, arguments and first line
    number."""

    keyword: str
    value: str
    line: int


@dataclass
class Stage:
    """Build stage that starts with a FROM instruction."""

    index: int
    base: str
    name: str = ""
    platform: str = ""
    parent: "Stage | None" = None
    instructions: list[Instruction] = field(default_factory=list)

    @property
    def base_image(self) -> ImageReference | None:
        """Get the external base image, or None when the stage builds on an
        earlier stage."""
        if self.parent is not None:
            return None
        return parse_image_reference(self.base)

    def chain(self) -> list["Stage"]:
        """Get the stage and the earlier stages it builds on, oldest first."""
        stages: list[Stage] = []
        stage: Stage | None = self
        while stage is not None:
            stages.insert(0, stage)
            stage = stage.parent
        return stages

    def variables(self) -> dict[str, str]:
        """Get the ARG defaults and ENV values that apply at the end of the
        stage."""
        values: dict[str, str] = {}
        for stage in self.chain():
            for instruction in stage.instructions:
                if instruction.keyword in ("ARG", "ENV"):
                    values.update(_parse_assignments(instruction))
        return values

    def last_value(self, keyword: str) -> Instruction | None:
        """Get the last instruction with the keyword in the stage or the stages
        it builds on."""
        for stage in reversed(self.chain()):
            for instruction in reversed(stage.instructions):
                if instruction.keyword == keyword:
                    return instruction
        return None

    @property
    def exposed_ports(self) -> frozenset[int]:
        """Get the container ports declared with EXPOSE, including inherited
        ones."""
        variables = self.variables()
        ports: set[int] = set()
        for stage in self.chain():
            for instruction in stage.instructions:
                if instruction.keyword == "EXPOSE":
                    for token in substitute_variables(
                        instruction.value, variables
                    ).split():
                        ports.update(_parse_port_range(token))
        return frozenset(ports)

    @property
    def user(self) -> str:
        """Get the user the image runs as, or an empty string when no USER
        instruction is present."""
        instruction = self.last_value("USER")
        if instruction is None:
            return ""
        return substitute_variables(instruction.value, self.variables()).split(":")[0]

    @property
    def runs_as_root(self) -> bool:
        """Tell whether the image runs as the root user."""
        return not self.user or self.user in ROOT_USERS

    @property
    def has_healthcheck(self) -> bool:
        """Tell whether the image defines a HEALTHCHECK other than NONE."""
        instruction = self.last_value("HEALTHCHECK")
        return instruction is not None and instruction.value.strip().upper() != "NONE"


@dataclass
class Dockerfile:
    """Parsed Dockerfile with its build stages."""

    path: str
    stages: list[Stage] = field(default_factory=list)

    @property
    def final_stage(self) -> Stage | None:
        """Get the last build stage, which is the image built by default."""
        return self.stages[-1] if self.stages else None

    def get_stage(self, name: str) -> Stage | None:
        """Get a build stage by name, or the final stage when name is empty."""
        if not name:
            return self.final_stage
        for stage in self.stages:
            if stage.name.lower() == name.lower():
                return stage
        return None


def substitute_variables(text: str, variables: dict[str, str]) -> str:
    """Replace $NAME, ${NAME} and ${NAME:-default} with the variable values,
    leaving unknown variables without a default unchanged."""

    def replace(match: re.Match[str]) -> str:
        name = match.group(1) or match.group(3)
        if name in variables and variables[name] != "":
            return variables[name]
        if match.group(2) is not None:
            return match.group(2)
        return match.group(0)

    return VARIABLE_PATTERN.sub(replace, text)


def _parse_assignments(instruction: Instruction) -> dict[str, str]:
    """Get the name and value pairs of an ARG or ENV instruction."""
    try:
        tokens = shlex.split(instruction.value)
    except ValueError:
        tokens = instruction.value.split()
    if instruction.keyword == "ENV" and tokens and "=" not in tokens[0]:
        return {tokens[0]: " ".join(tokens[1:])}
    values: dict[str, str] = {}
    for token in tokens:
        name, _, value = token.partition("=")
        values[name] = value
    return values


def _parse_port_range(token: str) -> set[int]:
    """Get the port numbers of an EXPOSE token such as 80, 80/tcp or
    8000-8002/udp."""
    match = PORT_PATTERN.match(token)
    if match is None:
        return set()
    start = int(match.group(1))
    end = int(match.group(2) or start)
    return set(range(start, end + 1))


def _escape_character(physical_lines: list[str]) -> str:
    """Get the escape character set by the escape parser directive, or the
    default backslash."""
    for line in physical_lines:
        directive = ESCAPE_DIRECTIVE_PATTERN.match(line.strip())
        if directive:
            return directive.group(1)
        if not line.startswith("#"):
            break
    return "\\"


def _skip_heredocs(instruction: str, physical_lines: list[str], index: int) -> int:
    """Get the index of the first physical line after the heredoc bodies the
    instruction opens."""
    for heredoc in HEREDOC_PATTERN.finditer(instruction):
        strip_tabs, terminator = heredoc.group(1), heredoc.group(3)
        while index < len(physical_lines):
            body_line = physical_lines[index]
            index += 1
            candidate = body_line.lstrip("\t") if strip_tabs else body_line
            if candidate.rstrip() == terminator:
                break
    return index


def _logical_lines(text: str) -> list[tuple[int, str]]:
    """Join continued lines and heredoc bodies into logical lines with the
    number of their first physical line, leaving out comments and blank
    lines."""
    physical_lines = text.splitlines()
    escape = _escape_character(physical_lines)
    logical: list[tuple[int, str]] = []
    buffer: list[str] = []
    start = 0
    index = 0
    while index < len(physical_lines):
        stripped = physical_lines[index].strip()
        index += 1
        if not stripped or stripped.startswith("#"):
            continue
        if not buffer:
            start = index
        if stripped.endswith(escape):
            buffer.append(stripped[: -len(escape)].strip())
            continue
        buffer.append(stripped)
        joined = " ".join(part for part in buffer if part)
        buffer = []
        index = _skip_heredocs(joined, physical_lines, index)
        logical.append((start, joined))
    if buffer:
        logical.append((start, " ".join(part for part in buffer if part)))
    return logical


def _parse_from(value: str, global_args: dict[str, str]) -> tuple[str, str, str]:
    """Get the base, stage name and platform of a FROM instruction."""
    platform = ""
    tokens = value.split()
    while tokens and tokens[0].startswith("--"):
        option, _, option_value = tokens.pop(0).partition("=")
        if option == "--platform":
            platform = option_value
    base = substitute_variables(tokens[0], global_args) if tokens else ""
    name = tokens[2] if len(tokens) >= 3 and tokens[1].upper() == "AS" else ""
    return base, name, platform


def parse_dockerfile(text: str, path: str) -> Dockerfile:
    """Parse the Dockerfile text into build stages and instructions."""
    dockerfile = Dockerfile(path=path)
    global_args: dict[str, str] = {}
    for line_number, line in _logical_lines(text):
        keyword, _, value = line.partition(" ")
        keyword = keyword.upper()
        value = value.strip()
        instruction = Instruction(keyword=keyword, value=value, line=line_number)
        if keyword == "FROM":
            base, name, platform = _parse_from(value, global_args)
            parent = next(
                (
                    stage
                    for stage in dockerfile.stages
                    if stage.name and stage.name.lower() == base.lower()
                ),
                None,
            )
            dockerfile.stages.append(
                Stage(
                    index=len(dockerfile.stages),
                    base=base,
                    name=name,
                    platform=platform,
                    parent=parent,
                    instructions=[instruction],
                )
            )
        elif dockerfile.stages:
            dockerfile.stages[-1].instructions.append(instruction)
        elif keyword == "ARG":
            global_args.update(_parse_assignments(instruction))
    return dockerfile


def load_dockerfile(
    file_path: Path, display_path: str
) -> tuple[Dockerfile | None, bool]:
    """Read and parse a Dockerfile."""
    try:
        text = file_path.read_text(encoding="utf-8")
    except OSError as ex:
        logger.error(f"Reading the Dockerfile {display_path} failed. Cause: {repr(ex)}")
        return None, False
    return parse_dockerfile(text, display_path), True
