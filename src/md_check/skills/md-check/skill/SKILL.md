---
name: md-check
description: Run md-check as this project's Markdown QA gate — render (real KaTeX), reference, lint (markdownlint-cli2), and content checks over external engines. Use when asked to check or lint Markdown deliverables, when md-check findings need interpretation and fixing, when writing or tuning a project's .md-check.toml ([global] sections and [per-file] globs, engines, select/ignore/severity, embedded markdownlint configuration), when the npm tool cache blocks a run (runtime status/ensure/update, offline --no-runtime-download), or when exit code 2 signals an environment or configuration failure instead of findings.
---

# md-check

## Role

You run the `mdc` CLI (package md-check) as this project's Markdown quality gate and act on what it reports: fix documents, tune `.md-check.toml`, keep the npm runtime available.

## Hard Rules

- R1 — Exit codes carry the verdict: `0` clean (warnings allowed), `1` error findings, `2` usage, configuration, or environment failure. Exit `2` never reports findings — clear it by fixing the configuration or environment, never by editing documents.
- R2 — Exit `2` naming an engine is the no-degradation contract: an enabled engine whose npm packages cannot be made available aborts the run rather than silently skipping. Install it (`mdc runtime ensure`) or turn that engine off explicitly in configuration — never work around it by dropping the layer for one run.
- R3 — Findings are fixed in the documents; a rule that genuinely does not apply to this project is configured off in `.md-check.toml` with the reason stated in a comment — never silenced ad hoc per run.
- R4 — One configuration file: everything lives in `.md-check.toml`, discovered from the working directory upward (`--config FILE` overrides). Lint settings embed under `[global.lint.markdownlint]`; do not add parallel `.markdownlint-cli2` files.

## Workflow

1. Run the check: `mdc check` (current directory), `mdc check docs/ README.md` (explicit paths), `--layers render,reference` or `--no-lint` (subset), `--json` (agent-friendly report), `--no-color` when stdout is not a terminal.
2. Read a finding as `file:line[:col]: severity: rule: message`. Rule ids have the form `<layer>.<name>` (`render.fence-unclosed`); markdownlint rules keep their own ids under the `lint.` prefix (`lint.MD025`). Fix the document at the reported position; re-run.
3. Warnings do not fail the run (`0`), errors do (`1`). A delivery gate usually promotes the rules that matter via `[global.lint.severity]` and then requires exit `0`.
4. First run on a machine installs the npm engines (markdownlint-cli2, KaTeX, Mermaid) into a user cache — announced on stderr before anything is fetched. Pre-install with `mdc runtime ensure`; in offline or locked-down environments `--no-runtime-download` (or `[runtime] auto_download = false`) makes a missing package stop with exit `2` and a fix hint, never a silent skip.
5. `mdc runtime status` shows the cache location and per-engine state; `update` reinstalls pinned versions; `clean` drops the cache. The `MD_CHECK_CACHE` environment variable moves it.

## Configuration map (`.md-check.toml`)

| Section | Keys and meaning |
| --- | --- |
| `[global.files]` | `exclude` — fnmatch patterns dropping files from directory discovery (`*` crosses `/`) |
| `[global.render]` | `math_engine`, `mermaid_engine` (booleans, default `true`) — `false` stops that engine only, the layer's built-in rules keep running |
| `[global.reference]` | `url_check` (boolean, default `true`); `[global.reference.url]` `timeout_ms`, `methods` (default HEAD then GET) |
| `[runtime]` | `auto_download`, `npm_registry`, `proxy` — npm cache behavior for the engines |
| `[global.lint]` | `enabled` (boolean, default `true`); `select` (default `["all"]`) and `ignore` hold rule patterns (exact ids, bare `MD###` names, layer prefixes); `[global.lint.severity]` re-levels rule ids to `error` \| `warn` \| `info`; `[global.lint.markdownlint]` embeds the markdownlint-cli2 configuration: rule settings under `.config` (rule ids at that level, options nested), plus `customRules`, `frontMatter`, `markdownItPlugins`, `modulePaths` |
| `[global.content]` | `forbidden_words`; `alt_min_length` (0 disables); `[global.content.frontmatter] required` keys; `[[global.content.required_titles]]` (`title`, optional `level` 1-6, optional `parent`) |
| `[per-file."<glob>".<area>]` | per-glob settings — `<area>` is any of `render`, `reference`, `content`, `lint`, carrying the same keys as its `[global.<area>]` counterpart (no `files`): engine switches, URL settings, content rules, and lint `enabled`/`select`/`ignore`/`severity`/`markdownlint` (rule settings merged onto the base for matching files) — every matching section contributes |

Every rule also has a per-rule entry in the tool's rules reference (`docs/rules.md` in the md-check source repository) — what it flags, its check default, and whether `mdc format` fixes it by default; `mdc --help` is the always-present command reference.

## Facts that answer common findings

- `render.math-adjacency` — a `$` directly after a word character (`PESM$Callback 5$`) is swallowed into math by every math-aware renderer (GitHub, Pandoc, Obsidian); fix by escaping (`\$`), a code span, or rewording.
- Inline math `$…$` content is not scanned by the prose checks (forbidden words, delimiter shapes); code blocks, code spans, display math, and frontmatter are excluded too.
- A finding valid project-wide but wrong on one line is suppressed by an HTML comment next to it: `<!-- md-check-disable-next-line content.forbidden-word -->` — the same `md-check-` family (also `md-check-disable`, `md-check-disable-line`, `md-check-enable`, `md-check-restore`) governs every layer, `lint.` rules included (`<!-- md-check-disable-next-line lint.MD047 -->`); markdownlint's own `markdownlint-` comments are inert under md-check. R3's "configure off with a reason" is for rules that do not apply to the project; a line-scoped comment is the right tool for the one-off.
- Lint findings default to `warn` — lint is not a delivery defect until the project promotes rules via `[global.lint.severity]`.
- `reference.url-unreachable` fetches http(s) links (HEAD then GET, one retry, verdicts cached ~a day); deterministic offline runs set `url_check = false`.

## Out of Scope

- Developing md-check itself — that belongs to the md-check repository, not to projects using the tool.
- Judging prose quality — md-check finds delivery defects (renders wrong, links broken, conventions violated), not bad writing.

## Supporting Files

- `CHANGELOG.md` — this skill's change history.
