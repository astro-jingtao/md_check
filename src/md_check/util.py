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


def edit_distance(a: str, b: str) -> int:
    """The edits that turn ``a`` into ``b`` — an insertion, a deletion, a
    substitution, or the transposition of two adjacent characters
    (Damerau-Levenshtein, optimal string alignment)."""
    previous2: list[int] | None = None
    previous = list(range(len(b) + 1))
    for i, char_a in enumerate(a, start=1):
        current = [i]
        for j, char_b in enumerate(b, start=1):
            substitution = previous[j - 1] + (char_a != char_b)
            current.append(min(previous[j] + 1, current[j - 1] + 1, substitution))
            if i > 1 and j > 1 and char_a == b[j - 2] and a[i - 2] == char_b:
                current[-1] = min(current[-1], previous2[j - 2] + 1)
        previous2, previous = previous, current
    return previous[-1]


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


def closest(name: str, candidates: Iterable[str]) -> list[str]:
    """The candidates nearest to ``name``, sorted: by :func:`edit_distance`
    between case-folded spellings — a case variant of a candidate is the
    nearest there is — and only within a length-relative bound (one edit, or
    a fifth of the name's length). Empty when none is near enough to be meant."""
    folded = name.casefold()
    bound = max(1, len(folded) // 5)
    near = sorted(
        (edit_distance(folded, candidate.casefold()), candidate) for candidate in set(candidates)
    )
    near = [pair for pair in near if pair[0] <= bound]
    if not near:
        return []
    return [candidate for distance, candidate in near if distance == near[0][0]]


def did_you_mean(name: str, candidates: Iterable[str]) -> str:
    """The hint for a name that matches none of ``candidates``: the nearest
    of them (:func:`closest`), or no text when none is near enough."""
    near = closest(name, candidates)
    return f" — did you mean {spelled(near)}?" if near else ""


def unknown_names(what: str, unknown: list[str], allowed: Iterable[str]) -> str:
    """The message for names a table or list does not list: the unknown
    ``what``, the names allowed, and for each unknown name the nearest
    allowed one when one is near enough to be meant."""
    names = sorted(allowed)
    text = f"unknown {what} {unknown} (allowed: {', '.join(names)})"
    hints = [(name, did_you_mean(name, names)) for name in unknown]
    hints = [(name, hint) for name, hint in hints if hint]
    if not hints:
        return text
    if len(unknown) == 1:
        return text + hints[0][1]
    return text + "".join(f" — {name!r}:{hint.removeprefix(' —')}" for name, hint in hints)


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
