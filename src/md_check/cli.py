"""Command-line entry: argument parsing, configuration assembly, orchestration.

This is the only layer that reads environment variables and config files;
everything below receives explicit values. Exit codes: 0 no errors
(warnings allowed), 1 error findings, 2 usage/config/environment failure.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
import os
from pathlib import Path
import sys

from md_check import __version__, schema
from md_check.config import (
    OWN_RULE_AREAS,
    Config,
    ConfigError,
    apply_lint_handling,
    discover_and_load,
    effective_content,
    effective_lint,
    effective_reference,
    effective_render,
    merged_global,
    overlay,
    verify_rule_patterns,
    warn_own_options_while_off,
)
from md_check.document.directives import apply as apply_directives
from md_check.document.model import Document, discover
from md_check.finding import LAYER_NAMES, Finding, Severity, selection_admits_layer
from md_check.format import run_format
from md_check.providers import base, content, reference, render, url_check
from md_check.providers.external import katex, markdownlint, mermaid
from md_check.report import emit, render_json, render_text
from md_check.runtime.npmpkg import (
    RuntimeUnavailableError,
    ToolFailureError,
    clean,
    ensure,
    ensure_all,
    is_ready,
    load_metadata,
    update,
)
from md_check.runtime.paths import cache_dir
from md_check.util import unknown_names

LAYERS = LAYER_NAMES


def build_parser(prog: str = "mdc") -> argparse.ArgumentParser:
    """Assemble the mdc check-flow argument parser (no subparsers).

    The subcommands are dispatched before argparse: a ``nargs="*"``
    positional plus an argparse subparser makes the first path look like a
    subcommand choice, so `mdc check docs/` and bare `mdc docs/` share this
    parser (``prog`` distinguishes them in usage and error lines).
    """
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Markdown QA: render, reference, markdownlint, content.",
    )
    parser.add_argument("--version", action="version", version=f"mdc {__version__}")
    parser.add_argument(
        "paths",
        nargs="*",
        type=Path,
        help="files or directories to check (default: current directory)",
    )
    parser.add_argument(
        "--layers",
        metavar="LIST",
        help=f"comma-separated layer subset: {','.join(LAYERS)}",
    )
    for layer in LAYERS:
        parser.add_argument(
            f"--no-{layer}",
            action="store_true",
            help=f"skip the {layer} layer",
        )
    parser.add_argument("--json", action="store_true", help="JSON report on stdout")
    parser.add_argument("--config", type=Path, help="path to .md-check.toml")
    parser.add_argument("--no-color", action="store_true", help="disable ANSI colors")
    parser.add_argument(
        "--no-runtime-download",
        action="store_true",
        help="never install npm packages; fail if missing (offline/CI)",
    )
    return parser


def _build_runtime_parser() -> argparse.ArgumentParser:
    """Assemble the `mdc runtime` parser."""
    parser = argparse.ArgumentParser(prog="mdc runtime", description="Manage the npm tool cache.")
    parser.add_argument("action", choices=["status", "ensure", "clean", "update"])
    parser.add_argument("--config", type=Path, help="path to .md-check.toml")
    return parser


def _build_format_parser() -> argparse.ArgumentParser:
    """Assemble the `mdc format` parser."""
    parser = argparse.ArgumentParser(
        prog="mdc format",
        description="Format Markdown files in place.",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        type=Path,
        help="files or directories to format (default: current directory)",
    )
    preview = parser.add_mutually_exclusive_group()
    preview.add_argument(
        "--check",
        action="store_true",
        help="report files format would change; exit 1 if any; write nothing",
    )
    preview.add_argument(
        "--diff",
        action="store_true",
        help="print unified diffs instead of writing; exit 1 if any",
    )
    parser.add_argument("--json", action="store_true", help="JSON report on stdout")
    parser.add_argument("--config", type=Path, help="path to .md-check.toml")
    parser.add_argument(
        "--no-runtime-download",
        action="store_true",
        help="never install npm packages; fail if missing (offline/CI)",
    )
    return parser


def _dispatch_subcommand(args_list: list[str], notify: Callable[[str], None]) -> int | None:
    """Run the subcommand named by the first argument, if any.

    ``check``, ``format``, and ``runtime`` are the subcommands; anything
    else (a path, a flag) falls through to the implicit check flow, so
    ``mdc docs/`` still checks and a file literally named ``check`` is
    reachable as ``./check`` or by its absolute path.
    """
    if args_list and args_list[0] == "check":
        args = build_parser("mdc check").parse_args(args_list[1:])
        return _check_command(args, notify)
    if args_list and args_list[0] == "runtime":
        args = _build_runtime_parser().parse_args(args_list[1:])
        return _runtime_command(args, notify)
    if args_list and args_list[0] == "format":
        args = _build_format_parser().parse_args(args_list[1:])
        return _format_command(args, notify)
    return None


def main(argv: list[str] | None = None) -> int:
    """Run mdc; returns the process exit code."""
    args_list = list(sys.argv[1:] if argv is None else argv)
    notify = _notify
    try:
        handled = _dispatch_subcommand(args_list, notify)
        if handled is not None:
            return handled
        args = build_parser().parse_args(args_list)
        return _check_command(args, notify)
    except ConfigError as err:
        print(f"mdc: config error: {err}", file=sys.stderr)
        return 2
    except FileNotFoundError as err:
        print(f"mdc: {err}", file=sys.stderr)
        return 2
    except RuntimeUnavailableError as err:
        print(f"mdc: environment error: {err}", file=sys.stderr)
        return 2
    except ToolFailureError as err:
        print(f"mdc: tool failure: {err}", file=sys.stderr)
        return 2


def _check_command(args: argparse.Namespace, notify: Callable[[str], None]) -> int:
    """The default check flow: config, runtime, providers, report."""
    config = discover_and_load(args.config)
    if args.no_runtime_download:
        config.runtime.auto_download = False
    layers = _enabled_layers(args)
    root = cache_dir(os.environ.get("MD_CHECK_CACHE"))

    runtimes = _ensure_runtimes(config, layers, root, notify)

    paths = args.paths or [Path(".")]
    documents = [
        Document(
            path,
            math=effective_render(config, str(path)).dollar_math,
            read_encodings=effective_content(config, str(path)).read_encodings,
            bare_urls=effective_reference(config, str(path)).bare_urls,
        )
        for path in discover(paths, config.files.exclude)
    ]
    # The rule handling of every file is composed up front: a selection no
    # single table wrote — `all` next to other patterns, the one table
    # selecting all and another adding to it — is a configuration error
    # wherever the file that matches both is found.
    for doc in documents:
        effective_lint(config, str(doc.path))
    # Under --json the runtime messages also ride the report, verbatim: a
    # caller reading only stdout still learns which file's findings may be
    # unreliable. Install announcements stay off this channel — they are
    # progress, not findings about the documents.
    messages: list[str] = []

    def report_and_notify(message: str) -> None:
        messages.append(message)
        notify(message)

    channel = report_and_notify if args.json else notify
    for warning in config.warnings:
        channel(warning)
    warn_own_options_while_off(
        config,
        (str(doc.path) for doc in documents),
        channel,
        areas=tuple(area for area in OWN_RULE_AREAS if area in layers),
    )
    for doc in documents:
        if (problem := doc.decode_problem()) is not None:
            channel(f"warning: {doc.path} — {problem}; findings on it may be unreliable")

    context = base.CheckContext(
        config=config,
        documents=documents,
        notify=channel,
        cache_root=root,
        runtimes=runtimes,
    )
    # The rule patterns were judged against the built-in rules when the file
    # was read; a name left standing for the custom rules is judged again
    # now that they are loaded — before any rule runs.
    verify_rule_patterns(config, markdownlint.custom_rule_names(context))
    findings: list[Finding] = []
    for provider in _providers(layers):
        findings.extend(provider.check_documents(documents, context))

    loaded = markdownlint.custom_rule_names(context)
    findings = apply_directives(findings, documents, loaded=loaded)
    findings = apply_lint_handling(findings, config, loaded=loaded)
    color = not args.no_color and sys.stdout.isatty()
    if args.json:
        emit(render_json(findings, messages))
    else:
        emit(render_text(findings, color))
    if any(f.severity == Severity.ERROR for f in findings):
        return 1
    return 0


def _enabled_layers(args: argparse.Namespace) -> set[str]:
    """Resolve the enabled layer set from --layers and --no-<layer>."""
    if args.layers:
        wanted = {name.strip() for name in args.layers.split(",")}
        unknown = wanted - set(LAYERS)
        if unknown:
            raise ConfigError(f"--layers: {unknown_names('layers', sorted(unknown), LAYERS)}")
        return wanted
    enabled = set(LAYERS)
    for layer in LAYERS:
        if getattr(args, f"no_{layer}"):
            enabled.discard(layer)
    return enabled


def _markdownlint_wanted(config: Config, layers: set[str]) -> bool:
    """True when markdownlint can report for any file.

    A per-file section can re-select markdownlint's layer for its files, so
    each counts too, on its own — conservative by construction, without
    knowing the file list. When no selection can admit a markdownlint rule,
    the library would lint only for every finding to be filtered away, so it
    is not started at all.
    """
    if "markdownlint" not in layers:
        return False
    trees = [merged_global(config, "lint")]
    trees.extend(
        overlay(trees[0], entry.lint)
        for entry in config.per_file.values()
        if entry.lint is not None
    )
    return any(
        selection_admits_layer(tree["select"], tree["ignore"], "markdownlint") for tree in trees
    )


def _ensure_runtimes(
    config: Config, layers: set[str], root: Path, notify: Callable[[str], None]
) -> dict[str, Path]:
    """Ensure the npm packages the enabled rules need, before any work.

    A tool that cannot be made available stops the run here — exit 2 via
    RuntimeUnavailableError — rather than degrading to a built-in check.
    A per-file section can turn a rule on for its files alone, so a tool is
    wanted when the global settings or any per-file section asks for it.
    The markdownlint package is wanted when ``customRules`` names modules
    too, whatever the layers: the modules are loaded to judge every rule
    pattern of the configuration, and loading them is the library's.
    """
    wanted: list[str] = []
    if _markdownlint_wanted(config, layers) or config.markdownlint.custom_rules:
        wanted.append("markdownlint")
    if "render" in layers:
        if _rule_on_somewhere(config, "render", "math_invalid"):
            wanted.append("katex")
        if _rule_on_somewhere(config, "render", "mermaid_invalid"):
            wanted.append("mermaid")
    runtimes: dict[str, Path] = {}
    for tool_id in wanted:
        runtimes[tool_id] = ensure(tool_id, root, config.runtime, notify)
    return runtimes


def _rule_on_somewhere(config: Config, area: str, key: str) -> bool:
    """Whether the own rule configured by ``key`` under ``[global.<area>]``
    is on for any file: on by default, off when the global table turns it
    off and no ``[per-file]`` table turns it back on."""
    default = schema.defaults(area)[key]["enabled"]

    def written(tree: dict | None) -> bool | None:
        if tree is None or key not in tree:
            return None
        setting = tree[key]
        return setting if isinstance(setting, bool) else setting.get("enabled")

    overall = written(getattr(config, area))
    if overall is None:
        overall = default
    return overall or any(
        state is True
        for state in (written(getattr(entry, area)) for entry in config.per_file.values())
    )


def _providers(layers: set[str]) -> list[base.Provider]:
    """Assemble the provider list for the enabled layers.

    Providers backed by an external tool apply their per-file settings
    themselves (a document whose matching section turns their rule off is
    skipped inside the provider); the runtime dict only carries the tools
    that were ensured.
    """
    ordered: list[base.Provider] = []
    if "render" in layers:
        ordered.append(render)
        ordered.append(katex)
        ordered.append(mermaid)
    if "reference" in layers:
        ordered.append(reference)
        ordered.append(url_check)
    if "markdownlint" in layers:
        ordered.append(markdownlint)
    if "content" in layers:
        ordered.append(content)
    return ordered


def _format_command(args: argparse.Namespace, notify: Callable[[str], None]) -> int:
    """The format flow: own formatters, then the markdownlint fixer."""
    config = discover_and_load(args.config)
    if args.no_runtime_download:
        config.runtime.auto_download = False
    root = cache_dir(os.environ.get("MD_CHECK_CACHE"))
    runtimes: dict[str, Path] = {}
    fixer_armed = not markdownlint.markdownlint_fix_vetoed(config.format) and _markdownlint_wanted(
        config, {"markdownlint"}
    )
    if fixer_armed or config.markdownlint.custom_rules:
        runtimes["markdownlint"] = ensure("markdownlint", root, config.runtime, notify)
    return run_format(
        args.paths or [Path(".")],
        config,
        check=args.check,
        diff=args.diff,
        json=args.json,
        cache_root=root,
        runtimes=runtimes,
        notify=notify,
    )


def _runtime_command(args: argparse.Namespace, notify: Callable[[str], None]) -> int:
    """Handle the runtime subcommand."""
    config = discover_and_load(args.config)
    root = cache_dir(os.environ.get("MD_CHECK_CACHE"))
    if args.action == "status":
        metadata = load_metadata(root)
        print(f"cache: {root}")
        for tool_id in ("markdownlint", "katex", "mermaid"):
            entry = metadata.get(tool_id)
            state = "ready" if is_ready(root, tool_id) else "missing"
            detail = ""
            if isinstance(entry, dict):
                detail = f" ({', '.join(entry.get('packages', []))}, installed {entry.get('installed', '?')})"
            print(f"  {tool_id}: {state}{detail}")
        return 0
    if args.action == "ensure":
        ensure_all(root, config.runtime, notify)
        print(f"cache: {root}")
        for tool_id in ("markdownlint", "katex", "mermaid"):
            print(f"  {tool_id}: {'ready' if is_ready(root, tool_id) else 'missing'}")
        return 0
    if args.action == "clean":
        clean(root)
        print(f"cleaned: {root / 'packages'}")
        return 0
    update(root, config.runtime, notify)
    print(f"cache: {root}")
    return 0


def _notify(message: str) -> None:
    """Print a runtime message to stderr (findings go to stdout)."""
    print(message, file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
