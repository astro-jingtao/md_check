"""Lint provider unit tests: per-file markdownlint translation (no engine)."""

from __future__ import annotations

from md_check.config import Config, LintOverrides, PerFileRules
from md_check.document import Document
from md_check.providers.style_markdownlint import _lintable, _per_file_overrides
from tests.conftest import make_context, write_doc


def per_file_markdownlint(tables: dict[str, dict]) -> dict[str, PerFileRules]:
    """Wrap rule-settings tables into a per-file mapping."""
    return {
        glob: PerFileRules(lint=LintOverrides(markdownlint=table)) for glob, table in tables.items()
    }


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
        config.per_file = per_file_markdownlint(
            {
                "*a.md": {"MD040": False, "MD013": {"line_length": 80}},
                "*.md": {"MD025": False, "MD013": {"line_length": 120}},
            }
        )
        overrides = _per_file_overrides(batch, make_context(tmp_path, config=config), tmp_path)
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
        config.per_file = per_file_markdownlint({"*a.md": {"MD040": False}})
        overrides = _per_file_overrides(
            [Document(doc)], make_context(tmp_path, config=config), tmp_path
        )
        assert overrides[0]["combine"] == "merge"

    def test_sections_without_markdownlint_contribute_nothing(self, tmp_path):
        doc = tmp_path / "a.md"
        doc.write_text("x", encoding="utf-8")
        config = Config()
        config.per_file = {"*a.md": PerFileRules(lint=LintOverrides(ignore=["MD013"]))}
        batch = [Document(doc)]
        assert _per_file_overrides(batch, make_context(tmp_path, config=config), tmp_path) == []
        assert _per_file_overrides([], make_context(tmp_path, Config()), tmp_path) == []


class TestLintable:
    def test_per_file_disabled_excludes_document(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.per_file = {"*a.md": PerFileRules(lint=LintOverrides(enabled=False))}
        assert _lintable([doc], config) == []

    def test_per_file_select_without_lint_excludes_document(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.per_file = {"*a.md": PerFileRules(lint=LintOverrides(select=["render"]))}
        assert _lintable([doc], config) == []

    def test_enabled_documents_pass_through(self, tmp_path):
        docs = [write_doc(tmp_path, "a.md", "x\n"), write_doc(tmp_path, "b.md", "x\n")]
        config = Config()
        config.per_file = {"*b.md": PerFileRules(lint=LintOverrides(ignore=["MD013"]))}
        assert _lintable(docs, config) == docs
