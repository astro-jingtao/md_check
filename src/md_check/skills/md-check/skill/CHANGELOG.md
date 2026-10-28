# Changelog

## 2026-10-28

### Changed

- Configuration map: per-glob markdownlint rule settings now live under `[per-file."<glob>".markdownlint]` (`config` + optional `combine`), and `[[style.markdownlint.overrides]]` is no longer accepted — the config table rows reflect the single per-file entry.

## 2026-10-27

### Added

- Initial skill: run/verify workflow, exit-code contract, configuration map, runtime cache handling, and the findings an agent meets in practice.
