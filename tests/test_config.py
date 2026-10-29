"""Config loading tests, table-driven over TOML text."""

from __future__ import annotations

import pytest

from md_check.config import ConfigError, RequiredTitle, load_config
from md_check.finding import PerFileRules, PolicyOverrides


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
        assert config.lint.select == ["all"]
        assert config.lint.ignore == []
        assert config.lint.severity == {}
        assert config.lint.per_file == {}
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

[lint]
select = ["all"]
ignore = ["MD013", "policy.forbidden-word"]
[lint.severity]
"reference.anchor-missing" = "error"
[lint.per-file."docs/legacy/*.md"]
ignore = ["MD013", "policy.forbidden-word"]
[lint.per-file."CHANGELOG.md".markdownlint]
MD013 = { line_length = 120 }
[lint.per-file."docs/guides/*.md".policy]
required_titles = [{ title = "Usage", level = 2 }]
forbidden_words = ["WIP"]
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
        assert config.lint.select == ["all"]
        assert config.lint.ignore == ["MD013", "policy.forbidden-word"]
        assert config.lint.severity == {"reference.anchor-missing": "error"}
        assert config.lint.per_file == {
            "docs/legacy/*.md": PerFileRules(ignore=["MD013", "policy.forbidden-word"]),
            "CHANGELOG.md": PerFileRules(markdownlint={"MD013": {"line_length": 120}}),
            "docs/guides/*.md": PerFileRules(
                policy=PolicyOverrides(
                    required_titles=[RequiredTitle(title="Usage", level=2)],
                    forbidden_words=["WIP"],
                )
            ),
        }


class TestLintSelection:
    def test_select_narrows_and_default_is_all(self, tmp_path):
        config = load(tmp_path, '[lint]\nselect = ["policy", "render.fence-unclosed"]\n')
        assert config.lint.select == ["policy", "render.fence-unclosed"]
        default = load(tmp_path, "")
        assert default.lint.select == ["all"]

    def test_ignore_without_select_keeps_all(self, tmp_path):
        config = load(tmp_path, '[lint]\nignore = ["style"]\n')
        assert config.lint.select == ["all"]
        assert config.lint.ignore == ["style"]

    def test_severity_relevels_without_off(self, tmp_path):
        config = load(tmp_path, '[lint.severity]\n"style.MD013" = "info"\n')
        assert config.lint.severity == {"style.MD013": "info"}


class TestLegacySections:
    def test_top_level_severity_rejected_with_migration_hint(self, tmp_path):
        with pytest.raises(ConfigError) as excinfo:
            load(tmp_path, '[severity]\n"style.MD013" = "off"\n')
        message = str(excinfo.value)
        assert "moved into [lint]" in message
        assert "[lint.severity]" in message
        assert "[lint] ignore" in message

    def test_top_level_per_file_rejected_with_migration_hint(self, tmp_path):
        with pytest.raises(ConfigError) as excinfo:
            load(tmp_path, '[per-file."docs/*.md"]\nignore = ["MD013"]\n')
        message = str(excinfo.value)
        assert "moved into [lint]" in message
        assert '[lint.per-file."<glob>"]' in message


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
            ('[lint]\nselect = ["all", "policy"]\n', "cannot be combined"),
            ('[lint]\nignore = [""]\n', "non-empty strings"),
            ('[lint]\nselect = "policy"\n', "list of strings"),
            ('[lint.severity]\n"style.MD013" = "off"\n', "not one of"),
            ('[lint.severity]\n"style.MD013" = "fatal"\n', "not one of"),
            ('[lint.per-file."x.md"]\nignore = "MD013"\n', "list of strings"),
            ('[lint.per-file."x.md"]\nignor = ["MD013"]\n', "unknown keys"),
            ('[lint.per-file."x.md"]\nmarkdownlint = "MD040"\n', "table of rule settings"),
            ('[lint.per-file."x.md".markdownlint]\nMD013 = 1979-05-27\n', "representable in JSON"),
            ('[lint.per-file."x.md"]\npolicy = "MD040"\n', "must be a table"),
            ('[lint.per-file."x.md".policy]\nforbidden = ["x"]\n', "unknown keys"),
            ('[lint.per-file."x.md".policy]\nalt_min_length = -1\n', ">= 0"),
            (
                '[lint.per-file."x.md".policy]\nrequired_titles = "Usage"\n',
                "array of tables",
            ),
            ('[runtime]\nauto_download = "yes"\n', "boolean"),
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

    def test_per_file_markdownlint_round_trips(self, tmp_path):
        config = load(
            tmp_path,
            '[lint.per-file."docs/**"]\nignore = ["MD013"]\n\n'
            '[lint.per-file."docs/**".markdownlint]\nMD040 = false\n',
        )
        rules = config.lint.per_file["docs/**"]
        assert rules.markdownlint == {"MD040": False}
        assert "overrides" not in config.style.markdownlint.settings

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
        assert 'lint.per-file."<glob>".markdownlint' in message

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
