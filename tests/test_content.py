"""Content provider tests: frontmatter, required titles, forbidden words, alt length."""

from __future__ import annotations

from md_check.config import (
    Config,
    ContentConfig,
    ContentOverrides,
    ForbiddenWordGroup,
    FrontmatterConfig,
    PerFileRules,
    RequiredTitle,
)
from md_check.finding import Finding, Severity
from md_check.providers import content
from tests.conftest import make_context, write_doc


def ban(*words, title: str | None = None, message: str | None = None) -> list[ForbiddenWordGroup]:
    """One forbidden-word group of the given words, scope, and message."""
    return [ForbiddenWordGroup(words=words, title=title, message=message)]


def ban_re(
    *patterns: str, title: str | None = None, message: str | None = None
) -> list[ForbiddenWordGroup]:
    """One forbidden-pattern group of the given regex sources, scope, message."""
    return [ForbiddenWordGroup(words=(), patterns=patterns, title=title, message=message)]


def check(tmp_path, text: str, content_cfg: ContentConfig | None = None) -> list[tuple[str, str]]:
    """Run the content provider over one document; return (rule, message)."""
    return [(f.rule, f.message) for f in check_findings(tmp_path, text, content_cfg)]


def check_findings(tmp_path, text: str, content_cfg: ContentConfig | None = None) -> list[Finding]:
    """Run the content provider over one document; return the findings."""
    config = Config()
    if content_cfg is not None:
        config.content = content_cfg
    doc = write_doc(tmp_path, "a.md", text)
    return content.check_documents([doc], make_context(tmp_path, config=config))


class TestFrontmatter:
    def test_valid_frontmatter_passes(self, tmp_path):
        result = check(tmp_path, "---\ntitle: T\n---\n\n# H\n")
        assert result == []

    def test_missing_required_key_warns(self, tmp_path):
        cfg = ContentConfig(frontmatter=FrontmatterConfig(required=["title", "order"]))
        result = check(tmp_path, "---\ntitle: T\n---\n", cfg)
        assert [r for r, _ in result] == ["content.frontmatter-missing-key"]
        assert "order" in result[0][1]

    def test_unclosed_frontmatter_warns(self, tmp_path):
        assert [r for r, _ in check(tmp_path, "---\ntitle: T\n")] == ["content.frontmatter-invalid"]

    def test_invalid_yaml_warns(self, tmp_path):
        result = check(tmp_path, "---\n: :\n[]\n---\n")
        assert [r for r, _ in result] == ["content.frontmatter-invalid"]
        assert "YAML" in result[0][1]

    def test_invalid_yaml_anchors_at_error_line(self, tmp_path):
        findings = check_findings(tmp_path, "---\ntitle: T\nbad: [unclosed\n---\n")
        assert findings[0].rule == "content.frontmatter-invalid"
        assert findings[0].line == 3  # the flow-sequence error is on body line 2
        assert "expected" in findings[0].message

    def test_non_mapping_frontmatter_warns(self, tmp_path):
        result = check(tmp_path, "---\n- a\n- b\n---\n")
        assert [r for r, _ in result] == ["content.frontmatter-invalid"]
        assert "mapping" in result[0][1]

    def test_empty_frontmatter_reports_all_required(self, tmp_path):
        cfg = ContentConfig(frontmatter=FrontmatterConfig(required=["title"]))
        assert [r for r, _ in check(tmp_path, "---\n---\n", cfg)] == [
            "content.frontmatter-missing-key"
        ]

    def test_no_frontmatter_no_required_error(self, tmp_path):
        cfg = ContentConfig(frontmatter=FrontmatterConfig(required=["title"]))
        assert check(tmp_path, "# Plain\n", cfg) == []


class TestRequiredTitles:
    def test_disabled_by_default(self, tmp_path):
        assert check(tmp_path, "# Guide\n") == []

    def test_missing_title_flagged(self, tmp_path):
        cfg = ContentConfig(required_titles=[RequiredTitle(title="Installation")])
        result = check(tmp_path, "# Guide\n", cfg)
        assert result == [("content.required-title", "required title 'Installation' is missing")]

    def test_present_title_passes(self, tmp_path):
        cfg = ContentConfig(required_titles=[RequiredTitle(title="Usage")])
        assert check(tmp_path, "# Guide\n\n## Usage\n", cfg) == []

    def test_level_constraint_passes(self, tmp_path):
        cfg = ContentConfig(required_titles=[RequiredTitle(title="Usage", level=2)])
        assert check(tmp_path, "# Guide\n\n## Usage\n", cfg) == []

    def test_wrong_level_flagged_at_heading_line(self, tmp_path):
        cfg = ContentConfig(required_titles=[RequiredTitle(title="Usage", level=2)])
        findings = check_findings(tmp_path, "# Guide\n\n### Usage\n", cfg)
        assert findings[0].rule == "content.required-title"
        assert findings[0].line == 3
        assert "must be at level 2" in findings[0].message

    def test_parent_constraint_passes(self, tmp_path):
        cfg = ContentConfig(required_titles=[RequiredTitle(title="Usage", parent="Guide")])
        assert check(tmp_path, "# Guide\n\n## Usage\n", cfg) == []

    def test_parent_is_transitive(self, tmp_path):
        cfg = ContentConfig(required_titles=[RequiredTitle(title="Install", parent="Guide")])
        assert check(tmp_path, "# Guide\n\n## Setup\n\n### Install\n", cfg) == []

    def test_missing_parent_flagged(self, tmp_path):
        cfg = ContentConfig(required_titles=[RequiredTitle(title="Usage", parent="Guide")])
        result = check(tmp_path, "# Other\n\n## Usage\n", cfg)
        assert result == [
            ("content.required-title", "required title 'Usage' is not nested under 'Guide'")
        ]

    def test_any_occurrence_satisfies(self, tmp_path):
        cfg = ContentConfig(required_titles=[RequiredTitle(title="Setup", level=3)])
        assert check(tmp_path, "## Setup\n\n# Other\n\n### Setup\n", cfg) == []

    def test_title_with_brackets_that_are_no_link(self, tmp_path):
        # The heading text keeps the brackets the link syntax did not
        # consume, so the exact match sees them too.
        cfg = ContentConfig(required_titles=[RequiredTitle(title="[not a link] x")])
        assert check(tmp_path, "# [not a link] x\n", cfg) == []
        assert [r for r, _ in check(tmp_path, "# not a link] x\n", cfg)] == [
            "content.required-title"
        ]


class TestForbiddenWords:
    def test_word_in_prose_flagged_with_position(self, tmp_path):
        cfg = ContentConfig(forbidden_words=ban("TODO"))
        result = check(tmp_path, "some TODO here\n", cfg)
        assert [r for r, _ in result] == ["content.forbidden-word"]
        assert "TODO" in result[0][1]

    def test_word_in_code_block_ignored(self, tmp_path):
        cfg = ContentConfig(forbidden_words=ban("TODO"))
        assert check(tmp_path, "```\nTODO\n```\n", cfg) == []

    def test_word_in_inline_code_ignored(self, tmp_path):
        cfg = ContentConfig(forbidden_words=ban("TODO"))
        assert check(tmp_path, "use `TODO` macro\n", cfg) == []

    def test_word_in_inline_math_ignored(self, tmp_path):
        cfg = ContentConfig(forbidden_words=ban("TODO"))
        assert check(tmp_path, "fix $TODO x$ now\n", cfg) == []

    def test_word_in_frontmatter_ignored(self, tmp_path):
        cfg = ContentConfig(forbidden_words=ban("title"))
        assert check(tmp_path, "---\ntitle: T\n---\n", cfg) == []

    def test_word_in_visible_html_block_flagged(self, tmp_path):
        # A <div>-wrapped body is visible authored text; content rules
        # read it (CommonMark does not parse it, but the reader sees it).
        cfg = ContentConfig(forbidden_words=ban("TODO"))
        findings = check_findings(tmp_path, "<div>\nTODO inside\n</div>\n", cfg)
        assert [(f.rule, f.line) for f in findings] == [("content.forbidden-word", 2)]

    def test_word_in_opaque_html_block_ignored(self, tmp_path):
        # script/style/textarea bodies, comments, declarations, PI, CDATA:
        # invisible or preformatted content no rule reads.
        cfg = ContentConfig(forbidden_words=ban("TODO"))
        assert (
            check(
                tmp_path,
                "<script>\nvar TODO = 1;\n</script>\n\n<!-- TODO -->\n\n"
                "<style>\n.todo {}\n</style>\n",
                cfg,
            )
            == []
        )

    def test_multiple_occurrences_each_flagged(self, tmp_path):
        cfg = ContentConfig(forbidden_words=ban("FIXME"))
        assert len(check(tmp_path, "a FIXME b\n\nc FIXME d\n", cfg)) == 2

    def test_cjk_boundary_in_visible_html_block_flagged(self, tmp_path):
        findings = check_findings(tmp_path, "<div>\n中文a\n</div>\n")
        assert [(f.rule, f.line) for f in findings] == [("content.cjk-latin-spacing", 2)]

    def test_matching_is_case_sensitive(self, tmp_path):
        cfg = ContentConfig(forbidden_words=ban("TODO"))
        assert check(tmp_path, "a todo b\n", cfg) == []

    def test_title_scoped_group_flags_only_under_the_heading(self, tmp_path):
        cfg = ContentConfig(forbidden_words=ban("TODO", title="Notes"))
        findings = check_findings(
            tmp_path,
            "intro TODO\n\n# Notes\n\na TODO b\n\n# Other\n\nTODO c\n",
            cfg,
        )
        assert [(f.rule, f.line) for f in findings] == [("content.forbidden-word", 5)]

    def test_title_scope_covers_nested_sections(self, tmp_path):
        cfg = ContentConfig(forbidden_words=ban("TODO", title="Guide"))
        result = check(tmp_path, "# Guide\n\n## Deep\n\nTODO here\n", cfg)
        assert len(result) == 1

    def test_title_scope_ends_with_the_section(self, tmp_path):
        cfg = ContentConfig(forbidden_words=ban("TODO", title="Notes"))
        result = check(tmp_path, "# Notes\n\nTODO\n\n# Elsewhere\n\nTODO\n", cfg)
        assert len(result) == 1

    def test_title_scoped_group_ignores_text_before_any_heading(self, tmp_path):
        cfg = ContentConfig(forbidden_words=ban("TODO", title="Notes"))
        assert check(tmp_path, "TODO preamble\n", cfg) == []

    def test_custom_message_replaces_the_default(self, tmp_path):
        cfg = ContentConfig(forbidden_words=ban("TODO", message="write XXX, never TODO"))
        result = check(tmp_path, "a TODO b\n", cfg)
        assert [m for _, m in result] == ["write XXX, never TODO"]

    def test_group_words_share_scope_and_message(self, tmp_path):
        cfg = ContentConfig(
            forbidden_words=[
                ForbiddenWordGroup(words=("TODO", "FIXME"), title="Notes", message="tracker words")
            ]
        )
        result = check(tmp_path, "# Notes\n\nTODO and FIXME\n", cfg)
        assert [m for _, m in result] == ["tracker words", "tracker words"]

    def test_global_and_scoped_groups_both_fire(self, tmp_path):
        cfg = ContentConfig(forbidden_words=[*ban("TODO"), *ban("WIP", title="Notes")])
        result = check(tmp_path, "# Notes\n\nTODO WIP\n", cfg)
        assert len(result) == 2

    def test_duplicate_titles_scope_both_sections(self, tmp_path):
        cfg = ContentConfig(forbidden_words=ban("TODO", title="Notes"))
        findings = check_findings(
            tmp_path,
            "intro\n\n# Notes\n\nTODO a\n\n# Other\n\nmid\n\n# Notes\n\nTODO b\n",
            cfg,
        )
        assert [f.line for f in findings] == [5, 13]  # each Notes section scans

    def test_scope_includes_nested_heading_lines(self, tmp_path):
        cfg = ContentConfig(forbidden_words=ban("tracker", title="Notes"))
        findings = check_findings(tmp_path, "# Notes\n\n## Sub tracker\n", cfg)
        assert [f.line for f in findings] == [3]  # a heading line is in its ancestors' sections

    def test_pattern_matches_and_names_the_match(self, tmp_path):
        cfg = ContentConfig(forbidden_words=ban_re(r"TODO-\d+"))
        result = check(tmp_path, "track TODO-42 now\n", cfg)
        assert [m for _, m in result] == ["forbidden pattern 'TODO-\\d+' matched 'TODO-42'"]

    def test_pattern_inline_flags_apply(self, tmp_path):
        cfg = ContentConfig(forbidden_words=ban_re("(?i)todo"))
        assert len(check(tmp_path, "a todo b\n", cfg)) == 1

    def test_pattern_in_inline_code_ignored(self, tmp_path):
        cfg = ContentConfig(forbidden_words=ban_re(r"TODO-\d+"))
        assert check(tmp_path, "use `TODO-1` macro\n", cfg) == []

    def test_zero_width_match_not_reported(self, tmp_path):
        cfg = ContentConfig(forbidden_words=ban_re("x*"))
        assert check(tmp_path, "abc def\n", cfg) == []

    def test_words_and_patterns_share_scope_and_message(self, tmp_path):
        cfg = ContentConfig(
            forbidden_words=[
                ForbiddenWordGroup(
                    words=("WIP",), patterns=(r"TODO-\d+",), title="Notes", message="tracker"
                )
            ]
        )
        result = check(tmp_path, "# Notes\n\nWIP and TODO-7\n", cfg)
        assert [m for _, m in result] == ["tracker", "tracker"]


class TestAltLength:
    def test_short_alt_flagged(self, tmp_path):
        cfg = ContentConfig(alt_min_length=5)
        assert [r for r, _ in check(tmp_path, "![ab](x.png)\n", cfg)] == ["content.image-alt-short"]

    def test_long_enough_alt_passes(self, tmp_path):
        cfg = ContentConfig(alt_min_length=5)
        assert check(tmp_path, "![a diagram](x.png)\n", cfg) == []

    def test_disabled_by_default(self, tmp_path):
        assert check(tmp_path, "![x](y.png)\n") == []

    def test_zero_disables(self, tmp_path):
        cfg = ContentConfig(alt_min_length=0)
        assert check(tmp_path, "![x](y.png)\n", cfg) == []


class TestMisplacedDirective:
    def test_on_by_default_with_position(self, tmp_path):
        findings = check_findings(tmp_path, "# T\n\n<!-- md-check-disable-file -->\n")
        assert [(f.rule, f.line, f.col, f.severity) for f in findings] == [
            ("content.directive-misplaced", 3, 1, Severity.WARN)
        ]

    def test_switched_off(self, tmp_path):
        assert (
            check(
                tmp_path,
                "# T\n<!-- md-check-disable-file -->\n",
                ContentConfig(directive_misplaced=False),
            )
            == []
        )

    def test_per_file_switch(self, tmp_path):
        config = Config()
        config.per_file = {
            "*a.md": PerFileRules(content=ContentOverrides(directive_misplaced=False))
        }
        doc = write_doc(tmp_path, "a.md", "# T\n<!-- md-check-disable-file -->\n")
        assert content.check_documents([doc], make_context(tmp_path, config=config)) == []


class TestParagraphMultiline:
    """One paragraph per line: a paragraph over several source lines is flagged."""

    ON = ContentConfig(paragraph_multiline=True)

    def wrapped(self, tmp_path, text: str) -> list[Finding]:
        return check_findings(tmp_path, text, self.ON)

    def test_off_by_default(self, tmp_path):
        assert check(tmp_path, "one line\nand another\n") == []

    def test_wrapped_paragraph_flagged_at_its_first_line(self, tmp_path):
        findings = self.wrapped(tmp_path, "intro\n\nfirst line\nsecond line\nthird line\n")
        assert [(f.rule, f.line, f.severity) for f in findings] == [
            ("content.paragraph-multiline", 3, Severity.WARN)
        ]
        assert "spans 3 source lines" in findings[0].message

    def test_single_line_paragraph_passes(self, tmp_path):
        assert self.wrapped(tmp_path, "# T\n\none paragraph\n\nanother\n") == []

    def test_hard_breaks_are_the_authors_line_ends(self, tmp_path):
        assert self.wrapped(tmp_path, "two spaces  \nend the line\n") == []
        assert self.wrapped(tmp_path, "a backslash\\\nends the line\n") == []
        assert self.wrapped(tmp_path, "a hard break  \nthen a wrap\njoined\n") != []

    def test_escaped_backslash_is_not_a_break(self, tmp_path):
        assert self.wrapped(tmp_path, "literal backslash\\\\\nthen a wrap\n") != []

    def test_headings_tables_and_code_are_not_paragraphs(self, tmp_path):
        text = "Setext heading\nover two lines\n=====\n\n| a |\n| --- |\n| c |\n\n```\nfence\n```\n\n    indented code\n"
        assert self.wrapped(tmp_path, text) == []

    def test_container_text_is_paragraph_text(self, tmp_path):
        assert [f.line for f in self.wrapped(tmp_path, "- one\n  two\n")] == [1]
        assert [f.line for f in self.wrapped(tmp_path, "> one\n> two\n")] == [1]
        assert [f.line for f in self.wrapped(tmp_path, "> - one\n>   two\n")] == [1]
        assert [f.line for f in self.wrapped(tmp_path, "> one\nlazy two\n")] == [1]

    def test_break_inside_inline_html_is_left_alone(self, tmp_path):
        # Joining a comment split across lines could switch a directive on.
        assert self.wrapped(tmp_path, "text <!-- a\nb --> more\n") == []
        assert self.wrapped(tmp_path, '<img\nsrc="x"> tail\n') == []

    def test_break_inside_a_code_span_or_math_is_a_wrap(self, tmp_path):
        assert self.wrapped(tmp_path, "see `code\nspan` here\n") != []
        assert self.wrapped(tmp_path, "math $a\nb$ here\n") != []

    def test_math_percent_comment_break_is_exempt_escaped_percent_joins(self, tmp_path):
        assert self.wrapped(tmp_path, "see $\\left( a % note\nb \\right)$ here\n") == []
        assert self.wrapped(tmp_path, "see $a \\\\% note\nb$ here\n") == []
        assert self.wrapped(tmp_path, "see $a \\% note\nb$ here\n") != []

    def test_break_adjacent_to_inline_directive_is_exempt(self, tmp_path):
        assert (
            self.wrapped(
                tmp_path,
                "text <!-- md-check-disable-next-line content.forbidden-word -->\nTODO\n",
            )
            == []
        )
        assert (
            self.wrapped(
                tmp_path,
                "text <!-- md-check-disable-line content.forbidden-word -->\nmore\n",
            )
            == []
        )

    def test_lines_the_scan_cannot_map_are_left_alone(self, tmp_path):
        # A tab under the scan's column mapping: the raw slice does not
        # reproduce the scanned content, so nothing is judged or joined.
        assert self.wrapped(tmp_path, "text\n\ttabbed continuation\n") == []

    def test_switched_off_per_file(self, tmp_path):
        config = Config()
        config.content = self.ON
        config.per_file = {
            "*a.md": PerFileRules(content=ContentOverrides(paragraph_multiline=False))
        }
        doc = write_doc(tmp_path, "a.md", "one\ntwo\n")
        assert content.check_documents([doc], make_context(tmp_path, config=config)) == []

    def test_hard_break_and_backslash_parity(self, tmp_path):
        # 2+ spaces or odd backslash run = hard break (exempt); 1 space, even
        # backslash run, or backslash-then-space = soft break (flagged).
        assert self.wrapped(tmp_path, "three spaces   \nnext\n") == []
        assert self.wrapped(tmp_path, "triple\\\\\\\nnext\n") == []
        assert self.wrapped(tmp_path, "中文  \n中文\n") == []
        assert self.wrapped(tmp_path, "中文\\\n中文\n") == []
        assert self.wrapped(tmp_path, "hard  \n\nnext para\n") == []
        assert len(self.wrapped(tmp_path, "one space \nnext\n")) == 1
        assert len(self.wrapped(tmp_path, "quad\\\\\\\\\nnext\n")) == 1
        assert len(self.wrapped(tmp_path, "bs space\\ \nnext\n")) == 1
        assert len(self.wrapped(tmp_path, "wrap\nlast line hard  \n")) == 1
        assert len(self.wrapped(tmp_path, "wrap\nlast line bs\\\n")) == 1

    def test_non_paragraph_blocks_are_never_flagged(self, tmp_path):
        text = (
            "---\ntitle: T\n---\n\n"
            "# ATX\n\n"
            "Setext\nover two lines\n---\n\n"
            "~~~~python\nx = 1\ny = 2\n~~~~\n\n"
            "````markdown\n```\ninner\n```\n````\n\n"
            "$$\na = 1\nb = 2\n$$\n\n"
            "<div>\nhtml line 1\nhtml line 2\n</div>\n\n"
            "<!--\nblock comment\n-->\n\n"
            "[ref]: https://example.com\n\n"
            "para\n| a | b |\n| --- | --- |\n| 1 | 2 |\n\n"
            "> | c | d |\n> | --- | --- |\n> | 3 | 4 |\n> | 5 | 6 |\n\n"
            "- | e | f |\n  | --- | --- |\n  | 7 | 8 |\n"
        )
        assert self.wrapped(tmp_path, text) == []

    def test_containers_lazy_continuations_and_non_interrupting_lines(self, tmp_path):
        assert [f.line for f in self.wrapped(tmp_path, "10. one\n    two\n")] == [1]
        assert [f.line for f in self.wrapped(tmp_path, "1) one\n   two\n")] == [1]
        assert [f.line for f in self.wrapped(tmp_path, "- [ ] task\n  more\n")] == [1]
        assert [f.line for f in self.wrapped(tmp_path, "- p1\n  p1b\n\n  p2\n  p2b\n")] == [1, 4]
        assert [f.line for f in self.wrapped(tmp_path, "- a\n  > b\n  > c\n")] == [2]
        assert [f.line for f in self.wrapped(tmp_path, "> > a\n> b\n> > c\n")] == [1]
        assert [f.line for f in self.wrapped(tmp_path, "> a\nb\n---\n")] == [1]
        assert [f.line for f in self.wrapped(tmp_path, "> a\nb\n===\n")] == [1]
        assert [f.line for f in self.wrapped(tmp_path, "para\n2. not interrupting\n")] == [1]
        assert [f.line for f in self.wrapped(tmp_path, "para\n*\n")] == [1]
        assert [f.line for f in self.wrapped(tmp_path, "para\n    still para\n")] == [1]
        assert [f.line for f in self.wrapped(tmp_path, "para\n<span>inline</span>\n")] == [1]
        assert [f.line for f in self.wrapped(tmp_path, "para\n[a]: https://example.com\n")] == [1]

    def test_multiline_link_definitions_are_not_wrapped_paragraphs(self, tmp_path):
        # Label, destination, and title may each sit on its own line.
        assert [f.line for f in self.wrapped(tmp_path, "[a]:\n/b\n\none\ntwo\n")] == [4]
        assert self.wrapped(tmp_path, '[a]:\n/b\n"title"\n\n[b]:\n  /c\n') == []
        # The text after the definitions is the paragraph: joined like any other.
        assert [f.line for f in self.wrapped(tmp_path, "[foo]: /url\n===\n[foo]\n")] == [2]

    def test_tabs_and_multiline_inline_html_exempt(self, tmp_path):
        assert self.wrapped(tmp_path, "one\t\ntwo\n") == []
        assert self.wrapped(tmp_path, "a\tb\nc\n") == []
        assert self.wrapped(tmp_path, "-\ta\n\tb\n") == []
        assert self.wrapped(tmp_path, "a <br\n/> b\n") == []
        assert self.wrapped(tmp_path, 'a <span\nid="x"\nclass="y">b</span>\n') == []

    def test_inline_double_dollar_and_double_backtick_wraps_flagged(self, tmp_path):
        assert len(self.wrapped(tmp_path, "see $$a +\nb$$ here\n")) == 1
        assert len(self.wrapped(tmp_path, "see ``a ` b\nc`` here\n")) == 1

    def test_multiple_wrapped_paragraphs_report_exact_lines_and_counts(self, tmp_path):
        text = "# H\n\na\nb\n\nok\n\nc\nd\ne\nf\n"
        findings = self.wrapped(tmp_path, text)
        assert [(f.line, f.message.split(";")[0]) for f in findings] == [
            (3, "paragraph spans 2 source lines"),
            (8, "paragraph spans 4 source lines"),
        ]


class TestPerFileContent:
    def _run(self, tmp_path, name: str, text: str, per_file: dict) -> list[Finding]:
        config = Config()
        config.per_file = per_file
        doc = write_doc(tmp_path, name, text)
        return content.check_documents([doc], make_context(tmp_path, config=config))

    def test_per_file_required_titles_apply_to_matching_file(self, tmp_path):
        per_file = {
            "*guides/*.md": PerFileRules(
                content=ContentOverrides(required_titles=[RequiredTitle(title="Usage")])
            )
        }
        findings = self._run(tmp_path, "guides/a.md", "# Guide\n", per_file)
        assert [f.rule for f in findings] == ["content.required-title"]

    def test_per_file_required_titles_leave_other_files(self, tmp_path):
        per_file = {
            "*guides/*.md": PerFileRules(
                content=ContentOverrides(required_titles=[RequiredTitle(title="Usage")])
            )
        }
        assert self._run(tmp_path, "other.md", "# Guide\n", per_file) == []

    def test_per_file_replaces_global_list_not_extends(self, tmp_path):
        config_glob = ContentConfig(required_titles=[RequiredTitle(title="Global Only")])
        per_file = {
            "*guides/*.md": PerFileRules(
                content=ContentOverrides(required_titles=[RequiredTitle(title="Usage")])
            )
        }
        doc = write_doc(tmp_path, "guides/a.md", "## Usage\n")
        config = Config()
        config.content = config_glob
        config.per_file = per_file
        findings = content.check_documents([doc], make_context(tmp_path, config=config))
        # "Global Only" no longer applies to this file; "Usage" is satisfied.
        assert findings == []

    def test_per_file_forbidden_words_replace_global(self, tmp_path):
        config = Config()
        config.content = ContentConfig(forbidden_words=ban("TODO"))
        config.per_file = {
            "*notes/*.md": PerFileRules(content=ContentOverrides(forbidden_words=ban("FIXME")))
        }
        notes = write_doc(tmp_path, "notes/a.md", "a TODO b\n")
        other = write_doc(tmp_path, "main.md", "a TODO b\n")
        findings = content.check_documents([notes, other], make_context(tmp_path, config=config))
        assert [(f.file, f.rule) for f in findings] == [(str(other.path), "content.forbidden-word")]

    def test_per_file_alt_min_zero_overrides_global(self, tmp_path):
        # alt_min_length = 0 is a valid override, not an unset field.
        config = Config()
        config.content = ContentConfig(alt_min_length=10)
        config.per_file = {"*.md": PerFileRules(content=ContentOverrides(alt_min_length=0))}
        doc = write_doc(tmp_path, "a.md", "![x](y.png)\n")
        assert content.check_documents([doc], make_context(tmp_path, config=config)) == []

    def test_sections_overlay_in_config_order(self, tmp_path):
        per_file = {
            "*.md": PerFileRules(content=ContentOverrides(forbidden_words=ban("TODO"))),
            "*a.md": PerFileRules(content=ContentOverrides(forbidden_words=ban("FIXME"))),
        }
        findings = self._run(tmp_path, "a.md", "a TODO b FIXME c\n", per_file)
        assert [f.message for f in findings] == ["forbidden word 'FIXME'"]

    def test_per_file_frontmatter_required(self, tmp_path):
        per_file = {
            "*docs/*.md": PerFileRules(content=ContentOverrides(frontmatter_required=["title"]))
        }
        findings = self._run(tmp_path, "docs/a.md", "---\nauthor: X\n---\n", per_file)
        assert [f.rule for f in findings] == ["content.frontmatter-missing-key"]


class TestFrontmatterDialects:
    """The declared-dialect model: yaml (---), toml (+++), json (---)."""

    def test_toml_block_in_yaml_project_is_dialect_finding(self, tmp_path):
        result = check(tmp_path, '+++\ntitle = "T"\n+++\n\n# H\n')
        assert [r for r, _ in result] == ["content.frontmatter-dialect"]
        assert "toml" in result[0][1]

    def test_toml_body_under_yaml_fences_is_detected(self, tmp_path):
        result = check(tmp_path, '---\ntitle = "T"\n---\n')
        assert [r for r, _ in result] == ["content.frontmatter-dialect"]
        assert "toml" in result[0][1]

    def test_scalar_body_is_invalid_not_misdialect(self, tmp_path):
        result = check(tmp_path, "---\njust-a-string\n---\n")
        assert [r for r, _ in result] == ["content.frontmatter-invalid"]
        assert "mapping" in result[0][1]

    def test_declared_toml_block_passes(self, tmp_path):
        cfg = ContentConfig(frontmatter=FrontmatterConfig(format="toml", required=["title"]))
        result = check(tmp_path, '+++\ntitle = "T"\n+++\n', cfg)
        assert result == []

    def test_yaml_body_in_toml_project_is_dialect_finding(self, tmp_path):
        cfg = ContentConfig(frontmatter=FrontmatterConfig(format="toml"))
        result = check(tmp_path, "---\ntitle: T\n---\n", cfg)
        assert [r for r, _ in result] == ["content.frontmatter-dialect"]
        assert "yaml" in result[0][1]
        assert "toml" in result[0][1]

    def test_json_block_passes_under_declared_json(self, tmp_path):
        cfg = ContentConfig(frontmatter=FrontmatterConfig(format="json", required=["title"]))
        result = check(tmp_path, '---\n{"title": "T"}\n---\n', cfg)
        assert result == []

    def test_yaml_body_in_json_project_is_dialect_finding(self, tmp_path):
        cfg = ContentConfig(frontmatter=FrontmatterConfig(format="json"))
        result = check(tmp_path, "---\ntitle: T\n---\n", cfg)
        assert [r for r, _ in result] == ["content.frontmatter-dialect"]

    def test_json_list_body_is_invalid(self, tmp_path):
        cfg = ContentConfig(frontmatter=FrontmatterConfig(format="json"))
        result = check(tmp_path, "---\n[1, 2]\n---\n", cfg)
        assert [r for r, _ in result] == ["content.frontmatter-invalid"]
        assert "mapping" in result[0][1]

    def test_invalid_toml_reports_declared_error(self, tmp_path):
        cfg = ContentConfig(frontmatter=FrontmatterConfig(format="toml"))
        # A leading unterminated quote fails every dialect, so the declared
        # dialect's own wording is reported.
        result = check(tmp_path, '+++\n"title\n+++\n', cfg)
        assert [r for r, _ in result] == ["content.frontmatter-invalid"]
        assert "TOML" in result[0][1]

    def test_toml_garbage_that_is_a_yaml_scalar_reports_mapping(self, tmp_path):
        cfg = ContentConfig(frontmatter=FrontmatterConfig(format="toml"))
        result = check(tmp_path, "+++\ntitle =\n+++\n", cfg)
        assert [r for r, _ in result] == ["content.frontmatter-invalid"]
        assert "mapping" in result[0][1]

    def test_required_keys_checked_in_toml_block(self, tmp_path):
        cfg = ContentConfig(frontmatter=FrontmatterConfig(required=["title"]))
        result = check(tmp_path, '+++\nauthor = "X"\n+++\n', cfg)
        assert [r for r, _ in result] == [
            "content.frontmatter-dialect",
            "content.frontmatter-missing-key",
        ]

    def test_toml_block_body_excluded_from_prose_scan(self, tmp_path):
        cfg = ContentConfig(forbidden_words=ban("TODO"))
        result = check(tmp_path, '+++\nnote = "TODO"\n+++\n\nprose\n', cfg)
        # Only the dialect finding fires — the block's body is not prose.
        assert [r for r, _ in result] == ["content.frontmatter-dialect"]


class TestCjkLatinSpacing:
    def test_missing_space_both_sides(self, tmp_path):
        result = check(tmp_path, "# 标题\n\n中文english混合\n")
        assert [r for r, _ in result] == ["content.cjk-latin-spacing"] * 2

    def test_digits_are_latin(self, tmp_path):
        result = check(tmp_path, "第1章\n")
        assert [r for r, _ in result] == ["content.cjk-latin-spacing"] * 2

    def test_two_spaces_collapse(self, tmp_path):
        result = check(tmp_path, "中文  english\n")
        assert [r for r, _ in result] == ["content.cjk-latin-spacing"]
        assert "2 spaces" in result[0][1]

    def test_exactly_one_space_passes(self, tmp_path):
        assert check(tmp_path, "中文 english 混合\n") == []

    def test_code_span_interior_untouched_edges_spaced(self, tmp_path):
        # Interior 文a is inside the span; the edges against 见 and 例 gain spaces.
        result = check(tmp_path, "见`中文a`例\n")
        assert [r for r, _ in result] == ["content.cjk-latin-spacing"] * 2

    def test_code_span_and_math_with_one_space_pass_and_two_spaces_collapse(self, tmp_path):
        assert check(tmp_path, "见 `code` 例\n") == []
        assert check(tmp_path, "价格 $x$ 是多少\n") == []
        result = check(tmp_path, "见  `code`  例\n")
        assert [r for r, _ in result] == ["content.cjk-latin-spacing"] * 2
        assert all("2 spaces" in msg for _, msg in result)

    def test_inline_math_spaced_at_edge(self, tmp_path):
        result = check(tmp_path, "价格$x$是多少\n")
        assert [r for r, _ in result] == ["content.cjk-latin-spacing"] * 2

    def test_frontmatter_and_code_blocks_excluded(self, tmp_path):
        result = check(tmp_path, "---\ntitle: 中文abc\n---\n\n```\n中文abc\n```\n")
        assert result == []

    def test_kana_and_hangul_count(self, tmp_path):
        assert check(tmp_path, "これはenglishです\n")[0][0] == "content.cjk-latin-spacing"
        assert check(tmp_path, "한국english어\n")[0][0] == "content.cjk-latin-spacing"

    def test_full_width_latin_is_not_latin(self, tmp_path):
        assert check(tmp_path, "中文ａｂｃ结束\n") == []

    def test_no_cjk_no_findings(self, tmp_path):
        assert check(tmp_path, "plain english text\n") == []

    def test_disabled_by_config(self, tmp_path):
        cfg = ContentConfig(cjk_latin_spacing=False)
        assert check(tmp_path, "中文english\n", cfg) == []
