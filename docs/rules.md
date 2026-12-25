# Rules reference

Every rule md-check knows: its id, what it flags, whether `mdc check` reports it by default, and whether `mdc format` fixes it — and whether that fix is on by default. Rule ids have the form `<layer>.<name>` — for example `render.fence-unclosed` or `markdownlint.MD013`. A rule belongs to one of four layers: **render**, **reference**, and **content** are md-check's own; **markdownlint** is markdownlint's rule set — the one md-check runs rather than implements — and its rules keep their own ids under the `markdownlint.` prefix. Findings carry a severity:

- **error** — a delivery defect; any error finding makes the run exit `1`.
- **warn** — worth a look; the run still exits `0` with warnings only.
- **info** — informational.

Exit code `2` never reports findings — it means usage, configuration, or environment failure.

All four rule tables are generated from the configuration table, as the key entries of [config.md](config.md) are (`python -m md_check.schema`) — the three own layers from `keys.yaml`, the markdownlint layer from `markdownlint.yaml` (exported from the library at the pinned version).

Every rule can be re-leveled or disabled from `.md-check.toml` — globally, or per file:

```toml
[global.lint]                       # ruff-shaped rule handling
ignore = ["MD013"]                  # rule patterns: ids, MD names, aliases, tags, bare names, layer prefixes

[global.lint.severity]
"reference.anchor-missing" = "error"   # error | warn | info

[per-file."docs/legacy/*.md".lint]  # silences rules for matching files
ignore = ["MD013", "content."]
```

The complete configuration reference — every section and key, the markdownlint settings surface, and per-file matching — is [config.md](config.md). Two coarser switches exist next to the rule handling:

- **Rule keys** — every rule of md-check's own is one key of its layer's table: `[global.render] math_invalid = false` stops the KaTeX rule alone, `[global.reference] url_unreachable = false` stops the URL check alone; a rule that takes options takes them next to its state (`url_unreachable = { enabled = true, timeout_ms = 10000, methods = ["head", "get"] }`). Under `[per-file]` the same keys scope to the files a glob selects.
- **Layers** — `--no-render` / `--no-reference` / `--no-markdownlint` / `--no-content`, or `--layers render,reference`.

The content rules are driven by their data as well as their state: an empty `forbidden_word.ban` runs no word scan, `image_alt_short = { min_length = 0 }` disables the alt-length rule, and empty `frontmatter_missing_key.required` and `required_title.headings` lists check nothing. The storage conventions have no such data-driven off state — `utf-8` and `lf` are real conventions, checked by default: a project with no convention switches the two rules off (`encoding_mismatch = false`).

## Check and format

Format is the write side of check: what `mdc format` fixes is a subset of what `mdc check` reports, never more. A rule the effective check selection filters out — `select`, `ignore`, per-file sections included — is never fixed. Two families of fixers run:

- **Own formatters** — md-check's deterministic rewrites, each the write side of one content rule: `content.frontmatter-dialect`, `content.cjk-latin-spacing`, and `content.paragraph-multiline`; plus the two storage conversions at the write-back, `content.encoding-mismatch` and `content.line-ending-mismatch`, which change how a file is spelled, not its text.
- **markdownlint's fixers** — the library's `applyFixes` pass, covering 33 of its 53 rules. Fixes are partial by design: a rule's remaining violations stay the check flow's findings.

A markdownlint fix can uncover own-formatter work — MD009 stripping the trailing spaces of a hard break leaves the wrapped paragraph `content.paragraph-multiline` joins — and an own rewrite can uncover markdownlint work, so the two families alternate, each pass over the documents the previous pass changed, until a pass changes nothing (`[format] max_rounds`, default 10, bounds the alternation); one `mdc format` run converges, and a document no pass touched costs nothing extra.

What fixes by default: both own formatters and every markdownlint fixer except MD010, MD014, and MD044 — three fixers that rewrite content by design, off until `[format] would_format` names them. `[format] not_format` vetoes any fix while the check keeps reporting; the `[format]` keys are documented in [config.md](config.md#format--format-flow). A `would_format` entry that cannot deliver — the named rule's fix is off anyway — prints a warning when format starts.

markdownlint's fixes follow the check selection exactly: rules the effective `ignore` vetoes are not fixed, and under a `select` narrower than markdownlint's whole layer every other markdownlint rule — built-in or custom — is turned off for the fix run, so exactly the selected rules fix. A selected rule keeps the enabling and the settings `[global.markdownlint]` gives it: the fix runs under the parameters the check sees, and a rule that table disables stays disabled.

Leftover `.markdownlint*` files are read by neither flow: the embedded settings govern every document, and each distinct leftover earns a warning pointing at `[global.markdownlint]` and `[per-file."<glob>".markdownlint]` as the migration path (see [config.md](config.md#globalmarkdownlint--markdownlint-rule-settings)).

## Inline directives

HTML comments inside a document suppress findings per rule and per line — one comment family for every layer, render and reference and markdownlint and content alike:

| Comment | Effect |
| --- | --- |
| `<!-- md-check-disable markdownlint.MD013 -->` | stop reporting the rule from this line on |
| `<!-- md-check-disable -->` | stop reporting every rule from this line on |
| `<!-- md-check-disable-file markdownlint.MD013 -->` | stop reporting the rule in the whole file |
| `<!-- md-check-disable-next-line content.forbidden-word -->` | stop the rule on the next line only |
| `<!-- md-check-disable-line content.cjk-latin-spacing -->` | stop the rule on this line only (inline at the end of the line) |
| `<!-- md-check-enable markdownlint.MD013 -->` | lift the disable for the rule |
| `<!-- md-check-enable -->` | lift every disable |
| `<!-- md-check-restore -->` | return to the state before the last `md-check-disable` |

The rule names use the [global.lint] pattern grammar — exact ids (`content.forbidden-word`, `markdownlint.MD013`), bare names (`MD013`; an own rule's bare name such as `forbidden-word` where no other rule carries it), markdownlint aliases and tags (`line-length`, `whitespace`), layer prefixes (`content`, `markdownlint`), and the reserved every-rule selector `all`; an unnamed directive means every rule. Disables nest: `md-check-restore` unwinds one `md-check-disable`, and a named `md-check-enable` re-enables its rules even under a layer-level or unnamed disable. A suppressed finding is exactly one `mdc format` leaves unfixed — own formatters skip covered lines, and markdownlint's fix candidates are filtered through the same directive state, so a covered line is never rewritten by either family of fixers.

A directive comment is one line, and it counts only where Markdown renders it: inside fenced or indented code, math blocks, frontmatter, or an inline code span it is content, not a directive, and a comment split across lines is ordinary prose. The file verb is held to a position instead of an anchor: `md-check-disable-file` counts only at the top of the document body — the first non-blank line of the file, or the first non-blank line after the frontmatter's closing delimiter — and further file verbs right behind it count too, blank lines between them allowed; any other block before it (an ordinary comment included) ends that opening run, and below it the comment is an ordinary one that `content.directive-misplaced` reports. No `md-check-enable` lifts it. markdownlint's own `markdownlint-disable` family is inert under md-check — both flows run it with inline comments off (`noInlineConfig`), so a `markdownlint-` comment can be written anywhere, code spans and fences included, without acting.

### What directives can suppress

Everything, with the right verb. The line- and block-scope verbs need a rendered position: they act from their own line forward, and a comment inside frontmatter or a non-prose block is content. A finding anchored where no such comment can sit — at line 1 of a document with frontmatter (`content.required-title`'s missing variant, the frontmatter rules themselves), or at the opening line of a non-prose block that starts below the body's top (an opening ` ```math ` fence or `$$` block, an opening ` ```mermaid ` fence) — is reached by `md-check-disable-file` instead: whole-file scope from the body's top, not liftable by `md-check-enable`.

On the format side the same reach holds: markdownlint's fixer runs under the identical error filtering, the CJK formatter filters per line, and the one whole-block fix — `content.frontmatter-dialect`'s frontmatter rewrite — is gated by the file verb alone (it has no per-line scale). A suppressed finding is exactly one `mdc format` leaves unfixed.

Two document shapes no in-document directive can reach. A file consisting solely of an unclosed frontmatter block has no body at all. A file whose very first line opens an unclosed code fence has no body-top comment position — the fence's opening line is the body's first non-blank line, and every later comment is fence content — so its `render.fence-unclosed` finding is `[per-file]` territory. `[per-file]` sections cover these cases, and everything else the in-document verbs do: a file verb travels with the document and reads in context, a `[per-file]` section lives in `.md-check.toml` keyed by a path glob and applies without touching the document at all.

## Render layer

The render layer asks whether a math- and diagram-aware renderer (GitHub is the reference target: KaTeX for math, Mermaid for diagrams) accepts the document. No render rule has a fixer — `mdc format` never touches what they flag.

<!-- md-check:keys rules.render -->

| Rule | What it flags | Check | Fixed by `mdc format` |
| --- | --- | --- | --- |
| `render.fence-unclosed` | a fenced code block whose closing fence never appears | on | — |
| `render.math-adjacency` | an inline math span `$…$` whose opening `$` directly follows a word character — every math-aware renderer swallows the span into math | on | — |
| `render.math-delimiters` | an unpaired `$$` display-math delimiter | on | — |
| `render.latex-delimiters` | LaTeX delimiters `\(…\)` and `\[…\]`: under `latex_delimiters_syntax = "plain"` every real occurrence, under `"math"` an unbalanced one | on | — |
| `render.math-invalid` | a formula KaTeX cannot compile — every `$…$`, `$$…$$`, `\(…\)`, `\[…\]`, and `math` fence | on (KaTeX) | — |
| `render.mermaid-invalid` | a `mermaid` fence Mermaid cannot parse | on (Mermaid) | — |

<!-- /md-check:keys -->

### `render.fence-unclosed` — built-in

Flags a fenced code block whose closing fence never appears. A closing fence must use the same marker character as the opening one, be at least as long, and stand on its own line.

````markdown
```text
content, but no closing fence ever follows
````

Reported as: ``doc.md:1: error: render.fence-unclosed: code fence opened with ``` is never closed``.

### `render.math-adjacency` — built-in

Flags an inline math span `$…$` whose opening `$` directly follows a word character. Every math-aware renderer (GitHub, Pandoc, Obsidian) treats that `$` as a math delimiter and swallows the span, so the words stop rendering as prose.

````markdown
Cost is PESM$Callback 5$ today.
````

Reported as: `doc.md:1:13: error: render.math-adjacency: inline math opens inside a word ('M$Callback 5$') — every math-aware renderer swallows the span into math; escape with \$, use a code span, or reword`. A `$` preceded by whitespace or punctuation (`cost $x$ today`) is intended math and not flagged; a lone `$` renders literally everywhere and is not flagged either. Fixes: escape the dollar (`PESM\$Callback 5\$`), use a code span, or reword. Which pairs are math at all is the `$` pairing grammar — `dollar_math` under `[global.render]`, with its keys `allow_space`, `allow_digits`, and `inline_double_dollar` ([config.md](config.md#globalrender--render-rules)); under the default `inline_double_dollar = "display"` an inline `$$x$$` is one display formula, under `"single"` it pairs its single dollars and the adjacency rule judges those.

### `render.math-delimiters` — built-in

Flags an odd number of `$$` delimiters in the document (the last one is reported as unpaired) — a delimiter shape that produces no math span at all, so no renderer ever sees it as math.

````markdown
Display math opens here

$$
x = 1

…more document, and the closing delimiter never comes.
````

Reported as: `doc.md:3:1: error: render.math-delimiters: unpaired $$ display-math delimiter (odd number in document)`. Code spans and inline math are masked before scanning; finished display-math blocks are not counted; under the default `inline_double_dollar = "display"` an inline `$$…$$` span is math and leaves no literal dollars for the count, while under `"single"` its two leftover literal dollars do count; a double backslash (`\\(`) is a literal backslash before a bracket and does not count.

### `render.latex-delimiters` — built-in

Handles `\(`/`\[` (and their closers) according to `latex_delimiters_syntax` under `[global.render]` — most Markdown readers outside LaTeX-land do not render `\(…\)` as math at all, so a project declares whether the delimiters are math:

- **`latex_delimiters_syntax = "math"`** — `\(…\)` and `\[…\]` are math: a `\)` or `\]` with no matching opener, and a `\(` or `\[` that is never closed, are flagged; balanced spans are compiled by KaTeX (`render.math-invalid`).
- **`latex_delimiters_syntax = "plain"`** (the default) — every real `\(`/`\)`/`\[`/`\]` occurrence is flagged as an error; write `$…$` or `$$…$$` instead.

````markdown
Cost is \(x^2\) here — rendered as literal text by most readers.
````

Reported as (under `latex_delimiters_syntax = "plain"`): `doc.md:1:9: error: render.latex-delimiters: LaTeX delimiter \( is forbidden (latex_delimiters_syntax = "plain"); use $…$ or $$…$$ instead` — and the same for the closer at `1:14`. Delimiters inside code spans, inline math, and code blocks are never seen; a double backslash (`\\(`) is a literal backslash before a bracket and does not count. `latex_delimiters_syntax` decides what the delimiters are for every rule, whether or not `latex_delimiters` itself is on: under `"math"` KaTeX compiles them, under `"plain"` they are plain text.

```toml
[global.render]
latex_delimiters = true   # true (default) | false
latex_delimiters_syntax = "plain"  # "plain" (default: plain text, forbidden) | "math" (math, balance-checked and compiled)
```

### `render.math-invalid` — KaTeX

Compiles every formula in the document with real [KaTeX](https://katex.org/) — inline `$…$`, display `$$…$$`, `\(…\)` and `\[…\]` (while `latex_delimiters_syntax = "math"`), and ` ```math ` fences — and reports KaTeX's own error for each formula that fails to compile. A fence counts as math when the first word of its info string is exactly `math`, as GitHub's parser decides it: ` ```Math ` is a plain code block, compiled by nothing.

````markdown
Broken fraction: $\frac{1{$ end
````

Reported as: `doc.md:1: error: render.math-invalid: KaTeX compile error: KaTeX parse error …`. Configure with `[global.render] math_invalid = false` (the built-in math-shape rules above keep running); the `[global.lint.severity]` switch applies as usual.

### `render.mermaid-invalid` — Mermaid

Parses every ` ```mermaid ` fence with real [Mermaid](https://mermaid.js.org/) (`mermaid.parse`); a parse failure is reported with Mermaid's error text, mapped back to the document line of the diagram. The first word of the info string is compared exactly — ` ```Mermaid ` is a plain code block, as it is on GitHub.

````markdown
```mermaid
flowchart TD
  A[Hi --> B
```
````

Reported as: `doc.md:3: error: render.mermaid-invalid: mermaid parse error: Error: Parse error on line 3: …`. Configure with `[global.render] mermaid_invalid = false`.

## Reference layer

The reference layer asks whether link and image targets point at real things — files on disk, anchors in the target document, or reachable URLs. No reference rule has a fixer. Every rule reads the same link records: the written syntax — `[text](url)`, `![alt](url)`, `<url>` autolinks — and beside them the bare URLs GitHub's autolink extension links, `www.example.com` included, each flagged as bare; a bare URL carries an `http://`, `https://`, or `ftp://` scheme, so `url-unreachable` is the one rule that reads them, under its option `bare_urls` (on by default).

<!-- md-check:keys rules.reference -->

| Rule | What it flags | Check | Fixed by `mdc format` |
| --- | --- | --- | --- |
| `reference.link-missing` | a project-relative link or image target that does not resolve on disk | on | — |
| `reference.anchor-missing` | a fragment that is not a GitHub-style anchor of its target document, same-file or cross-file (compared percent-decoded and case-insensitively, as a GitHub page does) | on | — |
| `reference.slug-collision` | textually different headings in one document whose GitHub slugs collide (`A-B` vs `A B`) | on | — |
| `reference.path-case-mismatch` | a link path segment differing from the real filesystem entry only by letter case | on | — |
| `reference.url-unreachable` | an http(s) link that answers >= 400 or fails transport | on | — |
| `reference.mailto-invalid` | a `mailto:` address that is not `local@domain` | on | — |

<!-- /md-check:keys -->

### `reference.link-missing` — built-in

Flags a project-relative link or image target that does not resolve on the filesystem, against the directory of the document containing the link. `http(s)` targets belong to `reference.url-unreachable`, `mailto:` to `reference.mailto-invalid`, and other schemes (`ftp:`, `vscode:`, …) are not checked.

````markdown
See the [details](missing-page.md) and the ![screenshot](img/shot.png).
````

Reported as: `doc.md:1:9: error: reference.link-missing: link target does not exist: missing-page.md` — the column is the link's own opener's (the `[`, `![`, or `<`; a bare URL's first character), as every reference finding's is.

### `reference.anchor-missing` — built-in

Flags a fragment (`#anchor`) that is not an anchor of its target document — same-file fragments and `file.md#fragment` cross-file links alike. Anchors are GitHub-style heading slugs with GitHub's duplicate handling: the first `## Install` yields `install`, a second yields `install-1`. A fragment is compared the way a GitHub page compares it: percent-decoded first (`#%E6%A0%87%E9%A2%98` is `#标题`), then matched against the anchors case-insensitively — `#Setup` resolves against `## Setup` although the anchor itself is `setup`.

````markdown
## Setup

Jump to [installation](#install).
````

Reported as: `doc.md:3:9: warn: reference.anchor-missing: anchor '#install' not found in doc.md`. markdownlint's MD051 covers same-file fragments too, so one defect can surface twice; disable either rule via `[global.lint] ignore` if the duplication bothers you. MD051 is exact by default (the browser's own fragment lookup is case-sensitive, so the lowercase slug is the portable spelling; its `ignore_case` option relaxes that), so a mixed-case fragment passes md-check and still shows up as MD051 — keep the lowercase slug when both tools are on.

### `reference.slug-collision` — built-in

Flags a heading whose GitHub slug collides with an earlier heading in the same document although the texts differ (`A-B` and `A B` both slug to `a-b`). GitHub disambiguates the later heading to `a-b-1`, so a link to the bare slug lands on the first heading.

````markdown
## A-B

## A B
````

Reported as: `doc.md:3: warn: reference.slug-collision: heading slug 'a-b' collides with the heading at line 1 …`. Identical duplicate headings are markdownlint's MD024 instead.

### `reference.path-case-mismatch` — built-in

Flags a link path segment that differs from the real filesystem entry only by letter case (`Docs/` written where the directory is `docs/`). The link resolves on Windows and 404s on case-sensitive systems; the target still resolves locally, so the remaining reference checks run on it.

````markdown
See the [guide](Docs/guide.md) — the directory is really `docs/`.
````

Reported as: `doc.md:1:9: warn: reference.path-case-mismatch: path segment case mismatch: wrote 'Docs', actual 'docs' …`.

### `reference.url-unreachable` — httpx

Checks every `http(s)` link for reachability with the configured methods in order (default HEAD, then GET; a HEAD answered 404/405/501 falls through to GET). Any status below 400 counts as reachable; every method answering >= 400 is an `HTTP nnn` verdict; transport errors are retried once. Verdicts cache for about a day in the md-check cache directory, so repeated runs do not re-fetch.

````markdown
The [release notes](https://example.invalid/gone) moved.
````

Reported as: `doc.md:1:5: warn: reference.url-unreachable: URL check failed (ConnectError): https://example.invalid/gone` — a host that answers 400 or more reads `URL unreachable (HTTP 404): https://…` instead. Every link is checked — `[text](https://…)`, `![alt](https://…)`, `<https://…>` autolinks, and a bare URL in prose, which GitHub's autolink extension links (`www.example.com` as `http://www.example.com`; the rule's option `bare_urls = false` leaves the written syntax alone). Configure with `[global.reference] url_unreachable = false`, or with its options — `url_unreachable = { timeout_ms = 10000, methods = ["head", "get"], bare_urls = true }` — globally or per glob.

### `reference.mailto-invalid` — built-in

Flags a `mailto:` link whose address is not `local@domain` — no whitespace, exactly one `@`. This is a format check; whether the mailbox exists is not verified.

````markdown
Write to [us](mailto:support@example.com) or [broken](mailto:no-at-sign.example.com).
````

Reported as: `doc.md:1:46: warn: reference.mailto-invalid: invalid mailto address: mailto:no-at-sign.example.com`.

## markdownlint layer

This layer asks whether the writing follows Markdown conventions, and it is [markdownlint](https://github.com/DavidAnson/markdownlint)'s rule set entire — the library, driven directly; md-check adds no rule to it. All 53 rules (MD001 through MD060, gaps where markdownlint retired ids) report by default at `warn` — a convention violation is not a delivery defect until the project says so, via `[global.lint.severity]`. 33 of the 53 rules carry a fixer; the table's last column says whether `mdc format` applies it.

<!-- md-check:keys rules.markdownlint -->

| Rule | What it checks | `mdc format` fixes |
| --- | --- | --- |
| `markdownlint.MD001` | Heading levels should only increment by one level at a time | — |
| `markdownlint.MD003` | Heading style | — |
| `markdownlint.MD004` | Unordered list style | yes |
| `markdownlint.MD005` | Inconsistent indentation for list items at the same level | yes |
| `markdownlint.MD007` | Unordered list indentation | yes |
| `markdownlint.MD009` | Trailing spaces | yes |
| `markdownlint.MD010` | Hard tabs | off by default — `would_format` opts in |
| `markdownlint.MD011` | Reversed link syntax | yes |
| `markdownlint.MD012` | Multiple consecutive blank lines | yes |
| `markdownlint.MD013` | Line length | — |
| `markdownlint.MD014` | Dollar signs used before commands without showing output | off by default — `would_format` opts in |
| `markdownlint.MD018` | No space after hash on atx style heading | yes |
| `markdownlint.MD019` | Multiple spaces after hash on atx style heading | yes |
| `markdownlint.MD020` | No space inside hashes on closed atx style heading | yes |
| `markdownlint.MD021` | Multiple spaces inside hashes on closed atx style heading | yes |
| `markdownlint.MD022` | Headings should be surrounded by blank lines | yes |
| `markdownlint.MD023` | Headings must start at the beginning of the line | yes |
| `markdownlint.MD024` | Multiple headings with the same content | — |
| `markdownlint.MD025` | Multiple top-level headings in the same document | — |
| `markdownlint.MD026` | Trailing punctuation in heading | yes |
| `markdownlint.MD027` | Multiple spaces after blockquote symbol | yes |
| `markdownlint.MD028` | Blank line inside blockquote | — |
| `markdownlint.MD029` | Ordered list item prefix | yes |
| `markdownlint.MD030` | Spaces after list markers | yes |
| `markdownlint.MD031` | Fenced code blocks should be surrounded by blank lines | yes |
| `markdownlint.MD032` | Lists should be surrounded by blank lines | yes |
| `markdownlint.MD033` | Inline HTML | — |
| `markdownlint.MD034` | Bare URL used | yes |
| `markdownlint.MD035` | Horizontal rule style | — |
| `markdownlint.MD036` | Emphasis used instead of a heading | — |
| `markdownlint.MD037` | Spaces inside emphasis markers | yes |
| `markdownlint.MD038` | Spaces inside code span elements | yes |
| `markdownlint.MD039` | Spaces inside link text | yes |
| `markdownlint.MD040` | Fenced code blocks should have a language specified | — |
| `markdownlint.MD041` | First line in a file should be a top-level heading | — |
| `markdownlint.MD042` | No empty links | — |
| `markdownlint.MD043` | Required heading structure | — |
| `markdownlint.MD044` | Proper names should have the correct capitalization | off by default — `would_format` opts in |
| `markdownlint.MD045` | Images should have alternate text (alt text) | — |
| `markdownlint.MD046` | Code block style | — |
| `markdownlint.MD047` | Files should end with a single newline character | yes |
| `markdownlint.MD048` | Code fence style | — |
| `markdownlint.MD049` | Emphasis style | yes |
| `markdownlint.MD050` | Strong style | yes |
| `markdownlint.MD051` | Link fragments should be valid | yes |
| `markdownlint.MD052` | Reference links and images should use a label that is defined | — |
| `markdownlint.MD053` | Link and image reference definitions should be needed | yes |
| `markdownlint.MD054` | Link and image style | yes |
| `markdownlint.MD055` | Table pipe style | — |
| `markdownlint.MD056` | Table column count | — |
| `markdownlint.MD058` | Tables should be surrounded by blank lines | yes |
| `markdownlint.MD059` | Link text should be descriptive | — |
| `markdownlint.MD060` | Table column style | yes |

<!-- /md-check:keys -->

The three opt-in fixers rewrite content by design: MD010 replaces each hard tab with a space (a single space per tab, inside code blocks too), MD014 strips `$` command prompts, MD044 re-spells proper names. Every other fixer preserves rendering.

````markdown
# Title

# Another top-level heading
````

Reported as: `doc.md:3: warn: markdownlint.MD025: Multiple top-level headings in the same document` (rule description as markdownlint words it). Rule documentation for every entry: [markdownlint Rules](https://github.com/DavidAnson/markdownlint/blob/main/doc/Rules.md).

MD013 (line length, default 80) exempts what cannot wrap: the last run of non-whitespace may overrun the limit as long as it starts within it — a line with no spaces (one long token or URL) is therefore never flagged — and lines holding only a link or image are exempt too. `strict = true` removes every exemption; `stern` keeps them for spaceless lines. Per-context limits and scopes: `line_length`, `heading_line_length`, `code_block_line_length`, `code_blocks`, `headings`, `tables`.

Rule settings live in `.md-check.toml` under `[global.markdownlint]` — markdownlint's own settings: rule ids at that level with a rule's options nested under its id, next to markdownlint's `default`, `extends`, `customRules`, and `modulePaths`. md-check reads them through the rule set its configuration table exports from the library — a key naming no rule, alias, or tag, an option a rule does not take, and a value of the wrong type stop the run when the file is read. Per-file rule settings — parameters, per-file enable/disable — live under `[per-file."<glob>".markdownlint]`. The full surface, every rule's options among it, is expanded in [config.md](config.md#globalmarkdownlint--markdownlint-rule-settings).

## Content layer

Content asks whether project rules on the document's content are satisfied. Each content rule runs only when its configuration asks for it.

<!-- md-check:keys rules.content -->

| Rule | What it flags | Check | Fixed by `mdc format` |
| --- | --- | --- | --- |
| `content.forbidden-word` | configured words, patterns, and language runs in prose | on when `forbidden_word.ban` is non-empty | — |
| `content.image-alt-short` | image alt text shorter than `min_length` | on when `min_length > 0` | — |
| `content.cjk-latin-spacing` | CJK text meeting Latin letters or digits without exactly one space between them | on | yes — own formatter inserts or collapses the space |
| `content.directive-misplaced` | a rendered `md-check-disable-file` comment below the top of the document body, where it suppresses nothing | on | — |
| `content.paragraph-multiline` | a paragraph written over more than one source line | off — `paragraph_multiline = true` turns it on | yes — own formatter joins the lines, hard breaks kept |
| `content.frontmatter-invalid` | a leading frontmatter block that never closes, does not parse under any dialect `read_frontmatter_dialects` admits, or is not a mapping | on | — |
| `content.frontmatter-dialect` | a frontmatter block not stored in the declared dialect | on | yes — own formatter rewrites it in the declared dialect |
| `content.frontmatter-missing-key` | a readable frontmatter block lacking a required key | on when `frontmatter_missing_key.required` is non-empty | — |
| `content.required-title` | a required heading no heading satisfies — absent, at the wrong level, or not nested under the required parent | on when `required_title.headings` is non-empty | — |
| `content.encoding-mismatch` | a file not stored in the declared encoding | on | yes — the write-back stores the file in the declared encoding |
| `content.line-ending-mismatch` | a file whose lines end in anything but the declared line ending, a mixed file included | on | yes — the write-back spells every line the declared way — under `expected = "git"`, the line ending git gives the file |

<!-- /md-check:keys -->

### `content.frontmatter-invalid` — built-in

Flags a frontmatter block that never closes, whose body does not parse under any dialect `read_frontmatter_dialects` admits (`[global.content]`, default `["json", "toml", "yaml"]`, strictest first), or that parses to something other than a mapping of keys to values. The body is parsed with each dialect's real parser (`json`, `tomllib`, `yaml.safe_load`) in the list's order, and the first that yields a mapping reads the block; a body no listed dialect parses is reported as such, naming the dialects tried, anchored at the block's opening line. A block opens with `---` (yaml, json) or `+++` (toml) and closes with the same delimiter (`---` also accepts the YAML `...`).

````markdown
---
title: [unclosed flow
---
````

Reported as: `doc.md:1: warn: content.frontmatter-invalid: frontmatter could not be parsed as any configured dialect (json, toml, yaml)`.

### `content.frontmatter-dialect` — built-in

Flags a frontmatter block not stored in the dialect the project expects (`frontmatter_dialect.expected` under `[global.content]`, default `"yaml"`): a body that parses under the expected dialect but sits between another dialect's delimiters, or a body only another dialect accepts — a TOML body under `---` fences, a `+++` block in a YAML project, YAML in a JSON project. The dialect actually read is named in the message; `mdc format` rewrites the block in the expected dialect (a block already valid in it is never rewritten — comments, key order, and quoting survive). A project that stores frontmatter in any dialect turns the rule off (`frontmatter_dialect = false`). Required-key checks run on the parsed mapping either way.

```toml
[global.content]
frontmatter_dialect = { expected = "toml" }   # yaml (default) | toml | json
```

Reported as: `doc.md:1: warn: content.frontmatter-dialect: frontmatter appears to be toml but the project format is yaml`.

### `content.frontmatter-missing-key` — built-in

Flags a readable frontmatter block that lacks a key listed in `frontmatter_missing_key.required`. Runs only when that list is non-empty and the document has frontmatter.

```toml
[global.content]
frontmatter_missing_key = { required = ["title", "date"] }   # checked when frontmatter exists
```

Reported as: `doc.md:1: warn: content.frontmatter-missing-key: frontmatter is missing required key 'date'`.

### `content.required-title` — built-in

Flags a required title that no heading satisfies: the text is absent, sits at the wrong level, or is not nested under the required parent. A requirement is met when any one heading with the text meets every constraint; the empty list runs no check. markdownlint's MD043 cannot express this — it matches the document's whole heading sequence against a template, with no order-free "must contain".

```toml
[global.content]
required_title = { headings = [
  { title = "Installation", level = 2, parent = "Getting started" },
] }
# title: the required heading text; level (optional): the exact heading level (1-6);
# parent (optional): a heading it must nest under.
```

````markdown
# Guide

## Usage
````

With `title = "Installation"` configured, reported as: `doc.md:1: warn: content.required-title: required title 'Installation' is missing`. A wrong level reports `must be at level 2 but is at level 3` anchored at the heading's line; a failed parent reports `is not nested under 'Getting started'`.

### `content.forbidden-word` — built-in

Flags each configured word, regular expression, and language entry found in prose. Words match case-sensitively and unanchored (`TODO` also matches `TODOS`); patterns are Python `re` sources and carry their own flags inline (`['(?i)todo']`). Words, patterns, and language entries run through one compiled-regex path — a word is its escaped literal, a language entry a character class matching a run of adjacent characters. Scanned: prose lines, the visible HTML block lines included (`<div>`-wrapped bodies and standalone tags — CommonMark does not parse them, but the reader sees them). Excluded: fenced and indented code, opaque HTML blocks (script/style/textarea bodies, comments, declarations, processing instructions, CDATA), a closed frontmatter block, inline code spans, and math — display-math blocks and inline `$…$` spans alike.

An entry is a plain string (one word, banned everywhere, default message) or a table: at least one of `words` (literal words), `re` (patterns), and `languages` (language entries) must be present; `title` bans the group only inside the sections under headings with that text — every heading sharing the text, nested deeper sections included; `message` replaces the default finding text for every match in the group.

```toml
[global.content]
forbidden_word = { ban = [
  "TODO",                                                    # global, default message
  { re = ['FIXME-\d+'] },                                    # pattern, banned everywhere
  { words = ["FIXME"], title = "Release notes" },            # only under that heading
  { words = ["XXX"], message = "placeholder XXX must be resolved" },
] }
```

````markdown
TODO: rewrite this paragraph.
````

Reported as: `doc.md:1:1: warn: content.forbidden-word: forbidden word 'TODO'`; a pattern reports `forbidden pattern 'FIXME-\d+' matched 'FIXME-42'` — or the group's `message` verbatim when one is set.

A language entry bans the characters a language's writing uses, so that what no keyboard of the allowed languages types — a hand-typed `α` in prose, a `→` pasted from a symbol palette — is flagged where the same character inside math (`$\alpha$`) or a code span passes. An entry names one or more presets; a leading `!` flips it from *ban these* to *ban everything outside these* — the way to say "only these languages" under a key whose meaning is "forbidden". Names are case-insensitive, a group takes at most one `!` entry, and the finding text names the entry's direction: `outside the allowed languages (EN, ZH)` or `language EN`.

| Entry | Bans |
| --- | --- |
| `EN` | the preset's own characters |
| `(EN+ZH)` | the characters of both presets |
| `!(EN+ZH)` | every character outside the presets — one finding per run of adjacent characters |

| Preset | Covers |
| --- | --- |
| `EN` | the printable ASCII keyboard, and nothing else — an accented letter has no key on it |
| `LA` | the Latin script's accented letters (`é` in `café`), with the combining marks that spell one as a base letter plus an accent |
| `ZH` | Han — the unified ideographs, extensions A to I, the compatibility forms; the CJK punctuation of Chinese writing (`、。「」『』【】《》〈〉〔〕〖〗`, `〇`, the Suzhou numerals); the full-width ASCII forms and `￠￡￣￥`; the typographic forms of Traditional Chinese writing that a Chinese encoding carries (`︰`, `﹐`, the vertical brackets `︵︶︷︸`, the small form variants); and what a Chinese input method produces — `·`, `——`, `……`, `“” ‘’`. The numbering symbols (`①`, `㈠`, `Ⅰ`) are not in it: a Markdown list is `1.`. The half-width kana and Hangul that share the full-width block (`ｱｲｳ`) and the marks of Japanese writing inside the CJK symbols block (`々〆〒`) are not Chinese and are flagged |

What has no key on a keyboard counts as a mark, whatever its name: curly quotes, the em dash, and the ellipsis fail under `EN` alone and pass under `(EN+ZH)`; an accented letter fails there too and passes under `(EN+LA)`; `→`, `≤`, `±`, `×`, a Greek letter, a no-break space (`U+00A0`), and a zero-width space (`U+200B`) fail under every preset. A space and a tab are never banned — they separate words in every language — and a character that prints as blank is named by its code point in the finding, so there is something to look for.

```toml
[global.content]
forbidden_word = { ban = [
  { languages = ["!(EN+LA+ZH)"] },                            # only English (foreign names included) and Chinese, everywhere
  { languages = ["EN"], title = "Glossary" },                  # the ASCII keyboard inside that section
] }
```

````markdown
The angle α is acute, so x → 0.
````

Reported as: `doc.md:1:11: warn: content.forbidden-word: forbidden text 'α' — outside the allowed languages (EN, LA, ZH)` and `doc.md:1:28: warn: content.forbidden-word: forbidden text '→' — outside the allowed languages (EN, LA, ZH)` — or the group's `message` verbatim when one is set.

### `content.cjk-latin-spacing` — built-in

Flags Chinese, Japanese, or Korean text meeting Latin letters or digits without exactly one space between them — none, or two or more. The CJK side is the Han, Hiragana, Katakana, and Hangul scripts (half-width katakana included; full-width Latin and digits are not Latin here); the Latin side is `[0-9A-Za-z]`. Inline code spans and inline math are protected — their interior never changes — but they are spaced as a unit at their edges. Visible HTML block lines are scanned like prose (a `<div>`-wrapped body is checked and fixed); opaque HTML blocks are not. `mdc format` applies exactly the fixes this rule reports (documents with no CJK text are never touched). Off with `[global.content] cjk_latin_spacing = false`.

````markdown
中文english混合 — no space at both boundaries
中文  english    — two spaces, wants one
````

Reported as: `doc.md:1:3: warn: content.cjk-latin-spacing: no space between CJK and Latin text; want exactly one` — twice on the first line (`1:3` and `1:10`), and on the second `doc.md:2:3: warn: content.cjk-latin-spacing: 2 spaces between CJK and Latin text; want exactly one`.

### `content.directive-misplaced` — built-in

Flags a `md-check-disable-file` comment that Markdown renders anywhere but the top of the document body. The file verb counts only in the opening run — the body's first non-blank line and the file verbs right behind it ([Inline directives](#inline-directives)) — so below a heading, after an ordinary comment, or after a paragraph it suppresses nothing; the author who wrote it expects it to act, and the silent no-op is reported where it sits. Only a rendered comment is flagged: the verb inside a fence, indented code, a math block, frontmatter, or an inline code span is content (documentation showing the verb), and so is a comment split across lines. Off with `[global.content] directive_misplaced = false`.

````markdown
# Title

<!-- md-check-disable-file markdownlint.MD013 -->

Body.
````

Reported as: `doc.md:3:1: warn: content.directive-misplaced: md-check-disable-file counts only at the top of the document body; here it is an ordinary comment and suppresses nothing`. The fix is to move the comment to the body's top (above the heading, or right after the frontmatter).

### `content.paragraph-multiline` — built-in

Flags a paragraph written over more than one source line. Every CommonMark renderer joins a paragraph's lines — a soft line break renders as a space — so a wrap inside a paragraph is source layout only, and the rule asks for one paragraph on one line. It is a writing style, so it is off by default: `[global.content] paragraph_multiline = true` turns it on, and it contradicts markdownlint's MD013 (a single-line paragraph over 80 columns cannot satisfy both) — turn MD013 off when this is on.

A line the author ends on purpose keeps its line and is not flagged: two or more trailing spaces, or a backslash, at the end of a line is a hard line break under CommonMark (rendered `<br>`; the two-space form is the older, wider convention — Python-Markdown honors it too — the backslash form is CommonMark's), and `mdc format` leaves that line as written, marker untouched, while joining the other breaks around it. Exactly two trailing spaces, or a backslash, is the form to write while markdownlint's MD009 runs at its default (`br_spaces = 2`): three or more trailing spaces still end the line for this rule, but MD009's fixer strips every trailing space — and since `mdc format` runs its own formatters once more over the documents markdownlint's fixes changed, the same run then joins the two lines the stripping left wrapped. Other break positions that are not plain wrap points: inside raw inline HTML (a comment or tag spanning lines), adjacent to a line carrying a rendered `md-check-` directive comment, or inside inline math after an unescaped LaTeX `%` comment the break is left as written (joining them could activate a split directive, shift a line-scoped directive, or comment out the rest of a formula); inside a code span or uncommented inline math the break becomes exactly one space with the surrounding whitespace kept, so the span's content is unchanged; and lines the scan cannot map back to the raw text (tabs under its column mapping) are left alone.

`mdc format` joins what the rule flags, the way the author would have typed the line: one space between the lines, none between two CJK characters when the original carried no whitespace at the break, one space whenever it did (a trailing space or continuation indentation is padding). Container prefixes survive — a list item's or a blockquote's wrapped paragraph joins inside its container — and so does the paragraph's own indentation.

````markdown
The quick brown fox jumps over
the lazy dog; the pack runs on
into the night.
````

Reported as: `doc.md:1: warn: content.paragraph-multiline: paragraph spans 3 source lines; a soft line break renders as a space — put one paragraph on one line (two trailing spaces or a backslash end a line intentionally)`. `mdc format` rewrites the three lines as `The quick brown fox jumps over the lazy dog; the pack runs on into the night.`

### `content.image-alt-short` — built-in

Flags an image whose alt text, after stripping, is shorter than `image_alt_short.min_length` characters. `min_length = 0` (the default) disables the rule; markdownlint's MD045 covers only a completely absent alt.

```toml
[global.content]
image_alt_short = { min_length = 10 }
```

````markdown
See ![x](panel.png) for the layout.
````

Reported as: `doc.md:1:5: warn: content.image-alt-short: image alt text too short (1 < 10): 'x'` — at the image's own `![`.

### `content.encoding-mismatch` — built-in

Flags a document that is not stored in the project's encoding, declared with `encoding_mismatch.expected` under `[global.content]`: any Python text encoding — `utf-8`, `gbk`, `shift_jis`, `cp1252`, … — with `-bom` appended for the marked form of a UTF codec (`utf-8-bom`, `utf-16-le-bom`); the plain name is the mark-less spelling, so a UTF-8 file carrying a byte-order mark is a mismatch under `utf-8` and conforms under `utf-8-bom`. A document conforms when md-check can read it as that encoding — its bytes decode in the codec without error, carrying the mark the spelling names; md-check judges that byte-exactly, the file's bytes being the mark plus its text in that codec, line endings as stored. A pure-ASCII file reads correctly under every ASCII-superset encoding: it conforms to `gbk` or `cp1252` as much as to `utf-8` and is never flagged under them. A file whose bytes md-check cannot decode — a legacy code page such as GBK or Windows-1252 that `read_encodings` does not name (none of them carries a mark md-check could recognize), or UTF-16 text without a mark — is flagged with the reason. `utf-8` is the default; a project with no encoding convention switches the rule off (`encoding_mismatch = false`), and `mdc format` then writes every file back the way it was read. With a codec declared, `mdc format` writes a flagged file in that encoding — a file read through `read_encodings` in another codec is transcoded — unless `[format] not_format` vetoes the fix — and never a file whose bytes did not decode cleanly or whose text the codec cannot carry: each stays as written, with a warning. Per file: `[per-file."<glob>".content] encoding_mismatch = { expected = "utf-16-le-bom" }`.

```toml
[global.content]
encoding_mismatch = { expected = "utf-8" }
```

Reported as: `doc.md:1: warn: content.encoding-mismatch: file is utf-16-le with a byte-order mark; the project encoding is utf-8`; for a file that did not decode, `doc.md:1: warn: content.encoding-mismatch: its bytes are not clean utf-8 text; the project encoding is utf-8`.

### `content.line-ending-mismatch` — built-in

Flags a document whose lines end in anything but the project's line ending, declared with `line_ending_mismatch.expected` under `[global.content]`: `lf`, `crlf`, `cr`, or `git`. A mixed file — some lines CRLF, others LF — is a mismatch whatever the convention and is reported as mixed, naming every style it holds; a document with no line break at all has none to judge. `lf` is the default; a project with no line-ending convention switches the rule off (`line_ending_mismatch = false`), and the write-back then keeps every file's own style. `git` takes the convention from the repository the file sits in, the way git itself decides what to write on checkout: the file's `eol` attribute; else, for a file git treats as text, `core.eol`; else `core.autocrlf = true`, which means CRLF — the finding names the setting that decided (`the project line ending is crlf (git: core.autocrlf=true)`). Where git converts nothing — nothing configured, `core.autocrlf` off or `input` without attributes, a file marked `-text`, or a file outside any repository — the rule is off for that file, exactly as if it were switched off: any line ending is accepted, a mixed one included, and `mdc format` writes none. Declared, `mdc format` writes a flagged file with the declared line ending throughout, unless `[format] not_format` vetoes the fix; under `git` it writes the line ending git gives the file, so the `--diff` patch applied with `git apply` and the direct write-back agree even where git converts on checkout. Per file: `[per-file."<glob>".content] line_ending_mismatch = { expected = "crlf" }`.

```toml
[global.content]
line_ending_mismatch = { expected = "lf" }
```

Reported as: `doc.md:1: warn: content.line-ending-mismatch: file ends its lines with crlf; the project line ending is lf`; for a mixed file, `doc.md:1: warn: content.line-ending-mismatch: file holds mixed line endings (lf and crlf); the project line ending is lf`; under `expected = "git"`, `doc.md:1: warn: content.line-ending-mismatch: file ends its lines with lf; the project line ending is crlf (git: eol attribute)`.
