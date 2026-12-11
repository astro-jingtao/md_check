"""Finding model shared by every provider.

This module holds only the rule-level machinery: severities, the finding
record, rule-pattern matching, and selection. Per-file composition lives in
:mod:`md_check.config`, next to the section model it reads.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import re

from md_check import schema

#: Layer names of rule ids (``<layer>.<name>``); also the CLI's layer set.
#: The configuration table lists them (:data:`md_check.schema.LAYERS`).
LAYER_NAMES = schema.LAYERS

#: A markdownlint rule name: ``MD`` plus digits. markdownlint's rules
#: — and every place a rule pattern names one, bare or under ``markdownlint.``.
MD_RULE_ID_RE = re.compile(r"MD\d+")


class Severity(StrEnum):
    """Severity levels, ordered from most to least serious."""

    ERROR = "error"
    WARN = "warn"
    INFO = "info"


#: Severity values accepted in the ``[global.lint.severity]`` config table.
#: Disabling a rule is not a severity — ``[global.lint] ignore`` owns that.
SEVERITY_VALUES = frozenset(Severity)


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
        e.g. ``markdownlint.MD001``).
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


def apply_selection(findings: list[Finding], select: list[str], ignore: list[str]) -> list[Finding]:
    """Keep findings whose rule the selection admits.

    Both lists hold rule patterns: exact ids (``content.forbidden-word``),
    bare markdownlint names (``MD013``), or layer prefixes (``content``).
    ``select`` (default ``["all"]``) admits; ``ignore`` vetoes what it
    selected.
    """
    return [f for f in findings if rule_admitted(f.rule, select, ignore)]


def rule_admitted(rule: str, select: list[str], ignore: list[str]) -> bool:
    """True when select admits the rule and no ignore pattern vetoes it."""
    if "all" not in select and not any(rule_matches(pattern, rule) for pattern in select):
        return False
    return not any(rule_matches(pattern, rule) for pattern in ignore)


def rule_matches(pattern: str, rule: str) -> bool:
    """True when a rule pattern selects a rule id.

    Exact ids match themselves, a bare name matches the same name under any
    layer (``MD013`` → ``markdownlint.MD013``), and a prefix matches the rules
    under it (``content`` or ``content.`` → every content rule). ``all``
    is the reserved every-rule selector — the same word ``select`` and
    ``ignore`` lists use.
    """
    if pattern == "all":
        return True
    prefix = pattern if pattern.endswith(".") else pattern + "."
    return rule == pattern or rule.startswith(prefix) or rule.endswith("." + pattern)


def selection_admits_layer(select: list[str], ignore: list[str], layer: str) -> bool:
    """True when the selection can still admit any finding from a layer.

    Conservative by construction: ``"all"``, the layer's own prefixes, and
    bare layer-less rule names (``MD013``, which no layer prefix spells)
    keep a layer possible; only a select list whose every pattern belongs to
    another layer, or an ignore pattern equal to the whole layer, rules it
    out. Callers use it to skip starting markdownlint where its findings would all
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


def relevel(original: Finding, override: str) -> Finding:
    """Copy of a finding with the overridden severity."""
    return Finding(
        file=original.file,
        line=original.line,
        severity=Severity(override),
        rule=original.rule,
        message=original.message,
        col=original.col,
    )
