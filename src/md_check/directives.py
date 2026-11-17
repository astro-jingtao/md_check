"""Inline suppression directives: HTML comments that shape findings.

Every layer — render, reference, lint, content — reads the same
``md-check-`` comment family: ``<!-- md-check-disable lint.MD047 -->`` stops
the rule being reported from that line on, ``md-check-disable-next-line``
and ``md-check-disable-line`` scope the stop to one line, ``md-check-enable``
lifts a disable, and ``md-check-restore`` returns to the state before the
last disable. The rule names use the select/ignore pattern grammar; a
directive without names means every rule. markdownlint-cli2 runs with its
own inline comments switched off (``noInlineConfig``), so a
``markdownlint-disable`` comment is inert content — md-check's filter is the
one suppression mechanism, and it is token-aware where markdownlint-cli2's
own scan is a raw line regex.

A comment counts only where Markdown renders it, and it must fit on one
line: comments inside fenced or indented code, math blocks, frontmatter, or
an inline code span are content, not directives, and so is a directive
comment split across lines (markdownlint-cli2 reads its own comments line
by line; one-line directives keep the check filter and the format-side
translation below in exact agreement). Suppression also gates the format
flow — a suppressed finding is exactly an unfixed one, preserving fix as a
subset of check: own formatters skip covered lines, and markdownlint-cli2's
fixer runs over sibling copies whose ``md-check-`` directives are translated
into its native comments (:func:`translate_for_engine`).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
import re

from md_check.document import NON_PROSE_BLOCKS, Document, prose_lines
from md_check.finding import MD_RULE_ID_RE, Finding, rule_matches

#: Directive prefix, spelled inside an HTML comment:
#: ``<!-- md-check-disable content.forbidden-word -->``. The full tool name,
#: not the ``mdc`` command word — a comment is read by humans first.
DIRECTIVE_PREFIX = "md-check-"

#: The directive verbs, longest-first so ``disable`` never eats the front of
#: ``disable-next-line``.
_VERBS = ("disable-next-line", "disable-line", "disable", "enable", "restore")

#: Rule patterns that mean every markdownlint-cli2 rule — an unnamed
#: directive, or a pattern spelling the whole lint layer or all rules.
_WHOLE_ENGINE = frozenset({"all", "lint", "lint."})

#: markdownlint-cli2's own inline-comment opener, copied from its
#: ``inlineCommentStartRe`` (helpers.cjs, pinned version): case-insensitive,
#: verb alternatives, and a whitespace-or-close boundary so
#: ``markdownlint-disabled`` never matches. Recognition is a raw regex over
#: every line — code spans and fences included — which is exactly the
#: behavior md-check switches off on the check flow and neutralizes on the
#: format flow.
_ENGINE_COMMENT_RE = re.compile(
    r"<!--\s*markdownlint-(disable-next-line|disable-line|disable-file"
    r"|enable-file|disable|enable|capture|restore|configure-file)(?:\s|-->)",
    re.IGNORECASE,
)

#: The stand-in for the hyphen of a neutralized ``markdownlint-`` verb:
#: same length (line numbers and columns survive), never recognized by
#: markdownlint-cli2's comment regex, and not a character real documents
#: carry.
_NEUTRALIZED_HYPHEN = "\uf700"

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
        all_off, off, on = self.state_at(line)
        disabled = all_off or any(rule_matches(pattern, rule) for pattern in off)
        return disabled and not any(rule_matches(pattern, rule) for pattern in on)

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
    return Suppression([event for _, event in _directive_comments(doc)])


def _directive_comments(doc: Document) -> Iterator[tuple[re.Match, _Event]]:
    """Yield each directive comment of ``doc`` with its parsed event.

    A comment counts only where Markdown renders it — not inside fenced or
    indented code, math blocks, or frontmatter, and not inside an inline
    code or math span — and only when it fits on one line.
    """
    excluded = _code_line_set(doc)
    spans = _prose_span_map(doc)
    for match in _COMMENT_RE.finditer(doc.text):
        if "\n" in match.group(0):
            continue  # a directive comment is one line; a split one is prose
        line, col = _line_col_of(doc.lines, match.start())
        if line is None or line in excluded:
            continue
        if any(start <= col < end for start, end in spans.get(line, ())):
            continue  # the comment sits inside an inline code or math span
        event = _parse(match.group(1), line)
        if event is not None:
            yield match, event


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

    Every layer is governed — lint findings filter through the same
    directive state as own-rule findings (markdownlint-cli2 runs with its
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
            suppression = suppression_for(doc)
            suppressions[finding.file] = suppression
        if suppression.suppressed(finding.rule, finding.line - 1):
            continue
        kept.append(finding)
    return kept


def translate_for_engine(doc: Document) -> tuple[str, list[tuple[str, str]]]:
    """The fixer-side text for ``doc``: directives translated, literals inert.

    markdownlint-cli2's fixer has no API but its own inline comments, so
    the sibling copy a fix runs over carries the document with two
    rewrites, both recorded as ``(sibling, original)`` pairs for
    :func:`restore_translations`:

    - every ``markdownlint-`` comment markdownlint-cli2 would act on is
      neutralized (its verb's hyphen swapped for a same-length stand-in) —
      including ones inside code spans and fences, where its raw line scan
      would honor them;
    - every directive that names markdownlint rules is rewritten into
      markdownlint-cli2's native spelling, so the fixer skips exactly the
      lines the check filter stops reporting. A ``restore`` is replayed as
      the state it restores to (clear, then re-disable what stays off)
      because markdownlint-cli2's own restore is a single capture slot,
      not a stack.

    Rewrites are length- or span-recorded, never line-moving: findings and
    directives keep their lines in the sibling copy.
    """
    text, pairs = _neutralize_engine_literals(doc.text)
    suppression = suppression_for(doc)
    splices: list[tuple[int, int, str]] = []
    for match, event in _directive_comments(doc):
        native = _native_comment(event, suppression)
        if native is not None:
            splices.append((match.start(), match.end(), native))
            pairs.append((native, match.group(0)))
    for start, end, native in reversed(splices):
        text = text[:start] + native + text[end:]
    return text, pairs


def restore_translations(text: str, pairs: list[tuple[str, str]]) -> str:
    """Put the original comments back into a fixed sibling's text.

    Neutralization guarantees the only ``markdownlint-`` spellings in a
    sibling copy are md-check's own translations, so each pair's native
    text is restored occurrence by occurrence, leftmost first: the fixer
    never reorders or duplicates comment lines, so the i-th occurrence of
    a native comment is always the one translated from the i-th original.
    """
    for native in dict.fromkeys(paired for paired, _ in pairs):
        for original in [original for paired, original in pairs if paired == native]:
            text = text.replace(native, original, 1)
    return text


def _neutralize_engine_literals(text: str) -> tuple[str, list[tuple[str, str]]]:
    """Swap every markdownlint-cli2 comment verb's hyphen for an inert stand-in.

    The replacement is the same length, so every later offset stays valid.
    """
    pairs: list[tuple[str, str]] = []
    pieces: list[str] = []
    last = 0
    for match in _ENGINE_COMMENT_RE.finditer(text):
        hyphen = match.start(1) - 1  # the '-' of 'markdownlint-'
        head = hyphen - match.start(0)
        neutralized = match.group(0)[:head] + _NEUTRALIZED_HYPHEN + match.group(0)[head + 1 :]
        pairs.append((neutralized, match.group(0)))
        pieces.append(text[last : match.start(0)])
        pieces.append(neutralized)
        last = match.end(0)
    pieces.append(text[last:])
    return "".join(pieces), pairs


def _native_comment(event: _Event, suppression: Suppression) -> str | None:
    """The markdownlint-cli2-native comment for one directive, or None when
    it names no markdownlint rule (own-rule directives never reach the
    fixer)."""
    if event.verb != "restore":
        targets = _engine_targets(event.patterns)
        if not targets and targets is not None:
            return None
        names = "" if targets is None else " " + " ".join(targets)
        return f"<!-- markdownlint-{event.verb}{names} -->"
    return _state_replay(suppression.state_at(event.line))


def _engine_targets(patterns: tuple[str, ...]) -> tuple[str, ...] | None:
    """The markdownlint rule names a directive's patterns narrow to.

    None means every markdownlint rule (an unnamed directive, or a pattern
    spelling the whole lint layer or ``all``); an empty tuple means the
    patterns name no markdownlint rule at all. Only exact ids translate —
    markdownlint-cli2's comments know rule names, not patterns; own-layer
    patterns match no markdownlint rule.
    """
    if not patterns or any(pattern in _WHOLE_ENGINE for pattern in patterns):
        return None
    return tuple(
        dict.fromkeys(
            bare
            for bare in (pattern.removeprefix("lint.") for pattern in patterns)
            if MD_RULE_ID_RE.fullmatch(bare)
        )
    )


def _engine_ids(patterns: frozenset[str]) -> set[str]:
    """The exact markdownlint ids inside a pattern set."""
    return {
        bare
        for bare in (pattern.removeprefix("lint.") for pattern in patterns)
        if MD_RULE_ID_RE.fullmatch(bare)
    }


def _state_replay(state: tuple[bool, frozenset[str], frozenset[str]]) -> str:
    """The native comments that set markdownlint-cli2 to one suppression state.

    The state is :meth:`Suppression.state_at`'s (every rule disabled,
    disabled patterns, re-enabled exceptions), projected onto markdownlint
    rule names: a bare clear, then one disable for everything still off
    (bare when every rule is off), then the exceptions re-enabled on top.
    Emitted as comments on one line — markdownlint-cli2 applies same-line
    comments in order before the line's state is read.
    """
    all_off, off, on = state
    whole = all_off or any(pattern in _WHOLE_ENGINE for pattern in off)
    comments = ["<!-- markdownlint-enable -->"]
    if whole:
        comments.append("<!-- markdownlint-disable -->")
        exceptions = sorted(_engine_ids(on))
        if exceptions:
            comments.append(f"<!-- markdownlint-enable {' '.join(exceptions)} -->")
    else:
        disabled = sorted(_engine_ids(off) - _engine_ids(on))
        if disabled:
            comments.append(f"<!-- markdownlint-disable {' '.join(disabled)} -->")
    return "".join(comments)
