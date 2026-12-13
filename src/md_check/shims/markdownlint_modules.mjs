// The custom rule modules a markdownlint run names, loaded for the shims
// that drive the library (markdownlint_rules.mjs, markdownlint_lint.mjs).
// A module reference resolves the way markdownlint-cli2's importModule
// resolved it: Node resolution over [anchor, ...modulePaths], falling back
// to a path relative to the anchor; a module may export one rule or several.
import { createRequire } from "node:module";
import path from "node:path";
import { pathToFileURL } from "node:url";

export async function loadCustomRules(packageDir, anchor, settings = {}) {
  if (!Array.isArray(settings.customRules)) {
    return undefined;
  }
  const require = createRequire(import.meta.url);
  const libraryDir = path.join(packageDir, "node_modules", "markdownlint");
  const { resolveModule } = await import(
    pathToFileURL(path.join(libraryDir, "lib", "exports.mjs"))
  );
  const { expandTildePath } = require(path.join(libraryDir, "helpers", "helpers.cjs"));
  const dirs = [
    anchor,
    ...(settings.modulePaths || []).map((entry) => path.resolve(anchor, expandTildePath(entry))),
  ];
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
  return (await Promise.all(settings.customRules.map(importModule))).flat();
}
