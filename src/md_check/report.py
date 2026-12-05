"""Report rendering: text for humans, JSON for agents."""

from __future__ import annotations

import contextlib
import json
import sys

from md_check.finding import Finding, Severity

_SEVERITY_COLOR = {
    Severity.ERROR: "\x1b[31m",
    Severity.WARN: "\x1b[33m",
    Severity.INFO: "\x1b[36m",
}
_RESET = "\x1b[0m"


def render_text(findings: list[Finding], color: bool) -> str:
    """Render findings as ``file:line: severity: rule: message`` lines plus a summary."""
    lines: list[str] = []
    for finding in findings:
        position = f"{finding.file}:{finding.line}"
        if finding.col is not None:
            position += f":{finding.col}"
        severity = finding.severity.value
        if color:
            severity = _SEVERITY_COLOR[finding.severity] + severity + _RESET
        lines.append(f"{position}: {severity}: {finding.rule}: {finding.message}")
    errors = sum(1 for f in findings if f.severity == Severity.ERROR)
    warnings = sum(1 for f in findings if f.severity == Severity.WARN)
    infos = sum(1 for f in findings if f.severity == Severity.INFO)
    parts = [f"{errors} error{'' if errors == 1 else 's'}"]
    if warnings:
        parts.append(f"{warnings} warning{'' if warnings == 1 else 's'}")
    if infos:
        parts.append(f"{infos} info")
    lines.append("")
    lines.append(", ".join(parts))
    return "\n".join(lines)


def render_json(findings: list[Finding], warnings: list[str] | None = None) -> str:
    """Render findings as a JSON document with a summary.

    ``warnings`` carries the run's runtime messages verbatim — the
    ``warning:`` and ``note:`` lines the text mode prints on stderr (an
    undecodable file, a leftover ``.markdownlint*`` file, a link target
    that could not be parsed) — so a caller reading only stdout still
    learns that a file's findings may be unreliable.
    """
    payload = {
        "findings": [
            {
                "file": f.file,
                "line": f.line,
                "col": f.col,
                "severity": f.severity.value,
                "rule": f.rule,
                "message": f.message,
            }
            for f in findings
        ],
        "warnings": list(warnings or []),
        "summary": {
            "errors": sum(1 for f in findings if f.severity == Severity.ERROR),
            "warnings": sum(1 for f in findings if f.severity == Severity.WARN),
            "infos": sum(1 for f in findings if f.severity == Severity.INFO),
        },
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def render_format_json(changed: list[dict[str, str]], warnings: list[str] | None = None) -> str:
    """Render a format run as a JSON document.

    ``changed`` holds one object per document format wrote — or, under a
    preview mode, would write: its ``file``, its ``storage`` note when the
    write-back changes how the file is stored, and under ``--diff`` the
    ``diff`` patch. ``warnings`` carries the run's runtime messages
    verbatim, as :func:`render_json` does for the check flow.
    """
    payload = {"changed": changed, "warnings": list(warnings or [])}
    return json.dumps(payload, indent=2, ensure_ascii=False)


def emit(text: str) -> None:
    """Write report text to stdout with explicit UTF-8 handling.

    On Windows a redirected stdout can default to a legacy code page; math
    and CJK content in findings must survive the pipe. A text that already
    ends with a newline is written as-is — a ``--diff`` report closes with
    its last diff line, like ``git diff`` output; any other text gets the
    one newline ``print`` would add.
    """
    stream = sys.stdout
    with contextlib.suppress(AttributeError, OSError):
        stream.reconfigure(encoding="utf-8")
    print(text, end="" if text.endswith("\n") else "\n")
