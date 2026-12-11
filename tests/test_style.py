"""markdownlint provider unit tests: layer grouping (no npm runtime)."""

from __future__ import annotations

import json
from pathlib import Path

from md_check.config import (
    Config,
    MarkdownlintLayer,
    MarkdownlintOverrides,
    PerFileRules,
)
from md_check.document.model import Document
from md_check.providers.external import markdownlint
from md_check.providers.external.markdownlint import (
    DISCOVERED_CONFIG_NAMES,
    _config_groups,
    _file_layers,
    _fixable,
    _markdownlint_targets,
    _resolve_layers,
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


GLOBAL = ("[global.markdownlint]", {})


def layers(group) -> list[tuple[str, dict]]:
    """A group's tables as (name, table) pairs."""
    return [(layer.name, layer.table) for layer in group.layers]


class TestConfigGroups:
    def test_every_matching_table_stays_a_layer_and_files_group_by_their_layers(self, tmp_path):
        # a.md matches both sections: both tables are its layers, in config
        # order and as written; files sharing one layer list share one group.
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
        groups = _config_groups(batch, make_context(tmp_path, config=config), fix=False)
        assert [(g.docs, layers(g)) for g in groups] == [
            (
                [batch[0]],
                [
                    GLOBAL,
                    (
                        '[per-file."*a.md".markdownlint]',
                        {"MD040": False, "MD013": {"line_length": 80}},
                    ),
                    (
                        '[per-file."*.md".markdownlint]',
                        {"MD025": False, "MD013": {"line_length": 120}},
                    ),
                ],
            ),
            (
                [batch[1], batch[2]],
                [
                    GLOBAL,
                    (
                        '[per-file."*.md".markdownlint]',
                        {"MD025": False, "MD013": {"line_length": 120}},
                    ),
                ],
            ),
            ([batch[3]], [GLOBAL]),
        ]

    def test_fix_selection_becomes_the_off_list(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.per_file = {
            "*a.md": PerFileRules(
                lint={"ignore": ["MD013"]},
                markdownlint=MarkdownlintOverrides(config={"MD040": False}),
            )
        }
        (group,) = _config_groups([doc], make_context(tmp_path, config=config), fix=True)
        # The ignore veto and the format disables ride the group's `off`
        # list; the user's tables are not rewritten.
        assert group.off == ["MD010", "MD013", "MD014", "MD044"]
        assert layers(group) == [
            GLOBAL,
            ('[per-file."*a.md".markdownlint]', {"MD040": False}),
        ]

    def test_would_format_removes_default_off_disables(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.format.would_format = ["MD010"]
        (group,) = _config_groups([doc], make_context(tmp_path, config=config), fix=True)
        assert group.off == ["MD014", "MD044"]

    def test_check_mode_adds_no_translations(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.per_file = {"*a.md": PerFileRules(lint={"ignore": ["MD013"]})}
        (group,) = _config_groups([doc], make_context(tmp_path, config=config), fix=False)
        assert group.only is None
        assert group.off == []
        assert layers(group) == [GLOBAL]
        assert _config_groups([], make_context(tmp_path, Config()), fix=False) == []

    def test_an_empty_extends_adds_no_layer_and_leaves_the_table(self, tmp_path):
        # `extends = []` is the written default: nothing is read, and the key
        # itself is not an entry the rule configuration carries.
        config = Config()
        config.markdownlint.config = {"extends": [], "MD013": {"line_length": 44}}
        config.per_file = per_file_markdownlint({"*.md": {"extends": []}})
        assert _resolve_layers(config, {}) == {
            "[global.markdownlint]": [
                MarkdownlintLayer("[global.markdownlint]", {"MD013": {"line_length": 44}})
            ],
            '[per-file."*.md".markdownlint]': [
                MarkdownlintLayer('[per-file."*.md".markdownlint]', {})
            ],
        }

    def test_the_extends_files_are_read_once_per_context(self, tmp_path, monkeypatch):
        # A run asks for its groups once per check pass and once per format
        # round: the extends files are read on the first ask and kept in the
        # context. A new context — a new run — reads them again.
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.markdownlint.config = {"extends": ["base.json"]}
        shims: list[str] = []

        def fake_run_node(args, timeout):
            shims.append(Path(args[0]).name)
            requested = json.loads(Path(args[1]).read_text(encoding="utf-8"))["files"]
            layers_of = {name: [{"name": name, "table": {"MD040": False}}] for name in requested}
            return json.dumps({"files": layers_of})

        monkeypatch.setattr(markdownlint, "run_node", fake_run_node)
        for run in (1, 2):
            context = make_context(tmp_path, config=config)
            context.runtimes["markdownlint"] = tmp_path
            for fix in (False, True, True):
                (group,) = _config_groups([doc], context, fix=fix)
                assert layers(group) == [("base.json", {"MD040": False}), GLOBAL]
            assert shims == ["markdownlint_extends.mjs"] * run

    def test_global_table_reaches_the_group_in_check_mode(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.markdownlint.config = {"MD013": {"line_length": 100}, "MD040": False}
        (group,) = _config_groups([doc], make_context(tmp_path, config=config), fix=False)
        assert layers(group) == [
            ("[global.markdownlint]", {"MD013": {"line_length": 100}, "MD040": False})
        ]

    def test_narrow_select_becomes_the_only_list_and_the_tables_stay(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.lint = {"select": ["markdownlint.MD047"]}
        (group,) = _config_groups([doc], make_context(tmp_path, config=config), fix=True)
        # The user's tables are not rewritten (no "default": False, no
        # enables): the selection rides the group's `only` list, and only
        # the ignore vetoes and the format disables join `off`.
        assert group.only == ["MD047"]
        assert group.off == ["MD010", "MD014", "MD044"]
        assert layers(group) == [GLOBAL]

    def test_narrow_select_keeps_the_user_rule_settings(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.lint = {"select": ["MD013"]}
        config.markdownlint.config = {"MD013": {"line_length": 44}}
        config.per_file = {
            "*a.md": PerFileRules(
                markdownlint=MarkdownlintOverrides(config={"MD013": {"line_length": 33}})
            )
        }
        (group,) = _config_groups([doc], make_context(tmp_path, config=config), fix=True)
        assert group.only == ["MD013"]
        # Both tables travel: the per-file entry replaces the global options.
        assert layers(group) == [
            ("[global.markdownlint]", {"MD013": {"line_length": 44}}),
            ('[per-file."*a.md".markdownlint]', {"MD013": {"line_length": 33}}),
        ]
        assert group.off == ["MD010", "MD014", "MD044"]

    def test_narrow_select_ignore_veto_drops_the_id_from_only(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.lint = {"select": ["MD013", "MD047"]}
        config.lint["ignore"] = ["MD013"]
        (group,) = _config_groups([doc], make_context(tmp_path, config=config), fix=True)
        assert group.only == ["MD047"]
        assert group.off == ["MD010", "MD013", "MD014", "MD044"]

    def test_the_whole_layer_leaves_only_unset(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        (group,) = _config_groups([doc], make_context(tmp_path, config=config), fix=True)
        assert group.only is None
        config.lint = {"select": ["markdownlint"]}
        (group,) = _config_groups([doc], make_context(tmp_path, config=config), fix=True)
        assert group.only is None

    def test_groups_differ_by_only_list(self, tmp_path):
        a = write_doc(tmp_path, "a.md", "x\n")
        b = write_doc(tmp_path, "b.md", "x\n")
        config = Config()
        config.lint = {"select": ["markdownlint"]}
        config.per_file = {"*a.md": PerFileRules(lint={"select": ["MD047"]})}
        groups = _config_groups([a, b], make_context(tmp_path, config=config), fix=True)
        assert [(g.only, g.docs) for g in groups] == [
            (["MD047"], [a]),
            (None, [b]),
        ]


class TestFileLayers:
    """The tables a file's rule configuration is read from. ``extends`` is a
    list key: a ``[per-file]`` table's plain list replaces the files the
    earlier tables extended, its extend form keeps them."""

    GLOBAL = "[global.markdownlint]"
    DOCS = '[per-file."docs/*.md".markdownlint]'
    RESOLVED = {
        GLOBAL: [
            MarkdownlintLayer("A.jsonc", {"MD013": {"line_length": 70}}),
            MarkdownlintLayer(GLOBAL, {"MD040": False}),
        ],
        DOCS: [
            MarkdownlintLayer("D.jsonc", {"MD013": {"line_length": 110}}),
            MarkdownlintLayer(DOCS, {"MD041": False}),
        ],
    }

    def config(self, per_file_table: dict | None = None) -> Config:
        config = Config()
        config.markdownlint.config = {"extends": "A.jsonc", "MD040": False}
        if per_file_table is not None:
            config.per_file = per_file_markdownlint({"docs/*.md": per_file_table})
        return config

    def test_the_global_tables_files_are_read_for_every_file(self):
        assert [layer.name for layer in _file_layers(self.config(), "a.md", self.RESOLVED)] == [
            "A.jsonc",
            self.GLOBAL,
        ]

    def test_a_per_file_extend_form_keeps_the_global_files(self):
        config = self.config({"extends": {"add": ["D.jsonc"]}, "MD041": False})
        layers = _file_layers(config, "docs/a.md", self.RESOLVED)
        assert [(layer.name, layer.table) for layer in layers] == [
            ("A.jsonc", {"MD013": {"line_length": 70}}),
            (self.GLOBAL, {"MD040": False}),
            ("D.jsonc", {"MD013": {"line_length": 110}}),
            (self.DOCS, {"MD041": False}),
        ]
        # A file the section does not select still reads the global files.
        assert [layer.name for layer in _file_layers(config, "a.md", self.RESOLVED)] == [
            "A.jsonc",
            self.GLOBAL,
        ]

    def test_a_per_file_plain_list_replaces_the_global_files(self):
        # The global table's extended files are not read for the matching
        # files; its own entries still apply, under the per-file table.
        config = self.config({"extends": "D.jsonc", "MD041": False})
        layers = _file_layers(config, "docs/a.md", self.RESOLVED)
        assert [(layer.name, layer.table) for layer in layers] == [
            (self.GLOBAL, {"MD040": False}),
            ("D.jsonc", {"MD013": {"line_length": 110}}),
            (self.DOCS, {"MD041": False}),
        ]

    def test_a_per_file_empty_list_replaces_the_global_files_with_nothing(self):
        # Nothing is extended for the matching files — `extends = []` is a
        # plain list too — so the global table's files are not read.
        config = self.config({"extends": [], "MD041": False})
        resolved = {**self.RESOLVED, self.DOCS: [MarkdownlintLayer(self.DOCS, {"MD041": False})]}
        assert [layer.name for layer in _file_layers(config, "docs/a.md", resolved)] == [
            self.GLOBAL,
            self.DOCS,
        ]

    def test_two_matching_tables_stack_their_own_files(self):
        # A later table's extend form keeps an earlier table's files; each
        # table's own files are read before its own entries.
        other = "docs/manual/*.md"
        other_name = f'[per-file."{other}".markdownlint]'
        config = self.config({"extends": {"add": ["D.jsonc"]}, "MD041": False})
        config.per_file[other] = PerFileRules(
            markdownlint=MarkdownlintOverrides(config={"extends": {"add": ["M.jsonc"]}})
        )
        resolved = {
            **self.RESOLVED,
            other_name: [
                MarkdownlintLayer("M.jsonc", {"MD012": False}),
                MarkdownlintLayer(other_name, {}),
            ],
        }
        layers = _file_layers(config, "docs/manual/a.md", resolved)
        assert [layer.name for layer in layers] == [
            "A.jsonc",
            self.GLOBAL,
            "D.jsonc",
            self.DOCS,
            "M.jsonc",
            other_name,
        ]


class TestFixable:
    def test_narrow_select_with_an_admitted_id_is_fixable(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.lint = {"select": ["MD047"]}
        assert _fixable([doc], config) == [doc]

    def test_narrow_select_with_every_id_vetoed_is_not_fixable(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.lint = {"select": ["MD047"]}
        config.lint["ignore"] = ["MD047"]
        assert _fixable([doc], config) == []

    def test_full_select_is_fixable(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        assert _fixable([doc], Config()) == [doc]


class TestLintable:
    def test_per_file_layer_ignore_excludes_document(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.per_file = {"*a.md": PerFileRules(lint={"ignore": ["markdownlint"]})}
        assert _markdownlint_targets([doc], config) == []

    def test_per_file_select_without_markdownlint_excludes_document(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.per_file = {"*a.md": PerFileRules(lint={"select": ["render"]})}
        assert _markdownlint_targets([doc], config) == []

    def test_enabled_documents_pass_through(self, tmp_path):
        docs = [write_doc(tmp_path, "a.md", "x\n"), write_doc(tmp_path, "b.md", "x\n")]
        config = Config()
        config.per_file = {"*b.md": PerFileRules(lint={"ignore": ["MD013"]})}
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
