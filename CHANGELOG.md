# Changelog

## Unreleased

- `[style.markdownlint]` embeds the project's markdownlint-cli2
  configuration directly in `.md-check.toml` — one config file for the
  whole tool: rule settings under `[style.markdownlint.config]` (with
  `extends` referencing a rules file), plus `overrides`, `customRules`,
  `frontMatter`, `markdownItPlugins`, `modulePaths`, `noInlineConfig`.
  Relative paths resolve against the .md-check.toml directory. Keys
  steering engine output, file discovery, or fixing are rejected with a
  pointer to the md-check section that owns the job (`outputFormatters`,
  `fix`, `globs`, `ignores`, `gitignore`, `noBanner`, `noProgress`,
  `showFound`), and unknown keys are a configuration error.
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
