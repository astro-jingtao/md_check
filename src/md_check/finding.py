"""Finding model shared by every provider."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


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
            finding = Finding(
                file=original.file,
                line=original.line,
                severity=Severity(override),
                rule=original.rule,
                message=original.message,
                col=original.col,
            )
        result.append(finding)
    return sorted(result, key=lambda f: (f.file, f.line, f.rule))
