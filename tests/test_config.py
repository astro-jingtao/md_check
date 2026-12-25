"""Config loading tests, table-driven over TOML text."""

from __future__ import annotations

from dataclasses import fields
from pathlib import Path
import re

import pytest

from md_check import schema
from md_check.config import (
    Config,
    ConfigError,
    EffectiveLint,
    EncodingMismatch,
    ForbiddenWord,
    ForbiddenWordGroup,
    FrontmatterDialect,
    FrontmatterMissingKey,
    ImageAltShort,
    LineEndingMismatch,
    MarkdownlintConfig,
    MarkdownlintLayer,
    MarkdownlintOverrides,
    OptionsWhileOff,
    PerFileRules,
    RequiredTitle,
    RequiredTitleRule,
    UrlUnreachable,
    apply_lint_handling,
    check_markdownlint_table,
    effective_content,
    effective_lint,
    effective_reference,
    effective_render,
    load_config,
    markdownlint_layers,
    markdownlint_tables,
    merged,
    merged_global,
    own_options_while_off,
    verify_rule_patterns,
)
from md_check.document.scan import DollarMath
from md_check.finding import Finding, LoadedNames, Severity
from md_check.languages import LanguageEntry

DOCS = Path(__file__).resolve().parents[1] / "docs"
EXAMPLE = DOCS / "md-check.example.toml"

#: The settings class of each own rule that takes options: its fields are the
#: rule's default tree — a new option in the table is a new field here.
SETTINGS_CLASSES = {
    "reference.url-unreachable": UrlUnreachable,
    "content.forbidden-word": ForbiddenWord,
    "content.image-alt-short": ImageAltShort,
    "content.frontmatter-dialect": FrontmatterDialect,
    "content.frontmatter-missing-key": FrontmatterMissingKey,
    "content.required-title": RequiredTitleRule,
    "content.encoding-mismatch": EncodingMismatch,
    "content.line-ending-mismatch": LineEndingMismatch,
}

AREAS = ("render", "reference", "content")


def load(tmp_path, toml_text: str) -> Config:
    """Load config text written into a temp file."""
    path = tmp_path / ".md-check.toml"
    path.write_text(toml_text, encoding="utf-8", newline="\n")
    return load_config(path)


def make(rule: str, severity: Severity = Severity.WARN, line: int = 1, file: str = "a.md"):
    """Build a minimal finding."""
    return Finding(file=file, line=line, severity=severity, rule=rule, message="m")


def key_of(rule_id: str) -> schema.Key:
    """The table's key that configures ``rule_id``."""
    section, name = schema.OWN_RULE_KEYS[rule_id]
    return next(key for key in schema.SECTIONS[section].keys if key.name == name)


class TestDefaults:
    def test_empty_file_gives_the_table_defaults(self, tmp_path):
        config = load(tmp_path, "")
        assert (config.render, config.reference, config.content, config.lint) == ({}, {}, {}, {})
        for area in (*AREAS, "lint"):
            assert merged(config, area, "a.md") == schema.defaults(area)
        assert effective_render(config, "a.md") == effective_render(Config(), "a.md")
        assert effective_lint(config, "a.md") == EffectiveLint(["all"], [], {})
        assert config.markdownlint.config == {}
        assert config.runtime.auto_download is True
        assert config.format.would_format == []
        assert config.format.not_format == []
        assert config.per_file == {}
        assert config.source == tmp_path / ".md-check.toml"

    def test_missing_explicit_file_raises(self, tmp_path):
        with pytest.raises(ConfigError, match="cannot read"):
            load_config(tmp_path / "absent.toml")


class TestRuleKeys:
    """Every own rule is one key of its family's table: ``true``, ``false``,
    or a table of ``enabled`` and the rule's options."""

    @pytest.mark.parametrize("written", [True, False])
    def test_every_rule_key_takes_true_or_false(self, tmp_path, written):
        spelling = "true" if written else "false"
        for rule_id, (section, name) in schema.OWN_RULE_KEYS.items():
            if section not in AREAS:
                continue
            config = load(tmp_path, f"[global.{section}]\n{name} = {spelling}\n")
            assert getattr(config, section) == {name: {"enabled": written}}, rule_id

    def test_a_rules_table_carries_its_state_and_its_options(self, tmp_path):
        config = load(
            tmp_path,
            "[global.reference]\nurl_unreachable = { enabled = false, timeout_ms = 5000 }\n",
        )
        assert config.reference == {"url_unreachable": {"enabled": False, "timeout_ms": 5000}}
        assert effective_reference(config, "a.md").url_unreachable == UrlUnreachable(
            False, 5000, ["head", "get"], True
        )

    def test_an_option_left_out_keeps_its_default(self, tmp_path):
        # Only timeout_ms is written: the rule stays on, methods keeps its default.
        config = load(tmp_path, "[global.reference]\nurl_unreachable = { timeout_ms = 5000 }\n")
        assert config.reference == {"url_unreachable": {"timeout_ms": 5000}}
        assert effective_reference(config, "a.md").url_unreachable == UrlUnreachable(
            True, 5000, ["head", "get"], True
        )

    def test_only_the_state_written_leaves_the_options(self, tmp_path):
        config = load(tmp_path, "[global.reference]\nurl_unreachable = false\n")
        reference = effective_reference(config, "a.md")
        assert reference.url_unreachable == UrlUnreachable(False, 10000, ["head", "get"], True)
        assert reference.link_missing is True

    def test_bare_urls_is_url_unreachable_s_option_on_by_default_and_written_per_file(
        self, tmp_path
    ):
        # One rule consumes the setting, so it is that rule's option — not a
        # key of the section.
        assert effective_reference(load(tmp_path, ""), "a.md").url_unreachable.bare_urls is True
        config = load(
            tmp_path,
            "[global.reference]\nurl_unreachable = { bare_urls = false }\n"
            '[per-file."docs/*.md".reference]\nurl_unreachable = { bare_urls = true }\n',
        )
        assert effective_reference(config, "a.md").url_unreachable.bare_urls is False
        assert effective_reference(config, "docs/a.md").url_unreachable.bare_urls is True
        with pytest.raises(ConfigError, match="bare_urls must be a boolean"):
            load(tmp_path, '[global.reference]\nurl_unreachable = { bare_urls = "no" }\n')
        with pytest.raises(ConfigError, match=r"unknown keys \['bare_urls'\]"):
            load(tmp_path, "[global.reference]\nbare_urls = false\n")

    def test_the_same_setting_as_a_sub_table(self, tmp_path):
        config = load(tmp_path, "[global.reference.url_unreachable]\ntimeout_ms = 5000\n")
        assert config.reference == {"url_unreachable": {"timeout_ms": 5000}}

    def test_every_rule_with_options_has_its_settings_class_mirroring_the_table(self):
        with_options = {rule_id for rule_id in schema.OWN_RULES if key_of(rule_id).options}
        assert with_options == set(SETTINGS_CLASSES)
        for rule_id, settings_class in SETTINGS_CLASSES.items():
            section, name = schema.OWN_RULE_KEYS[rule_id]
            assert set(schema.default(section, name)) == {
                field.name for field in fields(settings_class)
            }, rule_id

    def test_shared_declarations_stand_as_independent_keys(self, tmp_path):
        # Settings read by more than one rule (`latex_delimiters_syntax`, `read_frontmatter_dialects`)
        # stand as their own keys; the rules reading them take their own options.
        config = load(
            tmp_path,
            '[global.render]\nlatex_delimiters_syntax = "math"\nlatex_delimiters = false\n'
            '[global.content]\nread_frontmatter_dialects = ["toml"]\n'
            'frontmatter_dialect = { expected = "toml" }\n',
        )
        render = effective_render(config, "a.md")
        assert (render.latex_delimiters_syntax, render.latex_delimiters) == ("math", False)
        content = effective_content(config, "a.md")
        assert (content.read_frontmatter_dialects, content.frontmatter_dialect) == (
            ["toml"],
            FrontmatterDialect(True, "toml"),
        )
        with pytest.raises(ConfigError, match=r"latex_delimiters: unknown keys \['mode'\]"):
            load(tmp_path, '[global.render]\nlatex_delimiters = { mode = "parse" }\n')
        with pytest.raises(ConfigError, match=r"frontmatter_dialect: unknown keys \['format'\]"):
            load(tmp_path, '[global.content]\nfrontmatter_dialect = { format = "toml" }\n')
        with pytest.raises(
            ConfigError, match=r"latex_delimiters_syntax: 'parse' is not one of \['math', 'plain'\]"
        ):
            load(tmp_path, '[global.render]\nlatex_delimiters_syntax = "parse"\n')
        with pytest.raises(
            ConfigError, match=r"read_frontmatter_dialects: unknown dialects \['ini'\]"
        ):
            load(tmp_path, '[global.content]\nread_frontmatter_dialects = ["ini"]\n')
        with pytest.raises(
            ConfigError, match=r"read_frontmatter_dialects: unknown dialects \['\*'\]"
        ):
            load(tmp_path, '[global.content]\nread_frontmatter_dialects = ["*", "yaml"]\n')
        with pytest.raises(ConfigError, match=r"read_frontmatter_dialects must not be empty"):
            load(tmp_path, "[global.content]\nread_frontmatter_dialects = []\n")
        with pytest.raises(ConfigError, match=r"frontmatter_dialect\.expected: '\*' is not one of"):
            load(tmp_path, '[global.content]\nfrontmatter_dialect = { expected = "*" }\n')
        # The default reads every dialect, strictest first, and expects YAML.
        assert effective_content(Config(), "a.md").read_frontmatter_dialects == [
            "json",
            "toml",
            "yaml",
        ]
        assert effective_content(Config(), "a.md").frontmatter_dialect == FrontmatterDialect(
            True, "yaml"
        )

    def test_a_composed_read_frontmatter_dialects_extends_and_warns_on_duplicates(self, tmp_path):
        # Extending an explicit global list works, and duplicates warn.
        config = load(
            tmp_path,
            '[global.content]\nread_frontmatter_dialects = ["yaml", "yaml"]\n'
            "frontmatter_dialect = false\n"
            '[per-file."docs/*.md".content]\nread_frontmatter_dialects = { add = ["toml"] }\n'
            'frontmatter_dialect = { expected = "yaml" }\n',
        )
        assert config.warnings == [
            "warning: [global.content].read_frontmatter_dialects: 'yaml' is listed more than once"
        ]
        assert effective_content(config, "docs/a.md").read_frontmatter_dialects == [
            "yaml",
            "yaml",
            "toml",
        ]
        assert own_options_while_off(config, "docs/a.md") == [
            OptionsWhileOff(
                "frontmatter_dialect",
                '[per-file."docs/*.md".content]',
                "[global.content]",
                "frontmatter_dialect = false",
            )
        ]

    def test_storage_conventions_are_the_rules_own_options(self, tmp_path):
        config = load(
            tmp_path,
            '[global.content]\nencoding_mismatch = { expected = "utf-8" }\n'
            'line_ending_mismatch = { enabled = false, expected = "lf" }\n',
        )
        content = effective_content(config, "a.md")
        assert content.encoding_mismatch == EncodingMismatch(True, "utf-8")
        assert content.line_ending_mismatch == LineEndingMismatch(False, "lf")
        # The old spellings are plain unknown keys: no key was released under them.
        for old in ("encoding", "line_ending"):
            with pytest.raises(ConfigError, match=rf"unknown keys \['{old}'\]"):
                load(tmp_path, f'[global.content]\n{old} = "lf"\n')

    def test_per_file_writes_onto_the_global_table_field_by_field(self, tmp_path):
        config = load(
            tmp_path,
            "[global.reference]\nurl_unreachable = { enabled = false, timeout_ms = 5000 }\n"
            '[per-file."docs/*.md".reference]\nurl_unreachable = { enabled = true }\n',
        )
        docs = effective_reference(config, "docs/a.md").url_unreachable
        other = effective_reference(config, "other.md").url_unreachable
        assert (docs, other) == (
            UrlUnreachable(True, 5000, ["head", "get"], True),
            UrlUnreachable(False, 5000, ["head", "get"], True),
        )

    def test_a_later_per_file_table_writes_on_the_earlier_one(self, tmp_path):
        config = load(
            tmp_path,
            '[per-file."docs/*.md".reference]\nurl_unreachable = { timeout_ms = 5000 }\n'
            '[per-file."docs/keep/*.md".reference]\nurl_unreachable = false\n',
        )
        assert effective_reference(config, "docs/keep/a.md").url_unreachable == UrlUnreachable(
            False, 5000, ["head", "get"], True
        )
        assert effective_reference(config, "docs/other.md").url_unreachable == UrlUnreachable(
            True, 5000, ["head", "get"], True
        )
        assert effective_reference(config, "a.md").url_unreachable == UrlUnreachable(
            True, 10000, ["head", "get"], True
        )

    @pytest.mark.parametrize("value", [3, '"forbid"', ["forbid"]])
    def test_a_rule_takes_a_state_or_a_table(self, tmp_path, value):
        # A rule with options: a value that is none of its three spellings.
        with pytest.raises(ConfigError, match="must be true, false, or a table of enabled"):
            load(tmp_path, f"[global.reference]\nurl_unreachable = {value}\n")
        # A rule without options takes a state alone.
        with pytest.raises(ConfigError, match=r"must be true or false, not "):
            load(tmp_path, f"[global.render]\nmath_invalid = {value}\n")

    def test_an_option_naming_nothing_is_rejected(self, tmp_path):
        with pytest.raises(
            ConfigError,
            match=r"unknown keys \['timeout'\] \(allowed: bare_urls, enabled, methods, timeout_ms\)",
        ):
            load(tmp_path, "[global.reference]\nurl_unreachable = { timeout = 5000 }\n")

    def test_the_state_must_be_a_boolean(self, tmp_path):
        with pytest.raises(ConfigError, match=r"url_unreachable\.enabled must be a boolean"):
            load(tmp_path, "[global.reference]\nurl_unreachable = { enabled = 1 }\n")

    def test_an_option_outside_its_allowed_values_is_rejected(self, tmp_path):
        with pytest.raises(ConfigError, match=r"'foo' is not one of \['cr', 'crlf', 'git', 'lf'\]"):
            load(tmp_path, '[global.content]\nline_ending_mismatch = { expected = "foo" }\n')
        with pytest.raises(
            ConfigError, match=r"line_ending_mismatch\.expected: 'foo' is not one of"
        ):
            load(
                tmp_path,
                '[per-file."x.md".content]\nline_ending_mismatch = { expected = "foo" }\n',
            )

    def test_option_errors_name_the_key_and_the_option(self, tmp_path):
        # An option's errors read like a plain key's, under the rule's key.
        with pytest.raises(ConfigError, match=r"url_unreachable\.timeout_ms must be an integer"):
            load(tmp_path, '[global.reference]\nurl_unreachable = { timeout_ms = "5" }\n')
        with pytest.raises(ConfigError, match=r"url_unreachable\.methods must not be empty"):
            load(tmp_path, "[global.reference]\nurl_unreachable = { methods = [] }\n")
        with pytest.raises(
            ConfigError, match=r"url_unreachable\.methods: unknown methods \['post'\]"
        ):
            load(tmp_path, "[global.reference]\nurl_unreachable = { methods = ['post'] }\n")
        with pytest.raises(ConfigError, match=r"image_alt_short\.min_length must be >= 0"):
            load(tmp_path, "[global.content]\nimage_alt_short = { min_length = -1 }\n")
        with pytest.raises(ConfigError, match=r"\[per-file\.\"x\.md\"\.content\]\.image_alt_short"):
            load(tmp_path, '[per-file."x.md".content]\nimage_alt_short = { min_length = -1 }\n')


class TestDollarMath:
    """``dollar_math`` is a setting no rule owns: the inline ``$`` pairing
    grammar, for every rule."""

    def test_the_grammar_keys_round_trip(self, tmp_path):
        config = load(
            tmp_path,
            "[global.render]\ndollar_math = { allow_space = true, allow_digits = true, "
            'inline_double_dollar = "single" }\n',
        )
        assert config.render == {
            "dollar_math": {
                "allow_space": True,
                "allow_digits": True,
                "inline_double_dollar": "single",
            }
        }
        assert effective_render(config, "a.md").dollar_math == DollarMath(
            allow_space=True, allow_digits=True, double_display=False
        )

    def test_inline_double_dollar_defaults_to_display(self, tmp_path):
        # No render section at all: $$x$$ is one display span, not a
        # literal-dollar sandwich around single-dollar math.
        assert load(tmp_path, "").render == {}
        assert effective_render(Config(), "a.md").dollar_math == DollarMath(double_display=True)

    def test_a_key_left_out_keeps_its_default(self, tmp_path):
        config = load(tmp_path, "[global.render]\ndollar_math = { allow_digits = false }\n")
        assert effective_render(config, "a.md").dollar_math == DollarMath(allow_digits=False)

    def test_pre_rename_spelling_is_a_plain_unknown_key(self, tmp_path):
        # No key was ever released, so no spelling gets a rename hint: the
        # old name is rejected as unknown like any typo, globally and per-file.
        for where in ("global", 'per-file."docs/*.md"'):
            with pytest.raises(ConfigError, match=r"unknown keys \['math_double_dollar'\]"):
                load(tmp_path, f'[{where}.render]\nmath_double_dollar = "single"\n')

    def test_inline_double_dollar_rejects_unknown_mode(self, tmp_path):
        with pytest.raises(
            ConfigError, match=r"dollar_math\.inline_double_dollar: 'both' is not one of"
        ):
            load(tmp_path, '[global.render]\ndollar_math = { inline_double_dollar = "both" }\n')

    def test_the_keys_must_be_of_their_kind(self, tmp_path):
        with pytest.raises(ConfigError, match=r"dollar_math\.allow_space must be a boolean"):
            load(tmp_path, "[global.render]\ndollar_math = { allow_space = 1 }\n")
        with pytest.raises(ConfigError, match=r"dollar_math: must be a table, not a boolean"):
            load(tmp_path, "[global.render]\ndollar_math = true\n")
        with pytest.raises(ConfigError, match=r"dollar_math: unknown keys \['space'\] \(allowed: "):
            load(tmp_path, "[global.render]\ndollar_math = { space = true }\n")

    def test_grammar_keys_per_file(self, tmp_path):
        config = load(
            tmp_path,
            '[per-file."docs/*.md".render]\ndollar_math = { inline_double_dollar = "single", '
            "allow_digits = true }\n",
        )
        effective = effective_render(config, "docs/a.md").dollar_math
        other = effective_render(config, "other.md").dollar_math
        assert effective == DollarMath(allow_digits=True, double_display=False)
        assert other == DollarMath()


class TestContentSection:
    def test_every_content_rule_defaults_on_but_paragraph_multiline(self, tmp_path):
        content = effective_content(Config(), "a.md")
        states = {
            rule_id: getattr(content, key_of(rule_id).name)
            for rule_id in schema.OWN_RULES_BY_LAYER["content"]
        }
        off = [rule_id for rule_id, state in states.items() if state is False]
        assert off == ["content.paragraph-multiline"]
        assert all(state is not None for state in states.values())

    def test_paragraph_multiline_global_and_per_file(self, tmp_path):
        config = load(
            tmp_path,
            "[global.content]\nparagraph_multiline = true\n"
            '[per-file."legacy/*.md".content]\nparagraph_multiline = false\n',
        )
        assert config.content == {"paragraph_multiline": {"enabled": True}}
        assert effective_content(config, "docs/a.md").paragraph_multiline is True
        assert effective_content(config, "legacy/a.md").paragraph_multiline is False

    def test_a_rule_state_must_be_a_boolean(self, tmp_path):
        with pytest.raises(
            ConfigError, match=r"paragraph_multiline: must be true or false, not a string"
        ):
            load(tmp_path, '[global.content]\nparagraph_multiline = "yes"\n')
        with pytest.raises(
            ConfigError, match=r"directive_misplaced: must be true or false, not an integer"
        ):
            load(tmp_path, "[global.content]\ndirective_misplaced = 1\n")

    def test_forbidden_word_takes_its_ban_under_its_key(self, tmp_path):
        config = load(tmp_path, '[global.content]\nforbidden_word = { ban = ["TODO"] }\n')
        assert config.content == {"forbidden_word": {"ban": [ForbiddenWordGroup(words=("TODO",))]}}
        assert effective_content(config, "a.md").forbidden_word == ForbiddenWord(
            True, [ForbiddenWordGroup(words=("TODO",))]
        )
        # The rule off: the ban stays what it is and nothing is reported.
        config = load(tmp_path, "[global.content]\nforbidden_word = false\n")
        assert effective_content(config, "a.md").forbidden_word == ForbiddenWord(False, [])

    def test_image_alt_short_takes_its_length_under_its_key(self, tmp_path):
        config = load(tmp_path, "[global.content]\nimage_alt_short = { min_length = 4 }\n")
        assert effective_content(config, "a.md").image_alt_short == ImageAltShort(True, 4)

    def test_frontmatter_missing_key_takes_its_keys_under_its_key(self, tmp_path):
        config = load(
            tmp_path, '[global.content]\nfrontmatter_missing_key = { required = ["title"] }\n'
        )
        assert effective_content(config, "a.md").frontmatter_missing_key == FrontmatterMissingKey(
            True, ["title"]
        )

    def test_required_title_takes_its_headings_under_its_key(self, tmp_path):
        config = load(
            tmp_path,
            '[global.content]\nrequired_title = { headings = [{ title = "Usage", level = 2 }] }\n',
        )
        assert effective_content(config, "a.md").required_title == RequiredTitleRule(
            True, [RequiredTitle("Usage", 2)]
        )
        config = load(
            tmp_path,
            '[[global.content.required_title.headings]]\ntitle = "Usage"\nlevel = 2\n'
            'parent = "Guide"\n',
        )
        assert effective_content(config, "a.md").required_title == RequiredTitleRule(
            True, [RequiredTitle("Usage", 2, "Guide")]
        )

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
        config = load(
            tmp_path, f'[global.content]\nencoding_mismatch = {{ expected = "{written}" }}\n'
        )
        assert effective_content(config, "a.md").encoding_mismatch == EncodingMismatch(
            True, canonical
        )

    @pytest.mark.parametrize("value", ["lf", "crlf", "cr", "git"])
    def test_every_line_ending_is_a_valid_convention(self, tmp_path, value):
        config = load(
            tmp_path, f'[global.content]\nline_ending_mismatch = {{ expected = "{value}" }}\n'
        )
        assert effective_content(config, "a.md").line_ending_mismatch == LineEndingMismatch(
            True, value
        )

    def test_no_spelling_accepts_any_storage(self, tmp_path):
        # A project with no storage convention switches the rule off; `"*"`
        # names neither an encoding nor a line ending.
        with pytest.raises(ConfigError, match=r"'\*' is not a text encoding"):
            load(tmp_path, '[global.content]\nencoding_mismatch = { expected = "*" }\n')
        with pytest.raises(ConfigError, match=r"'\*' is not one of \['cr', 'crlf', 'git', 'lf'\]"):
            load(tmp_path, '[global.content]\nline_ending_mismatch = { expected = "*" }\n')

    def test_an_off_rule_checks_and_converts_no_storage(self, tmp_path):
        config = load(tmp_path, "[global.content]\nencoding_mismatch = false\n")
        assert effective_content(config, "a.md").encoding_mismatch == EncodingMismatch(
            False, "utf-8"
        )

    def test_storage_conventions_round_trip_and_scope_per_file(self, tmp_path):
        config = load(
            tmp_path,
            '[global.content]\nencoding_mismatch = { expected = "utf-8" }\n'
            'line_ending_mismatch = { expected = "lf" }\n'
            '[per-file."legacy/*.md".content.line_ending_mismatch]\nexpected = "crlf"\n',
        )
        legacy = effective_content(config, "legacy/a.md")
        assert (legacy.encoding_mismatch, legacy.line_ending_mismatch) == (
            EncodingMismatch(True, "utf-8"),
            LineEndingMismatch(True, "crlf"),
        )
        assert effective_content(config, "other.md").line_ending_mismatch == LineEndingMismatch(
            True, "lf"
        )

    def test_read_encodings_round_trip_canonicalized_and_per_file(self, tmp_path):
        config = load(
            tmp_path,
            '[global.content]\nread_encodings = ["utf-8", "GBK"]\n'
            '[per-file."legacy/*.md".content]\nread_encodings = ["gbk"]\n',
        )
        assert config.content == {"read_encodings": ["utf-8", "gbk"]}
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


class TestValidValues:
    def test_full_config_round_trips(self, tmp_path):
        config = load(
            tmp_path,
            """
[global.render]
math_invalid = false
mermaid_invalid = false
latex_delimiters_syntax = "math"
dollar_math = { allow_space = true }

[global.reference]
url_unreachable = { timeout_ms = 5000, methods = ["get"] }

[runtime]
auto_download = false
npm_registry = "https://registry.npmmirror.com"
proxy = "http://127.0.0.1:8080"

[global.files]
exclude = ["inbox"]

[global.content]
forbidden_word = { ban = ["TODO", "FIXME"] }
image_alt_short = { min_length = 4 }
frontmatter_dialect = { expected = "toml" }
frontmatter_missing_key = { required = ["title"] }
required_title = { headings = [{ title = "Usage", level = 2, parent = "Guide" }, { title = "License" }] }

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
required_title = { headings = [{ title = "Usage", level = 2 }] }
forbidden_word = { ban = ["WIP"] }
[per-file."inbox/*.md".render]
math_invalid = false
[per-file."CHANGELOG.md".reference]
url_unreachable = false
""",
        )
        assert config.render == {
            "math_invalid": {"enabled": False},
            "mermaid_invalid": {"enabled": False},
            "latex_delimiters_syntax": "math",
            "dollar_math": {"allow_space": True},
        }
        assert config.reference == {"url_unreachable": {"timeout_ms": 5000, "methods": ["get"]}}
        assert config.markdownlint.config["extends"].endswith("rules.jsonc")
        assert config.markdownlint.custom_rules == [
            (tmp_path / "rules" / "own.mjs").resolve().as_posix()
        ]
        assert config.markdownlint.module_paths == []
        assert config.runtime.npm_registry == "https://registry.npmmirror.com"
        assert config.files.exclude == ["inbox"]
        assert config.lint == {
            "select": ["all"],
            "ignore": ["MD013", "content.forbidden-word"],
            "severity": {"reference.anchor-missing": "error"},
        }
        assert config.per_file == {
            "docs/legacy/*.md": PerFileRules(lint={"ignore": ["MD013", "content.forbidden-word"]}),
            "CHANGELOG.md": PerFileRules(
                markdownlint=MarkdownlintOverrides(config={"MD013": {"line_length": 120}}),
                reference={"url_unreachable": {"enabled": False}},
            ),
            "docs/guides/*.md": PerFileRules(
                content={
                    "required_title": {"headings": [RequiredTitle("Usage", 2)]},
                    "forbidden_word": {"ban": [ForbiddenWordGroup(words=("WIP",))]},
                }
            ),
            "inbox/*.md": PerFileRules(render={"math_invalid": {"enabled": False}}),
        }
        guides = effective_content(config, "docs/guides/a.md")
        assert guides.forbidden_word == ForbiddenWord(True, [ForbiddenWordGroup(words=("WIP",))])
        assert guides.image_alt_short == ImageAltShort(True, 4)
        assert guides.frontmatter_dialect == FrontmatterDialect(True, "toml")


class TestLintSelection:
    def test_select_narrows_and_default_is_all(self, tmp_path):
        config = load(tmp_path, '[global.lint]\nselect = ["content", "render.fence-unclosed"]\n')
        assert config.lint == {"select": ["content", "render.fence-unclosed"]}
        assert effective_lint(load(tmp_path, ""), "a.md") == EffectiveLint(["all"], [], {})

    def test_ignore_without_select_keeps_all(self, tmp_path):
        config = load(tmp_path, '[global.lint]\nignore = ["markdownlint"]\n')
        assert effective_lint(config, "a.md") == EffectiveLint(["all"], ["markdownlint"], {})

    def test_severity_relevels_without_off(self, tmp_path):
        config = load(tmp_path, '[global.lint.severity]\n"markdownlint.MD013" = "info"\n')
        assert config.lint == {"severity": {"markdownlint.MD013": "info"}}

    def test_a_severity_key_is_a_rule_pattern_expanded_to_rule_ids(self, tmp_path):
        # `all`, a layer, a bare own name, and a bare markdownlint name are
        # read as the rule ids a finding carries; the keys are read in the
        # order written, a later one winning for a rule two of them name.
        config = load(
            tmp_path,
            '[global.lint.severity]\nall = "warn"\n"markdownlint.MD013" = "error"\n'
            'content = "info"\n"anchor-missing" = "error"\n',
        )
        levels = config.lint["severity"]
        assert len(levels) == len(schema.OWN_RULES) + len(schema.MARKDOWNLINT_RULES)
        assert levels["markdownlint.MD013"] == "error"
        assert levels["markdownlint.MD047"] == "warn"
        assert levels["content.forbidden-word"] == "info"
        assert levels["reference.anchor-missing"] == "error"
        assert levels["reference.link-missing"] == "warn"
        findings = [
            make(rule, Severity.WARN) for rule in ("markdownlint.MD013", "markdownlint.MD047")
        ]
        assert [(f.rule, f.severity) for f in apply_lint_handling(findings, config)] == [
            ("markdownlint.MD013", Severity.ERROR),
            ("markdownlint.MD047", Severity.WARN),
        ]

    def test_a_per_file_severity_key_is_a_rule_pattern_too(self, tmp_path):
        config = load(
            tmp_path,
            '[global.lint.severity]\n"markdownlint.MD040" = "error"\n'
            '[per-file."x.md".lint.severity]\n"MD040" = "info"\n',
        )
        findings = [make("markdownlint.MD040", file=name) for name in ("x.md", "other.md")]
        assert [(f.file, f.severity) for f in apply_lint_handling(findings, config)] == [
            ("other.md", Severity.ERROR),
            ("x.md", Severity.INFO),
        ]

    def test_a_layer_is_named_with_or_without_its_trailing_dot(self, tmp_path):
        for pattern, rule in (
            ("content.", "content.forbidden-word"),
            ("markdownlint.", "markdownlint.MD047"),
        ):
            config = load(tmp_path, f'[global.lint]\nignore = ["{pattern}"]\n')
            assert apply_lint_handling([make(rule)], config) == []
        config = load(tmp_path, '[global.lint.severity]\n"content." = "error"\n')
        assert config.lint["severity"]["content.forbidden-word"] == "error"

    def test_a_custom_rule_is_releveled_by_its_own_id(self, tmp_path):
        # A custom rule's names are known once the rules load; a key that may
        # be theirs is kept as the id its findings will carry.
        config = load(
            tmp_path,
            '[global.markdownlint]\ncustomRules = ["./rules.mjs"]\n'
            '[global.lint.severity]\n"no-banana" = "error"\n"markdownlint.banana" = "info"\n',
        )
        assert config.lint["severity"] == {
            "markdownlint.no-banana": "error",
            "markdownlint.banana": "info",
        }

    def test_a_per_file_list_replaces_and_the_extend_form_adds(self, tmp_path):
        # A per-file list written plain replaces the global one for the
        # matching files; { add = […] } extends it — the rule of every list
        # key, here for select and ignore.
        config = load(
            tmp_path,
            '[global.lint]\nselect = ["content"]\nignore = ["MD013"]\n'
            '[per-file."docs/*.md".lint]\nignore = { add = ["MD024"] }\n'
            '[per-file."docs/legacy/*.md".lint]\nselect = ["render"]\n',
        )
        assert config.per_file["docs/*.md"].lint == {"ignore": {"add": ["MD024"]}}
        assert effective_lint(config, "a.md") == EffectiveLint(["content"], ["MD013"], {})
        docs = effective_lint(config, "docs/a.md")
        assert (docs.select, docs.ignore) == (["content"], ["MD013", "MD024"])
        legacy = effective_lint(config, "docs/legacy/a.md")
        assert (legacy.select, legacy.ignore) == (["render"], ["MD013", "MD024"])
        assert effective_lint(config, "other.md").ignore == ["MD013"]

    def test_the_extend_form_extends_the_default_under_global_too(self, tmp_path):
        # The table's defaults are the earliest writer: a global { add = […] }
        # extends them.
        config = load(tmp_path, '[global.lint]\nignore = { add = ["MD013"] }\n')
        assert effective_lint(config, "a.md").ignore == ["MD013"]

    def test_a_select_composed_to_all_and_more_stops_the_run(self, tmp_path):
        # `all` stands alone in whatever list the writers compose: the global
        # table selecting all and a per-file table adding to it is an error
        # for the files that match both, naming the writers.
        config = load(
            tmp_path,
            '[global.lint]\nselect = ["all"]\n'
            '[per-file."docs/*.md".lint]\nselect = { add = ["MD013"] }\n',
        )
        assert effective_lint(config, "a.md").select == ["all"]
        with pytest.raises(ConfigError, match=r"select cannot combine \"all\"") as excinfo:
            effective_lint(config, "docs/a.md")
        message = str(excinfo.value)
        assert '[global.lint], [per-file."docs/*.md".lint] write it' in message
        assert "a list written plain replaces the earlier one, { add = […] } extends it" in message

    def test_the_extend_form_is_read_like_the_plain_list(self, tmp_path):
        config = load(tmp_path, '[global.lint]\nignore = { add = ["MD013", "MD024"] }\n')
        assert config.lint == {"ignore": {"add": ["MD013", "MD024"]}}
        with pytest.raises(ConfigError, match="ignore patterns must be non-empty strings"):
            load(tmp_path, '[global.lint]\nignore = { add = [""] }\n')
        with pytest.raises(ConfigError, match="ignore must be a list of strings"):
            load(tmp_path, '[global.lint]\nignore = { add = "MD013" }\n')
        with pytest.raises(ConfigError, match="ignore must be a list of strings"):
            load(tmp_path, '[global.lint]\nignore = { add = ["MD013"], other = 1 }\n')
        with pytest.raises(ConfigError, match=r"cannot be combined"):
            load(tmp_path, '[global.lint]\nselect = { add = ["all", "content"] }\n')

    def test_a_rule_table_takes_no_extend_form(self, tmp_path):
        # The extend form is a list's: a rule's table names enabled and its
        # options, and `add` is none of them.
        with pytest.raises(ConfigError, match=r"url_unreachable: unknown keys \['add'\]"):
            load(tmp_path, "[global.reference]\nurl_unreachable = { add = [1] }\n")

    def test_a_rule_options_list_takes_the_extend_form(self, tmp_path):
        # A rule's option whose value is a list is a list key like any other:
        # under [per-file] the extend form appends to what the earlier tables
        # left — the global ban stays, the added words and groups follow it —
        # while the plain list replaces it; an option that is no list takes
        # no extend form.
        config = load(
            tmp_path,
            '[global.content]\nforbidden_word = { ban = ["TODO"] }\n'
            '[per-file."docs/*.md".content]\n'
            "forbidden_word = { ban = { add = [\"XXX\", { re = ['FIXME-\\d+'] }] } }\n"
            '[per-file."legacy/*.md".content]\nforbidden_word = { ban = ["WIP"] }\n',
        )
        assert config.per_file["docs/*.md"].content == {
            "forbidden_word": {
                "ban": {
                    "add": [
                        ForbiddenWordGroup(words=("XXX",)),
                        ForbiddenWordGroup(patterns=("FIXME-\\d+",)),
                    ]
                }
            }
        }
        docs = effective_content(config, "docs/a.md").forbidden_word.ban
        assert [(group.words, group.patterns) for group in docs] == [
            (("TODO",), ()),
            (("XXX",), ()),
            ((), ("FIXME-\\d+",)),
        ]
        legacy = effective_content(config, "legacy/a.md").forbidden_word.ban
        assert [group.words for group in legacy] == [("WIP",)]
        assert [group.words for group in effective_content(config, "a.md").forbidden_word.ban] == [
            ("TODO",)
        ]
        with pytest.raises(ConfigError, match=r"image_alt_short\.min_length must be an integer"):
            load(tmp_path, "[global.content]\nimage_alt_short = { min_length = { add = [1] } }\n")

    def test_removed_enabled_is_a_plain_unknown_key(self, tmp_path):
        # The key duplicated ignore = ["markdownlint"] and turned only markdownlint
        # off under a section that handles every rule; no key was ever released,
        # so the old name is rejected as unknown, globally and per file.
        with pytest.raises(ConfigError, match=r"unknown keys \['enabled'\]"):
            load(tmp_path, "[global.lint]\nenabled = false\n")
        with pytest.raises(ConfigError, match=r"unknown keys \['enabled'\]"):
            load(tmp_path, '[per-file."x.md".lint]\nenabled = false\n')

    def test_old_markdownlint_spellings_are_plain_unknown_keys(self, tmp_path):
        with pytest.raises(ConfigError, match=r"\[global\.lint\]: unknown keys \['markdownlint'\]"):
            load(tmp_path, "[global.lint.markdownlint]\nMD013 = false\n")
        for where in ("global.markdownlint", 'per-file."x.md".markdownlint'):
            with pytest.raises(ConfigError, match="reserved by md-check") as excinfo:
                load(tmp_path, f"[{where}.config]\nMD013 = false\n")
            assert "rule settings sit directly in the markdownlint table" in str(excinfo.value)


class TestExampleFile:
    def test_shipped_example_loads_and_covers_every_area(self):
        config = load_config(EXAMPLE)
        assert config.runtime.auto_download is True
        assert config.files.exclude == ["inbox", "drafts/*.md"]
        render = effective_render(config, "docs/generated/a.md")
        assert (render.math_invalid, render.mermaid_invalid) == (False, False)
        assert render.latex_delimiters is True
        assert render.latex_delimiters_syntax == "plain"
        assert effective_render(config, "a.md").math_invalid is True
        assert effective_reference(config, "CHANGELOG.md").url_unreachable.enabled is False
        assert effective_reference(config, "a.md").url_unreachable == UrlUnreachable(
            True, 10000, ["head", "get"], True
        )
        assert effective_reference(config, "docs/links/a.md").url_unreachable == UrlUnreachable(
            True, 30000, ["get"], True
        )
        content = effective_content(config, "a.md")
        assert content.forbidden_word == ForbiddenWord(
            True,
            [
                ForbiddenWordGroup(words=("TODO",)),
                ForbiddenWordGroup(patterns=("WIP-\\d+",)),
                ForbiddenWordGroup(words=("FIXME", "HACK"), title="Release notes"),
                ForbiddenWordGroup(words=("XXX",), message="placeholder XXX must be resolved"),
                ForbiddenWordGroup(languages=(LanguageEntry(("EN", "LA", "ZH"), True),)),
                ForbiddenWordGroup(languages=(LanguageEntry(("EN",), False),), title="Glossary"),
            ],
        )
        assert content.required_title == RequiredTitleRule(True, [RequiredTitle("Usage", 2)])
        assert content.frontmatter_dialect == FrontmatterDialect(True, "yaml")
        assert content.read_frontmatter_dialects == ["json", "toml", "yaml"]
        assert content.frontmatter_missing_key == FrontmatterMissingKey(True, ["title"])
        assert content.image_alt_short == ImageAltShort(True, 0)
        assert (content.encoding_mismatch.expected, content.line_ending_mismatch.expected) == (
            "utf-8",
            "lf",
        )
        assert content.read_encodings == ["utf-8"]
        legacy = effective_content(config, "docs/legacy/a.md")
        assert legacy.forbidden_word == ForbiddenWord(True, [ForbiddenWordGroup(words=("XXX",))])
        assert legacy.encoding_mismatch == EncodingMismatch(True, "utf-8")
        assert config.lint == {
            "select": ["all"],
            "ignore": ["MD024"],
            "severity": {"reference.anchor-missing": "error"},
        }
        assert config.markdownlint.config == {
            "MD013": {"line_length": 100},
            "default": True,
            "extends": [],
        }
        assert (config.markdownlint.custom_rules, config.markdownlint.module_paths) == ([], [])
        assert config.per_file["docs/legacy/*.md"].lint == {
            "ignore": {"add": ["MD013", "content.forbidden-word"]}
        }
        manual = config.per_file["docs/manual/*.md"].markdownlint.config
        # The per-file `extends` entry is shown commented out: the file it
        # names is not shipped, and a copied example must load.
        assert manual == {"MD013": {"line_length": 120}}
        for area in ("lint", "markdownlint", "content", "render", "reference"):
            assert any(getattr(entry, area) is not None for entry in config.per_file.values())


class TestInvalidValues:
    @pytest.mark.parametrize(
        ("toml_text", "fragment"),
        [
            ("[global.render]\nmath_invalid = 3\n", "must be true or false, not an integer"),
            ('[global.render]\nmath_invalid = "katex"\n', "must be true or false, not a string"),
            ("[global.reference]\nurl_unreachable = 3\n", "must be true, false, or a table"),
            ("[nosuch]\nx = 1\n", "unknown config sections"),
            ("[severity]\nx = 1\n", "unknown config sections"),
            ("[global.nosuch]\nx = 1\n", "[global]: unknown sections"),
            ("[global.reference.url_unreachable]\nmethods = []\n", "must not be empty"),
            ('[global.reference.url_unreachable]\nmethods = ["post"]\n', "unknown methods"),
            ('[global.content.required_title]\nheadings = "Usage"\n', "array of tables"),
            ("[[global.content.required_title.headings]]\nlevel = 2\n", "title"),
            (
                '[[global.content.required_title.headings]]\ntitle = "Usage"\nlevel = 7\n',
                "1-6",
            ),
            (
                '[[global.content.required_title.headings]]\ntitle = "Usage"\nlevl = 2\n',
                "unknown keys",
            ),
            ('[global.content]\nforbiden_word = { ban = ["x"] }\n', "unknown keys"),
            ('[global.content]\nforbidden_word = { ban = [""] }\n', "must not be empty"),
            ("[global.content]\nforbidden_word = { ban = 3 }\n", "list of words"),
            ("[global.content]\nforbidden_word = { ban = [3] }\n", "must be a word or a table"),
            (
                '[global.content]\nforbidden_word = { ban = [{ title = "Notes" }] }\n',
                "at least one of words, re, or languages",
            ),
            (
                "[global.content]\nforbidden_word = { ban = [{ words = [] }] }\n",
                "must not be empty",
            ),
            ("[global.content]\nforbidden_word = { ban = [{ re = [] }] }\n", "must not be empty"),
            ("[global.content]\nforbidden_word = { ban = [{ re = 3 }] }\n", "list of strings"),
            ("[global.content]\nforbidden_word = { ban = [{ re = [3] }] }\n", "list of strings"),
            ('[global.content]\nforbidden_word = { ban = [{ re = [""] }] }\n', "must not be empty"),
            (
                '[global.content]\nforbidden_word = { ban = [{ re = ["a("] }] }\n',
                "invalid regular expression",
            ),
            (
                '[global.content]\nforbidden_word = { ban = [{ words = ["a"], re = ["b"] }, '
                '{ title = "T" }] }\n',
                "at least one of words, re, or languages",
            ),
            (
                '[global.content]\nforbidden_word = { ban = [{ words = "a" }] }\n',
                "list of strings",
            ),
            (
                '[global.content]\nforbidden_word = { ban = [{ words = ["a"], titel = "T" }] }\n',
                "unknown keys",
            ),
            (
                '[global.content]\nforbidden_word = { ban = [{ words = ["a"], title = "" }] }\n',
                "non-empty string",
            ),
            (
                '[global.content]\nforbidden_word = { ban = [{ words = ["a"], message = "" }] }\n',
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
                "is not a rule pattern (a rule id <layer>.<name>, a rule's bare name",
            ),
            ('[global.lint]\nselect = ["lint.MD013"]\n', "unknown layer 'lint'"),
            ('[format]\nnot_format = ["lint"]\n', "'lint' is not a rule pattern"),
            ('[per-file."x.md".lint]\nignore = ["lint"]\n', "'lint' is not a rule pattern"),
            ('[global.lint.severity]\n"lint.MD013" = "error"\n', "unknown layer 'lint'"),
            (
                '[global.lint.severity]\n"markdownlint.nosuchtag" = "error"\n',
                "names no markdownlint",
            ),
            ('[per-file."x.md"]\nignore = ["MD013"]\n', "unknown keys"),
            ('[per-file."x.md".lint]\nignore = "MD013"\n', "list of strings"),
            ('[per-file."x.md".lint]\nignor = ["MD013"]\n', "unknown keys"),
            (
                '[per-file."x.md"]\nmarkdownlint = "MD040"\n',
                '[per-file."x.md"].markdownlint must be a table',
            ),
            ('[per-file."x.md".markdownlint]\nMD013 = 1979-05-27\n', "representable in JSON"),
            (
                '[per-file."x.md".markdownlint]\ncustomRules = ["./rule.mjs"]\n',
                "loads code for the whole run",
            ),
            ('[global.markdownlint]\ncustomRules = "./rule.mjs"\n', "must be a list"),
            ('[global.markdownlint]\nmodulePaths = "node_modules"\n', "must be a list"),
            ("[global.markdownlint.config]\nMD013 = false\n", "reserved by md-check"),
            ('[per-file."x.md".content]\nforbidden = { ban = ["x"] }\n', "unknown keys"),
            (
                '[global.content]\nencoding_mismatch = { expected = "utf-8-sig" }\n',
                "carries its byte-order mark inside",
            ),
            (
                '[global.content]\nencoding_mismatch = { expected = "utf-16" }\n',
                "carries its byte-order mark inside",
            ),
            (
                '[global.content]\nencoding_mismatch = { expected = "utf-32" }\n',
                "carries its byte-order mark inside",
            ),
            (
                '[global.content]\nencoding_mismatch = { expected = "gbk-bom" }\n',
                "take a -bom suffix",
            ),
            (
                '[global.content]\nencoding_mismatch = { expected = "base64" }\n',
                "not a text encoding Python knows",
            ),
            (
                '[global.content]\nencoding_mismatch = { expected = "utf-8-bomm" }\n',
                "not a text encoding Python knows",
            ),
            (
                "[global.content]\nencoding_mismatch = 3\n",
                "must be true, false, or a table of enabled and the rule's options, not an integer",
            ),
            ("[global.content]\nencoding_mismatch = { expected = 3 }\n", "must be a string"),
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
            (
                '[global.content]\nline_ending_mismatch = { expected = "LF" }\n',
                "is not one of",
            ),
            (
                '[global.content]\nline_ending_mismatch = { expected = "newline" }\n',
                "is not one of",
            ),
            ('[global.content]\nline_ending_mismatch = "lf"\n', "must be true, false, or a table"),
            (
                "[global.content]\nline_ending_mismatch = { expected = true }\n",
                "must be a string",
            ),
            (
                '[per-file."x.md".content]\nline_ending_mismatch = { expected = "lf\\n" }\n',
                "is not one of",
            ),
            ('[per-file."x.md".render]\nmath_invalid = "off"\n', "must be true or false"),
            (
                '[per-file."x.md".reference]\nurl_unreachable = "off"\n',
                "must be true, false, or a table",
            ),
            ('[per-file."x.md".nosuch]\nx = 1\n', "unknown keys"),
            ('[runtime]\nauto_download = "yes"\n', "boolean"),
            ('[runtime]\nregistry = "x"\n', "unknown keys"),
        ],
    )
    def test_invalid_config_raises(self, tmp_path, toml_text, fragment):
        with pytest.raises(ConfigError) as excinfo:
            load(tmp_path, toml_text)
        assert fragment in str(excinfo.value), str(excinfo.value)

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
            load(tmp_path, '[global.content]\nforbiden_word = { ban = ["x"] }\n')
        message = str(excinfo.value)
        allowed = ", ".join(sorted(key.name for key in schema.SECTIONS["content"].keys))
        assert f"[global.content]: unknown keys ['forbiden_word'] (allowed: {allowed})" in message

    @pytest.mark.parametrize(
        ("toml_text", "fragment"),
        [
            (
                '[global.lint]\nSelect = ["all"]\n',
                "unknown keys ['Select'] (allowed: ignore, select, severity) — did you mean select?",
            ),
            (
                '[global.lint]\nSelect = ["all"]\nignroe = []\n',
                "unknown keys ['Select', 'ignroe'] (allowed: ignore, select, severity) "
                "— 'Select': did you mean select? — 'ignroe': did you mean ignore?",
            ),
            (
                '[global.content]\nfrontmatter_dialect = { expcted = "yaml" }\n',
                "frontmatter_dialect: unknown keys ['expcted'] (allowed: enabled, expected) "
                "— did you mean expected?",
            ),
            (
                "[globl.lint]\nignore = []\n",
                "unknown config sections ['globl'] (allowed: format, global, per-file, runtime) "
                "— did you mean global?",
            ),
            (
                "[global.refernce]\nlink_missing = false\n",
                "[global]: unknown sections ['refernce'] "
                "(allowed: content, files, lint, markdownlint, reference, render) "
                "— did you mean reference?",
            ),
            (
                '[global.render]\nlatex_delimiters_syntax = "Math"\n',
                "latex_delimiters_syntax: 'Math' is not one of ['math', 'plain'] — did you mean math?",
            ),
            (
                '[global.content]\nread_frontmatter_dialects = ["YAML"]\n',
                "unknown dialects ['YAML'] (allowed: json, toml, yaml) — did you mean yaml?",
            ),
            (
                '[global.lint.severity]\n"MD013" = "eror"\n',
                "severity.MD013: 'eror' is not one of ['error', 'info', 'warn'] — did you mean error?",
            ),
            (
                '[global.reference]\nurl_unreachable = { methods = ["hed"] }\n',
                "unknown methods ['hed'] (allowed: get, head) — did you mean head?",
            ),
            (
                '[per-file."x.md".lint]\nignore = ["Contnt.anchor-missing"]\n',
                "names unknown layer 'Contnt' (layers: render, reference, markdownlint, content) "
                "— did you mean content?",
            ),
            (
                '[global.lint]\nignore = ["line-lenght"]\n',
                "is not a rule pattern (a rule id <layer>.<name>, "
                "a rule's bare name such as forbidden-word or MD013, a markdownlint alias such as "
                "line-length, a markdownlint tag such as whitespace, a layer — render, reference, "
                "markdownlint, content — or all) — did you mean line-length?",
            ),
        ],
    )
    def test_an_unknown_name_names_the_nearest_allowed_one(self, tmp_path, toml_text, fragment):
        # The nearest allowed name is found by edit distance on case-folded
        # spellings — a case variant is the nearest there is, a transposed
        # pair of letters one edit — never from a hand-kept table.
        with pytest.raises(ConfigError) as excinfo:
            load(tmp_path, toml_text)
        assert fragment in str(excinfo.value)

    def test_a_retired_layer_pattern_is_dead_no_longer(self, tmp_path):
        # Before the layer was named markdownlint, ignore = ["lint"] matched
        # nothing and silenced nothing; now it is a configuration error.
        with pytest.raises(ConfigError, match=r"'lint' is not a rule pattern"):
            load(tmp_path, '[global.lint]\nignore = ["lint"]\n')
        assert load(tmp_path, '[global.lint]\nignore = ["markdownlint"]\n').lint == {
            "ignore": ["markdownlint"]
        }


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
                "[per-file.\"x.md\".lint].severity: 'reference.nope' names no reference rule",
            ),
            (
                '[global.lint.severity]\n"content.forbbidden-word" = "error"\n',
                "names no content rule — did you mean forbidden-word?",
            ),
            (
                '[global.lint]\nselect = ["markdownlint.MD01"]\n',
                "'markdownlint.MD01' names no markdownlint rule, alias, or tag — did you mean",
            ),
            (
                '[global.lint]\nignore = ["MD0144"]\n',
                "'MD0144' names no markdownlint rule, alias, or tag — did you mean MD014 or MD044?",
            ),
            ('[global.lint]\nignore = ["MD999"]\n', "ignore: 'MD999' names no markdownlint rule"),
            (
                '[global.lint]\nignore = ["markdownlint.md013"]\n',
                "names no markdownlint rule as its findings carry it — did you mean markdownlint.MD013?",
            ),
            (
                '[global.lint]\nignore = ["markdownlint.Line-Length"]\n',
                "names no markdownlint alias as spelled — did you mean markdownlint.line-length?",
            ),
            (
                '[global.lint.severity]\n"Line-Length" = "warn"\n',
                "'Line-Length' is not a rule pattern (a rule id <layer>.<name>, "
                "a rule's bare name such as forbidden-word or MD013, a markdownlint alias such as "
                "line-length, a markdownlint tag such as whitespace, a layer — render, reference, "
                "markdownlint, content — or all) — did you mean line-length?",
            ),
            (
                '[global.lint]\nignore = ["markdownlint.WHITESPACE"]\n',
                "names no markdownlint tag as spelled — did you mean markdownlint.whitespace?",
            ),
            (
                '[global.lint]\nignore = ["no-hard-tab"]\n',
                "'no-hard-tab' is not a rule pattern (a rule id <layer>.<name>, "
                "a rule's bare name such as forbidden-word or MD013, a markdownlint alias such as "
                "line-length, a markdownlint tag such as whitespace, a layer — render, reference, "
                "markdownlint, content — or all) — did you mean no-hard-tabs?",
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
            assert config.lint == {"ignore": [rule_id]}
            config = load(tmp_path, f'[global.lint.severity]\n"{rule_id}" = "warn"\n')
            assert config.lint == {"severity": {rule_id: "warn"}}
        for rule_id in schema.MARKDOWNLINT_RULES:
            full = f"{schema.MARKDOWNLINT_LAYER}.{rule_id}"
            for pattern in (rule_id, full):
                config = load(tmp_path, f'[global.lint]\nignore = ["{pattern}"]\n')
                assert config.lint == {"ignore": [pattern]}
            config = load(tmp_path, f'[global.lint.severity]\n"{full}" = "warn"\n')
            assert config.lint == {"severity": {full: "warn"}}
        # A tag is a rule pattern too, bare and under the layer's prefix.
        for tag, ids in schema.MARKDOWNLINT_TAGS.items():
            config = load(tmp_path, f'[global.lint]\nignore = ["{tag}"]\n')
            assert config.lint == {"ignore": [tag]}
            expected = {f"{schema.MARKDOWNLINT_LAYER}.{rule_id}": "warn" for rule_id in ids}
            for pattern in (tag, f"{schema.MARKDOWNLINT_LAYER}.{tag}"):
                config = load(tmp_path, f'[global.lint.severity]\n"{pattern}" = "warn"\n')
                assert config.lint["severity"] == expected
        # So is an alias: it names the one rule whose settings it keys.
        for alias, rule_id in schema.MARKDOWNLINT_ALIASES.items():
            for pattern in (alias, f"{schema.MARKDOWNLINT_LAYER}.{alias}"):
                config = load(tmp_path, f'[global.lint]\nignore = ["{pattern}"]\n')
                assert config.lint == {"ignore": [pattern]}
                config = load(tmp_path, f'[global.lint.severity]\n"{pattern}" = "warn"\n')
                assert config.lint["severity"] == {f"{schema.MARKDOWNLINT_LAYER}.{rule_id}": "warn"}

    def test_an_alias_relevels_and_selects_its_rule(self, tmp_path):
        config = load(tmp_path, '[global.lint.severity]\n"line-length" = "error"\n')
        findings = [make("markdownlint.MD009"), make("markdownlint.MD013")]
        assert [f.severity for f in apply_lint_handling(findings, config)] == [
            Severity.WARN,
            Severity.ERROR,
        ]
        config = load(tmp_path, '[global.lint]\nignore = ["markdownlint.no-trailing-spaces"]\n')
        kept = apply_lint_handling(findings, config)
        assert [f.rule for f in kept] == ["markdownlint.MD013"]
        config = load(tmp_path, '[global.lint]\nselect = ["no-hard-tabs"]\n')
        kept = apply_lint_handling([make("markdownlint.MD013"), make("markdownlint.MD010")], config)
        assert [f.rule for f in kept] == ["markdownlint.MD010"]
        config = load(tmp_path, '[format]\nnot_format = ["no-trailing-spaces"]\n')
        assert config.format.not_format == ["no-trailing-spaces"]
        # An alias next to its rule id in one table is the same rule twice.
        config = load(tmp_path, '[global.lint.severity]\nline-length = "error"\n"MD013" = "warn"\n')
        assert config.warnings == [
            "warning: [global.lint].severity: 'MD013' sets markdownlint.MD013 again "
            "(already set by 'line-length') — the later entry wins"
        ]
        assert config.lint["severity"] == {"markdownlint.MD013": "warn"}

    def test_a_tag_relevels_and_selects_its_rules(self, tmp_path):
        config = load(tmp_path, '[global.lint.severity]\n"whitespace" = "error"\n')
        findings = [
            make("markdownlint.MD009"),
            make("markdownlint.MD047"),
            make("markdownlint.MD040"),
            make("content.forbidden-word"),
        ]
        assert [f.severity for f in apply_lint_handling(findings, config)] == [
            Severity.WARN,
            Severity.ERROR,
            Severity.WARN,
            Severity.WARN,
        ]
        config = load(tmp_path, '[global.lint]\nselect = ["whitespace"]\n')
        kept = apply_lint_handling(
            [
                make("markdownlint.MD009"),
                make("markdownlint.MD013"),
                make("content.forbidden-word"),
            ],
            config,
        )
        assert [f.rule for f in kept] == ["markdownlint.MD009"]
        config = load(tmp_path, '[global.lint]\nignore = ["markdownlint.whitespace"]\n')
        kept = apply_lint_handling([make("markdownlint.MD009"), make("markdownlint.MD013")], config)
        assert [f.rule for f in kept] == ["markdownlint.MD013"]

    def test_a_tag_then_its_rule_later_wins_and_only_same_kind_duplicates_warn(self, tmp_path):
        config = load(
            tmp_path,
            '[global.lint.severity]\nwhitespace = "error"\n"markdownlint.whitespace" = "warn"\n'
            '"MD009" = "info"\n',
        )
        assert config.warnings == [
            "warning: [global.lint].severity: 'markdownlint.whitespace' sets tag whitespace again "
            "(already set by 'whitespace') — the later entry wins"
        ]
        levels = config.lint["severity"]
        assert levels["markdownlint.MD009"] == "info"
        assert levels["markdownlint.MD012"] == "warn"
        config = load(
            tmp_path, '[global.lint]\nignore = ["whitespace", "markdownlint.whitespace"]\n'
        )
        assert config.warnings == [
            "warning: [global.lint].ignore: 'markdownlint.whitespace' duplicates 'whitespace' "
            "(both name markdownlint tag whitespace)"
        ]
        # A tag next to a rule inside it is intentional layering and does not warn.
        clean = load(tmp_path, '[global.lint.severity]\nwhitespace = "error"\n"MD009" = "info"\n')
        assert clean.warnings == []

    def test_a_bare_tag_name_colliding_with_an_own_rule_is_rejected(self, tmp_path, monkeypatch):
        monkeypatch.setitem(schema.OWN_RULES_BY_NAME, "code", ["render.code"])
        with pytest.raises(ConfigError, match=r"'code' names render\.code and markdownlint tag"):
            load(tmp_path, '[global.lint]\nignore = ["code"]\n')
        # The prefixed spelling stays the tag's.
        assert load(tmp_path, '[global.lint]\nignore = ["markdownlint.code"]\n').lint == {
            "ignore": ["markdownlint.code"]
        }
        # A bare alias colliding the same way is refused the same way.
        monkeypatch.setitem(schema.MARKDOWNLINT_ALIASES, "code", "MD058")
        with pytest.raises(
            ConfigError, match=r"'code' names render\.code and markdownlint (tag|alias)"
        ):
            load(tmp_path, '[global.lint]\nignore = ["code"]\n')
        monkeypatch.delitem(schema.MARKDOWNLINT_TAGS, "code")
        with pytest.raises(ConfigError, match=r"'code' names render\.code and markdownlint alias"):
            load(tmp_path, '[global.lint]\nignore = ["code"]\n')

    def test_the_bare_name_of_one_own_rule_is_a_pattern(self, tmp_path):
        # `anchor-missing` is `reference.anchor-missing`: a bare name is
        # accepted wherever a rule id is, and matches what its id matches.
        config = load(tmp_path, '[global.lint]\nignore = ["anchor-missing"]\n')
        assert apply_lint_handling([make("reference.anchor-missing")], config) == []
        for rule_id in schema.OWN_RULES:
            name = rule_id.split(".", 1)[1]
            config = load(tmp_path, f'[global.lint]\nselect = ["{name}"]\n')
            finding = make(rule_id)
            assert apply_lint_handling([finding, make("markdownlint.MD047")], config) == [finding]
        config = load(tmp_path, '[format]\nnot_format = ["anchor-missing"]\n')
        assert config.format.not_format == ["anchor-missing"]

    def test_a_bare_name_two_rules_share_is_rejected_naming_both(self, tmp_path, monkeypatch):
        # A bare name must name one rule: where two rules carry it, the
        # pattern is refused and the ids that cannot be read two ways named.
        monkeypatch.setitem(schema.OWN_RULES_BY_NAME, "nope", ["render.nope", "content.nope"])
        with pytest.raises(ConfigError, match=r"'nope' names render\.nope and content\.nope"):
            load(tmp_path, '[global.lint]\nignore = ["nope"]\n')
        monkeypatch.setitem(
            schema.OWN_RULES_BY_NAME,
            "fence-unclosed",
            ["render.fence-unclosed", "content.fence-unclosed"],
        )
        with pytest.raises(ConfigError, match="a bare name must name one rule; write the rule id"):
            load(tmp_path, '[format]\nnot_format = ["fence-unclosed"]\n')
        # The rule id itself is still the unambiguous spelling.
        assert load(tmp_path, '[global.lint]\nignore = ["render.fence-unclosed"]\n').lint == {
            "ignore": ["render.fence-unclosed"]
        }

    def test_every_own_rule_carries_a_name_of_its_own(self):
        # Today no two of md-check's rules share a bare name, so every bare
        # name is unambiguous; the refusal above is what a second rule with
        # a taken name would meet.
        assert set(schema.OWN_RULES_BY_NAME) == {
            rule_id.split(".", 1)[1] for rule_id in schema.OWN_RULES
        }
        assert all(len(rule_ids) == 1 for rule_ids in schema.OWN_RULES_BY_NAME.values())

    def test_with_custom_rules_loaded_a_name_under_markdownlint_may_be_theirs(self, tmp_path):
        # A custom rule's names are known once the rules load; until then a
        # bare word or an id under markdownlint is taken as one of theirs.
        for pattern in ("markdownlint.no-banana", "no-banana", "banana"):
            config = load(
                tmp_path,
                '[global.markdownlint]\ncustomRules = ["./rules.mjs"]\n'
                f'[global.lint]\nignore = ["{pattern}"]\n',
            )
            assert config.lint == {"ignore": [pattern]}
        # An md-check rule is still checked: custom rules add to markdownlint.
        with pytest.raises(ConfigError, match="names no content rule"):
            load(
                tmp_path,
                '[global.markdownlint]\ncustomRules = ["./rules.mjs"]\n'
                '[global.lint]\nignore = ["content.forbbidden-word"]\n',
            )

    def test_once_the_rules_are_loaded_every_pattern_is_judged_again(self, tmp_path):
        # The names the loaded rules add close the reading-time gap: a bare
        # word or a markdownlint name that is theirs stands, one that still
        # names nothing is a misspelling and stops the run, naming its place.
        loaded = LoadedNames(
            rules=("no-banana",), tags={"fruit": ("no-banana",)}, aliases={"banana": "no-banana"}
        )
        base = '[global.markdownlint]\ncustomRules = ["./rules.mjs"]\n'
        for pattern in ("no-banana", "banana", "fruit", "markdownlint.fruit"):
            config = load(tmp_path, base + f'[global.lint]\nignore = ["{pattern}"]\n')
            verify_rule_patterns(config, loaded)
        for written, where, pattern in (
            ('[global.lint]\nignore = ["banan"]\n', "[global.lint].ignore", "banan"),
            (
                '[global.lint]\nselect = ["markdownlint.banan"]\n',
                "[global.lint].select",
                "markdownlint.banan",
            ),
            (
                '[global.lint.severity]\n"banan" = "error"\n',
                "[global.lint].severity",
                "markdownlint.banan",
            ),
            ('[format]\nnot_format = ["banan"]\n', "[format].not_format", "banan"),
            (
                '[per-file."docs/*.md".lint]\nignore = { add = ["banan"] }\n',
                '[per-file."docs/*.md".lint].ignore',
                "banan",
            ),
            (
                '[global.lint]\nignore = ["forbbidden-word"]\n',
                "[global.lint].ignore",
                "forbbidden-word",
            ),
        ):
            config = load(tmp_path, base + written)
            with pytest.raises(ConfigError) as excinfo:
                verify_rule_patterns(config, loaded)
            message = str(excinfo.value)
            assert message.startswith(f"{config.source}: {where}: {pattern!r} "), message
            assert "did you mean" in message
        # A misspelled custom rule's name names the custom rule.
        config = load(tmp_path, base + '[global.lint]\nignore = ["banan"]\n')
        with pytest.raises(
            ConfigError, match=r"\[global\.lint\]\.ignore: 'banan' .* — did you mean banana\?"
        ):
            verify_rule_patterns(config, loaded)


class TestForbiddenWordGroups:
    def test_plain_words_and_group_tables_parse(self, tmp_path):
        config = load(
            tmp_path,
            '[global.content]\nforbidden_word = { ban = [\n  "plain",\n'
            '  { words = ["TODO", "FIXME"], title = "Notes", message = "tracker words" },\n'
            '  { words = ["WIP"] },\n] }\n',
        )
        assert config.content == {
            "forbidden_word": {
                "ban": [
                    ForbiddenWordGroup(words=("plain",)),
                    ForbiddenWordGroup(
                        words=("TODO", "FIXME"), title="Notes", message="tracker words"
                    ),
                    ForbiddenWordGroup(words=("WIP",)),
                ]
            }
        }

    def test_pattern_groups_parse(self, tmp_path):
        config = load(
            tmp_path,
            "[global.content]\nforbidden_word = { ban = [\n"
            "  { re = ['TODO-\\d+'] },\n"
            "  { words = ['WIP'], re = ['x+'], title = 'Notes', message = 'tracker' },\n] }\n",
        )
        assert effective_content(config, "a.md").forbidden_word == ForbiddenWord(
            True,
            [
                ForbiddenWordGroup(words=(), patterns=("TODO-\\d+",)),
                ForbiddenWordGroup(
                    words=("WIP",), patterns=("x+",), title="Notes", message="tracker"
                ),
            ],
        )

    def test_per_file_section_replaces_global_groups(self, tmp_path):
        # A list is replaced as a whole: the matching files get the later
        # writer's ban, not both.
        config = load(
            tmp_path,
            '[global.content]\nforbidden_word = { ban = ["TODO"] }\n'
            '[per-file."notes/*.md".content]\n'
            'forbidden_word = { ban = [{ words = ["WIP"], title = "Notes" }] }\n',
        )
        assert config.content == {"forbidden_word": {"ban": [ForbiddenWordGroup(words=("TODO",))]}}
        assert effective_content(config, "notes/a.md").forbidden_word == ForbiddenWord(
            True, [ForbiddenWordGroup(words=("WIP",), title="Notes")]
        )
        assert effective_content(config, "other.md").forbidden_word == ForbiddenWord(
            True, [ForbiddenWordGroup(words=("TODO",))]
        )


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
        with pytest.raises(
            ConfigError, match=r"\[global\.markdownlint\]\.extends\[0\]: names no file"
        ):
            load(tmp_path, '[global.markdownlint]\nextends = [""]\n')
        with pytest.raises(ConfigError, match=r"\[global\.markdownlint\]\.extends: names no file"):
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
            ("[global.markdownlint]\ncustomRules = [3]\n", "must be a list"),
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
        assert '[per-file."<glob>".markdownlint]' in message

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

    def test_an_array_option_takes_the_extend_form(self, tmp_path):
        config = load(
            tmp_path,
            '[global.markdownlint]\nMD044 = { names = ["Kubernetes"] }\n'
            '[per-file."x.md".markdownlint]\nMD044 = { names = { add = ["NodeJS"] } }\n',
        )
        assert config.markdownlint.config == {"MD044": {"names": ["Kubernetes"]}}
        assert config.per_file["x.md"].markdownlint.config == {
            "MD044": {"names": {"add": ["NodeJS"]}}
        }
        # The items are judged like a plain array's, and an option that is no
        # array takes no extend form.
        with pytest.raises(ConfigError, match=r"MD044\.names\[0\] must be a string"):
            load(tmp_path, "[global.markdownlint]\nMD044 = { names = { add = [3] } }\n")
        with pytest.raises(
            ConfigError, match=r"MD013\.line_length must be an integer, not an object"
        ):
            load(tmp_path, "[global.markdownlint]\nMD013 = { line_length = { add = [1] } }\n")

    def test_extends_takes_the_extend_form(self, tmp_path):
        config = load(
            tmp_path,
            '[global.markdownlint]\nextends = "a.json"\n'
            '[per-file."x.md".markdownlint]\nextends = { add = ["b.json"] }\n',
        )
        base = tmp_path.resolve().as_posix()
        assert config.markdownlint.config == {"extends": f"{base}/a.json"}
        assert config.per_file["x.md"].markdownlint.config == {
            "extends": {"add": [f"{base}/b.json"]}
        }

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
                "[global.lint].severity's to set",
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

    def test_a_tag_is_read_exactly_and_per_file(self, tmp_path):
        config = load(
            tmp_path,
            "[global.markdownlint]\nwhitespace = false\n"
            '[per-file."x.md".markdownlint]\nwhitespace = true\n',
        )
        assert config.markdownlint.config == {"whitespace": False}
        assert config.per_file["x.md"].markdownlint.config == {"whitespace": True}

    @pytest.mark.parametrize(
        ("toml_text", "hint"),
        [
            ("[global.markdownlint]\nmd013 = false\n", "did you mean MD013?"),
            ("[global.markdownlint]\nLine-Length = false\n", "did you mean line-length?"),
            ("[global.markdownlint]\nWHITESPACE = false\n", "did you mean whitespace?"),
            ("[global.markdownlint]\nDefault = true\n", "did you mean default?"),
            ("[global.markdownlint]\nCustomRules = []\n", "did you mean customRules?"),
            ('[per-file."x.md".markdownlint]\nmd040 = false\n', "did you mean MD040?"),
        ],
    )
    def test_a_case_variant_of_a_key_is_an_unknown_key(self, tmp_path, toml_text, hint):
        # A key is matched exactly, as the configuration table spells it: a
        # case variant names no rule, alias, tag, or key of the section, and
        # the hint names the canonical spelling — the nearest there is.
        with pytest.raises(ConfigError, match=re.escape(hint)):
            load(tmp_path, toml_text)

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

    def test_default_is_judged_under_its_spelling_alone(self, tmp_path):
        self.check(tmp_path, {"default": True})
        with pytest.raises(ConfigError, match=re.escape("default: 'error' is markdownlint's")):
            self.check(tmp_path, {"default": "error"})
        # Any other spelling of the key names no entry, as in the file.
        with pytest.raises(
            ConfigError,
            match=re.escape(
                "Default: 'Default' names no markdownlint rule, alias, or tag — did you mean default?"
            ),
        ):
            self.check(tmp_path, {"Default": True})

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
        config = self.config_with(lint={"ignore": ["render.fence-unclosed"]})
        findings = [make("render.fence-unclosed", Severity.ERROR)]
        assert apply_lint_handling(findings, config) == []

    def test_per_file_ignore_drops_matching_file_rule(self):
        config = self.config_with(
            per_file={"docs/old.md": PerFileRules(lint={"ignore": ["content.forbidden-word"]})}
        )
        findings = [make("content.forbidden-word", file="docs/old.md")]
        assert apply_lint_handling(findings, config) == []

    def test_per_file_ignore_leaves_other_files(self):
        config = self.config_with(
            per_file={"docs/old.md": PerFileRules(lint={"ignore": ["content.forbidden-word"]})}
        )
        findings = [
            make("content.forbidden-word", file="docs/new.md"),
            make("content.forbidden-word", file="docs/old.md"),
        ]
        result = apply_lint_handling(findings, config)
        assert [f.file for f in result] == ["docs/new.md"]

    def test_a_later_sections_list_replaces_and_the_extend_form_adds(self):
        # Two sections match one file: the later one's plain list replaces
        # the earlier one's; its extend form keeps the earlier patterns.
        config = self.config_with(
            per_file={
                "docs/*.md": PerFileRules(lint={"ignore": ["MD040"]}),
                "docs/legacy/*.md": PerFileRules(lint={"ignore": ["MD013"]}),
            }
        )
        findings = [
            make("markdownlint.MD013", file="docs/legacy/a.md"),
            make("markdownlint.MD040", file="docs/legacy/a.md"),
        ]
        assert [f.rule for f in apply_lint_handling(findings, config)] == ["markdownlint.MD040"]
        config.per_file["docs/legacy/*.md"].lint = {"ignore": {"add": ["MD013"]}}
        assert apply_lint_handling(findings, config) == []

    def test_glob_star_crosses_directories(self):
        config = self.config_with(
            per_file={"docs/legacy/*.md": PerFileRules(lint={"ignore": ["MD013"]})}
        )
        findings = [make("markdownlint.MD013", file="docs/legacy/deep/a.md")]
        assert apply_lint_handling(findings, config) == []

    def test_windows_display_path_matches(self):
        config = self.config_with(
            per_file={"docs/legacy/*.md": PerFileRules(lint={"ignore": ["MD013"]})}
        )
        findings = [make("markdownlint.MD013", file="docs\\legacy\\a.md")]
        assert apply_lint_handling(findings, config) == []

    def test_a_glob_matches_case_sensitively_on_every_platform(self):
        # The pattern is compared letter by letter: on a case-insensitive
        # filesystem the file may open under either spelling, the glob still
        # means what it says.
        config = self.config_with(
            per_file={"docs/legacy/*.md": PerFileRules(lint={"ignore": ["MD013"]})}
        )
        findings = [make("markdownlint.MD013", file="docs/Legacy/a.md")]
        assert apply_lint_handling(findings, config) == findings

    def test_bare_markdownlint_name_matches(self):
        config = self.config_with(per_file={"*.md": PerFileRules(lint={"ignore": ["MD013"]})})
        assert apply_lint_handling([make("markdownlint.MD013")], config) == []

    def test_layer_prefix_matches(self):
        config = self.config_with(per_file={"*.md": PerFileRules(lint={"ignore": ["content."]})})
        findings = [make("content.forbidden-word"), make("render.fence-unclosed", Severity.ERROR)]
        result = apply_lint_handling(findings, config)
        assert [f.rule for f in result] == ["render.fence-unclosed"]

    def test_per_file_select_replaces_global(self):
        # docs/a.md runs under the per-file select, not the global one: its
        # render finding survives although the global select narrows to markdownlint.
        config = self.config_with(lint={"select": ["markdownlint"]})
        config.per_file = {"docs/*.md": PerFileRules(lint={"select": ["render"]})}
        findings = [
            make("render.fence-unclosed", Severity.ERROR, file="docs/a.md"),
            make("markdownlint.MD013", file="docs/a.md"),
            make("render.fence-unclosed", Severity.ERROR, file="other.md"),
        ]
        result = apply_lint_handling(findings, config)
        assert [(f.file, f.rule) for f in result] == [("docs/a.md", "render.fence-unclosed")]

    def test_global_severity_applies_to_kept_findings(self):
        config = self.config_with(
            lint={"severity": {"markdownlint.MD040": "error"}},
            per_file={"docs/*.md": PerFileRules(lint={"ignore": ["MD013"]})},
        )
        result = apply_lint_handling([make("markdownlint.MD040", file="docs/a.md")], config)
        assert result[0].severity == Severity.ERROR

    def test_per_file_severity_overlays_global(self):
        config = self.config_with(
            lint={"severity": {"markdownlint.MD040": "error"}},
            per_file={"docs/*.md": PerFileRules(lint={"severity": {"markdownlint.MD040": "info"}})},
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
        config = self.config_with(lint={"severity": {"reference.anchor-missing": "error"}})
        result = apply_lint_handling([make("reference.anchor-missing")], config)
        assert result[0].severity == Severity.ERROR


class TestEffectiveSettings:
    def test_per_file_render_can_enable_a_globally_off_rule(self):
        config = Config()
        config.render = {"math_invalid": {"enabled": False}, "mermaid_invalid": {"enabled": False}}
        config.per_file = {"docs/*.md": PerFileRules(render={"math_invalid": {"enabled": True}})}
        docs, other = effective_render(config, "docs/a.md"), effective_render(config, "other.md")
        assert (docs.math_invalid, docs.mermaid_invalid) == (True, False)
        assert (other.math_invalid, other.mermaid_invalid) == (False, False)

    def test_later_section_replaces_earlier_setting(self):
        config = Config()
        config.per_file = {
            "docs/*.md": PerFileRules(render={"math_invalid": {"enabled": False}}),
            "docs/keep/*.md": PerFileRules(render={"math_invalid": {"enabled": True}}),
        }
        assert effective_render(config, "docs/a.md").math_invalid is False
        assert effective_render(config, "docs/keep/a.md").math_invalid is True

    def test_per_file_reference_resolves_all_fields(self):
        config = Config()
        config.per_file = {
            "CHANGELOG.md": PerFileRules(
                reference={"url_unreachable": {"enabled": False, "timeout_ms": 5}}
            )
        }
        reference = effective_reference(config, "CHANGELOG.md")
        assert reference.url_unreachable == UrlUnreachable(False, 5, ["head", "get"], True)
        assert effective_reference(config, "README.md").url_unreachable == UrlUnreachable(
            True, 10000, ["head", "get"], True
        )


class TestDuplicateWarnings:
    """Duplicate configuration entries inside one table or one list surface as
    warnings at config load; broad-then-specific overrides (all / layer + rule
    id, tag + rule id) and cross-section overrides (global + per-file) stay silent."""

    def test_severity_warns_when_one_rule_id_is_set_twice(self, tmp_path):
        config = load(
            tmp_path,
            '[global.lint.severity]\n"markdownlint.MD013" = "error"\n"MD013" = "warn"\n'
            '"reference.anchor-missing" = "error"\n"anchor-missing" = "info"\n'
            '[per-file."docs/*.md".lint.severity]\n"MD040" = "info"\n"markdownlint.MD040" = "error"\n',
        )
        assert config.warnings == [
            "warning: [global.lint].severity: 'MD013' sets markdownlint.MD013 again "
            "(already set by 'markdownlint.MD013') — the later entry wins",
            "warning: [global.lint].severity: 'anchor-missing' sets reference.anchor-missing "
            "again (already set by 'reference.anchor-missing') — the later entry wins",
            "warning: [per-file.\"docs/*.md\".lint].severity: 'markdownlint.MD040' sets "
            "markdownlint.MD040 again (already set by 'MD040') — the later entry wins",
        ]

    def test_severity_warns_on_layer_with_and_without_dot_but_not_broad_then_specific(
        self, tmp_path
    ):
        clean = load(
            tmp_path,
            '[global.lint.severity]\nall = "warn"\ncontent = "info"\n'
            '"markdownlint.MD013" = "error"\n"anchor-missing" = "error"\n'
            '[per-file."docs/*.md".lint.severity]\n"MD013" = "info"\n',
        )
        assert clean.warnings == []
        dup_layer = load(
            tmp_path,
            '[global.lint.severity]\ncontent = "warn"\n"content." = "error"\n',
        )
        assert dup_layer.warnings == [
            "warning: [global.lint].severity: 'content.' sets layer content again "
            "(already set by 'content') — the later entry wins"
        ]

    def test_rule_pattern_lists_warn_on_literal_and_spelling_duplicates(self, tmp_path):
        config = load(
            tmp_path,
            '[global.lint]\nignore = ["MD013", "MD013", "markdownlint.MD013", "content", "content."]\n'
            '[per-file."docs/*.md".lint]\n'
            'ignore = { add = ["anchor-missing", "reference.anchor-missing"] }\n'
            '[format]\nnot_format = ["MD009", "markdownlint.MD009"]\n',
        )
        assert config.warnings == [
            "warning: [format].not_format: 'markdownlint.MD009' duplicates 'MD009' "
            "(both name markdownlint.MD009)",
            "warning: [global.lint].ignore: 'MD013' is listed more than once",
            "warning: [global.lint].ignore: 'markdownlint.MD013' duplicates 'MD013' "
            "(both name markdownlint.MD013)",
            "warning: [global.lint].ignore: 'content.' duplicates 'content' "
            "(both name layer content)",
            "warning: [per-file.\"docs/*.md\".lint].ignore: 'reference.anchor-missing' "
            "duplicates 'anchor-missing' (both name reference.anchor-missing)",
        ]

    def test_markdownlint_table_warns_on_rule_alias_duplicates_not_tag_plus_rule(self, tmp_path):
        clean = load(
            tmp_path,
            "[global.markdownlint]\nwhitespace = false\nMD009 = true\n"
            '[per-file."docs/*.md".markdownlint]\nMD009 = false\n',
        )
        assert clean.warnings == []
        config = load(
            tmp_path,
            "[global.markdownlint]\nMD013 = false\nline-length = { line_length = 100 }\n",
        )
        assert config.warnings == [
            "warning: [global.markdownlint]: 'line-length' configures MD013 again "
            "(already configured by 'MD013') — the later entry wins",
        ]
        # A case variant is an unknown key, not a duplicate: it stops the run.
        with pytest.raises(ConfigError, match=re.escape("did you mean MD040?")):
            load(tmp_path, "[global.markdownlint]\nmd040 = false\nMD040 = true\n")
        with pytest.raises(ConfigError, match=re.escape("did you mean whitespace?")):
            load(tmp_path, "[global.markdownlint]\nwhitespace = false\nWHITESPACE = true\n")
        assert (
            check_markdownlint_table(tmp_path / "rules.json", {"default": False}, has_custom=False)
            == []
        )

    def test_a_repeated_element_in_a_set_valued_array_option_warns(self, tmp_path):
        config = load(
            tmp_path, '[global.markdownlint]\nMD033 = { allowed_elements = ["br", "br"] }\n'
        )
        assert config.warnings == [
            "warning: [global.markdownlint].MD033.allowed_elements: 'br' is listed more than once"
        ]
        # An alias keys the same rule, and the extend form is judged on its own list.
        config = load(
            tmp_path,
            '[global.markdownlint]\nno-inline-html = { allowed_elements = { add = ["a", "a"] } }\n',
        )
        assert config.warnings == [
            "warning: [global.markdownlint].no-inline-html.allowed_elements: 'a' is listed more than once"
        ]
        # An array option whose element order carries meaning takes repeats.
        config = load(
            tmp_path,
            "[global.markdownlint]\nMD022 = { lines_above = [1, 1, 1] }\n"
            'MD043 = { headings = ["# A", "# B", "# A"] }\n',
        )
        assert config.warnings == []
        # A file a table extends is judged the same way.
        ext_warnings = check_markdownlint_table(
            tmp_path / "rules.json", {"MD044": {"names": ["JavaScript", "JavaScript"]}}, False
        )
        assert ext_warnings == [
            f"warning: {tmp_path / 'rules.json'}.MD044.names: 'JavaScript' is listed more than once"
        ]

    def test_other_list_keys_warn_on_duplicates(self, tmp_path):
        config = load(
            tmp_path,
            '[global.files]\nexclude = ["inbox", "inbox"]\n'
            '[global.reference]\nurl_unreachable = { methods = ["head", "head"] }\n'
            "[global.content]\n"
            'read_encodings = ["utf-8", "UTF8"]\n'
            'frontmatter_missing_key = { required = ["title", "title"] }\n'
            'required_title = { headings = [{ title = "Usage", level = 2 }, { title = "Usage", level = 2 }] }\n'
            'forbidden_word = { ban = ["TODO", "TODO", { words = ["WIP", "WIP"], re = [\'X\\d\', \'X\\d\'], languages = ["EN", "en"] }] }\n'
            '[global.markdownlint]\nextends = ["a.json", "./a.json"]\n',
        )
        joined = "\n".join(config.warnings)
        assert "[global.files].exclude: 'inbox' is listed more than once" in joined
        assert (
            "[global.reference].url_unreachable.methods: 'head' is listed more than once" in joined
        )
        assert (
            "[global.content].read_encodings: 'UTF8' duplicates 'utf-8' (both name utf-8)" in joined
        )
        assert (
            "[global.content].frontmatter_missing_key.required: 'title' is listed more than once"
            in joined
        )
        assert (
            "[global.content].required_title.headings: 'Usage' (level 2) is listed more than once"
            in joined
        )
        assert "[global.content].forbidden_word.ban: 'TODO' is listed more than once" in joined
        assert (
            "[global.content].forbidden_word.ban[2].words: 'WIP' is listed more than once" in joined
        )
        assert (
            "[global.content].forbidden_word.ban[2].re: 'X\\\\d' is listed more than once" in joined
        )
        assert "[global.content].forbidden_word.ban[2].languages: 'en' duplicates 'EN'" in joined
        assert "[global.markdownlint].extends: './a.json' duplicates 'a.json'" in joined


class TestOwnOptionsWhileOff:
    """Own rules follow the same conservative state machine as markdownlint:
    a settings table without ``enabled`` leaves an off rule off and reports
    its unused options."""

    def test_per_file_options_on_a_rule_turned_off_globally_warn(self, tmp_path):
        config = load(
            tmp_path,
            "[global.reference]\nurl_unreachable = false\n"
            '[per-file."docs/*.md".reference]\nurl_unreachable = { timeout_ms = 5000 }\n',
        )
        assert own_options_while_off(config, "README.md") == []
        assert own_options_while_off(config, "docs/a.md") == [
            OptionsWhileOff(
                "url_unreachable",
                '[per-file."docs/*.md".reference]',
                "[global.reference]",
                "url_unreachable = false",
            )
        ]
        assert own_options_while_off(config, "docs/a.md")[0].message() == (
            'warning: [per-file."docs/*.md".reference]: url_unreachable is given options but '
            "stays off — [global.reference] turns it off (url_unreachable = false); "
            "add enabled = true to its table, or drop the options"
        )
        enabled = load(
            tmp_path,
            "[global.reference]\nurl_unreachable = false\n"
            '[per-file."docs/*.md".reference]\n'
            "url_unreachable = { enabled = true, timeout_ms = 5000 }\n",
        )
        assert own_options_while_off(enabled, "docs/a.md") == []

    def test_explicit_enabled_false_with_options_cites_table_form_when_later_options_follow(
        self, tmp_path
    ):
        config = load(
            tmp_path,
            "[global.reference]\nurl_unreachable = { enabled = false, timeout_ms = 2000 }\n"
            '[per-file."docs/*.md".reference]\nurl_unreachable = { methods = ["get"] }\n',
        )
        assert own_options_while_off(config, "README.md") == []
        assert own_options_while_off(config, "docs/a.md") == [
            OptionsWhileOff(
                "url_unreachable",
                '[per-file."docs/*.md".reference]',
                "[global.reference]",
                "url_unreachable = { enabled = false }",
            )
        ]

    def test_overlapping_per_file_tables_track_turn_off_and_re_enable(self, tmp_path):
        config = load(
            tmp_path,
            '[per-file."docs/*.md".content]\nforbidden_word = false\n'
            '[per-file."docs/api/*.md".content]\nforbidden_word = { ban = { add = ["WIP"] } }\n'
            '[per-file."docs/api/live/*.md".content]\nforbidden_word = true\n',
        )
        assert own_options_while_off(config, "docs/guide.md") == []
        assert own_options_while_off(config, "docs/api/a.md") == [
            OptionsWhileOff(
                "forbidden_word",
                '[per-file."docs/api/*.md".content]',
                '[per-file."docs/*.md".content]',
                "forbidden_word = false",
            )
        ]
        assert own_options_while_off(config, "docs/api/live/a.md") == []

    def test_options_given_while_on_and_turned_off_later_stay_silent(self, tmp_path):
        config = load(
            tmp_path,
            '[global.content]\nline_ending_mismatch = { expected = "lf" }\n'
            '[per-file."docs/*.md".content]\nline_ending_mismatch = false\n',
        )
        assert own_options_while_off(config, "docs/a.md") == []

    def test_effective_lint_merges_all_channels(self):
        config = Config()
        config.lint = {"ignore": ["MD024"], "severity": {"markdownlint.MD025": "error"}}
        config.per_file = {
            "*.md": PerFileRules(
                lint={
                    "ignore": {"add": ["MD013"]},
                    "severity": {"markdownlint.MD026": "info"},
                }
            ),
            "docs/*.md": PerFileRules(lint={"select": ["markdownlint"]}),
        }
        levels = {"markdownlint.MD025": "error", "markdownlint.MD026": "info"}
        plain = effective_lint(config, "a.md")
        assert plain == EffectiveLint(["all"], ["MD024", "MD013"], levels)
        docs = effective_lint(config, "docs/a.md")
        assert docs == EffectiveLint(["markdownlint"], ["MD024", "MD013"], levels)
        assert merged_global(config, "lint")["ignore"] == ["MD024"]
