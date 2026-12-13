// Mermaid parse shim: JSON in (argv[2]), JSON out (<input>.out).
// input:  { "packageDir": "<npm prefix>", "items": [{"id": ..., "code": "..."}] }
// output: { "results": [{"id": ..., "ok": bool, "name": "...", "error": "..."}] }
//         — name and error are the thrown error's own; md-check words the finding.
//
// mermaid.parse (throwing mode) carries the error detail the check wants;
// via isomorphic-mermaid the DOM is pre-configured, no browser needed.
import { pathToFileURL } from "node:url";
import { readFileSync, writeFileSync } from "node:fs";

const inputPath = process.argv[2];
const input = JSON.parse(readFileSync(inputPath, "utf8"));
const mod = await import(
  pathToFileURL(input.packageDir + "/node_modules/isomorphic-mermaid/dist/main.js").href
);
const mermaid = mod.default;

const results = [];
for (const item of input.items) {
  try {
    await mermaid.parse(item.code);
    results.push({ id: item.id, ok: true, name: null, error: null });
  } catch (err) {
    results.push({ id: item.id, ok: false, name: String(err.name), error: String(err.message) });
  }
}
writeFileSync(inputPath + ".out", JSON.stringify({ results }));
