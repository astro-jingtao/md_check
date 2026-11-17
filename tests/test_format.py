"""Format-flow unit tests over temp documents, with the engine fixer off.

The engine-backed fix paths (markdownlint-cli2 --fix over sibling copies)
are integration tests; here the own-formatter plumbing is exercised with an
injected formatter, so nothing needs the npm runtime.
"""

from __future__ import annotations

import pytest

from md_check.cli import main
from md_check.config import Config, FormatConfig, LintConfig, LintOverrides, PerFileRules
import md_check.format
from md_check.format import dead_would_format

ENGINES_OFF = """
[global.render]
math_engine = false
mermaid_engine = false

[global.reference]
url_check = false

[global.lint]
enabled = false

[format]
markdownlint_fix = false
"""


def run(tmp_path, capsys, doc_text: str, extra_args: list[str] | None = None):
    """Run `mdc format` over one temp document; return (code, out, err)."""
    doc = tmp_path / "doc.md"
    doc.write_text(doc_text, encoding="utf-8")
    config = tmp_path / "test.toml"
    config.write_text(ENGINES_OFF, encoding="utf-8")
    code = main(["format", *(extra_args or []), "--config", str(config), str(doc)])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def with_formatter(monkeypatch, rule: str = "content.test-marker"):
    """Inject an own formatter that appends a marker line."""
    monkeypatch.setattr(
        md_check.format,
        "OWN_FORMATTERS",
        [(rule, lambda doc, config: doc.text + "<formatted>\n")],
    )


class TestWriteMode:
    def test_formatter_result_is_written(self, tmp_path, capsys, monkeypatch):
        with_formatter(monkeypatch)
        code, _, err = run(tmp_path, capsys, "# T\n")
        assert code == 0
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "# T\n<formatted>\n"
        assert "reformatted 1 file" in err

    def test_unchanged_document_is_not_touched(self, tmp_path, capsys, monkeypatch):
        monkeypatch.setattr(
            md_check.format,
            "OWN_FORMATTERS",
            [("content.test-marker", lambda doc, config: doc.text)],
        )
        code, _, err = run(tmp_path, capsys, "# T\n")
        assert code == 0
        assert err == ""
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "# T\n"

    def test_crlf_line_endings_preserved(self, tmp_path, capsys, monkeypatch):
        with_formatter(monkeypatch)
        doc = tmp_path / "doc.md"
        doc.write_bytes(b"# T\r\n\r\nbody\r\n")
        config = tmp_path / "test.toml"
        config.write_text(ENGINES_OFF, encoding="utf-8")
        code = main(["format", "--config", str(config), str(doc)])
        assert code == 0
        assert doc.read_bytes() == b"# T\r\n\r\nbody\r\n<formatted>\r\n"


class TestPreviewModes:
    def test_check_reports_and_keeps_file(self, tmp_path, capsys, monkeypatch):
        with_formatter(monkeypatch)
        original = b"# T\n"
        doc = tmp_path / "doc.md"
        doc.write_bytes(original)
        config = tmp_path / "test.toml"
        config.write_text(ENGINES_OFF, encoding="utf-8")
        code = main(["format", "--check", "--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 1
        assert f"would reformat: {doc}" in out
        assert doc.read_bytes() == original

    def test_check_clean_document_exits_zero(self, tmp_path, capsys, monkeypatch):
        monkeypatch.setattr(
            md_check.format,
            "OWN_FORMATTERS",
            [("content.test-marker", lambda doc, config: doc.text)],
        )
        code, out, _ = run(tmp_path, capsys, "# T\n", extra_args=["--check"])
        assert code == 0
        assert out == ""

    def test_diff_shows_unified_diff(self, tmp_path, capsys, monkeypatch):
        with_formatter(monkeypatch)
        original = b"# T\n"
        doc = tmp_path / "doc.md"
        doc.write_bytes(original)
        config = tmp_path / "test.toml"
        config.write_text(ENGINES_OFF, encoding="utf-8")
        code = main(["format", "--diff", "--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 1
        assert "@@ -1 +1,2 @@" in out
        assert "+<formatted>" in out
        assert doc.read_bytes() == original

    def test_check_and_diff_are_mutually_exclusive(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n", encoding="utf-8")
        config = tmp_path / "test.toml"
        config.write_text(ENGINES_OFF, encoding="utf-8")
        with pytest.raises(SystemExit) as excinfo:
            main(["format", "--check", "--diff", "--config", str(config), str(doc)])
        assert excinfo.value.code == 2


class TestConfig:
    def test_unknown_format_key_is_config_error(self, tmp_path, capsys):
        config = tmp_path / "bad.toml"
        config.write_text("[format]\nnope = true\n", encoding="utf-8")
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n", encoding="utf-8")
        code = main(["format", "--config", str(config), str(doc)])
        assert code == 2
        assert "unknown keys" in capsys.readouterr().err


class TestFrontmatterRepair:
    """format rewrites a misdialected frontmatter block in the project's
    dialect; a block already valid in it is left byte-identical."""

    def repair(self, tmp_path, capsys, doc_text: str, config_extra: str = ""):
        doc = tmp_path / "doc.md"
        doc.write_text(doc_text, encoding="utf-8")
        config = tmp_path / "test.toml"
        config.write_text(ENGINES_OFF + config_extra, encoding="utf-8")
        code = main(["format", "--config", str(config), str(doc)])
        captured = capsys.readouterr()
        return code, captured.err, doc.read_text(encoding="utf-8")

    def test_toml_body_under_yaml_fences_becomes_yaml(self, tmp_path, capsys):
        code, _, text = self.repair(tmp_path, capsys, '---\ntitle = "T"\n---\n\n# H\n')
        assert code == 0
        assert text == "---\ntitle: T\n---\n\n# H\n"

    def test_toml_block_in_yaml_project_becomes_yaml_fences(self, tmp_path, capsys):
        code, _, text = self.repair(tmp_path, capsys, '+++\ntitle = "T"\n+++\nbody\n')
        assert code == 0
        assert text == "---\ntitle: T\n---\nbody\n"

    def test_yaml_block_in_toml_project_becomes_toml(self, tmp_path, capsys):
        code, _, text = self.repair(
            tmp_path,
            capsys,
            "---\ntitle: T\n---\nbody\n",
            config_extra='[global.content.frontmatter]\nformat = "toml"\n',
        )
        assert code == 0
        assert text == '+++\ntitle = "T"\n+++\nbody\n'

    def test_yaml_body_in_json_project_becomes_json(self, tmp_path, capsys):
        code, _, text = self.repair(
            tmp_path,
            capsys,
            "---\ntitle: T\n---\nbody\n",
            config_extra='[global.content.frontmatter]\nformat = "json"\n',
        )
        assert code == 0
        assert text == '---\n{\n  "title": "T"\n}\n---\nbody\n'

    def test_valid_yaml_block_is_untouched(self, tmp_path, capsys):
        original = "---\n# comment\ntitle: T   # trailing\n---\nbody\n"
        code, err, text = self.repair(tmp_path, capsys, original)
        assert code == 0
        assert text == original
        assert err == ""

    def test_scalar_body_is_not_repaired(self, tmp_path, capsys):
        code, _, text = self.repair(tmp_path, capsys, "---\njust-a-string\n---\nbody\n")
        assert code == 0
        assert text == "---\njust-a-string\n---\nbody\n"

    def test_check_previews_the_repair(self, tmp_path, capsys):
        original = '---\ntitle = "T"\n---\nbody\n'
        doc = tmp_path / "doc.md"
        doc.write_text(original, encoding="utf-8")
        config = tmp_path / "test.toml"
        config.write_text(ENGINES_OFF, encoding="utf-8")
        code = main(["format", "--check", "--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 1
        assert "would reformat" in out
        assert doc.read_text(encoding="utf-8") == original


class TestCjkSpacingFormat:
    def fix(self, tmp_path, capsys, doc_text: str) -> str:
        """Run format over one document; return the file text after."""
        run(tmp_path, capsys, doc_text)
        return (tmp_path / "doc.md").read_text(encoding="utf-8")

    def test_missing_spaces_inserted(self, tmp_path, capsys):
        assert self.fix(tmp_path, capsys, "中文english混合\n") == "中文 english 混合\n"

    def test_extra_space_collapsed(self, tmp_path, capsys):
        assert self.fix(tmp_path, capsys, "中文  english\n") == "中文 english\n"

    def test_code_span_edges_spaced_interior_kept(self, tmp_path, capsys):
        assert self.fix(tmp_path, capsys, "见`中文a`例\n") == "见 `中文a` 例\n"

    def test_already_spaced_untouched(self, tmp_path, capsys):
        code, _, err = run(tmp_path, capsys, "中文 english 混合\n")
        assert code == 0
        assert err == ""
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "中文 english 混合\n"

    def test_disabled_by_config(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_text("中文english\n", encoding="utf-8")
        config = tmp_path / "test.toml"
        config.write_text(
            ENGINES_OFF + "[global.content]\ncjk_latin_spacing = false\n", encoding="utf-8"
        )
        code = main(["format", "--config", str(config), str(doc)])
        assert code == 0
        assert doc.read_text(encoding="utf-8") == "中文english\n"


CHECKS_OFF = """
[global.render]
math_engine = false
mermaid_engine = false

[global.reference]
url_check = false

[global.lint]
enabled = false
"""


class TestDeadWouldFormat:
    """would_format entries whose fix cannot run surface as warnings."""

    def config(self, **fields):
        config = Config()
        for name, value in fields.items():
            setattr(config, name, value)
        return config

    def lint(self, **fields):
        return LintConfig(**fields)

    def fmt(self, **fields):
        return FormatConfig(**fields)

    def test_ignored_rule_warns(self):
        config = self.config(
            lint=self.lint(ignore=["MD010"]),
            format=self.fmt(would_format=["MD010"]),
        )
        lines = dead_would_format(config)
        assert lines == [
            "warning: would_format names lint.MD010, but the check selection never "
            "reports it (a fix is always a subset of check) — the fix stays off"
        ]

    def test_narrow_select_never_reporting_warns(self):
        config = self.config(
            lint=self.lint(select=["content"]),
            format=self.fmt(would_format=["MD010"]),
        )
        assert any("lint.MD010" in line for line in dead_would_format(config))

    def test_lint_engine_off_warns(self):
        config = self.config(
            lint=self.lint(enabled=False),
            format=self.fmt(would_format=["MD010"]),
        )
        assert any("markdownlint-cli2 is off" in line for line in dead_would_format(config))

    def test_engine_fixer_off_warns(self):
        config = self.config(
            format=self.fmt(markdownlint_fix=False, would_format=["MD010"]),
        )
        assert any(
            "the markdownlint-cli2 fixer is off" in line for line in dead_would_format(config)
        )

    def test_healthy_reenable_warns_nothing(self):
        config = self.config(format=self.fmt(would_format=["MD010"]))
        assert dead_would_format(config) == []

    def test_broad_pattern_warns_only_the_ignored_rule(self):
        config = self.config(
            lint=self.lint(ignore=["MD014"]),
            format=self.fmt(would_format=["all"]),
        )
        lines = dead_would_format(config)
        assert [line.split("names ", 1)[1].split(",", 1)[0] for line in lines] == ["lint.MD014"]

    def test_own_formatter_rule_ignored_warns(self):
        config = self.config(
            lint=self.lint(ignore=["content.cjk-latin-spacing"]),
            format=self.fmt(would_format=["content.cjk-latin-spacing"]),
        )
        assert any("names content.cjk-latin-spacing" in line for line in dead_would_format(config))

    def test_per_file_ignore_alone_does_not_warn(self):
        config = self.config(format=self.fmt(would_format=["MD010"]))
        config.per_file["docs/*.md"] = PerFileRules(
            lint=LintOverrides(ignore=["MD010"]),
        )
        assert dead_would_format(config) == []

    def test_rule_not_in_would_format_never_warns(self):
        config = self.config(lint=self.lint(ignore=["MD010"]))
        assert dead_would_format(config) == []


class TestWouldFormatWarning:
    def test_warning_is_printed_to_stderr(self, tmp_path, capsys, monkeypatch):
        with_formatter(monkeypatch)
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n", encoding="utf-8")
        config = tmp_path / "test.toml"
        config.write_text(
            '[format]\nmarkdownlint_fix = false\nwould_format = ["content.test-marker"]\n'
            '[global.lint]\nignore = ["content.test-marker"]\n',
            encoding="utf-8",
        )
        code = main(["format", "--config", str(config), str(doc)])
        err = capsys.readouterr().err
        assert code == 0
        assert "warning: would_format names content.test-marker" in err
        assert "the fix stays off" in err


class TestFixSelection:
    """An own formatter runs only under the selection its rule reports;
    ``[format] not_format`` vetoes the fix without silencing the check."""

    def run(
        self, tmp_path, capsys, monkeypatch, config_extra: str = "", fmt_extra: str = ""
    ) -> tuple[int, str]:
        with_formatter(monkeypatch)
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n", encoding="utf-8")
        config = tmp_path / "test.toml"
        config.write_text(
            f"[format]\nmarkdownlint_fix = false\n{fmt_extra}{config_extra}", encoding="utf-8"
        )
        code = main(["format", "--config", str(config), str(doc)])
        capsys.readouterr()
        return code, doc.read_text(encoding="utf-8")

    def test_default_selection_fixes(self, tmp_path, capsys, monkeypatch):
        code, text = self.run(tmp_path, capsys, monkeypatch)
        assert code == 0
        assert text == "# T\n<formatted>\n"

    def test_ignored_rule_is_not_fixed(self, tmp_path, capsys, monkeypatch):
        code, text = self.run(
            tmp_path,
            capsys,
            monkeypatch,
            '[global.lint]\nignore = ["content.test-marker"]\n',
        )
        assert code == 0
        assert text == "# T\n"

    def test_would_format_cannot_revive_an_ignored_rule(self, tmp_path, capsys, monkeypatch):
        code, text = self.run(
            tmp_path,
            capsys,
            monkeypatch,
            '[global.lint]\nignore = ["content.test-marker"]\n',
            fmt_extra='would_format = ["content.test-marker"]\n',
        )
        assert code == 0
        assert text == "# T\n"

    def test_narrow_select_without_the_rule_skips_it(self, tmp_path, capsys, monkeypatch):
        code, text = self.run(
            tmp_path,
            capsys,
            monkeypatch,
            '[global.lint]\nselect = ["content.cjk-latin-spacing"]\n',
        )
        assert code == 0
        assert text == "# T\n"

    def test_narrow_select_with_the_rule_fixes_it(self, tmp_path, capsys, monkeypatch):
        code, text = self.run(
            tmp_path,
            capsys,
            monkeypatch,
            '[global.lint]\nselect = ["content.test-marker"]\n',
        )
        assert code == 0
        assert text == "# T\n<formatted>\n"

    def test_not_format_vetoes_the_fix(self, tmp_path, capsys, monkeypatch):
        code, text = self.run(
            tmp_path, capsys, monkeypatch, fmt_extra='not_format = ["content.test-marker"]\n'
        )
        assert code == 0
        assert text == "# T\n"

    def test_not_format_keeps_check_reporting(self, tmp_path, capsys):
        """Fix is a subset of check: not_format silences the fix only — the
        check flow still reports the finding."""
        doc = tmp_path / "doc.md"
        doc.write_text("中文english\n", encoding="utf-8")
        config = tmp_path / "test.toml"
        config.write_text(
            CHECKS_OFF + '[format]\nnot_format = ["content.cjk-latin-spacing"]\n',
            encoding="utf-8",
        )
        code = main(["--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 0
        assert "content.cjk-latin-spacing" in out
        code = main(["format", "--config", str(config), str(doc)])
        capsys.readouterr()
        assert code == 0
        assert doc.read_text(encoding="utf-8") == "中文english\n"
