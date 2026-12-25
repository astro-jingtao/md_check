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
allowed. Each of md-check's own rules is one key of its family's table,
taking ``true``, ``false``, or a table of ``enabled`` and the rule's
options — the shape a markdownlint rule's setting has under
``[global.markdownlint]``. A file's effective settings in a family are
composed from the table's defaults, ``[global.<family>]``, and the matching
``[per-file]`` tables (:func:`merged`): the global table is the earliest
writer, each ``[per-file]`` table writes on what the earlier ones left, and
what a writer writes is read by the value's shape (:func:`_merged_value`) —
a table field by field, a list as a whole, a list in the extend form
``{ add = […] }`` as an addition. ``[global.markdownlint]`` is a
section of the table like the others: its four keys of its own are declared
and read the same way, and every other key of its tables — a markdownlint
rule's id or alias, or a tag — is read against the rule set the table
exports from the library, so a misspelled rule id, an option a rule does not
take, and a value of the wrong type stop the run when the file is read.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Hashable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from functools import partial
import math
from pathlib import Path
import re
import tomllib
from types import MappingProxyType
from typing import Any

from md_check import schema
from md_check.document.model import FRONTMATTER_DIALECTS
from md_check.document.scan import DollarMath
from md_check.document.storage import encoding_name
from md_check.finding import (
    LAYER_NAMES,
    MD_RULE_ID_RE,
    SEVERITY_VALUES,
    Finding,
    LoadedNames,
    pattern_tag,
    relevel,
    rule_admitted,
    selection_admits_layer,
)
from md_check.languages import LanguageEntry, LanguageSyntaxError, parse_entry
from md_check.schema import SECTIONS, Key, Option, Rule, Section
from md_check.util import did_you_mean, unknown_names, with_article

#: File name searched for while walking up from the working directory.
CONFIG_FILENAME = ".md-check.toml"

#: The tables that sit at the top level of the configuration file; every
#: other section of the configuration table lives under ``[global]``.
TOP_LEVEL_SECTIONS = frozenset(path for path, section in SECTIONS.items() if section.top_level)

#: Sub-tables of ``[global]`` a ``[per-file."<glob>"]`` section can carry:
#: the configuration table's per-file sections of the first level.
PER_FILE_SECTION_NAMES = frozenset(
    path for path, section in SECTIONS.items() if section.per_file and "." not in path
)

#: The first-level tables under ``[global]``: the per-file areas and ``files``.
GLOBAL_SECTION_NAMES = frozenset(
    path for path, section in SECTIONS.items() if not section.top_level and "." not in path
)

#: Keys of the markdownlint section that load code or files for the whole run
#: instead of configuring a rule: md-check resolves their paths against the
#: .md-check.toml directory and hands them to the library as its own
#: options, so they exist only under ``[global.markdownlint]``.
MARKDOWNLINT_LOADING_KEYS = frozenset(
    key.name for key in SECTIONS["markdownlint"].keys if key.global_only
)

#: Keys rejected everywhere a markdownlint table is written, each with the
#: reason md-check rejects it: md-check owns which files get linted
#: (``[global.files]``), keeps fixing under its own ``format`` command,
#: keeps per-file rule patches in one place (``[per-file]``), runs inline
#: suppression through its own ``md-check-`` directives, never needs a
#: front-matter pattern — markdownlint's built-in default strips the
#: ``---``/``+++``/``{`` block shapes md-check itself detects, the shape
#: ``[global.content] read_frontmatter_dialects`` reads — and nests no
#: ``config`` key.
_MARKDOWNLINT_RESERVED_REASONS = {
    "fix": "fixing belongs to mdc format, shaped by [format].not_format and [format].would_format",
    "globs": "file selection belongs to md-check's [global.files] section",
    "ignores": "file selection belongs to md-check's [global.files] section",
    "frontMatter": "front matter is not pattern-matched — markdownlint's built-in "
    "default covers the ---/+++/{ block shapes md-check detects via "
    "[global.content].read_frontmatter_dialects",
    "overrides": 'per-glob rule settings belong in [per-file."<glob>".markdownlint]',
    "noInlineConfig": "md-check always sets it — inline suppression is the "
    "md-check- directive family, and markdownlint's own comments are inert",
    "config": "rule settings sit directly in the markdownlint table, not under a config key",
}

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _table_at(*parts: str) -> str:
    """The header of a configuration table as the messages spell it —
    ``[global.lint]``, ``[per-file."docs/*.md".content]``, ``[format]`` — so a
    reader finds the table first; a key under it follows dotted
    (``[global.lint].ignore``)."""
    return "[" + ".".join(parts) + "]"


class ConfigError(Exception):
    """Raised when a configuration file is invalid; the CLI exits 2 with it."""


def _default(section: str, key: str) -> Any:
    """The default the configuration table gives a key — the one place a
    default is written."""
    return schema.default(section, key)


@dataclass(frozen=True)
class UrlUnreachable:
    """The effective setting of ``reference.url-unreachable``."""

    enabled: bool
    timeout_ms: int
    methods: list[str]
    bare_urls: bool


@dataclass(frozen=True)
class ForbiddenWord:
    """The effective setting of ``content.forbidden-word``."""

    enabled: bool
    ban: list[ForbiddenWordGroup]


@dataclass(frozen=True)
class ImageAltShort:
    """The effective setting of ``content.image-alt-short``."""

    enabled: bool
    min_length: int


@dataclass(frozen=True)
class FrontmatterMissingKey:
    """The effective setting of ``content.frontmatter-missing-key``."""

    enabled: bool
    required: list[str]


@dataclass(frozen=True)
class FrontmatterDialect:
    """The effective setting of ``content.frontmatter-dialect``:
    ``expected`` is the dialect every frontmatter block is stored in —
    a storage convention like ``encoding_mismatch.expected``."""

    enabled: bool
    expected: str


@dataclass(frozen=True)
class RequiredTitleRule:
    """The effective setting of ``content.required-title``."""

    enabled: bool
    headings: list[RequiredTitle]


@dataclass(frozen=True)
class EncodingMismatch:
    """The effective setting of ``content.encoding-mismatch``."""

    enabled: bool
    expected: str


@dataclass(frozen=True)
class LineEndingMismatch:
    """The effective setting of ``content.line-ending-mismatch``."""

    enabled: bool
    expected: str


@dataclass(frozen=True)
class RenderSettings:
    """The render settings one file runs under: every rule's state, the
    inline ``$`` pairing grammar, and whether ``\\(…\\)``/``\\[…\\]`` are math."""

    fence_unclosed: bool
    math_adjacency: bool
    math_delimiters: bool
    latex_delimiters: bool
    math_invalid: bool
    mermaid_invalid: bool
    dollar_math: DollarMath
    latex_delimiters_syntax: str


@dataclass(frozen=True)
class ReferenceSettings:
    """The reference settings one file runs under: every rule's state and
    the URL check's parameters."""

    link_missing: bool
    anchor_missing: bool
    slug_collision: bool
    path_case_mismatch: bool
    url_unreachable: UrlUnreachable
    mailto_invalid: bool


@dataclass(frozen=True)
class ContentSettings:
    """The content settings one file runs under.

    ``read_encodings`` and ``read_frontmatter_dialects`` say how md-check reads a
    file — its bytes, and its frontmatter block — and are no rule. The
    storage conventions (``encoding_mismatch.expected``,
    ``line_ending_mismatch.expected``, ``frontmatter_dialect.expected``) are
    the check's: whether ``mdc format`` converts a file or rewrites a block
    the rule reports is ``[format]``'s decision (``not_format``), on by
    default.
    """

    forbidden_word: ForbiddenWord
    image_alt_short: ImageAltShort
    cjk_latin_spacing: bool
    directive_misplaced: bool
    paragraph_multiline: bool
    frontmatter_invalid: bool
    frontmatter_dialect: FrontmatterDialect
    frontmatter_missing_key: FrontmatterMissingKey
    required_title: RequiredTitleRule
    encoding_mismatch: EncodingMismatch
    line_ending_mismatch: LineEndingMismatch
    read_frontmatter_dialects: list[str]
    read_encodings: list[str]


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
    """One entry of ``forbidden_word.ban``: words, patterns, and language
    entries sharing a scope and a message.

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
class MarkdownlintConfig:
    """The markdownlint rule set's settings (``[global.markdownlint]``).

    The table is markdownlint's rule configuration written as TOML, read
    through the rule set the configuration table exports from the library:
    a rule's id or alias keys its setting — ``true``, ``false``, or a table
    of ``enabled`` and the options the rule takes, each checked against the
    name, type, allowed strings, and bounds the library's schema declares; a
    tag keys the state of every rule carrying it (``true`` or ``false``).
    markdownlint's own severity vocabulary (``"error"``/``"warning"`` for a
    rule or for ``default``, a ``severity`` entry) is rejected — a rule's
    level is ``[global.lint.severity]``'s to set. A key naming no built-in
    rule, alias, or tag stops the run when the file is read, unless
    ``customRules`` loads modules: a custom rule's names are known only once
    the rules load, so its settings are judged there. ``config`` holds the
    table as written — the rule settings, ``default``, and ``extends``.
    The two loading keys configure no rule: ``custom_rules`` (custom rule
    modules) and ``module_paths`` (directories module references resolve
    from); their relative paths resolve against the directory of the
    .md-check.toml they came from — also the anchor module references
    resolve from at lint time. This table is the rule set's one
    configuration source: ``.markdownlint*`` files are not read, only warned
    about when discovered. Keys steering file discovery, fixing, per-file
    patching, or inline comments are reserved and rejected at load time
    (``noInlineConfig`` among them — md-check always runs markdownlint's
    inline comments off and governs suppression itself, through ``md-check-``
    directives), and values must be JSON-representable.
    """

    config: dict = field(default_factory=dict)
    custom_rules: list = field(default_factory=list)
    module_paths: list = field(default_factory=list)


@dataclass
class MarkdownlintOverrides:
    """Per-file markdownlint rule settings — ``[per-file."<glob>".markdownlint]``.

    The table holds the same keys ``[global.markdownlint]`` does, minus the
    two that load code for the whole run. It is read after the global table,
    not flattened onto it (:func:`markdownlint_layers`).
    """

    config: dict = field(default_factory=dict)


@dataclass
class PerFileRules:
    """One ``[per-file."<glob>"]`` section's tables, as each was read.

    ``render``, ``reference``, ``content``, and ``lint`` hold the keys the
    section wrote, as trees (a rule's: ``enabled`` and the options it names;
    a list's: the list, or ``{"add": […]}`` where the file wrote the extend
    form); the table's defaults fill what it left out when a file's
    effective settings are composed (:func:`merged`). Sections apply
    cumulatively: every section whose glob matches a file contributes, a
    later one onto what the earlier ones left.
    """

    render: dict | None = None
    reference: dict | None = None
    content: dict | None = None
    lint: dict | None = None
    markdownlint: MarkdownlintOverrides | None = None


@dataclass
class Config:
    """The configuration as the file wrote it.

    ``source`` is the config file these settings came from (None when
    md-check fell back to built-in defaults). It anchors the paths and globs
    a config file carries, and the markdownlint shim's module-resolution
    anchor directory. ``render``, ``reference``, ``content``, and ``lint``
    hold the keys ``[global.<area>]`` wrote, as trees; a file's effective
    settings are composed from them, the table's defaults, and the per-file
    sections (:func:`merged`).
    """

    source: Path | None = None
    runtime: RuntimeConfig = field(default_factory=RuntimeConfig)
    format: FormatConfig = field(default_factory=FormatConfig)
    files: FilesConfig = field(default_factory=FilesConfig)
    render: dict = field(default_factory=dict)
    reference: dict = field(default_factory=dict)
    content: dict = field(default_factory=dict)
    lint: dict = field(default_factory=dict)
    markdownlint: MarkdownlintConfig = field(default_factory=MarkdownlintConfig)
    per_file: dict[str, PerFileRules] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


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


def matching_sections(
    file: str, per_file: dict[str, PerFileRules]
) -> list[tuple[str, PerFileRules]]:
    """Every per-file section whose glob selects this file, in config order,
    as ``(glob, section)``.

    A glob matches when it fnmatches any spelling of the path: as reported
    (POSIX-normalized), absolute, or relative to the working directory —
    case-sensitively on every platform, so a pattern means the same thing
    on Windows and on POSIX. ``*`` crosses ``/``, as in ``[global.files]
    exclude``. Shared by every consumer of per-file settings, so they all
    agree on which sections govern a file.
    """
    if not per_file:
        return []
    candidates = _glob_candidates(file)
    return [
        (pattern, entry)
        for pattern, entry in per_file.items()
        if any(fnmatchcase(candidate, pattern) for candidate in candidates)
    ]


def _glob_candidates(file: str) -> list[str]:
    """The path spellings a per-file glob matches against."""
    resolved = Path(file).resolve()
    candidates = [file.replace("\\", "/"), resolved.as_posix()]
    with suppress(ValueError):
        candidates.append(resolved.relative_to(Path.cwd()).as_posix())
    return candidates


def effective_lint(config: Config, file: str) -> EffectiveLint:
    """The rule handling one file runs under (:func:`merged`): the global
    table, then each matching ``[per-file]`` table in config order — a
    ``select`` or ``ignore`` list written plain replaces the earlier one,
    ``{ add = […] }`` extends it, and each ``severity`` rule id replaces its
    own level. The ``select`` list so composed is judged again: ``all``
    stands alone.
    """
    tree = merged(config, "lint", file)
    select = tree["select"]
    if "all" in select and len(select) > 1:
        writers = [_table_at("global", "lint")] + [
            _table_at(f'per-file."{glob}"', "lint")
            for glob, entry in matching_sections(file, config.per_file)
            if entry.lint is not None and "select" in entry.lint
        ]
        msg = (
            f'{_at(config)}{file}: select cannot combine "all" with other patterns '
            f"({', '.join(writers)} write it); a list written plain replaces the "
            "earlier one, { add = […] } extends it"
        )
        raise ConfigError(msg)
    return EffectiveLint(select, tree["ignore"], dict(tree["severity"]))


def _at(config: Config) -> str:
    """The config file's name as a message prefix; empty for built-in defaults."""
    return f"{config.source}: " if config.source is not None else ""


@dataclass(frozen=True)
class MarkdownlintLayer:
    """One markdownlint table a file's rule configuration is read from:
    the table as written, and the name its entries are reported under — the
    table's header (:func:`_table_at`) for the configuration file's tables,
    the file's path for an ``extends`` file."""

    name: str
    table: dict


#: The name ``[global.markdownlint]``'s entries are reported under.
GLOBAL_MARKDOWNLINT = "[global.markdownlint]"


def markdownlint_tables(config: Config) -> list[MarkdownlintLayer]:
    """Every markdownlint table of the configuration: ``[global.markdownlint]``
    and each per-file ``markdownlint`` table, each under the name its
    entries are reported as."""
    layers = [MarkdownlintLayer(GLOBAL_MARKDOWNLINT, config.markdownlint.config)]
    for glob, entry in config.per_file.items():
        if entry.markdownlint is not None:
            layers.append(
                MarkdownlintLayer(
                    _table_at(f'per-file."{glob}"', "markdownlint"), entry.markdownlint.config
                )
            )
    return layers


def markdownlint_layers(config: Config, file: str) -> list[MarkdownlintLayer]:
    """The markdownlint tables one file's rule configuration is read from,
    in reading order: ``[global.markdownlint]``, then every matching per-file
    ``markdownlint`` table in config order.

    The tables are handed over as they are written, never flattened into
    one: a rule's state and options are read from the entries naming it in
    this order (:mod:`md_check.providers.external.markdownlint`), and a later
    entry's existence says nothing about an earlier one's — an options
    table that finds its rule off stays unused.
    """
    tables = {layer.name: layer for layer in markdownlint_tables(config)}
    layers = [tables[GLOBAL_MARKDOWNLINT]]
    for glob, entry in matching_sections(file, config.per_file):
        if entry.markdownlint is not None:
            layers.append(tables[_table_at(f'per-file."{glob}"', "markdownlint")])
    return layers


def merged_global(config: Config, area: str) -> dict:
    """What ``[global.<area>]`` writes, on the table's defaults: the tree a
    ``[per-file]`` table acts on, and the settings of a file no ``[per-file]``
    table selects."""
    return overlay(schema.defaults(area), getattr(config, area))


def merged(config: Config, area: str, file: str) -> dict:
    """The settings one file runs under in one area, as a tree.

    The tree starts from the table's defaults, then takes what
    ``[global.<area>]`` writes, then what each ``[per-file."<glob>".<area>]``
    table whose glob selects the file writes, in the order the sections
    appear in the configuration file — the global table is the earliest
    writer, a later writer acts on what the earlier ones left, exactly as a
    per-file table acts on the global one (:func:`overlay`).
    """
    tree = merged_global(config, area)
    for _, entry in matching_sections(file, config.per_file):
        written = getattr(entry, area)
        if written is not None:
            tree = overlay(tree, written)
    return tree


def overlay(earlier: dict, later: dict) -> dict:
    """The later writer's table applied onto the earlier one's. Each key the
    later one writes acts on the earlier value by the value's shape
    (:func:`_merged_value`)."""
    result = dict(earlier)
    for name, value in later.items():
        result[name] = _merged_value(result.get(name), value)
    return result


def _merged_value(earlier: object, later: object) -> object:
    """The later writer's value applied onto the earlier one's, by shape: a
    table is written field by field, so an option or a state left out keeps
    its value; a list written plain replaces the earlier list as a whole;
    the extend form ``{ add = […] }`` appends to it; anything else replaces.
    """
    if is_add(later):
        base = earlier if isinstance(earlier, list) else []
        return [*base, *later[_ADD]]
    if isinstance(earlier, dict) and isinstance(later, dict):
        return overlay(earlier, later)
    return later


@dataclass
class RuleState:
    """One rule's state as the writers of its setting are read in order —
    the fold every rule configuration is resolved by (:mod:`md_check.providers.external.markdownlint`
    for markdownlint's tables; :func:`own_options_while_off` for md-check's own rules).

    A rule is on until a writer turns it off and stays off until one turns
    it back on explicitly. A writer's value acts by its shape (:meth:`write`):
    a boolean writes the state alone, a table writes its options option by
    option and the state when it names ``enabled``, and a table of options
    alone leaves the state as it is — given to a rule that is off, its
    options go unused, and the writer is remembered (``given``) with the
    writer and the entry that turned the rule off (``off_since``).
    """

    on: bool
    switched: bool = False
    options: dict[str, Any] = field(default_factory=dict)
    off_since: tuple[str, str] | None = None
    given: str | None = None

    def write(
        self,
        value: object,
        where: str,
        key: str,
        defaults: Mapping[str, Any] = MappingProxyType({}),
        extendable: Collection[str] = (),
    ) -> None:
        """One writer's value for the setting: ``where`` names the writer (its
        table), ``key`` the entry as written. An option among ``extendable``
        takes the extend form ``{ add = […] }``, which appends to the option
        read so far — its base is ``defaults``' value for it when no writer
        wrote the option."""
        if not isinstance(value, dict):
            self._switch(bool(value), where, f"{key} = {_state_word(value)}")
            return
        enabled: object = None
        for option, item in value.items():
            if option == "enabled":
                enabled = item
            elif is_add(item) and option in extendable:
                base = self.options.get(option, defaults.get(option))
                self.options[option] = [*(base if isinstance(base, list) else []), *item[_ADD]]
            else:
                self.options[option] = item
        if enabled is not None:
            self._switch(bool(enabled), where, f"{key} = {{ enabled = {_state_word(enabled)} }}")
        elif not self.on:
            self.given = where

    def default(self, on: bool, where: str) -> None:
        """A writer's ``default`` for a rule no entry switched yet: the state
        every such rule takes, off under the entry ``default = false``."""
        if self.switched:
            return
        self.on = on
        self.off_since = None if on else (where, "default = false")
        if on:
            self.given = None

    def _switch(self, on: bool, where: str, because: str) -> None:
        self.on = on
        self.switched = True
        self.given = None
        self.off_since = None if on else (where, because)


def _state_word(value: object) -> str:
    """A state as the messages spell it, the way a configuration file does."""
    return "true" if value else "false"


@dataclass(frozen=True)
class OptionsWhileOff:
    """A rule an entry gave options while it was off: the rule, the writer
    that gave them (``given``), and the writer and the entry that turned the
    rule off (``cause``, ``because``)."""

    rule: str
    given: str
    cause: str
    because: str

    def message(self) -> str:
        """The warning line that reports it."""
        return (
            f"warning: {self.given}: {self.rule} is given options but stays off — "
            f"{self.cause} turns it off ({self.because}); add enabled = true to its "
            "table, or drop the options"
        )


#: The configuration areas whose keys include md-check's own rules, in layer order.
OWN_RULE_AREAS = ("render", "reference", "content")


def own_options_while_off(
    config: Config, file: str, *, areas: Iterable[str] = OWN_RULE_AREAS
) -> list[OptionsWhileOff]:
    """Own rules given options while off for ``file``.

    Each own rule starts from the configuration table's default state and
    folds ``[global.<area>]`` followed by each matching
    ``[per-file."<glob>".<area>]`` table through :class:`RuleState` — the
    same state machine markdownlint's tables use. A settings table without
    ``enabled`` leaves the rule off and is reported; a later writer turning
    the rule back on clears the report because those options then run.
    """
    unused: list[OptionsWhileOff] = []
    matched = matching_sections(file, config.per_file)
    for area in areas:
        spec = SECTIONS[area]
        layers: list[tuple[str, dict]] = [(_table_at("global", area), getattr(config, area))]
        for glob, entry in matched:
            written = getattr(entry, area)
            if written is not None:
                layers.append((_table_at(f'per-file."{glob}"', area), written))
        defaults = schema.defaults(area)
        for key in spec.keys:
            if key.kind != "rule":
                continue
            default_on = defaults[key.name]["enabled"]
            state = RuleState(
                default_on,
                off_since=None if default_on else ("the default", f"{key.name} = false"),
            )
            for where, table in layers:
                if key.name not in table:
                    continue
                written = table[key.name]
                value = (
                    written["enabled"]
                    if isinstance(written, dict) and list(written) == ["enabled"]
                    else written
                )
                state.write(value, where, key.name)
            if state.given is not None and state.off_since is not None:
                unused.append(
                    OptionsWhileOff(key.name, state.given, state.off_since[0], state.off_since[1])
                )
    return unused


def warn_own_options_while_off(
    config: Config,
    files: Iterable[str],
    notify: Callable[[str], None],
    *,
    areas: Iterable[str] = OWN_RULE_AREAS,
) -> None:
    """Emit each distinct own-rule options-while-off warning once across ``files``,
    skipping areas each file's effective selection excludes."""
    candidates = tuple(areas)
    warned: set[str] = set()
    for file in files:
        lint = effective_lint(config, file)
        active = tuple(
            area for area in candidates if selection_admits_layer(lint.select, lint.ignore, area)
        )
        for entry in own_options_while_off(config, file, areas=active):
            text = entry.message()
            if text not in warned:
                warned.add(text)
                notify(text)


def effective_render(config: Config, file: str) -> RenderSettings:
    """The render settings one file runs under."""
    tree = merged(config, "render", file)
    return RenderSettings(
        fence_unclosed=tree["fence_unclosed"]["enabled"],
        math_adjacency=tree["math_adjacency"]["enabled"],
        math_delimiters=tree["math_delimiters"]["enabled"],
        latex_delimiters=tree["latex_delimiters"]["enabled"],
        math_invalid=tree["math_invalid"]["enabled"],
        mermaid_invalid=tree["mermaid_invalid"]["enabled"],
        dollar_math=DollarMath(
            allow_space=tree["dollar_math"]["allow_space"],
            allow_digits=tree["dollar_math"]["allow_digits"],
            double_display=tree["dollar_math"]["inline_double_dollar"] == "display",
        ),
        latex_delimiters_syntax=tree["latex_delimiters_syntax"],
    )


def effective_reference(config: Config, file: str) -> ReferenceSettings:
    """The reference settings one file runs under."""
    tree = merged(config, "reference", file)
    return ReferenceSettings(
        link_missing=tree["link_missing"]["enabled"],
        anchor_missing=tree["anchor_missing"]["enabled"],
        slug_collision=tree["slug_collision"]["enabled"],
        path_case_mismatch=tree["path_case_mismatch"]["enabled"],
        url_unreachable=UrlUnreachable(**tree["url_unreachable"]),
        mailto_invalid=tree["mailto_invalid"]["enabled"],
    )


def effective_content(config: Config, file: str) -> ContentSettings:
    """The content settings one file runs under."""
    tree = merged(config, "content", file)
    return ContentSettings(
        forbidden_word=ForbiddenWord(**tree["forbidden_word"]),
        image_alt_short=ImageAltShort(**tree["image_alt_short"]),
        cjk_latin_spacing=tree["cjk_latin_spacing"]["enabled"],
        directive_misplaced=tree["directive_misplaced"]["enabled"],
        paragraph_multiline=tree["paragraph_multiline"]["enabled"],
        frontmatter_invalid=tree["frontmatter_invalid"]["enabled"],
        frontmatter_dialect=FrontmatterDialect(**tree["frontmatter_dialect"]),
        frontmatter_missing_key=FrontmatterMissingKey(**tree["frontmatter_missing_key"]),
        required_title=RequiredTitleRule(**tree["required_title"]),
        encoding_mismatch=EncodingMismatch(**tree["encoding_mismatch"]),
        line_ending_mismatch=LineEndingMismatch(**tree["line_ending_mismatch"]),
        read_frontmatter_dialects=list(tree["read_frontmatter_dialects"]),
        read_encodings=list(tree["read_encodings"]),
    )


def apply_lint_handling(
    findings: list[Finding],
    config: Config,
    *,
    loaded: LoadedNames | None = None,
) -> list[Finding]:
    """Filter findings by global and per-file selection, then re-level.

    Selection runs per file: a file whose matching per-file section sets
    ``select`` runs under that list instead of the global one, while
    ``ignore`` patterns accumulate on top of the global list. Severity
    comes from the global table overlaid by matching per-file tables.
    """
    effective: dict[str, tuple[EffectiveLint, dict[str, str]]] = {}
    result: list[Finding] = []
    for original in findings:
        cached = effective.get(original.file)
        if cached is None:
            rules = effective_lint(config, original.file)
            cached = (rules, _effective_severity(rules.severity, loaded))
            effective[original.file] = cached
        rules, levels = cached
        if not rule_admitted(original.rule, rules.select, rules.ignore, loaded=loaded):
            continue
        override = levels.get(original.rule)
        finding = original
        if override is not None:
            finding = relevel(original, override)
        result.append(finding)
    return sorted(result, key=lambda f: (f.file, f.line, f.rule))


def _effective_severity(severity: dict[str, str], loaded: LoadedNames | None) -> dict[str, str]:
    """Expand the tags and aliases of loaded custom rules in ``severity`` in
    insertion order: a key naming one re-levels every rule id it denotes."""
    if loaded is None or not (loaded.tags or loaded.aliases):
        return severity
    ml_prefix = f"{schema.MARKDOWNLINT_LAYER}."
    expanded: dict[str, str] = {}
    for key, level in severity.items():
        expanded[key] = level
        if not key.startswith(ml_prefix):
            continue
        name = key.removeprefix(ml_prefix)
        for custom_id in (
            *loaded.tags.get(name, ()),
            *((loaded.aliases[name],) if name in loaded.aliases else ()),
        ):
            expanded[f"{ml_prefix}{custom_id}"] = level
    return expanded


# ---------------------------------------------------------------------------
# Reading a file through the configuration table
# ---------------------------------------------------------------------------

_Parse = Callable[[Path, dict, Section, Key, str], object]

#: The kinds whose parser also learns whether custom rules are loaded
#: (``has_custom``, the argument after ``where``): a rule pattern and a
#: severity key may then name a rule the table does not know.
RULE_NAMING_KINDS = frozenset({"rule-patterns", "severity"})


def _build(path: Path, raw: dict) -> Config:
    """Map a parsed TOML dict onto Config with strict value validation."""
    if not isinstance(raw, dict):
        msg = f"{path}: config root must be a table"
        raise ConfigError(msg)
    allowed = TOP_LEVEL_SECTIONS | {"global", "per-file"}
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise ConfigError(f"{path}: {unknown_names('config sections', unknown, allowed)}")
    config = Config()
    config.source = path
    global_table = _table(path, raw, "global")
    # Whether custom rules are loaded decides what may name a rule the table
    # does not know: a rule pattern under markdownlint, or a key of a
    # markdownlint table. A customRules value that is not a list is left for
    # the section's own reader to reject.
    custom_rules = _table(path, global_table, "markdownlint", _table_at("global")).get(
        "customRules", []
    )
    has_custom = not isinstance(custom_rules, list) or bool(custom_rules)
    warnings = config.warnings
    _apply(config.runtime, _read(path, raw, "runtime", warnings=warnings))
    _apply(config.format, _read(path, raw, "format", has_custom=has_custom, warnings=warnings))
    unknown = sorted(set(global_table) - GLOBAL_SECTION_NAMES)
    if unknown:
        raise ConfigError(
            f"{path}: {_table_at('global')}: "
            f"{unknown_names('sections', unknown, GLOBAL_SECTION_NAMES)}"
        )
    _apply(config.files, _read(path, global_table, "files", warnings=warnings))
    for area in ("render", "reference", "content", "lint"):
        setattr(
            config, area, _read(path, global_table, area, has_custom=has_custom, warnings=warnings)
        )
    _apply_markdownlint(
        config.markdownlint,
        _read(path, global_table, "markdownlint", has_custom=has_custom, warnings=warnings),
    )
    per_file = _table(path, raw, "per-file")
    if not isinstance(per_file, dict):
        msg = f"{path}: {_table_at('per-file')} must be a table of per-glob tables"
        raise ConfigError(msg)
    for glob, entry in per_file.items():
        config.per_file[glob] = _per_file_section(path, glob, entry, has_custom, warnings)
    return config


def _read(
    path: Path,
    parent: dict,
    section: str,
    where: str | None = None,
    *,
    has_custom: bool = False,
    warnings: list[str] | None = None,
) -> dict[str, object]:
    """The values a file's table carries for ``section`` of the configuration
    table: one per key present, each validated by its parser. A key the
    table does not list stops the run naming the keys that are allowed —
    unless the section is open (``[global.markdownlint]``), when every
    further key is read against the rule set instead (:func:`_read_markdownlint_key`,
    with ``has_custom`` telling whether custom rules are loaded). A key
    marked global-only is rejected under ``[per-file]``. ``where`` is the
    path of a per-file section (``per-file."<glob>".render``) — the messages
    name its header; a global table is located by its own path."""
    spec = SECTIONS[section]
    header = where or (spec.path if spec.path in TOP_LEVEL_SECTIONS else f"global.{spec.path}")
    location = _table_at(header)
    enclosing = _parent_of(header)
    table = _table(
        path, parent, spec.path.rsplit(".", 1)[-1], _table_at(enclosing) if enclosing else ""
    )
    known = {key.name for key in spec.keys}
    unknown = [name for name in table if name not in known]
    if unknown and spec.open is None:
        raise ConfigError(f"{path}: {location}: {unknown_names('keys', sorted(unknown), known)}")
    for key in spec.keys:
        if key.global_only and where is not None and key.name in table:
            msg = (
                f"{path}: {location}.{key.name} loads code for the whole run — "
                f"declare it under {_table_at('global', spec.path)}"
            )
            raise ConfigError(msg)
    values = {}
    for key in spec.keys:
        if key.name not in table:
            continue
        values[key.name] = _parse_key(
            path,
            table,
            spec,
            key,
            location,
            has_custom=has_custom,
            display=f"{location}.{key.name}",
            warnings=warnings,
        )
    if unknown:
        read_key = OPEN_READERS[spec.open]
        values.update((name, read_key(path, table, name, location, has_custom)) for name in unknown)
    if spec.open == "markdownlint" and warnings is not None:
        _warn_markdownlint_duplicates(location, table, warnings)
    return values


def _parent_of(header: str) -> str:
    """The header of the table enclosing ``header``, unbracketed as ``header``
    is; empty for a top-level table. The last dot separates a table from the
    one under it — a glob's dots sit inside its quotes, before that one."""
    return header.rsplit(".", 1)[0] if "." in header else ""


def _apply(target: object, values: dict[str, object]) -> None:
    """Set each present value on ``target``; a dataclass field goes by its key's name."""
    for name, value in values.items():
        setattr(target, name, value)


def _parse_key(
    path: Path,
    table: dict,
    section: Section,
    key: Key,
    where: str,
    *,
    has_custom: bool,
    display: str = "",
    warnings: list[str] | None = None,
) -> object:
    """One present key, read by the parser its kind names. A key of a list
    kind written as the extend form ``{ add = […] }`` is read as that form:
    the inner list is validated like a plain one, and the value merges as an
    extension of the list an earlier writer left (:func:`_merged_value`)."""
    parser = PARSERS[key.kind]
    naming = {"has_custom": has_custom} if key.kind in RULE_NAMING_KINDS else {}
    value = table[key.name]
    label = display or f"{where}.{key.name}"
    if key.kind in ("rule", "table"):
        return _parse_setting(
            path,
            table,
            section,
            key,
            where,
            rule=key.kind == "rule",
            display=label,
            warnings=warnings,
        )
    if key.kind in LIST_KINDS and is_add(value):
        parsed_items = parser(path, {key.name: value[_ADD]}, section, key, where, **naming)
        if warnings is not None:
            _warn_list_duplicates(key.kind, label, value[_ADD], parsed_items, warnings)
        return {_ADD: parsed_items}
    parsed = parser(path, table, section, key, where, **naming)
    if warnings is not None:
        if key.kind == "severity":
            _warn_severity_duplicates(f"{where}.{key.name}", value, warnings)
        elif key.kind in LIST_KINDS:
            _warn_list_duplicates(key.kind, label, value, parsed, warnings)
    return parsed


#: The kinds whose value is a list. A later writer's plain list replaces the
#: earlier one as a whole; the extend form ``{ add = […] }`` appends to it.
LIST_KINDS = frozenset(
    {
        "str-list",
        "rule-patterns",
        "methods",
        "frontmatter-dialects",
        "forbidden-words",
        "required-titles",
        "read-encodings",
        "markdownlint-extends",
        "module-refs",
        "file-refs",
    }
)

#: The one key of the extend form of a list value.
_ADD = "add"


def is_add(value: object) -> bool:
    """Whether ``value`` is the extend form of a list: a table whose only key
    is ``add``, naming a list."""
    return isinstance(value, dict) and list(value) == [_ADD] and isinstance(value[_ADD], list)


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


def _literal_spellings(key: Key) -> list[str]:
    """The literal spellings the table lists for a key — its enum."""
    return [item.spelling for item in key.allowed if not item.placeholder]


def _parse_enum(path: Path, table: dict, section: Section, key: Key, where: str) -> str:
    """A string out of the literal spellings the table lists for the key."""
    value = _parse_str(path, table, section, key, where)
    allowed = _literal_spellings(key)
    if value not in allowed:
        raise ConfigError(
            f"{path}: {where}.{key.name}: {value!r} is not one of {sorted(allowed)}"
            f"{did_you_mean(value, allowed)}"
        )
    return value


def _parse_rule_patterns(
    path: Path, table: dict, section: Section, key: Key, where: str, *, has_custom: bool = False
) -> list[str]:
    """A rule-pattern list (``select``/``ignore``/``would_format``/``not_format``):
    non-empty patterns, ``all`` alone, and each pattern naming a rule the
    configuration table knows — a rule id under a real layer, a markdownlint
    rule's id, a layer. ``lintt.MD013``, the retired ``lint``, ``lint.MD013``,
    and a misspelled id are configuration errors, not silently dead patterns;
    with ``customRules`` loaded, a name under markdownlint may be a custom
    rule's."""
    patterns = _str_list(path, table, key.name, where)
    if any(not pattern.strip() for pattern in patterns):
        raise ConfigError(f"{path}: {where}.{key.name} patterns must be non-empty strings")
    if "all" in patterns and len(patterns) > 1:
        raise ConfigError(
            f'{path}: {where}.{key.name} = ["all"] cannot be combined with other patterns'
        )
    for pattern in patterns:
        _check_pattern(path, pattern, f"{where}.{key.name}", has_custom)
    return patterns


def _layer_of_pattern(pattern: str) -> str | None:
    """The layer a rule pattern names as a whole: its name, with or without
    the trailing dot; None for any other spelling."""
    name = pattern.removesuffix(".")
    return name if name in LAYER_NAMES else None


def _check_pattern(
    path: Path, pattern: str, where: str, has_custom: bool, loaded: LoadedNames | None = None
) -> None:
    """Reject a rule pattern that addresses no rule: an unknown layer, an id
    no rule of its layer carries, or a bare word that is neither ``all``, a
    layer, one md-check rule's name, a markdownlint rule's id, alias, nor
    tag. A bare name is unambiguous: a name two of md-check's rules share,
    or an own rule and a markdownlint alias or tag share, is rejected naming
    both. An id, alias, or tag under markdownlint that names no built-in
    rule stands when custom rules are loaded — it may be theirs — or when
    ``loaded`` names it: :func:`verify_rule_patterns` judges the file again
    once the rules have loaded."""
    if pattern == "all" or _layer_of_pattern(pattern) is not None:
        return
    if "." in pattern:
        _check_qualified_pattern(path, pattern, where, has_custom, loaded)
        return
    if MD_RULE_ID_RE.fullmatch(pattern):
        _check_markdownlint_rule(path, pattern, pattern, where, has_custom=False, loaded=loaded)
        return
    _check_bare_pattern(path, pattern, where, has_custom, loaded)


def _check_qualified_pattern(
    path: Path, pattern: str, where: str, has_custom: bool, loaded: LoadedNames | None = None
) -> None:
    """Validate a ``<layer>.<name>`` rule pattern."""
    layer, name = pattern.split(".", 1)
    if layer not in LAYER_NAMES:
        raise ConfigError(
            f"{path}: {where}: {pattern!r} names unknown layer {layer!r} "
            f"(layers: {', '.join(LAYER_NAMES)}){did_you_mean(layer, LAYER_NAMES)}"
        )
    if layer == schema.MARKDOWNLINT_LAYER:
        _check_markdownlint_rule(path, pattern, name, where, has_custom=has_custom, loaded=loaded)
    elif pattern not in schema.OWN_RULES_BY_LAYER[layer]:
        names = [rule_id.split(".", 1)[1] for rule_id in schema.OWN_RULES_BY_LAYER[layer]]
        msg = f"{path}: {where}: {pattern!r} names no {layer} rule{did_you_mean(name, names)}"
        raise ConfigError(msg)


def _loaded_name(name: str, loaded: LoadedNames | None) -> bool:
    """Whether ``name`` is a loaded custom rule's primary name, alias, or tag."""
    return loaded is not None and (
        name in loaded.rules or name in loaded.aliases or name in loaded.tags
    )


def _check_bare_pattern(
    path: Path, pattern: str, where: str, has_custom: bool, loaded: LoadedNames | None = None
) -> None:
    """Validate a bare word rule pattern (own rule name, alias, tag, or custom rule)."""
    own = schema.OWN_RULES_BY_NAME.get(pattern, [])
    kind = (
        "alias"
        if pattern in schema.MARKDOWNLINT_ALIASES
        else "tag"
        if pattern in schema.MARKDOWNLINT_TAGS
        else None
    )
    if own and kind is not None:
        msg = (
            f"{path}: {where}: {pattern!r} names {' and '.join(own)} and markdownlint {kind} "
            f"{pattern!r} — write the full rule id or {schema.MARKDOWNLINT_LAYER}.{pattern}"
        )
        raise ConfigError(msg)
    if len(own) > 1:
        msg = (
            f"{path}: {where}: {pattern!r} names {' and '.join(own)} — a bare name must "
            "name one rule; write the rule id"
        )
        raise ConfigError(msg)
    if own or kind is not None or has_custom or _loaded_name(pattern, loaded):
        return
    raise ConfigError(
        f"{path}: {where}: {pattern!r} is not a rule pattern (a rule id <layer>.<name>, "
        "a rule's bare name such as forbidden-word or MD013, a markdownlint alias such as "
        f"line-length, a markdownlint tag such as whitespace, a layer — {', '.join(LAYER_NAMES)} — or all)"
        f"{did_you_mean(pattern, _pattern_vocabulary(loaded))}"
    )


def _pattern_vocabulary(loaded: LoadedNames | None) -> list[str]:
    """Every name a rule pattern can be: the built-in ones and the loaded
    custom rules'."""
    custom = [] if loaded is None else [*loaded.rules, *loaded.aliases, *loaded.tags]
    return [*schema.OWN_RULES_BY_NAME, *schema.MARKDOWNLINT_VOCABULARY, *LAYER_NAMES, *custom]


def _check_markdownlint_rule(
    path: Path,
    pattern: str,
    name: str,
    where: str,
    *,
    has_custom: bool,
    loaded: LoadedNames | None = None,
) -> None:
    """Reject ``pattern``, whose ``name`` under the markdownlint layer is
    neither a built-in rule id as a finding carries it, nor a built-in
    alias, nor a built-in tag: unknown, or a case variant of one. A custom
    rule's name, alias, or tag passes when custom rules are loaded — or
    when ``loaded`` carries it."""
    if (
        has_custom
        or name in schema.MARKDOWNLINT_RULES
        or name in schema.MARKDOWNLINT_ALIASES
        or name in schema.MARKDOWNLINT_TAGS
        or _loaded_name(name, loaded)
    ):
        return
    rule = schema.rule_canonical(name)
    if rule is not None:
        msg = (
            f"{path}: {where}: {pattern!r} names no markdownlint rule as its findings carry it"
            f" — did you mean {schema.MARKDOWNLINT_LAYER}.{rule}?"
        )
    elif (canon := schema.tag_canonical(name)) is not None:
        msg = (
            f"{path}: {where}: {pattern!r} names no markdownlint tag as spelled"
            f" — did you mean {schema.MARKDOWNLINT_LAYER}.{canon}?"
        )
    elif (canon := schema.alias_canonical(name)) is not None:
        msg = (
            f"{path}: {where}: {pattern!r} names no markdownlint alias as spelled"
            f" — did you mean {schema.MARKDOWNLINT_LAYER}.{canon}?"
        )
    else:
        custom = [] if loaded is None else [*loaded.rules, *loaded.aliases, *loaded.tags]
        msg = (
            f"{path}: {where}: {pattern!r} names no markdownlint rule, alias, or tag"
            f"{did_you_mean(name, [*schema.MARKDOWNLINT_VOCABULARY, *custom])}"
        )
    raise ConfigError(msg)


def verify_rule_patterns(config: Config, loaded: LoadedNames) -> None:
    """Judge every rule pattern of the configuration against the custom rules
    as loaded — the second half of the reading-time check.

    A bare word, or a name under markdownlint, that no built-in rule carries
    stands when the file is read, because a custom rule may carry it; once
    ``customRules`` has loaded its modules, one that still names nothing is
    a misspelling and stops the run, naming its place and the nearest
    spelling. A severity key is judged as the rule id it was read as: a
    custom rule's name or tag under ``markdownlint.``.
    """
    if config.source is None:
        return
    path = config.source
    for key in ("not_format", "would_format"):
        where = f"{_table_at('format')}.{key}"
        for pattern in getattr(config.format, key):
            _check_pattern(path, pattern, where, has_custom=False, loaded=loaded)
    tables = [(_table_at("global", "lint"), config.lint)]
    tables.extend(
        (_table_at(f'per-file."{glob}"', "lint"), entry.lint)
        for glob, entry in config.per_file.items()
        if entry.lint is not None
    )
    for where, tree in tables:
        for key in ("select", "ignore"):
            if key in tree:
                written = tree[key]
                for pattern in written[_ADD] if is_add(written) else written:
                    _check_pattern(path, pattern, f"{where}.{key}", has_custom=False, loaded=loaded)
        for pattern in tree.get("severity", {}):
            _check_pattern(path, pattern, f"{where}.severity", has_custom=False, loaded=loaded)


def _parse_severity(
    path: Path, table: dict, section: Section, key: Key, where: str, *, has_custom: bool = False
) -> dict[str, str]:
    """The ``severity`` table: each key a rule pattern, read as the rule ids
    it names (:func:`_rules_named_by`) and each a level."""
    value = table[key.name]
    if not isinstance(value, dict):
        raise ConfigError(f"{path}: {where}.{key.name} must be a table")
    result: dict[str, str] = {}
    at = f"{where}.{key.name}"
    for pattern, level in value.items():
        # A severity key is a rule pattern. It is expanded here to the rule
        # ids a finding carries — the lookup is by that id — so a layer or
        # `all` re-levels each of its rules; keys are read in the order
        # written, a later one winning for a rule both name.
        for rule_id in _rules_named_by(path, pattern, at, has_custom):
            result[rule_id] = _severity_level(path, level, f"{at}.{pattern}")
    return result


def _rules_named_by(path: Path, pattern: str, where: str, has_custom: bool) -> list[str]:
    """The rule ids a rule pattern names, each as a finding carries it —
    what a severity key is expanded to. A built-in markdownlint tag expands
    to every rule carrying it; a custom rule's name or tag, which only the
    loaded rules can judge, stays as the id under ``markdownlint.``."""
    _check_pattern(path, pattern, where, has_custom)
    if pattern == "all":
        return [rule_id for layer in LAYER_NAMES for rule_id in _rules_of_layer(layer)]
    if (layer := _layer_of_pattern(pattern)) is not None:
        return _rules_of_layer(layer)
    if (tag := pattern_tag(pattern)) is not None:
        return [
            f"{schema.MARKDOWNLINT_LAYER}.{rule_id}" for rule_id in schema.MARKDOWNLINT_TAGS[tag]
        ]
    return [_canonical_rule_id(pattern)]


def _rules_of_layer(layer: str) -> list[str]:
    """Every rule id of one layer, as a finding carries it."""
    if layer == schema.MARKDOWNLINT_LAYER:
        return [f"{layer}.{rule_id}" for rule_id in schema.MARKDOWNLINT_RULES]
    return list(schema.OWN_RULES_BY_LAYER[layer])


def _severity_level(path: Path, level: object, at: str) -> str:
    """One severity value: ``error``, ``warn``, or ``info``."""
    if isinstance(level, str) and level in SEVERITY_VALUES:
        return level
    hint = "; disabling a rule is [global.lint].ignore, not a severity" if level == "off" else ""
    near = did_you_mean(level, SEVERITY_VALUES) if isinstance(level, str) else ""
    spelled = ", ".join(repr(str(value)) for value in sorted(SEVERITY_VALUES))
    raise ConfigError(f"{path}: {at}: {level!r} is not one of [{spelled}]{near}{hint}")


def _parse_methods(path: Path, table: dict, section: Section, key: Key, where: str) -> list[str]:
    values = _str_list(path, table, key.name, where)
    allowed = _literal_spellings(key)
    unknown = [method for method in values if method not in allowed]
    if unknown:
        raise ConfigError(
            f"{path}: {where}.{key.name}: {unknown_names('methods', unknown, allowed)}"
        )
    if not values:
        raise ConfigError(f"{path}: {where}.{key.name} must not be empty")
    return values


def _parse_frontmatter_dialects(
    path: Path, table: dict, section: Section, key: Key, where: str
) -> list[str]:
    """The ``read_frontmatter_dialects`` list: dialects a frontmatter block is tried
    under, in the order written — each a valid dialect name, non-empty."""
    values = _str_list(path, table, key.name, where)
    if not values:
        raise ConfigError(f"{path}: {where}.{key.name} must not be empty")
    unknown = [value for value in values if value not in FRONTMATTER_DIALECTS]
    if unknown:
        raise ConfigError(
            f"{path}: {where}.{key.name}: {unknown_names('dialects', unknown, FRONTMATTER_DIALECTS)}"
        )
    return values


def _parse_rule(path: Path, table: dict, section: Section, key: Key, where: str) -> dict:
    """A rule's setting: ``true``, ``false``, or a table of ``enabled`` and the
    rule's options — each option read by the parser its kind names, as a
    plain key of the section is."""
    return _parse_setting(path, table, section, key, where, rule=True)


def _parse_table(path: Path, table: dict, section: Section, key: Key, where: str) -> dict:
    """A table key's setting: its own keys, each read as a plain key of the
    section is."""
    return _parse_setting(path, table, section, key, where, rule=False)


def _parse_setting(
    path: Path,
    table: dict,
    section: Section,
    key: Key,
    where: str,
    *,
    rule: bool,
    display: str = "",
    warnings: list[str] | None = None,
) -> dict:
    """One structured key of a section, as the tree a file's effective
    settings are composed from: ``enabled`` when the rule's state is written,
    and each option the file names."""
    value = table[key.name]
    at = f"{where}.{key.name}"
    if not rule:
        takes = "a table"
    elif key.options:
        takes = "true, false, or a table of enabled and the rule's options"
    else:
        takes = "true or false"
    if rule and isinstance(value, bool):
        return {"enabled": value}
    if not isinstance(value, dict):
        msg = f"{path}: {at}: must be {takes}, not {with_article(_json_kind(value))}"
        raise ConfigError(msg)
    names = [*(("enabled",) if rule else ()), *(option.name for option in key.options)]
    unknown = sorted(set(value) - set(names))
    if unknown:
        raise ConfigError(f"{path}: {at}: {unknown_names('keys', unknown, names)}")
    setting: dict = {}
    if rule and "enabled" in value:
        if not isinstance(value["enabled"], bool):
            msg = f"{path}: {at}.enabled must be a boolean"
            raise ConfigError(msg)
        setting["enabled"] = value["enabled"]
    base = display or f"{where}.{key.name}"
    for option in key.options:
        if option.name in value:
            setting[option.name] = _parse_key(
                path,
                value,
                section,
                option,
                at,
                has_custom=False,
                display=f"{base}.{option.name}",
                warnings=warnings,
            )
    return setting


def _parse_forbidden_words(
    path: Path, table: dict, section: Section, key: Key, where: str
) -> list[ForbiddenWordGroup]:
    """Parse the ``ban`` option of ``forbidden_word``: a list of plain words
    and group tables.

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
    """Parse one group table of the ``ban`` option of ``forbidden_word``.

    ``words``, ``re``, and ``languages`` are optional non-empty lists —
    at least one must be present; ``title`` scopes the ban to the sections
    under a heading with that text (None bans everywhere); ``message``
    replaces the default finding text (None keeps it).
    """
    unknown = sorted(set(entry) - {"words", "re", "languages", "title", "message"})
    if unknown:
        raise ConfigError(
            f"{path}: {at}: {unknown_names('keys', unknown, ('words', 're', 'languages', 'title', 'message'))}"
        )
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
    """An optional list of one ``ban`` group: absent is empty; present, it
    is a non-empty list of strings."""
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
    """Parse and validate the ``headings`` option of ``required_title``: an
    array of tables."""
    raw = table[key.name]
    if not isinstance(raw, list) or not all(isinstance(entry, dict) for entry in raw):
        raise ConfigError(
            f"{path}: {where}.{key.name} must be an array of tables ([[...]] in TOML)"
        )
    titles: list[RequiredTitle] = []
    for index, entry in enumerate(raw):
        at = f"{where}.{key.name}[{index}]"
        unknown = sorted(set(entry) - {"title", "level", "parent"})
        if unknown:
            raise ConfigError(
                f"{path}: {at}: {unknown_names('keys', unknown, ('title', 'level', 'parent'))}"
            )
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
    """One encoding value as configuration accepts it: a text encoding's
    canonical name (:func:`md_check.document.storage.encoding_name`)."""
    value = table[key.name]
    if not isinstance(value, str):
        raise ConfigError(f"{path}: {where}.{key.name} must be a string")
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


def _parse_markdownlint_default(
    path: Path, table: dict, section: Section, key: Key, where: str
) -> bool:
    """``default``: true or false. markdownlint's severity spellings for it
    are rejected here as everywhere — a rule's level is not this table's."""
    value = table[key.name]
    _check_markdownlint_default(path, value, f"{where}.{key.name}")
    return value


def _check_markdownlint_default(path: Path, value: object, at: str) -> None:
    """``default`` takes a boolean, wherever a table spells it."""
    if not isinstance(value, bool):
        raise ConfigError(f"{path}: {at}: {_not_a_state(value, 'true or false')}")


def _parse_markdownlint_extends(
    path: Path, table: dict, section: Section, key: Key, where: str
) -> str | list[str]:
    """``extends``: one configuration file or a list of them, each resolved
    against the config file's directory; the empty list — the default —
    extends nothing."""
    value = table[key.name]
    if not isinstance(value, str | list):
        msg = f"{path}: {where}.{key.name} must be a file reference or a list of file references"
        raise ConfigError(msg)
    refs = [value] if isinstance(value, str) else _str_list(path, table, key.name, where)
    at = f"{where}.{key.name}"
    places = [at] if isinstance(value, str) else [f"{at}[{index}]" for index in range(len(refs))]
    base = path.parent.resolve()
    resolved = [
        _file_ref(path, ref, place, base, "file") for ref, place in zip(refs, places, strict=True)
    ]
    return resolved[0] if isinstance(value, str) else resolved


def _parse_module_refs(
    path: Path, table: dict, section: Section, key: Key, where: str
) -> list[str]:
    """``customRules``: module references — package names stay as written,
    paths resolve against the config file's directory."""
    at = f"{where}.{key.name}"
    refs = _str_list(path, table, key.name, where)
    return [
        _module_ref(path, ref, f"{at}[{index}]", path.parent.resolve())
        for index, ref in enumerate(refs)
    ]


def _parse_file_refs(path: Path, table: dict, section: Section, key: Key, where: str) -> list[str]:
    """``modulePaths``: directories module references resolve from, resolved
    against the config file's directory."""
    at = f"{where}.{key.name}"
    refs = _str_list(path, table, key.name, where)
    return [
        _file_ref(path, ref, f"{at}[{index}]", path.parent.resolve(), "directory")
        for index, ref in enumerate(refs)
    ]


def _file_ref(path: Path, ref: str, at: str, base: Path, what: str) -> str:
    """One non-empty file reference, resolved against ``base``."""
    if not ref.strip():
        msg = f"{path}: {at}: names no {what}"
        raise ConfigError(msg)
    return _resolve_file_ref(ref, base)


def _module_ref(path: Path, ref: str, at: str, base: Path) -> str:
    """One non-empty module reference, resolved like the shim resolves it."""
    if not ref.strip():
        msg = f"{path}: {at}: names no module"
        raise ConfigError(msg)
    return _resolve_module_ref(ref, base)


def check_markdownlint_table(path: Path, table: dict, has_custom: bool) -> list[str]:
    """Judge a markdownlint rule table that did not come out of the
    configuration file — the entries of a file a table ``extends`` — by the
    rules ``[global.markdownlint]`` is read with: ``default`` is true or
    false, a tag takes a state and nothing else, a rule's options are the
    ones it takes, and markdownlint's severity spelling is rejected. A key
    naming no built-in rule, alias, or tag is judged when the rules load, as
    in the configuration file, when ``customRules`` loads any. Each message
    names ``path`` and the entry. Returns any duplicate-entry warnings.

    Raises
    ------
    ConfigError
        An entry is not one the rule set takes.
    """
    for name, value in table.items():
        if name == "default":
            _check_markdownlint_default(path, value, name)
        else:
            _read_markdownlint_key(path, {name: value}, name, "", has_custom)
    warnings: list[str] = []
    _warn_markdownlint_duplicates(str(path), table, warnings)
    return warnings


def _read_markdownlint_key(
    path: Path, table: dict, name: str, location: str, has_custom: bool
) -> object:
    """One key of a markdownlint table beyond the section's own: a rule's
    setting by its id or an alias, or the state of every rule carrying a
    tag. A key naming no built-in rule, alias, or tag stops the run here
    unless ``customRules`` loads modules — a custom rule is not loaded yet,
    so its setting's shape is checked and its names are judged when the
    rules load. ``location`` is the TOML table the key sits in, as the
    messages name it; empty for a table that is a file of its own."""
    reason = _MARKDOWNLINT_RESERVED_REASONS.get(name)
    if reason is not None:
        raise ConfigError(f"{path}: {_entry_at(location, name)} is reserved by md-check: {reason}")
    value = table[name]
    at = _entry_at(location, name)
    if (rule := schema.rule_named(name)) is not None:
        return _rule_setting(path, rule, value, at)
    if schema.tag_named(name) is not None:
        if not isinstance(value, bool):
            reason = (
                "true or false: a tag turns its rules on or off, options go under a rule's own id"
            )
            raise ConfigError(f"{path}: {at}: {_not_a_state(value, reason)}")
        return value
    if not has_custom:
        hint = did_you_mean(name, [*schema.MARKDOWNLINT_VOCABULARY, *_MARKDOWNLINT_OWN_KEYS])
        if not hint:
            hint = " — a custom rule's settings need customRules under [global.markdownlint]"
        msg = f"{path}: {at}: {name!r} names no markdownlint rule, alias, or tag{hint}"
        raise ConfigError(msg)
    return _custom_rule_setting(path, value, at)


def _entry_at(location: str, name: str) -> str:
    """Where a markdownlint table's entry sits in the messages: inside the
    table at ``location``, or the entry alone when the table is a file."""
    return f"{location}.{name}" if location else name


def _rule_setting(path: Path, rule: Rule, value: object, at: str) -> object:
    """A rule's setting: ``true``, ``false``, or a table of ``enabled`` and
    the rule's options — each option checked against its declaration (its
    name, its type, its allowed strings, its bounds, its array's items)."""
    if isinstance(value, bool):
        return value
    if not isinstance(value, dict):
        _validate_jsonish(path, value, at)
        raise ConfigError(f"{path}: {at}: {_not_a_state(value, _RULE_TAKES)}")
    _validate_jsonish(path, value, at)
    settings = {}
    for name, item in value.items():
        if name == "severity":
            raise ConfigError(f"{path}: {at}.severity {_SEVERITY_IS_RESERVED} ({rule.id})")
        if name == "enabled":
            if not isinstance(item, bool):
                msg = f"{path}: {at}.enabled must be a boolean"
                raise ConfigError(msg)
        else:
            option = rule.option(name)
            if option is not None and is_add(item) and "array" in option.types:
                # The extend form of an array option: its items are judged
                # like a plain array's, and the shim appends them.
                _check_items(path, option, item[_ADD], f"{at}.{name}")
            else:
                _check_option(path, rule, name, item, at)
        settings[name] = item
    return settings


#: What a rule's setting takes, for the messages of a value that is none of it.
_RULE_TAKES = "true, false, or a table of the rule's options"

#: Why markdownlint's ``severity`` key is not accepted, for the messages.
_SEVERITY_IS_RESERVED = (
    "is markdownlint's severity key; a rule's level is [global.lint].severity's to set"
)


def _custom_rule_setting(path: Path, value: object, at: str) -> object:
    """A custom rule's setting: the shape of a rule's setting — the rule's
    names and options are judged when the rules load."""
    if isinstance(value, bool):
        return value
    if not isinstance(value, dict):
        _validate_jsonish(path, value, at)
        raise ConfigError(f"{path}: {at}: {_not_a_state(value, _RULE_TAKES)}")
    _validate_jsonish(path, value, at)
    if "severity" in value:
        raise ConfigError(f"{path}: {at}.severity {_SEVERITY_IS_RESERVED}")
    if "enabled" in value and not isinstance(value["enabled"], bool):
        msg = f"{path}: {at}.enabled must be a boolean"
        raise ConfigError(msg)
    return dict(value)


def _check_option(path: Path, rule: Rule, name: str, value: object, at: str) -> None:
    """One entry of a rule's settings against the option it names: a name
    the rule takes, a value of a type the option admits — within its
    allowed strings, its integer bounds, and its array's element type."""
    option = rule.option(name)
    if option is None:
        names = sorted(each.name for each in rule.options)
        takes = f"the rule takes: {', '.join(names)}" if names else "the rule takes no options"
        msg = f"{path}: {at}: unknown option {name!r} ({takes}){did_you_mean(name, names)}"
        raise ConfigError(msg)
    kind = _json_kind(value)
    if kind not in option.types:
        expected = " or ".join(with_article(each) for each in option.types)
        msg = f"{path}: {at}.{name} must be {expected}, not {with_article(kind)}"
        raise ConfigError(msg)
    if option.enum and value not in option.enum:
        msg = (
            f"{path}: {at}.{name}: {value!r} is not one of {', '.join(option.enum)}"
            f"{did_you_mean(str(value), option.enum)}"
        )
        raise ConfigError(msg)
    if kind == "integer":
        _check_integer(path, option, value, f"{at}.{name}")
    if kind == "array":
        _check_items(path, option, value, f"{at}.{name}")


def _check_integer(path: Path, option: Option, value: int, at: str) -> None:
    """An integer option's value within the bounds the option declares."""
    if option.minimum is not None and value < option.minimum:
        msg = f"{path}: {at} must be >= {option.minimum}"
        raise ConfigError(msg)
    if option.maximum is not None and value > option.maximum:
        msg = f"{path}: {at} must be <= {option.maximum}"
        raise ConfigError(msg)


def _check_items(path: Path, option: Option, value: list, at: str) -> None:
    """An array option's items: each of the element type the option
    declares and, where it declares one, matching its pattern."""
    for index, item in enumerate(value):
        if _json_kind(item) != option.items:
            msg = f"{path}: {at}[{index}] must be {with_article(option.items)}"
            raise ConfigError(msg)
        if option.pattern and not re.fullmatch(option.pattern, item):
            msg = f"{path}: {at}[{index}]: {item!r} does not match {option.pattern}"
            raise ConfigError(msg)


#: The JSON type name of each TOML value type, in the order that matters
#: (a bool is an int in Python; it is a boolean in JSON).
_JSON_KINDS = (
    (bool, "boolean"),
    (int, "integer"),
    (float, "number"),
    (str, "string"),
    (list, "array"),
    (dict, "object"),
)


def _json_kind(value: object) -> str:
    """The JSON type name of a value; one JSON cannot spell keeps the name
    of its Python type."""
    for kind, name in _JSON_KINDS:
        if isinstance(value, kind):
            return name
    return type(value).__name__


def _not_a_state(value: object, takes: str) -> str:
    """Why ``value`` is not a rule's state: markdownlint's own severity
    spelling (a rule's level is ``[global.lint.severity]``'s to set), or a
    value of a type the place does not take."""
    if isinstance(value, str) and value in ("error", "warning"):
        return (
            f"{value!r} is markdownlint's severity spelling; a rule's level is "
            '[global.lint].severity\'s to set ("markdownlint.MD013" = "error")'
            f" — {takes}"
        )
    return f"must be {takes}, not {with_article(_json_kind(value))}"


PARSERS: dict[str, _Parse] = {
    "bool": _parse_bool,
    "int": _parse_int,
    "str": _parse_str,
    "enum": _parse_enum,
    "str-list": _parse_str_list,
    "rule-patterns": _parse_rule_patterns,
    "severity": _parse_severity,
    "methods": _parse_methods,
    "frontmatter-dialects": _parse_frontmatter_dialects,
    "rule": _parse_rule,
    "table": _parse_table,
    "forbidden-words": _parse_forbidden_words,
    "required-titles": _parse_required_titles,
    "encoding": _parse_encoding,
    "read-encodings": _parse_read_encodings,
    "line-ending": _parse_enum,
    "markdownlint-default": _parse_markdownlint_default,
    "markdownlint-extends": _parse_markdownlint_extends,
    "module-refs": _parse_module_refs,
    "file-refs": _parse_file_refs,
}

#: The readers of an open section's further keys, by the section's ``open`` name.
OPEN_READERS: dict[str, Callable[[Path, dict, str, str, bool], object]] = {
    "markdownlint": _read_markdownlint_key,
}


def _apply_markdownlint(config: MarkdownlintConfig, values: dict[str, object]) -> None:
    """The ``[global.markdownlint]`` table as read, split: the two keys that
    load code go to their fields, everything else is the rule configuration
    the library reads."""
    config.custom_rules = values.get("customRules", [])
    config.module_paths = values.get("modulePaths", [])
    config.config = {
        name: value for name, value in values.items() if name not in MARKDOWNLINT_LOADING_KEYS
    }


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


def _per_file_section(
    path: Path, glob: str, entry: object, has_custom: bool, warnings: list[str]
) -> PerFileRules:
    """Parse one ``[per-file."<glob>"]`` table into PerFileRules."""
    header = f'per-file."{glob}"'
    where = _table_at(header)
    if not isinstance(entry, dict):
        raise ConfigError(f"{path}: {where} must be a table")
    unknown = sorted(set(entry) - PER_FILE_SECTION_NAMES)
    if unknown:
        raise ConfigError(
            f"{path}: {where}: {unknown_names('keys', unknown, PER_FILE_SECTION_NAMES)}"
        )
    rules = PerFileRules()
    for area in ("render", "reference", "content", "lint"):
        if area in entry:
            setattr(
                rules,
                area,
                _read(
                    path,
                    entry,
                    area,
                    f"{header}.{area}",
                    has_custom=has_custom,
                    warnings=warnings,
                ),
            )
    if "markdownlint" in entry:
        rules.markdownlint = MarkdownlintOverrides(
            config=_read(
                path,
                entry,
                "markdownlint",
                f"{header}.markdownlint",
                has_custom=has_custom,
                warnings=warnings,
            )
        )
    return rules


def _table(path: Path, parent: dict, name: str, enclosing: str = "") -> dict:
    """Return a sub-table, erroring when it is not a table. ``enclosing`` is
    the header of the table ``name`` sits in, as the messages spell it
    (``[global]``, ``[per-file."<glob>"]``); empty for a top-level table."""
    value = parent.get(name, {})
    if not isinstance(value, dict):
        where = f"{enclosing}.{name}" if enclosing else _table_at(name)
        raise ConfigError(f"{path}: {where} must be a table")
    return value


# ---------------------------------------------------------------------------
# Duplicate configuration warnings
# ---------------------------------------------------------------------------

_MARKDOWNLINT_OWN_KEYS = frozenset(key.name for key in SECTIONS["markdownlint"].keys)


def _warn_duplicates(
    where: str,
    entries: Iterable[tuple[Hashable, str]],
    warnings: list[str],
    *,
    label: Callable[[Any], str] | None = None,
) -> None:
    """Warn on any entry whose canonical key appeared earlier in ``entries``."""
    seen: dict[Hashable, str] = {}
    for key, written in entries:
        prev = seen.get(key)
        if prev is None:
            seen[key] = written
            continue
        if written == prev:
            warnings.append(f"warning: {where}: {written} is listed more than once")
        else:
            target = label(key) if label is not None else str(key)
            warnings.append(f"warning: {where}: {written} duplicates {prev} (both name {target})")


def _canonical_rule_id(pattern: str) -> str:
    """The single full rule id a specific rule pattern names — a markdownlint
    alias naming the rule it keys (``line-length`` → ``markdownlint.MD013``)."""
    if "." in pattern:
        layer, name = pattern.split(".", 1)
        if layer == schema.MARKDOWNLINT_LAYER and name in schema.MARKDOWNLINT_ALIASES:
            return f"{layer}.{schema.MARKDOWNLINT_ALIASES[name]}"
        return pattern
    if MD_RULE_ID_RE.fullmatch(pattern):
        return f"{schema.MARKDOWNLINT_LAYER}.{pattern}"
    if (alias := schema.MARKDOWNLINT_ALIASES.get(pattern)) is not None:
        return f"{schema.MARKDOWNLINT_LAYER}.{alias}"
    own = schema.OWN_RULES_BY_NAME.get(pattern)
    if own is not None:
        return own[0]
    return f"{schema.MARKDOWNLINT_LAYER}.{pattern}"


def _pattern_target(pattern: str) -> tuple[str, str]:
    """The canonical ``(kind, target)`` a validated rule pattern addresses."""
    if pattern == "all":
        return ("all", "all")
    if (layer := _layer_of_pattern(pattern)) is not None:
        return ("layer", layer)
    if (tag := pattern_tag(pattern)) is not None:
        return ("tag", tag)
    return ("rule", _canonical_rule_id(pattern))


def _pattern_target_label(target: tuple[str, str]) -> str:
    kind, name = target
    if kind == "layer":
        return f"layer {name}"
    if kind == "tag":
        return f"markdownlint tag {name}"
    return name


def _warn_severity_duplicates(where: str, raw: dict, warnings: list[str]) -> None:
    """Warn when one ``severity`` table sets the same rule id, the same
    layer under two spellings, or the same markdownlint tag twice. Broad
    patterns (``all``, a layer, or a tag) followed by a specific rule id are
    intentional overrides and never warn."""
    seen_rules: dict[str, str] = {}
    seen_layers: dict[str, str] = {}
    seen_tags: dict[str, str] = {}
    for pattern in raw:
        if pattern == "all":
            continue
        if (layer := _layer_of_pattern(pattern)) is not None:
            if (prev := seen_layers.get(layer)) is not None:
                warnings.append(
                    f"warning: {where}: {pattern!r} sets layer {layer} again "
                    f"(already set by {prev!r}) — the later entry wins"
                )
            else:
                seen_layers[layer] = pattern
            continue
        if (tag := pattern_tag(pattern)) is not None:
            if (prev := seen_tags.get(tag)) is not None:
                warnings.append(
                    f"warning: {where}: {pattern!r} sets tag {tag} again "
                    f"(already set by {prev!r}) — the later entry wins"
                )
            else:
                seen_tags[tag] = pattern
            continue
        rule_id = _canonical_rule_id(pattern)
        if (prev := seen_rules.get(rule_id)) is not None:
            warnings.append(
                f"warning: {where}: {pattern!r} sets {rule_id} again "
                f"(already set by {prev!r}) — the later entry wins"
            )
        else:
            seen_rules[rule_id] = pattern


def _warn_markdownlint_duplicates(where: str, table: dict, warnings: list[str]) -> None:
    """Warn when one markdownlint table addresses the same rule under its id
    and under an alias. Every other key is unique in a table read exactly —
    a case variant of a key stops the run as unknown — and a tag next to a
    rule inside it is intentional and never warns. A repeated element inside
    one set-valued array option of a rule's settings warns; the array options
    whose element order carries meaning (declared
    ``markdownlint_positional_options`` in the table) take repeats."""
    seen: dict[str, str] = {}
    for name, value in table.items():
        rule = schema.rule_named(name)
        if rule is None:
            continue
        prev = seen.get(rule.id)
        if prev is None:
            seen[rule.id] = name
        else:
            warnings.append(
                f"warning: {where}: {name!r} configures {rule.id} again "
                f"(already configured by {prev!r}) — the later entry wins"
            )
        if not isinstance(value, dict):
            continue
        for option_name, item in value.items():
            option = rule.option(option_name)
            if option is None or "array" not in option.types:
                continue
            if f"{rule.id}.{option_name}" in schema.MARKDOWNLINT_POSITIONAL_OPTIONS:
                continue
            items = item[_ADD] if is_add(item) else item
            if isinstance(items, list):
                _warn_duplicates(
                    f"{where}.{name}.{option_name}",
                    [(element, repr(element)) for element in items],
                    warnings,
                )


def _warn_list_duplicates(
    kind: str, where: str, raw: object, parsed: object, warnings: list[str]
) -> None:
    """Warn on duplicate items inside one validated list-valued key."""
    if not isinstance(raw, list) or not isinstance(parsed, list):
        return
    if kind == "rule-patterns":
        _warn_duplicates(
            where,
            [(_pattern_target(p), repr(p)) for p in parsed],
            warnings,
            label=_pattern_target_label,
        )
    elif kind in ("str-list", "methods", "frontmatter-dialects"):
        _warn_duplicates(where, [(item, repr(item)) for item in parsed], warnings)
    elif kind == "read-encodings":
        _warn_duplicates(
            where,
            [(codec, repr(orig)) for orig, codec in zip(raw, parsed, strict=True)],
            warnings,
        )
    elif kind in ("markdownlint-extends", "file-refs", "module-refs"):
        _warn_duplicates(
            where,
            [
                (_normalized_ref(resolved), repr(orig))
                for orig, resolved in zip(raw, parsed, strict=True)
            ],
            warnings,
        )
    elif kind == "required-titles":
        _warn_duplicates(
            where,
            [((t.title, t.level, t.parent), _required_title_label(t)) for t in parsed],
            warnings,
        )
    elif kind == "forbidden-words":
        _warn_forbidden_word_duplicates(where, raw, parsed, warnings)


def _normalized_ref(resolved: str) -> str:
    """Collapse ``./`` and ``..`` in a path ref so aliases of one path compare equal."""
    if _is_absolute_ref(resolved) or "/" in resolved or "\\" in resolved:
        return Path(resolved).resolve().as_posix()
    return resolved


def _required_title_label(title: RequiredTitle) -> str:
    """Compact display label for one ``RequiredTitle`` entry."""
    parts = [f"level {title.level}" if title.level is not None else None]
    if title.parent is not None:
        parts.append(f"parent {title.parent!r}")
    extras = [part for part in parts if part is not None]
    return f"{title.title!r} ({', '.join(extras)})" if extras else repr(title.title)


def _warn_forbidden_word_duplicates(
    where: str, raw: list, parsed: list[ForbiddenWordGroup], warnings: list[str]
) -> None:
    """Warn on duplicate words, patterns, languages, or identical groups in ``ban``."""
    for index, (entry, group) in enumerate(zip(raw, parsed, strict=True)):
        if not isinstance(entry, dict):
            continue
        at = f"{where}[{index}]"
        if "words" in entry:
            _warn_duplicates(f"{at}.words", [(w, repr(w)) for w in entry["words"]], warnings)
        if "re" in entry:
            _warn_duplicates(f"{at}.re", [(p, repr(p)) for p in entry["re"]], warnings)
        if "languages" in entry:
            _warn_duplicates(
                f"{at}.languages",
                [
                    (lang, repr(orig))
                    for orig, lang in zip(entry["languages"], group.languages, strict=True)
                ],
                warnings,
                label=_language_label,
            )
    _warn_duplicates(
        where,
        [
            (group, _forbidden_group_label(entry, group))
            for entry, group in zip(raw, parsed, strict=True)
        ],
        warnings,
    )


def _language_label(entry: LanguageEntry) -> str:
    body = "+".join(entry.presets)
    if len(entry.presets) > 1:
        body = f"({body})"
    return f"!{body}" if entry.outside else body


def _forbidden_group_label(raw: object, group: ForbiddenWordGroup) -> str:
    if isinstance(raw, str):
        return repr(raw)
    if (
        len(group.words) == 1
        and not group.patterns
        and not group.languages
        and group.title is None
        and group.message is None
    ):
        return repr(group.words[0])
    return repr(raw)
