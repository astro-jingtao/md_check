"""Lint backend: the markdownlint library over all documents, mapped to Findings.

markdownlint (the npm library) is driven directly through a package shim:
documents pass as strings keyed by caller-chosen names, the rule
configuration passes as a plain object, and results come back under those
same names — no generated config files, no file discovery, no formatter
round-trip. The embedded ``[global.lint.markdownlint]`` settings (rule
table, customRules, frontMatter, markdownItPlugins, modulePaths) reach the
library with the semantics they always had: module references resolve
against the ``.md-check.toml`` directory (plus ``modulePaths``),
``frontMatter`` compiles to a RegExp, and ``config.extends`` targets parse
as JSONC. Project-level ``.markdownlint*`` files are not read — the
embedded settings are the lint layer's one configuration source — but files
left behind by earlier setups are still discovered
(:func:`discovered_configs`) and warned about, so a migration gets a
pointer instead of silence. Documents whose effective per-file settings
disable the lint layer (or whose selection admits no lint rule) are not
handed to the library at all. Lint findings map to severity ``warn`` by
default — lint is not a delivery defect until the project says so via
``[global.lint.severity]``.

Inline comments: the check flow runs the library with ``noInlineConfig`` —
markdownlint's own ``markdownlint-disable`` family is inert there, and
``md-check-`` directives filter lint findings after the run
(:mod:`md_check.directives`), the one mechanism every layer reads.

The same shim drives the fixer for ``mdc format`` (:func:`fix_documents`):
the library has no fix mode — fixing is filtering the errors that carry
``fixInfo`` and applying ``applyFixes`` once, in memory. The text handed in
is a translation, not the document: ``md-check-`` directives that name
markdownlint rules are rewritten into markdownlint's native comments and
literal ``markdownlint-`` comments are neutralized
(:func:`md_check.directives.translate_for_engine`), so the fixer skips
exactly the lines the check flow stops reporting; the fixed text comes
back with the original comments restored, and the format flow alone writes
documents. The fixer runs under the identical configuration the check flow
uses plus the rules md-check's own handling vetoes, disabled for the fix.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from importlib.resources import files
import json
from pathlib import Path

from md_check.config import Config, EffectiveLint, FormatConfig, effective_lint
from md_check.directives import restore_translations, translate_for_engine
from md_check.document import Document
from md_check.finding import (
    MD_RULE_ID_RE,
    Finding,
    Severity,
    rule_admitted,
    selection_admits_layer,
)
from md_check.providers.base import CheckContext
from md_check.runtime import run_node
from md_check.util import scratch_dir

#: markdownlint rules whose fixes rewrite content by design — off for
#: ``format`` unless ``[format] would_format`` names them: MD010 replaces
#: hard tabs with spaces (inside code blocks too), MD014 strips ``$``
#: command prompts, MD044 rewrites proper names. Every other markdownlint
#: fixer preserves rendering and fixes by default.
FIX_OFF_RULES = frozenset({"MD010", "MD014", "MD044"})

#: Documents per shim invocation (keeps payloads and timeouts bounded).
BATCH_SIZE = 50

#: Shim process timeout per batch (seconds).
TIMEOUT_S = 60

#: Configuration file names whose presence md-check warns about in each
#: directory of a document's ancestor chain, nearest first. None of them is
#: read; the list exists so a leftover from a markdownlint-cli2 setup
#: (which did read them) is reported instead of silently ignored.
DISCOVERED_CONFIG_NAMES = (
    ".markdownlint-cli2.jsonc",
    ".markdownlint-cli2.yaml",
    ".markdownlint-cli2.cjs",
    ".markdownlint-cli2.mjs",
    ".markdownlint.jsonc",
    ".markdownlint.json",
    ".markdownlint.yaml",
    ".markdownlint.yml",
    ".markdownlint.cjs",
    ".markdownlint.mjs",
)


def discovered_configs(docs: list[Document], root: Path) -> dict[Path, Path]:
    """Map each document with a leftover ``.markdownlint*`` file to it.

    The walk mirrors the discovery a markdownlint-cli2 run performed: the
    nearest ancestor directory (the document's own included) carrying one
    of :data:`DISCOVERED_CONFIG_NAMES`, searched no further than the
    configuration root (``root``) or its ancestors. The files are not read;
    each distinct one earns a warning pointing at the migration path.
    """
    found: dict[Path, Path] = {}
    cache: dict[Path, Path | None] = {}
    for doc in docs:
        parent = doc.absolute_path.parent
        for directory in (parent, *parent.parents):
            if directory not in cache:
                cache[directory] = _first_discovered_in(directory)
            config = cache[directory]
            if config is not None:
                found[doc.absolute_path] = config
                break
            if directory == root or root.is_relative_to(directory):
                break
    return found


def _first_discovered_in(directory: Path) -> Path | None:
    """The first discovery-name file present in one directory."""
    for name in DISCOVERED_CONFIG_NAMES:
        candidate = directory / name
        if candidate.is_file():
            return candidate
    return None


def _discovered_config_warning(config: Path) -> str:
    """The one-line warning both flows print for a leftover config file."""
    return (
        f"warning: discovered {config} — md-check does not read it; move its "
        "settings into [global.lint.markdownlint] or [per-file] sections"
    )


def _run_root(config: Config) -> Path:
    """The anchor directory: the config file's, or cwd."""
    return (config.source.parent if config.source is not None else Path.cwd()).resolve()


def warn_discovered(docs: list[Document], config: Config, notify: Callable[[str], None]) -> None:
    """Announce every leftover ``.markdownlint*`` file governing a document.

    Neither flow reads these files; for a project migrating off a setup
    that did, the warning points at where the settings belong now. Each
    distinct discovered file earns one warning line.
    """
    discovered = discovered_configs(docs, _run_root(config))
    for config_file in dict.fromkeys(discovered.values()):
        notify(_discovered_config_warning(config_file))


def check_documents(docs: list[Document], context: CheckContext) -> list[Finding]:
    """Lint all documents with the markdownlint library and map findings.

    Leftover ``.markdownlint*`` files are warned about and not read: the
    embedded ``[global.lint.markdownlint]`` settings govern every document.

    Raises
    ------
    ToolFailureError
        The markdownlint shim failed (crash, timeout, non-zero exit).
    """
    docs = _lintable(docs, context.config)
    if not docs:
        return []
    warn_discovered(docs, context.config, context.notify)
    findings: list[Finding] = []
    for start in range(0, len(docs), BATCH_SIZE):
        batch = docs[start : start + BATCH_SIZE]
        findings.extend(_run_batch(batch, context, texts=None))
    return findings


def fix_documents(docs: list[Document], context: CheckContext) -> dict[Path, str]:
    """Fix lint findings in memory; return each document's fixed text.

    The library's fix story is the caller's: errors carrying ``fixInfo``
    are applied with one ``applyFixes`` pass, and the fixed text returns
    with the originals' comments restored — no files are staged, the format
    flow alone writes documents.

    The text handed to the fixer is a translation, not the document:
    ``md-check-`` directives that name markdownlint rules are rewritten
    into markdownlint's native comments — the fixer has no other
    line-scoped mechanism — and literal ``markdownlint-`` comments are
    neutralized, so the fixer skips exactly the lines the check flow's
    directive filter stops reporting
    (:func:`md_check.directives.translate_for_engine`; the original
    comments are restored into the returned text).

    The fixer runs under the project's stated selection, translated: every
    exact markdownlint id the effective ``ignore`` lists veto is disabled
    for the fix, and a select narrower than the whole lint layer is
    translated disable-all-then-enable
    (:func:`_narrow_select_translation`), so exactly its rules fix. The
    format flow's own constraints translate just as exactly —
    :data:`FIX_OFF_RULES` the ``would_format`` list does not name are
    disabled, and so are the exact ids ``not_format`` vetoes; a layer-level
    veto (``lint``, ``all``) skips fixing entirely — exact, because only
    exact ids, layer prefixes, and ``all`` can match a lint rule. Files
    whose fixes remain after the run — every rule's fix is partial by
    design — are the check flow's findings, not a format failure.

    Raises
    ------
    ToolFailureError
        The markdownlint shim failed (crash, timeout, non-zero exit).
    """
    if lint_fix_vetoed(context.config.format):
        return {}
    docs = _fixable(docs, context.config)
    if not docs:
        return {}
    staged = {doc.absolute_path: translate_for_engine(doc) for doc in docs}
    texts = {absolute: text for absolute, (text, _) in staged.items()}
    fixed: dict[Path, str] = {}
    for start in range(0, len(docs), BATCH_SIZE):
        batch = docs[start : start + BATCH_SIZE]
        fixed.update(_run_batch(batch, context, texts=texts))
    return {
        absolute: restore_translations(text, staged[absolute][1])
        for absolute, text in fixed.items()
    }


def lint_fix_vetoed(fmt: FormatConfig) -> bool:
    """True when ``not_format`` vetoes every lint-rule fix.

    ``lint``, ``lint.``, and ``all`` veto the whole layer, and skipping
    markdownlint is their exact translation: a rule pattern can only match
    a lint rule as an exact id, a layer prefix, or ``all``, so a
    layer-wide veto has no narrower spelling and an id-level veto never
    reaches here.
    """
    return any(pattern == "all" or pattern in ("lint", "lint.") for pattern in fmt.not_format)


def _format_disables(fmt: FormatConfig) -> dict[str, bool]:
    """markdownlint rules the format constraints turn off, shaped as disables."""
    disables = _disabled_ids(fmt.not_format)
    for rule in FIX_OFF_RULES:
        if not rule_admitted(f"lint.{rule}", fmt.would_format, []):
            disables.setdefault(rule, False)
    return disables


def _fixable(docs: list[Document], config: Config) -> list[Document]:
    """Documents the fixer may rewrite: lintable, with a fixable selection.

    A select that admits the whole lint layer needs no translation; a
    narrower one must name at least one markdownlint id the selection still
    admits — the narrow translation enables ids, so a select whose every id
    is ignore-vetoed leaves markdownlint nothing it may fix.
    """

    def fixable(doc: Document) -> bool:
        rules = effective_lint(config, str(doc.path))
        return (
            rules.enabled
            and selection_admits_layer(rules.select, rules.ignore, "lint")
            and (_select_admits_all(rules.select) or bool(_selected_engine_ids(rules)))
        )

    return [doc for doc in docs if fixable(doc)]


def _selected_engine_ids(rules: EffectiveLint) -> set[str]:
    """The exact markdownlint ids a selection admits (bare or layer-prefixed).

    Only exact ids translate to markdownlint enables: layer prefixes and
    ``all`` are full spellings, and a partial id matches no rule at check
    level either (:func:`rule_matches` matches at dot boundaries only).
    """
    ids: set[str] = set()
    for pattern in rules.select:
        bare = pattern.removeprefix("lint.")
        if MD_RULE_ID_RE.fullmatch(bare) and rule_admitted(
            f"lint.{bare}", rules.select, rules.ignore
        ):
            ids.add(bare)
    return ids


def _narrow_select_translation(rules: EffectiveLint, user_table: dict) -> dict:
    """The markdownlint-side table of a select narrower than the whole lint layer.

    Every rule markdownlint enables by default is turned off, then exactly
    the ids the selection admits are turned back on — a translation that
    needs no list of markdownlint's rules. An enabled id keeps the user's
    rule settings when there are any (``user_table`` = the global
    ``[global.lint.markdownlint]`` ``config`` table overlaid by the
    per-file table): markdownlint reads a settings object as an enabled
    rule with options, so the fix runs under the parameters the check sees,
    and a rule the user disabled stays disabled.
    """
    table: dict = {"default": False}
    for rule_id in _selected_engine_ids(rules):
        table[rule_id] = user_table.get(rule_id, True)
    return table


def _select_admits_all(select: list[str]) -> bool:
    """True when a select list admits every lint rule.

    ``["all"]`` and lint-only spellings (``lint``, ``lint.``) admit the
    whole layer; anything else narrows to specific rules.
    """
    return "all" in select or all(pattern in ("lint", "lint.") for pattern in select)


def _disabled_ids(ignore: list[str]) -> dict[str, bool]:
    """Exact markdownlint ids in an ignore list, shaped as disables."""
    return {pattern: False for pattern in ignore if MD_RULE_ID_RE.fullmatch(pattern)}


def _lintable(docs: list[Document], config: Config) -> list[Document]:
    """Documents whose effective settings send them to markdownlint.

    A matching ``[per-file]`` section can disable markdownlint for a file
    (``lint.enabled = false``) or select rules so narrowly that no lint
    rule survives — running the library on such a file would only produce
    findings that get filtered away.
    """
    result: list[Document] = []
    for doc in docs:
        rules = effective_lint(config, str(doc.path))
        if rules.enabled and selection_admits_layer(rules.select, rules.ignore, "lint"):
            result.append(doc)
    return result


def _run_batch(
    batch: list[Document], context: CheckContext, *, texts: dict[Path, str] | None
) -> list[Finding] | dict[Path, str]:
    """Run one shim invocation per effective-rule-table group over a batch.

    The batch splits into effective-rule-table groups
    (:func:`_engine_groups`); each group runs as one shim invocation via
    :func:`_run_group`. With ``texts`` (the fix flow's translations), the
    invocations fix those texts in memory and return them keyed by
    document; without, they collect findings.
    """
    findings_or_fixed: list[Finding] | dict[Path, str] = [] if texts is None else {}
    for group in _engine_groups(batch, context, texts is not None):
        outcome = _run_group(group, context, texts=texts)
        if isinstance(outcome, dict):
            findings_or_fixed.update(outcome)
        else:
            findings_or_fixed.extend(outcome)
    return findings_or_fixed


def _run_group(
    group: _EngineGroup, context: CheckContext, *, texts: dict[Path, str] | None
) -> list[Finding] | dict[Path, str]:
    """Run one shim invocation over one effective-rule-table group.

    The payload carries the embedded ``[global.lint.markdownlint]``
    settings with the group's rule-settings table layered onto its
    ``config`` key, plus the documents as strings keyed by their absolute
    paths — the keys the results come back under, so mapping findings onto
    documents is a dictionary lookup with no path resolution at all. Check
    invocations run with ``noInlineConfig`` — markdownlint's own
    ``markdownlint-disable`` comments are inert and md-check's directive
    filter is the one suppression. Fix invocations must NOT set it: the
    translated texts carry md-check's directives as native comments, and
    ``noInlineConfig`` would silence those too.
    """
    fix = texts is not None
    shim = Path(str(files("md_check").joinpath("shims/markdownlint_lint.mjs")))
    by_name = {str(doc.absolute_path): doc for doc in group.docs}
    payload = {
        "packageDir": str(context.runtimes["markdownlint"]),
        "anchor": str(_run_root(context.config)),
        "settings": dict(context.config.lint.markdownlint.settings),
        "overrides": group.table,
        "strings": {
            str(doc.absolute_path): (texts[doc.absolute_path] if fix else doc.text)
            for doc in group.docs
        },
        "noInlineConfig": not fix,
        "fix": fix,
    }
    with scratch_dir() as scratch:
        input_path = scratch / "markdownlint_input.json"
        input_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        run_node([str(shim), str(input_path)], TIMEOUT_S)
        out = json.loads(input_path.with_suffix(".json.out").read_text(encoding="utf-8"))
    if fix:
        return {by_name[name].absolute_path: text for name, text in out["fixed"].items()}
    return _map_findings(out["results"], by_name)


@dataclass
class _EngineGroup:
    """One set of documents sharing one effective markdownlint rule table."""

    docs: list[Document]
    #: Rule settings layered onto the embedded base ``config`` table.
    table: dict


def _engine_groups(batch: list[Document], context: CheckContext, fix: bool) -> list[_EngineGroup]:
    """Split a batch into groups sharing one effective rule-settings table.

    Every ``[per-file]`` section whose glob selects a file contributes —
    their ``markdownlint`` tables merge in config order, a later section's
    rule id replacing an earlier one's — and the merged table always layers
    onto the base ``[global.lint.markdownlint.config]``. With ``fix``, each
    file's exact-id ignore vetoes and the format constraints' disables join
    the table, and a select narrower than the lint layer is translated
    disable-all-then-enable (:func:`_narrow_select_translation`), so the
    fixer runs under the selection the check flow applies. The table rides
    the payload's ``overrides``, never markdownlint's ``overrides`` config
    key: override filters are globs matched against each file's path, a
    spelling md-check cannot know, since ``[per-file]`` globs select by
    md-check's own match and no relative spelling exists across drives.
    """
    grouped: dict[str, tuple[dict, list[Document]]] = {}
    for doc in batch:
        rules = effective_lint(context.config, str(doc.path))
        merged = dict(rules.markdownlint)
        if fix:
            if not _select_admits_all(rules.select):
                user_table = {
                    **context.config.lint.markdownlint.settings.get("config", {}),
                    **rules.markdownlint,
                }
                merged.update(_narrow_select_translation(rules, user_table))
            merged.update(_disabled_ids(rules.ignore))
            merged.update(_format_disables(context.config.format))
        key = json.dumps(merged, sort_keys=True)
        if key not in grouped:
            grouped[key] = (merged, [])
        grouped[key][1].append(doc)
    return [_EngineGroup(docs=docs, table=table) for table, docs in grouped.values()]


def _map_findings(results: dict[str, list[dict]], by_name: dict[str, Document]) -> list[Finding]:
    """Map shim results onto documents; unmatched names carry the raw name."""
    findings: list[Finding] = []
    for name, errors in results.items():
        doc = by_name.get(name)
        file_name = str(doc.path) if doc else name
        for entry in errors:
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
                    rule=f"lint.{rule_names[0]}",
                    message=message,
                    col=col,
                )
            )
    return findings
