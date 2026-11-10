// Packs (optional third-party Python libraries, worker packs.py): the pure decisions behind the install card, kept free
// of the DOM so tests/packs.test.ts can run them under node. See packs.ts for the UI.

export interface PackJob { state: "running" | "done" | "error"; started?: string; finished?: string | null; log?: string[]; error?: string | null }
export interface PackDist { name: string; version: string; installed: string | null; license: string }
export interface PackInfo {
  id: string;
  title: [string, string];
  enables: [string, string];
  requires: string[];
  /** installed | system | outdated | missing | installing | error | broken */
  status: string;
  dists: PackDist[];
  size_mb: { download: number; disk: number };
  disk_mb: number | null;
  sources: ("wheelhouse" | "pypi")[];
  job: PackJob | null;
}
export interface PacksStatus {
  target: string;
  python: string;
  dir: string;
  wheelhouse: { present: boolean; path: string | null; complete: boolean };
  install_supported: boolean;
  reason: string | null;
  packs: PackInfo[];
}

/** Usable as is: installed in the packs folder or found in the running Python. */
export const isReady = (p: PackInfo | undefined): boolean => p?.status === "installed" || p?.status === "system";

/** The ids in `needs` that are not ready, each preceded by its own missing `requires` (dependency order, no repeats).
 *  Ids the worker does not know (an older worker) are skipped: they never block a function. */
export function missingPacks(needs: string[], packs: PackInfo[]): string[] {
  const by = new Map(packs.map((p) => [p.id, p]));
  const out: string[] = [];
  const seen = new Set<string>();
  const visit = (id: string) => {
    if (seen.has(id)) return;
    seen.add(id);
    const p = by.get(id);
    if (!p || isReady(p)) return;
    for (const r of p.requires) visit(r);
    out.push(id);
  };
  for (const id of needs) visit(id);
  return out;
}

/** The worker's 424 for a function that needs a pack (api.ts keeps the body on ApiError.body). */
export function isPackMissing(e: unknown): boolean {
  const x = e as { status?: number; message?: string; body?: { error?: string } } | null;
  return x?.status === 424 && (x.body?.error ?? x.message) === "pack_missing";
}

/** Pack id carried by a pack_missing error, if any. */
export const packOf = (e: unknown): string | undefined => (e as { body?: { pack?: string } } | null)?.body?.pack;

export type SourceChoice = { kind: "wheelhouse" | "pypi" } | { kind: "none"; reason: string };

/** Where to install from: the bundled wheelhouse when it is complete, else PyPI (which needs a second confirmation
 *  naming pypi.org); nothing when the worker says installing is not supported here. */
export function chooseSource(s: Pick<PacksStatus, "install_supported" | "reason" | "wheelhouse">, p: Pick<PackInfo, "sources">): SourceChoice {
  if (!s.install_supported) return { kind: "none", reason: s.reason ?? "" };
  if (s.wheelhouse.complete && p.sources.includes("wheelhouse")) return { kind: "wheelhouse" };
  if (p.sources.includes("pypi")) return { kind: "pypi" };
  return { kind: "none", reason: s.reason ?? "" };
}
