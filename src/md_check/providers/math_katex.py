"""KaTeX render backend: compile every extracted formula with real KaTeX.

GitHub renders math with KaTeX, so KaTeX's verdict is the renderer's
verdict. Formulas arrive from the token stream (dollarmath inline and block
tokens, ``math`` fences) plus the balanced ``\\(...\\)``/``\\[...\\]``
spans located on prose lines — the latter only while
``[global.render] latex_delimiters = "parse"`` (the default). One shim
process handles a whole batch.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib.resources import files
import json
from pathlib import Path

from markdown_it.token import Token

from md_check.config import Config, effective_render
from md_check.document import Document, iter_inline_math, latex_delimiter_positions
from md_check.finding import Finding, Severity
from md_check.providers.base import CheckContext
from md_check.runtime import run_node
from md_check.util import scratch_dir

RULE_MATH_KATEX = "render.math-katex"

#: Items per shim process (keeps batches small and timeouts meaningful).
CHUNK_SIZE = 500

#: Shim process timeout (seconds).
TIMEOUT_S = 60


@dataclass(frozen=True)
class MathItem:
    """One formula bound to a document position."""

    doc: Document
    line: int
    tex: str
    display: bool


def check_documents(docs: list[Document], context: CheckContext) -> list[Finding]:
    """Compile every formula in every document with KaTeX.

    Raises
    ------
    ToolFailureError
        The KaTeX shim failed to run (crash, timeout, bad output).
    """
    docs = [doc for doc in docs if effective_render(context.config, str(doc.path)).math_engine]
    items = _collect(docs, context.config)
    if not items:
        return []
    package_dir = context.runtimes["katex"]
    results: list[dict] = []
    for start in range(0, len(items), CHUNK_SIZE):
        chunk = items[start : start + CHUNK_SIZE]
        results.extend(_run_shim(package_dir, chunk))
    findings: list[Finding] = []
    for item, result in zip(items, results, strict=True):
        if result.get("ok"):
            continue
        error = str(result.get("error") or "KaTeX compile failed").splitlines()[0]
        findings.append(
            Finding(
                file=str(item.doc.path),
                line=item.line,
                severity=Severity.ERROR,
                rule=RULE_MATH_KATEX,
                message=f"KaTeX compile error: {error[:200]}",
            )
        )
    return findings


def _collect(docs: list[Document], config: Config) -> list[MathItem]:
    """Extract every formula with its document position."""
    items: list[MathItem] = []
    for doc in docs:
        render = effective_render(config, str(doc.path))
        items.extend(
            MathItem(doc, located.line, located.child.content, display=False)
            for located in iter_inline_math(doc)
        )
        for token in doc.tokens:
            if token.type in ("math_block", "math_block_label"):
                line = _token_line(token)
                items.append(MathItem(doc, line, token.content.strip(), display=True))
            elif token.type == "fence" and _fence_word(token) == "math":
                line = _token_line(token)
                items.append(MathItem(doc, line + 1, token.content.strip(), display=True))
        if render.latex_delimiters == "parse":
            items.extend(_latex_spans(doc))
    return items


def _latex_spans(doc: Document) -> list[MathItem]:
    """Balanced \\(...\\) and \\[...\\] spans, sliced from raw lines."""
    items: list[MathItem] = []
    stack: list[tuple[int, int, str]] = []
    pairs: list[tuple[tuple[int, int], tuple[int, int], bool]] = []
    for line_idx, col, char in latex_delimiter_positions(doc):
        if char in ("(", "["):
            stack.append((line_idx, col, char))
        elif stack and char == ")" and stack[-1][2] == "(":
            pairs.append((stack.pop()[:2], (line_idx, col), False))
        elif stack and char == "]" and stack[-1][2] == "[":
            pairs.append((stack.pop()[:2], (line_idx, col), True))
        # closers without an opener are the shape provider's business
    for (start_line, start_col), (end_line, end_col), display in pairs:
        # Columns come from latex_delimiter_positions: the backslash of each
        # delimiter, so content runs from opener+2 to the closer's backslash.
        if start_line == end_line:
            line = doc.lines[start_line]
            content = line[start_col + 2 : end_col]
        else:
            head = doc.lines[start_line][start_col + 2 :]
            middle = doc.lines[start_line + 1 : end_line]
            tail = doc.lines[end_line][:end_col]
            content = "\n".join([head, *middle, tail])
        content = content.strip()
        if content:
            items.append(MathItem(doc, start_line + 1, content, display=display))
    return items


def _token_line(token: Token) -> int:
    """1-based line a token starts on."""
    return (token.map[0] + 1) if token.map else 1


def _fence_word(token: Token) -> str:
    """First word of a fence's info string, lowercased ('' when absent)."""
    parts = token.info.strip().split()
    return parts[0].lower() if parts else ""


def _run_shim(package_dir: Path, chunk: list[MathItem]) -> list[dict]:
    """Run the KaTeX shim over one chunk and return its results."""
    shim = Path(str(files("md_check").joinpath("shims/katex_check.mjs")))
    payload = {
        "packageDir": str(package_dir),
        "items": [
            {"id": index, "tex": item.tex, "display": item.display}
            for index, item in enumerate(chunk)
        ],
    }
    with scratch_dir() as scratch:
        input_path = scratch / "katex_input.json"
        input_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        run_node([str(shim), str(input_path)], TIMEOUT_S)
        out = json.loads(input_path.with_suffix(".json.out").read_text(encoding="utf-8"))
    return out["results"]
