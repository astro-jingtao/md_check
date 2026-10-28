"""Finding model shared by every provider."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from enum import StrEnum
from fnmatch import fnmatch
from pathlib import Path


class Severity(StrEnum):
    """Severity levels, ordered from most to least serious."""

    ERROR = "error"
    WARN = "warn"
    INFO = "info"


#: Severity values accepted in the ``[severity]`` config table; ``off`` disables a rule.
OVERRIDE_VALUES = frozenset((*Severity, "off"))


@dataclass(frozen=True)
class Finding:
    """One defect report anchored to a file and line.

    Parameters
    ----------
    file : str
        Display path of the document, as passed on the command line.
    line : int
        1-based line number the finding anchors to.
    severity : Severity
        Level after provider defaults, before user overrides.
    rule : str
        Rule id in ``<layer>.<rule>`` form (markdownlint rules keep their ids,
        e.g. ``style.MD001``).
    message : str
        Human-readable description of the defect.
    col : int or None, optional
        1-based column when known.
    """

    file: str
    line: int
    severity: Severity
    rule: str
    message: str
    col: int | None = None


@dataclass
class PerFileMarkdownlint:
    """Engine-level markdownlint settings for the files a per-file glob selects.

    ``config`` holds a markdownlint rule-settings table (the shape of
    ``[style.markdownlint.config]``); ``combine`` says how it meets the base
    table — ``merge`` (default) layers it on top, ``replace`` lints matching
    files with only this table. Unlike ``ignore``/``severity``, which act on
    findings after the engine produced them, this changes what the engine
    does: rule parameters and enable/disable at the source.
    """

    config: dict = field(default_factory=dict)
    combine: str = "merge"


@dataclass
class PerFileRules:
    """Rule handling for the files a per-file glob selects.

    ``ignore`` holds rule patterns whose findings are dropped for matching
    files; ``severity`` holds per-rule severity entries that outrank the
    global ``[severity]`` table — a rule disabled globally can be enabled
    again here, and ``"off"`` here disables it for these files alone.
    ``markdownlint`` carries engine-level rule settings applied before
    findings exist (parameters, enable/disable), merged into the style
    engine's configuration for these files alone.
    """

    ignore: list[str] = field(default_factory=list)
    severity: dict[str, str] = field(default_factory=dict)
    markdownlint: PerFileMarkdownlint | None = None


def apply_overrides(findings: list[Finding], overrides: dict[str, str]) -> list[Finding]:
    """Apply per-rule severity overrides; ``off`` drops the finding.

    Parameters
    ----------
    findings : list[Finding]
        Findings with provider-default severities.
    overrides : dict[str, str]
        Rule id to severity name (``error``/``warn``/``info``/``off``).

    Returns
    -------
    list[Finding]
        Findings with overridden severities, disabled ones removed, sorted
        by file, line, rule.
    """
    result: list[Finding] = []
    for original in findings:
        override = overrides.get(original.rule)
        if override == "off":
            continue
        finding = original
        if override is not None:
            finding = _relevel(original, override)
        result.append(finding)
    return sorted(result, key=lambda f: (f.file, f.line, f.rule))


def apply_per_file(
    findings: list[Finding], per_file: dict[str, PerFileRules], global_overrides: dict[str, str]
) -> list[Finding]:
    """Apply per-file ignores and severity overrides over the global table.

    A per-file glob matches a finding when it fnmatches any spelling of the
    finding's path — the display path as reported (POSIX-normalized), the
    absolute path, or the path relative to the working directory; ``*``
    crosses ``/``, as in ``[files] exclude``. Rule patterns select by exact
    id (``policy.forbidden-word``), bare markdownlint name (``MD013``), or
    layer prefix (``policy.``). Per-file entries outrank the global
    ``[severity]`` table; ``ignore`` outranks a per-file severity entry.

    Parameters
    ----------
    findings : list[Finding]
        Findings with provider-default severities.
    per_file : dict[str, PerFileRules]
        Glob to rule handling, from ``[per-file."<glob>"]`` sections.
    global_overrides : dict[str, str]
        The global ``[severity]`` table, applied where no per-file entry
        selected the rule.

    Returns
    -------
    list[Finding]
        Findings with effective severities, disabled ones removed, sorted
        by file, line, rule.
    """
    result: list[Finding] = []
    for original in findings:
        entry = match_per_file_entry(original.file, per_file)
        override: str | None = None
        if entry is not None:
            override = _selected(entry.severity, original.rule)
            if override == "off" or any(
                _rule_matches(pattern, original.rule) for pattern in entry.ignore
            ):
                continue
        if override is None:
            override = global_overrides.get(original.rule)
        if override == "off":
            continue
        finding = original
        if override is not None:
            finding = _relevel(original, override)
        result.append(finding)
    return sorted(result, key=lambda f: (f.file, f.line, f.rule))


def _relevel(original: Finding, override: str) -> Finding:
    """Copy of a finding with the overridden severity."""
    return Finding(
        file=original.file,
        line=original.line,
        severity=Severity(override),
        rule=original.rule,
        message=original.message,
        col=original.col,
    )


def _rule_matches(pattern: str, rule: str) -> bool:
    """True when a rule pattern selects a rule id.

    Exact ids match themselves, a bare name matches the same name under any
    layer (``MD013`` → ``style.MD013``), and a prefix matches the rules
    under it (``policy`` or ``policy.`` → every policy rule).
    """
    prefix = pattern if pattern.endswith(".") else pattern + "."
    return rule == pattern or rule.startswith(prefix) or rule.endswith("." + pattern)


def _selected(overrides: dict[str, str], rule: str) -> str | None:
    """The first per-file severity entry selecting a rule, if any."""
    for pattern, value in overrides.items():
        if _rule_matches(pattern, rule):
            return value
    return None


def match_per_file_entry(file: str, per_file: dict[str, PerFileRules]) -> PerFileRules | None:
    """The first per-file entry whose glob selects this file.

    Shared by the finding pipeline (severity/ignore application) and the
    style provider (engine-level ``markdownlint`` settings), so both agree
    on which section governs a file when several globs match.
    """
    if not per_file:
        return None
    candidates = _glob_candidates(file)
    for pattern, entry in per_file.items():
        if any(fnmatch(candidate, pattern) for candidate in candidates):
            return entry
    return None


def _glob_candidates(file: str) -> list[str]:
    """The path spellings a per-file glob matches against."""
    resolved = Path(file).resolve()
    candidates = [file.replace("\\", "/"), resolved.as_posix()]
    with contextlib.suppress(ValueError):
        candidates.append(resolved.relative_to(Path.cwd()).as_posix())
    return candidates
