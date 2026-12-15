"""How a Markdown file's bytes become the text every rule reads.

A file is decoded by its byte-order mark first and, without one, by the
``read_encodings`` chain in order. What came back stays with the text —
the codec, the mark, the line endings the text held — so a file is written
back the way it was stored, or the way the project declares
(:func:`convention_encoding`).
"""

from __future__ import annotations

import codecs
from collections.abc import Sequence
from dataclasses import dataclass, field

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
    encoding_mismatch.expected``): the mark a file in it carries and its
    codec — ``utf-8`` and ``utf-8-bom`` are different spellings, ``gbk`` a
    mark-less one. ``value`` is a canonical name as :func:`encoding_name`
    returns it."""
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
