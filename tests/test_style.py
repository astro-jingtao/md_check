"""markdownlint provider unit tests (no npm runtime): resolving a file's
rule configuration from its tables, the extends chain walk, grouping, and
file discovery."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from md_check.config import (
    Config,
    ConfigError,
    MarkdownlintLayer,
    MarkdownlintOverrides,
    OptionsWhileOff,
    PerFileRules,
)
from md_check.document.model import Document
from md_check.providers.base import CheckContext
from md_check.providers.external import markdownlint
from md_check.providers.external.markdownlint import (
    DISCOVERED_CONFIG_NAMES,
    FIX_OFF_RULES,
    _config_groups,
    _file_layers,
    _fixable,
    _markdownlint_targets,
    _read_extends,
    _resolve_layers,
    _rule_vocabulary,
    discovered_configs,
    fold,
    warn_discovered,
)
from md_check.schema import MARKDOWNLINT_RULES
from tests.conftest import make_context, write_doc


def per_file_markdownlint(tables: dict[str, dict]) -> dict[str, PerFileRules]:
    """Wrap rule-settings tables into a per-file mapping."""
    return {
        glob: PerFileRules(markdownlint=MarkdownlintOverrides(config=table))
        for glob, table in tables.items()
    }


GLOBAL = "[global.markdownlint]"
DOCS = '[per-file."docs/*.md".markdownlint]'


def on_rules(group) -> dict[str, object]:
    """The entries a group's configuration leaves on, by rule name."""
    return {rule: entry for rule, entry in group.config.items() if entry}


def entry(group, rule: str) -> object:
    """One rule's resolved entry in a group's configuration."""
    return group.config[rule]


def vocabulary() -> dict[str, tuple[str, ...]]:
    """The built-in vocabulary: every rule's id, aliases, and tags."""
    return _rule_vocabulary(make_context(Path(".")))


def folded(*tables: dict, only: list[str] | None = None, off: list[str] = ()) -> object:
    """Fold the given tables, each its own layer named by its position."""
    return fold(
        [MarkdownlintLayer(f"layer{index}", table) for index, table in enumerate(tables)],
        vocabulary(),
        only=only,
        off=off,
    )


class TestFold:
    """The tables of a file's rule configuration, read in order, resolve to
    one entry per rule. A settings table carries options and never turns a
    rule on — where the rule is off, the options go unused and the entry is
    reported; a later table writes its options option by option."""

    def test_every_rule_starts_on_and_an_entry_names_its_rule(self):
        result = folded({"MD013": {"line_length": 30}, "MD040": False})
        assert entry(result, "MD013") == {"enabled": True, "line_length": 30}
        assert entry(result, "MD040") is False
        assert entry(result, "MD047") == {"enabled": True}
        assert result.options_while_off == []
        assert result.unknown == []
        assert len(result.config) == len(MARKDOWNLINT_RULES)

    def test_a_rule_default_turns_off_stays_off_when_given_options(self):
        result = folded({"default": False, "MD013": {"line_length": 30}})
        assert entry(result, "MD013") is False
        assert result.options_while_off == [
            OptionsWhileOff("MD013", "layer0", "layer0", "default = false")
        ]
        assert result.options_while_off[0].message() == (
            "warning: layer0: MD013 is given options but stays off — layer0 turns it off "
            "(default = false); add enabled = true to its table, or drop the options"
        )

    def test_enabled_next_to_the_options_runs_the_rule_with_them(self):
        result = folded({"default": False, "MD013": {"enabled": True, "line_length": 30}})
        assert entry(result, "MD013") == {"enabled": True, "line_length": 30}
        assert entry(result, "MD047") is False
        assert result.options_while_off == []

    def test_a_tag_turning_rules_off_is_not_undone_by_a_settings_object(self):
        result = folded({"whitespace": False, "MD009": {"br_spaces": 2}})
        assert entry(result, "MD009") is False
        assert entry(result, "MD010") is False  # whitespace keys it too
        assert entry(result, "MD047") == {"enabled": True}  # blank_lines is another tag
        assert [(e.rule, e.because) for e in result.options_while_off] == [
            ("MD009", "whitespace = false")
        ]

    def test_a_per_file_table_gives_options_to_a_rule_the_global_table_turns_off(self):
        result = folded({"MD013": False}, {"MD013": {"line_length": 30}})
        assert entry(result, "MD013") is False
        assert result.options_while_off == [
            OptionsWhileOff("MD013", "layer1", "layer0", "MD013 = false")
        ]
        result = folded({"MD013": False}, {"MD013": {"enabled": True, "line_length": 30}})
        assert entry(result, "MD013") == {"enabled": True, "line_length": 30}
        assert result.options_while_off == []

    def test_options_the_earlier_table_gives_a_later_table_turns_off_are_no_ones_mistake(self):
        result = folded({"MD013": {"line_length": 30}}, {"MD013": False})
        assert entry(result, "MD013") is False
        assert result.options_while_off == []
        result = folded({"MD009": {"br_spaces": 2}}, {"whitespace": False})
        assert entry(result, "MD009") is False
        assert result.options_while_off == []

    def test_a_later_table_writes_its_options_option_by_option(self):
        result = folded(
            {"MD013": {"line_length": 30, "heading_line_length": 200}},
            {"MD013": {"line_length": 120}},
        )
        assert entry(result, "MD013") == {
            "enabled": True,
            "line_length": 120,
            "heading_line_length": 200,
        }

    def test_a_boolean_writes_the_state_alone(self):
        # `true` keeps the options earlier tables wrote; `false` does not discard them.
        result = folded({"MD013": {"line_length": 30}}, {"MD013": False}, {"MD013": True})
        assert entry(result, "MD013") == {"enabled": True, "line_length": 30}

    def test_an_array_option_takes_the_extend_form(self):
        # The extend form appends to the list read so far — the rule's own
        # default when no table wrote the option; a plain list replaces it.
        result = folded({"MD052": {"ignored_labels": {"add": ["y"]}}})
        assert entry(result, "MD052") == {"enabled": True, "ignored_labels": ["x", "y"]}
        result = folded(
            {"MD044": {"names": ["Kubernetes"]}}, {"MD044": {"names": {"add": ["NodeJS"]}}}
        )
        assert entry(result, "MD044") == {"enabled": True, "names": ["Kubernetes", "NodeJS"]}
        result = folded({"MD044": {"names": ["Kubernetes"]}}, {"MD044": {"names": ["NodeJS"]}})
        assert entry(result, "MD044") == {"enabled": True, "names": ["NodeJS"]}

    def test_an_alias_and_a_tag_address_their_rules_exactly(self):
        result = folded({"line-length": False, "whitespace": True})
        assert entry(result, "MD013") is False
        assert entry(result, "MD009") == {"enabled": True}
        assert entry(result, "MD047") == {"enabled": True}
        # A case variant of an id, an alias, or a tag names nothing.
        result = folded({"md013": {"line_length": 30}, "Line-Length": False, "WHITESPACE": True})
        assert result.unknown == [
            ("layer0", "md013"),
            ("layer0", "Line-Length"),
            ("layer0", "WHITESPACE"),
        ]

    def test_a_default_governs_the_rules_no_entry_switched_wherever_it_stands(self):
        result = folded({"MD013": True, "MD040": False}, {"default": False})
        assert entry(result, "MD013") == {"enabled": True}
        assert entry(result, "MD040") is False
        assert entry(result, "MD047") is False
        result = folded({"default": False}, {"MD047": True}, {"default": True})
        assert entry(result, "MD047") == {"enabled": True}
        assert entry(result, "MD040") == {"enabled": True}

    def test_an_entry_naming_no_rule_is_collected(self):
        result = folded({"nope": True, "MD013": {"line_length": 30}, "banana": False})
        assert result.unknown == [("layer0", "nope"), ("layer0", "banana")]
        assert entry(result, "MD013") == {"enabled": True, "line_length": 30}

    def test_only_and_off_narrow_the_rules_that_stay_on(self):
        result = folded({"MD040": False}, only=["MD013", "md040"], off=["MD047"])
        assert entry(result, "MD013") == {"enabled": True}
        assert entry(result, "MD040") is False
        assert entry(result, "MD047") is False
        assert entry(result, "MD009") is False


class FakeJsonc:
    """Stands in for the JSONC parse shim: plain JSON in, the shim's result
    shape out, one recorded call per level of extends files."""

    def __init__(self, monkeypatch, broken: set[str] = frozenset()) -> None:
        self.calls: list[list[str]] = []
        self.broken = broken

        def run(args: list[str], timeout: int) -> str:
            assert Path(args[0]).name == "jsonc_parse.mjs"
            texts = json.loads(Path(args[1]).read_text(encoding="utf-8"))["texts"]
            self.calls.append(sorted(Path(name).name for name in texts))
            results = {}
            for name, text in texts.items():
                if Path(name).name in self.broken:
                    results[name] = {"ok": False, "error": "ValueExpected (offset 0, length 0)"}
                    continue
                results[name] = {"ok": True, "value": json.loads(text)}
            return json.dumps({"results": results})

        monkeypatch.setattr(markdownlint, "run_node", run)


class TestExtendsFiles:
    """The extends files are md-check's to read: Python reads each file once,
    level by level down the chains (one parse-shim call per level), and
    assembles the layers of every requested file in reading order — the
    files it extends, each expanded the same way, then its own entries."""

    def write(self, tmp_path: Path, name: str, text: str) -> Path:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def test_each_level_is_parsed_in_one_call_and_the_layers_read_in_order(
        self, tmp_path, monkeypatch
    ):
        self.write(tmp_path, "top.json", '{"extends": ["a.json", "b.json"], "MD013": false}')
        self.write(tmp_path, "a.json", '{"extends": "c.json", "MD040": false}')
        self.write(tmp_path, "b.json", '{"MD041": false}')
        self.write(tmp_path, "c.json", '{"MD047": false}')
        fake = FakeJsonc(monkeypatch)
        files = _read_extends(
            {(tmp_path / "top.json").resolve().as_posix()},
            {"markdownlint": tmp_path},
            False,
        )
        assert fake.calls == [["top.json"], ["a.json", "b.json"], ["c.json"]]
        (found,) = files.values()
        assert [(layer.name, layer.table) for layer in found] == [
            (str((tmp_path / "c.json").resolve()), {"MD047": False}),
            (str((tmp_path / "a.json").resolve()), {"MD040": False}),
            (str((tmp_path / "b.json").resolve()), {"MD041": False}),
            (str((tmp_path / "top.json").resolve()), {"MD013": False}),
        ]

    def test_a_file_reached_along_two_chains_is_read_once(self, tmp_path, monkeypatch):
        self.write(tmp_path, "top.json", '{"extends": ["a.json", "b.json"]}')
        self.write(tmp_path, "a.json", '{"extends": "c.json"}')
        self.write(tmp_path, "b.json", '{"extends": "c.json"}')
        self.write(tmp_path, "c.json", '{"MD040": false}')
        fake = FakeJsonc(monkeypatch)
        _read_extends(
            {(tmp_path / "top.json").resolve().as_posix()}, {"markdownlint": tmp_path}, False
        )
        assert fake.calls == [["top.json"], ["a.json", "b.json"], ["c.json"]]

    @pytest.mark.parametrize(
        ("name", "text", "detail"),
        [
            ("nope.json", None, "cannot be read (ENOENT)"),
            ("broken.json", "{ ", "is not valid JSONC: ValueExpected"),
            ("list.json", "[1, 2]", "does not hold a JSON object"),
            ("null.json", "null", "does not hold a JSON object"),
            ("ref.json", '{"extends": 3}', "extends 3: not a file"),
            ("blank.json", '{"extends": " "}', 'extends " ": not a file'),
            ("nullref.json", '{"extends": null}', "extends null: not a file"),
        ],
    )
    def test_a_file_that_cannot_be_read_stops_the_run_naming_it(
        self, tmp_path, monkeypatch, name, text, detail
    ):
        if text is not None:
            self.write(tmp_path, name, text)
        FakeJsonc(monkeypatch, broken={"broken.json"})
        with pytest.raises(ConfigError, match="markdownlint extends file: ") as excinfo:
            _read_extends(
                {(tmp_path / name).resolve().as_posix()}, {"markdownlint": tmp_path}, False
            )
        assert f"{(tmp_path / name).resolve()}: {detail}" in str(excinfo.value)

    def test_an_extends_chain_that_loops_back_stops_the_run(self, tmp_path, monkeypatch):
        self.write(tmp_path, "a.json", '{"extends": "b.json", "MD040": false}')
        self.write(tmp_path, "b.json", '{"extends": "a.json"}')
        FakeJsonc(monkeypatch)
        with pytest.raises(ConfigError) as excinfo:
            _read_extends(
                {(tmp_path / "a.json").resolve().as_posix()}, {"markdownlint": tmp_path}, False
            )
        a, b = (str((tmp_path / n).resolve()) for n in ("a.json", "b.json"))
        assert str(excinfo.value) == (
            f"markdownlint extends file: {a}: is reached again along its own extends chain "
            f"({b} extends it)"
        )

    def test_every_layer_is_judged_like_the_configuration_file(self, tmp_path, monkeypatch):
        self.write(tmp_path, "bad.json", '{"MD013": {"line_lenght": 30}}')
        FakeJsonc(monkeypatch)
        with pytest.raises(ConfigError, match="unknown option 'line_lenght'") as excinfo:
            _read_extends(
                {(tmp_path / "bad.json").resolve().as_posix()}, {"markdownlint": tmp_path}, False
            )
        assert str((tmp_path / "bad.json").resolve()) in str(excinfo.value)


class TestCustomRuleVocabulary:
    """With customRules naming modules, the names of the custom rules are
    known only once the modules load: the rules shim loads them once per
    run and every entry — a custom rule's id, an alias, a tag — addresses
    them like a built-in rule's."""

    RULES = [{"names": ["no-banana", "banana"], "tags": ["fruit"]}]

    def context(self, tmp_path, monkeypatch, calls: list[str]) -> CheckContext:
        def run(args: list[str], timeout: int) -> str:
            calls.append(Path(args[0]).name)
            payload = json.loads(Path(args[1]).read_text(encoding="utf-8"))
            assert payload["settings"] == {"customRules": ["./no-banana.mjs"]}
            return json.dumps({"rules": self.RULES, "missing": []})

        monkeypatch.setattr(markdownlint, "run_node", run)
        config = Config()
        config.markdownlint.custom_rules = ["./no-banana.mjs"]
        context = make_context(tmp_path, config=config)
        context.runtimes["markdownlint"] = tmp_path
        return context

    def test_the_rules_are_loaded_once_per_context(self, tmp_path, monkeypatch):
        calls: list[str] = []
        context = self.context(tmp_path, monkeypatch, calls)
        for _ in range(2):
            names = _rule_vocabulary(context)
        assert calls == ["markdownlint_rules.mjs"]
        assert names["no-banana"] == ("no-banana",)
        assert names["banana"] == ("no-banana",)
        assert names["fruit"] == ("no-banana",)
        assert names["MD013"] == ("MD013",)

    def test_an_entry_naming_a_custom_rule_folds_like_any_other(self, tmp_path, monkeypatch):
        context = self.context(tmp_path, monkeypatch, [])
        doc = write_doc(tmp_path, "a.md", "# T\n\na banana\n")
        context.config.markdownlint.config = {
            "no-banana": {"enabled": True},
            "fruit": False,
        }
        (group,) = _config_groups([doc], context, fix=False)
        assert entry(group, "no-banana") is False

    def test_an_entry_naming_no_loaded_rule_stops_the_run(self, tmp_path, monkeypatch):
        context = self.context(tmp_path, monkeypatch, [])
        doc = write_doc(tmp_path, "a.md", "# T\n\na banana\n")
        context.config.markdownlint.config = {"no-bananas": True}
        with pytest.raises(ConfigError, match="markdownlint rule configuration: ") as excinfo:
            _config_groups([doc], context, fix=False)
        assert "'no-bananas' names no rule, alias, or tag — did you mean no-banana?" in str(
            excinfo.value
        )


class TestConfigGroups:
    """Documents group by the rule configuration their tables resolve to:
    the tables never reach the shim, and tables that resolve alike share one
    group. On a fix run the selection narrows the configuration itself."""

    def test_files_group_by_their_resolved_configuration(self, tmp_path):
        batch = []
        for name in ("a.md", "sub/b.md", "out/x.md", "z.note"):
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x", encoding="utf-8", newline="\n")
            batch.append(Document(path))
        config = Config()
        config.per_file = per_file_markdownlint(
            {
                "*a.md": {"MD040": False, "MD013": {"line_length": 80}},
                "*.md": {"MD025": False, "MD013": {"line_length": 120}},
            }
        )
        groups = _config_groups(batch, make_context(tmp_path, config=config), fix=False)
        assert [[doc.path.name for doc in g.docs] for g in groups] == [
            ["a.md"],
            ["b.md", "x.md"],
            ["z.note"],
        ]
        first, middle, last = groups
        assert entry(first, "MD013") == {"enabled": True, "line_length": 120}
        assert entry(first, "MD040") is False
        assert entry(first, "MD025") is False
        assert entry(middle, "MD013") == {"enabled": True, "line_length": 120}
        assert entry(middle, "MD040") == {"enabled": True}
        assert entry(last, "MD013") == {"enabled": True}
        assert entry(last, "MD025") == {"enabled": True}
        assert entry(last, "MD001") == {"enabled": True}

    def test_tables_that_resolve_alike_share_one_group(self, tmp_path):
        a = write_doc(tmp_path, "a.md", "x\n")
        b = write_doc(tmp_path, "b.md", "x\n")
        config = Config()
        config.markdownlint.config = {"MD013": {"line_length": 80}}
        config.per_file = per_file_markdownlint({"*a.md": {"MD013": {"line_length": 80}}})
        (group,) = _config_groups([a, b], make_context(tmp_path, config=config), fix=False)
        assert group.docs == [a, b]

    def test_fix_selection_narrows_the_configuration(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.per_file = {
            "*a.md": PerFileRules(
                lint={"ignore": ["MD013", "markdownlint.MD009"]},
                markdownlint=MarkdownlintOverrides(config={"MD040": False}),
            )
        }
        (group,) = _config_groups([doc], make_context(tmp_path, config=config), fix=True)
        # The ignore veto and the format disables turn the rules off in the
        # resolved configuration; the user's tables are not rewritten.
        assert entry(group, "MD013") is False
        assert entry(group, "MD009") is False
        assert entry(group, "MD040") is False
        for rule in FIX_OFF_RULES:
            assert entry(group, rule) is False
        assert entry(group, "MD047") == {"enabled": True}
        assert config.per_file["*a.md"].markdownlint.config == {"MD040": False}

    def test_would_format_keeps_a_fix_off_rule_on(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.format.would_format = ["MD010"]
        (group,) = _config_groups([doc], make_context(tmp_path, config=config), fix=True)
        assert entry(group, "MD010") == {"enabled": True}
        assert entry(group, "MD014") is False
        assert entry(group, "MD044") is False

    def test_check_mode_narrows_nothing(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.per_file = {"*a.md": PerFileRules(lint={"ignore": ["MD013"]})}
        (group,) = _config_groups([doc], make_context(tmp_path, config=config), fix=False)
        assert entry(group, "MD013") == {"enabled": True}
        assert entry(group, "MD010") == {"enabled": True}
        assert _config_groups([], make_context(tmp_path, Config()), fix=False) == []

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
        assert on_rules(group) == {"MD013": {"enabled": True, "line_length": 33}}

    def test_narrow_select_ignore_veto_drops_the_id(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.lint = {"select": ["MD013", "MD047"], "ignore": ["MD013"]}
        (group,) = _config_groups([doc], make_context(tmp_path, config=config), fix=True)
        assert on_rules(group) == {"MD047": {"enabled": True}}

    def test_the_whole_layer_keeps_every_fix_on_rule(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        expected = sorted(set(MARKDOWNLINT_RULES) - FIX_OFF_RULES)
        config = Config()
        (group,) = _config_groups([doc], make_context(tmp_path, config=config), fix=True)
        assert sorted(on_rules(group)) == expected
        config.lint = {"select": ["markdownlint"]}
        (group,) = _config_groups([doc], make_context(tmp_path, config=config), fix=True)
        assert sorted(on_rules(group)) == expected

    def test_groups_differ_by_their_selection(self, tmp_path):
        a = write_doc(tmp_path, "a.md", "x\n")
        b = write_doc(tmp_path, "b.md", "x\n")
        config = Config()
        config.lint = {"select": ["markdownlint"]}
        config.per_file = {"*a.md": PerFileRules(lint={"select": ["MD047"]})}
        groups = _config_groups([a, b], make_context(tmp_path, config=config), fix=True)
        assert [(sorted(on_rules(g)), g.docs) for g in groups] == [
            (["MD047"], [a]),
            (sorted(set(MARKDOWNLINT_RULES) - FIX_OFF_RULES), [b]),
        ]

    def test_options_while_off_ride_the_group(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "x\n")
        config = Config()
        config.markdownlint.config = {"MD013": False}
        config.per_file = per_file_markdownlint({"*a.md": {"MD013": {"line_length": 30}}})
        (group,) = _config_groups([doc], make_context(tmp_path, config=config), fix=False)
        assert group.options_while_off == [
            OptionsWhileOff("MD013", '[per-file."*a.md".markdownlint]', GLOBAL, "MD013 = false")
        ]

    def test_the_extends_files_are_read_once_per_context(self, tmp_path, monkeypatch):
        doc = write_doc(tmp_path, "a.md", "x\n")
        base = tmp_path / "base.json"
        base.write_text('{"MD040": false}', encoding="utf-8", newline="\n")
        config = Config()
        config.markdownlint.config = {
            "extends": base.resolve().as_posix(),
            "MD013": {"line_length": 44},
        }
        fake = FakeJsonc(monkeypatch)
        for _ in range(2):
            context = make_context(tmp_path, config=config)
            context.runtimes["markdownlint"] = tmp_path
            for fix in (False, True, True):
                (group,) = _config_groups([doc], context, fix=fix)
                assert entry(group, "MD040") is False
                assert entry(group, "MD013") == {"enabled": True, "line_length": 44}
        assert fake.calls == [["base.json"]] * 2

    def test_an_empty_extends_adds_no_layer_and_leaves_the_table(self, tmp_path):
        config = Config()
        config.markdownlint.config = {"extends": [], "MD013": {"line_length": 44}}
        config.per_file = per_file_markdownlint({"*.md": {"extends": []}})
        assert _resolve_layers(config, {}) == {
            GLOBAL: [MarkdownlintLayer(GLOBAL, {"MD013": {"line_length": 44}})],
            '[per-file."*.md".markdownlint]': [
                MarkdownlintLayer('[per-file."*.md".markdownlint]', {})
            ],
        }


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
        config.write_text("{}", encoding="utf-8", newline="\n")
        inside = write_doc(tmp_path, "sub/a.md", "# A\n")
        outside = write_doc(tmp_path, "b.md", "# B\n")
        found = discovered_configs([inside, outside], tmp_path)
        assert found == {inside.absolute_path: config}

    def test_nearest_config_wins(self, tmp_path):
        project = tmp_path / ".markdownlint-cli2.yaml"
        project.write_text("{}", encoding="utf-8", newline="\n")
        nested = tmp_path / "sub" / ".markdownlint.json"
        nested.parent.mkdir()
        nested.write_text("{}", encoding="utf-8", newline="\n")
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
        config.write_text("{}", encoding="utf-8", newline="\n")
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
            (directory / name).write_text("{}", encoding="utf-8", newline="\n")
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
            path.write_text("{}", encoding="utf-8", newline="\n")
        doc = write_doc(tmp_path, "a.md", "# A\n")
        assert discovered_configs([doc], tmp_path) == {}

    def test_warn_discovered_announces_once_per_file(self, tmp_path):
        config = tmp_path / "sub" / ".markdownlint.json"
        config.parent.mkdir(parents=True)
        config.write_text("{}", encoding="utf-8", newline="\n")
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
