"""Render built-in tests: fence closing, $ adjacency, delimiter shapes.

The adjacency cases come verbatim from the verified adjacency-core record
(store: markdown-dollar-math-adjacency): what every math-aware renderer
swallows must be flagged; what every renderer shows literally must stay
silent.
"""

from __future__ import annotations

from md_check.config import Config, PerFileRules, RenderOverrides
from md_check.document import DollarMath
from md_check.finding import Severity
from md_check.providers import render
from md_check.providers.math_katex import _latex_spans
from tests.conftest import make_context, write_doc


def rules_for(
    tmp_path,
    text: str,
    config: Config | None = None,
    math: DollarMath | None = None,
) -> list[tuple[str, int]]:
    """Run the render provider over one document; return (rule, line) pairs."""
    doc = write_doc(tmp_path, "a.md", text, math=math)
    findings = render.check_documents([doc], make_context(tmp_path, config=config))
    return [(f.rule, f.line) for f in findings]


def latex_config(mode: str) -> Config:
    """Config with one latex_delimiters mode — parse behavior is pinned explicitly."""
    config = Config()
    config.render.latex_delimiters = mode
    return config


class TestFenceClosing:
    def test_closed_fence_passes(self, tmp_path):
        assert rules_for(tmp_path, "a\n\n```py\nx = 1\n```\n\nb\n") == []

    def test_unclosed_fence_flagged_at_open_line(self, tmp_path):
        assert rules_for(tmp_path, "a\n\n```py\nx = 1") == [("render.fence-unclosed", 3)]

    def test_lonely_fence_line_flagged(self, tmp_path):
        assert rules_for(tmp_path, "text\n\n```") == [("render.fence-unclosed", 3)]

    def test_blockquote_closed_passes(self, tmp_path):
        assert rules_for(tmp_path, "> ```py\n> x\n> ```\n") == []

    def test_blockquote_unclosed_flagged(self, tmp_path):
        assert rules_for(tmp_path, "> ```py\n> x\n") == [("render.fence-unclosed", 1)]

    def test_tilde_fence_unclosed_flagged(self, tmp_path):
        assert rules_for(tmp_path, "~~~\ncode\n") == [("render.fence-unclosed", 1)]

    def test_shorter_marker_does_not_close(self, tmp_path):
        assert rules_for(tmp_path, "````\ncode\n```\nstill inside") == [
            ("render.fence-unclosed", 1)
        ]

    def test_fence_with_info_text_after_closer_ignored(self, tmp_path):
        # `` ``` junk `` is not a closing fence (info strings belong to openers)
        assert rules_for(tmp_path, "```\ncode\n``` junk\n") == [("render.fence-unclosed", 1)]


class TestMathAdjacency:
    def test_word_internal_pair_swallowed_and_flagged(self, tmp_path):
        assert rules_for(tmp_path, "PESM$Callback 5$ tail\n") == [("render.math-adjacency", 1)]

    def test_single_letter_pair_flagged(self, tmp_path):
        assert rules_for(tmp_path, "a$b$c\n") == [("render.math-adjacency", 1)]

    def test_cjk_word_internal_flagged(self, tmp_path):
        assert rules_for(tmp_path, "价$值$测\n") == [("render.math-adjacency", 1)]

    def test_currency_pair_stays_silent(self, tmp_path):
        assert rules_for(tmp_path, "it costs $5 and $10 total\n") == []

    def test_space_padded_pair_stays_silent(self, tmp_path):
        assert rules_for(tmp_path, "$ a $\n") == []

    def test_digit_before_opener_stays_silent(self, tmp_path):
        assert rules_for(tmp_path, "I have 1$ and you have $2\n") == []

    def test_intended_math_in_parens_passes(self, tmp_path):
        assert rules_for(tmp_path, "value is ($x^2$) here\n") == []

    def test_plain_math_passes(self, tmp_path):
        assert rules_for(tmp_path, "a $x^2$ b\n") == []

    def test_code_span_math_excluded(self, tmp_path):
        assert rules_for(tmp_path, "run `$a$` now\n") == []

    def test_escaped_dollar_excluded(self, tmp_path):
        assert rules_for(tmp_path, "\\$x\\$ literal\n") == []

    def test_lone_dollar_and_unclosed_opener_silent(self, tmp_path):
        assert rules_for(tmp_path, "$5\n") == []

    def test_adjacency_column_reported(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "PESM$Callback 5$ tail\n")
        findings = render.check_documents([doc], make_context(tmp_path))
        assert findings[0].col == 5
        assert findings[0].severity == Severity.ERROR

    def test_second_pair_in_same_paragraph_checked(self, tmp_path):
        assert rules_for(tmp_path, "ok $a$ ok$b$c\n") == [("render.math-adjacency", 1)]

    def test_math_opening_its_line_after_a_word_is_not_flagged(self, tmp_path):
        # The preceding character is read on the math's own raw line: a
        # word ending the previous line renders separated by the soft
        # break's space, so the pair is not word-internal. The old check
        # read the joined block content, where that boundary is a newline.
        assert rules_for(tmp_path, "a word\n$x$ tail\n") == []

    def test_word_internal_pair_on_later_line_flagged_there(self, tmp_path):
        assert rules_for(tmp_path, "first\nsecond a$b$c\n") == [("render.math-adjacency", 2)]


class TestMathDelimiterShapes:
    def test_paired_display_block_passes(self, tmp_path):
        assert rules_for(tmp_path, "$$\na = b\n$$\n") == []

    def test_unpaired_display_dollar_flagged(self, tmp_path):
        assert rules_for(tmp_path, "$$\na = b\n") == [("render.math-delimiters", 1)]

    def test_inline_display_pair_passes(self, tmp_path):
        assert rules_for(tmp_path, "x $$y$$ z\n") == []

    def test_display_mode_inline_doubles_are_not_delimiters(self, tmp_path):
        # double_display consumes the whole $$…$$ as math, so no literal
        # dollars survive to the delimiter count.
        display = DollarMath(double_display=True)
        assert rules_for(tmp_path, "x $$y$$ z\n", math=display) == []

    def test_display_mode_stray_double_still_flagged(self, tmp_path):
        display = DollarMath(double_display=True)
        assert rules_for(tmp_path, "x $$y$$ z and $$\n", math=display) == [
            ("render.math-delimiters", 1)
        ]

    def test_display_mode_word_internal_double_flagged(self, tmp_path):
        display = DollarMath(double_display=True)
        assert rules_for(tmp_path, "a$$y$$b\n", math=display) == [("render.math-adjacency", 1)]

    def test_display_dollars_inside_html_block_not_counted(self, tmp_path):
        # CommonMark parses nothing inside an HTML block: a literal $$ in
        # a <div> is not a math shape to judge (in prose it would flag).
        assert rules_for(tmp_path, "<div>\nshell $$ prompt\n</div>\n") == []
        assert rules_for(tmp_path, "shell $$ prompt\n") == [("render.math-delimiters", 1)]

    def test_latex_delimiter_inside_html_block_not_seen(self, tmp_path):
        text = "<div>\n" + R"\(x\)" + "\n</div>\n"
        assert rules_for(tmp_path, text, latex_config("forbid")) == []

    def test_latex_inline_pair_passes(self, tmp_path):
        assert rules_for(tmp_path, R"\(x^2\) text" + "\n", latex_config("parse")) == []

    def test_dollar_dollar_inside_inline_math_not_counted(self, tmp_path):
        # "$x$$y$" tokenizes as two math spans; the "$$" between them is
        # math content, not a display delimiter.
        assert rules_for(tmp_path, "a $x$$y$ b\n") == []

    def test_latex_delimiter_inside_inline_math_ignored(self, tmp_path):
        assert rules_for(tmp_path, R"see $f\(x$ end" + "\n") == []

    def test_unclosed_latex_inline_flagged(self, tmp_path):
        config = latex_config("parse")
        assert rules_for(tmp_path, R"\(x^2 text" + "\n", config) == [("render.latex-delimiters", 1)]

    def test_unmatched_latex_close_flagged(self, tmp_path):
        config = latex_config("parse")
        assert rules_for(tmp_path, R"x\) text" + "\n", config) == [("render.latex-delimiters", 1)]

    def test_unclosed_latex_bracket_flagged(self, tmp_path):
        config = latex_config("parse")
        assert rules_for(tmp_path, R"\[x" + "\n", config) == [("render.latex-delimiters", 1)]

    def test_double_backslash_not_a_delimiter(self, tmp_path):
        assert rules_for(tmp_path, R"literal \\(paren" + "\n") == []

    def test_delimiters_inside_code_ignored(self, tmp_path):
        assert rules_for(tmp_path, "code block:\n\n```\n$$\n```\n\nafter\n") == []

    def test_delimiters_inside_multiline_code_span_ignored(self, tmp_path):
        # A code span wrapping onto a second line is one literal span to every
        # renderer; its content never reaches the $$ parity check.
        assert rules_for(tmp_path, "reported as `…$$\nunpaired…` end\n") == []

    def test_math_fence_not_double_counted(self, tmp_path):
        assert rules_for(tmp_path, "```math\na=b\n```\n") == []


class TestLatexDelimiterModes:
    def config(self, mode: str, per_file_mode: str | None = None) -> Config:
        config = latex_config(mode)
        if per_file_mode is not None:
            config.per_file = {
                "docs/*.md": PerFileRules(render=RenderOverrides(latex_delimiters=per_file_mode))
            }
        return config

    def test_parse_reports_unbalanced_shapes(self, tmp_path):
        config = self.config("parse")
        # \( … \) is math under parse, so unbalanced ends are defects.
        assert rules_for(tmp_path, R"\(x^2 text" + "\n", config) == [("render.latex-delimiters", 1)]
        assert rules_for(tmp_path, R"x\) text" + "\n", config) == [("render.latex-delimiters", 1)]
        assert rules_for(tmp_path, R"\[x" + "\n", config) == [("render.latex-delimiters", 1)]

    def test_ignore_treats_delimiters_as_plain_text(self, tmp_path):
        config = self.config("ignore")
        assert rules_for(tmp_path, R"\(x^2 text" + "\n", config) == []
        assert rules_for(tmp_path, R"x\) and \] stray" + "\n", config) == []
        assert rules_for(tmp_path, R"fine \(a\) pair" + "\n", config) == []

    def test_forbid_flags_every_occurrence_with_columns(self, tmp_path):
        config = self.config("forbid")
        doc = write_doc(tmp_path, "a.md", R"see \(x\) and \[y\]" + "\n")
        findings = render.check_documents([doc], make_context(tmp_path, config=config))
        # Columns anchor at the backslash that starts each delimiter.
        assert [(f.rule, f.line, f.col) for f in findings] == [
            ("render.latex-delimiters", 1, 5),
            ("render.latex-delimiters", 1, 8),
            ("render.latex-delimiters", 1, 15),
            ("render.latex-delimiters", 1, 18),
        ]
        assert findings[0].severity == Severity.ERROR

    def test_forbid_leaves_masked_delimiters_alone(self, tmp_path):
        # Code spans and inline math are masked: only prose delimiters count.
        config = self.config("forbid")
        assert rules_for(tmp_path, "run `\\(x\\)` and $\\(y$ ok\n", config) == []

    def test_double_backslash_not_a_delimiter_in_any_mode(self, tmp_path):
        for mode in ("parse", "ignore", "forbid"):
            assert rules_for(tmp_path, R"literal \\(paren" + "\n", self.config(mode)) == []

    def test_per_file_mode_overrides_global(self, tmp_path):
        # Glob spelling matches the absolute temp path (leading * crosses /).
        config = self.config("ignore", per_file_mode="parse")
        config.per_file = {
            "*docs/*.md": PerFileRules(render=RenderOverrides(latex_delimiters="parse"))
        }
        doc = write_doc(tmp_path, "docs/a.md", R"\(x^2 text" + "\n")
        findings = render.check_documents([doc], make_context(tmp_path, config=config))
        assert [(f.rule, f.line) for f in findings] == [("render.latex-delimiters", 1)]


class TestLatexSpanExtraction:
    def test_inline_span_content_is_the_math_between_delimiters(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", R"\(x^2\) and \(y\) end" + "\n")
        items = _latex_spans(doc)
        assert [item.tex for item in items] == ["x^2", "y"]
        assert all(item.display is False for item in items)

    def test_multiline_span_content_joins_lines(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "\\(a\nb\\) end\n")
        assert [item.tex for item in _latex_spans(doc)] == ["a\nb"]
