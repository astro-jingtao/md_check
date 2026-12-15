# CLI reference

Every flag and exit code of the three commands. The first argument decides which one runs: `check`, `format`, and `runtime` are subcommands, anything else is the check flow too (bare `mdc docs/` = `mdc check docs/`) — pass `./check` or an absolute path to check a file or directory that is itself named like a subcommand.

## `mdc check` — check

```console
mdc check [paths ...] [--layers LIST] [--no-<layer>] [--json]
          [--config FILE] [--no-color] [--no-runtime-download]
```

Checks Markdown documents and reports findings (see [rules.md](rules.md)). Directories are searched recursively for `.md` and `.markdown` files, skipping hidden and build directories; plain files are accepted whatever their suffix. `[global.files] exclude` patterns apply to discovered files (explicitly passed files are exempt). A file whose bytes do not decode cleanly — not readable under any of `[global.content] read_encodings` (UTF-8 alone by default; a byte-order mark names its codec first) — earns one warning on stderr, `warning: <file> — its bytes are not clean utf-8 text; findings on it may be unreliable` or, with several read encodings, `warning: <file> — its bytes are not text in any read encoding (tried utf-8, gbk); …`, because its findings are computed over what md-check could read; the warning does not change the exit code.

| Flag | Meaning |
| --- | --- |
| `paths` | files or directories to check (default: the current directory) |
| `--layers LIST` | comma-separated layer subset: `render,reference,markdownlint,content`; a layer that is none of them stops the run with exit 2 and the hint — `mdc: config error: --layers: unknown layers ['Render'] (allowed: content, markdownlint, reference, render) — did you mean render?` |
| `--no-render`, `--no-reference`, `--no-markdownlint`, `--no-content` | skip one layer (cumulative; `--layers` wins when both are given) |
| `--json` | JSON report on stdout instead of text — `findings` array, a `messages` array carrying the run's runtime messages verbatim (the `warning:` / `note:` lines the text mode prints on stderr: an undecodable file, a leftover `.markdownlint*` file, a link target that could not be parsed), plus a `summary` object — `errors`, `warnings`, `infos`, the counts of findings at each level; UTF-8 |
| `--config FILE` | read this `.md-check.toml` instead of searching upward from the working directory |
| `--no-color` | disable ANSI severity colors |
| `--no-runtime-download` | never install npm packages; a missing package stops the run (offline/CI; same as `[runtime] auto_download = false`) |
| `--version`, `--help` | version banner / usage |

Exit codes: `0` no errors (warnings allowed), `1` error findings, `2` usage, configuration, or environment failure — including a rule whose external tool cannot be made available.

## `mdc format` — format

```console
mdc format [paths ...] [--check | --diff] [--json]
                [--config FILE] [--no-runtime-download]
```

Rewrites documents in place: md-check's own formatters first (frontmatter repair into the declared dialect, CJK-Latin spacing, paragraph joins), then markdownlint's fixers (on by default; `[format] not_format = ["markdownlint"]` turns them all off), then whichever of the two last received a change over the documents the other changed — a fix can uncover own-formatter work and an own rewrite markdownlint work — until a pass changes nothing or `[format] max_rounds` (default 10) is reached; a document still changing at the cap is named in a stderr warning that lists the rules which changed it in the last round (`warning: <file> — formatting did not settle within 10 rounds: <rule> and <rule> kept changing it`; the places to look, and what `not_format` vetoes) and keeps its last text. markdownlint fixes under the same rule selection the check flow reports — rules the effective `ignore` vetoes are not fixed, under a `select` narrower than markdownlint's layer every other markdownlint rule is turned off for the fix run, so exactly its rules fix — shaped further by `[format] would_format` / `not_format` (the three content-rewriting fixers MD010, MD014, MD044 are fix-off until `would_format` names them; see [config.md](config.md), per-rule fix defaults in [rules.md](rules.md)). Document discovery matches the check command. Each file is written back the way it was read — its byte-order mark, its encoding (UTF-8, UTF-16, or UTF-32, named by the mark; or whatever `[global.content] read_encodings` read it as), and its line-ending style (LF, CRLF, or CR) all survive a rewrite — unless the storage conventions under `[global.content]` apply to the file (`encoding_mismatch.expected` and `line_ending_mismatch.expected`, `utf-8` and `lf` by default; a rule switched off — `encoding_mismatch = false` — leaves that half the file's own; with `line_ending_mismatch.expected = "git"` the convention is the line ending the repository's git configuration gives each file): a file the convention's rule reports is then written the convention's way — a legacy file read through `read_encodings` is transcoded — and a file that changes only its storage counts as a change — a `would reformat` line under `--check`, and under `--diff` one line naming before and after (`<file>: utf-16-le with a byte-order mark, crlf line endings -> utf-8, lf line endings`; a transcoded file names its read codec, `gbk, crlf line endings -> utf-8, crlf line endings`), followed by the patch whenever the bytes the write-back would spell differ from the file's — a pure line-ending conversion is a whole-file patch, as `git diff` prints a byte change. The same line appears for a mixed-line-ending file that a text change rewrites while `line_ending_mismatch` is off: no rule reports the file, but the write-back spells it one way — CRLF throughout when it holds any CRLF, else LF — and `--diff` says so (`<file>: utf-8, mixed lf and crlf line endings -> utf-8, crlf line endings`). A file whose bytes do not decode cleanly in its encoding (invalid sequences, or a NUL — UTF-16 text carrying no mark) is never rewritten: format leaves it as written with one warning per file, in every mode, and `--check` does not list it. So is a file the encoding rule flags whose text the declared codec cannot carry (an emoji under `gbk`): the warning names the character.

Leftover `.markdownlint*` files are read by neither flow: the embedded settings govern every document. Each distinct leftover earns one warning (`warning: discovered <file> … md-check does not read it; move its settings into global.markdownlint or per-file."<glob>".markdownlint`) so a migration gets a pointer instead of silence.

The markdownlint tables of a run — `[global.markdownlint]`, the matching `[per-file]` tables, and the files they `extends` — are read by md-check before markdownlint runs, on both flows. A rule settings table given to a rule that is off earns one warning per rule and table (`warning: global.markdownlint: MD013 is given options but stays off — global.markdownlint turns it off (default = false); add enabled = true to its table, or drop the options`): the rule does not run with those options, on either flow. An `extends` file that cannot be read or holds an entry the rule set does not take stops the run with exit 2, naming the file.

| Flag | Meaning |
| --- | --- |
| `paths` | files or directories to format (default: the current directory) |
| `--check` | report the files format would change (`would reformat: <file>`), write nothing |
| `--diff` | print what would change — a storage change in words, then a patch shaped like `git diff` output: removed lines carry the file's line endings as stored, added lines the write-back's, a last line without a newline carries git's marker, and the headers name the path relative to the working directory (forward slashes), so the output applies with `git apply` — write nothing; one report per file, back to back, ending on the last diff line |
| `--json` | JSON report on stdout instead of text, in every mode (composes with `--check` and `--diff`) — a `changed` array with one object per document format wrote, or would write under a preview mode: `file`, `storage` when the write-back changes how the file is stored (the text mode's line in words, `gbk, crlf line endings -> utf-8, lf line endings`), and under `--diff` `diff`, the same patch the text mode prints; plus a `messages` array carrying the run's runtime messages verbatim — the `warning:` lines the text modes print on stderr (a file left as written, a document that did not settle, a leftover `.markdownlint*` file, a dead `would_format` entry); UTF-8 |
| `--config FILE` | read this `.md-check.toml` instead of searching |
| `--no-runtime-download` | never install npm packages; a missing package stops the run |

`--check` and `--diff` are mutually exclusive. Both preview the full two-phase flow without keeping any change — nothing but the final write-back ever touches the documents: fixing happens in memory (the fixer returns text), so the documents stay byte-identical through even a hard crash.

`--json` reports; it never previews by itself: without `--check` or `--diff` the files are rewritten and the report lists them (the write mode's `reformatted N files` line stays off — the list says it); with a preview mode nothing is written and the report lists what would change. The exit codes are the same as without `--json`.

```json
{
  "changed": [
    {
      "file": "docs/legacy/guide.md",
      "storage": "gbk, crlf line endings -> utf-8, lf line endings"
    }
  ],
  "messages": [
    "warning: left docs/notes.md as written — its bytes are not clean utf-8 text; a rewrite would change what the file says"
  ]
}
```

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
| `MD_CHECK_CACHE` | move the npm package cache (default: the platformdirs user cache — `%LOCALAPPDATA%\md-check\md-check\Cache` on Windows, `~/.cache/md-check` on Linux, `~/Library/Caches/md-check` on macOS); `mdc runtime status` shows the active location |

Configuration precedence everywhere: CLI flags over the config file over built-in defaults; `--config FILE` replaces the upward search, it does not add to it. The schema is [config.md](config.md).
