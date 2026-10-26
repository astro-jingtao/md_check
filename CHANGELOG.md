# Changelog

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
