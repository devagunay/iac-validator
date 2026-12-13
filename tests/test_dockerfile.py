import pytest

from iac_validator.dockerfile import (
    load_dockerfile,
    parse_dockerfile,
    substitute_variables,
)
from tests.conftest import DATA_DIR


@pytest.fixture
def dockerfile():
    text = (DATA_DIR / "Dockerfile.multistage").read_text(encoding="utf-8")
    return parse_dockerfile(text, "test-app/Dockerfile")


def test_parse_dockerfile_success(dockerfile):
    base, dev, final, runtime = dockerfile.stages

    assert dockerfile.path == "test-app/Dockerfile"
    assert [stage.name for stage in dockerfile.stages] == ["base", "dev", "final", ""]
    assert base.base == "python:3.13-slim"
    assert base.platform == "${BUILDPLATFORM}"
    assert base.parent is None
    assert dev.parent is base
    assert final.parent is base
    assert runtime.parent is None
    assert [instruction.keyword for instruction in base.instructions] == [
        "FROM",
        "ENV",
        "RUN",
        "WORKDIR",
    ]
    assert base.instructions[2].value == "apt-get update && apt-get install -y curl"
    assert base.instructions[2].line == 9
    assert [instruction.keyword for instruction in final.instructions] == [
        "FROM",
        "RUN",
        "EXPOSE",
        "USER",
        "HEALTHCHECK",
        "CMD",
    ]


def test_stage_properties(dockerfile):
    base, dev, final, runtime = dockerfile.stages

    assert base.base_image.tag == "3.13-slim"
    assert dev.base_image is None
    assert base.exposed_ports == frozenset()
    assert dev.exposed_ports == frozenset({9229})
    assert final.exposed_ports == frozenset({8080, 9000, 9001})
    assert final.user == "test-user"
    assert final.runs_as_root is False
    assert dev.runs_as_root is True
    assert final.has_healthcheck is True
    assert runtime.has_healthcheck is False
    assert dev.has_healthcheck is False
    assert final.variables()["APP_HOME"] == "/app"


def test_dockerfile_get_stage(dockerfile):
    assert dockerfile.get_stage("DEV") is dockerfile.stages[1]
    assert dockerfile.get_stage("") is dockerfile.stages[3]
    assert dockerfile.get_stage("test-missing") is None


def test_parse_dockerfile_success_when_escape_is_backtick():
    text = "# escape=`\nFROM test-image:1.0 AS build\nRUN echo test `\n    && echo done\nUSER 0\n"

    dockerfile = parse_dockerfile(text, "Dockerfile")

    assert dockerfile.final_stage.instructions[1].value == "echo test && echo done"
    assert dockerfile.final_stage.runs_as_root is True


def test_parse_dockerfile_success_when_text_ends_with_continuation():
    dockerfile = parse_dockerfile("FROM test-image:1.0\nRUN echo test \\", "Dockerfile")

    assert dockerfile.final_stage.instructions[-1].value == "echo test"


def test_parse_dockerfile_success_when_heredoc_strips_tabs():
    text = (
        "FROM test-image:1.0\nRUN <<-EOT\n\techo test\n\tEOT\n"
        "ENV TEST_PORT 8080\nEXPOSE $TEST_PORT test-invalid\n"
    )

    stage = parse_dockerfile(text, "Dockerfile").final_stage

    assert [instruction.keyword for instruction in stage.instructions] == [
        "FROM",
        "RUN",
        "ENV",
        "EXPOSE",
    ]
    assert stage.exposed_ports == frozenset({8080})


def test_parse_dockerfile_success_when_empty():
    dockerfile = parse_dockerfile("# test-comment\n\n", "Dockerfile")

    assert dockerfile.stages == []
    assert dockerfile.final_stage is None


def test_parse_dockerfile_success_when_quotes_are_unbalanced():
    stage = parse_dockerfile(
        'FROM test-image:1.0\nARG TEST="value\n', "Dockerfile"
    ).final_stage

    assert stage.variables() == {"TEST": '"value'}


@pytest.mark.parametrize(
    "text, variables, expected",
    [
        ("${TEST}:$TEST", {"TEST": "value"}, "value:value"),
        ("${TEST:-default}", {}, "default"),
        ("${TEST:-default}", {"TEST": ""}, "default"),
        ("$TEST", {}, "$TEST"),
    ],
)
def test_substitute_variables(text, variables, expected):
    assert substitute_variables(text, variables) == expected


def test_load_dockerfile_success():
    dockerfile, success = load_dockerfile(
        DATA_DIR / "Dockerfile.multistage", "test-app/Dockerfile"
    )

    assert success is True
    assert len(dockerfile.stages) == 4


def test_load_dockerfile_fail_when_file_missing(tmp_path):
    dockerfile, success = load_dockerfile(tmp_path / "Dockerfile", "Dockerfile")

    assert success is False
    assert dockerfile is None
