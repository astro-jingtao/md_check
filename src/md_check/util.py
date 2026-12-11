"""Small shared utilities."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
import re
import tempfile

_NUMBERED_NAME_RE = re.compile(r"^([A-Z]+\D*?)(\d+)$")


def joined(names: Iterable[str]) -> str:
    """Names as one list in words: ``MD009``, ``MD009 and MD047``, or
    ``MD009, MD047, and MD013``."""
    names = list(names)
    if len(names) < 2:
        return "".join(names)
    separator = " and " if len(names) == 2 else ", and "
    return ", ".join(names[:-1]) + separator + names[-1]


def with_article(kind: str) -> str:
    """A type name with its article: ``an integer``, ``a string``."""
    return f"an {kind}" if kind[0] in "aeiou" else f"a {kind}"


def one_edit_apart(a: str, b: str) -> bool:
    """True when one insertion, deletion, or substitution turns ``a`` into ``b``."""
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b, strict=True)) == 1
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    return any(long_[:i] + long_[i + 1 :] == short for i in range(len(long_)))


def spelled(names: list[str]) -> str:
    """Candidate names in words; numbered names in a row run together.

    ``MD01`` is one digit short of ten rules, and ``MD010 to MD019`` says so
    better than the ten names.
    """
    groups: list[str] = []
    index = 0
    while index < len(names):
        last = index
        match = _NUMBERED_NAME_RE.match(names[index])
        if match:
            stem, digits = match.groups()
            number = int(digits)
            while (
                last + 1 < len(names) and names[last + 1] == f"{stem}{number + 1:0{len(digits)}d}"
            ):
                last += 1
                number += 1
        groups.append(names[index] if last == index else f"{names[index]} to {names[last]}")
        index = last + 1
    return ", ".join(groups[:-1]) + " or " + groups[-1] if len(groups) > 1 else groups[0]


def did_you_mean(name: str, candidates: Iterable[str]) -> str:
    """The hint for a name that matches none of ``candidates``: the ones one
    edit away (insertion, deletion, or substitution, case left aside), or no
    text when none is."""
    upper = name.upper()
    close = sorted({c for c in candidates if one_edit_apart(upper, c.upper())})
    if not close:
        return ""
    return f" — did you mean {spelled(close)}?"


@contextmanager
def scratch_dir() -> Iterator[Path]:
    """A per-run scratch directory under ``<temp>/mdc/``, removed after.

    Tool shims write their JSON hand-off files here. The root is named for
    the command, not the package: a cleanup of the project's own temp
    directory (``md-check``) then cannot remove the hand-off files of a
    running ``mdc``.
    """
    root = Path(tempfile.gettempdir()) / "mdc"
    root.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix="run-", dir=root))
    try:
        yield path
    finally:
        for child in sorted(path.rglob("*"), reverse=True):
            if child.is_file():
                child.unlink(missing_ok=True)
        path.rmdir()
