"""markdownlint provider unit tests: effective-table grouping (no engine)."""

from __future__ import annotations

from md_check.config import Config, LintOverrides, MarkdownlintOverrides, PerFileRules
from md_check.document import Document
from md_check.providers.style_markdownlint import (
    DISCOVERED_CONFIG_NAMES,
    _engine_groups,
    _fixable,
    _markdownlint_targets,
    discovered_configs,
    warn_discovered,
)
from tests.conftest import make_context, write_doc


def per_file_markdownlint(tables: dict[str, dict]) -> dict[str, PerFileRules]:
    """Wrap rule-settings tables into a per-file mapping."""
    return {
        glob: PerFileRules(markdownlint=MarkdownlintOverrides(config=table))
        for glob, table in tables.items()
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
                lint=LintOverrides(ignore=["MD013"]),
                markdownlint=MarkdownlintOverrides(config={"MD040": False}),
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

    def test_global_table_reaches_the_group_in_check_mode(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.markdownlint.config = {"MD013": {"line_length": 100}, "MD040": False}
        (group,) = _engine_groups([doc], make_context(tmp_path, config=config), fix=False)
        assert group.table == {"MD013": {"line_length": 100}, "MD040": False}

    def test_narrow_select_becomes_the_only_list_and_the_table_stays(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.lint.select = ["markdownlint.MD047"]
        (group,) = _engine_groups([doc], make_context(tmp_path, config=config), fix=True)
        # The user's table is not rewritten (no "default": False, no
        # enables): the selection rides the group's `only` list, and only
        # the ignore vetoes and the format disables join the table.
        assert group.only == ["MD047"]
        assert group.table == {"MD010": False, "MD014": False, "MD044": False}

    def test_narrow_select_keeps_the_user_rule_settings(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.lint.select = ["MD013"]
        config.markdownlint.config = {"MD013": {"line_length": 44}}
        config.per_file = {
            "*a.md": PerFileRules(
                markdownlint=MarkdownlintOverrides(config={"MD013": {"line_length": 33}})
            )
        }
        (group,) = _engine_groups([doc], make_context(tmp_path, config=config), fix=True)
        assert group.only == ["MD013"]
        assert group.table == {  # the per-file table wins over the global one
            "MD013": {"line_length": 33},
            "MD010": False,
            "MD014": False,
            "MD044": False,
        }

    def test_narrow_select_ignore_veto_drops_the_id_from_only(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.lint.select = ["MD013", "MD047"]
        config.lint.ignore = ["MD013"]
        (group,) = _engine_groups([doc], make_context(tmp_path, config=config), fix=True)
        assert group.only == ["MD047"]
        assert group.table == {
            "MD013": False,  # the ignore veto lands on the table
            "MD010": False,
            "MD014": False,
            "MD044": False,
        }

    def test_the_whole_layer_leaves_only_unset(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        (group,) = _engine_groups([doc], make_context(tmp_path, config=config), fix=True)
        assert group.only is None
        config.lint.select = ["markdownlint"]
        (group,) = _engine_groups([doc], make_context(tmp_path, config=config), fix=True)
        assert group.only is None

    def test_groups_differ_by_only_list(self, tmp_path):
        a = write_doc(tmp_path, "a.md", "x\n")
        b = write_doc(tmp_path, "b.md", "x\n")
        config = Config()
        config.lint.select = ["markdownlint"]
        config.per_file = {"*a.md": PerFileRules(lint=LintOverrides(select=["MD047"]))}
        groups = _engine_groups([a, b], make_context(tmp_path, config=config), fix=True)
        assert [(g.only, g.docs) for g in groups] == [
            (["MD047"], [a]),
            (None, [b]),
        ]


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
    def test_per_file_layer_ignore_excludes_document(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.per_file = {"*a.md": PerFileRules(lint=LintOverrides(ignore=["markdownlint"]))}
        assert _markdownlint_targets([doc], config) == []

    def test_per_file_select_without_markdownlint_excludes_document(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.per_file = {"*a.md": PerFileRules(lint=LintOverrides(select=["render"]))}
        assert _markdownlint_targets([doc], config) == []

    def test_enabled_documents_pass_through(self, tmp_path):
        docs = [write_doc(tmp_path, "a.md", "x\n"), write_doc(tmp_path, "b.md", "x\n")]
        config = Config()
        config.per_file = {"*b.md": PerFileRules(lint=LintOverrides(ignore=["MD013"]))}
        assert _markdownlint_targets(docs, config) == docs


class TestDiscoveredConfigs:
    def test_subdirectory_config_governs_files_under_it(self, tmp_path):
        config = tmp_path / "sub" / ".markdownlint.json"
        config.parent.mkdir(parents=True)
        config.write_text("{}", encoding="utf-8")
        inside = write_doc(tmp_path, "sub/a.md", "# A\n")
        outside = write_doc(tmp_path, "b.md", "# B\n")
        found = discovered_configs([inside, outside], tmp_path)
        assert found == {inside.absolute_path: config}

    def test_nearest_config_wins(self, tmp_path):
        project = tmp_path / ".markdownlint-cli2.yaml"
        project.write_text("{}", encoding="utf-8")
        nested = tmp_path / "sub" / ".markdownlint.json"
        nested.parent.mkdir()
        nested.write_text("{}", encoding="utf-8")
        root_doc = write_doc(tmp_path, "a.md", "# A\n")
        sub_doc = write_doc(tmp_path, "sub/b.md", "# B\n")
        found = discovered_configs([root_doc, sub_doc], tmp_path)
        assert found == {
            root_doc.absolute_path: project,
            sub_doc.absolute_path: nested,
        }

    def test_walk_stops_at_the_root_boundary(self, tmp_path):
        # The walk for leftover config files stops at the invocation root (or
        # its ancestors): a config at that level is seen for out-of-tree files
        # but never for files under the root.
        config = tmp_path / ".markdownlint.yml"
        config.write_text("{}", encoding="utf-8")
        root = tmp_path / "proj"
        root.mkdir()
        under = write_doc(tmp_path, "proj/a.md", "# A\n")
        outside = write_doc(tmp_path, "elsewhere/b.md", "# B\n")
        found = discovered_configs([under, outside], root)
        assert found == {outside.absolute_path: config}

    def test_discovery_names_exact(self, tmp_path):
        for name in DISCOVERED_CONFIG_NAMES:
            directory = tmp_path / name.replace(".", "_")
            directory.mkdir()
            (directory / name).write_text("{}", encoding="utf-8")
            doc = write_doc(tmp_path, f"{name.replace('.', '_')}/a.md", "# A\n")
            assert discovered_configs([doc], tmp_path) == {doc.absolute_path: directory / name}, (
                name
            )

    def test_lookalike_names_are_not_discovered(self, tmp_path):
        for name in (
            ".markdownlintignore",
            ".markdownlint-cli2.json",
            "example.markdownlint-cli2.jsonc",
            "markdownlint.json",
        ):
            path = tmp_path / name
            path.write_text("{}", encoding="utf-8")
        doc = write_doc(tmp_path, "a.md", "# A\n")
        assert discovered_configs([doc], tmp_path) == {}

    def test_warn_discovered_announces_once_per_file(self, tmp_path):
        config = tmp_path / "sub" / ".markdownlint.json"
        config.parent.mkdir(parents=True)
        config.write_text("{}", encoding="utf-8")
        inside = write_doc(tmp_path, "sub/a.md", "# A\n")
        outside = write_doc(tmp_path, "b.md", "# B\n")
        warnings: list[str] = []
        warn_discovered(
            [inside, outside], Config(source=tmp_path / ".md-check.toml"), warnings.append
        )
        assert len(warnings) == 1
        assert str(config) in warnings[0]
        assert "[global.markdownlint]" in warnings[0]
        assert '[per-file."<glob>".markdownlint]' in warnings[0]
