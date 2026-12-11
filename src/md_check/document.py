"""Document discovery, scanning, and line-level utilities.

Every rule is built on one self-contained scan of the raw text: block
containers (blockquotes, list items) strip their prefixes, leaf blocks
(fences, indented code, ``$$`` math, HTML blocks, headings, paragraphs,
tables) map their line spans, and a single inline pass over each prose
block's content locates code spans, math spans, links, images, and
autolinks directly — positions by construction, mapped back onto the raw
lines they came from. The scan reproduces the CommonMark behaviors the
rules read: fence and code-span pairing, setext headings, the ``$$``
block grammar (raw-slice content, blank-line abort), the strict inline
``$`` pairing (including its position-zero wraparound quirk), paragraph
interruption (``$$`` blocks and indented code never interrupt), link
reference definitions across their label, destination, and title lines,
and link destinations as written (backslash escapes resolved). Frontmatter
is an exclusion zone by
construction — the scan starts after the block, so its body yields no
headings, links, math, or fences.
"""

from __future__ import annotations

from bisect import bisect_right
import codecs
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatch
from html import entities as _html_entities
import json
from pathlib import Path, PurePosixPath
import re
import tomllib
from urllib.parse import unquote

import yaml

from md_check import schema
from md_check.util import joined

#: Directory names never descended into during directory discovery.
SKIP_DIRS = frozenset({"node_modules", "__pycache__"})

#: Extensions picked up when a directory is passed on the command line.
MARKDOWN_SUFFIXES = (".md", ".markdown")

#: Byte-order marks and the codecs that spell them, longest first — a
#: UTF-32 LE mark opens with the UTF-16 LE bytes.
_BOM_CODECS: tuple[tuple[bytes, str], ...] = (
    (b"\x00\x00\xfe\xff", "utf-32-be"),
    (b"\xff\xfe\x00\x00", "utf-32-le"),
    (b"\xfe\xff", "utf-16-be"),
    (b"\xff\xfe", "utf-16-le"),
    (b"\xef\xbb\xbf", "utf-8"),
)

#: The byte-order mark of each UTF codec, by canonical codec name.
BOM_BY_CODEC: dict[str, bytes] = {codec: mark for mark, codec in _BOM_CODECS}

#: Suffix of an encoding named in configuration that asks for the
#: byte-order mark: ``utf-8-bom``, ``utf-16-le-bom``. Without it the name
#: is the mark-less spelling.
BOM_SUFFIX = "-bom"

#: Codecs that carry the byte-order mark inside themselves — ``utf-16``
#: and ``utf-32`` pick a byte order and write a mark, ``utf-8-sig`` strips
#: and adds one — with the spellings that say the same thing explicitly.
#: An encoding named in configuration uses the explicit spellings.
_BOM_INSIDE_CODECS: dict[str, tuple[str, ...]] = {
    "utf-8-sig": ("utf-8", "utf-8-bom"),
    "utf-16": ("utf-16-le", "utf-16-le-bom", "utf-16-be", "utf-16-be-bom"),
    "utf-32": ("utf-32-le", "utf-32-le-bom", "utf-32-be", "utf-32-be-bom"),
}


@dataclass(frozen=True)
class FileEncoding:
    """How one file spells its text on disk: its leading byte-order mark
    (empty when it carries none), its codec, and the line ending its
    lines end with (``\\n``, ``\\r\\n``, or ``\\r``).

    ``endings`` lists every line-ending style the file's text holds — one
    member for a consistent file, more for a mixed one. ``newline`` is the
    one style the file is written back with (CRLF when the file holds any,
    CR when it holds no LF, else LF), so a mixed file's write-back spells
    every line that one way; ``endings`` is what a line-ending rule judges
    and is not part of the identity two spellings are compared by.
    """

    bom: bytes = b""
    codec: str = "utf-8"
    newline: str = "\n"
    endings: frozenset[str] = field(default_factory=frozenset, compare=False)

    def encode(self, text: str) -> bytes:
        """The bytes that write LF-ended, mark-less ``text`` back the way
        the file was written."""
        return self.bom + text.replace("\n", self.newline).encode(self.codec)

    @property
    def name(self) -> str:
        """The encoding in words: ``utf-8``, ``utf-16-le``, or
        ``utf-8 with a byte-order mark``."""
        return self.codec + (" with a byte-order mark" if self.bom else "")

    @property
    def mixed_endings(self) -> bool:
        """Whether the file's text holds more than one line-ending style."""
        return len(self.endings) > 1

    @property
    def line_ending_names(self) -> str:
        """The line-ending styles in words, joined: ``lf``, ``lf and crlf``,
        ``lf, crlf, and cr``."""
        endings = self.endings or {self.newline}
        return joined(LINE_ENDING_NAMES[style] for style in LINE_ENDING_ORDER if style in endings)

    def describe(self) -> str:
        """The whole spelling in words: ``utf-16-le with a byte-order
        mark, crlf line endings``; a file holding several styles says so —
        ``utf-8, mixed lf and crlf line endings``."""
        mixed = "mixed " if self.mixed_endings else ""
        return f"{self.name}, {mixed}{self.line_ending_names} line endings"


#: The line endings a document convention can name (``[global.content]
#: line_ending_mismatch.expected``), as the style each spells.
LINE_ENDING_STYLES: dict[str, str] = {"lf": "\n", "crlf": "\r\n", "cr": "\r"}

#: The reverse of :data:`LINE_ENDING_STYLES`, for finding messages.
LINE_ENDING_NAMES: dict[str, str] = {style: name for name, style in LINE_ENDING_STYLES.items()}

#: The styles in the order they are named in words.
LINE_ENDING_ORDER: tuple[str, ...] = (
    LINE_ENDING_STYLES["lf"],
    LINE_ENDING_STYLES["crlf"],
    LINE_ENDING_STYLES["cr"],
)


def _split_mark(value: str) -> tuple[str, bool]:
    """An encoding name split into its codec and whether it asks for the
    byte-order mark (the :data:`BOM_SUFFIX`, any letter case)."""
    stem, separator, suffix = value.rpartition("-")
    if separator and suffix.lower() == BOM_SUFFIX[1:]:
        return stem, True
    return value, False


def encoding_name(value: str, *, mark_allowed: bool) -> str:
    """The canonical spelling of an encoding named in configuration: a
    Python text encoding (``utf-8``, ``utf-16-le``, ``gbk`` …), with
    :data:`BOM_SUFFIX` appended when it asks for the byte-order mark and
    ``mark_allowed`` admits the suffix. Raises :class:`ValueError` naming
    what is wrong with ``value``: not a text encoding Python knows, a
    codec that carries the mark inside itself, a ``-bom`` suffix on a
    codec that has no mark, or a mark where none is consulted.
    """
    codec, marked = _split_mark(value)
    if marked and not mark_allowed:
        raise ValueError(f"{value!r}: the byte-order mark is recognized on its own; name {codec!r}")
    try:
        info = codecs.lookup(codec)
    except LookupError:
        raise ValueError(f"{codec!r} is not a text encoding Python knows") from None
    try:
        # bytes.decode refuses a bytes-to-bytes codec (base64, hex, zlib)
        # on any non-empty input; an empty one slips through.
        b"a".decode(info.name)
    except LookupError:
        raise ValueError(f"{codec!r} is not a text encoding Python knows") from None
    except UnicodeError:
        pass  # a text encoding that rejects the probe byte (utf-16 wants two)
    if info.name in _BOM_INSIDE_CODECS:
        explicit = ", ".join(_BOM_INSIDE_CODECS[info.name])
        raise ValueError(
            f"{value!r} carries its byte-order mark inside the codec; "
            f"name the byte order and the mark instead: {explicit}"
        )
    if marked and info.name not in BOM_BY_CODEC:
        raise ValueError(
            f"{value!r}: only {', '.join(sorted(BOM_BY_CODEC))} take a {BOM_SUFFIX} suffix"
        )
    return info.name + (BOM_SUFFIX if marked else "")


def convention_encoding(value: str) -> FileEncoding:
    """The spelling a storage convention names (``[global.content]
    encoding``): the mark a file in it carries and its codec — ``utf-8``
    and ``utf-8-bom`` are different spellings, ``gbk`` a mark-less one.
    ``value`` is a canonical name as :func:`encoding_name` returns it."""
    codec, marked = _split_mark(value)
    return FileEncoding(BOM_BY_CODEC[codec] if marked else b"", codec)


def _line_endings_in(text: str) -> frozenset[str]:
    """The line-ending styles a decoded text holds, before normalization."""
    endings = set()
    if "\r\n" in text:
        endings.add("\r\n")
    lone = text.replace("\r\n", "")
    if "\r" in lone:
        endings.add("\r")
    if "\n" in lone:
        endings.add("\n")
    return frozenset(endings)


#: The codecs a mark-less file is tried with when no read encoding is
#: configured — the configuration table's default for ``read_encodings``,
#: which is `["utf-8"]`: under every configuration the byte-order mark
#: comes first, and a file without one is strict UTF-8 unless the list
#: says otherwise.
DEFAULT_READ_ENCODINGS: tuple[str, ...] = tuple(schema.default("content", "read_encodings"))


def _decode_cleanly(body: bytes, codec: str) -> str | None:
    """``body`` decoded under ``codec`` when that is clean text, else None.

    Clean is a strict decode whose text holds no NUL character: a Markdown
    document never carries one, and mark-less UTF-16 read as UTF-8 shows
    exactly that. Under UTF-16 and UTF-32 a NUL byte is half of a code
    unit and never surfaces as a character, so the criterion holds for
    every codec.
    """
    try:
        text = body.decode(codec)
    except UnicodeDecodeError:
        return None
    return None if "\x00" in text else text


def decode_document(
    data: bytes, read_encodings: Sequence[str] = DEFAULT_READ_ENCODINGS
) -> tuple[str, FileEncoding, bool]:
    """A file's text from its bytes, the encoding it was written in, and
    whether the bytes decoded cleanly.

    A leading byte-order mark names the codec (UTF-8, UTF-16, or UTF-32,
    either endianness) and is recognized before anything else; a marked
    file is read under its mark's codec alone. Without one,
    ``read_encodings`` names the codecs tried in order — the first clean
    decode reads the file. When none is clean, the file is read with the
    first of them and replacement characters and is not decodable. The
    text carries no mark and ends its lines with ``\n``;
    :meth:`FileEncoding.encode` puts the mark and the file's own line
    ending back — ``\\r\\n`` throughout when the file holds any, ``\\r``
    when it holds no ``\\n``. The last value is False when bytes failed
    every codec (they became U+FFFD) or a NUL sits in the text: the text
    then is not what the file says, character for character.
    """
    bom, marked_codec = b"", ""
    for mark, candidate in _BOM_CODECS:
        if data.startswith(mark):
            bom, marked_codec = mark, candidate
            break
    candidates = (marked_codec,) if marked_codec else tuple(read_encodings)
    body = data[len(bom) :]
    codec, text = candidates[0], None
    for candidate in candidates:
        text = _decode_cleanly(body, candidate)
        if text is not None:
            codec = candidate
            break
    decodable = text is not None
    if text is None:
        text = body.decode(codec, errors="replace")
    endings = _line_endings_in(text)
    if "\r\n" in endings:
        newline = "\r\n"
    elif endings == frozenset({"\r"}):
        newline = "\r"
    else:
        newline = "\n"
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text, FileEncoding(bom, codec, newline, endings), decodable


def split_lf_lines(text: str, *, keepends: bool = False) -> list[str]:
    """The CommonMark lines of LF-ended ``text``: split on ``\\n`` alone.

    ``str.splitlines`` also breaks at U+0085, U+2028, U+2029, ``\\f``,
    ``\\v``, and ``\\x1c`` through ``\\x1e``; CommonMark takes only ``\\n``,
    ``\\r\\n``, and ``\\r`` as line endings (already normalized to ``\\n``
    here), so those characters stay inside their line and line numbers and
    columns never drift. A trailing ``\\n`` closes its line without opening
    another; with ``keepends`` each line keeps its ``\\n``.
    """
    parts = text.split("\n")
    if keepends:
        lines = [part + "\n" for part in parts[:-1]]
        return [*lines, parts[-1]] if parts[-1] else lines
    return parts[:-1] if parts[-1] == "" else parts


def github_slug(text: str) -> str:
    """Slugify heading text the GitHub anchor way.

    Lowercase, drop everything that is not a word character, space, or
    hyphen, then replace spaces with hyphens (github-slugger behavior).
    """
    stripped = re.sub(r"[^\w\- ]", "", text.lower(), flags=re.UNICODE)
    return stripped.replace(" ", "-")


@dataclass(frozen=True)
class FrontmatterError:
    """One frontmatter parse failure: the parser's defect wording and the
    1-based body line it points at (None when the parser names none)."""

    detail: str
    line: int | None


def canonical_frontmatter_opener(dialect: str) -> str:
    """The delimiter line a frontmatter dialect opens and closes with."""
    return "+++" if dialect == "toml" else "---"


def parse_frontmatter_body(
    body: str, dialect: str
) -> tuple[object | None, FrontmatterError | None]:
    """Parse a frontmatter body under one dialect.

    Returns ``(value, None)`` on success — the value may be anything the
    dialect produces; valid frontmatter is a mapping — and ``(None,
    error)`` on a parse error, with the parser's own defect wording
    (``expected ',' or ']'``, not the str(err) context preamble) and the
    1-based body line it anchors to, when the parser marks one.
    """
    if dialect == "toml":
        try:
            return tomllib.loads(body), None
        except tomllib.TOMLDecodeError as err:
            return None, FrontmatterError(str(err), _toml_error_line(str(err)))
    if dialect == "json":
        try:
            return json.loads(body), None
        except json.JSONDecodeError as err:
            return None, FrontmatterError(err.msg, err.lineno)
    try:
        return yaml.safe_load(body), None
    except yaml.YAMLError as err:
        return None, _yaml_error(err)


def _yaml_error(err: yaml.YAMLError) -> FrontmatterError:
    """A YAML failure with its marked line, when the parser marks one."""
    if isinstance(err, yaml.MarkedYAMLError):
        mark = err.problem_mark or err.context_mark
        return FrontmatterError(
            err.problem or str(err).splitlines()[0],
            mark.line + 1 if mark is not None else None,
        )
    return FrontmatterError(str(err).splitlines()[0], None)


def _toml_error_line(message: str) -> int | None:
    """The line tomllib's own message names, when it names one."""
    match = re.search(r"line (\d+)", message)
    return int(match.group(1)) if match else None


def detect_frontmatter_dialect(body: str) -> tuple[str, dict] | None:
    """The first dialect a body parses under as a mapping: yaml, toml, json.

    A scalar or list body parses under yaml but is not frontmatter, so the
    search demands a mapping; JSON bodies parse as YAML first (JSON is a
    YAML subset), which affects only the reported dialect name, never the
    value. An empty body is no dialect's mapping, and None is returned —
    the caller treats it as an empty block, not a dialect error.
    """
    if not body.strip():
        return None
    for dialect in ("yaml", "toml", "json"):
        value, error = parse_frontmatter_body(body, dialect)
        if error is None and isinstance(value, dict):
            return dialect, value
    return None


@dataclass(frozen=True)
class Heading:
    """One heading with its GitHub-style base slug (before dedup suffixes)."""

    level: int
    text: str
    slug: str
    line: int  # 1-based line of the heading marker


@dataclass
class Fence:
    """One fenced code block on the raw lines.

    ``info`` is the first word of the info string, lowercased; ``content``
    is the block's lines (container prefixes and the fence's own indent
    stripped) newline-joined with a trailing newline; the line span is
    0-based and half-open — an unclosed fence runs to the end of the
    document, exactly as the parser mapped it.
    """

    info: str
    content: str
    start_line: int
    end_line: int
    marker: str
    closed: bool


@dataclass
class MathBlock:
    """One ``$$`` display-math block: raw-slice content and 1-based line.

    ``content`` is the document slice between the delimiters exactly as
    the parser cut it: the opening line after its ``$$``, the middle
    lines verbatim (container prefixes included), and the closing line
    up to its ``$$``.
    """

    content: str
    line: int


@dataclass(frozen=True)
class DollarMath:
    """The inline ``$`` pairing grammar, as configured for a document.

    Defaults are the strict grammar — whitespace against either delimiter
    fails the pair, and so does a digit touching one — with an inline
    ``$$…$$`` taken as one display-math span (``double_display``). False
    pairs single dollars instead (``$$x$$`` is a literal ``$``, the math
    ``x``, and another literal ``$`` — the parser-era plugin's behavior).
    """

    allow_space: bool = False
    allow_digits: bool = False
    double_display: bool = True


@dataclass(frozen=True)
class InlineMath:
    """One inline math span with its source and 1-based raw position.

    ``source`` is the math between the delimiters; ``display`` is True
    for a ``double_display``-mode ``$$…$$`` span (KaTeX compiles it in
    display mode); ``line``/``col`` point at the opening delimiter on the
    raw lines (the adjacency rule reads the character before it on that
    same line).
    """

    source: str
    line: int
    col: int
    display: bool = False


@dataclass(frozen=True)
class Image:
    """One image with its rendered alt text and 1-based line of its ``![``."""

    alt: str
    line: int


@dataclass(frozen=True)
class ProseLine:
    """One prose line: the raw text, its masked view, and the inline spans.

    ``spans`` are the 0-based ``[start, end)`` column ranges of the inline
    code spans and inline math spans on this line — the regions ``masked``
    blanks out. Rules that must see the raw line use them as protected
    zones instead of the mask. ``html_block`` marks a visible HTML block
    line (`<div>` wrapper content, a standalone tag): CommonMark parses
    nothing inside it, so no inline construct exists there — text content
    rules read it, render-shape rules (math, LaTeX delimiters) do not.
    """

    index: int  # 0-based document line
    text: str
    masked: str
    spans: list[tuple[int, int]]
    html_block: bool = False


@dataclass(frozen=True)
class ParagraphBlock:
    """One paragraph leaf block mapped onto its raw source lines.

    ``lines`` carries one ``(raw line index, raw base column)`` per source
    line, in order — the base is where the line's content starts after
    its container prefixes (list marker, quote markers), so
    ``raw[:base]`` is the prefix and ``raw[base:]`` the content as
    written. ``content`` is the newline-joined content the inline pass
    walked; ``protected``, ``math``, and ``html`` are its inline code-span
    and inline-math spans, its inline-math spans alone, and its raw inline
    HTML spans, as 0-based ``[start, end)`` content offsets — a line break
    inside one of them is not a wrap point of prose
    (:func:`md_check.providers.content.paragraph_joins`).
    """

    lines: list[tuple[int, int]]
    content: str
    protected: list[tuple[int, int]]
    html: list[tuple[int, int]]
    math: list[tuple[int, int]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Inline pass
# ---------------------------------------------------------------------------

#: ASCII punctuation — the set CommonMark's backslash escapes resolve.
_ASCII_PUNCT = frozenset(r"""!"#$%&'()*+,-./:;<=>?@[\]^_`{|}~""")

#: Whitespace the strict math pairing treats as blank: the parser's
#: isWhiteSpace — the C0 controls a space can be, space, no-break space.
_ADJ_SPACE = frozenset("\t\n\v\f\r \xa0")

_AUTOLINK_RE = re.compile(r"<[A-Za-z][A-Za-z0-9+.-]{1,31}:[^<>\s]*>")
_EMAIL_AUTOLINK_RE = re.compile(
    r"<[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
    r"(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)*>"
)
_ENTITY_RE = re.compile(r"^&(?:#[xX][0-9a-fA-F]+|#[0-9]+|[A-Za-z][A-Za-z0-9]*);")
_HTML_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)

#: Named entities with the semicolon — the forms CommonMark decodes.
_NAMED_ENTITIES = {name: text for name, text in _html_entities.html5.items() if name.endswith(";")}


@dataclass
class _InlineEvent:
    """One located inline construct, in content-offset terms.

    ``kind`` is ``code`` or ``math`` for masking spans (delimiters
    included); ``source`` is the math between dollars; ``href``/``alt``
    carry link and image results; ``text`` pieces accumulate rendered
    text (headings, alt) in order.
    """

    kind: str
    start: int
    end: int
    source: str = ""


def _backslash_escape_at(src: str, pos: int) -> bool:
    """True when an odd backslash run sits immediately before ``pos``."""
    count = 0
    index = pos - 1
    while index >= 0 and src[index] == "\\":
        count += 1
        index -= 1
    return count % 2 == 1


def _try_math(src: str, pos: int, math: DollarMath) -> tuple[int, int, str] | None:
    """One inline ``$…$`` span at ``pos``: (start, end, source).

    The grammar is md-check's own dollar-math pairing, shaped by
    ``math``: whitespace against either delimiter and a digit touching a
    delimiter fail the pair unless allowed, and an opening ``$`` at the
    very start of the block content has no preceding character at all
    (the parser-era port used to wrap around to the content's last
    character there). A failed match is final — the scan does not retry
    a later closing ``$``.
    """
    length = len(src)
    previous = src[pos - 1] if pos > 0 else ""
    if (
        pos + 1 >= length
        or (not math.allow_space and src[pos + 1] in _ADJ_SPACE)
        or (not math.allow_digits and previous.isdigit())
        or _backslash_escape_at(src, pos)
    ):
        return None
    end = _unescaped_dollar(src, pos + 1)
    source = src[pos + 1 : end] if end != -1 else ""
    if (
        end == -1
        or not source
        or (not math.allow_space and src[end - 1] in _ADJ_SPACE)
        or (not math.allow_digits and end + 1 < length and src[end + 1].isdigit())
    ):
        return None
    return pos, end + 1, source


def _try_double_math(src: str, pos: int, math: DollarMath) -> tuple[int, int, str] | None:
    """One inline ``$$…$$`` display span at ``pos`` (``double_display``).

    The same delimiter rules as the single-dollar pairing, applied to
    the ``$$`` delimiters; an unmatched or empty double pair falls back
    to the single-dollar attempt at the same position.
    """
    length = len(src)
    if not math.allow_digits and pos > 0 and src[pos - 1].isdigit():
        return None
    if _backslash_escape_at(src, pos):
        return None
    close = _unescaped_double_dollar(src, pos + 2)
    source = src[pos + 2 : close] if close != -1 else ""
    if close == -1 or not source:
        return None
    if not math.allow_space and (src[pos + 2] in _ADJ_SPACE or src[close - 1] in _ADJ_SPACE):
        return None
    if not math.allow_digits and close + 2 < length and src[close + 2].isdigit():
        return None
    return pos, close + 2, source


def _unescaped_double_dollar(src: str, pos: int) -> int:
    """The next ``$$`` at or after ``pos`` that no backslash run escapes."""
    end = src.find("$$", pos)
    while end != -1 and _backslash_escape_at(src, end):
        end = src.find("$$", end + 1)
    return end


def _unescaped_dollar(src: str, pos: int) -> int:
    """The next ``$`` at or after ``pos`` that no backslash run escapes."""
    end = src.find("$", pos)
    while end != -1 and _backslash_escape_at(src, end):
        end = src.find("$", end + 1)
    return end


def _normalize_code_span(raw: str) -> str:
    """The parser's code-span content normalization.

    Newlines become spaces; a string that both starts and ends with a
    space without consisting entirely of spaces loses one space on each
    side.
    """
    flattened = raw.replace("\n", " ")
    if len(flattened) >= 2 and flattened[0] == " " and flattened[-1] == " " and flattened.strip():
        return flattened[1:-1]
    return flattened


def _decode_entity(text: str) -> str:
    """One entity reference's decoded character, or None."""
    match = _ENTITY_RE.match(text)
    if match is None:
        return None
    body = match.group(0)[1:-1]
    if body.startswith("#"):
        digits = body.removeprefix("#").lstrip("xX")
        code = int(digits, 16) if body[1:2] in "xX" else int(digits)
    else:
        return _NAMED_ENTITIES.get(body + ";")
    if code == 0 or code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
        return "�"
    return chr(code)


@dataclass
class _PendingBracket:
    """One open ``[`` or ``![`` in the inline pass.

    ``stream``/``index`` locate the opener where it was emitted — the
    render or the enclosing image's alt, as literal text in case the
    brackets never become a link; a link or image takes its opener back
    out on close.
    """

    image: bool
    start: int
    active: bool = True
    alt: list[str] = field(default_factory=list)
    stream: list[str] = field(default_factory=list)
    index: int = 0


@dataclass
class _InlineResult:
    """Everything the inline pass located in one prose unit."""

    code_spans: list[tuple[int, int]] = field(default_factory=list)
    math: list[tuple[int, int, str, bool]] = field(
        default_factory=list
    )  # (start, end, source, display)
    html_spans: list[tuple[int, int]] = field(default_factory=list)  # raw inline HTML
    links: list[tuple[str, int]] = field(default_factory=list)  # (href, own-text offset)
    images: list[tuple[str, int]] = field(default_factory=list)  # (rendered alt, ![ offset)
    text: str = ""


class _InlineWalker:
    """The inline pass over one prose unit's content.

    Rules run positionally, the parser's order: math before escape, then
    escape, backticks, brackets, autolinks, raw HTML, entities, text.
    Text inside an image's brackets accumulates into the image's alt
    buffer only; text inside links and everything else flows into the
    rendered text, matching what the parser's children carry. Brackets
    that never become a link or an image stay the literal text they are:
    an opener is emitted when it opens and taken back when its brackets
    close as a link.
    """

    def __init__(self, src: str, defs: dict[str, str], math: DollarMath) -> None:
        self.src = src
        self.defs = defs
        self.math = math
        self.pos = 0
        self.result = _InlineResult()
        self.parts: list[str] = []
        self.pending: list[_PendingBracket] = []
        self.image_depth = 0

    def run(self) -> _InlineResult:
        """Walk the content and return everything located."""
        length = len(self.src)
        while self.pos < length:
            char = self.src[self.pos]
            if char == "$":
                self._dollar()
            elif char == "\\":
                self._escape()
            elif char == "`":
                self._backtick()
            elif char in "[]!" and self._bracket_char(char):
                pass
            elif char == "<":
                self._angle()
            elif char == "&":
                self._entity()
            elif char == "\n":
                self._emit(" ")  # soft and hard breaks render alike here
                self.pos += 1
            else:
                nxt = _next_special(self.src, self.pos + 1)
                self._emit(self.src[self.pos : nxt])
                self.pos = nxt
        self._flush_unclosed()
        self.result.text = "".join(self.parts)
        return self.result

    def _flush_unclosed(self) -> None:
        """Brackets that never closed are literal text too: each open
        image's alt returns to the stream its opener sits in, innermost
        first so a nested alt lands inside its enclosing one."""
        for bracket in reversed(self.pending):
            if bracket.image:
                bracket.stream.insert(bracket.index + 1, "".join(bracket.alt))

    def _emit(self, value: str) -> list[str]:
        """Text flows to the innermost open image's alt, else to the render;
        returns the stream it went to.

        The parser's children are flat: everything inside an image's
        brackets belongs to that image's alt (nested images swallow their
        own text), and image content never reaches the rendered text of
        the block — links' text does.
        """
        for bracket in reversed(self.pending):
            if bracket.image:
                bracket.alt.append(value)
                return bracket.alt
        self.parts.append(value)
        return self.parts

    def _dollar(self) -> None:
        if self.math.double_display:
            math = _try_double_math(self.src, self.pos, self.math)
            if math is not None:
                self._record_math(math, display=True)
                return
        math = _try_math(self.src, self.pos, self.math)
        if math is not None:
            self._record_math(math, display=False)
            return
        self._emit("$")
        self.pos += 1

    def _record_math(self, math: tuple[int, int, str], *, display: bool) -> None:
        """Accept one located math span and skip past it."""
        start, end, source = math
        if not self.image_depth:
            self.result.math.append((start, end, source, display))
            self._emit(source)
        # Math inside an image's alt is invisible to every rule: no span,
        # no formula, and the alt text drops it.
        self.pos = end

    def _escape(self) -> None:
        following = self.src[self.pos + 1 : self.pos + 2]
        if following and following in _ASCII_PUNCT:
            self._emit(following)
            self.pos += 2
        elif following == "\n":
            self._emit(" ")  # a backslash line break renders as a break
            self.pos += 2
        else:
            self._emit("\\")
            self.pos += 1

    def _backtick(self) -> None:
        run = len(self.src[self.pos :]) - len(self.src[self.pos :].lstrip("`"))
        close = _find_backtick_run(self.src, self.pos + run, run)
        if close is None:
            self._emit("`")
            self.pos += 1
            return
        if not self.image_depth:
            self.result.code_spans.append((self.pos, close + run))
        self._emit(_normalize_code_span(self.src[self.pos + run : close]))
        self.pos = close + run

    def _angle(self) -> None:
        """Autolinks become links; raw inline HTML is skipped; a lone
        ``<`` stays text."""
        autolink = _AUTOLINK_RE.match(self.src, self.pos)
        email = _EMAIL_AUTOLINK_RE.match(self.src, self.pos)
        for match, prefix in ((autolink, ""), (email, "mailto:")):
            if match is None:
                continue
            label = match.group(0)[1:-1]
            href = prefix + label if prefix else label
            self.result.links.append((href, self.pos))
            self._emit(label)
            self.pos = match.end()
            return
        skipped = _skip_html(self.src, self.pos)
        if skipped is not None:
            self.result.html_spans.append((self.pos, skipped))
            self.pos = skipped
            return
        self._emit("<")
        self.pos += 1

    def _entity(self) -> None:
        decoded = _decode_entity(self.src[self.pos :])
        if decoded is None:
            self._emit("&")
            self.pos += 1
            return
        match = _ENTITY_RE.match(self.src[self.pos :])
        self._emit(decoded)
        self.pos += len(match.group(0))

    def _bracket_char(self, char: str) -> bool:
        """Handle one ``[``, ``![``, or ``]``; False when not bracket
        syntax and the caller should treat the character as text."""
        if char == "!":
            if self.src[self.pos + 1 : self.pos + 2] != "[":
                return False
            self._open_bracket(image=True, opener="![", start=self.pos)
            self.image_depth += 1
            self.pos += 2
            return True
        if char == "[":
            self._open_bracket(image=False, opener="[", start=self.pos)
            self.pos += 1
            return True
        if not self.pending:
            return False
        self._close_bracket()
        return True

    def _open_bracket(self, *, image: bool, opener: str, start: int) -> None:
        """Push one bracket, its opener emitted into the current stream as
        the literal text it is unless the brackets close as a link or an
        image — the enclosing image's alt when one is open, else the render."""
        stream = self._emit(opener)
        self.pending.append(
            _PendingBracket(image=image, start=start, stream=stream, index=len(stream) - 1)
        )

    def _close_bracket(self) -> None:
        """Resolve one ``]`` against its pending opener."""
        bracket = self.pending[-1]
        pos = self.pos
        if bracket.image:
            self.image_depth -= 1
        label_raw = self.src[bracket.start + (2 if bracket.image else 1) : pos]
        href, used = self._link_target(label_raw, pos + 1)
        nested_in_image = any(open_.image for open_ in self.pending[:-1])
        self.pending.pop()
        if href is None or (not bracket.active and not bracket.image):
            if bracket.image:
                self._emit("".join(bracket.alt))
            self._emit("]")
            self.pos = pos + 1
            return
        # The brackets are the link's syntax, not its text: the opener
        # leaves the stream it was emitted to.
        del bracket.stream[bracket.index]
        if not nested_in_image:
            # The parser's children are flat: constructs inside an image's
            # alt never surface as links, images, or spans.
            if bracket.image:
                self.result.images.append(("".join(bracket.alt), bracket.start))
            if href:
                # images are link targets too; every link anchors at its
                # own opener, not at the block's first line
                self.result.links.append((href, bracket.start))
        for outer in self.pending:  # links cannot nest
            outer.active = False
        self.pos = used

    def _link_target(self, label_raw: str, pos: int) -> tuple[str | None, int]:
        """The href and end position of one link/image at a ``]``."""
        inline = _dest_after(self.src, pos)
        if inline is not None:
            return inline
        reference = _reference_after(self.src, pos, label_raw)
        if reference is not None:
            after, key = reference
            return self.defs.get(key), after
        key = _ref_key(_unescape_label(label_raw))
        return self.defs.get(key), pos + 1


def _scan_inline(src: str, defs: dict[str, str], math: DollarMath) -> _InlineResult:
    """Walk one prose unit's content the way the parser's inline pass does."""
    return _InlineWalker(src, defs, math).run()


_SPECIAL_CHARS = frozenset("$\\`[]!<&\n")


def _next_special(src: str, pos: int) -> int:
    """The next inline-special character at or after ``pos``."""
    index = pos
    while index < len(src) and src[index] not in _SPECIAL_CHARS:
        index += 1
    return max(index, pos)


def _find_backtick_run(src: str, pos: int, run: int) -> int | None:
    """The start of the next backtick run of exactly ``run`` backticks."""
    index = pos
    length = len(src)
    while index < length:
        if src[index] != "`":
            index += 1
            continue
        start = index
        while index < length and src[index] == "`":
            index += 1
        if index - start == run:
            return start
    return None


def _skip_html(src: str, pos: int) -> int | None:
    """Consume one raw inline HTML construct at ``pos``, or None."""
    comment = _HTML_COMMENT_RE.match(src, pos)
    if comment is not None:
        return comment.end()
    match = _HTML_TAG_RE.match(src, pos)
    if match is not None:
        return match.end()
    if src.startswith("<?", pos):
        end = src.find("?>", pos + 2)
        return end + 2 if end != -1 else None
    if src.startswith("<![CDATA[", pos):
        end = src.find("]]>", pos + 9)
        return end + 3 if end != -1 else None
    return None


def _dest_after(src: str, pos: int) -> tuple[str, int] | None:
    """An inline destination (with optional title) after ``](``:
    (href, end position) or None when the parentheses do not close."""
    if pos >= len(src) or src[pos] != "(":
        return None
    index = _skip_space(src, pos + 1)
    if index < len(src) and src[index] == "<":
        close = src.find(">", index)
        if close == -1 or "\n" in src[index:close]:
            return None
        destination = src[index + 1 : close]
        index = close + 1
    else:
        destination, index = _bare_dest(src, index)
    index = _skip_space(src, index)
    index = _skip_title(src, index)
    index = _skip_space(src, index)
    if index >= len(src) or src[index] != ")":
        return None
    return _unescape_label(destination), index + 1


def _skip_space(src: str, pos: int) -> int:
    """Past any inline whitespace."""
    while pos < len(src) and src[pos] in " \t\n":
        pos += 1
    return pos


def _bare_dest(src: str, pos: int) -> tuple[str, int]:
    """A bare destination: until whitespace or an unbalanced ``)``."""
    start = pos
    depth = 0
    while pos < len(src):
        char = src[pos]
        if char == "\\" and pos + 1 < len(src):
            pos += 2
            continue
        if char in " \t\n":
            break
        if char == "(":
            depth += 1
        elif char == ")":
            if depth == 0:
                break
            depth -= 1
        pos += 1
    return src[start:pos], pos


def _skip_title(src: str, pos: int) -> int:
    """Past a quoted or parenthesized title when one starts at ``pos``."""
    if pos >= len(src) or src[pos] not in "\"'(":
        return pos
    closer = {"'": "'", '"': '"', "(": ")"}[src[pos]]
    end = src.find(closer, pos + 1)
    return end + 1 if end != -1 else pos


def _reference_after(src: str, pos: int, label_raw: str) -> tuple[int, str] | None:
    """A full (``[text][label]``) or collapsed (``[text][]``) reference."""
    if pos >= len(src) or src[pos] != "[":
        return None
    close = src.find("]", pos + 1)
    if close == -1:
        return None
    inner = src[pos + 1 : close]
    key = _ref_key(_unescape_label(inner if inner.strip() else label_raw))
    return close + 1, key


def _unescape_label(text: str) -> str:
    """Resolve backslash escapes in a label or destination."""
    return re.sub(r"\\(.)", r"\1", text)


def _ref_key(label: str) -> str:
    """The lookup key of a reference label (whitespace folded, lowered)."""
    return re.sub(r"\s+", " ", label).strip().lower()


# ---------------------------------------------------------------------------
# Block scan
# ---------------------------------------------------------------------------

_MATH_OPEN_RE = re.compile(r"^\$\$")
_ATX_RE = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]|$)")
_THEMATIC_RE = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_SETEXT_RE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_QUOTE_PREFIX_RE = re.compile(r" {0,3}> ?")
_LIST_MARKER_RE = re.compile(r"^(\d{1,9}[.)]|[-+*])([ \t]*)")


def _list_marker(stripped: str) -> re.Match | None:
    """The list marker a stripped line opens with, or None.

    A marker is one only when a space or tab follows it, or when the line
    ends right after it (an empty item): ``**bold**`` opening a line is
    emphasis continuing the paragraph, not a bullet.
    """
    match = _LIST_MARKER_RE.match(stripped)
    if match is None or (not match.group(2) and stripped[match.end() :].strip()):
        return None
    return match


_TYPE1_TAGS = ("script", "pre", "style", "textarea")

_HTML_BLOCK_TAGS = frozenset(
    [
        "address",
        "article",
        "aside",
        "base",
        "basefont",
        "blockquote",
        "body",
        "caption",
        "center",
        "col",
        "colgroup",
        "dd",
        "details",
        "dialog",
        "dir",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "frame",
        "frameset",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "head",
        "header",
        "hr",
        "html",
        "iframe",
        "legend",
        "li",
        "link",
        "main",
        "menu",
        "menuitem",
        "nav",
        "noframes",
        "ol",
        "optgroup",
        "option",
        "p",
        "param",
        "search",
        "section",
        "source",
        "summary",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "title",
        "tr",
        "track",
        "ul",
    ]
)


def _tab_colmaps(line: str) -> tuple[str, list[int]]:
    """The line with tabs expanded to 4-column stops, and the map from
    expanded column to raw index."""
    if "\t" not in line:
        return line, list(range(len(line) + 1))
    expanded: list[str] = []
    colmap: list[int] = [0]
    for raw, char in enumerate(line):
        if char == "\t":
            width = 4 - ((len(colmap) - 1) % 4)
            expanded.append(" " * width)
            colmap.extend([raw] * width)
        else:
            expanded.append(char)
            colmap.append(raw)
    colmap[-1] = len(line)
    return "".join(expanded), colmap


@dataclass
class _ProseUnit:
    """One inline-scan unit: a block's content mapped onto the raw lines.

    ``content`` is what the inline pass walks (container prefixes
    stripped, lines newline-joined); ``first_line`` is the 0-based raw
    line its block opens on — the line links and images report. Each
    entry of ``lines`` is ``(raw line index, raw base column, colmap)``
    for one content line; a colmap (table cells only) maps each content
    column to its raw column, other lines map linearly from the base.
    ``kind`` names the block the unit is: a paragraph (the default), a
    heading (ATX, or a paragraph a setext underline turned into one), or
    a table cell.
    """

    content: str
    first_line: int
    lines: list[tuple[int, int, list[int] | None]] = field(default_factory=list)
    kind: str = "paragraph"
    #: Content offset each of ``content``'s lines starts at, filled by the
    #: document once the block is final; positions locate by binary search.
    starts: list[int] = field(default_factory=list)


@dataclass
class _HeadingDraft:
    """One heading awaiting its rendered text from the inline pass."""

    level: int
    line: int  # 1-based
    unit: int  # id() of the prose unit carrying the text


class _Scanner:
    """One pass over the raw lines producing the block structure.

    The walk keeps a container stack (blockquote markers, list-item
    content indents, both in expanded columns) and one open leaf at a
    time, mirroring the parser's dispatch: indented code, ``$$`` math,
    fences, HTML blocks, ATX headings, thematic breaks, setext
    underlines, list items, blockquotes, tables, then the paragraph
    fallback with its lazy continuation. Interruption matches the
    parser's paragraph chain exactly: ``$$`` blocks and indented code
    never interrupt a paragraph; fences, headings, thematic breaks,
    quotes, non-empty list items, and HTML blocks do.
    """

    def __init__(self, lines: list[str], start: int = 0) -> None:
        self.lines = lines
        self.start = start
        self.expanded: list[str] = []
        self.colmaps: list[list[int]] = []
        for line in lines:
            text, colmap = _tab_colmaps(line)
            self.expanded.append(text)
            self.colmaps.append(colmap)
        self.fences: list[Fence] = []
        self.math_blocks: list[MathBlock] = []
        self.code_lines: set[int] = set()
        #: Opaque HTML block lines (script/pre/style/textarea bodies,
        #: comments, processing instructions, declarations, CDATA) — no
        #: rule reads them. Visible HTML block lines (blank-line-ended
        #: types: `<div>` wrappers, standalone tags) are prose instead.
        self.html_lines: set[int] = set()
        self.visible_html_lines: set[int] = set()
        self.headings: list[_HeadingDraft] = []
        self.units: list[_ProseUnit] = []
        self.link_defs: dict[str, str] = {}
        #: Container stack: ("quote", 0) or ("item", content_indent).
        self.containers: list[tuple[str, int]] = []
        #: Open leaf: (kind, data) for fence/math/html/code, or None.
        self.leaf: tuple[str, dict] | None = None
        self.para: _ProseUnit | None = None
        #: Lines where a $$ block was rejected (blank-line abort rewind).
        self.math_rejected: set[int] = set()

    # -- container stripping -------------------------------------------------

    def _raw_at(self, index: int, visual: int) -> int:
        """Raw column of a visual column on one line."""
        return min(visual, len(self.lines[index]))

    def _view(
        self, index: int, containers: list[tuple[str, int]] | None = None
    ) -> tuple[str, int] | None:
        """Content after container prefixes, and its base visual column.

        None when the line does not fit the innermost container — the
        caller either lazily continues a paragraph with it or pops
        containers until it fits. A list item's indent is the absolute
        visual column its content starts at (set past the markers of
        every container above it), so the line must carry the spaces
        still missing at the column reached so far.
        """
        line = self.expanded[index]
        column = 0
        for kind, indent in self.containers if containers is None else containers:
            if kind == "quote":
                match = _QUOTE_PREFIX_RE.match(line, column)
                if match is None:
                    return None
                column = match.end()
            else:
                rest = line[column:]
                spaces = len(rest) - len(rest.lstrip(" "))
                wanted = indent - column
                if spaces >= wanted or not rest.strip():
                    column += min(spaces, wanted)
                else:
                    return None
        return line[column:], column

    def _fit_prefix(self, index: int) -> tuple[list[tuple[str, int]], tuple[str, int]]:
        """Longest container prefix fitting line ``index``, and its view."""
        matched = list(self.containers)
        while matched:
            matched.pop()
            view = self._view(index, matched)
            if view is not None:
                return matched, view
        return [], (self.expanded[index], 0)

    # -- main walk -----------------------------------------------------------

    def scan(self) -> None:
        index = self.start
        total = len(self.lines)
        while index < total:
            index = self._line(index)
        if self.leaf is not None and self.leaf[0] == "math":
            # No closer ever arrived: the parser's rule fails without its
            # end marker — the lines are ordinary prose after a rewind.
            data = self.leaf[1]
            self._abort_math(data)
            index = data["start"]
            while index < total:
                index = self._line(index)
        self._close_para()

    def _line(self, index: int) -> int:
        view = self._view(index)
        if view is None:
            matched, partial = self._fit_prefix(index)
            content, column = partial
            if self.para is not None and self._lazy_continues(content):
                # Lazy continuation keeps open containers alive so a later
                # line carrying their markers stays in the same paragraph.
                self._append_para(index, content, column)
                return index + 1
            self.containers = matched
            self._close_para()
        else:
            content, column = view
        if self.leaf is not None:
            return self._leaf_line(index, content, column)
        if not content.strip():
            self._close_para()
            return index + 1
        if self.para is not None:
            consumed = self._para_line(index, content, column)
        else:
            consumed = self._start_block(index, content, column)
        if consumed is not None:
            return consumed
        if self.para is None:
            self._open_para(index, content, column)
        else:
            self._append_para(index, content, column)
        return index + 1

    def _lazy_continues(self, raw_line: str) -> bool:
        """True when a misfit line still lazily continues the paragraph.

        Lazy continuation carries a paragraph past closed containers, but
        never past a line that starts an interrupting block or a fresh
        list item; 4+ spaces of indent cannot start a block either and
        indented code never interrupts a paragraph.
        """
        if not raw_line.strip():
            return False
        line, _ = _tab_colmaps(raw_line)
        stripped = line.lstrip(" ")
        if len(line) - len(stripped) >= 4:
            return True
        return not (
            _FENCE_OPEN_RE.match(line) is not None
            or _ATX_RE.match(line) is not None
            or _THEMATIC_RE.match(line) is not None
            or _QUOTE_PREFIX_RE.match(line) is not None
            or _list_marker(stripped) is not None
            or _MATH_OPEN_RE.match(stripped) is not None
            or self._html_start(line, interrupting=True) is not None
        )

    def _is_interrupt(self, raw_line: str) -> bool:
        """Whether a raw line starts a block that can interrupt a paragraph."""
        line, _ = _tab_colmaps(raw_line)
        stripped = line.lstrip(" ")
        if len(line) - len(stripped) >= 4:
            return False
        if (match := _FENCE_OPEN_RE.match(line)) is not None:
            return not (match.group(1)[0] == "`" and "`" in match.group(2))
        if (
            _ATX_RE.match(line) is not None
            or _THEMATIC_RE.match(line) is not None
            or _QUOTE_PREFIX_RE.match(line) is not None
            or self._html_start(line, interrupting=True) is not None
        ):
            return True
        return self._is_list_interrupt(stripped)

    @staticmethod
    def _is_list_interrupt(stripped: str) -> bool:
        """An empty list item never interrupts; an ordered one must be "1."."""
        marker = _list_marker(stripped)
        if marker is None:
            return False
        ordered = marker.group(1)[0].isdigit()
        return (not ordered or marker.group(1)[:-1] == "1") and bool(
            stripped[marker.end() :].strip()
        )

    # -- paragraphs ----------------------------------------------------------

    def _para_line(self, index: int, content: str, column: int) -> int | None:
        """Handle one line arriving while a paragraph is open.

        The line already fits the open containers (the caller stripped
        their prefixes), so its content decides whether a block starts:
        a ``>`` in it opens a nested quote, while the same marker in the
        raw line is the quote the paragraph already sits in.
        """
        if (match := _SETEXT_RE.match(content)) is not None:
            # The definitions complete so far leave the paragraph now: a
            # setext underline needs heading text under it, and a
            # paragraph that was all definitions leaves none — the line
            # then starts a block of its own (a thematic break, or a
            # paragraph line a following line continues).
            self._peel_link_defs(self.para)
            if not self.para.lines:
                self.units.remove(self.para)
                self.para = None
                return index  # re-dispatch the line as a block start
            level = 1 if match.group(1)[0] == "=" else 2
            self._register_setext(level, index)
            self._close_para()
            return index + 1
        last_line = self.para.content.rsplit("\n", 1)[-1]
        if _is_delim_row(content) and _table_shape_matches(last_line, content):
            return self._make_table(index)
        if self._is_interrupt(content):
            self._close_para()
            return index  # re-dispatch the same line as a block start
        return None

    def _register_setext(self, level: int, index: int) -> None:
        """The closed paragraph becomes a heading; its unit stays prose."""
        assert self.para is not None
        self.para.kind = "heading"
        self.headings.append(_HeadingDraft(level, self.para.first_line + 1, id(self.para)))

    def _open_para(self, index: int, content: str, column: int) -> None:
        base = self._raw_at(index, column)
        self.para = _ProseUnit(content, index, [(index, base, None)])
        self.units.append(self.para)

    def _append_para(self, index: int, text: str, column: int) -> None:
        base = self._raw_at(index, column)
        assert self.para is not None
        self.para.content += "\n" + text
        self.para.lines.append((index, base, None))

    def _close_para(self) -> None:
        if self.para is None:
            return
        self._peel_link_defs(self.para)
        self.para = None

    def _peel_link_defs(self, unit: _ProseUnit) -> None:
        """Peel the link reference definitions opening a paragraph off it.

        The definitions leave for the link table, and the paragraph keeps
        what follows them: its first line moves to the remainder's, and a
        paragraph that was all definitions keeps no line at all (it is no
        paragraph then — nothing inline is scanned for it).
        """
        definitions, end = _link_def_prefix(unit.content)
        if not definitions:
            return
        for label, destination in definitions:
            self._keep_def(label, destination)
        consumed = unit.content.count("\n", 0, end) + 1
        unit.content = unit.content[end + 1 :]
        unit.lines = unit.lines[consumed:]
        if unit.lines:
            unit.first_line = unit.lines[0][0]

    def _keep_def(self, label: str, destination: str) -> None:
        """Record one already-unescaped definition; the first one defining
        a label wins."""
        self.link_defs.setdefault(_ref_key(label), destination)

    # -- block starts ----------------------------------------------------------

    def _start_block(self, index: int, content: str, column: int) -> int | None:
        stripped = content.lstrip(" ")

        consumed = self._try_leaf_block(index, content, stripped, column)
        if consumed is not None:
            return consumed

        if _QUOTE_PREFIX_RE.match(content) is not None:
            self.containers.append(("quote", 0))
            return index  # re-dispatch under the new container

        if (marker := _list_marker(stripped)) is not None:
            self._open_list_item(index, content, column, marker)
            return index + 1

        if _is_delim_row(stripped) and index + 1 < len(self.lines):
            below = self._view(index + 1)
            if below is not None and _is_delim_row(below[0]):
                self._open_para(index, content, column)
                return index + 1  # the next line converts it to a table
        return None

    def _try_leaf_block(self, index: int, content: str, stripped: str, column: int) -> int | None:
        """The leaf-block starts on one line, in the parser's dispatch
        order: indented code, ``$$`` math, fences, HTML blocks, ATX
        headings, thematic breaks."""
        indent = len(content) - len(stripped)
        if indent >= 4:
            self.leaf = ("code", {"pending_blank": None})
            self.code_lines.add(index)
            return index + 1
        if index not in self.math_rejected and _MATH_OPEN_RE.match(stripped):
            consumed = self._try_math_block(index, content, stripped, column)
            if consumed is not None:
                return consumed
        if (match := _FENCE_OPEN_RE.match(content)) is not None and not (
            match.group(1)[0] == "`" and "`" in match.group(2)
        ):
            self._open_fence(index, match, column)
            return index + 1
        condition = self._html_start(content, interrupting=False)
        if condition is not None:
            self.leaf = ("html", {"condition": condition})
            self._mark_html(index, condition)
            if self._html_closes(content.lstrip(" "), condition):
                self.leaf = None
            return index + 1
        if (match := _ATX_RE.match(content)) is not None:
            self._atx_heading(index, match, column)
            return index + 1
        return index + 1 if _THEMATIC_RE.match(content) is not None else None

    # -- leaf blocks -----------------------------------------------------------

    def _leaf_line(self, index: int, content: str, column: int) -> int:
        kind, data = self.leaf
        stripped = content.lstrip(" ")
        if kind == "fence":
            return self._fence_line(index, stripped, data)
        if kind == "math":
            return self._math_leaf_line(index, content, column, stripped, data)
        if kind == "html":
            if stripped:
                self._mark_html(index, data["condition"])
            if self._html_closes(stripped, data["condition"]):
                self.leaf = None
            return index + 1
        return self._code_line(index, content, stripped, data)

    def _fence_line(self, index: int, stripped: str, data: dict) -> int:
        fence: Fence = data["fence"]
        closer = rf"^{re.escape(fence.marker[0])}{{{len(fence.marker)},}}[ \t]*$"
        if re.match(closer, stripped):
            fence.closed = True
            fence.end_line = index + 1
            fence.content = "".join(part + "\n" for part in data["parts"])
            self.code_lines.update(range(fence.start_line, index + 1))
            self.leaf = None
        else:
            fence.end_line = index + 1
            self.code_lines.add(index)
            data["parts"].append(self._fence_view(index, data["visual"]))
        return index + 1

    def _fence_view(self, index: int, fence_visual: int) -> str:
        """One fence body line: container prefixes and fence indent off."""
        view = self._view(index)
        if view is None:
            return self.lines[index]  # a lazy fence body line stays raw
        _, column = view
        line = self.expanded[index][column:]
        indent = len(line) - len(line.lstrip(" "))
        dedent = min(indent, max(fence_visual - column, 0))
        return self.lines[index][self._raw_at(index, column + dedent) :]

    def _open_fence(self, index: int, match: re.Match, column: int) -> None:
        marker = match.group(1)
        info = match.group(2).strip().split()
        fence = Fence(
            info=info[0].lower() if info else "",
            content="",
            start_line=index,
            end_line=index + 1,
            marker=marker,
            closed=False,
        )
        self.leaf = ("fence", {"fence": fence, "marker": marker, "parts": [], "visual": column})
        self.fences.append(fence)
        self.code_lines.add(index)

    def _try_math_block(self, index: int, content: str, stripped: str, column: int) -> int | None:
        """Open (and maybe close) a ``$$`` block at one line."""
        line = self.expanded[index]
        text = stripped.strip()
        leading = len(content) - len(content.lstrip(" "))
        if len(text) > 3 and text.endswith("$$"):
            tshift = column + leading
            start = self._raw_at(index, tshift + 2)
            end = self._raw_at(index, len(line) - 2 - ((len(line) - tshift) - len(text)))
            self.math_blocks.append(MathBlock(self.lines[index][start:end], index + 1))
            self.code_lines.add(index)
            return index + 1
        open_visual = column + leading + 2
        block = MathBlock("", index + 1)
        self.leaf = (
            "math",
            {
                "start": index,
                "open_raw": self._raw_at(index, open_visual),
                "block": block,
            },
        )
        self.math_blocks.append(block)
        self.code_lines.add(index)
        return index + 1

    def _math_leaf_line(
        self, index: int, content: str, column: int, stripped: str, data: dict
    ) -> int:
        if not stripped:
            # A blank line aborts the block: rewind the scan to prose.
            self._abort_math(data)
            return data["start"]
        if stripped.rstrip().endswith("$$"):
            data["block"].content = self._math_content(index, column, stripped, data)
            self.code_lines.update(range(data["start"], index + 1))
            self.leaf = None
        else:
            self.code_lines.add(index)
        return index + 1

    def _abort_math(self, data: dict) -> None:
        """Unwind a $$ block that never closed: prose lines again."""
        self.leaf = None
        self.math_rejected.add(data["start"])
        self.math_blocks.remove(data["block"])
        for line in range(data["start"], len(self.lines)):
            self.code_lines.discard(line)

    def _math_content(self, close_index: int, column: int, stripped: str, data: dict) -> str:
        """A multi-line $$ block's content: the raw slice between delimiters.

        The opening line contributes from after its ``$$``; middle lines
        are verbatim (container prefixes included); the closing line
        contributes up to its ``$$``.
        """
        parts = [self.lines[data["start"]][data["open_raw"] :]]
        parts.extend(self.lines[data["start"] + 1 : close_index])
        body = self.expanded[close_index][column:].rstrip()
        cut = body.rfind("$$")
        parts.append(self.lines[close_index][: self._raw_at(close_index, column + cut)])
        return "\n".join(parts)

    def _html_start(self, content: str, interrupting: bool) -> str | None:
        """The HTML block condition a line starts, or None."""
        stripped = content.lstrip(" ")
        lower = stripped.lower()
        for prefix, condition in (
            ("<!--", "comment"),
            ("<?", "pi"),
            ("<![cdata[", "cdata"),
        ):
            if lower.startswith(prefix):
                return condition
        if re.match(r"^<![A-Za-z]", stripped):
            return "decl"
        for tag in _TYPE1_TAGS:
            if re.match(rf"<{tag}(?:[\s>]|/>)", lower):
                return f"type1-{tag}"
        condition = self._block_tag_condition(stripped)
        if condition is not None:
            return condition
        if not interrupting:
            tag = _HTML_TAG_RE.match(stripped)
            if tag is not None and stripped[tag.end() :] == "":
                return "blank"
        return None

    @staticmethod
    def _block_tag_condition(stripped: str) -> str | None:
        """The type-6 condition: a known block-level tag name open."""
        match = re.match(r"</?([A-Za-z][A-Za-z0-9-]*)", stripped)
        if match is None:
            return None
        after = stripped[match.end() :]
        if match.group(1).lower() in _HTML_BLOCK_TAGS and (
            after == "" or after[0] in " \t>" or after.startswith("/>")
        ):
            return "blank"
        return None

    def _mark_html(self, index: int, condition: str) -> None:
        """File one HTML block line under its condition: opaque lines are
        unread, visible lines (``blank``-ended types) are prose."""
        if condition == "blank":
            self.visible_html_lines.add(index)
        else:
            self.html_lines.add(index)

    def _html_closes(self, stripped: str, condition: str) -> bool:
        """Whether one line satisfies an open HTML block's end condition."""
        lower = stripped.lower()
        if condition == "comment":
            return "-->" in stripped
        if condition == "pi":
            return "?>" in stripped
        if condition == "cdata":
            return "]]>" in stripped
        if condition == "decl":
            return ">" in stripped[2:]
        if condition.startswith("type1-"):
            return f"</{condition.split('-', 1)[1]}" in lower
        return not stripped.strip()  # blank-line conditions end BEFORE the blank

    def _code_line(self, index: int, content: str, stripped: str, data: dict) -> int:
        """Indented code: blanks are provisional until content returns."""
        if not stripped:
            data["pending_blank"] = index
            self.code_lines.add(index)
            return index + 1
        if len(content) - len(stripped) >= 4:
            data["pending_blank"] = None
            self.code_lines.add(index)
            return index + 1
        if data.get("pending_blank") is not None:
            self.code_lines.discard(data["pending_blank"])
            data["pending_blank"] = None
        self.leaf = None
        return index  # re-dispatch the line outside the code block

    # -- headings ----------------------------------------------------------------

    def _atx_heading(self, index: int, match: re.Match, column: int) -> None:
        level = len(match.group(1))
        rest = match.string[match.end(1) :]
        text = rest.strip()
        if text and re.search(r"[ \t]+#{1,6}[ \t]*$", text):
            text = re.sub(r"[ \t]+#{1,6}[ \t]*$", "", text)
        elif re.fullmatch(r"#{1,6}", text):
            text = ""
        leading = len(rest) - len(rest.lstrip(" \t"))
        base = self._raw_at(index, column + match.end(1) + leading)
        unit = _ProseUnit(text, index, [(index, base, None)], kind="heading")
        self.units.append(unit)
        self.headings.append(_HeadingDraft(level, index + 1, id(unit)))

    # -- lists ---------------------------------------------------------------------

    def _open_list_item(self, index: int, content: str, column: int, marker: re.Match) -> None:
        """Push a list-item container and dispatch the marker line's rest."""
        indent = len(content) - len(content.lstrip(" "))
        marker_end = indent + len(marker.group(1))
        after = content[marker_end + len(marker.group(2)) :]
        if not after.strip() or len(marker.group(2)) > 4:
            # No content on the marker line, or a tab-wide gap: the item's
            # content sits one space past the marker.
            content_indent = column + marker_end + 1
        else:
            content_indent = column + marker_end + len(marker.group(2))
        self.containers.append(("item", content_indent))
        rest = self.expanded[index][content_indent:]
        if not rest.strip():
            return
        if self._start_block(index, rest, content_indent) is None:
            self._open_para(index, rest, content_indent)

    # -- tables ----------------------------------------------------------------------

    def _make_table(self, index: int) -> int:
        """Turn the paragraph's final line into a table header; consume its rows."""
        para = self.para
        assert para is not None
        header_line, header_base, _ = para.lines[-1]
        if len(para.lines) == 1:
            self.para = None
            self.units.remove(para)
        else:
            para.lines.pop()
            para.content = para.content.rsplit("\n", 1)[0]
            self._close_para()
        self._table_row_at(header_line, header_base)
        self._table_row(index)
        after = index + 1
        while after < len(self.lines):
            view = self._view(after)
            if view is None or not view[0].strip() or self._is_interrupt(view[0]):
                break
            self._table_row(after)
            after += 1
        return after

    def _table_row(self, index: int) -> None:
        """One table row as per-cell prose units on the raw line."""
        view = self._view(index)
        assert view is not None
        self._table_row_at(index, self._raw_at(index, view[1]))

    def _table_row_at(self, index: int, raw_base: int) -> None:
        """Emit per-cell prose units for one table row starting at ``raw_base``."""
        for cell_text, cell_base, colmap in _split_table_cells(
            self.lines[index][raw_base:], raw_base
        ):
            lead = len(cell_text) - len(cell_text.lstrip(" \t"))
            trail = len(cell_text) - len(cell_text.rstrip(" \t"))
            content = cell_text[lead : len(cell_text) - trail]
            trimmed = colmap[lead : len(colmap) - trail] if colmap else []
            base = trimmed[0] if trimmed else cell_base
            self.units.append(
                _ProseUnit(content, index, [(index, base, trimmed or None)], kind="cell")
            )


def _split_table_cells(body: str, raw_base: int) -> list[tuple[str, int, list[int]]]:
    """Split one table row into (content, raw base, colmap) cells.

    Splits on unescaped pipes, drops a leading and trailing empty cell,
    and unescapes ``\\|`` — the colmap carries each content character's
    raw column so inline spans map back exactly.
    """
    cells: list[tuple[str, int, list[int]]] = []
    chars: list[str] = []
    cols: list[int] = []
    base: int | None = None
    col = raw_base
    position = 0
    while position < len(body):
        char = body[position]
        if char == "\\" and position + 1 < len(body) and body[position + 1] == "|":
            chars.append("|")
            cols.append(col)
            base = col if base is None else base
            position += 2
            col += 2
            continue
        if char == "|":
            cells.append(("".join(chars), col if base is None else base, list(cols)))
            chars, cols, base = [], [], None
            position += 1
            col += 1
            continue
        chars.append(char)
        cols.append(col)
        base = col if base is None else base
        position += 1
        col += 1
    cells.append(("".join(chars), col if base is None else base, list(cols)))
    if len(cells) > 1 and cells[0][0] == "":
        cells = cells[1:]
    if cells and cells[-1][0] == "":
        cells.pop()
    return cells


def _is_delim_row(content: str) -> bool:
    """True when a line is a GFM table delimiter row."""
    stripped = content.strip()
    if "|" not in stripped:
        return False
    cells = _split_table_cells(stripped, 0)
    return bool(cells) and all(
        _DELIM_CELL_RE.match(cell[0].strip()) and "-" in cell[0] for cell in cells
    )


def _table_shape_matches(header: str, delim: str) -> bool:
    """True when header carries a pipe and both rows have the same cell count."""
    return "|" in header and len(_split_table_cells(header.strip(), 0)) == len(
        _split_table_cells(delim.strip(), 0)
    )


_DELIM_CELL_RE = re.compile(r"^:?-+:?$")


def _link_def_prefix(content: str) -> tuple[list[tuple[str, str]], int]:
    """The link reference definitions opening a paragraph's content, and
    the offset where they end — on the line ending after the last one, or
    at the content's end.

    Definitions follow one another without a blank line between them; the
    scan stops at the first line that opens none, and that line with
    everything after it is the paragraph.
    """
    definitions: list[tuple[str, str]] = []
    pos = 0
    end = 0
    while (definition := _link_def_at(content, pos)) is not None:
        label, destination, end = definition
        definitions.append((label, destination))
        if end >= len(content):
            break
        pos = end + 1
    return definitions, end


def _link_def_at(content: str, pos: int) -> tuple[str, str, int] | None:
    """One link reference definition opening at ``pos``, a line start of a
    paragraph's content: ``(label, destination, end)`` — ``end`` sits on
    the line ending after the definition, or at the content's end — or
    None when no definition opens there.

    The CommonMark grammar: up to three spaces of indentation, a label, a
    colon, a destination, and an optional title — each of the last two
    free to move to the next line across one line ending — with nothing
    but whitespace after it. The label and the title may themselves run
    over several lines.
    """
    found = _label_at(content, pos)
    if found is None:
        return None
    label, pos = found
    if (pos := _past_gap(content, pos)) is None:
        return None
    destination, pos = _destination_at(content, pos)
    if destination is None:
        return None
    if (end := _definition_end(content, pos)) is None:
        return None
    return _unescape_label(label), destination, end


def _label_at(content: str, pos: int) -> tuple[str, int] | None:
    """The link label opening at ``pos`` — after up to three spaces of
    indentation — and the position past its closing ``]:``, or None when
    none does: a label holds no unescaped bracket, at least one character
    that is not whitespace, and at most 999 characters."""
    start = pos
    while pos < len(content) and content[pos] == " ":
        pos += 1
    if pos - start > 3 or content[pos : pos + 1] != "[":
        return None
    label_end = _label_end(content, pos)
    if label_end is None or content[label_end + 1 : label_end + 2] != ":":
        return None
    label = content[pos + 1 : label_end]
    if len(label) > 999 or not label.strip():
        return None
    return label, label_end + 2


def _label_end(content: str, pos: int) -> int | None:
    """The ``]`` closing the link label that opens at ``pos``, or None
    when an unescaped ``[`` intervenes or the bracket never closes."""
    index = pos + 1
    while index < len(content):
        char = content[index]
        if char == "\\":
            index += 2
        elif char == "[":
            return None
        elif char == "]":
            return index
        else:
            index += 1
    return None


def _past_gap(content: str, pos: int) -> int | None:
    """Past the whitespace a definition allows between its parts — spaces,
    tabs, and at most one line ending — or None when nothing follows."""
    pos = _past_blanks(content, pos)
    if pos < len(content) and content[pos] == "\n":
        pos = _past_blanks(content, pos + 1)
    if pos >= len(content) or content[pos] == "\n":
        return None
    return pos


def _past_blanks(content: str, pos: int) -> int:
    """Past the spaces and tabs at ``pos``."""
    while pos < len(content) and content[pos] in " \t":
        pos += 1
    return pos


def _destination_at(content: str, pos: int) -> tuple[str | None, int]:
    """The link destination at ``pos`` and the position after it —
    ``(None, pos)`` when none fits."""
    if content[pos] == "<":
        return _pointy_destination_at(content, pos)
    return _bare_destination_at(content, pos)


def _pointy_destination_at(content: str, pos: int) -> tuple[str | None, int]:
    """``<…>``: anything but a line ending or an unescaped angle bracket."""
    index = pos + 1
    while index < len(content):
        char = content[index]
        if char == "\n" or char == "<":
            return None, pos
        if char == ">":
            return _unescape_label(content[pos + 1 : index]), index + 1
        index += 2 if char == "\\" and _escapes(content, index) else 1
    return None, pos


def _bare_destination_at(content: str, pos: int) -> tuple[str | None, int]:
    """A bare destination: to the next control character or space, with
    parentheses only escaped or balanced, and never empty."""
    index = pos
    depth = 0
    while index < len(content):
        char = content[index]
        if char == "\\":
            index += 2 if _escapes(content, index) else 1
            continue
        if char in " \t\n" or ord(char) < 0x20 or char == "\x7f":
            break
        if char == "(":
            depth += 1
        elif char == ")":
            if depth == 0:
                break
            depth -= 1
        index += 1
    if index == pos or depth != 0:
        return None, pos
    return _unescape_label(content[pos:index]), index


def _escapes(content: str, pos: int) -> bool:
    """True when the backslash at ``pos`` escapes the character after it —
    a line ending is never escaped, so it still ends what is being read."""
    return content[pos + 1 : pos + 2] not in ("", "\n")


def _definition_end(content: str, pos: int) -> int | None:
    """Where a definition whose destination ends at ``pos`` ends: past an
    optional title, on the line ending after it or at the content's end.
    None when a character follows the destination on its own line, or
    follows the title on its — nothing but whitespace may."""
    if (title_end := _title_after(content, pos)) is not None:
        end = _past_blanks(content, title_end)
        if end >= len(content) or content[end] == "\n":
            return end
    end = _past_blanks(content, pos)
    return end if end >= len(content) or content[end] == "\n" else None


def _title_after(content: str, pos: int) -> int | None:
    """The position past a link title separated from ``pos`` by whitespace
    (spaces, tabs, or one line ending), or None when none follows."""
    length = len(content)
    start = pos
    pos = _past_blanks(content, pos)
    separated = pos > start
    if pos < length and content[pos] == "\n":
        pos = _past_blanks(content, pos + 1)
        separated = True
    if not separated or content[pos : pos + 1] not in "\"'(":
        return None
    closer = ")" if content[pos] == "(" else content[pos]
    index = pos + 1
    while index < length:
        char = content[index]
        if char == "\\":
            index += 2
        elif char == closer:
            return index + 1
        elif char == "(" and closer == ")":
            return None
        else:
            index += 1
    return None


# ---------------------------------------------------------------------------
# Document
# ---------------------------------------------------------------------------


def _unit_column(local: int, base: int, colmap: list[int] | None) -> int:
    """The raw column of a content offset: colmap-mapped or base-linear."""
    if colmap is not None and local < len(colmap):
        return colmap[local]
    return base + local


def _content_line_starts(content: str) -> list[int]:
    """The content offset each of ``content``'s LF-delimited lines starts at."""
    starts = [0]
    for part in content.split("\n")[:-1]:
        starts.append(starts[-1] + len(part) + 1)
    return starts


class Document:
    """One Markdown file: raw text plus its scanned block structure.

    Parameters
    ----------
    path : Path
        Path as passed on the command line (kept verbatim for display);
        resolved against the process working directory when relative.
    text : str, optional
        Document content, overriding the file on disk — already decoded
        the way :func:`decode_document` leaves a file's text: no
        byte-order mark, lines ending in ``\n``. The format flow
        re-parses after each rewrite without touching files; every
        other caller reads the real file.
    math : DollarMath, optional
        The inline ``$`` pairing grammar this document scans under
        (None = the default grammar, ``$$…$$`` as display math; the
        effective render settings produce one per file).
    read_encodings : sequence of str, optional
        The codecs a mark-less file is tried with, in order
        (:func:`decode_document`); the effective content settings produce
        them per file. Ignored when ``text`` is given.
    """

    def __init__(
        self,
        path: Path,
        text: str | None = None,
        math: DollarMath | None = None,
        read_encodings: Sequence[str] = DEFAULT_READ_ENCODINGS,
    ) -> None:
        """Read one Markdown file and scan it (see the class docstring)."""
        self.path = path
        self.absolute_path = path.resolve()
        self.math = math if math is not None else DollarMath()
        #: How the file spells its text and whether its bytes decoded
        #: cleanly; text handed in is its own reference — UTF-8, LF, no
        #: mark — and leaves ``data`` None.
        self.encoding = FileEncoding()
        self.decodable = True
        self.data: bytes | None = None
        self.read_encodings = tuple(read_encodings)
        if text is None:
            self.data = data = path.read_bytes()
            text, self.encoding, self.decodable = decode_document(data, self.read_encodings)
        self.text = text
        self.lines = split_lf_lines(text)
        self.frontmatter_opener = self.lines[0].strip() if self.lines else ""
        if self.frontmatter_opener in ("---", "+++"):
            self.frontmatter_range = self._find_frontmatter()
        else:
            self.frontmatter_opener = None
            self.frontmatter_range = None

        # The scan runs past the frontmatter block only: a closed block is
        # skipped whole (its body is data, not Markdown), an unclosed one
        # still leaves the opener line behind as an unscannable line.
        if self.frontmatter_range is None:
            scan_start = 0
        elif self.frontmatter_range[1] is None:
            scan_start = 1
        else:
            scan_start = self.frontmatter_range[1]
        scanner = _Scanner(self.lines, scan_start)
        scanner.scan()
        self._scanner = scanner
        for unit in scanner.units:
            unit.starts = _content_line_starts(unit.content)
        self.fences = scanner.fences
        self.math_blocks = scanner.math_blocks
        self._inline: dict[int, _InlineResult] = {
            id(unit): _scan_inline(unit.content, scanner.link_defs, self.math)
            for unit in scanner.units
        }
        self._headings = self._build_headings()
        self._prose = self._build_prose()
        self._links = [
            (href, self._unit_position(unit, offset)[0] + 1)
            for unit in scanner.units
            for href, offset in self._inline[id(unit)].links
        ]
        self._images = [
            Image(alt, self._unit_position(unit, offset)[0] + 1)
            for unit in scanner.units
            for alt, offset in self._inline[id(unit)].images
        ]
        self._inline_math = [
            InlineMath(
                source,
                self._unit_position(unit, start)[0] + 1,
                self._unit_position(unit, start)[1] + 1,
                display,
            )
            for unit in scanner.units
            for start, _, source, display in self._inline[id(unit)].math
        ]

    def decode_problem(self) -> str | None:
        """Why the text is not what the file says, or None when it is: bytes
        that failed the codec (they became U+FFFD), or a NUL in the text."""
        if self.decodable:
            return None
        if "\x00" in self.text:
            return "its text holds NUL bytes (UTF-16 or UTF-32 without a byte-order mark reads this way)"
        if not self.encoding.bom and len(self.read_encodings) > 1:
            tried = ", ".join(self.read_encodings)
            return f"its bytes are not text in any read encoding (tried {tried})"
        return f"its bytes are not clean {self.encoding.codec} text"

    def stored_in(self, encoding: FileEncoding) -> bool:
        """True when the file is stored in ``encoding``: its bytes are
        exactly that mark followed by its own text in that codec, line
        endings as stored, and the bytes decoded cleanly. A pure-ASCII
        file is stored in every ASCII-superset encoding at once; a file
        whose text the codec cannot carry, or that did not decode
        cleanly, is stored in none of these spellings."""
        if not self.decodable or self.data is None:
            return False
        raw = self.data[len(self.encoding.bom) :].decode(self.encoding.codec)
        try:
            return self.data == encoding.bom + raw.encode(encoding.codec)
        except UnicodeEncodeError:
            return False

    @property
    def base_dir(self) -> Path:
        """Directory reference targets in this document resolve against."""
        return self.absolute_path.parent

    def _find_frontmatter(self) -> tuple[int, int | None]:
        """Return the (start, end) line span of a leading frontmatter block.

        The span covers the opening delimiter line (``self.frontmatter_opener``,
        already narrowed to ``---`` or ``+++`` by the caller) up to and
        including the matching closer — ``---`` also accepts the YAML ``...``
        document end — 0-based. An unclosed block yields end None.
        """
        closers = ("---", "...") if self.frontmatter_opener == "---" else ("+++",)
        for idx in range(1, len(self.lines)):
            if self.lines[idx].strip() in closers:
                return (0, idx + 1)
        return (0, None)

    def frontmatter_body(self) -> str | None:
        """The text between the delimiters of a closed frontmatter block."""
        if self.frontmatter_range is None or self.frontmatter_range[1] is None:
            return None
        return "\n".join(self.lines[1 : self.frontmatter_range[1] - 1])

    # -- scanned surfaces ------------------------------------------------------

    def headings(self) -> list[Heading]:
        """All headings with base slugs, in document order."""
        return list(self._headings)

    def effective_anchors(self) -> list[str]:
        """Anchors this document exposes, GitHub dedup semantics included.

        The first ``## Install`` yields ``install``, a second one yields
        ``install-1``, and so on.
        """
        counts: dict[str, int] = {}
        anchors: list[str] = []
        for heading in self._headings:
            if not heading.slug:
                continue
            seen = counts.get(heading.slug, 0)
            counts[heading.slug] = seen + 1
            anchors.append(heading.slug if seen == 0 else f"{heading.slug}-{seen}")
        return anchors

    def code_block_lines(self) -> set[int]:
        """Lines inside fenced or indented code, math blocks, and frontmatter.

        The regions an HTML comment is content, not markup — the
        directive parser excludes exactly these lines (``html_block``
        lines stay eligible: standalone comments live there).
        """
        excluded = set(self._scanner.code_lines)
        if self.frontmatter_range is not None:
            end = self.frontmatter_range[1]
            excluded.update(range(end if end is not None else 1))
        return excluded

    def iter_images(self) -> list[Image]:
        """Every image with its rendered alt text and the line of its ``![``."""
        return list(self._images)

    def _build_headings(self) -> list[Heading]:
        """Fill each heading draft's text and slug from the inline pass."""
        return [
            Heading(
                draft.level,
                self._inline[draft.unit].text,
                github_slug(self._inline[draft.unit].text),
                draft.line,
            )
            for draft in self._scanner.headings
        ]

    def _prose_excluded(self) -> set[int]:
        """Lines no prose rule reads: code, math, opaque HTML, frontmatter."""
        excluded = self._scanner.code_lines | self._scanner.html_lines
        if self.frontmatter_range is not None:
            excluded.add(0)
            if self.frontmatter_range[1] is not None:
                excluded.update(range(self.frontmatter_range[1]))
        return excluded

    def _build_prose(self) -> list[ProseLine]:
        """Every prose line with its code/math spans blanked into a mask."""
        spans_by_line: dict[int, list[tuple[int, int]]] = {}
        for unit in self._scanner.units:
            inline = self._inline[id(unit)]
            events = [*inline.code_spans, *(span[:2] for span in inline.math)]
            for start, end in events:
                self._map_span(unit, start, end, spans_by_line)
        excluded = self._prose_excluded()
        result: list[ProseLine] = []
        for index, line in enumerate(self.lines):
            if index in excluded:
                continue
            if index in self._scanner.visible_html_lines:
                result.append(ProseLine(index, line, line, [], html_block=True))
                continue
            spans = sorted(spans_by_line.get(index, []))
            masked = line
            for start, end in spans:
                masked = masked[:start] + " " * (end - start) + masked[end:]
            result.append(ProseLine(index, line, masked, spans))
        return result

    def _unit_position(self, unit: _ProseUnit, offset: int) -> tuple[int, int]:
        """The 0-based (raw line, raw column) of a content offset."""
        if offset > len(unit.content):
            raw_line, base, _ = unit.lines[-1]
            return raw_line, base + offset - len(unit.content) - 1
        index = bisect_right(unit.starts, offset) - 1
        raw_line, base, colmap = unit.lines[index]
        return raw_line, _unit_column(offset - unit.starts[index], base, colmap)

    def _map_span(
        self, unit: _ProseUnit, start: int, end: int, out: dict[int, list[tuple[int, int]]]
    ) -> None:
        """Spread one content span over its raw lines as column ranges."""
        index = bisect_right(unit.starts, start) - 1
        while index < len(unit.lines) and unit.starts[index] < end:
            line_start = unit.starts[index]
            line_end = (
                unit.starts[index + 1] - 1 if index + 1 < len(unit.starts) else len(unit.content)
            )
            low = max(start, line_start)
            high = min(end, line_end)
            if high > low:
                raw_line, base, colmap = unit.lines[index]
                out.setdefault(raw_line, []).append(
                    (
                        _unit_column(low - line_start, base, colmap),
                        _unit_column(high - line_start, base, colmap),
                    )
                )
            index += 1


# ---------------------------------------------------------------------------
# Discovery and line-level rule helpers
# ---------------------------------------------------------------------------


def discover(paths: list[Path], exclude: list[str] | None = None) -> list[Path]:
    """Expand command-line paths into a sorted, deduplicated document list.

    Directories are searched recursively for Markdown suffixes, skipping
    hidden and build directories; plain files are accepted whatever their
    suffix. ``exclude`` holds fnmatch patterns — a file is dropped when a
    pattern matches the slash-separated path relative to its discovery root
    (``*`` crosses directory boundaries) or any single component.

    Raises
    ------
    FileNotFoundError
        A passed path does not exist.
    """
    result: list[Path] = []
    seen: set[Path] = set()
    patterns = exclude or []
    for path in paths:
        if not path.exists():
            raise FileNotFoundError(f"path does not exist: {path}")
        if path.is_dir():
            for candidate in sorted(path.rglob("*")):
                if not candidate.is_file():
                    continue
                relative = candidate.relative_to(path)
                if _is_skipped(relative) or _is_excluded(relative, patterns):
                    continue
                if candidate.suffix.lower() in MARKDOWN_SUFFIXES:
                    key = candidate.resolve()
                    if key not in seen:
                        seen.add(key)
                        result.append(candidate)
        else:
            key = path.resolve()
            if key not in seen:
                seen.add(key)
                result.append(path)
    return result


def _is_skipped(relative: Path) -> bool:
    """True when any directory component of a found file is skipped.

    Hidden directories (dot-prefixed: ``.git``, ``.claude``, ``.venv`` ...)
    and known build/tool directories never contribute documents; files
    passed explicitly are exempt from this filter.
    """
    return any(part in SKIP_DIRS or part.startswith(".") for part in relative.parts[:-1])


def _is_excluded(relative: Path, patterns: list[str]) -> bool:
    """True when any exclude pattern matches the relative path or a component."""
    posix = relative.as_posix()
    for pattern in patterns:
        if fnmatch(posix, pattern) or any(fnmatch(part, pattern) for part in relative.parts):
            return True
    return False


def href_to_pure_posix(href: str) -> PurePosixPath:
    """Normalize a link target to a PurePosixPath (URL-decoded, forward slashes)."""
    return PurePosixPath(unquote(href))


def prose_lines(doc: Document) -> list[ProseLine]:
    """Every prose line of a document, raw and masked.

    Lines inside fenced or indented code, math blocks, opaque HTML blocks
    (script/pre/style/textarea bodies, comments, processing instructions,
    declarations, CDATA), and a closed frontmatter block are dropped.
    Visible HTML block lines (``<div>`` wrapper content, standalone tags)
    are kept, flagged ``html_block`` — text content rules read them;
    render-shape rules (:func:`markdown_prose_lines`) do not. On kept
    Markdown lines, inline code spans and inline math ``$…$`` spans are
    blanked with spaces (columns preserved) — the spans come straight
    from the inline scan, so every mask is exact by construction.
    """
    return list(doc._prose)


def markdown_prose_lines(doc: Document) -> list[ProseLine]:
    """The prose lines Markdown parses — every line except HTML blocks.

    Render-shape rules (``$$`` delimiter counting, LaTeX delimiter
    positions) read these: CommonMark parses nothing inside an HTML
    block, so a literal ``$$`` or ``\\(`` in a ``<div>`` is not a math
    shape to judge.
    """
    return [line for line in doc._prose if not line.html_block]


def prose_line_spans(doc: Document) -> list[tuple[int, str]]:
    """Yield (line_index, masked_text) for every prose line of a document."""
    return [(line.index, line.masked) for line in doc._prose]


#: LaTeX inline/display delimiter: run of backslashes plus one bracket.
_LATEX_DELIM_RE = re.compile(r"(\\+)([()\[\]])")


def latex_delimiter_positions(doc: Document) -> list[tuple[int, int, str]]:
    """Locate real ``\\(``/`\\)``/`\\[``/`\\]`` delimiters on prose lines.

    A delimiter is real when its backslash run has odd length; ``\\\\(``
    is a literal backslash before a plain bracket. The column is the
    0-based index of the backslash that starts the delimiter. Positions
    come from the masked Markdown lines, so delimiters inside code spans,
    inline math, and HTML blocks are not seen.
    """
    positions: list[tuple[int, int, str]] = []
    for line in markdown_prose_lines(doc):
        for match in _LATEX_DELIM_RE.finditer(line.masked):
            backslashes, char = match.groups()
            if len(backslashes) % 2 == 1:
                positions.append((line.index, match.start(), char))
    return positions


def iter_links(doc: Document) -> Iterator[tuple[str, int]]:
    """Yield (href, line) for every link and image target in the document.

    ``href`` is the destination as written (backslash escapes resolved,
    percent-escapes left to the reader — the reference layer decodes
    them exactly as GitHub does); ``line`` is the 1-based line of the
    link's own opener — the ``[``, ``![``, or ``<`` — not the first line
    of the block it sits in."""
    yield from doc._links


def iter_inline_math(doc: Document) -> list[InlineMath]:
    """Locate every inline math span with its source position."""
    return list(doc._inline_math)


def iter_paragraphs(doc: Document) -> list[ParagraphBlock]:
    """Every paragraph leaf block in document order, with its raw line map.

    Headings (ATX and setext alike), table cells, and blocks that were
    only link reference definitions are not paragraphs; list-item text
    and blockquote text are, with each line's base column placed past its
    container prefixes.
    """
    blocks: list[ParagraphBlock] = []
    for unit in doc._scanner.units:
        if unit.kind != "paragraph" or not unit.lines:
            continue
        inline = doc._inline[id(unit)]
        math_spans = [span[:2] for span in inline.math]
        blocks.append(
            ParagraphBlock(
                lines=[(index, base) for index, base, _ in unit.lines],
                content=unit.content,
                protected=[*inline.code_spans, *math_spans],
                html=list(inline.html_spans),
                math=math_spans,
            )
        )
    return blocks
