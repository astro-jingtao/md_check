"""The configuration with every default written out (``docs/md-check.defaults.toml``)
is the table's own, and loading it is loading no configuration at all."""

from __future__ import annotations

from dataclasses import fields
import tomllib

from md_check import schema
from md_check.config import Config, load_config
from md_check.schema.__main__ import DEFAULTS_FILE


def defaults_text() -> str:
    return DEFAULTS_FILE.read_text(encoding="utf-8")


def table_at(document: dict, path: str) -> dict:
    """The sub-table a section's path addresses in the written file."""
    table = document
    for part in path.split("."):
        table = table[part]
    return table


def settings(config: Config) -> dict:
    """A configuration's settings, the file they came from aside."""
    return {
        field.name: getattr(config, field.name)
        for field in fields(Config)
        if field.name != "source"
    }


class TestDefaultsFile:
    def test_the_file_is_what_the_table_renders(self):
        assert defaults_text() == schema.render_defaults()

    def test_every_key_is_written_at_its_default(self):
        document = tomllib.loads(defaults_text())
        for path, section in schema.SECTIONS.items():
            where = path if section.top_level else f"global.{path}"
            written = table_at(document, where)
            own = {key.name for key in section.keys if key.kind != "table"}
            assert own <= set(written), where
            for key in section.keys:
                if key.kind != "table":
                    assert written[key.name] == key.default, f"{where}.{key.name}"
        # The open section writes every rule of the exported part and nothing else.
        rules = set(document["global"]["markdownlint"]) - {
            "default",
            "extends",
            "customRules",
            "modulePaths",
        }
        assert rules == set(schema.MARKDOWNLINT_RULES)

    def test_every_rule_is_on_with_its_default_options(self):
        document = tomllib.loads(defaults_text())
        written = document["global"]["markdownlint"]
        for rule_id, rule in schema.MARKDOWNLINT_RULES.items():
            options = {
                option.name: option.default for option in rule.options if option.default is not None
            }
            expected = True if not options else {"enabled": True, **options}
            assert written[rule_id] == expected, rule_id

    def test_loading_it_is_loading_no_configuration(self):
        config = load_config(DEFAULTS_FILE)
        expected = Config()
        # Every setting but the file it came from and the markdownlint table,
        # which is the one place the file spells what an absent key means.
        for field in fields(Config):
            if field.name in ("source", "markdownlint"):
                continue
            assert getattr(config, field.name) == getattr(expected, field.name), field.name
        assert config.markdownlint.custom_rules == expected.markdownlint.custom_rules
        assert config.markdownlint.module_paths == expected.markdownlint.module_paths
        assert config.markdownlint.config == {
            "default": True,
            "extends": [],
            **{
                rule_id: (
                    True
                    if not {
                        option.name: option.default
                        for option in rule.options
                        if option.default is not None
                    }
                    else {
                        "enabled": True,
                        **{
                            option.name: option.default
                            for option in rule.options
                            if option.default is not None
                        },
                    }
                )
                for rule_id, rule in schema.MARKDOWNLINT_RULES.items()
            },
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
                if key.kind == "table":
                    continue
                line = f"{key.name} = {schema.toml_literal(key.default)}\n"
                assert line in lines, f"{where}.{key.name} is not written in the file"
                (tmp_path / ".md-check.toml").write_text(f"[{where}]\n{line}", encoding="utf-8")
                assert settings(load_config(tmp_path / ".md-check.toml")) == settings(Config()), (
                    f"{where}.{key.name}"
                )
