"""The format flow: md-check's write side, the check command's twin.

``mdc format`` rewrites the discovered documents in two alternating
phases: the own formatters first — deterministic rewrites md-check itself
owns, registered in :data:`OWN_FORMATTERS` — then markdownlint's fixers
(on by default: markdownlint's fixes preserve rendering by design;
``[format] not_format`` shapes or vetoes them), then whichever family
last received a change over the documents the other one changed, until a
pass changes nothing (:func:`_converge`, bounded by ``[format]
max_rounds``). A markdownlint fix can uncover own-formatter work (MD009
strips the trailing spaces of a hard break, and the two lines become the
wrapped paragraph ``content.paragraph-multiline`` joins); an own rewrite
can uncover markdownlint work. Neither phase writes the documents before the
final write-back: markdownlint fixes in memory and returns text
(``markdownlint.fix_documents``), so ``--check`` and ``--diff``
preview the exact phases over a pristine tree and differ from a write
run only in not keeping the result.

The write-back spells each file the way it was read: its byte-order mark,
codec, and line-ending style come back, so a UTF-16 file stays UTF-16 and
a CRLF file stays CRLF — unless the project declares a convention
(``[global.content] encoding_mismatch.expected``,
``line_ending_mismatch.expected``): then every file whose rule the check
flow reports is written the convention's way instead, a document that
changes only its storage included (:func:`_target_storage`).
A file whose bytes did not decode cleanly is never rewritten — the text
md-check holds is not what the file says, and a rewrite would spell the
difference into it.

markdownlint fixes only what the check flow would report from it: rules
the effective ``ignore`` vetoes are disabled for the fix, and under a
``select`` narrower than markdownlint's layer the shim turns every other
rule off, so exactly the selected rules fix.

Leftover ``.markdownlint*`` files from earlier setups are not read by
either flow; each distinct one earns a warning pointing at the migration
path (:func:`md_check.providers.external.markdownlint.warn_discovered`).
The warnings go to stderr, and under ``--json`` into the report as well
(:func:`md_check.report.render_format_json`).
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
import difflib
from pathlib import Path

from md_check import schema
from md_check.config import (
    Config,
    effective_content,
    effective_lint,
    effective_reference,
    effective_render,
    merged,
    merged_global,
    verify_rule_patterns,
    warn_own_options_while_off,
)
from md_check.document.directives import suppression_for
from md_check.document.git_eol import GitLineEnding
from md_check.document.model import Document, discover
from md_check.document.storage import (
    LINE_ENDING_STYLES,
    FileEncoding,
    convention_encoding,
    split_lf_lines,
)
from md_check.finding import rule_admitted
from md_check.providers import content
from md_check.providers.base import CheckContext
from md_check.providers.content import paragraph_joins
from md_check.providers.external import markdownlint
from md_check.report import emit, render_format_json
from md_check.util import joined

#: One own formatter: full document text in, full text out (identical when
#: the formatter changes nothing). Formatters run in registration order,
#: each seeing a freshly parsed document carrying the previous one's text.
Formatter = Callable[[Document, Config], str]

#: md-check's own formatters, in run order: the check rule each one is the
#: write side of, paired with its rewriting function. The pairing is the
#: fix-subset contract — a formatter runs only when its rule is one the
#: check flow reports for that file. The two storage rules
#: (``content.encoding-mismatch``, ``content.line-ending-mismatch``) fix at
#: the write-back instead (:func:`_target_storage`) and are not listed.
OWN_FORMATTERS: list[tuple[str, Formatter]] = []


def format_frontmatter(doc: Document, config: Config) -> str:
    """Rewrite a misdialected frontmatter block in the project's expected
    dialect.

    Only blocks the check flow flags change; a block already valid in the
    declared dialect is left byte-identical (comments, key order, and
    quoting style survive). A mapping the target dialect cannot serialize (a
    TOML date into JSON) skips the repair; the finding stays for the check
    flow to report. A ``md-check-disable-file`` covering the rule skips the
    repair too — the fix is whole-block, so only the file verb can suppress
    it, and a suppressed finding is exactly an unfixed one.
    """
    if suppression_for(doc).suppressed(content.RULE_FRONTMATTER_DIALECT, 0):
        return doc.text
    effective = effective_content(config, str(doc.path))
    expected = effective.frontmatter_dialect.expected
    if not effective.frontmatter_dialect.enabled:
        return doc.text
    assessment = content.assess_frontmatter(doc, expected, effective.read_frontmatter_dialects)
    if (
        not any(f.rule == content.RULE_FRONTMATTER_DIALECT for f in assessment.findings)
        or assessment.data is None
    ):
        return doc.text
    try:
        block = content.emit_frontmatter(assessment.data, expected)
    except (TypeError, ValueError):
        return doc.text
    lines = [*block, *doc.lines[doc.frontmatter_range[1] :]]
    text = "\n".join(lines)
    return text + "\n" if doc.text.endswith("\n") else text


def format_cjk_spacing(doc: Document, config: Config) -> str:
    """Space CJK and Latin text exactly one apart, per the check rule.

    The edits come from the rule's own list, so what format fixes is
    exactly what check reports; protected spans (code, math) keep their
    interior and gain a space at the edge at most. Lines a suppression
    directive covers (``<!-- md-check-disable-next-line
    content.cjk-latin-spacing -->``) are left as written, exactly as the
    check flow stops reporting them.
    """
    effective = effective_content(config, str(doc.path))
    if not effective.cjk_latin_spacing:
        return doc.text
    edits = content.cjk_spacing_edits(doc)
    if not edits:
        return doc.text
    suppression = suppression_for(doc)
    edits = [
        edit for edit in edits if not suppression.suppressed(content.RULE_CJK_SPACING, edit.line)
    ]
    if not edits:
        return doc.text
    lines = list(doc.lines)
    for edit in sorted(edits, key=lambda e: (e.line, e.col), reverse=True):
        line = lines[edit.line]
        lines[edit.line] = line[: edit.col] + edit.text + line[edit.col + edit.length :]
    text = "\n".join(lines)
    return text + "\n" if doc.text.endswith("\n") else text


def format_paragraphs(doc: Document, config: Config) -> str:
    """Put each wrapped paragraph on one line, per the check rule.

    The rewrites come from the rule's own list (:func:`md_check.providers.content.paragraph_joins`),
    so what format fixes is exactly what check reports; an intentional
    line end (a hard break) keeps its line, marker untouched. A paragraph
    whose finding a suppression directive covers — anchored at its first
    line — is left as written, exactly as the check flow stops reporting it.
    """
    if not effective_content(config, str(doc.path)).paragraph_multiline:
        return doc.text
    joins = paragraph_joins(doc)
    if not joins:
        return doc.text
    suppression = suppression_for(doc)
    joins = [
        join
        for join in joins
        if not suppression.suppressed(content.RULE_PARAGRAPH_MULTILINE, join.line)
    ]
    if not joins:
        return doc.text
    lines = list(doc.lines)
    for join in sorted(joins, key=lambda j: j.line, reverse=True):
        lines[join.line : join.line + join.count] = join.lines
    text = "\n".join(lines)
    return text + "\n" if doc.text.endswith("\n") else text


OWN_FORMATTERS.append(("content.frontmatter-dialect", format_frontmatter))
OWN_FORMATTERS.append(("content.cjk-latin-spacing", format_cjk_spacing))
OWN_FORMATTERS.append((content.RULE_PARAGRAPH_MULTILINE, format_paragraphs))


def _fix_admits(config: Config, doc: Document, rule: str) -> bool:
    """True when format may fix ``rule`` for ``doc``: the rule is on for the
    document (an own rule's own switch, globally and per file), the check
    flow's effective selection reports it, and ``[format] not_format`` does
    not veto the fix. Fixing is always a subset of reporting — the reverse
    (silencing the check while fixing) has no spelling."""
    rules = effective_lint(config, str(doc.path))
    return (
        _rule_on(config, str(doc.path), rule)
        and rule_admitted(rule, rules.select, rules.ignore)
        and rule_admitted(rule, ["all"], config.format.not_format)
    )


def _rule_on(config: Config, file: str, rule: str) -> bool:
    """Whether the rule ``rule`` runs for ``file``: an own rule follows its
    key's ``enabled`` in the file's effective settings; a markdownlint rule
    is decided by the markdownlint table, not here."""
    where = schema.OWN_RULE_KEYS.get(rule)
    if where is None:
        return True
    section, name = where
    return merged(config, section, file)[name]["enabled"]


def dead_would_format(config: Config) -> list[str]:
    """Warning lines for ``would_format`` entries whose fix cannot run.

    A ``would_format`` pattern only ever re-enables the fixes of
    markdownlint's fix-off rules and the own formatters' rules — the
    rules whose fix state it can change. When such a rule's fix is off
    anyway (``not_format`` vetoes every markdownlint fix, or the global
    check selection never reports the rule), the re-enable is dead weight
    and almost certainly a configuration mistake, so the format flow
    surfaces one warning per dead rule. Per-file selections are
    deliberately not consulted: a section that shapes some files'
    selection is legitimate shaping, while a global contradiction is a
    mistake.
    """
    rules = [
        *(f"markdownlint.{rule}" for rule in sorted(markdownlint.FIX_OFF_RULES)),
        *(rule for rule, _ in OWN_FORMATTERS),
    ]
    lines: list[str] = []
    selection = merged_global(config, "lint")
    for rule in dict.fromkeys(rules):
        if not rule_admitted(rule, config.format.would_format, []):
            continue
        if rule.startswith("markdownlint.") and markdownlint.markdownlint_fix_vetoed(config.format):
            reason = 'not_format vetoes every markdownlint fix (not_format = ["markdownlint"] or ["all"])'
        elif not rule_admitted(rule, selection["select"], selection["ignore"]):
            reason = "the check selection never reports it (a fix is always a subset of check)"
        else:
            continue
        lines.append(f"warning: would_format names {rule}, but {reason} — the fix stays off")
    return lines


def _apply_own_formatters(
    docs: list[Document], config: Config, touched: dict[Path, set[str]] | None = None
) -> list[Document]:
    """Run every own formatter whose rule the check flow reports for the file.

    ``touched``, when given, collects per document the rules of the own
    formatters that changed its text.
    """
    for rule, formatter in OWN_FORMATTERS:
        result: list[Document] = []
        for doc in docs:
            if not _fix_admits(config, doc, rule):
                result.append(doc)
                continue
            text = formatter(doc, config)
            if touched is not None and text != doc.text:
                touched.setdefault(doc.absolute_path, set()).add(rule)
            result.append(_reparse_if_changed(doc, text))
        docs = result
    return docs


def run_format(
    paths: list[Path],
    config: Config,
    *,
    check: bool,
    diff: bool,
    json: bool,
    cache_root: Path,
    runtimes: dict[str, Path],
    notify: Callable[[str], None],
) -> int:
    """Format the documents under ``paths``; returns the process exit code.

    ``check`` and ``diff`` are mutually exclusive preview modes: nothing is
    kept, and the return is 1 when any document would change, 0 otherwise.
    The write mode returns 0 and reports how many files it rewrote.
    ``json`` changes the report's encoding, not what format does: the
    changed documents — each with its storage note and, under ``diff``,
    its patch — and the run's runtime messages go to stdout as one JSON
    document (they reach stderr as well).
    """
    messages: list[str] = []

    def report_and_notify(message: str) -> None:
        messages.append(message)
        notify(message)

    channel = report_and_notify if json else notify
    for warning in config.warnings:
        channel(warning)
    for warning in dead_would_format(config):
        channel(warning)
    documents = [
        Document(
            path,
            math=effective_render(config, str(path)).dollar_math,
            read_encodings=effective_content(config, str(path)).read_encodings,
            bare_urls=effective_reference(config, str(path)).bare_urls,
        )
        for path in discover(paths, config.files.exclude)
    ]
    warn_own_options_while_off(
        config, (str(doc.path) for doc in documents), channel, areas=("content",)
    )
    git_endings = content.git_line_endings(config, documents)
    targets = {
        doc.absolute_path: _Target(
            doc,
            _target_storage(config, doc, git_endings.get(doc.absolute_path)),
            _patch_path(doc.path),
        )
        for doc in documents
    }
    docs = documents
    # The package is at hand for the fixer or for loading customRules; the
    # fixer itself runs only when nothing vetoes it.
    markdownlint_armed = bool(runtimes) and not markdownlint.markdownlint_fix_vetoed(config.format)
    context: CheckContext | None = None
    if runtimes:
        markdownlint.warn_discovered(docs, config, channel)
        context = CheckContext(
            config=config,
            documents=docs,
            notify=channel,
            cache_root=cache_root,
            runtimes=runtimes,
        )
        # Every rule pattern is judged against the custom rules as loaded,
        # before a document changes.
        verify_rule_patterns(config, markdownlint.custom_rule_names(context))
    docs = _apply_own_formatters(docs, config)
    final = {doc.absolute_path: doc.text for doc in docs}
    if markdownlint_armed and context is not None:
        final.update(_converge(docs, context))
    changed = _changed_documents(final, targets, channel)
    return _finish(
        changed, targets, check=check, diff=diff, json=json, messages=messages, notify=notify
    )


def _finish(
    changed: dict[Path, str],
    targets: dict[Path, _Target],
    *,
    check: bool,
    diff: bool,
    json: bool,
    messages: list[str],
    notify: Callable[[str], None],
) -> int:
    """Write the changed documents back (the write mode only), then report
    them the way the mode asks and return the exit code: the JSON document,
    ``would reformat`` lines, patches, or the write mode's ``reformatted``
    line; 1 when a preview mode found documents that would change, 0
    otherwise."""
    ordered = sorted(changed.items())
    if not (check or diff):
        for absolute, text in ordered:
            _write(targets[absolute].original.path, text, targets[absolute].storage.encoding)
    if json:
        emit(
            render_format_json(
                [_json_entry(targets[absolute], text, diff=diff) for absolute, text in ordered],
                messages,
            )
        )
    elif check:
        lines = [f"would reformat: {targets[absolute].original.path}" for absolute, _ in ordered]
        if lines:
            emit("\n".join(lines))
    elif diff:
        emit("".join(_format_report(targets[absolute], text) for absolute, text in ordered))
    elif changed:
        notify(f"reformatted {len(changed)} file{'' if len(changed) == 1 else 's'}")
    return 1 if (check or diff) and changed else 0


@dataclass(frozen=True)
class _Storage:
    """How one document is written back: the encoding, and which storage
    conventions apply their fix to it — a mixed file under the line-ending
    convention is then spelled one way, which a text change alone would
    not do."""

    encoding: FileEncoding
    encoding_convention: bool = False
    line_convention: bool = False

    @property
    def constrains(self) -> bool:
        """Whether a storage convention applies to the document — then the
        check flow judges its storage even when nothing else would change."""
        return self.encoding_convention or self.line_convention

    def changes(self, original: Document) -> bool:
        """Whether spelling ``original``'s own text back this way changes
        the file's bytes: a convention converts it, or the line-ending
        convention spells its mixed line endings one way. A text the
        codec cannot carry counts as changed — a conversion is due and
        impossible."""
        if self.line_convention and original.encoding.endings - {self.encoding.newline}:
            return True
        try:
            return self.encoding.encode(original.text) != original.encoding.encode(original.text)
        except UnicodeEncodeError:
            return True

    def unifies_mixed_endings(self, original: Document) -> bool:
        """Whether a write spells ``original``'s mixed line endings one way
        although no line-ending convention asked for it — the write-back's
        own rule (any CRLF in the file spells CRLF throughout), which no
        check reports: a text change alone triggers it."""
        return not self.line_convention and original.encoding.mixed_endings


@dataclass(frozen=True)
class _Target:
    """One document as format found it and how its write-back would store
    it; ``patch_path`` is the spelling a patch header names."""

    original: Document
    storage: _Storage
    patch_path: str


def _target_storage(
    config: Config, doc: Document, git_ending: GitLineEnding | None = None
) -> _Storage:
    """How a document is written back.

    Its own encoding — the mark, codec, and line ending it was read with —
    unless a storage convention applies to it and its fix is admitted: the
    encoding convention names the mark and codec, the line-ending
    convention the line ending; the other half stays the file's own. A rule
    switched off applies no convention. Under
    ``line_ending_mismatch.expected = "git"`` the convention is the line
    ending git gives the file (``git_ending``); where git converts nothing,
    the rule is off for that file and no convention applies.
    """
    rules = effective_content(config, str(doc.path))
    bom, codec, newline = doc.encoding.bom, doc.encoding.codec, doc.encoding.newline
    encoding_convention = _fix_admits(config, doc, content.RULE_ENCODING)
    if encoding_convention:
        expected = convention_encoding(rules.encoding_mismatch.expected)
        bom, codec = expected.bom, expected.codec
    line_convention = _fix_admits(config, doc, content.RULE_LINE_ENDING)
    style = rules.line_ending_mismatch.expected
    if line_convention and style == schema.GIT:
        # git's convention reaches only the files git converts.
        line_convention = git_ending is not None
        style = git_ending.style if git_ending is not None else ""
    if line_convention:
        newline = LINE_ENDING_STYLES[style]
    return _Storage(FileEncoding(bom, codec, newline), encoding_convention, line_convention)


def _changed_documents(
    final: dict[Path, str], targets: dict[Path, _Target], notify: Callable[[str], None]
) -> dict[Path, str]:
    """The documents format would write, with their final text: those whose
    text changed or whose storage a convention converts, where the bytes
    the write-back spells differ from the file's — a pure-ASCII file under
    an ASCII-superset convention is not rewritten. Two kinds of document
    stay as written instead, each with a warning: one whose bytes did not
    decode cleanly (whenever a rewrite was due or a convention flags it),
    and one whose text the convention's codec cannot carry."""
    changed: dict[Path, str] = {}
    for absolute, text in final.items():
        target = targets[absolute]
        original, storage = target.original, target.storage
        due = text != original.text or storage.changes(original)
        if not original.decodable:
            if due or storage.constrains:
                notify(
                    f"warning: left {original.path} as written — "
                    f"{original.decode_problem()}; a rewrite would change what the file says"
                )
            continue
        if not due:
            continue
        try:
            encoded = storage.encoding.encode(text)
        except UnicodeEncodeError as err:
            character = err.object[err.start : err.end]
            notify(
                f"warning: left {original.path} as written — its text holds "
                f"{character!r}, which {storage.encoding.codec} cannot write; "
                "a rewrite would lose what the file says"
            )
            continue
        if encoded != original.data:
            changed[absolute] = text
    return changed


def _format_report(target: _Target, new: str) -> str:
    """One document's change for ``--diff``: its storage change in words —
    a convention's conversion, or the one-way spelling a text change
    gives a mixed file — then the unified diff of the bytes the write-back
    spells, the way ``git diff`` prints a byte change: the removed lines
    carry the file's line endings as stored, the added lines the
    write-back's, so a pure line-ending conversion is a whole-file hunk,
    and a last line without a newline carries git's marker. The patch
    headers name the target's ``patch_path`` and the output applies with
    ``git apply``; the line in words comes before the patch and is no
    part of it."""
    report = ""
    if (note := _storage_note(target, new)) is not None:
        report += f"{target.original.path}: {note}\n"
    return report + _stored_patch(target, new)


def _json_entry(target: _Target, new: str, *, diff: bool) -> dict[str, str]:
    """One changed document for the JSON report: its path, its storage
    note when the write-back changes how the file is stored, and — under
    ``--diff`` — the patch, the same text the text mode prints."""
    entry: dict[str, str] = {"file": str(target.original.path)}
    if (note := _storage_note(target, new)) is not None:
        entry["storage"] = note
    if diff and (patch := _stored_patch(target, new)):
        entry["diff"] = patch
    return entry


def _storage_note(target: _Target, new: str) -> str | None:
    """The storage change of writing the document back as ``new`` in
    words — ``<before> -> <after>`` — or None when the file stays stored
    as it is: a convention converts it, or a text change spells a mixed
    file's line endings one way."""
    original, storage = target.original, target.storage
    if storage.changes(original) or (
        new != original.text and storage.unifies_mixed_endings(original)
    ):
        return f"{original.encoding.describe()} -> {storage.encoding.describe()}"
    return None


def _stored_patch(target: _Target, new: str) -> str:
    """The unified diff of the bytes the write-back spells for ``new``
    against the file's; empty when the stored text is the same."""
    original, encoding = target.original, target.storage.encoding
    before = original.data[len(original.encoding.bom) :].decode(original.encoding.codec)
    after = new.replace("\n", encoding.newline)
    if before == after:
        return ""
    return _render_diff(target.patch_path, before, after)


def _patch_path(path: Path) -> str:
    """The path a patch header names: the document's path relative to the
    working directory with forward slashes — the spelling ``git diff``
    prints and ``git apply`` resolves — or the display path when the
    document sits outside the working directory."""
    with suppress(ValueError):
        return path.resolve().relative_to(Path.cwd()).as_posix()
    return str(path)


def _reparse_if_changed(doc: Document, text: str) -> Document:
    """The document for ``text``: re-parsed when a formatter changed it."""
    if text == doc.text:
        return doc
    return Document(doc.path, text, math=doc.math, bare_urls=doc.bare_urls)


def _converge(docs: list[Document], context: CheckContext) -> dict[Path, str]:
    """markdownlint's fixers and the own formatters alternating until
    nothing changes, with each pass over the documents the previous pass
    changed: a fix can uncover own-formatter work (MD009 strips the
    trailing spaces of a hard break, and the two lines become the wrapped
    paragraph ``content.paragraph-multiline`` joins) and an own rewrite
    can uncover markdownlint work, so the two families take turns until a pass
    leaves every document as it found it — at most ``[format] max_rounds``
    fixer passes, each a document re-parsed only when its text changed.
    Returns the final text of every document the fixer was allowed to
    rewrite; a document still changing when the cap is reached is
    reported per document with the rules that changed it in the last
    round — the places to look, and what ``not_format`` vetoes — and
    keeps its last text.
    """
    config = context.config
    final: dict[Path, str] = {}
    pending = docs
    rounds = 0
    settled = False
    fixed = markdownlint.FixPass()
    touched: dict[Path, set[str]] = {}
    while pending and rounds < config.format.max_rounds:
        rounds += 1
        fixed = markdownlint.fix_documents(pending, context)
        final.update(fixed.texts)
        changed = [
            doc for doc in pending if fixed.texts.get(doc.absolute_path, doc.text) != doc.text
        ]
        if not changed:
            settled = True
            break
        reparsed = [
            Document(
                doc.path, fixed.texts[doc.absolute_path], math=doc.math, bare_urls=doc.bare_urls
            )
            for doc in changed
        ]
        touched = {}
        reformatted = _apply_own_formatters(reparsed, config, touched)
        final.update({doc.absolute_path: doc.text for doc in reformatted})
        pending = [
            doc
            for doc, before in zip(reformatted, reparsed, strict=True)
            if doc.text != before.text
        ]
    if not settled:
        cap = config.format.max_rounds
        for doc in pending:
            rules = sorted(
                {*fixed.rules.get(doc.absolute_path, ()), *touched.get(doc.absolute_path, ())}
            )
            context.notify(
                f"warning: {doc.path} — formatting did not settle within "
                f"{cap} round{'' if cap == 1 else 's'}: {joined(rules)} kept "
                "changing it — run format again to continue, or veto one of them with not_format "
                "if two fixers keep undoing each other"
            )
    return final


def _write(path: Path, text: str, encoding: FileEncoding) -> None:
    """Write formatted text back in the file's own encoding."""
    path.write_bytes(encoding.encode(text))


#: The line ``git diff`` prints after a last line that carries no newline.
_NO_NEWLINE_MARKER = "\\ No newline at end of file\n"


def _render_diff(patch_path: str, before: str, after: str) -> str:
    """A unified diff of one document's stored text before and after, shaped
    like ``git diff``: every line keeps its line ending, and a last line
    without one is followed by git's marker."""
    return "".join(
        line if line.endswith("\n") else line + "\n" + _NO_NEWLINE_MARKER
        for line in difflib.unified_diff(
            split_lf_lines(before, keepends=True),
            split_lf_lines(after, keepends=True),
            fromfile=patch_path,
            tofile=patch_path,
        )
    )
