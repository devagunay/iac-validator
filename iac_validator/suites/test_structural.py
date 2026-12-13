"""Structural layer: parses the IaC files of the target and checks the
structural rules against them."""

from collections.abc import Callable

import pytest

from iac_validator.config import TargetConfig
from iac_validator.plugin import RenderedTarget, report_findings
from iac_validator.structural_checks import RULES, ModelPart

pytestmark = pytest.mark.structural


@pytest.mark.parametrize("part", list(ModelPart), ids=str)
def test_parse(part: ModelPart, rendered_target: RenderedTarget) -> None:
    """The IaC files of the model part can be read and parsed."""
    if part in rendered_target.unavailable:
        pytest.skip(rendered_target.unavailable[part])
    if part in rendered_target.failures:
        pytest.fail(rendered_target.failures[part], pytrace=False)


@pytest.mark.parametrize("rule_id", list(RULES))
def test_rule(
    rule_id: str,
    rendered_target: RenderedTarget,
    target_config: TargetConfig,
    record_property: Callable[[str, object], None],
) -> None:
    """The target has no error findings of the structural rule; warning
    findings are reported as pytest warnings."""
    rule = RULES[rule_id]
    if rule_id in target_config.ignored_rules:
        pytest.skip(f"Rule {rule_id} is ignored in the target configuration.")
    missing_parts = rule.requires - rendered_target.model.available_parts
    if missing_parts:
        pytest.skip(
            f"Rule {rule_id} needs the {', '.join(sorted(missing_parts))} model."
        )

    findings = rule.check(rendered_target.model)

    record_property("category", str(rule.category))
    report_findings(findings, record_property)
