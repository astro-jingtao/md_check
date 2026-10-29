"""Configuration: .md-check.toml schema, discovery, and validation.

Precedence: CLI flags > project config file > defaults. Parsing happens only
here; providers and runtime receive explicit values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from pathlib import Path
import re
import tomllib

from md_check.finding import SEVERITY_VALUES, PerFileRules, PolicyOverrides

#: File name searched for while walking up from the working directory.
CONFIG_FILENAME = ".md-check.toml"

#: Engine values implemented today. No ``builtin`` engine exists: external
#: tools own their layers, and built-in checks are gap fills that always run.
MATH_ENGINES = frozenset({"katex", "off"})
MERMAID_ENGINES = frozenset({"mermaid", "off"})
STYLE_ENGINES = frozenset({"markdownlint", "off"})
URL_BACKENDS = frozenset({"builtin", "off"})

#: markdownlint-cli2 configuration keys md-check passes through to the
#: engine: everything markdownlint-cli2 reads for linting semantics. Keys
#: that only steer the engine's console output, file discovery, or fixing
#: are reserved (below). Kept in sync with the pinned markdownlint-cli2
#: version in runtime/npmpkg.py, whose schema defines the full key set.
MARKDOWNLINT_ALLOWED_KEYS = frozenset(
    {
        "config",
        "customRules",
        "frontMatter",
        "markdownItPlugins",
        "modulePaths",
        "noInlineConfig",
    }
)

#: Reserved markdownlint-cli2 keys and the reason md-check rejects them:
#: md-check wires the engine's JSON output formatter (the engine's console
#: output is captured, never shown), owns which files get linted
#: (``[files]``), never rewrites the documents it checks, and keeps
#: per-file rule patches in one place (``[per-file]``).
_MARKDOWNLINT_RESERVED_REASONS = {
    "outputFormatters": "md-check wires its own JSON output formatter",
    "noBanner": "the engine's console output is captured, not shown",
    "noProgress": "the engine's console output is captured, not shown",
    "showFound": "the engine's console output is captured, not shown",
    "fix": "md-check never rewrites documents",
    "globs": "file selection belongs to md-check's [files] section",
    "ignores": "file selection belongs to md-check's [files] section",
    "gitignore": "file selection belongs to md-check's [files] section",
    "overrides": 'per-glob rule settings belong in [lint.per-file."<glob>".markdownlint]',
}

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class ConfigError(Exception):
    """Raised when a configuration file is invalid; the CLI exits 2 with it."""


@dataclass
class RenderConfig:
    """Render-layer engine selection."""

    math_engine: str = "katex"
    mermaid_engine: str = "mermaid"


@dataclass
class MarkdownlintConfig:
    """Style backend specifics.

    ``settings`` carries a project's markdownlint-cli2 configuration written
    verbatim as TOML under ``[style.markdownlint]`` — the linting-semantics
    keys of a ``.markdownlint-cli2.jsonc`` file (``config``,
    ``customRules``, ``frontMatter``, ``markdownItPlugins``, ``modulePaths``,
    ``noInlineConfig``). md-check feeds it to markdownlint-cli2 as the base
    configuration; ``.markdownlint-cli2.*`` files discovered next to linted
    files still override it. Keys steering output, file discovery, fixing,
    or per-file patching are reserved and rejected at load time, values must
    be JSON-representable, and relative paths (``config.extends``,
    ``customRules``, ``modulePaths``, ``markdownItPlugins`` module
    references) resolve against the directory of the .md-check.toml they
    came from.
    """

    settings: dict = field(default_factory=dict)


@dataclass
class StyleConfig:
    """Style-layer engine selection."""

    engine: str = "markdownlint"
    markdownlint: MarkdownlintConfig = field(default_factory=MarkdownlintConfig)


@dataclass
class UrlConfig:
    """URL checker backend parameters."""

    timeout_ms: int = 10000
    methods: list[str] = field(default_factory=lambda: ["head", "get"])


@dataclass
class ReferenceConfig:
    """Reference-layer backend selection."""

    url_check: str = "builtin"
    url: UrlConfig = field(default_factory=UrlConfig)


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
class FrontmatterConfig:
    """Frontmatter policy."""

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


@dataclass
class PolicyConfig:
    """Project policy rules markdownlint does not cover."""

    forbidden_words: list[str] = field(default_factory=list)
    alt_min_length: int = 0  # 0 disables the alt-length check
    frontmatter: FrontmatterConfig = field(default_factory=FrontmatterConfig)
    required_titles: list[RequiredTitle] = field(default_factory=list)


@dataclass
class LintConfig:
    """Rule selection, severity re-leveling, and per-file handling.

    The ruff-shaped model: ``select`` and ``ignore`` are rule-pattern lists
    (exact ids, bare markdownlint names, layer prefixes); ``select`` admits
    (default every rule), ``ignore`` vetoes. ``severity`` re-levels a rule
    to error, warn, or info — disabling a rule is ``ignore``, never a
    severity. ``per_file`` carries the ``[lint.per-file."<glob>"]``
    sections: per-glob ignores, engine-level markdownlint settings, and
    per-glob policy tables, applied cumulatively by every matching section.
    """

    select: list[str] = field(default_factory=lambda: ["all"])
    ignore: list[str] = field(default_factory=list)
    severity: dict[str, str] = field(default_factory=dict)
    per_file: dict[str, PerFileRules] = field(default_factory=dict)


@dataclass
class Config:
    """Fully-resolved configuration.

    ``source`` is the config file these settings came from (None when
    md-check fell back to built-in defaults). It anchors the paths and globs
    a config file carries, and the style engine's subprocess working
    directory.
    """

    source: Path | None = None
    render: RenderConfig = field(default_factory=RenderConfig)
    style: StyleConfig = field(default_factory=StyleConfig)
    reference: ReferenceConfig = field(default_factory=ReferenceConfig)
    runtime: RuntimeConfig = field(default_factory=RuntimeConfig)
    policy: PolicyConfig = field(default_factory=PolicyConfig)
    files: FilesConfig = field(default_factory=FilesConfig)
    lint: LintConfig = field(default_factory=LintConfig)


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


def _build(path: Path, raw: dict) -> Config:
    """Map a parsed TOML dict onto Config with strict value validation."""
    if not isinstance(raw, dict):
        msg = f"{path}: config root must be a table"
        raise ConfigError(msg)
    known_sections = {
        "render",
        "style",
        "reference",
        "runtime",
        "policy",
        "files",
        "lint",
    }
    legacy_sections = {
        "severity": "use [lint.severity] (severity values error | warn | info; disabling a rule is [lint] ignore)",
        "per-file": 'use [lint.per-file."<glob>"] sections instead',
    }
    for name, hint in legacy_sections.items():
        if name in raw:
            msg = f"{path}: [{name}] moved into [lint]: {hint}"
            raise ConfigError(msg)
    unknown = set(raw) - known_sections
    if unknown:
        msg = f"{path}: unknown config sections {sorted(unknown)}"
        raise ConfigError(msg)
    config = Config()
    config.source = path
    _build_render(path, raw, config)
    _build_style(path, raw, config)
    _build_reference(path, raw, config)
    _build_runtime(path, raw, config)
    _build_policy(path, raw, config)
    _build_files(path, raw, config)
    _build_lint(path, raw, config)
    return config


def _build_render(path: Path, raw: dict, config: Config) -> None:
    """Validate and apply the [render] section."""
    render = _table(path, raw, "render")
    config.render.math_engine = _engine(
        path, render, "math_engine", MATH_ENGINES, config.render.math_engine
    )
    config.render.mermaid_engine = _engine(
        path, render, "mermaid_engine", MERMAID_ENGINES, config.render.mermaid_engine
    )


def _build_style(path: Path, raw: dict, config: Config) -> None:
    """Validate and apply the [style] section."""
    style = _table(path, raw, "style")
    config.style.engine = _engine(path, style, "engine", STYLE_ENGINES, config.style.engine)
    markdownlint = _table(path, style, "markdownlint")
    config.style.markdownlint.settings = _markdownlint_settings(path, markdownlint)


def _markdownlint_settings(path: Path, table: dict) -> dict:
    """Validate the embedded markdownlint-cli2 config and resolve its paths.

    The table is a markdownlint-cli2 configuration in TOML form. Validation
    enforces the allowed key set (markdownlint-cli2 ignores unknown keys
    silently, so md-check is the typo net), rejects reserved keys, and
    checks JSON representability; then every path- or glob-bearing entry is
    made absolute against the config file's directory — the generated base
    config md-check hands to markdownlint-cli2 lives in a scratch directory,
    where relative paths would silently miss.
    """
    for key in table:
        reason = _MARKDOWNLINT_RESERVED_REASONS.get(key)
        if reason is not None:
            msg = f"{path}: style.markdownlint.{key} is reserved by md-check: {reason}"
            raise ConfigError(msg)
    unknown = set(table) - MARKDOWNLINT_ALLOWED_KEYS
    if unknown:
        keys = ", ".join(sorted(unknown))
        msg = (
            f"{path}: style.markdownlint: {keys}: not markdownlint-cli2 "
            f"configuration keys (allowed: {', '.join(sorted(MARKDOWNLINT_ALLOWED_KEYS))})"
        )
        raise ConfigError(msg)
    if "config" in table and not isinstance(table["config"], dict):
        # A string here is the old spelling of a rules-file reference.
        msg = (
            f"{path}: style.markdownlint.config must be a table of rule settings; "
            "to reference a rules file, write [style.markdownlint.config] with "
            f'extends = "{table["config"]}"'
        )
        raise ConfigError(msg)
    settings = dict(table)
    _validate_jsonish(path, settings, "style.markdownlint")
    _resolve_markdownlint_paths(settings, path.parent.resolve())
    return settings


def _validate_jsonish(path: Path, value: object, where: str) -> None:
    """Reject TOML values a markdownlint-cli2 JSON config cannot carry.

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

    Keys whose values markdownlint-cli2 resolves relative to the config file
    it reads them from (``customRules``, ``modulePaths``,
    ``markdownItPlugins`` module references, ``config.extends``) are
    rewritten against ``base``, because the config md-check generates lives
    in a scratch directory. Everything else passes through untouched.
    """
    if isinstance(settings.get("customRules"), list):
        settings["customRules"] = [
            _resolve_module_ref(ref, base) if isinstance(ref, str) else ref
            for ref in settings["customRules"]
        ]
    if isinstance(settings.get("modulePaths"), list):
        settings["modulePaths"] = [
            _resolve_file_ref(ref, base) if isinstance(ref, str) else ref
            for ref in settings["modulePaths"]
        ]
    if isinstance(settings.get("markdownItPlugins"), list):
        settings["markdownItPlugins"] = [
            (
                [_resolve_module_ref(entry[0], base), *entry[1:]]
                if isinstance(entry, list) and entry and isinstance(entry[0], str)
                else entry
            )
            for entry in settings["markdownItPlugins"]
        ]
    config = settings.get("config")
    if isinstance(config, dict):
        extends = config.get("extends")
        if isinstance(extends, str):
            config["extends"] = _resolve_file_ref(extends, base)
        elif isinstance(extends, list):
            config["extends"] = [
                _resolve_file_ref(ref, base) if isinstance(ref, str) else ref for ref in extends
            ]


def _resolve_file_ref(ref: str, base: Path) -> str:
    """Resolve a file reference against the config directory."""
    return ref if _is_absolute_ref(ref) else (base / ref).as_posix()


def _resolve_module_ref(ref: str, base: Path) -> str:
    """Resolve a module reference; npm package names stay as written.

    Scoped packages (``@scope/name``) and bare package names contain no path
    separators and go to markdownlint-cli2 untouched; references starting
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


def _build_reference(path: Path, raw: dict, config: Config) -> None:
    """Validate and apply the [reference] section."""
    reference = _table(path, raw, "reference")
    config.reference.url_check = _engine(
        path, reference, "url_check", URL_BACKENDS, config.reference.url_check
    )
    url = _table(path, reference, "url")
    if "timeout_ms" in url:
        config.reference.url.timeout_ms = _expect_int(path, url, "timeout_ms", "reference.url")
    if "methods" in url:
        methods = _expect_str_list(path, url, "methods", "reference.url")
        allowed = {"head", "get"}
        unknown = [m for m in methods if m not in allowed]
        if unknown:
            msg = f"{path}: reference.url.methods: unknown methods {unknown}, allowed {sorted(allowed)}"
            raise ConfigError(msg)
        if not methods:
            msg = f"{path}: reference.url.methods must not be empty"
            raise ConfigError(msg)
        config.reference.url.methods = methods


def _build_runtime(path: Path, raw: dict, config: Config) -> None:
    """Validate and apply the [runtime] section."""
    runtime = _table(path, raw, "runtime")
    if "auto_download" in runtime:
        config.runtime.auto_download = _expect_bool(path, runtime, "auto_download", "runtime")
    if "npm_registry" in runtime:
        config.runtime.npm_registry = _expect_str(path, runtime, "npm_registry", "runtime")
    if "proxy" in runtime:
        config.runtime.proxy = _expect_str(path, runtime, "proxy", "runtime")


def _build_policy(path: Path, raw: dict, config: Config) -> None:
    """Validate and apply the [policy] section."""
    policy = _table(path, raw, "policy")
    if "forbidden_words" in policy:
        config.policy.forbidden_words = _expect_str_list(path, policy, "forbidden_words", "policy")
    if "alt_min_length" in policy:
        config.policy.alt_min_length = _alt_min_length(path, policy, "policy")
    frontmatter = _table(path, policy, "frontmatter")
    if "required" in frontmatter:
        config.policy.frontmatter.required = _expect_str_list(
            path, frontmatter, "required", "policy.frontmatter"
        )
    if "required_titles" in policy:
        config.policy.required_titles = _required_titles(
            path, policy["required_titles"], "policy.required_titles"
        )


def _alt_min_length(path: Path, table: dict, where: str) -> int:
    """Read and bound-check an alt_min_length value."""
    value = _expect_int(path, table, "alt_min_length", where)
    if value < 0:
        msg = f"{path}: {where}.alt_min_length must be >= 0"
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


def _build_files(path: Path, raw: dict, config: Config) -> None:
    """Validate and apply the [files] section."""
    files = _table(path, raw, "files")
    if "exclude" in files:
        config.files.exclude = _expect_str_list(path, files, "exclude", "files")
        if not config.files.exclude:
            msg = f"{path}: files.exclude must not be empty when present"
            raise ConfigError(msg)


def _build_lint(path: Path, raw: dict, config: Config) -> None:
    """Validate and apply the [lint] section."""
    lint = _table(path, raw, "lint")
    config.lint.select = _rule_patterns(path, lint, "select", ["all"])
    config.lint.ignore = _rule_patterns(path, lint, "ignore", [])
    severity = _table(path, lint, "severity", "lint")
    for rule, value in severity.items():
        if not isinstance(value, str) or value not in SEVERITY_VALUES:
            hint = "; disabling a rule is [lint] ignore, not a severity" if value == "off" else ""
            msg = f"{path}: lint.severity.{rule}: {value!r} is not one of {sorted(SEVERITY_VALUES)}{hint}"
            raise ConfigError(msg)
        config.lint.severity[rule] = value
    per_file = _table(path, lint, "per-file", "lint")
    if not isinstance(per_file, dict):
        msg = f"{path}: [lint.per-file] must be a table of per-glob tables"
        raise ConfigError(msg)
    for glob, entry in per_file.items():
        config.lint.per_file[glob] = _per_file_rules(path, glob, entry)


def _rule_patterns(path: Path, lint: dict, key: str, default: list[str]) -> list[str]:
    """Read a select/ignore rule-pattern list, validating shape and "all"."""
    if key not in lint:
        return default
    patterns = _expect_str_list(path, lint, key, "lint")
    if any(not pattern.strip() for pattern in patterns):
        msg = f"{path}: lint.{key} patterns must be non-empty strings"
        raise ConfigError(msg)
    if "all" in patterns and len(patterns) > 1:
        msg = f'{path}: lint.{key} = ["all"] cannot be combined with other patterns'
        raise ConfigError(msg)
    return patterns


def _per_file_rules(path: Path, glob: str, entry: object) -> PerFileRules:
    """Parse one ``[lint.per-file."<glob>"]`` table into PerFileRules."""
    where = f'lint.per-file."{glob}"'
    if not isinstance(entry, dict):
        msg = f"{path}: [{where}] must be a table"
        raise ConfigError(msg)
    unknown = set(entry) - {"ignore", "markdownlint", "policy"}
    if unknown:
        msg = f"{path}: {where}: unknown keys {sorted(unknown)}"
        raise ConfigError(msg)
    rules = PerFileRules()
    if "ignore" in entry:
        rules.ignore = _expect_str_list(path, entry, "ignore", where)
    if "markdownlint" in entry:
        table = entry["markdownlint"]
        if not isinstance(table, dict):
            msg = f"{path}: {where}.markdownlint must be a table of rule settings"
            raise ConfigError(msg)
        _validate_jsonish(path, table, f"{where}.markdownlint")
        rules.markdownlint = dict(table)
    if "policy" in entry:
        rules.policy = _policy_overrides(path, entry["policy"], where)
    return rules


def _policy_overrides(path: Path, table: object, where: str) -> PolicyOverrides:
    """Parse the ``policy`` sub-table of one per-file section.

    Keys and validation mirror the global ``[policy]`` section; a key set
    here replaces the global value for the files the section selects.
    """
    if not isinstance(table, dict):
        msg = f"{path}: {where}.policy must be a table"
        raise ConfigError(msg)
    unknown = set(table) - {"forbidden_words", "alt_min_length", "frontmatter", "required_titles"}
    if unknown:
        msg = f"{path}: {where}.policy: unknown keys {sorted(unknown)}"
        raise ConfigError(msg)
    overrides = PolicyOverrides()
    if "forbidden_words" in table:
        overrides.forbidden_words = _expect_str_list(
            path, table, "forbidden_words", f"{where}.policy"
        )
    if "alt_min_length" in table:
        overrides.alt_min_length = _alt_min_length(path, table, f"{where}.policy")
    if "frontmatter" in table:
        frontmatter = _table(path, table, "frontmatter", f"{where}.policy")
        if "required" in frontmatter:
            overrides.frontmatter_required = _expect_str_list(
                path, frontmatter, "required", f"{where}.policy.frontmatter"
            )
    if "required_titles" in table:
        overrides.required_titles = _required_titles(
            path, table["required_titles"], f"{where}.policy.required_titles"
        )
    return overrides


def _table(path: Path, parent: dict, name: str, section: str = "") -> dict:
    """Return a sub-table, erroring when it is not a table."""
    value = parent.get(name, {})
    if not isinstance(value, dict):
        where = f"{section}.{name}" if section else f"[{name}]"
        msg = f"{path}: {where} must be a table"
        raise ConfigError(msg)
    return value


def _engine(path: Path, table: dict, key: str, allowed: frozenset, default: str) -> str:
    """Read an engine value constrained to the implemented set."""
    if key not in table:
        return default
    value = _expect_str(path, table, key, "")
    if value not in allowed:
        msg = f"{path}: {key}: {value!r} is not one of {sorted(allowed)}"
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


def _expect_str_list(path: Path, table: dict, key: str, section: str) -> list[str]:
    value = table[key]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        where = f"{section}.{key}" if section else key
        msg = f"{path}: {where} must be a list of strings"
        raise ConfigError(msg)
    return value
