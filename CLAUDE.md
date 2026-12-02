# CLAUDE.md

@README.md

## Terminology

- Never call markdownlint "the engine" (or 引擎) in any output — conversation, docs, commit messages, code comments. Name it explicitly. This project has several external engines (markdownlint, KaTeX, Mermaid) and md-check's own rule implementation is itself engine-like, so "engine" is a generic role word here, never a name. Its two standing uses are the `math_engine`/`mermaid_engine` config keys and the generic plural "external engines" for the npm-tool runtime.

## Verification

- Tests: `python -m pytest tests -q` — the whole suite, the real engines (KaTeX, Mermaid, markdownlint) included; a first run installs the npm packages into `.md-check-itest-cache` (git-ignored, needs network once). `--ignore=tests/test_integration.py` is the node-free fast loop.
- Lint gates: `python -m ruff check .` and `python -m ruff format --check .`.
- Dogfood: `mdc check .` and `mdc format --check .` over this repository must be clean.
