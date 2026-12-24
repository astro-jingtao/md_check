// markdownlint custom rule vocabulary shim: JSON in (argv[2]), JSON out (stdout).
// Loads the custom rule modules a run names and reports each rule's names and
// tags — what Python needs to resolve a rule configuration whose entries may
// name a custom rule, an alias of one, or a tag.
// input:  { "packageDir": "<npm prefix>", "anchor": "<config file's dir>",
//           "settings": { "customRules": [...], "modulePaths"?: [...] } }
// output: { "rules": [ { "names": ["<id>", "<alias>", ...], "tags": ["<tag>", ...] }, ... ],
//           "missing": [<index of a reference nothing answers>, ...] }
import { readFileSync } from "node:fs";
import { loadCustomRules } from "./markdownlint_modules.mjs";

const input = JSON.parse(readFileSync(process.argv[2], "utf8"));
const loaded = await loadCustomRules(input.packageDir, input.anchor, input.settings);
process.stdout.write(
  JSON.stringify({
    rules: (loaded?.rules || []).map((rule) => ({ names: rule.names, tags: rule.tags })),
    missing: loaded?.missing || [],
  })
);
