"""npm package runtime: install pinned tool packages into the user cache.

Node itself is not managed here — it arrives with the ``nodejs-wheel``
wheel. This module owns the npm layer only: ``npm install --prefix`` into
a per-tool cache directory with a generated ``.npmrc`` (registry mirror,
proxy), a metadata file pinning what is installed, and loud failures. There
is no degraded local mode: a tool that cannot be installed or run stops the
run with exit code 2.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
import json
from pathlib import Path
import shutil
import stat
import subprocess
from typing import Any

import nodejs_wheel

from md_check.config import RuntimeConfig

#: npm install timeout for one tool (seconds).
INSTALL_TIMEOUT_S = 300


class RuntimeUnavailableError(Exception):
    """An external tool's package is missing and cannot be installed.

    The message carries everything needed to fix the situation: what is
    missing, where the cache is, and how to install it.
    """

    def __init__(self, tool_id: str, detail: str, guidance: str) -> None:
        """Assemble the error from its situation and remedy.

        Parameters
        ----------
        tool_id : str
            Tool whose packages are missing (markdownlint, katex, mermaid).
        detail : str
            What exactly is missing and where the cache lives.
        guidance : str
            The command or config change that fixes it.
        """
        self.tool_id = tool_id
        self.detail = detail
        self.guidance = guidance
        super().__init__(f"{detail}\n{guidance}")


class ToolFailureError(Exception):
    """A tool process failed (crash, timeout, non-zero exit without findings)."""


@dataclass(frozen=True)
class ToolSpec:
    """One externally-managed tool: npm specs and its cache directory name."""

    tool_id: str
    packages: tuple[str, ...]
    dir_name: str


TOOLS: dict[str, ToolSpec] = {
    "markdownlint": ToolSpec(
        tool_id="markdownlint",
        # markdownlint is driven as a library by the package shim; the one
        # companion is the JSONC parser its config.extends targets are read
        # with. Custom rules must declare a parser ("micromark") — the
        # library ships no parser of its own, and markdown-it-era rules
        # (parser undefined) are deliberately not supported.
        packages=(
            "markdownlint@0.42.0",
            "jsonc-parser@3.3.1",
        ),
        dir_name="markdownlint",
    ),
    "katex": ToolSpec(
        tool_id="katex",
        packages=("katex@0.19.1",),
        dir_name="katex",
    ),
    "mermaid": ToolSpec(
        tool_id="mermaid",
        packages=(
            "mermaid@12.2.0",
            "isomorphic-mermaid@0.1.1",
        ),
        dir_name="mermaid",
    ),
}


def metadata_path(cache_root: Path) -> Path:
    """Path of the runtime metadata file."""
    return cache_root / "metadata.json"


def load_metadata(cache_root: Path) -> dict:
    """Read metadata.json, tolerating absence and corruption (reinstall)."""
    path = metadata_path(cache_root)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_metadata(cache_root: Path, metadata: dict) -> None:
    """Write metadata.json, creating the cache root when needed."""
    cache_root.mkdir(parents=True, exist_ok=True)
    path = metadata_path(cache_root)
    path.write_text(json.dumps(metadata, indent=2, sort_keys=True), encoding="utf-8")


def package_dir(cache_root: Path, tool_id: str) -> Path:
    """Install directory of one tool inside the cache."""
    return cache_root / "packages" / TOOLS[tool_id].dir_name


def is_ready(cache_root: Path, tool_id: str) -> bool:
    """True when the tool's package dir exists with the pinned versions."""
    spec = TOOLS[tool_id]
    entry = load_metadata(cache_root).get(tool_id)
    if not isinstance(entry, dict):
        return False
    if tuple(entry.get("packages", ())) != spec.packages:
        return False
    return (package_dir(cache_root, tool_id) / "node_modules").is_dir()


def ensure(
    tool_id: str,
    cache_root: Path,
    runtime_cfg: RuntimeConfig,
    notify: Callable[[str], None],
) -> Path:
    """Make one tool's npm packages available; return the install directory.

    Raises
    ------
    RuntimeUnavailableError
        The tool is missing and auto-download is disabled.
    ToolFailureError
        The npm install ran and failed.
    """
    if is_ready(cache_root, tool_id):
        return package_dir(cache_root, tool_id)
    spec = TOOLS[tool_id]
    if not runtime_cfg.auto_download:
        raise RuntimeUnavailableError(
            tool_id,
            f"{tool_id} packages are not installed in {cache_root} and "
            "automatic download is disabled",
            "fix: run 'mdc runtime ensure', or enable [runtime] auto_download = true",
        )
    notify(
        f"mdc: installing {', '.join(spec.packages)} into "
        f"{package_dir(cache_root, tool_id)}"
        + (f" (registry: {runtime_cfg.npm_registry})" if runtime_cfg.npm_registry else "")
    )
    _install(spec, cache_root, runtime_cfg)
    metadata = load_metadata(cache_root)
    metadata[tool_id] = {
        "packages": list(spec.packages),
        "installed": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    save_metadata(cache_root, metadata)
    return package_dir(cache_root, tool_id)


def update(
    cache_root: Path, runtime_cfg: RuntimeConfig, notify: Callable[[str], None]
) -> list[str]:
    """Reinstall every tool package; returns the tool ids handled."""
    handled: list[str] = []
    for tool_id in sorted(TOOLS):
        _force_reinstall(tool_id, cache_root, runtime_cfg, notify)
        handled.append(tool_id)
    return handled


def ensure_all(
    cache_root: Path, runtime_cfg: RuntimeConfig, notify: Callable[[str], None]
) -> list[str]:
    """Ensure every tool; returns the tool ids handled."""
    handled: list[str] = []
    for tool_id in sorted(TOOLS):
        ensure(tool_id, cache_root, runtime_cfg, notify)
        handled.append(tool_id)
    return handled


def clean(cache_root: Path) -> None:
    """Remove the packages directory and metadata from the cache."""
    shutil.rmtree(cache_root / "packages", ignore_errors=True)
    metadata_path(cache_root).unlink(missing_ok=True)


def run_node(args: list[str], timeout_s: int) -> str:
    """Run node with arguments, returning UTF-8 stdout.

    Raises
    ------
    ToolFailureError
        The process failed, timed out, or wrote nothing usable.
    """
    try:
        proc = nodejs_wheel.node(
            args,
            return_completed_process=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired as err:
        msg = f"node {args[0] if args else ''} timed out after {timeout_s}s"
        raise ToolFailureError(msg) from err
    if proc.returncode != 0:
        stderr = (proc.stderr or "").strip().splitlines()
        # The first lines carry the reason — a shim's own message, or the
        # `Error …` line of an uncaught exception; its last lines are the
        # code frame's closing brace and the Node version.
        head = stderr[:3] if stderr else ["(no stderr)"]
        msg = f"node {' '.join(args[:1])} failed with exit {proc.returncode}: " + " | ".join(head)
        raise ToolFailureError(msg)
    return proc.stdout or ""


def _install(spec: ToolSpec, cache_root: Path, runtime_cfg: RuntimeConfig) -> None:
    """npm install the spec into its cache directory."""
    pkg_dir = package_dir(cache_root, spec.tool_id)
    _rmtree_readonly(pkg_dir)
    pkg_dir.mkdir(parents=True, exist_ok=True)
    npmrc = _write_npmrc(pkg_dir, runtime_cfg)
    args = [
        "install",
        f"--prefix={pkg_dir}",
        "--no-audit",
        "--no-fund",
        f"--userconfig={npmrc}",
        *spec.packages,
    ]
    try:
        proc = nodejs_wheel.npm(
            args,
            return_completed_process=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=INSTALL_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as err:
        msg = f"npm install for {spec.tool_id} timed out after {INSTALL_TIMEOUT_S}s"
        raise ToolFailureError(msg) from err
    if proc.returncode != 0:
        stderr = (proc.stderr or "").strip().splitlines()
        tail = stderr[-5:] if stderr else ["(no stderr)"]
        raise ToolFailureError(
            f"npm install for {spec.tool_id} failed (exit {proc.returncode}): " + " | ".join(tail)
        )


def _write_npmrc(pkg_dir: Path, runtime_cfg: RuntimeConfig) -> Path:
    """Write the generated .npmrc (registry mirror, proxy) for one install."""
    lines = []
    if runtime_cfg.npm_registry:
        lines.append(f"registry={runtime_cfg.npm_registry}")
    if runtime_cfg.proxy:
        lines.append(f"proxy={runtime_cfg.proxy}")
        lines.append(f"https-proxy={runtime_cfg.proxy}")
    npmrc = pkg_dir / ".npmrc"
    npmrc.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return npmrc


def _force_reinstall(
    tool_id: str,
    cache_root: Path,
    runtime_cfg: RuntimeConfig,
    notify: Callable[[str], None],
) -> None:
    """Reinstall one tool regardless of current state."""
    if not runtime_cfg.auto_download:
        raise RuntimeUnavailableError(
            tool_id,
            f"cannot update {tool_id}: automatic download is disabled",
            "fix: run with [runtime] auto_download = true",
        )
    spec = TOOLS[tool_id]
    notify(f"mdc: reinstalling {', '.join(spec.packages)}")
    _install(spec, cache_root, runtime_cfg)
    metadata = load_metadata(cache_root)
    metadata[tool_id] = {
        "packages": list(spec.packages),
        "installed": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    save_metadata(cache_root, metadata)


def _rmtree_readonly(path: Path) -> None:
    """Remove a tree, clearing Windows read-only flags that block deletion."""
    if not path.exists():
        return

    def _clear_readonly(func: Callable[..., object], target: Any, _exc_info: Any) -> None:
        Path(target).chmod(stat.S_IWRITE)
        func(target)

    try:
        shutil.rmtree(path)
    except PermissionError:
        shutil.rmtree(path, onexc=_clear_readonly)
