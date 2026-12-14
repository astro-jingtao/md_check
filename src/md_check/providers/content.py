"""Content layer: project rules markdownlint does not cover.

Frontmatter content, forbidden words and patterns in prose, image alt
length, required titles, misplaced suppression directives, and the three
storage conventions (encoding, line endings, frontmatter dialect) are
content rules; markdownlint stops at conventions. Each is one rule with one
key under ``[global.content]`` — ``true``, ``false``, or a table of
``enabled`` and the rule's options — and runs for a document when the
document's effective settings turn it on. ``required_title`` covers what
markdownlint's MD043 cannot express: MD043 matches a document's whole
heading sequence against a template, never an order-free "must contain
this title" with level and nesting constraints.

How a frontmatter block may be *written* is ``read_frontmatter`` (default
``["*"]``: any of the three dialects, tried strictest first) — a setting no
rule owns, read by every frontmatter rule, like ``read_encodings`` for a
file's bytes. What the project *expects* is ``frontmatter_dialect.expected``
— a storage convention like ``encoding_mismatch.expected``, ``"*"`` by
default, under which each block keeps the dialect it was read with:
``frontmatter_invalid`` judges whether a block is readable at all,
``frontmatter_dialect`` compares what was read against the expectation, and
``frontmatter_missing_key`` checks required keys on the parsed mapping. A
block written in another dialect than expected is flagged under
``content.frontmatter-dialect``; ``mdc format`` rewrites it in the expected
dialect (:func:`emit_frontmatter`).

A project declares how its documents are stored with
``encoding_mismatch.expected``, ``line_ending_mismatch.expected``, and
``frontmatter_dialect.expected`` (``"*"``, the default, accepts any storage
and the rules report nothing); a document stored otherwise is flagged and
``mdc format`` writes it the convention's way
(:func:`md_check.format._target_storage`) unless ``[format] not_format``
vetoes the conversion.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
import json
from pathlib import Path
import re

import tomli_w
import yaml

from md_check.config import (
    ANY_VALUE,
    Config,
    ContentSettings,
    RequiredTitle,
    effective_content,
)
from md_check.document.directives import directive_lines, misplaced_file_verbs
from md_check.document.git_eol import GitLineEnding, working_tree_line_endings
from md_check.document.model import (
    FRONTMATTER_DIALECTS,
    Document,
    FrontmatterError,
    canonical_frontmatter_opener,
    iter_paragraphs,
    prose_line_spans,
    prose_lines,
    read_frontmatter,
)
from md_check.document.scan import Heading, ParagraphBlock, ProseLine
from md_check.document.storage import LINE_ENDING_STYLES, convention_encoding
from md_check.finding import Finding, Severity
from md_check.languages import LanguageEntry
from md_check.providers.base import CheckContext
from md_check.schema import GIT

RULE_FRONTMATTER_INVALID = "content.frontmatter-invalid"
RULE_FRONTMATTER_KEY = "content.frontmatter-missing-key"
RULE_FRONTMATTER_DIALECT = "content.frontmatter-dialect"
RULE_REQUIRED_TITLE = "content.required-title"
RULE_FORBIDDEN_WORD = "content.forbidden-word"
RULE_CJK_SPACING = "content.cjk-latin-spacing"
RULE_DIRECTIVE_MISPLACED = "content.directive-misplaced"
RULE_PARAGRAPH_MULTILINE = "content.paragraph-multiline"
RULE_ALT_SHORT = "content.image-alt-short"
RULE_ENCODING = "content.encoding-mismatch"
RULE_LINE_ENDING = "content.line-ending-mismatch"


@dataclass(frozen=True)
class FrontmatterAssessment:
    """The verdict on one document's frontmatter.

    ``dialect`` is the dialect the block was read under (None when it is
    unreadable or absent); ``data`` is the parsed mapping when one is
    available — under the expected dialect, or under the dialect read when
    the block awaits repair. ``findings`` carries every defect (empty when
    the block is absent or clean).
    """

    dialect: str | None
    data: dict | None
    findings: list[Finding]


def assess_frontmatter(doc: Document, expected: str, read: list[str]) -> FrontmatterAssessment:
    """Read a leading frontmatter block and judge it against the expected
    dialect: clean, other dialect (named), or invalid.

    Reading comes first and is independent of what the project expects: a
    block no dialect of ``read`` parses to a mapping is an invalid finding.
    A block that reads cleanly but does not conform to ``expected`` — wrong
    delimiters or another dialect — is a dialect finding carrying the parsed
    mapping so ``mdc format`` can re-emit it in the expected dialect. Under
    ``expected = "*"`` no dialect is judged and every readable block passes.
    Every finding is returned whatever the rules' states; which are reported
    is the caller's decision (:func:`_check_frontmatter`).
    """
    if doc.frontmatter_range is None:
        return FrontmatterAssessment(dialect=None, data=None, findings=[])
    file = str(doc.path)
    start, end = doc.frontmatter_range
    if end is None:
        return FrontmatterAssessment(
            dialect=None,
            data=None,
            findings=[
                Finding(
                    file=file,
                    line=start + 1,
                    severity=Severity.WARN,
                    rule=RULE_FRONTMATTER_INVALID,
                    message="frontmatter block opened but never closed",
                )
            ],
        )
    body = doc.frontmatter_body() or ""
    if not body.strip():
        return _assess_empty_frontmatter(doc, expected, read)
    dialect, data, results = read_frontmatter(body, read)
    if dialect is None:
        finding = _invalid_frontmatter_finding(doc, body, expected, results)
        return FrontmatterAssessment(dialect=None, data=None, findings=[finding])
    findings: list[Finding] = []
    if expected != ANY_VALUE:
        opener = canonical_frontmatter_opener(expected)
        if doc.frontmatter_opener != opener or dialect != expected:
            message = (
                f"frontmatter is valid {expected} but is "
                f"{doc.frontmatter_opener}-delimited, not {opener}"
                if dialect == expected
                else f"frontmatter appears to be {dialect} but the project format is {expected}"
            )
            findings.append(
                Finding(
                    file=file,
                    line=start + 1,
                    severity=Severity.WARN,
                    rule=RULE_FRONTMATTER_DIALECT,
                    message=message,
                )
            )
    return FrontmatterAssessment(dialect=dialect, data=data, findings=findings)


def _assess_empty_frontmatter(
    doc: Document, expected: str, read: list[str]
) -> FrontmatterAssessment:
    """Assess an empty closed frontmatter block (``---\\n---`` or ``+++\\n+++``)."""
    order = FRONTMATTER_DIALECTS if tuple(read) == (ANY_VALUE,) else tuple(read)
    opener = doc.frontmatter_opener or "---"
    dialect = next((d for d in order if canonical_frontmatter_opener(d) == opener), order[0])
    if expected == ANY_VALUE:
        return FrontmatterAssessment(dialect=dialect, data={}, findings=[])
    expected_opener = canonical_frontmatter_opener(expected)
    if opener != expected_opener:
        start = doc.frontmatter_range[0]
        return FrontmatterAssessment(
            dialect=dialect,
            data={},
            findings=[
                Finding(
                    file=str(doc.path),
                    line=start + 1,
                    severity=Severity.WARN,
                    rule=RULE_FRONTMATTER_DIALECT,
                    message=(
                        f"frontmatter is valid {expected} but is "
                        f"{opener}-delimited, not {expected_opener}"
                    ),
                )
            ],
        )
    return FrontmatterAssessment(dialect=expected, data={}, findings=[])


def _invalid_frontmatter_finding(
    doc: Document,
    body: str,
    expected: str,
    results: dict[str, tuple[object | None, FrontmatterError | None]],
) -> Finding:
    """Pick the clearest invalid-frontmatter finding from the tried dialects.

    A body some tried dialect parses — to a scalar or a list — is a mapping
    problem; one no tried dialect parses quotes a parser's own wording: the
    expected dialect's when it was tried, else the dialect whose delimiters
    the block carries, else the first tried.
    """
    file = str(doc.path)
    start = doc.frontmatter_range[0]
    opener = doc.frontmatter_opener or "---"
    if any(error is None for _, error in results.values()):
        return Finding(
            file=file,
            line=start + 1,
            severity=Severity.WARN,
            rule=RULE_FRONTMATTER_INVALID,
            message="frontmatter must be a mapping of keys to values",
        )
    matching = [d for d in results if canonical_frontmatter_opener(d) == opener]
    if expected != ANY_VALUE and expected in results:
        candidates = [expected]
    else:
        candidates = matching or list(results)
    if body.lstrip().startswith("{") and "json" in candidates:
        chosen = "json"
    else:
        chosen_idx = max(
            range(len(candidates)),
            key=lambda idx: ((results[candidates[idx]][1].line or 0), idx),
        )
        chosen = candidates[chosen_idx]
    error = results[chosen][1]
    assert error is not None
    line = start + 1 + error.line if error.line is not None else start + 1
    return Finding(
        file=file,
        line=line,
        severity=Severity.WARN,
        rule=RULE_FRONTMATTER_INVALID,
        message=f"frontmatter is not valid {chosen.upper()}: {error.detail}",
    )


def emit_frontmatter(data: dict, dialect: str) -> list[str]:
    """A frontmatter block's lines (opener, body, closer) in one dialect.

    Raises :class:`TypeError`/:class:`ValueError` when ``data`` holds a
    value the dialect cannot serialize (a TOML date into JSON, for
    example); callers skip the repair and leave the finding in place.
    """
    opener = canonical_frontmatter_opener(dialect)
    if not data and dialect == "yaml":
        # yaml.safe_dump({}) emits `{}`, which parses as JSON under strict-to-lenient reading.
        return [opener, opener]
    if dialect == "toml":
        body = tomli_w.dumps(data)
    elif dialect == "json":
        body = json.dumps(data, indent=2, ensure_ascii=False)
    else:
        body = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False)
    return [opener, *body.splitlines(), opener]


def check_documents(docs: list[Document], context: CheckContext) -> list[Finding]:
    """Run every configured content rule over all documents.

    Each document runs under its own effective content: the global
    ``[global.content]`` table overlaid by every ``[per-file."<glob>".content]``
    section whose glob selects it.
    """
    findings: list[Finding] = []
    git_endings = git_line_endings(context.config, docs)
    for doc in docs:
        content = effective_content(context.config, str(doc.path))
        findings.extend(_check_frontmatter(doc, content))
        findings.extend(_check_required_titles(doc, content))
        findings.extend(_check_forbidden_words(doc, content))
        findings.extend(_check_cjk_spacing(doc, content))
        findings.extend(_check_misplaced_directives(doc, content))
        findings.extend(_check_paragraph_multiline(doc, content))
        findings.extend(_check_alt_length(doc, content))
        findings.extend(_check_encoding(doc, content))
        findings.extend(_check_line_endings(doc, content, git_endings.get(doc.absolute_path)))
    return findings


def git_line_endings(config: Config, docs: list[Document]) -> dict[Path, GitLineEnding]:
    """The git line ending of every document whose effective
    ``line_ending_mismatch.expected`` is ``git``, the rule on — one lookup
    for the whole run; empty when none is."""
    under_git = [
        doc
        for doc in docs
        if (rule := effective_content(config, str(doc.path)).line_ending_mismatch).enabled
        and rule.expected == GIT
    ]
    if not under_git:
        return {}
    return working_tree_line_endings([doc.absolute_path for doc in under_git])


def _check_encoding(doc: Document, content: ContentSettings) -> list[Finding]:
    """Flag a document not stored in the project's encoding.

    A document conforms when its bytes are exactly the convention's mark
    followed by its text in the convention's codec
    (:meth:`Document.stored_in`) — ``utf-8`` asks for mark-less UTF-8, so
    a UTF-8 byte-order mark is a mismatch, and a pure-ASCII file conforms
    to every ASCII-superset encoding. A document that did not decode
    cleanly is flagged with the reason — whatever md-check guessed, the
    file is not readable text in the convention.
    """
    rule = content.encoding_mismatch
    if not rule.enabled or rule.expected == ANY_VALUE:
        return []
    if doc.stored_in(convention_encoding(rule.expected)):
        return []
    if doc.decodable:
        message = f"file is {doc.encoding.name}; the project encoding is {rule.expected}"
    else:
        message = f"{doc.decode_problem()}; the project encoding is {rule.expected}"
    return [
        Finding(
            file=str(doc.path),
            line=1,
            severity=Severity.WARN,
            rule=RULE_ENCODING,
            message=message,
        )
    ]


def _check_line_endings(
    doc: Document, content: ContentSettings, git_ending: GitLineEnding | None
) -> list[Finding]:
    """Flag a document whose lines end in anything but the project's line
    ending; a mixed file is flagged too. A document with no line break at
    all has none to judge. Under ``line_ending_mismatch.expected = "git"``
    the convention is the one git gives the file, its setting named in the
    message; where git converts nothing (``git_ending`` None) any line
    ending is accepted."""
    rule = content.line_ending_mismatch
    if not rule.enabled or rule.expected == ANY_VALUE:
        return []
    expected, origin = rule.expected, ""
    if expected == GIT:
        if git_ending is None:
            return []
        expected, origin = git_ending.style, f" (git: {git_ending.source})"
    endings = doc.encoding.endings
    if not endings or endings == frozenset({LINE_ENDING_STYLES[expected]}):
        return []
    if doc.encoding.mixed_endings:
        message = (
            f"file holds mixed line endings ({doc.encoding.line_ending_names}); "
            f"the project line ending is {expected}{origin}"
        )
    else:
        message = (
            f"file ends its lines with {doc.encoding.line_ending_names}; "
            f"the project line ending is {expected}{origin}"
        )
    return [
        Finding(
            file=str(doc.path),
            line=1,
            severity=Severity.WARN,
            rule=RULE_LINE_ENDING,
            message=message,
        )
    ]


def _check_frontmatter(doc: Document, content: ContentSettings) -> list[Finding]:
    """Read a leading frontmatter block and check its required keys: each of
    the three frontmatter rules reports only while it is on."""
    assessment = assess_frontmatter(
        doc, content.frontmatter_dialect.expected, content.read_frontmatter
    )
    on = {
        RULE_FRONTMATTER_INVALID: content.frontmatter_invalid,
        RULE_FRONTMATTER_DIALECT: content.frontmatter_dialect.enabled,
    }
    findings = [finding for finding in assessment.findings if on[finding.rule]]
    required = content.frontmatter_missing_key
    if required.enabled and assessment.data is not None:
        missing = [key for key in required.required if key not in assessment.data]
        findings.extend(
            Finding(
                file=str(doc.path),
                line=doc.frontmatter_range[0] + 1,
                severity=Severity.WARN,
                rule=RULE_FRONTMATTER_KEY,
                message=f"frontmatter is missing required key '{key}'",
            )
            for key in missing
        )
    return findings


def _check_required_titles(doc: Document, content: ContentSettings) -> list[Finding]:
    """Flag required titles that are missing or break their shape rules.

    A requirement is met when any one heading with the required text
    satisfies every constraint; when none does, the first matching heading's
    first failing constraint is reported (level before parent).
    """
    rule = content.required_title
    if not rule.enabled or not rule.headings:
        return []
    headings = doc.headings()
    chains = _ancestor_chains(headings)
    file = str(doc.path)
    findings: list[Finding] = []
    for req in rule.headings:
        matches = [
            (index, heading) for index, heading in enumerate(headings) if heading.text == req.title
        ]
        if not matches:
            findings.append(
                Finding(
                    file=file,
                    line=1,
                    severity=Severity.WARN,
                    rule=RULE_REQUIRED_TITLE,
                    message=f"required title '{req.title}' is missing",
                )
            )
            continue
        satisfied = any(_title_satisfies(heading, chains[index], req) for index, heading in matches)
        if satisfied:
            continue
        first = matches[0][1]
        if req.level is not None and first.level != req.level:
            message = (
                f"required title '{req.title}' must be at level {req.level} "
                f"but is at level {first.level}"
            )
        else:
            message = f"required title '{req.title}' is not nested under '{req.parent}'"
        findings.append(
            Finding(
                file=file,
                line=first.line,
                severity=Severity.WARN,
                rule=RULE_REQUIRED_TITLE,
                message=message,
            )
        )
    return findings


def _ancestor_chains(headings: list[Heading]) -> list[list[Heading]]:
    """For each heading, the chain of headings it nests under.

    A heading nests under its nearest preceding heading of smaller level,
    transitively — the stack left after popping every heading of equal or
    greater level.
    """
    chains: list[list[Heading]] = []
    stack: list[Heading] = []
    for heading in headings:
        while stack and stack[-1].level >= heading.level:
            stack.pop()
        chains.append(list(stack))
        stack.append(heading)
    return chains


def _title_satisfies(heading: Heading, chain: list[Heading], req: RequiredTitle) -> bool:
    """True when one heading occurrence meets the level and parent rules."""
    if req.level is not None and heading.level != req.level:
        return False
    return req.parent is None or req.parent in {ancestor.text for ancestor in chain}


def _check_forbidden_words(doc: Document, content: ContentSettings) -> list[Finding]:
    """Flag forbidden words, patterns, and language runs in prose (code,
    math excluded).

    The scan runs over the masked prose lines (code spans and inline math
    blanked); each match is reported with its position. Words, ``re``
    patterns, and ``languages`` entries each compile to a matcher of their
    own — a word is its escaped literal, a language entry a character class
    matching a run of adjacent characters — and matching is case-sensitive
    unless a pattern says otherwise inline (``(?i)``). A group scoped to a
    ``title`` runs only on the lines under a heading with that text, every
    heading sharing the text included; a group's ``message``, when set,
    replaces the default finding text for every match in it.
    """
    rule = content.forbidden_word
    if not rule.enabled:
        return []
    scopes = _title_scopes(doc)
    findings: list[Finding] = []
    for group in rule.ban:
        matchers: list[tuple[re.Pattern[str], Callable[[re.Match[str]], str]]] = [
            *((re.compile(re.escape(word)), partial(_word_message, word)) for word in group.words),
            *((re.compile(source), partial(_pattern_message, source)) for source in group.patterns),
            *(
                (re.compile(entry.source), partial(_language_message, entry))
                for entry in group.languages
            ),
        ]
        for line_idx, text in prose_line_spans(doc):
            if group.title is not None and group.title not in scopes[line_idx]:
                continue
            for regex, message_for in matchers:
                for match in regex.finditer(text):
                    if not match.group(0):
                        continue  # a zero-width match has no text to point at
                    findings.append(
                        Finding(
                            file=str(doc.path),
                            line=line_idx + 1,
                            severity=Severity.WARN,
                            rule=RULE_FORBIDDEN_WORD,
                            message=group.message or message_for(match),
                            col=match.start() + 1,
                        )
                    )
    return findings


def _word_message(word: str, _match: re.Match[str]) -> str:
    """The finding text of a forbidden word."""
    return f"forbidden word '{word}'"


def _pattern_message(source: str, match: re.Match[str]) -> str:
    """The finding text of a forbidden pattern."""
    return f"forbidden pattern '{source}' matched '{match.group(0)}'"


def _language_message(entry: LanguageEntry, match: re.Match[str]) -> str:
    """The finding text of a forbidden language run.

    A character that prints as blank (a zero-width space, a no-break space)
    is named by its code point, ``<U+00A0>``, so the finding shows what to
    look for.
    """
    run = "".join(char if char.isprintable() else f"<U+{ord(char):04X}>" for char in match.group(0))
    return f"forbidden text '{run}' — {entry.describe()}"


def _title_scopes(doc: Document) -> list[frozenset[str]]:
    """For every document line, the texts of the headings it nests under.

    Sections come from the parser's own heading records (:meth:`Document.headings`
    walks the ``heading_open`` tokens): one heading's section starts at the
    heading's line and runs to the next heading of the same or smaller
    level, and a line nests under every heading whose section contains it
    — transitive, the same nesting ``required_title``'s ``parent`` rule
    uses. Headings sharing one text carry separate sections: a line under
    either is scoped by that text. Lines before the first heading nest
    under nothing.
    """
    headings = doc.headings()
    scopes: list[set[str]] = [set() for _ in doc.lines]
    for index, heading in enumerate(headings):
        end = len(doc.lines)
        for later in headings[index + 1 :]:
            if later.level <= heading.level:
                end = later.line - 1  # 0-based line of that heading
                break
        for line_idx in range(heading.line - 1, min(end, len(doc.lines))):
            scopes[line_idx].add(heading.text)
    return [frozenset(texts) for texts in scopes]


def _check_misplaced_directives(doc: Document, content: ContentSettings) -> list[Finding]:
    """Flag a rendered ``md-check-disable-file`` comment outside the body top.

    Such a comment suppresses nothing (the file verb counts only in the
    opening run of the document body), and the author who wrote it expects
    it to act — so the silent no-op is reported, where it sits.
    """
    if not content.directive_misplaced:
        return []
    return [
        Finding(
            file=str(doc.path),
            line=line + 1,
            severity=Severity.WARN,
            rule=RULE_DIRECTIVE_MISPLACED,
            message=(
                "md-check-disable-file counts only at the top of the document body; "
                "here it is an ordinary comment and suppresses nothing"
            ),
            col=col + 1,
        )
        for line, col in misplaced_file_verbs(doc)
    ]


def _check_alt_length(doc: Document, content: ContentSettings) -> list[Finding]:
    """Flag image alt text shorter than the configured minimum."""
    rule = content.image_alt_short
    if not rule.enabled or rule.min_length <= 0:
        return []
    findings: list[Finding] = []
    for image in doc.iter_images():
        alt = image.alt
        if len(alt.strip()) < rule.min_length:
            findings.append(
                Finding(
                    file=str(doc.path),
                    line=image.line,
                    severity=Severity.WARN,
                    rule=RULE_ALT_SHORT,
                    message=(
                        f"image alt text too short ({len(alt.strip())} < "
                        f"{rule.min_length}): {alt!r}"
                    ),
                )
            )
    return findings


#: The CJK scripts whose text is spaced against Latin letters and digits —
#: equivalent to the Unicode script classes Han | Hiragana | Katakana |
#: Hangul (half-width katakana included), spelled as ranges because
#: stdlib ``re`` has no ``\p{}`` script properties. Full-width digits and
#: Latin letters (the U+FF00 block) are not Latin here, matching those
#: script classes.
_CJK_RANGES = (
    "぀-ヿ"  # kana
    "ｦ-ﾝ"  # half-width katakana
    "㐀-䶿"  # CJK extension A
    "一-鿿"  # CJK unified ideographs
    "豈-﫿"  # CJK compatibility ideographs
    "ᄀ-ᇿ"  # hangul jamo
    "㄰-㆏"  # hangul compatibility jamo
    "가-힯"  # hangul syllables
    "\U00020000-\U0002a6df"  # CJK extension B
    "\U0002a700-\U0002ebef"  # CJK extensions C and D
)

#: CJK text, a run of spaces (possibly empty), then Latin — and the mirror.
_CJK_TO_LATIN = re.compile(f"([{_CJK_RANGES}])( *)([0-9A-Za-z])")
_LATIN_TO_CJK = re.compile(f"([0-9A-Za-z])( *)([{_CJK_RANGES}])")
_CJK_CHAR = re.compile(f"[{_CJK_RANGES}]")


@dataclass(frozen=True)
class CjkSpacingEdit:
    """One spacing fix: replace ``length`` characters at 0-based ``col`` of
    ``line`` with ``text`` (always a single space in practice)."""

    line: int
    col: int
    length: int
    text: str


def cjk_spacing_edits(doc: Document) -> list[CjkSpacingEdit]:
    """Every CJK-Latin spacing fix the document needs, on its raw lines.

    CJK text meeting Latin letters or digits wants exactly one space
    between them: none means insert one, two or more means collapse to
    one. Inline code spans and inline math spans are protected — nothing
    inside them changes — but they are spaced as a unit: CJK directly
    against a span's edge gains a space, two or more spaces against it
    collapse to one. Both the check rule and ``mdc format`` run off
    this one list, so a finding is exactly a fix.
    """
    if not _CJK_CHAR.search(doc.text):
        return []
    edits: list[CjkSpacingEdit] = []
    for prose in prose_lines(doc):
        edits.extend(_text_adjacency_edits(prose))
        edits.extend(_span_edge_edits(prose))
    return edits


def _text_adjacency_edits(prose: ProseLine) -> list[CjkSpacingEdit]:
    """Spacing fixes at CJK↔Latin boundaries in the raw line text.

    A match whose span reaches into a protected inline span (code, math)
    is dropped — the span's interior is not text to space.
    """
    edits: list[CjkSpacingEdit] = []
    for pattern in (_CJK_TO_LATIN, _LATIN_TO_CJK):
        for match in pattern.finditer(prose.text):
            start, end = match.start(), match.end()
            if any(s < end and e > start for s, e in prose.spans):
                continue
            spaces = match.group(2)
            if len(spaces) == 1:
                continue
            if not spaces:
                # Insert between the two matched characters (group 3 is
                # whichever side follows the gap).
                edits.append(CjkSpacingEdit(prose.index, match.start(3), 0, " "))
            else:
                edits.append(CjkSpacingEdit(prose.index, match.start(2), len(spaces), " "))
    return edits


def _span_edge_edits(prose: ProseLine) -> list[CjkSpacingEdit]:
    """Spacing fixes at the edges of protected inline spans.

    CJK directly against a span's edge gains one space; a run of two or
    more spaces between CJK and the edge collapses to one.
    """
    edits: list[CjkSpacingEdit] = []
    text = prose.text
    for start, end in prose.spans:
        left = _walk_spaces(text, start - 1, -1)
        if left >= 0 and _CJK_CHAR.match(text[left]):
            spaces = start - left - 1
            if spaces > 1:
                edits.append(CjkSpacingEdit(prose.index, left + 1, spaces, " "))
            elif spaces == 0:
                edits.append(CjkSpacingEdit(prose.index, start, 0, " "))
        right = _walk_spaces(text, end, 1)
        if right < len(text) and _CJK_CHAR.match(text[right]):
            spaces = right - end
            if spaces > 1:
                edits.append(CjkSpacingEdit(prose.index, end, spaces, " "))
            elif spaces == 0:
                edits.append(CjkSpacingEdit(prose.index, end, 0, " "))
    return edits


def _walk_spaces(text: str, start: int, step: int) -> int:
    """The index of the first non-space character from ``start`` in
    ``step`` direction, or the off-the-end sentinel."""
    index = start
    while 0 <= index < len(text) and text[index] == " ":
        index += step
    return index


def _check_cjk_spacing(doc: Document, content: ContentSettings) -> list[Finding]:
    """Flag CJK-Latin boundaries without exactly one space."""
    if not content.cjk_latin_spacing:
        return []
    findings: list[Finding] = []
    for edit in cjk_spacing_edits(doc):
        if edit.length == 0:
            message = "no space between CJK and Latin text; want exactly one"
        else:
            message = f"{edit.length} spaces between CJK and Latin text; want exactly one"
        findings.append(
            Finding(
                file=str(doc.path),
                line=edit.line + 1,
                severity=Severity.WARN,
                rule=RULE_CJK_SPACING,
                message=message,
                col=edit.col + 1,
            )
        )
    return findings


# -- paragraph lines --------------------------------------------------------

#: Scripts and blocks whose neighbouring characters take no space between
#: them when two lines join: the CJK scripts of :data:`_CJK_RANGES` plus the
#: CJK symbols and punctuation block (``、。「」`` and kin) and the full-width
#: forms block (``，。（）`` and kin) — a wrap point between two of them
#: replaced nothing, so the join inserts nothing.
_JOIN_NO_SPACE_RANGES = ("　-〿", *_CJK_RANGES, "＀-￯")
_JOIN_NO_SPACE = re.compile(f"[{''.join(_JOIN_NO_SPACE_RANGES)}]")

#: The three verdicts on one line break inside a paragraph.
_EXEMPT = "exempt"  # a hard break, or a break inside raw inline HTML: left as written
_LITERAL = "literal"  # inside a code span or inline math: newline becomes one space
_INTENT = "intent"  # a wrap: joined the way the author would have typed the line


@dataclass(frozen=True)
class ParagraphJoin:
    """One paragraph's wrapped lines joined.

    Replace the ``count`` raw lines from 0-based ``line`` with ``lines`` —
    shorter than ``count`` by the number of breaks joined; a hard break
    keeps its own line, marker untouched. ``joined`` counts the breaks
    the rewrite removed.
    """

    line: int
    count: int
    lines: list[str]
    joined: int


def paragraph_joins(doc: Document) -> list[ParagraphJoin]:
    """Every paragraph rewrite the one-paragraph-per-line rule asks for.

    A paragraph written over several source lines is one paragraph to
    every renderer — a soft line break renders as a space — so its lines
    join. Each break is judged on its own: a hard break (two or more
    trailing spaces, or a backslash ending the line) is the author's
    intentional line end and keeps its line; a break inside raw inline
    HTML is left as written (joining a comment split across lines could
    switch a directive on); a break inside a code span or inline math
    becomes exactly one space with the surrounding whitespace kept, so
    the span's rendered content is unchanged; every other break is a
    wrap point and joins the way the author would have typed the line —
    one space, none between two CJK characters when the original carried
    no whitespace at the break, and one space whenever it did. Lines
    whose raw slice does not reproduce the scanned content (tabs under
    the scan's column mapping) are left alone. The list carries only
    paragraphs that change, so a finding is exactly a fix.
    """
    joins: list[ParagraphJoin] = []
    dir_lines = directive_lines(doc) if "<!--" in doc.text else frozenset()
    for para in iter_paragraphs(doc):
        raws = [doc.lines[index] for index, _ in para.lines]
        bases = [base for _, base in para.lines]
        pieces = [raw[base:] for raw, base in zip(raws, bases, strict=True)]
        if len(raws) < 2 or pieces != para.content.split("\n"):
            continue
        lines = _join_lines(raws, bases, _classify_breaks(para, raws, dir_lines))
        if len(lines) < len(raws):
            joins.append(
                ParagraphJoin(
                    line=para.lines[0][0],
                    count=len(raws),
                    lines=lines,
                    joined=len(raws) - len(lines),
                )
            )
    return joins


def _classify_breaks(para: ParagraphBlock, raws: list[str], dir_lines: frozenset[int]) -> list[str]:
    """The verdict on every line break of one paragraph, in order."""
    verdicts: list[str] = []
    offset = 0
    for idx, (raw, text) in enumerate(zip(raws[:-1], para.content.split("\n")[:-1], strict=True)):
        line_start = offset
        offset += len(text)
        adjacent_directive = para.lines[idx][0] in dir_lines or para.lines[idx + 1][0] in dir_lines
        verdicts.append(_break_verdict(offset, line_start, para, raw, adjacent_directive))
        offset += 1
    return verdicts


def _break_verdict(
    offset: int, line_start: int, para: ParagraphBlock, raw: str, adjacent_directive: bool
) -> str:
    """One break at content offset ``offset`` (its newline), ``raw`` the line
    it ends."""
    if adjacent_directive or any(start < offset < end for start, end in para.html):
        return _EXEMPT
    for start, end in para.math:
        if start < offset < end:
            if _has_unescaped_percent(para.content[max(start, line_start) : offset]):
                return _EXEMPT
            return _LITERAL
    if any(start < offset < end for start, end in para.protected):
        return _LITERAL
    return _EXEMPT if _is_hard_break(raw) else _INTENT


def _has_unescaped_percent(segment: str) -> bool:
    """True when ``segment`` holds a LaTeX ``%`` comment (even backslash run)."""
    pos = segment.find("%")
    while pos != -1:
        backslashes = len(segment[:pos]) - len(segment[:pos].rstrip("\\"))
        if backslashes % 2 == 0:
            return True
        pos = segment.find("%", pos + 1)
    return False


def _is_hard_break(line: str) -> bool:
    """A hard line break ends ``line``: two or more trailing spaces, or a
    backslash run of odd length (``\\\\`` is an escaped backslash, not a
    break)."""
    if len(line) - len(line.rstrip(" ")) >= 2:
        return True
    backslashes = len(line) - len(line.rstrip("\\"))
    return backslashes % 2 == 1


def _join_lines(raws: list[str], bases: list[int], breaks: list[str]) -> list[str]:
    """The paragraph's raw lines with every joinable break closed."""
    runs: list[list[int]] = [[0]]
    for index, break_ in enumerate(breaks):
        if break_ is _EXEMPT:
            runs.append([index + 1])
        else:
            runs[-1].append(index + 1)
    lines: list[str] = []
    for run in runs:
        piece = raws[run[0]][bases[run[0]] :]
        for index in run[1:]:
            following = raws[index][bases[index] :]
            if breaks[index - 1] is _LITERAL:
                piece = piece + " " + following
                continue
            left = piece.rstrip(" \t")
            right = following.lstrip(" \t")
            padded = left != piece or right != following
            no_space = (
                not padded
                and left
                and right
                and _JOIN_NO_SPACE.match(left[-1])
                and _JOIN_NO_SPACE.match(right[0])
            )
            piece = left + ("" if no_space else " ") + right
        lines.append(raws[run[0]][: bases[run[0]]] + piece)
    return lines


def _check_paragraph_multiline(doc: Document, content: ContentSettings) -> list[Finding]:
    """Flag paragraphs written over more than one source line."""
    if not content.paragraph_multiline:
        return []
    return [
        Finding(
            file=str(doc.path),
            line=join.line + 1,
            severity=Severity.WARN,
            rule=RULE_PARAGRAPH_MULTILINE,
            message=(
                f"paragraph spans {join.count} source lines; a soft line break renders "
                "as a space — put one paragraph on one line (two trailing spaces or a "
                "backslash end a line intentionally)"
            ),
        )
        for join in paragraph_joins(doc)
    ]
