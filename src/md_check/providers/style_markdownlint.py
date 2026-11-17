"""Lint backend: markdownlint-cli2 over all documents, mapped to Findings.

markdownlint-cli2 is invoked as a CLI (its bin script, run through the
bundled node) once per batch of files, with a generated base config that
carries the project's embedded ``[global.lint.markdownlint]`` settings and
attaches the official JSON output formatter. Project-level
``.markdownlint*`` configs are still discovered by markdownlint-cli2
itself relative to each file and override the embedded base — by
replacement, not merge: per-file tables and fix-side disables riding the
embedded settings are equally superseded for files in that directory
group. md-check mirrors the discovery (:func:`discovered_configs`) and
warns; the check flow still reports (markdownlint-cli2 applies the discovered
file), while the format flow leaves the affected documents untouched —
md-check does not rewrite files under a configuration it does not
control. Documents
whose effective per-file settings disable markdownlint-cli2 (or whose
selection admits no lint rule) are not handed to it at all. Lint
findings map to severity ``warn`` by default — lint is not a delivery
defect until the project says so via ``[global.lint.severity]``.

Inline comments: the check flow runs markdownlint-cli2 with
``noInlineConfig`` — its own ``markdownlint-disable`` family is inert
there, and ``md-check-`` directives filter lint findings after the run
(:mod:`md_check.directives`), the one mechanism every layer reads.

The same invocation machinery drives the fixer for ``mdc format``
(:func:`fix_documents`): markdownlint-cli2's ``--fix`` rewrites the files
passed to it, under the identical configuration the check flow uses plus
the rules md-check's own handling vetoes, disabled for the fix — a
``select`` narrower than the lint layer is translated, not skipped (see
:func:`_narrow_select_translation`). The files it rewrites are sibling
copies, never the documents themselves — copies whose ``md-check-``
directives are translated into markdownlint-cli2's native comments and
whose literal ``markdownlint-`` comments are neutralized
(:func:`md_check.directives.translate_for_engine`), so the fixer skips
exactly the lines the check flow stops reporting. The markdownlint-cli2
phase returns text, and the format flow alone writes documents.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
from pathlib import Path
import re
import secrets
import subprocess

import nodejs_wheel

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
from md_check.runtime import ToolFailureError
from md_check.util import scratch_dir

#: markdownlint rules whose fixes rewrite content by design — off for
#: ``format`` unless ``[format] would_format`` names them: MD010 replaces
#: hard tabs with spaces (inside code blocks too), MD014 strips ``$``
#: command prompts, MD044 rewrites proper names. Every other
#: markdownlint-cli2 fixer preserves rendering and fixes by default.
FIX_OFF_RULES = frozenset({"MD010", "MD014", "MD044"})

#: Files per markdownlint-cli2 invocation (keeps command lines bounded).
BATCH_SIZE = 50

#: CLI timeout per batch (seconds).
TIMEOUT_S = 60

#: Configuration file names markdownlint-cli2 discovers in each directory
#: of a file's ancestor chain, in its own within-directory precedence
#: order (options files before rule-config files). Kept in sync with the
#: pinned version's optionsFiles/configurationFiles lists.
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
    """Map each document governed by a discovered ``.markdownlint*`` file to it.

    markdownlint-cli2 gives every linted file its own directory group: the
    nearest ancestor directory (the file's own included) carrying one of
    :data:`DISCOVERED_CONFIG_NAMES`, searched no further than the
    invocation's working directory or its ancestors — the boundary
    markdownlint-cli2's own parent walk stops at, mirrored here. A mapped
    file's discovered config replaces the embedded base for it (not a
    merge), which is why the check flow warns and the format flow drops
    the document.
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
                break  # markdownlint-cli2's walk stops at the cwd (or its ancestors)
    return found


def _first_discovered_in(directory: Path) -> Path | None:
    """The first discovery-name file present in one directory, engine order."""
    for name in DISCOVERED_CONFIG_NAMES:
        candidate = directory / name
        if candidate.is_file():
            return candidate
    return None


def _discovered_config_warning(config: Path) -> str:
    """The one-line warning both flows print for a discovered config file."""
    return (
        f"warning: discovered {config} — for documents under it, check follows "
        "this file instead of the embedded [global.lint.markdownlint] settings, "
        "and mdc format does not rewrite them; remove it and use [per-file] "
        "sections instead"
    )


def _run_root(config: Config) -> Path:
    """The directory markdownlint-cli2 runs from: the config file's, or cwd."""
    return (config.source.parent if config.source is not None else Path.cwd()).resolve()


def drop_discovered(
    docs: list[Document], config: Config, notify: Callable[[str], None]
) -> list[Document]:
    """The documents the format flow may rewrite, discovered configs warned away.

    A discovered ``.markdownlint*`` file replaces the embedded base
    wholesale, voiding the guarantees the markdownlint-cli2 fix phase is
    translated under — per-file rule tables, ignore vetoes, the narrow-select and
    fix-off translations. md-check does not rewrite files under a
    configuration it does not control: governed documents are dropped
    here (the format flow skips them entirely), and each distinct
    discovered file earns one warning line.
    """
    discovered = discovered_configs(docs, _run_root(config))
    for config_file in dict.fromkeys(discovered.values()):
        notify(_discovered_config_warning(config_file))
    halted = set(discovered)
    return [doc for doc in docs if doc.absolute_path not in halted]


def check_documents(docs: list[Document], context: CheckContext) -> list[Finding]:
    """Lint all documents with markdownlint-cli2 and map findings.

    Documents governed by a discovered ``.markdownlint*`` file are still
    linted — markdownlint-cli2 applies the discovered config, replacement
    and all — and each distinct discovered file earns one warning line.

    Raises
    ------
    ToolFailureError
        markdownlint-cli2 itself failed (exit 2, crash, timeout).
    """
    docs = _lintable(docs, context.config)
    if not docs:
        return []
    discovered = discovered_configs(docs, _run_root(context.config))
    for config in dict.fromkeys(discovered.values()):
        context.notify(_discovered_config_warning(config))
    package_dir = context.runtimes["markdownlint"]
    cli = package_dir / "node_modules" / "markdownlint-cli2" / "markdownlint-cli2-bin.mjs"
    by_path = {doc.absolute_path: doc for doc in docs}
    findings: list[Finding] = []
    for start in range(0, len(docs), BATCH_SIZE):
        batch = docs[start : start + BATCH_SIZE]
        findings.extend(_run_batch(cli, batch, by_path, context))
    return findings


def fix_documents(docs: list[Document], context: CheckContext) -> dict[Path, str]:
    """Fix lint findings on sibling copies; return each document's fixed text.

    markdownlint-cli2 has no fixing dry-run and fixes the files it is given
    in place, so the fixer never runs against the documents themselves:
    every fixable document is staged as a sibling copy in its own directory
    — markdownlint-cli2 discovers ``.markdownlint*`` configuration files
    relative to each file's directory chain, so a copy anywhere else would
    be fixed under a different configuration — markdownlint-cli2 fixes the
    copies, and the
    copies' text is returned with the originals untouched. Preview and
    write runs therefore differ only in what the caller does with the
    result. Copies are named ``<file>.mdc-fmt-<token>`` — no Markdown
    suffix, so a hard crash's leftovers are never discovered as documents —
    and removed in a ``finally``.

    The staged text is a translation, not a copy: ``md-check-`` directives
    that name markdownlint rules are rewritten into markdownlint-cli2's
    native comments — the fixer has no other line-scoped mechanism — and
    literal ``markdownlint-`` comments are neutralized, so the fixer skips
    exactly the lines the check flow's directive filter stops reporting
    (:func:`md_check.directives.translate_for_engine`; the original
    comments are restored into the returned text).

    markdownlint-cli2 fixes only what it is configured to report; md-check's
    own rule handling joins in translated form, so the fixer never rewrites
    against the project's stated selection: every exact markdownlint id the
    effective ``ignore`` lists veto is disabled for the fix, and a select
    narrower than the whole lint layer is translated disable-all-then-enable
    (:func:`_narrow_select_translation`), so exactly its rules fix. The
    format flow's own
    constraints translate just as exactly — :data:`FIX_OFF_RULES` the
    ``would_format`` list does not name are disabled, and so are the exact
    ids ``not_format`` vetoes; a layer-level veto (``lint``, ``all``) skips
    markdownlint-cli2 entirely — exact, because only exact ids, layer
    prefixes, and ``all`` can match a lint rule. Files whose fixes remain
    after the run — every rule's fix is partial by design — are the check
    flow's findings, not a format failure.

    Raises
    ------
    ToolFailureError
        markdownlint-cli2 itself failed (exit 2, crash, timeout).
    """
    if lint_fix_vetoed(context.config.format):
        return {}
    docs = _fixable(docs, context.config)
    if not docs:
        return {}
    package_dir = context.runtimes["markdownlint"]
    cli = package_dir / "node_modules" / "markdownlint-cli2" / "markdownlint-cli2-bin.mjs"
    token = secrets.token_hex(4)
    staged = {doc.absolute_path: translate_for_engine(doc) for doc in docs}
    siblings: dict[Path, Path] = {}
    try:
        for doc in docs:
            sibling = doc.absolute_path.with_name(f"{doc.absolute_path.name}.mdc-fmt-{token}")
            sibling.write_bytes(staged[doc.absolute_path][0].encode("utf-8"))
            siblings[doc.absolute_path] = sibling
        for start in range(0, len(docs), BATCH_SIZE):
            batch = docs[start : start + BATCH_SIZE]
            _run_batch(cli, batch, {}, context, fix=True, fix_names=siblings.get)
        return {
            doc.absolute_path: restore_translations(
                _read_fixed(siblings[doc.absolute_path]), staged[doc.absolute_path][1]
            )
            for doc in docs
        }
    finally:
        for sibling in siblings.values():
            sibling.unlink(missing_ok=True)


def _read_fixed(path: Path) -> str:
    """A fixed copy's text: decoded, any byte-order mark dropped."""
    return path.read_text(encoding="utf-8", errors="replace").lstrip("﻿")


def lint_fix_vetoed(fmt: FormatConfig) -> bool:
    """True when ``not_format`` vetoes every lint-rule fix.

    ``lint``, ``lint.``, and ``all`` veto the whole layer, and skipping
    markdownlint-cli2 is their exact translation: a rule pattern can only
    match a lint rule as an exact id, a layer prefix, or ``all``, so a
    layer-wide veto has no narrower spelling and an id-level veto never
    reaches here.
    """
    return any(pattern == "all" or pattern in ("lint", "lint.") for pattern in fmt.not_format)


def _format_disables(fmt: FormatConfig) -> dict[str, bool]:
    """markdownlint-cli2 rules the format constraints turn off, shaped as disables."""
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
    is ignore-vetoed leaves markdownlint-cli2 nothing it may fix.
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

    Only exact ids translate to markdownlint-cli2 enables: layer prefixes
    and ``all`` are full spellings, and a partial id matches no rule at
    check level either (:func:`rule_matches` matches at dot boundaries
    only).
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
    """The markdownlint-cli2-side table of a select narrower than the whole
    lint layer.

    Every rule markdownlint-cli2 enables by default is turned off, then
    exactly the ids the selection admits are turned back on — a translation
    that needs no list of markdownlint-cli2's rules. An enabled id keeps
    the user's rule settings when there are any (``user_table`` = the
    global ``[global.lint.markdownlint]`` ``config`` table overlaid by the
    per-file table): markdownlint-cli2 reads a settings object as an
    enabled rule with options, so the fix runs under the parameters the
    check sees, and a rule the user disabled stays disabled.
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
    """Documents whose effective settings send them to markdownlint-cli2.

    A matching ``[per-file]`` section can disable markdownlint-cli2 for a
    file (``lint.enabled = false``) or select rules so narrowly that no
    lint rule survives — running markdownlint-cli2 on such a file would
    only produce findings that get filtered away.
    """
    result: list[Document] = []
    for doc in docs:
        rules = effective_lint(config, str(doc.path))
        if rules.enabled and selection_admits_layer(rules.select, rules.ignore, "lint"):
            result.append(doc)
    return result


def _run_batch(
    cli: Path,
    batch: list[Document],
    by_path: dict[Path, Document],
    context: CheckContext,
    *,
    fix: bool = False,
    fix_names: Callable[[Path], Path] | None = None,
) -> list[Finding]:
    """Run one markdownlint-cli2 invocation over a batch of documents.

    The batch splits into effective-rule-table groups
    (:func:`_engine_groups`); each group runs as one invocation via
    :func:`_run_group`. With ``fix``, the invocations carry ``--fix`` and
    fix ``fix_names``-spelled targets instead of the documents (sibling
    copies; identity when None) — findings are not collected (remaining
    violations are the check flow's to report).
    """
    run_cwd = _run_root(context.config)
    names = fix_names or (lambda path: path)
    findings: list[Finding] = []
    for group in _engine_groups(batch, context, fix):
        findings.extend(_run_group(cli, group, by_path, context, run_cwd, fix=fix, names=names))
    return findings


def _run_group(
    cli: Path,
    group: _EngineGroup,
    by_path: dict[Path, Document],
    context: CheckContext,
    run_cwd: Path,
    *,
    fix: bool,
    names: Callable[[Path], Path],
) -> list[Finding]:
    """Run one markdownlint-cli2 invocation over one effective-rule-table group.

    The generated base config must carry the ``.markdownlint-cli2.jsonc``
    suffix (markdownlint-cli2 parses by file name); it embeds the project's
    ``[global.lint.markdownlint]`` settings verbatim below md-check's output
    formatter, which stays the last key so it can never be overridden from
    the TOML side (the loader already rejects the reserved key), with the
    group's rule-settings table layered onto the embedded ``config`` table.
    Check invocations run with ``noInlineConfig`` — markdownlint-cli2's own
    ``markdownlint-disable`` comments are inert and md-check's directive
    filter is the one suppression. Fix invocations must NOT set it: the
    sibling copies carry md-check's directives translated into native
    comments, and ``noInlineConfig`` would silence those too.
    The process runs with the config file's directory as working directory,
    so project-relative spellings stay project-relative, exactly as in a
    project-run markdownlint-cli2. With ``fix``, the same invocation carries
    ``--fix`` and fixes ``names``-spelled targets instead of the documents
    (sibling copies; identity when None) — findings are not collected
    (remaining violations are the check flow's to report).
    """
    with scratch_dir() as scratch:
        results_path = scratch / "markdownlint-results.json"
        settings = {**context.config.lint.markdownlint.settings}
        base_config = {
            **settings,
            "config": {**settings.pop("config", {}), **group.table},
            "outputFormatters": [["markdownlint-cli2-formatter-json", {"name": str(results_path)}]],
        }
        if not fix:
            base_config["noInlineConfig"] = True
        config_path = scratch / "md-check-base.markdownlint-cli2.jsonc"
        config_path.write_text(json.dumps(base_config, ensure_ascii=False), encoding="utf-8")
        args = [
            str(cli),
            *(f":{names(doc.absolute_path)}" for doc in group.docs),
            "--config",
            str(config_path),
        ]
        if fix:
            args.append("--fix")
        try:
            proc = nodejs_wheel.node(
                args,
                return_completed_process=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=TIMEOUT_S,
                cwd=run_cwd,
            )
        except subprocess.TimeoutExpired as err:
            msg = f"markdownlint-cli2 timed out after {TIMEOUT_S}s"
            raise ToolFailureError(msg) from err
        if proc.returncode == 2:
            stderr = (proc.stderr or "").strip().splitlines()
            tail = stderr[-5:] if stderr else ["(no stderr)"]
            raise ToolFailureError("markdownlint-cli2 failed: " + " | ".join(tail))
        if fix:
            return []
        if not results_path.exists():
            raise ToolFailureError(
                f"markdownlint-cli2 produced no JSON results (exit {proc.returncode})"
            )
        raw = json.loads(results_path.read_text(encoding="utf-8"))
    return _map_findings(raw, by_path, run_cwd)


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
    fixer runs under the selection the check flow applies.
    The table rides the invocation's base config, never
    markdownlint-cli2's ``overrides``: override filters are globs
    markdownlint-cli2 matches against
    each file's path relative to its directory group — a spelling md-check
    cannot know, since groups merge upward through directories that carry
    no configuration of their own and no relative spelling exists across
    drives.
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


def _map_findings(raw: list[dict], by_path: dict[Path, Document], run_cwd: Path) -> list[Finding]:
    """Map formatter-JSON findings onto documents; unmatched ones carry the raw name."""
    findings: list[Finding] = []
    for entry in raw:
        doc = by_path.get(_resolve_reported(str(entry["fileName"]), run_cwd))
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
                rule=f"lint.{rule_names[0]}",
                message=message,
                col=col,
            )
        )
    return findings


def _resolve_reported(reported: str, run_cwd: Path) -> Path:
    """Resolve a formatter-reported file name to an absolute path.

    markdownlint-cli2 reports paths relative to the working directory it ran
    with; across drives on Windows this looks like ``../../C:/abs/path.md``
    — pathlib does not treat a mid-path drive component as absolute, so the
    absolute tail is extracted explicitly.
    """
    match = re.search(r"([A-Za-z]:[/\\].*)$", reported)
    if match:
        return Path(match.group(1)).resolve()
    return (run_cwd / reported).resolve()
