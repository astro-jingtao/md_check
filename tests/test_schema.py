"""The configuration table and the document generated from it."""

from __future__ import annotations

import importlib
from importlib.resources import files
from pathlib import Path
import pkgutil
import re

import pytest
import yaml

from md_check import providers, schema
from md_check.config import ANY_VALUE, PARSERS, Config, load_config
from md_check.document import DEFAULT_READ_ENCODINGS, LINE_ENDING_STYLES
from md_check.format import OWN_FORMATTERS
from md_check.runtime import TOOLS
from md_check.schema import KEYS_BEGIN, SECTIONS, render_block, render_keys

DOCS = Path(__file__).resolve().parents[1] / "docs"
CONFIG_MD = DOCS / "config.md"
EXAMPLE_TOML = DOCS / "md-check.example.toml"

#: Every section the configuration reference documents with a block of its
#: own — a sub-table's keys render inside its parent's block.
DOCUMENTED = tuple(section for section in SECTIONS if "." not in section)


def value_keys(section: str) -> list[tuple[str, schema.Key]]:
    """The value-carrying keys of a section, a sub-table's under dotted names."""
    return [(path, key) for path, key in _flatten(section)]


def _flatten(section: str, prefix: str = ""):
    """Mirror of the renderer's walk: through a sub-table, under dotted names."""
    for key in SECTIONS[section].keys:
        path = prefix + key.name
        if key.kind == "table":
            yield from _flatten(f"{section}.{key.name}", f"{path}.")
        else:
            yield path, key


class TestConfigurationTable:
    def test_a_repeated_key_in_a_data_file_is_refused(self):
        # A plain YAML loader keeps the last of two equal keys and says
        # nothing; in a table of names that would drop an entry silently.
        with pytest.raises(yaml.YAMLError, match="found duplicate key 'auto_download'"):
            schema.load_table("auto_download: true\nauto_download: false\n")
        with pytest.raises(yaml.YAMLError, match=r"found duplicate key 'kind'"):
            schema.load_table("keys:\n  - name: a\n    kind: bool\n    kind: str\n")

    def test_the_table_is_data_read_at_import(self, tmp_path, monkeypatch):
        # The table is not spelled in Python: schema reads keys.yaml from the
        # package, and a hand edit of that file that adds or misspells a
        # field, or names a shared value list that does not exist, is an
        # error naming the place.
        assert (files("md_check.schema").joinpath(schema.KEYS_FILE)).is_file()
        broken = {
            "sections": [
                {"path": "s", "title": "t", "keys": [{"name": "k", "kind": "bool", "defalt": True}]}
            ]
        }
        monkeypatch.setattr(schema, "_read_table", lambda _name: broken)
        with pytest.raises(ValueError, match=r"unknown fields \['defalt'\]"):
            schema._load_own()
        broken = {
            "sections": [
                {
                    "path": "s",
                    "title": "t",
                    "keys": [{"name": "k", "kind": "bool", "allowed": "nope"}],
                }
            ]
        }
        monkeypatch.setattr(schema, "_read_table", lambda _name: broken)
        with pytest.raises(ValueError, match="no shared value list named 'nope'"):
            schema._load_own()

    def test_the_layers_and_the_own_rules_are_data_read_at_import(self, monkeypatch):
        # A rule whose layer is not listed, a rule listed twice, or a table
        # the file does not define is a hand edit to name.
        broken = {"sections": [], "layers": ["render"], "rules": [{"id": "content.nope"}]}
        monkeypatch.setattr(schema, "_read_table", lambda _name: broken)
        with pytest.raises(ValueError, match=r"rule 'content\.nope' opens with no listed layer"):
            schema._load_own()
        broken = {
            "sections": [],
            "layers": ["render"],
            "rules": [{"id": "render.a"}, {"id": "render.a"}],
        }
        monkeypatch.setattr(schema, "_read_table", lambda _name: broken)
        with pytest.raises(ValueError, match=r"rule 'render\.a' is listed twice"):
            schema._load_own()
        broken = {"sections": [], "layers": [], "rules": [], "layrs": []}
        monkeypatch.setattr(schema, "_read_table", lambda _name: broken)
        with pytest.raises(ValueError, match=r"unknown tables \['layrs'\]"):
            schema._load_own()

    def test_every_layer_holds_rules_and_every_rule_opens_with_a_listed_layer(self):
        with_rules = {rule_id.split(".", 1)[0] for rule_id in schema.OWN_RULES}
        with_rules.add(schema.MARKDOWNLINT_LAYER)  # the exported part's rules
        assert with_rules == set(schema.LAYERS)
        for layer, rule_ids in schema.OWN_RULES_BY_LAYER.items():
            assert all(rule_id.startswith(f"{layer}.") for rule_id in rule_ids)

    def test_the_rule_pattern_lists_share_one_allowed_list(self):
        # select, ignore, would_format, and not_format document the same
        # grammar from one shared list in the data file.
        keys = [k for s in SECTIONS.values() for k in s.keys if k.kind == "rule-patterns"]
        assert len(keys) == 4
        assert len({id(key.allowed) for key in keys}) == 1

    def test_every_key_kind_has_a_parser(self):
        # A key the table declares is a key the reader can validate: a new
        # kind without a parser would fail only when a file sets the key.
        for section in SECTIONS.values():
            for key in section.keys:
                assert key.kind in PARSERS, f"{section.path}.{key.name}: {key.kind}"

    def test_an_empty_file_yields_the_table_defaults(self, tmp_path):
        # The dataclasses take their defaults from the table, so an absent
        # config file and an empty one are the same configuration.
        path = tmp_path / ".md-check.toml"
        path.write_text("", encoding="utf-8")
        loaded = load_config(path)
        built_in = Config()
        assert (loaded.content, loaded.format, loaded.render) == (
            built_in.content,
            built_in.format,
            built_in.render,
        )
        assert loaded.content.read_encodings == schema.default("content", "read_encodings")

    def test_the_decode_default_is_the_tables_read_encodings(self):
        # A document read without a configuration uses the table's default
        # read chain: the default equals a config value, never a second
        # spelling of it.
        assert DEFAULT_READ_ENCODINGS == ("utf-8",)
        assert tuple(schema.default("content", "read_encodings")) == DEFAULT_READ_ENCODINGS

    def test_every_line_ending_spelling_is_a_style(self):
        key = next(k for k in SECTIONS["content"].keys if k.name == "line_ending")
        literal = [value.spelling for value in key.allowed if not value.placeholder]
        # Every spelling a file may carry maps to what the check and the
        # write-back apply; the any-value and `git` are resolved elsewhere.
        assert set(literal) <= {ANY_VALUE, "git", *LINE_ENDING_STYLES}

    def test_defaults_are_fresh_copies(self):
        first = schema.default("lint", "select")
        first.append("content")
        assert schema.default("lint", "select") == ["all"]


class TestExportedPart:
    def test_the_table_names_the_pinned_library_version(self):
        # The exported part is the pinned package's rule set: bumping the pin
        # without re-exporting (python -m md_check.schema --export-markdownlint)
        # fails here.
        (pin,) = [p for p in TOOLS["markdownlint"].packages if p.startswith("markdownlint@")]
        assert pin == f"markdownlint@{schema.MARKDOWNLINT_VERSION}"

    def test_every_rule_option_is_declared_with_a_known_shape(self):
        types = {"boolean", "string", "integer", "array", "null"}
        for rule in schema.MARKDOWNLINT_RULES.values():
            assert rule.id.startswith("MD")
            for option in rule.options:
                assert set(option.types) <= types, (rule.id, option.name)
                assert option.items in (None, "string", "integer"), (rule.id, option.name)
                assert ("array" in option.types) == (option.items is not None), (
                    rule.id,
                    option.name,
                )

    def test_a_key_is_resolved_to_its_rules_without_regard_to_case(self):
        # The library matches a configuration key against names and tags
        # upper-cased: so does the table.
        assert schema.rules_named("md009") == ("MD009",)
        assert schema.rules_named("No-Trailing-Spaces") == ("MD009",)
        assert schema.rules_named("whitespace")[0] == "MD009"
        assert len(schema.rules_named("WHITESPACE")) == 9
        assert schema.rules_named("noBanner") == ()
        assert schema.rule_named("MD01") is None
        assert len(schema.MARKDOWNLINT_RULES) == 53


def provider_rule_ids() -> set[str]:
    """Every ``RULE_*`` constant the provider modules carry."""
    ids: set[str] = set()
    for module_info in pkgutil.iter_modules(providers.__path__):
        module = importlib.import_module(f"md_check.providers.{module_info.name}")
        ids.update(
            value
            for name, value in vars(module).items()
            if name.startswith("RULE_") and isinstance(value, str)
        )
    return ids


class TestOwnRules:
    """md-check's own rule ids are the table's: the providers report under
    them, the formatters fix under them, and the rules reference documents
    each — a rule added in one place and not the other fails here."""

    def test_the_table_lists_the_rules_the_providers_report(self):
        assert provider_rule_ids() == set(schema.OWN_RULES)

    def test_the_own_formatters_fix_rules_the_table_lists(self):
        assert {rule for rule, _formatter in OWN_FORMATTERS} <= set(schema.OWN_RULES)

    def test_every_own_rule_has_its_entry_in_the_rules_reference(self):
        text = (DOCS / "rules.md").read_text(encoding="utf-8")
        documented = set(re.findall(r"^### `([a-z]+\.[a-z-]+)`", text, re.MULTILINE))
        assert documented == set(schema.OWN_RULES)


class TestGeneratedEntries:
    def test_every_generated_block_is_documented(self):
        # config.md carries one block per renderer: each section's key entries
        # and the table of markdownlint's rule options.
        text = CONFIG_MD.read_text(encoding="utf-8")
        documented = set(re.findall(re.escape("<!-- md-check:keys ") + r"([\w.]+)" + " -->", text))
        # A sub-table's keys render inside its parent's block.
        assert documented == set(DOCUMENTED) | {"markdownlint.options"}

    @pytest.mark.parametrize("section", DOCUMENTED)
    def test_documented_entry_is_current(self, section):
        # The key entries in docs/config.md are the table rendered: editing
        # the table without regenerating fails here.
        text = CONFIG_MD.read_text(encoding="utf-8")
        assert render_block(section) in text, f"run python -m md_check.schema ({section})"

    def test_entries_carry_default_values_and_meanings(self):
        entry = render_keys("render")
        assert "- **`math_engine`**\n  - default: `true`\n  - allowed values\n" in entry
        assert (
            "    - `false` — the engine stops; the render layer's built-in rules keep running\n"
            in entry
        )
        assert "- **`url.timeout_ms`**" in render_keys("reference")

    def test_the_shipped_example_sets_every_key(self):
        # The example file claims to show every entry: each key of the table
        # appears in it, as a `key = value` line or as its own table header.
        text = EXAMPLE_TOML.read_text(encoding="utf-8")
        for section in SECTIONS:
            for path, _key in value_keys(section):
                name = re.escape(path.rsplit(".", 1)[-1])
                assert re.search(
                    rf"^{name}\s*=|^\[\[?[\w.\"*-]*\.{name}\]\]?$", text, re.MULTILINE
                ), path


class TestRegeneration:
    def test_sync_rewrites_a_stale_block_and_leaves_prose_alone(self):
        stale = (
            f"# T\n\nintro\n\n{KEYS_BEGIN.format('files')}\n\n- old\n\n{schema.KEYS_END}\n\noutro\n"
        )
        synced = schema.sync_keys(stale)
        assert synced.startswith("# T\n\nintro\n\n")
        assert synced.endswith("\n\noutro\n")
        assert render_keys("files") in synced
        assert "old" not in synced
        assert schema.sync_keys(synced) == synced
