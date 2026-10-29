"""Finding model tests: selection, severity re-leveling, per-file ignores."""

from __future__ import annotations

from md_check.finding import (
    Finding,
    PerFileRules,
    Severity,
    apply_overrides,
    apply_per_file,
    apply_selection,
    selection_admits_layer,
)


def make(rule: str, severity: Severity, line: int = 1, file: str = "a.md") -> Finding:
    """Build a minimal finding."""
    return Finding(file=file, line=line, severity=severity, rule=rule, message="m")


class TestApplySelection:
    def test_default_select_all_keeps_everything(self):
        findings = [
            make("render.fence-unclosed", Severity.ERROR),
            make("style.MD013", Severity.WARN),
        ]
        assert apply_selection(findings, ["all"], []) == findings

    def test_select_prefix_admits_layer(self):
        findings = [
            make("policy.forbidden-word", Severity.WARN),
            make("render.fence-unclosed", Severity.ERROR),
        ]
        result = apply_selection(findings, ["policy"], [])
        assert [f.rule for f in result] == ["policy.forbidden-word"]

    def test_select_exact_id_admits_one_rule(self):
        findings = [
            make("render.fence-unclosed", Severity.ERROR),
            make("render.math-adjacency", Severity.ERROR),
        ]
        result = apply_selection(findings, ["render.math-adjacency"], [])
        assert [f.rule for f in result] == ["render.math-adjacency"]

    def test_ignore_vetoes_within_selection(self):
        findings = [
            make("policy.forbidden-word", Severity.WARN),
            make("policy.required-title", Severity.WARN),
        ]
        result = apply_selection(findings, ["all"], ["policy.forbidden-word"])
        assert [f.rule for f in result] == ["policy.required-title"]

    def test_bare_markdownlint_name_matches(self):
        findings = [make("style.MD013", Severity.WARN)]
        assert apply_selection(findings, ["all"], ["MD013"]) == []
        assert apply_selection(findings, ["MD013"], []) == findings


class TestSelectionAdmitsLayer:
    def test_default_admits_every_layer(self):
        assert selection_admits_layer(["all"], [], "style") is True

    def test_layer_prefix_ignore_rules_out_layer(self):
        assert selection_admits_layer(["all"], ["style"], "style") is False
        assert selection_admits_layer(["all"], ["style."], "style") is False
        assert selection_admits_layer(["all"], ["policy"], "style") is True

    def test_rule_specific_ignore_keeps_layer(self):
        assert selection_admits_layer(["all"], ["style.MD013"], "style") is True

    def test_select_of_other_layers_rules_out_layer(self):
        assert selection_admits_layer(["policy", "render"], [], "style") is False
        assert selection_admits_layer(["policy"], [], "policy") is True

    def test_layer_prefix_or_bare_select_keeps_layer(self):
        assert selection_admits_layer(["style", "policy"], [], "style") is True
        assert selection_admits_layer(["style.MD013"], [], "style") is True
        # A bare rule name carries no layer prefix, so it conservatively
        # keeps every layer possible (markdownlint ids are only one case).
        assert selection_admits_layer(["MD013"], [], "style") is True
        assert selection_admits_layer(["MD013"], [], "policy") is True


class TestApplyOverrides:
    def test_override_changes_severity(self):
        findings = [make("reference.anchor-missing", Severity.WARN)]
        result = apply_overrides(findings, {"reference.anchor-missing": "error"})
        assert result[0].severity == Severity.ERROR

    def test_unrelated_override_keeps_finding(self):
        findings = [make("render.fence-unclosed", Severity.ERROR)]
        result = apply_overrides(findings, {"style.MD001": "warn"})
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

    def test_matching_sections_union_their_ignores(self):
        # Every section whose glob matches contributes; no first-match rule.
        findings = [make("style.MD013", Severity.WARN, file="docs/legacy/a.md")]
        rules = {
            "docs/*.md": PerFileRules(ignore=["MD040"]),
            "docs/legacy/*.md": PerFileRules(ignore=["MD013"]),
        }
        assert apply_per_file(findings, rules, {}) == []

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

    def test_global_severity_applies_to_kept_findings(self):
        findings = [make("style.MD040", Severity.WARN, file="docs/a.md")]
        rules = {"docs/*.md": PerFileRules(ignore=["MD013"])}
        result = apply_per_file(findings, rules, {"style.MD040": "error"})
        assert result[0].severity == Severity.ERROR

    def test_empty_rules_reduce_to_global(self):
        findings = [make("reference.anchor-missing", Severity.WARN)]
        assert (
            apply_per_file(findings, {}, {"reference.anchor-missing": "error"})[0].severity
            == Severity.ERROR
        )
