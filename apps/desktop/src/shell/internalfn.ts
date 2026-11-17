// Registered entries that are not user-facing functions. Split from gallery.ts (a lazy chunk) so the command search,
// which needs only this, does not pull the gallery into the boot chunk.
import type { FnDef } from "../types";

/** Internal hand-offs, and the security-first spelling of FUND (same function, registered twice for the parser). */
const HIDDEN = new Set(["FUNDO"]);
export const isInternal = (d: FnDef) => HIDDEN.has(d.name) || d.name.includes(".") || /^\(intern/.test(d.usage);
