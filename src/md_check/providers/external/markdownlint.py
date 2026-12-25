"""markdownlint backend: the markdownlint library over all documents, mapped to Findings.

markdownlint (the npm library) is the one rule set md-check does not
implement itself: its rules form the ``markdownlint`` layer and are driven
directly through a package shim. Documents pass as strings keyed by
caller-chosen names and results come back under those same names — no
generated config files, no file discovery, no formatter round-trip. The
library receives no configuration of the user's: md-check reads every table
of a file's rule configuration itself — ``[global.markdownlint]``, the
``[per-file]`` tables whose globs select the file, and the files they
``extends`` — and resolves it here, in Python (:func:`fold`): the tables
are read layer by layer in reading order, each rule ends with one state and
one set of options, and the library is handed exactly that, one entry per
rule. A later table writes on the earlier ones by the value's shape, as
:func:`md_check.config.overlay` reads every other area: a boolean writes a
rule's state alone, a setting table merges option by option, and an array
option in the extend form ``{ add = […] }`` appends. ``extends`` under
``[per-file]`` is a list too: a plain list replaces the files the earlier
tables extended, the extend form keeps them (:func:`_file_layers`). The
configuration file's tables were checked when it was read, against the rule
set the configuration table exports from the library; the files they extend
are read here (:func:`_read_extends`) and judged by the same rules — the
chain walk is Python's, the JSONC parse the one step left to a shim. An
entry naming no built-in rule, alias, or tag is a configuration error
(:func:`_reject_unknown_entries`); with ``customRules`` naming modules it
may be a custom rule's, whose names and tags are loaded once per run
(:func:`_rule_vocabulary`) and judged the same way. Module references
resolve against the ``.md-check.toml`` directory (plus ``modulePaths``).
Front matter needs no setting: the library's built-in default strips the
``---``/``+++``/``{`` block shapes md-check itself detects. Project-level
``.markdownlint*`` files are not read — the embedded settings are the rule
set's one configuration source — but files left behind by earlier setups
are still discovered (:func:`discovered_configs`) and warned about, so a
migration gets a pointer instead of silence. Documents whose effective
per-file selection admits no markdownlint rule are not handed to the
library at all. markdownlint findings map to severity ``warn`` by default
— they are not a delivery defect until the project says so via
``[global.lint.severity]``.

A rule's state is read conservatively (:class:`md_check.config.RuleState`) —
a settings table without ``enabled`` carries options and never turns a
rule on — so a rule that is off and is given options never uses them; each
such entry is reported as a warning (:func:`_warn_options_while_off`).

Inline comments: both flows run the library with ``noInlineConfig`` —
markdownlint's own ``markdownlint-disable`` family is inert content
everywhere — and ``md-check-`` directives filter markdownlint findings
after the run (:mod:`md_check.document.directives`), the one mechanism
every layer reads.

The same shim drives the fixer for ``mdc format`` (:func:`fix_documents`):
the library has no fix mode — fixing is filtering the errors that carry
``fixInfo``, minus the ones the directive state suppresses
(:func:`md_check.document.directives.markdownlint_suppression`, the check
side's own verdicts over the rules in play), and applying ``applyFixes``
once, in memory over the raw document text; the format flow alone writes
documents. The fixer runs under the identical configuration the check flow
uses plus the rules md-check's own handling vetoes, disabled for the fix.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
import errno
from importlib.resources import files
import json
from pathlib import Path

from md_check import schema
from md_check.config import (
    GLOBAL_MARKDOWNLINT,
    Config,
    ConfigError,
    EffectiveLint,
    FormatConfig,
    MarkdownlintLayer,
    OptionsWhileOff,
    RuleState,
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
    LoadedNames,
    Severity,
    pattern_alias,
    pattern_tag,
    rule_admitted,
    selection_admits_layer,
)
from md_check.providers.base import CheckContext
from md_check.runtime.npmpkg import run_node
from md_check.util import did_you_mean, scratch_dir

#: markdownlint rules whose fixes rewrite content by design — off for
#: ``format`` unless ``[format] would_format`` names them: MD010 replaces
#: hard tabs with spaces (inside code blocks too), MD014 strips ``$``
#: command prompts, MD044 rewrites proper names. Declared in
#: ``schema/keys.yaml`` (:data:`md_check.schema.MARKDOWNLINT_FIX_OFF`) so the
#: fixer and ``docs/rules.md`` read one source. Every other markdownlint
#: fixer preserves rendering and fixes by default.
FIX_OFF_RULES = schema.MARKDOWNLINT_FIX_OFF

#: Documents per shim invocation (keeps payloads and timeouts bounded).
BATCH_SIZE = 50

#: Shim process timeout per batch (seconds).
TIMEOUT_S = 60

#: Every array option of a built-in rule, as ``"<rule>.<option>"`` mapped to
#: the list the rule reads when the option is absent — the base the extend
#: form ``{ add = […] }`` appends to.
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
        f'settings into {GLOBAL_MARKDOWNLINT} or [per-file."<glob>".markdownlint]'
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
        _warn_options_while_off(group.options_while_off, warned, context.notify)
        for start in range(0, len(group.docs), BATCH_SIZE):
            batch = group.docs[start : start + BATCH_SIZE]
            out = _invoke(group, batch, context, fix=False)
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
    layer every rule but the ids the selection admits is turned off (the
    group's ``only`` list), so exactly its rules fix — a selected rule
    keeps the enabling and the settings the user's table gives it. The
    format flow's own constraints translate just as exactly —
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
        _warn_options_while_off(group.options_while_off, warned, context.notify)
        for start in range(0, len(group.docs), BATCH_SIZE):
            batch = group.docs[start : start + BATCH_SIZE]
            out = _invoke(group, batch, context, fix=True)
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


def _format_disables(fmt: FormatConfig, loaded: LoadedNames | None = None) -> set[str]:
    """markdownlint rules the format constraints turn off."""
    disables = _disabled_ids(fmt.not_format, loaded)
    for rule in FIX_OFF_RULES:
        if not rule_admitted(f"markdownlint.{rule}", fmt.would_format, [], loaded=loaded):
            disables.add(rule)
    return disables


def _fixable(docs: list[Document], config: Config) -> list[Document]:
    """Documents the fixer may rewrite: markdownlint's targets, with a
    fixable selection.

    A select that admits markdownlint's whole layer needs no translation; a
    narrower one must name at least one markdownlint id, alias, or tag the
    selection still admits — the resolved configuration turns off every rule
    but the selected ids, so a select whose every id is ignore-vetoed leaves
    markdownlint nothing it may fix. When custom rules are declared, custom
    rule names, aliases, and tags are resolved once loaded in
    :func:`_config_groups`.
    """

    def fixable(doc: Document) -> bool:
        rules = effective_lint(config, str(doc.path))
        return selection_admits_layer(rules.select, rules.ignore, "markdownlint") and (
            _select_admits_all(rules.select)
            or bool(_selected_rule_ids(rules))
            or bool(config.markdownlint.custom_rules)
        )

    return [doc for doc in docs if fixable(doc)]


def _expand_markdownlint_patterns(
    patterns: Iterable[str], loaded: LoadedNames | None = None
) -> set[str]:
    """Markdownlint rule names addressed by rule patterns: exact ids,
    aliases, built-in tags, and the names, aliases, and tags of loaded
    custom rules."""
    ids: set[str] = set()
    ml_prefix = f"{schema.MARKDOWNLINT_LAYER}."
    custom_rules = loaded.rules if loaded is not None else ()
    for pattern in patterns:
        if (tag := pattern_tag(pattern, loaded)) is not None:
            ids.update(schema.MARKDOWNLINT_TAGS.get(tag, ()))
            if loaded is not None:
                ids.update(loaded.tags.get(tag, ()))
            continue
        if (alias := pattern_alias(pattern, loaded)) is not None:
            ids.add(alias)
            continue
        if pattern.startswith(ml_prefix):
            bare = pattern.removeprefix(ml_prefix)
        elif "." not in pattern:
            bare = pattern
        else:
            continue
        if MD_RULE_ID_RE.fullmatch(bare) or bare in custom_rules:
            ids.add(bare)
    return ids


def _selected_rule_ids(rules: EffectiveLint, loaded: LoadedNames | None = None) -> set[str]:
    """The markdownlint rule names a selection admits (exact ids, aliases,
    or tags, bare or layer-prefixed)."""
    return {
        rule_id
        for rule_id in _expand_markdownlint_patterns(rules.select, loaded)
        if rule_admitted(f"markdownlint.{rule_id}", rules.select, rules.ignore, loaded=loaded)
    }


def _select_admits_all(select: list[str]) -> bool:
    """True when a select list admits every markdownlint rule.

    ``"all"`` or a layer-wide markdownlint spelling (``markdownlint``,
    ``markdownlint.``) admits markdownlint's whole layer; anything else
    narrows to specific rules or tags.
    """
    return "all" in select or any(
        pattern in ("markdownlint", "markdownlint.") for pattern in select
    )


def _disabled_ids(ignore: list[str], loaded: LoadedNames | None = None) -> set[str]:
    """Markdownlint rule names in an ignore or not_format list (exact ids,
    aliases, or tags, bare or layer-prefixed)."""
    return _expand_markdownlint_patterns(ignore, loaded)


def custom_rule_names(context: CheckContext) -> LoadedNames:
    """What the loaded custom rules add to the rule-pattern vocabulary: each
    rule's primary name, each of its other names as an alias of that name,
    and each tag it declares with the rules carrying it. The modules load
    here when they have not yet (:func:`_custom_rules`)."""
    tags: dict[str, list[str]] = {}
    aliases: dict[str, str] = {}
    loaded = _custom_rules(context)
    for names, rule_tags in loaded:
        for tag in rule_tags:
            tags.setdefault(tag, []).append(names[0])
        for alias in names[1:]:
            aliases[alias] = names[0]
    return LoadedNames(
        rules=tuple(names[0] for names, _ in loaded),
        tags={tag: tuple(ids) for tag, ids in tags.items()},
        aliases=aliases,
    )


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


# ---------------------------------------------------------------------------
# Resolving a file's rule configuration
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Folded:
    """A file's markdownlint rule configuration, resolved from its tables:
    the entry every rule lints under (:data:`fold`), the rules an entry gave
    options while they were off, and the entries naming no rule."""

    #: One entry per rule, by the name the library reports it under:
    #: ``{enabled: true, …options}`` or ``false``.
    config: dict[str, object]
    options_while_off: list[OptionsWhileOff]
    #: ``(table, key)`` per entry naming no rule, alias, or tag, in reading
    #: order.
    unknown: list[tuple[str, str]]


def fold(
    layers: Sequence[MarkdownlintLayer],
    vocabulary: Mapping[str, tuple[str, ...]],
    *,
    only: Sequence[str] | None = None,
    off: Sequence[str] = (),
) -> Folded:
    """Resolve the tables of a file's rule configuration into one entry per
    rule.

    The tables are read in order (:func:`md_check.config.markdownlint_layers`,
    then the files they extend). A rule is on until something turns it off —
    its own ``false``, a tag's ``false``, ``enabled = false``, a ``default =
    false`` of a table for the rules no entry has switched yet — and stays
    off until something turns it back on explicitly (``true``, ``enabled =
    true``); an entry that only carries options leaves the state as it is
    and, where the rule is off, is reported (:class:`md_check.config.RuleState`).
    A later table writes on the earlier ones by the value's shape: a boolean
    writes the state alone, an entry's table writes its options option by
    option, and an array option in the extend form ``{ add = […] }`` appends
    to the list read so far — its base, when nothing wrote the option, is
    the rule's own default (:data:`ARRAY_OPTIONS`). ``vocabulary`` maps each
    name a key can address — a rule's id, an alias, a tag, exactly as spelled
    — to the rules it names; a key naming none is an unknown entry, since the
    library would ignore it. On a fix run ``only`` narrows the rules that stay
    on and ``off`` turns rules off, by rule name.
    """
    rules = sorted({rule for named in vocabulary.values() for rule in named})
    state = {rule: RuleState(True) for rule in rules}
    unknown: list[tuple[str, str]] = []
    for layer in layers:
        fallback = next(
            ((key, value) for key, value in layer.table.items() if key == "default"), None
        )
        if fallback is not None:
            for current in state.values():
                current.default(bool(fallback[1]), layer.name)
        for key, value in layer.table.items():
            if key == "default":
                continue
            named = vocabulary.get(key)
            if not named:
                unknown.append((layer.name, key))
                continue
            for rule in named:
                state[rule].write(
                    value,
                    layer.name,
                    key,
                    defaults=_array_defaults(rule),
                    extendable=_array_default_names(rule),
                )
    turned_off = set(off)
    admitted = None if only is None else set(only)
    config: dict[str, object] = {}
    for rule, current in state.items():
        runs = current.on and rule not in turned_off and (admitted is None or rule in admitted)
        config[rule] = {"enabled": True, **current.options} if runs else False
    unused = [
        OptionsWhileOff(rule, current.given, current.off_since[0], current.off_since[1])
        for rule, current in state.items()
        if current.given is not None
    ]
    return Folded(config, unused, unknown)


_ARRAY_DEFAULTS = {
    rule_id: {
        option.name: (option.default if isinstance(option.default, list) else [])
        for option in rule.options
        if "array" in option.types
    }
    for rule_id, rule in schema.MARKDOWNLINT_RULES.items()
}


def _array_defaults(rule: str) -> Mapping[str, list]:
    """The array options of ``rule`` with their default lists; none for a custom rule."""
    return _ARRAY_DEFAULTS.get(rule, {})


def _array_default_names(rule: str) -> Collection[str]:
    """The names of ``rule``'s array options; none for a custom rule."""
    return _ARRAY_DEFAULTS.get(rule, {}).keys()


def _rule_vocabulary(context: CheckContext) -> dict[str, tuple[str, ...]]:
    """Every name a markdownlint table's key can address, exactly as spelled,
    mapped to the rules it names — each built-in rule's id, its aliases, and
    its tags, as the configuration table exports them, and each loaded custom
    rule's names and tags (:func:`_custom_rules`)."""
    names: dict[str, list[str]] = {}
    for rule in schema.MARKDOWNLINT_RULES.values():
        for name in (rule.id, *rule.aliases, *rule.tags):
            names.setdefault(name, []).append(rule.id)
    for rule_names, tags in _custom_rules(context):
        for name in (*rule_names, *tags):
            names.setdefault(name, []).append(rule_names[0])
    return {name: tuple(named) for name, named in names.items()}


def _custom_rules(
    context: CheckContext,
) -> tuple[tuple[tuple[str, ...], tuple[str, ...]], ...]:
    """The custom rules ``customRules`` loads, each as its names and its
    tags; loaded once per run and kept in the context. A custom rule is a
    JavaScript module — Python cannot read its names, so the rules shim
    loads the modules and reports them, and a reference nothing answers is
    a configuration error (:func:`_missing_modules`)."""
    if context.markdownlint_custom_rules is None:
        refs = context.config.markdownlint.custom_rules
        if not refs:
            context.markdownlint_custom_rules = ()
        else:
            settings = {"customRules": refs}
            if context.config.markdownlint.module_paths:
                settings["modulePaths"] = context.config.markdownlint.module_paths
            shim = Path(str(files("md_check").joinpath("shims/markdownlint_rules.mjs")))
            with scratch_dir() as scratch:
                input_path = scratch / "markdownlint_rules_input.json"
                payload = {
                    "packageDir": str(context.runtimes["markdownlint"]),
                    "anchor": str(_run_root(context.config)),
                    "settings": settings,
                }
                input_path.write_text(json.dumps(payload), encoding="utf-8")
                out = json.loads(run_node([str(shim), str(input_path)], TIMEOUT_S))
            if out["missing"]:
                raise ConfigError(_missing_modules(context.config, refs, out["missing"]))
            context.markdownlint_custom_rules = tuple(
                (tuple(rule["names"]), tuple(rule["tags"])) for rule in out["rules"]
            )
    return context.markdownlint_custom_rules


def _missing_modules(config: Config, refs: Sequence[str], missing: Sequence[int]) -> str:
    """The message for ``customRules`` references nothing answers — no file at
    the path, no installed package — each under its entry."""
    at = f"{config.source}: " if config.source is not None else ""
    entries = "; ".join(
        f"{GLOBAL_MARKDOWNLINT}.customRules[{index}]: no module at {refs[index]}"
        for index in missing
    )
    return at + entries


def _reject_unknown_entries(
    unknown: Sequence[tuple[str, str]], vocabulary: Mapping[str, tuple[str, ...]]
) -> None:
    """Stop the run when an entry names no rule, alias, or tag — the library
    would ignore it (``no-bananas = true`` disables nothing). Every table
    was checked when it was read, against the built-in rule set; what
    reaches here was left for the loaded rules: the name of a custom rule
    that does not exist. The error names each entry with the rule names one
    edit away."""
    if not unknown:
        return
    names = sorted({rule for named in vocabulary.values() for rule in named})
    problems = [
        f"{where}: {key!r} names no rule, alias, or tag{did_you_mean(key, names)}"
        for where, key in unknown
    ]
    raise ConfigError("markdownlint rule configuration: " + "; ".join(problems))


@dataclass
class _ConfigGroup:
    """One set of documents sharing one resolved markdownlint rule
    configuration."""

    docs: list[Document]
    #: The entry every rule lints under, resolved from the documents' tables
    #: and narrowed on a fix run.
    config: dict[str, object]
    #: The options an entry gave a rule that stays off, under the tables of
    #: every document of the group.
    options_while_off: list[OptionsWhileOff] = field(default_factory=list)


def _config_groups(docs: list[Document], context: CheckContext, fix: bool) -> list[_ConfigGroup]:
    """Split the documents into groups sharing one rule configuration.

    A file's configuration is its layers
    (:func:`md_check.config.markdownlint_layers`): the files the global
    table extends and the table itself, then the same for every ``[per-file]``
    table whose glob selects the file, in config order; :func:`fold`
    resolves it. With ``fix``, a select narrower than markdownlint's layer
    becomes the ``only`` list (:func:`_selected_rule_ids`) and the ignore
    vetoes and the format constraints the ``off`` list, so the fixer runs
    under the selection the check flow applies. The layers never ride the
    payload: the library receives the resolved configuration, and documents
    whose different tables resolve alike share one invocation. An entry
    naming no rule stops the run here, before anything is linted.

    The extends files are read once per run (:func:`_resolve_layers`) and
    kept in the context: the format flow groups its documents every round
    under the same configuration.
    """
    if context.markdownlint_extends is None:
        extends_warnings: list[str] = []
        context.markdownlint_extends = _resolve_layers(
            context.config, context.runtimes, warnings=extends_warnings
        )
        for warning in dict.fromkeys(extends_warnings):
            context.notify(warning)
    resolved = context.markdownlint_extends
    vocabulary = _rule_vocabulary(context)
    if not context.markdownlint_custom_warnings and context.markdownlint_custom_rules:
        context.markdownlint_custom_warnings = True
        for warning in dict.fromkeys(
            _custom_rule_duplicates(resolved, context.markdownlint_custom_rules)
        ):
            context.notify(warning)
    loaded = custom_rule_names(context)
    grouped: dict[str, _ConfigGroup] = {}
    for doc in docs:
        layers = _file_layers(context.config, str(doc.path), resolved)
        only: list[str] | None = None
        off: list[str] = []
        if fix:
            rules = effective_lint(context.config, str(doc.path))
            if not _select_admits_all(rules.select):
                only = sorted(_selected_rule_ids(rules, loaded))
                if not only:
                    continue
            off = sorted(
                _disabled_ids(rules.ignore, loaded)
                | _format_disables(context.config.format, loaded)
            )
        folded = fold(layers, vocabulary, only=only, off=off)
        _reject_unknown_entries(folded.unknown, vocabulary)
        key = json.dumps(folded.config, sort_keys=True)
        group = grouped.setdefault(key, _ConfigGroup(docs=[], config=folded.config))
        group.docs.append(doc)
        group.options_while_off.extend(folded.options_while_off)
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


def _custom_rule_duplicates(
    resolved: Mapping[str, list[MarkdownlintLayer]],
    custom_rules: Sequence[tuple[tuple[str, ...], tuple[str, ...]]],
) -> list[str]:
    """Warn when one markdownlint table addresses the same custom rule under
    two distinct names (its primary name and an alias, or two aliases; a
    case variant of either is an unknown entry and stops the run)."""
    by_name = {name: names[0] for names, _ in custom_rules for name in names}
    warnings: list[str] = []
    seen_layers: set[str] = set()
    for layers in resolved.values():
        for layer in layers:
            if layer.name in seen_layers:
                continue
            seen_layers.add(layer.name)
            seen: dict[str, str] = {}
            for key in layer.table:
                primary = by_name.get(key)
                if primary is None:
                    continue
                prev = seen.get(primary)
                if prev is not None and prev != key:
                    warnings.append(
                        f"warning: {layer.name}: {key!r} configures {primary} again "
                        f"(already configured by {prev!r}) — the later entry wins"
                    )
                elif prev is None:
                    seen[primary] = key
    return warnings


def _resolve_layers(
    config: Config, runtimes: dict[str, Path], *, warnings: list[str] | None = None
) -> dict[str, list[MarkdownlintLayer]]:
    """Every markdownlint table of the configuration with the files it
    extends read, by table name: each extends file's entries as a layer of
    its own — the files a table extends, in the order written, then the
    table's own entries.
    """
    tables = markdownlint_tables(config)
    refs = {ref for table in tables for ref in _extends_refs(table.table)}
    files = _read_extends(refs, runtimes, bool(config.markdownlint.custom_rules), warnings=warnings)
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


@dataclass(frozen=True)
class _JsoncFile:
    """One extends file as read: its own entries (``extends`` peeled off),
    the ``extends`` references it names as written, any literal duplicate keys
    reported by the JSONC parser, or — for a file that cannot be read, is not
    JSONC, or holds no object — the problem instead."""

    table: dict | None = None
    refs: list[object] = field(default_factory=list)
    duplicates: tuple[str, ...] = ()
    problem: str | None = None


def _read_extends(
    refs: set[str],
    runtimes: dict[str, Path],
    has_custom: bool,
    *,
    warnings: list[str] | None = None,
) -> dict[str, list[MarkdownlintLayer]]:
    """The extends files of a configuration, each as the layers it stands
    for, every entry judged the way the configuration file's entries are
    (:func:`md_check.config.check_markdownlint_table`).

    Each file is read once, level by level down the chains (one parse-shim
    call per level), then the layers of every requested file are assembled
    in reading order — the files it extends, each expanded the same way,
    then its own entries — and a file reached again along its own extends
    chain is a problem, not a recursion.

    Raises
    ------
    ConfigError
        A file cannot be read or holds an entry the rule set does not take.
    """
    if not refs:
        return {}
    requested = sorted(refs)
    read: dict[Path, _JsoncFile] = {}
    parse = _jsonc_parser(runtimes["markdownlint"])
    pending = [Path(ref).resolve() for ref in requested]
    while pending:
        pending = _read_level(pending, parse, read)
    files: dict[str, list[MarkdownlintLayer]] = {}
    for ref in requested:
        root = Path(ref).resolve()
        layers, problem = _extend_layers(root, read, frozenset({root}))
        if problem is not None:
            raise ConfigError(f"markdownlint extends file: {problem}")
        files[ref] = layers
    for layers in files.values():
        for layer in layers:
            layer_path = Path(layer.name)
            layer_warnings = check_markdownlint_table(layer_path, layer.table, has_custom)
            if warnings is not None:
                for key in read[layer_path].duplicates:
                    warnings.append(
                        f"warning: {layer.name}: duplicate key {key!r} — the later entry wins"
                    )
                warnings.extend(layer_warnings)
    return files


def _read_level(
    level: list[Path],
    parse: Callable[[dict[str, str]], dict[Path, tuple[object, tuple[str, ...], str | None]]],
    read: dict[Path, _JsoncFile],
) -> list[Path]:
    """Read and parse one level of extends files into ``read`` (a file no
    level read before): its own entries and the references it names, or its
    problem. Returns the files the level's references name that were not
    seen yet — the next level."""
    texts: dict[str, str] = {}
    for file in level:
        try:
            texts[str(file)] = file.read_bytes().decode("utf-8", "replace")
        except OSError as err:
            read[file] = _JsoncFile(problem=_unreadable(file, err))
    for file, (value, duplicates, problem) in parse(texts).items():
        read[file] = _jsonc_file(file, value, duplicates, problem)
    return [
        target
        for file in level
        if read[file].problem is None
        for target in _nested_refs(file, read[file].refs)
        if target not in read
    ]


def _jsonc_file(
    file: Path, value: object, duplicates: tuple[str, ...], problem: str | None
) -> _JsoncFile:
    """One parsed extends file: its problem, or its own entries (``extends``
    peeled off) with the references it names."""
    if problem is not None:
        return _JsoncFile(problem=problem)
    if not isinstance(value, dict):
        return _JsoncFile(problem=f"{file}: does not hold a JSON object")
    return _JsoncFile(
        table={name: item for name, item in value.items() if name != "extends"},
        refs=[] if "extends" not in value else _flattened(value["extends"]),
        duplicates=duplicates,
    )


def _nested_refs(file: Path, refs: list[object]) -> list[Path]:
    """The files the references of ``file`` name: a reference resolves
    against the directory of the file naming it; one that is no file name
    names none — it is judged when the chain is assembled."""
    return [(file.parent / ref).resolve() for ref in refs if isinstance(ref, str) and ref.strip()]


def _unreadable(file: Path, err: OSError) -> str:
    """The problem line of a file that cannot be read, naming the error the
    way the file system does (``ENOENT``)."""
    code = errno.errorcode.get(err.errno, err.errno)
    return f"{file}: cannot be read ({code})"


def _flattened(refs: object) -> list[object]:
    """The references an ``extends`` value names: a string is one, a list is
    its items with one nesting level flattened."""
    listed = refs if isinstance(refs, list) else [refs]
    return [item for entry in listed for item in (entry if isinstance(entry, list) else [entry])]


def _extend_layers(
    file: Path, read: Mapping[Path, _JsoncFile], chain: frozenset[Path]
) -> tuple[list[MarkdownlintLayer], str | None]:
    """The layers one file stands for, walked depth first in reading order,
    or the first problem met along the way: a file reached again along its
    own extends chain (``chain``) is a problem, not a recursion."""
    status = read[file]
    if status.problem is not None:
        return [], status.problem
    layers: list[MarkdownlintLayer] = []
    for ref in status.refs:
        if not isinstance(ref, str) or not ref.strip():
            return [], f"{file}: extends {json.dumps(ref, ensure_ascii=False)}: not a file"
        target = (file.parent / ref).resolve()
        if target in chain:
            return [], (
                f"{target}: is reached again along its own extends chain ({file} extends it)"
            )
        nested, problem = _extend_layers(target, read, chain | {target})
        if problem is not None:
            return [], problem
        layers.extend(nested)
    layers.append(MarkdownlintLayer(str(file), status.table))
    return layers, None


def _jsonc_parser(
    package_dir: Path,
) -> Callable[[dict[str, str]], dict[Path, tuple[object, tuple[str, ...], str | None]]]:
    """A batched JSONC parser over the parse shim: texts by file name in,
    each file's parsed value and literal duplicate keys — or its problem line
    — out. Reading a file, walking a chain, and judging an entry are Python's;
    the parse is the one step that needs the npm package."""
    shim = shim_path("jsonc_parse.mjs")

    def parse(texts: dict[str, str]) -> dict[Path, tuple[object, tuple[str, ...], str | None]]:
        if not texts:
            return {}
        with scratch_dir() as scratch:
            input_path = scratch / "jsonc_parse_input.json"
            payload = {"packageDir": str(package_dir), "texts": texts}
            input_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            results = json.loads(run_node([str(shim), str(input_path)], TIMEOUT_S))["results"]
        return {
            Path(name): (
                (entry["value"], tuple(entry.get("duplicates", ())), None)
                if entry["ok"]
                else (None, (), f"{name}: is not valid JSONC: {entry['error']}")
            )
            for name, entry in results.items()
        }

    return parse


def _invoke(
    group: _ConfigGroup, batch: list[Document], context: CheckContext, *, fix: bool
) -> dict:
    """Run one shim invocation over one batch of a group and return its
    parsed output.

    The payload carries the group's resolved rule configuration and the two
    loading keys, plus the documents as strings keyed by their absolute
    paths — the keys the results come back under, so mapping findings onto
    documents is a dictionary lookup with no path resolution at all. A fix
    run adds each document's suppression verdicts
    (:func:`md_check.document.directives.markdownlint_suppression`): the
    shim drops the errors a directive covers before applying fixes. The
    shim always runs the library with ``noInlineConfig``: markdownlint's own
    ``markdownlint-disable`` comments are inert on both flows.
    """
    settings: dict = {}
    if context.config.markdownlint.custom_rules:
        settings["customRules"] = context.config.markdownlint.custom_rules
    if context.config.markdownlint.module_paths:
        settings["modulePaths"] = context.config.markdownlint.module_paths
    payload: dict = {
        "packageDir": str(context.runtimes["markdownlint"]),
        "anchor": str(_run_root(context.config)),
        "settings": settings,
        "config": group.config,
        "strings": {str(doc.absolute_path): doc.text for doc in batch},
        "fix": fix,
    }
    if fix:
        loaded = custom_rule_names(context)
        payload["suppress"] = {
            str(doc.absolute_path): markdownlint_suppression(doc, group.config, loaded=loaded)
            for doc in batch
        }
    with scratch_dir() as scratch:
        input_path = scratch / "markdownlint_input.json"
        input_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        run_node([str(shim_path("markdownlint_lint.mjs")), str(input_path)], TIMEOUT_S)
        out = json.loads(input_path.with_suffix(".json.out").read_text(encoding="utf-8"))
    return out


def shim_path(name: str) -> Path:
    """The installed path of a shim script."""
    return Path(str(files("md_check").joinpath("shims", name)))


def _warn_options_while_off(
    unused: Sequence[OptionsWhileOff], warned: set[str], notify: Callable[[str], None]
) -> None:
    """Report each rule an entry gave options while it was off, once a run.

    The same tables serve every batch and often several groups, so a
    message already reported is dropped.
    """
    for entry in unused:
        message = entry.message()
        if message not in warned:
            warned.add(message)
            notify(message)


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
