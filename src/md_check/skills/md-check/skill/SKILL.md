---
name: md-check
description: Run md-check as this project's Markdown QA gate — render (real KaTeX), reference, markdownlint, and content checks over external engines, and mdc format to fix what the check reports. Use when asked to check or lint Markdown deliverables, when md-check findings need interpretation and fixing, when Markdown should be put one paragraph per line, when writing or tuning a project's .md-check.toml ([global] sections and [per-file] globs, engines, select/ignore/severity, embedded markdownlint configuration, the md-check- suppression directives), when the npm tool cache blocks a run (runtime status/ensure/update, offline --no-runtime-download), or when exit code 2 signals an environment or configuration failure instead of findings.
---

# md-check

## Role

You run the `mdc` CLI (package md-check) as this project's Markdown quality gate and act on what it reports: fix documents, tune `.md-check.toml`, keep the npm runtime available.

## Hard Rules

- R1 — Exit codes carry the verdict: `0` clean (warnings allowed), `1` error findings, `2` usage, configuration, or environment failure. Exit `2` never reports findings — clear it by fixing the configuration or environment, never by editing documents.
- R2 — Exit `2` naming an engine is the no-degradation contract: an enabled engine whose npm packages cannot be made available aborts the run rather than silently skipping. Install it (`mdc runtime ensure`) or turn that engine off explicitly in configuration — never work around it by dropping the layer for one run.
- R3 — Findings are fixed in the documents; a rule that genuinely does not apply to this project is configured off in `.md-check.toml` with the reason stated in a comment — never silenced ad hoc per run.
- R4 — One configuration file: everything lives in `.md-check.toml`, discovered from the working directory upward (`--config FILE` overrides). markdownlint's settings embed under `[global.markdownlint]`; do not add parallel `.markdownlint*` files.

## Workflow

1. Run the check: `mdc check` (current directory), `mdc check docs/ README.md` (explicit paths), `--layers render,reference` or `--no-markdownlint` (subset), `--json` (agent-friendly report: `findings`, `summary`, and `warnings` — the runtime messages verbatim, so a caller reading only stdout still learns which file's findings may be unreliable), `--no-color` when stdout is not a terminal.
2. Read a finding as `file:line[:col]: severity: rule: message`. Rule ids have the form `<layer>.<name>` (`render.fence-unclosed`); markdownlint rules keep their own ids under the `markdownlint.` prefix (`markdownlint.MD025`). Fix the document at the reported position; re-run.
3. Warnings do not fail the run (`0`), errors do (`1`). A delivery gate usually promotes the rules that matter via `[global.lint.severity]` and then requires exit `0`.
4. Fix what can be fixed mechanically with `mdc format` (in place) or preview it with `mdc format --check` (files that would change, exit `1` when any) / `mdc format --diff` (a storage change in words, then a patch shaped like `git diff` output that `git apply` accepts — a pure line-ending conversion is a whole-file patch): md-check's own formatters (frontmatter dialect, CJK-Latin spacing, one-paragraph-per-line when on) run first, then markdownlint's rendering-preserving fixers under the same selection the check reports, then the two alternate over the files each pass changed until a pass changes nothing (`[format] max_rounds`, default 10, caps it; a file still changing at the cap is named in a stderr warning that lists the rules which changed it last — the places to look, and what `not_format` vetoes); a declared `[global.content] encoding` / `line_ending` decides how each file is saved — otherwise every file keeps the encoding, byte-order mark, and line endings it was read with (a mixed-line-ending file rewritten for a text change is spelled one way, CRLF when it held any, and `--diff` names that); `[format] would_format` opts into the content-rewriting fixers (MD010, MD014, MD044), `[format] not_format` vetoes a fix while the check keeps reporting (`"markdownlint"` — every markdownlint fixer). `--json` turns any of the three reports into data, exit codes unchanged: a `changed` array — each file with its `storage` note when the write-back changes how it is stored and, under `--diff`, its patch — next to `warnings`, the runtime messages verbatim (a file left as written, a file that did not settle), so a caller reading only stdout learns it.
5. First run on a machine installs the npm engines (markdownlint, KaTeX, Mermaid) into a user cache — announced on stderr before anything is fetched. Pre-install with `mdc runtime ensure`; in offline or locked-down environments `--no-runtime-download` (or `[runtime] auto_download = false`) makes a missing package stop with exit `2` and a fix hint, never a silent skip.
6. `mdc runtime status` shows the cache location and per-engine state; `update` reinstalls pinned versions; `clean` drops the cache. The `MD_CHECK_CACHE` environment variable moves it.

## Configuration map (`.md-check.toml`)

| Section | Keys and meaning |
| --- | --- |
| `[global.files]` | `exclude` — fnmatch patterns dropping files from directory discovery (`*` crosses `/`) |
| `[global.render]` | `math_engine`, `mermaid_engine` (booleans, default `true`) — `false` stops that engine only, the layer's built-in rules keep running; `latex_delimiters` (`parse` \| `ignore` \| `forbid`, default `forbid`) — how `\(`/`\[` delimiters are treated; the inline `$` pairing grammar: `math_allow_space`, `math_allow_digits` (booleans, default `false`), `math_inline_double_dollar` (`display`, the default — an inline `$$…$$` is one display formula — or `single`, the legacy literal-dollar decode) |
| `[global.reference]` | `url_check` (boolean, default `true`); `[global.reference.url]` `timeout_ms`, `methods` (default HEAD then GET) |
| `[global.content]` | `forbidden_words` (plain words or `{ words, re, title, message }` tables); `alt_min_length` (0 disables); `cjk_latin_spacing` (default `true`); `directive_misplaced` (default `true`) — flag a rendered `md-check-disable-file` below the body top; `paragraph_multiline` (default `false`) — one paragraph per line: flag wrapped paragraphs and let `mdc format` join them, a hard line break keeping its line (turn MD013 off when on); the storage conventions `encoding` (`*`, the default — any; or a Python codec name such as `utf-8`, `gbk`, `utf-16-le`, with `-bom` for the marked form of a UTF codec — `utf-8-bom`, `utf-16-le-bom`) and `line_ending` (`*`, the default — any; or `lf` \| `crlf` \| `cr`): a file stored otherwise is flagged and `mdc format` stores it the declared way unless `[format] not_format` vetoes that rule's fix; `read_encodings` (default `["utf-8"]`) — the codecs a file without a byte-order mark is tried with, in order: declare a legacy encoding (`["utf-8", "gbk"]`) so md-check can read it, and a declared `encoding` then converts it; `[global.content.frontmatter]` `format` (`yaml`, the default, `toml`, `json` — `mdc format` rewrites a block written in another dialect) and `required` keys; `[[global.content.required_titles]]` (`title`, optional `level` 1-6, optional `parent`) |
| `[global.lint]` | rule handling for every rule, md-check's own and markdownlint's: `select` (default `["all"]`) and `ignore` hold rule patterns (exact ids, bare `MD###` names, layer prefixes, `all`) — `ignore = ["markdownlint"]` turns markdownlint off as a whole; `[global.lint.severity]` re-levels any rule id to `error` \| `warn` \| `info` |
| `[global.markdownlint]` | markdownlint's own settings: rule ids at this level (a rule's options nested under its id), plus `default`, `extends`, `customRules`, `modulePaths`; `.markdownlint*` files are not read |
| `[format]` | `not_format` and `would_format` — rule-pattern lists vetoing or re-enabling fixes (the fix is always a subset of the check); every fix is on by default, `not_format = ["markdownlint"]` turns off markdownlint's fixers as a whole; `max_rounds` (default `10`) caps how often markdownlint's fixers and md-check's own formatters alternate over a file |
| `[runtime]` | `auto_download`, `npm_registry`, `proxy` — npm cache behavior for the engines |
| `[per-file."<glob>".<area>]` | per-glob settings — `<area>` is any of `render`, `reference`, `content`, `lint`, `markdownlint`, carrying the same keys as its `[global.<area>]` counterpart (no `files`): engine switches, URL settings, content rules, lint `select`/`ignore`/`severity`, and a `markdownlint` rule-settings table layered onto the global one for matching files — every matching section contributes |

Every rule also has a per-rule entry in the tool's rules reference (`docs/rules.md` in the md-check source repository) — what it flags, its check default, and whether `mdc format` fixes it by default; `mdc --help` is the always-present command reference.

## Facts that answer common findings

- `render.math-adjacency` — a `$` directly after a word character (`PESM$Callback 5$`) is swallowed into math by every math-aware renderer (GitHub, Pandoc, Obsidian); fix by escaping (`\$`), a code span, or rewording.
- Inline math `$…$` content is not scanned by the prose checks (forbidden words, delimiter shapes); code blocks, code spans, display math, and frontmatter are excluded too.
- A finding valid project-wide but wrong on one line is suppressed by an HTML comment next to it: `<!-- md-check-disable-next-line content.forbidden-word -->` — the same `md-check-` family (also `md-check-disable`, `md-check-disable-line`, `md-check-enable`, `md-check-restore`) governs every layer, `markdownlint.` rules included (`<!-- md-check-disable-next-line markdownlint.MD047 -->`); markdownlint's own `markdownlint-` comments are inert under md-check. R3's "configure off with a reason" is for rules that do not apply to the project; a line-scoped comment is the right tool for the one-off.
- `<!-- md-check-disable-file [rules] -->` suppresses in the whole file, and it counts only at the top of the document body: the first non-blank line of the file, or the first non-blank line after the frontmatter's closing delimiter (further file verbs right behind it count too, blank lines between allowed; no `md-check-enable` lifts it). Rendered anywhere else it suppresses nothing, and `content.directive-misplaced` says so at the comment's position — move it to the body's top.
- `content.paragraph-multiline` (on only when `[global.content] paragraph_multiline = true`) — a paragraph written over several source lines is one paragraph to every renderer (a soft line break renders as a space); `mdc format` puts it on one line, leaving a line the author ended on purpose (two trailing spaces or a backslash — a hard line break) as written.
- `content.encoding-mismatch` / `content.line-ending-mismatch` (silent under the default `encoding = "*"` / `line_ending = "*"`) — a file not stored in the project's encoding or not written with its line ending (a mixed file included); `mdc format` stores it the declared way. A file conforms to an encoding when md-check can read it as that encoding — judged byte-exactly, that encoding's mark plus its text in its codec — so pure ASCII, readable under every ASCII-superset codec (`gbk`, `cp1252`), conforms to them all. A file md-check cannot decode is flagged but left as written — a legacy code page carries no mark, so declare how to read it with `[global.content] read_encodings` (`["utf-8", "gbk"]`; mark-less UTF-16 takes an explicit `utf-16-le` entry) rather than converting outside md-check: a declared `encoding` then converts it. So left, too, is a flagged file whose text the declared codec cannot carry (an emoji under `gbk`).
- By default each file keeps its encoding, byte-order mark, and line endings through `mdc format`; only a declared storage convention changes how a file is saved.
- markdownlint findings default to `warn` — a convention violation is not a delivery defect until the project promotes rules via `[global.lint.severity]`.
- `reference.url-unreachable` fetches http(s) links (HEAD then GET, one retry, verdicts cached ~a day); deterministic offline runs set `url_check = false`.

## Out of Scope

- Developing md-check itself — that belongs to the md-check repository, not to projects using the tool.
- Judging prose quality — md-check finds delivery defects (renders wrong, links broken, conventions violated), not bad writing.

## Supporting Files

- `CHANGELOG.md` — this skill's change history.
