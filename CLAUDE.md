# CLAUDE.md

@README.md

## Terminology

- Never call markdownlint "the engine" (or 引擎) in any output — conversation, docs, commit messages, code comments. Name it explicitly. This project has several external engines (markdownlint, KaTeX, Mermaid) and md-check's own rule implementation is itself engine-like, so "engine" is a generic role word here, never a name. Its two standing uses are the `math_engine`/`mermaid_engine` config keys and the generic plural "external engines" for the npm-tool runtime.

## Verification

- Tests: `python -m pytest tests -q` — the whole suite, the real engines (KaTeX, Mermaid, markdownlint) included; a first run installs the npm packages into `.md-check-itest-cache` (git-ignored, needs network once). `--ignore=tests/test_integration.py` is the node-free fast loop.
- Lint gates: `python -m ruff check .` and `python -m ruff format --check .`.
- Dogfood: `mdc check .` and `mdc format --check .` over this repository must be clean.

## Config naming

- A `[global.content]` key that switches one own rule on or off is that rule's id in snake_case, and `true` means the check runs: a new rule takes its name from the defect it reports (`content.paragraph-multiline` → `paragraph_multiline`, `content.directive-misplaced` → `directive_misplaced`), never from the state to maintain (not `single_line_paragraphs`). A key that feeds a rule its data (`alt_min_length`, `required_titles`, `frontmatter.format`) names the value it supplies. Describe every such key as what it flags.

## Shipped skill

- The Claude Agent Skill under `src/md_check/skills/md-check/skill/` is part of the package's surface: every change to the package judges whether the skill still describes it — a rule, a config key, a CLI flag, an exit-code contract, or a directive verb added or altered means checking the skill's workflow, configuration map, and facts against the package — and the skill is updated in the same change when they no longer match, with a dated entry in the skill's `CHANGELOG.md`. Not every package change updates the skill; every package change makes that judgment.
