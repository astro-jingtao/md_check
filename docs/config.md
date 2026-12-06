# Configuration reference

Everything `.md-check.toml` can carry. md-check looks for the file in the working directory and each ancestor (an explicit `--config FILE` overrides the search); CLI flags win over the file, built-in defaults fill the rest. A file that is not valid TOML, carries an unknown section or key, or holds a value outside its allowed set stops the run with exit code 2 and the reason — no silently ignored settings.

The schema has four top-level sections. `[runtime]` configures the npm tool cache; `[format]` configures `mdc format`; `[global]` holds the check settings every document runs under — one sub-table per rule family (`render`, `reference`, `content`, `markdownlint`), `files` for document discovery, and `lint` for the rule handling every family's findings pass through; `[per-file."<glob>"]` re-scopes those settings to the files a glob selects.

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
read_encodings = ["utf-8"]     # codecs a mark-less file is tried with, in order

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

`auto_download` (default `true`) installs missing npm packages (markdownlint, KaTeX, Mermaid) into the user cache on first use; `false` (or `--no-runtime-download`) makes a missing package stop the run. `npm_registry` and `proxy` pass through to npm for mirror and proxy setups. The `MD_CHECK_CACHE` environment variable moves the cache directory (`mdc runtime status` shows it); `mdc runtime ensure` pre-populates it.

## `[format]` — format flow

Format is the write side of check: what it fixes is a subset of what check reports, never more. A rule the effective check selection filters out — `select`, `ignore`, per-file sections included — is never fixed, whatever this section says. On top of that, two rule-pattern lists shape the fix set — every fix md-check has is on by default:

- `not_format` (default `[]`) — rule patterns whose fixes are vetoed; the check keeps reporting them. `markdownlint` (or `all`) vetoes markdownlint's whole fix phase — the one switch that turns markdownlint's fixers off — `content` the own formatters and the two storage conversions, an exact id one fixer.
- `would_format` (default `[]`) — rule patterns re-enabling fixes that are off by default.
- `max_rounds` (integer >= 1, default `10`) — how often markdownlint's fixers and md-check's own formatters may alternate over the documents of a run. A fix by one family can uncover work for the other (MD009 strips the trailing spaces of a hard break; the two lines left are the wrapped paragraph `content.paragraph-multiline` joins), so each pass runs over the documents the previous pass changed until a pass changes nothing — a document markdownlint leaves alone costs one pass, one that converges two. The cap is a guard against two fixers that keep undoing each other (a custom rule can do that): when it is reached, each document still changing is named in a stderr warning that lists the rules which changed it in the last round (`warning: <file> — formatting did not settle within 10 rounds: <rule> and <rule> kept changing it` — the places to look, and what `not_format` vetoes) and keeps its last text.

A `would_format` pattern that cannot deliver — the named rule's fix is off anyway because `not_format` vetoes every markdownlint fix, or the global check selection (`select`/`ignore`) never reports the rule — prints one warning per dead rule when `mdc format` starts, since the re-enable is then dead weight and almost certainly a configuration mistake. Per-file selections shape individual files legitimately and never trigger the warning.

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

- `forbidden_words` — words and regular expressions flagged in prose, matched case-sensitively and unanchored (`TODO` also matches `TODOS`; a pattern opts out inline with `(?i)`). Code blocks, code spans, math (display and inline), frontmatter, and opaque HTML blocks (script/style/textarea bodies, comments, declarations, processing instructions, CDATA) are excluded; the visible HTML block lines (`<div>`-wrapped bodies, standalone tags) are scanned. An entry is a plain string — one word, banned everywhere, reported as `forbidden word '<word>'` — or a table `{ words = [...], re = [...], title = "...", message = "..." }`: at least one of `words` (literal words) and `re` (Python `re` sources, TOML literal strings recommended: `['TODO-\d+']`; validated at config load) must be non-empty; `title` bans the group only inside the sections under headings with that exact text (every heading sharing the text, nested sections included); `message` replaces the default finding text (`forbidden pattern '<re>' matched '<match>'` for a pattern) for the group's matches.
- `alt_min_length` — integer >= 0; `0` (the default) disables the alt-length check.
- `cjk_latin_spacing` — boolean, default `true`: flag CJK text meeting Latin letters or digits without exactly one space between them (rule `content.cjk-latin-spacing`); `mdc format` applies the fixes. Documents without CJK text are never touched.
- `directive_misplaced` — boolean, default `true`: flag a rendered `md-check-disable-file` comment below the top of the document body, where it suppresses nothing (rule `content.directive-misplaced`).
- `paragraph_multiline` — boolean, default `false`: flag a paragraph written over more than one source line (rule `content.paragraph-multiline`) and let `mdc format` put it on one, a hard line break (two trailing spaces or a backslash) keeping its line. It contradicts markdownlint's MD013: turn MD013 off when this is on.
- `frontmatter.format` — the dialect frontmatter blocks are written in: `yaml` (the default; `---` … `---`), `toml` (`+++` … `+++`), or `json` (`---` … `---` with a JSON body). A block in another dialect is flagged under `content.frontmatter-dialect` and `mdc format` rewrites it in the declared one; a block already valid in it is never rewritten.
- `frontmatter.required` — list of keys a frontmatter block must carry; checked only when the document has frontmatter.
- `required_titles` — array of tables (`[[global.content.required_titles]]`): `title` (required, the heading text), `level` (optional, exact heading level 1-6), `parent` (optional, the text of a heading this one must nest under — transitively). A requirement is met when any one heading with the text satisfies every constraint; the empty list runs no check.

The last three keys govern storage, one per stage of the flow. `read_encodings` says how md-check **reads** a file: a file no listed codec reads is reported there — a warning on stderr as it is read, before any rule runs — and under a declared `encoding` also flagged, since it is not text in that encoding. `encoding` and `line_ending` say what every document is **expected** to be stored in and flag what is not; `*` (the default of both) expects nothing and flags nothing. Whether `mdc format` **fixes** a flagged file is `[format]`'s decision — on by default, `not_format` vetoes it — and a conversion a convention asks for gets its own line in the preview: `would reformat` under `--check`; under `--diff` the change in words (`<file>: gbk, crlf line endings -> utf-8, lf line endings`) above the patch; its `storage` field under `--json` ([cli.md](cli.md)).

- `read_encodings` (default `["utf-8"]`) — the codecs a file without a byte-order mark is tried with, in order; the first strict decode that yields no NUL character reads it (a Markdown document never carries a NUL, and mark-less UTF-16 read as UTF-8 shows exactly that). A leading byte-order mark names the codec before the list is consulted — `00 00 FE FF` UTF-32 BE, `FF FE 00 00` UTF-32 LE, `FE FF` UTF-16 BE, `FF FE` UTF-16 LE, `EF BB BF` UTF-8, longest mark first — and a marked file is read under its mark's codec alone. The default chain is therefore: the mark, else strict UTF-8. A file nothing reads is undecodable — warned about on stderr, never rewritten. A legacy encoding carries no mark, so md-check cannot recognize it: declare it, `["utf-8", "gbk"]` for a GBK tree or `["utf-8", "utf-16-le"]` for mark-less UTF-16 (not guessed by default — a double-byte legacy file of even length decodes as UTF-16 garbage). The chain is a declaration, not a detector: order decides where codecs overlap (`latin-1` never fails, so it belongs last), and most double-byte sequences of one CJK encoding decode under another as mojibake. Non-empty; entries are text-encoding names (`utf-8-sig`, `utf-16`, and `-bom` spellings are rejected — the mark is recognized first). Per file it replaces the global list: `[per-file."legacy/*.md".content] read_encodings = ["gbk"]`.
- `encoding` (default `*`) — the encoding every document is expected to be stored in; `*` accepts any, and each file keeps the encoding it was read with. Any other value is a Python text encoding by codec name — `utf-8`, `gbk`, `shift_jis`, `cp1252`, … — with `-bom` for the marked form of a UTF codec (`utf-8-bom`, `utf-16-le-bom`): the plain name is mark-less, so `utf-16-le` and `utf-16-le-bom` are two conventions. Codecs carrying the mark inside themselves (`utf-8-sig`, `utf-16`, `utf-32`) are rejected — name the byte order and the mark; aliases are normalized (`GBK` is `gbk`, `latin-1` is `iso8859-1`). A document conforms when md-check can read it as that encoding — its bytes decode in the codec without error, carrying the mark the spelling names; md-check judges that byte-exactly (the file's bytes are that mark plus its text re-encoded in the codec). A pure-ASCII file reads correctly under every ASCII-superset encoding: it conforms to `gbk` as much as to `utf-8` and is neither flagged nor rewritten under either. Anything else is flagged under `content.encoding-mismatch` — a document stored otherwise, or one md-check cannot decode — and `mdc format` writes it the declared way, a file `read_encodings` read in another codec transcoded, unless `not_format` vetoes the fix; a file whose text the codec cannot carry (an emoji under `gbk`) stays as written, with a warning naming the character.
- `line_ending` (default `*`) — the line ending every document is written with: `lf`, `crlf`, or `cr`; `*` accepts any and each file keeps its own. A document whose lines end in anything else, a mixed file included, is flagged under `content.line-ending-mismatch`, and `mdc format` writes every line of it this way unless `not_format` vetoes the fix.

## `[global.lint]` — rule handling

Lint is md-check's whole check, so this section handles every rule — md-check's own and markdownlint's alike. It holds no switch for one rule family: markdownlint is turned off like any family, by ignoring its layer (`ignore = ["markdownlint"]`, or `--no-markdownlint` for one run).

- **`select`** — list of rule patterns admitting rules; default `["all"]`, alone and not combinable with other patterns. A rule runs only when a select pattern admits it.
- **`ignore`** — list of rule patterns vetoing rules, subtracted from the selection. Disabling a rule is `ignore`, never a severity value.
- **`[global.lint.severity]`** — any rule id, md-check's own or markdownlint's, mapped to `error`, `warn`, or `info` re-levels its findings; there is no `off` value. markdownlint findings default to `warn` — a convention violation is not a delivery defect until the project says so; md-check's own rules start at the severity [rules.md](rules.md) states for each.

A **rule pattern** is an exact id (`content.forbidden-word`), a bare markdownlint name (`MD013`, matching `markdownlint.MD013`), or a layer prefix (`content` or `content.`, matching every content rule). markdownlint's rules form the layer named `markdownlint` — the prefix their ids carry (`markdownlint.MD013`). When the selection cannot admit any markdownlint rule, markdownlint is not run at all — `ignore = ["markdownlint"]` or `select = ["content"]` never starts it.

## `[global.markdownlint]` — markdownlint rule settings

markdownlint is one rule set next to md-check's own, and this is its section, parallel to `[global.render]` or `[global.content]`: markdownlint's own settings, written as TOML and handed to the library verbatim.

- Rule settings sit at the top level: a rule id is a key — `MD013 = false` disables the rule — and a rule's options nest under its id (`[global.markdownlint.MD013] line_length = 100`).
- `default` and `extends` are markdownlint's own configuration keys: `default = false` turns every rule off until a setting enables it; `extends` references a rules file (JSON or JSONC; its settings merge under these).
- `customRules` — module references (paths or package names) to custom rule modules. A custom rule must declare a parser (`"micromark"`) — markdownlint's rules parse with micromark, and rules written for markdown-it (parser undefined) are not supported: they stop the markdownlint run with a visible error.
- `modulePaths` — extra directories module references resolve from.

Front matter needs no key: markdownlint's built-in default strips the `---`, `+++`, and `{`…`}` block shapes md-check itself detects (driven by `[global.content.frontmatter] format`), so front matter is never linted as Markdown.

Keys steering file discovery, fixing, per-file patching, inline comments, or front-matter matching are rejected with the md-check job that owns them: `fix` (fixing belongs to `mdc format`), `globs` and `ignores` (file selection belongs to `[global.files]`), `overrides` (per-glob rule settings belong in `[per-file."<glob>".markdownlint]`), `noInlineConfig` (md-check always runs inline comments off — suppression is the `md-check-` directive family, and markdownlint's own comments are inert), `frontMatter` (the built-in default already covers the block shapes md-check detects). So is `config` — nothing nests under it, the rule settings sit directly in the table — and so is a key of the retired markdownlint-cli2 wrapper or its markdown-it parser (`outputFormatters`, `noBanner`, `noProgress`, `showFound`, `gitignore`, `markdownItPlugins`): no rule carries such a name. Every other key is a rule's setting and reaches markdownlint as written; whether it names a rule at all is markdownlint's to judge, because custom rules are unknown until they load — a key that names no rule is ignored, so a misspelled id (`MD01`) disables nothing and reports nothing. Values must be JSON-representable (TOML dates are not).

Relative paths (`extends`, `customRules`, `modulePaths`) resolve against the directory of the .md-check.toml — also the anchor module references resolve from at lint time. This table is the rule set's one configuration source: `.markdownlint*` files are not read. A leftover file from an earlier setup that did read them is still detected (each document's ancestor chain, no further than the configuration root) and announced — one warning per distinct file, naming the migration path: move its rule settings into `[global.markdownlint]` and `[per-file."<glob>".markdownlint]` sections. A project run by md-check should carry no `.markdownlint*` at all.

## `[per-file."<glob>".<area>]` — per-glob settings

Each section carries any of the five check areas — `render`, `reference`, `content`, `lint`, `markdownlint` — with the same keys and validation as its `[global.<area>]` counterpart (`files` selects the documents themselves and cannot be scoped):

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
