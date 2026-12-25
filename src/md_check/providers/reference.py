"""Reference layer: link/image targets, anchors, slug collisions, path case.

External tools do not do cross-file reference analysis: markdownlint checks
conventions only (MD051 covers same-file fragments), and URL checkers do
not resolve project-relative targets against the filesystem, let alone
with Windows/Linux case awareness. Everything in this provider is built
on the document scan's link records.
"""

from __future__ import annotations

from collections.abc import Callable
import os
from pathlib import Path, PurePosixPath
import re
from urllib.parse import unquote, urlsplit

from md_check.config import (
    Config,
    ReferenceSettings,
    effective_content,
    effective_reference,
    effective_render,
)
from md_check.document.model import Document, href_to_pure_posix, iter_links
from md_check.document.scan import Link
from md_check.finding import Finding, Severity
from md_check.providers.base import CheckContext

RULE_LINK_MISSING = "reference.link-missing"
RULE_ANCHOR_MISSING = "reference.anchor-missing"
RULE_SLUG_COLLISION = "reference.slug-collision"
RULE_PATH_CASE = "reference.path-case-mismatch"
RULE_MAILTO = "reference.mailto-invalid"

_MAILTO_RE = re.compile(r"^mailto:[^\s@]+@[^\s@]+$")


def check_documents(docs: list[Document], context: CheckContext) -> list[Finding]:
    """Check slug collisions and every link/image target in all documents;
    each rule runs for a document when the document's effective settings
    turn it on."""
    findings: list[Finding] = []
    index = {doc.absolute_path: doc for doc in docs}
    for doc in docs:
        reference = effective_reference(context.config, str(doc.path))
        if reference.slug_collision:
            findings.extend(_check_slug_collisions(doc))
        resolver = _LinkResolver(doc, index, context.config, context.notify, reference)
        for link in iter_links(doc):
            findings.extend(resolver.check(link))
    return findings


def _check_slug_collisions(doc: Document) -> list[Finding]:
    """Warn on headings whose base slug collides with an earlier heading.

    GitHub disambiguates duplicates to ``slug-1``, ``slug-2``; two headings
    claiming one anchor text means links to the bare slug silently target
    the first — MD024 does not catch textually different headings that
    slug-collide (``A-B`` vs ``A B``).
    """
    findings: list[Finding] = []
    first_line: dict[str, int] = {}
    for heading in doc.headings():
        if not heading.slug or heading.slug not in first_line:
            first_line.setdefault(heading.slug, heading.line)
            continue
        findings.append(
            Finding(
                file=str(doc.path),
                line=heading.line,
                severity=Severity.WARN,
                rule=RULE_SLUG_COLLISION,
                message=(
                    f"heading slug '{heading.slug}' collides with the heading "
                    f"at line {first_line[heading.slug]} "
                    "(GitHub disambiguates this one to "
                    f"'{heading.slug}-1')"
                ),
            )
        )
    return findings


class _LinkResolver:
    """Resolves one document's link targets against the run's documents.

    Parameters
    ----------
    doc : Document
        The document whose links are being checked.
    index : dict[Path, Document]
        Documents of this run, by resolved path.
    config : Config
        The run configuration; an on-demand parse of a link target runs
        under the target's own effective render settings.
    notify : Callable[[str], None]
        Visible warning channel for an unparseable anchor target.
    reference : ReferenceSettings
        The document's effective reference settings: which rules are on.
    """

    def __init__(
        self,
        doc: Document,
        index: dict[Path, Document],
        config: Config,
        notify: Callable[[str], None],
        reference: ReferenceSettings,
    ) -> None:
        self.doc = doc
        self.index = index
        self.config = config
        self.notify = notify
        self.reference = reference
        self.parsed: dict[Path, Document] = {}

    def check(self, link: Link) -> list[Finding]:
        """Classify one link's href and run the checks that apply to it."""
        split = urlsplit(link.href)
        if split.scheme in ("http", "https"):
            return []  # the URL reachability provider owns these
        if split.scheme == "mailto":
            return self._mailto(link)
        if split.scheme and len(split.scheme) > 1:
            return []  # unknown scheme (ftp:, vscode:, ...) — not verifiable here
        return self._local(link)

    def _mailto(self, link: Link) -> list[Finding]:
        """Format-check a mailto link."""
        if not self.reference.mailto_invalid or _MAILTO_RE.match(link.href):
            return []
        return [
            _finding(
                self.doc,
                link,
                Severity.WARN,
                RULE_MAILTO,
                f"invalid mailto address: {link.href}",
            )
        ]

    def _local(self, link: Link) -> list[Finding]:
        """Resolve a project-local target and verify its anchor."""
        href = link.href
        target, _, fragment = href.partition("#")
        doc = self.doc
        if not target:
            # Page-internal fragment; empty fragment ('#' or '') anchors nowhere.
            if fragment and self.reference.anchor_missing:
                return self._check_anchor(fragment, doc, link)
            return []

        resolved, mismatches = _resolve_case_sensitive(doc.base_dir, href_to_pure_posix(target))
        if resolved is None:
            if not self.reference.link_missing:
                return []
            return [
                _finding(
                    doc,
                    link,
                    Severity.ERROR,
                    RULE_LINK_MISSING,
                    f"link target does not exist: {href}",
                )
            ]
        findings = (
            [
                _finding(
                    doc,
                    link,
                    Severity.WARN,
                    RULE_PATH_CASE,
                    f"path segment case mismatch: wrote '{written}', actual '{actual}' "
                    "(works on Windows, 404 on case-sensitive systems)",
                )
                for written, actual in mismatches
            ]
            if self.reference.path_case_mismatch
            else []
        )
        if (
            fragment
            and self.reference.anchor_missing
            and resolved.suffix.lower()
            in (
                ".md",
                ".markdown",
            )
        ):
            target_doc = self._document_for(resolved)
            if target_doc is not None:
                findings.extend(self._check_anchor(fragment, target_doc, link))
            else:
                self.notify(
                    f"warning: {doc.path}:{link.line}:{link.col}: cannot parse {resolved} "
                    f"for anchor verification of '#{fragment}'"
                )
        return findings

    def _check_anchor(self, fragment: str, target_doc: Document, link: Link) -> list[Finding]:
        """Verify a fragment against the target document's GitHub anchors.

        A GitHub page percent-decodes the fragment and matches it against
        the anchors case-insensitively; the anchors themselves stay the
        lowercase slugs.
        """
        anchors = {anchor.casefold() for anchor in target_doc.effective_anchors()}
        if unquote(fragment).casefold() in anchors:
            return []
        return [
            _finding(
                self.doc,
                link,
                Severity.WARN,
                RULE_ANCHOR_MISSING,
                f"anchor '#{fragment}' not found in {target_doc.path}",
            )
        ]

    def _document_for(self, resolved: Path) -> Document | None:
        """Return the parsed document for a resolved path, parsing on demand."""
        if resolved in self.index:
            return self.index[resolved]
        if resolved in self.parsed:
            return self.parsed[resolved]
        try:
            document = Document(
                resolved,
                math=effective_render(self.config, str(resolved)).dollar_math,
                read_encodings=effective_content(self.config, str(resolved)).read_encodings,
            )
        except OSError:
            return None
        self.parsed[resolved] = document
        return document


def _resolve_case_sensitive(
    base: Path, rel: PurePosixPath
) -> tuple[Path | None, list[tuple[str, str]]]:
    """Walk a relative path segment by segment against the real filesystem.

    Exact segment names pass through; a segment that only differs in case
    from the real entry resolves but is recorded as a mismatch; a segment
    with no case-insensitive match aborts with None.
    """
    current = base
    mismatches: list[tuple[str, str]] = []
    for segment in rel.parts:
        if segment in ("", "."):
            continue
        if segment == "..":
            current = current.parent
            continue
        try:
            entries = {entry.name for entry in os.scandir(current)}
        except OSError:
            return None, mismatches
        if segment in entries:
            current = current / segment
            continue
        folded = {name.casefold(): name for name in entries}
        actual = folded.get(segment.casefold())
        if actual is None:
            return None, mismatches
        mismatches.append((segment, actual))
        current = current / actual
    return current, mismatches


def _finding(doc: Document, link: Link, severity: Severity, rule: str, message: str) -> Finding:
    """Assemble a finding anchored to a link's own opener."""
    return Finding(
        file=str(doc.path),
        line=link.line,
        col=link.col,
        severity=severity,
        rule=rule,
        message=message,
    )
