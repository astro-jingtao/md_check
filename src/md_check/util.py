"""Small shared utilities."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
import tempfile


@contextmanager
def scratch_dir() -> Iterator[Path]:
    """A per-run scratch directory under ``<temp>/md-check/``, removed after.

    Tool shims write their JSON hand-off files here; the parent directory
    keeps them off the temp root.
    """
    root = Path(tempfile.gettempdir()) / "md-check"
    root.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix="run-", dir=root))
    try:
        yield path
    finally:
        for child in sorted(path.rglob("*"), reverse=True):
            if child.is_file():
                child.unlink(missing_ok=True)
        path.rmdir()
