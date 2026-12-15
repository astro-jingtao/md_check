"""Shared test fixtures and helpers."""

from __future__ import annotations

from pathlib import Path

import pytest

from md_check.config import Config
from md_check.document.model import Document
from md_check.document.scan import DollarMath
from md_check.providers.base import CheckContext


def write_doc(tmp_path: Path, name: str, text: str, math: DollarMath | None = None) -> Document:
    """Write a Markdown file and return its parsed Document."""
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return Document(path, math=math)


def make_context(
    tmp_path: Path, config: Config | None = None, documents: list[Document] | None = None
) -> CheckContext:
    """Build a CheckContext over a temp directory with a no-op notify."""
    return CheckContext(
        config=config or Config(),
        documents=documents or [],
        notify=lambda _message: None,
        cache_root=tmp_path / "cache",
        runtimes={},
    )


@pytest.fixture
def ctx(tmp_path):
    """A default CheckContext over the pytest tmp directory."""
    return make_context(tmp_path)
