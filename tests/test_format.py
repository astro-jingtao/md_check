"""Format-flow unit tests over temp documents, with markdownlint off.

The markdownlint-backed fix paths (in-memory fixing through the shim)
are integration tests; here the own-formatter plumbing is exercised with an
injected formatter, so nothing needs the npm runtime.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from md_check.cli import main
from md_check.config import Config, FormatConfig, PerFileRules
from md_check.document.model import Document, iter_links
import md_check.format
from md_check.format import dead_would_format
from md_check.providers.base import CheckContext
from md_check.providers.content import paragraph_joins

TOOLS_OFF = """
[global.render]
math_invalid = false
mermaid_invalid = false

[global.reference]
url_unreachable = false

[global.lint]
ignore = ["markdownlint"]

[format]
not_format = ["markdownlint"]
"""

#: The storage rules switched off, for an open ``[global.content]`` table:
#: format then writes a file back the way it was read.
STORAGE_OFF = "encoding_mismatch = false\nline_ending_mismatch = false\n"

#: Tools off and no storage convention: the baseline of the write-mode tests,
#: which write CRLF, marked, and wide-encoded files on purpose.
KEEP_STORAGE = TOOLS_OFF + "[global.content]\n" + STORAGE_OFF


def run(tmp_path, capsys, doc_text: str, extra_args: list[str] | None = None):
    """Run `mdc format` over one temp document; return (code, out, err)."""
    doc = tmp_path / "doc.md"
    doc.write_text(doc_text, encoding="utf-8", newline="\n")
    config = tmp_path / "test.toml"
    config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")
    code = main(["format", *(extra_args or []), "--config", str(config), str(doc)])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def with_formatter(monkeypatch, rule: str = "content.required-title"):
    """Inject an own formatter that appends a marker line.

    The rule is one of the table's own: a configuration file can name it in
    ``ignore``, ``would_format``, and ``not_format`` only because it is.
    """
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
            [("content.required-title", lambda doc, config: doc.text)],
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
        config.write_text(KEEP_STORAGE, encoding="utf-8", newline="\n")
        code = main(["format", "--config", str(config), str(doc)])
        assert code == 0
        assert doc.read_bytes() == b"# T\r\n\r\nbody\r\n<formatted>\r\n"

    def test_utf8_bom_preserved_across_cjk_format(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_bytes(b"\xef\xbb\xbf" + "中文a\n".encode())
        config = tmp_path / "test.toml"
        config.write_text(KEEP_STORAGE, encoding="utf-8", newline="\n")
        code = main(["format", "--config", str(config), str(doc)])
        capsys.readouterr()
        assert code == 0
        assert doc.read_bytes() == b"\xef\xbb\xbf" + "中文 a\n".encode()

    def test_utf8_bom_preserved_across_frontmatter_and_paragraph_format(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_bytes(b"\xef\xbb\xbf" + b'+++\ntitle = "T"\n+++\n\none\ntwo\n')
        config = tmp_path / "test.toml"
        config.write_text(
            PARAGRAPHS_ON + 'frontmatter_dialect = { expected = "yaml" }\n' + STORAGE_OFF,
            encoding="utf-8",
            newline="\n",
        )
        code = main(["format", "--config", str(config), str(doc)])
        capsys.readouterr()
        assert code == 0
        assert doc.read_bytes() == b"\xef\xbb\xbf---\ntitle: T\n---\n\none two\n"

    def test_utf8_bom_and_crlf_both_preserved(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_bytes(b"\xef\xbb\xbf" + "中文a\r\n中文b\r\n".encode())
        config = tmp_path / "test.toml"
        config.write_text(KEEP_STORAGE, encoding="utf-8", newline="\n")
        code = main(["format", "--config", str(config), str(doc)])
        capsys.readouterr()
        assert code == 0
        assert doc.read_bytes() == b"\xef\xbb\xbf" + "中文 a\r\n中文 b\r\n".encode()

    @pytest.mark.parametrize(
        ("codec", "bom"),
        [
            ("utf-16-le", b"\xff\xfe"),
            ("utf-16-be", b"\xfe\xff"),
            ("utf-32-le", b"\xff\xfe\x00\x00"),
            ("utf-32-be", b"\x00\x00\xfe\xff"),
        ],
    )
    def test_utf16_and_utf32_files_stay_in_their_encoding(self, tmp_path, capsys, codec, bom):
        doc = tmp_path / "doc.md"
        doc.write_bytes(bom + "中文a\r\n".encode(codec))
        config = tmp_path / "test.toml"
        config.write_text(KEEP_STORAGE, encoding="utf-8", newline="\n")
        code = main(["format", "--config", str(config), str(doc)])
        capsys.readouterr()
        assert code == 0
        assert doc.read_bytes() == bom + "中文 a\r\n".encode(codec)

    def test_cr_only_line_endings_preserved(self, tmp_path, capsys, monkeypatch):
        with_formatter(monkeypatch)
        doc = tmp_path / "doc.md"
        doc.write_bytes(b"# T\r\rbody\r")
        config = tmp_path / "test.toml"
        config.write_text(KEEP_STORAGE, encoding="utf-8", newline="\n")
        code = main(["format", "--config", str(config), str(doc)])
        assert code == 0
        assert doc.read_bytes() == b"# T\r\rbody\r<formatted>\r"

    def test_undecodable_file_is_left_as_written(self, tmp_path, capsys):
        # A CJK fix would rewrite this file; the trailing byte is not
        # UTF-8, so the text md-check holds is not the file's — no write.
        original = "中文a\n".encode() + b"\xff"
        doc = tmp_path / "doc.md"
        doc.write_bytes(original)
        config = tmp_path / "test.toml"
        config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")
        code = main(["format", "--config", str(config), str(doc)])
        captured = capsys.readouterr()
        assert code == 0
        assert captured.err == (
            f"warning: left {doc} as written — its bytes are not clean utf-8 text; "
            "a rewrite would change what the file says\n"
        )
        assert doc.read_bytes() == original

    def test_undecodable_file_is_not_a_would_reformat(self, tmp_path, capsys):
        # The preview promises what a write run keeps, so a file the write
        # run would skip is not listed — the same warning explains why.
        original = "中文a\n".encode() + b"\xff"
        doc = tmp_path / "doc.md"
        doc.write_bytes(original)
        config = tmp_path / "test.toml"
        config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")
        code = main(["format", "--check", "--config", str(config), str(doc)])
        captured = capsys.readouterr()
        assert code == 0
        assert captured.out == ""
        assert captured.err.startswith(f"warning: left {doc} as written")
        assert doc.read_bytes() == original

    def test_nul_bytes_read_as_utf8_are_undecodable(self, tmp_path, capsys, monkeypatch):
        # UTF-16 without a mark decodes as UTF-8 with NULs; a rewrite would
        # splice single-byte characters into two-byte units.
        with_formatter(monkeypatch)
        original = "[a](x.md)\n".encode("utf-16-le")
        doc = tmp_path / "doc.md"
        doc.write_bytes(original)
        config = tmp_path / "test.toml"
        config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")
        code = main(["format", "--config", str(config), str(doc)])
        assert code == 0
        assert "left" in capsys.readouterr().err
        assert doc.read_bytes() == original

    def test_clean_bom_file_not_rewritten_and_check_exits_zero(self, tmp_path, capsys):
        original = b"\xef\xbb\xbf# T\n\nbody\n"
        doc = tmp_path / "doc.md"
        doc.write_bytes(original)
        config = tmp_path / "test.toml"
        config.write_text(KEEP_STORAGE, encoding="utf-8", newline="\n")
        code = main(["format", "--check", "--config", str(config), str(doc)])
        assert code == 0
        assert capsys.readouterr().out == ""
        assert doc.read_bytes() == original

    def format_bytes(self, tmp_path, capsys, data: bytes, config_text: str = KEEP_STORAGE):
        """Run format over one file's bytes; return (code, stdout, stderr, bytes after)."""
        doc = tmp_path / "doc.md"
        doc.write_bytes(data)
        config = tmp_path / "test.toml"
        config.write_text(config_text, encoding="utf-8", newline="\n")
        code = main(["format", "--config", str(config), str(doc)])
        captured = capsys.readouterr()
        return code, captured.out, captured.err, doc.read_bytes()

    def test_mixed_line_endings_write_back_as_crlf(self, tmp_path, capsys):
        # Any CRLF in the file spells CRLF for the whole write-back.
        code, _, _, after = self.format_bytes(
            tmp_path, capsys, b"one\r\ntwo\nthree\r\n", PARAGRAPHS_ON + STORAGE_OFF
        )
        assert (code, after) == (0, b"one two three\r\n")

    def test_lone_cr_among_lf_lines_writes_back_as_lf(self, tmp_path, capsys):
        # A stray CR among LF lines is the line ending CommonMark takes it
        # for; the file's own style is LF, and the write-back spells LF.
        code, _, _, after = self.format_bytes(
            tmp_path, capsys, b"one\rtwo\nthree\n", PARAGRAPHS_ON + STORAGE_OFF
        )
        assert (code, after) == (0, b"one two three\n")

    def test_utf16be_with_cr_only_line_endings_through_every_formatter(self, tmp_path, capsys):
        # Frontmatter repair, paragraph join, and CJK spacing all rewrite
        # the decoded text; the file stays UTF-16BE with CR line endings.
        original = b"\xfe\xff" + '+++\rtitle = "T"\r+++\r\r中文a\r\rone\rtwo\r'.encode("utf-16-be")
        cfg = PARAGRAPHS_ON + 'frontmatter_dialect = { expected = "yaml" }\n' + STORAGE_OFF
        code, _, _, after = self.format_bytes(tmp_path, capsys, original, cfg)
        expected = b"\xfe\xff" + "---\rtitle: T\r---\r\r中文 a\r\rone two\r".encode("utf-16-be")
        assert (code, after) == (0, expected)

    def test_bom_and_missing_final_newline_both_preserved(self, tmp_path, capsys):
        original = b"\xff\xfe\x00\x00" + "中文a".encode("utf-32-le")
        code, _, _, after = self.format_bytes(tmp_path, capsys, original)
        assert (code, after) == (0, b"\xff\xfe\x00\x00" + "中文 a".encode("utf-32-le"))

    def test_legacy_encoded_file_with_a_pending_fix_is_left_as_written(self, tmp_path, capsys):
        # GBK bytes are not UTF-8: the rules ran over replacement characters,
        # and a paragraph join they ask for is not the file's text — no write.
        original = "# T\n\n中文第一行\n中文第二行\n".encode("gbk")
        code, _, err, after = self.format_bytes(tmp_path, capsys, original, PARAGRAPHS_ON)
        assert code == 0
        assert err == (
            f"warning: left {tmp_path / 'doc.md'} as written — its bytes are not clean "
            "utf-8 text; a rewrite would change what the file says\n"
        )
        assert after == original

    def test_undecodable_marked_file_is_left_as_written_naming_its_codec(self, tmp_path, capsys):
        # The unpaired surrogate makes the UTF-16LE file undecodable, so the
        # pending CJK fix is not written, and the warning names the codec.
        original = b"\xff\xfe" + "中文a\n".encode("utf-16-le") + b"\x00\xd8"
        code, _, err, after = self.format_bytes(tmp_path, capsys, original)
        assert code == 0
        assert err == (
            f"warning: left {tmp_path / 'doc.md'} as written — its bytes are not clean "
            "utf-16-le text; a rewrite would change what the file says\n"
        )
        assert after == original

    def test_preview_modes_see_a_utf16_file_like_any_other(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        original = b"\xff\xfe" + "中文a\r\n".encode("utf-16-le")
        doc.write_bytes(original)
        config = tmp_path / "test.toml"
        config.write_text(KEEP_STORAGE, encoding="utf-8", newline="\n")
        code = main(["format", "--check", "--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 1
        assert out == f"would reformat: {doc}\n"
        code = main(["format", "--diff", "--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 1
        assert "-中文a" in out
        assert "+中文 a" in out
        assert doc.read_bytes() == original


class TestStorageConventions:
    """A declared encoding or line-ending convention is what format writes:
    every file the convention's rule reports is written the convention's
    way, storage alone included; an ignored rule keeps the file as written."""

    UTF8_LF = (
        TOOLS_OFF
        + '[global.content]\nencoding_mismatch = { expected = "utf-8" }\nline_ending_mismatch = { expected = "lf" }\n'
    )
    # Only an encoding is declared: the line ending stays the file's own.
    UTF16_BOM = (
        TOOLS_OFF
        + '[global.content]\nencoding_mismatch = { expected = "utf-16-le-bom" }\nline_ending_mismatch = false\n'
    )
    UTF16 = (
        TOOLS_OFF
        + '[global.content]\nencoding_mismatch = { expected = "utf-16-le" }\nline_ending_mismatch = false\n'
    )
    CRLF = TOOLS_OFF + '[global.content]\nline_ending_mismatch = { expected = "crlf" }\n'
    GBK_READ = '[global.content]\nread_encodings = ["utf-8", "gbk"]\n'

    def format_bytes(
        self, tmp_path, capsys, data: bytes, config_text: str, *extra_args: str
    ) -> tuple[int, str, str, bytes]:
        """Run format over one file's bytes; return (code, stdout, stderr, bytes after)."""
        doc = tmp_path / "doc.md"
        doc.write_bytes(data)
        config = tmp_path / "test.toml"
        config.write_text(config_text, encoding="utf-8", newline="\n")
        code = main(["format", *extra_args, "--config", str(config), str(doc)])
        captured = capsys.readouterr()
        return code, captured.out, captured.err, doc.read_bytes()

    def test_utf16_crlf_file_becomes_utf8_lf(self, tmp_path, capsys):
        data = b"\xff\xfe" + "# T\r\n\r\nbody\r\n".encode("utf-16-le")
        code, _, err, after = self.format_bytes(tmp_path, capsys, data, self.UTF8_LF)
        assert (code, after) == (0, b"# T\n\nbody\n")
        assert "reformatted 1 file" in err

    def test_utf8_bom_is_stripped_and_crlf_becomes_lf(self, tmp_path, capsys):
        code, _, _, after = self.format_bytes(
            tmp_path, capsys, b"\xef\xbb\xbf# T\r\nbody\r\n", self.UTF8_LF
        )
        assert (code, after) == (0, b"# T\nbody\n")

    def test_utf8_file_becomes_utf16_with_its_mark(self, tmp_path, capsys):
        # The line ending stays the file's own: only an encoding is declared.
        code, _, _, after = self.format_bytes(tmp_path, capsys, b"# T\r\n", self.UTF16_BOM)
        assert (code, after) == (0, b"\xff\xfe" + "# T\r\n".encode("utf-16-le"))

    def test_utf8_file_becomes_mark_less_utf16(self, tmp_path, capsys):
        code, _, _, after = self.format_bytes(tmp_path, capsys, b"# T\r\n", self.UTF16)
        assert (code, after) == (0, "# T\r\n".encode("utf-16-le"))

    def test_marked_utf8_file_conforms_to_utf8_bom_and_is_untouched(self, tmp_path, capsys):
        data = b"\xef\xbb\xbf# T\r\n"
        config = (
            TOOLS_OFF
            + '[global.content]\nencoding_mismatch = { expected = "utf-8-bom" }\nline_ending_mismatch = false\n'
        )
        code, _, err, after = self.format_bytes(tmp_path, capsys, data, config)
        assert (code, err, after) == (0, "", data)

    def test_ascii_file_under_an_ascii_superset_convention_is_not_rewritten(self, tmp_path, capsys):
        # Pure ASCII is the same bytes in gbk as in utf-8: nothing to convert.
        data = b"# T\r\n\r\nbody\r\n"
        config = (
            TOOLS_OFF
            + '[global.content]\nencoding_mismatch = { expected = "gbk" }\nline_ending_mismatch = false\n'
        )
        code, out, err, after = self.format_bytes(tmp_path, capsys, data, config, "--check")
        assert (code, out, err, after) == (0, "", "", data)

    def test_text_the_convention_cannot_carry_is_left_as_written(self, tmp_path, capsys):
        # The emoji has no gbk spelling: the file is flagged by check, and
        # format refuses the conversion it cannot spell, saying why.
        data = "# T\r\n\r\ntitle \U0001f600\r\n".encode()
        config = (
            TOOLS_OFF
            + '[global.content]\nencoding_mismatch = { expected = "gbk" }\nline_ending_mismatch = false\n'
        )
        code, _, err, after = self.format_bytes(tmp_path, capsys, data, config)
        assert (code, after) == (0, data)
        assert err == (
            f"warning: left {tmp_path / 'doc.md'} as written — its text holds '\U0001f600', "
            "which gbk cannot write; a rewrite would lose what the file says\n"
        )
        assert main(["--config", str(tmp_path / "test.toml"), str(tmp_path / "doc.md")]) == 0
        assert "content.encoding-mismatch" in capsys.readouterr().out

    def test_off_rules_convert_nothing(self, tmp_path, capsys):
        # No storage convention: nothing is checked and nothing is converted,
        # a marked, CRLF, UTF-16 file included.
        data = b"\xff\xfe" + "# T\r\n".encode("utf-16-le")
        code, out, err, after = self.format_bytes(tmp_path, capsys, data, KEEP_STORAGE, "--check")
        assert (code, out, err, after) == (0, "", "", data)
        assert main(["--config", str(tmp_path / "test.toml"), str(tmp_path / "doc.md")]) == 0
        assert "mismatch" not in capsys.readouterr().out

    def test_cr_only_file_becomes_lf(self, tmp_path, capsys):
        code, _, _, after = self.format_bytes(tmp_path, capsys, b"# T\r\rbody\r", self.UTF8_LF)
        assert (code, after) == (0, b"# T\n\nbody\n")

    def test_mixed_endings_are_written_the_conventions_way(self, tmp_path, capsys):
        code, _, err, after = self.format_bytes(tmp_path, capsys, b"a\r\nb\n", self.CRLF)
        assert (code, after, "reformatted 1 file" in err) == (0, b"a\r\nb\r\n", True)

    def test_mixed_endings_without_a_convention_are_left_alone(self, tmp_path, capsys):
        # The line-ending rule is off, so nothing reports the file and format
        # has nothing to fix.
        data = b"a\r\nb\n"
        code, _, err, after = self.format_bytes(tmp_path, capsys, data, KEEP_STORAGE)
        assert (code, err, after) == (0, "", data)

    def test_diff_states_the_unified_line_endings_of_a_mixed_file(self, tmp_path, capsys):
        # No line-ending rule reports the mixed file (it is off), yet the
        # text change spells it CRLF throughout: --diff says so above the
        # hunk, whose removed lines keep each line's ending as stored.
        code, out, _, after = self.format_bytes(
            tmp_path, capsys, b"one\r\ntwo\nthree\r\n", PARAGRAPHS_ON + STORAGE_OFF, "--diff"
        )
        doc = tmp_path / "doc.md"
        assert code == 1
        assert out == (
            f"{doc}: utf-8, mixed lf and crlf line endings -> utf-8, crlf line endings\n"
            f"--- {doc}\n+++ {doc}\n@@ -1,3 +1 @@\n-one\r\n-two\n-three\r\n+one two three\r\n"
        )
        assert after == b"one\r\ntwo\nthree\r\n"

    def test_diff_is_silent_about_line_endings_of_a_consistent_file(self, tmp_path, capsys):
        code, out, _, _ = self.format_bytes(
            tmp_path, capsys, b"one\ntwo\n", PARAGRAPHS_ON, "--diff"
        )
        doc = tmp_path / "doc.md"
        assert code == 1
        assert out.startswith(f"--- {doc}\n")

    def test_conforming_file_is_not_touched(self, tmp_path, capsys):
        data = "# Título\n\nbody 中文 a\n".encode()
        code, _, err, after = self.format_bytes(tmp_path, capsys, data, self.UTF8_LF)
        assert (code, err, after) == (0, "", data)

    def test_storage_only_change_is_previewed_like_a_text_change(self, tmp_path, capsys):
        data = b"# T\r\n\r\nbody\r\n"
        code, out, _, after = self.format_bytes(tmp_path, capsys, data, self.UTF8_LF, "--check")
        assert (code, after) == (1, data)
        assert out == f"would reformat: {tmp_path / 'doc.md'}\n"
        code, out, _, after = self.format_bytes(tmp_path, capsys, data, self.UTF8_LF, "--diff")
        assert (code, after) == (1, data)
        doc = tmp_path / "doc.md"
        # The report ends with its own last line: no blank line after it.
        # Only the line endings change, so the hunk covers every line, as
        # git diff prints a byte change.
        assert out == (
            f"{doc}: utf-8, crlf line endings -> utf-8, lf line endings\n"
            f"--- {doc}\n+++ {doc}\n@@ -1,3 +1,3 @@\n-# T\r\n-\r\n-body\r\n+# T\n+\n+body\n"
        )

    def test_diff_names_the_storage_change_above_the_text_diff(self, tmp_path, capsys):
        data = b"\xff\xfe" + "中文a\r\n".encode("utf-16-le")
        code, out, _, _ = self.format_bytes(tmp_path, capsys, data, self.UTF8_LF, "--diff")
        doc = tmp_path / "doc.md"
        assert code == 1
        assert out == (
            f"{doc}: utf-16-le with a byte-order mark, crlf line endings -> utf-8, lf line endings\n"
            f"--- {doc}\n+++ {doc}\n@@ -1 +1 @@\n-中文a\r\n+中文 a\n"
        )

    def test_diff_names_a_mixed_file_spelled_one_way(self, tmp_path, capsys):
        code, out, _, _ = self.format_bytes(tmp_path, capsys, b"a\r\nb\n", self.CRLF, "--diff")
        doc = tmp_path / "doc.md"
        assert (code, out) == (
            1,
            f"{doc}: utf-8, mixed lf and crlf line endings -> utf-8, crlf line endings\n"
            f"--- {doc}\n+++ {doc}\n@@ -1,2 +1,2 @@\n a\r\n-b\n+b\r\n",
        )

    def test_conversion_composes_with_the_own_formatters(self, tmp_path, capsys):
        data = b"\xfe\xff" + '+++\rtitle = "T"\r+++\r\r中文a\r\rone\rtwo\r'.encode("utf-16-be")
        config = (
            self.UTF8_LF
            + 'paragraph_multiline = true\nfrontmatter_dialect = { expected = "yaml" }\n'
        )
        code, _, _, after = self.format_bytes(tmp_path, capsys, data, config)
        assert (code, after) == (0, "---\ntitle: T\n---\n\n中文 a\n\none two\n".encode())

    def test_ignored_rules_keep_the_file_as_written(self, tmp_path, capsys):
        config = (
            "[global.render]\nmath_invalid = false\nmermaid_invalid = false\n"
            "[global.reference]\nurl_unreachable = false\n"
            "[global.lint]\n"
            'ignore = ["markdownlint", "content.encoding-mismatch", "content.line-ending-mismatch"]\n'
            '[format]\nnot_format = ["markdownlint"]\n'
            '[global.content]\nencoding_mismatch = { expected = "utf-8" }\nline_ending_mismatch = { expected = "lf" }\n'
        )
        data = b"\xff\xfe" + "# T\r\n".encode("utf-16-le")
        code, _, err, after = self.format_bytes(tmp_path, capsys, data, config)
        assert (code, err, after) == (0, "", data)

    def test_not_format_vetoes_the_conversion_while_check_reports(self, tmp_path, capsys):
        config = (
            CHECKS_OFF + '[format]\nnot_format = ["markdownlint", "content.encoding-mismatch"]\n'
            '[global.content]\nencoding_mismatch = { expected = "utf-8" }\nline_ending_mismatch = { expected = "lf" }\n'
        )
        data = b"\xff\xfe" + "# T\r\n".encode("utf-16-le")
        # The encoding veto keeps codec and mark; the line ending still converts.
        code, _, _, after = self.format_bytes(tmp_path, capsys, data, config)
        assert (code, after) == (0, b"\xff\xfe" + "# T\n".encode("utf-16-le"))
        doc = tmp_path / "doc.md"
        assert main(["--config", str(tmp_path / "test.toml"), str(doc)]) == 0
        out = capsys.readouterr().out
        assert "content.encoding-mismatch" in out  # the check keeps reporting
        assert "content.line-ending-mismatch" not in out  # fixed, hence gone

    def test_not_format_vetoes_the_line_ending_fix_while_check_reports(self, tmp_path, capsys):
        # The content key is the check's convention; whether format acts on
        # the finding is [format]'s decision, per rule.
        config = (
            TOOLS_OFF.replace(
                'not_format = ["markdownlint"]',
                'not_format = ["markdownlint", "content.line-ending-mismatch"]',
            )
            + '[global.content]\nline_ending_mismatch = { expected = "lf" }\n'
        )
        (tmp_path / "test.toml").write_text(config, encoding="utf-8", newline="\n")
        doc = tmp_path / "doc.md"
        doc.write_bytes("中文a\r\n".encode())
        assert main(["format", "--config", str(tmp_path / "test.toml"), str(doc)]) == 0
        assert doc.read_bytes() == "中文 a\r\n".encode()  # the text fixed, CRLF kept
        assert main(["--config", str(tmp_path / "test.toml"), str(doc)]) == 0
        assert "content.line-ending-mismatch" in capsys.readouterr().out

    def test_gbk_file_is_transcoded_into_the_convention(self, tmp_path, capsys):
        # Told how to read the legacy file, format converts it to utf-8:
        # the own formatters' text fix rides along, the line ending stays.
        data = "# 标题\r\n\r\n正文a\r\n".encode("gbk")
        config = (
            TOOLS_OFF
            + self.GBK_READ
            + 'encoding_mismatch = { expected = "utf-8" }\nline_ending_mismatch = false\n'
        )
        code, _, err, after = self.format_bytes(tmp_path, capsys, data, config)
        assert (code, after) == (0, "# 标题\r\n\r\n正文 a\r\n".encode())
        assert "reformatted 1 file" in err
        code, out, _, _ = self.format_bytes(tmp_path, capsys, data, config, "--diff")
        doc = tmp_path / "doc.md"
        assert code == 1
        assert out.startswith(f"{doc}: gbk, crlf line endings -> utf-8, crlf line endings\n")

    def test_transcoding_needs_the_read_encoding(self, tmp_path, capsys):
        # Without read_encodings the GBK file is undecodable: flagged, never converted.
        data = "中文a\r\n".encode("gbk")
        config = TOOLS_OFF + '[global.content]\nencoding_mismatch = { expected = "utf-8" }\n'
        code, _, err, after = self.format_bytes(tmp_path, capsys, data, config)
        assert (code, after) == (0, data)
        assert err.startswith(
            f"warning: left {tmp_path / 'doc.md'} as written — its bytes are not clean utf-8 text"
        )

    def test_not_format_keeps_a_legacy_file_in_its_encoding_while_fixing_its_text(
        self, tmp_path, capsys
    ):
        data = "中文a\r\n".encode("gbk")
        config = (
            TOOLS_OFF.replace(
                'not_format = ["markdownlint"]',
                'not_format = ["markdownlint", "content.encoding-mismatch"]',
            )
            + self.GBK_READ
            + 'encoding_mismatch = { expected = "utf-8" }\nline_ending_mismatch = false\n'
        )
        code, _, _, after = self.format_bytes(tmp_path, capsys, data, config)
        assert (code, after) == (0, "中文 a\r\n".encode("gbk"))
        assert main(["--config", str(tmp_path / "test.toml"), str(tmp_path / "doc.md")]) == 0
        assert "content.encoding-mismatch" in capsys.readouterr().out

    def test_a_legacy_directory_conforms_to_its_own_convention(self, tmp_path, capsys):
        config = (
            TOOLS_OFF
            + self.GBK_READ
            + '[per-file."*legacy.md".content]\nencoding_mismatch = { expected = "gbk" }\n'
            'line_ending_mismatch = { expected = "crlf" }\n'
        )
        legacy = tmp_path / "legacy.md"
        legacy.write_bytes("中文a\r\n".encode("gbk"))
        config_path = tmp_path / "test.toml"
        config_path.write_text(config, encoding="utf-8", newline="\n")
        assert main(["--config", str(config_path), str(legacy)]) == 0
        assert "mismatch" not in capsys.readouterr().out
        assert main(["format", "--config", str(config_path), str(legacy)]) == 0
        # The text is fixed in place; the storage stays GBK.
        assert legacy.read_bytes() == "中文 a\r\n".encode("gbk")

    def test_a_file_no_read_encoding_reads_is_left_as_written(self, tmp_path, capsys):
        # 0xB1 is one half-width katakana in Shift_JIS: utf-8 rejects it,
        # gbk wants a second byte. A paragraph join is pending, but the
        # text is not the file's — no write, and the warning names the chain.
        data = "one\ntwo\nｱ\n".encode("shift_jis")
        config = (
            TOOLS_OFF
            + self.GBK_READ
            + 'encoding_mismatch = { expected = "utf-8" }\nparagraph_multiline = true\n'
        )
        code, out, err, after = self.format_bytes(tmp_path, capsys, data, config, "--check")
        assert (code, out, after) == (0, "", data)
        assert err == (
            f"warning: left {tmp_path / 'doc.md'} as written — its bytes are not text in any read "
            "encoding (tried utf-8, gbk); a rewrite would change what the file says\n"
        )

    def test_per_file_convention_leaves_the_legacy_directory_its_own(self, tmp_path, capsys):
        config = (
            self.UTF8_LF
            + '[per-file."*legacy.md".content]\nline_ending_mismatch = { expected = "crlf" }\n'
        )
        legacy = tmp_path / "legacy.md"
        legacy.write_bytes(b"\xff\xfe" + "# L\r\n".encode("utf-16-le"))
        main_doc = tmp_path / "main.md"
        main_doc.write_bytes(b"\xff\xfe" + "# M\r\n".encode("utf-16-le"))
        config_path = tmp_path / "test.toml"
        config_path.write_text(config, encoding="utf-8", newline="\n")
        code = main(["format", "--config", str(config_path), str(legacy), str(main_doc)])
        assert code == 0
        # Both files become UTF-8; only the main one gives up CRLF.
        assert legacy.read_bytes() == b"# L\r\n"
        assert main_doc.read_bytes() == b"# M\n"

    def test_undecodable_file_is_flagged_but_never_converted(self, tmp_path, capsys):
        original = "中文a\n".encode() + b"\xff"
        code, _, err, after = self.format_bytes(tmp_path, capsys, original, self.UTF8_LF)
        assert code == 0
        assert err.startswith(f"warning: left {tmp_path / 'doc.md'} as written")
        assert after == original

    def test_converted_file_is_clean_afterwards(self, tmp_path, capsys):
        data = b"\xef\xbb\xbf# T\r\n\r\nbody\r\n"
        doc = tmp_path / "doc.md"
        doc.write_bytes(data)
        config_path = tmp_path / "test.toml"
        config_path.write_text(self.UTF8_LF, encoding="utf-8", newline="\n")
        assert main(["format", "--config", str(config_path), str(doc)]) == 0
        capsys.readouterr()
        assert main(["format", "--check", "--config", str(config_path), str(doc)]) == 0
        capsys.readouterr()
        assert main(["check", "--config", str(config_path), str(doc)]) == 0
        assert "encoding-mismatch" not in capsys.readouterr().out


class TestPreviewModes:
    def test_check_reports_and_keeps_file(self, tmp_path, capsys, monkeypatch):
        with_formatter(monkeypatch)
        original = b"# T\n"
        doc = tmp_path / "doc.md"
        doc.write_bytes(original)
        config = tmp_path / "test.toml"
        config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")
        code = main(["format", "--check", "--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 1
        assert f"would reformat: {doc}" in out
        assert doc.read_bytes() == original

    def test_check_clean_document_exits_zero(self, tmp_path, capsys, monkeypatch):
        monkeypatch.setattr(
            md_check.format,
            "OWN_FORMATTERS",
            [("content.required-title", lambda doc, config: doc.text)],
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
        config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")
        code = main(["format", "--diff", "--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 1
        assert "@@ -1 +1,2 @@" in out
        assert "+<formatted>" in out
        assert doc.read_bytes() == original

    def test_diff_lines_are_lf_delimited_only(self, tmp_path, capsys, monkeypatch):
        # U+2028 inside a line is no line ending: the hunk counts one line
        # before and two after, and the untouched line stays one context line.
        with_formatter(monkeypatch)
        doc = tmp_path / "doc.md"
        doc.write_bytes("a\u2028b\n".encode("utf-8"))
        config = tmp_path / "test.toml"
        config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")
        code = main(["format", "--diff", "--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 1
        assert "@@ -1 +1,2 @@" in out
        assert "\n a\u2028b\n+<formatted>\n" in out

    def test_diff_is_shaped_like_git_diff(self, tmp_path, capsys, monkeypatch):
        # One report per file, back to back as git diff prints them, and the
        # output closes on the last diff line \u2014 no blank line after it.
        with_formatter(monkeypatch)
        first, second = tmp_path / "a.md", tmp_path / "b.md"
        for doc in (first, second):
            doc.write_bytes(b"# T\n")
        config = tmp_path / "test.toml"
        config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")
        code = main(["format", "--diff", "--config", str(config), str(first), str(second)])
        out = capsys.readouterr().out
        assert code == 1
        assert out == (
            f"--- {first}\n+++ {first}\n@@ -1 +1,2 @@\n # T\n+<formatted>\n"
            f"--- {second}\n+++ {second}\n@@ -1 +1,2 @@\n # T\n+<formatted>\n"
        )

    def test_diff_marks_a_last_line_without_a_newline(self, tmp_path, capsys, monkeypatch):
        # git's marker after a last line that carries no newline: without
        # it git apply reads the line as terminated and rejects the patch.
        with_formatter(monkeypatch)
        doc = tmp_path / "doc.md"
        doc.write_bytes(b"# T")
        config = tmp_path / "test.toml"
        config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")
        code = main(["format", "--diff", "--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 1
        assert out == (
            f"--- {doc}\n+++ {doc}\n@@ -1 +1 @@\n-# T\n"
            "\\ No newline at end of file\n+# T<formatted>\n"
        )

    def test_patch_headers_name_the_path_relative_to_the_working_directory(
        self, tmp_path, capsys, monkeypatch
    ):
        # git apply resolves a patch's paths against the working directory
        # and refuses an absolute one, so the header spells the document
        # the way git diff does; a document outside it keeps its display path.
        with_formatter(monkeypatch)
        project = tmp_path / "project"
        project.mkdir()
        (project / "doc.md").write_bytes(b"# T\n")
        config = tmp_path / "test.toml"
        config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")
        monkeypatch.chdir(project)
        code = main(["format", "--diff", "--config", str(config), str(Path(".") / "doc.md")])
        out = capsys.readouterr().out
        assert code == 1
        assert out == "--- doc.md\n+++ doc.md\n@@ -1 +1,2 @@\n # T\n+<formatted>\n"
        outside = tmp_path / "outside.md"
        outside.write_bytes(b"# T\n")
        code = main(["format", "--diff", "--config", str(config), str(outside)])
        assert code == 1
        assert f"--- {outside}\n" in capsys.readouterr().out

    def test_check_and_diff_are_mutually_exclusive(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n", encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(TOOLS_OFF, encoding="utf-8", newline="\n")
        with pytest.raises(SystemExit) as excinfo:
            main(["format", "--check", "--diff", "--config", str(config), str(doc)])
        assert excinfo.value.code == 2


class TestJsonReport:
    """`--json` is the report's other encoding, for every mode: the same
    changed documents the text modes name, each with its storage note and
    under `--diff` its patch, next to the run's warnings verbatim; what
    format does and the exit codes stay the same."""

    def run_json(self, tmp_path, capsys, data: bytes, config: str, *extra_args: str):
        """Run `mdc format --json` over one file's bytes; return (code,
        payload, stderr, bytes after)."""
        doc = tmp_path / "doc.md"
        doc.write_bytes(data)
        config_path = tmp_path / "test.toml"
        config_path.write_text(config, encoding="utf-8", newline="\n")
        code = main(["format", "--json", *extra_args, "--config", str(config_path), str(doc)])
        captured = capsys.readouterr()
        return code, json.loads(captured.out), captured.err, doc.read_bytes()

    def test_write_mode_lists_the_files_it_rewrote(self, tmp_path, capsys, monkeypatch):
        with_formatter(monkeypatch)
        code, payload, err, after = self.run_json(tmp_path, capsys, b"# T\n", TOOLS_OFF)
        doc = tmp_path / "doc.md"
        assert (code, after) == (0, b"# T\n<formatted>\n")
        assert payload == {"changed": [{"file": str(doc)}], "messages": []}
        assert err == ""  # the list says what "reformatted 1 file" said

    def test_check_mode_lists_the_files_it_would_change(self, tmp_path, capsys, monkeypatch):
        with_formatter(monkeypatch)
        code, payload, _, after = self.run_json(tmp_path, capsys, b"# T\n", TOOLS_OFF, "--check")
        doc = tmp_path / "doc.md"
        assert (code, after) == (1, b"# T\n")
        assert payload == {"changed": [{"file": str(doc)}], "messages": []}

    def test_diff_mode_carries_the_patch_per_file(self, tmp_path, capsys, monkeypatch):
        # The patch is the text the text mode prints, headers and all.
        with_formatter(monkeypatch)
        code, payload, _, after = self.run_json(tmp_path, capsys, b"# T\n", TOOLS_OFF, "--diff")
        doc = tmp_path / "doc.md"
        assert (code, after) == (1, b"# T\n")
        assert payload == {
            "changed": [
                {
                    "file": str(doc),
                    "diff": f"--- {doc}\n+++ {doc}\n@@ -1 +1,2 @@\n # T\n+<formatted>\n",
                }
            ],
            "messages": [],
        }

    def test_storage_note_names_a_transcoding(self, tmp_path, capsys):
        data = "# 标题\r\n\r\n正文a\r\n".encode("gbk")
        config = (
            TOOLS_OFF
            + TestStorageConventions.GBK_READ
            + 'encoding_mismatch = { expected = "utf-8" }\nline_ending_mismatch = false\n'
        )
        code, payload, _, after = self.run_json(tmp_path, capsys, data, config, "--check")
        assert (code, after) == (1, data)
        assert payload["changed"] == [
            {
                "file": str(tmp_path / "doc.md"),
                "storage": "gbk, crlf line endings -> utf-8, crlf line endings",
            }
        ]

    def test_storage_note_names_the_one_way_spelling_of_a_mixed_file(self, tmp_path, capsys):
        # A text change spells a mixed file's line endings one way; no
        # patch-only entry would say so.
        data = b"one\r\ntwo\nthree\r\n"
        code, payload, _, _ = self.run_json(
            tmp_path, capsys, data, PARAGRAPHS_ON + STORAGE_OFF, "--diff"
        )
        doc = tmp_path / "doc.md"
        assert code == 1
        assert payload["changed"] == [
            {
                "file": str(doc),
                "storage": "utf-8, mixed lf and crlf line endings -> utf-8, crlf line endings",
                "diff": (
                    f"--- {doc}\n+++ {doc}\n@@ -1,3 +1 @@\n"
                    "-one\r\n-two\n-three\r\n+one two three\r\n"
                ),
            }
        ]

    def test_a_conforming_file_carries_no_storage_note(self, tmp_path, capsys):
        data = "中文a\n".encode()
        code, payload, _, after = self.run_json(
            tmp_path, capsys, data, TestStorageConventions.UTF8_LF, "--check"
        )
        assert (code, after) == (1, data)
        assert payload["changed"] == [{"file": str(tmp_path / "doc.md")}]

    def test_a_file_left_as_written_is_a_warning_not_a_change(self, tmp_path, capsys):
        # The undecodable file never enters `changed`; the warning naming
        # it reaches the report and stderr alike.
        data = "中文a\n".encode() + b"\xff"
        code, payload, err, after = self.run_json(
            tmp_path, capsys, data, TestStorageConventions.UTF8_LF, "--check"
        )
        warning = (
            f"warning: left {tmp_path / 'doc.md'} as written — its bytes are not clean utf-8 "
            "text; a rewrite would change what the file says"
        )
        assert (code, after) == (0, data)
        assert payload == {"changed": [], "messages": [warning]}
        assert err == warning + "\n"

    def test_nothing_to_change_is_an_empty_report(self, tmp_path, capsys, monkeypatch):
        monkeypatch.setattr(
            md_check.format,
            "OWN_FORMATTERS",
            [("content.required-title", lambda doc, config: doc.text)],
        )
        code, payload, err, _ = self.run_json(tmp_path, capsys, b"# T\n", TOOLS_OFF)
        assert (code, payload, err) == (0, {"changed": [], "messages": []}, "")


class TestConfig:
    def test_unknown_format_key_is_config_error(self, tmp_path, capsys):
        config = tmp_path / "bad.toml"
        config.write_text("[format]\nnope = true\n", encoding="utf-8", newline="\n")
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n", encoding="utf-8", newline="\n")
        code = main(["format", "--config", str(config), str(doc)])
        assert code == 2
        assert "unknown keys" in capsys.readouterr().err


class TestFrontmatterRepair:
    """format rewrites a misdialected frontmatter block in the project's
    expected dialect (YAML by default); a block already valid in the expected
    dialect is left byte-identical, and an off rule leaves every block
    untouched."""

    YAML = '[global.content]\nfrontmatter_dialect = { expected = "yaml" }\n'

    def repair(self, tmp_path, capsys, doc_text: str, config_extra: str = ""):
        doc = tmp_path / "doc.md"
        doc.write_text(doc_text, encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(TOOLS_OFF + config_extra, encoding="utf-8", newline="\n")
        code = main(["format", "--config", str(config), str(doc)])
        captured = capsys.readouterr()
        return code, captured.err, doc.read_text(encoding="utf-8")

    def test_the_default_expects_yaml(self, tmp_path, capsys):
        yaml_block = "---\ntitle: T\n---\nbody\n"
        for original in ('+++\ntitle = "T"\n+++\nbody\n', '---\n{"title": "T"}\n---\nbody\n'):
            code, err, text = self.repair(tmp_path, capsys, original)
            assert (code, text) == (0, yaml_block)
            assert err == "reformatted 1 file\n"
        code, err, text = self.repair(tmp_path, capsys, yaml_block)
        assert (code, err, text) == (0, "", yaml_block)

    def test_an_off_rule_leaves_every_dialect_untouched(self, tmp_path, capsys):
        for original in (
            '+++\ntitle = "T"\n+++\nbody\n',
            '---\n{"title": "T"}\n---\nbody\n',
            "---\ntitle: T\n---\nbody\n",
        ):
            code, err, text = self.repair(
                tmp_path, capsys, original, "[global.content]\nfrontmatter_dialect = false\n"
            )
            assert (code, err, text) == (0, "", original)

    def test_toml_body_under_yaml_fences_becomes_yaml(self, tmp_path, capsys):
        code, _, text = self.repair(tmp_path, capsys, '---\ntitle = "T"\n---\n\n# H\n', self.YAML)
        assert code == 0
        assert text == "---\ntitle: T\n---\n\n# H\n"

    def test_toml_block_in_yaml_project_becomes_yaml_fences(self, tmp_path, capsys):
        code, _, text = self.repair(tmp_path, capsys, '+++\ntitle = "T"\n+++\nbody\n', self.YAML)
        assert code == 0
        assert text == "---\ntitle: T\n---\nbody\n"

    def test_json_block_in_yaml_project_becomes_yaml(self, tmp_path, capsys):
        code, _, text = self.repair(tmp_path, capsys, '---\n{"title": "T"}\n---\nbody\n', self.YAML)
        assert code == 0
        assert text == "---\ntitle: T\n---\nbody\n"
        # Idempotent: a second pass leaves the YAML block untouched.
        code, err, again = self.repair(tmp_path, capsys, text, self.YAML)
        assert (code, err, again) == (0, "", text)

    def test_empty_toml_block_in_yaml_project_becomes_empty_yaml_and_settles(
        self, tmp_path, capsys
    ):
        code, _, text = self.repair(tmp_path, capsys, "+++\n+++\nbody\n", self.YAML)
        assert code == 0
        assert text == "---\n---\nbody\n"
        code, err, again = self.repair(tmp_path, capsys, text, self.YAML)
        assert (code, err, again) == (0, "", text)

    def test_yaml_block_in_toml_project_becomes_toml(self, tmp_path, capsys):
        code, _, text = self.repair(
            tmp_path,
            capsys,
            "---\ntitle: T\n---\nbody\n",
            config_extra='[global.content]\nfrontmatter_dialect = { expected = "toml" }\n',
        )
        assert code == 0
        assert text == '+++\ntitle = "T"\n+++\nbody\n'

    def test_yaml_body_in_json_project_becomes_json(self, tmp_path, capsys):
        code, _, text = self.repair(
            tmp_path,
            capsys,
            "---\ntitle: T\n---\nbody\n",
            config_extra='[global.content]\nfrontmatter_dialect = { expected = "json" }\n',
        )
        assert code == 0
        assert text == '---\n{\n  "title": "T"\n}\n---\nbody\n'

    def test_valid_yaml_block_is_untouched(self, tmp_path, capsys):
        original = "---\n# comment\ntitle: T   # trailing\n---\nbody\n"
        code, err, text = self.repair(tmp_path, capsys, original, self.YAML)
        assert code == 0
        assert text == original
        assert err == ""

    def test_scalar_body_is_not_repaired(self, tmp_path, capsys):
        code, _, text = self.repair(tmp_path, capsys, "---\njust-a-string\n---\nbody\n", self.YAML)
        assert code == 0
        assert text == "---\njust-a-string\n---\nbody\n"

    def test_check_previews_the_repair(self, tmp_path, capsys):
        original = '---\ntitle = "T"\n---\nbody\n'
        doc = tmp_path / "doc.md"
        doc.write_text(original, encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(TOOLS_OFF + self.YAML, encoding="utf-8", newline="\n")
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
        doc.write_text("中文english\n", encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(
            TOOLS_OFF + "[global.content]\ncjk_latin_spacing = false\n",
            encoding="utf-8",
            newline="\n",
        )
        code = main(["format", "--config", str(config), str(doc)])
        assert code == 0
        assert doc.read_text(encoding="utf-8") == "中文english\n"


CHECKS_OFF = """
[global.render]
math_invalid = false
mermaid_invalid = false

[global.reference]
url_unreachable = false

[global.lint]
ignore = ["markdownlint"]
"""


class TestDeadWouldFormat:
    """would_format entries whose fix cannot run surface as warnings."""

    def config(self, **fields):
        config = Config()
        for name, value in fields.items():
            setattr(config, name, value)
        return config

    def fmt(self, **fields):
        return FormatConfig(**fields)

    def test_ignored_rule_warns(self):
        config = self.config(
            lint={"ignore": ["MD010"]},
            format=self.fmt(would_format=["MD010"]),
        )
        lines = dead_would_format(config)
        assert lines == [
            "warning: would_format names markdownlint.MD010, but the check selection never "
            "reports it (a fix is always a subset of check) — the fix stays off"
        ]

    def test_narrow_select_never_reporting_warns(self):
        config = self.config(
            lint={"select": ["content"]},
            format=self.fmt(would_format=["MD010"]),
        )
        assert any("markdownlint.MD010" in line for line in dead_would_format(config))

    def test_ignored_layer_warns(self):
        # markdownlint off the one way there is — its layer ignored — is a
        # selection that never reports the rule.
        config = self.config(
            lint={"ignore": ["markdownlint"]},
            format=self.fmt(would_format=["MD010"]),
        )
        assert any(
            "the check selection never reports it" in line for line in dead_would_format(config)
        )

    def test_vetoed_fixer_warns(self):
        config = self.config(
            format=self.fmt(not_format=["markdownlint"], would_format=["MD010"]),
        )
        assert any(
            "not_format vetoes every markdownlint fix" in line for line in dead_would_format(config)
        )

    def test_healthy_reenable_warns_nothing(self):
        config = self.config(format=self.fmt(would_format=["MD010"]))
        assert dead_would_format(config) == []

    def test_broad_pattern_warns_only_the_ignored_rule(self):
        config = self.config(
            lint={"ignore": ["MD014"]},
            format=self.fmt(would_format=["all"]),
        )
        lines = dead_would_format(config)
        assert [line.split("names ", 1)[1].split(",", 1)[0] for line in lines] == [
            "markdownlint.MD014"
        ]

    def test_own_formatter_rule_ignored_warns(self):
        config = self.config(
            lint={"ignore": ["content.cjk-latin-spacing"]},
            format=self.fmt(would_format=["content.cjk-latin-spacing"]),
        )
        assert any("names content.cjk-latin-spacing" in line for line in dead_would_format(config))

    def test_per_file_ignore_alone_does_not_warn(self):
        config = self.config(format=self.fmt(would_format=["MD010"]))
        config.per_file["docs/*.md"] = PerFileRules(
            lint={"ignore": ["MD010"]},
        )
        assert dead_would_format(config) == []

    def test_rule_not_in_would_format_never_warns(self):
        config = self.config(lint={"ignore": ["MD010"]})
        assert dead_would_format(config) == []


class TestWouldFormatWarning:
    def test_warning_is_printed_to_stderr(self, tmp_path, capsys, monkeypatch):
        with_formatter(monkeypatch)
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n", encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(
            '[format]\nnot_format = ["markdownlint"]\nwould_format = ["content.required-title"]\n'
            '[global.lint]\nignore = ["content.required-title"]\n',
            encoding="utf-8",
            newline="\n",
        )
        code = main(["format", "--config", str(config), str(doc)])
        err = capsys.readouterr().err
        assert code == 0
        assert "warning: would_format names content.required-title" in err
        assert "the fix stays off" in err


class TestFixSelection:
    """An own formatter runs only under the selection its rule reports;
    ``[format] not_format`` vetoes the fix without silencing the check."""

    def run(
        self,
        tmp_path,
        capsys,
        monkeypatch,
        config_extra: str = "",
        fmt_extra: str = "",
        base: str = '[format]\nnot_format = ["markdownlint"]\n',
    ) -> tuple[int, str]:
        with_formatter(monkeypatch)
        doc = tmp_path / "doc.md"
        doc.write_text("# T\n", encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(f"{base}{fmt_extra}{config_extra}", encoding="utf-8", newline="\n")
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
            '[global.lint]\nignore = ["content.required-title"]\n',
        )
        assert code == 0
        assert text == "# T\n"

    def test_would_format_cannot_revive_an_ignored_rule(self, tmp_path, capsys, monkeypatch):
        code, text = self.run(
            tmp_path,
            capsys,
            monkeypatch,
            '[global.lint]\nignore = ["content.required-title"]\n',
            fmt_extra='would_format = ["content.required-title"]\n',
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
            '[global.lint]\nselect = ["content.required-title"]\n',
        )
        assert code == 0
        assert text == "# T\n<formatted>\n"

    def test_not_format_vetoes_the_fix(self, tmp_path, capsys, monkeypatch):
        code, text = self.run(
            tmp_path,
            capsys,
            monkeypatch,
            fmt_extra='not_format = ["markdownlint", "content.required-title"]\n',
            base="[format]\n",
        )
        assert code == 0
        assert text == "# T\n"

    def test_not_format_keeps_check_reporting(self, tmp_path, capsys):
        """Fix is a subset of check: not_format silences the fix only — the
        check flow still reports the finding."""
        doc = tmp_path / "doc.md"
        doc.write_text("中文english\n", encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(
            CHECKS_OFF + '[format]\nnot_format = ["content.cjk-latin-spacing"]\n',
            encoding="utf-8",
            newline="\n",
        )
        code = main(["--config", str(config), str(doc)])
        out = capsys.readouterr().out
        assert code == 0
        assert "content.cjk-latin-spacing" in out
        code = main(["format", "--config", str(config), str(doc)])
        capsys.readouterr()
        assert code == 0
        assert doc.read_text(encoding="utf-8") == "中文english\n"


PARAGRAPHS_ON = TOOLS_OFF + "[global.content]\nparagraph_multiline = true\n"


class TestParagraphFormat:
    """format puts each wrapped paragraph on one line; a hard break keeps
    its line."""

    def fix(self, tmp_path, capsys, doc_text: str, config_text: str = PARAGRAPHS_ON) -> str:
        doc = tmp_path / "doc.md"
        doc.write_text(doc_text, encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(config_text, encoding="utf-8", newline="\n")
        code = main(["format", "--config", str(config), str(doc)])
        capsys.readouterr()
        assert code == 0
        return doc.read_text(encoding="utf-8")

    def test_wrapped_lines_join_with_one_space(self, tmp_path, capsys):
        assert self.fix(tmp_path, capsys, "one\ntwo\nthree\n") == "one two three\n"
        assert (
            self.fix(tmp_path, capsys, "para\n\none\ntwo\n\npara\n") == "para\n\none two\n\npara\n"
        )

    def test_separator_follows_the_original_break(self, tmp_path, capsys):
        # Clean CJK break: nothing inserted. Padded break (trailing or
        # leading whitespace): one space. Latin anywhere: one space.
        assert self.fix(tmp_path, capsys, "中文第一行\n中文第二行\n") == "中文第一行中文第二行\n"
        assert self.fix(tmp_path, capsys, "中文第一行 \n中文第二行\n") == "中文第一行 中文第二行\n"
        assert self.fix(tmp_path, capsys, "中文第一行\n  中文第二行\n") == "中文第一行 中文第二行\n"
        assert self.fix(tmp_path, capsys, "中文\nEnglish\n") == "中文 English\n"
        assert self.fix(tmp_path, capsys, "中文。\n下一句\n") == "中文。下一句\n"

    def test_hard_breaks_keep_their_line_and_marker(self, tmp_path, capsys):
        assert self.fix(tmp_path, capsys, "a\nb  \nc\nd\n") == "a b  \nc d\n"
        assert self.fix(tmp_path, capsys, "a\nb\\\nc\nd\n") == "a b\\\nc d\n"
        assert self.fix(tmp_path, capsys, "only  \nbreaks\n") == "only  \nbreaks\n"

    def test_code_span_and_math_breaks_become_one_space(self, tmp_path, capsys):
        # The span's own content is kept byte for byte around the break.
        assert self.fix(tmp_path, capsys, "see `code\nspan` here\n") == "see `code span` here\n"
        assert self.fix(tmp_path, capsys, "see `code \nspan` here\n") == "see `code  span` here\n"
        assert self.fix(tmp_path, capsys, "math $a\nb$ here\n") == "math $a b$ here\n"

    def test_break_inside_inline_html_is_left_as_written(self, tmp_path, capsys):
        text = "text <!-- a\nb --> more\n"
        assert self.fix(tmp_path, capsys, text) == text

    def test_math_percent_comment_kept_while_other_breaks_join(self, tmp_path, capsys):
        assert (
            self.fix(tmp_path, capsys, "see $a\nb % note\nc$ here\n")
            == "see $a b % note\nc$ here\n"
        )
        assert (
            self.fix(tmp_path, capsys, "see $a \\% note\nb$ here\n") == "see $a \\% note b$ here\n"
        )

    def test_inline_directive_breaks_kept_while_surrounding_wraps_join(self, tmp_path, capsys):
        text = "a\nb\nc <!-- md-check-disable-line content.forbidden-word -->\nd\ne\n"
        assert (
            self.fix(tmp_path, capsys, text)
            == "a b\nc <!-- md-check-disable-line content.forbidden-word -->\nd e\n"
        )

    def test_table_after_paragraph_and_container_tables_survive(self, tmp_path, capsys):
        text = "para1\npara2\n| a | b |\n| --- | --- |\n| 1 | 2 |\n"
        assert (
            self.fix(tmp_path, capsys, text) == "para1 para2\n| a | b |\n| --- | --- |\n| 1 | 2 |\n"
        )
        qtable = "> | a | b |\n> | --- | --- |\n> | 1 | 2 |\n> | 3 | 4 |\n"
        assert self.fix(tmp_path, capsys, qtable) == qtable
        ltable = "- | a | b |\n  | --- | --- |\n  | 1 | 2 |\n  | 3 | 4 |\n"
        assert self.fix(tmp_path, capsys, ltable) == ltable

    def test_lazy_continuation_rejoining_quote_is_idempotent(self, tmp_path, capsys):
        for text, expected in (
            ("> a\nb\n> c\n", "> a b c\n"),
            ("> > a\n> b\n> > c\n", "> > a b c\n"),
            ("> - a\n> b\n>   c\n", "> - a b c\n"),
        ):
            fixed = self.fix(tmp_path, capsys, text)
            assert fixed == expected
            assert self.fix(tmp_path, capsys, fixed) == fixed

    def test_container_prefixes_survive(self, tmp_path, capsys):
        assert self.fix(tmp_path, capsys, "- one\n  two\n") == "- one two\n"
        assert self.fix(tmp_path, capsys, "> one\n> two\n") == "> one two\n"
        assert self.fix(tmp_path, capsys, "> - one\n>   two\n") == "> - one two\n"
        assert self.fix(tmp_path, capsys, "> one\nlazy two\n") == "> one lazy two\n"
        assert self.fix(tmp_path, capsys, "a\nb  \n> quote\n") == "a b  \n> quote\n"

    def test_final_newline_and_crlf_preserved(self, tmp_path, capsys):
        assert self.fix(tmp_path, capsys, "one\ntwo") == "one two"
        doc = tmp_path / "doc.md"
        doc.write_bytes(b"one\r\ntwo\r\n")
        config = tmp_path / "test.toml"
        config.write_text(PARAGRAPHS_ON + STORAGE_OFF, encoding="utf-8", newline="\n")
        code = main(["format", "--config", str(config), str(doc)])
        capsys.readouterr()
        assert code == 0
        assert doc.read_bytes() == b"one two\r\n"

    def test_rendered_text_is_unchanged(self, tmp_path, capsys):
        # The scan's own rendering model (a soft break is a space) reads
        # the same before and after the join, for every non-CJK case.
        for text in (
            "one [link\ntext](url) and **bold\ntext**\n",
            "see `code\nspan` and [a\nb](url) here\n",
            "- one\n  two\n",
            "> one\n> two\n",
            "a\nb  \nc\n",
        ):
            before = Document(tmp_path / "a.md", text)
            after = Document(before.path, self.fix(tmp_path, capsys, text))
            assert _rendered(before) == _rendered(after), text

    def test_check_and_format_agree(self, tmp_path, capsys):
        # A finding is exactly a fix: the document format leaves alone is
        # the document check reports nothing for.
        text = "one\ntwo\n\nthree  \nfour\n\n> quoted\n> wrapped\n"
        fixed = self.fix(tmp_path, capsys, text)
        assert fixed == "one two\n\nthree  \nfour\n\n> quoted wrapped\n"
        assert self.fix(tmp_path, capsys, fixed) == fixed

    def test_suppressed_paragraph_is_left_as_written(self, tmp_path, capsys):
        text = (
            "<!-- md-check-disable-next-line content.paragraph-multiline -->\n"
            "kept one\nkept two\n\njoined one\njoined two\n"
        )
        assert self.fix(tmp_path, capsys, text) == text.replace(
            "joined one\njoined two", "joined one joined two"
        )

    def test_rule_off_leaves_the_document_alone(self, tmp_path, capsys):
        assert self.fix(tmp_path, capsys, "one\ntwo\n", TOOLS_OFF) == "one\ntwo\n"

    def test_not_format_vetoes_the_fix_only(self, tmp_path, capsys):
        doc = tmp_path / "doc.md"
        doc.write_text("one\ntwo\n", encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(
            PARAGRAPHS_ON.replace(
                'not_format = ["markdownlint"]',
                'not_format = ["markdownlint", "content.paragraph-multiline"]',
            ),
            encoding="utf-8",
            newline="\n",
        )
        code = main(["--config", str(config), str(doc)])
        assert "content.paragraph-multiline" in capsys.readouterr().out
        assert code == 0
        code = main(["format", "--config", str(config), str(doc)])
        capsys.readouterr()
        assert code == 0
        assert doc.read_text(encoding="utf-8") == "one\ntwo\n"


def _rendered(doc: Document) -> list[str]:
    """The inline pass's rendered text of every paragraph, in order."""
    return [doc._inline[id(unit)].text for unit in doc._scanner.units if unit.kind == "paragraph"]


class TestConvergence:
    """markdownlint's fixers and the own formatters alternate, each pass
    over the documents the previous pass changed, until a pass changes
    nothing or ``[format] max_rounds`` is reached."""

    def converge(self, tmp_path, monkeypatch, fixer, own, texts, max_rounds=10):
        """Run the convergence loop with a fake fixer and one own formatter
        over documents named a, b, ...; return (final texts, fixer calls,
        own calls, warnings)."""
        docs = [
            Document(tmp_path / f"{name}.md", text) for name, text in zip("ab", texts, strict=False)
        ]
        monkeypatch.setattr(md_check.format, "OWN_FORMATTERS", [("content.test", own)])
        fixer_calls: list[list[str]] = []
        own_calls: list[list[str]] = []
        apply = md_check.format._apply_own_formatters

        def counting_own(documents, config, touched=None):
            own_calls.append([doc.path.name for doc in documents])
            return apply(documents, config, touched)

        def fake_fix_documents(pending, context):
            fixer_calls.append([doc.path.name for doc in pending])
            texts = {doc.absolute_path: fixer(doc.text) for doc in pending}
            changed = ("markdownlint.test-fixer",)
            rules = {
                doc.absolute_path: changed
                for doc in pending
                if texts[doc.absolute_path] != doc.text
            }
            return md_check.format.markdownlint.FixPass(texts=texts, rules=rules)

        monkeypatch.setattr(md_check.format, "_apply_own_formatters", counting_own)
        monkeypatch.setattr(md_check.format.markdownlint, "fix_documents", fake_fix_documents)
        config = Config()
        config.format.max_rounds = max_rounds
        warnings: list[str] = []
        context = CheckContext(
            config=config, documents=docs, notify=warnings.append, cache_root=tmp_path
        )
        final = md_check.format._converge(docs, context)
        return final, fixer_calls, own_calls, warnings

    def test_one_fixer_pass_when_the_own_formatters_add_nothing(self, tmp_path, monkeypatch):
        final, fixer_calls, own_calls, warnings = self.converge(
            tmp_path,
            monkeypatch,
            fixer=lambda text: text.replace("T", "fixed"),
            own=lambda doc, config: doc.text,
            texts=["# T\n", "# U\n"],
        )
        a, b = ((tmp_path / name).resolve() for name in ("a.md", "b.md"))
        assert final == {a: "# fixed\n", b: "# U\n"}
        assert (fixer_calls, own_calls, warnings) == ([["a.md", "b.md"]], [["a.md"]], [])

    def test_own_rewrite_sends_only_that_document_back(self, tmp_path, monkeypatch):
        # Round 1: the fixer touches both; the own formatter rewrites a
        # only. Round 2: the fixer runs over a alone and adds nothing — settled.
        final, fixer_calls, own_calls, warnings = self.converge(
            tmp_path,
            monkeypatch,
            fixer=lambda text: text if "<f>" in text else text + "<f>\n",
            own=lambda doc, config: doc.text if doc.path.name != "a.md" else doc.text + "<o>\n",
            texts=["# A\n", "# B\n"],
        )
        a, b = ((tmp_path / name).resolve() for name in ("a.md", "b.md"))
        assert final == {a: "# A\n<f>\n<o>\n", b: "# B\n<f>\n"}
        assert fixer_calls == [["a.md", "b.md"], ["a.md"]]
        assert own_calls == [["a.md", "b.md"]]
        assert warnings == []

    def test_untouched_documents_never_reach_a_second_pass(self, tmp_path, monkeypatch):
        # A document the fixer leaves alone is not handed to the own
        # formatters again either.
        _, fixer_calls, own_calls, _ = self.converge(
            tmp_path,
            monkeypatch,
            fixer=lambda text: text.replace("B", "fixed"),
            own=lambda doc, config: doc.text if "B" in doc.text else doc.text + "<o>\n",
            texts=["# A\n", "# B\n"],
        )
        assert fixer_calls == [["a.md", "b.md"], ["b.md"]]
        assert own_calls == [["b.md"]]

    def test_back_and_forth_until_settled(self, tmp_path, monkeypatch):
        # Each family appends until the document holds three of each mark;
        # the loop takes that many rounds and stops on the pass that adds
        # nothing.
        def fixer(text):
            return text + "<f>\n" if text.count("<f>") < 3 else text

        def own(doc, config):
            return doc.text + "<o>\n" if doc.text.count("<o>") < 3 else doc.text

        final, fixer_calls, own_calls, warnings = self.converge(
            tmp_path, monkeypatch, fixer, own, texts=["# A\n", "# B\n"]
        )
        # Three rounds of change, a fourth fixer pass that adds nothing.
        assert fixer_calls == [["a.md", "b.md"]] * 4
        assert own_calls == [["a.md", "b.md"]] * 3
        assert warnings == []
        assert final[(tmp_path / "a.md").resolve()] == "# A\n" + "<f>\n<o>\n" * 3

    def test_the_cap_stops_the_loop_and_warns_per_document(self, tmp_path, monkeypatch):
        # Two families that keep undoing each other never settle: the cap
        # ends the run, each still-changing document is named together with
        # the rules that changed it in the last round, and the last text
        # is kept.
        final, fixer_calls, _, warnings = self.converge(
            tmp_path,
            monkeypatch,
            fixer=lambda text: text + "<f>\n",
            own=lambda doc, config: doc.text + "<o>\n",
            texts=["# A\n", "# B\n"],
            max_rounds=3,
        )
        assert len(fixer_calls) == 3
        assert final[(tmp_path / "a.md").resolve()] == "# A\n" + "<f>\n<o>\n" * 3
        assert warnings == [
            f"warning: {tmp_path / name} — formatting did not settle within 3 rounds: "
            "content.test and markdownlint.test-fixer kept changing it — run format again to "
            "continue, or veto one of them with not_format if two fixers keep undoing each other"
            for name in ("a.md", "b.md")
        ]

    def test_the_warning_names_the_rules_of_the_last_round_only(self, tmp_path, monkeypatch):
        # Only the document still changing is named, with the rules that
        # changed it in the last round: a document that settled earlier
        # earns no warning even though earlier rounds touched it.
        settled, _, _, warnings = self.converge(
            tmp_path,
            monkeypatch,
            fixer=lambda text: text.replace("B", "fixed") if "B" in text else text + "<f>\n",
            own=lambda doc, config: doc.text + "<o>\n" if "A" in doc.text else doc.text,
            texts=["# A\n", "# B\n"],
            max_rounds=2,
        )
        assert settled[(tmp_path / "b.md").resolve()] == "# fixed\n"
        assert len(warnings) == 1
        assert warnings[0].startswith(f"warning: {tmp_path / 'a.md'} — formatting did not settle")
        assert "content.test and markdownlint.test-fixer kept changing it" in warnings[0]

    def test_own_change_after_the_last_round_is_what_the_warning_names(self, tmp_path, monkeypatch):
        # With one round, a fixer that settles still lets the own pass
        # run; only an own rewrite after it leaves the document unsettled.
        settled, fixer_calls, _, warnings = self.converge(
            tmp_path,
            monkeypatch,
            fixer=lambda text: text + "<f>\n",
            own=lambda doc, config: doc.text,
            texts=["# A\n"],
            max_rounds=1,
        )
        assert (fixer_calls, warnings) == ([["a.md"]], [])
        assert settled[(tmp_path / "a.md").resolve()] == "# A\n<f>\n"


class TestParagraphFormatEdgeCases:
    """Exhaustive soft-break repair matrix: hard breaks, CJK boundaries,
    containers, inline spans, directives, composition, and invariants."""

    def fix(self, tmp_path, capsys, doc_text: str, config_text: str = PARAGRAPHS_ON) -> str:
        doc = tmp_path / "doc.md"
        doc.write_text(doc_text, encoding="utf-8", newline="\n")
        config = tmp_path / "test.toml"
        config.write_text(config_text, encoding="utf-8", newline="\n")
        code = main(["format", "--config", str(config), str(doc)])
        capsys.readouterr()
        assert code == 0
        return doc.read_text(encoding="utf-8")

    @pytest.mark.parametrize(
        ("src", "expected"),
        [
            # Hard break vs soft break markers
            ("one \ntwo\n", "one two\n"),
            ("one   \ntwo\n", "one   \ntwo\n"),
            ("one\\\\\ntwo\n", "one\\\\ two\n"),
            ("one\\\\\\\ntwo\n", "one\\\\\\\ntwo\n"),
            ("one\\\\\\\\\ntwo\n", "one\\\\\\\\ two\n"),
            ("one\\ \ntwo\n", "one\\ two\n"),
            ("a\n\\\nb\n", "a \\\nb\n"),
            ("a\\\\\n\\\nb\n", "a\\\\ \\\nb\n"),
            ("a\nb  \n", "a b  \n"),
            ("a\nb\\\n", "a b\\\n"),
            ("a  \n\nb\n", "a  \n\nb\n"),
            ("a\nb  \nc\nd\\\ne\nf\n", "a b  \nc d\\\ne f\n"),
            # CJK and mixed-script boundaries
            ("你好，\n世界。\n", "你好，世界。\n"),
            ("中文（\n内容）\n", "中文（内容）\n"),
            ("中文(\n内容)\n", "中文( 内容)\n"),
            ("这是**加粗\n文字**结束\n", "这是**加粗文字**结束\n"),
            ("これは\n日本語\n한국어\n문장\n", "これは日本語한국어문장\n"),
            ("中文　\n中文\n", "中文　中文\n"),
            ("第\n1\n章\n", "第 1 章\n"),
            ("English\n中文\n", "English 中文\n"),
            ("查看\n`foo`\n结束\n", "查看 `foo` 结束\n"),
            ("中文  \n中文\n", "中文  \n中文\n"),
            ("中文\\\n中文\n", "中文\\\n中文\n"),
            # Containers, nesting, and indentation
            ("10. one\n    two\n", "10. one two\n"),
            ("1) one\n   two\n", "1) one two\n"),
            ("- [ ] task one\n  continues\n", "- [ ] task one continues\n"),
            ("- one\n   two\n", "- one two\n"),
            ("- p1\n  p1b\n\n  p2\n  p2b\n", "- p1 p1b\n\n  p2 p2b\n"),
            ("- - a\n    b\n", "- - a b\n"),
            ("- 1. a\n     b\n", "- 1. a b\n"),
            (">a\n>b\n", ">a b\n"),
            ("> a\n>b\n", "> a b\n"),
            ("   > a\n   > b\n", "   > a b\n"),
            ("  - a\n    b\n", "  - a b\n"),
            ("> > a\n> > b\n", "> > a b\n"),
            ("- a\n  > b\n  > c\n", "- a\n  > b c\n"),
            ("> > - a\n> >   b\n", "> > - a b\n"),
            ("  one\n  two\n", "  one two\n"),
            ("  one  \n  two\n  three\n", "  one  \n  two three\n"),
            ("> one  \n> two\n> three\n", "> one  \n> two three\n"),
            ("- one  \n  two\n  three\n", "- one  \n  two three\n"),
            ("- one\\\n  two\n  three\n", "- one\\\n  two three\n"),
            ("> one\ntwo  \nthree\nfour\n", "> one two  \nthree four\n"),
            # Lazy continuations and non-interrupting lines
            ("> a\nb\nc\n> d\n", "> a b c d\n"),
            ("> > a\nb\n> c\n", "> > a b c\n"),
            ("> - a\nb\n>   c\n", "> - a b c\n"),
            ("> a\n    b\n", "> a b\n"),
            ("> a\nb\n---\n", "> a b\n---\n"),
            ("> a\nb\n===\n", "> a b ===\n"),
            ("> a\nb\n> ---\n", "> a\nb\n> ---\n"),
            ("- a\nb\n  c\n", "- a b c\n"),
            ("para\n2. not interrupting\n", "para 2. not interrupting\n"),
            ("para\n*\n", "para *\n"),
            ("para\n+\n", "para +\n"),
            ("para\n1.\n", "para 1.\n"),
            ("para\n    still para\n", "para still para\n"),
            ("para\n**bold** tail\n", "para **bold** tail\n"),
            ("para\n<span>inline</span>\n", "para <span>inline</span>\n"),
            ("para\n[a]: https://example.com\n", "para [a]: https://example.com\n"),
            (
                "[a]: https://example.com\nfirst\nsecond\n",
                "[a]: https://example.com\nfirst second\n",
            ),
            # A definition whose destination or title sits on its own line
            # is not a wrap: its lines stay, the paragraph's join.
            ("[a]:\n/b\n\none\ntwo\n", "[a]:\n/b\n\none two\n"),
            ('[a]:\n/b\n"title"\n\none\ntwo\n', '[a]:\n/b\n"title"\n\none two\n'),
            ("[a]:\n/b\ntext line\nmore\n", "[a]:\n/b\ntext line more\n"),
            # Inline spans across line breaks
            ("see `code\n  span` here\n", "see `code   span` here\n"),
            ("see `code  \nspan` here\n", "see `code   span` here\n"),
            ("see `foo\\\nbar` here\n", "see `foo\\ bar` here\n"),
            ("see `\ncode ` and `code\n` here\n", "see ` code ` and `code ` here\n"),
            ("see ``a ` b\nc`` end\n", "see ``a ` b c`` end\n"),
            ("> see `code\n> span` here\n", "> see `code span` here\n"),
            ("- - see `code\n    span` end\n", "- - see `code span` end\n"),
            ("see $$a +\nb$$ here\n", "see $$a + b$$ here\n"),
            ("see $a\\\\\nb$ here\n", "see $a\\\\ b$ here\n"),
            ("a  \n`c\nd`\ne\\\nf\ng\n", "a  \n`c d` e\\\nf g\n"),
            ("see [multi\nline](a.md) link\n", "see [multi line](a.md) link\n"),
            ('see [a](b.md\n"title") end\n', 'see [a](b.md "title") end\n'),
            ("see ![multi\nline](a.png) end\n", "see ![multi line](a.png) end\n"),
            # Inline HTML and tab guards
            ('first\n<img\nsrc="x">\nlast\n', 'first <img\nsrc="x"> last\n'),
            ("中文\nfoo <!-- a\nb -->\n中文\n", "中文 foo <!-- a\nb --> 中文\n"),
            ("a <br\n/> b\n", "a <br\n/> b\n"),
            ("one\t\ntwo\n", "one\t\ntwo\n"),
            ("a\tb\nc\n", "a\tb\nc\n"),
            ("-\ta\n\tb\n", "-\ta\n\tb\n"),
        ],
    )
    def test_matrix_exact_idempotent_and_clean(self, tmp_path, capsys, src: str, expected: str):
        fixed = self.fix(tmp_path, capsys, src)
        assert fixed == expected
        assert self.fix(tmp_path, capsys, fixed) == fixed
        assert paragraph_joins(Document(tmp_path / "after.md", fixed)) == []

    def test_directive_verbs_scope_paragraph_suppression(self, tmp_path, capsys):
        file_disabled = "<!-- md-check-disable-file content.paragraph-multiline -->\n\none\ntwo\n"
        assert self.fix(tmp_path, capsys, file_disabled) == file_disabled

        block_scoped = (
            "a\nb\n\n"
            "<!-- md-check-disable content.paragraph-multiline -->\n"
            "kept1\nkept2\n\n"
            "<!-- md-check-enable content.paragraph-multiline -->\n"
            "c\nd\n\n"
            "<!-- md-check-disable content.paragraph-multiline -->\n"
            "kept3\nkept4\n\n"
            "<!-- md-check-restore -->\n"
            "e\nf\n"
        )
        assert self.fix(tmp_path, capsys, block_scoped) == (
            "a b\n\n"
            "<!-- md-check-disable content.paragraph-multiline -->\n"
            "kept1\nkept2\n\n"
            "<!-- md-check-enable content.paragraph-multiline -->\n"
            "c d\n\n"
            "<!-- md-check-disable content.paragraph-multiline -->\n"
            "kept3\nkept4\n\n"
            "<!-- md-check-restore -->\n"
            "e f\n"
        )

    def test_inline_directive_keeps_forbidden_word_suppressed_after_format(self, tmp_path, capsys):
        config = tmp_path / "cfg.toml"
        config.write_text(
            PARAGRAPHS_ON + 'forbidden_word = { ban = ["TODO"] }\n', encoding="utf-8", newline="\n"
        )
        doc = tmp_path / "doc.md"
        original = "note <!-- md-check-disable-next-line content.forbidden-word -->\nTODO\n"
        doc.write_text(original, encoding="utf-8", newline="\n")
        assert main(["format", "--config", str(config), str(doc)]) == 0
        capsys.readouterr()
        assert doc.read_text(encoding="utf-8") == original
        assert main(["check", "--config", str(config), str(doc)]) == 0
        assert "content.forbidden-word" not in capsys.readouterr().out

    def test_composes_with_frontmatter_and_cjk_formatters(self, tmp_path, capsys):
        # All three own formatters run in one pass: frontmatter dialect repair,
        # CJK-Latin spacing (including multiline code-span edges), and paragraph join.
        src = '+++\ntitle = "T"\n+++\n\n中文a\n中文b\n\n见`code\nspan`例\n'
        cfg = PARAGRAPHS_ON + 'frontmatter_dialect = { expected = "yaml" }\n'
        fixed = self.fix(tmp_path, capsys, src, cfg)
        assert fixed == "---\ntitle: T\n---\n\n中文 a 中文 b\n\n见 `code span` 例\n"
        assert self.fix(tmp_path, capsys, fixed, cfg) == fixed
        assert (
            main(["check", "--config", str(tmp_path / "test.toml"), str(tmp_path / "doc.md")]) == 0
        )
        assert capsys.readouterr().out.strip() == "0 errors"

    def test_complex_document_preserves_structure_and_links(self, tmp_path, capsys):
        src = (
            "---\ntitle: Doc\n---\n\n"
            "# Heading\n\n"
            "First\nparagraph with [a\nlink](other.md) and **strong\ntext**.\n\n"
            "- item one\n  continues\n"
            "- item two  \n  after hard break\n  joins here\n\n"
            "> quote\n> continues\n\n"
            "Before table\nsecond line\n| k | v |\n| --- | --- |\n| 1 | 2 |\n\n"
            "```python\nx = 1\ny = 2\n```\n\n"
            "$$\na + b\n$$\n"
        )
        before = Document(tmp_path / "doc.md", src)
        fixed = self.fix(tmp_path, capsys, src)
        after = Document(tmp_path / "doc.md", fixed)
        assert before.headings() == after.headings()
        assert [(f.info, f.content, f.closed) for f in before.fences] == [
            (f.info, f.content, f.closed) for f in after.fences
        ]
        assert [m.content for m in before.math_blocks] == [m.content for m in after.math_blocks]
        assert [link.href for link in iter_links(before)] == [
            link.href for link in iter_links(after)
        ]
        assert _rendered(before) == _rendered(after)
        assert paragraph_joins(after) == []
        assert self.fix(tmp_path, capsys, fixed) == fixed
