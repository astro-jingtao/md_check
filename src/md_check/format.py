"""The format flow: md-check's write side, the check command's twin.

``mdc format`` rewrites the discovered documents in two phases: the
own formatters first — deterministic rewrites md-check itself owns,
registered in :data:`OWN_FORMATTERS` — then markdownlint's fixers
(``[format] markdownlint_fix``, default on: markdownlint's fixes preserve
rendering by design). Neither phase writes the documents before the final
write-back: markdownlint fixes in memory and returns text
(``style_markdownlint.fix_documents``), so ``--check`` and ``--diff``
preview the exact two phases over a pristine tree and differ from a write
run only in not keeping the result.

The write-back spells each file the way it was read: its byte-order mark,
codec, and line-ending style come back, so a UTF-16 file stays UTF-16 and
a CRLF file stays CRLF. A file whose bytes did not decode cleanly is never
rewritten — the text md-check holds is not what the file says, and a
rewrite would spell the difference into it.

markdownlint fixes only what the lint flow would report: rules the
effective ``ignore`` vetoes are disabled for the fix, and a ``select``
narrower than the lint layer is translated for markdownlint as
disable-all-then-enable, so exactly the selected rules fix.

Leftover ``.markdownlint*`` files from earlier setups are not read by
either flow; each distinct one earns a warning pointing at the migration
path (:func:`md_check.providers.style_markdownlint.warn_discovered`).
"""

from __future__ import annotations

from collections.abc import Callable
import difflib
from pathlib import Path

from md_check.config import Config, effective_content, effective_lint, effective_render
from md_check.directives import suppression_for
from md_check.document import Document, FileEncoding, discover
from md_check.finding import rule_admitted
from md_check.providers import content, style_markdownlint
from md_check.providers.base import CheckContext
from md_check.providers.content import paragraph_joins
from md_check.report import emit

#: One own formatter: full document text in, full text out (identical when
#: the formatter changes nothing). Formatters run in registration order,
#: each seeing a freshly parsed document carrying the previous one's text.
Formatter = Callable[[Document, Config], str]

#: md-check's own formatters, in run order: the check rule each one is the
#: write side of, paired with its rewriting function. The pairing is the
#: fix-subset contract — a formatter runs only when its rule is one the
#: check flow reports for that file.
OWN_FORMATTERS: list[tuple[str, Formatter]] = []


def format_frontmatter(doc: Document, config: Config) -> str:
    """Rewrite a misdialected frontmatter block in the project's dialect.

    Only blocks the check flow flags change: a block already valid in the
    declared dialect is left byte-identical (comments, key order, and
    quoting style survive). A mapping the target dialect cannot serialize
    (a TOML date into JSON) skips the repair; the finding stays for the
    check flow to report. A ``md-check-disable-file`` covering the rule
    skips the repair too — the fix is whole-block, so only the file verb
    can suppress it, and a suppressed finding is exactly an unfixed one.
    """
    if suppression_for(doc).suppressed(content.RULE_FRONTMATTER_DIALECT, 0):
        return doc.text
    effective = effective_content(config, str(doc.path))
    assessment = content.assess_frontmatter(doc, effective.frontmatter)
    if not assessment.findings or assessment.data is None:
        return doc.text
    try:
        block = content.emit_frontmatter(assessment.data, effective.frontmatter.format)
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
    """True when format may fix ``rule`` for ``doc``: the check flow's
    effective selection reports the rule, and ``[format] not_format`` does
    not veto the fix. Fixing is always a subset of reporting — the reverse
    (silencing the check while fixing) has no spelling."""
    rules = effective_lint(config, str(doc.path))
    return rule_admitted(rule, rules.select, rules.ignore) and rule_admitted(
        rule, ["all"], config.format.not_format
    )


def dead_would_format(config: Config) -> list[str]:
    """Warning lines for ``would_format`` entries whose fix cannot run.

    A ``would_format`` pattern only ever re-enables the fixes of
    markdownlint's fix-off rules and the own formatters' rules — the
    rules whose fix state it can change. When such a rule's fix is off
    anyway (the markdownlint fixer is off, the lint layer is off,
    or the global check selection never reports the rule), the re-enable
    is dead weight and
    almost certainly a configuration mistake, so the format flow surfaces
    one warning per dead rule. Per-file selections are deliberately not
    consulted: a section that shapes some files' selection is legitimate
    shaping, while a global contradiction is a mistake.
    """
    rules = [
        *(f"lint.{rule}" for rule in sorted(style_markdownlint.FIX_OFF_RULES)),
        *(rule for rule, _ in OWN_FORMATTERS),
    ]
    lines: list[str] = []
    for rule in dict.fromkeys(rules):
        if not rule_admitted(rule, config.format.would_format, []):
            continue
        if rule.startswith("lint.") and not config.format.markdownlint_fix:
            reason = "the markdownlint fixer is off ([format] markdownlint_fix = false)"
        elif rule.startswith("lint.") and not config.lint.enabled:
            reason = "the lint layer is off ([global.lint] enabled = false)"
        elif not rule_admitted(rule, config.lint.select, config.lint.ignore):
            reason = "the check selection never reports it (a fix is always a subset of check)"
        else:
            continue
        lines.append(f"warning: would_format names {rule}, but {reason} — the fix stays off")
    return lines


def _apply_own_formatters(docs: list[Document], config: Config) -> list[Document]:
    """Run every own formatter whose rule the check flow reports for the file."""
    for rule, formatter in OWN_FORMATTERS:
        docs = [
            _reparse_if_changed(doc, formatter(doc, config))
            if _fix_admits(config, doc, rule)
            else doc
            for doc in docs
        ]
    return docs


def run_format(
    paths: list[Path],
    config: Config,
    *,
    check: bool,
    diff: bool,
    cache_root: Path,
    runtimes: dict[str, Path],
    notify: Callable[[str], None],
) -> int:
    """Format the documents under ``paths``; returns the process exit code.

    ``check`` and ``diff`` are mutually exclusive preview modes: nothing is
    kept, and the return is 1 when any document would change, 0 otherwise.
    The write mode returns 0 and reports how many files it rewrote.
    """
    for warning in dead_would_format(config):
        notify(warning)
    documents = [
        Document(path, math=effective_render(config, str(path)).dollar_math())
        for path in discover(paths, config.files.exclude)
    ]
    if not documents:
        return 0
    display = {doc.absolute_path: doc.path for doc in documents}
    encodings = {doc.absolute_path: doc.encoding for doc in documents}
    original_texts = {doc.absolute_path: doc.text for doc in documents}
    docs = documents
    engine_armed = config.format.markdownlint_fix and bool(runtimes)
    if engine_armed:
        style_markdownlint.warn_discovered(docs, config, notify)
    docs = _apply_own_formatters(docs, config)
    final = {doc.absolute_path: doc.text for doc in docs}
    if engine_armed:
        context = CheckContext(
            config=config,
            documents=docs,
            notify=notify,
            cache_root=cache_root,
            runtimes=runtimes,
        )
        final.update(style_markdownlint.fix_documents(docs, context))
    rewritten = {
        absolute: text for absolute, text in final.items() if text != original_texts[absolute]
    }
    changed = _keep_decodable(rewritten, documents, display, notify)
    if check:
        lines = [f"would reformat: {display[absolute]}" for absolute in sorted(changed)]
        if lines:
            emit("\n".join(lines))
        return 1 if changed else 0
    if diff:
        emit(
            "".join(
                _render_diff(display[absolute], original_texts[absolute], text)
                for absolute, text in sorted(changed.items())
            )
        )
        return 1 if changed else 0
    for absolute, text in sorted(changed.items()):
        _write(display[absolute], text, encodings[absolute])
    if changed:
        notify(f"reformatted {len(changed)} file{'' if len(changed) == 1 else 's'}")
    return 0


def _reparse_if_changed(doc: Document, text: str) -> Document:
    """The document for ``text``: re-parsed when a formatter changed it."""
    if text == doc.text:
        return doc
    return Document(doc.path, text, math=doc.math)


def _keep_decodable(
    rewritten: dict[Path, str],
    documents: list[Document],
    display: dict[Path, Path],
    notify: Callable[[str], None],
) -> dict[Path, str]:
    """The rewrites to keep: minus the documents whose bytes did not decode
    cleanly — each of those earns a warning and stays as written."""
    decodable = {doc.absolute_path for doc in documents if doc.decodable}
    codecs = {doc.absolute_path: doc.encoding.codec for doc in documents}
    for absolute in sorted(set(rewritten) - decodable):
        notify(
            f"warning: left {display[absolute]} as written — its bytes are not clean "
            f"{codecs[absolute]} text, and a rewrite would change what they say"
        )
    return {absolute: text for absolute, text in rewritten.items() if absolute in decodable}


def _write(path: Path, text: str, encoding: FileEncoding) -> None:
    """Write formatted text back in the file's own encoding."""
    path.write_bytes(encoding.encode(text))


def _render_diff(path: Path, original: str, new: str) -> str:
    """A unified diff of one document's format change."""
    return "".join(
        difflib.unified_diff(
            original.splitlines(keepends=True),
            new.splitlines(keepends=True),
            fromfile=str(path),
            tofile=str(path),
        )
    )
