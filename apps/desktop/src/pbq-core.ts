// PBQuant Desktop (BQNT / BQAP, functions/pbquant.ts): the parts that need no DOM and no imports — command arguments,
// the worker status read as a view state, project and app lookup, window labels. Tested by tests/pbq-core.test.ts.
// Contract with the worker: docs/pbquant.md.

// ------------------------------------------------------------------------------------------------ worker objects
export interface PackSize { download: number; disk: number }
export interface PbqPackStatus {
  id: string;
  /** missing | installed | system | outdated | broken (worker packs.py) */
  state: string;
  size_mb: PackSize | null;
  requires: { id: string; state: string; size_mb?: PackSize | null }[];
}
export interface PbqServer { state: "starting" | "up"; port: number; pid: number; started_at: string | null; base: string }
export interface PbqStatus {
  pack: PbqPackStatus | null;
  install_supported: boolean;
  reason: string | null;
  server: PbqServer | null;
  work_dir: string;
  counts: { projects: number; apps: number; examples: number };
}
export interface PbqProject {
  id: string; name: string; bytes: number; files: number; modified: number; created: number; main: string | null;
  origin: { example: string } | null; published: { app_id: string; at: number | string } | null; snapshots: number; received: boolean;
}
export interface PbqApp { id: string; title: string; description: string; project: string; notebook: string; published_at: string | number | null }

// ------------------------------------------------------------------------------------------------ status -> view
export type PbqView =
  /** The worker does not know the pack (an older worker): nothing to install from here. */
  | { kind: "no_pack" }
  /** The pack (or one it requires) is not usable and this environment cannot install it: `reason` is the worker's text. */
  | { kind: "blocked"; reason: string | null; missing: string[]; mb: PackSize }
  /** Not usable yet; the install card (packs.ts showPackCard) takes over. `missing` is in install order. */
  | { kind: "install"; missing: string[]; mb: PackSize }
  | { kind: "ready" };

export const packReady = (state: string | undefined): boolean => state === "installed" || state === "system";

/** The packs still to install, dependencies first, with their summed sizes. */
export function viewState(st: PbqStatus | null | undefined): PbqView {
  const p = st?.pack;
  if (!st || !p) return { kind: "no_pack" };
  const todo = [...p.requires.filter((r) => !packReady(r.state)), ...(packReady(p.state) ? [] : [p])];
  if (!todo.length) return { kind: "ready" };
  const mb = todo.reduce((s, x) => ({ download: s.download + (x.size_mb?.download ?? 0), disk: s.disk + (x.size_mb?.disk ?? 0) }), { download: 0, disk: 0 });
  const missing = todo.map((x) => x.id);
  return st.install_supported ? { kind: "install", missing, mb } : { kind: "blocked", reason: st.reason ?? null, missing, mb };
}

export type ServerView = { kind: "stopped" } | { kind: "starting" | "up"; port: number; since: string | null };
export function serverView(st: PbqStatus | null | undefined): ServerView {
  const s = st?.server;
  return s ? { kind: s.state === "starting" ? "starting" : "up", port: s.port, since: s.started_at ?? null } : { kind: "stopped" };
}

/** An error of POST /api/pbq/open|start, as the panel shows it: 424 = a pack is missing (the install card), anything
 *  else is a server that did not start (the message carries the end of its log). */
export function openFailure(e: unknown): { kind: "pack_missing"; pack?: string } | { kind: "failed"; message: string } {
  const x = e as { status?: number; message?: string; body?: { error?: string; pack?: string } } | null;
  if (x?.status === 424) return { kind: "pack_missing", pack: x.body?.pack };
  return { kind: "failed", message: String(x?.message ?? e) };
}

// ------------------------------------------------------------------------------------------------ arguments
export type BqntArgs =
  | { target: "home" } | { target: "help" } | { target: "examples" }
  | { target: "project"; query: string };
export type BqapArgs = { target: "hub" } | { target: "app"; query: string };

const HELP_WORDS = new Set(["HELP", "AJUDA"]), EXAMPLE_WORDS = new Set(["EXAMPLES", "EXEMPLOS"]);

/** `BQNT`, `BQNT HELP`, `BQNT EXAMPLES`, `BQNT <project name>`. The command line upper-cases and splits on spaces
 *  (command.ts), so a project name comes back as its words; they are joined with one space and found without regard to
 *  case (findProject). A project named like a keyword is opened from the list. */
export function parseBqnt(tails: string[]): BqntArgs {
  const words = tails.map((w) => w.trim()).filter(Boolean);
  if (!words.length) return { target: "home" };
  if (words.length === 1 && HELP_WORDS.has(words[0].toUpperCase())) return { target: "help" };
  if (words.length === 1 && EXAMPLE_WORDS.has(words[0].toUpperCase())) return { target: "examples" };
  return { target: "project", query: words.join(" ") };
}

/** `BQAP` (the hub) or `BQAP <app id or title>`. */
export function parseBqap(tails: string[]): BqapArgs {
  const words = tails.map((w) => w.trim()).filter(Boolean);
  return words.length ? { target: "app", query: words.join(" ") } : { target: "hub" };
}

// ------------------------------------------------------------------------------------------------ lookup
/** Case, accents and runs of spaces do not count. */
export const fold = (s: string): string => s.normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/\s+/g, " ").trim();

export type Match<T> = { kind: "one"; item: T } | { kind: "many"; items: T[] } | { kind: "none" };

function pick<T>(items: T[], names: (x: T) => string[], query: string): Match<T> {
  const q = fold(query);
  if (!q) return { kind: "none" };
  const tiers: ((n: string) => boolean)[] = [(n) => n === query.trim(), (n) => fold(n) === q, (n) => fold(n).startsWith(q)];
  for (const test of tiers) {
    const hit = items.filter((x) => names(x).some(test));
    if (hit.length === 1) return { kind: "one", item: hit[0] };
    if (hit.length > 1) return { kind: "many", items: hit };
  }
  return { kind: "none" };
}

/** A project by name (the id): exactly, then ignoring case and accents, then by the beginning of its name. */
export const findProject = (projects: PbqProject[], query: string): Match<PbqProject> =>
  pick(projects.filter((p) => !p.received), (p) => [p.id], query);

/** An app by id or title, the same way. */
export const findApp = (apps: PbqApp[], query: string): Match<PbqApp> => pick(apps, (a) => [a.id, a.title], query);

// ------------------------------------------------------------------------------------------------ windows
export type WinTarget = "home" | "help" | "examples" | "project" | "app";
export interface OpenSpec { target: WinTarget; /** project or app id */ id?: string; /** shown in the window's title bar */ title?: string }

/** 32-bit FNV-1a of `s`, base 36: tells apart two ids whose slugs are equal ("Café" / "Cafe"). */
export function hash36(s: string): string {
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 0x01000193) >>> 0;
  return h.toString(36);
}

/** Lower-case ASCII letters, digits and single dashes (what a Tauri window label and a browser window name accept). */
export function slug(s: string, max = 40): string {
  const out = s.normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, max).replace(/-+$/g, "");
  return out || "x";
}

/** The window of a target: one label per Management Center, Help Center, project and app, so asking again focuses it.
 *  Help and Examples each have a label of their own (an open window is focused, never navigated). The label of a
 *  project or app carries a hash of its exact id, so two ids with the same slug never share a window. */
export function windowLabel(spec: OpenSpec): string {
  if (spec.target === "home") return "pbq-main";
  if (spec.target === "help") return "pbq-help";
  if (spec.target === "examples") return "pbq-examples"; // its own: an open window is focused, never navigated
  const id = spec.id ?? "";
  return `pbq-${spec.target}-${slug(id)}-${hash36(id)}`;
}

export const isPbqLabel = (label: string): boolean => label.startsWith("pbq-");

export interface WinSize { width: number; height: number; minWidth: number; minHeight: number }
export function windowSize(spec: OpenSpec): WinSize {
  const base = { minWidth: 800, minHeight: 560 };
  if (spec.target === "project") return { width: 1360, height: 900, ...base };
  if (spec.target === "app") return { width: 1100, height: 800, ...base };
  if (spec.target === "home") return { width: 1280, height: 860, ...base };
  return { width: 1180, height: 820, ...base };
}

export function windowTitle(spec: OpenSpec): string {
  if (spec.target === "project") return `${spec.title ?? spec.id ?? ""} — PBQuant Desktop`.trim();
  if (spec.target === "app") return `${spec.title ?? spec.id ?? ""} — PBQuant Lab Hub`.trim();
  if (spec.target === "help") return "PBQuant Help Center";
  if (spec.target === "examples") return "PBQuant Examples";
  return "PBQuant Desktop";
}

/** Which server run a window was opened for (port and start time; no secret). */
export const serverStamp = (s: { port: number; started_at: string | null } | null | undefined): string | null => (s ? `${s.port}@${s.started_at ?? ""}` : null);

/** A window left over from an earlier server run is dead (its port and token are gone): it is replaced, not focused. */
export const windowIsCurrent = (recorded: string | undefined, current: string | null): boolean => !!current && recorded === current;

/** The body of POST /api/pbq/open. */
export function openBody(spec: OpenSpec, lang: string, theme: string): Record<string, string> {
  const body: Record<string, string> = { target: spec.target, lang: lang === "en" ? "en" : "pt", theme: theme === "light" ? "light" : "dark" };
  if (spec.id !== undefined) body.id = spec.id;
  return body;
}

// ------------------------------------------------------------------------------------------------ launchpad
/** The Launchpad component of a pinned app: the function BQAP with the app id as its words (the command line splits and
 *  upper-cases them; findApp reads them back without regard to case). */
export const pinTails = (app: Pick<PbqApp, "id">): string[] => app.id.trim().split(/\s+/).filter(Boolean).map((w) => w.toUpperCase());

/** Is `tails` the pin of `app`? */
export const samePin = (tails: string[], app: Pick<PbqApp, "id">): boolean => {
  const a = pinTails(app);
  return a.length === tails.length && a.every((w, i) => w === tails[i].toUpperCase());
};

// ------------------------------------------------------------------------------------------------ text
/** "1.2 MB", "340 kB", "?" from a size in bytes. */
export function sizeText(bytes: number | null | undefined): string {
  if (bytes == null || !Number.isFinite(bytes)) return "?";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} kB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(bytes < 10 * 1024 ** 2 ? 1 : 0)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
}

/** Epoch seconds or an ISO string as "YYYY-MM-DD HH:MM" (UTC, like the notebook list); "" when unreadable. */
export function stampText(v: number | string | null | undefined): string {
  if (v == null || v === "") return "";
  const d = typeof v === "number" ? new Date(v * 1000) : new Date(v);
  return Number.isNaN(d.getTime()) ? "" : d.toISOString().slice(0, 16).replace("T", " ");
}
