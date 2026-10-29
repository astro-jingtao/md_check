"""Style provider unit tests: per-file markdownlint translation (no engine)."""

from __future__ import annotations

from pathlib import Path

from md_check.config import Config
from md_check.document import Document
from md_check.finding import PerFileRules
from md_check.providers.base import CheckContext
from md_check.providers.style_markdownlint import _per_file_overrides


def make_context(config: Config, cache: Path) -> CheckContext:
    """A minimal check context around a config."""
    return CheckContext(config=config, documents=[], notify=lambda message: None, cache_root=cache)


class TestPerFileOverrides:
    def test_union_merges_sections_and_groups_by_table(self, tmp_path):
        # a.md matches both sections: its table is the union (later wins per
        # rule id); files sharing one effective table share one entry.
        for name in ("a.md", "sub/b.md", "out/x.md", "z.note"):
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x", encoding="utf-8")
        batch = [Document(tmp_path / name) for name in ("a.md", "sub/b.md", "out/x.md", "z.note")]
        config = Config()
        config.lint.per_file = {
            "*a.md": PerFileRules(markdownlint={"MD040": False, "MD013": {"line_length": 80}}),
            "*.md": PerFileRules(markdownlint={"MD025": False, "MD013": {"line_length": 120}}),
        }
        overrides = _per_file_overrides(batch, make_context(config, tmp_path), tmp_path)
        assert overrides == [
            {
                "filter": ["a.md"],
                "config": {"MD040": False, "MD013": {"line_length": 120}, "MD025": False},
                "combine": "merge",
            },
            {
                "filter": ["sub/b.md", "out/x.md"],
                "config": {"MD025": False, "MD013": {"line_length": 120}},
                "combine": "merge",
            },
        ]

    def test_engine_always_receives_merge(self, tmp_path):
        doc = tmp_path / "a.md"
        doc.write_text("x", encoding="utf-8")
        config = Config()
        config.lint.per_file = {"*a.md": PerFileRules(markdownlint={"MD040": False})}
        overrides = _per_file_overrides([Document(doc)], make_context(config, tmp_path), tmp_path)
        assert overrides[0]["combine"] == "merge"

    def test_sections_without_markdownlint_contribute_nothing(self, tmp_path):
        doc = tmp_path / "a.md"
        doc.write_text("x", encoding="utf-8")
        config = Config()
        config.lint.per_file = {"*a.md": PerFileRules(ignore=["MD013"])}
        batch = [Document(doc)]
        assert _per_file_overrides(batch, make_context(config, tmp_path), tmp_path) == []
        assert _per_file_overrides([], make_context(Config(), tmp_path), tmp_path) == []
