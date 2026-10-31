"""Mermaid render backend: parse every mermaid fence with real Mermaid.

isomorphic-mermaid wires a server-friendly DOM under mermaid 12, so
``mermaid.parse`` runs headless without a browser. Parse errors carry a
diagram-relative line ("Parse error on line 3"), mapped back to the
document line of the fence.
"""

from __future__ import annotations

from importlib.resources import files
import json
from pathlib import Path
import re

from md_check.config import effective_render
from md_check.document import Document
from md_check.finding import Finding, Severity
from md_check.providers.base import CheckContext
from md_check.runtime import run_node
from md_check.util import scratch_dir

RULE_MERMAID = "render.mermaid-syntax"

#: Diagrams per shim process.
CHUNK_SIZE = 100

#: Shim process timeout (seconds).
TIMEOUT_S = 60

_ERROR_LINE_RE = re.compile(r"line (\d+)")


def check_documents(docs: list[Document], context: CheckContext) -> list[Finding]:
    """Parse every mermaid fence in every document with real Mermaid.

    Raises
    ------
    ToolFailureError
        The mermaid shim failed to run; propagated from run_node.
    """
    docs = [doc for doc in docs if effective_render(context.config, str(doc.path)).mermaid_engine]
    diagrams = [
        (doc, token) for doc in docs for info, token in doc.fenced_blocks() if info == "mermaid"
    ]
    if not diagrams:
        return []
    package_dir = context.runtimes["mermaid"]
    results: list[dict] = []
    codes = [token.content.strip() for _, token in diagrams]
    for start in range(0, len(diagrams), CHUNK_SIZE):
        chunk_codes = codes[start : start + CHUNK_SIZE]
        results.extend(_run_shim(package_dir, chunk_codes))
    findings: list[Finding] = []
    for (doc, token), result in zip(diagrams, results, strict=True):
        if result.get("ok"):
            continue
        error = str(result.get("error") or "mermaid parse failed").splitlines()[0]
        line = (token.map[0] + 1) if token.map else 1
        match = _ERROR_LINE_RE.search(error)
        if match:
            line += int(match.group(1)) - 1
        findings.append(
            Finding(
                file=str(doc.path),
                line=line,
                severity=Severity.ERROR,
                rule=RULE_MERMAID,
                message=f"mermaid parse error: {error[:200]}",
            )
        )
    return findings


def _run_shim(package_dir: Path, codes: list[str]) -> list[dict]:
    """Run the mermaid shim over one chunk and return its results."""
    shim = Path(str(files("md_check").joinpath("shims/mermaid_check.mjs")))
    payload = {
        "packageDir": str(package_dir),
        "items": [{"id": index, "code": code} for index, code in enumerate(codes)],
    }
    with scratch_dir() as scratch:
        input_path = scratch / "mermaid_input.json"
        input_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        run_node([str(shim), str(input_path)], TIMEOUT_S)
        out = json.loads(input_path.with_suffix(".json.out").read_text(encoding="utf-8"))
    return out["results"]
