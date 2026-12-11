"""Provider protocol and the shared check context."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from md_check.config import Config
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
    """

    config: Config
    documents: list[Document]
    notify: Callable[[str], None]
    cache_root: Path
    runtimes: dict[str, Path] = field(default_factory=dict)


class Provider(Protocol):
    """A check layer over a set of documents."""

    def check_documents(self, docs: list[Document], context: CheckContext) -> list[Finding]:
        """Run the provider's checks and return findings (pre-override)."""
        ...
