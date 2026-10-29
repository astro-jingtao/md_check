"""Policy layer: project rules markdownlint does not cover.

Frontmatter content, forbidden words in prose, image alt length, and
required titles are project-policy concerns; markdownlint stops at style.
required_titles covers what markdownlint's MD043 cannot express: MD043
matches a document's whole heading sequence against a template, never an
order-free "must contain this title" with level and nesting constraints.
"""

from __future__ import annotations

from markdown_it.token import Token
import yaml

from md_check.config import Config, FrontmatterConfig, PolicyConfig, RequiredTitle
from md_check.document import Document, Heading, prose_line_spans
from md_check.finding import Finding, PolicyOverrides, Severity, matching_per_file_entries
from md_check.providers.base import CheckContext

RULE_FRONTMATTER_INVALID = "policy.frontmatter-invalid"
RULE_FRONTMATTER_KEY = "policy.frontmatter-missing-key"
RULE_REQUIRED_TITLE = "policy.required-title"
RULE_FORBIDDEN_WORD = "policy.forbidden-word"
RULE_ALT_SHORT = "policy.image-alt-short"


def check_documents(docs: list[Document], context: CheckContext) -> list[Finding]:
    """Run every configured policy rule over all documents.

    Each document runs under its own effective policy: the global
    ``[policy]`` table overlaid by every ``[lint.per-file."<glob>".policy]``
    section whose glob selects it.
    """
    findings: list[Finding] = []
    for doc in docs:
        policy = _effective_policy(doc, context.config)
        findings.extend(_check_frontmatter(doc, policy))
        findings.extend(_check_required_titles(doc, policy))
        findings.extend(_check_forbidden_words(doc, policy))
        findings.extend(_check_alt_length(doc, policy))
    return findings


def _effective_policy(doc: Document, config: Config) -> PolicyConfig:
    """The global [policy] table overlaid by matching per-file sections.

    Every section whose glob selects the document contributes, in config
    order; a later section's set field replaces an earlier one's, and any
    field no section sets keeps its global value.
    """
    merged = PolicyOverrides()
    for entry in matching_per_file_entries(str(doc.path), config.lint.per_file):
        if entry.policy is not None:
            merged = merged.merged(entry.policy)
    base = config.policy
    return PolicyConfig(
        forbidden_words=base.forbidden_words
        if merged.forbidden_words is None
        else merged.forbidden_words,
        alt_min_length=base.alt_min_length
        if merged.alt_min_length is None
        else merged.alt_min_length,
        frontmatter=FrontmatterConfig(
            required=base.frontmatter.required
            if merged.frontmatter_required is None
            else merged.frontmatter_required
        ),
        required_titles=base.required_titles
        if merged.required_titles is None
        else merged.required_titles,
    )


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


def _check_required_titles(doc: Document, policy: PolicyConfig) -> list[Finding]:
    """Flag required titles that are missing or break their shape rules.

    A requirement is met when any one heading with the required text
    satisfies every constraint; when none does, the first matching heading's
    first failing constraint is reported (level before parent).
    """
    if not policy.required_titles:
        return []
    headings = doc.headings()
    chains = _ancestor_chains(headings)
    file = str(doc.path)
    findings: list[Finding] = []
    for req in policy.required_titles:
        matches = [
            (index, heading) for index, heading in enumerate(headings) if heading.text == req.title
        ]
        if not matches:
            findings.append(
                Finding(
                    file=file,
                    line=1,
                    severity=Severity.WARN,
                    rule=RULE_REQUIRED_TITLE,
                    message=f"required title '{req.title}' is missing",
                )
            )
            continue
        satisfied = any(_title_satisfies(heading, chains[index], req) for index, heading in matches)
        if satisfied:
            continue
        first = matches[0][1]
        if req.level is not None and first.level != req.level:
            message = (
                f"required title '{req.title}' must be at level {req.level} "
                f"but is at level {first.level}"
            )
        else:
            message = f"required title '{req.title}' is not nested under '{req.parent}'"
        findings.append(
            Finding(
                file=file,
                line=first.line,
                severity=Severity.WARN,
                rule=RULE_REQUIRED_TITLE,
                message=message,
            )
        )
    return findings


def _ancestor_chains(headings: list[Heading]) -> list[list[Heading]]:
    """For each heading, the chain of headings it nests under.

    A heading nests under its nearest preceding heading of smaller level,
    transitively — the stack left after popping every heading of equal or
    greater level.
    """
    chains: list[list[Heading]] = []
    stack: list[Heading] = []
    for heading in headings:
        while stack and stack[-1].level >= heading.level:
            stack.pop()
        chains.append(list(stack))
        stack.append(heading)
    return chains


def _title_satisfies(heading: Heading, chain: list[Heading], req: RequiredTitle) -> bool:
    """True when one heading occurrence meets the level and parent rules."""
    if req.level is not None and heading.level != req.level:
        return False
    return req.parent is None or req.parent in {ancestor.text for ancestor in chain}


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
