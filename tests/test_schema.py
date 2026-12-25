"""The configuration table and the documents generated from it."""

from __future__ import annotations

import importlib
from importlib.resources import files
from pathlib import Path
import pkgutil
import re

import pytest
import yaml

from md_check import providers, schema
from md_check.config import PARSERS, Config, load_config
from md_check.document.storage import DEFAULT_READ_ENCODINGS, LINE_ENDING_STYLES
from md_check.format import OWN_FORMATTERS
from md_check.runtime.npmpkg import TOOLS
from md_check.schema import KEYS_BEGIN, SECTIONS, __main__ as schema_main, render_block, render_keys

DOCS = Path(__file__).resolve().parents[1] / "docs"
CONFIG_MD = DOCS / "config.md"
RULES_MD = DOCS / "rules.md"
EXAMPLE_TOML = DOCS / "md-check.example.toml"

#: Every section the configuration reference documents with a block of its own.
DOCUMENTED = tuple(SECTIONS)

#: Every layer whose rules the rules reference documents with a table of its own.
DOCUMENTED_LAYERS = schema.LAYERS


def value_keys(section: str) -> list[schema.Key]:
    """The top-level keys of a section — a rule's options live under its key."""
    return list(SECTIONS[section].keys)


def option(section: str, key: str, name: str) -> schema.Key:
    """One option of a rule key (or one key of a table key)."""
    rule = _key(section, key)
    return next(each for each in rule.options if each.name == name)


def _key(section: str, name: str) -> schema.Key:
    return next(each for each in SECTIONS[section].keys if each.name == name)


class TestConfigurationTable:
    def test_a_repeated_key_in_a_data_file_is_refused(self):
        # A plain YAML loader keeps the last of two equal keys and says
        # nothing; in a table of names that would drop an entry silently.
        with pytest.raises(yaml.YAMLError, match="found duplicate key 'auto_download'"):
            schema.load_table("auto_download: true\nauto_download: false\n")
        with pytest.raises(yaml.YAMLError, match=r"found duplicate key 'kind'"):
            schema.load_table("keys:\n  - name: a\n    kind: bool\n    kind: str\n")

    def test_the_table_is_data_read_at_import(self, monkeypatch):
        # The table is not spelled in Python: schema reads keys.yaml from the
        # package, and a hand edit of that file that adds or misspells a
        # field, or names a shared value list that does not exist, is an
        # error naming the place.
        assert (files("md_check.schema").joinpath(schema.KEYS_FILE)).is_file()
        broken = {
            "layers": ["render"],
            "sections": [
                {"path": "s", "title": "t", "keys": [{"name": "k", "kind": "bool", "defalt": True}]}
            ],
        }
        monkeypatch.setattr(schema, "_read_table", lambda _name: broken)
        with pytest.raises(ValueError, match=r"unknown fields \['defalt'\]"):
            schema._load_own()
        broken = {
            "layers": ["render"],
            "sections": [
                {
                    "path": "s",
                    "title": "t",
                    "keys": [{"name": "k", "kind": "bool", "allowed": "nope"}],
                }
            ],
        }
        monkeypatch.setattr(schema, "_read_table", lambda _name: broken)
        with pytest.raises(ValueError, match="no shared value list named 'nope'"):
            schema._load_own()

    def test_the_rules_are_the_rule_keys_of_the_table(self, monkeypatch):
        # A rule key is listed nowhere else: its id is read off the key. A
        # rule whose layer is not listed, a rule two keys configure, a key
        # not named after its rule, and a field of the wrong kind are hand
        # edits to name.
        fence = {
            "name": "fence_unclosed",
            "rule": "render.fence-unclosed",
            "enabled": True,
            "check": "on",
            "format": "—",
        }

        def broken(data: dict, match: str) -> None:
            monkeypatch.setattr(schema, "_read_table", lambda _name: data)
            with pytest.raises(ValueError, match=match):
                schema._load_own()

        def broken_by(keys: list[dict], match: str) -> None:
            broken(
                {"layers": ["render"], "sections": [{"path": "s", "title": "t", "keys": keys}]},
                match,
            )

        broken({"layers": ["render"], "sections": [], "rules": []}, r"unknown tables \['rules'\]")
        broken_by(
            [{**fence, "name": "nope", "rule": "content.nope"}],
            r"rule 'content\.nope' opens with no listed layer",
        )
        broken_by([fence, dict(fence)], r"rule 'render\.fence-unclosed' is configured by two keys")
        broken_by(
            [{**fence, "name": "unclosed_fence"}],
            "a rule key is named after its rule, in snake_case",
        )
        broken_by([{**fence, "enabled": "yes"}], r"\.enabled: must be a boolean, not a string")
        broken_by([{**fence, "default": False}], "the default is not written")
        broken_by([{**fence, "kind": "bool"}], "a rule key has no kind")
        broken_by([{"name": "k", "kind": "rule", "default": True}], "kind rule names no rule")
        broken_by(
            [{"name": "k", "kind": "table", "default": {}}],
            "a table key lists its keys under options",
        )

        # The rules reference's two cells of a rule key are required and
        # agree with the state: the Check cell opens with it, and a key that
        # is no rule's carries neither cell.
        def without(cell: str) -> dict:
            return {name: value for name, value in fence.items() if name != cell}

        broken_by([without("check")], "a rule key carries check")
        broken_by([without("format")], "a rule key carries format")
        broken_by([{**fence, "check": "off"}], r"\.check: must open with 'on'")
        broken_by([{**fence, "enabled": False}], r"\.check: must open with 'off'")
        broken_by([{**fence, "check": True}], r"\.check: must be a string, not a boolean")
        plain = {"name": "k", "kind": "bool", "default": True}
        broken_by([{**plain, "check": "on"}], "only a rule key carries check")
        broken_by([{**plain, "format": "fixes it"}], "only a rule key carries format")

    def test_every_layer_holds_rules_and_every_rule_opens_with_a_listed_layer(self):
        with_rules = set(schema.OWN_RULES_BY_LAYER)
        with_rules.add(schema.MARKDOWNLINT_LAYER)  # the exported part's rules
        assert with_rules == set(schema.LAYERS)
        for layer, rule_ids in schema.OWN_RULES_BY_LAYER.items():
            assert all(rule_id.startswith(f"{layer}.") for rule_id in rule_ids)
        assert set(schema.OWN_RULE_KEYS) == set(schema.OWN_RULES)

    def test_a_rule_defaults_to_on_and_its_default_tree_carries_its_options(self):
        for section, name in schema.OWN_RULE_KEYS.values():
            key = _key(section, name)
            assert set(key.default) == {"enabled", *(option.name for option in key.options)}
            if section not in ("render", "reference", "content"):
                continue
            assert key.enabled is (name != "paragraph_multiline"), name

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
                kinds = [key.kind, *(option.kind for option in key.options)]
                for kind in kinds:
                    assert kind in PARSERS, f"{section.path}.{key.name}: {kind}"

    def test_an_empty_file_yields_the_table_defaults(self, tmp_path):
        # Nothing is written under the three rule areas, and every area's
        # effective settings are the table's default tree.
        path = tmp_path / ".md-check.toml"
        path.write_text("", encoding="utf-8", newline="\n")
        loaded = load_config(path)
        built_in = Config()
        assert (loaded.content, loaded.format, loaded.render) == (
            built_in.content,
            built_in.format,
            built_in.render,
        )
        assert tuple(schema.default("content", "read_encodings")) == DEFAULT_READ_ENCODINGS

    def test_every_line_ending_spelling_is_a_style(self):
        # Every spelling a file may carry maps to what the check and the
        # write-back apply; `git` is resolved elsewhere.
        expected = option("content", "line_ending_mismatch", "expected")
        literal = [value.spelling for value in expected.allowed if not value.placeholder]
        assert set(literal) <= {"git", *LINE_ENDING_STYLES}

    def test_defaults_are_fresh_copies(self):
        first = schema.default("lint", "select")
        first.append("content")
        assert schema.default("lint", "select") == ["all"]
        tree = schema.defaults("render")
        tree["dollar_math"]["allow_space"] = True
        assert schema.defaults("render")["dollar_math"]["allow_space"] is False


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

    def test_a_key_is_resolved_to_its_rules_exactly(self):
        # A configuration key is matched as the table exports it — a case
        # variant names nothing — and the canonical-spelling helpers find
        # what a hint should name for it.
        assert schema.rules_named("MD009") == ("MD009",)
        assert schema.rules_named("no-trailing-spaces") == ("MD009",)
        assert schema.rules_named("whitespace")[0] == "MD009"
        assert len(schema.rules_named("whitespace")) == 9
        assert schema.rules_named("No-Trailing-Spaces") == ()
        assert schema.rules_named("WHITESPACE") == ()
        assert schema.rules_named("noBanner") == ()
        assert schema.rule_named("MD01") is None
        assert schema.rule_canonical("md009") == "MD009"
        assert schema.rule_canonical("no-trailing-spaces") is None  # an alias is not an id
        assert schema.alias_canonical("No-Trailing-Spaces") == "no-trailing-spaces"
        assert schema.tag_canonical("WHITESPACE") == "whitespace"
        assert len(schema.MARKDOWNLINT_RULES) == 53
        assert sum(rule.fixable for rule in schema.MARKDOWNLINT_RULES.values()) == 33

    def test_markdownlint_fix_off_must_name_fixable_rules(self):
        with pytest.raises(ValueError, match="names no markdownlint rule"):
            schema._check_markdownlint_fix_off(frozenset({"MD999"}), schema.MARKDOWNLINT_RULES)
        with pytest.raises(ValueError, match="carries no fixer"):
            schema._check_markdownlint_fix_off(frozenset({"MD001"}), schema.MARKDOWNLINT_RULES)

    def test_positional_options_must_name_array_options(self):
        rules = schema.MARKDOWNLINT_RULES
        for entry in ("MD999.lines_above", "MD022.nope", "MD013.line_length"):
            with pytest.raises(ValueError, match="names no markdownlint array option"):
                schema._check_markdownlint_positional_options(frozenset({entry}), rules)
        schema._check_markdownlint_positional_options(frozenset({"MD022.lines_above"}), rules)

    def test_every_array_option_is_classified_positional_or_set_valued(self):
        # A markdownlint pin bump that adds an array option fails here until
        # it is classified: positional (a repeated element is legitimate, the
        # exclusion list of keys.yaml) or set-valued (a repeated element warns).
        arrays = {
            f"{rule.id}.{option.name}"
            for rule in schema.MARKDOWNLINT_RULES.values()
            for option in rule.options
            if "array" in option.types
        }
        set_valued = {
            "MD010.ignore_code_languages",
            "MD033.allowed_elements",
            "MD033.table_allowed_elements",
            "MD040.allowed_languages",
            "MD044.names",
            "MD052.ignored_labels",
            "MD053.ignored_definitions",
            "MD059.prohibited_texts",
        }
        assert {
            "MD022.lines_above",
            "MD022.lines_below",
            "MD043.headings",
        } == schema.MARKDOWNLINT_POSITIONAL_OPTIONS
        assert arrays == set_valued | schema.MARKDOWNLINT_POSITIONAL_OPTIONS

    def test_missing_or_non_boolean_fixable_in_exported_table_is_rejected(self):
        with pytest.raises(ValueError, match=r"fixable: must be a boolean, not missing"):
            schema._load_rule({"id": "MD001", "description": "x"}, {})
        with pytest.raises(ValueError, match=r"fixable: must be a boolean, not a string"):
            schema._load_rule({"id": "MD001", "description": "x", "fixable": "yes"}, {})


def provider_rule_ids() -> set[str]:
    """Every ``RULE_*`` constant the provider modules carry, subpackages included."""
    ids: set[str] = set()
    for module_info in pkgutil.walk_packages(providers.__path__, "md_check.providers."):
        module = importlib.import_module(module_info.name)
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

    def test_the_rule_tables_list_the_rules_of_their_layer(self):
        # The rules reference's table of a layer is its rules, in the table's
        # order: what each flags/checks, its check state (for own layers), and
        # whether mdc format fixes it.
        for layer, rule_ids in schema.OWN_RULES_BY_LAYER.items():
            if not rule_ids:
                continue
            rows = schema.render_rules(layer)
            listed = re.findall(r"^\| `([a-z]+\.[a-z-]+)` \|", rows, re.MULTILINE)
            assert listed == list(rule_ids)
        md_rows = schema.render_rules(schema.MARKDOWNLINT_LAYER)
        md_listed = re.findall(r"^\| `markdownlint\.(MD\d+)` \|", md_rows, re.MULTILINE)
        assert md_listed == list(schema.MARKDOWNLINT_RULES)
        assert (
            "| `markdownlint.MD001` | Heading levels should only increment by one level at a time | — |\n"
            in md_rows
        )
        assert "| `markdownlint.MD004` | Unordered list style | yes |\n" in md_rows
        assert (
            "| `markdownlint.MD010` | Hard tabs | off by default — `would_format` opts in |\n"
            in md_rows
        )
        content = schema.render_rules("content")
        assert (
            "| `content.paragraph-multiline` | a paragraph written over more than one source line | off — `paragraph_multiline = true` turns it on | yes — own formatter joins the lines, hard breaks kept |\n"
            in content
        )
        assert (
            "| `render.fence-unclosed` | a fenced code block whose closing fence never appears | on | — |\n"
            in schema.render_rules("render")
        )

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
        assert documented == set(DOCUMENTED) | {"markdownlint.options"}

    def test_the_rules_reference_carries_one_table_per_layer(self):
        text = RULES_MD.read_text(encoding="utf-8")
        documented = set(re.findall(re.escape("<!-- md-check:keys ") + r"([\w.]+)" + " -->", text))
        assert documented == {f"rules.{layer}" for layer in DOCUMENTED_LAYERS}

    @pytest.mark.parametrize("layer", DOCUMENTED_LAYERS)
    def test_rule_table_is_current(self, layer):
        # The rule tables in docs/rules.md are the table rendered: adding a
        # rule key without regenerating fails here.
        text = RULES_MD.read_text(encoding="utf-8")
        assert render_block(f"rules.{layer}") in text, f"run python -m md_check.schema ({layer})"

    @pytest.mark.parametrize("section", DOCUMENTED)
    def test_documented_entry_is_current(self, section):
        # The key entries in docs/config.md are the table rendered: editing
        # the table without regenerating fails here.
        text = CONFIG_MD.read_text(encoding="utf-8")
        assert render_block(section) in text, f"run python -m md_check.schema ({section})"

    def test_entries_carry_the_rule_its_state_and_its_options(self):
        entry = render_keys("render")
        assert (
            "- **`fence_unclosed`** — `render.fence-unclosed`: a fenced code block whose "
            "closing fence never appears\n"
            "  - default: `true`\n"
            "  - allowed values\n"
            "    - `true` — the rule runs\n"
            "    - `false` — the rule does not run\n"
        ) in entry
        assert "- **`latex_delimiters`** — `render.latex-delimiters`: " in entry
        assert '- **`latex_delimiters_syntax`**\n  - default: `"plain"`\n' in entry
        reference = render_keys("reference")
        assert (
            '  - default: `{ enabled = true, timeout_ms = 10000, methods = ["head", "get"], '
            "bare_urls = true }`" in reference
        )
        assert (
            "    - **`bare_urls`**\n"
            "      - default: `true`\n"
            "      - allowed values\n"
            "        - `true` — a bare URL in prose is fetched like a written link\n"
            "        - `false` — only the written link syntax is fetched\n" in reference
        )
        assert (
            "    - **`timeout_ms`**\n"
            "      - default: `10000`\n"
            "      - allowed values\n"
            "        - `<integer>` — each request's bound, in milliseconds"
        ) in reference
        content = render_keys("content")
        assert "- **`paragraph_multiline`** — `content.paragraph-multiline`" in content
        assert "  - default: `false`\n" in content
        # A rule something fixes carries its fix story next to its state.
        assert (
            "  - `mdc format` fixes it: own formatter joins the lines, hard breaks kept\n"
            in content
        )
        assert "`mdc format` fixes it" not in render_keys("render")
        assert "- **`url.timeout_ms`**" not in render_keys("reference")
        assert "    - **`timeout_ms`**" in render_keys("reference")

    def test_the_shipped_example_sets_every_key(self):
        # The example file claims to show every entry: each key of the table
        # appears in it, as a `key = value` line or as its own table header.
        text = EXAMPLE_TOML.read_text(encoding="utf-8")
        for section in SECTIONS:
            for key in value_keys(section):
                name = re.escape(key.name)
                assert re.search(
                    rf"^{name}\s*=|^\[\[?[\w.\"*-]*\.{name}\]\]?$", text, re.MULTILINE
                ), f"{section}.{key.name}"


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

    def test_the_command_rewrites_the_document_it_is_given(self, tmp_path):
        # A named document has its blocks rewritten and nothing else is
        # touched: the defaults file is written by the default run alone.
        doc = tmp_path / "reference.md"

        def block(name: str) -> str:
            return f"{KEYS_BEGIN.format(name)}\n\nstale text\n\n{schema.KEYS_END}"

        doc.write_text(
            f"# R\n\n{block('rules.render')}\n\nprose\n\n{block('content')}\n",
            encoding="utf-8",
            newline="\n",
        )
        assert schema_main.main([str(doc)]) == 0
        text = doc.read_text(encoding="utf-8")
        assert "stale text" not in text
        assert (
            "# R\n\n"
            + render_block("rules.render")
            + "\n\nprose\n\n"
            + render_block("content")
            + "\n"
            == text
        )
