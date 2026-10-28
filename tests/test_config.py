"""Config loading tests, table-driven over TOML text."""

from __future__ import annotations

import pytest

from md_check.config import ConfigError, RequiredTitle, load_config
from md_check.finding import PerFileMarkdownlint, PerFileRules


def load(tmp_path, toml_text: str):
    """Load config text written into a temp file."""
    path = tmp_path / ".md-check.toml"
    path.write_text(toml_text, encoding="utf-8")
    return load_config(path)


class TestDefaults:
    def test_empty_file_gives_defaults(self, tmp_path):
        config = load(tmp_path, "")
        assert config.render.math_engine == "katex"
        assert config.render.mermaid_engine == "mermaid"
        assert config.style.engine == "markdownlint"
        assert config.reference.url_check == "builtin"
        assert config.runtime.auto_download is True
        assert config.policy.forbidden_words == []
        assert config.severity == {}
        assert config.source == tmp_path / ".md-check.toml"

    def test_missing_explicit_file_raises(self, tmp_path):
        with pytest.raises(ConfigError, match="cannot read"):
            load_config(tmp_path / "absent.toml")


class TestValidValues:
    def test_full_config_round_trips(self, tmp_path):
        config = load(
            tmp_path,
            """
[render]
math_engine = "off"
mermaid_engine = "off"

[style]
engine = "off"
[style.markdownlint.config]
extends = "lint.jsonc"

[reference]
url_check = "off"
[reference.url]
timeout_ms = 5000
methods = ["get"]

[runtime]
auto_download = false
npm_registry = "https://registry.npmmirror.com"
proxy = "http://127.0.0.1:10800"

[policy]
forbidden_words = ["TODO", "FIXME"]
alt_min_length = 4
[policy.frontmatter]
required = ["title"]
[[policy.required_titles]]
title = "Usage"
level = 2
parent = "Guide"
[[policy.required_titles]]
title = "License"

[severity]
"reference.anchor-missing" = "error"
"style.MD013" = "off"

[per-file."docs/legacy/*.md"]
ignore = ["MD013", "policy.forbidden-word"]

[per-file."CHANGELOG.md".markdownlint.config]
MD013 = { line_length = 120 }

[per-file."README.md".severity]
"style.MD040" = "error"
""",
        )
        assert config.render.math_engine == "off"
        assert config.style.markdownlint.settings["config"]["extends"].endswith("lint.jsonc")
        assert config.reference.url.methods == ["get"]
        assert config.runtime.npm_registry == "https://registry.npmmirror.com"
        assert config.policy.alt_min_length == 4
        assert config.policy.frontmatter.required == ["title"]
        assert config.policy.required_titles == [
            RequiredTitle(title="Usage", level=2, parent="Guide"),
            RequiredTitle(title="License"),
        ]
        assert config.severity == {
            "reference.anchor-missing": "error",
            "style.MD013": "off",
        }
        assert config.per_file == {
            "docs/legacy/*.md": PerFileRules(ignore=["MD013", "policy.forbidden-word"]),
            "CHANGELOG.md": PerFileRules(
                markdownlint=PerFileMarkdownlint(config={"MD013": {"line_length": 120}})
            ),
            "README.md": PerFileRules(severity={"style.MD040": "error"}),
        }


class TestInvalidValues:
    @pytest.mark.parametrize(
        ("toml_text", "fragment"),
        [
            ('[render]\nmath_engine = "builtin"\n', "math_engine"),
            ('[render]\nmath_engine = "rumdl"\n', "math_engine"),
            ('[style]\nengine = "rumdl"\n', "engine"),
            ('[reference]\nurl_check = "lychee"\n', "url_check"),
            ("[nosuch]\nx = 1\n", "unknown config sections"),
            ("[reference.url]\nmethods = []\n", "must not be empty"),
            ('[reference.url]\nmethods = ["post"]\n', "unknown methods"),
            ("[policy]\nalt_min_length = -1\n", ">= 0"),
            ('[policy]\nrequired_titles = "Usage"\n', "array of tables"),
            ("[[policy.required_titles]]\nlevel = 2\n", "title"),
            ('[[policy.required_titles]]\ntitle = "Usage"\nlevel = 7\n', "1-6"),
            ('[[policy.required_titles]]\ntitle = "Usage"\nlevl = 2\n', "unknown keys"),
            ('[per-file."x.md"]\nignore = "MD013"\n', "list of strings"),
            ('[per-file."x.md".severity]\nMD013 = "fatal"\n', "not one of"),
            ('[per-file."x.md"]\nignor = ["MD013"]\n', "unknown keys"),
            ('[per-file."x.md"]\nmarkdownlint = "MD040"\n', "must be a table"),
            ('[per-file."x.md".markdownlint]\nconfig = "x"\n', "table of rule settings"),
            ('[per-file."x.md".markdownlint]\ncombine = "mix"\n', "merge"),
            ('[per-file."x.md".markdownlint]\nfilters = ["x"]\n', "unknown keys"),
            (
                '[per-file."x.md".markdownlint.config]\nMD013 = 1979-05-27\n',
                "representable in JSON",
            ),
            ('[runtime]\nauto_download = "yes"\n', "boolean"),
            ('[severity]\n"x" = "fatal"\n', "severity"),
            ("[render]\nmath_engine = 3\n", "string"),
            ("[files]\nexclude = []\n", "must not be empty"),
        ],
    )
    def test_invalid_config_raises(self, tmp_path, toml_text, fragment):
        with pytest.raises(ConfigError) as excinfo:
            load(tmp_path, toml_text)
        assert fragment in str(excinfo.value)

    def test_invalid_toml_syntax_raises(self, tmp_path):
        with pytest.raises(ConfigError, match="invalid TOML"):
            load(tmp_path, "not [valid toml")


class TestMarkdownlintEmbed:
    def test_rule_settings_round_trip(self, tmp_path):
        config = load(
            tmp_path,
            "[style.markdownlint.config]\nMD013 = false\n"
            '[style.markdownlint.config.MD025]\nfront_matter_title = ""\n',
        )
        assert config.style.markdownlint.settings == {
            "config": {"MD013": False, "MD025": {"front_matter_title": ""}}
        }

    def test_empty_table_gives_empty_settings(self, tmp_path):
        config = load(tmp_path, "[style.markdownlint]\n")
        assert config.style.markdownlint.settings == {}

    def test_config_extends_relative_resolves_against_config_dir(self, tmp_path):
        config = load(tmp_path, '[style.markdownlint.config]\nextends = "lint.jsonc"\n')
        expected = (tmp_path / "lint.jsonc").resolve().as_posix()
        assert config.style.markdownlint.settings["config"]["extends"] == expected

    def test_config_extends_absolute_and_list_forms(self, tmp_path):
        absolute = (tmp_path / "elsewhere" / "lint.json").resolve().as_posix()
        config = load(
            tmp_path,
            f'[style.markdownlint.config]\nextends = ["{absolute}", "shared.json"]\n',
        )
        extends = config.style.markdownlint.settings["config"]["extends"]
        assert extends == [absolute, (tmp_path / "shared.json").resolve().as_posix()]

    def test_per_file_markdownlint_defaults_to_merge(self, tmp_path):
        config = load(
            tmp_path,
            '[per-file."docs/**"]\nignore = ["MD013"]\n\n'
            '[per-file."docs/**".markdownlint.config]\nMD040 = false\n',
        )
        rules = config.per_file["docs/**"]
        assert rules.markdownlint == PerFileMarkdownlint(config={"MD040": False})
        assert "overrides" not in config.style.markdownlint.settings

    def test_per_file_markdownlint_replace_round_trips(self, tmp_path):
        config = load(
            tmp_path,
            '[per-file."CHANGELOG.md".markdownlint]\ncombine = "replace"\n\n'
            '[per-file."CHANGELOG.md".markdownlint.config]\n'
            "MD013 = { line_length = 120 }\n",
        )
        assert config.per_file["CHANGELOG.md"].markdownlint == PerFileMarkdownlint(
            config={"MD013": {"line_length": 120}}, combine="replace"
        )

    def test_style_markdownlint_overrides_rejected_with_migration_hint(self, tmp_path):
        with pytest.raises(ConfigError) as excinfo:
            load(
                tmp_path,
                "[[style.markdownlint.overrides]]\n"
                'filter = ["doc.md"]\n'
                'combine = "merge"\n'
                "[style.markdownlint.overrides.config]\nMD040 = false\n",
            )
        message = str(excinfo.value)
        assert "reserved by md-check" in message
        assert 'per-file."<glob>".markdownlint' in message

    def test_custom_rules_split_packages_from_paths(self, tmp_path):
        config = load(
            tmp_path,
            '[style.markdownlint]\ncustomRules = ["markdownlint-rule-titlecase", '
            '"@scope/pack", "./local-rule.mjs", "rules/other.mjs"]\n',
        )
        base = tmp_path.resolve().as_posix()
        assert config.style.markdownlint.settings["customRules"] == [
            "markdownlint-rule-titlecase",
            "@scope/pack",
            f"{base}/local-rule.mjs",
            f"{base}/rules/other.mjs",
        ]

    def test_module_paths_and_plugins_resolve(self, tmp_path):
        config = load(
            tmp_path,
            '[style.markdownlint]\nmodulePaths = ["node_modules"]\n'
            'markdownItPlugins = [["./my-plugin.mjs", {}], ["markdown-it-footnote"]]\n',
        )
        base = tmp_path.resolve().as_posix()
        settings = config.style.markdownlint.settings
        assert settings["modulePaths"] == [f"{base}/node_modules"]
        assert settings["markdownItPlugins"] == [
            [f"{base}/my-plugin.mjs", {}],
            ["markdown-it-footnote"],
        ]

    def test_reserved_keys_rejected(self, tmp_path):
        for key in (
            "outputFormatters",
            "fix",
            "globs",
            "ignores",
            "gitignore",
            "noBanner",
            "noProgress",
            "showFound",
        ):
            with pytest.raises(ConfigError, match="reserved"):
                load(tmp_path, f"[style.markdownlint]\n{key} = true\n")

    def test_unknown_key_rejected_as_typo_net(self, tmp_path):
        with pytest.raises(ConfigError, match="configuration keys"):
            load(tmp_path, '[style.markdownlint]\nignore = ["x"]\n')

    def test_config_key_as_string_rejected_with_migration_hint(self, tmp_path):
        with pytest.raises(ConfigError, match="extends"):
            load(tmp_path, '[style.markdownlint]\nconfig = "lint.jsonc"\n')

    def test_toml_date_rejected(self, tmp_path):
        with pytest.raises(ConfigError, match="not representable in JSON"):
            load(tmp_path, "[style.markdownlint.config]\nMD025 = 1979-05-27\n")
