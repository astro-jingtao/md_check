// JSONC parse shim: JSON in (argv[2]), JSON out (stdout).
// Parses JSONC strings (comments and trailing commas) with jsonc-parser and
// reports any literal duplicate object keys (which plain parse drops silently);
// file reading, extends-chain walking, cycle detection, and validation live in
// Python (md_check.providers.external.markdownlint).
// input:  { "packageDir": "<npm prefix>", "texts": { "<id>": "<jsonc text>" } }
// output: { "results": { "<id>": { "ok": true, "value": ..., "duplicates": [...] }
//                              | { "ok": false, "error": "..." } } }
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
import path from "node:path";

const input = JSON.parse(readFileSync(process.argv[2], "utf8"));
const require = createRequire(import.meta.url);
const { parseTree, getNodeValue, printParseErrorCode } = require(
  path.join(input.packageDir, "node_modules", "jsonc-parser")
);

const collectDuplicates = (node, prefix, out) => {
  if (!node || !node.children) {
    return;
  }
  if (node.type === "object") {
    const seen = new Set();
    for (const prop of node.children) {
      const key = prop.children[0].value;
      const full = prefix ? `${prefix}.${key}` : key;
      if (seen.has(key)) {
        out.push(full);
      } else {
        seen.add(key);
      }
      collectDuplicates(prop.children[1], full, out);
    }
  } else if (node.type === "array") {
    node.children.forEach((child, i) => collectDuplicates(child, `${prefix}[${i}]`, out));
  }
};

const results = {};
for (const [id, text] of Object.entries(input.texts)) {
  const errors = [];
  const tree = parseTree(text, errors, { allowTrailingComma: true });
  if (errors.length > 0 || !tree) {
    const detail = errors
      .map((e) => `${printParseErrorCode(e.error)} (offset ${e.offset}, length ${e.length})`)
      .join(", ");
    results[id] = { ok: false, error: detail || "ValueExpected (offset 0, length 0)" };
  } else {
    const duplicates = [];
    collectDuplicates(tree, "", duplicates);
    results[id] = { ok: true, value: getNodeValue(tree), duplicates };
  }
}
process.stdout.write(JSON.stringify({ results }));
