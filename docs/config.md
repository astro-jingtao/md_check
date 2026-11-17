# Configuration reference

Everything `.md-check.toml` can carry. md-check looks for the file in the working directory and each ancestor (an explicit `--config FILE` overrides the search); CLI flags win over the file, built-in defaults fill the rest. A file that is not valid TOML, carries an unknown section or key, or holds a value outside its allowed set stops the run with exit code 2 and the reason — no silently ignored settings.

The schema has four top-level sections. `[runtime]` configures the npm tool cache; `[format]` configures `mdc format`; `[global]` holds the check settings every document runs under, one sub-table per check area (`files`, `render`, `reference`, `content`, `lint`); `[per-file."<glob>"]` re-scopes those settings to the files a glob selects.

A complete, commented example lives in [md-check.example.toml](md-check.example.toml).

```toml
[runtime]
auto_download = true
npm_registry = ""            # e.g. https://registry.npmmirror.com
proxy = ""                   # e.g. http://127.0.0.1:10800

[format]
markdownlint_fix = true      # let mdc format run markdownlint's fixers

[global.files]
exclude = ["inbox"]

[global.render]
math_engine = true           # false stops the KaTeX engine only
mermaid_engine = true        # false stops the Mermaid engine only

[global.reference]
url_check = true             # false stops URL reachability checks

[global.reference.url]
timeout_ms = 10000
methods = ["head", "get"]

[global.content]
forbidden_words = ["TODO", "FIXME"]
alt_min_length = 0

[global.content.frontmatter]
format = "yaml"              # yaml | toml | json
required = ["title"]

[[global.content.required_titles]]
title = "Usage"
level = 2
parent = "Guide"

[global.lint]
enabled = true               # false stops the markdownlint engine entirely
select = ["all"]
ignore = ["MD024"]

[global.lint.severity]
"reference.anchor-missing" = "error"

[global.lint.markdownlint.config]
MD013 = { line_length = 100 }

[per-file."docs/legacy/*.md".lint]
ignore = ["MD013", "content.forbidden-word"]

[per-file."CHANGELOG.md".lint.markdownlint]
MD013 = { line_length = 120 }

[per-file."docs/guides/*.md".content]
required_titles = [{ title = "Usage", level = 2 }]
```

## `[runtime]` — npm tool cache

`auto_download` (default `true`) installs missing npm packages (markdownlint-cli2, KaTeX, Mermaid) into the user cache on first use; `false` (or `--no-runtime-download`) makes a missing package stop the run. `npm_registry` and `proxy` pass through to npm for mirror and proxy setups. The `MD_CHECK_CACHE` environment variable moves the cache directory (`mdc runtime status` shows it); `mdc runtime ensure` pre-populates it.

## `[format]` — format flow

Format is the write side of check: what it fixes is a subset of what check reports, never more. A rule the effective check selection filters out — `enabled`, `select`, `ignore`, per-file sections included — is never fixed, whatever this section says. On top of that:

- `markdownlint_fix` (default `true`) — run markdownlint-cli2's fixers alongside md-check's own formatters.
- `not_format` (default `[]`) — rule patterns whose fixes are vetoed; the check keeps reporting them. `lint` vetoes the whole engine phase, `content` both own formatters.
- `would_format` (default `[]`) — rule patterns re-enabling fixes that are off by default.

A `would_format` pattern that cannot deliver — the named rule's fix is off anyway because the engine fixer is off, the lint engine is off, or the global check selection (`select`/`ignore`) never reports the rule — prints one warning per dead rule when `mdc format` starts, since the re-enable is then dead weight and almost certainly a configuration mistake. Per-file selections shape individual files legitimately and never trigger the warning.

The default fix table:

| Rule | Fixed by default | Note |
| --- | --- | --- |
| `content.frontmatter-dialect` | yes | own formatter: rewrites a misdialected frontmatter block in the project's dialect |
| `content.cjk-latin-spacing` | yes | own formatter: inserts or collapses the space |
| every engine fixer except the three below | yes | rendering-preserving fixes by design |
| `lint.MD010` | no — `would_format` opts in | rewrites content: hard tabs become spaces, inside code blocks too |
| `lint.MD014` | no — `would_format` opts in | rewrites content: strips `$` command prompts |
| `lint.MD044` | no — `would_format` opts in | rewrites content: proper names re-spelled |

The engine fixer runs under the same selection the check flow reports: rules the effective `ignore` vetoes are not fixed, and files whose effective `select` is narrower than the whole lint layer are not fixed at all (an id-level translation of a narrow select would need the engine's full rule universe to invert). Fixes are partial by design — a rule's remaining violations stay the check flow's findings.

## `[global.files]` — document discovery

`exclude` holds fnmatch patterns. A pattern drops a file when it matches the file's slash-separated path relative to its discovery root (`*` crosses directory boundaries) or any single path component. Hidden and build directories (`.git`, `.claude`, `node_modules`, `__pycache__`, …) are never descended into during directory discovery; files passed explicitly on the command line are exempt from every discovery filter.

## `[global.render]` — render engines

`math_engine` and `mermaid_engine` (booleans, default `true`) enable the KaTeX and Mermaid engines. `false` stops that engine's rules only — the layer's built-in rules keep running — and an engine that is enabled but cannot be made available aborts the run (exit 2), never a silent skip.

`latex_delimiters` (`parse` | `ignore` | `forbid`, default `forbid`) picks how `\(`/`\[` delimiters and their closers are treated — most Markdown readers do not render `\(…\)` as math. `parse` treats them as math (shape-checked by `render.latex-delimiters`, compiled by KaTeX); `ignore` treats them as plain text; `forbid` makes every occurrence an error.

## `[global.reference]` — URL checks

`url_check` (boolean, default `true`) enables the http(s) reachability check; the layer's built-in reference rules always run.

`[global.reference.url] timeout_ms` (default `10000`) bounds each request; `methods` (default `["head", "get"]`, both spellings allowed, list non-empty) is tried in order — a HEAD answered 404/405/501 falls through to GET.

## `[global.content]` — project content rules

- `forbidden_words` — words flagged in prose; case-sensitive, substring-based. Code blocks, code spans, math (display and inline), and frontmatter are excluded. An entry is a plain string (banned everywhere, default finding text `forbidden word '<word>'`) or a table `{ words = [...], title = "...", message = "..." }`: `words` is the required non-empty word list; `title` (optional) bans the group's words only inside the sections under a heading with that exact text, nested deeper sections included; `message` (optional) replaces the default finding text for every word in the group.
- `alt_min_length` — integer >= 0; `0` (the default) disables the alt-length check.
- `cjk_latin_spacing` — boolean, default `true`: flag CJK text meeting Latin letters or digits without exactly one space between them (rule `content.cjk-latin-spacing`); `mdc format` applies the fixes. Documents without CJK text are never touched.
- `frontmatter.format` — the dialect a project's frontmatter blocks are written in: `yaml` (the default; `---` … `---`), `toml` (`+++` … `+++`), or `json` (`---` … `---` with a JSON body). A block written in another dialect is detected and flagged under `content.frontmatter-dialect`, and `mdc format` rewrites it in the declared dialect; a block already valid in it is never rewritten.
- `frontmatter.required` — list of keys a frontmatter block must carry; checked only when the document has frontmatter.
- `required_titles` — array of tables (`[[global.content.required_titles]]`): `title` (required, the heading text), `level` (optional, exact heading level 1-6), `parent` (optional, the text of a heading this one must nest under — transitively). A requirement is met when any one heading with the text satisfies every constraint; the empty list runs no check.

## `[global.lint]` — lint engine and rule handling

- **`enabled`** (boolean, default `true`) — `false` stops the markdownlint engine entirely (same as `--no-lint`); findings from it never appear.
- **`select`** — list of rule patterns admitting rules; default `["all"]`, alone and not combinable with other patterns. A rule runs only when a select pattern admits it.
- **`ignore`** — list of rule patterns vetoing rules, subtracted from the selection. Disabling a rule is `ignore`, never a severity value.
- **`[global.lint.severity]`** — any rule id mapped to `error`, `warn`, or `info` re-levels its findings; there is no `off` value. Lint findings default to `warn`, everything else to its provider default.

A **rule pattern** is an exact id (`content.forbidden-word`), a bare markdownlint name (`MD013`, matching `lint.MD013`), or a layer prefix (`content` or `content.`, matching every content rule). When the selection cannot admit any rule of a layer, that layer's engine is not started at all — `select = ["content"]` never spawns markdownlint-cli2.

### `[global.lint.markdownlint]` — embedded markdownlint-cli2 configuration

The table is a markdownlint-cli2 configuration written as TOML, passed to the engine verbatim as its base configuration. Allowed keys — everything markdownlint-cli2 reads for linting semantics:

- `config` — the rule settings: rule ids at this level, a rule's options nested under its id, `extends` referencing a rules file.
- `customRules`, `modulePaths`, `markdownItPlugins`, `frontMatter`, `noInlineConfig` — markdownlint-cli2's own keys, same meanings as in a `.markdownlint-cli2.jsonc`.

Keys steering the engine's output, file discovery, fixing, or per-file patching are rejected with the md-check job that owns them: `outputFormatters`, `noBanner`, `noProgress`, `showFound` (md-check wires the JSON output formatter), `fix` (md-check never rewrites documents), `globs`, `ignores`, `gitignore` (file selection belongs to `[global.files]`), `overrides` (per-glob rule settings belong in `[per-file."<glob>".lint.markdownlint]`). Unknown keys are a configuration error — markdownlint-cli2 itself ignores them silently, so md-check is the typo net. Values must be JSON-representable (TOML dates are not).

Relative paths (`config.extends`, `customRules`, `modulePaths`, `markdownItPlugins` module references) resolve against the directory of the .md-check.toml. A `.markdownlint-cli2.*` file discovered next to a linted file overrides the embedded settings, exactly as it overrides a project-root config file in a plain markdownlint-cli2 run.

## `[per-file."<glob>".<area>]` — per-glob settings

Each section carries any of the four check areas — `render`, `reference`, `content`, `lint` — with the same keys and validation as its `[global.<area>]` counterpart (`files` selects the documents themselves and cannot be scoped):

```toml
[per-file."docs/legacy/*.md".lint]
ignore = ["MD013", "content.forbidden-word"]     # silence these rules here

[per-file."CHANGELOG.md".lint.markdownlint]      # engine-level rule settings here
MD013 = { line_length = 120 }                    # only these files lint at 120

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
- **`content`** — each key set here replaces the global value for the matching files, so `required_titles` can demand headings only these files need.
- **`lint`** — `enabled`, `select`, and severity rule ids set here replace the global value for the matching files (`enabled = false` keeps the files out of the engine run entirely); `ignore` patterns add to the global list; `markdownlint` is a table of markdownlint rule settings — the same shape as `[global.lint.markdownlint.config]` — layered *onto* that base table for the matching files only: change a rule's parameters, enable a rule the base disabled, or disable one it enabled (set the id to `false`). There is no replace mode — the base table always applies, exactly as markdownlint-cli2's own per-file overrides always merge.

Every section whose glob matches a file contributes — there is no first-match rule. For scalar keys and tables, a later section's setting replaces an earlier one's; `ignore` patterns accumulate; `markdownlint` rule-settings tables merge per rule id. A glob matches a finding's file when it fnmatches any spelling of the path: as md-check displays it (POSIX-normalized), absolute, or relative to the working directory. `*` crosses `/`, as in `[global.files] exclude` — `docs/*.md` also matches `docs/deep/a.md`.
