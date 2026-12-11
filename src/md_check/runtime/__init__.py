"""Runtime facade: ensure the npm packages of the external tools."""

from md_check.runtime.npmpkg import (
    TOOLS,
    RuntimeUnavailableError,
    ToolFailureError,
    clean,
    ensure,
    ensure_all,
    is_ready,
    load_metadata,
    package_dir,
    run_node,
    save_metadata,
    update,
)
from md_check.runtime.paths import cache_dir

__all__ = [
    "TOOLS",
    "RuntimeUnavailableError",
    "ToolFailureError",
    "cache_dir",
    "clean",
    "ensure",
    "ensure_all",
    "is_ready",
    "load_metadata",
    "package_dir",
    "run_node",
    "save_metadata",
    "update",
]
