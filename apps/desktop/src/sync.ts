// Account sync of preferences and workspaces (docs/auth-v2.md; worker settingsync.py encrypts each item end to end
// with the vault key). Only the keys in SYNC_KEYS travel; each is merged on its own, last writer wins on the time it
// was written (`at`, this computer's clock).
//  * Start (after sign-in, main window only): pull, merge, write the winners from the account into localStorage and
//    reload once so every module re-reads them (state.ts, main.ts and others keep copies in memory, and a stale copy
//    saved later would undo the account's newer value). A key never synced on this computer loses to the account.
//  * Afterwards: local changes are noticed by a periodic diff (same-window writes fire no event) and by `storage`
//    events (popped-out windows), then pushed after a short pause. No pull mid-session, for the reason above;
//    "Sincronizar agora" pushes, pulls and reloads when the account had something newer.
//  * Never wipes local data: a failed pull changes nothing and pushes nothing; a key missing from the account is pushed.
//  * Off (state "off") when signed out, without login (development checkout) or with the vault locked.
import { ApiError, api, post } from "./api";
import { t } from "./format";
import type { MenuItem } from "./menus";

/** localStorage keys that travel with the account. Everything else stays on this computer: pbb.solo.* (popped-out
 *  panels), pbb.panels / pbb.tree / pbb.view / pbb.tabs (this screen's live arrangement, the workspace open here and
 *  the workspace tabs open in this window),
 *  pbb.history, pbb.ask.* (conversations in progress), pbb.notify* (the system permission is per computer),
 *  pbb.licenseBanner, pbb.wsLegacy (a one-time migration flag), last-used form inputs of single functions, caches,
 *  font files (IndexedDB; the font choice in pbb.settings does travel) and this module's own SYNC_META. */
export const SYNC_KEYS: readonly string[] = [
  "pbb.settings",                                      // language, time zone, aliases, theme, layout, snapping, fonts
  "pbb.palette",                                       // colour-blind palette
  "pbb.brief.prefs",                                   // BRIEF: speech rate, voice, AI/no-AI text toggle
  "pbb.views",                                         // saved workspaces
  "pbb.watch", "pbb.watch.name", "pbb.lists", "pbb.lists.renamed",            // W lists and their names
  "pbb.watch.cols", "pbb.watch.group", "pbb.watch.collapsed", "pbb.watch.noflag", "pbb.watch.every", "pbb.watch.cgroups", // per list
  "pbb.watch.w", "pbb.watch.sort", "pbb.watch.ribbon", "pbb.watch.d2",  // W: column widths and sorted header per list, the open button tab
  "pbb.colorder", "pbb.colw", "pbb.colhide", "pbb.colfrz", "pbb.tkviews",  // table layouts (+ hidden columns, frozen column, saved views: tablekit.ts)
  "pbb.chart.tools", "pbb.cgrid", "pbb.vsmode", "pbb.cot.sections", "pbb.xl", "pbb.news.prefs", "pbb.ribbon",  // display preferences
  "pbb.favs",                                          // favourite commands (★ FAV, Ctrl+Shift+1…9)
  "pbb.scen.shocks", "pbb.curvebr.positions",          // scenarios and positions the user typed in
  "pbb.onboarding",                                    // the welcome tour was done or dismissed
  "pbb.askwf",                                         // ASK workflows (mirror of the worker's ai_workflow table; ai.ts loadWorkflows merges it back)
  "pbb.tv.channels",                                   // TV: the user's Live TV channels (names and links)
  "pbb.graphs", "pbb.graphs.v2", "pbb.graph.tags", "pbb.chart.defaults", "pbb.chart.theme", "pbb.chart.themes", "pbb.chart.studies",
  "pbb.chart.editor", "pbb.chart.editor.closed",       // CHART: saved graphs, tags, defaults, themes, studies, editor layout
  "pbb.comm", "pbb.comm.stars", "pbb.comm.searches", "pbb.cfvl", "pbb.ccrv",  // commodity screens: columns, stars, saved searches
  "pbb.ds.saved", "pbb.ds.settings", "pbb.docv.bookmarks", "pbb.docv.ann.v2", "pbb.docv.settings",  // DS saved searches and settings; DOCV bookmarks, annotations, settings
  "pbb.dset.views",                                    // DSET: saved views
  "pbb.frd", "pbb.allq", "pbb.fxfc", "pbb.fxfm", "pbb.fxfm.rows", "pbb.fxca", "pbb.ovml", "pbb.fxip.base", "pbb.fxip.opts", "pbb.fxip.bells",  // FX screens: sources picked, saved scenarios, option legs, armed events
  "pbb.news.searches", "pbb.news.notes", "pbb.firs.flags", "pbb.firs.prefs", "pbb.top.sections.v3", "pbb.top.sources", "pbb.top.spot", "pbb.nse.fb",  // TOP / FIRS / NSE: saved searches, notes, flags, layout, relevance marks
  "pbb.watch.versions", "pbb.wlib.meta", "pbb.wlib.favs", "pbb.wlib.trash", "pbb.wlib.templates",  // W versions and the WLIB library (numbers, dates, trash, templates)
  "pbb.gmm.opts", "pbb.gics.index", "pbb.mmap.weights", "pbb.comp.hidden",  // display preferences (GMM, GICS, MMAP, COMP columns)
  "pbb.regs.marks", "pbb.regs.reader",                 // REGS reader: highlight colours/anchors of the notes (which sync), display preferences
];

const SYNC_META = "pbb.sync";
const RELOADED = "pbb.sync.reloaded";                 // sessionStorage: guards against a reload loop
const POLL_MS = 5_000;
const PUSH_DELAY_MS = 2_500;
const RETRY_MS = 120_000;

// ------------------------------------------------------------------ merge (pure; tests/sync.test.ts)

/** What this computer knows of one key: hash of the value last synced or noticed, when it was written, and whether
 *  that value still has to be pushed (d). */
export interface Entry { h: string; at: number; d?: boolean }
export interface Meta { user: string; keys: Record<string, Entry> }
/** One item as the worker returns it (value null = deleted on some computer). */
export interface RemoteItem { name: string; value: string | null; at: number }
export interface PushItem { name: string; value: string | null; at: number }
export interface Plan {
  /** Account values that win: write into localStorage (null = remove). */
  apply: Record<string, string | null>;
  push: PushItem[];
  keys: Record<string, Entry>;
}
export type Local = Record<string, string | null>;

/** cyrb53: a 53-bit string hash, enough to tell whether a stored value changed ("" for an absent value). */
export function hash(s: string | null): string {
  if (s === null) return "";
  let h1 = 0xdeadbeef, h2 = 0x41c6ce57;
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    h1 = Math.imul(h1 ^ c, 2654435761);
    h2 = Math.imul(h2 ^ c, 1597334677);
  }
  h1 = Math.imul(h1 ^ (h1 >>> 16), 2246822507) ^ Math.imul(h2 ^ (h2 >>> 13), 3266489909);
  h2 = Math.imul(h2 ^ (h2 >>> 16), 2246822507) ^ Math.imul(h1 ^ (h1 >>> 13), 3266489909);
  return (4294967296 * (2097151 & h2) + (h1 >>> 0)).toString(36);
}

/** This computer's side of one key: when its value was written (0 = never synced here: the account wins) and whether
 *  it still has to be pushed. A value that changed without being noticed counts as written now. */
function localSide(cur: string | null, e: Entry | undefined, now: number): { at: number; dirty: boolean } {
  if (!e) return { at: 0, dirty: cur !== null };
  if (e.h !== hash(cur)) return { at: now, dirty: true };
  return { at: e.at, dirty: !!e.d };
}

/** Merge the account's items into this computer's values, key by key. `unreadable` items (encrypted with another
 *  vault key) count as missing, so this computer's copy replaces them. */
export function merge(keys: readonly string[], local: Local, meta: Record<string, Entry>, remote: RemoteItem[],
                      unreadable: string[], now: number): Plan {
  const byName = new Map(remote.filter((r) => !unreadable.includes(r.name)).map((r) => [r.name, r]));
  const plan: Plan = { apply: {}, push: [], keys: {} };
  for (const k of keys) {
    const cur = local[k] ?? null;
    const mine = localSide(cur, meta[k], now);
    const r = byName.get(k);
    if (!r) {
      if (cur === null && !mine.dirty) continue;
      const at = mine.at || now;
      plan.push.push({ name: k, value: cur, at });
      plan.keys[k] = { h: hash(cur), at, d: true };
    } else if (hash(r.value) === hash(cur)) {
      plan.keys[k] = { h: hash(cur), at: Math.max(r.at, mine.at) };
    } else if (r.at >= mine.at) {
      plan.apply[k] = r.value;
      plan.keys[k] = { h: hash(r.value), at: r.at };
    } else {
      plan.push.push({ name: k, value: cur, at: mine.at });
      plan.keys[k] = { h: hash(cur), at: mine.at, d: true };
    }
  }
  return plan;
}

/** Record local changes since the last look: changed keys become pending with the time they were noticed. Returns
 *  whether anything changed. */
export function notice(keys: readonly string[], local: Local, meta: Record<string, Entry>, now: number): boolean {
  let changed = false;
  for (const k of keys) {
    const cur = local[k] ?? null, e = meta[k];
    if ((!e && cur === null) || (e && e.h === hash(cur))) continue;
    meta[k] = { h: hash(cur), at: now, d: true };
    changed = true;
  }
  return changed;
}

/** The pending keys, with their current values. */
export function pending(local: Local, meta: Record<string, Entry>): PushItem[] {
  return Object.entries(meta).filter(([, e]) => e.d).map(([k, e]) => ({ name: k, value: local[k] ?? null, at: e.at }));
}

// ------------------------------------------------------------------ storage

function readLocal(): Local {
  const out: Local = {};
  for (const k of SYNC_KEYS) {
    try {
      out[k] = localStorage.getItem(k);
    } catch {
      out[k] = null;
    }
  }
  return out;
}

function writeLocal(values: Record<string, string | null>) {
  for (const [k, v] of Object.entries(values)) {
    try {
      if (v === null) localStorage.removeItem(k);
      else localStorage.setItem(k, v);
    } catch {
      /* storage unavailable: nothing to keep in sync */
    }
  }
}

function loadMeta(user: string): Meta {
  try {
    const m = JSON.parse(localStorage.getItem(SYNC_META) ?? "null") as Meta | null;
    if (m && m.user === user && m.keys && typeof m.keys === "object") return m;
  } catch {
    /* unreadable or unavailable: start over */
  }
  return { user, keys: {} };
}

function saveMeta(m: Meta) {
  try {
    localStorage.setItem(SYNC_META, JSON.stringify(m));
  } catch {
    /* storage unavailable */
  }
}

// ------------------------------------------------------------------ state and worker calls

export type SyncReason = "disabled" | "signed_out" | "locked";
export interface SyncStatus {
  state: "off" | "starting" | "on" | "error";
  reason?: SyncReason;
  /** Last successful exchange with the account (ms). */
  at?: number;
  error?: string;
}
/** Fired on window whenever `status` changes. */
export const SYNC_EVENT = "pbb:sync";
export let status: SyncStatus = { state: "off" };

interface Pulled { enabled: boolean; reason?: SyncReason; username?: string; items: RemoteItem[]; unreadable: string[] }
interface Pushed { enabled: boolean; reason?: SyncReason; ok: boolean; count: number }

let meta: Meta | null = null;
let seen: Local = {};
let pollTimer: ReturnType<typeof setInterval> | undefined;
let pushTimer: ReturnType<typeof setTimeout> | undefined;
let retryTimer: ReturnType<typeof setTimeout> | undefined;
let pushing: Promise<void> | null = null;

function setStatus(s: SyncStatus) {
  status = s;
  dispatchEvent(new CustomEvent(SYNC_EVENT));
}

const errorText = (e: unknown) => String((e as Error)?.message ?? e);

function off(reason: SyncReason | undefined) {
  stop();
  setStatus({ state: "off", reason });
}

function stop() {
  clearInterval(pollTimer);
  clearTimeout(pushTimer);
  clearTimeout(retryTimer);
  pollTimer = pushTimer = retryTimer = undefined;
  meta = null;
}

/** Pull and merge; returns whether account values were written into localStorage (the caller reloads). */
async function exchange(): Promise<boolean> {
  const got = await api<Pulled>("/api/settings/sync");
  if (!got.enabled || !got.username) {
    off(got.reason);
    return false;
  }
  const m = meta?.user === got.username ? meta : loadMeta(got.username);
  const local = readLocal();
  const plan = merge(SYNC_KEYS, local, m.keys, got.items, got.unreadable, Date.now());
  m.keys = plan.keys;
  meta = m;
  writeLocal(plan.apply);
  seen = { ...local, ...plan.apply };
  saveMeta(m);
  if (plan.push.length) await send(plan.push);
  return Object.keys(plan.apply).length > 0;
}

async function send(items: PushItem[]) {
  const out = await post<Pushed>("/api/settings/sync", { items });
  if (!out.enabled) return off(out.reason);
  if (!meta) return;
  for (const it of items) {
    const e = meta.keys[it.name];
    if (e && e.h === hash(it.value) && e.at === it.at) delete e.d;  // unchanged while the request was in flight
  }
  saveMeta(meta);
  setStatus({ state: "on", at: Date.now() });
}

function failed(e: unknown) {
  setStatus({ ...status, state: "error", error: errorText(e) });
  // A refused request (400: an item too large…) is not retried until the next change; a network failure is.
  if (e instanceof ApiError && e.kind === "http" && e.status < 500) return;
  clearTimeout(retryTimer);
  retryTimer = setTimeout(() => (meta ? void flush() : void startSync()), RETRY_MS);
}

/** Push every pending key now (one request at a time). */
function flush(): Promise<void> {
  if (!meta) return Promise.resolve();
  if (pushing) return pushing.then(flush);
  const items = pending(readLocal(), meta.keys);
  if (!items.length) return Promise.resolve();
  pushing = send(items).catch(failed).finally(() => { pushing = null; });
  return pushing;
}

function look() {
  if (!meta) return;
  const local = readLocal();
  if (SYNC_KEYS.every((k) => local[k] === seen[k])) return;
  seen = local;
  if (!notice(SYNC_KEYS, local, meta.keys, Date.now())) return;
  saveMeta(meta);
  clearTimeout(pushTimer);
  pushTimer = setTimeout(() => void flush(), PUSH_DELAY_MS);
}

function reload(): boolean {
  try {
    const last = Number(sessionStorage.getItem(RELOADED) ?? 0);
    if (Date.now() - last < 60_000) return false;
    sessionStorage.setItem(RELOADED, String(Date.now()));
  } catch {
    return false;
  }
  location.reload();
  return true;
}

let listening = false;

/** Start syncing (main window, after the sign-in gate). Safe to call again: it re-pulls only when not running. */
export async function startSync(): Promise<void> {
  if (meta || status.state === "starting") return;
  setStatus({ state: "starting" });
  try {
    if ((await exchange()) && reload()) return;
    if (!meta) return;
    setStatus({ state: "on", at: Date.now() });
    if (!listening) {
      listening = true;
      addEventListener("storage", (e) => { if (e.key === null || SYNC_KEYS.includes(e.key)) look(); });
      addEventListener("pagehide", () => void flush());
    }
    clearInterval(pollTimer);
    pollTimer = setInterval(look, POLL_MS);
  } catch (e) {
    meta = null;
    failed(e);
  }
}

/** "Sincronizar agora": push what is pending, pull, and reload when the account had newer values. */
export async function syncNow(): Promise<string> {
  if (!meta) {
    await startSync();
    return statusText();
  }
  try {
    look();
    await flush();
    if (await exchange()) {
      location.reload();
      return t("Aplicando as preferências da conta…", "Applying the account's preferences…");
    }
    setStatus({ state: "on", at: Date.now() });
  } catch (e) {
    failed(e);
  }
  return statusText();
}

const clock = (ms: number) => new Date(ms).toLocaleTimeString(t("pt-BR", "en-US"), { hour: "2-digit", minute: "2-digit" });

/** One line for the user menu / a toast. */
export function statusText(s: SyncStatus = status): string {
  if (s.state === "on") return t(`Preferências sincronizadas às ${clock(s.at ?? Date.now())}`, `Preferences synced at ${clock(s.at ?? Date.now())}`);
  if (s.state === "starting") return t("Sincronizando preferências…", "Syncing preferences…");
  if (s.state === "error") return t(`Sincronização de preferências falhou: ${s.error}`, `Preference sync failed: ${s.error}`);
  if (s.reason === "locked") return t("Sincronização desligada: desbloqueie o cofre (SOURCES → Conta)", "Sync off: unlock the vault (SOURCES → Account)");
  return t("Sincronização desligada (entre na sua conta)", "Sync off (sign in to your account)");
}

/** Items for the user menu (account.ts): the sync line and "Sincronizar agora". */
export function syncMenuItems(): MenuItem[] {
  return [
    { label: statusText(), disabled: true, run: () => {} },
    { label: t("Sincronizar agora", "Sync now"), run: () => void syncNow().then(async (msg) => (await import("./ui")).toast(msg)) },
  ];
}
