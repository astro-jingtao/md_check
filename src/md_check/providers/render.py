"""Render-layer built-ins: checks that fill gaps external tools genuinely lack.

Four checks live here, each with a verified coverage gap behind it:

- fence closing — markdownlint has no rule for an unterminated code fence
  (MD031/MD040/MD046/MD048 cover spacing, language, style, not closure);
- ``$`` adjacency — KaTeX compiles extracted math and never sees the
  delimiters, so the word-internal swallow (``PESM$Callback 5$``) is
  invisible to it;
- ``$$`` delimiter shape — an unclosed delimiter produces no math token at
  all, so nothing reaches KaTeX;
- ``\\(`/`\\[`` delimiter handling — governed by
  ``[global.render] latex_delimiters``: parsed as math, ignored as plain
  text, or forbidden (most Markdown readers outside LaTeX-land do not
  render ``\\(…\\)`` as math at all).

There is deliberately no built-in substitute for any external engine: when
an engine is enabled but unavailable, md-check fails loudly instead.
"""

from __future__ import annotations

import re

from md_check.config import effective_render
from md_check.document import (
    Document,
    iter_inline_math,
    latex_delimiter_positions,
    prose_line_spans,
)
from md_check.finding import Finding, Severity
from md_check.providers.base import CheckContext

RULE_FENCE_UNCLOSED = "render.fence-unclosed"
RULE_MATH_ADJACENCY = "render.math-adjacency"
RULE_MATH_DELIMITERS = "render.math-delimiters"
RULE_LATEX_DELIMITERS = "render.latex-delimiters"

_WORD_CHAR_RE = re.compile(r"\w")
_DISPLAY_DELIM_RE = re.compile(r"\${2}")


def check_documents(docs: list[Document], context: CheckContext) -> list[Finding]:
    """Run fence, adjacency, and delimiter-shape checks over all documents."""
    findings: list[Finding] = []
    for doc in docs:
        render = effective_render(context.config, str(doc.path))
        findings.extend(_check_fences(doc))
        findings.extend(_check_math_adjacency(doc))
        findings.extend(_check_math_delimiters(doc))
        findings.extend(_check_latex_delimiters(doc, render.latex_delimiters))
    return findings


def _check_fences(doc: Document) -> list[Finding]:
    """Flag fenced code blocks whose closing fence is missing.

    markdown-it gives an unclosed fence the same token shape as a closed
    one; the difference is that the last line of its map is arbitrary
    content instead of a closing fence. The fence token's markup carries the
    opening marker, and each fence's final line is verified against a
    closing-fence pattern (same marker character, at least the opening
    length, nothing but container prefixes around it).
    """
    findings: list[Finding] = []
    for token in doc.tokens:
        if token.type != "fence" or not token.map:
            continue
        start, end = token.map
        marker = token.markup
        closer = re.compile(rf"^[ \t>]*{re.escape(marker[0])}{{{len(marker)},}}[ \t]*$")
        # A single-line fence (end - 1 == start) is open-only by construction.
        last = end - 1
        closed = (
            last > start and last < len(doc.lines) and closer.match(doc.lines[last]) is not None
        )
        if not closed:
            findings.append(
                Finding(
                    file=str(doc.path),
                    line=start + 1,
                    severity=Severity.ERROR,
                    rule=RULE_FENCE_UNCLOSED,
                    message=f"code fence opened with {marker} is never closed",
                )
            )
    return findings


def _check_math_adjacency(doc: Document) -> list[Finding]:
    """Flag inline math pairs whose opening ``$`` sits inside a word.

    Every math-aware renderer (Pandoc tex_math_dollars, the commonmark-hs
    texmath suite behind GitHub, Obsidian, dollarmath strict) swallows such
    a pair into math. Pairs preceded by punctuation or whitespace render as
    intended math and are not flagged; lone dollars and unclosed openers
    render literally everywhere and are not flagged either.
    """
    findings: list[Finding] = []
    for located in iter_inline_math(doc):
        content = located.inline.content
        pos = located.offset
        if pos > 0 and _WORD_CHAR_RE.match(content[pos - 1]):
            findings.append(
                Finding(
                    file=str(doc.path),
                    line=located.line,
                    severity=Severity.ERROR,
                    rule=RULE_MATH_ADJACENCY,
                    message=(
                        f"inline math opens inside a word "
                        f"('{content[pos - 1]}${located.child.content}$') — every "
                        "math-aware renderer swallows the span into math; "
                        "escape with \\$, use a code span, or reword"
                    ),
                    col=located.col,
                )
            )
    return findings


def _check_math_delimiters(doc: Document) -> list[Finding]:
    """Flag unpaired ``$$`` display-math delimiters.

    Display math that dollarmath consumed is already excluded (math block
    token maps); what remains is scanned on prose lines with inline code
    spans and inline math masked. An odd ``$$`` count flags the last
    delimiter as unpaired.
    """
    display: list[tuple[int, int]] = []
    for line_idx, text in prose_line_spans(doc):
        display.extend((line_idx, match.start()) for match in _DISPLAY_DELIM_RE.finditer(text))
    if len(display) % 2 == 1:
        line_idx, col = display[-1]
        return [
            Finding(
                file=str(doc.path),
                line=line_idx + 1,
                severity=Severity.ERROR,
                rule=RULE_MATH_DELIMITERS,
                message="unpaired $$ display-math delimiter (odd number in document)",
                col=col + 1,
            )
        ]
    return []


def _check_latex_delimiters(doc: Document, mode: str) -> list[Finding]:
    """Handle ``\\(`/`\\[`` delimiters according to the configured mode.

    ``parse`` — pair the delimiters stack-wise and flag the unbalanced end
    (a double-backslash prefix keeps a literal ``\\(`` out of the scan, as
    everywhere). ``ignore`` — plain text, nothing to report. ``forbid`` —
    every real occurrence is an error: most Markdown readers do not render
    ``\\(…\\)`` as math, so a project can ban the syntax outright and point
    writers at ``$…$`` / ``$$…$$``.
    """
    if mode == "ignore":
        return []
    positions = latex_delimiter_positions(doc)
    if mode == "forbid":
        return [
            Finding(
                file=str(doc.path),
                line=line_idx + 1,
                severity=Severity.ERROR,
                rule=RULE_LATEX_DELIMITERS,
                message=(
                    f"LaTeX delimiter \\{char} is forbidden "
                    '(latex_delimiters = "forbid"); use $…$ or $$…$$ instead'
                ),
                col=col + 1,
            )
            for line_idx, col, char in positions
        ]
    findings: list[Finding] = []
    findings.extend(_balance_latex(doc, positions, "\\(", "\\)"))
    findings.extend(_balance_latex(doc, positions, "\\[", "\\]"))
    return findings


def _balance_latex(
    doc: Document, latex: list[tuple[int, int, str]], opener: str, closer: str
) -> list[Finding]:
    """Match one opener/closer pair stack-wise and flag the unbalanced end."""
    findings: list[Finding] = []
    open_stack: list[tuple[int, int]] = []
    open_char, close_char = opener[-1], closer[-1]
    for line_idx, col, char in latex:
        if char == open_char:
            open_stack.append((line_idx, col))
        elif char == close_char:
            if open_stack:
                open_stack.pop()
            else:
                findings.append(
                    Finding(
                        file=str(doc.path),
                        line=line_idx + 1,
                        severity=Severity.ERROR,
                        rule=RULE_LATEX_DELIMITERS,
                        message=f"unmatched {closer} with no opening {opener}",
                        col=col + 1,
                    )
                )
    for line_idx, col in open_stack:
        findings.append(
            Finding(
                file=str(doc.path),
                line=line_idx + 1,
                severity=Severity.ERROR,
                rule=RULE_LATEX_DELIMITERS,
                message=f"unclosed {opener} LaTeX delimiter",
                col=col + 1,
            )
        )
    return findings
