# Configuration reference

Everything `.md-check.toml` can carry. md-check looks for the file in the working directory and each ancestor (an explicit `--config FILE` overrides the search); CLI flags win over the file, built-in defaults fill the rest. A file that is not valid TOML, carries an unknown section or key, or holds a value outside its allowed set stops the run with exit code 2 and the reason — no silently ignored settings.

```toml
[render]
math_engine = "katex"        # katex | off
mermaid_engine = "mermaid"   # mermaid | off

[style]
engine = "markdownlint"      # markdownlint | off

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
exclude = ["inbox"]

[policy]
forbidden_words = ["TODO", "FIXME"]
alt_min_length = 0
[policy.frontmatter]
required = ["title"]
[[policy.required_titles]]
title = "Usage"
level = 2
parent = "Guide"

[lint]
ignore = ["MD024"]           # rule patterns dropped everywhere

[lint.severity]
"reference.anchor-missing" = "error"

[lint.per-file."docs/legacy/*.md"]
ignore = ["MD013", "policy.forbidden-word"]

[lint.per-file."CHANGELOG.md".markdownlint]
MD013 = { line_length = 120 }

[lint.per-file."docs/guides/*.md".policy]
required_titles = [{ title = "Usage", level = 2 }]
```

## `[files]` — document discovery

`exclude` holds fnmatch patterns. A pattern drops a file when it matches the file's slash-separated path relative to its discovery root (`*` crosses directory boundaries) or any single path component. Hidden and build directories (`.git`, `.claude`, `node_modules`, `__pycache__`, …) are never descended into during directory discovery; files passed explicitly on the command line are exempt from every discovery filter.

## `[render]` and `[reference]` — engine selection

`[render] math_engine` (`katex` | `off`) and `mermaid_engine` (`mermaid` | `off`) select the render layer's engines; `[reference] url_check` (`builtin` | `off`) the URL checker. `off` stops that engine's rules only — the layer's built-in rules keep running, and a missing engine that is still enabled aborts the run (exit 2), never a silent skip. No `builtin` engine value exists: external tools own their layers.

`[reference.url] timeout_ms` (default `10000`) bounds each request; `methods` (default `["head", "get"]`, both spellings allowed, list non-empty) is tried in order — a HEAD answered 404/405/501 falls through to GET.

## `[runtime]` — npm tool cache

`auto_download` (default `true`) installs missing npm packages (markdownlint-cli2, KaTeX, Mermaid) into the user cache on first use; `false` (or `--no-runtime-download`) makes a missing package stop the run. `npm_registry` and `proxy` pass through to npm for mirror and proxy setups. The `MD_CHECK_CACHE` environment variable moves the cache directory (`md-check runtime status` shows it); `md-check runtime ensure` pre-populates it.

## `[style.markdownlint]` — embedded markdownlint-cli2 configuration

The table is a markdownlint-cli2 configuration written as TOML, passed to the engine verbatim as its base configuration. Allowed keys — everything markdownlint-cli2 reads for linting semantics:

- `config` — the rule settings: rule ids at this level, a rule's options nested under its id, `extends` referencing a rules file.
- `customRules`, `modulePaths`, `markdownItPlugins`, `frontMatter`, `noInlineConfig` — markdownlint-cli2's own keys, same meanings as in a `.markdownlint-cli2.jsonc`.

Keys steering the engine's output, file discovery, fixing, or per-file patching are rejected with the md-check job that owns them: `outputFormatters`, `noBanner`, `noProgress`, `showFound` (md-check wires the JSON output formatter), `fix` (md-check never rewrites documents), `globs`, `ignores`, `gitignore` (file selection belongs to `[files]`), `overrides` (per-glob rule settings belong in `[lint.per-file."<glob>".markdownlint]`). Unknown keys are a configuration error — markdownlint-cli2 itself ignores them silently, so md-check is the typo net. Values must be JSON-representable (TOML dates are not).

Relative paths (`config.extends`, `customRules`, `modulePaths`, `markdownItPlugins` module references) resolve against the directory of the .md-check.toml. A `.markdownlint-cli2.*` file discovered next to a linted file overrides the embedded settings, exactly as it overrides a project-root config file in a plain markdownlint-cli2 run.

## `[policy]` — project rules

- `forbidden_words` — list of strings flagged in prose; case-sensitive, substring-based. Code blocks, code spans, math (display and inline), and frontmatter are excluded.
- `alt_min_length` — integer >= 0; `0` (the default) disables the alt-length check.
- `frontmatter.required` — list of keys a frontmatter block must carry; checked only when the document has frontmatter.
- `required_titles` — array of tables (`[[policy.required_titles]]`): `title` (required, the heading text), `level` (optional, exact heading level 1-6), `parent` (optional, the text of a heading this one must nest under — transitively). A requirement is met when any one heading with the text satisfies every constraint; the empty list runs no check.

## `[lint]` — rule selection, severity, per-file handling

One home for everything about *which rules run and how their findings are treated*, shaped after ruff's lint model. A **rule pattern** is an exact id (`policy.forbidden-word`), a bare markdownlint name (`MD013`, matching `style.MD013`), or a layer prefix (`policy` or `policy.`, matching every policy rule).

- **`select`** — list of rule patterns admitting rules; default `["all"]`, alone and not combinable with other patterns. A rule runs only when a select pattern admits it.
- **`ignore`** — list of rule patterns vetoing rules, subtracted from the selection. Disabling a rule is `ignore`, never a severity value.
- **`[lint.severity]`** — any rule id mapped to `error`, `warn`, or `info` re-levels its findings; there is no `off` value. Style findings default to `warn`, everything else to its provider default.
- **`[lint.per-file."<glob>"]`** — per-glob handling for the files the glob selects (below).

When the selection cannot admit any rule of a layer, that layer's engine is not started at all — `select = ["policy"]` never spawns markdownlint-cli2.

### `[lint.per-file."<glob>"]` — per-glob handling

Each section carries any of three keys:

```toml
[lint.per-file."docs/legacy/*.md"]
ignore = ["MD013", "policy.forbidden-word"]     # silence these rules here

[lint.per-file."CHANGELOG.md".markdownlint]     # engine-level rule settings here
MD013 = { line_length = 120 }                   # only these files lint at 120

[lint.per-file."docs/guides/*.md".policy]       # policy settings for these files
required_titles = [{ title = "Usage", level = 2 }]
forbidden_words = ["WIP"]
```

- **`ignore`** — a list of rule patterns whose findings are dropped for matching files.
- **`markdownlint`** — a table of markdownlint rule settings, the same shape as `[style.markdownlint.config]`, layered *onto* that base table for the matching files only: change a rule's parameters, enable a rule the base disabled, or disable one it enabled (set the id to `false`). There is no replace mode — the base table always applies, exactly as markdownlint-cli2's own per-file overrides always merge. This is the single per-glob channel into the style engine: md-check translates these sections into the engine's own per-file mechanism internally — no glob ever reaches the engine, so its glob dialect (`*` not crossing `/`) never applies.
- **`policy`** — a table with the same keys as `[policy]` (`forbidden_words`, `alt_min_length`, `frontmatter.required`, `required_titles`); each key set here replaces the global value for the matching files, so `required_titles` can demand headings only these files need.

Every section whose glob matches a file contributes — there is no first-match rule. `ignore` patterns accumulate across all matching sections; a later section's `markdownlint` rule id or `policy` key replaces an earlier one's. A glob matches a finding's file when it fnmatches any spelling of the path: as md-check displays it (POSIX-normalized), absolute, or relative to the working directory. `*` crosses `/`, as in `[files] exclude` — `docs/*.md` also matches `docs/deep/a.md`.

## Migration from the pre-`[lint]` spelling

`[severity]` and `[per-file."<glob>"]` as top-level sections are rejected with a migration hint. The mapping:

- `[severity] "style.MD013" = "off"` → `[lint] ignore = ["MD013"]`; other severity values move to `[lint.severity]`.
- `[per-file."g"] ignore = [...]` → `[lint.per-file."g"] ignore = [...]`.
- `[per-file."g".severity]` → global `[lint.severity]` (per-file re-leveling no longer exists; silence the rule per file with `ignore` instead).
- `[per-file."g".markdownlint.config] MD013 = {...}` → `[lint.per-file."g".markdownlint] MD013 = {...}` (one level flatter; `combine` is gone — settings always merge onto the base table, so `combine = "replace"` has no direct spelling: disable the base rules you do not want in the per-file table instead).
