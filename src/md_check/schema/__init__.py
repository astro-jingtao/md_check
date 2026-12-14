"""The configuration table: every key ``.md-check.toml`` accepts, its default, its allowed values, and its notes.

The table is data, kept in two YAML files next to this module and read here
when the package is imported — nothing is spelled in Python — and the two
are one table in memory: ``keys.yaml`` is md-check's own part, one entry per
table of the configuration file, every key gathered under its own name with
its default, its allowed values, and its notes; ``markdownlint.yaml`` is the
part exported from markdownlint (its rules, their aliases and tags, and
every option each rule takes — :mod:`md_check.schema.__main__` regenerates
it from the library's own configuration schema at the pinned version), the
vocabulary of the ``[global.markdownlint]`` section. Both are read with
:func:`load_table`, which refuses a repeated key.

In the own part every key of a section is one entry under the key's name. A
rule key is named after the rule it configures (``rule`` is the id a finding
carries) and takes ``true``, ``false``, or a table of ``enabled`` and the
rule's options; md-check's own rule ids are thereby data — the rule keys of
the file (:data:`OWN_RULES`) — and nothing lists them a second time. This
module parses no configuration: :mod:`md_check.config` reads a config file
through the table — a key that is present is validated by the parser its
``kind`` names and used, a key that is absent takes the ``default`` the table
states, and a key the table does not list is a configuration error — and
``docs/config.md`` carries the key entries rendered from it
(:func:`render_keys`), so the documented default and allowed values are the
ones the code applies, and ``docs/rules.md`` the rule table of each layer (:func:`render_rules`).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from importlib.resources import files
import re
from typing import Any

import yaml

from md_check.util import with_article

__all__ = [
    "ANY",
    "GIT",
    "LAYERS",
    "MARKDOWNLINT_ALIASES",
    "MARKDOWNLINT_FIX_OFF",
    "MARKDOWNLINT_LAYER",
    "MARKDOWNLINT_NAMES",
    "MARKDOWNLINT_POSITIONAL_OPTIONS",
    "MARKDOWNLINT_RULES",
    "MARKDOWNLINT_TAGS",
    "MARKDOWNLINT_TAGS_BY_NAME",
    "MARKDOWNLINT_VERSION",
    "MARKDOWNLINT_VOCABULARY",
    "NO_FIX",
    "OWN_RULES",
    "OWN_RULES_BY_LAYER",
    "OWN_RULES_BY_NAME",
    "OWN_RULE_KEYS",
    "SECTIONS",
    "Key",
    "Option",
    "P",
    "Rule",
    "Section",
    "Value",
    "alias_canonical",
    "default",
    "defaults",
    "dump_table",
    "load_table",
    "render_block",
    "render_defaults",
    "render_keys",
    "render_rules",
    "rule_named",
    "rules_named",
    "sync_keys",
    "tag_canonical",
    "tag_named",
    "toml_literal",
    "written_default",
]

#: The any-value of the storage conventions ``encoding`` and ``line_ending``:
#: every encoding, every line ending is accepted and the two rules report
#: nothing. It is the default of both — an absent key is this value.
ANY = "*"

#: The ``line_ending`` spelling that takes the convention from the
#: repository's git configuration.
GIT = "git"

#: The two data files of the table, inside the package.
KEYS_FILE = "keys.yaml"
MARKDOWNLINT_FILE = "markdownlint.yaml"


class _StrictLoader(yaml.SafeLoader):
    """The safe loader with one refusal added: a mapping key that repeats.
    ``yaml.safe_load`` keeps the last of two equal keys and says nothing — in
    a table of names, that would drop an entry silently."""


def _construct_mapping(loader: yaml.SafeLoader, node: yaml.Node, deep: bool = False) -> dict:
    mapping: dict = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            problem = f"found duplicate key {key!r}"
            raise yaml.constructor.ConstructorError(None, None, problem, key_node.start_mark)
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


class _Dumper(yaml.SafeDumper):
    """The safe dumper with its block sequences indented under their key."""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        super().increase_indent(flow, False)


def load_table(text: str) -> object:
    """One data file of the table, parsed; a repeated key stops the import."""
    return yaml.load(text, Loader=_StrictLoader)


def dump_table(data: object) -> str:
    """``data`` as the text of a data file of the table: block style, keys in
    insertion order, no line broken."""
    return yaml.dump(
        data,
        Dumper=_Dumper,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=10000,
    )


#: The layer markdownlint's rules form: their ids read ``markdownlint.MD###``.
MARKDOWNLINT_LAYER = "markdownlint"


@dataclass(frozen=True)
class Value:
    """One allowed spelling of a key's value and what it means.

    A literal spelling (``True``, ``"lf"``, ``""``) is a value the key takes
    as written — an enum key's parser admits exactly its literal spellings,
    and the document renders it in TOML. A placeholder (``<integer>``,
    ``<layer>.<name>``, ``{ words = […] }``) names a family of spellings or a
    shape and documents alone; :func:`P` builds one.
    """

    spelling: str | bool | int
    meaning: str
    placeholder: bool = False


def P(spelling: str, meaning: str) -> Value:
    """A placeholder :class:`Value` — a family of spellings, not one value."""
    return Value(spelling, meaning, placeholder=True)


@dataclass(frozen=True)
class Key:
    """One configuration key of a section.

    A rule key (``rule`` set) configures one rule of md-check's own and takes
    ``true``, ``false``, or a table of ``enabled`` and the rule's options:
    ``enabled`` is the state an absent key leaves the rule in, ``description``
    says what the rule flags, ``options`` lists each option as a key of its
    own, and ``check`` and ``format`` word the rule's row of the rules
    reference — how its check stands by default (opening with ``on`` or
    ``off`` as ``enabled`` has it) and what ``mdc format`` does with what it
    flags (:data:`NO_FIX` when nothing fixes it). A key of kind ``table`` is a
    setting no rule owns and lists its own keys under ``options`` the same way.
    Every other key carries ``kind`` — the parser that validates a present
    value (the ``PARSERS`` table of :mod:`md_check.config`). Every key carries
    ``default``, what an absent key means, as the tree the effective settings
    of a file start from (a rule's: ``enabled`` and each option's default);
    ``allowed`` lists what a plain key accepts, each spelling with its
    meaning; ``notes`` carries what is true of the key beyond its values;
    ``minimum`` bounds an integer; ``global_only`` marks a key that cannot
    appear under ``[per-file]``.
    """

    name: str
    kind: str
    default: Any
    allowed: tuple[Value, ...] = ()
    notes: tuple[str, ...] = ()
    minimum: int | None = None
    global_only: bool = False
    rule: str | None = None
    description: str = ""
    enabled: bool = True
    options: tuple[Key, ...] = ()
    check: str = ""
    format: str = ""


@dataclass(frozen=True)
class Section:
    """One table of the configuration file.

    ``path`` is the TOML path under ``[global]`` spelling (``render``); the
    ``[global.]`` prefix and a ``[per-file."<glob>".]`` prefix both address it.
    A section with ``per_file`` false cannot appear under ``[per-file]``; one
    with ``top_level`` true sits at the top level of the file (``[runtime]``)
    instead of under ``[global]``. ``open`` names a key space beyond the
    section's own keys — every further key of the file's table is read against
    it (``markdownlint``: the rule set the exported part of the table holds).
    """

    path: str
    title: str
    keys: tuple[Key, ...]
    per_file: bool = True
    top_level: bool = False
    open: str | None = None


@dataclass(frozen=True)
class Option:
    """One option a markdownlint rule takes, as the library's own
    configuration schema declares it.

    ``types`` are the JSON type names the value may have (``boolean``,
    ``string``, ``integer``, ``array``, ``null``), ``enum`` the strings it may
    be, ``minimum``/``maximum`` its integer bounds, ``items`` the JSON type of
    an array's elements and ``pattern`` a regular expression each of them
    matches, and ``default`` what the rule reads when the option is absent
    (None: the rule has no default for it).
    """

    name: str
    types: tuple[str, ...]
    default: Any = None
    enum: tuple[str, ...] = ()
    minimum: int | None = None
    maximum: int | None = None
    items: str | None = None
    pattern: str | None = None


@dataclass(frozen=True)
class Rule:
    """One markdownlint rule: its id (``MD013``), the aliases its settings
    can be keyed by, the tags it carries, its description as the library
    words it, whether the rule carries a fixer (``fixable``), and the options
    it takes."""

    id: str
    description: str
    fixable: bool = False
    aliases: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    options: tuple[Option, ...] = ()

    def option(self, name: str) -> Option | None:
        """The option the rule takes under ``name``; None when it takes none so named."""
        for option in self.options:
            if option.name == name:
                return option
        return None


def _read_table(name: str) -> dict:
    """One data file of the table, parsed."""
    return load_table(files(__package__).joinpath(name).read_text(encoding="utf-8"))


def _fields(row: dict, allowed: tuple[str, ...], where: str, file: str = KEYS_FILE) -> dict:
    """``row`` checked to hold only ``allowed`` fields — a hand edit of the
    data file that adds or misspells a field is named, not ignored."""
    unknown = sorted(set(row) - set(allowed))
    if unknown:
        msg = f"{file}: {where}: unknown fields {unknown} (allowed: {', '.join(sorted(allowed))})"
        raise ValueError(msg)
    return row


def _load_value(row: dict, where: str) -> Value:
    fields = _fields(row, ("spelling", "meaning", "placeholder"), where)
    return Value(
        spelling=fields["spelling"],
        meaning=fields["meaning"],
        placeholder=fields.get("placeholder", False),
    )


def _load_values(rows: list[dict], where: str) -> tuple[Value, ...]:
    return tuple(_load_value(row, f"{where}[{index}]") for index, row in enumerate(rows))


def _load_key(row: dict, shared: dict[str, tuple[Value, ...]], where: str) -> Key:
    """One key entry, its options (a rule's, or a table key's own keys) read
    the same way; the entry's default is assembled from what it states — a
    rule's from ``enabled`` and its options' defaults."""
    shaped = isinstance(row, dict) and isinstance(row.get("name"), str)
    if not shaped:
        msg = f"{KEYS_FILE}: {where}: a key entry is a table with a name"
        raise ValueError(msg)
    at = f"{where}.{row['name']}"
    fields = _fields(row, _KEY_FIELDS, at)
    name = row["name"]
    kind, rule = _key_kind(fields, name, at)
    options = tuple(
        _load_key(option, shared, f"{at}.options") for option in fields.get("options", ())
    )
    for option in options:
        nested = option.options or option.rule is not None
        if nested:
            msg = f"{KEYS_FILE}: {at}.options.{option.name}: an option is a plain key"
            raise ValueError(msg)
    default = _key_default(fields, kind, rule, options, at)
    return Key(
        name=name,
        kind=kind,
        default=default,
        allowed=_key_allowed(fields, shared, at),
        notes=_notes(fields, at),
        minimum=fields.get("minimum"),
        global_only=fields.get("global_only", False),
        rule=rule,
        description=_typed(fields, "description", str, at) if "description" in fields else "",
        enabled=default.get("enabled", True) if isinstance(default, dict) else True,
        options=options,
        check=_check_cell(fields, rule, default, at),
        format=_format_cell(fields, rule, at),
    )


def _check_cell(fields: dict, rule: str | None, default: Any, at: str) -> str:
    """The rules reference's Check cell of a rule key: required, and opening
    with the state ``enabled`` gives the rule. A key that is no rule's carries
    none."""
    if rule is None:
        if "check" in fields:
            msg = f"{KEYS_FILE}: {at}: only a rule key carries check"
            raise ValueError(msg)
        return ""
    if "check" not in fields:
        msg = f"{KEYS_FILE}: {at}: a rule key carries check — how its check stands by default"
        raise ValueError(msg)
    check = _typed(fields, "check", str, at)
    state = "on" if default["enabled"] else "off"
    if not re.match(rf"{state}\b", check):
        msg = (
            f"{KEYS_FILE}: {at}.check: must open with {state!r} — enabled gives the rule that state"
        )
        raise ValueError(msg)
    return check


def _format_cell(fields: dict, rule: str | None, at: str) -> str:
    """The rules reference's fix cell of a rule key: required — the fix in a
    sentence, or :data:`NO_FIX`. A key that is no rule's carries none."""
    if rule is None:
        if "format" in fields:
            msg = f"{KEYS_FILE}: {at}: only a rule key carries format"
            raise ValueError(msg)
        return ""
    if "format" not in fields:
        msg = f"{KEYS_FILE}: {at}: a rule key carries format — what `mdc format` does with it"
        raise ValueError(msg)
    return _typed(fields, "format", str, at)


def _key_kind(fields: dict, name: str, at: str) -> tuple[str, str | None]:
    """The kind of a key entry and the rule it configures: a rule key carries
    ``rule`` and no kind of its own, a table key lists keys, a plain key
    carries its parser's kind."""
    kind = fields.get("kind", "rule")
    rule = fields.get("rule")
    if rule is None:
        if kind == "rule":
            msg = f"{KEYS_FILE}: {at}: kind rule names no rule — a plain key carries its own kind"
            raise ValueError(msg)
        if kind == "table" and not fields.get("options"):
            msg = f"{KEYS_FILE}: {at}: a table key lists its keys under options"
            raise ValueError(msg)
        return kind, None
    _typed(fields, "rule", str, at)
    if kind != "rule":
        msg = f"{KEYS_FILE}: {at}: a rule key has no kind — its parser is the rule's"
        raise ValueError(msg)
    if key_name(rule.split(".", 1)[1]) != name:
        expected = key_name(rule.split(".", 1)[1])
        msg = (
            f"{KEYS_FILE}: {at}: a rule key is named after its rule, in snake_case — "
            f"{rule} is configured by {expected!r}"
        )
        raise ValueError(msg)
    return kind, rule


def _key_default(
    fields: dict, kind: str, rule: str | None, options: tuple[Key, ...], at: str
) -> Any:
    """What an absent key means: a rule's state with each option at its
    default (assembled, never written), a table key's keys likewise, a plain
    key's written ``default``."""
    structured = rule is not None or kind == "table"
    if structured and "default" in fields:
        msg = f"{KEYS_FILE}: {at}: the default is not written — it follows from enabled and the options"
        raise ValueError(msg)
    if rule is not None:
        return {
            "enabled": _typed(fields, "enabled", bool, at),
            **{o.name: o.default for o in options},
        }
    if kind == "table":
        return {option.name: option.default for option in options}
    return fields.get("default")


def _key_allowed(fields: dict, shared: dict[str, tuple[Value, ...]], at: str) -> tuple[Value, ...]:
    """The allowed spellings a key lists, or the shared list it names."""
    allowed = fields.get("allowed", [])
    if isinstance(allowed, str):
        if allowed not in shared:
            msg = f"{KEYS_FILE}: {at}.allowed: no shared value list named {allowed!r}"
            raise ValueError(msg)
        return shared[allowed]
    return _load_values(allowed, f"{at}.allowed")


def key_name(rule_name: str) -> str:
    """The configuration key that configures a rule: its name in snake_case."""
    return rule_name.replace("-", "_")


def _typed(row: dict, field: str, kind: type, where: str) -> object:
    """One field of an entry, checked to be of its kind — a hand edit that
    writes a string where a boolean belongs is named, not carried (a boolean
    is no integer)."""
    value = row[field]
    wrong = not isinstance(value, kind) or (kind is not bool and isinstance(value, bool))
    if wrong:
        msg = (
            f"{KEYS_FILE}: {where}.{field}: must be {with_article(_kind_name(kind))}, "
            f"not {with_article(_kind_name(type(value)))}"
        )
        raise ValueError(msg)
    return value


_KIND_NAMES = {bool: "boolean", int: "integer", str: "string"}


def _kind_name(kind: type) -> str:
    """A Python type as the message words it: ``bool`` is a boolean."""
    return _KIND_NAMES.get(kind, kind.__name__)


def _notes(fields: dict, where: str) -> tuple[str, ...]:
    notes = fields.get("notes", [])
    if not isinstance(notes, list) or not all(isinstance(note, str) for note in notes):
        msg = f"{KEYS_FILE}: {where}.notes: must be a list of strings"
        raise ValueError(msg)
    return tuple(notes)


def _load_section(row: dict, shared: dict[str, tuple[Value, ...]]) -> Section:
    fields = _fields(
        row,
        ("path", "title", "per_file", "top_level", "open", "keys"),
        f"section {row.get('path')}",
    )
    where = f"section {fields['path']}.keys"
    return Section(
        path=fields["path"],
        title=fields["title"],
        keys=tuple(_load_key(key, shared, where) for key in fields["keys"]),
        per_file=fields.get("per_file", True),
        top_level=fields.get("top_level", False),
        open=fields.get("open"),
    )


#: The fields a key entry of the own part may carry.
_KEY_FIELDS = (
    "name",
    "kind",
    "rule",
    "description",
    "enabled",
    "check",
    "format",
    "default",
    "allowed",
    "notes",
    "minimum",
    "global_only",
    "options",
)


def _load_own() -> tuple[dict[str, Section], tuple[str, ...], tuple[str, ...], frozenset[str]]:
    """The table's own part, read from its data file: the sections, the
    layers, md-check's own rule ids (the rule keys of the sections, in the
    file's order), the fixable markdownlint rules left off by default in
    ``mdc format`` until ``would_format`` names them, and the markdownlint
    array options whose element order carries meaning. A rule id whose layer
    is not listed, or one two keys configure, is a hand edit to name."""
    raw = _read_table(KEYS_FILE)
    tables = {
        "sections",
        "shared",
        "layers",
        "markdownlint_fix_off",
        "markdownlint_positional_options",
    }
    unknown = sorted(set(raw) - tables)
    if unknown:
        msg = f"{KEYS_FILE}: unknown tables {unknown} (allowed: {', '.join(sorted(tables))})"
        raise ValueError(msg)
    shared = {
        name: _load_values(
            _fields(spec, ("allowed",), f"shared.{name}")["allowed"], f"shared.{name}.allowed"
        )
        for name, spec in raw.get("shared", {}).items()
    }
    sections = [_load_section(row, shared) for row in raw["sections"]]
    layers = tuple(raw.get("layers", ()))
    fix_off_raw = _string_list(raw, "markdownlint_fix_off")
    positional_raw = _string_list(raw, "markdownlint_positional_options")
    rules: list[str] = []
    for section in sections:
        for key in section.keys:
            if key.rule is None:
                continue
            if key.rule.split(".", 1)[0] not in layers:
                msg = (
                    f"{KEYS_FILE}: rule {key.rule!r} opens with no listed layer "
                    f"(layers: {', '.join(layers)})"
                )
                raise ValueError(msg)
            if key.rule in rules:
                msg = f"{KEYS_FILE}: rule {key.rule!r} is configured by two keys"
                raise ValueError(msg)
            rules.append(key.rule)
    return (
        {section.path: section for section in sections},
        layers,
        tuple(rules),
        frozenset(fix_off_raw),
        frozenset(positional_raw),
    )


def _string_list(raw: dict, table: str) -> list[str]:
    """One top-level table of the own part that is a list of strings."""
    value = raw.get(table, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        msg = f"{KEYS_FILE}: {table}: must be a list of strings"
        raise ValueError(msg)
    return value


SECTIONS, LAYERS, OWN_RULES, MARKDOWNLINT_FIX_OFF, MARKDOWNLINT_POSITIONAL_OPTIONS = _load_own()

#: md-check's own rule ids by layer, in the data file's order.
OWN_RULES_BY_LAYER: dict[str, tuple[str, ...]] = {
    layer: tuple(rule_id for rule_id in OWN_RULES if rule_id.split(".", 1)[0] == layer)
    for layer in LAYERS
}


def _rules_by_name(rule_ids: tuple[str, ...]) -> dict[str, list[str]]:
    """Rule ids grouped by bare name, in the order given."""
    by_name: dict[str, list[str]] = {}
    for rule_id in rule_ids:
        by_name.setdefault(rule_id.split(".", 1)[1], []).append(rule_id)
    return by_name


#: md-check's own rule ids by bare name — the part after the layer's dot —
#: in the data file's order. A bare name a rule pattern writes names these
#: rules; two entries under one name make the name ambiguous.
OWN_RULES_BY_NAME = _rules_by_name(OWN_RULES)

#: Where each own rule is configured: its rule id mapped to the section and
#: the key that carry it.
OWN_RULE_KEYS: dict[str, tuple[str, str]] = {
    key.rule: (section.path, key.name)
    for section in SECTIONS.values()
    for key in section.keys
    if key.rule is not None
}


def _load_option(row: dict, where: str) -> Option:
    fields = _fields(
        row,
        ("name", "types", "default", "enum", "minimum", "maximum", "items", "pattern"),
        where,
        MARKDOWNLINT_FILE,
    )
    return Option(
        name=fields["name"],
        types=tuple(fields["types"]),
        default=fields.get("default"),
        enum=tuple(fields.get("enum", ())),
        minimum=fields.get("minimum"),
        maximum=fields.get("maximum"),
        items=fields.get("items"),
        pattern=fields.get("pattern"),
    )


def _load_rule(row: dict, tags: dict[str, tuple[str, ...]]) -> Rule:
    where = f"rule {row.get('id')}"
    fields = _fields(
        row, ("id", "description", "fixable", "aliases", "options"), where, MARKDOWNLINT_FILE
    )
    rule_id = fields["id"]
    if "fixable" not in fields or not isinstance(fields["fixable"], bool):
        actual = (
            "missing"
            if "fixable" not in fields
            else with_article(_kind_name(type(fields["fixable"])))
        )
        msg = f"{MARKDOWNLINT_FILE}: {where}.fixable: must be a boolean, not {actual}"
        raise ValueError(msg)
    return Rule(
        id=rule_id,
        description=fields["description"],
        fixable=fields["fixable"],
        aliases=tuple(fields.get("aliases", ())),
        tags=tuple(sorted(tag for tag, ids in tags.items() if rule_id in ids)),
        options=tuple(
            _load_option(option, f"{where}.options") for option in fields.get("options", ())
        ),
    )


def _load_markdownlint() -> tuple[
    str,
    dict[str, Rule],
    dict[str, str],
    dict[str, tuple[str, ...]],
    dict[str, tuple[str, ...]],
    dict[str, str],
    dict[str, str],
]:
    """The exported part, read from its data file: the library's version,
    its rules by id, every name a rule's settings can be keyed by (its id
    and its aliases, upper-cased — the library matches names without regard
    to case) mapped to the id, each tag mapped to the rules carrying it
    (both upper-cased and by canonical spelling), and each of a tag and an
    alias mapped upper-cased to its canonical spelling."""
    raw = _read_table(MARKDOWNLINT_FILE)
    unknown = sorted(set(raw) - {"version", "tags", "rules"})
    if unknown:
        msg = f"{MARKDOWNLINT_FILE}: unknown tables {unknown} (allowed: rules, tags, version)"
        raise ValueError(msg)
    tags = {tag: tuple(ids) for tag, ids in raw.get("tags", {}).items()}
    rules = {rule.id: rule for rule in (_load_rule(row, tags) for row in raw["rules"])}
    names = {name.upper(): rule.id for rule in rules.values() for name in (rule.id, *rule.aliases)}
    aliases = {alias.upper(): alias for rule in rules.values() for alias in rule.aliases}
    return (
        raw["version"],
        rules,
        names,
        {tag.upper(): ids for tag, ids in tags.items()},
        tags,
        {tag.upper(): tag for tag in tags},
        aliases,
    )


(
    MARKDOWNLINT_VERSION,
    MARKDOWNLINT_RULES,
    MARKDOWNLINT_NAMES,
    MARKDOWNLINT_TAGS,
    MARKDOWNLINT_TAGS_BY_NAME,
    _MARKDOWNLINT_TAG_NAMES,
    _MARKDOWNLINT_ALIAS_NAMES,
) = _load_markdownlint()

#: Every alias a built-in markdownlint rule's settings can be keyed by, in
#: its canonical spelling, mapped to the rule's id: a rule pattern names a
#: rule by an alias exactly as a settings key does (``line-length`` is
#: ``MD013``).
MARKDOWNLINT_ALIASES: dict[str, str] = {
    alias: rule.id for rule in MARKDOWNLINT_RULES.values() for alias in rule.aliases
}

rule_layers = {rule_id.split(".", 1)[0] for rule_id in OWN_RULES}
if MARKDOWNLINT_RULES:
    rule_layers.add(MARKDOWNLINT_LAYER)
if rule_layers != set(LAYERS):
    _unlisted = sorted(rule_layers - set(LAYERS))
    _empty = sorted(set(LAYERS) - rule_layers)
    raise ValueError(
        f"{KEYS_FILE}: layers {_unlisted} hold rules but are not listed; "
        f"layers {_empty} are listed but hold no rule"
    )


def _check_markdownlint_fix_off(fix_off: frozenset[str], rules: dict[str, Rule]) -> None:
    """Every id in ``markdownlint_fix_off`` must name a fixable markdownlint rule."""
    for rule_id in sorted(fix_off):
        if rule_id not in rules:
            msg = f"{KEYS_FILE}: markdownlint_fix_off: {rule_id!r} names no markdownlint rule"
            raise ValueError(msg)
        if not rules[rule_id].fixable:
            msg = f"{KEYS_FILE}: markdownlint_fix_off: {rule_id!r} carries no fixer"
            raise ValueError(msg)


_check_markdownlint_fix_off(MARKDOWNLINT_FIX_OFF, MARKDOWNLINT_RULES)


def _check_markdownlint_positional_options(
    positional: frozenset[str], rules: dict[str, Rule]
) -> None:
    """Every entry in ``markdownlint_positional_options`` must name an array
    option of a markdownlint rule, as ``MD022.lines_above``."""
    for entry in sorted(positional):
        rule_id, _, option_name = entry.partition(".")
        rule = rules.get(rule_id)
        option = rule.option(option_name) if rule is not None else None
        if option is None or "array" not in option.types:
            msg = f"{KEYS_FILE}: markdownlint_positional_options: {entry!r} names no markdownlint array option"
            raise ValueError(msg)


_check_markdownlint_positional_options(MARKDOWNLINT_POSITIONAL_OPTIONS, MARKDOWNLINT_RULES)

#: Every key a markdownlint table accepts for a rule's setting, as the
#: library spells it: the rule ids, their aliases, and the tags.
MARKDOWNLINT_VOCABULARY: tuple[str, ...] = tuple(
    sorted(
        {
            name
            for rule in MARKDOWNLINT_RULES.values()
            for name in (rule.id, *rule.aliases, *rule.tags)
        }
    )
)


def rule_named(name: str) -> Rule | None:
    """The rule a markdownlint configuration key names — its id or one of
    its aliases, in any case — or None when it names no rule."""
    rule_id = MARKDOWNLINT_NAMES.get(name.upper())
    return None if rule_id is None else MARKDOWNLINT_RULES[rule_id]


def tag_named(name: str) -> tuple[str, ...] | None:
    """The rules a markdownlint configuration key names as one of their
    tags, in any case; None when it names no tag."""
    return MARKDOWNLINT_TAGS.get(name.upper())


def tag_canonical(name: str) -> str | None:
    """The canonical spelling of a built-in markdownlint tag, matched without
    regard to case; None when ``name`` names no tag."""
    return _MARKDOWNLINT_TAG_NAMES.get(name.upper())


def alias_canonical(name: str) -> str | None:
    """The canonical spelling of a built-in markdownlint rule's alias, matched
    without regard to case; None when ``name`` names no alias."""
    return _MARKDOWNLINT_ALIAS_NAMES.get(name.upper())


def rules_named(key: str) -> tuple[str, ...]:
    """The rule ids a markdownlint configuration key addresses: the one rule
    its id or an alias names, every rule of a tag it names, none otherwise."""
    if (rule := rule_named(key)) is not None:
        return (rule.id,)
    return tag_named(key) or ()


def default(section: str, key: str) -> object:
    """The default the table gives ``key`` of ``section`` — a fresh copy of
    the tree an absent key means."""
    return _copy(_key(section, key).default)


def defaults(section: str) -> dict:
    """Every key of ``section`` at the default the table states: the tree the
    effective settings of a file start from — a fresh copy."""
    return {key.name: _copy(key.default) for key in SECTIONS[section].keys}


def render_keys(section: str) -> str:
    """The document entries of ``section``'s keys, one list item per key.

    A key is a bullet carrying its name — a rule key with the id a finding
    carries and what the rule flags. Nested under it are its default, its
    allowed values — one bullet per spelling, with its meaning — and its
    notes; a rule's options and a table key's own keys follow, each an entry
    of its own.
    """
    lines: list[str] = []
    for key in SECTIONS[section].keys:
        lines.append(f"- **`{key.name}`**")
        if key.rule is not None:
            lines[-1] += f" — `{key.rule}`: {key.description}"
            written = key.enabled if not key.options else key.default
            lines.append(f"  - default: `{toml_literal(written)}`")
            lines.append("  - allowed values")
            lines.append("    - `true` — the rule runs")
            lines.append("    - `false` — the rule does not run")
            if key.options:
                spelled = ", ".join(f"{option.name} = …" for option in key.options)
                lines.append(
                    f"    - `{{ enabled = true | false, {spelled} }}` — the state next to the "
                    "rule's options; an option left out keeps its default"
                )
            if key.format != NO_FIX:
                lines.append(f"  - `mdc format` fixes it: {key.format}")
            lines.extend(f"  - {note}" for note in key.notes)
            if key.options:
                lines.append("  - options")
                for option in key.options:
                    lines.extend(_entry_lines(option, 4))
        elif key.options:
            lines[-1] += f" — {key.description}"
            for option in key.options:
                lines.extend(_entry_lines(option, 2))
        else:
            lines.append(f"  - default: `{toml_literal(key.default)}`")
            lines.append("  - allowed values")
            lines.extend(f"    - `{_shown(value)}` — {value.meaning}" for value in key.allowed)
            if isinstance(key.default, list):
                lines.append(f"    - {_ADD_LINE}")
            lines.extend(f"  - {note}" for note in key.notes)
    return "\n".join(lines) + "\n"


#: The fix cell of a rule nothing fixes, and the value of its ``format``.
NO_FIX = "—"


def render_rules(layer: str) -> str:
    """The rules reference's table of ``layer``.

    For one of md-check's own layers: one row per rule key of its section, in
    the table's order — what the rule flags, how its check stands by default,
    and whether ``mdc format`` fixes it. For the ``markdownlint`` layer: one
    row per rule of the exported part — its id, its description as the library
    words it, and whether ``mdc format`` fixes it (with
    :data:`MARKDOWNLINT_FIX_OFF` marked opt-in under ``would_format``).
    """
    if layer == MARKDOWNLINT_LAYER:
        lines = [
            "| Rule | What it checks | `mdc format` fixes |",
            "| --- | --- | --- |",
        ]
        for rule in MARKDOWNLINT_RULES.values():
            if not rule.fixable:
                fixed = NO_FIX
            elif rule.id in MARKDOWNLINT_FIX_OFF:
                fixed = "off by default — `would_format` opts in"
            else:
                fixed = "yes"
            lines.append(f"| `{MARKDOWNLINT_LAYER}.{rule.id}` | {rule.description} | {fixed} |")
        return "\n".join(lines) + "\n"
    lines = [
        "| Rule | What it flags | Check | Fixed by `mdc format` |",
        "| --- | --- | --- | --- |",
    ]
    for key in SECTIONS[layer].keys:
        if key.rule is not None:
            fixed = NO_FIX if key.format == NO_FIX else f"yes — {key.format}"
            lines.append(f"| `{key.rule}` | {key.description} | {key.check} | {fixed} |")
    return "\n".join(lines) + "\n"


#: The allowed-value line of every key whose value is a list: the extend form.
_ADD_LINE = "`{ add = […] }` — extends the list an earlier writer left; a plain list replaces it"


def _entry_lines(key: Key, indent: int) -> list[str]:
    """The document entry of one nested key — a rule's option or a table
    key's own key — indented under its parent."""
    pad = " " * indent
    return [
        f"{pad}- **`{key.name}`**",
        f"{pad}  - default: `{toml_literal(key.default)}`",
        f"{pad}  - allowed values",
        *(f"{pad}    - `{_shown(value)}` — {value.meaning}" for value in key.allowed),
        *([f"{pad}    - {_ADD_LINE}"] if isinstance(key.default, list) else []),
        *(f"{pad}  - {note}" for note in key.notes),
    ]


def _shown(value: Value) -> str:
    """How a spelling reads in the document: a placeholder as written, a
    literal in its TOML spelling."""
    return value.spelling if value.placeholder else toml_literal(value.spelling)


#: The comment that opens the configuration with every default written out.
DEFAULTS_HEADER = """\
# md-check's configuration with every default written out. Generated by
# `python -m md_check.schema` from the configuration table
# (src/md_check/schema/): do not edit by hand. Loading this file is the same
# as loading no configuration at all; tests/test_defaults.py fails when it
# is not, and when this file is stale.
"""


def render_defaults() -> str:
    """The configuration with every default written out, as TOML text.

    One table per section of the configuration file, each key at the default
    the table states — a key absent from a configuration file means exactly
    this value, and writing it must mean the same. The open section
    (``markdownlint``) also writes every rule of the exported part: on, with
    each option it takes at its default.
    """
    lines = [DEFAULTS_HEADER]
    for path, section in SECTIONS.items():
        lines.append(f"[{path if section.top_level else f'global.{path}'}]")
        lines.extend(f"{key.name} = {toml_literal(written_default(key))}" for key in section.keys)
        if section.open:
            lines.extend(_rule_line(rule) for rule in MARKDOWNLINT_RULES.values())
        lines.append("")
    return "\n".join(lines)


def written_default(key: Key) -> object:
    """A key's default as the defaults file writes it: a rule without options
    as its state alone, everything else as the tree an absent key means."""
    if key.rule is not None and not key.options:
        return key.enabled
    return key.default


def _rule_line(rule: Rule) -> str:
    """One markdownlint rule written out: on, with every option the rule
    reads a default for at that default."""
    options = {option.name: option.default for option in rule.options if option.default is not None}
    if not options:
        return f"{rule.id} = true"
    spelled = ", ".join(f"{name} = {toml_literal(value)}" for name, value in options.items())
    return f"{rule.id} = {{ enabled = true, {spelled} }}"


def toml_literal(value: object) -> str:
    """``value`` as the TOML spelling a config file carries."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(value, list):
        return "[" + ", ".join(toml_literal(item) for item in value) + "]"
    if isinstance(value, dict):
        if not value:
            return "{}"
        return (
            "{ " + ", ".join(f"{_toml_key(k)} = {toml_literal(v)}" for k, v in value.items()) + " }"
        )
    raise TypeError(f"no TOML spelling for {value!r}")


_BARE_KEY_RE = re.compile(r"[A-Za-z0-9_-]+")


def _toml_key(name: object) -> str:
    """A table's key as TOML spells it: bare where TOML allows, quoted else."""
    if isinstance(name, str) and _BARE_KEY_RE.fullmatch(name):
        return name
    return toml_literal(name)


def _key(section: str, key: str) -> Key:
    for entry in SECTIONS[section].keys:
        if entry.name == key:
            return entry
    raise KeyError(f"{section} has no key {key}")


#: The comment that opens a generated key-entry block of a document, with a
#: section's path in place of ``{}``; :data:`KEYS_END` closes it.
KEYS_BEGIN = "<!-- md-check:keys {} -->"
KEYS_END = "<!-- /md-check:keys -->"

_KEYS_BLOCK = re.compile(
    re.escape("<!-- md-check:keys ")
    + r"([\w.]+)"
    + re.escape(" -->")
    + r"\n(.*?)\n"
    + re.escape(KEYS_END),
    re.DOTALL,
)


def render_markdownlint_options() -> str:
    """The document tables of markdownlint's rule set: every rule with its
    aliases and each option it takes — what the option takes, and its
    default as the library's schema states it — then every tag with the
    rules it keys."""
    lines = ["| Rule | Option | Takes | Default |", "| --- | --- | --- | --- |"]
    for rule in MARKDOWNLINT_RULES.values():
        name = f"`{rule.id}`"
        if rule.aliases:
            name += f" ({', '.join(f'`{alias}`' for alias in rule.aliases)})"
        if not rule.options:
            lines.append(f"| {name} | — | — | — |")
        lines.extend(
            f"| {name if option is rule.options[0] else f'`{rule.id}`'} | `{option.name}` | {_takes(option)} | {_default_cell(option)} |"
            for option in rule.options
        )
    tags: dict[str, list[str]] = {}
    for rule in MARKDOWNLINT_RULES.values():
        for tag in rule.tags:
            tags.setdefault(tag, []).append(rule.id)
    lines += ["", "| Tag | Rules it keys |", "| --- | --- |"]
    lines.extend(f"| `{tag}` | {', '.join(ids)} |" for tag, ids in sorted(tags.items()))
    return "\n".join(lines) + "\n"


def _takes(option: Option) -> str:
    """What an option takes, in words: its allowed strings, or its type or
    types with the bounds and the element type it declares."""
    if option.enum:
        return ", ".join(f"`{value}`" for value in option.enum)
    words = []
    for kind in option.types:
        if kind == "array":
            words.append(f"an array of {_plural(option.items)}")
        elif kind == "null":
            words.append("absent")
        else:
            word = with_article(kind)
            if kind == "integer" and option.minimum is not None:
                word += f", at least {option.minimum}"
            if kind == "integer" and option.maximum is not None:
                word += f", at most {option.maximum}"
            words.append(word)
    return ", or ".join(words)


def _plural(kind: str | None) -> str:
    """The plural of an element type's name."""
    return f"{kind}s"


def _default_cell(option: Option) -> str:
    """An option's default as a table cell: its TOML spelling, or a dash
    when the rule reads none."""
    if option.default is None:
        return "—"
    return "`" + toml_literal(option.default).replace("|", "\\|") + "`"


#: The renderers of a document's generated blocks, by the name in the
#: opening marker: each section's key entries, the rules reference's table of
#: each layer, and the table of markdownlint's rule options.
GENERATED_BLOCKS: dict[str, Callable[[], str]] = {
    path: partial(render_keys, path) for path in SECTIONS
}
GENERATED_BLOCKS.update((f"rules.{layer}", partial(render_rules, layer)) for layer in LAYERS)
GENERATED_BLOCKS["markdownlint.options"] = render_markdownlint_options


def render_block(name: str) -> str:
    """A document's generated block ``name``: what its renderer returns,
    between the two marker comments."""
    rendered = GENERATED_BLOCKS[name]()
    return f"{KEYS_BEGIN.format(name)}\n\n{rendered}\n{KEYS_END}"


def sync_keys(text: str) -> str:
    """``text`` with every generated block rewritten from the table. A block
    names itself in the opening marker."""
    return _KEYS_BLOCK.sub(lambda match: render_block(match.group(1)), text)


def _copy(value: object) -> object:
    if isinstance(value, list):
        return [_copy(item) for item in value]
    if isinstance(value, dict):
        return {name: _copy(item) for name, item in value.items()}
    return value
