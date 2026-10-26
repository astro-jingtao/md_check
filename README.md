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

| Layer | Rule | Source | Why |
| --- | --- | --- | --- |
| Render | `render.fence-unclosed` | built-in | markdownlint has no unclosed-fence rule (verified: MD031/MD040/MD046/MD048 cover spacing, language, style — not closure) |
| Render | `render.math-adjacency` | built-in | a `$` pair opening inside a word (`PESM$Callback 5$`) is swallowed into math by every math-aware renderer; KaTeX never sees the delimiters, so it cannot know |
| Render | `render.math-delimiters` | built-in | unpaired `$$`, unbalanced `\(`/`\[` — unclosed delimiters produce no math token, so nothing reaches KaTeX |
| Render | `render.math-katex` | KaTeX | real compilation of every `$…$`, `$$…$$`, `\(…\)`, `\[…\]`, and ```math fence |
| Render | `render.mermaid-syntax` | Mermaid | real `mermaid.parse` via isomorphic-mermaid (jsdom DOM, no browser) |
| Reference | `reference.link-missing` | built-in | external tools do not resolve project-relative link/image targets |
| Reference | `reference.anchor-missing` | built-in | cross-file and same-file fragments against GitHub-style slugs (markdownlint's MD051 covers same-file fragments only — both firing on one defect is expected; disable one via `[severity]` if the duplication bothers you) |
| Reference | `reference.slug-collision` | built-in | textually different headings that slug-collide (`A-B` vs `A B`) — MD024 cannot see these |
| Reference | `reference.path-case-mismatch` | built-in | a link that works on Windows but 404s on case-sensitive systems |
| Reference | `reference.url-unreachable` | httpx | HEAD-then-GET with retries and a one-day result cache |
| Reference | `reference.mailto-invalid` | built-in | format check only |
| Style | `style.MD###` | markdownlint-cli2 | the full markdownlint rule set; findings default to `warn` (style is not a delivery defect until the project says so) |
| Policy | `policy.frontmatter-invalid` / `policy.frontmatter-missing-key` | built-in | frontmatter content is beyond markdownlint |
| Policy | `policy.forbidden-word` | built-in | scans prose only — code blocks, code spans, math, and frontmatter are excluded |
| Policy | `policy.image-alt-short` | built-in | alt length policy (MD045 covers presence only) |

Required headings are intentionally not a policy rule: markdownlint's MD043
already covers them — configure them in the project's markdownlint config.
Style findings run at markdownlint's own defaults (for example MD013 line
length 80); tune them in the project's `.markdownlint-cli2.*` config, which
md-check passes through.

## Configuration

md-check reads `.md-check.toml` from the working directory or any ancestor
(`--config FILE` overrides). CLI flags win over the file.

```toml
[render]
math_engine = "katex"        # katex | off — no built-in engine exists
mermaid_engine = "mermaid"   # mermaid | off

[style]
engine = "markdownlint"      # markdownlint | off
[style.markdownlint]
config = "lint-rules.json"   # bare .markdownlint.json-format rule settings,
                             # fed in via config.extends; .markdownlint-cli2.*
                             # option files are discovered automatically per
                             # file and need no setting here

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
```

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
