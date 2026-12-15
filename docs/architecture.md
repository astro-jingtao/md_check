# Architecture

md-check is one document scan feeding one provider per rule family, behind a command line that is the only layer of the check and format flows reading the environment: `cli.py` parses arguments and the configuration once, `document/` reads and scans every document once, the providers read that scan, and `report.py` renders what they found. Everything below `cli.py` receives explicit values — no provider reads environment variables or configuration files.

```mermaid
flowchart LR
    cli["cli.py / config.py<br/>(environment, configuration, orchestration)"]
    doc["document/<br/>file decode, block + inline scan"]
    subgraph providers["providers (one module per rule family)"]
        r1["render.py<br/>fence, adjacency, delimiter shapes"]
        ref["reference.py + url_check.py"]
        pol["content.py"]
        subgraph external["providers/external (one module per npm package)"]
            r2["katex.py"]
            r3["mermaid.py"]
            st["markdownlint.py"]
        end
    end
    rt["runtime<br/>npm --prefix into user cache"]
    nodejs["nodejs-wheel<br/>(Node from the pip install)"]
    rep["report: text / JSON"]

    cli --> doc
    doc --> r1 & r2 & r3 & ref & st & pol
    r2 & r3 & st -.ensure.-> rt
    rt --> nodejs
    r1 & r2 & r3 & ref & st & pol --> rep
```

## Module map

| Module | Responsibility |
| --- | --- |
| `cli.py` | Argument parsing, configuration discovery, runtime ensurement, and orchestration of the check and format flows; the only module of those flows reading environment variables (`MD_CHECK_CACHE`) |
| `schema/` | The configuration table — every `.md-check.toml` key with its default, its allowed values, and its notes; the layers, md-check's own rule ids, and the fix-off markdownlint rules — kept as data, never spelled in code: `keys.yaml` is md-check's own part and `markdownlint.yaml` the part exported from the pinned markdownlint library's configuration schema and rule docs (`python -m md_check.schema --export-markdownlint`); both are read at import into one table. `config.py` validates through it, and `docs/config.md`'s key entries, all four rule tables of `docs/rules.md`, and `docs/md-check.defaults.toml` are generated from it (`python -m md_check.schema`) |
| `config.py` | The configuration reader — `.md-check.toml` discovery, each key parsed by the parser its table entry names (`[runtime]`, `[format]`, `[global.<area>]`, `[per-file."<glob>".<area>]`), and a file's effective settings in an area: the table's defaults, written on by `[global.<area>]` and by each matching `[per-file]` table in config order, each writer read by the value's shape — a table field by field, a scalar or a plain list as a replacement, `{ add = […] }` as an addition |
| `document/storage.py` | File decoding — byte-order mark first, then the `read_encodings` chain in order — and the line endings the decoded text held |
| `document/scan.py` | The block scan (containers, fences, `$$` blocks, HTML blocks, headings, tables, link reference definitions) and the inline pass (code spans, `$…$` math, links, images, autolinks), every position placed on the raw lines; the block records the scan produces |
| `document/model.py` | `Document` — one file decoded, scanned past its frontmatter, and queried for headings, prose lines, links, images, and inline math — with file discovery, the frontmatter dialect and body, and the line-level helpers the providers share |
| `document/directives.py` | The `md-check-` HTML-comment suppression family and the suppression state every layer's findings pass through |
| `document/git_eol.py` | The line ending git's configuration gives a file in the working tree (`eol` attribute, `core.eol`, `core.autocrlf`) — what `[global.content] line_ending_mismatch.expected = "git"` resolves to |
| `languages.py` | The language presets (`EN`, `LA`, `ZH`) a `forbidden_word.ban` group's `languages` entry names and the entry parser — each entry the character class of the runs it bans |
| `finding.py` | The finding record, severities, rule patterns, and selection |
| `format.py` | The format flow: md-check's own formatters, the markdownlint fixer, and the write-back in each file's own encoding — or in the project's declared storage convention (`[global.content] encoding_mismatch.expected`, `line_ending_mismatch.expected`) |
| `report.py` | Text and JSON reports |
| `providers/` | One module per rule family of md-check's own — `render.py`, `reference.py`, `url_check.py`, `content.py`; `base.py` holds the provider protocol and the shared check context |
| `providers/external/` | One module per external tool — `katex.py`, `mermaid.py`, `markdownlint.py`: each hands documents to its npm package through a Node shim and maps what comes back onto findings |
| `runtime/` | The npm-tool runtime: `npmpkg.py` pins the package versions and installs them with `npm --prefix` into the user cache, `paths.py` resolves the cache directory |
| `shims/` | The minimal Node scripts that call the npm packages (`katex_check.mjs`, `mermaid_check.mjs`, `jsonc_parse.mjs`, `markdownlint_rules.mjs`, `markdownlint_lint.mjs`, with `markdownlint_modules.mjs` sharing custom-rule loading): JSON in, JSON out; all configuration resolution, extends walking, and directive evaluation live in Python |
| `skills/` | The shipped Claude Agent Skill and its deployment guide |

## The two flows

`mdc check` ensures every npm package an external tool needs before any checking starts, reads the discovered documents, runs the providers of the enabled layers, filters their findings through the directive state and the rule handling (`[global.lint]`), and reports.

`mdc format` runs md-check's own formatters first — each one re-parsing the document the previous one rewrote — then markdownlint's fixers in memory, then alternates the two over the documents each pass changed until a pass changes nothing (a fix can uncover own-formatter work and the reverse; `[format] max_rounds` bounds the alternation), and writes each changed document back once, in the encoding, byte-order mark, and line endings it was read with — or in the encoding and line ending `[global.content]` declares (`encoding_mismatch.expected`, `line_ending_mismatch.expected`), when the project has a storage convention. A document that changes only its storage counts as changed. `--check` and `--diff` run the same phases and drop the result.

External tools are ensured **before** any checking starts: a tool that cannot be made available aborts the run with exit code 2. Tool processes that crash or time out are environment failures, not findings — and never a reason to fall back to a built-in check.

markdownlint's rule configuration is resolved in Python before the library sees it. `providers/external/markdownlint.py` reads the files a table `extends` — once per run, kept in the check context; Python reads the files, walks the chains, and detects cycles, calling `jsonc_parse.mjs` only to parse JSONC text — judges their entries the way the configuration file's own tables are judged, and resolves each file's layers in reading order: for `[global.markdownlint]` and then each matching `[per-file]` table, the files it extends followed by its own entries — a per-file table's plain `extends` list replaces the files the earlier tables extended, its `{ add = […] }` keeps them. Folding gives each rule one state and one set of options — a boolean writes the state alone, a setting table merges option by option, an array option in the extend form appends, and a settings table without `enabled` carries options and never turns a rule on — and documents whose tables resolve alike share one invocation. When `customRules` loads modules, `markdownlint_rules.mjs` queries their names and tags once per run so custom rules fold through the same Python path. On fix runs, Python evaluates `md-check-` directives into per-rule suppressed line spans; `markdownlint_lint.mjs` receives only the resolved config and those spans, calling `lint()` and `applyFixes()`. The library receives no configuration of the user's.
