// JSONC parse shim: JSON in (argv[2]), JSON out (stdout).
// Parses JSONC strings (comments and trailing commas) with jsonc-parser; file
// reading, extends-chain walking, cycle detection, and validation live in
// Python (md_check.providers.external.markdownlint).
// input:  { "packageDir": "<npm prefix>", "texts": { "<id>": "<jsonc text>" } }
// output: { "results": { "<id>": { "ok": true, "value": ... }
//                              | { "ok": false, "error": "..." } } }
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
import path from "node:path";

const input = JSON.parse(readFileSync(process.argv[2], "utf8"));
const require = createRequire(import.meta.url);
const { parse, printParseErrorCode } = require(
  path.join(input.packageDir, "node_modules", "jsonc-parser")
);

const results = {};
for (const [id, text] of Object.entries(input.texts)) {
  const errors = [];
  const value = parse(text, errors, { allowTrailingComma: true });
  if (errors.length > 0) {
    const detail = errors
      .map((e) => `${printParseErrorCode(e.error)} (offset ${e.offset}, length ${e.length})`)
      .join(", ");
    results[id] = { ok: false, error: detail };
  } else {
    results[id] = { ok: true, value };
  }
}
process.stdout.write(JSON.stringify({ results }));
