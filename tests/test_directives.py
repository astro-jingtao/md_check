"""Inline-directive tests: HTML comments suppressing findings.

The state machine, parser, and engine translation run against real
Documents; the end-to-end tests drive ``mdc check``/``mdc format`` with
every engine off, so nothing here needs the npm runtime.
"""

from __future__ import annotations

from md_check.cli import main
from md_check.config import Config, ContentConfig, ForbiddenWordGroup
from md_check.directives import apply, restore_translations, suppression_for, translate_for_engine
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

    def test_multiline_comment_is_prose_not_a_directive(self, tmp_path):
        # The engine reads its own comments line by line, so a directive a
        # comment split across lines could not gate the fixer; md-check
        # makes such a comment ordinary prose on both flows.
        text = "<!--\nmd-check-disable\n-->\nWIP\n"
        sup = suppression(tmp_path, text)
        assert not is_suppressed(sup, RULE, 3)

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
    def test_apply_drops_suppressed_findings_of_every_layer(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "<!-- md-check-disable -->\nWIP\n")
        config = Config()
        config.content = ContentConfig(forbidden_words=[ForbiddenWordGroup(words=("WIP",))])
        own = content.check_documents([doc], make_context(tmp_path, config=config))
        lint = Finding(
            file=str(doc.path), line=1, severity=Severity.WARN, rule="lint.MD047", message="x"
        )
        kept = apply([*own, lint], [doc])
        assert kept == []

    def test_apply_drops_a_named_lint_finding_only_on_its_line(self, tmp_path):
        doc = write_doc(
            tmp_path, "a.md", "a   \n<!-- md-check-disable-next-line lint.MD009 -->\nb   \nc   \n"
        )
        findings = [
            Finding(
                file=str(doc.path), line=n, severity=Severity.WARN, rule="lint.MD009", message="x"
            )
            for n in (1, 3, 4)
        ]
        kept = apply(findings, [doc])
        assert [f.line for f in kept] == [1, 4]

    def test_apply_passes_through_findings_without_a_document(self):
        finding = Finding(file="gone.md", line=1, severity=Severity.WARN, rule=RULE, message="x")
        assert apply([finding], []) == [finding]


class TestAnchorReach:
    """Findings anchored where no renderable comment can precede them.

    Every directive verb acts from its own line forward, and a comment
    inside frontmatter or a non-prose block is content — so findings
    anchored at the top of such a block are out of reach; the same
    findings anchor later when the document starts with prose, and a
    disable placed before the block covers them.
    """

    def finding(self, doc, rule: str, line: int) -> Finding:
        return Finding(
            file=str(doc.path), line=line, severity=Severity.WARN, rule=rule, message="x"
        )

    def test_frontmatter_anchored_finding_is_out_of_reach(self, tmp_path):
        # The three frontmatter rules anchor at line 1 or inside the block;
        # the first renderable comment can only sit after the block closes.
        doc = write_doc(tmp_path, "a.md", "---\ntitle: x\n---\n\n<!-- md-check-disable -->\ntext\n")
        for rule in (
            "content.frontmatter-invalid",
            "content.frontmatter-dialect",
            "content.frontmatter-missing-key",
        ):
            assert apply([self.finding(doc, rule, 1)], [doc])

    def test_required_title_missing_with_frontmatter_is_out_of_reach(self, tmp_path):
        # The missing-title variant anchors at line 1: with frontmatter
        # that line is the opening delimiter, itself excluded.
        doc = write_doc(
            tmp_path,
            "a.md",
            "---\ntitle: x\n---\n<!-- md-check-disable-line content.required-title -->\n# Guide\n",
        )
        assert apply([self.finding(doc, "content.required-title", 1)], [doc])

    def test_required_title_missing_without_frontmatter_is_reachable(self, tmp_path):
        doc = write_doc(
            tmp_path, "a.md", "<!-- md-check-disable-line content.required-title -->\n# Guide\n"
        )
        assert apply([self.finding(doc, "content.required-title", 1)], [doc]) == []

    def test_opening_unclosed_fence_finding_is_out_of_reach(self, tmp_path):
        # The fence's opening line belongs to the excluded block, and the
        # unclosed fence swallows every later comment as content.
        doc = write_doc(tmp_path, "a.md", "```\nunclosed\n<!-- md-check-disable -->\n")
        assert apply([self.finding(doc, "render.fence-unclosed", 1)], [doc])

    def test_opening_math_block_finding_is_out_of_reach(self, tmp_path):
        # The math-katex finding anchors at the block's opening line; a
        # directive after the closed block acts forward only.
        doc = write_doc(tmp_path, "a.md", "$$\nx\n$$\n<!-- md-check-disable -->\n")
        assert apply([self.finding(doc, "render.math-katex", 1)], [doc])

    def test_opening_mermaid_fence_finding_is_out_of_reach(self, tmp_path):
        doc = write_doc(
            tmp_path, "a.md", "```mermaid\nflowchart TD\n```\n<!-- md-check-disable -->\n"
        )
        assert apply([self.finding(doc, "render.mermaid-syntax", 1)], [doc])

    def test_mid_document_block_finding_is_reachable(self, tmp_path):
        doc = write_doc(
            tmp_path, "a.md", "<!-- md-check-disable render.fence-unclosed -->\n```\nunclosed\n"
        )
        assert apply([self.finding(doc, "render.fence-unclosed", 2)], [doc]) == []


class TestEngineTranslation:
    """The fixer-side sibling text: directives native, engine literals inert."""

    def translated(self, tmp_path, text: str) -> tuple[str, str, list[tuple[str, str]]]:
        """(original, sibling text, restore pairs) for one document."""
        doc = write_doc(tmp_path, "a.md", text)
        sibling, pairs = translate_for_engine(doc)
        return text, sibling, pairs

    def test_own_rule_directive_is_not_translated(self, tmp_path):
        text, sibling, pairs = self.translated(
            tmp_path, "<!-- md-check-disable content.forbidden-word -->\nWIP\n"
        )
        assert sibling == text
        assert pairs == []

    def test_named_disable_translates_to_the_engine_spelling(self, tmp_path):
        text, sibling, pairs = self.translated(
            tmp_path, "<!-- md-check-disable lint.MD010 -->\n\ttab\n"
        )
        assert "<!-- markdownlint-disable MD010 -->" in sibling
        assert "md-check-" not in sibling
        assert restore_translations(sibling, pairs) == text

    def test_bare_and_layer_disable_translates_to_the_whole_engine(self, tmp_path):
        for directive in ("<!-- md-check-disable -->", "<!-- md-check-disable lint -->"):
            text, sibling, pairs = self.translated(tmp_path, f"{directive}\n")
            assert "<!-- markdownlint-disable -->" in sibling, directive
            assert restore_translations(sibling, pairs) == text

    def test_line_scoped_verbs_translate(self, tmp_path):
        text, sibling, pairs = self.translated(
            tmp_path, "<!-- md-check-disable-next-line MD009 -->\nkept   \n"
        )
        assert "<!-- markdownlint-disable-next-line MD009 -->" in sibling
        assert restore_translations(sibling, pairs) == text

    def test_named_enable_under_a_bare_disable_translates(self, tmp_path):
        text, sibling, pairs = self.translated(
            tmp_path, "<!-- md-check-disable -->\n<!-- md-check-enable MD013 -->\n"
        )
        assert "<!-- markdownlint-disable -->" in sibling
        assert "<!-- markdownlint-enable MD013 -->" in sibling
        assert restore_translations(sibling, pairs) == text

    def test_restore_replays_the_remaining_state(self, tmp_path):
        # The engine's own restore is a single capture slot, not a stack, so
        # a restore is replayed as the state it restores to: clear, then
        # re-disable what stays off.
        text, sibling, pairs = self.translated(
            tmp_path,
            "<!-- md-check-disable MD010 -->\n"
            "<!-- md-check-disable -->\n"
            "<!-- md-check-restore -->\n",
        )
        assert (
            sibling.splitlines()[2]
            == "<!-- markdownlint-enable --><!-- markdownlint-disable MD010 -->"
        )
        assert restore_translations(sibling, pairs) == text

    def test_restore_to_all_on_clears_the_engine(self, tmp_path):
        text, sibling, pairs = self.translated(
            tmp_path, "<!-- md-check-disable MD010 -->\n<!-- md-check-restore -->\n"
        )
        assert sibling.splitlines()[1] == "<!-- markdownlint-enable -->"
        assert restore_translations(sibling, pairs) == text

    def test_literal_engine_comments_are_neutralized_everywhere(self, tmp_path):
        # The engine's own scan is a raw line regex — code spans and fences
        # included — so every literal is neutralized, in prose and code
        # alike, and restored after the fixer runs.
        text = (
            "# T\n\n"
            "<!-- markdownlint-disable MD047 -->\n"
            "text `<!-- markdownlint-disable MD013 -->` more\n\n"
            "```\n<!-- markdownlint-disable MD009 -->\n```\n"
        )
        _, sibling, pairs = self.translated(tmp_path, text)
        assert "markdownlint-" not in sibling
        assert sibling.count("markdownlint") == 3
        assert restore_translations(sibling, pairs) == text

    def test_directive_inside_a_code_span_is_not_translated(self, tmp_path):
        text = "use `<!-- md-check-disable lint.MD010 -->` often\n"
        _, sibling, pairs = self.translated(tmp_path, text)
        assert sibling == text
        assert pairs == []

    def test_identical_translations_restore_their_own_originals(self, tmp_path):
        # lint.MD010 and MD010 both translate to the same native comment;
        # occurrences restore leftmost-first, one per recorded original.
        text = "<!-- md-check-disable lint.MD010 -->\nx\n<!-- md-check-disable MD010 -->\n"
        _, sibling, pairs = self.translated(tmp_path, text)
        assert restore_translations(sibling, pairs) == text

    def test_translation_never_moves_a_line(self, tmp_path):
        text = "# T\n\n<!-- md-check-disable-next-line MD009 -->\nkept   \ngone   \n"
        _, sibling, _ = self.translated(tmp_path, text)
        assert len(sibling.splitlines()) == len(text.splitlines())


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
