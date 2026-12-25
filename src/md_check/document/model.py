"""The document: one Markdown file read, scanned, and queried.

``Document`` decodes a file (``storage``), runs the scan (``scan``) past
its frontmatter block, and answers what the rules ask of it — headings,
prose lines, links, images, inline math. Around it: file discovery, the
frontmatter block's dialect and parsed body, and the line-level helpers
the providers share.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
import json
from pathlib import Path, PurePosixPath
import re
import tomllib
from urllib.parse import unquote

import yaml

from md_check.document.scan import (
    DollarMath,
    Heading,
    Image,
    InlineMath,
    InlineResult,
    Link,
    ParagraphBlock,
    ProseLine,
    ProseUnit,
    Scanner,
    content_line_starts,
    scan_inline,
    unit_column,
)
from md_check.document.storage import (
    DEFAULT_READ_ENCODINGS,
    MARKDOWN_SUFFIXES,
    SKIP_DIRS,
    FileEncoding,
    decode_document,
    split_lf_lines,
)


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


#: The frontmatter dialects, strictest first: JSON is a YAML subset, so a
#: JSON body parses as YAML too and is named JSON only when tried before
#: it; TOML overlaps neither.
FRONTMATTER_DIALECTS = ("json", "toml", "yaml")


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


def read_frontmatter(
    body: str, dialects: Sequence[str] = FRONTMATTER_DIALECTS
) -> tuple[str | None, dict | None, dict[str, tuple[object | None, FrontmatterError | None]]]:
    """Read a frontmatter body under the first of ``dialects`` that parses
    it to a mapping.

    ``dialects`` is the ``read_frontmatter_dialects`` setting: the dialects tried in
    the order written (default :data:`FRONTMATTER_DIALECTS`, strictest first).
    Returns ``(dialect, mapping, results)`` where ``results`` maps every
    tried dialect to its ``(value, error)`` outcome so callers can
    distinguish a non-mapping from a syntax error.
    """
    results: dict[str, tuple[object | None, FrontmatterError | None]] = {}
    for dialect in dialects:
        value, error = parse_frontmatter_body(body, dialect)
        results[dialect] = (value, error)
        if error is None and isinstance(value, dict):
            return dialect, value, results
    return None, None, results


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
        scanner = Scanner(self.lines, scan_start)
        scanner.scan()
        self._scanner = scanner
        for unit in scanner.units:
            unit.starts = content_line_starts(unit.content)
        self.fences = scanner.fences
        self.math_blocks = scanner.math_blocks
        self._inline: dict[int, InlineResult] = {
            id(unit): scan_inline(unit.content, scanner.link_defs, self.math)
            for unit in scanner.units
        }
        self._headings = self._build_headings()
        self._prose = self._build_prose()
        links: list[Link] = []
        for unit in scanner.units:
            for href, offset, bare in self._inline[id(unit)].links:
                links.append(Link(href, *self._position(unit, offset), bare))
        self._links = links
        self._images = [
            Image(alt, *self._position(unit, offset))
            for unit in scanner.units
            for alt, offset in self._inline[id(unit)].images
        ]
        self._inline_math = [
            InlineMath(source, *self._position(unit, start), display)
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

    def _unit_position(self, unit: ProseUnit, offset: int) -> tuple[int, int]:
        """The 0-based (raw line, raw column) of a content offset."""
        if offset > len(unit.content):
            raw_line, base, _ = unit.lines[-1]
            return raw_line, base + offset - len(unit.content) - 1
        index = bisect_right(unit.starts, offset) - 1
        raw_line, base, colmap = unit.lines[index]
        return raw_line, unit_column(offset - unit.starts[index], base, colmap)

    def _position(self, unit: ProseUnit, offset: int) -> tuple[int, int]:
        """The 1-based (line, column) of a content offset — the form the
        located records carry."""
        line, col = self._unit_position(unit, offset)
        return line + 1, col + 1

    def _map_span(
        self, unit: ProseUnit, start: int, end: int, out: dict[int, list[tuple[int, int]]]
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
                        unit_column(low - line_start, base, colmap),
                        unit_column(high - line_start, base, colmap),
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
    (``*`` crosses directory boundaries) or any single component, each
    case-sensitively on every platform.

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
    """True when any exclude pattern matches the relative path or a component,
    case-sensitively on every platform."""
    posix = relative.as_posix()
    for pattern in patterns:
        if fnmatchcase(posix, pattern) or any(
            fnmatchcase(part, pattern) for part in relative.parts
        ):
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


def iter_links(doc: Document) -> Iterator[Link]:
    """Yield every link and image target in the document, each a
    :class:`Link` with its 1-based position.

    ``href`` is the destination as written (backslash escapes resolved,
    percent-escapes left to the reader — the reference layer decodes
    them exactly as GitHub does); ``line``/``col`` are those of the
    link's own opener — the ``[``, ``![``, or ``<`` — not of the first
    line of the block it sits in; ``bare`` marks a bare URL GitHub's
    autolink extension links, which ``url_unreachable.bare_urls`` decides
    whether a rule reads."""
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
