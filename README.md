# md-check

[![CI](https://github.com/astro-jingtao/md_check/actions/workflows/ci.yml/badge.svg)](https://github.com/astro-jingtao/md_check/actions/workflows/ci.yml)

Markdown QA for authors, reviewers, and agents. md-check examines whether a finished Markdown delivery has defects: can the target renderer accept it (**render**), do references point at real targets (**reference**), does the writing follow Markdown conventions (**markdownlint**), and are project content rules satisfied (**content**) — not whether the prose reads well.

Not another Markdown linter. The Markdown-conventions rules are [markdownlint](https://github.com/DavidAnson/markdownlint)'s — the library, driven directly, a rule set next to md-check's own — math is compiled by [KaTeX](https://katex.org/) (the renderer GitHub uses), and Mermaid diagrams are parsed by real [Mermaid](https://mermaid.js.org/). Built-in checks exist only where external tools genuinely do not cover the ground — and when a rule that needs an external tool is on and the tool cannot be made available, md-check fails loudly with exit code 2 instead of silently degrading to a built-in substitute.

## Install

md-check installs as a standalone tool with [uv](https://docs.astral.sh/uv/), isolated from any Python environment you have active:

```console
uv tool install git+https://github.com/astro-jingtao/md_check
uvx --from git+https://github.com/astro-jingtao/md_check mdc --version
```

The first command installs the tool permanently (`mdc` on PATH); the second runs it once without installing anything. Once md-check is published to PyPI, both shorten to `uv tool install md-check` / `uvx --from md-check mdc`.

Node.js arrives with the Python package (via the [nodejs-wheel](https://pypi.org/project/nodejs-wheel-binaries/) wheel), so there is no Node, npm, or toolchain setup. The npm packages (markdownlint, KaTeX, Mermaid) install automatically into a user cache directory on first use — announced on stderr, before anything is fetched. Offline or locked-down environments use `--no-runtime-download` (or `[runtime] auto_download = false`): missing packages then stop the run with a visible error and a fix hint, never a silent skip.

## Usage

```console
mdc check README.md docs/              # all layers
mdc check --layers render,reference docs/
mdc check --no-markdownlint --json README.md   # agent-friendly JSON
mdc format docs/                       # rewrite in place
mdc format --check docs/               # what would change? write nothing
mdc format --diff docs/                # unified diffs, no writes
mdc runtime status                     # inspect the tool cache
mdc runtime ensure                     # pre-install (CI warm-up)
mdc runtime clean                      # drop cached packages
mdc runtime update                     # reinstall pinned versions
```

Exit codes: `0` no errors (warnings allowed), `1` error findings — or, for `format --check`/`--diff`, files that would change — and `2` usage, configuration, or environment failure (including a rule whose external tool cannot be made available).

Every flag and exit code of all three commands: **[docs/cli.md](docs/cli.md)**.

`mdc format` runs md-check's own safe formatters and markdownlint's fixers (on by default, except the three content-rewriting fixers MD010, MD014, and MD044, which `[format] would_format` opts into — markdownlint's other fixes preserve rendering by design; `[format] not_format` vetoes any fix by rule pattern, `markdownlint` all of markdownlint's) under the same rule selection the check flow reports.

### Claude Code skill

The package ships a Claude Agent Skill that runs the `mdc` CLI as a project's Markdown gate. `python -m md_check.skills` prints the skill directory and the deployment guide (`SKILL-DEPLOY.md` inside the package); link the directory into `~/.claude/skills/` or a project's `.claude/skills/` per that guide. Code reaches the directory through `md_check.skills.skill_dir()`.

## Layers and rules

| Layer | Rule | Source | What it checks |
| --- | --- | --- | --- |
| Render | `render.fence-unclosed` | built-in | a fenced code block whose closing fence never appears |
| Render | `render.math-adjacency` | built-in | an inline `$…$` span whose opening `$` directly follows a word character — every math-aware renderer (GitHub, Pandoc, Obsidian) swallows the span into math |
| Render | `render.math-delimiters` | built-in | an unpaired `$$` display-math delimiter |
| Render | `render.latex-delimiters` | built-in | `\(`/`\[` delimiters — every occurrence under `latex_delimiters_syntax = "plain"` (the default), an unbalanced one under `"math"` (most Markdown readers do not render `\(…\)` as math) |
| Render | `render.math-invalid` | KaTeX | every `$…$`, `$$…$$`, `\(…\)`, `\[…\]`, and ```math fence compiled by real KaTeX |
| Render | `render.mermaid-invalid` | Mermaid | every ```mermaid fence parsed by real Mermaid (`mermaid.parse`, headless) |
| Reference | `reference.link-missing` | built-in | a project-relative link or image target that does not resolve on disk |
| Reference | `reference.anchor-missing` | built-in | a fragment that is not a GitHub-style anchor of its target document, same-file or cross-file (compared percent-decoded and case-insensitively, as a GitHub page does) |
| Reference | `reference.slug-collision` | built-in | textually different headings in one document whose GitHub slugs collide (`A-B` vs `A B`) |
| Reference | `reference.path-case-mismatch` | built-in | a link path segment differing from the real filesystem entry only by letter case |
| Reference | `reference.url-unreachable` | httpx | http(s) links — written as links, or bare in prose as GitHub links them — that answer >= 400 (or fail transport) under HEAD-then-GET with one retry |
| Reference | `reference.mailto-invalid` | built-in | a `mailto:` address that is not `local@domain` |
| markdownlint | `markdownlint.MD###` | markdownlint | markdownlint's full rule set (MD001–MD060); findings default to `warn` |
| Content | `content.frontmatter-invalid` / `content.frontmatter-dialect` / `content.frontmatter-missing-key` | built-in | a leading frontmatter block that is unclosed, unparsable under `read_frontmatter_dialects` (`json`/`toml`/`yaml`, default `["json", "toml", "yaml"]` strictest first), not stored in `frontmatter_dialect.expected` (`"yaml"` by default; `mdc format` rewrites it), or missing a required key |
| Content | `content.required-title` | built-in | a configured title no heading satisfies — absent, at the wrong level, or not nested under the required parent (MD043 covers only full-sequence templates) |
| Content | `content.forbidden-word` | built-in | configured words, patterns, and language runs in prose — code blocks, code spans, math (display and inline), and frontmatter are excluded |
| Content | `content.directive-misplaced` | built-in | a rendered `md-check-disable-file` comment below the top of the document body, where it suppresses nothing |
| Content | `content.cjk-latin-spacing` | built-in | CJK text (Han, kana, Hangul) meeting Latin letters or digits without exactly one space between them; `mdc format` inserts or collapses the space |
| Content | `content.paragraph-multiline` | built-in | a paragraph written over more than one source line (off by default); `mdc format` joins the lines, an intentional hard line break keeping its line |
| Content | `content.image-alt-short` | built-in | image alt text shorter than `image_alt_short.min_length` (markdownlint's MD045 covers only an absent alt) |
| Content | `content.encoding-mismatch` / `content.line-ending-mismatch` | built-in | a file not stored in the project's declared encoding / line ending (`encoding_mismatch.expected`, `line_ending_mismatch.expected`); `mdc format` writes it the declared way |

Every rule carries an example, its default severity, its configuration switches, and its format story (whether `mdc format` fixes it, and whether that fix is on by default) in **[docs/rules.md](docs/rules.md)** — including the markdownlint MD051 / `reference.anchor-missing` overlap on same-file fragments. Required headings take either tool: markdownlint's MD043 for a document's whole heading sequence, `content.required-title` for one heading that must be present, at a given level or under a given parent. markdownlint runs at its own defaults (for example MD013 line length 80) until tuned under `[global.markdownlint]`.

## Configuration

md-check reads `.md-check.toml` from the working directory or any ancestor (`--config FILE` overrides). CLI flags win over the file.

```toml
[global.files]
exclude = ["inbox"]            # fnmatch patterns; * crosses directories

[global.render]
math_invalid = true            # every own rule is one key of its layer: true | false | { enabled, options }
latex_delimiters_syntax = "math"  # whether \(…\) and \[…\] are math for every rule

[global.reference]
url_unreachable = { bare_urls = false }  # a bare URL in prose is not fetched; GitHub links one by default

[global.markdownlint]          # markdownlint's own settings, embedded here
MD047 = false                  # rule ids at this level, options nested

[global.content]
forbidden_word = { ban = ["TODO", "FIXME"] }
line_ending_mismatch = { expected = "lf" }   # a storage convention ("crlf", "cr", "git" too; false switches the rule off); encoding_mismatch works the same way
read_encodings = ["utf-8"]     # codecs a file without a byte-order mark is tried with, in order

[global.lint]                  # rule handling for every rule, md-check's and markdownlint's
ignore = ["MD013"]             # rule patterns: ids, MD names, aliases, tags, bare names, layer prefixes

[per-file."docs/legacy/*.md".lint]
ignore = { add = ["MD013"] }   # a list written plain replaces the global one; { add = […] } extends it

[per-file."docs/legacy/*.md".content]
read_encodings = ["utf-8", "gbk"]   # read the legacy tree; the project's declared encoding converts it

[per-file."CHANGELOG.md".markdownlint]
MD013 = { line_length = 120 }  # markdownlint settings, only for these files

[per-file."docs/guides/*.md".content]
required_title = { headings = [{ title = "Usage", level = 2 }] }
```

The complete reference — every section and key, the per-file model, and the markdownlint settings surface — is **[docs/config.md](docs/config.md)**; a fully commented **[docs/md-check.example.toml](docs/md-check.example.toml)** shows every allowed entry, and **[docs/md-check.defaults.toml](docs/md-check.defaults.toml)** spells every default as a value — an absent key always means a value the file takes. Every rule of md-check's own is one key of its layer's table, named after the defect it reports, and takes `true`, `false`, or a table of `enabled` and the rule's options — the shape a markdownlint rule's setting has. Per-rule examples and every disabling switch: **[docs/rules.md](docs/rules.md)**.

A `[per-file]` table writes on `[global]` by the value's shape, whatever the key: a table field by field, a scalar and a list as a replacement, `{ add = […] }` as an addition to a list. md-check reads markdownlint's configuration itself, table by table in reading order — `[global.markdownlint]`, then the matching `[per-file]` tables, plus the files they `extends` — and hands the library one resolved entry per rule; the library never receives a table of the user's. A rule runs only when something turned it on: a settings table without `enabled` (`MD009 = { br_spaces = 2 }`) carries options and leaves the rule's state as it is, and options given to a rule that is off are reported as a warning.

Letter case follows the name. Everything that names an entry of the configuration — a section, a key, a rule's option, a value of an allowed set, a rule pattern, a glob, the verb of an `md-check-` directive — is matched exactly, and a case variant is an unknown name with the hint. What names something outside it follows that thing's own convention: an encoding name is Python's (`UTF-8` is `utf-8`), a language preset of `forbidden_word.ban` and a Markdown file's suffix are matched without case (`en`, `README.MD`), a fence's info string is compared as GitHub's parser compares it (```` ```Math ```` is a plain code block), and a link fragment as a GitHub page matches it (percent-decoded, case-insensitively).

The cache location defaults to the platformdirs user cache (`%LOCALAPPDATA%\md-check\md-check\Cache` on Windows, `~/.cache/md-check` on Linux, `~/Library/Caches/md-check` on macOS) and can be moved with the `MD_CHECK_CACHE` environment variable — CI can pre-populate it with `mdc runtime ensure`.

## Architecture

`cli.py` is the only layer of the check and format flows that reads the environment: it parses the configuration once, `document/` reads and scans every document once, one provider per rule family reads that scan (`providers/external/` holds the one provider per external tool), and `report.py` renders the findings. External tools are ensured **before** any checking starts: a tool that cannot be made available aborts the run with exit code 2. Tool processes that crash or time out are environment failures, not findings — and never a reason to fall back to a built-in check. The module map and the check and format data flow are in **[docs/architecture.md](docs/architecture.md)**.

## Development

```console
pip install -e ".[dev]"
pytest                       # whole suite, the real external tools included
ruff check . && ruff format --check .
python -m md_check.schema    # regenerate docs/config.md's key entries, docs/rules.md's rule tables, and docs/md-check.defaults.toml
```

The key entries of [docs/config.md](docs/config.md) — each key's default, allowed values, and notes — are generated from the configuration table the reader validates against (`src/md_check/schema/`), so the documented defaults are the ones the code applies; a test fails when the document is stale. So is [docs/md-check.defaults.toml](docs/md-check.defaults.toml): the whole configuration with every default written out, each markdownlint rule on with its default options — loading it is loading no configuration at all, and tests fail when it is stale or when that stops being true, over `mdc check` and `mdc format` alike. The table is data, not code, in two YAML files: `keys.yaml` declares md-check's own keys — each key gathered under its name, with its default, its allowed values, and its notes — and `markdownlint.yaml` holds markdownlint's rule set — its rules, their aliases and tags, whether each carries a fixer, and every option each takes — exported from the library's own configuration schema and rule docs at the pinned version (`python -m md_check.schema --export-markdownlint` after a pin bump; a test fails when the file is stale). All four rule tables of [docs/rules.md](docs/rules.md) are rendered from the same table — each rule's row: what it flags, how its check stands by default, and whether `mdc format` fixes it — and a test fails when that document is stale.

`pytest` runs the real external tools (KaTeX, Mermaid, markdownlint) on every run: the npm packages install into `.md-check-itest-cache` on first use (git-ignored; move it with `MD_CHECK_ITEST_CACHE`), and a missing cache with no network fails the run rather than skipping it. `pytest --ignore=tests/test_integration.py` is the node-free fast loop.

## Status

Early development (0.1.x). Planned: lychee URL backend as an option, PyPI release. The npm package versions are pinned in `src/md_check/runtime/npmpkg.py` and verified by the integration tests.

## License

MIT — the terms are in [LICENSE](LICENSE).
