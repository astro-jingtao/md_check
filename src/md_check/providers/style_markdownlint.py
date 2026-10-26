"""Style backend: markdownlint-cli2 over all documents, mapped to Findings.

markdownlint-cli2 is invoked as a CLI (its bin script, run through the
bundled node) once per batch of files, with a generated base config that
attaches the official JSON output formatter. Project-level
``.markdownlint-cli2.*`` configs are still discovered by markdownlint-cli2
itself relative to each file; ``[style.markdownlint] config`` additionally
feeds a project config in as the base via ``extends``. Style findings map
to severity ``warn`` by default — style is not a delivery defect until the
project says so via ``[severity]``.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess

import nodejs_wheel

from md_check.document import Document
from md_check.finding import Finding, Severity
from md_check.providers.base import CheckContext
from md_check.runtime import ToolFailureError
from md_check.util import scratch_dir

#: Files per markdownlint-cli2 invocation (keeps command lines bounded).
BATCH_SIZE = 50

#: CLI timeout per batch (seconds).
TIMEOUT_S = 60


def check_documents(docs: list[Document], context: CheckContext) -> list[Finding]:
    """Lint all documents with markdownlint-cli2 and map findings.

    Raises
    ------
    ToolFailureError
        markdownlint-cli2 itself failed (exit 2, crash, timeout).
    """
    if not docs:
        return []
    package_dir = context.runtimes["markdownlint"]
    cli = package_dir / "node_modules" / "markdownlint-cli2" / "markdownlint-cli2-bin.mjs"
    by_path = {doc.absolute_path: doc for doc in docs}
    findings: list[Finding] = []
    for start in range(0, len(docs), BATCH_SIZE):
        batch = docs[start : start + BATCH_SIZE]
        findings.extend(_run_batch(cli, batch, by_path, context))
    return findings


def _run_batch(
    cli: Path,
    batch: list[Document],
    by_path: dict[Path, Document],
    context: CheckContext,
) -> list[Finding]:
    """Run one markdownlint-cli2 invocation over a batch of documents.

    The generated base config must carry the ``.markdownlint-cli2.jsonc``
    suffix (markdownlint-cli2 parses by file name) and reference the user's
    config as a *string* ``config.extends`` — the array form and the
    options-level ``extends`` are not processed through ``--config``.
    """
    with scratch_dir() as scratch:
        results_path = scratch / "markdownlint-results.json"
        markdownlint_config: dict = {}
        user_config = context.config.style.markdownlint.config
        if user_config is not None:
            markdownlint_config["extends"] = str(user_config)
        base_config = {
            "config": markdownlint_config,
            "outputFormatters": [["markdownlint-cli2-formatter-json", {"name": str(results_path)}]],
        }
        config_path = scratch / "md-check-base.markdownlint-cli2.jsonc"
        config_path.write_text(json.dumps(base_config, ensure_ascii=False), encoding="utf-8")
        args = [
            str(cli),
            *(f":{doc.absolute_path}" for doc in batch),
            "--config",
            str(config_path),
        ]
        try:
            proc = nodejs_wheel.node(
                args,
                return_completed_process=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=TIMEOUT_S,
            )
        except subprocess.TimeoutExpired as err:
            msg = f"markdownlint-cli2 timed out after {TIMEOUT_S}s"
            raise ToolFailureError(msg) from err
        if proc.returncode == 2:
            stderr = (proc.stderr or "").strip().splitlines()
            tail = stderr[-5:] if stderr else ["(no stderr)"]
            raise ToolFailureError("markdownlint-cli2 failed: " + " | ".join(tail))
        if not results_path.exists():
            raise ToolFailureError(
                f"markdownlint-cli2 produced no JSON results (exit {proc.returncode})"
            )
        raw = json.loads(results_path.read_text(encoding="utf-8"))
    return _map_findings(raw, by_path)


def _map_findings(raw: list[dict], by_path: dict[Path, Document]) -> list[Finding]:
    """Map formatter-JSON findings onto documents; unmatched ones carry the raw name."""
    findings: list[Finding] = []
    for entry in raw:
        doc = by_path.get(_resolve_reported(str(entry["fileName"])))
        file_name = str(doc.path) if doc else str(entry["fileName"])
        rule_names = entry.get("ruleNames") or ["markdownlint"]
        message = entry.get("ruleDescription") or rule_names[0]
        detail = entry.get("errorDetail")
        if detail:
            message = f"{message} ({detail})"
        error_range = entry.get("errorRange")
        col = error_range[0] if error_range else None
        findings.append(
            Finding(
                file=file_name,
                line=entry.get("lineNumber") or 1,
                severity=Severity.WARN,
                rule=f"style.{rule_names[0]}",
                message=message,
                col=col,
            )
        )
    return findings


def _resolve_reported(reported: str) -> Path:
    """Resolve a formatter-reported file name to an absolute path.

    markdownlint-cli2 reports paths relative to the process working
    directory; across drives on Windows this looks like
    ``../../C:/abs/path.md`` — pathlib does not treat a mid-path drive
    component as absolute, so the absolute tail is extracted explicitly.
    """
    match = re.search(r"([A-Za-z]:[/\\].*)$", reported)
    if match:
        return Path(match.group(1)).resolve()
    return (Path.cwd() / reported).resolve()
