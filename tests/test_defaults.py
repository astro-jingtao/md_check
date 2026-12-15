"""The configuration with every default written out (``docs/md-check.defaults.toml``)
is the table's own, and loading it is loading no configuration at all."""

from __future__ import annotations

import tomllib

from md_check import schema
from md_check.config import (
    Config,
    effective_content,
    effective_lint,
    effective_reference,
    effective_render,
    load_config,
)
from md_check.schema.__main__ import DEFAULTS_FILE

FILE = "a.md"


def defaults_text() -> str:
    return DEFAULTS_FILE.read_text(encoding="utf-8")


def table_at(document: dict, path: str) -> dict:
    """The sub-table a section's path addresses in the written file."""
    table = document
    for part in path.split("."):
        table = table[part]
    return table


def settings(config: Config) -> dict:
    """A configuration's settings as a file runs under them, the file they
    came from aside: md-check's own rules through their effective settings,
    the other sections as they were read."""
    return {
        "runtime": config.runtime,
        "format": config.format,
        "files": config.files,
        "render": effective_render(config, FILE),
        "reference": effective_reference(config, FILE),
        "content": effective_content(config, FILE),
        "lint": effective_lint(config, FILE),
        "markdownlint": config.markdownlint,
        "per_file": config.per_file,
    }


def without_markdownlint(config: Config) -> dict:
    """``settings`` without the markdownlint table — the one section whose
    written defaults are not what an absent key reads as."""
    return {name: value for name, value in settings(config).items() if name != "markdownlint"}


def rule_line(rule_id: str) -> str:
    """One markdownlint rule written out: on, with every option the rule
    reads a default for at that default."""
    rule = schema.MARKDOWNLINT_RULES[rule_id]
    options = {option.name: option.default for option in rule.options if option.default is not None}
    if not options:
        return f"{rule_id} = true\n"
    spelled = ", ".join(f"{name} = {schema.toml_literal(value)}" for name, value in options.items())
    return f"{rule_id} = {{ enabled = true, {spelled} }}\n"


def rule_setting(rule_id: str) -> object:
    """What the line ``rule_line`` writes, as TOML reads it."""
    return tomllib.loads(rule_line(rule_id))[rule_id]


class TestDefaultsFile:
    def test_the_file_is_what_the_table_renders(self):
        assert defaults_text() == schema.render_defaults()

    def test_every_key_is_written_at_its_default(self):
        document = tomllib.loads(defaults_text())
        for path, section in schema.SECTIONS.items():
            where = path if section.top_level else f"global.{path}"
            written = table_at(document, where)
            for key in section.keys:
                assert written[key.name] == schema.written_default(key), f"{where}.{key.name}"
        # The open section writes every rule of the exported part and nothing else.
        rules = set(document["global"]["markdownlint"]) - {
            key.name for key in schema.SECTIONS["markdownlint"].keys
        }
        assert rules == set(schema.MARKDOWNLINT_RULES)

    def test_every_rule_is_on_with_its_default_options(self):
        document = tomllib.loads(defaults_text())
        lines = defaults_text().splitlines(keepends=True)
        for rule_id, rule in schema.MARKDOWNLINT_RULES.items():
            options = {
                option.name: option.default for option in rule.options if option.default is not None
            }
            expected = True if not options else {"enabled": True, **options}
            assert rule_line(rule_id) in lines, f"{rule_id} is not written in the file"
            assert document["global"]["markdownlint"][rule_id] == expected, rule_id

    def test_loading_it_is_loading_no_configuration(self):
        # md-check's own keys load as no configuration: a file that writes
        # every default leaves every file's effective settings what
        # ``Config()`` gives. The markdownlint table is the one place the
        # file spells what an absent key means: every rule on, with the
        # options the library reads by default.
        loaded = load_config(DEFAULTS_FILE)
        assert without_markdownlint(loaded) == without_markdownlint(Config())
        assert (loaded.markdownlint.custom_rules, loaded.markdownlint.module_paths) == ([], [])
        assert loaded.markdownlint.config == {
            "default": True,
            "extends": [],
            **{rule_id: rule_setting(rule_id) for rule_id in schema.MARKDOWNLINT_RULES},
        }

    def test_each_written_default_loads_alone_as_no_configuration(self, tmp_path):
        # Key by key: a file carrying only that key's written default is the
        # default configuration — the reader takes the spelling, and the
        # value it reads is what an absent key means.
        lines = defaults_text().splitlines(keepends=True)
        for path, section in schema.SECTIONS.items():
            if section.open:
                continue  # its table is read as written; the whole-file test covers it
            where = path if section.top_level else f"global.{path}"
            for key in section.keys:
                line = f"{key.name} = {schema.toml_literal(schema.written_default(key))}\n"
                assert line in lines, f"{where}.{key.name} is not written in the file"
                (tmp_path / ".md-check.toml").write_text(
                    f"[{where}]\n{line}", encoding="utf-8", newline="\n"
                )
                assert settings(load_config(tmp_path / ".md-check.toml")) == settings(Config()), (
                    f"{where}.{key.name}"
                )
