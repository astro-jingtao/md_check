"""Lint provider unit tests: effective-table grouping (no engine)."""

from __future__ import annotations

from md_check.config import Config, LintOverrides, PerFileRules
from md_check.document import Document
from md_check.providers.style_markdownlint import _engine_groups, _fixable, _lintable
from tests.conftest import make_context, write_doc


def per_file_markdownlint(tables: dict[str, dict]) -> dict[str, PerFileRules]:
    """Wrap rule-settings tables into a per-file mapping."""
    return {
        glob: PerFileRules(lint=LintOverrides(markdownlint=table)) for glob, table in tables.items()
    }


class TestEngineGroups:
    def test_union_merges_sections_and_groups_by_table(self, tmp_path):
        # a.md matches both sections: its table is the union (later wins per
        # rule id); files sharing one effective table share one group.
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
        groups = _engine_groups(batch, make_context(tmp_path, config=config), fix=False)
        assert [(g.docs, g.table) for g in groups] == [
            (
                [batch[0]],
                {"MD040": False, "MD013": {"line_length": 120}, "MD025": False},
            ),
            (
                [batch[1], batch[2]],
                {"MD025": False, "MD013": {"line_length": 120}},
            ),
            ([batch[3]], {}),
        ]

    def test_fix_selection_joins_the_table(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.per_file = {
            "*a.md": PerFileRules(
                lint=LintOverrides(ignore=["MD013"], markdownlint={"MD040": False})
            )
        }
        (group,) = _engine_groups([doc], make_context(tmp_path, config=config), fix=True)
        assert group.table == {
            "MD040": False,
            "MD013": False,
            "MD010": False,
            "MD014": False,
            "MD044": False,
        }

    def test_would_format_removes_default_off_disables(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.format.would_format = ["MD010"]
        (group,) = _engine_groups([doc], make_context(tmp_path, config=config), fix=True)
        assert group.table == {"MD014": False, "MD044": False}

    def test_check_mode_adds_no_disables(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.per_file = {"*a.md": PerFileRules(lint=LintOverrides(ignore=["MD013"]))}
        (group,) = _engine_groups([doc], make_context(tmp_path, config=config), fix=False)
        assert group.table == {}
        assert _engine_groups([], make_context(tmp_path, Config()), fix=False) == []

    def test_narrow_select_translates_disable_all_and_enable(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.lint.select = ["lint.MD047"]
        (group,) = _engine_groups([doc], make_context(tmp_path, config=config), fix=True)
        assert group.table == {
            "default": False,
            "MD047": True,
            "MD010": False,
            "MD014": False,
            "MD044": False,
        }

    def test_narrow_select_enable_keeps_rule_settings(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.lint.select = ["MD013"]
        config.lint.markdownlint.settings = {"config": {"MD013": {"line_length": 44}}}
        config.per_file = {
            "*a.md": PerFileRules(lint=LintOverrides(markdownlint={"MD013": {"line_length": 33}}))
        }
        (group,) = _engine_groups([doc], make_context(tmp_path, config=config), fix=True)
        assert group.table == {
            "default": False,
            "MD013": {"line_length": 33},  # the per-file table wins over the global one
            "MD010": False,
            "MD014": False,
            "MD044": False,
        }

    def test_narrow_select_ignore_veto_drops_the_enable(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.lint.select = ["MD013", "MD047"]
        config.lint.ignore = ["MD013"]
        (group,) = _engine_groups([doc], make_context(tmp_path, config=config), fix=True)
        assert group.table == {
            "default": False,
            "MD047": True,
            "MD013": False,  # the ignore veto lands after the enable
            "MD010": False,
            "MD014": False,
            "MD044": False,
        }


class TestFixable:
    def test_narrow_select_with_an_admitted_id_is_fixable(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.lint.select = ["MD047"]
        assert _fixable([doc], config) == [doc]

    def test_narrow_select_with_every_id_vetoed_is_not_fixable(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.lint.select = ["MD047"]
        config.lint.ignore = ["MD047"]
        assert _fixable([doc], config) == []

    def test_full_select_is_fixable(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        assert _fixable([doc], Config()) == [doc]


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
