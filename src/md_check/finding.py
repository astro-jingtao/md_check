"""Finding model shared by every provider."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from enum import StrEnum
from fnmatch import fnmatch
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from md_check.config import RequiredTitle


class Severity(StrEnum):
    """Severity levels, ordered from most to least serious."""

    ERROR = "error"
    WARN = "warn"
    INFO = "info"


#: Severity values accepted in the ``[lint.severity]`` config table. Disabling
#: a rule is not a severity — ``[lint] ignore`` owns that.
SEVERITY_VALUES = frozenset(Severity)

#: Layer names of rule ids (``<layer>.<name>``); also the CLI's layer set.
LAYER_NAMES = ("render", "reference", "style", "policy")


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
class PolicyOverrides:
    """Per-file policy settings; every field left None keeps the global value.

    ``[lint.per-file."<glob>".policy]`` produces one of these. When several
    sections select a file, their tables overlay in config order — a later
    section's set field replaces an earlier one's.
    """

    forbidden_words: list[str] | None = None
    alt_min_length: int | None = None
    frontmatter_required: list[str] | None = None
    required_titles: list[RequiredTitle] | None = None

    def merged(self, later: PolicyOverrides) -> PolicyOverrides:
        """Overlay another section's table onto this one."""
        return PolicyOverrides(
            forbidden_words=_last_set(self.forbidden_words, later.forbidden_words),
            alt_min_length=_last_set(self.alt_min_length, later.alt_min_length),
            frontmatter_required=_last_set(self.frontmatter_required, later.frontmatter_required),
            required_titles=_last_set(self.required_titles, later.required_titles),
        )


def _last_set(earlier: object, later: object) -> object:
    """The later value when set, else the earlier one."""
    return later if later is not None else earlier


@dataclass
class PerFileRules:
    """Rule handling for the files a per-file glob selects.

    ``ignore`` holds rule patterns whose findings are dropped for matching
    files; ``markdownlint`` carries engine-level rule settings merged onto
    the base ``[style.markdownlint.config]`` for these files alone (change
    rule parameters, enable a disabled rule, disable an enabled one);
    ``policy`` carries policy settings overriding the global ``[policy]``
    table for these files alone. Sections apply cumulatively: every section
    whose glob matches a file contributes, and a later section's setting
    replaces an earlier one's.
    """

    ignore: list[str] = field(default_factory=list)
    markdownlint: dict | None = None
    policy: PolicyOverrides | None = None


def apply_selection(findings: list[Finding], select: list[str], ignore: list[str]) -> list[Finding]:
    """Keep findings whose rule the selection admits.

    Both lists hold rule patterns: exact ids (``policy.forbidden-word``),
    bare markdownlint names (``MD013``), or layer prefixes (``policy``).
    ``select`` (default ``["all"]``) admits; ``ignore`` vetoes what it
    selected.
    """
    return [f for f in findings if _selected(f.rule, select, ignore)]


def _selected(rule: str, select: list[str], ignore: list[str]) -> bool:
    """True when select admits the rule and no ignore pattern vetoes it."""
    if "all" not in select and not any(_rule_matches(pattern, rule) for pattern in select):
        return False
    return not any(_rule_matches(pattern, rule) for pattern in ignore)


def selection_admits_layer(select: list[str], ignore: list[str], layer: str) -> bool:
    """True when the selection can still admit any finding from a layer.

    Conservative by construction: ``"all"``, the layer's own prefixes, and
    bare layer-less rule names (``MD013``, which no layer prefix spells)
    keep a layer possible; only a select list whose every pattern belongs to
    another layer, or an ignore pattern equal to the whole layer, rules it
    out. Callers use it to skip spawning an engine whose findings would all
    be filtered away.
    """
    if any(pattern == layer or pattern == f"{layer}." for pattern in ignore):
        return False
    if "all" in select:
        return True
    return any(
        pattern == layer
        or pattern.startswith(f"{layer}.")
        or ("." not in pattern and pattern not in LAYER_NAMES)
        for pattern in select
    )


def apply_overrides(findings: list[Finding], overrides: dict[str, str]) -> list[Finding]:
    """Apply per-rule severity re-leveling from ``[lint.severity]``.

    Parameters
    ----------
    findings : list[Finding]
        Findings with provider-default severities.
    overrides : dict[str, str]
        Rule id to severity name (``error``/``warn``/``info``).

    Returns
    -------
    list[Finding]
        Findings with re-leveled severities, sorted by file, line, rule.
    """
    result: list[Finding] = []
    for original in findings:
        override = overrides.get(original.rule)
        finding = original
        if override is not None:
            finding = _relevel(original, override)
        result.append(finding)
    return sorted(result, key=lambda f: (f.file, f.line, f.rule))


def apply_per_file(
    findings: list[Finding], per_file: dict[str, PerFileRules], global_overrides: dict[str, str]
) -> list[Finding]:
    """Apply per-file ignores, then the global severity table.

    A per-file glob matches a finding when it fnmatches any spelling of the
    finding's path — the display path as reported (POSIX-normalized), the
    absolute path, or the path relative to the working directory; ``*``
    crosses ``/``, as in ``[files] exclude``. Rule patterns select by exact
    id (``policy.forbidden-word``), bare markdownlint name (``MD013``), or
    layer prefix (``policy.``). Every matching section's ``ignore``
    contributes — a finding is dropped when any of them selects its rule.
    Severity comes from ``[lint.severity]`` alone; per-file re-leveling does
    not exist, per-file rule removal is ``ignore``.

    Parameters
    ----------
    findings : list[Finding]
        Findings with provider-default severities.
    per_file : dict[str, PerFileRules]
        Glob to rule handling, from ``[lint.per-file."<glob>"]`` sections.
    global_overrides : dict[str, str]
        The ``[lint.severity]`` table.

    Returns
    -------
    list[Finding]
        Findings with effective severities, ignored ones removed, sorted
        by file, line, rule.
    """
    ignores: dict[str, list[str]] = {}
    result: list[Finding] = []
    for original in findings:
        patterns = ignores.get(original.file)
        if patterns is None:
            patterns = [
                pattern
                for entry in matching_per_file_entries(original.file, per_file)
                for pattern in entry.ignore
            ]
            ignores[original.file] = patterns
        if any(_rule_matches(pattern, original.rule) for pattern in patterns):
            continue
        override = global_overrides.get(original.rule)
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


def matching_per_file_entries(file: str, per_file: dict[str, PerFileRules]) -> list[PerFileRules]:
    """Every per-file entry whose glob selects this file, in config order.

    Union semantics, like ruff's per-file-ignores: callers combine each
    entry's handling — ignore patterns concatenate, settings tables overlay
    — so a later section never hides an earlier one. Shared by the finding
    pipeline, the style provider (engine-level ``markdownlint`` settings),
    and the policy provider (per-file policy tables), so all three agree on
    which sections govern a file.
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
    with contextlib.suppress(ValueError):
        candidates.append(resolved.relative_to(Path.cwd()).as_posix())
    return candidates
