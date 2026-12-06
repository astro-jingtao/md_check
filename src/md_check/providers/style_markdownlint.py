"""markdownlint backend: the markdownlint library over all documents, mapped to Findings.

markdownlint (the npm library) is the one rule set md-check does not
implement itself: its rules form the ``lint`` layer and are driven directly
through a package shim. Documents pass as strings keyed by caller-chosen
names, the rule configuration passes as a plain object, and results come
back under those same names — no generated config files, no file discovery,
no formatter round-trip. The ``[global.markdownlint]`` settings (rule
configuration, customRules, modulePaths), overlaid by the matching
``[per-file]`` tables, reach the library with the semantics they always
had: module references resolve against the ``.md-check.toml`` directory
(plus ``modulePaths``), and ``extends`` targets parse as JSONC. Front
matter needs no setting: the library's built-in default strips the
``---``/``+++``/``{`` block shapes md-check itself detects. Project-level
``.markdownlint*`` files are not read — the embedded settings are the rule
set's one configuration source — but files left behind by earlier setups
are still discovered (:func:`discovered_configs`) and warned about, so a
migration gets a pointer instead of silence. Documents whose effective
per-file selection admits no markdownlint rule are not handed to the
library at all. markdownlint findings map to severity ``warn`` by default
— they are not a delivery defect until the project says so via
``[global.lint.severity]``.

Inline comments: both flows run the library with ``noInlineConfig`` —
markdownlint's own ``markdownlint-disable`` family is inert content
everywhere — and ``md-check-`` directives filter markdownlint findings
after the run (:mod:`md_check.directives`), the one mechanism every layer
reads.

The same shim drives the fixer for ``mdc format`` (:func:`fix_documents`):
the library has no fix mode — fixing is filtering the errors that carry
``fixInfo``, minus the ones the directive state suppresses
(:func:`md_check.directives.markdownlint_suppression`, the same state the check
filter queries), and applying ``applyFixes`` once, in memory over the raw
document text; the format flow alone writes documents. The fixer runs
under the identical configuration the check flow uses plus the rules
md-check's own handling vetoes, disabled for the fix.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from importlib.resources import files
import json
from pathlib import Path

from md_check.config import (
    Config,
    EffectiveLint,
    FormatConfig,
    effective_lint,
    effective_markdownlint,
)
from md_check.directives import markdownlint_suppression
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
        'settings into [global.markdownlint] or [per-file."<glob>".markdownlint] sections'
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
    ``[global.markdownlint]`` settings, overlaid by the matching ``[per-file]``
    tables, govern every document.

    Raises
    ------
    ToolFailureError
        The markdownlint shim failed (crash, timeout, non-zero exit).
    """
    docs = _markdownlint_targets(docs, context.config)
    if not docs:
        return []
    warn_discovered(docs, context.config, context.notify)
    findings: list[Finding] = []
    for start in range(0, len(docs), BATCH_SIZE):
        findings.extend(_check_groups(docs[start : start + BATCH_SIZE], context))
    return findings


def fix_documents(docs: list[Document], context: CheckContext) -> FixPass:
    """Fix markdownlint findings in memory; return each document's fixed
    text and the rules whose fixes it received (:class:`FixPass`).

    The library's fix story is the caller's: errors carrying ``fixInfo``
    are applied with one ``applyFixes`` pass over the raw document text,
    minus the errors the ``md-check-`` directive state suppresses — the
    same state the check flow's filter queries, so a suppressed finding
    is exactly an unfixed one. No files are staged; the format flow alone
    writes documents.

    The fixer runs under the project's stated selection, translated: every
    exact markdownlint id the effective ``ignore`` lists veto is disabled
    for the fix, and a select narrower than markdownlint's whole layer is
    translated disable-all-then-enable
    (:func:`_narrow_select_translation`), so exactly its rules fix. The
    format flow's own constraints translate just as exactly —
    :data:`FIX_OFF_RULES` the ``would_format`` list does not name are
    disabled, and so are the exact ids ``not_format`` vetoes; a layer-level
    veto (``lint``, ``all``) skips fixing entirely — exact, because only
    exact ids, layer prefixes, and ``all`` can match a markdownlint rule.
    Files whose fixes remain after the run — every rule's fix is partial by
    design — are the check flow's findings, not a format failure.

    Raises
    ------
    ToolFailureError
        The markdownlint shim failed (crash, timeout, non-zero exit).
    """
    if markdownlint_fix_vetoed(context.config.format):
        return FixPass()
    docs = _fixable(docs, context.config)
    if not docs:
        return FixPass()
    fixed = FixPass()
    for start in range(0, len(docs), BATCH_SIZE):
        texts, rules = _fix_groups(docs[start : start + BATCH_SIZE], context)
        fixed.texts.update(texts)
        fixed.rules.update(rules)
    return fixed


def markdownlint_fix_vetoed(fmt: FormatConfig) -> bool:
    """True when ``not_format`` vetoes every markdownlint fix.

    ``markdownlint``, ``markdownlint.``, and ``all`` veto markdownlint's whole layer, and
    skipping its fixers is their exact translation: a rule pattern can only
    match a markdownlint rule as an exact id, a layer prefix, or ``all``, so
    a layer-wide veto has no narrower spelling and an id-level veto never
    reaches here.
    """
    return any(
        pattern == "all" or pattern in ("markdownlint", "markdownlint.")
        for pattern in fmt.not_format
    )


def _format_disables(fmt: FormatConfig) -> dict[str, bool]:
    """markdownlint rules the format constraints turn off, shaped as disables."""
    disables = _disabled_ids(fmt.not_format)
    for rule in FIX_OFF_RULES:
        if not rule_admitted(f"markdownlint.{rule}", fmt.would_format, []):
            disables.setdefault(rule, False)
    return disables


def _fixable(docs: list[Document], config: Config) -> list[Document]:
    """Documents the fixer may rewrite: markdownlint's targets, with a
    fixable selection.

    A select that admits markdownlint's whole layer needs no translation; a
    narrower one must name at least one markdownlint id the selection still
    admits — the narrow translation enables ids, so a select whose every id
    is ignore-vetoed leaves markdownlint nothing it may fix.
    """

    def fixable(doc: Document) -> bool:
        rules = effective_lint(config, str(doc.path))
        return selection_admits_layer(rules.select, rules.ignore, "markdownlint") and (
            _select_admits_all(rules.select) or bool(_selected_engine_ids(rules))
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
        bare = pattern.removeprefix("markdownlint.")
        if MD_RULE_ID_RE.fullmatch(bare) and rule_admitted(
            f"markdownlint.{bare}", rules.select, rules.ignore
        ):
            ids.add(bare)
    return ids


def _narrow_select_translation(rules: EffectiveLint, user_table: dict) -> dict:
    """The markdownlint-side table of a select narrower than markdownlint's
    whole layer.

    Every rule markdownlint enables by default is turned off, then exactly
    the ids the selection admits are turned back on — a translation that
    needs no list of markdownlint's rules. An enabled id keeps the user's
    rule settings when there are any (``user_table`` = the file's effective
    markdownlint rule configuration): markdownlint reads a settings object
    as an enabled rule with options, so the fix runs under the parameters
    the check sees, and a rule the user disabled stays disabled.
    """
    table: dict = {"default": False}
    for rule_id in _selected_engine_ids(rules):
        table[rule_id] = user_table.get(rule_id, True)
    return table


def _select_admits_all(select: list[str]) -> bool:
    """True when a select list admits every markdownlint rule.

    ``["all"]`` and markdownlint-only spellings (``lint``, ``markdownlint.``) admit
    markdownlint's whole layer; anything else narrows to specific rules.
    """
    return "all" in select or all(
        pattern in ("markdownlint", "markdownlint.") for pattern in select
    )


def _disabled_ids(ignore: list[str]) -> dict[str, bool]:
    """Exact markdownlint ids in an ignore list, shaped as disables."""
    return {pattern: False for pattern in ignore if MD_RULE_ID_RE.fullmatch(pattern)}


def _markdownlint_targets(docs: list[Document], config: Config) -> list[Document]:
    """Documents whose effective selection sends them to markdownlint.

    A matching ``[per-file]`` section can ignore markdownlint's whole layer
    for a file (``ignore = ["markdownlint"]``) or select rules so narrowly that no
    markdownlint rule survives — running the library on such a file would
    only produce findings that get filtered away.
    """
    result: list[Document] = []
    for doc in docs:
        rules = effective_lint(config, str(doc.path))
        if selection_admits_layer(rules.select, rules.ignore, "markdownlint"):
            result.append(doc)
    return result


@dataclass
class FixPass:
    """What one fixer pass returned: each document's fixed text, and the
    full rule ids of the markdownlint rules whose fixes it received, sorted
    — a document the pass did not reach appears in neither."""

    texts: dict[Path, str] = field(default_factory=dict)
    rules: dict[Path, tuple[str, ...]] = field(default_factory=dict)


def _check_groups(batch: list[Document], context: CheckContext) -> list[Finding]:
    """Lint a batch: one shim invocation per effective-rule-table group
    (:func:`_engine_groups`), the findings collected."""
    findings: list[Finding] = []
    for group in _engine_groups(batch, context, fix=False):
        by_name = {str(doc.absolute_path): doc for doc in group.docs}
        findings.extend(_map_findings(_invoke(group, context, fix=False)["results"], by_name))
    return findings


def _fix_groups(
    batch: list[Document], context: CheckContext
) -> tuple[dict[Path, str], dict[Path, tuple[str, ...]]]:
    """Fix a batch in memory: one shim invocation per effective-rule-table
    group, returning every document's fixed text and the rules whose fixes
    it received."""
    texts: dict[Path, str] = {}
    rules: dict[Path, tuple[str, ...]] = {}
    for group in _engine_groups(batch, context, fix=True):
        by_name = {str(doc.absolute_path): doc for doc in group.docs}
        out = _invoke(group, context, fix=True)
        for name, text in out["fixed"].items():
            path = by_name[name].absolute_path
            texts[path] = text
            rules[path] = tuple(f"markdownlint.{rule}" for rule in out["applied"][name])
    return texts, rules


def _invoke(group: _EngineGroup, context: CheckContext, *, fix: bool) -> dict:
    """Run one shim invocation over one effective-rule-table group and
    return its parsed output.

    The payload carries the group's effective markdownlint rule
    configuration (``[global.markdownlint]`` overlaid by the ``[per-file]``
    tables and the fix translations) together with the two loading keys,
    plus the documents as strings keyed by their absolute paths — the keys
    the results come back under, so mapping findings onto documents is a
    dictionary lookup with no path resolution at all. The shim always runs
    the library with ``noInlineConfig``: markdownlint's own
    ``markdownlint-disable`` comments are inert on both flows, and a fix
    run filters its errors through the ``md-check-`` directive state
    (:func:`md_check.directives.markdownlint_suppression`) instead.
    """
    shim = Path(str(files("md_check").joinpath("shims/markdownlint_lint.mjs")))
    settings: dict = {"config": group.table}
    if context.config.markdownlint.custom_rules:
        settings["customRules"] = context.config.markdownlint.custom_rules
    if context.config.markdownlint.module_paths:
        settings["modulePaths"] = context.config.markdownlint.module_paths
    payload = {
        "packageDir": str(context.runtimes["markdownlint"]),
        "anchor": str(_run_root(context.config)),
        "settings": settings,
        "strings": {str(doc.absolute_path): doc.text for doc in group.docs},
        "fix": fix,
    }
    if fix:
        payload["suppress"] = {
            str(doc.absolute_path): markdownlint_suppression(doc) for doc in group.docs
        }
    with scratch_dir() as scratch:
        input_path = scratch / "markdownlint_input.json"
        input_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        run_node([str(shim), str(input_path)], TIMEOUT_S)
        return json.loads(input_path.with_suffix(".json.out").read_text(encoding="utf-8"))


@dataclass
class _EngineGroup:
    """One set of documents sharing one effective markdownlint rule configuration."""

    docs: list[Document]
    #: The effective rule configuration, the fix translations included.
    table: dict


def _engine_groups(batch: list[Document], context: CheckContext, fix: bool) -> list[_EngineGroup]:
    """Split a batch into groups sharing one effective rule configuration.

    A file's table is its effective markdownlint configuration
    (:func:`md_check.config.effective_markdownlint`: ``[global.markdownlint]``
    overlaid by every ``[per-file]`` table whose glob selects the file, a
    later section's rule id replacing an earlier one's). With ``fix``, the
    file's exact-id ignore vetoes and the format constraints' disables join
    the table, and a select narrower than markdownlint's layer is translated
    disable-all-then-enable (:func:`_narrow_select_translation`), so the
    fixer runs under the selection the check flow applies. The table rides
    the payload's ``settings.config``, never markdownlint's ``overrides``
    config key: override filters are globs matched against each file's
    path, a spelling md-check cannot know, since ``[per-file]`` globs
    select by md-check's own match and no relative spelling exists across
    drives.
    """
    grouped: dict[str, tuple[dict, list[Document]]] = {}
    for doc in batch:
        rules = effective_lint(context.config, str(doc.path))
        table = effective_markdownlint(context.config, str(doc.path))
        if fix:
            if not _select_admits_all(rules.select):
                table = {**table, **_narrow_select_translation(rules, table)}
            table.update(_disabled_ids(rules.ignore))
            table.update(_format_disables(context.config.format))
        key = json.dumps(table, sort_keys=True)
        if key not in grouped:
            grouped[key] = (table, [])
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
                    rule=f"markdownlint.{rule_names[0]}",
                    message=message,
                    col=col,
                )
            )
    return findings
