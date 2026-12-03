# Changelog

## Unreleased

- `mdc format` now preserves a leading UTF-8 BOM (`EF BB BF`) when rewriting files, across both md-check's own formatters and markdownlint's fixers (matching existing CRLF preservation).

- Fixed two rule and directive edge cases: `md-check-disable` (named, layer, or bare) now clears matching rules previously added by `md-check-enable` so a rule can be re-disabled later in the same file, and `content.cjk-latin-spacing` no longer flags a single space before an inline code or math span (`见 \`code\``) as a spacing violation.

- Hardened the document scanner and `content.paragraph-multiline` around tables, lazy continuations, link definitions, inline math comments, and inline directives: a GFM table immediately after a paragraph (no blank line) now interrupts the paragraph instead of being flattened into prose, a table inside a blockquote keeps all body rows, a table starting on a list-item marker line scans without crashing, a pipe-less line before a delimiter row is no longer misread as a table, lazy continuation keeps its open containers alive so `> a\nb\n> c` scans as one paragraph (and `> a\nb\n---` stays a thematic break rather than a Setext heading), only leading link definitions peel off a paragraph, and `paragraph-multiline` leaves breaks after an unescaped LaTeX `%` comment inside inline math or adjacent to a rendered `md-check-` directive untouched.

- The shipped Claude Agent Skill describes the package as it is: the file verb with its body-top position and `content.directive-misplaced`, `content.paragraph-multiline`, every configuration key the skill's map lacked (the render math grammar and `latex_delimiters`, the `[format]` section, the content keys `cjk_latin_spacing`, `directive_misplaced`, `paragraph_multiline`, and `frontmatter.format`), and an `mdc format` workflow step; its `meta.yaml` note names markdownlint, not the retired markdownlint-cli2.

- New rule `content.paragraph-multiline` (off by default, `[global.content] paragraph_multiline = true`, warn): a paragraph written over more than one source line is flagged — every CommonMark renderer joins a paragraph's lines, so a wrap inside it is source layout only, and the rule asks for one paragraph on one line. A line the author ends on purpose keeps its line and is not flagged: two or more trailing spaces or a backslash at the end of a line is a hard line break, and `mdc format` leaves that line as written, marker untouched, while joining the other breaks. A break inside raw inline HTML is left as written (joining a comment split across lines could switch a directive on); inside a code span or inline math it becomes exactly one space, so the span's content is unchanged. The join inserts one space, none between two CJK characters when the original carried no whitespace at the break, and keeps every container prefix (list markers, quote markers, indentation). A writing style that contradicts MD013 — turn MD013 off when it is on.

- The document scan reads container text as the paragraphs it is. A blockquote's second line used to close the paragraph — its `>` marker was judged on the raw line, where it is the quote the paragraph already sits in, instead of on the content after it — and a list item nested in another list or in a blockquote rejected its own continuation lines (the item's content column is absolute, the fit check read it as a width), so `> a\n> b` and `- - a\n    b` scanned as two paragraphs each. A marker followed by no space at all (`**bold**` opening a line) used to interrupt a paragraph as a bullet list item; a list marker is one only when a space follows it or the item is empty. Text rules were unaffected (every line was still prose); the paragraph-level rule above is what needs one paragraph to be one unit.

- The test suite runs the real engines on every `pytest` — KaTeX, Mermaid, and markdownlint paths are no longer behind `MD_CHECK_ITEST=1` (the variable is gone). The npm packages install into `.md-check-itest-cache` on the first run, and a missing cache with no network fails the run instead of skipping it; `--ignore=tests/test_integration.py` is the node-free fast loop.

- New rule `content.directive-misplaced` (default on, `[global.content] directive_misplaced = false` to stop it, warn): a `md-check-disable-file` comment that Markdown renders anywhere but the top of the document body is reported where it sits — there it suppresses nothing, and the author who wrote it expects it to act. Only a rendered comment is flagged; the verb inside a fence, indented code, a math block, frontmatter, or an inline code span stays content. With it, the body's first non-blank line being code (an indented or fenced block) ends the opening run like any other block does — an indented file verb on line 1 is an indented code block, neither a verb nor a finding.

- **BREAKING** — the `frontMatter` embedded markdownlint key is rejected.
  It duplicated what md-check already knows: the lint run relies on
  markdownlint's built-in default, which strips the `---`, `+++`, and
  `{`…`}` block shapes md-check itself detects (per
  `[global.content.frontmatter] format`), so front matter is never linted
  as Markdown and no user-written pattern is needed. Projects carrying
  the key delete it.

- Visible HTML block lines are prose now: `<div>`-wrapped bodies and
  standalone tags are scanned by `content.forbidden-word` and
  `content.cjk-latin-spacing` (and fixed by the CJK formatter) instead
  of escaping them. Opaque HTML blocks — script/style/textarea bodies,
  comments, declarations, processing instructions, CDATA — stay
  excluded, and the render-shape rules (`$$` delimiter counting, LaTeX
  delimiter positions) still see only Markdown-parsed lines: a literal
  `$$` or `\(` inside an HTML block is not a math shape to judge.

- The inline `$` pairing grammar is configurable under `[global.render]`:
  `math_allow_space` and `math_allow_digits` (both default `false`, the
  strict legacy grammar) admit space-padded and digit-adjacent pairs, and
  `math_inline_double_dollar` (`display`, the default, or `single`) picks
  how an inline `$$…$$` decodes — the whole span as one display-math
  formula (KaTeX display mode, masked whole, invisible to the `$$`
  delimiter count), or, under `single`, a literal `$` plus single-dollar
  math plus a literal `$` (the legacy decode). All three keys work
  per-file through `[per-file."<glob>".render]`. One grammar quirk is
  fixed outright: an opening `$` at the very start of a paragraph no
  longer reads the paragraph's last character as its predecessor (a
  ported negative-index artifact that rejected e.g. `$x$ … 7` at
  paragraph start).

- Link hrefs travel as written: the document scan no longer round-trips
  destinations through percent-encoding (mdurl-shaped normalization that
  the reference layer immediately decoded again). Backslash escapes are
  still resolved, author-written `%XX` escapes are still decoded at
  reference resolution exactly as GitHub does, and finding messages now
  quote the link's own spelling.

- `all` is now the every-rule selector everywhere a rule pattern is
  accepted, not only in `select` lists: `<!-- md-check-disable all -->`
  suppresses every rule from its line on (it used to match no rule at
  all), and `ignore = ["all"]` now vetoes everything.

- Link, image, and alt-text findings now anchor at the line of the link
  itself — its `[`, `![`, or `<` opener — instead of the first line of
  the paragraph it sits in. A reference or alt finding for a link on the
  third line of a multi-line paragraph used to be reported at the
  paragraph's opening line.

- Frontmatter bodies no longer parse as Markdown: the document scan
  starts after the block, so a `---`-delimited body no longer produces a
  ghost setext H2 with a phantom anchor (cross-file fragment links used
  to "resolve" against it), and links, math, or fences written inside
  the body are no longer checked — a fence opened there used to swallow
  the closer line and the whole document beyond it.

- **BREAKING** — md-check's document model is a self-contained scanner;
  the markdown-it-py and mdit-py-plugins dependencies are gone. One
  block pass (container prefixes, fences, `$$` blocks, HTML blocks,
  setext headings, tables, link reference definitions) plus one inline
  pass per prose block (code spans, strict `$…$` pairing, links,
  images, autolinks) locate every rule's anchors directly on the raw
  lines — the token-arithmetic compensation layer (cursor-aligned span
  location, backtick-run reconstruction validated against token
  children, code-span normalization replay, unlocatable-math drops) is
  deleted. Observable behavior is byte-identical on the differential
  corpus (97 adversarial documents) except two deliberate corrections:
  inline-math findings now report the real raw column instead of a
  content-relative one inside headings, lists, quotes, and table cells
  (the parser gave inline children no positions), and a code span
  following an escaped backtick is masked as the code span it is (the
  old reconstruction-bail left it unmasked).

- **BREAKING** — the lint layer drives the markdownlint npm package as a
  library directly, through a package shim: documents pass as strings
  keyed by absolute paths, rule settings as a plain object, and results
  come back under the same keys; markdownlint-cli2 is retired from
  md-check. What disappears with it: generated
  `.markdownlint-cli2.jsonc` scratch configs, the JSON output-formatter
  round-trip, `<file>.mdc-fmt-*` sibling-copy staging for fixes (fixing
  is now one `applyFixes` pass in memory, byte-identical to the retired
  path over a differential corpus), and reported-name resolution. The
  pinned runtime packages for lint are now markdownlint and jsonc-parser
  only: markdown-it is gone with it (markdownlint's own rules parse with
  micromark), the `markdownItPlugins` embedded key is rejected as an
  unknown key, and custom rules must declare a parser (`"micromark"`) —
  rules written for markdown-it stop the lint run with a visible error.
  The cache reinstalls on first run (`mdc runtime clean` drops the old
  directory).

- **BREAKING** — `.markdownlint*` files are no longer read on check: the
  embedded `[global.lint.markdownlint]` settings are the lint layer's
  one configuration source. A leftover file is still detected and
  announced — one warning per distinct file, pointing at
  `[global.lint.markdownlint]` and `[per-file]` as the migration path —
  and `mdc format` no longer skips a governed subtree. Wrapper-only
  embedded keys (`outputFormatters`, `noBanner`, `noProgress`,
  `showFound`, `gitignore`) are rejected as unknown keys;
  `config.extends` targets parse as JSON or JSONC, and relative module
  references (`customRules`, `modulePaths`) resolve
  against the `.md-check.toml` directory.

- New directive verb `md-check-disable-file`: whole-file suppression of
  the named rules (or every rule when unnamed). It counts only at the
  top of the document body — the first non-blank line of the file or of
  the part after the frontmatter, and further file verbs right behind
  it, blank lines between them allowed. Anywhere below (under a heading,
  after an ordinary comment, inside a fence) it is an ordinary comment,
  and no `md-check-enable` lifts it. The format flow follows:
  markdownlint's fixer filters through the same state, and the
  whole-block `content.frontmatter-dialect` rewrite is gated by the file
  verb alone. With it, the line-1 findings of a frontmatter document
  are suppressible in-document; two shapes stay `[per-file]` territory —
  a file that is solely an unclosed frontmatter block, and a file whose
  first line opens an unclosed code fence (no body-top comment position
  exists there).

- Inline suppression is one mechanism now: `md-check-` HTML comments
  govern every layer, `lint.` rules included — `<!-- md-check-disable
  lint.MD013 -->` stops the rule the same way an own-rule id does.
  markdownlint runs with its inline comments off on both flows alike
  (`noInlineConfig`, now a reserved embedded key), so `markdownlint-disable`
  comments are inert content everywhere — writable anywhere, code spans and
  fences included, without acting. The fix flow filters markdownlint's
  errors through the same directive state the check flow queries, so a
  suppressed finding is exactly an unfixed one. A directive comment must
  fit on one line — a comment split across lines is ordinary prose.

- md-check now detects `.markdownlint*` files markdownlint-cli2 would
  discover in a document's ancestor chain (its own directory-group walk,
  up to the working directory) and acts on the single-entry policy:
  `mdc check` prints one warning per discovered file and still reports —
  markdownlint-cli2 applies the discovered configuration — while `mdc format`
  leaves every document the file governs untouched, own formatters
  included, because the wholesale replacement voids the guarantees the
  fix phase is translated under (per-file rule tables, ignore vetoes,
  the narrow-select and fix-off translations). The warning names the
  file and suggests moving its settings into [per-file] sections; with
  markdownlint-cli2 off on a flow, the discovered file is inert and no warning
  is printed.

- md-check's own rules now read HTML-comment suppression directives, the
  markdownlint-style mechanism: `<!-- md-check-disable content.forbidden-word -->` stops the
  rule from its line on (no names = every own rule; rule names use the
  select/ignore pattern grammar), `md-check-disable-next-line` and
  `md-check-disable-line` scope the stop to one line, `md-check-enable`
  lifts a disable (nestable; `md-check-restore` unwinds one `disable`).
  A suppressed finding is also an unfixed one — `mdc format` leaves the
  covered lines as written, keeping fix a subset of check per line. A
  comment counts only where Markdown renders it (inside code, math
  blocks, frontmatter, or an inline code span it is content), and every
  layer reads the same family — see the unification entry above for how
  `lint.` rules and markdownlint's own comments are handled.

- Docs and user-facing wording no longer call markdownlint-cli2 "the
  engine": every reference to the lint tool names markdownlint-cli2
  explicitly (the would_format warning strings, code comments and
  docstrings, and the changelog included). "Engine" keeps
  its two unambiguous uses — the `math_engine`/`mermaid_engine` render
  toggles and the generic npm-tool runtime ("external engines").

- `forbidden_words` table entries accept a `re` key alongside `words` —
  a list of Python regular-expression sources, case-sensitive unless a
  pattern opts out inline (`(?i)`), validated at config load. At least
  one of `words`/`re` must be present; words and patterns run through one
  compiled-regex path (a word is its escaped literal). A pattern's default
  finding text names the match: `forbidden pattern 'WIP-\d+' matched
  'WIP-7'`. Title scopes now cover every heading sharing the title text
  (two `# Notes` headings each scope their own section) and include the
  heading lines themselves; sections are computed from the parser's
  heading tokens.

- A `select` narrower than the lint layer is now translated for
  markdownlint-cli2's fix phase instead of skipping the file: disable-all-
  then-enable (`default: false` plus one enable per selected markdownlint
  id), so under `select = ["MD047"]` the selected rule's fix runs — MD047's
  final-newline repair — while unselected rules stay untouched. A selected
  rule's markdownlint settings (`[global.lint.markdownlint.config]` or a
  per-file table) ride its enable unchanged, so the fix runs under the
  parameters the check sees. Previously such files were not fixed by
  at all; check behavior is unchanged (findings were always filtered after
  the run).

- docs/checks.md is now docs/rules.md, the single rules reference for
  check and format together: every rule id md-check knows — 53
  markdownlint rules (MD001–MD060; MD060 table-column-style was always in
  the pinned markdownlint-cli2, the earlier docs' MD001–MD059 range missed it), 6
  render, 6 reference, 7 content — with what it flags,
  whether check reports it by default, and whether `mdc format` fixes it
  and whether that fix is on by default. The fix column is generated from
  the pinned markdownlint-cli2's own rule set (33 of its 53 rules carry a fixer;
  MD010, MD014, MD044 fix off until `would_format` opts in). The default
  fix table previously in config.md's [format] section lives here now;
  config.md keeps the key semantics.

- `forbidden_words` entries can now be tables as well as plain strings: a
  table `{ words = [...], title = "...", message = "..." }` groups words
  under an optional `title` scope — the words are banned only inside the
  sections under a heading with that text, nested deeper sections included
  (a plain string, and a table without `title`, ban everywhere) — and an
  optional `message` that replaces the default `forbidden word '<word>'`
  finding text for every word in the group. Plain-string entries parse
  exactly as before; empty words are now a configuration error (an empty
  word matched at every position without advancing the scan, hanging the
  run).

- `mdc format` now warns when a `would_format` entry cannot deliver: the
  named rule's fix is off anyway — the markdownlint-cli2 fixer is off,
  markdownlint-cli2 is off, or the global check selection never reports the rule
  (`would_format` cannot override a check-side ignore) — so the
  re-enable is dead weight and almost certainly a configuration
  mistake. One warning per dead rule, on stderr, before any formatting;
  per-file selections never trigger it.

- The command is now `mdc` (package and project name stay md-check): the
  check flow becomes the `mdc check` subcommand — bare `mdc docs/` still
  checks — alongside `mdc format` and `mdc runtime`, so no command reads
  "md-check check". `--version`, usage lines, error prefixes, docs, the
  shipped skill, and CI now say `mdc`; the console script `md-check` is
  gone (a one-line pyproject change restores it as an alias if wanted).
  Unchanged: the package name, `.md-check.toml`, `MD_CHECK_CACHE`, cache
  locations.

- Format fixes are now a shaped subset of what check reports, configured
  under `[format]`: `not_format` (rule patterns) vetoes fixing a rule while
  the check keeps reporting it (`lint` vetoes the whole markdownlint-cli2 phase,
  `content` both own formatters), and `would_format` opts into the fixes
  that are off by default because they rewrite content — MD010 (hard tabs
  become spaces, inside code blocks too), MD014 (`$` command prompts
  stripped), MD044 (proper names re-spelled). Everything else md-check can
  fix — both own formatters and markdownlint-cli2's rendering-preserving fixers —
  still fixes by default. The subset rule is enforced structurally: a rule
  the effective check selection (`enabled`/`select`/`ignore`, per-file
  sections included) filters out is never fixed, and `would_format` cannot
  override it.

- markdownlint-cli2's per-file rule tables now travel as one generated base
  configuration per effective-table group instead of markdownlint-cli2
  `overrides`: override filters are globs markdownlint-cli2 matches against each
  file's path relative to its directory group — a spelling md-check cannot
  know (groups merge upward through directories without their own
  configuration files, and no relative spelling exists across drives) —
  so per-file `markdownlint` tables and fix-time disables were silently
  lost for out-of-tree files on Windows multi-drive setups and for files
  below directories carrying their own `.markdownlint*` configuration.
  Affects check and format alike.

- The format flow's engine phase no longer writes the documents even
  transiently: markdownlint-cli2 (which has no fixing dry-run) now fixes
  `<file>.mdc-fmt-*` sibling copies created in each file's own directory —
  markdownlint-cli2 discovers `.markdownlint*` configuration files relative to a
  linted file's directory chain, so a copy anywhere else would be fixed
  under a different configuration — and `format` alone writes the results
  back. Preview modes (`--check`, `--diff`) and write runs therefore differ
  only in the final write-back; the documents themselves stay byte-identical
  throughout a preview, and a hard crash at worst leaves an inert sibling
  copy (no Markdown suffix, never discovered as a document) instead of a
  formatted file.

- New CLI reference (docs/cli.md, linked from the README): every flag and
  exit code of the check, format, and runtime commands, the subcommand
  dispatch rule, and the `MD_CHECK_CACHE` environment variable.

- New `content.cjk-latin-spacing` rule (default on, `[global.content]
  cjk_latin_spacing` to disable): CJK text — Han including extensions, kana
  (half-width included), Hangul — meeting Latin letters or digits wants
  exactly one space between them; none or two-plus is flagged, and
  `mdc format` inserts or collapses the space. Inline code spans and
  inline math keep their interior untouched and are spaced as units at
  their edges; full-width Latin/digits are not treated as Latin. The check
  and the formatter run off one edit list, so a finding is exactly a fix.

- Frontmatter speaks three dialects: `[global.content.frontmatter] format`
  (`yaml` — the default, `toml`, `json`) declares the one a project writes
  in; `+++` … `+++` blocks are recognized (Hugo-style TOML). A block written
  in another dialect — a TOML body under `---`, a `+++` block in a YAML
  project, YAML in a JSON project — is detected and flagged under the new
  `content.frontmatter-dialect` rule, and `mdc format` rewrites it in
  the declared dialect (a block already valid in it is left byte-identical).
  `content.frontmatter-invalid` now reports the declared dialect's own
  parse errors (TOML and JSON bodies included) and keeps anchoring at the
  parser's offending line.

- `mdc format` — the check command's write-side twin, ruff-style:
  rewrites documents in place, with `--check` (report what would change,
  write nothing, exit 1 when any) and `--diff` (unified diffs, no writes).
  It runs md-check's own formatters plus, under `[format] markdownlint_fix`
  (default `true` — markdownlint's fixes preserve rendering by design), the
  markdownlint-cli2 fixers, translated to the same selection the check flow
  reports: rules the effective `ignore` vetoes are not fixed, files under a
  narrow `select` are not fixed at all. New `[format]` top-level section
  (key: `markdownlint_fix`); the reserved-key reason for markdownlint-cli2's `fix`
  now points at `mdc format`. Line endings of formatted files are
  preserved; `--check`/`--diff` preview both phases and restore originals
  even on engine failure.

- `[global.render] latex_delimiters` (`parse` | `ignore` | `forbid`,
  default `forbid`) governs `\(`/`\[` delimiters and their closers, under
  the new `render.latex-delimiters` rule: `parse` shape-checks pairs and
  sends balanced spans to KaTeX, `ignore` treats them as plain text,
  `forbid` flags every occurrence (most Markdown readers do not render
  `\(…\)` as math — write `$…$` / `$$…$$`). `render.math-delimiters` keeps
  the `$$` parity check alone. Setting it per glob works like any render
  key.
- Fixed `\(…\)` / `\[…\]` content extraction for KaTeX: the slice anchored
  one character into the math (and included the closing backslash), so
  every LaTeX-delimited formula was compiled as corrupted input and
  reported as a KaTeX error. Delimiter columns now anchor at the backslash
  that starts each delimiter.
- **Breaking**: configuration regroups under `[runtime]`, `[global.<area>]`,
  and `[per-file."<glob>".<area>]` — one sub-table per check area
  (`files`, `render`, `reference`, `content`, `lint`), with per-file
  sections carrying the same keys for the files a glob selects (everything
  except `files`). Engine switches are booleans: `[global.render]
  math_engine` / `mermaid_engine`, `[global.reference] url_check`, and
  `[global.lint] enabled`. Layers are named render, reference, lint,
  content throughout — rule ids (`lint.MD###`, `content.*`), CLI flags
  (`--no-lint`, `--no-content`), providers, and docs. `[global.lint]`
  keeps the ruff-shaped rule handling — `select` / `ignore` rule patterns
  and `[global.lint.severity]` re-leveling — and
  `[global.lint.markdownlint]` embeds the markdownlint-cli2 configuration.
  Per-file `lint` sections mirror the global one (`enabled`, `select`,
  `ignore`, `severity`, `markdownlint`): `enabled`/`select`/`severity`
  replace the global value for matching files, `ignore` adds to the global
  list, `markdownlint` rule settings merge onto the base. Unknown keys are
  a configuration error in every section, not only some. A fully commented
  `docs/md-check.example.toml` shows every allowed entry.
- Inline code spans are masked from their token spans, like inline math
  before them: prose-line scanning (forbidden words, `$$` parity, LaTeX
  delimiter shapes) no longer sees code span content — including spans that
  wrap onto a second line, which the previous per-line approximation missed,
  and double-backtick spans, which it masked only partially. Span positions
  are reconstructed by pairing backtick runs exactly as the parser does and
  validated against the `code_inline` children; an inline block whose spans
  do not validate is left visible rather than masked at guessed positions.
  Raw-line alignment generalizes from suffix matching to cursor-ordered
  substring location, so table rows — whose cells are middle segments of
  one raw line — are masked too, inline math in table cells included
  (previously left visible).
- `render.fence-unclosed` reads the fence marker from the token's markup
  instead of re-scanning the opening line with a regex.

- The package ships a Claude Agent Skill under `md_check.skills`:
  `python -m md_check.skills` prints the skill directory and the
  deployment guide (`SKILL-DEPLOY.md`, also inside the package), and
  `md_check.skills.skill_dir()` returns the deployable directory for
  programmatic linking.
- docs/config.md: centralized configuration reference — every `.md-check.toml`
  section and key, the embedded markdownlint-cli2 surface, and per-file
  matching. docs/checks.md carries the per-check reference (what every rule
  flags, a triggering example, default severity, configuration switches).
- `content.required-title`: required headings with optional constraints —
  `[[global.content.required_titles]]` carries `title`, optional `level`
  (1-6), and optional `parent` (must nest under that heading text,
  transitively); satisfied when any heading with the text meets every
  constraint. Covers the containment shape markdownlint's MD043 (a
  full-sequence template) cannot express. Per-glob requirement lists live
  under `[per-file."<glob>".content]`.
- Inline math `$…$` content is no longer scanned as prose: forbidden-word,
  `$$` parity, and LaTeX delimiter checks all skip it. This also removes
  two false positives — `$x$$y$` miscounted as an unpaired `$$`, and a
  `\(` inside `$…$` misread as an unclosed display delimiter.
- `content.frontmatter-invalid` anchors at the YAML parser's own error line
  and reports the parser's defect wording (the body was already parsed
  with `yaml.safe_load`).
- `.md-check.toml` embeds the project's markdownlint-cli2 configuration
  directly — one config file for the whole tool: rule settings under
  `[global.lint.markdownlint.config]` (with `extends` referencing a rules
  file), plus `customRules`, `frontMatter`, `markdownItPlugins`,
  `modulePaths`, `noInlineConfig`. Relative paths resolve against the
  .md-check.toml directory. Keys steering engine output, file discovery,
  fixing, or per-file patching are rejected with a pointer to the md-check
  section that owns the job, and unknown keys are a configuration error.

## 0.1.0 (2026-10-24)

Initial development release.

- Layers: render (fence closing, `$` math adjacency, `$$`/`\(`/`\[`
  delimiter shapes, KaTeX compilation, Mermaid parsing), reference
  (link/image targets, cross-file and same-file anchors, slug collisions,
  path case mismatches, URL reachability, mailto format), lint
  (markdownlint-cli2 delegation), content (frontmatter, forbidden words,
  image alt length).
- Node.js distributed through the `nodejs-wheel-binaries` wheel; npm tool
  packages (markdownlint-cli2, KaTeX, mermaid + isomorphic-mermaid)
  installed on first use into the user cache with mirror/proxy support.
- No degradation path: an enabled engine that cannot be made available
  stops the run with exit code 2 and a fix hint.
- CLI: layer selection, text/JSON reports, severity overrides, `runtime`
  subcommand.
