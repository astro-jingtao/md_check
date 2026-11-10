"""Document discovery, parsing, and token-level utilities.

Every rule is built on the markdown-it token stream. Inline constructs are
masked from their token spans — math and code spans alike — located in the
block's raw content and aligned to the raw document lines. Regex scanning
survives only where no token exists at all: ``$$`` and ``\\(`` shapes the
parser leaves as plain text, always over prose lines already narrowed by
token maps and masking.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from fnmatch import fnmatch
import json
from pathlib import Path, PurePosixPath
import re
import tomllib
from urllib.parse import unquote

from markdown_it import MarkdownIt
from markdown_it.token import Token
from mdit_py_plugins.dollarmath import dollarmath_plugin
import yaml

#: Directory names never descended into during directory discovery.
SKIP_DIRS = frozenset({"node_modules", "__pycache__"})

#: Extensions picked up when a directory is passed on the command line.
MARKDOWN_SUFFIXES = (".md", ".markdown")

_HEADING_TAG_RE = re.compile(r"^h([1-6])$")


def make_parser() -> MarkdownIt:
    """Build the shared parser: CommonMark + tables + strict dollarmath.

    The dollarmath configuration (``allow_space=False``,
    ``allow_digits=False``, ``allow_labels=False``) matches the adjacency
    core shared by Pandoc ``tex_math_dollars``, the commonmark-hs texmath
    suite behind GitHub's math pipeline, and Obsidian: opening ``$`` followed
    by a non-space, closing ``$`` preceded by a non-space and not followed by
    a digit, pairing scoped to one inline block. Renderers without adjacency
    rules pair more aggressively, so what this strict configuration
    tokenizes is exactly the span every math-aware renderer swallows.
    """
    md = MarkdownIt("commonmark").enable("table")
    md.use(
        dollarmath_plugin,
        allow_space=False,
        allow_digits=False,
        allow_labels=False,
        allow_blank_lines=False,
    )
    return md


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


def inline_text(token: Token) -> str:
    """Render the children of an inline token to plain text.

    Code spans contribute their content; soft and hard breaks contribute a
    space, matching the text GitHub derives anchors from.
    """
    parts: list[str] = []
    for child in token.children or []:
        if child.type in ("text", "code_inline", "math_inline", "math_inline_double"):
            parts.append(child.content)
        elif child.type in ("softbreak", "hardbreak"):
            parts.append(" ")
        elif child.type == "html_inline":
            continue
    return "".join(parts)


class Document:
    """One Markdown file: raw text plus its parsed token stream.

    Parameters
    ----------
    path : Path
        Path as passed on the command line (kept verbatim for display);
        resolved against the process working directory when relative.
    """

    def __init__(self, path: Path, text: str | None = None) -> None:
        """Read and parse one Markdown file.

        Parameters
        ----------
        path : Path
            Path as passed on the command line (kept verbatim for display);
            resolved against the process working directory when relative.
        text : str, optional
            Document content, overriding the file on disk. The format flow
            re-parses after each rewrite without touching files; every
            other caller reads the real file.
        """
        self.path = path
        self.absolute_path = path.resolve()
        if text is None:
            text = path.read_text(encoding="utf-8", errors="replace")
        self.text = text.lstrip("\ufeff")
        self.lines = self.text.splitlines()
        self.tokens = make_parser().parse(self.text)
        self.frontmatter_opener = self.lines[0].strip() if self.lines else ""
        if self.frontmatter_opener in ("---", "+++"):
            self.frontmatter_range = self._find_frontmatter()
        else:
            self.frontmatter_opener = None
            self.frontmatter_range = None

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

    def headings(self) -> list[Heading]:
        """Extract all headings with base slugs, in document order."""
        result: list[Heading] = []
        tokens = self.tokens
        for idx, token in enumerate(tokens):
            match = _HEADING_TAG_RE.match(token.tag)
            if token.type == "heading_open" and match and idx + 1 < len(tokens):
                inline = tokens[idx + 1]
                text = inline_text(inline)
                line = token.map[0] + 1 if token.map else 1
                result.append(
                    Heading(
                        level=int(match.group(1)),
                        text=text,
                        slug=github_slug(text),
                        line=line,
                    )
                )
        return result

    def effective_anchors(self) -> list[str]:
        """Anchors this document exposes, GitHub dedup semantics included.

        The first ``## Install`` yields ``install``, a second one yields
        ``install-1``, and so on.
        """
        counts: dict[str, int] = {}
        anchors: list[str] = []
        for heading in self.headings():
            if not heading.slug:
                continue
            seen = counts.get(heading.slug, 0)
            counts[heading.slug] = seen + 1
            anchors.append(heading.slug if seen == 0 else f"{heading.slug}-{seen}")
        return anchors

    def fenced_blocks(self) -> list[tuple[str, Token]]:
        """Yield (info_word, token) for fenced code blocks.

        ``info_word`` is the first word of the info string (``mermaid``,
        ``math``, ``python``, ...); the token carries ``.content`` and
        ``.map``.
        """
        for token in self.tokens:
            if token.type == "fence" and token.info:
                yield token.info.strip().split()[0].lower(), token

    def line_of_offset(self, inline_token: Token, offset: int) -> tuple[int, int]:
        """Map a 0-based offset inside an inline token's content to line and column.

        Parameters
        ----------
        inline_token : Token
            The ``inline`` token whose ``.content`` the offset points into.
        offset : int
            0-based offset within ``inline_token.content``.

        Returns
        -------
        tuple[int, int]
            1-based (line, column) in this document.
        """
        base_line = inline_token.map[0] if inline_token.map else 0
        before = inline_token.content[:offset]
        newlines = before.count("\n")
        line = base_line + newlines
        col = offset - (before.rfind("\n") + 1)
        return line + 1, col + 1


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


#: Block-level token types whose lines are not prose.
_NON_PROSE_BLOCKS = frozenset(
    {"fence", "code_block", "math_block", "math_block_label", "html_block"}
)

#: LaTeX inline/display delimiter: run of backslashes plus one bracket.
_LATEX_DELIM_RE = re.compile(r"(\\+)([()\[\]])")


@dataclass(frozen=True)
class ProseLine:
    """One prose line: the raw text, its masked view, and the inline spans.

    ``spans`` are the 0-based ``[start, end)`` column ranges of the inline
    code spans and inline math spans on this line — the regions ``masked``
    blanks out. Rules that must see the raw line use them as protected
    zones instead of the mask.
    """

    index: int  # 0-based document line
    text: str
    masked: str
    spans: list[tuple[int, int]]


def prose_lines(doc: Document) -> list[ProseLine]:
    """Every prose line of a document, raw and masked.

    Lines inside fenced/indented code, math blocks, HTML blocks, and a closed
    frontmatter block are dropped; on kept lines, inline code spans and
    inline math ``$…$`` spans are blanked with spaces (columns preserved).
    Both masks come from the token stream — markdown-it exposes no positions
    for inline children, so each span is located in its block's raw content
    and aligned to the raw document lines.
    """
    excluded: set[int] = set()
    for token in doc.tokens:
        if token.type in _NON_PROSE_BLOCKS and token.map:
            excluded.update(range(token.map[0], token.map[1]))
    if doc.frontmatter_range is not None:
        excluded.add(0)
        if doc.frontmatter_range[1] is not None:
            excluded.update(range(doc.frontmatter_range[1]))
    math_blanks = _inline_span_blanks(doc, _math_spans)
    code_blanks = _inline_span_blanks(doc, _code_spans)
    result: list[ProseLine] = []
    for index, line in enumerate(doc.lines):
        if index in excluded:
            continue
        spans = [*math_blanks.get(index, []), *code_blanks.get(index, [])]
        masked = line
        for start, end in spans:
            masked = masked[:start] + " " * (end - start) + masked[end:]
        result.append(ProseLine(index=index, text=line, masked=masked, spans=spans))
    return result


def prose_line_spans(doc: Document) -> list[tuple[int, str]]:
    """Yield (line_index, masked_text) for every prose line of a document."""
    return [(line.index, line.masked) for line in prose_lines(doc)]


def _inline_span_blanks(
    doc: Document, spans_of: Callable[[Token], list[tuple[int, int]]]
) -> dict[int, list[tuple[int, int]]]:
    """Map 0-based line index to 0-based [start, end) columns of inline spans.

    Each span is located in its block's raw content and aligned to the raw
    document lines: an inline token's content line is found inside its raw
    line from a per-line cursor that advances with document order, so blocks
    whose raw line carries a prefix (a list marker, heading hashes, a
    blockquote bracket) blank the span and not the prefix, and table rows —
    whose cells are middle segments of one line, several inline tokens
    sharing it — locate cell after cell left to right. A content line the
    cursor cannot locate leaves the whole rest of that line unblanked —
    visible content, never corrupted text. Spans may cross line boundaries;
    each line blanks its own slice of the span.
    """
    blanks: dict[int, list[tuple[int, int]]] = {}
    cursors: dict[int, int] = {}
    for token in doc.tokens:
        if token.type != "inline" or not token.map:
            continue
        base = token.map[0]
        content_lines = token.content.split("\n")
        starts = _line_starts(content_lines)
        raw_lines = doc.lines[base : base + len(content_lines)]
        prefixes: list[int] = []
        for index, content_line in enumerate(content_lines):
            if index >= len(raw_lines):
                prefixes.append(-1)
                continue
            raw_line = raw_lines[index]
            prefix = raw_line.find(content_line, cursors.get(base + index, 0))
            prefixes.append(prefix)
            # A located token advances the cursor past itself; an unlocatable
            # one poisons the rest of the line (cursor beyond the end), so a
            # later token can never mask at a guessed position.
            cursors[base + index] = prefix + len(content_line) if prefix >= 0 else len(raw_line) + 1
        for start, end in spans_of(token):
            for index, content_line in enumerate(content_lines):
                prefix = prefixes[index]
                if prefix < 0:
                    continue
                low = max(start - starts[index], 0)
                high = min(end - starts[index], len(content_line))
                if high > low:
                    blanks.setdefault(base + index, []).append((prefix + low, prefix + high))
    return blanks


def _line_starts(lines: list[str]) -> list[int]:
    """0-based offset of each line's first character when newline-joined."""
    starts = [0]
    for line in lines[:-1]:
        starts.append(starts[-1] + len(line) + 1)
    return starts


def _math_spans(token: Token) -> list[tuple[int, int]]:
    """(start, end) offsets of the inline math spans, delimiters included."""
    return [(pos, pos + len(child.content) + 2) for pos, child in _located_math(token)]


#: Backtick run — the delimiter strings of a code span, of arbitrary length.
_BACKTICK_RUN_RE = re.compile(r"`+")


def _code_spans(token: Token) -> list[tuple[int, int]]:
    """(start, end) offsets of the code spans, delimiters included.

    markdown-it gives inline children no positions and normalizes code span
    content (newlines become spaces, one flanking space pair is stripped), so
    a token's content cannot be searched for directly. Instead the backtick
    runs of the block's raw content are paired exactly the way the parser
    does — an opening run closes at the first later run of equal length, and
    a run with no equal-length close is literal text — and the reconstructed
    spans are validated against the token's ``code_inline`` children (same
    count, same normalized contents). A block whose spans do not check out
    is left unblanked rather than masked at guessed positions.
    """
    content = token.content
    runs = [(match.start(), match.end()) for match in _BACKTICK_RUN_RE.finditer(content)]
    spans: list[tuple[int, int]] = []
    inners: list[str] = []
    opening = 0
    while opening < len(runs):
        length = runs[opening][1] - runs[opening][0]
        closing = opening + 1
        while closing < len(runs) and runs[closing][1] - runs[closing][0] != length:
            closing += 1
        if closing < len(runs):
            spans.append((runs[opening][0], runs[closing][1]))
            inners.append(content[runs[opening][1] : runs[closing][0]])
            opening = closing + 1
        else:
            opening += 1
    children = [child for child in token.children or [] if child.type == "code_inline"]
    if len(children) != len(spans) or any(
        _normalize_code_span(inner) != child.content
        for inner, child in zip(inners, children, strict=True)
    ):
        return []
    return spans


def _normalize_code_span(raw: str) -> str:
    """Apply the parser's code-span content normalization to a raw slice.

    Newlines become spaces; a string that both starts and ends with a space
    without consisting entirely of spaces loses one space on each side —
    the CommonMark content rules markdown-it applies when it builds the
    ``code_inline`` token, re-applied here to validate reconstructed spans.
    """
    flattened = raw.replace("\n", " ")
    if len(flattened) >= 2 and flattened[0] == " " and flattened[-1] == " " and flattened.strip():
        return flattened[1:-1]
    return flattened


def latex_delimiter_positions(doc: Document) -> list[tuple[int, int, str]]:
    """Locate real ``\\(``/`\\)``/``\\[``/`\\]`` delimiters on prose lines.

    A delimiter is real when its backslash run has odd length; ``\\\\(`` is
    a literal backslash before a plain bracket. The column is the 0-based
    index of the backslash that starts the delimiter. Positions come from
    the masked lines, so delimiters inside code spans and inline math are
    not seen.
    """
    positions: list[tuple[int, int, str]] = []
    for line_idx, text in prose_line_spans(doc):
        for match in _LATEX_DELIM_RE.finditer(text):
            backslashes, char = match.groups()
            if len(backslashes) % 2 == 1:
                positions.append((line_idx, match.start(), char))
    return positions


def iter_links(doc: Document) -> Iterator[tuple[str, int]]:
    """Yield (href, line) for every link and image target in the document."""
    for token in doc.tokens:
        if token.type != "inline":
            continue
        line = token.map[0] + 1 if token.map else 1
        for child in token.children or []:
            if child.type == "link_open":
                href = child.attrGet("href")
            elif child.type == "image":
                href = child.attrGet("src")
            else:
                continue
            if href:
                yield href, line


@dataclass(frozen=True)
class InlineMath:
    """One inline math token located in its parent block's raw content."""

    child: Token  # the math_inline token
    inline: Token  # the parent inline token
    offset: int  # 0-based offset of the opening $ within inline.content
    line: int  # 1-based document line of the opening $
    col: int  # 1-based column of the opening $


def _located_math(token: Token) -> Iterator[tuple[int, Token]]:
    """Yield (offset, child) for each inline math span located in token.content.

    Offsets come from a cursor-based search (markdown-it gives inline
    children no positions); a token whose content defeats naive location
    (escaped ``\\$`` inside) is dropped rather than placed at a wrong offset.
    """
    cursor = 0
    for child in token.children or []:
        if child.type != "math_inline":
            continue
        delimited = f"${child.content}$"
        pos = token.content.find(delimited, cursor)
        if pos < 0:
            continue
        cursor = pos + len(delimited)
        yield pos, child


def iter_inline_math(doc: Document) -> list[InlineMath]:
    """Locate every inline math token with its source position.

    Positions come from ``_located_math`` over each inline block's raw
    content; a token that defeats naive location is dropped rather than
    placed at a wrong position.
    """
    result: list[InlineMath] = []
    for token in doc.tokens:
        if token.type != "inline":
            continue
        for pos, child in _located_math(token):
            line, col = doc.line_of_offset(token, pos)
            result.append(InlineMath(child=child, inline=token, offset=pos, line=line, col=col))
    return result
