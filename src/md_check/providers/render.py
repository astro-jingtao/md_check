"""Render-layer built-ins: checks that fill gaps external tools genuinely lack.

Four checks live here, each with a verified coverage gap behind it:

- fence closing — markdownlint has no rule for an unterminated code fence
  (MD031/MD040/MD046/MD048 cover spacing, language, style, not closure);
- ``$`` adjacency — KaTeX compiles extracted math and never sees the
  delimiters, so the word-internal swallow (``PESM$Callback 5$``) is
  invisible to it;
- ``$$`` delimiter shape — an unclosed delimiter produces no math token at
  all, so nothing reaches KaTeX;
- ``\\(``/``\\[`` delimiter handling — governed by ``[global.render]
  latex_delimiters_syntax`` (``"plain"``: forbidden, ``"math"``: balanced) and the
  ``latex_delimiters`` rule switch (most Markdown readers outside LaTeX-land
  do not render ``\\(…\\)`` as math at all).

Each of the four is one rule, switched by its own key under
``[global.render]`` — ``fence_unclosed``, ``math_adjacency``,
``math_delimiters``, ``latex_delimiters`` — globally or per file.

There is deliberately no built-in substitute for an external tool: when a
rule that needs one is on and the tool cannot be made available, md-check
fails loudly instead.
"""

from __future__ import annotations

import re

from md_check.config import effective_render
from md_check.document.model import (
    Document,
    iter_inline_math,
    latex_delimiter_positions,
    markdown_prose_lines,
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
    """Run the render rules that are on over all documents."""
    findings: list[Finding] = []
    for doc in docs:
        render = effective_render(context.config, str(doc.path))
        if render.fence_unclosed:
            findings.extend(_check_fences(doc))
        if render.math_adjacency:
            findings.extend(_check_math_adjacency(doc))
        if render.math_delimiters:
            findings.extend(_check_math_delimiters(doc))
        if render.latex_delimiters:
            findings.extend(
                _check_latex_delimiters(doc, parse=render.latex_delimiters_syntax == "math")
            )
    return findings


def _check_fences(doc: Document) -> list[Finding]:
    """Flag fenced code blocks whose closing fence is missing.

    The scanner records whether each fence's closer ever arrived; an
    unclosed fence runs to the end of the document.
    """
    findings: list[Finding] = []
    for fence in doc.fences:
        if fence.closed:
            continue
        findings.append(
            Finding(
                file=str(doc.path),
                line=fence.start_line + 1,
                severity=Severity.ERROR,
                rule=RULE_FENCE_UNCLOSED,
                message=f"code fence opened with {fence.marker} is never closed",
            )
        )
    return findings


def _check_math_adjacency(doc: Document) -> list[Finding]:
    """Flag inline math pairs whose opening ``$`` sits inside a word.

    Every math-aware renderer (Pandoc tex_math_dollars, the commonmark-hs
    texmath suite behind GitHub, Obsidian, dollarmath strict) swallows such
    a pair into math. Pairs preceded by punctuation or whitespace render as
    intended math and are not flagged; lone dollars and unclosed openers
    render literally everywhere and are not flagged either. The preceding
    character is read on the math's own raw line — a ``$`` opening its
    line has nothing before it (a soft break renders as a space, not a
    word character).
    """
    findings: list[Finding] = []
    for located in iter_inline_math(doc):
        line = doc.lines[located.line - 1]
        col = located.col - 2  # raw column just before the opening $
        if col >= 0 and _WORD_CHAR_RE.match(line[col]):
            findings.append(
                Finding(
                    file=str(doc.path),
                    line=located.line,
                    severity=Severity.ERROR,
                    rule=RULE_MATH_ADJACENCY,
                    message=(
                        f"inline math opens inside a word "
                        f"('{line[col]}${located.source}$') — every "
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
    token maps); what remains is scanned on the Markdown prose lines with
    inline code spans and inline math masked — a literal ``$$`` inside an
    HTML block is not a math shape to judge. An odd ``$$`` count flags
    the last delimiter as unpaired.
    """
    display: list[tuple[int, int]] = []
    for line in markdown_prose_lines(doc):
        display.extend(
            (line.index, match.start()) for match in _DISPLAY_DELIM_RE.finditer(line.masked)
        )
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


def _check_latex_delimiters(doc: Document, *, parse: bool) -> list[Finding]:
    """Report on ``\\(``/``\\[`` delimiters according to ``latex_delimiters_syntax``.

    ``parse=True`` — pair the delimiters stack-wise and flag the unbalanced
    end (a double-backslash prefix keeps a literal ``\\(`` out of the scan,
    as everywhere). ``parse=False`` — every real occurrence is an error: most
    Markdown readers do not render ``\\(…\\)`` as math, so a project can ban
    the syntax outright and point writers at ``$…$`` / ``$$…$$``.
    """
    positions = latex_delimiter_positions(doc)
    if not parse:
        return [
            Finding(
                file=str(doc.path),
                line=line_idx + 1,
                severity=Severity.ERROR,
                rule=RULE_LATEX_DELIMITERS,
                message=(
                    f"LaTeX delimiter \\{char} is forbidden "
                    '(latex_delimiters_syntax = "plain"); use $…$ or $$…$$ instead'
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
