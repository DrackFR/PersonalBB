// Lets node --experimental-strip-types run src modules as written for Vite: "./format" resolves to "./format.ts".
// Usage: node --experimental-strip-types --import ./tests/resolve-ts.mjs tests/<name>.test.ts
import { registerHooks } from "node:module";

registerHooks({
  resolve(specifier, context, next) {
    try {
      return next(specifier, context);
    } catch (e) {
      if (/^\.{1,2}\//.test(specifier) && !/\.[cm]?[jt]s(\?.*)?$/.test(specifier)) return next(`${specifier}.ts`, context);
      throw e;
    }
  },
});
