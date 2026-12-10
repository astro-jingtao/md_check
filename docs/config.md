# Configuration reference

Everything `.md-check.toml` can carry. md-check looks for the file in the working directory and each ancestor (an explicit `--config FILE` overrides the search); CLI flags win over the file, built-in defaults fill the rest. A file that is not valid TOML, carries an unknown section or key, or holds a value outside its allowed set stops the run with exit code 2 and the reason — no silently ignored settings.

The schema has four top-level sections. `[runtime]` configures the npm tool cache; `[format]` configures `mdc format`; `[global]` holds the check settings every document runs under — one sub-table per rule family (`render`, `reference`, `content`, `markdownlint`), `files` for document discovery, and `lint` for the rule handling every family's findings pass through; `[per-file."<glob>"]` re-scopes those settings to the files a glob selects.

Each key below is listed with its default, its allowed values — one line per spelling, with what it means — and its notes. These entries are generated from the configuration table the reader validates against (`md_check.schema`): a documented default is the value an absent key takes, and a documented spelling is one the file accepts. The table is data, not code — `src/md_check/schema/keys.toml` in the package, next to `markdownlint.toml`, the rule set exported from the markdownlint library at its pinned version; regenerate the entries with `python -m md_check.schema` after editing it. `[global.markdownlint]` is the exception — its keys are markdownlint's own and are described in prose.

A complete, commented example lives in [md-check.example.toml](md-check.example.toml).

```toml
[runtime]
auto_download = true
npm_registry = ""            # e.g. https://registry.npmmirror.com
proxy = ""                   # e.g. http://127.0.0.1:10800

[format]
not_format = []              # vetoes fixes by rule pattern; "markdownlint" skips every markdownlint fixer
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
read_encodings = ["utf-8"]     # the default read chain itself: a mark-less file is strict UTF-8

[global.content.frontmatter]
format = "yaml"              # yaml | toml | json
required = ["title"]

[[global.content.required_titles]]
title = "Usage"
level = 2
parent = "Guide"

[global.lint]
select = ["all"]             # rule handling for every rule, md-check's and markdownlint's
ignore = ["MD024"]

[global.lint.severity]
"reference.anchor-missing" = "error"

[global.markdownlint]
MD013 = { line_length = 100 }

[per-file."docs/legacy/*.md".lint]
ignore = ["MD013", "content.forbidden-word"]

[per-file."CHANGELOG.md".markdownlint]
MD013 = { line_length = 120 }

[per-file."docs/guides/*.md".content]
required_titles = [{ title = "Usage", level = 2 }]
```

## `[runtime]` — npm tool cache

The `MD_CHECK_CACHE` environment variable moves the cache directory (`mdc runtime status` shows it).

<!-- md-check:keys runtime -->

- **`auto_download`**
  - default: `true`
  - allowed values
    - `true` — missing npm packages (markdownlint, KaTeX, Mermaid) install into the user cache on first use
    - `false` — a missing package stops the run with exit code 2 and a fix hint — the same as `--no-runtime-download`
  - `mdc runtime ensure` pre-populates the cache before a run needs it.
- **`npm_registry`**
  - default: `""`
  - allowed values
    - `""` — npm's default registry
    - `<url>` — a registry mirror, for example `https://registry.npmmirror.com`
- **`proxy`**
  - default: `""`
  - allowed values
    - `""` — no proxy
    - `<url>` — an npm proxy, for example `http://127.0.0.1:10800`

<!-- /md-check:keys -->

## `[format]` — format flow

Format is the write side of check: what it fixes is a subset of what check reports, never more. A rule the effective check selection filters out — `select`, `ignore`, per-file sections included — is never fixed, whatever this section says. Every fix md-check has is on by default; the keys below shape the fix set.

<!-- md-check:keys format -->

- **`would_format`**
  - default: `[]`
  - allowed values
    - `"all"` — every rule; it stands alone in a list
    - `<layer>` — every rule of one layer, named with or without the trailing dot: `render`, `reference`, `markdownlint`, `content`
    - `<layer>.<name>` — one rule by its id, for example `content.forbidden-word`
    - `MD###` — a bare markdownlint rule name: `MD013` is `markdownlint.MD013`
  - Re-enables fixes that are off by default: the markdownlint fixers that rewrite content by design — MD010 (hard tabs become spaces), MD014 (`$` command prompts are stripped), MD044 (proper names are re-spelled).
  - An entry whose fix is off anyway — `not_format` vetoes every markdownlint fix, or the global check selection never reports the rule — prints one warning when `mdc format` starts: the re-enable is dead weight.
- **`not_format`**
  - default: `[]`
  - allowed values
    - `"all"` — every rule; it stands alone in a list
    - `<layer>` — every rule of one layer, named with or without the trailing dot: `render`, `reference`, `markdownlint`, `content`
    - `<layer>.<name>` — one rule by its id, for example `content.forbidden-word`
    - `MD###` — a bare markdownlint rule name: `MD013` is `markdownlint.MD013`
  - Vetoes the fix of each named rule; the check keeps reporting it.
  - `markdownlint` (or `all`) vetoes markdownlint's whole fix phase, `content` the own formatters and the two storage conversions, an exact id one fixer.
- **`max_rounds`**
  - default: `10`
  - allowed values
    - `<integer>` — how often the two fixer families may alternate, at least 1
  - markdownlint's fixers and md-check's own formatters alternate, each pass over the documents the previous pass changed, until a pass changes nothing: a fix by one family can uncover work for the other (MD009 strips the trailing spaces of a hard break, and the two lines left are the wrapped paragraph `content.paragraph-multiline` joins).
  - A document markdownlint leaves alone costs one pass, one that converges two. The cap guards against two fixers that keep undoing each other: when it is reached, each document still changing is named in a stderr warning that lists the rules which changed it in the last round, and keeps its last text.

<!-- /md-check:keys -->

Which rules `mdc format` fixes and which fixes are on by default — the per-rule table for every layer — is [rules.md](rules.md#check-and-format); markdownlint's fixes follow the check selection exactly, including the narrow-select translation documented there.

## `[global.files]` — document discovery

<!-- md-check:keys files -->

- **`exclude`**
  - default: `[]`
  - allowed values
    - `<fnmatch pattern>` — drops a file when the pattern matches its slash-separated path relative to its discovery root — `*` crosses directory boundaries — or any single path component
  - Hidden and build directories (`.git`, `.claude`, `node_modules`, `__pycache__`, …) are never descended into; files passed explicitly on the command line are exempt from every discovery filter.

<!-- /md-check:keys -->

## `[global.render]` — render engines

<!-- md-check:keys render -->

- **`math_engine`**
  - default: `true`
  - allowed values
    - `true` — the KaTeX engine runs: `render.math-katex` compiles every formula
    - `false` — the engine stops; the render layer's built-in rules keep running
  - An engine that is enabled but cannot be made available aborts the run with exit code 2 — never a silent skip.
- **`mermaid_engine`**
  - default: `true`
  - allowed values
    - `true` — the Mermaid engine runs: `render.mermaid-syntax` parses every `mermaid` fence
    - `false` — the engine stops; the render layer's built-in rules keep running
  - An engine that is enabled but cannot be made available aborts the run with exit code 2 — never a silent skip.
- **`latex_delimiters`**
  - default: `"forbid"`
  - allowed values
    - `"parse"` — the delimiters are math: shape-checked by `render.latex-delimiters`, compiled by KaTeX
    - `"ignore"` — the delimiters are plain text: no shape check, no compilation
    - `"forbid"` — every real occurrence of `\(`, `\)`, `\[`, `\]` is an error; write `$…$` or `$$…$$` instead
  - Most Markdown readers do not render `\(…\)` as math, which is why the default forbids the delimiters.
- **`math_allow_space`**
  - default: `false`
  - allowed values
    - `false` — whitespace right after an opening `$` or right before a closing `$` fails the pair — it renders as literal dollars
    - `true` — space-padded `$` pairs are math
- **`math_allow_digits`**
  - default: `false`
  - allowed values
    - `false` — a digit touching either delimiter fails the pair — currency like `5$` and `$3` never starts math
    - `true` — digit-adjacent `$` pairs are math
- **`math_inline_double_dollar`**
  - default: `"display"`
  - allowed values
    - `"display"` — an inline `$$…$$` is one display-math formula: compiled by KaTeX in display mode, masked whole, invisible to the `$$` delimiter count
    - `"single"` — single dollars are paired instead, so `$$x$$` is a literal `$`, the math `x`, and another literal `$`
  - Under either mode a double pair that fails the grammar falls back to the single-dollar attempt.

<!-- /md-check:keys -->

## `[global.reference]` — URL checks

<!-- md-check:keys reference -->

- **`url_check`**
  - default: `true`
  - allowed values
    - `true` — http(s) links are fetched: `reference.url-unreachable` runs
    - `false` — no link is fetched; the built-in reference rules keep running
- **`url.timeout_ms`**
  - default: `10000`
  - allowed values
    - `<integer>` — each request's bound, in milliseconds
- **`url.methods`**
  - default: `["head", "get"]`
  - allowed values
    - `"head"` — an HTTP HEAD request
    - `"get"` — an HTTP GET request
  - The methods are tried in order; a HEAD answered 404, 405, or 501 falls through to the next. The list is not empty.

<!-- /md-check:keys -->

## `[global.content]` — project content rules

The storage keys govern one stage of the flow each. `read_encodings` says how md-check **reads** a file; `encoding` and `line_ending` say what every document is **expected** to be stored in; whether `mdc format` **fixes** a flagged file is `[format]`'s decision — on by default, `not_format` vetoes it. A conversion a convention asks for gets its own line in the preview: `would reformat` under `--check`; under `--diff` the change in words (`<file>: gbk, crlf line endings -> utf-8, lf line endings`) above the patch; its `storage` field under `--json` ([cli.md](cli.md)).

<!-- md-check:keys content -->

- **`forbidden_words`**
  - default: `[]`
  - allowed values
    - `<word>` — one literal word, banned everywhere, default finding text
    - `{ words = […] }` — a group of literal words, sharing the scope and the message below
    - `{ re = […] }` — a group of Python `re` sources — TOML literal strings recommended: `['TODO-\d+']`; validated at config load
    - `{ languages = […] }` — a group of language entries — `EN`, `!EN`, `(EN+ZH)`, `!(EN+ZH)`: the characters a language's writing uses, banned, or with a leading `!` everything outside the presets named; presets: EN, ZH
  - A group table carries at least one of `words`, `re`, and `languages`; its other keys are `title` — bans the group only inside the sections under headings with that exact text, nested sections included — and `message` — replaces the default finding text for the group's matches.
  - Words match case-sensitively and unanchored (`TODO` also matches `TODOS`); a pattern opts out inline with `(?i)`. A language entry matches a run of adjacent characters — one finding per run — and never bans a space or a tab; a character that prints as blank is named by its code point (`<U+00A0>`).
  - Scanned: prose lines and the visible HTML block lines. Excluded: fenced and indented code, code spans, math (display and inline), a closed frontmatter block, and opaque HTML blocks (script/style/textarea bodies, comments, declarations, processing instructions, CDATA). The rule is `content.forbidden-word`.
- **`alt_min_length`**
  - default: `0`
  - allowed values
    - `<integer>` — the fewest characters an image's alt text may hold, at least 0
  - `0` disables the alt-length check (`content.image-alt-short`); markdownlint's MD045 covers only an absent alt.
- **`cjk_latin_spacing`**
  - default: `true`
  - allowed values
    - `true` — CJK text meeting Latin letters or digits without exactly one space between them is flagged (`content.cjk-latin-spacing`) and `mdc format` applies the fixes
    - `false` — the spacing rule does not run
  - Documents without CJK text are never touched.
- **`directive_misplaced`**
  - default: `true`
  - allowed values
    - `true` — a rendered `md-check-disable-file` comment below the top of the document body, where it suppresses nothing, is flagged (`content.directive-misplaced`)
    - `false` — the misplaced-directive rule does not run
- **`paragraph_multiline`**
  - default: `false`
  - allowed values
    - `true` — a paragraph written over more than one source line is flagged (`content.paragraph-multiline`) and `mdc format` puts it on one line, a hard line break keeping its line
    - `false` — wrapped paragraphs are not flagged
  - It contradicts markdownlint's MD013: turn MD013 off when this is on.
- **`frontmatter.format`**
  - default: `"yaml"`
  - allowed values
    - `"yaml"` — blocks open and close with `---`
    - `"toml"` — blocks open and close with `+++`
    - `"json"` — blocks open and close with `---` around a JSON body
  - A block in another dialect is flagged under `content.frontmatter-dialect` and `mdc format` rewrites it in the declared one; a block already valid in it is never rewritten.
- **`frontmatter.required`**
  - default: `[]`
  - allowed values
    - `["<key>", …]` — keys a frontmatter block must carry
  - Checked only when the document has frontmatter.
- **`required_titles`**
  - default: `[]`
  - allowed values
    - `{ title = "…", level = N, parent = "…" }` — one heading every document must carry: `title` is the heading text, `level` (optional) the exact heading level 1-6, `parent` (optional) the text of a heading this one must nest under, transitively
  - An array of tables: `[[global.content.required_titles]]`. A requirement is met when any one heading with the text satisfies every constraint; the empty list runs no check. The rule is `content.required-title`.
- **`encoding`**
  - default: `"*"`
  - allowed values
    - `"*"` — any encoding; each file keeps the encoding it was read with and the rule reports nothing
    - `<codec>` — the encoding every document is stored in, by Python codec name: `utf-8`, `gbk`, `shift_jis`, `cp1252`, … — the plain name is the mark-less spelling
    - `<codec>-bom` — the marked form of a UTF codec: `utf-8-bom`, `utf-16-le-bom`, `utf-32-be-bom` — a convention of its own next to the plain name
  - A document conforms when md-check can read it as that encoding — its bytes decode in the codec without error, carrying the mark the spelling names — judged byte-exactly: the file's bytes are that mark plus its text re-encoded in the codec. A pure-ASCII file conforms to every ASCII-superset encoding.
  - Anything else is flagged under `content.encoding-mismatch` and `mdc format` writes it the declared way — a file `read_encodings` read in another codec is transcoded — unless `not_format` vetoes the fix.
  - Codecs carrying the mark inside themselves (`utf-8-sig`, `utf-16`, `utf-32`) are rejected: name the byte order and the mark. Aliases are normalized (`GBK` is `gbk`).
- **`line_ending`**
  - default: `"*"`
  - allowed values
    - `"*"` — any line ending; each file keeps its own and the rule reports nothing
    - `"lf"` — every line ends with `\n`
    - `"crlf"` — every line ends with `\r\n`
    - `"cr"` — every line ends with `\r`
    - `"git"` — the line ending git gives the file in the working tree: the file's `eol` attribute, else its `text` attribute with `core.eol`, else `core.autocrlf` — where git converts nothing, any line ending is accepted, as under `"*"`
  - A document whose lines end in anything else, a mixed file included, is flagged under `content.line-ending-mismatch`, and `mdc format` writes every line of it this way unless `not_format` vetoes the fix. A document with no line break at all has none to judge.
- **`read_encodings`**
  - default: `["utf-8"]`
  - allowed values
    - `["<codec>", …]` — the codecs a file without a byte-order mark is tried with, in order; the first strict decode that yields no NUL character reads it
  - The byte-order mark comes first under every configuration and is not part of this list: a file opening with one is read under its mark's codec alone (`EF BB BF` UTF-8, `FF FE` UTF-16 LE, `FE FF` UTF-16 BE, `FF FE 00 00` UTF-32 LE, `00 00 FE FF` UTF-32 BE). The default list is exactly the configuration `read_encodings = ["utf-8"]`: a mark-less file is strict UTF-8 unless the list says otherwise.
  - A file no listed codec reads is undecodable — one warning on stderr as it is read, never rewritten; under a declared `encoding` it is flagged too.
  - A legacy encoding carries no mark, so md-check cannot recognize it: declare it — `["utf-8", "gbk"]` reads a GBK tree, `["utf-8", "utf-16-le"]` mark-less UTF-16, which the default list deliberately does not guess. The list is a declaration, not a detector: order decides where codecs overlap (`latin-1` never fails, so it belongs last).
  - The list is not empty; entries are text-encoding names. `utf-8-sig`, `utf-16`, `utf-32`, and `-bom` spellings are rejected here — the mark is recognized before the list is consulted.

<!-- /md-check:keys -->

## `[global.lint]` — rule handling

Lint is md-check's whole check, so this section handles every rule — md-check's own and markdownlint's alike. It holds no switch for one rule family: markdownlint is turned off like any family, by ignoring its layer (`ignore = ["markdownlint"]`, or `--no-markdownlint` for one run).

<!-- md-check:keys lint -->

- **`select`**
  - default: `["all"]`
  - allowed values
    - `"all"` — every rule; it stands alone in a list
    - `<layer>` — every rule of one layer, named with or without the trailing dot: `render`, `reference`, `markdownlint`, `content`
    - `<layer>.<name>` — one rule by its id, for example `content.forbidden-word`
    - `MD###` — a bare markdownlint rule name: `MD013` is `markdownlint.MD013`
  - A rule runs only when a select pattern admits it.
  - When the selection cannot admit any markdownlint rule, markdownlint is not run at all: `ignore = ["markdownlint"]` or `select = ["content"]` never starts it.
- **`ignore`**
  - default: `[]`
  - allowed values
    - `"all"` — every rule; it stands alone in a list
    - `<layer>` — every rule of one layer, named with or without the trailing dot: `render`, `reference`, `markdownlint`, `content`
    - `<layer>.<name>` — one rule by its id, for example `content.forbidden-word`
    - `MD###` — a bare markdownlint rule name: `MD013` is `markdownlint.MD013`
  - A rule the selection admits and an ignore pattern matches does not run. Disabling a rule is `ignore`, never a severity value.
- **`severity`**
  - default: `{  }`
  - allowed values
    - `"<rule id>" = "error"` — the rule's findings fail the run: any error finding makes the exit code 1
    - `"<rule id>" = "warn"` — the rule's findings are worth a look; the run still exits 0
    - `"<rule id>" = "info"` — the rule's findings are informational
  - A table: each key is a rule id, md-check's own or markdownlint's; there is no `off` value.
  - markdownlint findings default to `warn` — a convention violation is not a delivery defect until the project says so; md-check's own rules start at the severity [rules.md](rules.md) states for each.

<!-- /md-check:keys -->

A **rule pattern** is an exact id (`content.forbidden-word`), a bare markdownlint name (`MD013`, matching `markdownlint.MD013`), or a layer prefix (`content` or `content.`, matching every content rule). A pattern with a dot must open with a real layer name — `lintt.MD013`, and the retired `lint.MD013`, are configuration errors naming the layers that exist, never silently dead patterns. markdownlint's rules form the layer named `markdownlint` — the prefix their ids carry (`markdownlint.MD013`). A severity key is a full rule id: the re-leveling looks findings up by the id they carry, so a bare name would re-level nothing and is rejected.

## `[global.markdownlint]` — markdownlint rule settings

markdownlint is one rule set next to md-check's own, and this is its section, parallel to `[global.render]` or `[global.content]`: markdownlint's own settings, written as TOML and handed to the library verbatim.

- Rule settings sit at the top level: a rule id is a key — `MD013 = false` disables the rule — and a rule's options nest under its id (`[global.markdownlint.MD013] line_length = 100`).
- `default` is markdownlint's switch for every rule the table does not name: `true` (what an absent key means) leaves them enabled, `false` turns them all off until a setting enables one (`MD047 = true`). A rule named in the table is never subject to `default` — its own setting decides.
- `extends` names another markdownlint configuration file — JSON or JSONC, its path relative to the .md-check.toml — whose settings come under this table's: a key this table sets replaces the extended file's setting for that key, and a key only the extended file sets applies as written. It is how several repositories share one rules file (`extends = "markdownlint.jsonc"`) while each keeps its exceptions here.
- `customRules` — module references (paths or package names) to custom rule modules. A custom rule must declare a parser (`"micromark"`) — markdownlint's rules parse with micromark, and rules written for markdown-it (parser undefined) are not supported: they stop the markdownlint run with a visible error.
- `modulePaths` — extra directories module references resolve from.

Front matter needs no key: markdownlint's built-in default strips the `---`, `+++`, and `{`…`}` block shapes md-check itself detects (driven by `[global.content.frontmatter] format`), so front matter is never linted as Markdown.

Keys steering file discovery, fixing, per-file patching, inline comments, or front-matter matching are rejected with the md-check job that owns them: `fix` (fixing belongs to `mdc format`), `globs` and `ignores` (file selection belongs to `[global.files]`), `overrides` (per-glob rule settings belong in `[per-file."<glob>".markdownlint]`), `noInlineConfig` (md-check always runs inline comments off — suppression is the `md-check-` directive family, and markdownlint's own comments are inert), `frontMatter` (the built-in default already covers the block shapes md-check detects). So is `config` — nothing nests under it, the rule settings sit directly in the table. Every other key is a rule's setting and reaches markdownlint as written, and a key that names no rule, rule alias, or rule tag stops the run with exit 2 once the rules are loaded — markdownlint would ignore it, so a misspelled id (`MD01`) would disable nothing and report nothing; the error names the rules one edit away (`'MD13' names no rule, alias, or tag — did you mean MD013?`; `'MD01'` names twelve), and a key of the retired markdownlint-cli2 wrapper (`noBanner`, `outputFormatters`, …) is such a key. The check covers the `[per-file]` tables and the `extends` file as well. Values must be JSON-representable (TOML dates are not).

Relative paths (`extends`, `customRules`, `modulePaths`) resolve against the directory of the .md-check.toml — also the anchor module references resolve from at lint time. This table is the rule set's one configuration source: `.markdownlint*` files are not read. A leftover file from an earlier setup that did read them is still detected (each document's ancestor chain, no further than the configuration root) and announced — one warning per distinct file, naming the migration path: move its rule settings into `[global.markdownlint]` and `[per-file."<glob>".markdownlint]` sections. A project run by md-check should carry no `.markdownlint*` at all.

## `[per-file."<glob>".<area>]` — per-glob settings

Each section carries any of the five check areas — `render`, `reference`, `content`, `lint`, `markdownlint` — with the same keys and validation as its `[global.<area>]` counterpart: every key documented above for those areas is accepted here with the same allowed values, and an absent key keeps the global value. `files` selects the documents themselves and cannot be scoped.

```toml
[per-file."docs/legacy/*.md".lint]
ignore = ["MD013", "content.forbidden-word"]     # silence these rules here

[per-file."CHANGELOG.md".markdownlint]           # markdownlint rule settings here
MD013 = { line_length = 120 }                    # markdownlint checks line length at 120 here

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
- **`lint`** — `select` and severity rule ids set here replace the global value for the matching files; `ignore` patterns add to the global list (`ignore = ["markdownlint"]` keeps the files out of the markdownlint run entirely).
- **`markdownlint`** — a rule-settings table carrying the keys `[global.markdownlint]` configures rules with (`customRules` and `modulePaths` load code for the whole run and exist only there). A rule id set here replaces the global setting of that id for the matching files only: change a rule's parameters, enable a rule the global table disabled, or disable one it enabled (set the id to `false`). There is no replace mode — the global table always applies underneath.

Every section whose glob matches a file contributes — there is no first-match rule. For scalar keys and tables, a later section's setting replaces an earlier one's; `ignore` patterns accumulate; `markdownlint` rule settings replace one another per rule id. A glob matches a finding's file when it fnmatches any spelling of the path: as md-check displays it (POSIX-normalized), absolute, or relative to the working directory. `*` crosses `/`, as in `[global.files] exclude` — `docs/*.md` also matches `docs/deep/a.md`.
