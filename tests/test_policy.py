"""Policy provider tests: frontmatter, required titles, forbidden words, alt length."""

from __future__ import annotations

from md_check.config import Config, FrontmatterConfig, PolicyConfig, RequiredTitle
from md_check.finding import Finding
from md_check.providers import policy
from tests.conftest import make_context, write_doc


def check(tmp_path, text: str, policy_cfg: PolicyConfig | None = None) -> list[tuple[str, str]]:
    """Run the policy provider over one document; return (rule, message)."""
    return [(f.rule, f.message) for f in check_findings(tmp_path, text, policy_cfg)]


def check_findings(tmp_path, text: str, policy_cfg: PolicyConfig | None = None) -> list[Finding]:
    """Run the policy provider over one document; return the findings."""
    config = Config()
    if policy_cfg is not None:
        config.policy = policy_cfg
    doc = write_doc(tmp_path, "a.md", text)
    return policy.check_documents([doc], make_context(tmp_path, config=config))


class TestFrontmatter:
    def test_valid_frontmatter_passes(self, tmp_path):
        result = check(tmp_path, "---\ntitle: T\n---\n\n# H\n")
        assert result == []

    def test_missing_required_key_warns(self, tmp_path):
        cfg = PolicyConfig(frontmatter=FrontmatterConfig(required=["title", "order"]))
        result = check(tmp_path, "---\ntitle: T\n---\n", cfg)
        assert [r for r, _ in result] == ["policy.frontmatter-missing-key"]
        assert "order" in result[0][1]

    def test_unclosed_frontmatter_warns(self, tmp_path):
        assert [r for r, _ in check(tmp_path, "---\ntitle: T\n")] == ["policy.frontmatter-invalid"]

    def test_invalid_yaml_warns(self, tmp_path):
        result = check(tmp_path, "---\n: :\n[]\n---\n")
        assert [r for r, _ in result] == ["policy.frontmatter-invalid"]
        assert "YAML" in result[0][1]

    def test_invalid_yaml_anchors_at_error_line(self, tmp_path):
        findings = check_findings(tmp_path, "---\ntitle: T\nbad: [unclosed\n---\n")
        assert findings[0].rule == "policy.frontmatter-invalid"
        assert findings[0].line == 3  # the flow-sequence error is on body line 2
        assert "expected" in findings[0].message

    def test_non_mapping_frontmatter_warns(self, tmp_path):
        result = check(tmp_path, "---\n- a\n- b\n---\n")
        assert [r for r, _ in result] == ["policy.frontmatter-invalid"]
        assert "mapping" in result[0][1]

    def test_empty_frontmatter_reports_all_required(self, tmp_path):
        cfg = PolicyConfig(frontmatter=FrontmatterConfig(required=["title"]))
        assert [r for r, _ in check(tmp_path, "---\n---\n", cfg)] == [
            "policy.frontmatter-missing-key"
        ]

    def test_no_frontmatter_no_required_error(self, tmp_path):
        cfg = PolicyConfig(frontmatter=FrontmatterConfig(required=["title"]))
        assert check(tmp_path, "# Plain\n", cfg) == []


class TestRequiredTitles:
    def test_disabled_by_default(self, tmp_path):
        assert check(tmp_path, "# Guide\n") == []

    def test_missing_title_flagged(self, tmp_path):
        cfg = PolicyConfig(required_titles=[RequiredTitle(title="Installation")])
        result = check(tmp_path, "# Guide\n", cfg)
        assert result == [("policy.required-title", "required title 'Installation' is missing")]

    def test_present_title_passes(self, tmp_path):
        cfg = PolicyConfig(required_titles=[RequiredTitle(title="Usage")])
        assert check(tmp_path, "# Guide\n\n## Usage\n", cfg) == []

    def test_level_constraint_passes(self, tmp_path):
        cfg = PolicyConfig(required_titles=[RequiredTitle(title="Usage", level=2)])
        assert check(tmp_path, "# Guide\n\n## Usage\n", cfg) == []

    def test_wrong_level_flagged_at_heading_line(self, tmp_path):
        cfg = PolicyConfig(required_titles=[RequiredTitle(title="Usage", level=2)])
        findings = check_findings(tmp_path, "# Guide\n\n### Usage\n", cfg)
        assert findings[0].rule == "policy.required-title"
        assert findings[0].line == 3
        assert "must be at level 2" in findings[0].message

    def test_parent_constraint_passes(self, tmp_path):
        cfg = PolicyConfig(required_titles=[RequiredTitle(title="Usage", parent="Guide")])
        assert check(tmp_path, "# Guide\n\n## Usage\n", cfg) == []

    def test_parent_is_transitive(self, tmp_path):
        cfg = PolicyConfig(required_titles=[RequiredTitle(title="Install", parent="Guide")])
        assert check(tmp_path, "# Guide\n\n## Setup\n\n### Install\n", cfg) == []

    def test_missing_parent_flagged(self, tmp_path):
        cfg = PolicyConfig(required_titles=[RequiredTitle(title="Usage", parent="Guide")])
        result = check(tmp_path, "# Other\n\n## Usage\n", cfg)
        assert result == [
            ("policy.required-title", "required title 'Usage' is not nested under 'Guide'")
        ]

    def test_any_occurrence_satisfies(self, tmp_path):
        cfg = PolicyConfig(required_titles=[RequiredTitle(title="Setup", level=3)])
        assert check(tmp_path, "## Setup\n\n# Other\n\n### Setup\n", cfg) == []


class TestForbiddenWords:
    def test_word_in_prose_flagged_with_position(self, tmp_path):
        cfg = PolicyConfig(forbidden_words=["TODO"])
        result = check(tmp_path, "some TODO here\n", cfg)
        assert [r for r, _ in result] == ["policy.forbidden-word"]
        assert "TODO" in result[0][1]

    def test_word_in_code_block_ignored(self, tmp_path):
        cfg = PolicyConfig(forbidden_words=["TODO"])
        assert check(tmp_path, "```\nTODO\n```\n", cfg) == []

    def test_word_in_inline_code_ignored(self, tmp_path):
        cfg = PolicyConfig(forbidden_words=["TODO"])
        assert check(tmp_path, "use `TODO` macro\n", cfg) == []

    def test_word_in_inline_math_ignored(self, tmp_path):
        cfg = PolicyConfig(forbidden_words=["TODO"])
        assert check(tmp_path, "fix $TODO x$ now\n", cfg) == []

    def test_word_in_frontmatter_ignored(self, tmp_path):
        cfg = PolicyConfig(forbidden_words=["title"])
        assert check(tmp_path, "---\ntitle: T\n---\n", cfg) == []

    def test_multiple_occurrences_each_flagged(self, tmp_path):
        cfg = PolicyConfig(forbidden_words=["FIXME"])
        assert len(check(tmp_path, "a FIXME b\n\nc FIXME d\n", cfg)) == 2

    def test_matching_is_case_sensitive(self, tmp_path):
        cfg = PolicyConfig(forbidden_words=["TODO"])
        assert check(tmp_path, "a todo b\n", cfg) == []


class TestAltLength:
    def test_short_alt_flagged(self, tmp_path):
        cfg = PolicyConfig(alt_min_length=5)
        assert [r for r, _ in check(tmp_path, "![ab](x.png)\n", cfg)] == ["policy.image-alt-short"]

    def test_long_enough_alt_passes(self, tmp_path):
        cfg = PolicyConfig(alt_min_length=5)
        assert check(tmp_path, "![a diagram](x.png)\n", cfg) == []

    def test_disabled_by_default(self, tmp_path):
        assert check(tmp_path, "![x](y.png)\n") == []

    def test_zero_disables(self, tmp_path):
        cfg = PolicyConfig(alt_min_length=0)
        assert check(tmp_path, "![x](y.png)\n", cfg) == []
