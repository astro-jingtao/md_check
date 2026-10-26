// KaTeX compile shim: JSON in (argv[2]), JSON out (<input>.out).
// input:  { "packageDir": "<npm prefix>", "items": [{"id": ..., "tex": ..., "display": bool}] }
// output: { "results": [{"id": ..., "ok": bool, "error": "..." | null}] }
import { createRequire } from "node:module";
import { readFileSync, writeFileSync } from "node:fs";

const inputPath = process.argv[2];
const input = JSON.parse(readFileSync(inputPath, "utf8"));
const require = createRequire(import.meta.url);
const katex = require(input.packageDir + "/node_modules/katex");

const results = [];
for (const item of input.items) {
  try {
    katex.renderToString(item.tex, {
      throwOnError: true,
      displayMode: Boolean(item.display),
    });
    results.push({ id: item.id, ok: true, error: null });
  } catch (err) {
    results.push({ id: item.id, ok: false, error: String(err.message) });
  }
}
writeFileSync(inputPath + ".out", JSON.stringify({ results }));
