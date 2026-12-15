"""Inline-directive tests: HTML comments suppressing findings.

The state machine, parser, and fixer-side filter payload run against real
Documents; the end-to-end tests drive ``mdc check``/``mdc format`` with
every external tool off, so nothing here needs the npm runtime.
"""

from __future__ import annotations

import pytest

from md_check.cli import main
from md_check.config import Config, ForbiddenWordGroup
from md_check.document.directives import (
    apply,
    markdownlint_suppression,
    misplaced_file_verbs,
    suppression_for,
)
from md_check.finding import Finding, LoadedNames, Severity
from md_check.providers import content
from tests.conftest import make_context, write_doc

TOOLS_OFF = """
[global.render]
math_invalid = false
mermaid_invalid = false

[global.reference]
url_unreachable = false

[global.lint]
ignore = ["markdownlint"]

[global.content]
forbidden_word = { ban = ["WIP"] }

[format]
not_format = ["markdownlint"]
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

    def test_disable_with_the_all_pattern_covers_every_rule(self, tmp_path):
        # "all" in a directive means what it means in select/ignore lists;
        # it used to match no rule at all.
        sup = suppression(tmp_path, "<!-- md-check-disable all -->\n\nWIP\n")
        assert is_suppressed(sup, RULE, 2)
        assert is_suppressed(sup, "render.fence-unclosed", 2)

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

    def test_disable_after_named_enable_re_disables_the_rule(self, tmp_path):
        text = (
            f"<!-- md-check-disable {RULE} -->\n"
            f"<!-- md-check-enable {RULE} -->\n"
            "WIP\n"
            f"<!-- md-check-disable {RULE} -->\n"
            "WIP\n"
            "<!-- md-check-restore -->\n"
            "WIP\n"
        )
        sup = suppression(tmp_path, text)
        assert not is_suppressed(sup, RULE, 2)
        assert is_suppressed(sup, RULE, 4)
        assert not is_suppressed(sup, RULE, 6)

    def test_bare_disable_and_layer_disable_override_prior_named_enable(self, tmp_path):
        text = (
            "<!-- md-check-disable content -->\n"
            f"<!-- md-check-enable {RULE} -->\n"
            "WIP\n"
            "<!-- md-check-disable content -->\n"
            "WIP\n"
            "<!-- md-check-restore -->\n"
            "WIP\n"
            "<!-- md-check-disable -->\n"
            "WIP\n"
        )
        sup = suppression(tmp_path, text)
        assert not is_suppressed(sup, RULE, 2)
        assert is_suppressed(sup, RULE, 4)
        assert not is_suppressed(sup, RULE, 6)
        assert is_suppressed(sup, RULE, 8)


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
        # A directive is a one-line construct by grammar: a comment split
        # across lines is ordinary prose on both flows.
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
        config.content = {"forbidden_word": {"ban": [ForbiddenWordGroup(words=("WIP",))]}}
        own = content.check_documents([doc], make_context(tmp_path, config=config))
        markdownlint_finding = Finding(
            file=str(doc.path),
            line=1,
            severity=Severity.WARN,
            rule="markdownlint.MD047",
            message="x",
        )
        kept = apply([*own, markdownlint_finding], [doc])
        assert kept == []

    def test_apply_drops_a_named_markdownlint_finding_only_on_its_line(self, tmp_path):
        doc = write_doc(
            tmp_path,
            "a.md",
            "a   \n<!-- md-check-disable-next-line markdownlint.MD009 -->\nb   \nc   \n",
        )
        findings = [
            Finding(
                file=str(doc.path),
                line=n,
                severity=Severity.WARN,
                rule="markdownlint.MD009",
                message="x",
            )
            for n in (1, 3, 4)
        ]
        kept = apply(findings, [doc])
        assert [f.line for f in kept] == [1, 4]

    def test_apply_passes_through_findings_without_a_document(self):
        finding = Finding(file="gone.md", line=1, severity=Severity.WARN, rule=RULE, message="x")
        assert apply([finding], []) == [finding]


class TestAnchorReach:
    """Findings the line- and block-scoped verbs cannot reach.

    Every line- or block-scope verb acts from its own line forward, and
    such a comment inside frontmatter or a non-prose block is content —
    so findings anchored at the top of such a block are out of those
    verbs' reach; the same findings anchor later when the document starts
    with prose, and a disable placed before the block covers them. The
    file verb (TestFileVerb) is the reach for exactly these.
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
        # The math-invalid finding anchors at the block's opening line; a
        # directive after the closed block acts forward only.
        doc = write_doc(tmp_path, "a.md", "$$\nx\n$$\n<!-- md-check-disable -->\n")
        assert apply([self.finding(doc, "render.math-invalid", 1)], [doc])

    def test_opening_mermaid_fence_finding_is_out_of_reach(self, tmp_path):
        doc = write_doc(
            tmp_path, "a.md", "```mermaid\nflowchart TD\n```\n<!-- md-check-disable -->\n"
        )
        assert apply([self.finding(doc, "render.mermaid-invalid", 1)], [doc])

    def test_mid_document_block_finding_is_reachable(self, tmp_path):
        doc = write_doc(
            tmp_path, "a.md", "<!-- md-check-disable render.fence-unclosed -->\n```\nunclosed\n"
        )
        assert apply([self.finding(doc, "render.fence-unclosed", 2)], [doc]) == []


class TestFileVerb:
    """md-check-disable-file: whole-file scope, only at the top of the body."""

    def finding(self, doc, rule: str, line: int = 1) -> Finding:
        return Finding(
            file=str(doc.path), line=line, severity=Severity.WARN, rule=rule, message="x"
        )

    def test_first_line_covers_every_line(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "<!-- md-check-disable-file -->\nmore\n\nWIP\n")
        sup = suppression_for(doc)
        assert all(is_suppressed(sup, RULE, line) for line in (0, 1, 3))

    def test_blank_lines_may_precede_it(self, tmp_path):
        sup = suppression(tmp_path, "\n\n<!-- md-check-disable-file -->\ntext\n")
        assert is_suppressed(sup, RULE, 3)

    def test_named_file_verb_covers_only_its_rules(self, tmp_path):
        sup = suppression(tmp_path, "<!-- md-check-disable-file content -->\ntext\n")
        assert is_suppressed(sup, RULE, 0)
        assert not is_suppressed(sup, "render.fence-unclosed", 0)

    def test_no_enable_lifts_a_file_verb(self, tmp_path):
        sup = suppression(
            tmp_path,
            "<!-- md-check-disable-file content.forbidden-word -->\n"
            "<!-- md-check-enable -->\ntext\n",
        )
        assert is_suppressed(sup, RULE, 2)

    def test_stacked_file_verbs_all_count(self, tmp_path):
        # An opening run of file verbs: each one acts, blank lines between
        # them allowed.
        text = (
            "<!-- md-check-disable-file content -->\n\n"
            "<!-- md-check-disable-file render.fence-unclosed -->\n# T\n"
        )
        sup = suppression(tmp_path, text)
        assert is_suppressed(sup, RULE, 3)
        assert is_suppressed(sup, "render.fence-unclosed", 3)
        assert not is_suppressed(sup, "markdownlint.MD013", 3)

    def test_after_the_frontmatter_is_the_body_top(self, tmp_path):
        # The body opens after the closing delimiter; the verb sits at its
        # top and reaches the line-1 anchors the other verbs cannot.
        titled = write_doc(
            tmp_path,
            "c.md",
            "---\ntitle: x\n---\n\n<!-- md-check-disable-file content.required-title -->\n"
            "# Guide\n",
        )
        assert apply([self.finding(titled, "content.required-title")], [titled]) == []

    def test_below_a_heading_is_an_ordinary_comment(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "# T\n\n<!-- md-check-disable-file -->\nWIP\n")
        sup = suppression_for(doc)
        assert not is_suppressed(sup, RULE, 3)
        assert not is_suppressed(sup, RULE, 0)

    def test_after_an_ordinary_comment_is_inert(self, tmp_path):
        # Any other block before it ends the opening run.
        sup = suppression(tmp_path, "<!-- note -->\n<!-- md-check-disable-file -->\nWIP\n")
        assert not is_suppressed(sup, RULE, 2)

    def test_inside_a_fence_is_content(self, tmp_path):
        # A document opening with an unclosed fence has no body-top comment
        # position at all: the fence's opening line is the first non-blank
        # line, and everything after it is fence content.
        doc = write_doc(
            tmp_path, "a.md", "```\n<!-- md-check-disable-file render.fence-unclosed -->\n"
        )
        assert apply([self.finding(doc, "render.fence-unclosed")], [doc]) != []

    def test_inside_a_closed_fence_is_content(self, tmp_path):
        sup = suppression(tmp_path, "```\n<!-- md-check-disable-file -->\n```\nWIP\n")
        assert not is_suppressed(sup, RULE, 3)

    def test_inside_frontmatter_is_data(self, tmp_path):
        sup = suppression(tmp_path, "---\n<!-- md-check-disable-file -->\n---\ntext\n")
        assert not is_suppressed(sup, RULE, 3)

    def test_before_a_delimiter_block_still_counts(self, tmp_path):
        # A comment ahead of the ``---`` lines means the document has no
        # frontmatter at all (the block must open the file for every
        # renderer): the verb is the body's first line and counts, and the
        # ``---`` lines parse as a setext heading underline, not data.
        doc = write_doc(
            tmp_path, "a.md", "<!-- md-check-disable-file -->\n---\ntitle: x\n---\nWIP\n"
        )
        assert doc.frontmatter_range is None
        assert is_suppressed(suppression_for(doc), RULE, 4)

    def test_unclosed_frontmatter_opener_is_skipped_not_the_body(self, tmp_path):
        # An unclosed block leaves only its opener line excluded; the
        # lines after it are ordinary Markdown, so a verb there is the
        # body's top and counts.
        sup = suppression(tmp_path, "---\n<!-- md-check-disable-file -->\ntitle: x\n")
        assert is_suppressed(sup, RULE, 2)

    def test_inside_an_inline_code_span_is_content(self, tmp_path):
        sup = suppression(tmp_path, "note `<!-- md-check-disable-file -->` here\nWIP\n")
        assert not is_suppressed(sup, RULE, 1)

    def test_payload_carries_the_file_verb_as_every_line(self, tmp_path):
        payload = markdownlint_suppression(
            write_doc(
                tmp_path, "a.md", "<!-- md-check-disable-file markdownlint.MD010 -->\ntext\n"
            ),
            ("MD009", "MD010"),
        )
        assert payload == {"MD010": True}

    def test_a_tag_in_a_directive_covers_every_rule_carrying_it(self, tmp_path):
        # A markdownlint tag is a rule pattern here as in select/ignore lists.
        sup = suppression(tmp_path, "<!-- md-check-disable-next-line whitespace -->\nx   \n")
        assert is_suppressed(sup, "markdownlint.MD009", 1)
        assert is_suppressed(sup, "markdownlint.MD010", 1)
        assert not is_suppressed(sup, "markdownlint.MD013", 1)
        sup = suppression(tmp_path, "<!-- md-check-disable markdownlint.whitespace -->\nx   \n")
        assert is_suppressed(sup, "markdownlint.MD038", 0)

    def test_an_enable_narrows_a_tag_disable_to_its_rules(self, tmp_path):
        # `enable` naming one rule inside a disabled tag re-admits that rule
        # alone; a tag-level enable lifts the tag's whole disable.
        sup = suppression(
            tmp_path, "<!-- md-check-disable whitespace -->\n<!-- md-check-enable MD009 -->\nx   \n"
        )
        assert not is_suppressed(sup, "markdownlint.MD009", 2)
        assert is_suppressed(sup, "markdownlint.MD010", 2)
        sup = suppression(
            tmp_path,
            "<!-- md-check-disable markdownlint.whitespace -->\n<!-- md-check-enable whitespace -->\nx   \n",
        )
        assert not is_suppressed(sup, "markdownlint.MD009", 2)

    def test_a_custom_tag_is_known_once_the_rules_load(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "<!-- md-check-disable-next-line fruit -->\na banana\n")
        loaded = LoadedNames(rules=("no-banana",), tags={"fruit": ("no-banana",)})
        assert not suppression_for(doc).suppressed("markdownlint.no-banana", 1)
        assert suppression_for(doc, loaded=loaded).suppressed("markdownlint.no-banana", 1)
        assert markdownlint_suppression(doc, ("no-banana",), loaded=loaded) == {
            "no-banana": [[1, 2]]
        }

    def test_an_alias_in_a_directive_covers_its_rule(self, tmp_path):
        doc = write_doc(
            tmp_path,
            "a.md",
            "<!-- md-check-disable-next-line line-length -->\n"
            "<!-- md-check-disable-next-line markdownlint.no-hard-tabs -->\nx\n",
        )
        sup = suppression_for(doc)
        assert is_suppressed(sup, "markdownlint.MD013", 1)  # line 0's directive covers line 1
        assert is_suppressed(sup, "markdownlint.MD010", 2)  # line 1's directive covers line 2
        assert not is_suppressed(sup, "markdownlint.MD009", 1)
        # A loaded custom rule's alias names the rule too.
        doc = write_doc(tmp_path, "b.md", "<!-- md-check-disable-next-line banana -->\na banana\n")
        loaded = LoadedNames(rules=("no-banana",), aliases={"banana": "no-banana"})
        assert not suppression_for(doc).suppressed("markdownlint.no-banana", 1)
        assert suppression_for(doc, loaded=loaded).suppressed("markdownlint.no-banana", 1)

    def test_payload_omits_a_misplaced_file_verb(self, tmp_path):
        # The fix-side filter sees exactly the verbs the check side does.
        payload = markdownlint_suppression(
            write_doc(tmp_path, "a.md", "# T\n<!-- md-check-disable-file markdownlint.MD010 -->\n"),
            ("MD009", "MD010"),
        )
        assert payload == {}


class TestMisplacedFileVerb:
    """A rendered file verb outside the body top is reported, never honored."""

    def misplaced(self, tmp_path, text: str) -> list[tuple[int, int]]:
        return misplaced_file_verbs(write_doc(tmp_path, "a.md", text))

    def test_below_a_heading_is_reported_at_its_position(self, tmp_path):
        assert self.misplaced(
            tmp_path, "# T\n\ntext <!-- md-check-disable-file markdownlint -->\n"
        ) == [(2, 5)]

    def test_after_an_ordinary_comment_is_reported(self, tmp_path):
        assert self.misplaced(tmp_path, "<!-- note -->\n<!-- md-check-disable-file -->\n") == [
            (1, 0)
        ]

    def test_verb_at_the_body_top_is_not_reported(self, tmp_path):
        assert self.misplaced(tmp_path, "<!-- md-check-disable-file -->\n\n# T\n\nx\n") == []

    def test_stacked_verbs_at_the_body_top_are_not_reported(self, tmp_path):
        text = "<!-- md-check-disable-file content -->\n\n<!-- md-check-disable-file -->\nx\n"
        assert self.misplaced(tmp_path, text) == []

    def test_verb_after_the_frontmatter_is_not_reported(self, tmp_path):
        assert (
            self.misplaced(tmp_path, "---\ntitle: x\n---\n<!-- md-check-disable-file -->\n") == []
        )

    def test_verb_inside_a_fence_is_content_not_reported(self, tmp_path):
        # Documentation shows the verb in code fences; it is not a directive.
        assert self.misplaced(tmp_path, "# T\n\n```\n<!-- md-check-disable-file -->\n```\n") == []

    def test_verb_inside_indented_code_is_content_not_reported(self, tmp_path):
        assert self.misplaced(tmp_path, "# T\n\n    <!-- md-check-disable-file -->\n") == []

    def test_verb_inside_an_inline_code_span_is_not_reported(self, tmp_path):
        assert self.misplaced(tmp_path, "use `<!-- md-check-disable-file -->` here\n") == []

    def test_verb_inside_frontmatter_is_not_reported(self, tmp_path):
        assert self.misplaced(tmp_path, "---\n<!-- md-check-disable-file -->\n---\nx\n") == []

    def test_verb_split_across_lines_is_not_reported(self, tmp_path):
        assert self.misplaced(tmp_path, "# T\n<!--\nmd-check-disable-file\n-->\n") == []

    def test_indented_verb_on_line_one_is_code_neither_verb_nor_finding(self, tmp_path):
        # Four spaces of indent make an indented code block: the comment is
        # not rendered, so it is content — it neither acts nor is reported.
        doc = write_doc(tmp_path, "a.md", "    <!-- md-check-disable-file -->\nWIP\n")
        assert not is_suppressed(suppression_for(doc), RULE, 1)
        assert misplaced_file_verbs(doc) == []

    def test_indented_code_on_line_one_ends_the_opening_run(self, tmp_path):
        # The body's first non-blank line is code, not a file verb: the verb
        # after it is outside the opening run — inert and reported.
        doc = write_doc(tmp_path, "a.md", "    code\n<!-- md-check-disable-file -->\nWIP\n")
        assert not is_suppressed(suppression_for(doc), RULE, 2)
        assert misplaced_file_verbs(doc) == [(1, 0)]


class TestLintSuppression:
    """The fixer-side suppression payload: the check side's own verdicts, per
    rule — ``True`` where a rule is suppressed at every line, else the
    half-open 0-based ``[start, end]`` line spans where it is; a rule no
    directive suppresses is absent. The verdicts are computed by the one
    state machine both flows read, so the fix-side filter is the check-side
    filter by construction (``test_the_payload_agrees_with_the_check_side_line_by_line``)."""

    RULES = ("MD009", "MD010", "MD013")

    def payload(self, tmp_path, text: str) -> dict:
        return markdownlint_suppression(write_doc(tmp_path, "a.md", text), self.RULES)

    def test_document_without_directives_is_empty(self, tmp_path):
        assert self.payload(tmp_path, "# T\n\ntext\n") == {}

    def test_bare_disable_spans_to_the_end_of_the_document(self, tmp_path):
        # ``True`` is the file verb's alone: a block disable runs from its line.
        assert self.payload(tmp_path, "<!-- md-check-disable -->\ntext\n") == {
            "MD009": [[0, 2]],
            "MD010": [[0, 2]],
            "MD013": [[0, 2]],
        }

    def test_a_file_verb_is_every_line(self, tmp_path):
        # A named file verb covers the rules it names alone; an unnamed one
        # covers every rule in play.
        named = self.payload(tmp_path, "<!-- md-check-disable-file MD010 -->\ntext\n")
        assert named == {"MD010": True}
        every = self.payload(tmp_path, "<!-- md-check-disable-file -->\ntext\n")
        assert every == {"MD009": True, "MD010": True, "MD013": True}

    def test_named_disable_spans_from_its_line_on(self, tmp_path):
        text = "text\n<!-- md-check-disable markdownlint.MD010 -->\n\ttab\n"
        assert self.payload(tmp_path, text) == {"MD010": [[1, 3]]}

    def test_own_rule_directives_suppress_no_markdownlint_rule(self, tmp_path):
        # The verdicts are judged against the rules in play: an own-layer
        # pattern names none of them.
        assert self.payload(tmp_path, "<!-- md-check-disable content -->\ntext\n") == {}

    def test_named_enable_under_a_bare_disable_punches_a_hole(self, tmp_path):
        payload = self.payload(
            tmp_path, "<!-- md-check-disable -->\n<!-- md-check-enable MD013 -->\ntext\n"
        )
        assert payload == {"MD009": [[0, 3]], "MD010": [[0, 3]], "MD013": [[0, 1]]}

    def test_restore_returns_to_the_outer_state(self, tmp_path):
        payload = self.payload(
            tmp_path,
            "<!-- md-check-disable MD010 -->\n"
            "<!-- md-check-disable -->\n"
            "<!-- md-check-restore -->\n",
        )
        assert payload == {"MD009": [[1, 2]], "MD010": [[0, 3]], "MD013": [[1, 2]]}

    def test_line_scoped_verbs_span_their_line_alone(self, tmp_path):
        payload = self.payload(
            tmp_path,
            "<!-- md-check-disable-next-line MD009 -->\nWIP\n\nx <!-- md-check-disable-line -->\n",
        )
        assert payload == {"MD009": [[1, 2], [3, 4]], "MD010": [[3, 4]], "MD013": [[3, 4]]}

    def test_enable_unnamed_closes_the_span(self, tmp_path):
        payload = self.payload(
            tmp_path,
            "<!-- md-check-disable markdownlint -->\ntext\n<!-- md-check-enable -->\ntext\n",
        )
        assert payload == {"MD009": [[0, 2]], "MD010": [[0, 2]], "MD013": [[0, 2]]}

    def test_overlapping_spans_merge(self, tmp_path):
        # A next-line disable and a block disable on the same line cover
        # overlapping spans: they read as one.
        payload = self.payload(
            tmp_path,
            "<!-- md-check-disable-next-line MD009 -->\n<!-- md-check-disable MD009 -->\nx\n",
        )
        assert payload == {"MD009": [[1, 3]]}

    @pytest.mark.parametrize(
        "text",
        [
            "# T\n\ntext\n",
            "<!-- md-check-disable -->\na\n<!-- md-check-enable MD013 -->\nb\n"
            "<!-- md-check-restore -->\nc\n",
            "<!-- md-check-disable markdownlint -->\nx\n<!-- md-check-disable-next-line -->\ny\n",
            "a <!-- md-check-disable-line MD009 -->\n<!-- md-check-disable MD010 -->\nb\n"
            "<!-- md-check-enable markdownlint.MD010 -->\nc\n",
            "<!-- md-check-disable-file markdownlint.MD013 -->\n<!-- md-check-disable MD009 -->\nx\n",
            "---\nt: x\n---\n<!-- md-check-disable-next-line MD009 -->\nx\n",
        ],
    )
    def test_the_payload_agrees_with_the_check_side_line_by_line(self, tmp_path, text):
        doc = write_doc(tmp_path, "a.md", text)
        payload = markdownlint_suppression(doc, self.RULES)
        suppression = suppression_for(doc)
        for name in self.RULES:
            expected = {
                line
                for line in range(len(doc.lines))
                if suppression.suppressed(f"markdownlint.{name}", line)
            }
            where = payload.get(name, [])
            covered = (
                set(range(len(doc.lines)))
                if where is True
                else {line for start, end in where for line in range(start, end)}
            )
            assert covered == expected, (name, text)


def run_check(tmp_path, capsys, text: str) -> tuple[int, str]:
    """Run `mdc check` over one document with every external tool off; return code and output."""
    doc = tmp_path / "doc.md"
    doc.write_text(text, encoding="utf-8", newline="\n")
    config = tmp_path / "test.toml"
    config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")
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

    def test_misplaced_file_verb_is_reported_and_inert(self, tmp_path, capsys):
        code, out = run_check(tmp_path, capsys, "WIP\n<!-- md-check-disable-file -->\nWIP\n")
        assert code == 0
        assert out.count("forbidden word 'WIP'") == 2  # the misplaced verb suppresses nothing
        reported = [line for line in out.splitlines() if "content.directive-misplaced" in line]
        assert len(reported) == 1
        assert ":2:" in reported[0]

    def test_misplaced_file_verb_report_switches_off(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n<!-- md-check-disable-file -->\n", encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(
            TOOLS_OFF.replace(
                'forbidden_word = { ban = ["WIP"] }',
                'forbidden_word = { ban = ["WIP"] }\ndirective_misplaced = false',
            ),
            encoding="utf-8",
            newline="\n",
        )
        code = main(["check", "--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 0
        assert "directive-misplaced" not in out


class TestFormatGating:
    def _run_format(self, tmp_path, capsys, text: str) -> str:
        doc = tmp_path / "doc.md"
        doc.write_text(text, encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")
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

    def test_file_verb_stops_cjk_fixing_whole_file(self, tmp_path, capsys):
        text = "<!-- md-check-disable-file content.cjk-latin-spacing -->\n中文a\n中文b\n"
        result = self._run_format(tmp_path, capsys, text)
        assert result == text

    def test_misplaced_file_verb_leaves_cjk_fixing_on(self, tmp_path, capsys):
        # Below the body's top the comment is ordinary: the fix runs.
        text = "中文a\n<!-- md-check-disable-file content.cjk-latin-spacing -->\n中文b\n"
        result = self._run_format(tmp_path, capsys, text)
        assert (
            result == "中文 a\n<!-- md-check-disable-file content.cjk-latin-spacing -->\n中文 b\n"
        )

    def test_file_verb_skips_the_frontmatter_rewrite(self, tmp_path, capsys):
        # The whole-block fix has no per-line scale; only the file verb
        # suppresses it — a suppressed finding is exactly an unfixed one.
        text = '+++\ntitle = "T"\n+++\n<!-- md-check-disable-file content.frontmatter-dialect -->\n'
        doc = tmp_path / "doc.md"
        doc.write_text(text, encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(
            TOOLS_OFF.replace(
                'forbidden_word = { ban = ["WIP"] }',
                'forbidden_word = { ban = ["WIP"] }\nfrontmatter_dialect = { expected = "yaml" }',
            ),
            encoding="utf-8",
            newline="\n",
        )
        code = main(["format", "--config", str(config), str(doc)])
        assert code == 0
        capsys.readouterr()
        assert doc.read_text(encoding="utf-8") == text
