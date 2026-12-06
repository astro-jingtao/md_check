"""Configuration: .md-check.toml discovery and validation.

Precedence: CLI flags > project config file > defaults. Parsing happens only
here; providers and runtime receive explicit values.

The file has four top-level sections: ``[runtime]`` (npm tool cache
behavior), ``[format]`` (format-flow settings), ``[global]`` (check
settings for every document: one sub-table per rule family — ``render``,
``reference``, ``content``, ``markdownlint`` — plus ``files``, which
selects the documents, and ``lint``, the rule handling every family's
findings pass through), and ``[per-file."<glob>"]`` (the same check
settings scoped to the files a glob selects — everything ``[global]``
carries except ``files``, which selects the documents themselves and
cannot be scoped).

Every md-check key — its name, its default, its allowed values — is
declared once, in :mod:`md_check.schema`; this module reads a file through
that table: a key the table lists is validated by the parser its kind names
and used when it is present, takes the table's default when it is absent,
and a key the table does not list stops the run naming the keys that are
allowed. The dataclasses below take their defaults from the same table.
``[global.markdownlint]`` is the exception: its keys are markdownlint's own.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from fnmatch import fnmatch
from functools import partial
import math
from pathlib import Path
import re
import tomllib
from typing import Any, TypeVar

from md_check import schema
from md_check.document import DollarMath, encoding_name
from md_check.finding import (
    LAYER_NAMES,
    MD_RULE_ID_RE,
    SEVERITY_VALUES,
    Finding,
    relevel,
    rule_admitted,
)
from md_check.languages import LanguageEntry, LanguageSyntaxError, parse_entry
from md_check.schema import SECTIONS, Key, Section

#: File name searched for while walking up from the working directory.
CONFIG_FILENAME = ".md-check.toml"

#: Sub-tables of ``[global]``: the rule handling (``lint``), one sub-table
#: per rule family, and ``files``, which selects the documents.
PER_FILE_SECTION_NAMES = frozenset({"render", "reference", "content", "lint", "markdownlint"})
GLOBAL_SECTION_NAMES = PER_FILE_SECTION_NAMES | {"files"}

#: The any-value of the storage conventions ``[global.content] encoding``
#: and ``line_ending``: every encoding, every line ending is accepted, no
#: convention is checked, and each file keeps the storage it was read
#: with. It is the default — an absent key is this value.
ANY_VALUE = schema.ANY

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


def _default(section: str, key: str) -> Any:
    """The default the configuration table gives a key — the one place a
    default is written."""
    return schema.default(section, key)


@dataclass
class RenderConfig:
    """Render-layer engine selection.

    ``math_engine`` and ``mermaid_engine`` enable (``true``) or disable
    (``false``) the external engines; the layer's built-in rules always run.
    ``latex_delimiters`` picks how ``\\(`/``\\[`` delimiters are treated. The
    three ``math_*`` keys shape the inline ``$`` pairing grammar (strict by
    default: whitespace against a delimiter or a digit touching one fails
    the pair; ``math_inline_double_dollar`` picks how an inline ``$$…$$``
    decodes).
    """

    math_engine: bool = _default("render", "math_engine")
    mermaid_engine: bool = _default("render", "mermaid_engine")
    latex_delimiters: str = _default("render", "latex_delimiters")
    math_allow_space: bool = _default("render", "math_allow_space")
    math_allow_digits: bool = _default("render", "math_allow_digits")
    math_inline_double_dollar: str = _default("render", "math_inline_double_dollar")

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

    timeout_ms: int = _default("reference.url", "timeout_ms")
    methods: list[str] = field(default_factory=partial(_default, "reference.url", "methods"))


@dataclass
class UrlOverrides:
    """Per-file URL-checker parameters; None keeps the global value."""

    timeout_ms: int | None = None
    methods: list[str] | None = None


@dataclass
class ReferenceConfig:
    """Reference-layer settings."""

    url_check: bool = _default("reference", "url_check")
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

    exclude: list[str] = field(default_factory=partial(_default, "files", "exclude"))


@dataclass
class RuntimeConfig:
    """npm-package runtime behavior."""

    auto_download: bool = _default("runtime", "auto_download")
    npm_registry: str = _default("runtime", "npm_registry")
    proxy: str = _default("runtime", "proxy")


@dataclass
class FormatConfig:
    """Format-flow settings (``[format]``).

    Format is the write side of check — what it fixes is a subset of what
    check reports, never more. Every rule the effective check selection
    filters out (``select``/``ignore``) is unfixed, whatever
    this section says. On top of that, two rule-pattern lists shape the fix
    set: ``not_format`` vetoes fixing (the check keeps reporting) —
    ``markdownlint`` or ``all`` vetoes every markdownlint fixer, an exact id
    one of them — and ``would_format`` re-enables rules whose fixes are off
    by default — the content-touching markdownlint fixers MD010 (tabs inside
    code blocks become spaces), MD014 (``$`` command prompts stripped), and
    MD044 (proper names rewritten). Everything else md-check can fix — both
    own formatters and markdownlint's rendering-preserving fixers — is fixed
    by default. ``max_rounds`` bounds how often markdownlint's fixers and the
    own formatters alternate over a document: a fix by one family can
    uncover work for the other, and each pass runs only over the documents
    the previous pass changed, until a pass changes nothing.
    """

    would_format: list[str] = field(default_factory=partial(_default, "format", "would_format"))
    not_format: list[str] = field(default_factory=partial(_default, "format", "not_format"))
    max_rounds: int = _default("format", "max_rounds")


@dataclass
class FrontmatterConfig:
    """Frontmatter content rules.

    ``format`` is the dialect a project's frontmatter blocks are written in
    (``yaml`` | ``toml`` | ``json``). A block written in another dialect —
    TOML bodies under ``---``, an ``+++`` block in a YAML project — is
    detected and flagged; ``mdc format`` rewrites it in the project's
    dialect.
    """

    format: str = _default("content.frontmatter", "format")
    required: list[str] = field(
        default_factory=partial(_default, "content.frontmatter", "required")
    )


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
    """One ``forbidden_words`` entry: words, patterns, and language entries
    sharing a scope and a message.

    ``title`` bans the group only inside the sections under a heading with
    that text (nested deeper sections included, every heading sharing the
    text; None bans everywhere); ``message`` replaces the default finding
    text for every match in the group (None keeps ``forbidden word
    '<word>'`` for words and ``forbidden pattern '<re>' matched '<text>'``
    for patterns). At least one of ``words``, ``patterns``, and
    ``languages`` is non-empty; patterns are Python ``re`` sources,
    validated (compiled) at load, and language entries name the presets of
    :mod:`md_check.languages`.
    """

    words: tuple[str, ...] = ()
    patterns: tuple[str, ...] = ()
    languages: tuple[LanguageEntry, ...] = ()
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

    forbidden_words: list[ForbiddenWordGroup] = field(
        default_factory=partial(_default, "content", "forbidden_words")
    )
    alt_min_length: int = _default("content", "alt_min_length")
    cjk_latin_spacing: bool = _default("content", "cjk_latin_spacing")
    directive_misplaced: bool = _default("content", "directive_misplaced")
    paragraph_multiline: bool = _default("content", "paragraph_multiline")
    frontmatter: FrontmatterConfig = field(default_factory=FrontmatterConfig)
    required_titles: list[RequiredTitle] = field(
        default_factory=partial(_default, "content", "required_titles")
    )
    encoding: str = _default("content", "encoding")
    line_ending: str = _default("content", "line_ending")
    read_encodings: list[str] = field(
        default_factory=partial(_default, "content", "read_encodings")
    )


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
    its layer (``ignore = ["markdownlint"]``). The model is ruff-shaped:
    ``select`` and ``ignore`` are rule-pattern lists (exact ids, bare
    markdownlint names, layer prefixes); ``select`` admits (default every
    rule), ``ignore`` vetoes. ``severity`` re-levels a rule to error, warn,
    or info — disabling a rule is ``ignore``, never a severity.
    """

    select: list[str] = field(default_factory=partial(_default, "lint", "select"))
    ignore: list[str] = field(default_factory=partial(_default, "lint", "ignore"))
    severity: dict[str, str] = field(default_factory=partial(_default, "lint", "severity"))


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

    Each area a section carries is parsed with the same table of keys and
    validators as its ``[global.<area>]`` counterpart. Sections apply
    cumulatively: every section whose glob matches a file contributes, and
    a later section's set field replaces an earlier one's (``ignore``
    patterns and ``markdownlint`` rule settings accumulate).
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


# ---------------------------------------------------------------------------
# Reading a file through the configuration table
# ---------------------------------------------------------------------------

_Parse = Callable[[Path, dict, Section, Key, str], object]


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
    _apply(config.runtime, _read(path, raw, "runtime"))
    _apply(config.format, _read(path, raw, "format"))
    global_table = _table(path, raw, "global")
    unknown = set(global_table) - GLOBAL_SECTION_NAMES
    if unknown:
        msg = (
            f"{path}: unknown [global] sections {sorted(unknown)} "
            f"(allowed: {', '.join(sorted(GLOBAL_SECTION_NAMES))})"
        )
        raise ConfigError(msg)
    _apply(config.files, _read(path, global_table, "files"))
    _apply(config.render, _read(path, global_table, "render"))
    reference = _read(path, global_table, "reference")
    _apply(config.reference, {name: value for name, value in reference.items() if name != "url"})
    _apply(config.reference.url, reference.get("url", {}))
    content = _read(path, global_table, "content")
    _apply(
        config.content, {name: value for name, value in content.items() if name != "frontmatter"}
    )
    _apply(config.content.frontmatter, content.get("frontmatter", {}))
    _apply(config.lint, _read(path, global_table, "lint"))
    _build_markdownlint(path, global_table, config)
    per_file = _table(path, raw, "per-file")
    if not isinstance(per_file, dict):
        msg = f"{path}: [per-file] must be a table of per-glob tables"
        raise ConfigError(msg)
    for glob, entry in per_file.items():
        config.per_file[glob] = _per_file_section(path, glob, entry)
    return config


#: The tables that sit at the top level of the file; every other section of
#: the configuration table lives under ``[global]``.
TOP_LEVEL_SECTIONS = frozenset({"runtime", "format"})


def _read(path: Path, parent: dict, section: str, where: str | None = None) -> dict[str, object]:
    """The values a file's table carries for ``section`` of the configuration
    table: one per key present, each validated by its parser. A key the
    table does not list stops the run naming the keys that are allowed;
    ``where`` is the TOML location the messages name for a per-file section
    (``per-file."<glob>".render``) — a global table is located by its own
    path."""
    spec = SECTIONS[section]
    location = where or (spec.path if spec.path in TOP_LEVEL_SECTIONS else f"global.{spec.path}")
    table = _table(path, parent, spec.path.rsplit(".", 1)[-1], _parent_of(location))
    known = {key.name for key in spec.keys}
    unknown = set(table) - known
    if unknown:
        label = f"[{location}]" if location in TOP_LEVEL_SECTIONS else location
        msg = (
            f"{path}: {label}: unknown keys {sorted(unknown)} (allowed: {', '.join(sorted(known))})"
        )
        raise ConfigError(msg)
    return {
        key.name: PARSERS[key.kind](path, table, spec, key, location)
        for key in spec.keys
        if key.name in table
    }


def _parent_of(location: str) -> str:
    """The TOML location enclosing ``location``; empty for a top-level table."""
    return location.rsplit(".", 1)[0] if "." in location else ""


def _apply(target: object, values: dict[str, object]) -> None:
    """Set each present value on ``target``; a dataclass field goes by its key's name."""
    for name, value in values.items():
        setattr(target, name, value)


def _parse_bool(path: Path, table: dict, section: Section, key: Key, where: str) -> bool:
    value = table[key.name]
    if not isinstance(value, bool):
        raise ConfigError(f"{path}: {where}.{key.name} must be a boolean")
    return value


def _parse_int(path: Path, table: dict, section: Section, key: Key, where: str) -> int:
    value = table[key.name]
    if not isinstance(value, int) or isinstance(value, bool):
        raise ConfigError(f"{path}: {where}.{key.name} must be an integer")
    if key.minimum is not None and value < key.minimum:
        raise ConfigError(f"{path}: {where}.{key.name} must be >= {key.minimum}")
    return value


def _parse_str(path: Path, table: dict, section: Section, key: Key, where: str) -> str:
    value = table[key.name]
    if not isinstance(value, str):
        raise ConfigError(f"{path}: {where}.{key.name} must be a string")
    return value


def _parse_str_list(path: Path, table: dict, section: Section, key: Key, where: str) -> list[str]:
    return _str_list(path, table, key.name, where)


def _str_list(path: Path, table: dict, name: str, where: str) -> list[str]:
    """A list of strings, copied; the message names ``where.name``."""
    value = table[name]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(f"{path}: {where}.{name} must be a list of strings")
    return list(value)


def _parse_non_empty_str_list(
    path: Path, table: dict, section: Section, key: Key, where: str
) -> list[str]:
    values = _str_list(path, table, key.name, where)
    if not values:
        raise ConfigError(f"{path}: {where}.{key.name} must not be empty")
    return values


def _literal_spellings(key: Key) -> list[str]:
    """The literal spellings the table lists for a key — its enum."""
    return [item.spelling for item in key.allowed if not item.placeholder]


def _parse_enum(path: Path, table: dict, section: Section, key: Key, where: str) -> str:
    """A string out of the literal spellings the table lists for the key."""
    value = _parse_str(path, table, section, key, where)
    allowed = _literal_spellings(key)
    if value not in allowed:
        raise ConfigError(f"{path}: {where}.{key.name}: {value!r} is not one of {sorted(allowed)}")
    return value


def _parse_rule_patterns(
    path: Path, table: dict, section: Section, key: Key, where: str
) -> list[str]:
    """A rule-pattern list (``select``/``ignore``/``would_format``/``not_format``):
    non-empty patterns, ``all`` alone, and each pattern naming something a
    configuration can address — a rule id under a real layer, a markdownlint
    rule name, a layer. ``lintt.MD013``, the retired ``lint``, and
    ``lint.MD013`` are configuration errors, not silently dead patterns."""
    patterns = _str_list(path, table, key.name, where)
    if any(not pattern.strip() for pattern in patterns):
        raise ConfigError(f"{path}: {where}.{key.name} patterns must be non-empty strings")
    if "all" in patterns and len(patterns) > 1:
        raise ConfigError(
            f'{path}: {where}.{key.name} = ["all"] cannot be combined with other patterns'
        )
    for pattern in patterns:
        _check_pattern(path, pattern, f"{where}.{key.name}")
    return patterns


def _check_pattern(path: Path, pattern: str, where: str) -> None:
    """Reject a rule pattern naming nothing a configuration can address: a
    dotted pattern whose layer md-check does not have, or a bare word that is
    neither ``all``, a layer, nor a markdownlint rule name."""
    if "." in pattern:
        layer = pattern.split(".", 1)[0]
        if layer not in LAYER_NAMES:
            raise ConfigError(
                f"{path}: {where}: {pattern!r} names unknown layer {layer!r} "
                f"(layers: {', '.join(LAYER_NAMES)})"
            )
    elif pattern != "all" and pattern not in LAYER_NAMES and not MD_RULE_ID_RE.fullmatch(pattern):
        raise ConfigError(
            f"{path}: {where}: {pattern!r} is not a rule pattern (a rule id <layer>.<name>, "
            f"a markdownlint name such as MD013, a layer — {', '.join(LAYER_NAMES)} — or all)"
        )


def _parse_severity(
    path: Path, table: dict, section: Section, key: Key, where: str
) -> dict[str, str]:
    value = table[key.name]
    if not isinstance(value, dict):
        raise ConfigError(f"{path}: {where}.{key.name} must be a table")
    result: dict[str, str] = {}
    for rule, level in value.items():
        # A severity key is a full rule id: the lookup is by the id a
        # finding carries, so a bare name would re-level nothing.
        if "." not in rule:
            raise ConfigError(
                f"{path}: {where}.{key.name}.{rule}: {rule!r} is not a rule id "
                f"(<layer>.<name>; layers: {', '.join(LAYER_NAMES)})"
            )
        _check_pattern(path, rule, f"{where}.{key.name}")
        if not isinstance(level, str) or level not in SEVERITY_VALUES:
            hint = (
                "; disabling a rule is [global.lint] ignore, not a severity"
                if level == "off"
                else ""
            )
            raise ConfigError(
                f"{path}: {where}.{key.name}.{rule}: {level!r} is not one of "
                f"{sorted(SEVERITY_VALUES)}{hint}"
            )
        result[rule] = level
    return result


def _parse_methods(path: Path, table: dict, section: Section, key: Key, where: str) -> list[str]:
    values = _str_list(path, table, key.name, where)
    allowed = _literal_spellings(key)
    unknown = [method for method in values if method not in allowed]
    if unknown:
        raise ConfigError(
            f"{path}: {where}.{key.name}: unknown methods {unknown}, allowed {sorted(allowed)}"
        )
    if not values:
        raise ConfigError(f"{path}: {where}.{key.name} must not be empty")
    return values


def _parse_table(
    path: Path, table: dict, section: Section, key: Key, where: str
) -> dict[str, object]:
    """A sub-table: its own keys read through the configuration table."""
    child = f"{section.path}.{key.name}"
    return _read(path, table, child, f"{where}.{key.name}")


def _parse_forbidden_words(
    path: Path, table: dict, section: Section, key: Key, where: str
) -> list[ForbiddenWordGroup]:
    """Parse a ``forbidden_words`` list of plain words and group tables.

    A plain string is one globally banned word with the default message; a
    table is a group of words and patterns sharing an optional ``title``
    scope and an optional ``message`` (see :func:`_forbidden_word_group`).
    Empty words and patterns are rejected — a matcher that matches at
    every position would report every line of prose.
    """
    raw = table[key.name]
    if not isinstance(raw, list):
        raise ConfigError(
            f"{path}: {where}.{key.name} must be a list of words or word-group tables"
        )
    groups: list[ForbiddenWordGroup] = []
    for index, entry in enumerate(raw):
        at = f"{where}.{key.name}[{index}]"
        if isinstance(entry, str):
            groups.append(ForbiddenWordGroup(words=(_word(path, entry, at),)))
        elif isinstance(entry, dict):
            groups.append(_forbidden_word_group(path, entry, at))
        else:
            raise ConfigError(f"{path}: {at} must be a word or a table")
    return groups


def _forbidden_word_group(path: Path, entry: dict, at: str) -> ForbiddenWordGroup:
    """Parse one ``forbidden_words`` table entry.

    ``words``, ``re``, and ``languages`` are optional non-empty lists —
    at least one must be present; ``title`` scopes the ban to the sections
    under a heading with that text (None bans everywhere); ``message``
    replaces the default finding text (None keeps it).
    """
    unknown = set(entry) - {"words", "re", "languages", "title", "message"}
    if unknown:
        msg = (
            f"{path}: {at}: unknown keys {sorted(unknown)} "
            "(allowed: languages, message, re, title, words)"
        )
        raise ConfigError(msg)
    words_raw = _optional_string_list(path, entry, "words", at)
    patterns_raw = _optional_string_list(path, entry, "re", at)
    languages_raw = _optional_string_list(path, entry, "languages", at)
    if not words_raw and not patterns_raw and not languages_raw:
        raise ConfigError(f"{path}: {at} must carry at least one of words, re, or languages")
    title = entry.get("title")
    if title is not None and (not isinstance(title, str) or not title):
        raise ConfigError(f"{path}: {at}.title must be a non-empty string")
    message = entry.get("message")
    if message is not None and (not isinstance(message, str) or not message):
        raise ConfigError(f"{path}: {at}.message must be a non-empty string")
    words = tuple(_word(path, word, f"{at}.words") for word in words_raw)
    patterns = tuple(_regex(path, pattern, f"{at}.re") for pattern in patterns_raw)
    languages = _language_entries(path, languages_raw, at)
    return ForbiddenWordGroup(
        words=words, patterns=patterns, languages=languages, title=title, message=message
    )


def _optional_string_list(path: Path, entry: dict, name: str, at: str) -> list[str]:
    """An optional list of a ``forbidden_words`` group: absent is empty;
    present, it is a non-empty list of strings."""
    values = entry.get(name, [])
    if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
        raise ConfigError(f"{path}: {at}.{name} must be a list of strings")
    if not values and name in entry:
        raise ConfigError(f"{path}: {at}.{name} must not be empty")
    return values


def _language_entries(path: Path, values: list[str], at: str) -> tuple[LanguageEntry, ...]:
    """The ``languages`` entries of one group: each read by
    :func:`md_check.languages.parse_entry`; at most one ``!`` entry — two
    forbid the union of what each forbids, nearly everything, where the
    writer meant the union of what each allows."""
    entries = []
    for index, value in enumerate(values):
        try:
            entries.append(parse_entry(value))
        except LanguageSyntaxError as err:
            raise ConfigError(f"{path}: {at}.languages[{index}]: {err}") from None
    outside = [entry for entry in entries if entry.outside]
    if len(outside) > 1:
        union = "+".join(dict.fromkeys(preset for entry in outside for preset in entry.presets))
        raise ConfigError(
            f"{path}: {at}.languages: at most one ! entry — each forbids everything outside its "
            f"presets, so two together forbid nearly all text; name the allowed presets in one "
            f"entry: !({union})"
        )
    return tuple(entries)


def _word(path: Path, word: str, where: str) -> str:
    """Reject the empty word — it matches at every position."""
    if not word:
        raise ConfigError(f"{path}: {where} must not be empty")
    return word


def _regex(path: Path, pattern: str, where: str) -> str:
    """Validate one regular-expression source: non-empty and compilable."""
    if not pattern:
        raise ConfigError(f"{path}: {where} must not be empty")
    try:
        re.compile(pattern)
    except re.error as err:
        msg = f"{path}: {where}: invalid regular expression {pattern!r}: {err}"
        raise ConfigError(msg) from err
    return pattern


def _parse_required_titles(
    path: Path, table: dict, section: Section, key: Key, where: str
) -> list[RequiredTitle]:
    """Parse and validate a required_titles array of tables."""
    raw = table[key.name]
    if not isinstance(raw, list) or not all(isinstance(entry, dict) for entry in raw):
        raise ConfigError(
            f"{path}: {where}.{key.name} must be an array of tables ([[...]] in TOML)"
        )
    titles: list[RequiredTitle] = []
    for index, entry in enumerate(raw):
        at = f"{where}.{key.name}[{index}]"
        unknown = set(entry) - {"title", "level", "parent"}
        if unknown:
            raise ConfigError(f"{path}: {at}: unknown keys {sorted(unknown)}")
        title = entry.get("title")
        if not isinstance(title, str) or not title:
            raise ConfigError(f"{path}: {at}.title must be a non-empty string")
        level = entry.get("level")
        if level is not None and (
            not isinstance(level, int) or isinstance(level, bool) or not 1 <= level <= 6
        ):
            raise ConfigError(f"{path}: {at}.level must be an integer 1-6")
        parent = entry.get("parent")
        if parent is not None and not isinstance(parent, str):
            raise ConfigError(f"{path}: {at}.parent must be a string")
        titles.append(RequiredTitle(title=title, level=level, parent=parent))
    return titles


def _parse_encoding(path: Path, table: dict, section: Section, key: Key, where: str) -> str:
    """One encoding value as configuration accepts it: :data:`ANY_VALUE`
    or a text encoding's canonical name (:func:`md_check.document.encoding_name`)."""
    value = table[key.name]
    if not isinstance(value, str):
        raise ConfigError(f"{path}: {where}.{key.name} must be a string")
    if value == ANY_VALUE:
        return value
    try:
        return encoding_name(value, mark_allowed=True)
    except ValueError as err:
        raise ConfigError(f"{path}: {where}.{key.name}: {err}") from None


def _parse_read_encodings(
    path: Path, table: dict, section: Section, key: Key, where: str
) -> list[str]:
    """The ``read_encodings`` list: the codecs a mark-less file is tried
    with, in order, each a text encoding's canonical name — the mark is
    recognized before the list is consulted, so no ``-bom`` entry means
    anything here."""
    values = _str_list(path, table, key.name, where)
    if not values:
        raise ConfigError(f"{path}: {where}.{key.name} must not be empty")
    result = []
    for index, value in enumerate(values):
        try:
            result.append(encoding_name(value, mark_allowed=False))
        except ValueError as err:
            raise ConfigError(f"{path}: {where}.{key.name}[{index}]: {err}") from None
    return result


PARSERS: dict[str, _Parse] = {
    "bool": _parse_bool,
    "int": _parse_int,
    "str": _parse_str,
    "enum": _parse_enum,
    "str-list": _parse_str_list,
    "non-empty-str-list": _parse_non_empty_str_list,
    "rule-patterns": _parse_rule_patterns,
    "severity": _parse_severity,
    "methods": _parse_methods,
    "table": _parse_table,
    "forbidden-words": _parse_forbidden_words,
    "required-titles": _parse_required_titles,
    "encoding": _parse_encoding,
    "read-encodings": _parse_read_encodings,
    "line-ending": _parse_enum,
}


def _build_markdownlint(path: Path, global_table: dict, config: Config) -> None:
    """Validate and apply the [global.markdownlint] section."""
    table = _table(path, global_table, "markdownlint", "global")
    where = "global.markdownlint"
    settings = _markdownlint_table(path, table, where)
    for key in sorted(MARKDOWNLINT_LOADING_KEYS):
        if key in settings and not isinstance(settings[key], list):
            raise ConfigError(f"{path}: {where}.{key} must be a list")
    _resolve_markdownlint_paths(settings, path.parent.resolve())
    config.markdownlint.config = {
        key: value for key, value in settings.items() if key not in MARKDOWNLINT_LOADING_KEYS
    }
    config.markdownlint.custom_rules = settings.get("customRules", [])
    config.markdownlint.module_paths = settings.get("modulePaths", [])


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
            raise ConfigError(f"{path}: {where}.{key} is reserved by md-check: {reason}")
        if key in _MARKDOWNLINT_RETIRED_KEYS:
            raise ConfigError(
                f"{path}: {where}.{key} steered the retired markdownlint-cli2 wrapper or "
                "its markdown-it parser and configures no rule"
            )
        if not loading and key in MARKDOWNLINT_LOADING_KEYS:
            raise ConfigError(
                f"{path}: {where}.{key} loads code for the whole run — "
                "declare it under [global.markdownlint]"
            )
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
            raise ConfigError(f"{path}: {where}: non-finite float is not representable in JSON")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _validate_jsonish(path, item, f"{where}[{index}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            _validate_jsonish(path, item, f"{where}.{key}")
        return
    raise ConfigError(f"{path}: {where}: {type(value).__name__} value is not representable in JSON")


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
        raise ConfigError(f"{path}: [{where}] must be a table")
    unknown = set(entry) - PER_FILE_SECTION_NAMES
    if unknown:
        raise ConfigError(
            f"{path}: {where}: unknown keys {sorted(unknown)} "
            f"(allowed: {', '.join(sorted(PER_FILE_SECTION_NAMES))})"
        )
    rules = PerFileRules()
    if "render" in entry:
        rules.render = RenderOverrides(**_read(path, entry, "render", f"{where}.render"))
    if "reference" in entry:
        values = _read(path, entry, "reference", f"{where}.reference")
        rules.reference = ReferenceOverrides(
            url_check=values.get("url_check"), url=UrlOverrides(**values.get("url", {}))
        )
    if "content" in entry:
        values = _read(path, entry, "content", f"{where}.content")
        frontmatter = values.pop("frontmatter", {})
        rules.content = ContentOverrides(
            **values,
            frontmatter_format=frontmatter.get("format"),
            frontmatter_required=frontmatter.get("required"),
        )
    if "lint" in entry:
        values = _read(path, entry, "lint", f"{where}.lint")
        rules.lint = LintOverrides(
            select=values.get("select"),
            ignore=values.get("ignore", []),
            severity=values.get("severity", {}),
        )
    if "markdownlint" in entry:
        table = entry["markdownlint"]
        if not isinstance(table, dict):
            raise ConfigError(f"{path}: {where}.markdownlint must be a table of rule settings")
        rules.markdownlint = MarkdownlintOverrides(
            config=_markdownlint_table(path, table, f"{where}.markdownlint", loading=False)
        )
    return rules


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
    """Return a sub-table, erroring when it is not a table. ``section`` is the
    TOML location of the table's parent (``global.render`` under ``[global]``,
    ``per-file."<glob>".render``); empty for a top-level section."""
    value = parent.get(name, {})
    if not isinstance(value, dict):
        where = f"{section}.{name}" if section else f"[{name}]"
        raise ConfigError(f"{path}: {where} must be a table")
    return value
