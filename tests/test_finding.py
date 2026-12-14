"""Finding model tests: selection, rule-pattern matching, severity re-leveling."""

from __future__ import annotations

from md_check.finding import (
    Finding,
    LoadedNames,
    Severity,
    apply_selection,
    relevel,
    rule_matches,
    selection_admits_layer,
)


def make(rule: str, severity: Severity, line: int = 1, file: str = "a.md") -> Finding:
    """Build a minimal finding."""
    return Finding(file=file, line=line, severity=severity, rule=rule, message="m")


class TestApplySelection:
    def test_default_select_all_keeps_everything(self):
        findings = [
            make("render.fence-unclosed", Severity.ERROR),
            make("markdownlint.MD013", Severity.WARN),
        ]
        assert apply_selection(findings, ["all"], []) == findings

    def test_select_prefix_admits_layer(self):
        findings = [
            make("content.forbidden-word", Severity.WARN),
            make("render.fence-unclosed", Severity.ERROR),
        ]
        result = apply_selection(findings, ["content"], [])
        assert [f.rule for f in result] == ["content.forbidden-word"]

    def test_select_exact_id_admits_one_rule(self):
        findings = [
            make("render.fence-unclosed", Severity.ERROR),
            make("render.math-adjacency", Severity.ERROR),
        ]
        result = apply_selection(findings, ["render.math-adjacency"], [])
        assert [f.rule for f in result] == ["render.math-adjacency"]

    def test_ignore_vetoes_within_selection(self):
        findings = [
            make("content.forbidden-word", Severity.WARN),
            make("content.required-title", Severity.WARN),
        ]
        result = apply_selection(findings, ["all"], ["content.forbidden-word"])
        assert [f.rule for f in result] == ["content.required-title"]

    def test_bare_markdownlint_name_matches(self):
        findings = [make("markdownlint.MD013", Severity.WARN)]
        assert apply_selection(findings, ["all"], ["MD013"]) == []
        assert apply_selection(findings, ["MD013"], []) == findings

    def test_markdownlint_tag_matches_its_rules(self):
        findings = [
            make("markdownlint.MD009", Severity.WARN),
            make("markdownlint.MD010", Severity.WARN),
            make("markdownlint.MD013", Severity.WARN),
            make("content.forbidden-word", Severity.WARN),
        ]
        assert [f.rule for f in apply_selection(findings, ["whitespace"], [])] == [
            "markdownlint.MD009",
            "markdownlint.MD010",
        ]
        assert [
            f.rule for f in apply_selection(findings, ["all"], ["markdownlint.whitespace"])
        ] == [
            "markdownlint.MD013",
            "content.forbidden-word",
        ]
        # Custom tags match once loaded rules supply them.
        custom = [
            make("markdownlint.no-banana", Severity.WARN),
            make("markdownlint.MD013", Severity.WARN),
        ]
        loaded = LoadedNames(rules=("no-banana",), tags={"fruit": ("no-banana",)})
        assert [f.rule for f in apply_selection(custom, ["fruit"], [], loaded=loaded)] == [
            "markdownlint.no-banana"
        ]

    def test_an_alias_matches_its_rule(self):
        # Built-in aliases come from the configuration table; a loaded
        # custom rule's aliases from the rules once they load.
        assert rule_matches("line-length", "markdownlint.MD013")
        assert rule_matches("markdownlint.line-length", "markdownlint.MD013")
        assert not rule_matches("line-length", "markdownlint.MD009")
        loaded = LoadedNames(rules=("no-banana",), aliases={"banana": "no-banana"})
        assert rule_matches("banana", "markdownlint.no-banana", loaded=loaded)
        assert rule_matches("markdownlint.banana", "markdownlint.no-banana", loaded=loaded)
        assert not rule_matches("banana", "markdownlint.no-banana")

    def test_ignore_all_vetoes_everything(self):
        # "all" is the every-rule selector everywhere it is accepted, not
        # only in a select list.
        findings = [
            make("render.fence-unclosed", Severity.ERROR),
            make("markdownlint.MD013", Severity.WARN),
        ]
        assert apply_selection(findings, ["all"], ["all"]) == []


class TestSelectionAdmitsLayer:
    def test_default_admits_every_layer(self):
        assert selection_admits_layer(["all"], [], "markdownlint") is True

    def test_layer_prefix_ignore_rules_out_layer(self):
        assert selection_admits_layer(["all"], ["markdownlint"], "markdownlint") is False
        assert selection_admits_layer(["all"], ["markdownlint."], "markdownlint") is False
        assert selection_admits_layer(["all"], ["content"], "markdownlint") is True

    def test_rule_specific_ignore_keeps_layer(self):
        assert selection_admits_layer(["all"], ["markdownlint.MD013"], "markdownlint") is True

    def test_select_of_other_layers_rules_out_layer(self):
        assert selection_admits_layer(["content", "render"], [], "markdownlint") is False
        assert selection_admits_layer(["content"], [], "content") is True

    def test_layer_prefix_or_bare_select_keeps_layer(self):
        assert selection_admits_layer(["markdownlint", "content"], [], "markdownlint") is True
        assert selection_admits_layer(["markdownlint.MD013"], [], "markdownlint") is True
        # A bare rule name carries no layer prefix, so it conservatively
        # keeps every layer possible (markdownlint ids are only one case).
        assert selection_admits_layer(["MD013"], [], "markdownlint") is True
        assert selection_admits_layer(["MD013"], [], "content") is True


class TestRelevel:
    def test_relevel_changes_severity_and_keeps_position(self):
        finding = make("markdownlint.MD040", Severity.WARN, line=7)
        result = relevel(finding, "error")
        assert result.severity == Severity.ERROR
        assert (result.line, result.rule, result.file) == (7, "markdownlint.MD040", "a.md")

    def test_relevel_returns_a_copy(self):
        finding = make("markdownlint.MD040", Severity.WARN)
        relevel(finding, "error")
        assert finding.severity == Severity.WARN
