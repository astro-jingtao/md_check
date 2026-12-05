"""Configuration: .md-check.toml schema, discovery, and validation.

Precedence: CLI flags > project config file > defaults. Parsing happens only
here; providers and runtime receive explicit values.

The schema has four top-level sections: ``[runtime]`` (npm tool cache
behavior), ``[format]`` (format-flow settings), ``[global]`` (check
settings for every document: one sub-table per rule family — ``render``,
``reference``, ``content``, ``markdownlint`` — plus ``files``, which
selects the documents, and ``lint``, the rule handling every family's
findings pass through), and ``[per-file."<glob>"]`` (the same check
settings scoped to the files a glob selects — everything ``[global]``
carries except ``files``, which selects the documents themselves and
cannot be scoped).
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from fnmatch import fnmatch
import math
from pathlib import Path
import re
import tomllib
from typing import TypeVar

from md_check.document import DEFAULT_READ_ENCODINGS, LINE_ENDING_STYLES, DollarMath, encoding_name
from md_check.finding import LAYER_NAMES, SEVERITY_VALUES, Finding, relevel, rule_admitted

#: File name searched for while walking up from the working directory.
CONFIG_FILENAME = ".md-check.toml"

#: Sub-tables of ``[global]``: the rule handling (``lint``), one sub-table
#: per rule family, and ``files``, which selects the documents.
GLOBAL_SECTION_NAMES = frozenset(
    {"files", "render", "reference", "content", "lint", "markdownlint"}
)

#: The any-value of the storage conventions ``[global.content] encoding``
#: and ``line_ending``: every encoding, every line ending is accepted, no
#: convention is checked, and each file keeps the storage it was read
#: with. It is the default — an absent key is this value.
ANY_VALUE = "*"

#: Values of ``[global.render] latex_delimiters``: ``parse`` treats
#: ``\\(…\\)`` / ``\\[…\\]`` as math (shape-checked, KaTeX-compiled),
#: ``ignore`` treats them as plain text, ``forbid`` flags every occurrence.
LATEX_DELIMITER_MODES = frozenset({"parse", "ignore", "forbid"})

#: Values of ``[global.render] math_inline_double_dollar``: how an inline
#: ``$$…$$`` decodes. ``display`` (the default) takes the whole span as one
#: display-math formula; ``single`` (the legacy strict grammar) pairs single
#: dollars — ``$$x$$`` is a literal ``$``, the math ``x``, and another
#: literal ``$``.
MATH_DOUBLE_DOLLAR_MODES = frozenset({"single", "display"})

#: Values of ``[global.content.frontmatter] format``: the dialect a
#: project's frontmatter blocks are written in. ``yaml`` and ``json`` open
#: with ``---``, ``toml`` opens with ``+++``.
FRONTMATTER_DIALECTS = frozenset({"yaml", "toml", "json"})

#: Check areas a ``[per-file."<glob>"]`` section may carry — ``[global]``
#: minus ``files``.
PER_FILE_SECTION_NAMES = frozenset({"render", "reference", "content", "lint", "markdownlint"})

#: Keys of ``[runtime]``.
RUNTIME_KEYS = frozenset({"auto_download", "npm_registry", "proxy"})

#: Keys of ``[format]``.
FORMAT_KEYS = frozenset({"would_format", "not_format", "max_rounds"})

#: Keys of a markdownlint table that load code or files for the whole run
#: instead of configuring a rule: md-check resolves their paths against the
#: .md-check.toml directory and hands them to the library as its own
#: options, so they exist only under ``[global.markdownlint]``.
MARKDOWNLINT_LOADING_KEYS = frozenset({"customRules", "modulePaths"})

#: Keys rejected everywhere a markdownlint table is written, each with the
#: reason md-check rejects it: md-check owns which files get linted
#: (``[global.files]``), keeps fixing under its own ``format`` command,
#: keeps per-file rule patches in one place (``[per-file]``), runs inline
#: suppression through its own ``md-check-`` directives, never needs a
#: front-matter pattern — markdownlint's built-in default strips the
#: ``---``/``+++``/``{`` block shapes md-check itself detects, driven by
#: ``[global.content.frontmatter] format`` — and nests no ``config`` key.
_MARKDOWNLINT_RESERVED_REASONS = {
    "fix": "fixing belongs to mdc format, shaped by [format] not_format and would_format",
    "globs": "file selection belongs to md-check's [global.files] section",
    "ignores": "file selection belongs to md-check's [global.files] section",
    "frontMatter": "front matter is not pattern-matched — markdownlint's built-in "
    "default covers the ---/+++/{ block shapes md-check detects via "
    "[global.content.frontmatter] format",
    "overrides": 'per-glob rule settings belong in [per-file."<glob>".markdownlint]',
    "noInlineConfig": "md-check always sets it — inline suppression is the "
    "md-check- directive family, and markdownlint's own comments are inert",
    "config": "rule settings sit directly in the markdownlint table, not under a config key",
}

#: Options of the retired markdownlint-cli2 wrapper and of markdownlint's
#: retired markdown-it parser. No rule carries one of these names, and
#: markdownlint ignores a configuration key that names no rule — so without
#: this list a leftover would vanish silently.
_MARKDOWNLINT_RETIRED_KEYS = frozenset(
    {"outputFormatters", "noBanner", "noProgress", "showFound", "gitignore", "markdownItPlugins"}
)

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class ConfigError(Exception):
    """Raised when a configuration file is invalid; the CLI exits 2 with it."""


@dataclass
class RenderConfig:
    """Render-layer engine selection.

    ``math_engine`` and ``mermaid_engine`` enable (``true``) or disable
    (``false``) the external engines; the layer's built-in rules always run.
    ``latex_delimiters`` picks how ``\\(``/``\\[`` delimiters are treated
    (see :data:`LATEX_DELIMITER_MODES`). The three ``math_*`` keys shape
    the inline ``$`` pairing grammar (strict by default: whitespace
    against a delimiter or a digit touching one fails the pair;
    ``math_inline_double_dollar`` picks how an inline ``$$…$$`` decodes).
    """

    math_engine: bool = True
    mermaid_engine: bool = True
    latex_delimiters: str = "forbid"
    math_allow_space: bool = False
    math_allow_digits: bool = False
    math_inline_double_dollar: str = "display"

    def dollar_math(self) -> DollarMath:
        """The inline ``$`` pairing grammar these settings spell."""
        return DollarMath(
            allow_space=self.math_allow_space,
            allow_digits=self.math_allow_digits,
            double_display=self.math_inline_double_dollar == "display",
        )


@dataclass
class RenderOverrides:
    """Per-file render settings; every field left None keeps the global value.

    ``[per-file."<glob>".render]`` produces one of these.
    """

    math_engine: bool | None = None
    mermaid_engine: bool | None = None
    latex_delimiters: str | None = None
    math_allow_space: bool | None = None
    math_allow_digits: bool | None = None
    math_inline_double_dollar: str | None = None

    def merged(self, later: RenderOverrides) -> RenderOverrides:
        """Overlay another section's table onto this one."""
        return RenderOverrides(
            math_engine=_last_set(self.math_engine, later.math_engine),
            mermaid_engine=_last_set(self.mermaid_engine, later.mermaid_engine),
            latex_delimiters=_last_set(self.latex_delimiters, later.latex_delimiters),
            math_allow_space=_last_set(self.math_allow_space, later.math_allow_space),
            math_allow_digits=_last_set(self.math_allow_digits, later.math_allow_digits),
            math_inline_double_dollar=_last_set(
                self.math_inline_double_dollar, later.math_inline_double_dollar
            ),
        )


@dataclass
class UrlConfig:
    """URL checker backend parameters."""

    timeout_ms: int = 10000
    methods: list[str] = field(default_factory=lambda: ["head", "get"])


@dataclass
class UrlOverrides:
    """Per-file URL-checker parameters; None keeps the global value."""

    timeout_ms: int | None = None
    methods: list[str] | None = None


@dataclass
class ReferenceConfig:
    """Reference-layer settings."""

    url_check: bool = True
    url: UrlConfig = field(default_factory=UrlConfig)


@dataclass
class ReferenceOverrides:
    """Per-file reference settings; None keeps the global value."""

    url_check: bool | None = None
    url: UrlOverrides = field(default_factory=UrlOverrides)

    def merged(self, later: ReferenceOverrides) -> ReferenceOverrides:
        """Overlay another section's table onto this one."""
        earlier_url, later_url = self.url, later.url
        return ReferenceOverrides(
            url_check=_last_set(self.url_check, later.url_check),
            url=UrlOverrides(
                timeout_ms=_last_set(earlier_url.timeout_ms, later_url.timeout_ms),
                methods=_last_set(earlier_url.methods, later_url.methods),
            ),
        )


@dataclass
class FilesConfig:
    """Document discovery filters."""

    exclude: list[str] = field(default_factory=list)


@dataclass
class RuntimeConfig:
    """npm-package runtime behavior."""

    auto_download: bool = True
    npm_registry: str = ""  # e.g. https://registry.npmmirror.com
    proxy: str = ""  # e.g. http://127.0.0.1:10800


@dataclass
class FormatConfig:
    """Format-flow settings (``[format]``).

    Format is the write side of check — what it fixes is a subset of what
    check reports, never more. Every rule the effective check selection
    filters out (``select``/``ignore``) is unfixed, whatever
    this section says. On top of that, two rule-pattern lists shape the fix
    set: ``not_format`` vetoes fixing (the check keeps reporting) —
    ``lint`` or ``all`` vetoes every markdownlint fixer, an exact id one of
    them — and ``would_format`` re-enables rules whose fixes are off by
    default — the content-touching markdownlint fixers MD010 (tabs inside
    code blocks become spaces), MD014 (``$`` command prompts stripped),
    and MD044 (proper names rewritten). Everything else md-check can fix —
    both own formatters and markdownlint's rendering-preserving fixers — is
    fixed by default. ``max_rounds`` bounds how often markdownlint's fixers
    and the own formatters alternate over a document: a fix by one family
    can uncover work for the other, and each pass runs only over the
    documents the previous pass changed, until a pass changes nothing.
    """

    would_format: list[str] = field(default_factory=list)
    not_format: list[str] = field(default_factory=list)
    max_rounds: int = 10


@dataclass
class FrontmatterConfig:
    """Frontmatter content rules.

        ``format`` is the dialect a project's frontmatter blocks are written
        in (``yaml`` | ``toml`` | ``json``; see :data:`FRONTMATTER_DIALECTS`).
        A block written in another dialect — TOML bodies under ``---``, a
    //! ``+++`` block in a YAML project — is detected and flagged; ``md-check
        format`` rewrites it in the project's dialect.
    """

    format: str = "yaml"
    required: list[str] = field(default_factory=list)


@dataclass
class RequiredTitle:
    """One heading text every document must carry, with optional shape rules.

    ``level`` pins the heading level (1-6); ``parent`` requires the heading
    to be nested somewhere under a heading with that text.
    """

    title: str
    level: int | None = None
    parent: str | None = None


@dataclass(frozen=True)
class ForbiddenWordGroup:
    """One ``forbidden_words`` entry: words and patterns sharing a scope
    and a message.

    ``title`` bans the group only inside the sections under a heading with
    that text (nested deeper sections included, every heading sharing the
    text; None bans everywhere); ``message`` replaces the default finding
    text for every match in the group (None keeps ``forbidden word
    '<word>'`` for words and ``forbidden pattern '<re>' matched '<text>'``
    for patterns). At least one of ``words``/``patterns`` is non-empty;
    patterns are Python ``re`` sources, validated (compiled) at load.
    """

    words: tuple[str, ...]
    patterns: tuple[str, ...] = ()
    title: str | None = None
    message: str | None = None


@dataclass
class ContentConfig:
    """Content rules markdownlint does not cover.

    ``encoding`` and ``line_ending`` are the project's storage conventions:
    the encoding every document is stored in (any Python text encoding,
    ``utf-16-le-bom`` naming the marked form) and the line ending every
    document is written with, or :data:`ANY_VALUE` (the default) — any
    storage is accepted and the two rules report nothing. The keys are
    the check's: whether ``mdc format`` converts a file the rule reports
    is ``[format]``'s decision (``not_format``), on by default.
    ``read_encodings`` names the codecs a file without a byte-order mark
    is tried with, in order — how md-check reads, independent of what it
    expects (``encoding``) — so a legacy directory can be read (``["utf-8",
    "gbk"]``) and, under a convention, converted.
    """

    forbidden_words: list[ForbiddenWordGroup] = field(default_factory=list)
    alt_min_length: int = 0  # 0 disables the alt-length check
    cjk_latin_spacing: bool = True
    directive_misplaced: bool = True
    paragraph_multiline: bool = False
    frontmatter: FrontmatterConfig = field(default_factory=FrontmatterConfig)
    required_titles: list[RequiredTitle] = field(default_factory=list)
    encoding: str = ANY_VALUE
    line_ending: str = ANY_VALUE
    read_encodings: list[str] = field(default_factory=lambda: list(DEFAULT_READ_ENCODINGS))


@dataclass
class ContentOverrides:
    """Per-file content settings; every field left None keeps the global value.

    ``[per-file."<glob>".content]`` produces one of these.
    """

    forbidden_words: list[ForbiddenWordGroup] | None = None
    alt_min_length: int | None = None
    cjk_latin_spacing: bool | None = None
    directive_misplaced: bool | None = None
    paragraph_multiline: bool | None = None
    frontmatter_format: str | None = None
    frontmatter_required: list[str] | None = None
    required_titles: list[RequiredTitle] | None = None
    encoding: str | None = None
    line_ending: str | None = None
    read_encodings: list[str] | None = None

    def merged(self, later: ContentOverrides) -> ContentOverrides:
        """Overlay another section's table onto this one."""
        return ContentOverrides(
            forbidden_words=_last_set(self.forbidden_words, later.forbidden_words),
            alt_min_length=_last_set(self.alt_min_length, later.alt_min_length),
            cjk_latin_spacing=_last_set(self.cjk_latin_spacing, later.cjk_latin_spacing),
            directive_misplaced=_last_set(self.directive_misplaced, later.directive_misplaced),
            paragraph_multiline=_last_set(self.paragraph_multiline, later.paragraph_multiline),
            frontmatter_format=_last_set(self.frontmatter_format, later.frontmatter_format),
            frontmatter_required=_last_set(self.frontmatter_required, later.frontmatter_required),
            required_titles=_last_set(self.required_titles, later.required_titles),
            encoding=_last_set(self.encoding, later.encoding),
            line_ending=_last_set(self.line_ending, later.line_ending),
            read_encodings=_last_set(self.read_encodings, later.read_encodings),
        )


@dataclass
class MarkdownlintConfig:
    """The markdownlint rule set's settings (``[global.markdownlint]``).

    The table is markdownlint's own configuration written as TOML. Rule ids
    with their options, ``default``, and ``extends`` sit at its top level
    and make up ``config`` — what the library reads as its rule
    configuration. Two keys load code for the whole run and configure no
    rule: ``custom_rules`` (custom rule modules) and ``module_paths``
    (directories module references resolve from); their relative paths
    resolve against the directory of the .md-check.toml they came from —
    also the anchor module references resolve from at lint time. This table
    is the rule set's one configuration source: ``.markdownlint*`` files are
    not read, only warned about when discovered. Keys steering file
    discovery, fixing, per-file patching, or inline comments are reserved
    and rejected at load time (``noInlineConfig`` among them — md-check
    always runs markdownlint's inline comments off and governs suppression
    itself, through ``md-check-`` directives), and values must be
    JSON-representable.
    """

    config: dict = field(default_factory=dict)
    custom_rules: list = field(default_factory=list)
    module_paths: list = field(default_factory=list)


@dataclass
class LintConfig:
    """Rule handling for every rule, md-check's own and markdownlint's
    (``[global.lint]``).

    Lint is md-check's whole check, so the section holds no switch for one
    rule family: markdownlint is turned off like any family, by ignoring
    its layer (``ignore = ["lint"]``). The model is ruff-shaped: ``select``
    and ``ignore`` are rule-pattern lists (exact ids, bare markdownlint
    names, layer prefixes); ``select`` admits (default every rule),
    ``ignore`` vetoes. ``severity`` re-levels a rule to error, warn, or
    info — disabling a rule is ``ignore``, never a severity.
    """

    select: list[str] = field(default_factory=lambda: ["all"])
    ignore: list[str] = field(default_factory=list)
    severity: dict[str, str] = field(default_factory=dict)


@dataclass
class LintOverrides:
    """Per-file rule handling.

    ``select`` and each ``severity`` rule id set here replace the global
    value for the matching files; ``ignore`` patterns add to the global
    list.
    """

    select: list[str] | None = None
    ignore: list[str] = field(default_factory=list)
    severity: dict[str, str] = field(default_factory=dict)

    def merged(self, later: LintOverrides) -> LintOverrides:
        """Overlay another section's table onto this one."""
        severity = dict(self.severity)
        severity.update(later.severity)
        return LintOverrides(
            select=_last_set(self.select, later.select),
            ignore=[*self.ignore, *later.ignore],
            severity=severity,
        )


@dataclass
class MarkdownlintOverrides:
    """Per-file markdownlint rule settings — ``[per-file."<glob>".markdownlint]``.

    The table holds the rule configuration these files replace: the keys
    ``[global.markdownlint]`` configures rules with, minus the two that
    load code for the whole run.
    """

    config: dict = field(default_factory=dict)

    def merged(self, later: MarkdownlintOverrides) -> MarkdownlintOverrides:
        """Overlay another section's table onto this one."""
        return MarkdownlintOverrides(config={**self.config, **later.config})


@dataclass
class PerFileRules:
    """One ``[per-file."<glob>"]`` section's settings tables.

    Each area a section carries is parsed with the same validator as its
    ``[global.<area>]`` counterpart. Sections apply cumulatively: every
    section whose glob matches a file contributes, and a later section's
    set field replaces an earlier one's (``ignore`` patterns and
    ``markdownlint`` rule settings accumulate).
    """

    render: RenderOverrides | None = None
    reference: ReferenceOverrides | None = None
    content: ContentOverrides | None = None
    lint: LintOverrides | None = None
    markdownlint: MarkdownlintOverrides | None = None

    def merged(self, later: PerFileRules) -> PerFileRules:
        """Overlay another section's tables onto this one."""
        return PerFileRules(
            render=_merge_optional(self.render, later.render, RenderOverrides.merged),
            reference=_merge_optional(self.reference, later.reference, ReferenceOverrides.merged),
            content=_merge_optional(self.content, later.content, ContentOverrides.merged),
            lint=_merge_optional(self.lint, later.lint, LintOverrides.merged),
            markdownlint=_merge_optional(
                self.markdownlint, later.markdownlint, MarkdownlintOverrides.merged
            ),
        )


@dataclass
class Config:
    """Fully-resolved configuration.

    ``source`` is the config file these settings came from (None when
    md-check fell back to built-in defaults). It anchors the paths and globs
    a config file carries, and the markdownlint shim's module-resolution
    anchor directory.
    """

    source: Path | None = None
    runtime: RuntimeConfig = field(default_factory=RuntimeConfig)
    format: FormatConfig = field(default_factory=FormatConfig)
    files: FilesConfig = field(default_factory=FilesConfig)
    render: RenderConfig = field(default_factory=RenderConfig)
    reference: ReferenceConfig = field(default_factory=ReferenceConfig)
    content: ContentConfig = field(default_factory=ContentConfig)
    lint: LintConfig = field(default_factory=LintConfig)
    markdownlint: MarkdownlintConfig = field(default_factory=MarkdownlintConfig)
    per_file: dict[str, PerFileRules] = field(default_factory=dict)


@dataclass(frozen=True)
class EffectiveLint:
    """Rule handling one file runs under: global overlaid by per-file sections."""

    select: list[str]
    ignore: list[str]
    severity: dict[str, str]


def load_config(path: Path) -> Config:
    """Parse and validate a config file into a Config.

    Raises
    ------
    ConfigError
        The file is unreadable, not valid TOML, or violates the schema.
    """
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as err:
        msg = f"cannot read config {path}: {err}"
        raise ConfigError(msg) from err
    except tomllib.TOMLDecodeError as err:
        msg = f"invalid TOML in {path}: {err}"
        raise ConfigError(msg) from err
    return _build(path, raw)


def discover_and_load(explicit: Path | None) -> Config:
    """Load the explicit config, else the first .md-check.toml above the cwd."""
    if explicit is not None:
        return load_config(explicit)
    current = Path.cwd().resolve()
    for directory in (current, *current.parents):
        candidate = directory / CONFIG_FILENAME
        if candidate.is_file():
            return load_config(candidate)
    return Config()


def matching_sections(file: str, per_file: dict[str, PerFileRules]) -> list[PerFileRules]:
    """Every per-file section whose glob selects this file, in config order.

    A glob matches when it fnmatches any spelling of the path: as reported
    (POSIX-normalized), absolute, or relative to the working directory.
    ``*`` crosses ``/``, as in ``[global.files] exclude``. Shared by every
    consumer of per-file settings, so they all agree on which sections
    govern a file.
    """
    if not per_file:
        return []
    candidates = _glob_candidates(file)
    return [
        entry
        for pattern, entry in per_file.items()
        if any(fnmatch(candidate, pattern) for candidate in candidates)
    ]


def _glob_candidates(file: str) -> list[str]:
    """The path spellings a per-file glob matches against."""
    resolved = Path(file).resolve()
    candidates = [file.replace("\\", "/"), resolved.as_posix()]
    with suppress(ValueError):
        candidates.append(resolved.relative_to(Path.cwd()).as_posix())
    return candidates


def effective_lint(config: Config, file: str) -> EffectiveLint:
    """The rule handling one file runs under.

    ``select`` and severity rule ids set by a matching section replace the
    global value (later sections win); ``ignore`` patterns accumulate on
    top of the global list.
    """
    select = config.lint.select
    ignore = list(config.lint.ignore)
    severity = dict(config.lint.severity)
    for entry in matching_sections(file, config.per_file):
        if entry.lint is None:
            continue
        if entry.lint.select is not None:
            select = entry.lint.select
        ignore.extend(entry.lint.ignore)
        severity.update(entry.lint.severity)
    return EffectiveLint(select, ignore, severity)


def effective_markdownlint(config: Config, file: str) -> dict:
    """The markdownlint rule configuration one file runs under:
    ``[global.markdownlint]``, every matching per-file ``markdownlint``
    table layered on top in config order (a later table's rule id replaces
    an earlier one's)."""
    table = dict(config.markdownlint.config)
    for entry in matching_sections(file, config.per_file):
        if entry.markdownlint is not None:
            table.update(entry.markdownlint.config)
    return table


def effective_render(config: Config, file: str) -> RenderConfig:
    """The render settings one file runs under."""
    result = RenderConfig(
        math_engine=config.render.math_engine,
        mermaid_engine=config.render.mermaid_engine,
        latex_delimiters=config.render.latex_delimiters,
        math_allow_space=config.render.math_allow_space,
        math_allow_digits=config.render.math_allow_digits,
        math_inline_double_dollar=config.render.math_inline_double_dollar,
    )
    merged = RenderOverrides()
    for entry in matching_sections(file, config.per_file):
        if entry.render is not None:
            merged = merged.merged(entry.render)
    if merged.math_engine is not None:
        result.math_engine = merged.math_engine
    if merged.mermaid_engine is not None:
        result.mermaid_engine = merged.mermaid_engine
    if merged.latex_delimiters is not None:
        result.latex_delimiters = merged.latex_delimiters
    if merged.math_allow_space is not None:
        result.math_allow_space = merged.math_allow_space
    if merged.math_allow_digits is not None:
        result.math_allow_digits = merged.math_allow_digits
    if merged.math_inline_double_dollar is not None:
        result.math_inline_double_dollar = merged.math_inline_double_dollar
    return result


def effective_reference(config: Config, file: str) -> ReferenceConfig:
    """The reference settings one file runs under."""
    result = ReferenceConfig(url_check=config.reference.url_check, url=UrlConfig())
    result.url.timeout_ms = config.reference.url.timeout_ms
    result.url.methods = list(config.reference.url.methods)
    merged = ReferenceOverrides()
    for entry in matching_sections(file, config.per_file):
        if entry.reference is not None:
            merged = merged.merged(entry.reference)
    if merged.url_check is not None:
        result.url_check = merged.url_check
    if merged.url.timeout_ms is not None:
        result.url.timeout_ms = merged.url.timeout_ms
    if merged.url.methods is not None:
        result.url.methods = merged.url.methods
    return result


def effective_content(config: Config, file: str) -> ContentConfig:
    """The content rules one file runs under."""
    merged = ContentOverrides()
    for entry in matching_sections(file, config.per_file):
        if entry.content is not None:
            merged = merged.merged(entry.content)
    base = config.content
    return ContentConfig(
        forbidden_words=base.forbidden_words
        if merged.forbidden_words is None
        else merged.forbidden_words,
        alt_min_length=base.alt_min_length
        if merged.alt_min_length is None
        else merged.alt_min_length,
        cjk_latin_spacing=base.cjk_latin_spacing
        if merged.cjk_latin_spacing is None
        else merged.cjk_latin_spacing,
        directive_misplaced=base.directive_misplaced
        if merged.directive_misplaced is None
        else merged.directive_misplaced,
        paragraph_multiline=base.paragraph_multiline
        if merged.paragraph_multiline is None
        else merged.paragraph_multiline,
        frontmatter=FrontmatterConfig(
            format=base.frontmatter.format
            if merged.frontmatter_format is None
            else merged.frontmatter_format,
            required=base.frontmatter.required
            if merged.frontmatter_required is None
            else merged.frontmatter_required,
        ),
        required_titles=base.required_titles
        if merged.required_titles is None
        else merged.required_titles,
        encoding=base.encoding if merged.encoding is None else merged.encoding,
        line_ending=base.line_ending if merged.line_ending is None else merged.line_ending,
        read_encodings=list(
            base.read_encodings if merged.read_encodings is None else merged.read_encodings
        ),
    )


def apply_lint_handling(findings: list[Finding], config: Config) -> list[Finding]:
    """Filter findings by global and per-file selection, then re-level.

    Selection runs per file: a file whose matching per-file section sets
    ``select`` runs under that list instead of the global one, while
    ``ignore`` patterns accumulate on top of the global list. Severity
    comes from the global table overlaid by matching per-file tables.
    """
    effective: dict[str, EffectiveLint] = {}
    result: list[Finding] = []
    for original in findings:
        rules = effective.get(original.file)
        if rules is None:
            rules = effective_lint(config, original.file)
            effective[original.file] = rules
        if not rule_admitted(original.rule, rules.select, rules.ignore):
            continue
        override = rules.severity.get(original.rule)
        finding = original
        if override is not None:
            finding = relevel(original, override)
        result.append(finding)
    return sorted(result, key=lambda f: (f.file, f.line, f.rule))


def _build(path: Path, raw: dict) -> Config:
    """Map a parsed TOML dict onto Config with strict value validation."""
    if not isinstance(raw, dict):
        msg = f"{path}: config root must be a table"
        raise ConfigError(msg)
    unknown = set(raw) - {"runtime", "global", "per-file", "format"}
    if unknown:
        msg = f"{path}: unknown config sections {sorted(unknown)} (allowed: format, global, per-file, runtime)"
        raise ConfigError(msg)
    config = Config()
    config.source = path
    _build_runtime(path, raw, config)
    _build_format(path, raw, config)
    global_table = _table(path, raw, "global")
    unknown = set(global_table) - GLOBAL_SECTION_NAMES
    if unknown:
        msg = (
            f"{path}: unknown [global] sections {sorted(unknown)} "
            f"(allowed: {', '.join(sorted(GLOBAL_SECTION_NAMES))})"
        )
        raise ConfigError(msg)
    _build_files(path, global_table, config)
    _build_render(path, global_table, config)
    _build_reference(path, global_table, config)
    _build_content(path, global_table, config)
    _build_lint(path, global_table, config)
    _build_markdownlint(path, global_table, config)
    per_file = _table(path, raw, "per-file")
    if not isinstance(per_file, dict):
        msg = f"{path}: [per-file] must be a table of per-glob tables"
        raise ConfigError(msg)
    for glob, entry in per_file.items():
        config.per_file[glob] = _per_file_section(path, glob, entry)
    return config


def _build_runtime(path: Path, raw: dict, config: Config) -> None:
    """Validate and apply the [runtime] section."""
    runtime = _table(path, raw, "runtime")
    unknown = set(runtime) - RUNTIME_KEYS
    if unknown:
        msg = f"{path}: [runtime]: unknown keys {sorted(unknown)}"
        raise ConfigError(msg)
    if "auto_download" in runtime:
        config.runtime.auto_download = _expect_bool(path, runtime, "auto_download", "runtime")
    if "npm_registry" in runtime:
        config.runtime.npm_registry = _expect_str(path, runtime, "npm_registry", "runtime")
    if "proxy" in runtime:
        config.runtime.proxy = _expect_str(path, runtime, "proxy", "runtime")


def _build_format(path: Path, raw: dict, config: Config) -> None:
    """Validate and apply the [format] section."""
    fmt = _table(path, raw, "format")
    unknown = set(fmt) - FORMAT_KEYS
    if unknown:
        msg = f"{path}: [format]: unknown keys {sorted(unknown)}"
        if "markdownlint_fix" in unknown:
            msg += (
                '; markdownlint_fix is gone — not_format = ["lint"] vetoes every '
                "markdownlint fixer, and no entry lets them run (the default)"
            )
        raise ConfigError(msg)
    config.format.would_format = _format_rule_patterns(path, fmt, "would_format")
    config.format.not_format = _format_rule_patterns(path, fmt, "not_format")
    if "max_rounds" in fmt:
        config.format.max_rounds = _expect_int(path, fmt, "max_rounds", "format")
        if config.format.max_rounds < 1:
            msg = f"{path}: format.max_rounds must be >= 1"
            raise ConfigError(msg)


def _format_rule_patterns(path: Path, fmt: dict, key: str) -> list[str]:
    """Read a ``[format]`` rule-pattern list (``would_format``/``not_format``).

    The same rule-pattern grammar as check-side ``select``/``ignore``, plus
    one typo net: a dotted pattern must start with a real layer name
    (``lintt.MD013`` is a config error, not a silently dead pattern).
    """
    patterns = _rule_patterns(path, fmt, key, "format", []) or []
    for pattern in patterns:
        layer = pattern.split(".", 1)[0]
        if "." in pattern and layer not in LAYER_NAMES:
            msg = (
                f"{path}: format.{key}: {pattern!r} names unknown layer "
                f"{layer!r} (layers: {', '.join(LAYER_NAMES)})"
            )
            raise ConfigError(msg)
    return patterns


def _build_files(path: Path, global_table: dict, config: Config) -> None:
    """Validate and apply the [global.files] section."""
    files = _table(path, global_table, "files", "global")
    unknown = set(files) - {"exclude"}
    if unknown:
        msg = f"{path}: global.files: unknown keys {sorted(unknown)}"
        raise ConfigError(msg)
    if "exclude" in files:
        config.files.exclude = _expect_str_list(path, files, "exclude", "global.files")
        if not config.files.exclude:
            msg = f"{path}: global.files.exclude must not be empty when present"
            raise ConfigError(msg)


#: Keys of ``[global.render]`` and a per-file ``render`` table alike.
_RENDER_KEYS = frozenset(
    {
        "math_engine",
        "mermaid_engine",
        "latex_delimiters",
        "math_allow_space",
        "math_allow_digits",
        "math_inline_double_dollar",
    }
)


def _check_render_keys(path: Path, render: dict, where: str) -> None:
    """Reject unknown render keys."""
    unknown = set(render) - _RENDER_KEYS
    if unknown:
        msg = f"{path}: {where}: unknown keys {sorted(unknown)}"
        raise ConfigError(msg)


def _build_render(path: Path, global_table: dict, config: Config) -> None:
    """Validate and apply the [global.render] section."""
    render = _table(path, global_table, "render", "global")
    _check_render_keys(path, render, "global.render")
    if "math_engine" in render:
        config.render.math_engine = _expect_bool(path, render, "math_engine", "global.render")
    if "mermaid_engine" in render:
        config.render.mermaid_engine = _expect_bool(path, render, "mermaid_engine", "global.render")
    if "latex_delimiters" in render:
        config.render.latex_delimiters = _latex_mode(path, render, "global.render")
    if "math_allow_space" in render:
        config.render.math_allow_space = _expect_bool(
            path, render, "math_allow_space", "global.render"
        )
    if "math_allow_digits" in render:
        config.render.math_allow_digits = _expect_bool(
            path, render, "math_allow_digits", "global.render"
        )
    if "math_inline_double_dollar" in render:
        config.render.math_inline_double_dollar = _math_double_dollar_mode(
            path, render, "math_inline_double_dollar", "global.render"
        )


def _latex_mode(path: Path, table: dict, where: str) -> str:
    """Read a latex_delimiters value constrained to the three modes."""
    value = _expect_str(path, table, "latex_delimiters", where)
    if value not in LATEX_DELIMITER_MODES:
        msg = (
            f"{path}: {where}.latex_delimiters: {value!r} is not one of "
            f"{sorted(LATEX_DELIMITER_MODES)}"
        )
        raise ConfigError(msg)
    return value


def _math_double_dollar_mode(path: Path, table: dict, key: str, where: str) -> str:
    """Read a math_inline_double_dollar value constrained to its two modes."""
    value = _expect_str(path, table, key, where)
    if value not in MATH_DOUBLE_DOLLAR_MODES:
        msg = f"{path}: {where}.{key}: {value!r} is not one of {sorted(MATH_DOUBLE_DOLLAR_MODES)}"
        raise ConfigError(msg)
    return value


def _build_reference(path: Path, global_table: dict, config: Config) -> None:
    """Validate and apply the [global.reference] section."""
    reference = _table(path, global_table, "reference", "global")
    unknown = set(reference) - {"url_check", "url"}
    if unknown:
        msg = f"{path}: global.reference: unknown keys {sorted(unknown)}"
        raise ConfigError(msg)
    if "url_check" in reference:
        config.reference.url_check = _expect_bool(path, reference, "url_check", "global.reference")
    overrides = UrlOverrides()
    _url_table(path, reference, overrides, "global.reference")
    if overrides.timeout_ms is not None:
        config.reference.url.timeout_ms = overrides.timeout_ms
    if overrides.methods is not None:
        config.reference.url.methods = overrides.methods


def _url_table(path: Path, parent: dict, overrides: UrlOverrides, where: str) -> None:
    """Validate the ``url`` sub-table of a reference section."""
    if "url" not in parent:
        return
    url = _table(path, parent, "url", where)
    unknown = set(url) - {"timeout_ms", "methods"}
    if unknown:
        msg = f"{path}: {where}.url: unknown keys {sorted(unknown)}"
        raise ConfigError(msg)
    if "timeout_ms" in url:
        overrides.timeout_ms = _expect_int(path, url, "timeout_ms", f"{where}.url")
    if "methods" in url:
        methods = _expect_str_list(path, url, "methods", f"{where}.url")
        allowed = {"head", "get"}
        unknown_methods = [m for m in methods if m not in allowed]
        if unknown_methods:
            msg = (
                f"{path}: {where}.url.methods: unknown methods {unknown_methods}, "
                f"allowed {sorted(allowed)}"
            )
            raise ConfigError(msg)
        if not methods:
            msg = f"{path}: {where}.url.methods must not be empty"
            raise ConfigError(msg)
        overrides.methods = methods


def _build_content(path: Path, global_table: dict, config: Config) -> None:
    """Validate and apply the [global.content] section."""
    content = _table(path, global_table, "content", "global")
    overrides = _content_overrides(path, content, "global.content")
    config.content = ContentConfig(
        forbidden_words=overrides.forbidden_words or [],
        alt_min_length=overrides.alt_min_length if overrides.alt_min_length is not None else 0,
        cjk_latin_spacing=overrides.cjk_latin_spacing
        if overrides.cjk_latin_spacing is not None
        else True,
        directive_misplaced=overrides.directive_misplaced
        if overrides.directive_misplaced is not None
        else True,
        paragraph_multiline=overrides.paragraph_multiline
        if overrides.paragraph_multiline is not None
        else False,
        frontmatter=FrontmatterConfig(
            format=overrides.frontmatter_format or "yaml",
            required=overrides.frontmatter_required or [],
        ),
        required_titles=overrides.required_titles or [],
        encoding=overrides.encoding if overrides.encoding is not None else ANY_VALUE,
        line_ending=overrides.line_ending if overrides.line_ending is not None else ANY_VALUE,
        read_encodings=list(
            DEFAULT_READ_ENCODINGS if overrides.read_encodings is None else overrides.read_encodings
        ),
    )


def _content_overrides(path: Path, table: dict, where: str) -> ContentOverrides:
    """Parse and validate a content table (global or per-file).

    Keys and validation are identical at both levels; a key set at the
    per-file level replaces the global value for the files the section
    selects.
    """
    allowed = {
        "forbidden_words",
        "alt_min_length",
        "cjk_latin_spacing",
        "directive_misplaced",
        "paragraph_multiline",
        "frontmatter",
        "required_titles",
        "encoding",
        "line_ending",
        "read_encodings",
    }
    unknown = set(table) - allowed
    if unknown:
        msg = f"{path}: {where}: unknown keys {sorted(unknown)}"
        raise ConfigError(msg)
    overrides = ContentOverrides()
    if "forbidden_words" in table:
        overrides.forbidden_words = _forbidden_word_groups(
            path, table["forbidden_words"], f"{where}.forbidden_words"
        )
    if "alt_min_length" in table:
        overrides.alt_min_length = _alt_min_length(path, table, where)
    if "cjk_latin_spacing" in table:
        overrides.cjk_latin_spacing = _expect_bool(path, table, "cjk_latin_spacing", where)
    if "directive_misplaced" in table:
        overrides.directive_misplaced = _expect_bool(path, table, "directive_misplaced", where)
    if "paragraph_multiline" in table:
        overrides.paragraph_multiline = _expect_bool(path, table, "paragraph_multiline", where)
    overrides.encoding, overrides.line_ending = _storage_conventions(path, table, where)
    if "read_encodings" in table:
        overrides.read_encodings = _read_encodings(path, table, where)
    if "frontmatter" in table:
        overrides.frontmatter_format, overrides.frontmatter_required = _frontmatter_overrides(
            path, table, where
        )
    if "required_titles" in table:
        overrides.required_titles = _required_titles(
            path, table["required_titles"], f"{where}.required_titles"
        )
    return overrides


def _frontmatter_overrides(
    path: Path, table: dict, where: str
) -> tuple[str | None, list[str] | None]:
    """Validate the ``frontmatter`` sub-table of a content section."""
    frontmatter = _table(path, table, "frontmatter", where)
    unknown = set(frontmatter) - {"format", "required"}
    if unknown:
        msg = f"{path}: {where}.frontmatter: unknown keys {sorted(unknown)}"
        raise ConfigError(msg)
    dialect = None
    if "format" in frontmatter:
        dialect = _expect_str(path, frontmatter, "format", f"{where}.frontmatter")
        if dialect not in FRONTMATTER_DIALECTS:
            msg = (
                f"{path}: {where}.frontmatter.format: {dialect!r} is not one of "
                f"{sorted(FRONTMATTER_DIALECTS)}"
            )
            raise ConfigError(msg)
    required = None
    if "required" in frontmatter:
        required = _expect_str_list(path, frontmatter, "required", f"{where}.frontmatter")
    return dialect, required


def _forbidden_word_groups(path: Path, raw: object, where: str) -> list[ForbiddenWordGroup]:
    """Parse a ``forbidden_words`` list of plain words and group tables.

    A plain string is one globally banned word with the default message; a
    table is a group of words and patterns sharing an optional ``title``
    scope and an optional ``message`` (see :func:`_forbidden_word_group`).
    Empty words and patterns are rejected — a matcher that matches at
    every position would report every line of prose.
    """
    if not isinstance(raw, list):
        msg = f"{path}: {where} must be a list of words or word-group tables"
        raise ConfigError(msg)
    groups: list[ForbiddenWordGroup] = []
    for index, entry in enumerate(raw):
        at = f"{where}[{index}]"
        if isinstance(entry, str):
            groups.append(ForbiddenWordGroup(words=(_word(path, entry, at),)))
        elif isinstance(entry, dict):
            groups.append(_forbidden_word_group(path, entry, at))
        else:
            msg = f"{path}: {at} must be a word or a table"
            raise ConfigError(msg)
    return groups


def _forbidden_word_group(path: Path, entry: dict, at: str) -> ForbiddenWordGroup:
    """Parse one ``forbidden_words`` table entry.

    ``words`` and ``re`` are optional non-empty lists (words literal,
    ``re`` Python regular-expression sources) — at least one must be
    present; ``title`` scopes the ban to the sections under a heading with
    that text (None bans everywhere); ``message`` replaces the default
    finding text (None keeps it).
    """
    unknown = set(entry) - {"words", "re", "title", "message"}
    if unknown:
        msg = f"{path}: {at}: unknown keys {sorted(unknown)} (allowed: message, re, title, words)"
        raise ConfigError(msg)
    words_raw = entry.get("words", [])
    if not isinstance(words_raw, list) or not all(isinstance(word, str) for word in words_raw):
        msg = f"{path}: {at}.words must be a list of strings"
        raise ConfigError(msg)
    if not words_raw and "words" in entry:
        msg = f"{path}: {at}.words must not be empty"
        raise ConfigError(msg)
    patterns_raw = entry.get("re", [])
    if not isinstance(patterns_raw, list) or not all(
        isinstance(pattern, str) for pattern in patterns_raw
    ):
        msg = f"{path}: {at}.re must be a list of strings"
        raise ConfigError(msg)
    if not patterns_raw and "re" in entry:
        msg = f"{path}: {at}.re must not be empty"
        raise ConfigError(msg)
    if not words_raw and not patterns_raw:
        msg = f"{path}: {at} must carry at least one of words or re"
        raise ConfigError(msg)
    title = entry.get("title")
    if title is not None and (not isinstance(title, str) or not title):
        msg = f"{path}: {at}.title must be a non-empty string"
        raise ConfigError(msg)
    message = entry.get("message")
    if message is not None and (not isinstance(message, str) or not message):
        msg = f"{path}: {at}.message must be a non-empty string"
        raise ConfigError(msg)
    words = tuple(_word(path, word, f"{at}.words") for word in words_raw)
    patterns = tuple(_regex(path, pattern, f"{at}.re") for pattern in patterns_raw)
    return ForbiddenWordGroup(words=words, patterns=patterns, title=title, message=message)


def _word(path: Path, word: str, where: str) -> str:
    """Reject the empty word — it matches at every position."""
    if not word:
        msg = f"{path}: {where} must not be empty"
        raise ConfigError(msg)
    return word


def _regex(path: Path, pattern: str, where: str) -> str:
    """Validate one regular-expression source: non-empty and compilable."""
    if not pattern:
        msg = f"{path}: {where} must not be empty"
        raise ConfigError(msg)
    try:
        re.compile(pattern)
    except re.error as err:
        msg = f"{path}: {where}: invalid regular expression {pattern!r}: {err}"
        raise ConfigError(msg) from err
    return pattern


def _alt_min_length(path: Path, table: dict, where: str) -> int:
    """Read and bound-check an alt_min_length value."""
    value = _expect_int(path, table, "alt_min_length", where)
    if value < 0:
        msg = f"{path}: {where}.alt_min_length must be >= 0"
        raise ConfigError(msg)
    return value


def _storage_conventions(path: Path, table: dict, where: str) -> tuple[str | None, str | None]:
    """The ``encoding`` and ``line_ending`` keys of a content table, each
    None when absent."""
    encoding = (
        _encoding_value(
            path, f"{where}.encoding", table["encoding"], any_allowed=True, mark_allowed=True
        )
        if "encoding" in table
        else None
    )
    line_ending = _line_ending_value(path, table, where) if "line_ending" in table else None
    return encoding, line_ending


def _encoding_value(
    path: Path, where: str, value: object, *, any_allowed: bool, mark_allowed: bool
) -> str:
    """One encoding value as configuration accepts it: :data:`ANY_VALUE`
    when ``any_allowed``, or a text encoding's canonical name
    (:func:`md_check.document.encoding_name`); ``where`` names the key
    for the error."""
    if not isinstance(value, str):
        raise ConfigError(f"{path}: {where} must be a string")
    if any_allowed and value == ANY_VALUE:
        return value
    try:
        return encoding_name(value, mark_allowed=mark_allowed)
    except ValueError as err:
        raise ConfigError(f"{path}: {where}: {err}") from None


def _read_encodings(path: Path, table: dict, where: str) -> list[str]:
    """Read the ``read_encodings`` list: the codecs a mark-less file is
    tried with, in order, each a text encoding's canonical name — the
    mark is recognized before the list is consulted, so no ``-bom``
    entry means anything here."""
    values = _expect_str_list(path, table, "read_encodings", where)
    if not values:
        raise ConfigError(f"{path}: {where}.read_encodings must not be empty")
    return [
        _encoding_value(
            path,
            f"{where}.read_encodings[{index}]",
            value,
            any_allowed=False,
            mark_allowed=False,
        )
        for index, value in enumerate(values)
    ]


def _line_ending_value(path: Path, table: dict, where: str) -> str:
    """Read a line-ending value: :data:`ANY_VALUE` or one of the styles."""
    value = _expect_str(path, table, "line_ending", where)
    allowed = {ANY_VALUE, *LINE_ENDING_STYLES}
    if value not in allowed:
        msg = f"{path}: {where}.line_ending: {value!r} is not one of {sorted(allowed)}"
        raise ConfigError(msg)
    return value


def _required_titles(path: Path, raw: object, where: str) -> list[RequiredTitle]:
    """Parse and validate a required_titles array of tables."""
    if not isinstance(raw, list) or not all(isinstance(entry, dict) for entry in raw):
        msg = f"{path}: {where} must be an array of tables ([[...]] in TOML)"
        raise ConfigError(msg)
    titles: list[RequiredTitle] = []
    for index, entry in enumerate(raw):
        unknown = set(entry) - {"title", "level", "parent"}
        if unknown:
            msg = f"{path}: {where}[{index}]: unknown keys {sorted(unknown)}"
            raise ConfigError(msg)
        title = entry.get("title")
        if not isinstance(title, str) or not title:
            msg = f"{path}: {where}[{index}].title must be a non-empty string"
            raise ConfigError(msg)
        level = entry.get("level")
        if level is not None and (
            not isinstance(level, int) or isinstance(level, bool) or not 1 <= level <= 6
        ):
            msg = f"{path}: {where}[{index}].level must be an integer 1-6"
            raise ConfigError(msg)
        parent = entry.get("parent")
        if parent is not None and not isinstance(parent, str):
            msg = f"{path}: {where}[{index}].parent must be a string"
            raise ConfigError(msg)
        titles.append(RequiredTitle(title=title, level=level, parent=parent))
    return titles


def _build_lint(path: Path, global_table: dict, config: Config) -> None:
    """Validate and apply the [global.lint] section."""
    lint = _table(path, global_table, "lint", "global")
    unknown = set(lint) - {"select", "ignore", "severity"}
    if unknown:
        msg = f"{path}: global.lint: unknown keys {sorted(unknown)}"
        if "enabled" in unknown:
            msg += '; enabled is gone — ignore = ["lint"] vetoes every markdownlint rule'
        if "markdownlint" in unknown:
            msg += "; markdownlint settings live under [global.markdownlint]"
        raise ConfigError(msg)
    config.lint.select = _rule_patterns(path, lint, "select", "global.lint", ["all"])
    config.lint.ignore = _rule_patterns(path, lint, "ignore", "global.lint", [])
    if "severity" in lint:
        config.lint.severity = _severity_table(
            path, _table(path, lint, "severity", "global.lint"), "global.lint.severity"
        )


def _build_markdownlint(path: Path, global_table: dict, config: Config) -> None:
    """Validate and apply the [global.markdownlint] section."""
    table = _table(path, global_table, "markdownlint", "global")
    where = "global.markdownlint"
    settings = _markdownlint_table(path, table, where)
    for key in sorted(MARKDOWNLINT_LOADING_KEYS):
        if key in settings and not isinstance(settings[key], list):
            msg = f"{path}: {where}.{key} must be a list"
            raise ConfigError(msg)
    _resolve_markdownlint_paths(settings, path.parent.resolve())
    config.markdownlint.config = {
        key: value for key, value in settings.items() if key not in MARKDOWNLINT_LOADING_KEYS
    }
    config.markdownlint.custom_rules = settings.get("customRules", [])
    config.markdownlint.module_paths = settings.get("modulePaths", [])


def _severity_table(path: Path, severity: dict, where: str) -> dict[str, str]:
    """Validate a severity table mapping rule ids to error | warn | info."""
    result: dict[str, str] = {}
    for rule, value in severity.items():
        if not isinstance(value, str) or value not in SEVERITY_VALUES:
            hint = (
                "; disabling a rule is [global.lint] ignore, not a severity"
                if value == "off"
                else ""
            )
            msg = f"{path}: {where}.{rule}: {value!r} is not one of {sorted(SEVERITY_VALUES)}{hint}"
            raise ConfigError(msg)
        result[rule] = value
    return result


def _rule_patterns(
    path: Path, table: dict, key: str, where: str, default: list[str] | None
) -> list[str] | None:
    """Read a select/ignore rule-pattern list, validating shape and "all"."""
    if key not in table:
        return default
    patterns = _expect_str_list(path, table, key, where)
    if any(not pattern.strip() for pattern in patterns):
        msg = f"{path}: {where}.{key} patterns must be non-empty strings"
        raise ConfigError(msg)
    if "all" in patterns and len(patterns) > 1:
        msg = f'{path}: {where}.{key} = ["all"] cannot be combined with other patterns'
        raise ConfigError(msg)
    return patterns


def _markdownlint_table(path: Path, table: dict, where: str, *, loading: bool = True) -> dict:
    """Validate one markdownlint table — a rule configuration written as
    TOML — and return a copy of it.

    Every key but the loading ones configures a rule and reaches markdownlint
    as written, so md-check vouches only for what it knows: a reserved key
    is rejected with the md-check job that owns it, a key of the retired
    wrapper or parser with the reason no rule carries its name (markdownlint
    ignores a configuration key that names no rule), and — with ``loading``
    false, under ``[per-file]`` — a key that loads code for the whole run.
    Values must be JSON-representable. Whether a key names a rule at all is
    not judged here: custom rules are loaded later.
    """
    for key in table:
        reason = _MARKDOWNLINT_RESERVED_REASONS.get(key)
        if reason is not None:
            msg = f"{path}: {where}.{key} is reserved by md-check: {reason}"
            raise ConfigError(msg)
        if key in _MARKDOWNLINT_RETIRED_KEYS:
            msg = (
                f"{path}: {where}.{key} steered the retired markdownlint-cli2 wrapper or "
                "its markdown-it parser and configures no rule"
            )
            raise ConfigError(msg)
        if not loading and key in MARKDOWNLINT_LOADING_KEYS:
            msg = (
                f"{path}: {where}.{key} loads code for the whole run — "
                "declare it under [global.markdownlint]"
            )
            raise ConfigError(msg)
    settings = dict(table)
    _validate_jsonish(path, settings, where)
    return settings


def _validate_jsonish(path: Path, value: object, where: str) -> None:
    """Reject TOML values markdownlint JSON settings cannot carry.

    TOML dates and times have no JSON spelling and non-finite floats would
    serialize into invalid JSON; both stop the run at config load.
    """
    if isinstance(value, bool | str):
        return
    if isinstance(value, int):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            msg = f"{path}: {where}: non-finite float is not representable in JSON"
            raise ConfigError(msg)
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _validate_jsonish(path, item, f"{where}[{index}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            _validate_jsonish(path, item, f"{where}.{key}")
        return
    msg = f"{path}: {where}: {type(value).__name__} value is not representable in JSON"
    raise ConfigError(msg)


def _resolve_markdownlint_paths(settings: dict, base: Path) -> None:
    """Absolutize the documented path-bearing markdownlint keys.

    Keys whose values resolve relative to the config file they came from
    (``customRules``, ``modulePaths``, ``extends``) are rewritten against
    ``base`` — the config file's directory, the same anchor the shim
    resolves module references from, so relative spellings keep one meaning.
    Everything else passes through untouched.
    """
    settings["customRules"] = [
        _resolve_module_ref(ref, base) if isinstance(ref, str) else ref
        for ref in settings.get("customRules", [])
    ]
    settings["modulePaths"] = [
        _resolve_file_ref(ref, base) if isinstance(ref, str) else ref
        for ref in settings.get("modulePaths", [])
    ]
    extends = settings.get("extends")
    if isinstance(extends, str):
        settings["extends"] = _resolve_file_ref(extends, base)
    elif isinstance(extends, list):
        settings["extends"] = [
            _resolve_file_ref(ref, base) if isinstance(ref, str) else ref for ref in extends
        ]


def _resolve_file_ref(ref: str, base: Path) -> str:
    """Resolve a file reference against the config directory."""
    return ref if _is_absolute_ref(ref) else (base / ref).as_posix()


def _resolve_module_ref(ref: str, base: Path) -> str:
    """Resolve a module reference; npm package names stay as written.

    Scoped packages (``@scope/name``) and bare package names contain no path
    separators and go to markdownlint untouched; references starting
    with ``./``/``../`` or containing a separator are paths and absolutize
    against the config directory.
    """
    if _is_absolute_ref(ref) or ref.startswith("@"):
        return ref
    if ref.startswith(("./", "../")) or "/" in ref or "\\" in ref:
        return _resolve_file_ref(ref, base)
    return ref


def _is_absolute_ref(ref: str) -> bool:
    """True for POSIX-absolute, Windows-drive, or UNC references."""
    return ref.startswith(("/", "\\")) or _WINDOWS_DRIVE_RE.match(ref) is not None


def _per_file_section(path: Path, glob: str, entry: object) -> PerFileRules:
    """Parse one ``[per-file."<glob>"]`` table into PerFileRules."""
    where = f'per-file."{glob}"'
    if not isinstance(entry, dict):
        msg = f"{path}: [{where}] must be a table"
        raise ConfigError(msg)
    unknown = set(entry) - PER_FILE_SECTION_NAMES
    if unknown:
        msg = (
            f"{path}: {where}: unknown keys {sorted(unknown)} "
            f"(allowed: {', '.join(sorted(PER_FILE_SECTION_NAMES))})"
        )
        raise ConfigError(msg)
    rules = PerFileRules()
    if "render" in entry:
        render = _table(path, entry, "render", where)
        _check_render_keys(path, render, f"{where}.render")
        rules.render = RenderOverrides(
            math_engine=_optional_bool(path, render, "math_engine", f"{where}.render"),
            mermaid_engine=_optional_bool(path, render, "mermaid_engine", f"{where}.render"),
            latex_delimiters=_optional_latex_mode(path, render, f"{where}.render"),
            math_allow_space=_optional_bool(path, render, "math_allow_space", f"{where}.render"),
            math_allow_digits=_optional_bool(path, render, "math_allow_digits", f"{where}.render"),
            math_inline_double_dollar=(
                _math_double_dollar_mode(
                    path, render, "math_inline_double_dollar", f"{where}.render"
                )
                if "math_inline_double_dollar" in render
                else None
            ),
        )
    if "reference" in entry:
        reference = _table(path, entry, "reference", where)
        unknown = set(reference) - {"url_check", "url"}
        if unknown:
            msg = f"{path}: {where}.reference: unknown keys {sorted(unknown)}"
            raise ConfigError(msg)
        overrides = ReferenceOverrides(
            url_check=_optional_bool(path, reference, "url_check", f"{where}.reference")
        )
        _url_table(path, reference, overrides.url, f"{where}.reference")
        rules.reference = overrides
    if "content" in entry:
        rules.content = _content_overrides(
            path, _table(path, entry, "content", where), f"{where}.content"
        )
    if "lint" in entry:
        rules.lint = _lint_overrides(path, _table(path, entry, "lint", where), f"{where}.lint")
    if "markdownlint" in entry:
        table = entry["markdownlint"]
        if not isinstance(table, dict):
            msg = f"{path}: {where}.markdownlint must be a table of rule settings"
            raise ConfigError(msg)
        rules.markdownlint = MarkdownlintOverrides(
            config=_markdownlint_table(path, table, f"{where}.markdownlint", loading=False)
        )
    return rules


def _lint_overrides(path: Path, lint: dict, where: str) -> LintOverrides:
    """Parse the ``lint`` sub-table of one per-file section.

    Keys and validation mirror the global ``[global.lint]`` section.
    """
    unknown = set(lint) - {"select", "ignore", "severity"}
    if unknown:
        msg = f"{path}: {where}: unknown keys {sorted(unknown)}"
        if "enabled" in unknown:
            msg += '; enabled is gone — ignore = ["lint"] keeps these files out of the markdownlint run'
        if "markdownlint" in unknown:
            msg += ' — markdownlint rule settings live in [per-file."<glob>".markdownlint]'
        raise ConfigError(msg)
    overrides = LintOverrides(select=_rule_patterns(path, lint, "select", where, None))
    if "ignore" in lint:
        overrides.ignore = _rule_patterns(path, lint, "ignore", where, None) or []
    if "severity" in lint:
        overrides.severity = _severity_table(
            path, _table(path, lint, "severity", where), f"{where}.severity"
        )
    return overrides


def _last_set(earlier: object, later: object) -> object:
    """The later value when set, else the earlier one."""
    return later if later is not None else earlier


_T = TypeVar("_T")


def _merge_optional(
    earlier: _T | None, later: _T | None, merge: Callable[[_T, _T], _T]
) -> _T | None:
    """Merge two optional override tables; None when both are None."""
    if earlier is None:
        return later
    if later is None:
        return earlier
    return merge(earlier, later)


def _table(path: Path, parent: dict, name: str, section: str = "") -> dict:
    """Return a sub-table, erroring when it is not a table."""
    value = parent.get(name, {})
    if not isinstance(value, dict):
        where = f"{section}.{name}" if section else f"[{name}]"
        msg = f"{path}: {where} must be a table"
        raise ConfigError(msg)
    return value


def _expect_str(path: Path, table: dict, key: str, section: str) -> str:
    value = table[key]
    if not isinstance(value, str):
        where = f"{section}.{key}" if section else key
        msg = f"{path}: {where} must be a string"
        raise ConfigError(msg)
    return value


def _expect_int(path: Path, table: dict, key: str, section: str) -> int:
    value = table[key]
    if not isinstance(value, int) or isinstance(value, bool):
        where = f"{section}.{key}" if section else key
        msg = f"{path}: {where} must be an integer"
        raise ConfigError(msg)
    return value


def _expect_bool(path: Path, table: dict, key: str, section: str) -> bool:
    value = table[key]
    if not isinstance(value, bool):
        where = f"{section}.{key}" if section else key
        msg = f"{path}: {where} must be a boolean"
        raise ConfigError(msg)
    return value


def _optional_bool(path: Path, table: dict, key: str, section: str) -> bool | None:
    """Read a boolean key that stays None when absent."""
    return _expect_bool(path, table, key, section) if key in table else None


def _optional_latex_mode(path: Path, table: dict, where: str) -> str | None:
    """Read a latex_delimiters value that stays None when absent."""
    return _latex_mode(path, table, where) if "latex_delimiters" in table else None


def _expect_str_list(path: Path, table: dict, key: str, section: str) -> list[str]:
    value = table[key]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        where = f"{section}.{key}" if section else key
        msg = f"{path}: {where} must be a list of strings"
        raise ConfigError(msg)
    return value
