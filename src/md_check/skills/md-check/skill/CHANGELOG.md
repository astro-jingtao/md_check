# Changelog

## 2026-12-14

- **BREAKING** — `[global.render] latex_math` (`false` | `true`) is renamed to `[global.render] latex_delimiters_syntax` (`"plain"` | `"math"`, default `"plain"`), so a shared syntax setting is no longer a bare boolean next to the layer's rule switches. The configuration map's `[global.render]` row says so.

- **BREAKING** — frontmatter reading is separated from the expected dialect, mirroring `read_encodings` and `encoding_mismatch.expected`: `[global.content] read_frontmatter` (default `["*"]` — `json`, `toml`, then `yaml`, strictest first, or an explicit dialect list tried in order) governs how all three frontmatter rules read a block, replacing `frontmatter_format`; `[global.content] frontmatter_dialect` takes `expected` (default `"*"` — any readable dialect, nothing flagged or rewritten; `yaml` | `toml` | `json` — flags another dialect or wrong delimiters and `mdc format` rewrites it). The configuration map's `[global.content]` row says so.

- Added — a markdownlint tag is a rule pattern everywhere a rule id is: `[global.lint] select` / `ignore`, `[format] not_format` / `would_format`, `[global.lint.severity]` keys, and the `md-check-disable` directives. `whitespace` or `markdownlint.whitespace` names every markdownlint rule carrying the tag (a bare tag is refused when an own rule or a layer carries the same name, naming both); a tag a custom rule declares works the same way once `customRules` loads it. A tag followed by one of its rules in a `severity` table is a normal override; writing the same tag twice warns. The configuration map's `[global.lint]` row says so.

- Changed — md-check's own rules report the same "options given while off" warning that markdownlint rules report: when an earlier table turns an own rule off and a later table supplies options without `enabled = true`, the rule stays off and a warning names both tables. The facts section's options-while-off bullet covers both own and markdownlint rules now.

- **BREAKING** — settings consumed by more than one rule stand as independent keys rather than one rule's options: `[global.render] latex_delimiters.mode` (`forbid` | `parse`) is `[global.render] latex_math` (`false` | `true`, default `false`), and `[global.content] frontmatter_dialect.format` (`yaml` | `toml` | `json`) is `[global.content] frontmatter_format` (default `"yaml"`). `latex_delimiters` and `frontmatter_dialect` are plain boolean rule switches (`true` | `false`). The configuration map's `[global.render]`, `[global.content]`, and per-file rows say so.

## 2026-12-12

- Changed — the `ZH` language preset carries the typographic forms of Traditional Chinese writing — exactly the CJK compatibility forms and small form variants a Chinese encoding carries (`︰`, `﹐`, the vertical brackets, the small variants), so they pass under `!(EN+ZH)`; the numbering symbols (`①`, `㈠`, `Ⅰ`) stay out: a Markdown list is `1.`. The configuration map's `[global.content]` row says so.

- **BREAKING** — the JSON reports name the run's runtime messages `messages`: `mdc check --json` carries them as the `messages` array next to `findings` and `summary`, `mdc format --json` next to `changed`. The array was `warnings`, one spelling with `summary.warnings` — the count of warn-level findings — so a caller reading `summary.warnings == 0` could take it for "no warnings". `summary` is unchanged. Workflow steps 1 and 4 say so.

## 2026-12-11

- Changed — wording only: the npm packages md-check drives are "the external tools" throughout the skill (R2, workflow steps 5–6, the configuration map's `[runtime]` row, the description); the word "engine" is not used, since md-check as a whole is one. No behavior changed.

- Added — `[global.lint.severity]` keys are rule patterns: `"MD013" = "error"` (bare, and per file too), `"content" = "error"` (a layer), `all = "warn"` (every rule) — each expanded to the rule ids the findings carry when the file is read, a later key winning for a rule two of them name. A key naming no rule still stops the run. A layer is named with or without its trailing dot in a rule pattern (`"content."` too — the reader rejected that spelling). The configuration map's `[global.lint]` row says so.

- Added — a rule pattern takes the bare name of one of md-check's own rules: `ignore = ["anchor-missing"]` is `ignore = ["reference.anchor-missing"]`, `not_format = ["paragraph-multiline"]` is `["content.paragraph-multiline"]`. A bare name two rules share is refused naming both — the rule id is the spelling that cannot be read two ways. The configuration map's `[global.lint]` row says so.

- **BREAKING** — a `[per-file]` table writes on `[global]` by the value's shape, whatever the key: a scalar replaces, a table is written field by field, a plain list replaces the earlier list as a whole, and every list key takes the extend form `{ add = […] }`. A per-file `ignore` list no longer adds to the global one — `ignore = { add = ["MD013"] }` does — and `select` composed to `all` next to other patterns stops the run naming the tables that write it. A markdownlint rule's setting merges option by option, a boolean writes the state alone, an array option takes the extend form, and a per-file `extends` replaces the global table's files (`{ add = […] }` keeps them). The configuration map's per-file row and a new fact say so.

- **BREAKING** — every rule of md-check's own is one key of its layer's table, named after the defect it reports, and takes `true`, `false`, or a table of `enabled` and the rule's options — the shape a markdownlint rule's setting has. `[global.render] math_engine` / `mermaid_engine` are `math_invalid` / `mermaid_invalid` (the rules are `render.math-invalid` and `render.mermaid-invalid`, renamed from `render.math-katex` and `render.mermaid-syntax`); `latex_delimiters` is its rule's key with the option `mode` (`forbid` | `parse`; `ignore` is gone — turn the rule off instead, the mode still decides whether KaTeX compiles the delimiters), and the inline `$` grammar sits under `dollar_math`; `[global.reference] url_check` and `[global.reference.url]` are `url_unreachable = { enabled, timeout_ms, methods }`; under `[global.content]`: `forbidden_words` → `forbidden_word = { ban }`, `alt_min_length` → `image_alt_short = { min_length }`, `[global.content.frontmatter]` → `frontmatter_dialect = { format }` and `frontmatter_missing_key = { required }`, `required_titles` → `required_title = { headings }`, `encoding` / `line_ending` → `encoding_mismatch = { expected }` / `line_ending_mismatch = { expected }`. No key was released under an old spelling, so an old spelling is rejected as an unknown key. A `[per-file]` table written for a rule acts on the global one key by key. The configuration map and the facts say so.

## 2026-12-10

- Changed — the configuration map's `[global.lint]` row states the rule-pattern grammar as the reader enforces it (a rule id, a bare markdownlint name, a layer's name, `all` — an alias or a tag names several rules and is rejected naming them), and the `[global.content]` row says what `ZH` covers.
- Changed — the `ZH` language preset is strictly Chinese: half-width katakana and Hangul (`ｱｲｳ`) and the marks of Japanese writing (`々〆〒`) used to pass under `!(EN+ZH)` and are flagged now; the Han extensions H and I are in.
- Changed — the `EN` language preset is the printable ASCII keyboard alone; an accented letter (`é` in `café`) has no key on it and is flagged under `!(EN+ZH)`. The Latin script's accented letters are their own preset, `LA`: `!(EN+LA+ZH)` is what `!(EN+ZH)` used to admit. The configuration map's `[global.content]` row says so.
- Changed — a rule pattern or a severity key naming no rule stops the run with exit 2 and a did-you-mean hint (`'content.forbbidden-word' names no content rule — did you mean forbidden-word?`); a misspelled id used to match nothing silently. The configuration map's `[global.lint]` row says so.
- Added — a markdownlint rule runs only when something turned it on: a rule settings table without `enabled` (`MD009 = { br_spaces = 2 }`) carries options and never switches a rule on, so given to a rule that `default = false`, its own `false`, a tag's `false`, or an earlier table turned off, the rule stays off and a warning names where the options were given and what turned the rule off (`MD013 is given options but stays off — [global.markdownlint] turns it off (default = false); add enabled = true to its table, or drop the options`); `mdc format` fixes under the same state. A `[per-file."…".markdownlint]` table is read after the global one, entry by entry, and a settings table given to a rule the global table turned off is reported the same way. The configuration map's rows and a new fact say so.
- Changed — `extends` under `[global.markdownlint]` and `[per-file."…".markdownlint]`: a JSON/JSONC file or a list of them, each read and checked by md-check before anything is linted (a list used to fail as a tool failure); a file that cannot be read, an option a rule does not take inside it, or markdownlint's severity spelling in it stops the run with exit 2 naming the file, and a file may extend files of its own. The configuration map says so.
- Added — every default is written out as a value in `docs/md-check.defaults.toml` (md-check source repository): the whole configuration, loading it the same as loading nothing. An absent key always means a value the file takes — `[global.files] exclude = []` is accepted (it was rejected as empty). The note under the configuration map says so.
- Changed — the configuration map's `[global.markdownlint]` row: the section's keys are checked when the configuration file is read (rule ids, aliases, and tags as keys; each option against what the rule takes), so a key naming no rule, alias, or tag stops the run with exit 2 and a did-you-mean hint even when markdownlint is off for the run; markdownlint's severity spellings (`MD013 = "error"`, a `severity` entry) are rejected — a rule's level is `[global.lint.severity]`'s to set.

## 2026-12-06

- Added — a `[global.markdownlint]` key naming no rule, alias, or tag stops the run with exit 2 and a did-you-mean hint (`'MD13' names no rule, alias, or tag — did you mean MD013?`); the keys of the retired markdownlint-cli2 wrapper are reported the same way. The configuration map says so.
- Fixed — `mdc format` under a `select` narrower than markdownlint's layer: a rule's settings object no longer re-enables that rule's fixer (`select = ["MD047"]` with `MD009 = { br_spaces = 2 }` trimmed trailing spaces the check never reported); exactly the selected rules fix, and a rule the `[global.markdownlint]` table disables stays disabled.
- Added — `forbidden_words` groups take a `languages` entry: the presets a language's writing uses (`EN`, `ZH`), banned — or, with a leading `!`, everything outside them, one finding per run of adjacent characters; `["!(EN+ZH)"]` flags a hand-typed `α` or a pasted `→` in prose while math and code spans pass. The configuration map says so.
- Added — `[global.content] line_ending = "git"`: the line-ending convention is the one the repository's git configuration gives each file (`eol` attribute, else `core.eol` for a file git treats as text, else `core.autocrlf = true` meaning CRLF); where git converts nothing, any line ending is accepted. The configuration map says so.
- Changed — the configuration reference's key entries (default, allowed values, notes) are generated from the configuration table the reader validates against. An unknown config key's error lists the keys the section allows; a rule pattern naming no rule, layer, or markdownlint name is a configuration error (the retired `lint` included); a severity key must be a full rule id (`"markdownlint.MD013"`, never a bare `MD013`).
- **BREAKING** — markdownlint's layer is named `markdownlint`: rule ids read `markdownlint.MD###`, the flags are `--no-markdownlint` and `--layers markdownlint`, and the layer pattern of `select` / `ignore` / `not_format` is `markdownlint` (`ignore = ["markdownlint"]` turns the rule set off, `not_format = ["markdownlint"]` its fixers). `[global.lint]` keeps its name — it is the rule handling for every rule, md-check's own and markdownlint's. The configuration map, workflow steps 1–4, and the directive facts say so.
- Changed — the encoding fact states the conformance semantic in words: a file conforms to an encoding when md-check can read it as that encoding (judged byte-exactly — that encoding's mark plus its text in its codec), so pure ASCII conforms to every ASCII-superset codec.
- Added — `mdc format --json`, in every mode (alone, with `--check`, with `--diff`): a `changed` array — each file with its `storage` note when the write-back changes how it is stored and, under `--diff`, its patch — next to `warnings`, the runtime messages verbatim (a file left as written, a file that did not settle, a leftover `.markdownlint*` file); exit codes unchanged. Workflow step 4 says so.
- Changed — the `mdc format` warning for a file still changing at the `[format] max_rounds` cap names the rules which changed it in the last round (`… did not settle within 10 rounds: <rule> and <rule> kept changing it`): the places to look, and what `not_format` vetoes. Workflow step 4 says so.
- Changed — a file holding several line-ending styles is named as mixed: the `--diff` storage line says `utf-8, mixed lf and crlf line endings`, and `content.line-ending-mismatch` says the file holds mixed line endings, naming every style.
- Changed — `mdc format --diff` is a patch `git apply` accepts: hunks spell the bytes the write-back would write (a pure line-ending conversion is a whole-file patch, as `git diff` prints a byte change), a last line without a newline carries git's marker, and the headers name the document relative to the working directory. Workflow step 4 says so.
- Changed — markdownlint is configured as a rule set next to md-check's own: its settings live under `[global.markdownlint]` (rule ids at that level, plus `default`, `extends`, `customRules`, `modulePaths`) and per-glob ones under `[per-file."<glob>".markdownlint]` — the former `[global.lint.markdownlint.config]` and `.lint.markdownlint` spellings stop with a hint. `[global.lint]` is the rule handling for every rule, md-check's own and markdownlint's; its `enabled` key is gone (`ignore = ["lint"]` turns markdownlint off, per file included). The configuration map, R4, and the severity fact say so.

## 2026-12-05

- Removed — `[format] markdownlint_fix`: it duplicated `not_format = ["lint"]`. Every fix is on by default; `not_format` (`"lint"` for all of markdownlint's fixers, `all` for every fix) is the veto, and a config still carrying the key stops with a hint saying so.
- Changed — `mdc format --diff` is shaped like `git diff` output: one report per file, ending on the last diff line (no trailing blank line).
- Added — `mdc check --json` carries a `warnings` array: the run's runtime messages verbatim (an undecodable file, a leftover `.markdownlint*` file), so a caller reading only stdout still learns which file's findings may be unreliable.
- Added — the storage conventions under `[global.content]`: `encoding` (`*`, the default — any; or a Python codec name such as `utf-8`, `gbk`, `utf-16-le`, with `-bom` for the marked form of a UTF codec — `utf-8-bom`, `utf-16-le-bom`) and `line_ending` (`*`, the default — any; or `lf`, `crlf`, `cr`). A file not stored that way is flagged (`content.encoding-mismatch`, `content.line-ending-mismatch`) and `mdc format` stores it the declared way unless `[format] not_format` vetoes that rule's fix; under `*` every file keeps the encoding, mark, and line endings it was read with.
- Added — `[global.content] read_encodings` (default `["utf-8"]`, per file): the codecs a file without a byte-order mark is tried with, in order, so a legacy tree can be read (`["utf-8", "gbk"]`) and, under a declared `encoding`, converted by `mdc format`.
- Changed — a file whose bytes do not decode cleanly earns a stderr warning on `mdc check` too (findings on it may be unreliable), not only on `mdc format`, which never rewrites it; `mdc format --diff` reports a storage change in words before the text diff — a convention's conversion, and the one-way line endings a text change gives a mixed file.
- Changed — `mdc format` alternates markdownlint's fixers and md-check's own formatters over the files each pass changed until a pass changes nothing, so one run converges where a fix uncovers own-formatter work (MD009 strips a hard break's trailing spaces, then the paragraph join runs) or the reverse; `[format] max_rounds` (default `10`) caps the alternation and a file still changing at the cap is named in a stderr warning.

## 2026-12-02

- Added — the file verb: `<!-- md-check-disable-file [rules] -->` suppresses in the whole file and counts only at the top of the document body (the first non-blank line, or the first after the frontmatter; further file verbs right behind it count too; no `md-check-enable` lifts it). Rendered anywhere else it suppresses nothing and `content.directive-misplaced` reports it at its position.
- Added — `content.paragraph-multiline` (off by default, `[global.content] paragraph_multiline = true`): a paragraph written over several source lines is flagged and `mdc format` puts it on one line; a line ended on purpose (two trailing spaces or a backslash — a hard line break) keeps its line. Pairs with turning MD013 off.
- Added — configuration map rows the map lacked: the render math grammar (`latex_delimiters`, `math_allow_space`, `math_allow_digits`, `math_inline_double_dollar`), the content keys (`cjk_latin_spacing`, `directive_misplaced`, `paragraph_multiline`, `frontmatter.format`), and the `[format]` section (`markdownlint_fix`, `would_format`, `not_format`).
- Added — workflow step for `mdc format` (`--check`, `--diff`): own formatters first, markdownlint's rendering-preserving fixers after, under the selection the check reports.
- Changed — `meta.yaml` note names markdownlint (the library); markdownlint-cli2 is retired from md-check.

## 2026-11-18

- Changed — the lint tool named throughout is markdownlint (the library, driven directly); markdownlint-cli2 is retired from md-check. `.markdownlint*` files are read by neither flow: the embedded `[global.lint.markdownlint]` settings are the lint layer's one configuration source, and a leftover file earns one warning pointing at that section and `[per-file]` as the migration path.

## 2026-11-17

- Changed — the line-scoped suppression fact: one `md-check-` comment family governs every layer, `lint.` rules included (`<!-- md-check-disable-next-line lint.MD047 -->`); markdownlint's own `markdownlint-` comments are inert under md-check. The embedded markdownlint-cli2 surface no longer lists `noInlineConfig` (reserved — md-check always runs inline comments off).
- Added — common-findings fact: a line-scoped suppression comment (`<!-- md-check-disable-next-line content.forbidden-word -->` for own rules, markdownlint's own `markdownlint-disable` comments for `lint.` rules), with the R3 boundary — configure a rule off project-wide with a reason, comment for the one-off line.
- Changed — the per-rule reference pointer now names `docs/rules.md` (was `docs/checks.md`): the merged check+format rules reference, covering what each rule flags, its check default, and whether `mdc format` fixes it by default.

## 2026-11-11

- Changed — the CLI is invoked as `mdc` (package name stays md-check): the check flow is the `mdc check` subcommand (bare `mdc docs/` still checks), commands in this skill updated (`mdc check`, `mdc runtime ensure`, `mdc --help`).

## 2026-10-31

- Changed — configuration map: sections regrouped under `[global.<area>]` and `[per-file."<glob>".<area>]`; engine switches are booleans (`math_engine`, `mermaid_engine`, `url_check`, lint `enabled`); the lint layer is named lint (rule ids `lint.MD###`, `--no-lint`) and the policy layer is named content (`content.*` rule ids). Per-file sections carry any global area except `files`.

## 2026-10-30

- Changed — configuration map: rule handling lives in one ruff-shaped lint section — `select`/`ignore` rule patterns, severity re-leveling (no `off`), and per-file sections carrying ignores and markdownlint rule settings (always merged onto the base).

## 2026-10-28

- Changed — configuration map: per-glob markdownlint rule settings live under one per-file entry keyed by glob.

## 2026-10-27

- Added — initial skill: run/verify workflow, exit-code contract, configuration map, runtime cache handling, and the findings an agent meets in practice.
