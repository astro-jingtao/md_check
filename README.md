# md-check

Markdown QA for authors, reviewers, and agents. md-check examines whether a
finished Markdown delivery has defects: can the target renderer accept it
(**render**), do references point at real targets (**reference**), does
writing follow Markdown conventions (**style**), and are project rules
satisfied (**policy**) — not whether the prose reads well.

Not another Markdown linter. Style is delegated to
[markdownlint-cli2](https://github.com/DavidAnson/markdownlint-cli2), math is
compiled by [KaTeX](https://katex.org/) (the renderer GitHub uses), and
Mermaid diagrams are parsed by real [Mermaid](https://mermaid.js.org/).
Built-in checks exist only where external tools genuinely do not cover the
ground — and when an external engine is enabled but unavailable, md-check
fails loudly with exit code 2 instead of silently degrading to a built-in
substitute.

## Install

```console
pip install md-check
```

Node.js arrives with the Python package (via the
[nodejs-wheel](https://pypi.org/project/nodejs-wheel-binaries/) wheel), so
there is no Node, npm, or toolchain setup. The npm packages
(markdownlint-cli2, KaTeX, Mermaid) install automatically into a user cache
directory on first use — announced on stderr, before anything is fetched.
Offline or locked-down environments use `--no-runtime-download` (or
`[runtime] auto_download = false`): missing packages then stop the run with
a visible error and a fix hint, never a silent skip.

## Usage

```console
md-check README.md docs/               # all layers
md-check --layers render,reference docs/
md-check --no-style --json README.md   # Agent-friendly JSON
md-check runtime status                # inspect the tool cache
md-check runtime ensure                # pre-install (CI warm-up)
md-check runtime clean                 # drop cached packages
md-check runtime update                # reinstall pinned versions
```

Exit codes: `0` no errors (warnings allowed), `1` error findings, `2`
usage, configuration, or environment failure (including an enabled engine
whose packages cannot be made available).

## Layers and rules

| Layer | Rule | Source | What it checks |
| --- | --- | --- | --- |
| Render | `render.fence-unclosed` | built-in | a fenced code block whose closing fence never appears |
| Render | `render.math-adjacency` | built-in | an inline `$…$` span whose opening `$` directly follows a word character — math-aware renderers (GitHub, Pandoc, Obsidian) swallow the span into math |
| Render | `render.math-delimiters` | built-in | an unpaired `$$`, and `\(`/`\[` delimiters that never close or close without an opener |
| Render | `render.math-katex` | KaTeX | every `$…$`, `$$…$$`, `\(…\)`, `\[…\]`, and ```math fence compiled by real KaTeX |
| Render | `render.mermaid-syntax` | Mermaid | every ```mermaid fence parsed by real Mermaid (`mermaid.parse`, headless) |
| Reference | `reference.link-missing` | built-in | a project-relative link or image target that does not resolve on disk |
| Reference | `reference.anchor-missing` | built-in | a fragment that is not a GitHub-style anchor of its target document, same-file or cross-file |
| Reference | `reference.slug-collision` | built-in | textually different headings in one document whose GitHub slugs collide (`A-B` vs `A B`) |
| Reference | `reference.path-case-mismatch` | built-in | a link path segment differing from the real filesystem entry only by letter case |
| Reference | `reference.url-unreachable` | httpx | http(s) links that answer >= 400 (or fail transport) under HEAD-then-GET with one retry |
| Reference | `reference.mailto-invalid` | built-in | a `mailto:` address that is not `local@domain` |
| Style | `style.MD###` | markdownlint-cli2 | markdownlint's full rule set (MD001–MD059); findings default to `warn` |
| Policy | `policy.frontmatter-invalid` / `policy.frontmatter-missing-key` | built-in | a leading `---` block that is unclosed, invalid YAML, or missing a required key |
| Policy | `policy.required-title` | built-in | a configured title no heading satisfies — absent, at the wrong level, or not nested under the required parent (MD043 covers only full-sequence templates) |
| Policy | `policy.forbidden-word` | built-in | configured words in prose — code blocks, code spans, math (display and inline), and frontmatter are excluded |
| Policy | `policy.image-alt-short` | built-in | image alt text shorter than `alt_min_length` (markdownlint's MD045 covers only an absent alt) |

Every rule carries an example, its default severity, and its
configuration switches in **[docs/checks.md](docs/checks.md)** — including
the markdownlint MD051 / `reference.anchor-missing` overlap on same-file
fragments. Required headings are markdownlint's MD043; style runs at
markdownlint's own defaults (for example MD013 line length 80) until
tuned under `[style.markdownlint.config]`.

## Configuration

md-check reads `.md-check.toml` from the working directory or any ancestor
(`--config FILE` overrides). CLI flags win over the file.

```toml
[render]
math_engine = "katex"        # katex | off — no built-in engine exists
mermaid_engine = "mermaid"   # mermaid | off

[style]
engine = "markdownlint"      # markdownlint | off
[style.markdownlint.config]  # markdownlint-cli2 settings, embedded here —
MD047 = false                # rule ids at this level, options nested:
[style.markdownlint.config.MD013]
line_length = 120            # path-bearing keys (config.extends,
                             # customRules, modulePaths, markdownItPlugins)
                             # resolve against this file's directory

[reference]
url_check = "builtin"        # builtin | off
[reference.url]
timeout_ms = 10000
methods = ["head", "get"]

[runtime]
auto_download = true
npm_registry = ""            # e.g. https://registry.npmmirror.com
proxy = ""                   # e.g. http://127.0.0.1:10800

[files]
exclude = ["inbox"]          # fnmatch patterns; * crosses directory boundaries

[policy]
forbidden_words = ["TODO", "FIXME"]
alt_min_length = 0           # 0 disables the check
[policy.frontmatter]
required = ["title"]         # checked when frontmatter exists

[severity]                   # any rule id can be re-leveled or disabled
"reference.anchor-missing" = "error"
"style.MD013" = "off"

[per-file."docs/legacy/*.md"]  # extra handling for files a glob selects
ignore = ["MD013", "policy."]  # rule ids, bare MD names, or layer prefixes
[per-file."README.md".severity]  # per-file severity outranks [severity]
"style.MD040" = "error"
```

The markdownlint-cli2 linting-semantics keys (`config`, `overrides`,
`customRules`, `frontMatter`, `markdownItPlugins`, `modulePaths`,
`noInlineConfig`) are the embedded surface; a `.markdownlint-cli2.*` file
discovered next to a linted file overrides the embedded settings. Keys
steering the engine's output, file discovery, or fixing
(`outputFormatters`, `fix`, `globs`, `ignores`, `gitignore`, `noBanner`,
`noProgress`, `showFound`) are rejected — those jobs belong to md-check.

`[per-file."<glob>"]` sections add per-glob rule handling on top of
`[severity]`: `ignore` silences rules (exact ids, bare `MD###` names, or
layer prefixes like `policy.`) for matching files only, and a `severity`
table re-levels or disables rules per file — outranking the global table.
Globs match the path as md-check displays it (also its absolute and
working-directory-relative spellings); `*` crosses `/`.

Per-rule reference with examples and every disabling switch:
**[docs/checks.md](docs/checks.md)**.

The cache location defaults to the platform user cache
(`%LOCALAPPDATA%\md-check` on Windows, `~/.cache/md-check` elsewhere) and
can be moved with the `MD_CHECK_CACHE` environment variable — CI can
pre-populate it with `md-check runtime ensure`.

## Architecture

```mermaid
flowchart LR
    cli["cli / config<br/>(the only env-reading layer)"]
    orch["orchestrator"]
    subgraph providers["providers (one module per layer or backend)"]
        r1["render.py<br/>fence, adjacency, delimiter shapes"]
        r2["math_katex.py"]
        r3["mermaid_parse.py"]
        ref["reference.py + url_check.py"]
        st["style_markdownlint.py"]
        pol["policy.py"]
    end
    rt["runtime<br/>npm --prefix into user cache"]
    nodejs["nodejs-wheel<br/>(Node from the pip install)"]
    rep["report: text / JSON"]

    cli --> orch
    orch --> r1 & r2 & r3 & ref & st & pol
    r2 & r3 & st -.ensure.-> rt
    rt --> nodejs
    r1 & r2 & r3 & ref & st & pol --> rep
```

External engines are ensured **before** any checking starts: a tool that
cannot be made available aborts the run with exit code 2. Tool processes
that crash or time out are environment failures, not findings — and never a
reason to fall back to a built-in check.

## Development

```console
pip install -e ".[dev]"
pytest                       # unit tests, no network
MD_CHECK_ITEST=1 pytest      # integration tests over the real toolchain
ruff check . && ruff format --check .
```

## Status

Early development (0.1.x). Planned: lychee URL backend as an option, CI
matrix, PyPI release. The npm package versions are pinned in
`src/md_check/runtime/npmpkg.py` and verified by the integration tests.
