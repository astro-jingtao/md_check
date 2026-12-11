// markdownlint library shim: JSON in (argv[2]), JSON out (<input>.out).
// Drives the markdownlint npm package as a library — no config files, no
// file discovery: documents arrive as strings keyed by caller-chosen names
// and results come back under the same names. The library receives none of
// the user's configuration: md-check has read every table of the run and
// hands over one resolved entry per rule (see the note next to that step).
// input:  { "packageDir": "<npm prefix>", "anchor": "<config file's dir>",
//           "settings": {"layers": [ { "name": "<where the table comes from>",
//                                      "table": {<entries>}}, ... ],
//                         "arrayOptions": {"<rule>.<option>": [<default items> | []]},
//                         "customRules"?, "modulePaths"?,
//                         "only"?: [<uppercase rule name>, ...],
//                         "off"?: [<uppercase rule name>, ...]},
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
//           "unknownKeys": [ { "where": "<layer name>", "key": "<key>" } ]
//                        — entries naming no rule, alias, or tag (the
//                        library ignores such a key); when one exists
//                        nothing is linted and only ruleNames and
//                        unknownKeys are written,
//           "optionsWhileOff": [ { "rule", "given", "cause", "because" } ]
//                        — for each rule an entry gave options while it was
//                        off: the rule, the layer that gave them ("given"),
//                        the layer and the entry that turned it off
//                        ("cause", "because") }
//
// The option shapes mirror what markdownlint-cli2 built on top of this same
// library (pinned versions): customRules entries are module references
// resolved against [anchor, ...modulePaths] the way markdownlint-cli2's
// importModule did, and rule exceptions become findings
// (handleRuleFailures). Front matter needs no option: the library's
// built-in default strips the ---/+++/{ block shapes md-check detects.
// The tables arrive as they were written, layer by layer in reading order
// (the files a table extends, then the table; [global.markdownlint], then
// the matching [per-file] tables) and were all checked when they were read.
// What only the loaded rules can show is checked here: an entry naming no
// rule, alias, or tag. "settings.only" and "settings.off" (fix runs only)
// narrow the result — the selection to markdownlint rule names, and the
// rules the ignore vetoes and the format constraints turn off.
import { createRequire } from "node:module";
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
const { lint } = await import(pathToFileURL(path.join(libraryDir, "lib", "exports-promise.mjs")));
const { default: builtinRules } = await import(
  pathToFileURL(path.join(libraryDir, "lib", "rules.mjs"))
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

// The rules in play: the library's own plus the loaded custom ones, by the
// name it knows each as (names[0], upper case). Every name and tag of a rule
// is a valid entry key — the library maps an alias or a tag to its rules —
// and a key that is neither is ignored by it, silently; md-check reports
// it instead, before anything is linted.
const ruleList = [...builtinRules, ...(customRules || [])];
const ruleNames = ruleList.map((rule) => rule.names[0]).sort();
const upper = (text) => text.toUpperCase();
const aliases = new Map();
for (const rule of ruleList) {
  for (const name of [...rule.names, ...rule.tags]) {
    aliases.set(upper(name), [...(aliases.get(upper(name)) || []), rule.names[0]]);
  }
}
const layers = settings.layers;
const unknownKeys = [];
for (const { name, table } of layers) {
  for (const key of Object.keys(table)) {
    if (upper(key) !== "DEFAULT" && !aliases.has(upper(key))) {
      unknownKeys.push({ where: name, key });
    }
  }
}
const out = { ruleNames };
if (unknownKeys.length > 0) {
  out.unknownKeys = unknownKeys;
  writeFileSync(inputPath + ".out", JSON.stringify(out));
  process.exit(0);
}

// md-check's reading of the layers, in order. A rule is on until something
// turns it off — its own false, a tag's false, enabled = false, a default =
// false of a layer, for the rules no entry has switched yet — and stays off
// until something turns it back on explicitly (true, enabled = true); an
// entry that only carries options leaves the state as it is, where the
// library would read it as turning the rule on. A later table writes on the
// earlier ones by the value's shape: a boolean writes the state alone, an
// entry's table writes its options option by option, and an array option in
// the extend form { add: [...] } appends to the list read so far (its base,
// when nothing wrote the option, is the default "arrayOptions" carries).
// The library then gets one explicit entry per rule and nothing else: it
// applies entries in object order, so no alias or tag entry can override
// what was computed here, and the entry carries the state narrowed on a fix
// run — to "settings.only" under a narrow select, and by "settings.off".
const state = new Map(
  ruleNames.map((ruleName) => [
    ruleName,
    { on: true, switched: false, options: {}, offSince: null, given: null }
  ])
);
const switchRule = (current, on, where, because) => {
  current.on = on;
  current.switched = true;
  current.given = null;
  current.offSince = on ? null : { where, because };
};
const arrayOptions = settings.arrayOptions || {};
const isAdd = (value) =>
  value instanceof Object &&
  !Array.isArray(value) &&
  Object.keys(value).length === 1 &&
  Object.keys(value)[0] === "add" &&
  Array.isArray(value.add);
for (const { name, table } of layers) {
  const fallback = Object.entries(table).find(([key]) => upper(key) === "DEFAULT");
  if (fallback) {
    for (const current of state.values()) {
      if (current.switched) {
        continue;
      }
      current.on = !!fallback[1];
      current.offSince = current.on ? null : { where: name, because: "default = false" };
      if (current.on) {
        current.given = null;
      }
    }
  }
  for (const [key, value] of Object.entries(table)) {
    if (upper(key) === "DEFAULT") {
      continue;
    }
    for (const ruleName of aliases.get(upper(key))) {
      const current = state.get(ruleName);
      if (!(value instanceof Object)) {
        switchRule(current, !!value, name, `${key} = ${!!value}`);
        continue;
      }
      let enabled;
      for (const [option, item] of Object.entries(value)) {
        if (option === "enabled") {
          enabled = item;
          continue;
        }
        if (isAdd(item) && Object.hasOwn(arrayOptions, `${ruleName}.${option}`)) {
          const base = Object.hasOwn(current.options, option)
            ? current.options[option]
            : (arrayOptions[`${ruleName}.${option}`] || []);
          current.options[option] = [...base, ...item.add];
        } else {
          current.options[option] = item;
        }
      }
      if (enabled !== undefined) {
        switchRule(current, !!enabled, name, `${key} = { enabled = ${!!enabled} }`);
      } else if (!current.on) {
        current.given = name;
      }
    }
  }
}
out.optionsWhileOff = [...state]
  .filter(([, current]) => current.given !== null)
  .map(([rule, current]) => ({
    rule,
    given: current.given,
    cause: current.offSince.where,
    because: current.offSince.because
  }));
const only = Array.isArray(settings.only) ? new Set(settings.only.map(upper)) : null;
const off = new Set((settings.off || []).map(upper));
const lintConfig = {};
for (const [ruleName, current] of state) {
  lintConfig[ruleName] =
    current.on && !off.has(ruleName) && (!only || only.has(ruleName))
      ? { enabled: true, ...current.options }
      : false;
}

// md-check- directive evaluation, mirroring md_check.finding.rule_matches
// and md_check.document.directives.Suppression.suppressed: a pattern matches a rule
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
