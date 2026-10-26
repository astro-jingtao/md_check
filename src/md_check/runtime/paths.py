"""Cache directory resolution for the npm-package runtime."""

from __future__ import annotations

from pathlib import Path

import platformdirs


def cache_dir(override: str | None = None) -> Path:
    """Return the md-check cache directory.

    Parameters
    ----------
    override : str or None, optional
        Explicit cache path from the entry layer (env/CLI); wins over the
        platform default.
    """
    if override:
        return Path(override)
    return Path(platformdirs.user_cache_dir("md-check"))
