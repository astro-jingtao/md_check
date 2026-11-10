"""The format flow: md-check's write side, the check command's twin.

``md-check format`` rewrites the discovered documents in two phases: the
own formatters first — deterministic rewrites md-check itself owns,
registered in :data:`OWN_FORMATTERS` — then markdownlint-cli2's fixers
(``[format] markdownlint_fix``, default on: the engine's fixes preserve
rendering by design). ``--check`` and ``--diff`` preview the same two
phases and keep nothing: the engine phase still fixes the real files
(markdownlint-cli2 has no fixing dry-run), the results are read back, and
the original bytes are restored in a ``finally`` — a crash mid-preview can
at worst leave a file formatted (never corrupted), exactly what a
completed format run would have written.

The engine fixes only what the lint flow would report: rules the effective
``ignore`` vetoes are disabled for the fix, and files under a narrow
``select`` are not fixed at all (``style_markdownlint.fix_documents``).
"""

from __future__ import annotations

from collections.abc import Callable
import difflib
from pathlib import Path

from md_check.config import Config, effective_content
from md_check.document import Document, discover
from md_check.providers import content, style_markdownlint
from md_check.providers.base import CheckContext
from md_check.report import emit

#: One own formatter: full document text in, full text out (identical when
#: the formatter changes nothing). Formatters run in registration order,
#: each seeing a freshly parsed document carrying the previous one's text.
Formatter = Callable[[Document, Config], str]

#: md-check's own formatters, in run order.
OWN_FORMATTERS: list[Formatter] = []


def format_frontmatter(doc: Document, config: Config) -> str:
    """Rewrite a misdialected frontmatter block in the project's dialect.

    Only blocks the check flow flags change: a block already valid in the
    declared dialect is left byte-identical (comments, key order, and
    quoting style survive). A mapping the target dialect cannot serialize
    (a TOML date into JSON) skips the repair; the finding stays for the
    check flow to report.
    """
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
    interior and gain a space at the edge at most.
    """
    effective = effective_content(config, str(doc.path))
    if not effective.cjk_latin_spacing:
        return doc.text
    edits = content.cjk_spacing_edits(doc)
    if not edits:
        return doc.text
    lines = list(doc.lines)
    for edit in sorted(edits, key=lambda e: (e.line, e.col), reverse=True):
        line = lines[edit.line]
        lines[edit.line] = line[: edit.col] + edit.text + line[edit.col + edit.length :]
    text = "\n".join(lines)
    return text + "\n" if doc.text.endswith("\n") else text


OWN_FORMATTERS.append(format_frontmatter)
OWN_FORMATTERS.append(format_cjk_spacing)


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
    documents = [Document(path) for path in discover(paths, config.files.exclude)]
    if not documents:
        return 0
    display = {doc.absolute_path: doc.path for doc in documents}
    originals = {doc.absolute_path: doc.path.read_bytes() for doc in documents}
    original_texts = {doc.absolute_path: doc.text for doc in documents}
    try:
        docs = documents
        for formatter in OWN_FORMATTERS:
            docs = [_reparse_if_changed(doc, formatter(doc, config)) for doc in docs]
        final = {doc.absolute_path: doc.text for doc in docs}
        if config.format.markdownlint_fix and runtimes:
            _stage(docs, final, original_texts, originals)
            context = CheckContext(
                config=config,
                documents=docs,
                notify=notify,
                cache_root=cache_root,
                runtimes=runtimes,
            )
            style_markdownlint.fix_documents(docs, context)
            final = {
                doc.absolute_path: doc.path.read_text(encoding="utf-8", errors="replace").lstrip("﻿")
                for doc in docs
            }
        changed = {
            absolute: text for absolute, text in final.items() if text != original_texts[absolute]
        }
    finally:
        if check or diff:
            _restore(display, originals)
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
        _write(display[absolute], text, originals[absolute])
    if changed:
        notify(f"reformatted {len(changed)} file{'' if len(changed) == 1 else 's'}")
    return 0


def _stage(
    docs: list[Document],
    final: dict[Path, str],
    original_texts: dict[Path, str],
    originals: dict[Path, bytes],
) -> None:
    """Write each formatter's result to disk, so the engine fixes the
    formatted content and not the pre-format original."""
    for doc in docs:
        if final[doc.absolute_path] != original_texts[doc.absolute_path]:
            _write(doc.path, final[doc.absolute_path], originals[doc.absolute_path])


def _restore(display: dict[Path, Path], originals: dict[Path, bytes]) -> None:
    """Put the original bytes back on every file the preview changed.

    Runs in a ``finally``, so an engine failure mid-preview still restores;
    a hard crash before it can at worst leave formatted (never corrupted)
    content, exactly what a completed format run would have written.
    """
    for absolute, original in originals.items():
        path = display[absolute]
        if path.read_bytes() != original:
            path.write_bytes(original)


def _reparse_if_changed(doc: Document, text: str) -> Document:
    """The document for ``text``: re-parsed when a formatter changed it."""
    if text == doc.text:
        return doc
    return Document(doc.path, text)


def _write(path: Path, text: str, original: bytes) -> None:
    """Write formatted text, keeping the original file's dominant line ending."""
    data = text.encode("utf-8")
    if b"\r\n" in original:
        data = data.replace(b"\n", b"\r\n")
    path.write_bytes(data)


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
