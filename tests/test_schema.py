"""The configuration table and the document generated from it."""

from __future__ import annotations

from pathlib import Path
import re

import pytest

from md_check import schema
from md_check.config import ANY_VALUE, PARSERS, Config, load_config
from md_check.document import DEFAULT_READ_ENCODINGS, LINE_ENDING_STYLES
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


class TestGeneratedEntries:
    @pytest.mark.parametrize("section", DOCUMENTED)
    def test_documented_entry_is_current(self, section):
        # The key entries in docs/config.md are the table rendered: editing
        # the table without regenerating fails here.
        text = CONFIG_MD.read_text(encoding="utf-8")
        assert render_block(section) in text, f"run python -m md_check.schema ({section})"

    def test_every_section_is_documented(self):
        text = CONFIG_MD.read_text(encoding="utf-8")
        documented = set(re.findall(re.escape("<!-- md-check:keys ") + r"([\w.]+)" + " -->", text))
        assert documented == set(DOCUMENTED)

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
