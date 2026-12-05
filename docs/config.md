# Configuration reference

Everything `.md-check.toml` can carry. md-check looks for the file in the working directory and each ancestor (an explicit `--config FILE` overrides the search); CLI flags win over the file, built-in defaults fill the rest. A file that is not valid TOML, carries an unknown section or key, or holds a value outside its allowed set stops the run with exit code 2 and the reason — no silently ignored settings.

The schema has four top-level sections. `[runtime]` configures the npm tool cache; `[format]` configures `mdc format`; `[global]` holds the check settings every document runs under, one sub-table per check area (`files`, `render`, `reference`, `content`, `lint`); `[per-file."<glob>"]` re-scopes those settings to the files a glob selects.

A complete, commented example lives in [md-check.example.toml](md-check.example.toml).

```toml
[runtime]
auto_download = true
npm_registry = ""            # e.g. https://registry.npmmirror.com
proxy = ""                   # e.g. http://127.0.0.1:10800

[format]
not_format = []              # vetoes fixes by rule pattern; "lint" skips every markdownlint fixer
would_format = []            # re-enables the fix-off content rewriters (MD010, MD014, MD044)
max_rounds = 10              # cap on the fixer/own-formatter alternation per run

[global.files]
exclude = ["inbox"]

[global.render]
math_engine = true           # false stops the KaTeX engine only
mermaid_engine = true        # false stops the Mermaid engine only
math_inline_double_dollar = "display" # how an inline $$…$$ decodes: display | single

[global.reference]
url_check = true             # false stops URL reachability checks

[global.reference.url]
timeout_ms = 10000
methods = ["head", "get"]

[global.content]
forbidden_words = ["TODO", "FIXME"]
alt_min_length = 0
encoding = "*"                 # any encoding; "utf-8" or "utf-16-le-bom" flags (and format stores) files not in it
line_ending = "*"              # any line ending; "lf", "crlf", or "cr" flags (and format writes) files not that way
read_encodings = ["utf-8"]     # codecs a mark-less file is tried with, in order

[global.content.frontmatter]
format = "yaml"              # yaml | toml | json
required = ["title"]

[[global.content.required_titles]]
title = "Usage"
level = 2
parent = "Guide"

[global.lint]
enabled = true               # false stops markdownlint entirely
select = ["all"]
ignore = ["MD024"]

[global.lint.severity]
"reference.anchor-missing" = "error"

[global.lint.markdownlint.config]
MD013 = { line_length = 100 }

[per-file."docs/legacy/*.md".lint]
ignore = ["MD013", "content.forbidden-word"]

[per-file."CHANGELOG.md".lint.markdownlint]
MD013 = { line_length = 120 }

[per-file."docs/guides/*.md".content]
required_titles = [{ title = "Usage", level = 2 }]
```

## `[runtime]` — npm tool cache

`auto_download` (default `true`) installs missing npm packages (markdownlint, KaTeX, Mermaid) into the user cache on first use; `false` (or `--no-runtime-download`) makes a missing package stop the run. `npm_registry` and `proxy` pass through to npm for mirror and proxy setups. The `MD_CHECK_CACHE` environment variable moves the cache directory (`mdc runtime status` shows it); `mdc runtime ensure` pre-populates it.

## `[format]` — format flow

Format is the write side of check: what it fixes is a subset of what check reports, never more. A rule the effective check selection filters out — `enabled`, `select`, `ignore`, per-file sections included — is never fixed, whatever this section says. On top of that, two rule-pattern lists shape the fix set — every fix md-check has is on by default:

- `not_format` (default `[]`) — rule patterns whose fixes are vetoed; the check keeps reporting them. `lint` (or `all`) vetoes markdownlint's whole fix phase — the one switch that turns markdownlint's fixers off — `content` the own formatters and the two storage conversions, an exact id one fixer.
- `would_format` (default `[]`) — rule patterns re-enabling fixes that are off by default.
- `max_rounds` (integer >= 1, default `10`) — how often markdownlint's fixers and md-check's own formatters may alternate over the documents of a run. A fix by one family can uncover work for the other (MD009 strips the trailing spaces of a hard break; the two lines left are the wrapped paragraph `content.paragraph-multiline` joins), so each pass runs over the documents the previous pass changed until a pass changes nothing — a document markdownlint leaves alone costs one pass, one that converges two. The cap is a guard against two fixers that keep undoing each other (a custom rule can do that): when it is reached, each document still changing is named in a stderr warning and keeps its last text.

A `would_format` pattern that cannot deliver — the named rule's fix is off anyway because `not_format` vetoes every lint fix, the lint layer is off, or the global check selection (`select`/`ignore`) never reports the rule — prints one warning per dead rule when `mdc format` starts, since the re-enable is then dead weight and almost certainly a configuration mistake. Per-file selections shape individual files legitimately and never trigger the warning.

Which rules `mdc format` fixes and which fixes are on by default — the per-rule table for every layer — is [rules.md](rules.md#check-and-format); markdownlint's fixes follow the check selection exactly, including the narrow-select translation documented there.

## `[global.files]` — document discovery

`exclude` holds fnmatch patterns. A pattern drops a file when it matches the file's slash-separated path relative to its discovery root (`*` crosses directory boundaries) or any single path component. Hidden and build directories (`.git`, `.claude`, `node_modules`, `__pycache__`, …) are never descended into during directory discovery; files passed explicitly on the command line are exempt from every discovery filter.

## `[global.render]` — render engines

`math_engine` and `mermaid_engine` (booleans, default `true`) enable the KaTeX and Mermaid engines. `false` stops that engine's rules only — the layer's built-in rules keep running — and an engine that is enabled but cannot be made available aborts the run (exit 2), never a silent skip.

`latex_delimiters` (`parse` | `ignore` | `forbid`, default `forbid`) picks how `\(`/`\[` delimiters and their closers are treated — most Markdown readers do not render `\(…\)` as math. `parse` treats them as math (shape-checked by `render.latex-delimiters`, compiled by KaTeX); `ignore` treats them as plain text; `forbid` makes every occurrence an error.

Three keys shape the inline `$` pairing grammar:

- `math_allow_space` (boolean, default `false`) — when false, whitespace right after an opening `$` or right before a closing `$` fails the pair (the pair renders as literal dollars). `true` admits space-padded pairs.
- `math_allow_digits` (boolean, default `false`) — when false, a digit touching either delimiter fails the pair (currency like `5$` and `$3` never starts math). `true` admits digit-adjacent pairs.
- `math_inline_double_dollar` (`display` | `single`, default `display`) — how an inline `$$…$$` decodes. `display` takes the whole `$$…$$` as one display-math formula — compiled by KaTeX in display mode, masked whole, and invisible to the `$$` delimiter count; `single` pairs single dollars instead, so `$$x$$` is a literal `$`, the math `x`, and another literal `$`. Under either mode a double pair that fails the grammar falls back to the single-dollar attempt.

## `[global.reference]` — URL checks

`url_check` (boolean, default `true`) enables the http(s) reachability check; the layer's built-in reference rules always run.

`[global.reference.url] timeout_ms` (default `10000`) bounds each request; `methods` (default `["head", "get"]`, both spellings allowed, list non-empty) is tried in order — a HEAD answered 404/405/501 falls through to GET.

## `[global.content]` — project content rules

- `forbidden_words` — words and regular expressions flagged in prose; matching is case-sensitive and unanchored (`TODO` also matches `TODOS`; a pattern opts out inline with `(?i)`). Code blocks, code spans, math (display and inline), frontmatter, and opaque HTML blocks (script/style/textarea bodies, comments, declarations, processing instructions, CDATA) are excluded; the visible HTML block lines (`<div>`-wrapped bodies, standalone tags) are scanned. An entry is a plain string (one word, banned everywhere, default finding text `forbidden word '<word>'`) or a table `{ words = [...], re = [...], title = "...", message = "..." }`: at least one of `words` (literal words) and `re` (Python `re` sources, TOML literal strings recommended: `['TODO-\d+']`; validated at config load) must be present and non-empty; `title` (optional) bans the group only inside the sections under headings with that exact text — every heading sharing the text, nested deeper sections included; `message` (optional) replaces the default finding text (`forbidden pattern '<re>' matched '<match>'` for patterns) for every match in the group.
- `alt_min_length` — integer >= 0; `0` (the default) disables the alt-length check.
- `cjk_latin_spacing` — boolean, default `true`: flag CJK text meeting Latin letters or digits without exactly one space between them (rule `content.cjk-latin-spacing`); `mdc format` applies the fixes. Documents without CJK text are never touched.
- `directive_misplaced` — boolean, default `true`: flag a rendered `md-check-disable-file` comment below the top of the document body, where it suppresses nothing (rule `content.directive-misplaced`).
- `paragraph_multiline` — boolean, default `false`: flag a paragraph written over more than one source line (rule `content.paragraph-multiline`), and let `mdc format` join the lines — one paragraph on one line, a hard line break (two trailing spaces or a backslash) keeping its line. A writing style that contradicts markdownlint's MD013: turn MD013 off when this is on.
- `frontmatter.format` — the dialect a project's frontmatter blocks are written in: `yaml` (the default; `---` … `---`), `toml` (`+++` … `+++`), or `json` (`---` … `---` with a JSON body). A block written in another dialect is detected and flagged under `content.frontmatter-dialect`, and `mdc format` rewrites it in the declared dialect; a block already valid in it is never rewritten.
- `frontmatter.required` — list of keys a frontmatter block must carry; checked only when the document has frontmatter.
- `required_titles` — array of tables (`[[global.content.required_titles]]`): `title` (required, the heading text), `level` (optional, exact heading level 1-6), `parent` (optional, the text of a heading this one must nest under — transitively). A requirement is met when any one heading with the text satisfies every constraint; the empty list runs no check.
- `encoding` — the encoding every document of the project is stored in. `*` (the default) accepts any encoding: the rule reports nothing and each file keeps the encoding it was read with. Any other value is a Python text encoding — `utf-8`, `gbk`, `shift_jis`, `cp1252`, … — spelled by its codec name, with `-bom` appended for the marked form of a UTF codec (`utf-8-bom`, `utf-16-le-bom`); the plain name is the mark-less spelling, so `utf-16-le` and `utf-16-le-bom` are two different conventions. Codecs that carry the mark inside themselves (`utf-8-sig`, `utf-16`, `utf-32`) are rejected — name the byte order and the mark explicitly; aliases are accepted and normalized (`GBK` is `gbk`, `latin-1` is `iso8859-1`). A document conforms when its bytes are exactly the mark plus its text in that codec, line endings as stored — a pure-ASCII file conforms to every ASCII-superset encoding at once. Flag a document stored otherwise, or one whose bytes md-check cannot decode, under `content.encoding-mismatch`. The key is the check's convention; whether `mdc format` acts on the finding is `[format]`'s decision — on by default, `not_format = ["content.encoding-mismatch"]` keeps every file as stored — and a flagged file whose text the codec cannot carry is left as written with a warning.
- `line_ending` — the line ending every document of the project is written with: `lf`, `crlf`, or `cr`; `*` (the default) accepts any, the rule reports nothing, and each file keeps its own line ending. Flag a document whose lines end in anything else, a mixed file included, under `content.line-ending-mismatch`, and let `mdc format` write every line of it this way — unless `not_format` vetoes the rule's fix, which is on by default.
- `read_encodings` — how md-check *reads* a file, independent of what `encoding` expects it to be: the codecs a file without a byte-order mark is tried with, in order; the first strict decode that yields no NUL character reads the file (a Markdown document never carries a NUL — mark-less UTF-16 read as UTF-8 shows exactly that). Default `["utf-8"]`: a byte-order mark names its codec first and unconditionally, UTF-8 covers everything else, and a file that is neither is undecodable — flagged under `encoding` when a convention is declared, warned about on stderr, never rewritten. A legacy encoding carries no mark, so md-check cannot find it on its own: declare it, `["utf-8", "gbk"]` for a GBK tree, `["utf-8", "utf-16-le"]` for mark-less UTF-16 (which the default chain deliberately does not guess — a double-byte legacy file of even length decodes as UTF-16 garbage). Under a declared `encoding`, a file read through the chain in another codec is a mismatch like any other and `mdc format` converts (transcodes) it. The chain is a declaration, not a detector: order decides where codecs overlap — `latin-1` never fails, so it belongs last — and most double-byte sequences of one CJK encoding decode under another as mojibake. Non-empty; each entry a text encoding's name (`utf-8-sig`, `utf-16`, `-bom` spellings rejected: the mark is recognized before the list is consulted). Per file it replaces the global list: `[per-file."legacy/*.md".content] read_encodings = ["gbk"]`.

## `[global.lint]` — markdownlint and rule handling

- **`enabled`** (boolean, default `true`) — `false` stops markdownlint entirely (same as `--no-lint`); findings from it never appear.
- **`select`** — list of rule patterns admitting rules; default `["all"]`, alone and not combinable with other patterns. A rule runs only when a select pattern admits it.
- **`ignore`** — list of rule patterns vetoing rules, subtracted from the selection. Disabling a rule is `ignore`, never a severity value.
- **`[global.lint.severity]`** — any rule id mapped to `error`, `warn`, or `info` re-levels its findings; there is no `off` value. Lint findings default to `warn`, everything else to its provider default.

A **rule pattern** is an exact id (`content.forbidden-word`), a bare markdownlint name (`MD013`, matching `lint.MD013`), or a layer prefix (`content` or `content.`, matching every content rule). When the selection cannot admit any rule of a layer, markdownlint is not run at all — `select = ["content"]` never starts it.

### `[global.lint.markdownlint]` — embedded markdownlint settings

The table is markdownlint settings written as TOML, handed to the markdownlint library verbatim. Allowed keys — everything the lint run reads for semantics:

- `config` — the rule settings: rule ids at this level, a rule's options nested under its id, `extends` referencing a rules file (JSON or JSONC; its settings merge under these).
- `customRules` — module references (paths or package names) to custom rule modules. A custom rule must declare a parser (`"micromark"`) — markdownlint's rules parse with micromark, and rules written for markdown-it (parser undefined) are not supported: they stop the lint run with a visible error.
- `modulePaths` — extra directories module references resolve from.

Front matter needs no key: markdownlint's built-in default strips the `---`, `+++`, and `{`…`}` block shapes md-check itself detects (driven by `[global.content.frontmatter] format`), so front matter is never linted as Markdown.

Keys steering file discovery, fixing, per-file patching, inline comments, or front-matter matching are rejected with the md-check job that owns them: `fix` (fixing belongs to `mdc format`), `globs` and `ignores` (file selection belongs to `[global.files]`), `overrides` (per-glob rule settings belong in `[per-file."<glob>".lint.markdownlint]`), `noInlineConfig` (md-check always runs inline comments off — suppression is the `md-check-` directive family, and markdownlint's own comments are inert), `frontMatter` (the built-in default already covers the block shapes md-check detects). Unknown keys are a configuration error — markdownlint itself ignores them silently, so md-check is the typo net. Values must be JSON-representable (TOML dates are not).

Relative paths (`config.extends`, `customRules`, `modulePaths`) resolve against the directory of the .md-check.toml — also the anchor module references resolve from at lint time. This table is the lint layer's one configuration source: `.markdownlint*` files are not read. A leftover file from an earlier setup that did read them is still detected (each document's ancestor chain, no further than the configuration root) and announced — one warning per distinct file, naming the migration path: move its rule settings into `[global.lint.markdownlint]` or `[per-file]` sections. A project run by md-check should carry no `.markdownlint*` at all.

## `[per-file."<glob>".<area>]` — per-glob settings

Each section carries any of the four check areas — `render`, `reference`, `content`, `lint` — with the same keys and validation as its `[global.<area>]` counterpart (`files` selects the documents themselves and cannot be scoped):

```toml
[per-file."docs/legacy/*.md".lint]
ignore = ["MD013", "content.forbidden-word"]     # silence these rules here

[per-file."CHANGELOG.md".lint.markdownlint]      # markdownlint rule settings here
MD013 = { line_length = 120 }                    # only these files lint at 120

[per-file."docs/guides/*.md".content]            # content rules for these files
required_titles = [{ title = "Usage", level = 2 }]
forbidden_words = ["WIP"]

[per-file."CHANGELOG.md".reference]
url_check = false                                # skip URL checks for old releases

[per-file."inbox/*.md".render]
math_engine = false                              # skip KaTeX for these files
```

Semantics, area by area:

- **`render` / `reference`** — a key set here replaces the global value for the matching files, so an engine can be off everywhere except one subtree, or on everywhere except one. A per-file enabled engine still obeys the no-degradation contract: its npm packages are ensured before checking starts.
- **`content`** — each key set here replaces the global value for the matching files, so `required_titles` can demand headings only these files need, a legacy directory can keep its own storage convention (`[per-file."docs/legacy/*.md".content] line_ending = "crlf"`), and it can be read its own way (`read_encodings = ["utf-8", "gbk"]`).
- **`lint`** — `enabled`, `select`, and severity rule ids set here replace the global value for the matching files (`enabled = false` keeps the files out of the markdownlint run entirely); `ignore` patterns add to the global list; `markdownlint` is a table of markdownlint rule settings — the same shape as `[global.lint.markdownlint.config]` — layered *onto* that base table for the matching files only: change a rule's parameters, enable a rule the base disabled, or disable one it enabled (set the id to `false`). There is no replace mode — the base table always applies.

Every section whose glob matches a file contributes — there is no first-match rule. For scalar keys and tables, a later section's setting replaces an earlier one's; `ignore` patterns accumulate; `markdownlint` rule-settings tables merge per rule id. A glob matches a finding's file when it fnmatches any spelling of the path: as md-check displays it (POSIX-normalized), absolute, or relative to the working directory. `*` crosses `/`, as in `[global.files] exclude` — `docs/*.md` also matches `docs/deep/a.md`.
