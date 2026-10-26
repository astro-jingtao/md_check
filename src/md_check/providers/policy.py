"""Policy layer: project rules markdownlint does not cover.

Frontmatter content, forbidden words in prose, and image alt length are
project-policy concerns; markdownlint stops at style. required_headings is
deliberately absent here — markdownlint's MD043 already covers it and the
style config is passed through.
"""

from __future__ import annotations

from markdown_it.token import Token
import yaml

from md_check.config import PolicyConfig
from md_check.document import Document, prose_line_spans
from md_check.finding import Finding, Severity
from md_check.providers.base import CheckContext

RULE_FRONTMATTER_INVALID = "policy.frontmatter-invalid"
RULE_FRONTMATTER_KEY = "policy.frontmatter-missing-key"
RULE_FORBIDDEN_WORD = "policy.forbidden-word"
RULE_ALT_SHORT = "policy.image-alt-short"


def check_documents(docs: list[Document], context: CheckContext) -> list[Finding]:
    """Run every configured policy rule over all documents."""
    policy = context.config.policy
    findings: list[Finding] = []
    for doc in docs:
        findings.extend(_check_frontmatter(doc, policy))
        findings.extend(_check_forbidden_words(doc, policy))
        findings.extend(_check_alt_length(doc, policy))
    return findings


def _check_frontmatter(doc: Document, policy: PolicyConfig) -> list[Finding]:
    """Validate a leading frontmatter block and its required keys."""
    if doc.frontmatter_range is None:
        return []
    start, end = doc.frontmatter_range
    file = str(doc.path)
    if end is None:
        return [
            Finding(
                file=file,
                line=start + 1,
                severity=Severity.WARN,
                rule=RULE_FRONTMATTER_INVALID,
                message="frontmatter block opened but never closed",
            )
        ]
    body = "\n".join(doc.lines[1 : end - 1])
    try:
        data = yaml.safe_load(body)
    except yaml.YAMLError as err:
        return [_yaml_finding(file, start, err)]
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return [
            Finding(
                file=file,
                line=start + 1,
                severity=Severity.WARN,
                rule=RULE_FRONTMATTER_INVALID,
                message="frontmatter must be a mapping of keys to values",
            )
        ]
    missing = [key for key in policy.frontmatter.required if key not in data]
    return [
        Finding(
            file=file,
            line=start + 1,
            severity=Severity.WARN,
            rule=RULE_FRONTMATTER_KEY,
            message=f"frontmatter is missing required key '{key}'",
        )
        for key in missing
    ]


def _yaml_finding(file: str, start: int, err: yaml.YAMLError) -> Finding:
    """Map a YAML error onto an anchored frontmatter-invalid finding.

    The frontmatter body is parsed for real (``yaml.safe_load``), so marked
    errors — scanner/parser failures — carry the offending position inside
    the body, which starts one line below the opening ``---``; the finding
    anchors there. Unmarked errors anchor at the block's first line. The
    message states the parser's own defect wording (``expected ',' or ']'``),
    not the str(err) context preamble.
    """
    line = start + 1
    detail = str(err).splitlines()[0]
    if isinstance(err, yaml.MarkedYAMLError):
        mark = err.problem_mark or err.context_mark
        if mark is not None:
            line = start + 2 + mark.line
        if err.problem:
            detail = err.problem
    return Finding(
        file=file,
        line=line,
        severity=Severity.WARN,
        rule=RULE_FRONTMATTER_INVALID,
        message=f"frontmatter is not valid YAML: {detail}",
    )


def _check_forbidden_words(doc: Document, policy: PolicyConfig) -> list[Finding]:
    """Flag forbidden words in prose (code blocks, code spans, math excluded).

    The scan runs over the masked prose lines (code spans and inline math
    blanked); each occurrence is reported with its position. Matching is
    case-sensitive — word lists are project policy, spelled exactly as
    intended.
    """
    if not policy.forbidden_words:
        return []
    findings: list[Finding] = []
    for word in policy.forbidden_words:
        for line_idx, text in prose_line_spans(doc):
            cursor = 0
            while True:
                pos = text.find(word, cursor)
                if pos < 0:
                    break
                findings.append(
                    Finding(
                        file=str(doc.path),
                        line=line_idx + 1,
                        severity=Severity.WARN,
                        rule=RULE_FORBIDDEN_WORD,
                        message=f"forbidden word '{word}'",
                        col=pos + 1,
                    )
                )
                cursor = pos + len(word)
    return findings


def _check_alt_length(doc: Document, policy: PolicyConfig) -> list[Finding]:
    """Flag image alt text shorter than the configured minimum."""
    if policy.alt_min_length <= 0:
        return []
    findings: list[Finding] = []
    for token in doc.tokens:
        if token.type != "inline":
            continue
        line = token.map[0] + 1 if token.map else 1
        for child in token.children or []:
            if child.type != "image":
                continue
            alt = _alt_text(child)
            if len(alt.strip()) < policy.alt_min_length:
                findings.append(
                    Finding(
                        file=str(doc.path),
                        line=line,
                        severity=Severity.WARN,
                        rule=RULE_ALT_SHORT,
                        message=(
                            f"image alt text too short ({len(alt.strip())} < "
                            f"{policy.alt_min_length}): {alt!r}"
                        ),
                    )
                )
    return findings


def _alt_text(image_token: Token) -> str:
    """Plain text of an image token's alt (its children)."""
    parts = []
    for child in image_token.children or []:
        if child.type in ("text", "code_inline"):
            parts.append(child.content)
        elif child.type in ("softbreak", "hardbreak"):
            parts.append(" ")
    return "".join(parts)
