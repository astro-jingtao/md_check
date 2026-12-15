# CLAUDE.md

@README.md

## Terminology

- Do not use "engine" (or 引擎) as a name for anything in this project — not in conversation, docs, commit messages, or code comments. The word is ambiguous: md-check as a whole is one, and so is each npm package it drives. The npm packages (markdownlint, KaTeX, Mermaid) are "the external tools", and one is named explicitly wherever it is meant; the rules md-check implements itself are "the built-in rules".

## Verification

- Tests: `python -m pytest tests -q` — the whole suite, the real external tools (KaTeX, Mermaid, markdownlint) included; a first run installs the npm packages into `.md-check-itest-cache` (git-ignored, needs network once). `--ignore=tests/test_integration.py` is the node-free fast loop.
- Lint gates: `python -m ruff check .` and `python -m ruff format --check .`.
- Dogfood: `mdc check .` and `mdc format --check .` over this repository must be clean.

## Config naming

- Every rule of md-check's own is one key of its layer's table (`[global.render]`, `[global.reference]`, `[global.content]`, and the same key per file): the key is the rule id in snake_case and takes its name from the defect the rule reports (`content.paragraph-multiline` → `paragraph_multiline`, `content.directive-misplaced` → `directive_misplaced`), never from the state to maintain (not `single_line_paragraphs`). The key takes `true` — the check runs —, `false`, or a table of `enabled` and the rule's options; an option names the value it supplies (`image_alt_short.min_length`, `required_title.headings`, `encoding_mismatch.expected`). Describe every such key as what it flags. A setting consumed by more than one rule is never attached to one rule's options; it stands as an independent key of its section (`dollar_math`, `latex_delimiters_syntax`, `read_frontmatter_dialects`, `read_encodings`).

## Shipped skill

- The Claude Agent Skill under `src/md_check/skills/md-check/skill/` is part of the package's surface: every change to the package judges whether the skill still describes it — a rule, a config key, a CLI flag, an exit-code contract, or a directive verb added or altered means checking the skill's workflow, configuration map, and facts against the package — and the skill is updated in the same change when they no longer match, with a dated entry in the skill's `CHANGELOG.md`. Not every package change updates the skill; every package change makes that judgment.
