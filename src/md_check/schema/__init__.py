"""The configuration table: every key ``.md-check.toml`` accepts, its default, its allowed values, and its notes.

This module is data only. It imports nothing from md-check, and nothing here
parses: :mod:`md_check.config` reads a config file through it — a key that is
present is validated by the parser its ``kind`` names and used, a key that is
absent takes the ``default`` the table states, and a key the table does not
list is a configuration error — and ``docs/config.md`` carries the key entries
rendered from it (:func:`render_keys`, :mod:`md_check.schema.__main__`), so the
documented default and allowed values are the ones the code applies.

``[global.markdownlint]`` is not in the table: its keys are markdownlint's own
(rule names, aliases, tags, ``default``, ``extends``), and the library is their
judge.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
import re
from typing import Any

__all__ = [
    "ANY",
    "GIT",
    "RULE_PATTERN_VALUES",
    "SECTIONS",
    "Key",
    "P",
    "Section",
    "Value",
    "default",
    "render_block",
    "render_keys",
    "sync_keys",
    "toml_literal",
]

#: The any-value of the storage conventions ``encoding`` and ``line_ending``:
#: every encoding, every line ending is accepted and the two rules report
#: nothing. It is the default of both — an absent key is this value.
ANY = "*"

#: The ``line_ending`` spelling that takes the convention from the
#: repository's git configuration.
GIT = "git"


@dataclass(frozen=True)
class Value:
    """One allowed spelling of a key's value and what it means.

    A literal spelling (``True``, ``"lf"``, ``""``) is a value the key takes
    as written — an enum key's parser admits exactly its literal spellings,
    and the document renders it in TOML. A placeholder (``<integer>``,
    ``<layer>.<name>``, ``{ words = […] }``) names a family of spellings or a
    shape and documents alone; :func:`P` builds one.
    """

    spelling: str | bool | int
    meaning: str
    placeholder: bool = False


def P(spelling: str, meaning: str) -> Value:
    """A placeholder :class:`Value` — a family of spellings, not one value."""
    return Value(spelling, meaning, placeholder=True)


@dataclass(frozen=True)
class Key:
    """One configuration key.

    ``kind`` names the parser that validates a present value (the ``PARSERS``
    table of :mod:`md_check.config`); ``default`` is what an absent key means,
    in the dataclass the section reads into as in the document; ``allowed``
    lists what the key accepts, each spelling with its meaning; ``notes``
    carries what is true of the key beyond its values; ``minimum`` bounds an
    integer.
    """

    name: str
    kind: str
    default: Any
    allowed: tuple[Value, ...]
    notes: tuple[str, ...] = ()
    minimum: int | None = None


@dataclass(frozen=True)
class Section:
    """One table of the configuration file.

    ``path`` is the TOML path under ``[global]`` spelling (``render``,
    ``reference.url``); the ``[global.]`` prefix and a ``[per-file."<glob>".]``
    prefix both address it. A section with ``per_file`` false exists only at
    the top level of the file.
    """

    path: str
    title: str
    keys: tuple[Key, ...]
    per_file: bool = True


#: What a rule-pattern list accepts — ``select``, ``ignore``, ``would_format``,
#: and ``not_format`` share the grammar.
RULE_PATTERN_VALUES: tuple[Value, ...] = (
    Value("all", "every rule; it stands alone in a list"),
    P(
        "<layer>",
        "every rule of one layer, named with or without the trailing dot: "
        "`render`, `reference`, `markdownlint`, `content`",
    ),
    P("<layer>.<name>", "one rule by its id, for example `content.forbidden-word`"),
    P("MD###", "a bare markdownlint rule name: `MD013` is `markdownlint.MD013`"),
)

SECTIONS: dict[str, Section] = {
    section.path: section
    for section in (
        Section(
            "runtime",
            "npm tool cache",
            per_file=False,
            keys=(
                Key(
                    "auto_download",
                    "bool",
                    True,
                    (
                        Value(
                            True,
                            "missing npm packages (markdownlint, KaTeX, Mermaid) install into the "
                            "user cache on first use",
                        ),
                        Value(
                            False,
                            "a missing package stops the run with exit code 2 and a fix hint — the "
                            "same as `--no-runtime-download`",
                        ),
                    ),
                    notes=("`mdc runtime ensure` pre-populates the cache before a run needs it.",),
                ),
                Key(
                    "npm_registry",
                    "str",
                    "",
                    (
                        Value("", "npm's default registry"),
                        P(
                            "<url>",
                            "a registry mirror, for example `https://registry.npmmirror.com`",
                        ),
                    ),
                ),
                Key(
                    "proxy",
                    "str",
                    "",
                    (
                        Value("", "no proxy"),
                        P("<url>", "an npm proxy, for example `http://127.0.0.1:10800`"),
                    ),
                ),
            ),
        ),
        Section(
            "format",
            "format flow",
            per_file=False,
            keys=(
                Key(
                    "would_format",
                    "rule-patterns",
                    [],
                    RULE_PATTERN_VALUES,
                    notes=(
                        "Re-enables fixes that are off by default: the markdownlint fixers that rewrite "
                        "content by design — MD010 (hard tabs become spaces), MD014 (`$` command prompts "
                        "are stripped), MD044 (proper names are re-spelled).",
                        "An entry whose fix is off anyway — `not_format` vetoes every markdownlint fix, "
                        "or the global check selection never reports the rule — prints one warning when "
                        "`mdc format` starts: the re-enable is dead weight.",
                    ),
                ),
                Key(
                    "not_format",
                    "rule-patterns",
                    [],
                    RULE_PATTERN_VALUES,
                    notes=(
                        "Vetoes the fix of each named rule; the check keeps reporting it.",
                        "`markdownlint` (or `all`) vetoes markdownlint's whole fix phase, `content` the "
                        "own formatters and the two storage conversions, an exact id one fixer.",
                    ),
                ),
                Key(
                    "max_rounds",
                    "int",
                    10,
                    (
                        P(
                            "<integer>",
                            "how often the two fixer families may alternate, at least 1",
                        ),
                    ),
                    notes=(
                        "markdownlint's fixers and md-check's own formatters alternate, each pass over "
                        "the documents the previous pass changed, until a pass changes nothing: a fix by "
                        "one family can uncover work for the other (MD009 strips the trailing spaces of "
                        "a hard break, and the two lines left are the wrapped paragraph "
                        "`content.paragraph-multiline` joins).",
                        "A document markdownlint leaves alone costs one pass, one that converges two. "
                        "The cap guards against two fixers that keep undoing each other: when it is "
                        "reached, each document still changing is named in a stderr warning that lists "
                        "the rules which changed it in the last round, and keeps its last text.",
                    ),
                    minimum=1,
                ),
            ),
        ),
        Section(
            "files",
            "document discovery",
            per_file=False,
            keys=(
                Key(
                    "exclude",
                    "non-empty-str-list",
                    [],
                    (
                        P(
                            "<fnmatch pattern>",
                            "drops a file when the pattern matches its slash-separated path relative "
                            "to its discovery root — `*` crosses directory boundaries — or any single "
                            "path component",
                        ),
                    ),
                    notes=(
                        "Hidden and build directories (`.git`, `.claude`, `node_modules`, "
                        "`__pycache__`, …) are never descended into; files passed explicitly on the "
                        "command line are exempt from every discovery filter.",
                    ),
                ),
            ),
        ),
        Section(
            "render",
            "render engines",
            keys=(
                Key(
                    "math_engine",
                    "bool",
                    True,
                    (
                        Value(
                            True,
                            "the KaTeX engine runs: `render.math-katex` compiles every formula",
                        ),
                        Value(
                            False,
                            "the engine stops; the render layer's built-in rules keep running",
                        ),
                    ),
                    notes=(
                        "An engine that is enabled but cannot be made available aborts the run with "
                        "exit code 2 — never a silent skip.",
                    ),
                ),
                Key(
                    "mermaid_engine",
                    "bool",
                    True,
                    (
                        Value(
                            True,
                            "the Mermaid engine runs: `render.mermaid-syntax` parses every "
                            "`mermaid` fence",
                        ),
                        Value(
                            False,
                            "the engine stops; the render layer's built-in rules keep running",
                        ),
                    ),
                    notes=(
                        "An engine that is enabled but cannot be made available aborts the run with "
                        "exit code 2 — never a silent skip.",
                    ),
                ),
                Key(
                    "latex_delimiters",
                    "enum",
                    "forbid",
                    (
                        Value(
                            "parse",
                            "the delimiters are math: shape-checked by `render.latex-delimiters`, "
                            "compiled by KaTeX",
                        ),
                        Value(
                            "ignore",
                            "the delimiters are plain text: no shape check, no compilation",
                        ),
                        Value(
                            "forbid",
                            "every real occurrence of `\\(`, `\\)`, `\\[`, `\\]` is an error; write "
                            "`$…$` or `$$…$$` instead",
                        ),
                    ),
                    notes=(
                        "Most Markdown readers do not render `\\(…\\)` as math, which is why the "
                        "default forbids the delimiters.",
                    ),
                ),
                Key(
                    "math_allow_space",
                    "bool",
                    False,
                    (
                        Value(
                            False,
                            "whitespace right after an opening `$` or right before a closing `$` "
                            "fails the pair — it renders as literal dollars",
                        ),
                        Value(True, "space-padded `$` pairs are math"),
                    ),
                ),
                Key(
                    "math_allow_digits",
                    "bool",
                    False,
                    (
                        Value(
                            False,
                            "a digit touching either delimiter fails the pair — currency like `5$` "
                            "and `$3` never starts math",
                        ),
                        Value(True, "digit-adjacent `$` pairs are math"),
                    ),
                ),
                Key(
                    "math_inline_double_dollar",
                    "enum",
                    "display",
                    (
                        Value(
                            "display",
                            "an inline `$$…$$` is one display-math formula: compiled by KaTeX in "
                            "display mode, masked whole, invisible to the `$$` delimiter count",
                        ),
                        Value(
                            "single",
                            "single dollars are paired instead, so `$$x$$` is a literal `$`, the "
                            "math `x`, and another literal `$`",
                        ),
                    ),
                    notes=(
                        "Under either mode a double pair that fails the grammar falls back to the "
                        "single-dollar attempt.",
                    ),
                ),
            ),
        ),
        Section(
            "reference",
            "URL checks",
            keys=(
                Key(
                    "url_check",
                    "bool",
                    True,
                    (
                        Value(True, "http(s) links are fetched: `reference.url-unreachable` runs"),
                        Value(
                            False, "no link is fetched; the built-in reference rules keep running"
                        ),
                    ),
                ),
                Key("url", "table", None, ()),
            ),
        ),
        Section(
            "reference.url",
            "URL checks",
            keys=(
                Key(
                    "timeout_ms",
                    "int",
                    10000,
                    (P("<integer>", "each request's bound, in milliseconds"),),
                ),
                Key(
                    "methods",
                    "methods",
                    ["head", "get"],
                    (
                        Value("head", "an HTTP HEAD request"),
                        Value("get", "an HTTP GET request"),
                    ),
                    notes=(
                        "The methods are tried in order; a HEAD answered 404, 405, or 501 falls "
                        "through to the next. The list is not empty.",
                    ),
                ),
            ),
        ),
        Section(
            "content",
            "project content rules",
            keys=(
                Key(
                    "forbidden_words",
                    "forbidden-words",
                    [],
                    (
                        P("<word>", "one literal word, banned everywhere, default finding text"),
                        P(
                            "{ words = […] }",
                            "a group of literal words, sharing the scope and the message below",
                        ),
                        P(
                            "{ re = […] }",
                            "a group of Python `re` sources — TOML literal strings recommended: "
                            "`['TODO-\\d+']`; validated at config load",
                        ),
                        P(
                            "{ languages = […] }",
                            "a group of language entries — `EN`, `!EN`, `(EN+ZH)`, `!(EN+ZH)`: the "
                            "characters a language's writing uses, banned, or with a leading `!` "
                            "everything outside the presets named; presets: EN, ZH",
                        ),
                    ),
                    notes=(
                        "A group table carries at least one of `words`, `re`, and `languages`; its "
                        "other keys are `title` — bans the group only inside the sections under "
                        "headings with that exact text, nested sections included — and `message` — "
                        "replaces the default finding text for the group's matches.",
                        "Words match case-sensitively and unanchored (`TODO` also matches `TODOS`); "
                        "a pattern opts out inline with `(?i)`. A language entry matches a run of "
                        "adjacent characters — one finding per run — and never bans a space or a "
                        "tab; a character that prints as blank is named by its code point "
                        "(`<U+00A0>`).",
                        "Scanned: prose lines and the visible HTML block lines. Excluded: fenced and "
                        "indented code, code spans, math (display and inline), a closed frontmatter "
                        "block, and opaque HTML blocks (script/style/textarea bodies, comments, "
                        "declarations, processing instructions, CDATA). The rule is "
                        "`content.forbidden-word`.",
                    ),
                ),
                Key(
                    "alt_min_length",
                    "int",
                    0,
                    (
                        P(
                            "<integer>",
                            "the fewest characters an image's alt text may hold, at least 0",
                        ),
                    ),
                    notes=(
                        "`0` disables the alt-length check (`content.image-alt-short`); markdownlint's "
                        "MD045 covers only an absent alt.",
                    ),
                    minimum=0,
                ),
                Key(
                    "cjk_latin_spacing",
                    "bool",
                    True,
                    (
                        Value(
                            True,
                            "CJK text meeting Latin letters or digits without exactly one space "
                            "between them is flagged (`content.cjk-latin-spacing`) and `mdc format` "
                            "applies the fixes",
                        ),
                        Value(False, "the spacing rule does not run"),
                    ),
                    notes=("Documents without CJK text are never touched.",),
                ),
                Key(
                    "directive_misplaced",
                    "bool",
                    True,
                    (
                        Value(
                            True,
                            "a rendered `md-check-disable-file` comment below the top of the "
                            "document body, where it suppresses nothing, is flagged "
                            "(`content.directive-misplaced`)",
                        ),
                        Value(False, "the misplaced-directive rule does not run"),
                    ),
                ),
                Key(
                    "paragraph_multiline",
                    "bool",
                    False,
                    (
                        Value(
                            True,
                            "a paragraph written over more than one source line is flagged "
                            "(`content.paragraph-multiline`) and `mdc format` puts it on one line, "
                            "a hard line break keeping its line",
                        ),
                        Value(False, "wrapped paragraphs are not flagged"),
                    ),
                    notes=("It contradicts markdownlint's MD013: turn MD013 off when this is on.",),
                ),
                Key("frontmatter", "table", None, ()),
                Key(
                    "required_titles",
                    "required-titles",
                    [],
                    (
                        P(
                            '{ title = "…", level = N, parent = "…" }',
                            "one heading every document must carry: `title` is the heading text, "
                            "`level` (optional) the exact heading level 1-6, `parent` (optional) the "
                            "text of a heading this one must nest under, transitively",
                        ),
                    ),
                    notes=(
                        "An array of tables: `[[global.content.required_titles]]`. A requirement is "
                        "met when any one heading with the text satisfies every constraint; the empty "
                        "list runs no check. The rule is `content.required-title`.",
                    ),
                ),
                Key(
                    "encoding",
                    "encoding",
                    ANY,
                    (
                        Value(
                            "*",
                            "any encoding; each file keeps the encoding it was read with and the "
                            "rule reports nothing",
                        ),
                        P(
                            "<codec>",
                            "the encoding every document is stored in, by Python codec name: "
                            "`utf-8`, `gbk`, `shift_jis`, `cp1252`, … — the plain name is the "
                            "mark-less spelling",
                        ),
                        P(
                            "<codec>-bom",
                            "the marked form of a UTF codec: `utf-8-bom`, `utf-16-le-bom`, "
                            "`utf-32-be-bom` — a convention of its own next to the plain name",
                        ),
                    ),
                    notes=(
                        "A document conforms when md-check can read it as that encoding — its bytes "
                        "decode in the codec without error, carrying the mark the spelling names — "
                        "judged byte-exactly: the file's bytes are that mark plus its text "
                        "re-encoded in the codec. A pure-ASCII file conforms to every ASCII-superset "
                        "encoding.",
                        "Anything else is flagged under `content.encoding-mismatch` and `mdc format` "
                        "writes it the declared way — a file `read_encodings` read in another codec "
                        "is transcoded — unless `not_format` vetoes the fix.",
                        "Codecs carrying the mark inside themselves (`utf-8-sig`, `utf-16`, "
                        "`utf-32`) are rejected: name the byte order and the mark. Aliases are "
                        "normalized (`GBK` is `gbk`).",
                    ),
                ),
                Key(
                    "line_ending",
                    "line-ending",
                    ANY,
                    (
                        Value(
                            "*",
                            "any line ending; each file keeps its own and the rule reports nothing",
                        ),
                        Value("lf", "every line ends with `\\n`"),
                        Value("crlf", "every line ends with `\\r\\n`"),
                        Value("cr", "every line ends with `\\r`"),
                        Value(
                            GIT,
                            "the line ending git gives the file in the working tree: the file's `eol` "
                            "attribute, else its `text` attribute with `core.eol`, else "
                            "`core.autocrlf` — where git converts nothing, any line ending is "
                            'accepted, as under `"*"`',
                        ),
                    ),
                    notes=(
                        "A document whose lines end in anything else, a mixed file included, is "
                        "flagged under `content.line-ending-mismatch`, and `mdc format` writes every "
                        "line of it this way unless `not_format` vetoes the fix. A document with no "
                        "line break at all has none to judge.",
                    ),
                ),
                Key(
                    "read_encodings",
                    "read-encodings",
                    ["utf-8"],
                    (
                        P(
                            '["<codec>", …]',
                            "the codecs a file without a byte-order mark is tried with, in order; "
                            "the first strict decode that yields no NUL character reads it",
                        ),
                    ),
                    notes=(
                        "The byte-order mark comes first under every configuration and is not part of "
                        "this list: a file opening with one is read under its mark's codec alone "
                        "(`EF BB BF` UTF-8, `FF FE` UTF-16 LE, `FE FF` UTF-16 BE, `FF FE 00 00` "
                        "UTF-32 LE, `00 00 FE FF` UTF-32 BE). The default list is exactly the "
                        'configuration `read_encodings = ["utf-8"]`: a mark-less file is strict '
                        "UTF-8 unless the list says otherwise.",
                        "A file no listed codec reads is undecodable — one warning on stderr as it "
                        "is read, never rewritten; under a declared `encoding` it is flagged too.",
                        "A legacy encoding carries no mark, so md-check cannot recognize it: declare "
                        'it — `["utf-8", "gbk"]` reads a GBK tree, `["utf-8", "utf-16-le"]` '
                        "mark-less UTF-16, which the default list deliberately does not guess. The "
                        "list is a declaration, not a detector: order decides where codecs overlap "
                        "(`latin-1` never fails, so it belongs last).",
                        "The list is not empty; entries are text-encoding names. `utf-8-sig`, "
                        "`utf-16`, `utf-32`, and `-bom` spellings are rejected here — the mark is "
                        "recognized before the list is consulted.",
                    ),
                ),
            ),
        ),
        Section(
            "content.frontmatter",
            "project content rules",
            keys=(
                Key(
                    "format",
                    "enum",
                    "yaml",
                    (
                        Value("yaml", "blocks open and close with `---`"),
                        Value("toml", "blocks open and close with `+++`"),
                        Value("json", "blocks open and close with `---` around a JSON body"),
                    ),
                    notes=(
                        "A block in another dialect is flagged under `content.frontmatter-dialect` "
                        "and `mdc format` rewrites it in the declared one; a block already valid in "
                        "it is never rewritten.",
                    ),
                ),
                Key(
                    "required",
                    "str-list",
                    [],
                    (P('["<key>", …]', "keys a frontmatter block must carry"),),
                    notes=("Checked only when the document has frontmatter.",),
                ),
            ),
        ),
        Section(
            "lint",
            "rule handling",
            keys=(
                Key(
                    "select",
                    "rule-patterns",
                    ["all"],
                    RULE_PATTERN_VALUES,
                    notes=(
                        "A rule runs only when a select pattern admits it.",
                        "When the selection cannot admit any markdownlint rule, markdownlint is not "
                        'run at all: `ignore = ["markdownlint"]` or `select = ["content"]` never '
                        "starts it.",
                    ),
                ),
                Key(
                    "ignore",
                    "rule-patterns",
                    [],
                    RULE_PATTERN_VALUES,
                    notes=(
                        "A rule the selection admits and an ignore pattern matches does not run. "
                        "Disabling a rule is `ignore`, never a severity value.",
                    ),
                ),
                Key(
                    "severity",
                    "severity",
                    {},
                    (
                        P(
                            '"<rule id>" = "error"',
                            "the rule's findings fail the run: any error finding makes the exit code 1",
                        ),
                        P(
                            '"<rule id>" = "warn"',
                            "the rule's findings are worth a look; the run still exits 0",
                        ),
                        P('"<rule id>" = "info"', "the rule's findings are informational"),
                    ),
                    notes=(
                        "A table: each key is a rule id, md-check's own or markdownlint's; there is "
                        "no `off` value.",
                        "markdownlint findings default to `warn` — a convention violation is not a "
                        "delivery defect until the project says so; md-check's own rules start at "
                        "the severity [rules.md](rules.md) states for each.",
                    ),
                ),
            ),
        ),
    )
}


def default(section: str, key: str) -> object:
    """The default the table gives ``key`` of ``section`` — a fresh copy."""
    return _copy(_key(section, key).default)


def render_keys(section: str) -> str:
    """The document entries of ``section``'s keys, one list item per key.

    A key is a bullet carrying its name — a sub-table's keys under their
    dotted name; nested under it are its default, its allowed values — one
    bullet per spelling, with its meaning — and its notes.
    """
    lines: list[str] = []
    for path, key in _flatten(section):
        lines.append(f"- **`{path}`**")
        lines.append(f"  - default: `{toml_literal(key.default)}`")
        lines.append("  - allowed values")
        lines.extend(f"    - `{_shown(value)}` — {value.meaning}" for value in key.allowed)
        lines.extend(f"  - {note}" for note in key.notes)
    return "\n".join(lines) + "\n"


def _shown(value: Value) -> str:
    """How a spelling reads in the document: a placeholder as written, a
    literal in its TOML spelling."""
    return value.spelling if value.placeholder else toml_literal(value.spelling)


def _flatten(section: str, prefix: str = "") -> Iterator[tuple[str, Key]]:
    """The value-carrying keys of ``section``, a sub-table's under dotted names."""
    for key in SECTIONS[section].keys:
        path = prefix + key.name
        if key.kind == "table":
            yield from _flatten(f"{section}.{key.name}", f"{path}.")
        else:
            yield path, key


def toml_literal(value: object) -> str:
    """``value`` as the TOML spelling a config file carries."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(value, list):
        return "[" + ", ".join(toml_literal(item) for item in value) + "]"
    if isinstance(value, dict):
        return (
            "{ "
            + ", ".join(f"{toml_literal(k)} = {toml_literal(v)}" for k, v in value.items())
            + " }"
        )
    raise TypeError(f"no TOML spelling for {value!r}")


def _key(section: str, key: str) -> Key:
    for entry in SECTIONS[section].keys:
        if entry.name == key:
            return entry
    raise KeyError(f"{section} has no key {key}")


#: The comment that opens a generated key-entry block of a document, with a
#: section's path in place of ``{}``; :data:`KEYS_END` closes it.
KEYS_BEGIN = "<!-- md-check:keys {} -->"
KEYS_END = "<!-- /md-check:keys -->"

_KEYS_BLOCK = re.compile(
    re.escape("<!-- md-check:keys ")
    + r"([\w.]+)"
    + re.escape(" -->")
    + r"\n(.*?)\n"
    + re.escape(KEYS_END),
    re.DOTALL,
)


def render_block(section: str) -> str:
    """A document's generated block for ``section``: its key entries between
    the two marker comments."""
    return f"{KEYS_BEGIN.format(section)}\n\n{render_keys(section)}\n{KEYS_END}"


def sync_keys(text: str) -> str:
    """``text`` with every generated key-entry block rewritten from the
    table. A block names its section in the opening marker."""
    return _KEYS_BLOCK.sub(lambda match: render_block(match.group(1)), text)


def _copy(value: object) -> object:
    if isinstance(value, list):
        return [_copy(item) for item in value]
    if isinstance(value, dict):
        return {name: _copy(item) for name, item in value.items()}
    return value
