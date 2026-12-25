"""The scan: blocks, inline spans, and their positions on the raw lines.

Every rule is built on one self-contained scan of the raw text: block
containers (blockquotes, list items) strip their prefixes, leaf blocks
(fences, indented code, ``$$`` math, HTML blocks, headings, paragraphs,
tables) map their line spans, and a single inline pass over each prose
block's content locates code spans, math spans, links, images, and
autolinks directly — positions by construction, mapped back onto the raw
lines they came from — and the bare URLs GitHub's autolink extension
turns into links, each flagged as bare. The scan reproduces the CommonMark
behaviors the rules read: fence and code-span pairing, setext headings, the ``$$``
block grammar (raw-slice content, blank-line abort), the strict inline
``$`` pairing (including its position-zero wraparound quirk), paragraph
interruption (``$$`` blocks and indented code never interrupt), link
reference definitions across their label, destination, and title lines,
and link destinations as written (backslash escapes resolved). Frontmatter
is an exclusion zone by
construction — the scan starts after the block, so its body yields no
headings, links, math, or fences.

The block records the scan produces are defined here too; ``DollarMath``
is the inline ``$`` pairing grammar a document scans under.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from html import entities as _html_entities
import re
import string
import unicodedata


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

    ``info`` is the first word of the info string as written — the tool that
    owns a fence (KaTeX for ``math``, Mermaid for ``mermaid``) compares it
    exactly, as GitHub does: ```` ```Math ```` is a plain code block;
    ``content`` is the block's lines (container prefixes and the fence's own
    indent stripped) newline-joined with a trailing newline; the line span is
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
    """One image with its rendered alt text and the 1-based raw position of
    its ``![``."""

    alt: str
    line: int
    col: int


@dataclass(frozen=True)
class Link:
    """One link target with its 1-based raw position.

    ``href`` is the destination as written (a ``www.`` bare URL carries the
    ``http://`` GitHub links it with); ``line``/``col`` point at the link's
    own opener — the ``[``, ``![``, or ``<`` — or at a bare URL's first
    character; ``bare`` is True for a bare URL GitHub's autolink extension
    links, False for one the syntax writes as a link.
    """

    href: str
    line: int
    col: int
    bare: bool = False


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

#: Where a bare URL can begin: ``www.``, or a run of letters closing on
#: ``://`` — the look-behind pins the latter at the start of its letter run,
#: the point the parser rewinds the scheme from.
_BARE_URL_RE = re.compile(r"www\.|(?<![A-Za-z])[A-Za-z]+://")
#: The schemes a bare URL may carry, the three GitHub links; a scheme is
#: lower-cased before the comparison.
_BARE_SCHEMES = frozenset({"http://", "https://", "ftp://"})
#: The non-whitespace a ``www.`` may follow; after any other character the
#: ``www.`` is part of a word.
_WWW_AFTER = frozenset("*_~(")
#: The whitespace the reference parser's text scan knows — the ASCII space,
#: tab, and the two line endings alone: a vertical tab, a form feed, or a
#: non-breaking space ends no bare URL and opens none before a ``www.``.
_ASCII_SPACE = frozenset(" \t\n\r")
#: ASCII punctuation, the reference parser's own class — a host name holds
#: none of it, whatever its Unicode category.
_ASCII_PUNCT = frozenset(string.punctuation)
_ASCII_LETTERS = frozenset(string.ascii_letters)
#: Punctuation that closes a sentence or a parenthesis rather than the URL
#: before it.
_AUTOLINK_TRIM = frozenset("?!.,:*_~'\"")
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
class InlineResult:
    """Everything the inline pass located in one prose unit."""

    code_spans: list[tuple[int, int]] = field(default_factory=list)
    math: list[tuple[int, int, str, bool]] = field(
        default_factory=list
    )  # (start, end, source, display)
    html_spans: list[tuple[int, int]] = field(default_factory=list)  # raw inline HTML
    links: list[tuple[str, int, bool]] = field(
        default_factory=list
    )  # (href, own-text offset, bare)
    images: list[tuple[str, int]] = field(default_factory=list)  # (rendered alt, ![ offset)
    text: str = ""


class _InlineWalker:
    """The inline pass over one prose unit's content.

    Rules run positionally, the parser's order: math before escape, then
    escape, backticks, brackets, autolinks, raw HTML, entities, text — and
    a bare URL where the text would otherwise run on. Text inside an
    image's brackets accumulates into the image's alt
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
        self.result = InlineResult()
        self.parts: list[str] = []
        self.pending: list[_PendingBracket] = []
        self.image_depth = 0

    def run(self) -> InlineResult:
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
                self._text()
        self._flush_unclosed()
        self.result.text = "".join(self.parts)
        return self.result

    def _text(self) -> None:
        """One run of plain text: up to the next special character, or up to
        the bare URL that begins in it; a ``www.`` or scheme that is no URL
        stays text, one character at a time."""
        nxt = _next_special(self.src, self.pos + 1)
        url = _BARE_URL_RE.search(self.src, self.pos, nxt)
        if url is not None:
            nxt = url.start()
        self._emit(self.src[self.pos : nxt])
        self.pos = nxt
        if url is not None and not self._bare_url(url):
            self._emit(self.src[self.pos])
            self.pos += 1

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
            self.result.links.append((href, self.pos, False))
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

    def _bare_url(self, match: re.Match[str]) -> bool:
        """Record the bare URL at ``match`` and skip past it; False when
        there is none and the text stays what it is. Nothing inside an open
        bracket is one — GitHub links no bare URL there."""
        found = None if self.pending else _bare_url(self.src, match)
        if found is None:
            return False
        start, end, href = found
        self.result.links.append((href, start, True))
        self._emit(self.src[start:end])
        self.pos = end
        return True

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
                self.result.links.append((href, bracket.start, False))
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


def scan_inline(src: str, defs: dict[str, str], math: DollarMath) -> InlineResult:
    """Walk one prose unit's content the way the parser's inline pass does;
    a bare URL is a link too, as GitHub's autolink extension makes one, and
    is flagged as bare."""
    return _InlineWalker(src, defs, math).run()


def _is_hostchar(char: str) -> bool:
    """A character a host name may hold — the reference parser's class:
    neither whitespace nor punctuation (every ASCII punctuation character and
    the Unicode punctuation categories); a symbol is one, ``©`` and ``±``
    included."""
    if char.isspace() or char in _ASCII_PUNCT:
        return False
    return unicodedata.category(char)[0] != "P"


def _bare_url(src: str, match: re.Match[str]) -> tuple[int, int, str] | None:
    """One bare URL beginning at ``match`` — GitHub's autolink extension: the
    ``www.`` form, or a scheme before ``://`` — as (start, end, href); None
    when the text there is not one.

    The rules are the reference parser's: the scheme is ``http``, ``https``,
    or ``ftp``, compared without case, and the host after it starts with a
    host character; a host holds no underscore in its last two segments (a
    host name cannot) and a ``www.`` one holds a period; the text runs to
    ASCII whitespace or ``<``, and :func:`_autolink_end` trims it. A ``www.``
    must follow ASCII whitespace, ``*``, ``_``, ``~``, or ``(``.
    """
    start = match.start()
    if match.group() == "www.":
        if start > 0 and src[start - 1] not in _WWW_AFTER and src[start - 1] not in _ASCII_SPACE:
            return None
        prefix, host = "http://", start
    else:
        if src[start : match.end()].lower() not in _BARE_SCHEMES:
            return None
        if match.end() < len(src) and not _is_hostchar(src[match.end()]):
            return None
        prefix, host = "", match.end()
    domain_end, valid, periods = _domain_end(src, host)
    if not valid or (host == start and not periods):
        return None
    end = domain_end
    while end < len(src) and src[end] not in _ASCII_SPACE and src[end] != "<":
        end += 1
    end = _autolink_end(src, start, end)
    if end <= start:
        return None
    return start, end, prefix + src[start:end]


def _domain_end(src: str, host: int) -> tuple[int, bool, int]:
    """Where the host of a bare URL starting at ``host`` ends — the first
    character that is neither a host character, ``-``, ``_``, ``.``, nor one
    a backslash escapes — with whether the host is valid and how many periods
    it holds.

    The reference parser scans bytes and stops at the second byte of the first
    non-ASCII character, so the underscore rule and the period count see the
    host's ASCII prefix alone: ``http://例_.com`` is linked there, and here.
    """
    periods = previous = current = 0
    i = host + 1
    if not src[host].isascii():
        return i, True, 0
    while i < len(src):
        if src[i] == "\\" and i < len(src) - 1:
            i += 1
        char = src[i]
        if char == "_":
            current += 1
        elif char == ".":
            previous, current = current, 0
            periods += 1
        elif not (_is_hostchar(char) or char == "-") or not char.isascii():
            break
        i += 1
    return i, not (previous or current) or periods > 10, periods


def _autolink_end(src: str, start: int, end: int) -> int:
    """The end of a bare URL's text between ``start`` and ``end``: a ``<``
    cuts it, trailing punctuation leaves it one character at a time, an
    unmatched ``)`` leaves it, and a closing ``&entity;`` leaves whole."""
    end, opening, closing = _count_parens(src, start, end)
    while end > start:
        char = src[end - 1]
        if char == ")":
            if closing <= opening:
                break
            closing -= 1
            end -= 1
        elif char in _AUTOLINK_TRIM:
            end -= 1
        elif char == ";":
            end = _after_entity(src, start, end)
        else:
            break
    return end


def _count_parens(src: str, start: int, end: int) -> tuple[int, int, int]:
    """The URL's end, cut at a ``<``, with the parentheses counted before
    it: the closing ones are dropped only where they outnumber the opening
    ones."""
    opening = closing = 0
    for i in range(start, end):
        if src[i] == "<":
            return i, opening, closing
        if src[i] == "(":
            opening += 1
        elif src[i] == ")":
            closing += 1
    return end, opening, closing


def _after_entity(src: str, start: int, end: int) -> int:
    """The end of a URL whose last character is ``;``: before the ``&`` of
    an entity the semicolon closes, before the semicolon otherwise."""
    entity = end - 2
    while entity > start and src[entity] in _ASCII_LETTERS:
        entity -= 1
    if entity < end - 2 and src[entity] == "&":
        return entity
    return end - 1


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
class ProseUnit:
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


class Scanner:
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
        """Hold the LF-split ``lines`` to walk from index ``start``; the
        block structure is filled by :meth:`scan`."""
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
        self.units: list[ProseUnit] = []
        self.link_defs: dict[str, str] = {}
        #: Container stack: ("quote", 0) or ("item", content_indent).
        self.containers: list[tuple[str, int]] = []
        #: Open leaf: (kind, data) for fence/math/html/code, or None.
        self.leaf: tuple[str, dict] | None = None
        self.para: ProseUnit | None = None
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
        """Walk every line from ``start`` on, filling the fences, math
        blocks, headings, prose units, link definitions, and line sets."""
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
        self.para = ProseUnit(content, index, [(index, base, None)])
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

    def _peel_link_defs(self, unit: ProseUnit) -> None:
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
            info=info[0] if info else "",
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
        unit = ProseUnit(text, index, [(index, base, None)], kind="heading")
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
                ProseUnit(content, index, [(index, base, trimmed or None)], kind="cell")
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


def unit_column(local: int, base: int, colmap: list[int] | None) -> int:
    """The raw column of a content offset: colmap-mapped or base-linear."""
    if colmap is not None and local < len(colmap):
        return colmap[local]
    return base + local


def content_line_starts(content: str) -> list[int]:
    """The content offset each of ``content``'s LF-delimited lines starts at."""
    starts = [0]
    for part in content.split("\n")[:-1]:
        starts.append(starts[-1] + len(part) + 1)
    return starts
