"""Finding model shared by every provider.

This module holds only the rule-level machinery: severities, the finding
record, rule-pattern matching, and selection. Per-file composition lives in
:mod:`md_check.config`, next to the section model it reads.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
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
class LoadedNames:
    """What the custom rules ``customRules`` loads add to the rule-pattern
    vocabulary, known only once the rules have loaded: each rule's primary
    name (the name a finding carries under ``markdownlint.``), each tag with
    the rule ids carrying it, and each alias (every other name of a rule)
    mapped to the rule id it names. The built-in rules' aliases and tags
    come from the configuration table."""

    rules: Collection[str] = ()
    tags: Mapping[str, Collection[str]] = field(default_factory=dict)
    aliases: Mapping[str, str] = field(default_factory=dict)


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


def apply_selection(
    findings: list[Finding],
    select: list[str],
    ignore: list[str],
    *,
    loaded: LoadedNames | None = None,
) -> list[Finding]:
    """Keep findings whose rule the selection admits.

    Both lists hold rule patterns: exact ids (``content.forbidden-word``),
    bare markdownlint names (``MD013``, the alias ``line-length``),
    markdownlint tags (``whitespace``, ``markdownlint.whitespace``), or layer
    prefixes (``content``). ``select`` (default ``["all"]``) admits;
    ``ignore`` vetoes what it selected.
    """
    return [f for f in findings if rule_admitted(f.rule, select, ignore, loaded=loaded)]


def rule_admitted(
    rule: str,
    select: list[str],
    ignore: list[str],
    *,
    loaded: LoadedNames | None = None,
) -> bool:
    """True when select admits the rule and no ignore pattern vetoes it."""
    if "all" not in select and not any(
        rule_matches(pattern, rule, loaded=loaded) for pattern in select
    ):
        return False
    return not any(rule_matches(pattern, rule, loaded=loaded) for pattern in ignore)


def _markdownlint_name(pattern: str) -> str | None:
    """The name a rule pattern addresses under the markdownlint layer:
    anything under the ``markdownlint.`` prefix, or a bare word that is no
    layer, no own rule's name, and no MD id. None otherwise."""
    ml_prefix = f"{schema.MARKDOWNLINT_LAYER}."
    if pattern.startswith(ml_prefix):
        return pattern.removeprefix(ml_prefix)
    if (
        "." not in pattern
        and pattern != "all"
        and pattern not in LAYER_NAMES
        and pattern not in schema.OWN_RULES_BY_NAME
        and not MD_RULE_ID_RE.fullmatch(pattern)
    ):
        return pattern
    return None


def pattern_alias(pattern: str, loaded: LoadedNames | None = None) -> str | None:
    """The markdownlint rule name a rule pattern names by an alias —
    ``line-length`` or ``markdownlint.line-length`` is ``MD013`` — built-in
    or a loaded custom rule's; None when it names no alias."""
    candidate = _markdownlint_name(pattern)
    if candidate is None:
        return None
    if (rule_id := schema.MARKDOWNLINT_ALIASES.get(candidate)) is not None:
        return rule_id
    return loaded.aliases.get(candidate) if loaded is not None else None


def pattern_tag(pattern: str, loaded: LoadedNames | None = None) -> str | None:
    """The markdownlint tag a rule pattern names (``whitespace`` or
    ``markdownlint.whitespace``), built-in or a loaded custom rule's; None
    when it names no tag."""
    candidate = _markdownlint_name(pattern)
    if candidate is None:
        return None
    if candidate in schema.MARKDOWNLINT_TAGS_BY_NAME:
        return candidate
    if loaded is not None and candidate in loaded.tags:
        return candidate
    return None


def rule_matches(
    pattern: str,
    rule: str,
    *,
    loaded: LoadedNames | None = None,
) -> bool:
    """True when a rule pattern selects a rule id.

    Exact ids match themselves, a bare name matches the same name under any
    layer (``MD013`` → ``markdownlint.MD013``), an alias names its rule
    (``line-length`` → ``markdownlint.MD013``), a markdownlint tag matches
    every markdownlint rule carrying it (``whitespace`` or
    ``markdownlint.whitespace``), and a prefix matches the rules under it
    (``content`` or ``content.`` → every content rule). ``all`` is the
    reserved every-rule selector — the same word ``select`` and ``ignore``
    lists use.
    """
    if pattern == "all":
        return True
    prefix = pattern if pattern.endswith(".") else pattern + "."
    if rule == pattern or rule.startswith(prefix) or rule.endswith("." + pattern):
        return True
    if (alias := pattern_alias(pattern, loaded)) is not None:
        return rule == f"{schema.MARKDOWNLINT_LAYER}.{alias}"
    tag = pattern_tag(pattern, loaded)
    rule_name = _markdownlint_rule_name(rule)
    if tag is None or rule_name is None:
        return False
    if (tagged := schema.MARKDOWNLINT_TAGS_BY_NAME.get(tag)) is not None and rule_name in tagged:
        return True
    return loaded is not None and rule_name in loaded.tags.get(tag, ())


def _markdownlint_rule_name(rule: str) -> str | None:
    """The bare name of a markdownlint rule id, or of a bare word that is no
    layer and no own rule's name (a rule pattern compared against a stored
    pattern); None otherwise."""
    ml_prefix = f"{schema.MARKDOWNLINT_LAYER}."
    if rule.startswith(ml_prefix):
        return rule.removeprefix(ml_prefix)
    if "." not in rule and rule not in LAYER_NAMES and rule not in schema.OWN_RULES_BY_NAME:
        return rule
    return None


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
