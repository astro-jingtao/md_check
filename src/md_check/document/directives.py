"""Inline suppression directives: HTML comments that shape findings.

Every layer — render, reference, markdownlint, content — reads the same
``md-check-`` comment family: ``<!-- md-check-disable markdownlint.MD047 -->`` stops
the rule being reported from that line on, ``md-check-disable-next-line``
and ``md-check-disable-line`` scope the stop to one line, ``md-check-enable``
lifts a disable, ``md-check-restore`` returns to the state before the
last disable, and ``md-check-disable-file`` stops the rule in the whole
file. The rule names use the select/ignore pattern grammar; a
directive without names means every rule. markdownlint runs with its
own inline comments switched off (``noInlineConfig``), so a
``markdownlint-disable`` comment is inert content — md-check's filter is the
one suppression mechanism, and it is token-aware where markdownlint's
own scan is a raw line regex.

A comment counts only where Markdown renders it, and it must fit on one
line — a directive is a one-line construct by grammar: comments inside
fenced or indented code, math blocks, frontmatter, or an inline code span
are content, not directives, and so is a directive comment split across
lines. The file verb is held to a position instead of an anchor:
``md-check-disable-file`` counts only at the top of the document body —
the first non-blank line after the frontmatter (or of the file), and any
further file verb right behind it — and no ``enable`` lifts it. A file
verb rendered anywhere else is an ordinary comment that suppresses
nothing, and the content layer reports it (:func:`misplaced_file_verbs`,
rule ``content.directive-misplaced``).

Suppression also gates the format flow — a suppressed finding is
exactly an unfixed one, preserving fix as a subset of check: own
formatters skip covered lines, and markdownlint's fixer runs over the raw
document with its fix candidates filtered through this same suppression
(:func:`markdownlint_suppression`), its own inline comments inert there exactly as
on the check flow.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from itertools import pairwise
import re

from md_check import schema
from md_check.document.model import Document, prose_lines
from md_check.finding import Finding, pattern_tag, rule_matches

#: Directive prefix, spelled inside an HTML comment:
#: ``<!-- md-check-disable content.forbidden-word -->``. The full tool name,
#: not the ``mdc`` command word — a comment is read by humans first.
DIRECTIVE_PREFIX = "md-check-"

#: The directive verbs. Order carries no meaning: a verb matches only when
#: whitespace or the comment's end follows it, so ``disable`` can never eat
#: the front of ``disable-line`` or ``disable-file``.
_VERBS = ("disable-next-line", "disable-line", "disable-file", "disable", "enable", "restore")

#: One HTML comment: opener through the first closer, possibly spanning lines.
_COMMENT_RE = re.compile(r"<!--(.*?)-->", re.DOTALL)


@dataclass(frozen=True)
class _Event:
    """One parsed directive, anchored to the 0-based line its comment opens on.

    ``patterns`` is the directive's rule-pattern list (empty = every rule);
    only the block-scope verbs (``disable``/``enable``/``restore``) act as
    state transitions — the line-scoped verbs and the file verb are
    self-contained.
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
    line. A ``disable-file`` covering the rule suppresses it at every line,
    and no ``enable`` lifts it. Lines and rules are 0-based line indexes
    and full rule ids.
    """

    def __init__(
        self,
        events: list[_Event],
        *,
        extra_tags: Mapping[str, Collection[str]] | None = None,
    ) -> None:
        """Index ``events`` for per-line and per-state queries."""
        self._events = events
        self._extra_tags = extra_tags
        self._state: dict[int, tuple[bool, frozenset[str], frozenset[str]]] = {}
        self._on_line: dict[int, list[tuple[str, ...]]] = {}
        self._after_line: dict[int, list[tuple[str, ...]]] = {}
        self._file: list[tuple[str, ...]] = []
        for event in events:
            if event.verb == "disable-line":
                self._on_line.setdefault(event.line, []).append(event.patterns)
            elif event.verb == "disable-next-line":
                self._after_line.setdefault(event.line, []).append(event.patterns)
            elif event.verb == "disable-file":
                self._file.append(event.patterns)

    def suppressed(self, rule: str, line: int) -> bool:
        """True when ``rule`` is not to be reported at ``line`` (0-based)."""
        for patterns in self._file:  # disable-file, whole file
            if self._covers(patterns, rule):
                return True
        for patterns in self._after_line.get(line - 1, ()):  # disable-next-line
            if self._covers(patterns, rule):
                return True
        for patterns in self._on_line.get(line, ()):  # disable-line
            if self._covers(patterns, rule):
                return True
        all_off, off, on = self.state_at(line)
        disabled = all_off or any(
            rule_matches(pattern, rule, extra_tags=self._extra_tags) for pattern in off
        )
        return disabled and not any(
            rule_matches(pattern, rule, extra_tags=self._extra_tags) for pattern in on
        )

    def state_at(self, line: int) -> tuple[bool, frozenset[str], frozenset[str]]:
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
                    on = frozenset(
                        p
                        for p in on
                        if not any(
                            _pattern_covers(pat, p, self._extra_tags) for pat in event.patterns
                        )
                    )
                else:
                    all_off = True
                    on = frozenset()
            elif event.verb == "enable":
                if event.patterns:
                    off = frozenset(
                        p
                        for p in off
                        if not any(
                            _pattern_covers(pat, p, self._extra_tags) for pat in event.patterns
                        )
                    )
                    if all_off or off:
                        on = on | frozenset(event.patterns)
                else:
                    all_off, off, on = False, frozenset(), frozenset()
            elif event.verb == "restore" and stack:
                all_off, off, on = stack.pop()
        result = (all_off, off, on)
        self._state[line] = result
        return result

    def _covers(self, patterns: tuple[str, ...], rule: str) -> bool:
        """True when the pattern list is empty (every rule) or names ``rule``."""
        return not patterns or any(
            rule_matches(pattern, rule, extra_tags=self._extra_tags) for pattern in patterns
        )

    def suppressed_spans(self, rule: str, total: int) -> bool | list[list[int]]:
        """Where ``rule`` is suppressed over ``total`` lines: True when at
        every line, else the merged half-open 0-based ``[start, end]`` line
        spans where it is, and nothing suppressed yields ``[]``. Each line's
        verdict is the one :meth:`suppressed` gives — the block-scope state
        is constant over a segment, so it is judged once per segment; the
        line-scoped verbs and the file verb are judged where they sit."""
        if any(self._covers(patterns, rule) for patterns in self._file):
            return True
        spans: list[tuple[int, int]] = []
        for start, end, all_off, off, on in _state_segments(self, self._events, total):
            disabled = all_off or any(
                rule_matches(pattern, rule, extra_tags=self._extra_tags) for pattern in off
            )
            if disabled and not any(
                rule_matches(pattern, rule, extra_tags=self._extra_tags) for pattern in on
            ):
                spans.append((start, end))
        for line, lists in self._on_line.items():
            if any(self._covers(patterns, rule) for patterns in lists):
                spans.append((line, line + 1))
        for line, lists in self._after_line.items():
            if any(self._covers(patterns, rule) for patterns in lists):
                spans.append((line + 1, line + 2))
        return _merge_spans(spans)


def _pattern_covers(
    pat: str, target: str, extra_tags: Mapping[str, Collection[str]] | None
) -> bool:
    """True when directive pattern ``pat`` supersedes stored pattern ``target``."""
    if rule_matches(pat, target, extra_tags=extra_tags):
        return True
    target_tag = pattern_tag(target, extra_tags)
    if target_tag is None:
        return False
    if pat in (schema.MARKDOWNLINT_LAYER, f"{schema.MARKDOWNLINT_LAYER}."):
        return True
    return pattern_tag(pat, extra_tags) == target_tag


def suppression_for(
    doc: Document, *, extra_tags: Mapping[str, Collection[str]] | None = None
) -> Suppression:
    """Parse one document's HTML comments into a :class:`Suppression`."""
    return Suppression([event for _, event in _directive_comments(doc)], extra_tags=extra_tags)


def _directive_comments(doc: Document) -> Iterator[tuple[re.Match, _Event]]:
    """Yield each effective directive comment of ``doc`` with its parsed event.

    A comment counts only where Markdown renders it — not inside fenced or
    indented code, math blocks, or frontmatter, and not inside an inline
    code or math span — and only when it fits on one line. The file verb
    is held to a stricter position instead: ``disable-file`` counts only
    in the opening run of file verbs at the top of the document body
    (:func:`_file_verb_opening`); elsewhere it is dropped here and
    reported by :func:`misplaced_file_verbs`.
    """
    file_verbs = _file_verb_opening(doc)
    for match, event in _rendered_directives(doc):
        if event.verb == "disable-file" and match.start() not in file_verbs:
            continue  # misplaced: an ordinary comment, no effect
        yield match, event


def misplaced_file_verbs(doc: Document) -> list[tuple[int, int]]:
    """Every rendered ``disable-file`` comment outside the body's opening
    run, as 0-based ``(line, column)`` pairs pointing at the comment.

    Only a comment Markdown renders is reported — a file verb inside a
    fence, indented code, a math block, frontmatter, or an inline code
    span is content (documentation showing the verb), and so is one split
    across lines.
    """
    file_verbs = _file_verb_opening(doc)
    return [
        _line_col_of(doc.lines, match.start())
        for match, event in _rendered_directives(doc)
        if event.verb == "disable-file" and match.start() not in file_verbs
    ]


def directive_lines(doc: Document) -> frozenset[int]:
    """0-based lines carrying a rendered ``md-check-`` directive comment."""
    return frozenset(event.line for _, event in _rendered_directives(doc))


def _rendered_directives(doc: Document) -> Iterator[tuple[re.Match, _Event]]:
    """Every one-line directive comment Markdown renders, parsed."""
    code = _code_line_set(doc)
    frontmatter = _frontmatter_line_set(doc)
    spans = _prose_span_map(doc)
    for match in _COMMENT_RE.finditer(doc.text):
        if "\n" in match.group(0):
            continue  # a directive comment is one line; a split one is prose
        line, col = _line_col_of(doc.lines, match.start())
        if line is None or line in frontmatter or line in code:
            continue  # frontmatter is data, code is content — never markup
        if any(start <= col < end for start, end in spans.get(line, ())):
            continue  # the comment sits inside an inline code or math span
        event = _parse(match.group(1), line)
        if event is None:
            continue
        yield match, event


def _body_start(doc: Document) -> int:
    """The 0-based line the document body opens on: past a closed
    frontmatter block, past the opener of an unclosed one, else line 0."""
    if doc.frontmatter_range is None:
        return 0
    end = doc.frontmatter_range[1]
    return end if end is not None else 1


def _file_verb_opening(doc: Document) -> frozenset[int]:
    """Text offsets where a file verb counts: the opening run of the body.

    The body's first non-blank line must be a one-line ``disable-file``
    comment; each further such comment counts too, blank lines between
    them allowed, until the first line that is anything else — a line of
    code included (an indented or fenced block renders no comment). A
    comment anywhere later in the document — below a heading, inside a
    fence, before the frontmatter — is an ordinary comment.
    """
    start = _body_start(doc)
    code = _code_line_set(doc)
    position = sum(len(line) + 1 for line in doc.lines[:start])
    offsets: set[int] = set()
    for index, raw in enumerate(doc.lines[start:], start=start):
        stripped = raw.lstrip(" ")
        if not stripped:
            position += len(raw) + 1
            continue
        if index in code:
            break
        match = _COMMENT_RE.fullmatch(stripped)
        event = _parse(match.group(1), 0) if match is not None else None
        if event is None or event.verb != "disable-file":
            break
        offsets.add(position + len(raw) - len(stripped))
        position += len(raw) + 1
    return frozenset(offsets)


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


def _frontmatter_line_set(doc: Document) -> frozenset[int]:
    """The 0-based lines of the document's frontmatter block, if any."""
    if doc.frontmatter_range is None:
        return frozenset()
    end = doc.frontmatter_range[1]
    return frozenset(range(end if end is not None else 1))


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
    """Lines where an HTML comment is content, not markup: fenced or
    indented code, math blocks, and frontmatter — ``html_block`` lines
    stay eligible, which is exactly where standalone comments live."""
    return doc.code_block_lines()


def _prose_span_map(doc: Document) -> dict[int, list[tuple[int, int]]]:
    """0-based line to its inline code/math spans, for every prose line."""
    return {line.index: list(line.spans) for line in prose_lines(doc)}


def apply(
    findings: list[Finding],
    documents: list[Document],
    *,
    extra_tags: Mapping[str, Collection[str]] | None = None,
) -> list[Finding]:
    """Drop findings an inline directive suppresses.

    Every layer is governed — markdownlint findings filter through the same
    directive state as own-rule findings (markdownlint runs with its
    own inline comments off). Findings whose file has no document in the
    list pass through untouched.
    """
    by_file = {str(doc.path): doc for doc in documents}
    suppressions: dict[str, Suppression] = {}
    kept: list[Finding] = []
    for finding in findings:
        doc = by_file.get(finding.file)
        if doc is None:
            kept.append(finding)
            continue
        suppression = suppressions.get(finding.file)
        if suppression is None:
            suppression = suppression_for(doc, extra_tags=extra_tags)
            suppressions[finding.file] = suppression
        if suppression.suppressed(finding.rule, finding.line - 1):
            continue
        kept.append(finding)
    return kept


#: The verbs that act as block-scope state transitions.
_BLOCK_VERBS = ("disable", "enable", "restore")

#: The state meaning no suppression at all.
_CLEAR_STATE = (False, frozenset(), frozenset())


def markdownlint_suppression(
    doc: Document,
    rules: Iterable[str] | None = None,
    *,
    extra_tags: Mapping[str, Collection[str]] | None = None,
) -> dict[str, bool | list[list[int]]]:
    """The markdownlint fixer's suppression payload: for each rule that any
    directive of ``doc`` suppresses, where it is suppressed — ``True`` at
    every line, else half-open 0-based ``[start, end]`` line spans.

    The fix flow runs markdownlint over the raw document — its own inline
    comments inert, exactly as on the check flow — and drops the errors
    whose finding the check-side filter would suppress, so the fixer
    applies the fixes of exactly the reported findings. The verdicts are
    the check side's own (:class:`Suppression`), evaluated here in Python
    against the rules in play — the bare names the library reports each
    rule under (``MD009``), built-in ones by default; the shim only looks
    a rule and a line up.
    """
    events = [event for _, event in _directive_comments(doc)]
    if not events:
        return {}
    suppression = Suppression(events, extra_tags=extra_tags)
    rule_names = tuple(schema.MARKDOWNLINT_RULES) if rules is None else tuple(dict.fromkeys(rules))
    spans = {
        name: suppression.suppressed_spans(f"{schema.MARKDOWNLINT_LAYER}.{name}", len(doc.lines))
        for name in rule_names
    }
    return {name: where for name, where in spans.items() if where}


def _merge_spans(spans: list[tuple[int, int]]) -> list[list[int]]:
    """Collapse overlapping or adjacent half-open line spans into minimal
    sorted ``[start, end]`` pairs."""
    merged: list[list[int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1][1] = end
        else:
            merged.append([start, end])
    return merged


def _state_segments(suppression: Suppression, events: list[_Event], total: int) -> list[list]:
    """The block-scope state as ``[start, end, all_off, off, on]`` segments.

    Boundaries sit at the block-scope events' lines — the state at a line
    includes every event at or before it (:meth:`Suppression.state_at`,
    the same walk the check filter queries), so each segment carries one
    constant state over its half-open 0-based span. Clear segments are
    dropped; ``off``/``on`` sort for a deterministic payload.
    """
    boundaries = sorted({0, total, *(event.line for event in events if event.verb in _BLOCK_VERBS)})
    segments: list[list] = []
    for start, end in pairwise(boundaries):
        if end <= start:
            continue
        state = suppression.state_at(start)
        if state == _CLEAR_STATE:
            continue
        segments.append([start, end, state[0], sorted(state[1]), sorted(state[2])])
    return segments
