"""Finding model and severity override tests."""

from __future__ import annotations

from md_check.finding import Finding, PerFileRules, Severity, apply_overrides, apply_per_file


def make(rule: str, severity: Severity, line: int = 1, file: str = "a.md") -> Finding:
    """Build a minimal finding."""
    return Finding(file=file, line=line, severity=severity, rule=rule, message="m")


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


class TestApplyPerFile:
    def test_ignore_drops_matching_file_rule(self):
        findings = [make("policy.forbidden-word", Severity.WARN, file="docs/old.md")]
        rules = {"docs/old.md": PerFileRules(ignore=["policy.forbidden-word"])}
        assert apply_per_file(findings, rules, {}) == []

    def test_ignore_leaves_other_files(self):
        findings = [
            make("policy.forbidden-word", Severity.WARN, file="docs/new.md"),
            make("policy.forbidden-word", Severity.WARN, file="docs/old.md"),
        ]
        rules = {"docs/old.md": PerFileRules(ignore=["policy.forbidden-word"])}
        result = apply_per_file(findings, rules, {})
        assert [f.file for f in result] == ["docs/new.md"]

    def test_glob_star_crosses_directories(self):
        findings = [make("style.MD013", Severity.WARN, file="docs/legacy/deep/a.md")]
        rules = {"docs/legacy/*.md": PerFileRules(ignore=["MD013"])}
        assert apply_per_file(findings, rules, {}) == []

    def test_windows_display_path_matches(self):
        findings = [make("style.MD013", Severity.WARN, file="docs\\legacy\\a.md")]
        rules = {"docs/legacy/*.md": PerFileRules(ignore=["MD013"])}
        assert apply_per_file(findings, rules, {}) == []

    def test_bare_markdownlint_name_matches(self):
        findings = [make("style.MD013", Severity.WARN)]
        rules = {"*.md": PerFileRules(ignore=["MD013"])}
        assert apply_per_file(findings, rules, {}) == []

    def test_layer_prefix_matches(self):
        findings = [
            make("policy.forbidden-word", Severity.WARN),
            make("render.fence-unclosed", Severity.ERROR),
        ]
        rules = {"*.md": PerFileRules(ignore=["policy."])}
        result = apply_per_file(findings, rules, {})
        assert [f.rule for f in result] == ["render.fence-unclosed"]

    def test_severity_upgrade_for_matching_file(self):
        findings = [make("style.MD040", Severity.WARN, file="docs/a.md")]
        rules = {"docs/*.md": PerFileRules(severity={"style.MD040": "error"})}
        result = apply_per_file(findings, rules, {})
        assert result[0].severity == Severity.ERROR

    def test_per_file_outranks_global(self):
        findings = [make("style.MD013", Severity.WARN, file="docs/a.md")]
        rules = {"docs/*.md": PerFileRules(severity={"style.MD013": "error"})}
        result = apply_per_file(findings, rules, {"style.MD013": "off"})
        assert result[0].severity == Severity.ERROR

    def test_global_applies_where_per_file_silent(self):
        findings = [make("style.MD013", Severity.WARN, file="docs/a.md")]
        rules = {"docs/*.md": PerFileRules(ignore=["MD040"])}
        assert apply_per_file(findings, rules, {"style.MD013": "off"}) == []

    def test_per_file_off_disables_for_matching_files_only(self):
        findings = [
            make("style.MD013", Severity.WARN, file="docs/a.md"),
            make("style.MD013", Severity.WARN, file="src/b.md"),
        ]
        rules = {"docs/*.md": PerFileRules(severity={"MD013": "off"})}
        result = apply_per_file(findings, rules, {})
        assert [f.file for f in result] == ["src/b.md"]

    def test_empty_rules_reduce_to_global(self):
        findings = [make("reference.anchor-missing", Severity.WARN)]
        assert (
            apply_per_file(findings, {}, {"reference.anchor-missing": "error"})[0].severity
            == Severity.ERROR
        )
