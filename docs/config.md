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

[severity]
"reference.anchor-missing" = "error"
"style.MD013" = "off"

[per-file."docs/legacy/*.md"]
ignore = ["MD013", "policy."]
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
- `overrides` — per-glob patches to the rule settings (expanded below).
- `customRules`, `modulePaths`, `markdownItPlugins`, `frontMatter`, `noInlineConfig` — markdownlint-cli2's own keys, same meanings as in a `.markdownlint-cli2.jsonc`.

Keys steering the engine's output, file discovery, or fixing are rejected with the md-check job that owns them: `outputFormatters`, `noBanner`, `noProgress`, `showFound` (md-check wires the JSON output formatter), `fix` (md-check never rewrites documents), `globs`, `ignores`, `gitignore` (file selection belongs to `[files]`). Unknown keys are a configuration error — markdownlint-cli2 itself ignores them silently, so md-check is the typo net. Values must be JSON-representable (TOML dates are not).

Relative paths (`config.extends`, `customRules`, `modulePaths`, `markdownItPlugins` module references) resolve against the directory of the .md-check.toml. A `.markdownlint-cli2.*` file discovered next to a linted file overrides the embedded settings, exactly as it overrides a project-root config file in a plain markdownlint-cli2 run.

### `overrides` — per-glob rule patches

`overrides` is markdownlint-cli2's own mechanism for linting some files differently. Each entry is one table with three keys:

```toml
[[style.markdownlint.overrides]]
filter = ["docs/*.md"]         # which files this entry applies to
combine = "replace"            # how this entry meets the base config

[style.markdownlint.overrides.config]
MD013 = true                   # rule settings for those files
```

- **`filter`** — a list of globs selecting files, in the same glob syntax as the engine's command-line globs: a leading `!` (or `#`) negates (`"!docs/keep.md"`). The engine matches a filter glob against each linted file's path name, spelled **relative to the engine process's working directory** — which md-check sets to the .md-check.toml's directory — so project-relative globs like `docs/*.md` work as written. This is the one path-bearing key that is *not* rewritten to an absolute path: the engine never matches absolute filter globs, so absolutizing them would silently disable the entry. Filters only narrow the files already being linted; they never add files, and when several entries' filters match one file, the engine uses the first entry.
- **`config`** — a table of rule settings, same shape as `[style.markdownlint.config]`.
- **`combine`** — `"merge"` layers the entry's settings onto the base configuration for matching files (unmentioned settings keep their base values); `"replace"` lints matching files with *only* the entry's configuration — the base `[style.markdownlint.config]` does not apply to them at all. Rules not mentioned in a replacement config still run at markdownlint's own defaults: a markdownlint config object tunes rules, it never enumerates the enabled set.

The example above means: for files under `docs/`, throw away the base rule tuning and lint with markdownlint defaults plus `MD013 = true`. Written with `combine = "merge"` instead, it would mean: keep every base setting for `docs/` and turn `MD013` on (overriding a base `MD013 = false`).

Entries are validated at load time (each needs a `filter` list, a `config` table, and `combine` of `merge`/`replace`) — a wrong shape dies inside the engine as an opaque TypeError, so md-check rejects it where the reason is readable.

## `[policy]` — project rules

- `forbidden_words` — list of strings flagged in prose; case-sensitive, substring-based. Code blocks, code spans, math (display and inline), and frontmatter are excluded.
- `alt_min_length` — integer >= 0; `0` (the default) disables the alt-length check.
- `frontmatter.required` — list of keys a frontmatter block must carry; checked only when the document has frontmatter.
- `required_titles` — array of tables (`[[policy.required_titles]]`): `title` (required, the heading text), `level` (optional, exact heading level 1-6), `parent` (optional, the text of a heading this one must nest under — transitively). A requirement is met when any one heading with the text satisfies every constraint; the empty list runs no check.

## `[severity]` — per-rule re-leveling

Any rule id maps to `error`, `warn`, `info`, or `off` (`off` removes the rule's findings). Built-in ids are `<layer>.<name>` (`render.fence-unclosed`); markdownlint rules keep their ids under the `style.` prefix (`style.MD013`).

## `[per-file."<glob>"]` — per-glob handling

Each section adds rule handling for the files its glob selects, on top of `[severity]`:

```toml
[per-file."docs/legacy/*.md"]
ignore = ["MD013", "policy.forbidden-word"]  # silence these rules here

[per-file."README.md".severity]              # re-level rules here
"style.MD040" = "error"                      # outranks the global [severity]
```

- **`ignore`** — a list of rule patterns whose findings are dropped for matching files. A pattern selects by exact id (`policy.forbidden-word`), bare markdownlint name (`MD013` matches `style.MD013`), or layer prefix (`policy` or `policy.` matches every policy rule).
- **`severity`** — a table of rule patterns to severity values, same vocabulary as `[severity]`, including `off`. Per-file entries outrank the global table — a rule disabled globally can be enabled again for selected files, and vice versa. `ignore` outranks a per-file `severity` entry for the same rule.

A glob matches a finding's file when it fnmatches any spelling of the path: as md-check displays it (POSIX-normalized), absolute, or relative to the working directory. `*` crosses `/`, as in `[files] exclude` — `docs/*.md` also matches `docs/deep/a.md`. When several globs match a file, the first `[per-file]` section in the file wins.
