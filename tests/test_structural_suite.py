from dataclasses import replace
from unittest.mock import Mock, patch

import pytest

from iac_validator.dockerfile import parse_dockerfile
from iac_validator.plugin import RenderedTarget
from iac_validator.structural_checks import ModelPart, TargetModel
from iac_validator.suites import test_structural as suite
from tests.conftest import PLUGIN_WARNINGS_WARN


@pytest.fixture
def rendered():
    dockerfile = parse_dockerfile(
        "FROM python:3.13\nUSER test-user\n", "test-app/Dockerfile"
    )
    return RenderedTarget(model=TargetModel(dockerfiles=[dockerfile]))


def test_parse_success(rendered):
    suite.test_parse(ModelPart.DOCKERFILE, rendered)


def test_parse_skip_when_part_unavailable(rendered):
    rendered.unavailable[ModelPart.COMPOSE] = "test-reason"

    with pytest.raises(pytest.skip.Exception, match="test-reason"):
        suite.test_parse(ModelPart.COMPOSE, rendered)


def test_parse_fail_when_part_fails(rendered):
    rendered.failures[ModelPart.KUBERNETES] = "test-failure"

    with pytest.raises(pytest.fail.Exception, match="test-failure"):
        suite.test_parse(ModelPart.KUBERNETES, rendered)


@patch(PLUGIN_WARNINGS_WARN)
def test_rule_success_when_findings_are_warnings(mock_warn, rendered, target_config):
    record_property = Mock()

    suite.test_rule(
        "DF-04",
        rendered,
        replace(target_config, ignored_rules=frozenset()),
        record_property,
    )

    mock_warn.assert_called_once()
    assert record_property.call_count == 2


@patch(PLUGIN_WARNINGS_WARN)
def test_rule_fail_when_findings_are_errors(_mock_warn, rendered, target_config):
    rendered.model.dockerfiles = [
        parse_dockerfile("FROM python\n", "test-app/Dockerfile")
    ]

    with pytest.raises(pytest.fail.Exception, match=r"\[DF-01\] error"):
        suite.test_rule("DF-01", rendered, target_config, Mock())


def test_rule_skip_when_rule_ignored(rendered, target_config):
    with pytest.raises(pytest.skip.Exception, match="ignored"):
        suite.test_rule("DF-04", rendered, target_config, Mock())


def test_rule_skip_when_model_part_missing(rendered, target_config):
    with pytest.raises(pytest.skip.Exception, match="compose"):
        suite.test_rule("CO-01", rendered, target_config, Mock())
