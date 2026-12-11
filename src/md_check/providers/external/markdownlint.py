"""markdownlint backend: the markdownlint library over all documents, mapped to Findings.

markdownlint (the npm library) is the one rule set md-check does not
implement itself: its rules form the ``markdownlint`` layer and are driven
directly
through a package shim. Documents pass as strings keyed by caller-chosen
names and results come back under those same names — no generated config
files, no file discovery, no formatter round-trip. The library receives no
configuration of the user's: md-check reads every table of a file's rule
configuration itself — ``[global.markdownlint]``, the ``[per-file]``
tables whose globs select the file, and the files they ``extends`` — layer
by layer in reading order, resolves each rule's state and options, and
hands the library one entry per rule. A later table writes on the earlier
ones by the value's shape, as :func:`md_check.config.overlay` reads every
other area: a boolean writes a rule's state alone, a setting table merges
option by option, and an array option in the extend form ``{ add = […] }``
appends. ``extends`` under ``[per-file]`` is a list too: a plain list
replaces the files the earlier tables extended, the extend form keeps them
(:func:`_file_layers`). The configuration file's tables were
checked when it was read, against the rule set the configuration table
exports from the library; the files they extend are read here
(:func:`_read_extends`) and judged by the same rules. One thing only the
loaded rules can judge is judged at lint time: an entry naming no built-in
rule, alias, or tag when ``customRules`` loads modules
(:func:`_reject_unknown_entries`). Module references resolve against the
``.md-check.toml`` directory (plus ``modulePaths``), and ``extends``
targets parse as JSONC. Front matter needs no setting: the library's
built-in default strips the ``---``/``+++``/``{`` block shapes md-check
itself detects. Project-level ``.markdownlint*`` files are not read — the
embedded settings are the rule set's one configuration source — but files
left behind by earlier setups are still discovered
(:func:`discovered_configs`) and warned about, so a migration gets a
pointer instead of silence. Documents whose effective per-file selection
admits no markdownlint rule are not handed to the library at all.
markdownlint findings map to severity ``warn`` by default — they are not a
delivery defect until the project says so via ``[global.lint.severity]``.

A rule's state is read conservatively by the shim that walks the layers
(:func:`_config_groups`) — a settings table without ``enabled`` carries
options and never turns a rule on — so a rule that is off and is given
options never uses them; each such entry is reported as a warning
(:func:`_warn_options_while_off`).

Inline comments: both flows run the library with ``noInlineConfig`` —
markdownlint's own ``markdownlint-disable`` family is inert content
everywhere — and ``md-check-`` directives filter markdownlint findings
after the run (:mod:`md_check.document.directives`), the one mechanism every layer
reads.

The same shim drives the fixer for ``mdc format`` (:func:`fix_documents`):
the library has no fix mode — fixing is filtering the errors that carry
``fixInfo``, minus the ones the directive state suppresses
(:func:`md_check.document.directives.markdownlint_suppression`, the same state the check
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

from md_check import schema
from md_check.config import (
    Config,
    ConfigError,
    EffectiveLint,
    FormatConfig,
    MarkdownlintLayer,
    check_markdownlint_table,
    effective_lint,
    is_add,
    markdownlint_layers,
    markdownlint_tables,
)
from md_check.document.directives import markdownlint_suppression
from md_check.document.model import Document
from md_check.finding import (
    MD_RULE_ID_RE,
    Finding,
    Severity,
    rule_admitted,
    selection_admits_layer,
)
from md_check.providers.base import CheckContext
from md_check.runtime import run_node
from md_check.util import did_you_mean, scratch_dir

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

#: Every array option of a built-in rule, as ``"<rule>.<option>"`` mapped to
#: the list the rule reads when the option is absent — the base the extend
#: form ``{ add = […] }`` appends to, handed to the shim with the tables.
ARRAY_OPTIONS = {
    f"{rule.id}.{option.name}": (option.default if isinstance(option.default, list) else [])
    for rule in schema.MARKDOWNLINT_RULES.values()
    for option in rule.options
    if "array" in option.types
}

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
    ``[global.markdownlint]`` settings, then the matching ``[per-file]``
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
    warned: set[str] = set()
    for group in _config_groups(docs, context, fix=False):
        for start in range(0, len(group.docs), BATCH_SIZE):
            batch = group.docs[start : start + BATCH_SIZE]
            out = _invoke(group, batch, context, fix=False)
            _warn_options_while_off(out, warned, context.notify)
            by_name = {str(doc.absolute_path): doc for doc in batch}
            findings.extend(_map_findings(out["results"], by_name))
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
    for the fix, and under a select narrower than markdownlint's whole
    layer the shim turns off every rule but the ids the selection admits
    (the group's ``only`` list), so exactly its rules fix — a selected
    rule keeps the enabling and the settings the user's table gives it.
    The format flow's own constraints translate just as exactly —
    :data:`FIX_OFF_RULES` the ``would_format`` list does not name are
    disabled, and so are the exact ids ``not_format`` vetoes; a layer-level
    veto (``markdownlint``, ``all``) skips fixing entirely — exact, because
    only exact ids, layer prefixes, and ``all`` can match a markdownlint
    rule. Files whose fixes remain after the run — every rule's fix is
    partial by design — are the check flow's findings, not a format
    failure.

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
    warned: set[str] = set()
    for group in _config_groups(docs, context, fix=True):
        for start in range(0, len(group.docs), BATCH_SIZE):
            batch = group.docs[start : start + BATCH_SIZE]
            out = _invoke(group, batch, context, fix=True)
            _warn_options_while_off(out, warned, context.notify)
            by_name = {str(doc.absolute_path): doc for doc in batch}
            for name, text in out["fixed"].items():
                path = by_name[name].absolute_path
                fixed.texts[path] = text
                fixed.rules[path] = tuple(f"markdownlint.{rule}" for rule in out["applied"][name])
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


def _format_disables(fmt: FormatConfig) -> set[str]:
    """markdownlint rules the format constraints turn off."""
    disables = _disabled_ids(fmt.not_format)
    for rule in FIX_OFF_RULES:
        if not rule_admitted(f"markdownlint.{rule}", fmt.would_format, []):
            disables.add(rule)
    return disables


def _fixable(docs: list[Document], config: Config) -> list[Document]:
    """Documents the fixer may rewrite: markdownlint's targets, with a
    fixable selection.

    A select that admits markdownlint's whole layer needs no translation; a
    narrower one must name at least one markdownlint id the selection still
    admits — the shim turns off every rule but the selected ids, so a
    select whose every id is ignore-vetoed leaves markdownlint nothing it
    may fix.
    """

    def fixable(doc: Document) -> bool:
        rules = effective_lint(config, str(doc.path))
        return selection_admits_layer(rules.select, rules.ignore, "markdownlint") and (
            _select_admits_all(rules.select) or bool(_selected_rule_ids(rules))
        )

    return [doc for doc in docs if fixable(doc)]


def _selected_rule_ids(rules: EffectiveLint) -> set[str]:
    """The exact markdownlint ids a selection admits (bare or layer-prefixed).

    Only exact ids translate to markdownlint rule names: layer prefixes and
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


def _select_admits_all(select: list[str]) -> bool:
    """True when a select list admits every markdownlint rule.

    ``["all"]`` and markdownlint-only spellings (``markdownlint``,
    ``markdownlint.``) admit markdownlint's whole layer; anything else
    narrows to specific rules.
    """
    return "all" in select or all(
        pattern in ("markdownlint", "markdownlint.") for pattern in select
    )


def _disabled_ids(ignore: list[str]) -> set[str]:
    """Exact markdownlint ids in an ignore list."""
    return {pattern for pattern in ignore if MD_RULE_ID_RE.fullmatch(pattern)}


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


def _invoke(
    group: _ConfigGroup, batch: list[Document], context: CheckContext, *, fix: bool
) -> dict:
    """Run one shim invocation over one batch of a group and return its
    parsed output.

    The payload carries the group's layers — the markdownlint tables of its
    files' rule configuration, in reading order — together with the two
    loading keys, plus the documents as strings keyed by their absolute
    paths — the keys the results come back under, so mapping findings onto
    documents is a dictionary lookup with no path resolution at all. A fix
    run adds the group's ``only`` and ``off`` lists: the shim turns off
    every rule outside them. The shim always runs the library with
    ``noInlineConfig``: markdownlint's own ``markdownlint-disable``
    comments are inert on both flows, and a fix run filters its errors
    through the ``md-check-`` directive state
    (:func:`md_check.document.directives.markdownlint_suppression`) instead.
    """
    shim = Path(str(files("md_check").joinpath("shims/markdownlint_lint.mjs")))
    settings: dict = {
        "layers": [{"name": layer.name, "table": layer.table} for layer in group.layers],
        "arrayOptions": ARRAY_OPTIONS,
    }
    if context.config.markdownlint.custom_rules:
        settings["customRules"] = context.config.markdownlint.custom_rules
    if context.config.markdownlint.module_paths:
        settings["modulePaths"] = context.config.markdownlint.module_paths
    if group.only is not None:
        settings["only"] = group.only
    if group.off:
        settings["off"] = group.off
    payload = {
        "packageDir": str(context.runtimes["markdownlint"]),
        "anchor": str(_run_root(context.config)),
        "settings": settings,
        "strings": {str(doc.absolute_path): doc.text for doc in batch},
        "fix": fix,
    }
    if fix:
        payload["suppress"] = {
            str(doc.absolute_path): markdownlint_suppression(doc) for doc in batch
        }
    with scratch_dir() as scratch:
        input_path = scratch / "markdownlint_input.json"
        input_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        run_node([str(shim), str(input_path)], TIMEOUT_S)
        out = json.loads(input_path.with_suffix(".json.out").read_text(encoding="utf-8"))
    _reject_unknown_entries(out)
    return out


def _warn_options_while_off(out: dict, warned: set[str], notify: Callable[[str], None]) -> None:
    """Report each rule an entry gave options while it was off, once a run.

    The shim lists them per group; the same layers serve every batch and
    often several groups, so a message already reported is dropped.
    """
    for entry in out["optionsWhileOff"]:
        message = (
            f"warning: {entry['given']}: {entry['rule']} is given options but stays off — "
            f"{entry['cause']} turns it off ({entry['because']}); add enabled = true to its "
            "table, or drop the options"
        )
        if message not in warned:
            warned.add(message)
            notify(message)


def _reject_unknown_entries(out: dict) -> None:
    """Stop the run when an entry names no rule, alias, or tag — the library
    would ignore it (``no-bananas = true`` disables nothing). The shim
    reports every such entry before linting; the error names each with the
    rule names one edit away. Every table was checked when it was read,
    against the built-in rule set; what reaches here was left for the
    loaded rules: the name of a custom rule.
    """
    unknown = out.get("unknownKeys", [])
    if not unknown:
        return
    names = sorted(out["ruleNames"])
    problems = [
        f"{entry['where']}: {entry['key']!r} names no rule, alias, or tag"
        f"{did_you_mean(entry['key'], names)}"
        for entry in unknown
    ]
    raise ConfigError("markdownlint rule configuration: " + "; ".join(problems))


@dataclass
class _ConfigGroup:
    """One set of documents sharing one markdownlint rule configuration."""

    docs: list[Document]
    #: The configuration's tables, in reading order.
    layers: list[MarkdownlintLayer]
    #: Under a select narrower than markdownlint's layer (fix runs only):
    #: the rule names the selection admits — the shim turns every other
    #: rule off. None when the whole layer is admitted.
    only: list[str] | None = None
    #: The rules the fix turns off besides (fix runs only): the exact ids
    #: the file's ignore vetoes and the format constraints disable.
    off: list[str] = field(default_factory=list)


def _config_groups(docs: list[Document], context: CheckContext, fix: bool) -> list[_ConfigGroup]:
    """Split the documents into groups sharing one rule configuration.

    A file's configuration is its layers
    (:func:`md_check.config.markdownlint_layers`): the files the global
    table extends and the table itself, then the same for every ``[per-file]``
    table whose glob selects the file, in config order. With ``fix``, a
    select narrower than markdownlint's layer becomes the group's ``only``
    list (:func:`_selected_rule_ids`) and the ignore vetoes and the
    format constraints its ``off`` list, so the fixer runs under the
    selection the check flow applies. The layers ride the payload's
    ``settings.layers``, never markdownlint's ``overrides`` config key:
    override filters are globs matched against each file's path, a
    spelling md-check cannot know, since ``[per-file]`` globs select by
    md-check's own match and no relative spelling exists across drives.

    The extends files are read once per run (:func:`_resolve_layers`) and
    kept in the context: the format flow groups its documents every round
    under the same configuration.
    """
    if context.markdownlint_extends is None:
        context.markdownlint_extends = _resolve_layers(context.config, context.runtimes)
    resolved = context.markdownlint_extends
    grouped: dict[str, _ConfigGroup] = {}
    for doc in docs:
        layers = _file_layers(context.config, str(doc.path), resolved)
        only: list[str] | None = None
        off: list[str] = []
        if fix:
            rules = effective_lint(context.config, str(doc.path))
            if not _select_admits_all(rules.select):
                only = sorted(_selected_rule_ids(rules))
            off = sorted(_disabled_ids(rules.ignore) | _format_disables(context.config.format))
        key = json.dumps([[(layer.name, layer.table) for layer in layers], only, off])
        group = grouped.setdefault(key, _ConfigGroup(docs=[], layers=layers, only=only, off=off))
        group.docs.append(doc)
    return list(grouped.values())


def _file_layers(
    config: Config, file: str, resolved: dict[str, list[MarkdownlintLayer]]
) -> list[MarkdownlintLayer]:
    """The tables a file's rule configuration is read from, in reading
    order: ``[global.markdownlint]``, then every matching ``[per-file]``
    table in config order — each standing for the files it extends, then
    its own entries.

    ``extends`` is a list key, and its merge (:func:`md_check.config.overlay`)
    is read here: a later table's plain list replaces the files the earlier
    tables extended — they are not read for this file, while the earlier
    tables' own entries still apply — and the extend form ``{ add = […] }``
    keeps them. A table's own files are always read before its own entries.
    """
    tables = markdownlint_layers(config, file)
    keep = max((i for i, table in enumerate(tables) if _replaces(table.table)), default=0)
    layers: list[MarkdownlintLayer] = []
    for index, table in enumerate(tables):
        own = resolved[table.name]
        layers.extend(own if index >= keep else own[-1:])
    return layers


def _replaces(table: dict) -> bool:
    """Whether a markdownlint table writes ``extends`` as a plain value —
    a replacement of the files the earlier tables extended."""
    return "extends" in table and not is_add(table["extends"])


def _resolve_layers(
    config: Config, runtimes: dict[str, Path]
) -> dict[str, list[MarkdownlintLayer]]:
    """Every markdownlint table of the configuration with the files it
    extends read, by table name: each extends file's entries as a layer of
    its own — the files a table extends, in the order written, then the
    table's own entries.
    """
    tables = markdownlint_tables(config)
    refs = {ref for table in tables for ref in _extends_refs(table.table)}
    files = _read_extends(refs, runtimes, bool(config.markdownlint.custom_rules))
    return {
        table.name: [
            *(layer for ref in _extends_refs(table.table) for layer in files[ref]),
            MarkdownlintLayer(
                table.name,
                {name: value for name, value in table.table.items() if name != "extends"},
            ),
        ]
        for table in tables
    }


def _extends_refs(table: dict) -> list[str]:
    """The files a markdownlint table extends, in the order written — a
    string, a list, or the extend form of one."""
    refs = table.get("extends", [])
    if isinstance(refs, str):
        return [refs]
    return refs["add"] if is_add(refs) else list(refs)


def _read_extends(
    refs: set[str], runtimes: dict[str, Path], has_custom: bool
) -> dict[str, list[MarkdownlintLayer]]:
    """The extends files of a configuration, each as the layers it stands
    for, every entry judged the way the configuration file's entries are
    (:func:`md_check.config.check_markdownlint_table`).

    Raises
    ------
    ConfigError
        A file cannot be read or holds an entry the rule set does not take.
    """
    if not refs:
        return {}
    shim = Path(str(files("md_check").joinpath("shims/markdownlint_extends.mjs")))
    with scratch_dir() as scratch:
        input_path = scratch / "markdownlint_extends_input.json"
        payload = {"packageDir": str(runtimes["markdownlint"]), "files": sorted(refs)}
        input_path.write_text(json.dumps(payload), encoding="utf-8")
        out = json.loads(run_node([str(shim), str(input_path)], TIMEOUT_S))
    if "problems" in out:
        detail = "; ".join(
            f"{problem['file']}: {problem['message']}" for problem in out["problems"]
        )
        raise ConfigError(f"markdownlint extends file: {detail}")
    for layers in out["files"].values():
        for layer in layers:
            check_markdownlint_table(Path(layer["name"]), layer["table"], has_custom)
    return {
        ref: [MarkdownlintLayer(layer["name"], layer["table"]) for layer in layers]
        for ref, layers in out["files"].items()
    }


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
