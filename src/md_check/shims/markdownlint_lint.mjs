// markdownlint library shim: JSON in (argv[2]), JSON out (<input>.out).
// Drives the markdownlint npm package as a library — no config files, no
// file discovery: documents arrive as strings keyed by caller-chosen names
// and results come back under the same names.
// input:  { "packageDir": "<npm prefix>", "anchor": "<config file's dir>",
//           "settings": {"config": <rule table>, "customRules"?, "modulePaths"?,
//                         "only"?: [<uppercase rule name>, ...]},
//           "strings": {<name>: <text>},
//           "suppress": {<name>: <markdownlint_suppression payload>} (fix runs only),
//           "fix": bool }
// output: { "results": {<name>: [{lineNumber, ruleNames, ruleDescription,
//                                     errorDetail, errorRange, severity}]},
//           "fixed": {<name>: <text>} (fix runs only),
//           "applied": {<name>: [<rule name>, ...]} — the rules whose fixes
//                        each fixed document received, distinct and sorted,
//           "ruleNames": [<rule name>, ...] — every rule's first name as
//                        written, sorted,
//           "unknownKeys": [<key>, ...] — config keys naming no rule, alias,
//                           or tag (the library ignores such a key); when
//                           one exists nothing is linted and only ruleNames
//                           and unknownKeys are written }
//
// The option shapes mirror what markdownlint-cli2 built on top of this same
// library (pinned versions): customRules entries are module references
// resolved against [anchor, ...modulePaths] the way markdownlint-cli2's
// importModule did, and rule exceptions become findings
// (handleRuleFailures). Front matter needs no option: the library's
// built-in default strips the ---/+++/{ block shapes md-check detects.
// extends references inside "settings.config" (the group's effective rule
// table, [global.markdownlint] overlaid by the [per-file] tables and the
// fix translations) are resolved with the library's extendConfig against
// the anchor directory and parse as JSONC (a comment- and trailing-comma-
// tolerant JSON superset).
// "settings.only" (fix runs only) is the selection narrowed to markdownlint
// rule names: every other rule, built-in or custom, is turned off after the
// table is resolved — see the note next to that step.
import { createRequire } from "node:module";
import fs from "node:fs";
import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const inputPath = process.argv[2];
const input = JSON.parse(readFileSync(inputPath, "utf8"));
const packageDir = input.packageDir;
const libraryDir = path.join(packageDir, "node_modules", "markdownlint");
const require = createRequire(import.meta.url);

const { applyFixes, resolveModule } = await import(
  pathToFileURL(path.join(libraryDir, "lib", "exports.mjs"))
);
const { lint, extendConfig } = await import(
  pathToFileURL(path.join(libraryDir, "lib", "exports-promise.mjs"))
);
const { default: builtinRules } = await import(
  pathToFileURL(path.join(libraryDir, "lib", "rules.mjs"))
);
const { parse: jsoncParse, printParseErrorCode } = require(
  path.join(packageDir, "node_modules", "jsonc-parser")
);
const { expandTildePath } = require(path.join(libraryDir, "helpers", "helpers.cjs"));

const anchor = input.anchor;
const settings = input.settings || {};
const dirs = [
  anchor,
  ...(settings.modulePaths || []).map((entry) => path.resolve(anchor, expandTildePath(entry))),
];

// Import one module reference the way markdownlint-cli2's importModule did:
// Node resolution over dirs, falling back to a path relative to the anchor.
const importModule = async (id) => {
  if (typeof id !== "string") {
    return id;
  }
  const expandId = expandTildePath(id);
  let moduleName;
  try {
    moduleName = pathToFileURL(resolveModule(expandId, dirs));
  } catch {
    moduleName =
      !path.isAbsolute(expandId) && URL.canParse(expandId)
        ? new URL(expandId)
        : pathToFileURL(path.resolve(dirs[0], expandId));
  }
  const module = await import(moduleName);
  return module.default;
};

// customRules: module references -> rule objects (a module may export many).
// Rules must declare a parser ("micromark") — markdown-it-era rules (parser
// undefined) are not supported and fail loudly at the factory the library
// would call for them.
const customRules = Array.isArray(settings.customRules)
  ? (await Promise.all(settings.customRules.map(importModule))).flat()
  : undefined;

// Rule configuration: the group's effective rule table as it arrived, then
// extends references resolved against the anchor (JSONC only).
const config = settings.config || {};
const jsonc = (text) => {
  const errors = [];
  const result = jsoncParse(text, errors, { allowTrailingComma: true });
  if (errors.length > 0) {
    const aggregate = errors
      .map((error) => `${printParseErrorCode(error.error)} (offset ${error.offset}, length ${error.length})`)
      .join(", ");
    throw new Error(`Unable to parse JSONC content, ${aggregate}`);
  }
  return result;
};
const resolvedConfig = config.extends
  ? await extendConfig(config, path.join(anchor, ".md-check.toml"), [jsonc], fs)
  : config;

// The rules in play: the library's own plus the loaded custom ones, by the
// name it knows each as (names[0], upper case). Every name and tag of a rule
// is a valid config key — the library maps an alias or a tag to its rules —
// and a key that is neither is ignored by it, silently; md-check reports
// it instead, before anything is linted.
const ruleList = [...builtinRules, ...(customRules || [])];
const ruleNames = ruleList.map((rule) => rule.names[0]).sort();
const validKeys = new Set(["DEFAULT", "EXTENDS"]);
for (const rule of ruleList) {
  for (const name of rule.names) {
    validKeys.add(name.toUpperCase());
  }
  for (const tag of rule.tags) {
    validKeys.add(tag.toUpperCase());
  }
}
const unknownKeys = Object.keys(resolvedConfig).filter((key) => !validKeys.has(key.toUpperCase()));
const out = { ruleNames };
if (unknownKeys.length > 0) {
  out.unknownKeys = unknownKeys;
  writeFileSync(inputPath + ".out", JSON.stringify(out));
  process.exit(0);
}

// A narrow selection: every rule outside "settings.only" is turned off with
// an explicit false entry placed last. It has to be an entry per rule, not
// "default: false" plus enables — the library reads a settings object
// without "enabled" as an enabled rule whatever "default" says, so a rule's
// options ({ "MD009": { "br_spaces": 2 } }) would switch it back on — and
// it has to come last because the library applies entries in object order,
// so an alias or tag entry earlier in the table may have enabled the rule.
let lintConfig = resolvedConfig;
if (Array.isArray(settings.only)) {
  const only = new Set(settings.only.map((name) => String(name).toUpperCase()));
  lintConfig = { ...resolvedConfig };
  for (const ruleName of ruleNames) {
    if (!only.has(ruleName)) {
      delete lintConfig[ruleName];
      lintConfig[ruleName] = false;
    }
  }
}

// md-check- directive evaluation, mirroring md_check.finding.rule_matches
// and md_check.directives.Suppression.suppressed: a pattern matches a rule
// id exactly, as a layer prefix, as a bare name under any layer, or as the
// reserved every-rule selector "all".
const ruleMatches = (pattern, rule) => {
  if (pattern === "all") {
    return true;
  }
  const prefix = pattern.endsWith(".") ? pattern : pattern + ".";
  return rule === pattern || rule.startsWith(prefix) || rule.endsWith("." + pattern);
};
const covers = (patternLists, rule) =>
  patternLists.some((patterns) => patterns.length === 0 || patterns.some((p) => ruleMatches(p, rule)));

// True when the md-check- directive state suppresses one error. "segments"
// are [start, end, allOff, off[], on[]] runs over 0-based half-open line
// spans; "points"/"after" hold the line-scoped verbs' pattern lists keyed
// by their directive's own line (string keys — JSON objects carry them);
// "file" holds the file verb's pattern lists (empty list = every rule).
const directiveSuppresses = (sup, line, ruleName) => {
  const rule = "markdownlint." + ruleName;
  if (sup.file && covers(sup.file, rule)) {
    return true;
  }
  if (sup.points[String(line)] && covers(sup.points[String(line)], rule)) {
    return true;
  }
  if (sup.after[String(line - 1)] && covers(sup.after[String(line - 1)], rule)) {
    return true;
  }
  const segment = sup.segments.find(([start, end]) => line >= start && line < end);
  if (!segment) {
    return false;
  }
  const [, , allOff, off, on] = segment;
  return (
    (allOff || off.some((p) => ruleMatches(p, rule))) && !on.some((p) => ruleMatches(p, rule))
  );
};

const results = await lint({
  strings: input.strings,
  config: lintConfig,
  customRules,
  handleRuleFailures: true,
  // md-check- directives govern suppression on both flows alike; markdownlint's
  // own comments are inert content everywhere.
  noInlineConfig: true,
});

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
    const sup = input.suppress ? input.suppress[name] : undefined;
    const fixable = errors.filter(
      (error) =>
        error.fixInfo && !(sup && directiveSuppresses(sup, error.lineNumber - 1, error.ruleNames[0]))
    );
    fixed[name] = applyFixes(input.strings[name], fixable);
    applied[name] = [...new Set(fixable.map((error) => error.ruleNames[0]))].sort();
  }
}
writeFileSync(
  inputPath + ".out",
  JSON.stringify(input.fix ? { ...out, results: resultsOut, fixed, applied } : { ...out, results: resultsOut })
);
