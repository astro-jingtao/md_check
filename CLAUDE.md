# CLAUDE.md

@README.md

## Terminology

- Never call markdownlint-cli2 "the engine" (or 引擎) in any output — conversation, docs, commit messages, code comments. Name it explicitly. This project has several external engines (markdownlint-cli2, KaTeX, Mermaid) and md-check's own rule implementation is itself engine-like, so "engine" is a generic role word here, never a name. Its two standing uses are the `math_engine`/`mermaid_engine` config keys and the generic plural "external engines" for the npm-tool runtime.

## Verification

- Unit tests: `python -m pytest tests -q --ignore=tests/test_integration.py` (fast, no node needed).
- Integration tests: `$env:MD_CHECK_ITEST = '1'; python -m pytest tests/test_integration.py -q` (real node runtime).
- Lint gates: `python -m ruff check .` and `python -m ruff format --check .`.
- Dogfood: `mdc check .` and `mdc format --check .` over this repository must be clean.
