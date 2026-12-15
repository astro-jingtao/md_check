"""Provider protocol and the shared check context."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from md_check.config import Config, MarkdownlintLayer
from md_check.document.model import Document
from md_check.finding import Finding


@dataclass
class CheckContext:
    """Everything a provider may need beyond the documents themselves.

    Parameters
    ----------
    config : Config
        Fully-resolved configuration.
    documents : list[Document]
        All documents in the run (for cross-file reference resolution).
    notify : Callable[[str], None]
        Visible message channel (stderr) for runtime progress and warnings;
        never used for findings, which go through the report.
    cache_root : Path
        md-check cache directory (URL result cache lives here).
    runtimes : dict[str, Path]
        tool id to npm package install dir, filled by the orchestrator for
        every external tool it ensured (markdownlint, katex, mermaid).
    markdownlint_extends : dict[str, list[MarkdownlintLayer]] | None
        The markdownlint tables' extends files, by table name — the
        markdownlint provider reads them on its first pass of the run and
        keeps them here, since the format flow asks every round. None
        until read.
    markdownlint_custom_rules : tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] | None
        Loaded custom-rule metadata as ``((names, tags), ...)`` — queried once
        per run when ``customRules`` is configured so Python folds custom and
        built-in rules under one path. None until loaded.
    markdownlint_custom_warnings : bool
        Whether the duplicate warnings over the loaded custom rules were
        emitted this run; they need the extends files, which read later
        than the rules may load.
    """

    config: Config
    documents: list[Document]
    notify: Callable[[str], None]
    cache_root: Path
    runtimes: dict[str, Path] = field(default_factory=dict)
    markdownlint_extends: dict[str, list[MarkdownlintLayer]] | None = None
    markdownlint_custom_rules: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] | None = None
    markdownlint_custom_warnings: bool = False


class Provider(Protocol):
    """A check layer over a set of documents."""

    def check_documents(self, docs: list[Document], context: CheckContext) -> list[Finding]:
        """Run the provider's checks and return findings (pre-override)."""
        ...
