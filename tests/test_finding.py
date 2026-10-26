"""Finding model and severity override tests."""

from __future__ import annotations

from md_check.finding import Finding, Severity, apply_overrides


def make(rule: str, severity: Severity, line: int = 1) -> Finding:
    """Build a minimal finding."""
    return Finding(file="a.md", line=line, severity=severity, rule=rule, message="m")


class TestApplyOverrides:
    def test_override_changes_severity(self):
        findings = [make("reference.anchor-missing", Severity.WARN)]
        result = apply_overrides(findings, {"reference.anchor-missing": "error"})
        assert result[0].severity == Severity.ERROR

    def test_off_drops_finding(self):
        findings = [make("reference.anchor-missing", Severity.WARN)]
        assert apply_overrides(findings, {"reference.anchor-missing": "off"}) == []

    def test_unrelated_override_keeps_finding(self):
        findings = [make("render.fence-unclosed", Severity.ERROR)]
        result = apply_overrides(findings, {"style.MD001": "off"})
        assert result == findings

    def test_result_sorted_by_file_line_rule(self):
        findings = [
            make("b-rule", Severity.WARN, line=1),
            make("a-rule", Severity.WARN, line=2),
            make("a-rule", Severity.WARN, line=1),
        ]
        result = apply_overrides(findings, {})
        assert [(f.line, f.rule) for f in result] == [
            (1, "a-rule"),
            (1, "b-rule"),
            (2, "a-rule"),
        ]
