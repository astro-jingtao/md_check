"""Inline-directive tests: HTML comments suppressing own-rule findings.

The state machine and parser run against real Documents; the end-to-end
tests drive ``mdc check``/``mdc format`` with every engine off, so nothing
here needs the npm runtime.
"""

from __future__ import annotations

from md_check.cli import main
from md_check.config import Config, ContentConfig, ForbiddenWordGroup
from md_check.directives import apply, suppression_for
from md_check.finding import Finding, Severity
from md_check.providers import content
from tests.conftest import make_context, write_doc

ENGINES_OFF = """
[global.render]
math_engine = false
mermaid_engine = false

[global.reference]
url_check = false

[global.lint]
enabled = false

[global.content]
forbidden_words = ["WIP"]

[format]
markdownlint_fix = false
"""

RULE = "content.forbidden-word"


def suppression(tmp_path, text: str):
    """The parsed directives of one document written to disk."""
    return suppression_for(write_doc(tmp_path, "a.md", text))


def is_suppressed(sup, rule: str, line_0: int) -> bool:
    return sup.suppressed(rule, line_0)


class TestBlockScope:
    def test_disable_all_suppresses_from_its_line_on(self, tmp_path):
        sup = suppression(tmp_path, "<!-- md-check-disable -->\n\nWIP\n")
        assert is_suppressed(sup, RULE, 1)
        assert is_suppressed(sup, RULE, 2)

    def test_disable_covers_the_comment_own_line(self, tmp_path):
        sup = suppression(tmp_path, "WIP <!-- md-check-disable --> WIP\n")
        assert is_suppressed(sup, RULE, 0)

    def test_disable_with_exact_rule_id(self, tmp_path):
        sup = suppression(tmp_path, f"<!-- md-check-disable {RULE} -->\n\nWIP\n")
        assert is_suppressed(sup, RULE, 2)
        assert not is_suppressed(sup, "content.cjk-latin-spacing", 2)

    def test_disable_with_layer_prefix(self, tmp_path):
        sup = suppression(tmp_path, "<!-- md-check-disable content -->\n\nWIP\n")
        assert is_suppressed(sup, RULE, 2)
        assert not is_suppressed(sup, "reference.link-missing", 2)

    def test_enable_named_lifts_one_rule(self, tmp_path):
        text = f"<!-- md-check-disable content -->\n<!-- md-check-enable {RULE} -->\nWIP\n"
        sup = suppression(tmp_path, text)
        assert not is_suppressed(sup, RULE, 2)
        assert is_suppressed(sup, "content.required-title", 2)

    def test_enable_unnamed_clears_every_disable(self, tmp_path):
        text = "<!-- md-check-disable -->\n<!-- md-check-enable -->\nWIP\n"
        sup = suppression(tmp_path, text)
        assert not is_suppressed(sup, RULE, 2)

    def test_restore_returns_to_before_the_last_disable(self, tmp_path):
        text = (
            f"<!-- md-check-disable {RULE} -->\n"
            "<!-- md-check-disable -->\n"
            "<!-- md-check-restore -->\n"
            "WIP\n"
        )
        sup = suppression(tmp_path, text)
        # restore undoes the disable-all, the named disable stays in effect
        assert is_suppressed(sup, RULE, 3)
        assert not is_suppressed(sup, "content.required-title", 3)

    def test_restore_without_disable_is_a_noop(self, tmp_path):
        sup = suppression(tmp_path, "<!-- md-check-restore -->\nWIP\n")
        assert not is_suppressed(sup, RULE, 1)


class TestLineScope:
    def test_disable_next_line_scopes_one_line(self, tmp_path):
        text = "<!-- md-check-disable-next-line -->\nWIP\nWIP\n"
        sup = suppression(tmp_path, text)
        assert is_suppressed(sup, RULE, 1)
        assert not is_suppressed(sup, RULE, 2)

    def test_disable_line_scopes_the_comment_own_line(self, tmp_path):
        text = f"WIP <!-- md-check-disable-line {RULE} -->\nWIP\n"
        sup = suppression(tmp_path, text)
        assert is_suppressed(sup, RULE, 0)
        assert not is_suppressed(sup, RULE, 1)

    def test_line_scoped_directive_without_names_covers_every_rule(self, tmp_path):
        text = "<!-- md-check-disable-next-line -->\nWIP\n"
        sup = suppression(tmp_path, text)
        assert is_suppressed(sup, "render.math-adjacency", 1)


class TestParsingBoundaries:
    def test_comment_inside_a_fence_is_content(self, tmp_path):
        text = "```\n<!-- md-check-disable -->\n```\nWIP\n"
        sup = suppression(tmp_path, text)
        assert not is_suppressed(sup, RULE, 3)

    def test_comment_inside_indented_code_is_content(self, tmp_path):
        text = "text\n\n    <!-- md-check-disable -->\n\nWIP\n"
        sup = suppression(tmp_path, text)
        assert not is_suppressed(sup, RULE, 4)

    def test_comment_inside_frontmatter_is_content(self, tmp_path):
        text = "---\n# <!-- md-check-disable -->\ntitle: T\n---\nWIP\n"
        sup = suppression(tmp_path, text)
        assert not is_suppressed(sup, RULE, 4)

    def test_comment_inside_an_inline_code_span_is_content(self, tmp_path):
        text = "use `<!-- md-check-disable -->` often\nWIP\n"
        sup = suppression(tmp_path, text)
        assert not is_suppressed(sup, RULE, 1)

    def test_standalone_block_comment_counts(self, tmp_path):
        text = "<!-- md-check-disable -->\n\nWIP\n"
        sup = suppression(tmp_path, text)
        assert is_suppressed(sup, RULE, 2)

    def test_multiline_comment_directive_anchors_at_its_opener(self, tmp_path):
        text = "<!--\nmd-check-disable\n-->\nWIP\n"
        sup = suppression(tmp_path, text)
        assert is_suppressed(sup, RULE, 3)

    def test_ordinary_comment_prose_is_not_a_directive(self, tmp_path):
        for inner in (
            "md-check-disabled",
            "fix md-check-disable",
            "md-check-disable-unknown",
            "md-check-restore MD047",
            "markdownlint-disable",
        ):
            sup = suppression(tmp_path, f"<!-- {inner} -->\nWIP\n")
            assert not is_suppressed(sup, RULE, 1), inner

    def test_directive_in_a_math_block_is_content(self, tmp_path):
        text = "$$\n<!-- md-check-disable -->\n$$\nWIP\n"
        sup = suppression(tmp_path, text)
        assert not is_suppressed(sup, RULE, 3)


class TestApply:
    def test_apply_drops_suppressed_own_findings_and_keeps_lint(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "<!-- md-check-disable -->\nWIP\n")
        config = Config()
        config.content = ContentConfig(forbidden_words=[ForbiddenWordGroup(words=("WIP",))])
        own = content.check_documents([doc], make_context(tmp_path, config=config))
        lint = Finding(file="a.md", line=2, severity=Severity.WARN, rule="lint.MD047", message="x")
        kept = apply([*own, lint], [doc])
        assert [f.rule for f in kept] == ["lint.MD047"]

    def test_apply_passes_through_findings_without_a_document(self):
        finding = Finding(file="gone.md", line=1, severity=Severity.WARN, rule=RULE, message="x")
        assert apply([finding], []) == [finding]


def run_check(tmp_path, capsys, text: str) -> tuple[int, str]:
    """Run `mdc check` over one document with every engine off; return code and output."""
    doc = tmp_path / "doc.md"
    doc.write_text(text, encoding="utf-8")
    config = tmp_path / "test.toml"
    config.write_text(ENGINES_OFF, encoding="utf-8")
    code = main(["check", "--config", str(config), str(doc)])
    captured = capsys.readouterr()
    return code, captured.out


class TestCheckEndToEnd:
    def test_suppressed_finding_is_not_reported(self, tmp_path, capsys):
        code, out = run_check(tmp_path, capsys, "<!-- md-check-disable -->\nWIP\n")
        assert code == 0
        assert out.strip() == "0 errors"

    def test_disable_next_line_end_to_end(self, tmp_path, capsys):
        code, out = run_check(tmp_path, capsys, "<!-- md-check-disable-next-line -->\nWIP\nWIP\n")
        assert code == 0
        assert out.count(": warn:") == 1

    def test_unsuppressed_finding_still_reported(self, tmp_path, capsys):
        code, out = run_check(tmp_path, capsys, "WIP\n")
        assert code == 0
        assert "forbidden word 'WIP'" in out


class TestFormatGating:
    def _run_format(self, tmp_path, capsys, text: str) -> str:
        doc = tmp_path / "doc.md"
        doc.write_text(text, encoding="utf-8")
        config = tmp_path / "test.toml"
        config.write_text(ENGINES_OFF, encoding="utf-8")
        code = main(["format", "--config", str(config), str(doc)])
        assert code == 0
        capsys.readouterr()
        return doc.read_text(encoding="utf-8")

    def test_cjk_fix_skips_a_suppressed_line(self, tmp_path, capsys):
        text = "中文a\n<!-- md-check-disable-next-line content.cjk-latin-spacing -->\n中文b\n"
        result = self._run_format(tmp_path, capsys, text)
        assert (
            result
            == "中文 a\n<!-- md-check-disable-next-line content.cjk-latin-spacing -->\n中文b\n"
        )

    def test_cjk_fix_still_fixes_unsuppressed_lines(self, tmp_path, capsys):
        result = self._run_format(tmp_path, capsys, "中文a\n中文b\n")
        assert result == "中文 a\n中文 b\n"

    def test_block_disable_stops_cjk_fixing_after_it(self, tmp_path, capsys):
        text = "中文a\n<!-- md-check-disable content.cjk-latin-spacing -->\n中文b\n"
        result = self._run_format(tmp_path, capsys, text)
        assert result == "中文 a\n<!-- md-check-disable content.cjk-latin-spacing -->\n中文b\n"
