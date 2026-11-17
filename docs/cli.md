# CLI reference

Every flag and exit code of the three commands. The first argument decides which one runs: `check`, `format`, and `runtime` are subcommands, anything else is the check flow too (bare `mdc docs/` = `mdc check docs/`) — pass `./check` or an absolute path to check a file or directory that is itself named like a subcommand.

## `mdc check` — check

```console
mdc check [paths ...] [--layers LIST] [--no-<layer>] [--json]
          [--config FILE] [--no-color] [--no-runtime-download]
```

Checks Markdown documents and reports findings (see [rules.md](rules.md)). Directories are searched recursively for `.md` and `.markdown` files, skipping hidden and build directories; plain files are accepted whatever their suffix. `[global.files] exclude` patterns apply to discovered files (explicitly passed files are exempt).

| Flag | Meaning |
| --- | --- |
| `paths` | files or directories to check (default: the current directory) |
| `--layers LIST` | comma-separated layer subset: `render,reference,lint,content` |
| `--no-render`, `--no-reference`, `--no-lint`, `--no-content` | skip one layer (cumulative; `--layers` wins when both are given) |
| `--json` | JSON report on stdout instead of text — `findings` array plus an `errors`/`warnings`/`infos` summary, UTF-8 |
| `--config FILE` | read this `.md-check.toml` instead of searching upward from the working directory |
| `--no-color` | disable ANSI severity colors |
| `--no-runtime-download` | never install npm packages; a missing package stops the run (offline/CI; same as `[runtime] auto_download = false`) |
| `--version`, `--help` | version banner / usage |

Exit codes: `0` no errors (warnings allowed), `1` error findings, `2` usage, configuration, or environment failure — including an enabled engine whose packages cannot be made available.

## `mdc format` — format

```console
mdc format [paths ...] [--check | --diff]
                [--config FILE] [--no-runtime-download]
```

Rewrites documents in place: md-check's own formatters first (frontmatter repair into the declared dialect, CJK-Latin spacing), then markdownlint-cli2's fixers when `[format] markdownlint_fix` is on (the default). markdownlint-cli2 fixes under the same rule selection the check flow reports — rules the effective `ignore` vetoes are not fixed, a `select` narrower than the lint layer is translated disable-all-then-enable so exactly its rules fix — shaped further by `[format] would_format` / `not_format` (the three content-rewriting fixers MD010, MD014, MD044 are fix-off until `would_format` names them; see [config.md](config.md), per-rule fix defaults in [rules.md](rules.md)). Document discovery matches the check command; line endings of each file are preserved.

One wall: a document governed by a `.markdownlint*` file that markdownlint-cli2 discovers is never rewritten — md-check warns (`warning: discovered <file> …`) and skips it, own formatters included, because the discovered file replaces the embedded settings wholesale. `mdc check` warns the same way but still reports (markdownlint-cli2 applies the discovered file); move the settings into `[per-file]` sections to bring the subtree back under one configuration file.

| Flag | Meaning |
| --- | --- |
| `paths` | files or directories to format (default: the current directory) |
| `--check` | report the files format would change (`would reformat: <file>`), write nothing |
| `--diff` | print unified diffs of what would change, write nothing |
| `--config FILE` | read this `.md-check.toml` instead of searching |
| `--no-runtime-download` | never install npm packages; a missing package stops the run |

`--check` and `--diff` are mutually exclusive. Both preview the full two-phase flow without keeping any change — nothing but the final write-back ever touches the documents: markdownlint-cli2 fixes `<file>.mdc-fmt-*` sibling copies in each file's own directory (a copy anywhere else would be fixed under a different `.markdownlint*` configuration chain) and returns their text. A hard crash mid-preview can at worst leave an inert sibling copy behind — never discovered as a document, deletable at any time; the documents themselves stay byte-identical.

Exit codes: `0` success (write mode rewrote what it rewrote; preview modes found nothing to change), `1` preview modes found files that would change, `2` usage, configuration, or environment failure.

## `mdc runtime` — npm tool cache

```console
mdc runtime {status,ensure,clean,update} [--config FILE]
```

| Action | Meaning |
| --- | --- |
| `status` | show the cache directory and which tool packages (markdownlint, katex, mermaid) are ready |
| `ensure` | install any missing packages (CI warm-up) |
| `clean` | drop the cached packages |
| `update` | reinstall the pinned versions |

Exit codes: `0` success, `2` usage or environment failure (a download that cannot complete, for example).

## Environment

| Variable | Meaning |
| --- | --- |
| `MD_CHECK_CACHE` | move the npm package cache (default: the platform user cache — `%LOCALAPPDATA%\md-check` on Windows, `~/.cache/md-check` elsewhere); `mdc runtime status` shows the active location |

Configuration precedence everywhere: CLI flags over the config file over built-in defaults; `--config FILE` replaces the upward search, it does not add to it. The schema is [config.md](config.md).
