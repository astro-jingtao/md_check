# Configuration reference

Everything `.md-check.toml` can carry. md-check looks for the file in the working directory and each ancestor (an explicit `--config FILE` overrides the search); CLI flags win over the file, built-in defaults fill the rest. A file that is not valid TOML, carries an unknown section or key, or holds a value outside its allowed set stops the run with exit code 2 and the reason — no silently ignored settings. Every unknown name — a section, a key, a rule's option, a value of an allowed set, a layer — comes with a did-you-mean hint naming the nearest allowed spelling, found by edit distance between case-folded spellings (so a case variant is the nearest there is, and a transposed pair of letters is one edit away), kept only within a fifth of the name's length: `[global.lint] Select` reads `.md-check.toml: [global.lint]: unknown keys ['Select'] (allowed: ignore, select, severity) — did you mean select?`. An error and a warning alike name their place as the file writes it — the table's header, then the key under it: `[global.lint].ignore`, `[per-file."docs/*.md".content]`, `[format]`.

The schema has four top-level sections. `[runtime]` configures the npm tool cache; `[format]` configures `mdc format`; `[global]` holds the check settings every document runs under — one sub-table per rule family (`render`, `reference`, `content`, `markdownlint`), `files` for document discovery, and `lint` for the rule handling every family's findings pass through; `[per-file."<glob>"]` re-scopes those settings to the files a glob selects.

Each key below is listed with its default, its allowed values — one line per spelling, with what it means — and its notes. These entries are generated from the configuration table the reader validates against (`md_check.schema`): a documented default is the value an absent key takes, and a documented spelling is one the file accepts. The table is data, not code — `src/md_check/schema/keys.yaml` in the package, next to `markdownlint.yaml`, the rule set exported from the markdownlint library at its pinned version; regenerate the entries with `python -m md_check.schema` after editing it.

Every rule of md-check's own is one key of its layer's table, named after the defect it reports — `content.paragraph-multiline` is configured by `paragraph_multiline` — and takes `true`, `false`, or a table of `enabled` and the rule's options: the shape a markdownlint rule's setting has under `[global.markdownlint]`. The table lists each rule once, with its default state, its options, and what it flags; a rule pattern and a severity key are checked against the rules it lists, so a misspelled id is a configuration error. The own rules default to on, `content.paragraph-multiline` alone to off. `[global.markdownlint]` is read through the exported part of the table: its four keys of its own are listed like every other key, and its remaining keys — markdownlint's rules — in the tables of its section.

Letter case follows the name. Everything that names an entry of this configuration — a section, a key, a rule's option, a value of an allowed set (a severity, a line ending, a frontmatter dialect, a URL-check method), a rule pattern (a rule id, a markdownlint alias or tag, a bare name, a layer), a glob, and the verb of an `md-check-` directive — is matched exactly as it is spelled in the table or in the directive; a case variant is an unknown name, with the hint. What names something outside the configuration follows that thing's own convention: an encoding name is Python's (`UTF-8`, `utf_8`, and `Utf-8` all read as `utf-8`, and the mark suffix as `-bom`), a language preset of `forbidden_word.ban[].languages` is matched without case (`en`, `Zh`), a Markdown file's suffix too (`README.MD` is a document), a fence's info string is compared exactly as GitHub's parser compares it (```` ```Math ```` is a plain code block), and a link fragment is matched as a GitHub page matches it — percent-decoded, then case-insensitively against the lowercase anchors. Inside a document, the Markdown conventions decide: a tag name in an HTML block is case-insensitive because CommonMark's HTML-block rules are (`<DIV>` opens an HTML block as `<div>` does), and a heading's anchor is GitHub's lowercase slug.

A complete, commented example lives in [md-check.example.toml](md-check.example.toml). Every default is also written out as a value in [md-check.defaults.toml](md-check.defaults.toml), generated from the table with the entries above: an absent key means exactly the value written there, and writing that value is the same as leaving the key out — loading that whole file is loading no configuration at all, over `mdc check` and `mdc format` alike.

```toml
[runtime]
auto_download = true
npm_registry = ""            # e.g. https://registry.npmmirror.com
proxy = ""                   # e.g. http://127.0.0.1:8080

[format]
not_format = []              # vetoes fixes by rule pattern; "markdownlint" skips every markdownlint fixer
would_format = []            # re-enables the fix-off content rewriters (MD010, MD014, MD044)
max_rounds = 10              # cap on the fixer/own-formatter alternation per run

[global.files]
exclude = ["inbox"]

[global.render]
math_invalid = true          # false stops the KaTeX rule only
mermaid_invalid = true       # false stops the Mermaid rule only
latex_delimiters = true      # false stops the LaTeX delimiter rule
latex_delimiters_syntax = "plain"  # whether \(…\) and \[…\] are math for every rule
dollar_math = { inline_double_dollar = "display" }       # how an inline $$…$$ decodes: display | single

[global.reference]
url_unreachable = { enabled = true, timeout_ms = 10000, methods = ["head", "get"] }

[global.content]
forbidden_word = { ban = ["TODO", "FIXME"] }
image_alt_short = { min_length = 0 }
encoding_mismatch = { expected = "utf-8" }      # the encoding every file is stored in (the default); "gbk" or "utf-16-le-bom" flags (and format stores) files not in it
line_ending_mismatch = { expected = "lf" }      # the line ending every file is stored with (the default); "crlf", "cr", or "git" flags (and format writes) files not that way
frontmatter_dialect = { expected = "yaml" }  # the dialect every block is stored in; "toml", "json" flag (and format rewrites) blocks not in it
read_frontmatter_dialects = ["json", "toml", "yaml"]  # the dialects a block is tried under, strictest first; or an explicit list in the order written
read_encodings = ["utf-8"]                  # the default read chain itself: a mark-less file is strict UTF-8
frontmatter_missing_key = { required = ["title"] }
required_title = { headings = [{ title = "Usage", level = 2, parent = "Guide" }] }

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
required_title = { headings = [{ title = "Usage", level = 2 }] }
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
    - `<url>` — an npm proxy, for example `http://127.0.0.1:8080`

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
    - `<name>` — the bare name of one rule of md-check's own — `forbidden-word` is `content.forbidden-word` — accepted when no rule of another layer carries that name
    - `MD###` — a bare markdownlint rule name; `MD013` is `markdownlint.MD013`
    - `markdownlint.<alias>` — one markdownlint rule by an alias its settings also key by, for example `markdownlint.line-length` (`MD013`); a bare `<alias>` (`line-length`) is accepted when no rule of md-check's own or layer carries that name
    - `markdownlint.<tag>` — every markdownlint rule carrying `<tag>`, for example `markdownlint.whitespace`; a bare `<tag>` (`whitespace`) is accepted when no rule of md-check's own or layer carries that name
    - `{ add = […] }` — extends the list an earlier writer left; a plain list replaces it
  - Re-enables fixes that are off by default: the markdownlint fixers that rewrite content by design — MD010 (hard tabs become spaces), MD014 (`$` command prompts are stripped), MD044 (proper names are re-spelled).
  - An entry whose fix is off anyway — `not_format` vetoes every markdownlint fix, or the global check selection never reports the rule — prints one warning when `mdc format` starts: the re-enable is dead weight.
- **`not_format`**
  - default: `[]`
  - allowed values
    - `"all"` — every rule; it stands alone in a list
    - `<layer>` — every rule of one layer, named with or without the trailing dot: `render`, `reference`, `markdownlint`, `content`
    - `<layer>.<name>` — one rule by its id, for example `content.forbidden-word`
    - `<name>` — the bare name of one rule of md-check's own — `forbidden-word` is `content.forbidden-word` — accepted when no rule of another layer carries that name
    - `MD###` — a bare markdownlint rule name; `MD013` is `markdownlint.MD013`
    - `markdownlint.<alias>` — one markdownlint rule by an alias its settings also key by, for example `markdownlint.line-length` (`MD013`); a bare `<alias>` (`line-length`) is accepted when no rule of md-check's own or layer carries that name
    - `markdownlint.<tag>` — every markdownlint rule carrying `<tag>`, for example `markdownlint.whitespace`; a bare `<tag>` (`whitespace`) is accepted when no rule of md-check's own or layer carries that name
    - `{ add = […] }` — extends the list an earlier writer left; a plain list replaces it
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
    - `<fnmatch pattern>` — drops a file when the pattern matches its slash-separated path relative to its discovery root — `*` crosses directory boundaries — or any single path component; matched case-sensitively on every platform
    - `{ add = […] }` — extends the list an earlier writer left; a plain list replaces it
  - Hidden and build directories (`.git`, `.claude`, `node_modules`, `__pycache__`, …) are never descended into; files passed explicitly on the command line are exempt from every discovery filter.

<!-- /md-check:keys -->

## `[global.render]` — render rules

<!-- md-check:keys render -->

- **`fence_unclosed`** — `render.fence-unclosed`: a fenced code block whose closing fence never appears
  - default: `true`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
- **`math_adjacency`** — `render.math-adjacency`: an inline math span `$…$` whose opening `$` directly follows a word character — every math-aware renderer swallows the span into math
  - default: `true`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
  - Which `$` pairs are math at all is the pairing grammar, `dollar_math`.
- **`math_delimiters`** — `render.math-delimiters`: an unpaired `$$` display-math delimiter
  - default: `true`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
- **`latex_delimiters`** — `render.latex-delimiters`: LaTeX delimiters `\(…\)` and `\[…\]`: under `latex_delimiters_syntax = "plain"` every real occurrence, under `"math"` an unbalanced one
  - default: `true`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
  - Whether `\(…\)` and `\[…\]` are math at all is `latex_delimiters_syntax`: under `"plain"` (the default) they are plain text and this rule forbids every occurrence; under `"math"` they are math — this rule checks balance and KaTeX compiles them (`math_invalid`).
  - Most Markdown readers do not render `\(…\)` as math, which is why `latex_delimiters_syntax` defaults to `"plain"`.
- **`math_invalid`** — `render.math-invalid`: a formula KaTeX cannot compile — every `$…$`, `$$…$$`, `\(…\)`, `\[…\]`, and `math` fence
  - default: `true`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
  - The rule is KaTeX's: its npm packages are ensured before any checking starts, and a package that cannot be made available aborts the run with exit code 2 — never a silent skip.
- **`mermaid_invalid`** — `render.mermaid-invalid`: a `mermaid` fence Mermaid cannot parse
  - default: `true`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
  - The rule is Mermaid's: its npm packages are ensured before any checking starts, and a package that cannot be made available aborts the run with exit code 2 — never a silent skip.
- **`dollar_math`** — the inline `$` pairing grammar: which `$` pairs are math, for every rule
  - **`allow_space`**
    - default: `false`
    - allowed values
      - `false` — whitespace right after an opening `$` or right before a closing `$` fails the pair — it renders as literal dollars
      - `true` — space-padded `$` pairs are math
  - **`allow_digits`**
    - default: `false`
    - allowed values
      - `false` — a digit touching either delimiter fails the pair — currency like `5$` and `$3` never starts math
      - `true` — digit-adjacent `$` pairs are math
  - **`inline_double_dollar`**
    - default: `"display"`
    - allowed values
      - `"display"` — an inline `$$…$$` is one display-math formula: compiled by KaTeX in display mode, masked whole, invisible to the `$$` delimiter count
      - `"single"` — single dollars are paired instead, so `$$x$$` is a literal `$`, the math `x`, and another literal `$`
    - Under either mode a double pair that fails the grammar falls back to the single-dollar attempt.
- **`latex_delimiters_syntax`**
  - default: `"plain"`
  - allowed values
    - `"plain"` — `\(…\)` and `\[…\]` are plain text: KaTeX ignores them, and `render.latex-delimiters` forbids every real occurrence (write `$…$` or `$$…$$` instead)
    - `"math"` — `\(…\)` and `\[…\]` are math: `render.latex-delimiters` checks their balance, and KaTeX compiles every balanced span
  - Decides what `\(…\)` and `\[…\]` are for every rule — `render.latex-delimiters` and `render.math-invalid` (KaTeX) alike. Most Markdown readers do not render `\(…\)` as math, so it defaults to `"plain"`.

<!-- /md-check:keys -->

## `[global.reference]` — reference rules

<!-- md-check:keys reference -->

- **`link_missing`** — `reference.link-missing`: a project-relative link or image target that does not resolve on disk
  - default: `true`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
- **`anchor_missing`** — `reference.anchor-missing`: a fragment that is not a GitHub-style anchor of its target document, same-file or cross-file (compared percent-decoded and case-insensitively, as a GitHub page does)
  - default: `true`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
  - A GitHub page percent-decodes a fragment and matches it against the lowercase anchors case-insensitively; md-check does the same, so `#Setup` resolves against `## Setup`.
  - markdownlint's MD051 covers same-file fragments too, exactly by default; see rules.md.
- **`slug_collision`** — `reference.slug-collision`: textually different headings in one document whose GitHub slugs collide (`A-B` vs `A B`)
  - default: `true`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
- **`path_case_mismatch`** — `reference.path-case-mismatch`: a link path segment differing from the real filesystem entry only by letter case
  - default: `true`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
- **`url_unreachable`** — `reference.url-unreachable`: an http(s) link that answers >= 400 or fails transport
  - default: `{ enabled = true, timeout_ms = 10000, methods = ["head", "get"], bare_urls = true }`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
    - `{ enabled = true | false, timeout_ms = …, methods = …, bare_urls = … }` — the state next to the rule's options; an option left out keeps its default
  - options
    - **`timeout_ms`**
      - default: `10000`
      - allowed values
        - `<integer>` — each request's bound, in milliseconds
    - **`methods`**
      - default: `["head", "get"]`
      - allowed values
        - `"head"` — an HTTP HEAD request
        - `"get"` — an HTTP GET request
        - `{ add = […] }` — extends the list an earlier writer left; a plain list replaces it
      - The methods are tried in order; a HEAD answered 404, 405, or 501 falls through to the next. The list is not empty.
    - **`bare_urls`**
      - default: `true`
      - allowed values
        - `true` — a bare URL in prose is fetched like a written link
        - `false` — only the written link syntax is fetched
      - GitHub's autolink extension makes a bare URL in prose a link — `www.example.com` (linked as `http://www.example.com`), `https://example.com/path`, `ftp://host/` — and under `true` the rule fetches the http(s) ones like a link written out. The boundaries are GitHub's: trailing `?!.,:*_~'"` and an unmatched `)` are not part of the URL, a closing `&entity;` is not either, a host holds no underscore in its last two segments, `www.` is linked only after whitespace, `*`, `_`, `~`, or `(`, and nothing inside an open `[` or `![` is a bare URL.
- **`mailto_invalid`** — `reference.mailto-invalid`: a `mailto:` address that is not `local@domain`
  - default: `true`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run

<!-- /md-check:keys -->

## `[global.content]` — project content rules

The storage keys govern one stage of the flow each. `read_encodings` and `read_frontmatter_dialects` say how md-check **reads** a file — its bytes, and its frontmatter block; `encoding_mismatch.expected`, `line_ending_mismatch.expected`, and `frontmatter_dialect.expected` say what every document is **expected** to be stored in; whether `mdc format` **fixes** a flagged file is `[format]`'s decision — on by default, `not_format` vetoes it. A conversion a convention asks for gets its own line in the preview: `would reformat` under `--check`; under `--diff` the change in words (`<file>: gbk, crlf line endings -> utf-8, lf line endings`) above the patch; its `storage` field under `--json` ([cli.md](cli.md)).

<!-- md-check:keys content -->

- **`forbidden_word`** — `content.forbidden-word`: configured words, patterns, and language runs in prose
  - default: `{ enabled = true, ban = [] }`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
    - `{ enabled = true | false, ban = … }` — the state next to the rule's options; an option left out keeps its default
  - A group table carries at least one of `words`, `re`, and `languages`; its other keys are `title` — bans the group only inside the sections under headings with that exact text, nested sections included — and `message` — replaces the default finding text for the group's matches.
  - Words match case-sensitively and unanchored (`TODO` also matches `TODOS`); a pattern opts out inline with `(?i)`. A language entry matches a run of adjacent characters — one finding per run — and never bans a space or a tab; a character that prints as blank is named by its code point (`<U+00A0>`).
  - Scanned: prose lines and the visible HTML block lines. Excluded: fenced and indented code, code spans, math (display and inline), a closed frontmatter block, and opaque HTML blocks (script, style, and textarea bodies, comments, declarations, processing instructions, CDATA).
  - Presets: `EN` is the printable ASCII keyboard and nothing else; `LA` is the Latin script's accented letters, with the combining marks that spell one as a base letter plus an accent; `ZH` is Han, the CJK punctuation, the full-width forms Chinese writing uses, the typographic forms of Traditional Chinese that a Chinese encoding carries (`︰`, `﹐`, the vertical brackets), and what a Chinese input method produces; the numbering symbols are not in it. `!(EN+LA+ZH)` admits English that quotes a foreign name, and Chinese.
  - options
    - **`ban`**
      - default: `[]`
      - allowed values
        - `<word>` — one literal word, banned everywhere, default finding text
        - `{ words = […] }` — a group of literal words, sharing the scope and the message below
        - `{ re = […] }` — a group of Python `re` sources — TOML literal strings recommended: `['TODO-\d+']`; validated at config load
        - `{ languages = […] }` — a group of language entries — `EN`, `!EN`, `(EN+ZH)`, `!(EN+ZH)`: the characters a language's writing uses, banned, or with a leading `!` everything outside the presets named; presets: EN, LA, ZH
        - `{ add = […] }` — extends the list an earlier writer left; a plain list replaces it
- **`image_alt_short`** — `content.image-alt-short`: image alt text shorter than `min_length`
  - default: `{ enabled = true, min_length = 0 }`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
    - `{ enabled = true | false, min_length = … }` — the state next to the rule's options; an option left out keeps its default
  - markdownlint's MD045 covers only an absent alt.
  - options
    - **`min_length`**
      - default: `0`
      - allowed values
        - `<integer>` — the fewest characters an image's alt text may hold, at least 0
- **`cjk_latin_spacing`** — `content.cjk-latin-spacing`: CJK text meeting Latin letters or digits without exactly one space between them
  - default: `true`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
  - `mdc format` fixes it: own formatter inserts or collapses the space
  - Documents without CJK text are never touched.
- **`directive_misplaced`** — `content.directive-misplaced`: a rendered `md-check-disable-file` comment below the top of the document body, where it suppresses nothing
  - default: `true`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
- **`paragraph_multiline`** — `content.paragraph-multiline`: a paragraph written over more than one source line
  - default: `false`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
  - `mdc format` fixes it: own formatter joins the lines, hard breaks kept
  - It contradicts markdownlint's MD013; turn MD013 off when this is on.
- **`frontmatter_invalid`** — `content.frontmatter-invalid`: a leading frontmatter block that never closes, does not parse under any dialect `read_frontmatter_dialects` admits, or is not a mapping
  - default: `true`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
  - How a block is read is `read_frontmatter_dialects` (default `["json", "toml", "yaml"]`, strictest first); when no tried dialect parses the block to a mapping, a non-mapping reports the mapping requirement and an unparsable block reports that none of the configured dialects could parse it.
- **`frontmatter_dialect`** — `content.frontmatter-dialect`: a frontmatter block not stored in the declared dialect
  - default: `{ enabled = true, expected = "yaml" }`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
    - `{ enabled = true | false, expected = … }` — the state next to the rule's options; an option left out keeps its default
  - `mdc format` fixes it: own formatter rewrites it in the declared dialect
  - A block conforms when it parses under the declared dialect and sits between that dialect's delimiters (`---` for yaml and json, `+++` for toml); a block `read_frontmatter_dialects` could not read is `frontmatter_invalid`'s, never this rule's. A block already valid in the declared dialect is never rewritten.
  - options
    - **`expected`**
      - default: `"yaml"`
      - allowed values
        - `"yaml"` — blocks open and close with `---`, the body YAML
        - `"toml"` — blocks open and close with `+++`, the body TOML
        - `"json"` — blocks open and close with `---`, the body JSON
- **`frontmatter_missing_key`** — `content.frontmatter-missing-key`: a readable frontmatter block lacking a required key
  - default: `{ enabled = true, required = [] }`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
    - `{ enabled = true | false, required = … }` — the state next to the rule's options; an option left out keeps its default
  - options
    - **`required`**
      - default: `[]`
      - allowed values
        - `["<key>", …]` — keys a frontmatter block must carry
        - `{ add = […] }` — extends the list an earlier writer left; a plain list replaces it
      - Checked only when the document has frontmatter.
- **`required_title`** — `content.required-title`: a required heading no heading satisfies — absent, at the wrong level, or not nested under the required parent
  - default: `{ enabled = true, headings = [] }`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
    - `{ enabled = true | false, headings = … }` — the state next to the rule's options; an option left out keeps its default
  - A requirement is met when any one heading with the text satisfies every constraint; the empty list runs no check.
  - options
    - **`headings`**
      - default: `[]`
      - allowed values
        - `{ title = "…", level = N, parent = "…" }` — one heading every document must carry: `title` is the heading text, `level` (optional) the exact heading level 1-6, `parent` (optional) the text of a heading this one must nest under, transitively
        - `{ add = […] }` — extends the list an earlier writer left; a plain list replaces it
      - An array of tables: `[[global.content.required_title.headings]]`.
- **`encoding_mismatch`** — `content.encoding-mismatch`: a file not stored in the declared encoding
  - default: `{ enabled = true, expected = "utf-8" }`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
    - `{ enabled = true | false, expected = … }` — the state next to the rule's options; an option left out keeps its default
  - `mdc format` fixes it: the write-back stores the file in the declared encoding
  - A document conforms when md-check can read it as that encoding — its bytes decode in the codec without error, carrying the mark the spelling names — judged byte-exactly: the file's bytes are that mark plus its text re-encoded in the codec. A pure-ASCII file conforms to every ASCII-superset encoding.
  - Anything else is flagged, and `mdc format` writes it the declared way — a file `read_encodings` read in another codec is transcoded — unless `not_format` vetoes the fix.
  - Codecs carrying the mark inside themselves (`utf-8-sig`, `utf-16`, `utf-32`) are rejected: name the byte order and the mark. Aliases are normalized (`GBK` is `gbk`).
  - A project with no storage convention switches the rule off (`encoding_mismatch = false`): nothing is checked and format stores each file as it was read.
  - options
    - **`expected`**
      - default: `"utf-8"`
      - allowed values
        - `<codec>` — the encoding every document is stored in, by Python codec name: `utf-8`, `gbk`, `shift_jis`, `cp1252`, … — the plain name is the mark-less spelling
        - `<codec>-bom` — the marked form of a UTF codec: `utf-8-bom`, `utf-16-le-bom`, `utf-32-be-bom` — a convention of its own next to the plain name
- **`line_ending_mismatch`** — `content.line-ending-mismatch`: a file whose lines end in anything but the declared line ending, a mixed file included
  - default: `{ enabled = true, expected = "lf" }`
  - allowed values
    - `true` — the rule runs
    - `false` — the rule does not run
    - `{ enabled = true | false, expected = … }` — the state next to the rule's options; an option left out keeps its default
  - `mdc format` fixes it: the write-back spells every line the declared way — under `expected = "git"`, the line ending git gives the file
  - `mdc format` writes every line of a flagged file this way unless `not_format` vetoes the fix. A document with no line break at all has none to judge.
  - A project with no storage convention switches the rule off (`line_ending_mismatch = false`): nothing is checked and format stores each file as it was read.
  - options
    - **`expected`**
      - default: `"lf"`
      - allowed values
        - `"lf"` — every line ends with `\n`
        - `"crlf"` — every line ends with `\r\n`
        - `"cr"` — every line ends with `\r`
        - `"git"` — the line ending git gives the file in the working tree: the file's `eol` attribute, else its `text` attribute with `core.eol`, else `core.autocrlf` — where git converts nothing (nothing configured, a file marked `-text`, or a file outside any repository) the rule is off for that file: any line ending is accepted, a mixed one included
- **`read_frontmatter_dialects`**
  - default: `["json", "toml", "yaml"]`
  - allowed values
    - `["<dialect>", …]` — the dialects a block is tried under, in the order written; the first that parses it to a mapping reads it
    - `{ add = […] }` — extends the list an earlier writer left; a plain list replaces it
  - How md-check reads a frontmatter block, independent of what it expects (`frontmatter_dialect.expected`): the dialects a block is tried under, in the order written, and the first that parses it to a mapping reads it. The default `["json", "toml", "yaml"]` tries all three strictest first: any well-formed block is read, and `frontmatter_dialect.expected` alone judges its dialect. A narrower list restricts reading: `["yaml"]` reads YAML only, so a TOML block is flagged by `frontmatter_invalid` instead of read.
  - The list is not empty; entries are `json`, `toml`, or `yaml`.
- **`read_encodings`**
  - default: `["utf-8"]`
  - allowed values
    - `["<codec>", …]` — the codecs a file without a byte-order mark is tried with, in order; the first strict decode that yields no NUL character reads it
    - `{ add = […] }` — extends the list an earlier writer left; a plain list replaces it
  - How md-check reads, independent of what it expects (`encoding_mismatch.expected`). The byte-order mark comes first under every configuration and is not part of this list: a file opening with one is read under its mark's codec alone (`EF BB BF` UTF-8, `FF FE` UTF-16 LE, `FE FF` UTF-16 BE, `FF FE 00 00` UTF-32 LE, `00 00 FE FF` UTF-32 BE). The default list is exactly the configuration `read_encodings = ["utf-8"]`: a mark-less file is strict UTF-8 unless the list says otherwise.
  - A file no listed codec reads is undecodable — one warning on stderr as it is read, never rewritten; under a declared encoding it is flagged too.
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
    - `<name>` — the bare name of one rule of md-check's own — `forbidden-word` is `content.forbidden-word` — accepted when no rule of another layer carries that name
    - `MD###` — a bare markdownlint rule name; `MD013` is `markdownlint.MD013`
    - `markdownlint.<alias>` — one markdownlint rule by an alias its settings also key by, for example `markdownlint.line-length` (`MD013`); a bare `<alias>` (`line-length`) is accepted when no rule of md-check's own or layer carries that name
    - `markdownlint.<tag>` — every markdownlint rule carrying `<tag>`, for example `markdownlint.whitespace`; a bare `<tag>` (`whitespace`) is accepted when no rule of md-check's own or layer carries that name
    - `{ add = […] }` — extends the list an earlier writer left; a plain list replaces it
  - A rule runs only when a select pattern admits it.
  - When the selection cannot admit any markdownlint rule, markdownlint is not run at all: `ignore = ["markdownlint"]` or `select = ["content"]` never starts it.
- **`ignore`**
  - default: `[]`
  - allowed values
    - `"all"` — every rule; it stands alone in a list
    - `<layer>` — every rule of one layer, named with or without the trailing dot: `render`, `reference`, `markdownlint`, `content`
    - `<layer>.<name>` — one rule by its id, for example `content.forbidden-word`
    - `<name>` — the bare name of one rule of md-check's own — `forbidden-word` is `content.forbidden-word` — accepted when no rule of another layer carries that name
    - `MD###` — a bare markdownlint rule name; `MD013` is `markdownlint.MD013`
    - `markdownlint.<alias>` — one markdownlint rule by an alias its settings also key by, for example `markdownlint.line-length` (`MD013`); a bare `<alias>` (`line-length`) is accepted when no rule of md-check's own or layer carries that name
    - `markdownlint.<tag>` — every markdownlint rule carrying `<tag>`, for example `markdownlint.whitespace`; a bare `<tag>` (`whitespace`) is accepted when no rule of md-check's own or layer carries that name
    - `{ add = […] }` — extends the list an earlier writer left; a plain list replaces it
  - A rule the selection admits and an ignore pattern matches does not run. Disabling a rule is `ignore`, never a severity value.
- **`severity`**
  - default: `{}`
  - allowed values
    - `"<rule pattern>" = "error"` — every rule the pattern names fails the run; any error finding makes the exit code 1
    - `"<rule pattern>" = "warn"` — the findings of every rule the pattern names are worth a look; the run still exits 0
    - `"<rule pattern>" = "info"` — the findings of every rule the pattern names are informational
  - A table: each key is a rule pattern — a rule id, the bare name of one rule, a markdownlint alias (`line-length`), a markdownlint tag (`whitespace` or `markdownlint.whitespace`), a layer, or `all` — read in the order written and expanded to the rule ids a finding carries, a later key winning for a rule two of them name; there is no `off` value. Setting the same specific rule id, alias, or tag twice in one table (such as `"markdownlint.MD013"` and `"MD013"`, `"line-length"` and `"MD013"`, or `"whitespace"` and `"markdownlint.whitespace"`) warns; a broad key (`all`, a layer, or a tag) followed by a specific rule id is normal and does not. A custom rule is named by its own id, alias, or tag.
  - markdownlint findings default to `warn` — a convention violation is not a delivery defect until the project says so; md-check's own rules start at the severity [rules.md](rules.md) states for each.

<!-- /md-check:keys -->

A **rule pattern** is an exact id (`content.forbidden-word`), the bare name of one of md-check's own rules (`forbidden-word`, when no rule of another layer carries that name), a bare markdownlint name (`MD013`, matching `markdownlint.MD013`), a markdownlint alias (`line-length` or `markdownlint.line-length`, naming `MD013` exactly as the alias keys its settings — the bare spelling when no own rule or layer carries the name), a markdownlint tag (`whitespace` or `markdownlint.whitespace`, matching every markdownlint rule carrying it — the bare spelling under the same condition), or a layer prefix (`content` or `content.`, matching every content rule). Every pattern must name a rule the configuration table knows — md-check's own rules are listed in it, markdownlint's in its exported part — so a misspelled id is a configuration error naming the near ones, never a silently dead pattern: `content.forbbidden-word` reads `names no content rule — did you mean forbidden-word?`, `markdownlint.MD01` names the rules one edit away. A pattern with a dot must open with a real layer name — `lintt.MD013`, and the retired `lint.MD013`, are errors naming the layers that exist. A bare name that two of md-check's rules share, or that an own rule and a markdownlint alias or tag share, is rejected naming both — the rule id is the spelling that cannot be read two ways. With `customRules` naming modules, a bare word or an id, alias, or tag under `markdownlint` may be a custom rule's: the file is read with it standing, and every rule pattern of the configuration — `select`, `ignore`, the `severity` keys, `not_format`, `would_format`, here and under `[per-file]` — is judged again once the rules have loaded, on both flows and whatever the layers; one that still names nothing stops the run before any rule runs — `[global.lint].ignore: 'banan' is not a rule pattern (…) — did you mean banana?`. markdownlint's rules form the layer named `markdownlint` — the prefix their ids carry (`markdownlint.MD013`). A severity key is a rule pattern too — `"markdownlint.MD013" = "error"`, `"content" = "error"`, `whitespace = "warn"`, `all = "warn"`: when the file is read it is expanded to the rule ids the findings carry, the keys in the order written, so a later key wins for a rule two of them name. A custom rule is named by its own id, alias, or tag.

## `[global.markdownlint]` — markdownlint rule settings

markdownlint is one rule set next to md-check's own, and this is its section, parallel to `[global.render]` or `[global.content]`: markdownlint's own settings, written as TOML. md-check does not pass them through — the library never receives a table of the user's. Every table of a file's rule configuration is read by md-check, in reading order: the files this table `extends`, then this table, then each `[per-file."<glob>".markdownlint]` table whose glob selects the file. Each rule ends with one state and one set of options, and that is what the library is handed. Every key of this section and of the `[per-file]` markdownlint tables is checked when the configuration file is read; the files a table extends are checked when they are read, before anything is linted.

- A rule's id is a key: `MD013 = false` disables the rule, and a rule's options nest under its id (`[global.markdownlint.MD013] line_length = 100`). An alias keys the same rule (`line-length = { line_length = 100 }`); a tag keys every rule carrying it (`whitespace = false`) and takes `true` or `false` — a tag has no options. Keys are matched exactly as this section lists them — `MD013`, `line-length`, `whitespace`, `default` — and a case variant is an unknown key whose hint names the canonical spelling (`md013 = false` → `did you mean MD013?`), under `[per-file."…".markdownlint]` and in an `extends` file alike. The tables at the end of this section list every rule with its aliases, each option it takes, and its default.
- Each option is checked against what the rule takes: an option the rule does not take, a value of the wrong type, a string outside its allowed set, or an integer outside its bounds stops the run naming the option and the near ones (`unknown option 'tabless' (the rule takes: code_block_line_length, …) — did you mean tables?`). The library itself never checks an option — it reads a misspelled one as absent.
- A key naming no rule, alias, or tag stops the run when the file is read, naming the near ones (`'MD13' names no markdownlint rule, alias, or tag — did you mean MD013?`); a key of the retired markdownlint-cli2 wrapper (`noBanner`, `outputFormatters`, …) is such a key. With `customRules` naming modules, a key may name one of the custom rules they export — those names are known only once the rules load, so they are judged there.
- A rule's level is not set here. markdownlint's own severity vocabulary is rejected with a pointer to `[global.lint.severity]`: `MD013 = "error"`, `default = "warning"`, and a `severity` entry inside a rule's options. Every markdownlint finding is `warn` until re-leveled there.
- A rule runs only when something turned it on. Every rule starts on, unless a `default` says otherwise. An entry naming a rule switches it — `MD013 = false`, `MD009 = { enabled = false }`, a tag's `false` — and `true` or `enabled = true` switches it back on. A settings table without `enabled` (`MD009 = { br_spaces = 2 }`) gives the rule its options and leaves its state as it is; the library alone would read it as turning the rule on. So such an entry leaves the rule off whenever anything turned the rule off before it — `default = false`, the rule's own `false`, a tag's `false`, an entry of an earlier table — and the options stay unused. Each such entry is reported as a warning, naming where the options were given and what turned the rule off: `[global.markdownlint]: MD013 is given options but stays off — [global.markdownlint] turns it off (default = false); add enabled = true to its table, or drop the options`. An entry that turns a rule off after its options were given reports nothing — options the global table gives a rule a per-file table turns off are not a mistake.
- A later table writes on the earlier ones by the value's shape, as everywhere in md-check: a rule's setting table merges option by option (`[global.markdownlint] MD013 = { line_length = 80, headings = false }` with `[per-file."docs/**".markdownlint] MD013 = { line_length = 120 }` lints `docs/` at 120 with headings still off, everything else at 80), a boolean writes the state alone, and an array option written `{ add = […] }` extends the list read so far — its base, when no table wrote the option, is the rule's own default.
- A name or an element written twice in one table warns (`'line-length' configures MD013 again`, `'br' is listed more than once` in `allowed_elements`); the three array options whose element order carries meaning — `MD022.lines_above`, `MD022.lines_below`, `MD043.headings` — take a repeated element without a word. A tag next to one of its rules, and a rule configured again in a later table, are intentional and never warn.

<!-- md-check:keys markdownlint -->

- **`default`**
  - default: `true`
  - allowed values
    - `true` — every rule the table does not name runs with the options it reads by default
    - `false` — every rule the table does not name is off, until its own setting turns it on
  - The state every rule starts from; a rule an entry switches — its own `true` or `false`, `enabled`, a tag's — is governed by that entry, wherever each stands. A `[per-file]` table's `default` replaces the global one for the matching files.
  - A rule this switch turns off stays off when it is given options: `default = false` with `MD009 = { br_spaces = 2 }` leaves MD009 off and is reported — turning it back on takes `MD009 = true` or `enabled = true` next to the options.
- **`extends`**
  - default: `[]`
  - allowed values
    - `[]` — no file is extended
    - `<file>` — one configuration file, for example `markdownlint.jsonc`
    - `["<file>", …]` — several configuration files, read in order
    - `{ add = […] }` — extends the list an earlier writer left; a plain list replaces it
  - The files' entries are read before this table's own, in the order written; a file may `extends` files of its own, which are read the same way. A file reached again along its own extends chain stops the run.
  - Each file is JSON or JSONC, is read by md-check, and has every entry judged as this table's are, before anything is linted; a file that cannot be read stops the run naming it. A relative path resolves against the directory of the file naming it.
  - Under `[per-file]` a plain list replaces the files the earlier tables extend — they are not read for the matching files, while the earlier tables' own entries still apply; the extend form `{ add = […] }` keeps them. A table's own files are always read before its own entries.
- **`customRules`**
  - default: `[]`
  - allowed values
    - `["<module>", …]` — module references — paths relative to the .md-check.toml, or package names — each exporting one custom rule or several
    - `{ add = […] }` — extends the list an earlier writer left; a plain list replaces it
  - A custom rule must declare a parser (`"micromark"`) — markdownlint's rules parse with micromark, and rules written for markdown-it (parser undefined) are not supported: they stop the markdownlint run with a visible error. While this key names modules, a key of this section may name one of the custom rules they export, and so may any rule pattern of the configuration; both are checked when the rules load — the markdownlint package is at hand for that whatever the layers.
  - A reference nothing answers — no file at the path, no installed package — stops the run before any rule runs, as a configuration error naming the entry: `[global.markdownlint].customRules[0]: no module at /path/nope.mjs`.
- **`modulePaths`**
  - default: `[]`
  - allowed values
    - `["<directory>", …]` — extra directories module references resolve from, after the directory of the .md-check.toml
    - `{ add = […] }` — extends the list an earlier writer left; a plain list replaces it

<!-- /md-check:keys -->

Front matter needs no key: markdownlint's built-in default strips the `---`, `+++`, and `{`…`}` block shapes md-check itself detects (read via `read_frontmatter_dialects` under `[global.content]`), so front matter is never linted as Markdown.

Keys steering file discovery, fixing, per-file patching, inline comments, or front-matter matching are rejected with the md-check job that owns them: `fix` (fixing belongs to `mdc format`), `globs` and `ignores` (file selection belongs to `[global.files]`), `overrides` (per-glob rule settings belong in `[per-file."<glob>".markdownlint]`), `noInlineConfig` (md-check always runs inline comments off — suppression is the `md-check-` directive family, and markdownlint's own comments are inert), `frontMatter` (the built-in default already covers the block shapes md-check detects). So is `config` — nothing nests under it, the rule settings sit directly in the table. Values must be JSON-representable (TOML dates are not).

This table is the rule set's one configuration source: `.markdownlint*` files are not read. A leftover file from an earlier setup that did read them is still detected (each document's ancestor chain, no further than the configuration root) and announced — one warning per distinct file, naming the migration path: move its rule settings into `[global.markdownlint]` and `[per-file."<glob>".markdownlint]` sections. A project run by md-check should carry no `.markdownlint*` at all.

Every rule's options, as the library's own configuration schema declares them:

<!-- md-check:keys markdownlint.options -->

| Rule | Option | Takes | Default |
| --- | --- | --- | --- |
| `MD001` (`heading-increment`) | `front_matter_title` | a string | `"^\\s*title\\s*[:=]"` |
| `MD003` (`heading-style`) | `style` | `consistent`, `atx`, `atx_closed`, `setext`, `setext_with_atx`, `setext_with_atx_closed` | `"consistent"` |
| `MD004` (`ul-style`) | `style` | `consistent`, `asterisk`, `plus`, `dash`, `sublist` | `"consistent"` |
| `MD005` (`list-indent`) | — | — | — |
| `MD007` (`ul-indent`) | `indent` | an integer, at least 1 | `2` |
| `MD007` | `start_indented` | a boolean | `false` |
| `MD007` | `start_indent` | an integer, at least 1 | `2` |
| `MD009` (`no-trailing-spaces`) | `br_spaces` | an integer, at least 0 | `2` |
| `MD009` | `code_blocks` | a boolean | `false` |
| `MD009` | `list_item_empty_lines` | a boolean | `false` |
| `MD009` | `strict` | a boolean | `false` |
| `MD010` (`no-hard-tabs`) | `code_blocks` | a boolean | `true` |
| `MD010` | `ignore_code_languages` | an array of strings | `[]` |
| `MD010` | `spaces_per_tab` | an integer, at least 0 | `1` |
| `MD011` (`no-reversed-links`) | — | — | — |
| `MD012` (`no-multiple-blanks`) | `maximum` | an integer, at least 1 | `1` |
| `MD013` (`line-length`) | `line_length` | an integer, at least 1 | `80` |
| `MD013` | `heading_line_length` | an integer, at least 1 | `80` |
| `MD013` | `code_block_line_length` | an integer, at least 1 | `80` |
| `MD013` | `code_blocks` | a boolean | `true` |
| `MD013` | `tables` | a boolean | `true` |
| `MD013` | `headings` | a boolean | `true` |
| `MD013` | `strict` | a boolean | `false` |
| `MD013` | `stern` | a boolean | `false` |
| `MD014` (`commands-show-output`) | — | — | — |
| `MD018` (`no-missing-space-atx`) | — | — | — |
| `MD019` (`no-multiple-space-atx`) | — | — | — |
| `MD020` (`no-missing-space-closed-atx`) | — | — | — |
| `MD021` (`no-multiple-space-closed-atx`) | — | — | — |
| `MD022` (`blanks-around-headings`) | `include_front_matter` | a boolean | `false` |
| `MD022` | `lines_above` | an integer, at least -1, or an array of integers | `1` |
| `MD022` | `lines_below` | an integer, at least -1, or an array of integers | `1` |
| `MD023` (`heading-start-left`) | — | — | — |
| `MD024` (`no-duplicate-heading`) | `siblings_only` | a boolean | `false` |
| `MD025` (`single-title`, `single-h1`) | `front_matter_title` | a string | `"^\\s*title\\s*[:=]"` |
| `MD025` | `level` | an integer, at least 1, at most 6 | `1` |
| `MD026` (`no-trailing-punctuation`) | `punctuation` | a string | `".,;:!。，；：！"` |
| `MD027` (`no-multiple-space-blockquote`) | `list_items` | a boolean | `true` |
| `MD028` (`no-blanks-blockquote`) | — | — | — |
| `MD029` (`ol-prefix`) | `style` | `one`, `ordered`, `one_or_ordered`, `zero` | `"one_or_ordered"` |
| `MD030` (`list-marker-space`) | `ul_single` | an integer, at least 1 | `1` |
| `MD030` | `ol_single` | an integer, at least 1 | `1` |
| `MD030` | `ul_multi` | an integer, at least 1 | `1` |
| `MD030` | `ol_multi` | an integer, at least 1 | `1` |
| `MD031` (`blanks-around-fences`) | `list_items` | a boolean | `true` |
| `MD032` (`blanks-around-lists`) | — | — | — |
| `MD033` (`no-inline-html`) | `allowed_elements` | an array of strings | `[]` |
| `MD033` | `table_allowed_elements` | an array of strings | `[]` |
| `MD034` (`no-bare-urls`) | — | — | — |
| `MD035` (`hr-style`) | `style` | a string | `"consistent"` |
| `MD036` (`no-emphasis-as-heading`) | `punctuation` | a string | `".,;:!?。，；：！？"` |
| `MD037` (`no-space-in-emphasis`) | — | — | — |
| `MD038` (`no-space-in-code`) | — | — | — |
| `MD039` (`no-space-in-links`) | — | — | — |
| `MD040` (`fenced-code-language`) | `allowed_languages` | an array of strings | `[]` |
| `MD040` | `language_only` | a boolean | `false` |
| `MD041` (`first-line-heading`, `first-line-h1`) | `allow_preamble` | a boolean | `false` |
| `MD041` | `front_matter_title` | a string | `"^\\s*title\\s*[:=]"` |
| `MD041` | `level` | an integer, at least 1, at most 6 | `1` |
| `MD042` (`no-empty-links`) | — | — | — |
| `MD043` (`required-headings`) | `headings` | an array of strings, or absent | — |
| `MD043` | `match_case` | a boolean | `false` |
| `MD044` (`proper-names`) | `names` | an array of strings | `[]` |
| `MD044` | `code_blocks` | a boolean | `true` |
| `MD044` | `html_elements` | a boolean | `true` |
| `MD045` (`no-alt-text`) | — | — | — |
| `MD046` (`code-block-style`) | `style` | `consistent`, `fenced`, `indented` | `"consistent"` |
| `MD047` (`single-trailing-newline`) | — | — | — |
| `MD048` (`code-fence-style`) | `style` | `consistent`, `backtick`, `tilde` | `"consistent"` |
| `MD049` (`emphasis-style`) | `style` | `consistent`, `asterisk`, `underscore` | `"consistent"` |
| `MD050` (`strong-style`) | `style` | `consistent`, `asterisk`, `underscore` | `"consistent"` |
| `MD051` (`link-fragments`) | `ignore_case` | a boolean | `false` |
| `MD051` | `ignored_pattern` | a string | `""` |
| `MD052` (`reference-links-images`) | `ignored_labels` | an array of strings | `["x"]` |
| `MD052` | `shortcut_syntax` | a boolean | `false` |
| `MD053` (`link-image-reference-definitions`) | `ignored_definitions` | an array of strings | `["//"]` |
| `MD054` (`link-image-style`) | `autolink` | a boolean | `true` |
| `MD054` | `inline` | a boolean | `true` |
| `MD054` | `full` | a boolean | `true` |
| `MD054` | `collapsed` | a boolean | `true` |
| `MD054` | `shortcut` | a boolean | `true` |
| `MD054` | `url_inline` | a boolean | `true` |
| `MD055` (`table-pipe-style`) | `style` | `consistent`, `leading_only`, `trailing_only`, `leading_and_trailing`, `no_leading_or_trailing`, `per_table` | `"consistent"` |
| `MD056` (`table-column-count`) | — | — | — |
| `MD058` (`blanks-around-tables`) | — | — | — |
| `MD059` (`descriptive-link-text`) | `prohibited_texts` | an array of strings | `["click here", "here", "link", "more"]` |
| `MD060` (`table-column-style`) | `style` | `any`, `aligned`, `compact`, `tight` | `"any"` |
| `MD060` | `aligned_delimiter` | a boolean | `false` |

| Tag | Rules it keys |
| --- | --- |
| `accessibility` | MD045, MD059 |
| `atx` | MD018, MD019 |
| `atx_closed` | MD020, MD021 |
| `blank_lines` | MD012, MD022, MD031, MD032, MD047 |
| `blockquote` | MD027, MD028 |
| `bullet` | MD004, MD005, MD007, MD032 |
| `code` | MD014, MD031, MD038, MD040, MD046, MD048 |
| `emphasis` | MD036, MD037, MD049, MD050 |
| `hard_tab` | MD010 |
| `headings` | MD001, MD003, MD018, MD019, MD020, MD021, MD022, MD023, MD024, MD025, MD026, MD036, MD041, MD043 |
| `hr` | MD035 |
| `html` | MD033 |
| `images` | MD045, MD052, MD053, MD054 |
| `indentation` | MD005, MD007, MD027 |
| `language` | MD040 |
| `line_length` | MD013 |
| `links` | MD011, MD034, MD039, MD042, MD051, MD052, MD053, MD054, MD059 |
| `ol` | MD029, MD030, MD032 |
| `spaces` | MD018, MD019, MD020, MD021, MD023 |
| `spelling` | MD044 |
| `table` | MD055, MD056, MD058, MD060 |
| `ul` | MD004, MD005, MD007, MD030, MD032 |
| `url` | MD034 |
| `whitespace` | MD009, MD010, MD012, MD027, MD028, MD030, MD037, MD038, MD039 |

<!-- /md-check:keys -->

## `[per-file."<glob>".<area>]` — per-glob settings

Each section carries any of the five check areas — `render`, `reference`, `content`, `lint`, `markdownlint` — with the same keys and validation as its `[global.<area>]` counterpart: every key documented above for those areas is accepted here with the same allowed values, and an absent key keeps the global value. `files` selects the documents themselves and cannot be scoped.

```toml
[per-file."docs/legacy/*.md".lint]
ignore = { add = ["MD013", "content.forbidden-word"] }   # also silence these rules here

[per-file."CHANGELOG.md".markdownlint]           # markdownlint rule settings here
MD013 = { line_length = 120 }                    # markdownlint checks line length at 120 here

[per-file."docs/guides/*.md".content]            # content rules for these files
required_title = { headings = [{ title = "Usage", level = 2 }] }
forbidden_word = { ban = ["WIP"] }

[per-file."CHANGELOG.md".reference]
url_unreachable = false                          # skip URL checks for old releases

[per-file."inbox/*.md".render]
math_invalid = false                             # skip KaTeX for these files
```

**The order of the writers.** `[global]` is always the earliest writer. The matching `[per-file]` tables follow in the order the sections appear in the configuration file — a section written lower in the file is the later writer — and every section whose glob matches a file contributes; there is no first-match rule. A glob matches a finding's file when it fnmatches any spelling of the path: as md-check displays it (POSIX-normalized), absolute, or relative to the working directory — case-sensitively on every platform, as `[global.files] exclude` is matched, so a pattern means the same thing on Windows and on POSIX. `*` crosses `/`, as in `[global.files] exclude` — `docs/*.md` also matches `docs/deep/a.md`.

**What a later writer writes.** A later writer acts on what the earlier writers left exactly as a `[per-file]` table acts on `[global]`, and what it writes is read by the value's shape — never by which key it is:

| The later writer writes | Effect on the earlier value |
| --- | --- |
| a scalar (`false`, `"lf"`, `5000`) | replaces it |
| a table | is written field by field: a field it leaves out keeps its value — a rule's `enabled`, one of its options, one severity rule id |
| a list | replaces the earlier list as a whole |
| `{ add = […] }` | appends to the earlier list |

So `url_unreachable = { timeout_ms = 30000 }` changes the timeout and keeps the state and methods it finds; `ignore = ["MD013"]` in a `[per-file]` table makes those files ignore MD013 alone, and `ignore = { add = ["MD013"] }` adds MD013 to what the global table ignores. Every key whose value is a list takes the extend form — `select`, `read_encodings`, a rule's list option (`forbidden_word = { ban = { add = ["WIP"] } }`), `extends` — and a `[per-file]` table's `select` list, once composed, is judged again for the files that match: `all` stands alone, so the global table selecting all and a per-file table adding to its list is a configuration error naming both.

Area by area:

- **`render` / `reference` / `content`** — the rule above over the keys documented above: `url_unreachable = false` turns the rule off and keeps its options, `url_unreachable = { timeout_ms = 30000 }` keeps the methods. A rule's settings table without `enabled` leaves the state it finds, and given to a rule that is off its options stay unused and are reported as a warning — write `enabled = true` next to the options to run the rule with them, or drop the options. So a rule can be off everywhere except one subtree, a legacy directory can keep its own storage convention (`line_ending_mismatch = { expected = "crlf" }`), and it can be read its own way (`read_encodings = ["utf-8", "gbk"]`). A per-file rule that needs an npm package still obeys the no-degradation contract: the packages are ensured before checking starts.
- **`lint`** — `select` and `ignore` are lists and `severity` a table of one level per rule id: a per-file `select` replaces the global list, a per-file `severity` entry replaces that rule's level and leaves the others (`ignore = ["markdownlint"]` keeps the files out of the markdownlint run entirely).
- **`markdownlint`** — a rule-settings table carrying the keys `[global.markdownlint]` configures rules with — `default`, `extends`, rule ids, aliases, tags — read with the same checks (`customRules` and `modulePaths` load code for the whole run and exist only there), and read after the global table, not flattened into it. A rule's setting follows the rule above: a boolean writes the state alone and the options written before stay, a setting table merges option by option, and an array option in the extend form appends to the list read so far. An explicit state switches the rule (`MD013 = false`, `enabled = true`), so a per-file table can enable a rule the global table disabled or disable one it enabled; a settings table without `enabled` leaves the state it finds, and given to a rule that is off its options stay unused and are reported (the warning described under `[global.markdownlint]`). `extends` follows the list rule: a per-file table's plain list replaces the files the earlier tables extended — they are not read for the matching files, while the earlier tables' own entries still apply — and its extend form keeps them; a table's own files are always read before its own entries.
