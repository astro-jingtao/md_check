"""What git's configuration says about a file's line endings.

``[global.content] line_ending_mismatch.expected = "git"`` takes the
project's line-ending convention from the repository a file sits in,
decided the way git itself
decides what to write on checkout (:func:`working_tree_line_endings`): the
file's ``eol`` attribute; else, for a file git treats as text, ``core.eol``;
else ``core.autocrlf``. Where none of these decides — nothing configured,
``core.autocrlf`` off or ``input`` without attributes, a file marked
``-text``, or a file outside any repository — git converts nothing and the
rule is off for that file: no line ending is checked, a mixed one included,
and ``mdc format`` writes none. A git that cannot be asked (not installed,
or failing) stops the run: the convention was asked for and cannot be read.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import os
from pathlib import Path
import subprocess

from md_check.runtime.npmpkg import RuntimeUnavailableError, ToolFailureError

#: Timeout for one git invocation (seconds).
TIMEOUT_S = 30

#: The attributes of a path that decide its line endings, as
#: ``git check-attr`` reports them: ``text`` is ``set``, ``unset``,
#: ``auto``, or ``unspecified``; ``eol`` is ``lf``, ``crlf``, or
#: ``unspecified``.
_ATTRIBUTES = ("text", "eol")


@dataclass(frozen=True)
class GitLineEnding:
    """The line ending git gives one file in the working tree, and the
    setting that decided it — ``eol attribute``, ``text attribute,
    core.eol=native``, or ``core.autocrlf=true``."""

    style: str
    source: str


def working_tree_line_endings(paths: Sequence[Path]) -> dict[Path, GitLineEnding]:
    """For each path, the line ending its repository's git configuration
    gives it in the working tree.

    A path outside any repository, or one git converts nothing for, is
    absent from the result. One ``rev-parse`` per distinct directory, one
    ``config --get`` per setting and repository, and one ``check-attr`` per
    repository are run.

    Raises
    ------
    RuntimeUnavailableError
        git is not installed or cannot be run.
    ToolFailureError
        A git invocation failed for another reason.
    """
    wanted: dict[Path, list[tuple[Path, str]]] = {}
    roots: dict[Path, Path | None] = {}
    for path in paths:
        directory = path.parent
        if directory not in roots:
            roots[directory] = _repository_root(directory)
        root = roots[directory]
        if root is not None:
            relative = path.resolve().relative_to(root).as_posix()
            wanted.setdefault(root, []).append((path, relative))
    result: dict[Path, GitLineEnding] = {}
    for root, entries in wanted.items():
        autocrlf = _config_value(root, "core.autocrlf")
        core_eol = _config_value(root, "core.eol")
        attributes = _attributes(root, [relative for _, relative in entries])
        for path, relative in entries:
            resolved = _resolve(attributes[relative], autocrlf, core_eol)
            if resolved is not None:
                result[path] = resolved
    return result


def _resolve(
    attributes: dict[str, str], autocrlf: str | None, core_eol: str | None
) -> GitLineEnding | None:
    """The line ending git writes for one path, from its ``text``/``eol``
    attributes and the repository's ``core.autocrlf``/``core.eol`` — git's
    own order: ``eol`` decides, then a text file takes ``core.eol``, then
    ``core.autocrlf = true`` means CRLF; anything else converts nothing."""
    text, eol = attributes["text"], attributes["eol"]
    if text == "unset":
        return None
    if eol == "lf":
        return GitLineEnding("lf", "eol attribute")
    if eol == "crlf":
        return GitLineEnding("crlf", "eol attribute")
    if text in {"set", "auto"}:
        return GitLineEnding(
            _eol_style(core_eol), f"text attribute, core.eol={core_eol or 'native'}"
        )
    if autocrlf == "true":
        return GitLineEnding("crlf", "core.autocrlf=true")
    return None


def _eol_style(core_eol: str | None) -> str:
    """The style a ``core.eol`` setting spells; unset or ``native`` is the
    platform's own."""
    if core_eol in {"lf", "crlf"}:
        return core_eol
    return "crlf" if os.linesep == "\r\n" else "lf"


def _repository_root(directory: Path) -> Path | None:
    """The working-tree root of the repository ``directory`` sits in, or
    None when it sits in none."""
    code, out, err = _git(directory, "rev-parse", "--show-toplevel")
    if code == 0:
        return Path(out.strip()).resolve()
    if code == 128 and "not a git repository" in err:
        return None
    raise _failure("rev-parse --show-toplevel", directory, code, err)


def _config_value(root: Path, key: str) -> str | None:
    """One ``git config --get`` value (every scope git itself reads), None
    when the key is not set."""
    code, out, err = _git(root, "config", "--get", key)
    if code == 0:
        return out.strip()
    if code == 1:
        return None
    raise _failure(f"config --get {key}", root, code, err)


def _attributes(root: Path, relatives: list[str]) -> dict[str, dict[str, str]]:
    """The ``text`` and ``eol`` attributes of each repository-relative path."""
    code, out, err = _git(
        root, "check-attr", "--stdin", "-z", *_ATTRIBUTES, stdin="\0".join(relatives) + "\0"
    )
    if code != 0:
        raise _failure("check-attr", root, code, err)
    tokens = out.split("\0")
    result: dict[str, dict[str, str]] = {}
    for index in range(0, len(tokens) - 1, 3):
        path, attribute, value = tokens[index : index + 3]
        result.setdefault(path, {})[attribute] = value
    return result


def _git(directory: Path, *args: str, stdin: str | None = None) -> tuple[int, str, str]:
    """Run git in ``directory``; returns (exit code, stdout, stderr)."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(directory), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            input=stdin,
            timeout=TIMEOUT_S,
            check=False,
        )
    except FileNotFoundError as err:
        raise _unavailable(err) from err
    except subprocess.TimeoutExpired as err:
        raise _unavailable(err) from err
    return proc.returncode, proc.stdout, proc.stderr


def _unavailable(err: Exception) -> RuntimeUnavailableError:
    return RuntimeUnavailableError(
        "git",
        'line_ending_mismatch.expected = "git" reads the repository\'s git '
        f"configuration, but git cannot be run: {err}",
        "install git, or declare the line ending directly "
        '(line_ending_mismatch.expected = "lf" or "crlf")',
    )


def _failure(what: str, directory: Path, code: int, err: str) -> ToolFailureError:
    return ToolFailureError(f"git {what} failed in {directory} (exit {code}): {err.strip()}")
