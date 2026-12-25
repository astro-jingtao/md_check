"""Document parsing, slug, anchor, frontmatter, and link extraction tests."""

from __future__ import annotations

import re
from time import perf_counter

import pytest

from md_check.document.directives import misplaced_file_verbs
from md_check.document.model import (
    Document,
    discover,
    github_slug,
    href_to_pure_posix,
    iter_inline_math,
    iter_links,
    iter_paragraphs,
    latex_delimiter_positions,
    prose_line_spans,
    prose_lines,
)
from md_check.document.scan import (
    DollarMath,
    Link,
    ProseUnit,
    scan_inline,
    unit_column,
)
from md_check.document.storage import (
    FileEncoding,
    convention_encoding,
    decode_document,
    encoding_name,
)
from tests.conftest import write_doc


def _naive_position(unit: ProseUnit, offset: int) -> tuple[int, int]:
    """The (raw line, raw column) of a content offset by walking the lines."""
    remaining = offset
    for (raw_line, base, colmap), text in zip(unit.lines, unit.content.split("\n"), strict=False):
        if remaining <= len(text):
            return raw_line, unit_column(remaining, base, colmap)
        remaining -= len(text) + 1
    raw_line, base, _ = unit.lines[-1]
    return raw_line, base + remaining


class TestGithubSlug:
    def test_basic(self):
        assert github_slug("Installation & Setup") == "installation--setup"

    def test_hyphen_and_space_collision(self):
        assert github_slug("A-B") == github_slug("A B") == "a-b"

    def test_unicode_kept(self):
        assert github_slug("中文 标题") == "中文-标题"

    def test_punctuation_dropped(self):
        assert github_slug("What's New?") == "whats-new"


class TestHeadingsAndAnchors:
    def test_headings_extracted_with_levels_and_lines(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "# One\n\ntext\n\n### Three\n")
        headings = doc.headings()
        assert [(h.level, h.text, h.line) for h in headings] == [
            (1, "One", 1),
            (3, "Three", 5),
        ]

    def test_effective_anchors_dedup_with_suffix(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "# Install\n\n## Install\n\n## Install\n")
        assert doc.effective_anchors() == ["install", "install-1", "install-2"]

    def test_heading_text_includes_code_span_content(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "# Using `mdc` CLI\n")
        assert doc.headings()[0].text == "Using mdc CLI"

    def test_heading_text_keeps_brackets_that_are_no_link(self, tmp_path):
        # Brackets that do not close as a link are literal text: the opener
        # stays in the rendered text next to its closer — a bare label, an
        # outer link an inner link deactivates, and an unclosed bracket alike.
        doc = write_doc(
            tmp_path,
            "a.md",
            "# [not a link] x\n## [a [b](c.md) d](e.md)\n### [unclosed\n#### ![img](p.png) tail\n",
        )
        assert [heading.text for heading in doc.headings()] == [
            "[not a link] x",
            "[a b d](e.md)",
            "[unclosed",
            " tail",
        ]

    def test_image_alt_and_failed_images_keep_their_brackets(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "![alt [x] y](img.png)\n")
        assert [(image.alt, image.line, image.col) for image in doc.iter_images()] == [
            ("alt [x] y", 1, 1)
        ]
        # No destination: the image is literal text, opener and alt included;
        # brackets that never close keep theirs as well, closer omitted. A
        # nested image that succeeds contributes its opener's place to
        # nothing, as any image contributes no text.
        for text, rendered in (
            ("![not an image]\n", "![not an image]"),
            ("![never closed\n", "![never closed"),
            ("![a ![b](c.png) d\n", "![a  d"),
            ("![a ![b](c.png) d](e.png)\n", ""),
        ):
            doc = write_doc(tmp_path, "a.md", "# T\n\n" + text)
            assert doc._inline[id(doc._scanner.units[-1])].text == rendered, text


class TestFrontmatter:
    def test_no_frontmatter(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "# Just a heading\n")
        assert doc.frontmatter_range is None

    def test_closed_frontmatter(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "---\ntitle: T\n---\n\n# H\n")
        assert doc.frontmatter_range == (0, 3)

    def test_dots_close_marker(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "---\ntitle: T\n...\n")
        assert doc.frontmatter_range == (0, 3)

    def test_unclosed_frontmatter(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "---\ntitle: T\n")
        assert doc.frontmatter_range == (0, None)


class TestFileEncoding:
    """A file is read by its byte-order mark and spelled back the same way."""

    @pytest.mark.parametrize(
        ("codec", "bom"),
        [
            ("utf-16-le", b"\xff\xfe"),
            ("utf-16-be", b"\xfe\xff"),
            ("utf-32-le", b"\xff\xfe\x00\x00"),
            ("utf-32-be", b"\x00\x00\xfe\xff"),
            ("utf-8", b"\xef\xbb\xbf"),
        ],
    )
    def test_mark_names_the_codec(self, tmp_path, codec, bom):
        path = tmp_path / "a.md"
        path.write_bytes(bom + "# 标题\r\n\r\n[x](gone.md)\r\n".encode(codec))
        doc = Document(path)
        assert doc.text == "# 标题\n\n[x](gone.md)\n"
        assert doc.encoding == FileEncoding(bom, codec, "\r\n")
        assert doc.decodable
        assert [(heading.text, heading.line) for heading in doc.headings()] == [("标题", 1)]
        assert list(iter_links(doc)) == [Link("gone.md", 3, 1)]

    def test_unmarked_bytes_are_utf8(self):
        assert decode_document(b"# T\n") == ("# T\n", FileEncoding(), True)

    def test_empty_file_and_bare_mark(self):
        assert decode_document(b"") == ("", FileEncoding(), True)
        assert decode_document(b"\xfe\xff") == ("", FileEncoding(b"\xfe\xff", "utf-16-be"), True)
        assert decode_document(b"\xef\xbb\xbf") == (
            "",
            FileEncoding(b"\xef\xbb\xbf", "utf-8"),
            True,
        )

    def test_undecodable_code_unit_under_a_mark(self):
        # An unpaired surrogate is no UTF-16 text: the marked codec fails on
        # it, and the file is as undecodable as invalid UTF-8 would be.
        _, encoding, decodable = decode_document(b"\xff\xfe" + b"a\x00\x00\xd8")
        assert (encoding.codec, decodable) == ("utf-16-le", False)

    def test_bom_like_prefix_on_other_bytes_is_taken_at_face_value(self):
        # The mark is a Unicode concept: a legacy encoding has no way to
        # declare itself, so bytes that open like a mark are read under that
        # encoding — a four-byte ASCII body as UTF-16LE code units.
        text, encoding, decodable = decode_document(b"\xff\xfe# T\n")
        assert (encoding.codec, decodable, text) == ("utf-16-le", True, chr(0x2023) + chr(0x0A54))
        # A body the marked codec cannot decode is the undecodable case.
        assert decode_document(b"\xff\xfe# T\n\n")[2] is False

    @pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
    @pytest.mark.parametrize(
        ("codec", "bom"),
        [
            ("utf-8", b""),
            ("utf-8", b"\xef\xbb\xbf"),
            ("utf-16-le", b"\xff\xfe"),
            ("utf-16-be", b"\xfe\xff"),
            ("utf-32-le", b"\xff\xfe\x00\x00"),
            ("utf-32-be", b"\x00\x00\xfe\xff"),
        ],
    )
    def test_decode_then_encode_is_the_identity(self, codec, bom, newline):
        # What a file says is exactly what md-check spells back: mark, codec,
        # and line ending all survive a decode/encode round trip.
        text = "---\ntitle: 标题\n---\n\n# 标題 日本語 한글\n\n[link](gone.md) and $a_1$ «»\n"
        data = bom + text.replace("\n", newline).encode(codec)
        decoded, encoding, decodable = decode_document(data)
        assert decodable
        assert decoded == text
        assert encoding == FileEncoding(bom, codec, newline)
        assert encoding.encode(decoded) == data

    def test_line_ending_of_the_file_is_recorded(self):
        assert decode_document(b"a\r\nb\r\n")[1].newline == "\r\n"
        assert decode_document(b"a\rb\r")[1].newline == "\r"
        assert decode_document(b"a\nb\n")[1].newline == "\n"
        # Mixed endings spell CRLF; a stray CR among LF lines reads as the
        # line ending CommonMark takes it for.
        text, encoding, _ = decode_document(b"a\r\nb\nc")
        assert (encoding.newline, text) == ("\r\n", "a\nb\nc")
        text, encoding, _ = decode_document(b"a\rb\nc")
        assert (encoding.newline, text) == ("\n", "a\nb\nc")

    def test_encode_puts_mark_and_line_ending_back(self):
        encoding = FileEncoding(b"\xfe\xff", "utf-16-be", "\r\n")
        assert encoding.encode("a\nb\n") == b"\xfe\xff" + "a\r\nb\r\n".encode("utf-16-be")

    def test_undecodable_bytes_are_reported(self):
        text, encoding, decodable = decode_document("中文\n".encode() + b"\xff")
        assert (text, encoding, decodable) == ("中文\n\ufffd", FileEncoding(), False)
        # UTF-16 without a mark decodes as UTF-8 with NULs: not the file's text.
        assert decode_document("[a]\n".encode("utf-16-le"))[2] is False
        assert decode_document(b"\xff\xfea\x00")[2] is True


class TestReadEncodings:
    """A mark-less file is tried under ``read_encodings`` in order; the
    first clean decode (strict, no NUL character) reads it."""

    def test_first_clean_codec_reads_the_file(self):
        text, encoding, decodable = decode_document("标题\n".encode("gbk"), ("utf-8", "gbk"))
        assert (text, encoding, decodable) == ("标题\n", FileEncoding(b"", "gbk"), True)
        # Alone, the same bytes are not UTF-8: replacement characters.
        text, encoding, decodable = decode_document("标题\n".encode("gbk"))
        assert (text, encoding.codec, decodable) == ("\ufffd\ufffd\ufffd\ufffd\n", "utf-8", False)

    def test_the_default_chain_reads_utf8_first_so_utf8_files_stay_utf8(self):
        text, encoding, decodable = decode_document("标题\n".encode(), ("utf-8", "gbk"))
        assert (text, encoding, decodable) == ("标题\n", FileEncoding(), True)

    def test_order_decides_when_a_codec_never_fails(self):
        latin = "café\n".encode("latin-1")
        assert decode_document(latin, ("utf-8", "latin-1"))[1:] == (
            FileEncoding(b"", "latin-1"),
            True,
        )
        # latin-1 first swallows even a UTF-8 file, as mojibake.
        text, encoding, _ = decode_document("标题\n".encode(), ("latin-1", "utf-8"))
        assert (encoding.codec, text) == ("latin-1", "\xe6\xa0\x87\xe9\xa2\x98\n")

    def test_mark_less_utf16_needs_an_explicit_entry(self):
        data = "# T\r\n".encode("utf-16-le")
        assert decode_document(data)[2] is False  # NUL bytes under utf-8
        text, encoding, decodable = decode_document(data, ("utf-8", "utf-16-le"))
        assert (text, encoding, decodable) == (
            "# T\n",
            FileEncoding(b"", "utf-16-le", "\r\n"),
            True,
        )

    def test_no_utf16_entry_is_guessed_a_double_byte_file_is_not_utf16(self):
        # The default chain has no UTF-16 entry on purpose: a GBK file of
        # even length decodes "cleanly" as UTF-16 garbage, so that guess
        # is left to an explicit configuration.
        # (No trailing newline: with one, the byte count is odd and the
        # UTF-16 decode fails on its own.)
        text, _, decodable = decode_document("标题".encode("gbk"), ("utf-8", "utf-16-le"))
        assert decodable
        assert text != "标题"

    def test_a_mark_names_the_codec_and_no_chain_entry_overrides_it(self):
        data = b"\xff\xfe" + "# T\n".encode("utf-16-le")
        assert decode_document(data, ("gbk",))[1] == FileEncoding(b"\xff\xfe", "utf-16-le")
        # A marked file whose codec fails is undecodable, not re-tried.
        broken = b"\xff\xfe" + b"a\x00\x00\xd8"
        _, encoding, decodable = decode_document(broken, ("gbk",))
        assert (encoding.codec, decodable) == ("utf-16-le", False)

    def test_a_nul_character_fails_every_codec(self):
        # A Markdown document never carries a NUL; under gbk a literal NUL
        # byte is one, and the file is not clean text.
        assert decode_document(b"# T\x00\n", ("gbk",))[2] is False

    def test_no_clean_codec_reads_with_the_first_and_replacement(self):
        text, encoding, decodable = decode_document(b"\xff", ("utf-8", "gbk"))
        assert (text, encoding, decodable) == ("\ufffd", FileEncoding(), False)


def stored_in(tmp_path, data: bytes, *encodings: FileEncoding) -> list[bool]:
    """Whether one file's bytes are stored in each of the given spellings."""
    path = tmp_path / "a.md"
    path.write_bytes(data)
    doc = Document(path)
    return [doc.stored_in(encoding) for encoding in encodings]


class TestDescribe:
    """A file's spelling in words; a file holding several line-ending
    styles says it is mixed."""

    @pytest.mark.parametrize(
        ("data", "described"),
        [
            (b"a\nb\n", "utf-8, lf line endings"),
            (b"a\r\nb\r\n", "utf-8, crlf line endings"),
            (b"a\rb\r", "utf-8, cr line endings"),
            (b"a\r\nb\n", "utf-8, mixed lf and crlf line endings"),
            (b"a\r\nb\nc\r", "utf-8, mixed lf, crlf, and cr line endings"),
        ],
    )
    def test_line_endings_in_words(self, data, described):
        assert decode_document(data)[1].describe() == described


class TestStoredIn:
    """A file is stored in an encoding exactly when its bytes are that
    encoding's mark plus its text in its codec, line endings as stored."""

    def test_marked_and_mark_less_spellings_differ(self, tmp_path):
        data = b"\xff\xfe" + "# T\r\n".encode("utf-16-le")
        assert stored_in(tmp_path, data, FileEncoding(b"\xff\xfe", "utf-16-le")) == [True]
        assert stored_in(tmp_path, data, FileEncoding(b"", "utf-16-le")) == [False]
        assert stored_in(tmp_path, data, FileEncoding()) == [False]
        assert stored_in(tmp_path, b"# T\r\n", FileEncoding(b"\xef\xbb\xbf", "utf-8")) == [False]
        assert stored_in(
            tmp_path, b"\xef\xbb\xbf# T\r\n", FileEncoding(b"\xef\xbb\xbf", "utf-8")
        ) == [True]

    def test_ascii_is_stored_in_every_ascii_superset_encoding(self, tmp_path):
        spellings = [FileEncoding(b"", codec) for codec in ("utf-8", "gbk", "latin-1", "cp1252")]
        assert stored_in(tmp_path, b"# T\r\n", *spellings) == [True] * 4
        assert stored_in(tmp_path, "标题\n".encode(), FileEncoding(b"", "gbk")) == [False]
        # Read through a chain that knows gbk, the GBK file is stored in gbk
        # and in nothing else; without the chain its text was never read.
        path = tmp_path / "a.md"
        path.write_bytes("标题\n".encode("gbk"))
        read = Document(path, read_encodings=("utf-8", "gbk"))
        assert read.stored_in(FileEncoding(b"", "gbk"))
        assert not read.stored_in(FileEncoding())
        assert not Document(path).stored_in(FileEncoding(b"", "gbk"))

    def test_line_endings_are_not_the_encoding_rule_to_judge(self, tmp_path):
        assert stored_in(tmp_path, b"a\r\nb\n", FileEncoding()) == [True]
        assert stored_in(tmp_path, b"a\rb\r", FileEncoding()) == [True]

    def test_text_the_codec_cannot_carry_is_stored_in_no_spelling_of_it(self, tmp_path):
        assert stored_in(tmp_path, "🙂\n".encode(), FileEncoding(b"", "gbk")) == [False]

    def test_undecodable_file_is_stored_in_nothing(self, tmp_path):
        assert stored_in(tmp_path, "中文\n".encode() + b"\xff", FileEncoding()) == [False]
        assert stored_in(tmp_path, "[a]\n".encode("utf-16-le"), FileEncoding()) == [False]

    def test_text_built_document_has_no_bytes_to_judge(self, tmp_path):
        doc = Document(tmp_path / "a.md", "# T\n")
        assert doc.data is None
        assert doc.stored_in(FileEncoding()) is False


class TestEncodingName:
    """Configuration names an encoding by its canonical codec name, with
    -bom for the marked form of a UTF codec."""

    @pytest.mark.parametrize(
        ("written", "canonical"),
        [
            ("utf-8", "utf-8"),
            ("UTF8", "utf-8"),
            ("utf-8-bom", "utf-8-bom"),
            ("UTF-16-LE-BOM", "utf-16-le-bom"),
            ("gbk", "gbk"),
            ("latin-1", "iso8859-1"),
        ],
    )
    def test_canonical_name(self, written, canonical):
        assert encoding_name(written, mark_allowed=True) == canonical

    @pytest.mark.parametrize(
        ("written", "problem"),
        [
            (
                "utf-8-sig",
                "carries its byte-order mark inside the codec; name the byte order and the mark instead: utf-8, utf-8-bom",
            ),
            (
                "utf-16",
                "name the byte order and the mark instead: utf-16-le, utf-16-le-bom, utf-16-be, utf-16-be-bom",
            ),
            (
                "gbk-bom",
                "only utf-16-be, utf-16-le, utf-32-be, utf-32-le, utf-8 take a -bom suffix",
            ),
            ("base64", "'base64' is not a text encoding Python knows"),
            ("nope-8", "'nope-8' is not a text encoding Python knows"),
            ("utf-16-le-bom", "the byte-order mark is recognized on its own; name 'utf-16-le'"),
        ],
    )
    def test_rejected_names_say_why(self, written, problem):
        mark_allowed = written != "utf-16-le-bom"
        with pytest.raises(ValueError, match=re.escape(problem)):
            encoding_name(written, mark_allowed=mark_allowed)

    def test_convention_encoding_spells_the_mark(self):
        assert convention_encoding("utf-8") == FileEncoding()
        assert convention_encoding("utf-8-bom") == FileEncoding(b"\xef\xbb\xbf", "utf-8")
        assert convention_encoding("utf-16-le-bom") == FileEncoding(b"\xff\xfe", "utf-16-le")
        assert convention_encoding("gbk") == FileEncoding(b"", "gbk")


class TestProseLineSpans:
    def test_code_and_math_blocks_excluded(self, tmp_path):
        doc = write_doc(
            tmp_path,
            "a.md",
            "intro\n\n```\nfenced\n```\n\n$$\nx=y\n$$\n\noutro\n",
        )
        kept = [line for _, line in prose_line_spans(doc)]
        assert "intro" in kept
        assert "outro" in kept
        assert "fenced" not in kept
        assert "x=y" not in kept

    def test_inline_code_masked(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "see `code $x$` end\n")
        lines = [text for _, text in prose_line_spans(doc)]
        assert "$" not in lines[0]
        assert len(lines[0]) == len("see `code $x$` end")

    def test_inline_math_masked(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "see $a TODO$ end\n")
        lines = [text for _, text in prose_line_spans(doc)]
        assert "$" not in lines[0]
        assert "TODO" not in lines[0]
        assert len(lines[0]) == len("see $a TODO$ end")

    def test_inline_math_masked_keeps_line_prefix(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "- item $x$ tail\n## $y$ head\n")
        lines = dict(prose_line_spans(doc))
        assert lines[0] == "- item     tail"
        assert lines[1] == "##     head"

    def test_multiline_inline_math_masked(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "para $a\nb$ tail\n")
        lines = dict(prose_line_spans(doc))
        assert lines[0] == "para   "
        assert lines[1] == "   tail"

    def test_multiline_code_span_masked(self, tmp_path):
        # A code span may wrap onto the next line; the token-span mask blanks
        # each line's slice of the span.
        doc = write_doc(tmp_path, "a.md", "bad `$$\nunpaired` tail\n")
        lines = dict(prose_line_spans(doc))
        assert lines[0] == "bad    "
        assert lines[1] == "          tail"

    def test_double_backtick_code_span_masked_whole(self, tmp_path):
        # The span's delimiters are two backticks with a single backtick
        # inside; the whole span blanks, inner backtick included.
        doc = write_doc(tmp_path, "a.md", "a ``x ` y`` b TODO\n")
        lines = [text for _, text in prose_line_spans(doc)]
        assert lines[0] == "a           b TODO"

    def test_code_span_masked_keeps_line_prefix(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "- item `code` tail\n## `h` head\n")
        lines = dict(prose_line_spans(doc))
        assert lines[0] == "- item        tail"
        assert lines[1] == "##     head"

    def test_table_cells_masked_left_to_right(self, tmp_path):
        # A table row's cells are middle segments of one raw line, several
        # inline tokens sharing it; each locates after the previous one, and
        # duplicate cell text never matches an earlier cell's position.
        doc = write_doc(
            tmp_path,
            "a.md",
            "| Layer | b | Things |\n| --- | --- | --- |\n| render | b | `$$` and `\\(` spans |\n",
        )
        lines = dict(prose_line_spans(doc))
        assert lines[2] == "| render | b |      and      spans |"

    def test_table_cell_with_inline_math_masked(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "| a | b |\n| --- | --- |\n| `$x$` | TODO |\n")
        lines = dict(prose_line_spans(doc))
        assert lines[2] == "|       | TODO |"

    def test_unpaired_backtick_left_visible(self, tmp_path):
        # No code span exists, so nothing is blanked — the parser's children
        # decide, not the raw backtick characters.
        doc = write_doc(tmp_path, "a.md", "unclosed ` backtick\n")
        lines = dict(prose_line_spans(doc))
        assert lines[0] == "unclosed ` backtick"

    def test_padded_multiline_code_span_masked(self, tmp_path):
        # Parser-normalized content (newline flattened, flanking space
        # stripped) still locates its span: pairing, not content search.
        doc = write_doc(tmp_path, "a.md", "x ` a\nb ` y\n")
        lines = dict(prose_line_spans(doc))
        assert lines[0] == "x    "
        assert lines[1] == "    y"

    def test_frontmatter_excluded(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "---\nTODO: meta\n---\nbody\n")
        kept = [line for _, line in prose_line_spans(doc)]
        assert "TODO: meta" not in kept
        assert "body" in kept


class TestLatexDelimiterPositions:
    def test_real_and_escaped_delimiters(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", R"\(x\) and \\(y) and \[z\]" + "\n")
        positions = [(line, char) for line, _, char in latex_delimiter_positions(doc)]
        assert positions == [(0, "("), (0, ")"), (0, "["), (0, "]")]

    def test_delimiters_in_code_spans_ignored(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "code `\\(x\\)` plain \\(y\\)\n")
        positions = [char for _, _, char in latex_delimiter_positions(doc)]
        assert positions == ["(", ")"]


class TestIterLinks:
    def test_links_images_and_fragments(self, tmp_path):
        doc = write_doc(
            tmp_path,
            "a.md",
            "[text](other.md#sec) and ![alt](img/pic.png) and <https://x.y/z>\n",
        )
        hrefs = {link.href for link in iter_links(doc)}
        assert hrefs == {"other.md#sec", "img/pic.png", "https://x.y/z"}

    def test_bare_urls_report_their_own_line(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "one\ntwo\nthree www.example.com\n")
        assert list(iter_links(doc)) == [Link("http://www.example.com", 3, 7, True)]

    def test_link_inside_code_span_not_reported(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "use `[x](missing.md)` verbosely\n")
        assert list(iter_links(doc)) == []

    def test_links_report_their_own_line_and_column(self, tmp_path):
        # A link on the third line of a multi-line paragraph reports that
        # line, not the paragraph's first (the parser era had no inline
        # child positions; the scan does), and the column of its own opener.
        doc = write_doc(
            tmp_path,
            "a.md",
            "first line\nsecond line\nthird [x](other.md) and\n![alt](img.png)\n",
        )
        assert list(iter_links(doc)) == [Link("other.md", 3, 7), Link("img.png", 4, 1)]

    def test_images_report_their_own_line_and_column(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "see ![alt](img.png) here\n")
        assert [(image.alt, image.line, image.col) for image in doc.iter_images()] == [
            ("alt", 1, 5)
        ]

    def test_positions_match_a_naive_line_walk(self, tmp_path):
        # The scan locates a content offset by binary search over line
        # starts; its answer is the naive walk's — every offset of a
        # paragraph whose lines carry spans, containers, tabs, and a table.
        text = (
            "> - # Head $m$ tail\n"
            "> - para with `code\n>   span` and $x\n  y$ and [a\nb](u.md) end\n"
            "-\ttabbed\t`c` [l](v.md)\n"
            "| `a` | $b$ |\n| --- | --- |\n| [c](d.md) | x |\n"
        )
        doc = write_doc(tmp_path, "a.md", text)
        for unit in doc._scanner.units:
            for offset in range(len(unit.content) + 3):
                assert doc._unit_position(unit, offset) == _naive_position(unit, offset)

    def test_long_paragraph_scans_in_bounded_time(self, tmp_path):
        # A 2000-line paragraph once took about 9 s: every inline span
        # re-split the paragraph and walked it to its line. The bound is
        # generous for slow machines — the scan now takes tens of ms.
        text = "\n".join(f"line {i} with `code {i}` and $x_{i}$ here" for i in range(2000))
        start = perf_counter()
        doc = write_doc(tmp_path, "a.md", text + "\n")
        assert perf_counter() - start < 2.0
        assert len(iter_inline_math(doc)) == 2000
        assert len(prose_lines(doc)) == 2000


class TestHrefToPurePosix:
    def test_decode_and_normalize(self):
        path = href_to_pure_posix("docs/my%20file.md")
        assert path.parts == ("docs", "my file.md")


class TestScannerSemantics:
    """Pinned behaviors of the self-contained scan."""

    def test_inline_math_reports_raw_columns(self, tmp_path):
        # Inside a heading prefix the math's column is its raw position —
        # the parser-era implementation could only count from the content.
        doc = write_doc(tmp_path, "a.md", "# Head $m$ tail\n")
        located = iter_inline_math(doc)[0]
        assert (located.line, located.col) == (1, 8)

    def test_escaped_backtick_does_not_break_later_code_span(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "escaped \\` and `code` too\n")
        lines = dict(prose_line_spans(doc))
        assert lines[0] == "escaped \\` and        too"

    def test_unclosed_math_block_is_prose(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "$$\nx\n")
        assert doc.math_blocks == []
        assert [text for _, text in prose_line_spans(doc)] == ["$$", "x"]

    def test_unicode_line_separators_stay_inside_their_line(self, tmp_path):
        # CommonMark line endings are \n, \r\n, and \r alone; U+2028, U+0085,
        # \f, \v are ordinary characters, so line numbers and columns never
        # drift — str.splitlines would have broken the line at each of them.
        for separator in ("\u2028", "\u2029", "\x85", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e"):
            doc = write_doc(tmp_path, "a.md", f"first{separator}second\n\n[x](gone.md)\n")
            assert len(doc.lines) == 3, repr(separator)
            assert [line.text for line in prose_lines(doc)] == [
                f"first{separator}second",
                "",
                "[x](gone.md)",
            ]
            assert list(iter_links(doc)) == [Link("gone.md", 3, 1)]
            doc = write_doc(
                tmp_path, "a.md", f"# T{separator}x\n\n<!-- md-check-disable-file -->\n"
            )
            assert misplaced_file_verbs(doc) == [(2, 0)], repr(separator)

    def test_empty_and_trailing_newline_shapes(self, tmp_path):
        assert [line.text for line in prose_lines(write_doc(tmp_path, "a.md", ""))] == []
        assert write_doc(tmp_path, "a.md", "\n").lines == [""]
        assert write_doc(tmp_path, "a.md", "a\n\n").lines == ["a", ""]
        assert write_doc(tmp_path, "a.md", "a").lines == ["a"]

    def test_math_block_content_is_the_raw_slice(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "  $$\n  x\n  $$\n")
        assert doc.math_blocks[0].content == "\n  x\n  "

    def test_frontmatter_body_is_an_exclusion_zone(self, tmp_path):
        # The scan starts after the block: no ghost setext heading, no
        # phantom anchor — the body is data, not Markdown.
        doc = write_doc(tmp_path, "a.md", "---\ntitle: T\n---\n# Real\n")
        assert [(h.level, h.text) for h in doc.headings()] == [(1, "Real")]
        assert doc.effective_anchors() == ["real"]

    def test_frontmatter_interior_constructs_are_not_scanned(self, tmp_path):
        # Links, math, and fences inside the body leave no trace, and a
        # fence opened there can no longer swallow the closer line and
        # the document beyond it.
        doc = write_doc(
            tmp_path,
            "a.md",
            "---\nlink: [x](gone.md)\nfence: |\n  ```\n---\nprose $m$ here\n",
        )
        assert list(iter_links(doc)) == []
        assert len(iter_inline_math(doc)) == 1
        assert doc.fences == []
        assert [line.text for line in prose_lines(doc)] == ["prose $m$ here"]

    def test_table_cell_content_is_trimmed(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "|  a  |\n| --- |\n| b |\n")
        units = [unit.content for unit in doc._scanner.units]
        assert "a" in units
        assert "b" in units

    def test_blockquote_lines_are_one_paragraph(self, tmp_path):
        # The quote marker of the paragraph's own container is not a new
        # block: the content after it decides, and it starts nothing.
        doc = write_doc(tmp_path, "a.md", "> quote one\n> quote two\n")
        assert [p.content for p in iter_paragraphs(doc)] == ["quote one\nquote two"]

    def test_nested_list_continuation_fits_its_item(self, tmp_path):
        # A nested item's content column is absolute (past every marker
        # above it); its continuation line must be judged against that.
        doc = write_doc(tmp_path, "a.md", "- - a\n    b\n")
        assert [p.lines for p in iter_paragraphs(doc)] == [[(0, 4), (1, 4)]]
        doc = write_doc(tmp_path, "b.md", "> - a\n>   b\n")
        assert [p.lines for p in iter_paragraphs(doc)] == [[(0, 4), (1, 4)]]

    def test_emphasis_opening_a_line_is_not_a_bullet(self, tmp_path):
        # A marker is one only with a space after it (or an empty item):
        # `**bold**` continuing a paragraph is emphasis, not a list item.
        doc = write_doc(tmp_path, "a.md", "see the reference:\n**[docs](docs/)**.\n")
        assert [p.content for p in iter_paragraphs(doc)] == [
            "see the reference:\n**[docs](docs/)**."
        ]
        doc = write_doc(tmp_path, "b.md", "para\n*item without space\n")
        assert [p.content for p in iter_paragraphs(doc)] == ["para\n*item without space"]
        doc = write_doc(tmp_path, "c.md", "para\n* item\n")
        # a real bullet interrupts: the item's text is its own paragraph
        assert [p.content for p in iter_paragraphs(doc)] == ["para", "item"]

    def test_table_interrupts_paragraph_and_keeps_preceding_lines(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "para1\npara2\n| a | b |\n| --- | --- |\n| 1 | 2 |\n")
        assert [p.content for p in iter_paragraphs(doc)] == ["para1\npara2"]

    def test_pipeless_header_before_delim_is_not_a_table(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "header\n| --- |\n| 1 |\n")
        assert [p.content for p in iter_paragraphs(doc)] == ["header\n| --- |\n| 1 |"]

    def test_table_inside_blockquote_keeps_all_body_rows(self, tmp_path):
        doc = write_doc(
            tmp_path, "a.md", "> | a | b |\n> | --- | --- |\n> | 1 | 2 |\n> | 3 | 4 |\n"
        )
        assert iter_paragraphs(doc) == []

    def test_table_opening_on_list_marker_line_scans_cleanly(self, tmp_path):
        doc = write_doc(
            tmp_path, "a.md", "- | a | b |\n  | --- | --- |\n  | 1 | 2 |\n  | 3 | 4 |\n"
        )
        assert iter_paragraphs(doc) == []

    def test_lazy_continuation_keeps_open_containers_alive(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "> a\nb\n> c\n")
        assert [p.content for p in iter_paragraphs(doc)] == ["a\nb\nc"]
        doc = write_doc(tmp_path, "b.md", "> > a\n> b\n> > c\n")
        assert [p.content for p in iter_paragraphs(doc)] == ["a\nb\nc"]
        doc = write_doc(tmp_path, "c.md", "> - a\n> b\n>   c\n")
        assert [p.content for p in iter_paragraphs(doc)] == ["a\nb\nc"]
        doc = write_doc(tmp_path, "d.md", "> a\n    b\n")
        assert [p.content for p in iter_paragraphs(doc)] == ["a\n    b"]

    def test_lazy_continuation_never_turns_outside_dashes_into_setext(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "> a\nb\n---\n")
        assert doc.headings() == []
        assert [p.content for p in iter_paragraphs(doc)] == ["a\nb"]
        doc = write_doc(tmp_path, "b.md", "> a\nb\n===\n")
        assert doc.headings() == []
        assert [p.content for p in iter_paragraphs(doc)] == ["a\nb\n==="]
        doc = write_doc(tmp_path, "c.md", "> a\nb\n> ---\n")
        assert [(h.level, h.text) for h in doc.headings()] == [(2, "a b")]

    def test_only_leading_link_definitions_peel_off_paragraph(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "first line\n[a]: https://example.com\n")
        assert [p.lines for p in iter_paragraphs(doc)] == [[(0, 0), (1, 0)]]
        assert [p.content for p in iter_paragraphs(doc)] == ["first line\n[a]: https://example.com"]
        assert doc._scanner.link_defs == {}
        doc = write_doc(tmp_path, "b.md", "[a]: https://example.com\nfirst\nsecond\n")
        assert [p.lines for p in iter_paragraphs(doc)] == [[(1, 0), (2, 0)]]
        assert doc._scanner.link_defs == {"a": "https://example.com"}


class TestLinkReferenceDefinitions:
    """CommonMark's link reference definition grammar: which lines define
    a label, and what the lines after them are."""

    def scan(self, tmp_path, text: str):
        doc = write_doc(tmp_path, "a.md", text)
        paragraphs = [(p.lines[0][0] + 1, p.content) for p in iter_paragraphs(doc)]
        return (
            doc._scanner.link_defs,
            paragraphs,
            [(h.level, h.text, h.line) for h in doc.headings()],
        )

    @pytest.mark.parametrize(
        ("text", "defs", "paragraphs"),
        [
            # Each paragraph left once the definitions peeled off: (first line, content).
            ('[foo]: /url "title"\n\n[foo]\n', {"foo": "/url"}, [(3, "[foo]")]),
            (
                "   [foo]: \n      /url  \n           'the title'  \n\n[foo]\n",
                {"foo": "/url"},
                [(5, "[foo]")],
            ),
            (
                "[Foo*bar\\]]:my_(url) 'title (with parens)'\n\n[Foo*bar\\]]\n",
                {"foo*bar]": "my_(url)"},
                [(3, "[Foo*bar\\]]")],
            ),
            (
                "[Foo bar]:\n<my url>\n'title'\n\n[Foo bar]\n",
                {"foo bar": "my url"},
                [(5, "[Foo bar]")],
            ),
            # A title may run over lines, but not over a blank line.
            (
                "[foo]: /url '\ntitle\nline1\nline2\n'\n\n[foo]\n",
                {"foo": "/url"},
                [(7, "[foo]")],
            ),
            (
                "[foo]: /url 'title\n\nwith blank line'\n\n[foo]\n",
                {},
                [(1, "[foo]: /url 'title"), (3, "with blank line'"), (5, "[foo]")],
            ),
            # The destination may move to the next line, not past a blank one.
            ("[foo]:\n/url\n\n[foo]\n", {"foo": "/url"}, [(4, "[foo]")]),
            ('[foo]:\n/url\n"title"\n\n[foo]\n', {"foo": "/url"}, [(5, "[foo]")]),
            ("[foo]:\n    /url\n\n[foo]\n", {"foo": "/url"}, [(4, "[foo]")]),
            ("[foo]:\n\n[foo]\n", {}, [(1, "[foo]:"), (3, "[foo]")]),
            ("[foo]:\n#\n\n[foo]\n", {}, [(1, "[foo]:"), (4, "[foo]")]),
            ("[foo]: <>\n\n[foo]\n", {"foo": ""}, [(3, "[foo]")]),
            # A title needs whitespace between it and the destination.
            (
                "[foo]: <bar>(baz)\n\n[foo]\n",
                {},
                [(1, "[foo]: <bar>(baz)"), (3, "[foo]")],
            ),
            (
                '[foo]: /url\\bar\\*baz "foo\\"bar\\baz"\n\n[foo]\n',
                {"foo": "/urlbar*baz"},
                [(3, "[foo]")],
            ),
            ("[foo]\n\n[foo]: url\n", {"foo": "url"}, [(1, "[foo]")]),
            ("[foo]\n\n[foo]: first\n[foo]: second\n", {"foo": "first"}, [(1, "[foo]")]),
            ("[FOO]: /url\n\n[Foo]\n", {"foo": "/url"}, [(3, "[Foo]")]),
            ("[ΑΓΩ]: /φου\n\n[αγω]\n", {"αγω": "/φου"}, [(3, "[αγω]")]),
            ("[foo]: /url\n", {"foo": "/url"}, []),
            # A label may run over lines too.
            ("[\nfoo\n]: /url\nbar\n", {"foo": "/url"}, [(4, "bar")]),
            # Nothing but whitespace may follow the definition.
            (
                '[foo]: /url "title" ok\n\n[foo]\n',
                {},
                [(1, '[foo]: /url "title" ok'), (3, "[foo]")],
            ),
            (
                '[foo]: /url\n"title" ok\n\n[foo]\n',
                {"foo": "/url"},
                [(2, '"title" ok'), (4, "[foo]")],
            ),
            (
                '[foo]: /url\n"title"\nok\n\n[foo]\n',
                {"foo": "/url"},
                [(3, "ok"), (5, "[foo]")],
            ),
            # Indented four spaces is code; three is the limit before a label.
            (
                '    [foo]: /url "title"\n\n[foo]\n',
                {},
                [(3, "[foo]")],
            ),
            (
                "[foo]: /url\n    [bar]: /baz\n\n[bar]\n",
                {"foo": "/url"},
                [(2, "    [bar]: /baz"), (4, "[bar]")],
            ),
            # A definition cannot interrupt a paragraph.
            ("Foo\n[bar]: /baz\n\n[bar]\n", {}, [(1, "Foo\n[bar]: /baz"), (4, "[bar]")]),
            ("# [Foo]\n[foo]: /url\n> bar\n", {"foo": "/url"}, [(3, "bar")]),
            (
                '[foo]: /foo-url "foo"\n[bar]: /bar-url\n  "bar"\n[baz]: /baz-url\n\n[foo], [bar], [baz]\n',
                {"foo": "/foo-url", "bar": "/bar-url", "baz": "/baz-url"},
                [(6, "[foo], [bar], [baz]")],
            ),
            # Inside containers, across a lazy line included.
            ("> [foo]:\n/url\n\n[foo]\n", {"foo": "/url"}, [(4, "[foo]")]),
            ("- [foo]:\n  /url\n\n[foo]\n", {"foo": "/url"}, [(4, "[foo]")]),
            # Labels: non-blank, bracketed once, at most 999 characters.
            ("[ ]: /url\n\n[ ]\n", {}, [(1, "[ ]: /url"), (3, "[ ]")]),
            ("[]: /url\n\n[foo]\n", {}, [(1, "[]: /url"), (3, "[foo]")]),
            (
                "[foo [bar]]: /url\n\n[foo [bar]]\n",
                {},
                [(1, "[foo [bar]]: /url"), (3, "[foo [bar]]")],
            ),
            (
                "[" + "a" * 1000 + "]: /url\n\n[foo]\n",
                {},
                [(1, "[" + "a" * 1000 + "]: /url"), (3, "[foo]")],
            ),
            # Destinations: parentheses balanced or escaped, no control characters.
            (
                "[foo]: /url(unclosed\n\n[foo]\n",
                {},
                [(1, "[foo]: /url(unclosed"), (3, "[foo]")],
            ),
            ("[foo]: /url\\(x\n\n[foo]\n", {"foo": "/url(x"}, [(3, "[foo]")]),
            ("[foo]: /url(a(b(c)d)e)\n\n[foo]\n", {"foo": "/url(a(b(c)d)e)"}, [(3, "[foo]")]),
            ("[foo]: <a(b>\n\n[foo]\n", {"foo": "a(b"}, [(3, "[foo]")]),
            ("[foo]: <abcdefg>\n\n[foo]\n", {"foo": "abcdefg"}, [(3, "[foo]")]),
            ("[foo]: <a\\>b>\n\n[foo]\n", {"foo": "a>b"}, [(3, "[foo]")]),
            ("[foo]: <a<b>\n\n[foo]\n", {}, [(1, "[foo]: <a<b>"), (3, "[foo]")]),
            (
                "[foo]: <a\nb>\n\n[foo]\n",
                {},
                [(1, "[foo]: <a\nb>"), (4, "[foo]")],
            ),
            (
                "[foo]: /ur\x01l\n\n[foo]\n",
                {},
                [(1, "[foo]: /ur\x01l"), (3, "[foo]")],
            ),
        ],
    )
    def test_definition_grammar(self, tmp_path, text, defs, paragraphs):
        assert self.scan(tmp_path, text)[:2] == (defs, paragraphs)

    def test_underline_after_complete_definitions(self, tmp_path):
        # A definition is no heading text, so the underline line is an
        # ordinary line — one the next line continues...
        defs, paragraphs, headings = self.scan(tmp_path, "[foo]: /url\n===\n[foo]\n")
        assert (defs, paragraphs, headings) == ({"foo": "/url"}, [(2, "===\n[foo]")], [])
        # ...or a thematic break...
        assert self.scan(tmp_path, "[foo]: /url\n---\n[foo]\n") == (
            {"foo": "/url"},
            [(3, "[foo]")],
            [],
        )
        # ...and text after the definitions takes the underline, from its own line.
        defs, paragraphs, headings = self.scan(tmp_path, "[foo]: /url\nbar\n===\n[foo]\n")
        assert (defs, paragraphs) == ({"foo": "/url"}, [(4, "[foo]")])
        assert headings == [(1, "bar", 2)]

    def test_underline_after_label_alone(self, tmp_path):
        # A label that never got its destination is paragraph text: the
        # underline closes it as a heading, as the reference
        # implementations do, and a dash line of any length underlines.
        for text, level in (
            ("[foo]:\n===\n\n[foo]\n", 1),
            ("[foo]:\n--\n\n[foo]\n", 2),
            ("[foo]:\n---\n\n[foo]\n", 2),
        ):
            defs, _, headings = self.scan(tmp_path, text)
            assert defs == {}
            assert [(h[0], h[2]) for h in headings] == [(level, 1)]
        # `$$` opens no CommonMark block, so it is the destination.
        assert self.scan(tmp_path, "[foo]:\n$$\n\n[foo]\n")[0] == {"foo": "$$"}


class TestParagraphBlocks:
    """Paragraph leaf blocks mapped onto raw lines: what is one and what is not."""

    def blocks(self, tmp_path, text: str) -> list[list[tuple[int, int]]]:
        return [p.lines for p in iter_paragraphs(write_doc(tmp_path, "a.md", text))]

    def test_headings_and_cells_are_not_paragraphs(self, tmp_path):
        text = "# ATX\n\nTitle\ncontinues\n=====\n\n| a |\n| --- |\n| c |\n\npara\n"
        assert self.blocks(tmp_path, text) == [[(10, 0)]]

    def test_list_item_lines_start_past_the_marker(self, tmp_path):
        # The first line's base sits past "- ", a continuation's past the
        # item's content indent; the lazy line has no prefix at all.
        assert self.blocks(tmp_path, "- one\n  two\n") == [[(0, 2), (1, 2)]]
        assert self.blocks(tmp_path, "> one\nlazy\n") == [[(0, 2), (1, 0)]]
        assert self.blocks(tmp_path, "    indented\n") == []

    def test_spans_come_in_content_offsets(self, tmp_path):
        doc = write_doc(tmp_path, "a.md", "a `code\nspan` and $x\ny$ and <!-- c\nd -->\n")
        (para,) = iter_paragraphs(doc)
        assert para.content == "a `code\nspan` and $x\ny$ and <!-- c\nd -->"
        assert para.protected == [(2, 13), (18, 23)]
        assert para.html == [(28, 40)]


class TestDollarMath:
    """The inline $ pairing grammar and its three knobs."""

    def doc_with(self, tmp_path, text: str, **grammar):
        return write_doc(tmp_path, "a.md", text, math=DollarMath(**grammar))

    def test_default_grammar_is_strict(self, tmp_path):
        # Whitespace against a delimiter and a digit touching one each
        # fail the pair; a paragraph-initial $ has no preceding character.
        doc = write_doc(tmp_path, "a.md", "a $ x$ b 5$m$ n $x$6\n")
        assert list(iter_inline_math(doc)) == []

    def test_leading_math_no_longer_wraps_around(self, tmp_path):
        # The parser-era port read the block's LAST character as the
        # predecessor of a $ at offset 0; a trailing digit used to reject
        # a paragraph-initial pair. The scan now sees no predecessor.
        doc = write_doc(tmp_path, "a.md", "$x$ tail 7\n")
        assert [(m.source, m.display) for m in iter_inline_math(doc)] == [("x", False)]

    def test_allow_space_admits_padded_pairs(self, tmp_path):
        doc = self.doc_with(tmp_path, "a $ x $ b\n", allow_space=True)
        assert [m.source for m in iter_inline_math(doc)] == [" x "]

    def test_allow_digits_admits_digit_adjacent_pairs(self, tmp_path):
        doc = self.doc_with(tmp_path, "5$m$ and $x$6\n", allow_digits=True)
        assert [m.source for m in iter_inline_math(doc)] == ["m", "x"]

    def test_double_dollar_single_mode_leaves_literal_dollars(self, tmp_path):
        # The legacy decode: $$x$$ is a literal $, the math x, another $.
        doc = self.doc_with(tmp_path, "a $$x$$ b\n", double_display=False)
        assert [(m.source, m.display) for m in iter_inline_math(doc)] == [("x", False)]
        assert dict(prose_line_spans(doc)) == {0: "a $   $ b"}

    def test_double_dollar_display_mode_is_the_default(self, tmp_path):
        # No grammar given: the whole $$x$$ is one display-math span,
        # masked whole — no literal dollars survive for the $$ count.
        doc = write_doc(tmp_path, "a.md", "a $$x$$ b\n")
        assert [(m.source, m.display) for m in iter_inline_math(doc)] == [("x", True)]
        assert dict(prose_line_spans(doc)) == {0: "a       b"}

    def test_display_mode_unmatched_double_falls_back_to_singles(self, tmp_path):
        doc = self.doc_with(tmp_path, "a $$x b\n", double_display=True)
        assert list(iter_inline_math(doc)) == []
        assert dict(prose_line_spans(doc)) == {0: "a $$x b"}


class TestDiscover:
    def test_directory_recursion_and_dedup(self, tmp_path):
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "a.md").write_text("a", encoding="utf-8", newline="\n")
        (tmp_path / "b.md").write_text("b", encoding="utf-8", newline="\n")
        (tmp_path / "node_modules").mkdir()
        (tmp_path / "node_modules" / "skipped.md").write_text("s", encoding="utf-8", newline="\n")
        (tmp_path / "c.txt").write_text("not markdown", encoding="utf-8", newline="\n")
        found = discover([tmp_path, tmp_path / "b.md"])
        assert {p.name for p in found} == {"a.md", "b.md"}

    def test_hidden_directories_skipped(self, tmp_path):
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "plan.md").write_text("p", encoding="utf-8", newline="\n")
        (tmp_path / ".git").mkdir()
        (tmp_path / ".git" / "msg.md").write_text("g", encoding="utf-8", newline="\n")
        (tmp_path / "real.md").write_text("r", encoding="utf-8", newline="\n")
        assert [p.name for p in discover([tmp_path])] == ["real.md"]

    def test_explicit_file_in_hidden_dir_still_checked(self, tmp_path):
        hidden = tmp_path / ".claude" / "plan.md"
        hidden.parent.mkdir()
        hidden.write_text("p", encoding="utf-8", newline="\n")
        assert [p.name for p in discover([hidden])] == ["plan.md"]

    def test_exclude_patterns_filter_discovery(self, tmp_path):
        (tmp_path / "inbox").mkdir()
        (tmp_path / "inbox" / "notes.md").write_text("n", encoding="utf-8", newline="\n")
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "guide.md").write_text("g", encoding="utf-8", newline="\n")
        found = discover([tmp_path], exclude=["inbox"])
        assert [p.name for p in found] == ["guide.md"]

    def test_exclude_glob_over_path(self, tmp_path):
        (tmp_path / "drafts").mkdir()
        (tmp_path / "drafts" / "wip.md").write_text("w", encoding="utf-8", newline="\n")
        assert discover([tmp_path], exclude=["drafts/*.md"]) == []

    def test_exclude_matches_case_sensitively_on_every_platform(self, tmp_path):
        (tmp_path / "Inbox").mkdir()
        (tmp_path / "Inbox" / "notes.md").write_text("n", encoding="utf-8", newline="\n")
        found = discover([tmp_path], exclude=["inbox"])
        assert [p.name for p in found] == ["notes.md"]

    def test_exclude_does_not_drop_explicit_files(self, tmp_path):
        doc = tmp_path / "notes.md"
        doc.write_text("n", encoding="utf-8", newline="\n")
        assert [p.name for p in discover([doc], exclude=["notes.md"])] == ["notes.md"]

    def test_missing_path_raises(self, tmp_path):
        try:
            discover([tmp_path / "nope.md"])
        except FileNotFoundError:
            pass
        else:
            raise AssertionError("expected FileNotFoundError")


class TestBareUrls:
    """A bare URL in prose is a link the way GitHub's autolink extension
    makes one; the cases are the reference parser's own boundaries."""

    def hrefs(self, tmp_path, text: str) -> list[str]:
        path = tmp_path / "a.md"
        path.write_text(text + "\n", encoding="utf-8", newline="\n")
        return [link.href for link in iter_links(Document(path))]

    def test_www_gets_the_http_scheme_and_schemes_stay(self, tmp_path):
        assert self.hrefs(
            tmp_path, "See www.commonmark.org, https://example.com/path and ftp://host/dir now."
        ) == ["http://www.commonmark.org", "https://example.com/path", "ftp://host/dir"]

    def test_a_scheme_is_compared_without_case_and_kept_as_written(self, tmp_path):
        assert self.hrefs(tmp_path, "HTTP://Example.COM/x") == ["HTTP://Example.COM/x"]

    def test_www_is_matched_as_written(self, tmp_path):
        assert self.hrefs(tmp_path, "WWW.example.com and Www.example.com") == []

    def test_other_schemes_and_other_letters_before_are_not_linked(self, tmp_path):
        for text in ("git+ssh://example.com", "xhttps://example.com", "xhttp://www.example.com"):
            assert self.hrefs(tmp_path, text) == [], text

    def test_trailing_punctuation_leaves_the_url(self, tmp_path):
        assert self.hrefs(tmp_path, "Read www.example.com!!! Seriously.") == [
            "http://www.example.com"
        ]
        assert self.hrefs(tmp_path, "www.example.com/path.") == ["http://www.example.com/path"]
        assert self.hrefs(tmp_path, "www.example.com") == ["http://www.example.com"]

    def test_an_unmatched_parenthesis_leaves_the_url(self, tmp_path):
        assert self.hrefs(tmp_path, "(see www.example.com)") == ["http://www.example.com"]
        assert self.hrefs(tmp_path, "http://e.org/wiki/Pikachu_(Electric)") == [
            "http://e.org/wiki/Pikachu_(Electric)"
        ]
        assert self.hrefs(tmp_path, "http://e.org/wiki/Pikachu_(Electric))") == [
            "http://e.org/wiki/Pikachu_(Electric)"
        ]

    def test_a_closing_entity_leaves_the_url(self, tmp_path):
        assert self.hrefs(tmp_path, "https://example.com/&copy; and more") == [
            "https://example.com/"
        ]
        assert self.hrefs(tmp_path, "https://example.com/x;") == ["https://example.com/x"]

    def test_what_a_www_may_follow(self, tmp_path):
        for text in (
            "xwww.example.com",
            "/www.example.com",
            '"www.example.com"',
            "<www.example.com>",
            "a.www.example.com",
        ):
            assert self.hrefs(tmp_path, text) == [], text
        assert self.hrefs(tmp_path, "*www.example.com*") == ["http://www.example.com"]
        assert self.hrefs(tmp_path, "(www.example.com)") == ["http://www.example.com"]
        assert self.hrefs(tmp_path, "www.example.com") == ["http://www.example.com"]

    def test_underscore_in_the_last_two_segments_is_no_host(self, tmp_path):
        for text in ("www.xxx.yyy._zzz", "www.xxx._yyy.zzz", "http://foo_bar/", "http://-foo/"):
            assert self.hrefs(tmp_path, text) == [], text
        assert self.hrefs(tmp_path, "www._xxx.yyy.zzz") == ["http://www._xxx.yyy.zzz"]
        assert self.hrefs(tmp_path, "http://foo.bar/baz_x") == ["http://foo.bar/baz_x"]

    def test_a_scheme_host_needs_no_period_and_may_carry_a_port(self, tmp_path):
        assert self.hrefs(tmp_path, "http://localhost:8000/docs") == ["http://localhost:8000/docs"]

    def test_nothing_inside_an_open_bracket_is_one(self, tmp_path):
        assert self.hrefs(tmp_path, "[www.example.com](/x) and ![www.example.com](img.png)") == [
            "/x",
            "img.png",
        ]
        assert self.hrefs(tmp_path, "[see www.example.com]") == []

    def test_code_and_the_angle_autolink(self, tmp_path):
        assert self.hrefs(tmp_path, "`www.example.com`") == []
        assert self.hrefs(tmp_path, "```\nwww.example.com\n```\n") == []
        assert self.hrefs(tmp_path, "<https://example.com>") == ["https://example.com"]

    def test_the_url_text_is_taken_raw(self, tmp_path):
        assert self.hrefs(tmp_path, "https://example.com/?a=1&b=2 then") == [
            "https://example.com/?a=1&b=2"
        ]
        assert self.hrefs(tmp_path, "https://example.com/a[1] then") == ["https://example.com/a[1]"]

    def test_the_whitespace_the_text_scan_knows_is_ascii(self, tmp_path):
        # The reference parser's scan knows the ASCII space, tab, and the
        # line endings alone: a non-breaking space, a vertical tab, or a form
        # feed is part of the URL, and a ``www.`` after one is not linked.
        assert self.hrefs(tmp_path, "www.example.com/foo\u00a0bar") == [
            "http://www.example.com/foo\u00a0bar"
        ]
        assert self.hrefs(tmp_path, "www.example.com/foo\x0bbar") == [
            "http://www.example.com/foo\x0bbar"
        ]
        assert self.hrefs(tmp_path, "\u00a0www.example.com") == []
        assert self.hrefs(tmp_path, "\x0cwww.example.com") == []

    def test_a_symbol_is_a_host_character_and_the_underscore_rule_sees_the_ascii_prefix(
        self, tmp_path
    ):
        # A host character is anything but whitespace and punctuation — a
        # symbol passes, ``©`` included. The reference parser scans bytes and
        # stops inside the first non-ASCII character, so an underscore after
        # one never counts — and one before it still does.
        assert self.hrefs(tmp_path, "http://©example.com") == ["http://©example.com"]
        assert self.hrefs(tmp_path, "http://«example.com") == []
        assert self.hrefs(tmp_path, "http://例_.com") == ["http://例_.com"]
        assert self.hrefs(tmp_path, "www.例_.com") == ["http://www.例_.com"]
        assert self.hrefs(tmp_path, "http://foo_.例.com") == []

    def test_a_unicode_host(self, tmp_path):
        assert self.hrefs(tmp_path, "www.例え.jp") == ["http://www.例え.jp"]

    def test_an_email_address_is_not_a_link(self, tmp_path):
        assert self.hrefs(tmp_path, "write to support@example.com") == []

    def test_every_link_record_carries_its_bare_flag(self, tmp_path):
        # The scan always finds the bare URLs; a rule reads the flag and
        # its own option decides — url_unreachable.bare_urls — whether
        # a bare one is among its links.
        path = tmp_path / "a.md"
        path.write_text(
            "[x](https://e.com) www.e.io <https://e.net>\n", encoding="utf-8", newline="\n"
        )
        assert [(link.href, link.bare) for link in iter_links(Document(path))] == [
            ("https://e.com", False),
            ("http://www.e.io", True),
            ("https://e.net", False),
        ]

    def test_scan_inline_flags_a_bare_url(self):
        assert scan_inline("www.example.com", {}, DollarMath()).links == [
            ("http://www.example.com", 0, True)
        ]
        assert scan_inline("[x](y)", {}, DollarMath()).links == [("y", 0, False)]
