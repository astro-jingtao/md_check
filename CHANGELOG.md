# Changelog

## Unreleased

- **Breaking**: rule handling moves into one ruff-shaped `[lint]` section —
  `select` (rule patterns, default `["all"]`) and `ignore` admit and veto
  rules; `[lint.severity]` (was `[severity]`) re-levels rule ids to
  `error`/`warn`/`info` with no `off` value (disabling is `ignore`);
  `[lint.per-file."<glob>"]` (was `[per-file."<glob>"]`) carries `ignore`
  plus two per-file settings tables: `markdownlint` (engine rule settings,
  the old `markdownlint.config` table one level flatter) and `policy`
  (any `[policy]` key — `forbidden_words`, `alt_min_length`,
  `frontmatter.required`, `required_titles` — replaced for the matching
  files, so required titles can now be demanded per glob). `combine` is
  gone: per-file markdownlint settings always merge onto the base table,
  markdownlint-cli2's own override semantics. Every matching per-file
  section now contributes (union, like ruff's per-file-ignores) instead of
  the first section winning; per-file `severity` tables no longer exist —
  silence per file with `ignore`, re-level globally with
  `[lint.severity]`. A selection that cannot admit a layer's rules skips
  that layer's engine entirely. The old top-level `[severity]` and
  `[per-file]` sections fail with a migration hint; the full mapping is in
  docs/config.md.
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
  section and key, the embedded markdownlint-cli2 surface, per-file rule
  matching, and the migration table from the pre-`[lint]` spelling.
  README's configuration section and docs/checks.md now point at
  it instead of duplicating the details.
- `policy.required-title`: required headings with optional constraints —
  `[[policy.required_titles]]` carries `title`, optional `level` (1-6), and
  optional `parent` (must nest under that heading text, transitively);
  satisfied when any heading with the text meets every constraint. Covers
  the containment shape markdownlint's MD043 (a full-sequence template)
  cannot express. Per-glob requirement lists live under
  `[lint.per-file."<glob>".policy]`.
- Inline math `$…$` content is no longer scanned as prose: forbidden-word,
  `$$` parity, and LaTeX delimiter checks all skip it. This also removes
  two false positives — `$x$$y$` miscounted as an unpaired `$$`, and a
  `\(` inside `$…$` misread as an unclosed display delimiter.
- `policy.frontmatter-invalid` anchors at the YAML parser's own error line
  and reports the parser's defect wording (the body was already parsed
  with `yaml.safe_load`).
- `[style.markdownlint]` embeds the project's markdownlint-cli2
  configuration directly in `.md-check.toml` — one config file for the
  whole tool: rule settings under `[style.markdownlint.config]` (with
  `extends` referencing a rules file), plus `customRules`, `frontMatter`,
  `markdownItPlugins`, `modulePaths`, `noInlineConfig`. Relative paths
  resolve against the .md-check.toml directory. Keys steering engine
  output, file discovery, fixing, or per-file patching are rejected with a
  pointer to the md-check section that owns the job (`outputFormatters`,
  `fix`, `globs`, `ignores`, `gitignore`, `noBanner`, `noProgress`,
  `showFound`, `overrides`), and unknown keys are a configuration error.
- The previous `[style.markdownlint] config = "file"` spelling is now
  `[style.markdownlint.config] extends = "file"`.
- docs/checks.md: per-check reference — what every rule flags, a
  triggering example with the reported finding, default severity, and the
  rule's configuration switches.

## 0.1.0 (2026-10-24)

Initial development release.

- Layers: render (fence closing, `$` math adjacency, `$$`/`\(`/`\[`
  delimiter shapes, KaTeX compilation, Mermaid parsing), reference
  (link/image targets, cross-file and same-file anchors, slug collisions,
  path case mismatches, URL reachability, mailto format), style
  (markdownlint-cli2 delegation), policy (frontmatter, forbidden words,
  image alt length).
- Node.js distributed through the `nodejs-wheel-binaries` wheel; npm tool
  packages (markdownlint-cli2, KaTeX, mermaid + isomorphic-mermaid)
  installed on first use into the user cache with mirror/proxy support.
- No degradation path: an enabled engine that cannot be made available
  stops the run with exit code 2 and a fix hint.
- CLI: layer selection, text/JSON reports, severity overrides, `runtime`
  subcommand.
