"""Configuration: .md-check.toml schema, discovery, and validation.

Precedence: CLI flags > project config file > defaults. Parsing happens only
here; providers and runtime receive explicit values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import tomllib

from md_check.finding import OVERRIDE_VALUES

#: File name searched for while walking up from the working directory.
CONFIG_FILENAME = ".md-check.toml"

#: Engine values implemented today. No ``builtin`` engine exists: external
#: tools own their layers, and built-in checks are gap fills that always run.
MATH_ENGINES = frozenset({"katex", "off"})
MERMAID_ENGINES = frozenset({"mermaid", "off"})
STYLE_ENGINES = frozenset({"markdownlint", "off"})
URL_BACKENDS = frozenset({"builtin", "off"})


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

    ``config`` points at a project markdownlint rule-settings file (the
    bare ``.markdownlint.json`` format: rule ids at the top level). It is
    resolved against the .md-check.toml it came from and fed to
    markdownlint-cli2 as ``config.extends``. Full ``.markdownlint-cli2.*``
    option files need no md-check setting — markdownlint-cli2 discovers
    them next to each linted file on its own.
    """

    config: Path | None = None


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
class PolicyConfig:
    """Project policy rules markdownlint does not cover."""

    forbidden_words: list[str] = field(default_factory=list)
    alt_min_length: int = 0  # 0 disables the alt-length check
    frontmatter: FrontmatterConfig = field(default_factory=FrontmatterConfig)


@dataclass
class Config:
    """Fully-resolved configuration."""

    render: RenderConfig = field(default_factory=RenderConfig)
    style: StyleConfig = field(default_factory=StyleConfig)
    reference: ReferenceConfig = field(default_factory=ReferenceConfig)
    runtime: RuntimeConfig = field(default_factory=RuntimeConfig)
    policy: PolicyConfig = field(default_factory=PolicyConfig)
    files: FilesConfig = field(default_factory=FilesConfig)
    severity: dict[str, str] = field(default_factory=dict)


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
        "severity",
    }
    unknown = set(raw) - known_sections
    if unknown:
        msg = f"{path}: unknown config sections {sorted(unknown)}"
        raise ConfigError(msg)
    config = Config()
    _build_render(path, raw, config)
    _build_style(path, raw, config)
    _build_reference(path, raw, config)
    _build_runtime(path, raw, config)
    _build_policy(path, raw, config)
    _build_files(path, raw, config)
    _build_severity(path, raw, config)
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
    if "config" in markdownlint:
        value = _expect_str(path, markdownlint, "config", "style.markdownlint")
        resolved = Path(value)
        if not resolved.is_absolute():
            resolved = path.parent / resolved
        config.style.markdownlint.config = resolved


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
        config.policy.alt_min_length = _expect_int(path, policy, "alt_min_length", "policy")
        if config.policy.alt_min_length < 0:
            msg = f"{path}: policy.alt_min_length must be >= 0"
            raise ConfigError(msg)
    frontmatter = _table(path, policy, "frontmatter")
    if "required" in frontmatter:
        config.policy.frontmatter.required = _expect_str_list(
            path, frontmatter, "required", "policy.frontmatter"
        )


def _build_files(path: Path, raw: dict, config: Config) -> None:
    """Validate and apply the [files] section."""
    files = _table(path, raw, "files")
    if "exclude" in files:
        config.files.exclude = _expect_str_list(path, files, "exclude", "files")
        if not config.files.exclude:
            msg = f"{path}: files.exclude must not be empty when present"
            raise ConfigError(msg)


def _build_severity(path: Path, raw: dict, config: Config) -> None:
    """Validate and apply the [severity] section."""
    if "severity" not in raw:
        return
    severity = _table(path, raw, "severity")
    for rule, value in severity.items():
        if not isinstance(value, str) or value not in OVERRIDE_VALUES:
            msg = f"{path}: severity.{rule}: {value!r} is not one of {sorted(OVERRIDE_VALUES)}"
            raise ConfigError(msg)
        config.severity[rule] = value


def _table(path: Path, parent: dict, name: str) -> dict:
    """Return a sub-table, erroring when it is not a table."""
    value = parent.get(name, {})
    if not isinstance(value, dict):
        msg = f"{path}: [{name}] must be a table"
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
