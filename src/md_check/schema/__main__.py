"""Regenerate the key entries of docs/config.md from the configuration table.

```console
python -m md_check.schema [FILE]
```

Every block between a ``<!-- md-check:keys <section> -->`` marker and its
closing marker is rewritten from :data:`md_check.schema.SECTIONS`; the rest
of the document is left as written. Without ``FILE`` the repository's own
``docs/config.md`` is regenerated.
"""

from __future__ import annotations

from pathlib import Path
import sys

from md_check.schema import sync_keys

DEFAULT_DOCS = Path(__file__).resolve().parents[3] / "docs" / "config.md"


def main(argv: list[str] | None = None) -> int:
    """Rewrite the generated blocks of one document; returns the exit code."""
    args = sys.argv[1:] if argv is None else argv
    docs = Path(args[0]) if args else DEFAULT_DOCS
    text = docs.read_text(encoding="utf-8")
    synced = sync_keys(text)
    if synced == text:
        print(f"{docs}: key entries are current")
        return 0
    docs.write_text(synced, encoding="utf-8", newline="\n")
    print(f"{docs}: key entries regenerated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
