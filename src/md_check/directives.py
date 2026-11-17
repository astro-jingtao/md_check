"""Inline suppression directives: HTML comments that shape own-rule findings.

md-check's own rules (every layer but ``lint``) read markdownlint-style HTML
comments: ``<!-- md-check-disable content.forbidden-word -->`` stops the rule
being reported from that line on, ``md-check-disable-next-line`` and
``md-check-disable-line`` scope the stop to one line, ``md-check-enable``
lifts a disable, and ``md-check-restore`` returns to the state before the
last disable. The rule names use the select/ignore pattern grammar; a
directive without names means every own rule. The ``lint.`` layer is not
governed here — markdownlint's own ``<!-- markdownlint-disable MD047 -->``
comments already cover it inside the engine.

A comment counts only where Markdown renders it: comments inside fenced or
indented code, math blocks, frontmatter, or an inline code span are content,
not directives. Suppression also gates the format flow's own formatters per
line — a suppressed finding is exactly an unfixed one, preserving fix as a
subset of check.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

from md_check.document import NON_PROSE_BLOCKS, Document, prose_lines
from md_check.finding import Finding, rule_matches

#: Directive prefix, spelled inside an HTML comment:
#: ``<!-- md-check-disable content.forbidden-word -->``. The full tool name,
#: not the ``mdc`` command word — a comment is read by humans first.
DIRECTIVE_PREFIX = "md-check-"

#: The directive verbs, longest-first so ``disable`` never eats the front of
#: ``disable-next-line``.
_VERBS = ("disable-next-line", "disable-line", "disable", "enable", "restore")

#: Block token types whose lines make an HTML comment content, not markup —
#: every non-prose block except ``html_block``, which is exactly where
#: standalone comments live.
_CODE_BLOCK_TYPES = frozenset(NON_PROSE_BLOCKS - {"html_block"})

#: One HTML comment: opener through the first closer, possibly spanning lines.
_COMMENT_RE = re.compile(r"<!--(.*?)-->", re.DOTALL)


@dataclass(frozen=True)
class _Event:
    """One parsed directive, anchored to the 0-based line its comment opens on.

    ``patterns`` is the directive's rule-pattern list (empty = every rule);
    only the block-scope verbs (``disable``/``enable``/``restore``) act as
    state transitions — the two line-scoped verbs are self-contained.
    """

    verb: str
    line: int
    patterns: tuple[str, ...]


class Suppression:
    """The parsed directives of one document, queryable per rule and line.

    A rule is suppressed at a line when a ``disable`` covering it is in
    effect there — block-scope disables run from their own line to the next
    ``enable``/``restore``, nestable via the restore stack — or a
    ``disable-line``/``disable-next-line`` covering it names exactly that
    line. Lines and rules are 0-based line indexes and full rule ids.
    """

    def __init__(self, events: list[_Event]) -> None:
        """Index ``events`` for per-line and per-state queries."""
        self._events = events
        self._state: dict[int, tuple[bool, frozenset[str], frozenset[str]]] = {}
        self._on_line: dict[int, list[tuple[str, ...]]] = {}
        self._after_line: dict[int, list[tuple[str, ...]]] = {}
        for event in events:
            if event.verb == "disable-line":
                self._on_line.setdefault(event.line, []).append(event.patterns)
            elif event.verb == "disable-next-line":
                self._after_line.setdefault(event.line, []).append(event.patterns)

    def suppressed(self, rule: str, line: int) -> bool:
        """True when ``rule`` is not to be reported at ``line`` (0-based)."""
        for patterns in self._after_line.get(line - 1, ()):  # disable-next-line
            if self._covers(patterns, rule):
                return True
        for patterns in self._on_line.get(line, ()):  # disable-line
            if self._covers(patterns, rule):
                return True
        all_off, off, on = self._state_at(line)
        disabled = all_off or any(rule_matches(pattern, rule) for pattern in off)
        return disabled and not any(rule_matches(pattern, rule) for pattern in on)

    def _state_at(self, line: int) -> tuple[bool, frozenset[str], frozenset[str]]:
        """The disable state in effect at ``line``, memoized per line.

        The state is (every rule disabled, disabled patterns, re-enabled
        exceptions): ``disable`` pushes the current state for ``restore``
        and adds patterns (or flips every-rule mode); ``enable`` removes
        patterns from the disable and records them as exceptions, so it also
        narrows an every-rule disable; ``enable`` without names clears every
        disable. Events arrive in document order (:func:`suppression_for`
        walks the text), so the walk stops at the first event past
        ``line``.
        """
        cached = self._state.get(line)
        if cached is not None:
            return cached
        stack: list[tuple[bool, frozenset[str], frozenset[str]]] = []
        all_off, off, on = False, frozenset(), frozenset()
        for event in self._events:
            if event.line > line:
                break
            if event.verb == "disable":
                stack.append((all_off, off, on))
                if event.patterns:
                    off = off | frozenset(event.patterns)
                else:
                    all_off = True
            elif event.verb == "enable":
                if event.patterns:
                    off = off - frozenset(event.patterns)
                    on = on | frozenset(event.patterns)
                else:
                    all_off, off, on = False, frozenset(), frozenset()
            elif event.verb == "restore" and stack:
                all_off, off, on = stack.pop()
        result = (all_off, off, on)
        self._state[line] = result
        return result

    @staticmethod
    def _covers(patterns: tuple[str, ...], rule: str) -> bool:
        """True when the pattern list is empty (every rule) or names ``rule``."""
        return not patterns or any(rule_matches(pattern, rule) for pattern in patterns)


def suppression_for(doc: Document) -> Suppression:
    """Parse one document's HTML comments into a :class:`Suppression`."""
    excluded = _code_line_set(doc)
    spans = _prose_span_map(doc)
    events: list[_Event] = []
    for match in _COMMENT_RE.finditer(doc.text):
        line, col = _line_col_of(doc.lines, match.start())
        if line is None or line in excluded:
            continue
        if any(start <= col < end for start, end in spans.get(line, ())):
            continue  # the comment sits inside an inline code or math span
        event = _parse(match.group(1), line)
        if event is not None:
            events.append(event)
    return Suppression(events)


def _parse(inner: str, line: int) -> _Event | None:
    """The directive one comment's inner text spells, or None for prose.

    The text must be exactly the directive: the ``md-check-`` verb, then
    rule patterns separated by whitespace (``restore`` takes none) —
    ``<!-- fix md-check-disable -->`` is an ordinary comment.
    """
    text = inner.strip()
    for verb in _VERBS:
        keyword = f"{DIRECTIVE_PREFIX}{verb}"
        if text == keyword:
            return _Event(verb=verb, line=line, patterns=())
        if text.startswith(keyword) and text[len(keyword) :].startswith((" ", "\t")):
            rest = text[len(keyword) :].split()
            if verb == "restore" and rest:
                return None
            return _Event(verb=verb, line=line, patterns=tuple(rest))
    return None


def _line_col_of(lines: list[str], offset: int) -> tuple[int, int] | tuple[None, None]:
    """The 0-based (line, column) of a text offset, walked over the lines."""
    remaining = offset
    for index, line in enumerate(lines):
        width = len(line) + 1  # the newline the joined text carries
        if remaining < width:
            return index, remaining
        remaining -= width
    return None, None


def _code_line_set(doc: Document) -> set[int]:
    """Lines inside fenced/indented code, math blocks, and frontmatter."""
    excluded: set[int] = set()
    for token in doc.tokens:
        if token.type in _CODE_BLOCK_TYPES and token.map:
            excluded.update(range(token.map[0], token.map[1]))
    if doc.frontmatter_range is not None:
        end = doc.frontmatter_range[1]
        excluded.update(range(end if end is not None else 1))
    return excluded


def _prose_span_map(doc: Document) -> dict[int, list[tuple[int, int]]]:
    """0-based line to its inline code/math spans, for every prose line."""
    return {line.index: list(line.spans) for line in prose_lines(doc)}


def apply(findings: list[Finding], documents: list[Document]) -> list[Finding]:
    """Drop findings an inline directive suppresses.

    Only own rules (every layer but ``lint``) are governed — markdownlint
    rules read markdownlint's own comment mechanism inside the engine.
    Findings whose file has no document in the list pass through untouched.
    """
    by_file = {str(doc.path): doc for doc in documents}
    suppressions: dict[str, Suppression] = {}
    kept: list[Finding] = []
    for finding in findings:
        if finding.rule.startswith("lint."):
            kept.append(finding)
            continue
        doc = by_file.get(finding.file)
        if doc is None:
            kept.append(finding)
            continue
        suppression = suppressions.get(finding.file)
        if suppression is None:
            suppression = suppression_for(doc)
            suppressions[finding.file] = suppression
        if suppression.suppressed(finding.rule, finding.line - 1):
            continue
        kept.append(finding)
    return kept
