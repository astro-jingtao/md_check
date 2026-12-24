// markdownlint library shim: JSON in (argv[2]), JSON out (<input>.out).
// Lints documents under a rule configuration Python resolved — one entry per
// rule — and, on a fix run, applies the fixes of the errors no md-check-
// directive suppresses. Everything that decides what to lint is Python's:
// resolving the tables, judging each entry, evaluating the directives.
// input:  { "packageDir": "<npm prefix>", "anchor": "<config file's dir>",
//           "settings": { "customRules"?: [...], "modulePaths"?: [...] },
//           "config": { "<rule>": { "enabled": true, ...options } | false },
//           "strings": {<name>: <text>},
//           "suppress": {<name>: {<rule>: true | [[start, end], ...]}} (fix runs only),
//           "fix": bool }
// output: { "results": {<name>: [{lineNumber, ruleNames, ruleDescription,
//                                     errorDetail, errorRange, severity}]},
//           "fixed": {<name>: <text>},
//           "applied": {<name>: [<rule name>, ...]} — fix runs only: the rules
//                        whose fixes each fixed document received, distinct and
//                        sorted }
import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { loadCustomRules } from "./markdownlint_modules.mjs";

const inputPath = process.argv[2];
const input = JSON.parse(readFileSync(inputPath, "utf8"));
const libraryDir = path.join(input.packageDir, "node_modules", "markdownlint");
const { applyFixes } = await import(pathToFileURL(path.join(libraryDir, "lib", "exports.mjs")));
const { lint } = await import(
  pathToFileURL(path.join(libraryDir, "lib", "exports-promise.mjs"))
);
const loaded = await loadCustomRules(input.packageDir, input.anchor, input.settings);
if (loaded?.missing.length) {
  // The rules shim reports a missing module as a configuration error before
  // any lint starts; one gone since then fails this run.
  const names = loaded.missing.map((index) => input.settings.customRules[index]);
  process.stderr.write(`customRules module not found: ${names.join(", ")}\n`);
  process.exit(3);
}
const customRules = loaded?.rules;

const results = await lint({
  strings: input.strings,
  config: input.config,
  customRules,
  handleRuleFailures: true,
  // md-check- directives govern suppression on both flows alike; markdownlint's
  // own comments are inert content everywhere.
  noInlineConfig: true,
});

// A rule is suppressed in a document at every line (true) or over 0-based
// half-open [start, end) line spans.
const suppressedAt = (where, line, rule) =>
  where === true ||
  (Array.isArray(where) && where.some(([start, end]) => line >= start && line < end));

const resultsOut = {};
const fixed = {};
const applied = {};
for (const [name, errors] of Object.entries(results)) {
  resultsOut[name] = errors.map((error) => ({
    lineNumber: error.lineNumber,
    ruleNames: error.ruleNames,
    ruleDescription: error.ruleDescription,
    errorDetail: error.errorDetail,
    errorRange: error.errorRange,
    severity: error.severity,
  }));
  if (input.fix) {
    const doc = (input.suppress && input.suppress[name]) || {};
    const fixable = errors.filter(
      (error) =>
        error.fixInfo && !suppressedAt(doc[error.ruleNames[0]], error.lineNumber - 1)
    );
    fixed[name] = applyFixes(input.strings[name], fixable);
    applied[name] = [...new Set(fixable.map((error) => error.ruleNames[0]))].sort();
  }
}
writeFileSync(
  inputPath + ".out",
  JSON.stringify(input.fix ? { results: resultsOut, fixed, applied } : { results: resultsOut })
);
