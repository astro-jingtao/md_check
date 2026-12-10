// markdownlint extends resolver: JSON in (argv[2]), JSON out (stdout).
// Reads the configuration files a markdownlint table extends, so that
// md-check — not the library — reads every part of a run's rule
// configuration and judges each entry before anything is linted.
// input:  { "packageDir": "<npm prefix>", "files": ["<file>", ...] }
// output: { "files": { "<file>": [ { "name": "<file>", "table": {<entries>}},
//                                   ... ] } }
//         — each requested file as the layers it stands for, in reading
//         order: the files it extends (as written, each expanded the same
//         way), then its own entries; a layer's "name" is the file's
//         resolved path.
//         When a file along the way cannot be read, the output is
//         { "problems": [ { "file": "<file>", "message": "..." } ] } and
//         nothing else.
//
// A file parses as JSONC (comments and trailing commas) and its "extends"
// names a file or a list of files, each resolved against the directory of
// the file naming it. A file reached again along its own extends chain is
// a problem, not a recursion.
import { createRequire } from "node:module";
import fs from "node:fs";
import { readFileSync } from "node:fs";
import path from "node:path";

const inputPath = process.argv[2];
const input = JSON.parse(readFileSync(inputPath, "utf8"));
const require = createRequire(import.meta.url);
const { parse: jsoncParse, printParseErrorCode } = require(
  path.join(input.packageDir, "node_modules", "jsonc-parser")
);

const problems = [];

// The layers one file stands for; null once a problem is reported.
const readLayers = async (file, chain) => {
  let text;
  try {
    text = await fs.promises.readFile(file, "utf8");
  } catch (error) {
    problems.push({ file, message: `cannot be read (${error.code ?? error.message})` });
    return null;
  }
  const errors = [];
  const parsed = jsoncParse(text, errors, { allowTrailingComma: true });
  if (errors.length > 0) {
    const detail = errors
      .map((error) => `${printParseErrorCode(error.error)} (offset ${error.offset}, length ${error.length})`)
      .join(", ");
    problems.push({ file, message: `is not valid JSONC: ${detail}` });
    return null;
  }
  if (!(parsed instanceof Object) || Array.isArray(parsed)) {
    problems.push({ file, message: "does not hold a JSON object" });
    return null;
  }
  const { extends: refs, ...table } = parsed;
  const layers = [];
  for (const ref of refs === undefined ? [] : [refs].flat()) {
    if (typeof ref !== "string" || ref.trim() === "") {
      problems.push({ file, message: `extends ${JSON.stringify(ref) ?? String(ref)}: not a file` });
      return null;
    }
    const target = path.resolve(path.dirname(file), ref);
    if (chain.has(target)) {
      problems.push({
        file: target,
        message: `is reached again along its own extends chain (${file} extends it)`,
      });
      return null;
    }
    const nested = await readLayers(target, new Set([...chain, target]));
    if (nested === null) {
      return null;
    }
    layers.push(...nested);
  }
  layers.push({ name: file, table });
  return layers;
};

const files = {};
for (const requested of input.files) {
  const file = path.resolve(requested);
  const layers = await readLayers(file, new Set([file]));
  if (layers === null) {
    break;
  }
  files[requested] = layers;
}
process.stdout.write(JSON.stringify(problems.length > 0 ? { problems } : { files }));
