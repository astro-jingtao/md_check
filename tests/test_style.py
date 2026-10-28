"""Style provider unit tests: per-file markdownlint translation (no engine)."""

from __future__ import annotations

from pathlib import Path

from md_check.config import Config
from md_check.document import Document
from md_check.finding import PerFileMarkdownlint, PerFileRules
from md_check.providers.base import CheckContext
from md_check.providers.style_markdownlint import _per_file_overrides


def make_context(config: Config, cache: Path) -> CheckContext:
    """A minimal check context around a config."""
    return CheckContext(config=config, documents=[], notify=lambda message: None, cache_root=cache)


class TestPerFileOverrides:
    def test_translation_groups_files_by_first_matching_section(self, tmp_path):
        for name in ("a.md", "sub/b.md", "out/x.md", "z.note"):
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x", encoding="utf-8")
        batch = [Document(tmp_path / name) for name in ("a.md", "sub/b.md", "out/x.md", "z.note")]
        config = Config(
            per_file={
                "*a.md": PerFileRules(markdownlint=PerFileMarkdownlint(config={"MD040": False})),
                "*.md": PerFileRules(
                    markdownlint=PerFileMarkdownlint(config={"MD025": False}, combine="replace")
                ),
            }
        )
        overrides = _per_file_overrides(batch, make_context(config, tmp_path), tmp_path)
        assert overrides == [
            {"filter": ["a.md"], "config": {"MD040": False}, "combine": "merge"},
            {
                "filter": ["sub/b.md", "out/x.md"],
                "config": {"MD025": False},
                "combine": "replace",
            },
        ]

    def test_sections_without_markdownlint_contribute_nothing(self, tmp_path):
        doc = tmp_path / "a.md"
        doc.write_text("x", encoding="utf-8")
        config = Config(per_file={"*a.md": PerFileRules(ignore=["MD013"])})
        batch = [Document(doc)]
        assert _per_file_overrides(batch, make_context(config, tmp_path), tmp_path) == []
        assert _per_file_overrides([], make_context(Config(), tmp_path), tmp_path) == []
