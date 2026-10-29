# Changelog

## 2026-10-30

**Changed**

- Configuration map: rule handling lives under the ruff-shaped `[lint]` section — `select`/`ignore` rule patterns, `[lint.severity]` re-leveling (no `off`), and `[lint.per-file."<glob>"]` carrying `ignore`, `markdownlint` (rule settings, always merged onto the base), and `policy` (per-file policy keys such as `required_titles`). The previous `[severity]`, `[per-file]`, and `combine` spellings are gone.

## 2026-10-28

**Changed**

- Configuration map: per-glob markdownlint rule settings now live under `[per-file."<glob>".markdownlint]` (`config` + optional `combine`), and `[[style.markdownlint.overrides]]` is no longer accepted — the config table rows reflect the single per-file entry.

## 2026-10-27

**Added**

- Initial skill: run/verify workflow, exit-code contract, configuration map, runtime cache handling, and the findings an agent meets in practice.
