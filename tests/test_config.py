"""Config loading tests, table-driven over TOML text."""

from __future__ import annotations

from pathlib import Path
import re

import pytest

from md_check import schema
from md_check.config import (
    Config,
    ConfigError,
    ContentOverrides,
    ForbiddenWordGroup,
    LintConfig,
    LintOverrides,
    MarkdownlintConfig,
    MarkdownlintLayer,
    MarkdownlintOverrides,
    PerFileRules,
    ReferenceOverrides,
    RenderConfig,
    RenderOverrides,
    RequiredTitle,
    UrlOverrides,
    apply_lint_handling,
    check_markdownlint_table,
    effective_content,
    effective_lint,
    effective_reference,
    effective_render,
    load_config,
    markdownlint_layers,
    markdownlint_tables,
)
from md_check.document import DollarMath
from md_check.finding import Finding, Severity
from md_check.languages import LanguageEntry


def load(tmp_path, toml_text: str):
    """Load config text written into a temp file."""
    path = tmp_path / ".md-check.toml"
    path.write_text(toml_text, encoding="utf-8")
    return load_config(path)


def make(rule: str, severity: Severity = Severity.WARN, line: int = 1, file: str = "a.md"):
    """Build a minimal finding."""
    return Finding(file=file, line=line, severity=severity, rule=rule, message="m")


class TestDefaults:
    def test_empty_file_gives_defaults(self, tmp_path):
        config = load(tmp_path, "")
        assert config.render.math_engine is True
        assert config.render.mermaid_engine is True
        assert config.render.latex_delimiters == "forbid"
        assert config.lint.select == ["all"]
        assert config.markdownlint.config == {}
        assert config.reference.url_check is True
        assert config.runtime.auto_download is True
        assert config.format.would_format == []
        assert config.format.not_format == []
        assert config.content.forbidden_words == []
        assert config.content.cjk_latin_spacing is True
        assert config.lint.select == ["all"]
        assert config.lint.ignore == []
        assert config.lint.severity == {}
        assert config.per_file == {}
        assert config.source == tmp_path / ".md-check.toml"

    def test_missing_explicit_file_raises(self, tmp_path):
        with pytest.raises(ConfigError, match="cannot read"):
            load_config(tmp_path / "absent.toml")


class TestRenderSection:
    def test_math_grammar_keys_round_trip(self, tmp_path):
        config = load(
            tmp_path,
            "[global.render]\nmath_allow_space = true\n"
            'math_allow_digits = true\nmath_inline_double_dollar = "single"\n',
        )
        assert config.render.math_allow_space is True
        assert config.render.math_allow_digits is True
        assert config.render.math_inline_double_dollar == "single"
        assert config.render.dollar_math() == DollarMath(
            allow_space=True, allow_digits=True, double_display=False
        )

    def test_inline_double_dollar_defaults_to_display(self, tmp_path):
        # No render section at all: $$x$$ is one display span, not a
        # literal-dollar sandwich around single-dollar math.
        assert load(tmp_path, "").render.dollar_math() == DollarMath(double_display=True)

    def test_math_inline_double_dollar_rejects_unknown_mode(self, tmp_path):
        with pytest.raises(ConfigError, match=r"math_inline_double_dollar.*not one of"):
            load(tmp_path, '[global.render]\nmath_inline_double_dollar = "both"\n')

    def test_pre_rename_spelling_is_a_plain_unknown_key(self, tmp_path):
        # No key was ever released, so no spelling gets a rename hint: the
        # old name is rejected as unknown like any typo, globally and per-file.
        with pytest.raises(ConfigError, match=r"unknown keys \['math_double_dollar'\]"):
            load(tmp_path, '[global.render]\nmath_double_dollar = "single"\n')
        with pytest.raises(ConfigError, match=r"unknown keys \['math_double_dollar'\]"):
            load(tmp_path, '[per-file."docs/*.md".render]\nmath_double_dollar = "single"\n')

    def test_math_keys_must_be_bools(self, tmp_path):
        with pytest.raises(ConfigError, match="math_allow_space must be a boolean"):
            load(tmp_path, "[global.render]\nmath_allow_space = 1\n")

    def test_math_grammar_keys_per_file(self, tmp_path):
        config = load(
            tmp_path,
            '[per-file."docs/*.md".render]\nmath_inline_double_dollar = "single"\n'
            "math_allow_digits = true\n",
        )
        effective = effective_render(config, "docs/a.md")
        other = effective_render(config, "other.md")
        assert effective.dollar_math() == DollarMath(allow_digits=True, double_display=False)
        assert other.dollar_math() == DollarMath()


class TestContentSection:
    def test_directive_misplaced_defaults_on(self, tmp_path):
        config = load(tmp_path, "")
        assert config.content.directive_misplaced is True
        assert effective_content(config, "a.md").directive_misplaced is True

    def test_directive_misplaced_global_and_per_file(self, tmp_path):
        config = load(
            tmp_path,
            "[global.content]\ndirective_misplaced = false\n"
            '[per-file."docs/*.md".content]\ndirective_misplaced = true\n',
        )
        assert config.content.directive_misplaced is False
        assert effective_content(config, "docs/a.md").directive_misplaced is True
        assert effective_content(config, "other.md").directive_misplaced is False

    def test_directive_misplaced_must_be_bool(self, tmp_path):
        with pytest.raises(ConfigError, match="directive_misplaced must be a boolean"):
            load(tmp_path, "[global.content]\ndirective_misplaced = 1\n")

    def test_paragraph_multiline_defaults_off(self, tmp_path):
        config = load(tmp_path, "")
        assert config.content.paragraph_multiline is False
        assert effective_content(config, "a.md").paragraph_multiline is False

    def test_paragraph_multiline_global_and_per_file(self, tmp_path):
        config = load(
            tmp_path,
            "[global.content]\nparagraph_multiline = true\n"
            '[per-file."legacy/*.md".content]\nparagraph_multiline = false\n',
        )
        assert effective_content(config, "docs/a.md").paragraph_multiline is True
        assert effective_content(config, "legacy/a.md").paragraph_multiline is False

    def test_paragraph_multiline_must_be_bool(self, tmp_path):
        with pytest.raises(ConfigError, match="paragraph_multiline must be a boolean"):
            load(tmp_path, '[global.content]\nparagraph_multiline = "yes"\n')

    def test_storage_conventions_default_to_any(self, tmp_path):
        # An absent key is the value "*": any encoding, any line ending.
        config = load(tmp_path, "")
        assert (config.content.encoding, config.content.line_ending) == ("*", "*")
        effective = effective_content(config, "a.md")
        assert (effective.encoding, effective.line_ending) == ("*", "*")

    def test_star_round_trips_as_the_any_convention(self, tmp_path):
        config = load(tmp_path, '[global.content]\nencoding = "*"\nline_ending = "*"\n')
        assert (config.content.encoding, config.content.line_ending) == ("*", "*")

    def test_storage_conventions_round_trip_and_scope_per_file(self, tmp_path):
        config = load(
            tmp_path,
            '[global.content]\nencoding = "utf-8"\nline_ending = "lf"\n'
            '[per-file."legacy/*.md".content]\nline_ending = "crlf"\n',
        )
        assert (config.content.encoding, config.content.line_ending) == ("utf-8", "lf")
        legacy = effective_content(config, "legacy/a.md")
        assert (legacy.encoding, legacy.line_ending) == ("utf-8", "crlf")
        assert effective_content(config, "other.md").line_ending == "lf"

    @pytest.mark.parametrize(
        "value",
        [
            "utf-8",
            "utf-16-le",
            "utf-16-be",
            "utf-32-le",
            "utf-32-be",
            "utf-8-bom",
            "utf-16-le-bom",
            "utf-16-be-bom",
            "utf-32-le-bom",
            "utf-32-be-bom",
        ],
    )
    def test_every_marked_and_mark_less_utf_spelling_is_a_convention(self, tmp_path, value):
        assert load(tmp_path, f'[global.content]\nencoding = "{value}"\n').content.encoding == value

    @pytest.mark.parametrize(
        ("written", "canonical"),
        [
            ("gbk", "gbk"),
            ("GBK", "gbk"),
            ("shift_jis", "shift_jis"),
            ("cp1252", "cp1252"),
            ("latin-1", "iso8859-1"),
            ("UTF-8", "utf-8"),
            ("utf8", "utf-8"),
            ("UTF-16-LE-BOM", "utf-16-le-bom"),
        ],
    )
    def test_any_text_encoding_is_a_convention_under_its_canonical_name(
        self, tmp_path, written, canonical
    ):
        config = load(tmp_path, f'[global.content]\nencoding = "{written}"\n')
        assert config.content.encoding == canonical

    @pytest.mark.parametrize("value", ["lf", "crlf", "cr", "*"])
    def test_every_line_ending_is_a_valid_convention(self, tmp_path, value):
        assert (
            load(tmp_path, f'[global.content]\nline_ending = "{value}"\n').content.line_ending
            == value
        )

    def test_read_encodings_default_to_utf8(self, tmp_path):
        config = load(tmp_path, "")
        assert config.content.read_encodings == ["utf-8"]
        assert effective_content(config, "a.md").read_encodings == ["utf-8"]

    def test_read_encodings_round_trip_canonicalized_and_per_file(self, tmp_path):
        config = load(
            tmp_path,
            '[global.content]\nread_encodings = ["utf-8", "GBK"]\n'
            '[per-file."legacy/*.md".content]\nread_encodings = ["gbk"]\n',
        )
        assert config.content.read_encodings == ["utf-8", "gbk"]
        assert effective_content(config, "legacy/a.md").read_encodings == ["gbk"]
        assert effective_content(config, "other.md").read_encodings == ["utf-8", "gbk"]


class TestFormatSection:
    def test_removed_markdownlint_fix_is_a_plain_unknown_key(self, tmp_path):
        # The key duplicated not_format = ["markdownlint"]; no key was ever
        # released, so the old name is rejected as unknown like any typo.
        with pytest.raises(ConfigError, match=r"unknown keys \['markdownlint_fix'\]"):
            load(tmp_path, "[format]\nmarkdownlint_fix = false\n")

    def test_rule_constraint_lists_round_trip(self, tmp_path):
        config = load(
            tmp_path,
            '[format]\nwould_format = ["MD010"]\nnot_format = ["markdownlint", "content"]\n',
        )
        assert config.format.would_format == ["MD010"]
        assert config.format.not_format == ["markdownlint", "content"]

    def test_max_rounds_defaults_to_ten_and_round_trips(self, tmp_path):
        assert load(tmp_path, "").format.max_rounds == 10
        assert load(tmp_path, "[format]\nmax_rounds = 1\n").format.max_rounds == 1

    def test_unknown_key_is_rejected(self, tmp_path):
        with pytest.raises(ConfigError, match=r"\[format\]: unknown keys"):
            load(tmp_path, "[format]\nreformat = true\n")

    def test_unknown_layer_prefix_is_rejected(self, tmp_path):
        with pytest.raises(ConfigError, match="unknown layer 'lintt'"):
            load(tmp_path, '[format]\nnot_format = ["lintt.MD013"]\n')

    def test_all_combined_with_other_patterns_is_rejected(self, tmp_path):
        with pytest.raises(ConfigError, match="cannot be combined"):
            load(tmp_path, '[format]\nwould_format = ["all", "MD010"]\n')


class TestFrontmatterFormatKey:
    def test_declared_dialect_round_trips(self, tmp_path):
        config = load(tmp_path, '[global.content.frontmatter]\nformat = "toml"\n')
        assert config.content.frontmatter.format == "toml"

    def test_unknown_dialect_is_rejected(self, tmp_path):
        with pytest.raises(ConfigError, match=r"frontmatter\.format"):
            load(tmp_path, '[global.content.frontmatter]\nformat = "xml"\n')

    def test_per_file_override_scopes_the_dialect(self, tmp_path):
        config = load(tmp_path, '[per-file."docs/*.md".content.frontmatter]\nformat = "json"\n')
        assert effective_content(config, "docs/a.md").frontmatter.format == "json"
        assert effective_content(config, "other.md").frontmatter.format == "yaml"


class TestValidValues:
    def test_full_config_round_trips(self, tmp_path):
        config = load(
            tmp_path,
            """
[global.render]
math_engine = false
mermaid_engine = false

[global.reference]
url_check = false
[global.reference.url]
timeout_ms = 5000
methods = ["get"]

[runtime]
auto_download = false
npm_registry = "https://registry.npmmirror.com"
proxy = "http://127.0.0.1:10800"

[global.files]
exclude = ["inbox"]

[global.content]
forbidden_words = ["TODO", "FIXME"]
alt_min_length = 4
[global.content.frontmatter]
required = ["title"]
[[global.content.required_titles]]
title = "Usage"
level = 2
parent = "Guide"
[[global.content.required_titles]]
title = "License"

[global.lint]
select = ["all"]
ignore = ["MD013", "content.forbidden-word"]
[global.lint.severity]
"reference.anchor-missing" = "error"
[global.markdownlint]
extends = "rules.jsonc"
customRules = ["./rules/own.mjs"]

[per-file."docs/legacy/*.md".lint]
ignore = ["MD013", "content.forbidden-word"]
[per-file."CHANGELOG.md".markdownlint]
MD013 = { line_length = 120 }
[per-file."docs/guides/*.md".content]
required_titles = [{ title = "Usage", level = 2 }]
forbidden_words = ["WIP"]
[per-file."inbox/*.md".render]
math_engine = false
[per-file."CHANGELOG.md".reference]
url_check = false
""",
        )
        assert config.render.math_engine is False
        assert config.markdownlint.config["extends"].endswith("rules.jsonc")
        assert config.markdownlint.custom_rules == [
            (tmp_path / "rules" / "own.mjs").resolve().as_posix()
        ]
        assert config.markdownlint.module_paths == []
        assert config.reference.url.methods == ["get"]
        assert config.runtime.npm_registry == "https://registry.npmmirror.com"
        assert config.files.exclude == ["inbox"]
        assert config.content.alt_min_length == 4
        assert config.content.frontmatter.required == ["title"]
        assert config.content.required_titles == [
            RequiredTitle(title="Usage", level=2, parent="Guide"),
            RequiredTitle(title="License"),
        ]
        assert config.lint.select == ["all"]
        assert config.lint.ignore == ["MD013", "content.forbidden-word"]
        assert config.lint.severity == {"reference.anchor-missing": "error"}
        assert config.per_file == {
            "docs/legacy/*.md": PerFileRules(
                lint=LintOverrides(ignore=["MD013", "content.forbidden-word"])
            ),
            "CHANGELOG.md": PerFileRules(
                markdownlint=MarkdownlintOverrides(config={"MD013": {"line_length": 120}}),
                reference=ReferenceOverrides(url_check=False),
            ),
            "docs/guides/*.md": PerFileRules(
                content=ContentOverrides(
                    required_titles=[RequiredTitle(title="Usage", level=2)],
                    forbidden_words=[ForbiddenWordGroup(words=("WIP",))],
                )
            ),
            "inbox/*.md": PerFileRules(render=RenderOverrides(math_engine=False)),
        }


class TestLintSelection:
    def test_select_narrows_and_default_is_all(self, tmp_path):
        config = load(tmp_path, '[global.lint]\nselect = ["content", "render.fence-unclosed"]\n')
        assert config.lint.select == ["content", "render.fence-unclosed"]
        default = load(tmp_path, "")
        assert default.lint.select == ["all"]

    def test_ignore_without_select_keeps_all(self, tmp_path):
        config = load(tmp_path, '[global.lint]\nignore = ["markdownlint"]\n')
        assert config.lint.select == ["all"]
        assert config.lint.ignore == ["markdownlint"]

    def test_severity_relevels_without_off(self, tmp_path):
        config = load(tmp_path, '[global.lint.severity]\n"markdownlint.MD013" = "info"\n')
        assert config.lint.severity == {"markdownlint.MD013": "info"}

    def test_removed_enabled_is_a_plain_unknown_key(self, tmp_path):
        # The key duplicated ignore = ["markdownlint"] and turned only markdownlint
        # off under a section that handles every rule; no key was ever released,
        # so the old name is rejected as unknown, globally and per file.
        with pytest.raises(ConfigError, match=r"unknown keys \['enabled'\]"):
            load(tmp_path, "[global.lint]\nenabled = false\n")
        with pytest.raises(ConfigError, match=r"unknown keys \['enabled'\]"):
            load(tmp_path, '[per-file."x.md".lint]\nenabled = false\n')

    def test_old_markdownlint_spellings_are_plain_unknown_keys(self, tmp_path):
        with pytest.raises(ConfigError, match=r"global\.lint: unknown keys \['markdownlint'\]"):
            load(tmp_path, "[global.lint.markdownlint]\nMD013 = false\n")
        for where in ("global.markdownlint", 'per-file."x.md".markdownlint'):
            with pytest.raises(ConfigError, match="reserved by md-check") as excinfo:
                load(tmp_path, f"[{where}.config]\nMD013 = false\n")
            assert "rule settings sit directly in the markdownlint table" in str(excinfo.value)


class TestExampleFile:
    def test_shipped_example_loads_and_covers_every_area(self):
        example = Path(__file__).resolve().parents[1] / "docs" / "md-check.example.toml"
        config = load_config(example)
        assert config.runtime.auto_download is True
        assert config.files.exclude == ["inbox", "drafts/*.md"]
        assert (config.render.math_engine, config.render.mermaid_engine) == (True, True)
        assert config.render.latex_delimiters == "forbid"
        assert config.reference.url_check is True
        assert config.reference.url.methods == ["head", "get"]
        assert config.content.forbidden_words == [
            ForbiddenWordGroup(words=("TODO",)),
            ForbiddenWordGroup(words=(), patterns=("WIP-\\d+",)),
            ForbiddenWordGroup(words=("FIXME", "HACK"), title="Release notes"),
            ForbiddenWordGroup(words=("XXX",), message="placeholder XXX must be resolved"),
            ForbiddenWordGroup(languages=(LanguageEntry(("EN", "LA", "ZH"), True),)),
            ForbiddenWordGroup(languages=(LanguageEntry(("EN",), False),), title="Glossary"),
        ]
        assert config.content.frontmatter.required == ["title"]
        assert config.content.required_titles == [RequiredTitle(title="Usage", level=2)]
        assert config.lint.ignore == ["MD024"]
        assert config.lint.severity == {"reference.anchor-missing": "error"}
        assert config.markdownlint.config == {
            "MD013": {"line_length": 100},
            "default": True,
            "extends": [],
        }
        assert (config.markdownlint.custom_rules, config.markdownlint.module_paths) == ([], [])
        for area in ("lint", "markdownlint", "content", "render", "reference"):
            assert any(getattr(entry, area) is not None for entry in config.per_file.values())


class TestInvalidValues:
    @pytest.mark.parametrize(
        ("toml_text", "fragment"),
        [
            ("[global.render]\nmath_engine = 3\n", "boolean"),
            ('[global.render]\nmath_engine = "katex"\n', "boolean"),
            ("[global.reference]\nurl_check = 3\n", "boolean"),
            ("[nosuch]\nx = 1\n", "unknown config sections"),
            ("[severity]\nx = 1\n", "unknown config sections"),
            ("[global.nosuch]\nx = 1\n", "unknown [global] sections"),
            ("[global.reference.url]\nmethods = []\n", "must not be empty"),
            ('[global.reference.url]\nmethods = ["post"]\n', "unknown methods"),
            ("[global.content]\nalt_min_length = -1\n", ">= 0"),
            ('[global.content]\nrequired_titles = "Usage"\n', "array of tables"),
            ("[[global.content.required_titles]]\nlevel = 2\n", "title"),
            ('[[global.content.required_titles]]\ntitle = "Usage"\nlevel = 7\n', "1-6"),
            ('[[global.content.required_titles]]\ntitle = "Usage"\nlevl = 2\n', "unknown keys"),
            ('[global.content]\nforbiden_words = ["x"]\n', "unknown keys"),
            ('[global.content]\nforbidden_words = [""]\n', "must not be empty"),
            ("[global.content]\nforbidden_words = 3\n", "list of words"),
            ("[global.content]\nforbidden_words = [3]\n", "must be a word or a table"),
            (
                '[global.content]\nforbidden_words = [{ title = "Notes" }]\n',
                "at least one of words, re, or languages",
            ),
            ("[global.content]\nforbidden_words = [{ words = [] }]\n", "must not be empty"),
            ("[global.content]\nforbidden_words = [{ re = [] }]\n", "must not be empty"),
            ("[global.content]\nforbidden_words = [{ re = 3 }]\n", "list of strings"),
            ("[global.content]\nforbidden_words = [{ re = [3] }]\n", "list of strings"),
            ('[global.content]\nforbidden_words = [{ re = [""] }]\n', "must not be empty"),
            (
                '[global.content]\nforbidden_words = [{ re = ["a("] }]\n',
                "invalid regular expression",
            ),
            (
                '[global.content]\nforbidden_words = [{ words = ["a"], re = ["b"] }, { title = "T" }]\n',
                "at least one of words, re, or languages",
            ),
            ('[global.content]\nforbidden_words = [{ words = "a" }]\n', "list of strings"),
            ('[global.content]\nforbidden_words = [{ words = [""] }]\n', "must not be empty"),
            (
                '[global.content]\nforbidden_words = [{ words = ["a"], titel = "T" }]\n',
                "unknown keys",
            ),
            (
                '[global.content]\nforbidden_words = [{ words = ["a"], title = "" }]\n',
                "non-empty string",
            ),
            (
                '[global.content]\nforbidden_words = [{ words = ["a"], message = "" }]\n',
                "non-empty string",
            ),
            ('[global.lint]\nselect = ["all", "content"]\n', "cannot be combined"),
            ('[global.lint]\nignore = [""]\n', "non-empty strings"),
            ('[global.lint]\nselect = "content"\n', "list of strings"),
            ('[global.lint.severity]\n"markdownlint.MD013" = "off"\n', "not one of"),
            ('[global.lint.severity]\n"markdownlint.MD013" = "fatal"\n', "not one of"),
            ("[global.lint]\nselect = 3\n", "list of strings"),
            (
                '[global.lint]\nignore = ["lint"]\n',
                "is not a rule pattern (a rule id <layer>.<name>, a markdownlint name",
            ),
            ('[global.lint]\nselect = ["lint.MD013"]\n', "unknown layer 'lint'"),
            ('[format]\nnot_format = ["lint"]\n', "'lint' is not a rule pattern"),
            ('[per-file."x.md".lint]\nignore = ["lint"]\n', "'lint' is not a rule pattern"),
            ('[global.lint.severity]\n"MD013" = "error"\n', "is not a rule id"),
            ('[global.lint.severity]\n"lint.MD013" = "error"\n', "unknown layer 'lint'"),
            ('[per-file."x.md".lint.severity]\n"MD013" = "error"\n', "is not a rule id"),
            ('[per-file."x.md"]\nignore = ["MD013"]\n', "unknown keys"),
            ('[per-file."x.md".lint]\nignore = "MD013"\n', "list of strings"),
            ('[per-file."x.md".lint]\nignor = ["MD013"]\n', "unknown keys"),
            (
                '[per-file."x.md"]\nmarkdownlint = "MD040"\n',
                'per-file."x.md".markdownlint must be a table',
            ),
            ('[per-file."x.md".markdownlint]\nMD013 = 1979-05-27\n', "representable in JSON"),
            (
                '[per-file."x.md".markdownlint]\ncustomRules = ["./rule.mjs"]\n',
                "loads code for the whole run",
            ),
            ('[global.markdownlint]\ncustomRules = "./rule.mjs"\n', "must be a list"),
            ('[global.markdownlint]\nmodulePaths = "node_modules"\n', "must be a list"),
            ("[global.markdownlint.config]\nMD013 = false\n", "reserved by md-check"),
            ('[per-file."x.md".content]\nforbidden = ["x"]\n', "unknown keys"),
            ('[per-file."x.md".content]\nalt_min_length = -1\n', ">= 0"),
            ('[per-file."x.md".content]\nrequired_titles = "Usage"\n', "array of tables"),
            ('[global.content]\nencoding = "utf-8-sig"\n', "carries its byte-order mark inside"),
            ('[global.content]\nencoding = "utf-16"\n', "carries its byte-order mark inside"),
            ('[global.content]\nencoding = "utf-32"\n', "carries its byte-order mark inside"),
            ('[global.content]\nencoding = "gbk-bom"\n', "take a -bom suffix"),
            ('[global.content]\nencoding = "base64"\n', "not a text encoding Python knows"),
            ('[global.content]\nencoding = "utf-8-bomm"\n', "not a text encoding Python knows"),
            ("[global.content]\nencoding = 3\n", "must be a string"),
            ("[format]\nmax_rounds = 0\n", "must be >= 1"),
            ("[format]\nmax_rounds = -1\n", "must be >= 1"),
            ('[format]\nmax_rounds = "3"\n', "must be an integer"),
            ("[format]\nmax_rounds = true\n", "must be an integer"),
            ("[global.content]\nread_encodings = []\n", "must not be empty"),
            ('[global.content]\nread_encodings = "utf-8"\n', "list of strings"),
            ("[global.content]\nread_encodings = [3]\n", "list of strings"),
            ('[global.content]\nread_encodings = ["*"]\n', "'*' is not a text encoding"),
            (
                '[global.content]\nread_encodings = ["utf-8-sig"]\n',
                "carries its byte-order mark inside",
            ),
            (
                '[global.content]\nread_encodings = ["utf-16-le-bom"]\n',
                "the byte-order mark is recognized on its own; name 'utf-16-le'",
            ),
            ('[global.content]\nread_encodings = ["base64"]\n', "not a text encoding"),
            ('[global.content]\nline_ending = "LF"\n', "is not one of"),
            ('[global.content]\nline_ending = "newline"\n', "is not one of"),
            ("[global.content]\nline_ending = true\n", "must be a string"),
            ('[per-file."x.md".content]\nline_ending = "lf\\n"\n', "is not one of"),
            ('[per-file."x.md".render]\nmath_engine = "off"\n', "boolean"),
            ('[per-file."x.md".reference]\nurl_check = "off"\n', "boolean"),
            ('[per-file."x.md".nosuch]\nx = 1\n', "unknown keys"),
            ('[runtime]\nauto_download = "yes"\n', "boolean"),
            ('[runtime]\nregistry = "x"\n', "unknown keys"),
        ],
    )
    def test_invalid_config_raises(self, tmp_path, toml_text, fragment):
        with pytest.raises(ConfigError) as excinfo:
            load(tmp_path, toml_text)
        assert fragment in str(excinfo.value)

    def test_an_empty_exclude_list_is_the_written_default(self, tmp_path):
        # `[]` is what an absent `exclude` means, so the file takes it: every
        # default has an explicit spelling that loads as no configuration.
        assert load(tmp_path, "[global.files]\nexclude = []\n").files == Config().files

    def test_invalid_toml_syntax_raises(self, tmp_path):
        with pytest.raises(ConfigError, match="invalid TOML"):
            load(tmp_path, "not [valid toml")

    def test_an_unknown_key_error_names_the_keys_that_are_allowed(self, tmp_path):
        # Every key the reader accepts is declared in one table; the error
        # for a typo lists that table, so the fix is in the message.
        with pytest.raises(ConfigError) as excinfo:
            load(tmp_path, '[global.content]\nforbiden_words = ["x"]\n')
        message = str(excinfo.value)
        assert "global.content: unknown keys ['forbiden_words']" in message
        assert (
            "(allowed: alt_min_length, cjk_latin_spacing, directive_misplaced, encoding," in message
        )
        assert (
            "forbidden_words, frontmatter, line_ending, paragraph_multiline, read_encodings,"
            in message
        )
        assert "required_titles)" in message

    def test_a_retired_layer_pattern_is_dead_no_longer(self, tmp_path):
        # Before the layer was named markdownlint, ignore = ["lint"] matched
        # nothing and silenced nothing; now it is a configuration error.
        with pytest.raises(ConfigError, match=r"'lint' is not a rule pattern"):
            load(tmp_path, '[global.lint]\nignore = ["lint"]\n')
        assert load(tmp_path, '[global.lint]\nignore = ["markdownlint"]\n').lint.ignore == [
            "markdownlint"
        ]


class TestRuleNames:
    """A rule pattern and a severity key name a rule the configuration table
    knows: md-check's own rules by id, markdownlint's by rule id — a
    misspelled one matched nothing silently and reported nothing."""

    @pytest.mark.parametrize(
        ("toml_text", "fragment"),
        [
            (
                '[global.lint]\nignore = ["content.forbbidden-word"]\n',
                "'content.forbbidden-word' names no content rule — did you mean forbidden-word?",
            ),
            (
                '[format]\nnot_format = ["render.fence-unlosed"]\n',
                "'render.fence-unlosed' names no render rule — did you mean fence-unclosed?",
            ),
            (
                '[per-file."x.md".lint.severity]\n"reference.nope" = "warn"\n',
                "per-file.\"x.md\".lint.severity: 'reference.nope' names no reference rule",
            ),
            (
                '[global.lint.severity]\n"content.forbbidden-word" = "error"\n',
                "names no content rule — did you mean forbidden-word?",
            ),
            (
                '[global.lint]\nselect = ["markdownlint.MD01"]\n',
                "'markdownlint.MD01' names no markdownlint rule — did you mean",
            ),
            (
                '[global.lint]\nignore = ["MD0144"]\n',
                "'MD0144' names no markdownlint rule — did you mean MD014 or MD044?",
            ),
            ('[global.lint]\nignore = ["MD999"]\n', "ignore: 'MD999' names no markdownlint rule"),
            (
                '[global.lint]\nignore = ["markdownlint.md013"]\n',
                "names no markdownlint rule as its findings carry it — did you mean markdownlint.MD013?",
            ),
            (
                '[global.lint]\nignore = ["markdownlint.whitespace"]\n',
                "names rules by an alias or a tag; a rule pattern names each rule as its findings "
                "carry it — markdownlint.MD009",
            ),
            (
                '[global.lint.severity]\n"markdownlint.line-length" = "warn"\n',
                "names rules by an alias or a tag; a rule pattern names each rule as its findings "
                "carry it — markdownlint.MD013",
            ),
        ],
    )
    def test_a_pattern_naming_no_rule_stops_the_run(self, tmp_path, toml_text, fragment):
        with pytest.raises(ConfigError) as excinfo:
            load(tmp_path, toml_text)
        assert fragment in str(excinfo.value)
        if "MD999" in toml_text:
            assert "did you mean" not in str(excinfo.value)  # nothing is one edit away

    def test_every_rule_is_a_pattern_and_a_severity_key(self, tmp_path):
        # What the table lists, the file takes — a rule of either part, as a
        # severity key and as an ignore pattern (bare for markdownlint's).
        for rule_id in schema.OWN_RULES:
            config = load(tmp_path, f'[global.lint]\nignore = ["{rule_id}"]\n')
            assert config.lint.ignore == [rule_id]
            config = load(tmp_path, f'[global.lint.severity]\n"{rule_id}" = "warn"\n')
            assert config.lint.severity == {rule_id: "warn"}
        for rule_id in schema.MARKDOWNLINT_RULES:
            full = f"{schema.MARKDOWNLINT_LAYER}.{rule_id}"
            for pattern in (rule_id, full):
                config = load(tmp_path, f'[global.lint]\nignore = ["{pattern}"]\n')
                assert config.lint.ignore == [pattern]
            config = load(tmp_path, f'[global.lint.severity]\n"{full}" = "warn"\n')
            assert config.lint.severity == {full: "warn"}

    def test_with_custom_rules_loaded_a_name_under_markdownlint_may_be_theirs(self, tmp_path):
        # A custom rule's names are known once the rules load; until then a
        # bare word or an id under markdownlint is taken as one of theirs.
        for pattern in ("markdownlint.no-banana", "no-banana", "banana"):
            config = load(
                tmp_path,
                '[global.markdownlint]\ncustomRules = ["./rules.mjs"]\n'
                f'[global.lint]\nignore = ["{pattern}"]\n',
            )
            assert config.lint.ignore == [pattern]
        # An md-check rule is still checked: custom rules add to markdownlint.
        with pytest.raises(ConfigError, match="names no content rule"):
            load(
                tmp_path,
                '[global.markdownlint]\ncustomRules = ["./rules.mjs"]\n'
                '[global.lint]\nignore = ["content.forbbidden-word"]\n',
            )


class TestForbiddenWordGroups:
    def test_plain_words_and_group_tables_parse(self, tmp_path):
        config = load(
            tmp_path,
            '[global.content]\nforbidden_words = [\n  "plain",\n'
            '  { words = ["TODO", "FIXME"], title = "Notes", message = "tracker words" },\n'
            '  { words = ["WIP"] },\n]\n',
        )
        assert config.content.forbidden_words == [
            ForbiddenWordGroup(words=("plain",)),
            ForbiddenWordGroup(words=("TODO", "FIXME"), title="Notes", message="tracker words"),
            ForbiddenWordGroup(words=("WIP",)),
        ]

    def test_pattern_groups_parse(self, tmp_path):
        config = load(
            tmp_path,
            "[global.content]\nforbidden_words = [\n"
            "  { re = ['TODO-\\d+'] },\n"
            "  { words = ['WIP'], re = ['x+'], title = 'Notes', message = 'tracker' },\n]\n",
        )
        assert config.content.forbidden_words == [
            ForbiddenWordGroup(words=(), patterns=("TODO-\\d+",)),
            ForbiddenWordGroup(words=("WIP",), patterns=("x+",), title="Notes", message="tracker"),
        ]

    def test_per_file_section_replaces_global_groups(self, tmp_path):
        config = load(
            tmp_path,
            '[global.content]\nforbidden_words = ["TODO"]\n'
            '[per-file."notes/*.md".content]\n'
            'forbidden_words = [{ words = ["WIP"], title = "Notes" }]\n',
        )
        assert config.content.forbidden_words == [ForbiddenWordGroup(words=("TODO",))]
        assert config.per_file["notes/*.md"].content.forbidden_words == [
            ForbiddenWordGroup(words=("WIP",), title="Notes")
        ]


class TestMarkdownlintEmbed:
    def test_rule_settings_sit_at_the_top_level(self, tmp_path):
        config = load(
            tmp_path,
            "[global.markdownlint]\nMD013 = false\ndefault = true\n"
            '[global.markdownlint.MD025]\nfront_matter_title = ""\n',
        )
        assert config.markdownlint.config == {
            "MD013": False,
            "MD025": {"front_matter_title": ""},
            "default": True,
        }

    def test_empty_section_gives_empty_settings(self, tmp_path):
        config = load(tmp_path, "[global.markdownlint]\n")
        assert config.markdownlint == MarkdownlintConfig()

    def test_extends_relative_resolves_against_config_dir(self, tmp_path):
        config = load(tmp_path, '[global.markdownlint]\nextends = "rules.jsonc"\n')
        expected = (tmp_path / "rules.jsonc").resolve().as_posix()
        assert config.markdownlint.config["extends"] == expected

    def test_extends_absolute_and_list_forms(self, tmp_path):
        absolute = (tmp_path / "elsewhere" / "rules.json").resolve().as_posix()
        config = load(tmp_path, f'[global.markdownlint]\nextends = ["{absolute}", "shared.json"]\n')
        extends = config.markdownlint.config["extends"]
        assert extends == [absolute, (tmp_path / "shared.json").resolve().as_posix()]

    def test_extends_empty_list_is_the_written_default(self, tmp_path):
        # An absent extends and extends = [] mean the same thing: nothing is
        # extended. An empty entry names no file.
        assert load(tmp_path, "[global.markdownlint]\n").markdownlint.config == {}
        assert load(tmp_path, "[global.markdownlint]\nextends = []\n").markdownlint.config == {
            "extends": []
        }
        with pytest.raises(ConfigError, match=r"global\.markdownlint\.extends\[0\]: names no file"):
            load(tmp_path, '[global.markdownlint]\nextends = [""]\n')
        with pytest.raises(ConfigError, match=r"global\.markdownlint\.extends: names no file"):
            load(tmp_path, '[global.markdownlint]\nextends = ""\n')

    @pytest.mark.parametrize(
        ("toml_text", "fragment"),
        [
            (
                "[global.markdownlint]\nextends = 3\n",
                "must be a file reference or a list of file references",
            ),
            ("[global.markdownlint]\nextends = [3]\n", "must be a list of strings"),
            ('[global.markdownlint]\nmodulePaths = [""]\n', "modulePaths[0]: names no directory"),
            ('[global.markdownlint]\ncustomRules = [""]\n', "customRules[0]: names no module"),
            ("[global.markdownlint]\ncustomRules = [3]\n", "must be a list of strings"),
            (
                '[per-file."x.md".markdownlint]\nmodulePaths = ["node_modules"]\n',
                "modulePaths loads code for the whole run — declare it under [global.markdownlint]",
            ),
            ("[global.markdownlint]\nMD025 = 1979-05-27T12:00:00Z\n", "not representable in JSON"),
        ],
    )
    def test_invalid_loading_keys_and_values(self, tmp_path, toml_text, fragment):
        with pytest.raises(ConfigError, match=re.escape(fragment)):
            load(tmp_path, toml_text)

    def test_per_file_markdownlint_round_trips_and_layers_onto_the_base(self, tmp_path):
        config = load(
            tmp_path,
            "[global.markdownlint]\nMD013 = { line_length = 80 }\nMD040 = false\n"
            '[per-file."docs/**".lint]\nignore = ["MD013"]\n\n'
            '[per-file."docs/**".markdownlint]\nMD013 = { line_length = 120 }\n',
        )
        rules = config.per_file["docs/**"]
        assert rules.lint is not None
        assert rules.markdownlint == MarkdownlintOverrides(config={"MD013": {"line_length": 120}})
        # Both tables reach a matching file, as written and in reading order:
        # the per-file entry replaces the global one's options, and a reader
        # that walks them in order sees the rule turned off by either.
        assert [
            (layer.name, layer.table) for layer in markdownlint_layers(config, "docs/a.md")
        ] == [
            ("[global.markdownlint]", {"MD013": {"line_length": 80}, "MD040": False}),
            ('[per-file."docs/**".markdownlint]', {"MD013": {"line_length": 120}}),
        ]
        assert markdownlint_layers(config, "other.md") == [
            MarkdownlintLayer(
                "[global.markdownlint]", {"MD013": {"line_length": 80}, "MD040": False}
            )
        ]

    def test_each_matching_table_stays_a_layer_of_its_own(self, tmp_path):
        config = load(
            tmp_path,
            '[per-file."docs/*.md".markdownlint]\nMD013 = { line_length = 100 }\n'
            '[per-file."docs/manual/*.md".markdownlint]\nMD013 = false\n',
        )
        global_layer = MarkdownlintLayer("[global.markdownlint]", {})
        assert markdownlint_layers(config, "docs/manual/a.md") == [
            global_layer,
            MarkdownlintLayer(
                '[per-file."docs/*.md".markdownlint]', {"MD013": {"line_length": 100}}
            ),
            MarkdownlintLayer('[per-file."docs/manual/*.md".markdownlint]', {"MD013": False}),
        ]
        assert markdownlint_layers(config, "docs/other.md") == [
            global_layer,
            MarkdownlintLayer(
                '[per-file."docs/*.md".markdownlint]', {"MD013": {"line_length": 100}}
            ),
        ]
        assert markdownlint_layers(config, "a.md") == [global_layer]

    def test_every_table_is_listed_once_under_its_name(self, tmp_path):
        config = load(
            tmp_path,
            "[global.markdownlint]\nMD040 = false\n"
            '[per-file."docs/*.md".markdownlint]\nMD013 = { line_length = 100 }\n'
            '[per-file."*.md".lint]\nignore = ["MD013"]\n',
        )
        assert [(layer.name, layer.table) for layer in markdownlint_tables(config)] == [
            ("[global.markdownlint]", {"MD040": False}),
            ('[per-file."docs/*.md".markdownlint]', {"MD013": {"line_length": 100}}),
        ]

    def test_reserved_overrides_key_rejected(self, tmp_path):
        with pytest.raises(ConfigError) as excinfo:
            load(
                tmp_path,
                "[[global.markdownlint.overrides]]\n"
                'filter = ["doc.md"]\n'
                'combine = "merge"\n'
                "[global.markdownlint.overrides.config]\nMD040 = false\n",
            )
        message = str(excinfo.value)
        assert "reserved by md-check" in message
        assert 'per-file."<glob>".markdownlint' in message

    def test_custom_rules_split_packages_from_paths(self, tmp_path):
        config = load(
            tmp_path,
            '[global.markdownlint]\ncustomRules = ["markdownlint-rule-titlecase", '
            '"@scope/pack", "./local-rule.mjs", "rules/other.mjs"]\n',
        )
        base = tmp_path.resolve().as_posix()
        assert config.markdownlint.custom_rules == [
            "markdownlint-rule-titlecase",
            "@scope/pack",
            f"{base}/local-rule.mjs",
            f"{base}/rules/other.mjs",
        ]
        assert "customRules" not in config.markdownlint.config

    def test_module_paths_resolve(self, tmp_path):
        config = load(tmp_path, '[global.markdownlint]\nmodulePaths = ["node_modules"]\n')
        base = tmp_path.resolve().as_posix()
        assert config.markdownlint.module_paths == [f"{base}/node_modules"]
        assert config.markdownlint.config == {}

    def test_reserved_keys_rejected(self, tmp_path):
        for key in (
            "fix",
            "globs",
            "ignores",
            "frontMatter",
            "overrides",
            "noInlineConfig",
            "config",
        ):
            with pytest.raises(ConfigError, match="reserved"):
                load(tmp_path, f"[global.markdownlint]\n{key} = true\n")

    def test_a_key_naming_no_rule_is_rejected_at_load_unless_custom_rules_are_declared(
        self, tmp_path
    ):
        # The rule set is in the configuration table, so a key naming no
        # built-in rule, alias, or tag stops the run when the file is read.
        # With customRules declared the key may name a custom rule, whose
        # names are known only when the rules load (tests/test_integration.py
        # covers the rejection there).
        with pytest.raises(ConfigError, match=r"'titlecase' names no markdownlint rule"):
            load(tmp_path, "[global.markdownlint]\ntitlecase = { keep_whitespace = true }\n")
        with pytest.raises(
            ConfigError, match="'noBanner' names no markdownlint rule, alias, or tag"
        ):
            load(tmp_path, "[global.markdownlint]\nnoBanner = true\n")
        # An empty customRules loads nothing: no key may name a custom rule.
        with pytest.raises(ConfigError, match=r"'MD999' names no markdownlint rule"):
            load(tmp_path, "[global.markdownlint]\ncustomRules = []\nMD999 = true\n")
        config = load(
            tmp_path,
            '[global.markdownlint]\ncustomRules = ["./titlecase.mjs"]\n'
            "titlecase = { keep_whitespace = true }\n",
        )
        assert config.markdownlint.config == {"titlecase": {"keep_whitespace": True}}

    def test_a_near_miss_names_what_was_meant(self, tmp_path):
        # One insertion, deletion, or substitution away: the id, or the alias.
        with pytest.raises(ConfigError, match=r"'MD13'.* — did you mean MD013\?"):
            load(tmp_path, "[global.markdownlint]\nMD13 = true\n")
        with pytest.raises(ConfigError, match=r"did you mean no-trailing-spaces\?"):
            load(tmp_path, "[global.markdownlint]\nno-traling-spaces = true\n")

    @pytest.mark.parametrize(
        ("toml_text", "fragment"),
        [
            (
                "[global.markdownlint]\nMD013 = { line_lenght = 100 }\n",
                "unknown option 'line_lenght' (the rule takes: code_block_line_length, code_blocks, "
                "heading_line_length, headings, line_length, stern, strict, tables)",
            ),
            (
                "[global.markdownlint]\nMD013 = { tabless = true }\n",
                "unknown option 'tabless' (the rule takes: code_block_line_length, code_blocks, "
                "heading_line_length, headings, line_length, stern, strict, tables)"
                " — did you mean tables?",
            ),
            (
                '[global.markdownlint]\nMD013 = { line_length = "100" }\n',
                "MD013.line_length must be an integer, not a string",
            ),
            (
                '[global.markdownlint]\nMD003 = { style = "atxclosed" }\n',
                "'atxclosed' is not one of consistent, atx, atx_closed, setext, setext_with_atx, "
                "setext_with_atx_closed — did you mean atx_closed?",
            ),
            (
                "[global.markdownlint]\nMD013 = { line_length = 0 }\n",
                "MD013.line_length must be >= 1",
            ),
            (
                "[global.markdownlint.MD013]\nline_length = 100\nstern = 1\n",
                "MD013.stern must be a boolean, not an integer",
            ),
            (
                "[global.markdownlint]\nMD040 = { allowed_languages = [3] }\n",
                "MD040.allowed_languages[0] must be a string",
            ),
            (
                '[global.markdownlint]\nMD043 = { headings = ["Heading"] }\n',
                "MD043.headings[0]: 'Heading' does not match",
            ),
            (
                "[global.markdownlint]\nMD047 = { foo = true }\n",
                "unknown option 'foo' (the rule takes no options)",
            ),
            ("[global.markdownlint]\nMD013 = { enabled = 1 }\n", "MD013.enabled must be a boolean"),
            (
                '[per-file."x.md".markdownlint]\nMD013 = { line_lenght = 2 }\n',
                "unknown option 'line_lenght'",
            ),
        ],
    )
    def test_an_option_a_rule_does_not_take_stops_the_run(self, tmp_path, toml_text, fragment):
        # The library never checks a rule's options — a misspelled option
        # silently reads as absent there; md-check reads them against the
        # rule set the table exports.
        with pytest.raises(ConfigError, match=re.escape(fragment)):
            load(tmp_path, toml_text)

    @pytest.mark.parametrize(
        "toml_text",
        [
            "[global.markdownlint]\nMD013 = { line_length = 100 }\n",
            "[global.markdownlint]\nline-length = { line_length = 100 }\n",
            "[global.markdownlint.MD013]\nline_length = 100\n",
        ],
    )
    def test_a_rules_options_are_read_by_id_or_alias(self, tmp_path, toml_text):
        config = load(tmp_path, toml_text)
        (value,) = config.markdownlint.config.values()
        assert value == {"line_length": 100}

    @pytest.mark.parametrize(
        ("toml_text", "fragment"),
        [
            (
                '[global.markdownlint]\nMD013 = "error"\n',
                "'error' is markdownlint's severity spelling",
            ),
            (
                '[global.markdownlint]\nMD013 = { severity = "warning" }\n',
                "MD013.severity is markdownlint's severity key; a rule's level is "
                "[global.lint.severity]'s to set",
            ),
            (
                '[global.markdownlint]\ndefault = "warning"\n',
                "'warning' is markdownlint's severity spelling",
            ),
            (
                '[global.markdownlint]\nwhitespace = "error"\n',
                "'error' is markdownlint's severity spelling",
            ),
            (
                "[global.markdownlint]\nwhitespace = { br_spaces = 2 }\n",
                "must be true or false: a tag turns its rules on or off",
            ),
        ],
    )
    def test_markdownlints_severity_vocabulary_is_rejected(self, tmp_path, toml_text, fragment):
        # md-check maps every markdownlint finding to warn and re-levels
        # through [global.lint.severity]; the library's own severity spellings
        # would be accepted here and change nothing.
        with pytest.raises(ConfigError, match=re.escape(fragment)):
            load(tmp_path, toml_text)

    def test_a_tag_is_read_case_insensitively_and_per_file(self, tmp_path):
        config = load(
            tmp_path,
            "[global.markdownlint]\nwhitespace = false\n"
            '[per-file."x.md".markdownlint]\nWhitespace = true\n',
        )
        assert config.markdownlint.config == {"whitespace": False}
        assert config.per_file["x.md"].markdownlint.config == {"Whitespace": True}

    def test_toml_date_rejected(self, tmp_path):
        with pytest.raises(ConfigError, match="not representable in JSON"):
            load(tmp_path, "[global.markdownlint]\nMD025 = 1979-05-27\n")


class TestExtendsFileTable:
    """The entries of a file a table extends are judged by the rules the
    configuration file's own tables are."""

    def check(self, tmp_path, table: dict, has_custom: bool = False) -> None:
        check_markdownlint_table(tmp_path / "rules.json", table, has_custom)

    def test_the_entries_the_configuration_file_takes_pass(self, tmp_path):
        self.check(
            tmp_path,
            {
                "default": False,
                "MD040": True,
                "single-title": False,
                "whitespace": False,
                "MD013": {"enabled": True, "line_length": 30},
                "MD024": {"siblings_only": True},
            },
        )

    @pytest.mark.parametrize(
        ("table", "fragment"),
        [
            ({"MD01": True}, "'MD01' names no markdownlint rule, alias, or tag"),
            ({"MD013": {"line_lenght": 30}}, "MD013: unknown option 'line_lenght'"),
            (
                {"MD013": {"line_length": "30"}},
                "MD013.line_length must be an integer, not a string",
            ),
            ({"MD013": {"line_length": 0}}, "MD013.line_length must be >= 1"),
            ({"MD004": {"style": "mixed"}}, "MD004.style: 'mixed' is not one of"),
            ({"MD013": "error"}, "'error' is markdownlint's severity spelling"),
            ({"MD013": {"severity": "warning"}}, "MD013.severity is markdownlint's severity key"),
            ({"default": "warning"}, "'warning' is markdownlint's severity spelling"),
            ({"whitespace": {"br_spaces": 2}}, "true or false: a tag turns its rules on or off"),
            (
                {"MD013": 3},
                "MD013: must be true, false, or a table of the rule's options, not an integer",
            ),
            ({"MD013": {"enabled": "yes"}}, "MD013.enabled must be a boolean"),
            ({"overrides": []}, "overrides is reserved by md-check"),
        ],
    )
    def test_an_entry_it_rejects_is_rejected_under_the_file(self, tmp_path, table, fragment):
        with pytest.raises(ConfigError) as excinfo:
            self.check(tmp_path, table)
        message = str(excinfo.value)
        assert message.startswith(f"{tmp_path / 'rules.json'}: ")
        assert fragment in message

    def test_default_is_judged_however_it_is_spelled(self, tmp_path):
        # The library knows the key in any case; so does the judgement.
        self.check(tmp_path, {"Default": True})
        with pytest.raises(ConfigError, match=re.escape("DEFAULT: 'error' is markdownlint's")):
            self.check(tmp_path, {"DEFAULT": "error"})

    def test_an_unknown_key_waits_for_the_loaded_rules(self, tmp_path):
        # With custom rules loaded, a key naming no built-in rule may be a
        # custom rule's: its shape is judged here, its name when rules load.
        self.check(tmp_path, {"no-banana": {"anything": [1, 2]}}, has_custom=True)
        for table, fragment in (
            ({"no-banana": "error"}, "'error' is markdownlint's severity spelling"),
            ({"no-banana": 3}, "must be true, false, or a table of the rule's options"),
            ({"no-banana": {"severity": "error"}}, "no-banana.severity is markdownlint's severity"),
        ):
            with pytest.raises(ConfigError, match=re.escape(fragment)):
                self.check(tmp_path, table, has_custom=True)


class TestApplyLintHandling:
    def config_with(self, **kwargs) -> Config:
        config = Config()
        for key, value in kwargs.items():
            setattr(config, key, value)
        return config

    def test_global_ignore_drops_matching_rules(self):
        config = self.config_with(lint=LintConfig(ignore=["render.fence-unclosed"]))
        findings = [make("render.fence-unclosed", Severity.ERROR)]
        assert apply_lint_handling(findings, config) == []

    def test_per_file_ignore_drops_matching_file_rule(self):
        config = self.config_with(
            per_file={
                "docs/old.md": PerFileRules(lint=LintOverrides(ignore=["content.forbidden-word"]))
            }
        )
        findings = [make("content.forbidden-word", file="docs/old.md")]
        assert apply_lint_handling(findings, config) == []

    def test_per_file_ignore_leaves_other_files(self):
        config = self.config_with(
            per_file={
                "docs/old.md": PerFileRules(lint=LintOverrides(ignore=["content.forbidden-word"]))
            }
        )
        findings = [
            make("content.forbidden-word", file="docs/new.md"),
            make("content.forbidden-word", file="docs/old.md"),
        ]
        result = apply_lint_handling(findings, config)
        assert [f.file for f in result] == ["docs/new.md"]

    def test_matching_sections_union_their_ignores(self):
        config = self.config_with(
            per_file={
                "docs/*.md": PerFileRules(lint=LintOverrides(ignore=["MD040"])),
                "docs/legacy/*.md": PerFileRules(lint=LintOverrides(ignore=["MD013"])),
            }
        )
        findings = [make("markdownlint.MD013", file="docs/legacy/a.md")]
        assert apply_lint_handling(findings, config) == []

    def test_glob_star_crosses_directories(self):
        config = self.config_with(
            per_file={"docs/legacy/*.md": PerFileRules(lint=LintOverrides(ignore=["MD013"]))}
        )
        findings = [make("markdownlint.MD013", file="docs/legacy/deep/a.md")]
        assert apply_lint_handling(findings, config) == []

    def test_windows_display_path_matches(self):
        config = self.config_with(
            per_file={"docs/legacy/*.md": PerFileRules(lint=LintOverrides(ignore=["MD013"]))}
        )
        findings = [make("markdownlint.MD013", file="docs\\legacy\\a.md")]
        assert apply_lint_handling(findings, config) == []

    def test_bare_markdownlint_name_matches(self):
        config = self.config_with(
            per_file={"*.md": PerFileRules(lint=LintOverrides(ignore=["MD013"]))}
        )
        assert apply_lint_handling([make("markdownlint.MD013")], config) == []

    def test_layer_prefix_matches(self):
        config = self.config_with(
            per_file={"*.md": PerFileRules(lint=LintOverrides(ignore=["content."]))}
        )
        findings = [make("content.forbidden-word"), make("render.fence-unclosed", Severity.ERROR)]
        result = apply_lint_handling(findings, config)
        assert [f.rule for f in result] == ["render.fence-unclosed"]

    def test_per_file_select_replaces_global(self):
        # docs/a.md runs under the per-file select, not the global one: its
        # render finding survives although the global select narrows to markdownlint.
        config = self.config_with(lint=LintConfig(select=["markdownlint"]))
        config.per_file = {"docs/*.md": PerFileRules(lint=LintOverrides(select=["render"]))}
        findings = [
            make("render.fence-unclosed", Severity.ERROR, file="docs/a.md"),
            make("markdownlint.MD013", file="docs/a.md"),
            make("render.fence-unclosed", Severity.ERROR, file="other.md"),
        ]
        result = apply_lint_handling(findings, config)
        assert [(f.file, f.rule) for f in result] == [("docs/a.md", "render.fence-unclosed")]

    def test_global_severity_applies_to_kept_findings(self):
        config = self.config_with(
            lint=LintConfig(severity={"markdownlint.MD040": "error"}),
            per_file={"docs/*.md": PerFileRules(lint=LintOverrides(ignore=["MD013"]))},
        )
        result = apply_lint_handling([make("markdownlint.MD040", file="docs/a.md")], config)
        assert result[0].severity == Severity.ERROR

    def test_per_file_severity_overlays_global(self):
        config = self.config_with(
            lint=LintConfig(severity={"markdownlint.MD040": "error"}),
            per_file={
                "docs/*.md": PerFileRules(
                    lint=LintOverrides(severity={"markdownlint.MD040": "info"})
                )
            },
        )
        result = apply_lint_handling(
            [
                make("markdownlint.MD040", file="docs/a.md"),
                make("markdownlint.MD040", file="other.md"),
            ],
            config,
        )
        by_file = {f.file: f.severity for f in result}
        assert by_file["docs/a.md"] == Severity.INFO
        assert by_file["other.md"] == Severity.ERROR

    def test_empty_rules_reduce_to_global(self):
        config = self.config_with(lint=LintConfig(severity={"reference.anchor-missing": "error"}))
        result = apply_lint_handling([make("reference.anchor-missing")], config)
        assert result[0].severity == Severity.ERROR


class TestEffectiveSettings:
    def test_per_file_render_can_enable_a_globally_off_engine(self):
        config = Config()
        config.render = RenderConfig(math_engine=False, mermaid_engine=True)
        config.per_file = {"docs/*.md": PerFileRules(render=RenderOverrides(math_engine=True))}
        assert effective_render(config, "docs/a.md").math_engine is True
        assert effective_render(config, "docs/a.md").mermaid_engine is True
        assert effective_render(config, "other.md").math_engine is False

    def test_later_section_replaces_earlier_engine_setting(self):
        config = Config()
        config.per_file = {
            "docs/*.md": PerFileRules(render=RenderOverrides(math_engine=False)),
            "docs/keep/*.md": PerFileRules(render=RenderOverrides(math_engine=True)),
        }
        assert effective_render(config, "docs/a.md").math_engine is False
        assert effective_render(config, "docs/keep/a.md").math_engine is True

    def test_per_file_reference_resolves_all_fields(self):
        config = Config()
        config.per_file = {
            "CHANGELOG.md": PerFileRules(
                reference=ReferenceOverrides(url_check=False, url=UrlOverrides(timeout_ms=5))
            )
        }
        reference = effective_reference(config, "CHANGELOG.md")
        assert reference.url_check is False
        assert reference.url.timeout_ms == 5
        assert effective_reference(config, "README.md").url_check is True

    def test_effective_lint_merges_all_channels(self):
        config = Config()
        config.lint = LintConfig(
            select=["all"], ignore=["MD024"], severity={"markdownlint.MD025": "error"}
        )
        config.per_file = {
            "*.md": PerFileRules(
                lint=LintOverrides(ignore=["MD013"], severity={"markdownlint.MD026": "info"})
            ),
            "docs/*.md": PerFileRules(lint=LintOverrides(select=["markdownlint"])),
        }
        plain = effective_lint(config, "a.md")
        assert plain.select == ["all"]
        assert plain.ignore == ["MD024", "MD013"]
        assert plain.severity == {"markdownlint.MD025": "error", "markdownlint.MD026": "info"}
        docs = effective_lint(config, "docs/a.md")
        assert docs.select == ["markdownlint"]  # the later matching section wins
        assert docs.ignore == ["MD024", "MD013"]
