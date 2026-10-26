"""Config loading tests, table-driven over TOML text."""

from __future__ import annotations

import pytest

from md_check.config import ConfigError, load_config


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
[style.markdownlint]
config = "lint.jsonc"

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

[severity]
"reference.anchor-missing" = "error"
"style.MD013" = "off"
""",
        )
        assert config.render.math_engine == "off"
        assert config.style.markdownlint.config is not None
        assert config.reference.url.methods == ["get"]
        assert config.runtime.npm_registry == "https://registry.npmmirror.com"
        assert config.policy.alt_min_length == 4
        assert config.policy.frontmatter.required == ["title"]
        assert config.severity == {
            "reference.anchor-missing": "error",
            "style.MD013": "off",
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


class TestMarkdownlintConfigPath:
    def test_relative_path_resolves_against_config_dir(self, tmp_path):
        config = load(tmp_path, '[style.markdownlint]\nconfig = "lint.jsonc"\n')
        assert config.style.markdownlint.config == (tmp_path / "lint.jsonc").resolve()

    def test_absolute_path_kept(self, tmp_path):
        absolute = tmp_path / "elsewhere" / "lint.json"
        config = load(tmp_path, f'[style.markdownlint]\nconfig = "{absolute.as_posix()}"\n')
        assert config.style.markdownlint.config == absolute
