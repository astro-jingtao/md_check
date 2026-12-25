"""CLI end-to-end tests over temp documents, with the external tools off (no network).

The no-degradation contract is asserted here at the process level: the
markdownlint rule set enabled with no package cache and downloads disabled
must exit 2 with guidance — never silently run without markdownlint.
"""

from __future__ import annotations

import json

from md_check.cli import main

TOOLS_OFF = """
[global.render]
math_invalid = false
mermaid_invalid = false

[global.lint]
ignore = ["markdownlint"]

[global.reference]
url_unreachable = false
"""

#: Tools off and the storage rules off, ``[global.content]`` left open: the
#: baseline of tests about reading a file stored another way than the
#: project's convention, where a storage finding would be noise.
NO_CONVENTION = (
    TOOLS_OFF + "[global.content]\nencoding_mismatch = false\nline_ending_mismatch = false\n"
)

#: Same tools off, with [global.lint] as the last open table — tests that
#: add lint keys append them there without redefining a TOML table.
TOOLS_OFF_LINT_LAST = """
[global.render]
math_invalid = false
mermaid_invalid = false

[global.reference]
url_unreachable = false

[global.lint]
ignore = ["markdownlint"]
"""


def run(tmp_path, capsys, doc_text: str, extra_args: list[str] | None = None) -> tuple[int, str]:
    """Run mdc over one temp document; return (exit_code, stdout)."""
    doc = tmp_path / "doc.md"
    doc.write_text(doc_text, encoding="utf-8", newline="\n")
    config = tmp_path / "test.toml"
    config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")
    code = main([*(extra_args or []), "--config", str(config), str(doc)])
    captured = capsys.readouterr()
    return code, captured.out


class TestExitCodes:
    def test_clean_document_exits_zero(self, tmp_path, capsys):
        code, out = run(tmp_path, capsys, "# Title\n\nbody [link](#title)\n")
        assert code == 0
        assert "0 errors" in out

    def test_error_findings_exit_one(self, tmp_path, capsys):
        code, out = run(tmp_path, capsys, "# T\n\n[missing](gone.md)\n")
        assert code == 1
        assert "reference.link-missing" in out

    def test_warning_only_exits_zero(self, tmp_path, capsys):
        code, out = run(tmp_path, capsys, "# A\n\n[x](#nope)\n")
        assert code == 0
        assert "1 warning" in out


class TestFileEncodings:
    def test_utf16_file_is_read_by_its_byte_order_mark(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_bytes(b"\xff\xfe" + "# 标题\n\n[missing](gone.md)\n".encode("utf-16-le"))
        config = tmp_path / "test.toml"
        config.write_text(NO_CONVENTION, encoding="utf-8", newline="\n")
        code = main(["--json", "--config", str(config), str(doc)])
        findings = json.loads(capsys.readouterr().out)["findings"]
        assert code == 1
        assert [(finding["rule"], finding["line"]) for finding in findings] == [
            ("reference.link-missing", 3)
        ]

    def check_bytes(self, tmp_path, capsys, data: bytes) -> tuple[int, str, str]:
        """Run mdc check over one file's bytes; return (code, stdout, stderr)."""
        doc = tmp_path / "doc.md"
        doc.write_bytes(data)
        config = tmp_path / "test.toml"
        config.write_text(NO_CONVENTION, encoding="utf-8", newline="\n")
        code = main(["--config", str(config), str(doc)])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    def test_legacy_encoded_file_warns_and_keeps_the_exit_code(self, tmp_path, capsys):
        # GBK bytes are not UTF-8: the rules ran over replacement characters,
        # and the check says so on stderr instead of reporting garbage in silence.
        code, _, err = self.check_bytes(
            tmp_path, capsys, b"# T\n\n[missing](gone.md)\n" + "中文".encode("gbk") + b"\n"
        )
        assert code == 1  # the warning does not change the verdict
        assert err == (
            f"warning: {tmp_path / 'doc.md'} — its bytes are not clean utf-8 text; "
            "findings on it may be unreliable\n"
        )

    def test_the_warning_also_rides_the_json_report(self, tmp_path, capsys):
        # A caller reading only stdout still learns which file's findings
        # may be unreliable; stderr keeps the line too.
        doc = tmp_path / "doc.md"
        doc.write_bytes(b"# T\n\n[missing](gone.md)\n" + "中文".encode("gbk") + b"\n")
        config = tmp_path / "test.toml"
        config.write_text(NO_CONVENTION, encoding="utf-8", newline="\n")
        code = main(["--json", "--config", str(config), str(doc)])
        captured = capsys.readouterr()
        payload = json.loads(captured.out)
        line = (
            f"warning: {doc} — its bytes are not clean utf-8 text; findings on it may be unreliable"
        )
        assert (code, payload["messages"], captured.err) == (1, [line], line + "\n")
        assert [f["rule"] for f in payload["findings"]] == ["reference.link-missing"]

    def test_mark_less_utf16_file_warns_about_nul_bytes(self, tmp_path, capsys):
        # UTF-16 text carrying no byte-order mark reads as UTF-8 with NULs.
        code, _, err = self.check_bytes(tmp_path, capsys, "# T\n".encode("utf-16-le"))
        assert code == 0
        assert "warning: " in err
        assert "its text holds NUL bytes" in err

    def test_clean_file_warns_nothing(self, tmp_path, capsys):
        code, _, err = self.check_bytes(tmp_path, capsys, b"\xff\xfe" + "# T\n".encode("utf-16-le"))
        assert (code, err) == (0, "")

    def test_read_encodings_make_a_legacy_file_reliable(self, tmp_path, capsys):
        # Told to try gbk after utf-8, md-check reads the GBK file as GBK:
        # no warning, and its findings are computed over the real text.
        doc = tmp_path / "doc.md"
        doc.write_bytes("# 标题\n\n[missing](gone.md)\n".encode("gbk"))
        config = tmp_path / "test.toml"
        config.write_text(
            NO_CONVENTION + 'read_encodings = ["utf-8", "gbk"]\n', encoding="utf-8", newline="\n"
        )
        code = main(["--json", "--config", str(config), str(doc)])
        captured = capsys.readouterr()
        assert code == 1
        findings = json.loads(captured.out)["findings"]
        assert [(f["rule"], f["line"]) for f in findings] == [("reference.link-missing", 3)]
        assert captured.err == ""

    def test_anchor_targets_are_read_through_read_encodings(self, tmp_path, capsys):
        # A link target parsed on demand for anchor verification is read
        # under its own effective read encodings.
        target = tmp_path / "target.md"
        target.write_bytes("# 标题\n\n正文\n".encode("gbk"))
        doc = tmp_path / "doc.md"
        doc.write_text("[x](target.md#标题)\n", encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(NO_CONVENTION, encoding="utf-8", newline="\n")
        code = main(["--json", "--config", str(config), str(doc)])
        payload = json.loads(capsys.readouterr().out)
        assert code == 0
        assert [f["rule"] for f in payload["findings"]] == ["reference.anchor-missing"]
        config.write_text(
            TOOLS_OFF + '[global.content]\nread_encodings = ["utf-8", "gbk"]\n',
            encoding="utf-8",
            newline="\n",
        )
        code = main(["--json", "--config", str(config), str(doc)])
        payload = json.loads(capsys.readouterr().out)
        assert (code, payload["findings"]) == (0, [])


CONVENTIONS = (
    TOOLS_OFF
    + '[global.content]\nencoding_mismatch = { expected = "utf-8" }\nline_ending_mismatch = { expected = "lf" }\n'
)


class TestStorageConventions:
    def test_check_reports_both_conventions_and_format_clears_them(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_bytes(b"\xff\xfe" + "# T\r\n".encode("utf-16-le"))
        config = tmp_path / "test.toml"
        config.write_text(CONVENTIONS, encoding="utf-8", newline="\n")
        code = main(["--json", "--config", str(config), str(doc)])
        payload = json.loads(capsys.readouterr().out)
        assert code == 0  # a convention mismatch is a warning by default
        assert [
            (finding["rule"], finding["line"], finding["severity"])
            for finding in payload["findings"]
        ] == [
            ("content.encoding-mismatch", 1, "warn"),
            ("content.line-ending-mismatch", 1, "warn"),
        ]
        assert main(["format", "--config", str(config), str(doc)]) == 0
        capsys.readouterr()
        assert doc.read_bytes() == b"# T\n"
        assert main(["--config", str(config), str(doc)]) == 0
        assert "mismatch" not in capsys.readouterr().out

    def test_conventions_can_be_promoted_to_errors(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_bytes(b"# T\r\n")
        config = tmp_path / "test.toml"
        config.write_text(
            CONVENTIONS + '[global.lint.severity]\n"content.line-ending-mismatch" = "error"\n',
            encoding="utf-8",
            newline="\n",
        )
        assert main(["--config", str(config), str(doc)]) == 1


class TestLayers:
    def test_layer_selection_skips_reference(self, tmp_path, capsys):
        code, out = run(
            tmp_path,
            capsys,
            "# T\n\n[missing](gone.md)\n",
            extra_args=["--layers", "render"],
        )
        assert code == 0
        assert "link-missing" not in out

    def test_unknown_layer_is_config_error(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n", encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")
        code = main(["--layers", "render,stylez", "--config", str(config), str(doc)])
        assert code == 2
        assert "stylez" in capsys.readouterr().err

    def test_an_unknown_layer_names_the_nearest_one(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n", encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")
        code = main(["--layers", "Render", "--config", str(config), str(doc)])
        assert code == 2
        assert (
            "--layers: unknown layers ['Render'] (allowed: content, markdownlint, reference, render) "
            "— did you mean render?"
        ) in capsys.readouterr().err

    def test_no_render_skips_fence_error(self, tmp_path, capsys):
        code, _ = run(
            tmp_path,
            capsys,
            "# T\n\n```\nunclosed\n",
            extra_args=["--no-render"],
        )
        assert code == 0

    def test_no_content_skips_forbidden_word(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n\nTODO text\n", encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(
            TOOLS_OFF + '[global.content]\nforbidden_word = { ban = ["TODO"] }\n',
            encoding="utf-8",
            newline="\n",
        )
        code = main(["--no-content", "--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 0
        assert "forbidden-word" not in out


class TestJsonReport:
    def test_json_output_shape(self, tmp_path, capsys):
        code, out = run(tmp_path, capsys, "# T\n\n[missing](gone.md)\n", extra_args=["--json"])
        payload = json.loads(out)
        assert code == 1
        assert payload["summary"]["errors"] == 1
        assert payload["findings"][0]["rule"] == "reference.link-missing"
        assert payload["findings"][0]["severity"] == "error"
        assert payload["messages"] == []


class TestSeverityOverride:
    def test_rule_override_applies(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_text("# A\n\n[x](#nope)\n", encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(
            TOOLS_OFF + '[global.lint.severity]\n"reference.anchor-missing" = "error"\n',
            encoding="utf-8",
            newline="\n",
        )
        code = main(["--config", str(config), str(doc)])
        assert code == 1
        assert "anchor-missing" in capsys.readouterr().out

    def test_rule_ignore_disables_builtin_check(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n\n```\nunclosed\n", encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(
            TOOLS_OFF_LINT_LAST.replace(
                'ignore = ["markdownlint"]', 'ignore = ["markdownlint", "render.fence-unclosed"]'
            ),
            encoding="utf-8",
            newline="\n",
        )
        code = main(["--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 0
        assert "fence-unclosed" not in out
        assert "0 errors" in out


class TestLintSelection:
    def test_select_narrows_to_one_layer(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_text(
            "# T\n\n[missing](gone.md)\n\n```\nunclosed\n", encoding="utf-8", newline="\n"
        )
        config = tmp_path / "test.toml"
        config.write_text(
            TOOLS_OFF_LINT_LAST + '\nselect = ["render"]\n', encoding="utf-8", newline="\n"
        )
        code = main(["--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 1
        assert "fence-unclosed" in out
        assert "link-missing" not in out


class TestPerFileRules:
    def test_per_file_ignore_replaces_or_extends_the_global_list(self, tmp_path, capsys):
        loud = tmp_path / "loud.md"
        loud.write_text("# T\n\n```\nunclosed\n", encoding="utf-8", newline="\n")
        legacy = tmp_path / "legacy.md"
        legacy.write_text("# T\n\n```\nunclosed\n", encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        for written, legacy_findings in (
            ('ignore = ["render.fence-unclosed"]', True),
            ('ignore = { add = ["render.fence-unclosed"] }', False),
        ):
            config.write_text(
                TOOLS_OFF + f'\n[per-file."*legacy.md".lint]\n{written}\n',
                encoding="utf-8",
                newline="\n",
            )
            code = main(["--config", str(config), str(loud), str(legacy)])
            out = capsys.readouterr().out
            assert code == 1
            assert "loud.md" in out
            # A plain list replaces the global one, so markdownlint — which the
            # global table ignores — reports the legacy file's bare fence; the
            # extend form keeps the global patterns, and the file stays silent.
            assert ("legacy.md" in out) is legacy_findings
            assert "fence-unclosed" in out  # loud.md's, never legacy.md's
            if legacy_findings:
                assert "markdownlint.MD040" in out
            else:
                assert "MD040" not in out

    def test_per_file_content_required_title(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_text("# Guide\n", encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(
            TOOLS_OFF
            + '\n[per-file."*doc.md".content]\n'
            + 'required_title = { headings = [{ title = "Usage" }] }\n',
            encoding="utf-8",
            newline="\n",
        )
        code = main(["--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 0
        assert "required-title" in out
        assert "Usage" in out

    def test_config_warnings_reach_stderr_and_json_messages(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n", encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(
            TOOLS_OFF
            + '\n[global.lint.severity]\n"markdownlint.MD013" = "error"\n"MD013" = "warn"\n',
            encoding="utf-8",
            newline="\n",
        )
        code = main(["check", "--json", "--config", str(config), str(doc)])
        captured = capsys.readouterr()
        assert code == 0
        expected = (
            "warning: [global.lint].severity: 'MD013' sets markdownlint.MD013 again "
            "(already set by 'markdownlint.MD013') — the later entry wins"
        )
        assert expected in captured.err
        assert expected in json.loads(captured.out)["messages"]
        code = main(["format", "--check", "--json", "--config", str(config), str(doc)])
        captured = capsys.readouterr()
        assert code == 0
        assert expected in captured.err
        assert expected in json.loads(captured.out)["messages"]

    def test_own_rule_options_while_off_warn_once_in_check_and_format(self, tmp_path, capsys):
        docs = tmp_path / "docs"
        docs.mkdir()
        a = docs / "a.md"
        b = docs / "b.md"
        a.write_bytes(b"# A\r\n")
        b.write_bytes(b"# B\r\n")
        config = tmp_path / "test.toml"
        config.write_text(
            TOOLS_OFF
            + "\n[global.content]\nline_ending_mismatch = false\n"
            + '[per-file."*docs/*.md".content]\nline_ending_mismatch = { expected = "lf" }\n',
            encoding="utf-8",
            newline="\n",
        )
        expected = (
            'warning: [per-file."*docs/*.md".content]: line_ending_mismatch is given options '
            "but stays off — [global.content] turns it off (line_ending_mismatch = false); "
            "add enabled = true to its table, or drop the options"
        )
        code = main(["check", "--json", "--config", str(config), str(a), str(b)])
        captured = capsys.readouterr()
        assert code == 0
        payload = json.loads(captured.out)
        assert payload["findings"] == []
        assert payload["messages"] == [expected]
        assert captured.err.count(expected) == 1
        # Suppressed when the layer is excluded from the run.
        code = main(["check", "--no-content", "--config", str(config), str(a)])
        assert (code, capsys.readouterr().err) == (0, "")
        # The format flow reports the same warning and leaves the rule off.
        code = main(["format", "--check", "--json", "--config", str(config), str(a), str(b)])
        captured = capsys.readouterr()
        assert code == 0
        payload = json.loads(captured.out)
        assert payload["changed"] == []
        assert payload["messages"] == [expected]
        assert captured.err.count(expected) == 1


class TestNoDegradationContract:
    def test_markdownlint_missing_without_download_exits_two(self, tmp_path, capsys, monkeypatch):
        monkeypatch.setenv("MD_CHECK_CACHE", str(tmp_path / "empty-cache"))
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n", encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(
            """
[global.render]
math_invalid = false
mermaid_invalid = false
[global.reference]
url_unreachable = false
""",
            encoding="utf-8",
            newline="\n",
        )
        code = main(["--no-runtime-download", "--config", str(config), str(doc)])
        captured = capsys.readouterr()
        assert code == 2
        assert "markdownlint" in captured.err
        assert "mdc runtime ensure" in captured.err
        # Nothing ran in place of markdownlint: no findings were reported.
        assert captured.out == ""


class TestUsageErrors:
    def test_missing_path_exits_two(self, tmp_path, capsys):
        code = main([str(tmp_path / "absent.md")])
        assert code == 2
        assert "does not exist" in capsys.readouterr().err

    def test_bad_config_exits_two(self, tmp_path, capsys):
        config = tmp_path / "broken.toml"
        config.write_text(
            "[global.render]\nmath_invalid = 'nope'\n", encoding="utf-8", newline="\n"
        )
        code = main(["--config", str(config), str(tmp_path)])
        assert code == 2
        assert "config error" in capsys.readouterr().err
