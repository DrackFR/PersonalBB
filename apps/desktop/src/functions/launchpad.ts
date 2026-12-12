// Launchpad-style components: W (monitor/worksheet), GD (graphic dashboard),
// CN (security news) and NEWS (market-wide filings feed with alert rows).
// W styles (volume bars, tick arrow, flags, grouped view) live in monitor.css.
import { listOf } from "../listdrag";
import { api, post, qs } from "../api";
import type { PriceBarV1, PricesV1 } from "../contracts.gen";
import { macroId, register, secLabel, withMarket } from "../command";
import { big, curSym, date, dateTime, num, pct, reco, sectorName, signClass, t } from "../format";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { openMenu, type MenuItem } from "../menus";
import { aiKeyCard } from "../shell/aiconnect";
import { head, menuAct, redBar } from "../screen";
import { secBox } from "../shell/secbox";
import { securityHeader } from "../shell/sechead";
import { quoteFromBars } from "../shell/sechead-logic";
import { el, emptyState, fill, loading, movableColumns, showError, sparkline, table, tableExport, toast, type Col } from "../ui";
import { newsBrief } from "./ai";
import { canView, openDoc } from "./docview";
import { openStory } from "./storyreader";
import { aiState, aiWanted, arrange, headlineText, newsPrefs, rankItems, rated, ratedNow, relBars, relClass, saveNewsPrefs, shownTr, storyWeight, verdictOf, type NewsPrefs } from "./newsai";
import { FS_FIELDS, fsBlank, fsConfigured, fsForwardMemo, fsFx, fsHeld, fsNotice, fsReason, fsValues, isFsField, type FxRate } from "./factsetkit";
import { formulaSection, fxCol, fxKey, isFxKey, loadFormulas } from "./wformula";
import { noteSheet, numbered, saveFile } from "./wmeta";
import { freeName, noteVersion, plainText, shareText, versionDiff, type SharedSheet, type SheetMeta, type Version } from "./wlist-core";
import { allDay, barScale, barShare, colWidth, COLUMN_SETS, dropZero, FILL_W, HEAD_W, LEAD, MAX_AUTO_W, MIN_W, nextWSort, placeKey, quoteTime, sortedBy, Undo, yahooOf, type WSort } from "./wgrid";
import "./factset.css";
import "./monitor.css";
import "./news.css";

export const DEFAULT_WATCH = ["PETR4", "VALE3", "ITUB4", "BBDC4", "WEGE3"];

/** "AAPL US BTC CRYPTO PETR4" -> ["AAPL.US", "BTC-USD.CRYPTO", "PETR4"] (market tokens fold into the id). */
function parseTickers(tokens: string[]): string[] {
  const out: string[] = [];
  for (let i = 0; i < tokens.length; i++) {
    const [id, used] = withMarket(tokens[i].toUpperCase(), tokens[i + 1]?.toUpperCase());
    out.push(id);
    i += used;
  }
  return out;
}

// ------------------------------------------------------------------ W (monitor)
// Lists. The main list keeps its internal id PRINCIPAL and its storage key (pbb.watch, also read by CORR, ALRT
// and ERN) whatever it is called on screen: its display name lives in pbb.watch.name. Named lists live in
// pbb.lists; renaming one records old -> new in pbb.lists.renamed, so panels and saved views that still say
// '@OLD' keep opening it. Per-list settings (columns, grouping, collapsed groups) are keyed by the internal id.
const MAIN = "PRINCIPAL";
const NAME_KEY = "pbb.watch.name";
const RENAMED_KEY = "pbb.lists.renamed";
const GROUP_KEY = "pbb.watch.group";
const COLLAPSE_KEY = "pbb.watch.collapsed";
const NOFLAG_KEY = "pbb.watch.noflag"; // lists whose Flag (d / xd) column is hidden (Columns picker)
const CGROUP_KEY = "pbb.watch.cgroups"; // the user's own groups per list: names in order + ticker -> group
const WIDTH_KEY = "pbb.watch.w"; // column widths the user dragged, per list
const SORT_KEY = "pbb.watch.sort"; // the header sorted by, per list
const VERSIONS_KEY = "pbb.watch.versions"; // a list's earlier states, the last 20 (File → View Older Versions)
const PER_LIST_KEYS = ["pbb.watch.cols", GROUP_KEY, COLLAPSE_KEY, NOFLAG_KEY, CGROUP_KEY, WIDTH_KEY, SORT_KEY, VERSIONS_KEY, "pbb.wlib.meta"];
interface CustomGroups { groups: { id: string; name: string }[]; of: Record<string, string> }
const cgroupsOf = (list: string): CustomGroups => {
  const g = load<Record<string, CustomGroups>>(CGROUP_KEY, {})[list];
  return { groups: [...(g?.groups ?? [])], of: { ...(g?.of ?? {}) } };
};
const saveCgroups = (list: string, g: CustomGroups) => {
  const all = load<Record<string, CustomGroups>>(CGROUP_KEY, {});
  all[list] = g;
  save(CGROUP_KEY, all);
};
const groupName = (s: string | null) => (s ?? "").trim().slice(0, 40);
/** Asks for a name and appends a group to the list; returns its id (null when cancelled or a duplicate). */
function newGroup(list: string, assign?: string): string | null {
  const name = groupName(prompt(t("Nome do novo grupo:", "New group name:")));
  if (!name) return null;
  const g = cgroupsOf(list);
  if (g.groups.some((x) => x.name.toLowerCase() === name.toLowerCase())) { toast(t(`Já existe o grupo ${name}`, `Group ${name} already exists`)); return null; }
  const id = `g${Date.now().toString(36)}`;
  g.groups.push({ id, name });
  if (assign) g.of[assign] = id;
  saveCgroups(list, g);
  return id;
}
/** Puts a ticker in a group of the list (null = no group). */
function assignGroup(list: string, ticker: string, gid: string | null) {
  const g = cgroupsOf(list);
  if (gid) g.of[ticker] = gid;
  else delete g.of[ticker];
  saveCgroups(list, g);
}
const flagHidden = (list: string) => !!load<Record<string, boolean>>(NOFLAG_KEY, {})[list];
const setFlagHidden = (list: string, hide: boolean) => {
  const all = load<Record<string, boolean>>(NOFLAG_KEY, {});
  if (hide) all[list] = true;
  else delete all[list];
  save(NOFLAG_KEY, all);
};
const EVERY = [5, 15, 30, 60];
const GROUP_NS = [5, 10, 20];
/** Root row of the grouped view (the reference monitor hangs its groups under the index). */
const BENCH = "IBOV.IDX";
/** /api/monitor answers for 60 tickers a call (plus the benchmark as a 61st, for the grouped view): a longer list is asked
 *  in pieces. */
const MAX_ROWS = 60;
/** Fired on this window after a list rename, so other W panels showing that list follow it. */
const LISTS_EVENT = "pbb:lists";
// Custom columns (W): chosen per list from /api/monitor/fields (price columns + fundamentals/consensus from COMP).
const DEFAULT_COLS = ["d2", "spark", "last", "r1d", "zscore", "r1d_bar", "r1m", "chg", "rytd"];
/** Columns drawn from what /api/monitor always sends (the others are asked for by name). */
const BUILTIN_COLS = new Set([...DEFAULT_COLS, "volume", "name", "date", "open", "high", "low", "prev", "time", "high52", "low52", "rvol", "avg_volume20", "chg_tx", "pchg", "ern_next", "sanc"]);
type WCol = Col<any> & { kind?: string; /** why a row has no value here */ why?: (r: any) => string | undefined };
const MAX_COLS = 14;
const WLIB_FAV_KEY = "pbb.wlib.favs";
interface FieldDef { key: string; name: string; name_en: string; kind: string; group: string; data?: string }
/** Columns worked out here, not by the worker: in the pickers, never in a formula. */
const LOCAL_FIELDS: FieldDef[] = [
  { key: "d2", name: "Gráfico de 2 dias", name_en: "2-Day Graph", kind: "local", group: "Preço" },
  { key: "zscore", name: "Z-score da variação do dia", name_en: "1D Move Z-Score", kind: "local", group: "Preço" },
  { key: "r1d_bar", name: "%1D em barra", name_en: "1D Percent Bar", kind: "local", group: "Preço" },
  { key: "pchg", name: "%Var com barra", name_en: "%Chg with Bar", kind: "local", group: "Preço" },
  { key: "chg_tx", name: "Variação líquida", name_en: "Net Chg", kind: "local", group: "Preço" },
  { key: "ern_next", name: "Resultado (próxima data)", name_en: "Earnings (next date)", kind: "local", group: "Indicadores" },
  { key: "sanc", name: "Sanções (OFAC)", name_en: "Sanctions (OFAC)", kind: "local", group: "Indicadores" },
];
let fieldCatalogue: Promise<FieldDef[]> | null = null;
// FactSet consensus columns (fs_*) join the catalogue when a FactSet key is saved; their values are merged in the browser
// (factsetkit) and kept out of the export, like every FactSet figure.
const FS_GROUP = "FactSet (consenso)ᶠ";
const fieldsList = async (): Promise<FieldDef[]> => {
  fieldCatalogue ??= api("/api/monitor/fields").then((d: any) => d.fields as FieldDef[]).catch(() => { fieldCatalogue = null; return []; });
  const [fields, fs] = await Promise.all([fieldCatalogue, fsConfigured()]);
  return [...fields, ...LOCAL_FIELDS, ...(fs ? FS_DEFS : [])];
};
const FS_DEFS: FieldDef[] = FS_FIELDS.map(([key, name, name_en, kind]) => ({ key, name, name_en, kind, group: FS_GROUP }));
const colsFor = (list: string): string[] => load<Record<string, string[]>>("pbb.watch.cols", {})[list] ?? DEFAULT_COLS;
const saveCols = (list: string, keys: string[] | null) => {
  const all = load<Record<string, string[]>>("pbb.watch.cols", {});
  if (keys) all[list] = keys;
  else delete all[list];
  save("pbb.watch.cols", all);
};

const own = (o: object, k: string) => Object.prototype.hasOwnProperty.call(o, k);
/** New list names: letters (accents too), digits, _ and -, upper case, up to 20 characters. */
const cleanName = (s: string) => String(s ?? "").normalize("NFC").trim().toUpperCase().replace(/[^\p{L}\p{N}_-]/gu, "").slice(0, 20);
const upperName = (s: string) => String(s ?? "").trim().toUpperCase();
/** On-screen name of the main list (PRINCIPAL until the user renames it). */
export const mainListName = (): string => cleanName(load<string>(NAME_KEY, MAIN)) || MAIN;
const namedLists = () => load<Record<string, string[]>>("pbb.lists", {});
const listLabel = (id: string) => (id === MAIN ? mainListName() : id);

/** '@NAME' -> internal list id: the main list (as PRINCIPAL or by its display name), a named list, or a name a
 *  list was renamed from (followed through pbb.lists.renamed). null when no list answers to it. The name as
 *  typed (upper case) is tried before its cleaned form: lists created before names were cleaned can hold
 *  punctuation or more than 20 characters. */
export function resolveListId(name: string): string | null {
  const named = namedLists();
  const renamed = load<Record<string, string>>(RENAMED_KEY, {});
  let n = upperName(name);
  for (let hop = 0; n && hop < 16; hop++) {
    if (n === MAIN) return MAIN;
    if (own(named, n)) return n;
    const c = cleanName(n);
    if (c === MAIN || c === mainListName()) return MAIN;
    if (c && own(named, c)) return c;
    n = own(renamed, n) ? upperName(renamed[n]) : c && own(renamed, c) ? upperName(renamed[c]) : "";
  }
  return null;
}

/** Tickers of a W list by any of its names ([] when no list answers to it). Used by ERN '@LIST'. */
export function watchListTickers(name: string): string[] {
  const id = resolveListId(name);
  return id ? watchLists()[id] ?? [] : [];
}

function watchLists(): Record<string, string[]> {
  return { [MAIN]: load<string[]>("pbb.watch", DEFAULT_WATCH), ...namedLists() };
}
function saveWatchList(name: string, items: string[] | null) {
  if (name === MAIN) return save("pbb.watch", items ?? []);
  const o = namedLists();
  if (items) o[name] = items;
  else delete o[name];
  save("pbb.lists", o);
}

/** Rename key `from` of a stored object to `to` (null = drop it), keeping the other keys in order. */
function moveKey(storage: string, from: string, to: string | null) {
  const o = load<Record<string, unknown>>(storage, {});
  if (!own(o, from)) return;
  const out: Record<string, unknown> = {};
  for (const [k, x] of Object.entries(o)) {
    if (k === from) { if (to) out[to] = x; }
    else if (k !== to) out[k] = x;
  }
  save(storage, out);
}

/** Why `n` can't be the name of list `self` (null = new list), or null when it can. */
function nameError(n: string, self: string | null): string | null {
  if (!n) return t("Nome vazio — use letras, números, _ ou -", "Empty name — use letters, digits, _ or -");
  const taken = t(`Já existe uma lista ${n}`, `There is already a list named ${n}`);
  if (self === MAIN) return own(namedLists(), n) ? taken : null; // back to PRINCIPAL is fine
  if (n === MAIN || n === mainListName()) return t(`${n} é o nome da lista principal`, `${n} is the main list's name`);
  return n !== self && own(namedLists(), n) ? taken : null;
}

/** false (nothing changed) when list `id` no longer exists — another panel or window renamed or deleted it. */
function renameList(id: string, n: string): boolean {
  if (id !== MAIN && !own(namedLists(), id)) return false;
  const old = listLabel(id);
  if (n === old) return true;
  const renamed = load<Record<string, string>>(RENAMED_KEY, {});
  delete renamed[n]; // a real list owns this name now
  if (id === MAIN) {
    save(NAME_KEY, n);
    if (old !== MAIN) renamed[old] = n; // '@<old display name>' keeps opening the main list (PRINCIPAL always does)
  } else {
    moveKey("pbb.lists", id, n);
    for (const k of PER_LIST_KEYS) moveKey(k, id, n); // custom columns, grouping and collapsed groups follow the list
    renamed[old] = n;
    const favs = load<string[]>(WLIB_FAV_KEY, []);
    if (favs.includes(id)) save(WLIB_FAV_KEY, favs.map((x) => (x === id ? n : x)));
  }
  for (const k of Object.keys(renamed)) if (renamed[k] === old) renamed[k] = n; // keep alias chains one hop long
  save(RENAMED_KEY, renamed);
  return true;
}

function createList(n: string) {
  const renamed = load<Record<string, string>>(RENAMED_KEY, {});
  if (own(renamed, n)) { delete renamed[n]; save(RENAMED_KEY, renamed); }
  saveWatchList(n, []);
  noteSheet(n, { created: new Date().toISOString() });
}

/** Create a new named W list holding `tickers` (TSCR "Save as W list"), under W's own naming rules. Returns the list
 *  id, or the reason it could not be created (empty or taken name). Open it as 'W @<id>' only: W re-saves the
 *  tickers of its tails, so 'W @NAME T1 T2' would overwrite later edits when the tab is restored. */
export function createWatchList(name: string, tickers: string[]): { id: string | null; error: string | null } {
  const n = cleanName(name);
  const error = nameError(n, null);
  if (error) return { id: null, error };
  createList(n);
  saveWatchList(n, [...new Set(tickers.map((x) => String(x).trim().toUpperCase()).filter(Boolean))]);
  return own(namedLists(), n) ? { id: n, error: null }
    : { id: null, error: t("Não foi possível salvar a lista (armazenamento indisponível).", "Could not save the list (storage unavailable).") };
}

/** Every list, main first: internal id → tickers (WLIB). */
export const allWatchLists = (): Record<string, string[]> => watchLists();
export const watchListLabel = (id: string): string => listLabel(id);

/** A list as it travels (Share, Send, WLIB export): securities, columns and groups. */
export function sheetOf(id: string): SharedSheet | null {
  const tickers = watchLists()[id];
  if (!tickers) return null;
  const g = cgroupsOf(id);
  return { name: listLabel(id), tickers, cols: perList<string[]>("pbb.watch.cols", id), group: perList<GroupPref>(GROUP_KEY, id), groups: g.groups.length ? g : null };
}
/** Makes a list of yours out of a shared or sample worksheet; a name already taken gets a number. */
export function installSheet(x: SharedSheet, from: "import" | "template", origin?: string): { id: string | null; error: string | null } {
  const name = freeName(cleanName(x.name) || "W", (n) => nameError(n, null) !== null && !!n);
  const r = createWatchList(name, x.tickers);
  if (!r.id) return r;
  if (x.cols?.length) saveCols(r.id, x.cols.slice(0, MAX_COLS));
  if (x.groups) saveCgroups(r.id, x.groups);
  if (x.group) setGroupPref(r.id, { on: x.group.on, n: x.group.n, by: x.group.by as GroupPref["by"], avg: x.group.avg });
  noteSheet(r.id, { from, origin });
  window.dispatchEvent(new CustomEvent(LISTS_EVENT));
  return r;
}
/** Renames a list under W's rules; the reason it could not be, or null when done. */
export function renameWatchList(id: string, name: string): string | null {
  const n = cleanName(name), err = nameError(n, id);
  if (err) return err;
  if (!renameList(id, n)) return t("A lista não existe mais.", "The list no longer exists.");
  window.dispatchEvent(new CustomEvent(LISTS_EVENT));
  return null;
}
/** What the trash can keeps of a list: all of it. */
export interface TrashedList { state: unknown; meta?: SheetMeta }
/** Deletes a named list and returns what brings it back; null when there is no such list. */
export function trashList(id: string): TrashedList | null {
  if (id === MAIN || !own(namedLists(), id)) return null;
  const kept: TrashedList = { state: listState(id), meta: numbered([id])[id] };
  if (!deleteList(id)) return null;
  window.dispatchEvent(new CustomEvent(LISTS_EVENT));
  return kept;
}
export function untrashList(name: string, tickers: string[], kept?: TrashedList): { id: string | null; error: string | null } {
  const r = createWatchList(freeName(cleanName(name) || "W", (n) => nameError(n, null) !== null), tickers);
  if (r.id && kept?.state) restoreList(r.id, { ...(kept.state as ListState) });
  if (r.id && kept?.meta) noteSheet(r.id, { created: kept.meta.created, opened: kept.meta.opened, from: kept.meta.from, origin: kept.meta.origin });
  if (r.id) window.dispatchEvent(new CustomEvent(LISTS_EVENT));
  return r;
}

/** false (nothing deleted) for the main list or a list that no longer exists. */
function deleteList(id: string): boolean {
  if (id === MAIN || !own(namedLists(), id)) return false;
  saveWatchList(id, null);
  for (const k of PER_LIST_KEYS) moveKey(k, id, null);
  const renamed = load<Record<string, string>>(RENAMED_KEY, {});
  for (const k of Object.keys(renamed)) if (renamed[k] === id) delete renamed[k];
  save(RENAMED_KEY, renamed);
  return true;
}

/** by: "rank" = Top N / Bottom N / Everything Else by %1D; "sector" = one group per sector (B3 classification);
 *  "custom" = the user's own groups (pbb.watch.cgroups), filled by dragging rows or a row's right-click menu. */
interface GroupPref { on: boolean; n: number; by?: "rank" | "sector" | "custom"; avg?: boolean }
const groupPref = (id: string): GroupPref => ({ on: false, n: 10, by: "rank", ...(load<Record<string, Partial<GroupPref>>>(GROUP_KEY, {})[id] ?? {}) });
const setGroupPref = (id: string, p: GroupPref) => {
  const all = load<Record<string, GroupPref>>(GROUP_KEY, {});
  all[id] = p;
  save(GROUP_KEY, all);
};
const collapsedOf = (id: string) => new Set(load<Record<string, string[]>>(COLLAPSE_KEY, {})[id] ?? []);
const saveCollapsed = (id: string, s: Set<string>) => {
  const all = load<Record<string, string[]>>(COLLAPSE_KEY, {});
  if (s.size) all[id] = [...s];
  else delete all[id];
  save(COLLAPSE_KEY, all);
};

/** Checkbox popover to choose a list's columns (up to MAX_COLS, in the order ticked). The list is resolved
 *  again on Apply/Default (it may have been renamed meanwhile); onDone gets its id, or null when it is gone. */
async function pickColumns(anchor: HTMLElement, list: string, onDone: (id: string | null) => void, label = list) {
  document.querySelector(".colpick")?.remove();
  const defs = await fieldsList();
  // Formula columns (wformula.ts) are ticked in the same array, as f_<id>; one deleted elsewhere is dropped here.
  const fxItems = await loadFormulas();
  let chosen = colsFor(list).filter((k) => !isFxKey(k) || !fxItems || fxItems.some((f) => fxKey(f.id) === k));
  let showFlag = !flagHidden(list);
  const count = el("span", { class: "muted" });
  const body = el("div", { class: "colpick-body" });
  const paint = () => {
    count.textContent = `${chosen.length}/${MAX_COLS}`;
    fx?.refresh();
    const groups = [...new Set(defs.map((d) => d.group))];
    const flagBox = el("input", { type: "checkbox" }) as HTMLInputElement;
    flagBox.checked = showFlag;
    flagBox.addEventListener("change", () => { showFlag = flagBox.checked; });
    body.replaceChildren(
      el("fieldset", {}, el("legend", {}, "Ticker"),
        el("label", { title: t("d = cotação atrasada · xd = data ex de provento", "d = delayed quote · xd = ex-dividend date") },
          flagBox, ` ${t("Flag (d / xd)", "Flag (d / xd)")}`)),
      ...groups.map((g) => el("fieldset", {}, el("legend", {}, g),
      ...defs.filter((d) => d.group === g).map((d) => {
        const box = el("input", { type: "checkbox" }) as HTMLInputElement;
        box.checked = chosen.includes(d.key);
        box.disabled = !box.checked && chosen.length >= MAX_COLS;
        box.addEventListener("change", () => {
          chosen = box.checked ? [...chosen, d.key] : chosen.filter((k) => k !== d.key);
          paint();
        });
        return el("label", {}, box, ` ${t(d.name, d.name_en)}`);
      }))));
  };
  const apply = (keys: string[] | null) => {
    const cur = resolveListId(list);
    if (cur) {
      saveCols(cur, keys);
      setFlagHidden(cur, keys !== null && !showFlag); // Default shows it again
    }
    root.remove();
    onDone(cur);
  };
  const fx = fxItems && formulaSection({
    defs: defs.filter((d) => !LOCAL_FIELDS.includes(d)), tickers: () => watchLists()[resolveListId(list) ?? list] ?? [], isOn: (k) => chosen.includes(k), canAdd: () => chosen.length < MAX_COLS,
    toggle: (k, on) => { chosen = on ? [...chosen.filter((x) => x !== k), k] : chosen.filter((x) => x !== k); paint(); },
    gone: (k) => { chosen = chosen.filter((x) => x !== k); paint(); },
  }, fxItems);
  const root = el("div", { class: "colpick" },
    el("div", { class: "colpick-head" }, el("b", {}, t(`Colunas — lista ${label}`, `Columns — list ${label}`)), count),
    fx?.root ?? null,
    body,
    el("div", { class: "colpick-foot" },
      el("button", { class: "chip", onclick: () => apply(null) }, t("Padrão", "Default")),
      el("button", { class: "chip on", onclick: () => apply(chosen) }, t("Aplicar", "Apply"))));
  const r = anchor.getBoundingClientRect();
  Object.assign(root.style, { left: `${Math.min(r.left, innerWidth - 560)}px`, top: `${r.bottom + 2}px` });
  document.body.append(root);
  const outside = (e: MouseEvent) => { if (!root.contains(e.target as Node) && e.target !== anchor) { root.remove(); document.removeEventListener("mousedown", outside); } };
  setTimeout(() => document.addEventListener("mousedown", outside));
  paint();
}

/** Formatting for a custom (non-price) column by its kind, the way the terminal prints it: no "x", no leading zero. */
function extraCol(d: FieldDef): WCol {
  const f = (x: any) => {
    if (x == null) return "";
    switch (d.kind) {
      case "pct": return dropZero(pct(x, 1));
      case "multiple": return dropZero(num(x, 3));
      case "money": return big(x);
      case "price": return num(x);
      case "count": return num(x, 0);
      default: return String(x);
    }
  };
  const full = t(d.name, d.name_en), label = full.replace(/\s*\((terceiros|third-party)\)$/, "");
  if (d.key === "recommendation") {
    return { key: d.key, label, kind: "text", num: false, headTitle: full, fmt: (x) => reco(x)?.label ?? "", cls: (x) => reco(x)?.cls ?? "wmon-tx", raw: (r) => { const x = reco(r.recommendation); return x ? 6 - x.rank : null; } };
  }
  if (isFsField(d.key)) {
    return { key: d.key, label, num: true, fmt: f, kind: d.kind, cls: () => "wmon-v fs-fwd",
             headTitle: `${label} — ${t("consenso FactSet; preço da lista", "FactSet consensus; list price")} · ${fsNotice()}`,
             title: (r: any) => [r._fs_fy ? `FY1 = ${r._fs_fy}` : "", r._fs_fx].filter(Boolean).join(" · ") || undefined, why: (r: any) => r._fs_why || (r._fs_fy ? fsBlank() : undefined) };
  }
  return { key: d.key, label, kind: d.kind, num: d.kind !== "text", fmt: d.key === "sector" ? (x) => sectorName(x) : f, headTitle: full,
    title: (r) => r.field_sources?.[d.key] };
}

// ---- row glyphs: volume bars, bell, badge, last-tick arrow, d/xd flag, in-cell bar
const SVG_NS = "http://www.w3.org/2000/svg";
const todayBrt = () => new Intl.DateTimeFormat("en-CA", { timeZone: "America/Sao_Paulo" }).format(new Date());
const svgEl = (w: number, h: number, ...kids: [tag: string, attrs: Record<string, string | number>][]): SVGSVGElement => {
  const svg = document.createElementNS(SVG_NS, "svg");
  for (const [k, x] of Object.entries({ width: w, height: h, viewBox: `0 0 ${w} ${h}`, "aria-hidden": "true" })) svg.setAttribute(k, String(x));
  for (const [tag, attrs] of kids) {
    const n = document.createElementNS(SVG_NS, tag);
    for (const [k, x] of Object.entries(attrs)) n.setAttribute(k, String(x));
    svg.append(n);
  }
  return svg;
};
/** Five ascending bars, `lit` of them on; the header's are smaller and touch. */
const BARS = [4, 6, 9, 11, 14];
const bars5 = (lit: number) => svgEl(19, 14, ...BARS.map((h, i): [string, Record<string, string | number>] => ["rect", { x: i * 4, y: 14 - h, width: 3, height: h, class: i < lit ? "wmon-on" : "wmon-off" }]));
const barsHead = () => svgEl(14, 10, ...[2, 4, 6, 8, 10].map((h, i): [string, Record<string, string | number>] => ["rect", { x: i * 2.8, y: 10 - h, width: 2.3, height: h, fill: "currentColor" }]));
const bellIcon = () => svgEl(12, 13, ["path", { d: "M6 .6C8.2.6 9.4 2 9.4 4.2V8l2.2 2H.4l2.2-2V4.2C2.6 2 3.8.6 6 .6zM4 11h4a2 1.9 0 0 1-4 0z", fill: "currentColor" }]);
/** The terminal's gauge — ring open at the bottom, its ticks and the needle: black on a yellow square in the rows, grey
 *  with an amber needle in the header. */
const gaugeIcon = (filled: boolean) => svgEl(16, 16,
  ...(filled ? [["rect", { width: 16, height: 16, class: "wmon-gauge" }] as [string, Record<string, string | number>]] : []),
  ["path", { d: "M3.55 12.45A5.75 5.75 0 1 1 12.45 12.45M3.55 12.45l1.1-.85M12.45 12.45l-1.1-.85M2.3 8.85h2.1M13.7 8.85h-2.1M4.1 4.95l1.35 1.35M11.9 4.95l-1.35 1.35", fill: "none", stroke: filled ? "#241c00" : "currentColor", "stroke-width": filled ? 1.15 : 1.2 }],
  ["path", { d: "M7.8 4h.4l.9 8.7a1.1 1.1 0 0 1-2.2 0z", fill: filled ? "#000" : "#d9952f" }]);

/** Relative-volume glyph: last session's volume / mean of the previous 20 sessions (worker field rvol). */
function volGlyph(r: any): HTMLElement {
  const rv: number | null = r.rvol ?? null;
  const lit = rv == null ? 0 : rv >= 1.75 ? 5 : rv >= 1.2 ? 4 : rv >= 0.8 ? 3 : rv >= 0.45 ? 2 : 1;
  const title = rv == null
    ? t("Volume relativo indisponível (sem volume no pregão ou menos de 5 pregões com volume)", "Relative volume unavailable (no volume in the session or fewer than 5 sessions with volume)")
    : t(`Volume relativo ${num(rv, 2)}× — ${big(r.volume)} em ${date(r.date)} vs média de 20 pregões ${big(r.avg_volume20)}`,
        `Relative volume ${num(rv, 2)}× — ${big(r.volume)} on ${date(r.date)} vs 20-session average ${big(r.avg_volume20)}`)
      + (r.date === todayBrt() ? t(" · pregão de hoje: volume até agora", " · today's session: volume so far") : "")
      + (rv >= 3 ? t(" · volume incomum (≥ 3×)", " · unusual volume (≥ 3×)") : "");
  return el("span", { class: `wmon-vol${lit === 5 ? " full" : lit === 1 ? " low" : ""}`, title }, bars5(lit));
}

/** Last-tick direction per ticker, remembered across refreshes and re-renders (module scope). */
interface Tick { px: number; dir: number; at: string | null }
const ticks = new Map<string, Tick>();
function noteTick(r: any) {
  if (r.last == null || !r.ticker) return;
  const p = ticks.get(r.ticker);
  if (!p) { ticks.set(r.ticker, { px: r.last, dir: 0, at: null }); return; }
  if (r.last !== p.px) {
    p.dir = r.last > p.px ? 1 : -1;
    p.at = new Intl.DateTimeFormat("pt-BR", { timeZone: settings.tz, hour: "2-digit", minute: "2-digit", second: "2-digit" }).format(new Date());
  }
  p.px = r.last;
}
function tickArrow(r: any): HTMLElement {
  const p = ticks.get(r.ticker);
  const seen = !!p?.at;
  const dir = seen ? p!.dir : Math.sign(r.chg ?? 0);
  const title = seen
    ? t(`Último tick: ${dir > 0 ? "alta" : "baixa"} (mudança vista na atualização das ${p!.at})`, `Last tick: ${dir > 0 ? "up" : "down"} (change seen on the ${p!.at} refresh)`)
    : t("Nenhuma mudança de preço vista desde que o painel abriu: a seta mostra a direção vs o fechamento anterior",
        "No price change seen since the panel opened: the arrow shows the direction vs the previous close");
  return el("span", { class: `wmon-tick ${dir > 0 ? "wmon-tup" : dir < 0 ? "wmon-tdn" : ""}`, title }, dir > 0 ? "↑" : dir < 0 ? "↓" : "");
}

/** The change shown includes an ex-date's payout drop (xd on the latest session, not pending pre-open). */
const xdInChange = (r: any) => !!r.xd && !r.xd_pending;

/** Meaning of the letter at the right of the ticker (header tooltip). From the worker (monitorflags.py). */
const FLAG_LEGEND: [string, string] = [
  "d = cotação não é ao vivo: atrasada (brapi, ~15 min), de fim de dia (COTAHIST, Tiingo) ou série diária\n"
    + "xd = data ex de provento em dinheiro (dividendo, JCP, rendimento): a variação do dia inclui a queda do provento\n"
    + "xd contornado = hoje é a data ex, mas o pregão ainda não tem cotação: a variação ainda é a do último pregão, com direito\n"
    + "vazio = cotação ao vivo (Finnhub, cripto)\nPasse o mouse na marca para a data com, o valor e a hora da coleta; Formato → Marcas d / xd as oculta.",
  "d = not a live quote: delayed (brapi, ~15 min), end-of-day (COTAHIST, Tiingo) or a daily series\n"
    + "xd = ex-date of a cash distribution (dividend, JCP, income): the day's change includes the payout drop\n"
    + "outlined xd = today is the ex-date but the session has no quote yet: the change is still the last session's, cum rights\n"
    + "blank = live quote (Finnhub, crypto)\nHover a mark for the cum date, the amount and when it was fetched; Format → d / xd Marks hides them.",
];

/** 'xd' on the ex-date of a cash distribution, else 'd' for a delayed / end-of-day source. */
function flagOf(r: any): HTMLElement | null {
  const lines: string[] = [];
  const x = r.xd_info;
  if (r.xd && x) {
    lines.push(r.xd_pending
      ? t(`xd = data ex hoje (${date(x.ex_date)}): ${x.label} de ${num(x.rate, 4)} por ação (data com ${date(x.data_com)}). O pregão de hoje ainda não tem cotação: a variação exibida é a do último pregão, ainda com direito.`,
          `xd = ex-date today (${date(x.ex_date)}): ${x.label} of ${num(x.rate, 4)} per share (cum date ${date(x.data_com)}). Today's session has no quote yet: the change shown is the last session's, still cum rights.`)
      : t(`xd = data ex ${date(x.ex_date)}: ${x.label} de ${num(x.rate, 4)} por ação (data com ${date(x.data_com)}). A variação do dia inclui a queda do provento.`,
          `xd = ex-date ${date(x.ex_date)}: ${x.label} of ${num(x.rate, 4)} per share (cum date ${date(x.data_com)}). The day's change includes the payout drop.`));
  }
  if (r.delayed) {
    const why: Record<string, [string, string]> = {
      delayed: ["d = cotação com atraso (brapi não é tempo real)", "d = delayed quote (brapi is not real time)"],
      eod: ["d = preço de fechamento (arquivo de fim de dia)", "d = closing price (end-of-day file)"],
      daily: ["d = série diária", "d = daily series"],
    };
    const [pt, en] = why[r.delay_kind] ?? ["d = atrasado", "d = delayed"];
    // When the latest bar was fetched: a brapi row served from storage after an error, or a slow index refresh, shows its real age.
    const asOf = r.as_of ? t(` · ingerido em ${dateTime(r.as_of)}`, ` · ingested ${dateTime(r.as_of)}`) : "";
    lines.push(`${t(pt, en)}${asOf} · ${r.source ?? ""}`);
  }
  if (!r.xd && !r.delayed) return null;
  const kind = r.xd ? (r.xd_pending ? "wmon-fl-xd wmon-fl-pend" : "wmon-fl-xd") : "wmon-fl-d";
  const tip = lines.join("\n");
  return el("span", { class: `wmon-fl ${kind}`, title: tip, "aria-label": tip }, r.xd ? "xd" : "d");
}

/** 1D move z-score from the row's 60-day sparkline closes (r1d / daily return std dev). */
function zScoreOf(r: any): number | null {
  if (r.r1d == null || !Array.isArray(r.spark) || r.spark.length < 6) return null;
  const pts = r.spark.filter((x: unknown): x is number => typeof x === "number" && x > 0);
  if (pts.length < 6) return null;
  const rets: number[] = [];
  for (let i = 1; i < pts.length; i++) rets.push(pts[i] / pts[i - 1] - 1);
  const mean = rets.reduce((a, x) => a + x, 0) / rets.length;
  const variance = rets.reduce((a, x) => a + (x - mean) ** 2, 0) / Math.max(1, rets.length - 1);
  const sd = Math.sqrt(variance);
  if (!Number.isFinite(sd) || sd < 1e-6) return null;
  return (r.r1d - mean) / sd;
}

interface FieldHost { keys: () => string[]; add: (key: string) => void; drop: (key: string) => void; browse: (formula?: boolean) => void }
const REC_FIELDS = ["d2", "last", "high", "low", "open", "time", "volume", "r1d", "chg", "high52", "low52", "pchg", "r1d_bar", "zscore", "rytd", "r1m", "spark", "name"];
const REC_N = 6;
const REC_IND: [key: string, icon: string, cls: string][] = [["ern_next", "E", "wht"], ["sanc", "●", "red"], ["recommendation", "★", "grn"], ["dy", "●", "grn"], ["pe", "E", "wht"], ["roe", "●", "purp"], ["forward_pe", "E", "wht"], ["target_upside", "▲", "red"], ["ev_ebitda", "E", "wht"]];

/** The terminal's "Search for field" on a column header: the header becomes the amber field, the list opens under it. */
async function openFieldSearch(anchor: HTMLElement, host: FieldHost) {
  document.querySelector(".wmon-fpop")?.dispatchEvent(new Event("pbb:close"));
  const defs = await fieldsList();
  if (!anchor.isConnected) return;
  const inp = el("input", { class: "wmon-fpop-in", placeholder: t("Buscar campo", "Search for field"), spellcheck: "false", "aria-label": t("Buscar campo", "Search for field") }) as HTMLInputElement;
  const list = el("div", { class: "wmon-fpop-list" });
  let runs: (() => void)[] = [], sel = -1;
  const close = () => { root.remove(); document.removeEventListener("mousedown", outside, true); window.removeEventListener("resize", close); };
  const outside = (e: MouseEvent) => { if (!root.contains(e.target as Node)) close(); };
  const act = (fn: () => void) => () => { close(); fn(); };
  const row = (icon: HTMLElement, label: string, code: string, run: () => void, on = false) => {
    const i = runs.push(act(run)) - 1;
    return el("div", { class: `wmon-fpop-row${on ? " on" : ""}`, "data-i": i, title: on ? t("Já está na lista: clique para remover", "Already in the list: click to remove") : undefined, onclick: () => runs[i]() },
      icon, el("span", { class: "wmon-fpop-lbl" }, label), el("span", { class: "wmon-fpop-code" }, on ? "✓" : code));
  };
  const field = (d: FieldDef, icon?: HTMLElement) => {
    const on = host.keys().includes(d.key);
    return row(icon ?? el("span", { class: "wmon-fpop-ic" }, "◷"), t(d.name, d.name_en), d.key.toUpperCase(), () => (on ? host.drop(d.key) : host.add(d.key)), on);
  };
  const paint = () => {
    runs = [];
    sel = -1;
    const q = inp.value.trim().toLowerCase();
    const by = new Map(defs.map((d) => [d.key, d]));
    const rec = REC_FIELDS.filter((k) => by.has(k) && !host.keys().includes(k)).slice(0, REC_N).map((k) => by.get(k)!);
    const ind = REC_IND.filter(([k]) => by.has(k) && !host.keys().includes(k)).slice(0, 4);
    const hits = q ? defs.filter((d) => `${d.key} ${d.name} ${d.name_en}`.toLowerCase().includes(q)).slice(0, 12) : [];
    const more = (label: string) => row(el("span", { class: "wmon-fpop-ic" }), label, "", () => host.browse());
    list.replaceChildren(...(q
      ? [el("div", { class: "wmon-fpop-sec" }, t("Campos", "Fields")), ...(hits.length ? hits.map((d) => field(d)) : [el("div", { class: "wmon-fpop-no" }, t("Nenhum campo encontrado", "No field found"))])]
      : [el("div", { class: "wmon-fpop-sec" }, t("Campos recomendados", "Recommended Fields")), ...rec.map((d) => field(d)), more(t("Ver todos os campos…", "Browse All Fields...")),
         ...(ind.length ? [el("div", { class: "wmon-fpop-div" }), el("div", { class: "wmon-fpop-sec" }, t("Indicadores recomendados", "Recommended Indicators")),
           ...ind.map(([k, ic, cls]) => field(by.get(k)!, el("span", { class: `wmon-fpop-ind ${cls}` }, ic))), more(t("Ver todos os indicadores…", "Browse All Indicators..."))] : [])]),
      el("div", { class: "wmon-fpop-div" }),
      row(el("span", { class: "wmon-fpop-ic" }, "\"\""), t("Coluna personalizada", "Custom Column"), "", () => host.browse(true)));
  };
  inp.addEventListener("input", paint);
  inp.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "Escape") { e.preventDefault(); close(); }
    else if (e.key === "Enter") { e.preventDefault(); if (inp.value.trim() || sel >= 0) runs[Math.max(0, sel)]?.(); }
    else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const n = runs.length;
      sel = sel < 0 ? (e.key === "ArrowDown" ? 0 : n - 1) : (sel + (e.key === "ArrowDown" ? 1 : -1) + n) % n;
      list.querySelectorAll<HTMLElement>("[data-i]").forEach((x) => x.classList.toggle("sel", Number(x.dataset.i) === sel));
    }
  });
  const r = anchor.getBoundingClientRect();
  const left = Math.max(2, Math.min(r.left, innerWidth - 268)), top = r.top;
  Object.assign(inp.style, { width: `${Math.round(Math.max(104, Math.min(r.width, 130)))}px`, height: `${Math.round(r.height)}px` });
  list.style.maxHeight = `${Math.max(120, Math.round(innerHeight - r.bottom - 8))}px`;
  const root = el("div", { class: "wmon-fpop", role: "dialog", "aria-label": t("Buscar campo", "Search for field"), style: { left: `${Math.round(left)}px`, top: `${Math.round(top)}px` } }, inp, list);
  root.addEventListener("pbb:close", close);
  document.body.append(root);
  setTimeout(() => document.addEventListener("mousedown", outside, true));
  window.addEventListener("resize", close);
  paint();
  inp.focus();
}

/** A move with its bar from the middle of the cell (right = up, left = down); a bar past the scale is cut, with a break. */
function barCell(x: number | null | undefined, scale: number, text: string): Node | string {
  if (x == null) return "";
  const { pct: share, cut } = barShare(x, scale);
  return el("span", { class: "wmon-pb" },
    el("i", { class: `wmon-pb-fill ${x >= 0 ? "wmon-pos" : "wmon-neg"}${cut ? " cut" : ""}`, style: { width: `${share.toFixed(1)}%` }, "aria-hidden": "true" }),
    el("span", { class: "wmon-pb-tx" }, text));
}

const pxClass = (x: number | null | undefined) => (x == null || x === 0 ? "wmon-v" : x > 0 ? "wmon-up" : "wmon-down");
const signedNum = (x: number | null | undefined) => (x == null ? "" : dropZero(`${x > 0 ? "+" : ""}${num(x)}`));
const signedPct = (x: number | null | undefined) => (x == null ? "" : `${x > 0 ? "+" : ""}${pct(x, 2)}`);
/** "NVDA.US" → "NVDA": the market is in the row's tooltip. */
const symOf = (id: string) => id.replace(/\.(US|IDX|CMD|FX|CRYPTO|YF|PERP|CIX)$/, "");

/** The order the user gave these columns in the old table (dragged headers) goes into the list's own columns, once. */
function adoptOrder(list: string, keys: string[]): string[] {
  const all = load<Record<string, string[]>>("pbb.colorder", {});
  const sig = ["ticker", ...(flagHidden(list) ? [] : ["flag"]), ...keys].join("|");
  if (!own(all, sig)) return keys;
  const order = all[sig].filter((k) => keys.includes(k));
  delete all[sig];
  save("pbb.colorder", all);
  const out = [...order, ...keys.filter((k) => !order.includes(k))];
  saveCols(list, out);
  return out;
}

/** One body cell: blank when the source has no value, amber figures unless the column has a colour of its own. */
function cellFor(c: WCol, r: any): HTMLTableCellElement {
  const x = r[c.key];
  const shown = c.fmt ? c.fmt(x, r) : x;
  const missing = shown === null || shown === undefined || shown === "" || shown === "—";
  return el("td", {
    class: `${c.num ? "n " : ""}${missing ? "wmon-none" : c.cls ? c.cls(x, r) : c.num ? "wmon-v" : "wmon-tx"}`,
    title: missing ? c.why?.(r) ?? t("Não disponível na fonte", "Not available from the source") : c.title?.(r),
  }, missing ? "" : (shown as any));
}

// ---- a list's state, for ↶ ↷
interface ListState { list: string[]; cols: string[] | null; gp: GroupPref; cg: CustomGroups; noflag: boolean; w: Record<string, number> | null }
const perList = <T>(key: string, list: string): T | null => load<Record<string, T>>(key, {})[list] ?? null;
const savePerList = (key: string, list: string, x: unknown) => {
  const all = load<Record<string, unknown>>(key, {});
  if (x === null || x === undefined) delete all[list];
  else all[list] = x;
  save(key, all);
};
const listState = (list: string): ListState => ({ list: watchLists()[list] ?? [], cols: perList("pbb.watch.cols", list), gp: groupPref(list), cg: cgroupsOf(list),
  noflag: flagHidden(list), w: perList(WIDTH_KEY, list) });
function restoreList(list: string, s: ListState) {
  saveWatchList(list, s.list);
  saveCols(list, s.cols);
  setGroupPref(list, s.gp);
  saveCgroups(list, s.cg);
  setFlagHidden(list, s.noflag);
  savePerList(WIDTH_KEY, list, s.w);
}
const undoOf = new Map<string, Undo>();

// ---- earlier versions of a list
const versionsOf = (id: string): Version<ListState>[] => load<Record<string, Version<ListState>[]>>(VERSIONS_KEY, {})[id] ?? [];
function keepVersion(id: string) {
  const log = versionsOf(id), next = noteVersion(log, listState(id), new Date().toISOString());
  if (next !== log) savePerList(VERSIONS_KEY, id, next);
}

// ---- indicators: the next results date (ERN) and the OFAC lists, kept in memory for every W on screen
interface Ern { date: string | null; hour?: string | null; status?: string; period?: string | null; last?: string | null; why?: string; at: number }
const ernMemo = new Map<string, Ern>();
const ERN_MS = 1_800_000;
const ernAsks = (tk: string) => /^[A-Z][A-Z0-9]{3}\d{1,2}$/.test(tk) || tk.endsWith(".US");
async function loadErn(tickers: string[], signal: AbortSignal): Promise<string | null> {
  const due = tickers.filter((x) => ernAsks(x) && Date.now() - (ernMemo.get(x)?.at ?? 0) > ERN_MS);
  let fault: string | null = null;
  for (let i = 0; i < due.length && !signal.aborted; i += 20) {
    const part = due.slice(i, i + 20);
    try {
      const d = await api(`/api/ern?${qs({ tickers: part.join(","), days: 120 })}`, { signal, timeoutMs: 60_000 });
      for (const tk of part) {
        const r = (d.rows ?? []).find((x: any) => x.ticker === tk);
        ernMemo.set(tk, { date: r?.date ?? null, hour: r?.hour, status: r?.status, period: r?.period, last: d.last?.[tk]?.date ?? null, why: d.errors?.[tk] ?? d.warnings?.[tk], at: Date.now() });
      }
    } catch (e) {
      if (signal.aborted) return null;
      fault = (e as Error).message;
    }
  }
  return fault;
}
interface Sanc { entity: string; program: string; list: string; alias: string | null }
const sancMemo = new Map<string, { hit: Sanc | null; at: number }>();
let sancDate = "";
const sancAsks = (r: any) => !!r.name && !/\.(FX|CMD|IDX|CRYPTO|PERP|CIX)$|^IDX_|_[XF]\.YF$/.test(r.ticker);
async function loadSanc(rows: any[], signal: AbortSignal): Promise<string | null> {
  const due = [...new Set(rows.filter(sancAsks).map((r) => String(r.name).replace(/\|/g, " ")))].filter((n) => Date.now() - (sancMemo.get(n)?.at ?? 0) > 6 * 3_600_000);
  let fault: string | null = null;
  for (let i = 0; i < due.length && !signal.aborted; i += 40) {
    const part = due.slice(i, i + 40);
    try {
      const d = await api(`/api/w/sanctions?${qs({ names: part.join("|") })}`, { signal, timeoutMs: 60_000 });
      sancDate = (d.lists ?? []).map((x: any) => x.fetched).filter(Boolean).sort()[0] ?? "";
      for (const n of part) sancMemo.set(n, { hit: d.hits?.[n.slice(0, 120).trim()] ?? null, at: Date.now() });
    } catch (e) {
      if (signal.aborted) return null;
      fault = (e as Error).message;
    }
  }
  return fault;
}
/** Both indicators of a row, from memory. */
function setIndicators(r: any, fault = "") {
  const e = ernMemo.get(r.ticker);
  r.ern_next = e?.date ?? null;
  r._ern = e;
  r._ern_why = ernAsks(r.ticker) ? e ? [e.why ?? t("Nenhuma data nos próximos 120 dias", "No date in the next 120 days"), e.last ? t(`Último resultado ${date(e.last)}`, `Last report ${date(e.last)}`) : ""].filter(Boolean).join(" · ")
    : fault || t("Carregando o calendário de resultados…", "Loading the earnings calendar…") : t("Sem calendário de resultados para este mercado (B3 e EUA)", "No earnings calendar for this market (B3 and US)");
  const s = r.name ? sancMemo.get(String(r.name).replace(/\|/g, " ")) : undefined;
  r.sanc = !sancAsks(r) ? null : s ? (s.hit ? 1 : 0) : null;
  r._sanc = s?.hit ?? null;
  r._sanc_why = !sancAsks(r) ? t("Não se aplica a este ativo", "Does not apply to this security") : fault || t("Carregando as listas da OFAC…", "Loading the OFAC lists…");
}
/** The panel whose blank row takes the focus when the list is drawn again (adding one ticker after another). */
let addingIn: number | string | null = null;

/** Two-day graphs: each security's last sessions at 15 minutes, shared by every W on screen. WEI's module draws them and
 *  is loaded with the first one. */
type D2 = { bars: { time: number; close: number; volume: number }[]; at: number };
const d2 = new Map<string, D2>();
const D2_MS = 300_000;
const d2Sym = (id: string) => yahooOf(macroId(id) ?? id);
let d2Draw: typeof import("./markets").split2Day | null = null;
const d2Graph = (id: string) => { const x = d2.get(id); return d2Draw && x?.bars.length ? d2Draw(x.bars, 70, 18, allDay(id)) : null; };
/** The lists that already had columns of their own get the two-day graph beside the 60-day one, once. */
function adoptD2() {
  if (load("pbb.watch.d2", false)) return;
  save("pbb.watch.d2", true);
  const all = load<Record<string, string[]>>("pbb.watch.cols", {});
  for (const [k, xs] of Object.entries(all)) if (Array.isArray(xs) && xs.includes("spark") && !xs.includes("d2") && xs.length < MAX_COLS) all[k] = placeKey(xs, "d2", xs.indexOf("spark"));
  save("pbb.watch.cols", all);
}

type RibbonTab = "file" | "news" | "analytics" | "edit" | "format" | "formulas";
const FS_SET = ["last", "r1d", "fs_pe1", "fs_pe2", "fs_eps1", "fs_eps2", "fs_eps_g", "fs_dy1", "fs_rev1", "fs_ebitda1", "fs_ni1"];
const RIBBON: [RibbonTab, string, string][] = [["file", "Arquivo", "File"], ["news", "Notícias", "News"], ["analytics", "Análise", "Analytics"],
  ["edit", "Editar", "Edit"], ["format", "Formato", "Format"], ["formulas", "Fórmulas", "Formulas"]];
const ROW_FNS: [fn: string, pt: string, en: string][] = [["DESC", "Descrição", "Description"], ["CHART", "Gráfico", "Chart"], ["GD", "Painel gráfico", "Graphic dashboard"],
  ["CN", "Notícias e documentos", "News and filings"], ["FIN", "Demonstrações", "Financials"], ["DIV", "Proventos", "Dividends"]];

register({
  name: "W",
  title: ["Monitor", "Monitor"],
  aliases: ["MON"],  // "WATCH" is now the AI watchers function (aiwatch.ts, AF-5.4)
  usage: "W [@LISTA] [TICKER …]   ·   W + PETR4   ·   W - PETR4",
  help: [
    "Monitor de ativos em listas nomeadas, na planilha do terminal. Colunas: 5 barras de volume relativo (volume do pregão / média dos 20 anteriores), sino (cria um alerta), ticker com 'd' = cotação atrasada ou de fim de dia e 'xd' = data ex de dividendo/JCP, gráfico de dois dias (2 dias: o pregão anterior em branco, hoje em verde acima e vermelho abaixo do fechamento dele) e minigráfico de 60 pregões, último preço com a seta do último tick (verde ↑ / vermelho ↓ entre atualizações; antes da primeira mudança, a direção vs o fechamento anterior), %1D em célula cheia, z-score da variação do dia (borda quando ≥ 1,5) e barras de %1D, %1M, variação e %YTD na própria célula. O preço pisca quando muda entre atualizações (a cada 5, 15, 30 ou 60 s, em Configurações). Botão direito num cabeçalho: remover a coluna, inserir outra, ordenar, mover, editar ou excluir a fórmula; arraste o cabeçalho para mover e a borda dele para a largura; clique ordena (maior, menor, ordem da lista); a coluna vazia no fim abre a busca de campos. A última linha, em branco, adiciona um ativo: digite e escolha. Para remover: botão direito na linha, Delete na linha selecionada ou 'W - TICKER'. ↶ ↷ (Ctrl+Z / Ctrl+Y) desfazem e refazem mudanças da lista. As abas Arquivo, Notícias, Análise (grupos Top/Bottom 5, 10, 20, por setor ou os seus, com média opcional), Editar, Formato e Fórmulas trocam os botões; ⌃ as recolhe. Clique no título à direita para trocar de lista, criar, renomear ou excluir; nomes antigos continuam abrindo a lista ('W @NOME_ANTIGO'). Cada painel pode mostrar uma lista diferente ('W @DIVIDENDOS'). Clique numa linha (ou número da linha + Enter) para carregar o ativo no grupo. 'W + TICKER' adiciona (aceita 'AAPL US', 'BTC CRYPTO'). Sem token brapi o histórico gratuito é de ~3 meses, então %YTD pode ficar vazio. Fórmulas → Coluna personalizada: descreva uma coluna em palavras (“dívida líquida sobre EBITDA”) e a IA escreve a fórmula sobre os campos do monitor, com prévia antes de Salvar (ou escreva a fórmula à mão, sem IA); depois ela é calculada sem chamar a IA, conta nas 14 colunas, ordena e exporta como as demais, e o cabeçalho fica em itálico com uma marca no canto.",
    "Security monitor with named lists, in the terminal's worksheet. Columns: 5 relative-volume bars (session volume / mean of the previous 20), a bell (creates an alert), the ticker with 'd' = delayed or end-of-day quote and 'xd' = dividend/JCP ex-date, the two-day graph (2Day: the previous session in white, today green above and red below its close) and a 60-session sparkline, last price with the last-tick arrow (green ↑ / red ↓ between refreshes; before the first change, the direction vs the previous close), %1D as a filled cell, the z-score of the day's move (outlined at ≥ 1.5) and in-cell bars for %1D, %1M, net change and %YTD. The price flashes when it changes between refreshes (every 5, 15, 30 or 60 s, in Settings). Right-click a header: remove the column, insert another, sort, move, edit or delete its formula; drag a header to move it and its edge for the width; a click sorts (largest, smallest, the list's order); the blank column at the end opens the field search. The last, blank row adds a security: type and choose. To remove one: right-click its row, Delete on the selected row, or 'W - TICKER'. ↶ ↷ (Ctrl+Z / Ctrl+Y) undo and redo changes to the list. The File, News, Analytics (Top/Bottom 5, 10, 20, sector or your own groups, with optional averages), Edit, Format and Formulas tabs swap the buttons; ⌃ folds them. Click the title at the right to switch, create, rename or delete lists; old names keep opening the list ('W @OLD_NAME'). Each panel can show a different list ('W @DIVIDENDS'). Click a row (or row number + Enter) to load the security into the group. 'W + TICKER' adds (accepts 'AAPL US', 'BTC CRYPTO'). Without a brapi token free history is ~3 months, so %YTD can be blank. Formulas → Custom Column: describe a column in words (“net debt over EBITDA”) and AI writes the formula over the monitor's fields, with a preview before Save (or write the formula by hand, no AI); it is then computed without calling AI, counts toward the 14 columns, and sorts and exports like the others, its header in italics with a corner mark.",
  ],
  async render(v) {
    let tails = v.ctx.tails;
    let id = MAIN;
    if (tails[0]?.startsWith("@")) {
      const raw = tails[0].slice(1);
      const found = resolveListId(raw);
      const asked = cleanName(raw);
      if (!found && !asked) {
        // '@' alone or only characters a list name can't hold: refuse rather than write into the main list.
        const pt = `Nome de lista inválido: '${tails[0]}' — use letras, números, _ ou -`;
        const en = `Invalid list name: '${tails[0]}' — use letters, digits, _ or -`;
        toast(t(pt, en));
        return emptyState(v, pt, en, ["W"]);
      }
      id = found ?? asked; // an unknown name starts a new list, as before
      tails = tails.slice(1);
    }
    const all = watchLists();
    let list: string[] = all[id] ?? [];
    const history = undoOf.get(id) ?? new Undo();
    undoOf.set(id, history);
    history.track(JSON.stringify(listState(id))); // what was there before "W + TICKER" / "W - TICKER" is applied
    if (own(all, id)) keepVersion(id);
    const [op, ...rest] = tails;
    if (op === "+" && rest.length) list = [...new Set([...list, ...parseTickers(rest)])];
    else if (op === "-" && rest.length) {
      const drop = new Set(parseTickers(rest));
      list = list.filter((x) => !drop.has(x.toUpperCase()));
    } else if (tails.length && op !== "+" && op !== "-") list = parseTickers(tails);
    saveWatchList(id, list);
    all[id] = list;
    const name = listLabel(id);
    const go = (n: string, more: string[] = []) => v.retail(n === MAIN ? more : [`@${n}`, ...more]);
    // Another panel or window may rename or delete this list while it is on screen: every action resolves the
    // list again first — a rename is followed, a deleted list refuses the action and the panel goes back to
    // the main list (re-showing '@<deleted>' would quietly create an empty list of that name).
    const current = (): string | null => (id === MAIN ? MAIN : resolveListId(id));
    // The list handle drags the list as it is when the drag starts (rows added or removed since are followed).
    v.setList?.(() => {
      const cur = current();
      return cur ? listOf("W", `W ${listLabel(cur)}`, watchLists()[cur] ?? [], (x: string) => x, "equity") : null;
    });
    const gone = () => {
      toast(t(`A lista ${name} não existe mais (excluída em outro painel)`, `List ${name} no longer exists (deleted in another panel)`));
      go(MAIN);
    };
    const track = () => {
      history.track(JSON.stringify(listState(id)));
      keepVersion(id);
      paintUndo();
    };
    const onList = (fn: (cur: string) => void) => {
      const cur = current();
      if (cur === null) return gone();
      fn(cur);
      if (cur === id) track();
    };
    // Follow a rename made in another panel (custom event) or window (storage event) right away.
    const me = {};
    const onLists = (e: Event) => {
      if (e instanceof CustomEvent && e.detail === me) return;
      if (e instanceof StorageEvent && ![NAME_KEY, RENAMED_KEY, "pbb.lists"].includes(e.key ?? "")) return;
      const cur = current();
      if (cur !== null && (cur !== id || listLabel(cur) !== name)) go(cur);
    };
    window.addEventListener(LISTS_EVENT, onLists);
    window.addEventListener("storage", onLists);
    v.onDispose(() => { window.removeEventListener(LISTS_EVENT, onLists); window.removeEventListener("storage", onLists); });

    const addTickers = (raw: string) => onList((cur) => { addingIn = v.panelId; go(cur, ["+", ...raw.trim().toUpperCase().split(/[\s,]+/).filter(Boolean)]); });
    const remove = (ticker: string) => onList((cur) => go(cur, ["-", ticker]));
    let selected: string | null = null;
    const step = (dir: "undo" | "redo") => {
      const cur = current();
      if (cur === null) return gone();
      const s = cur === id ? history[dir]() : null;
      if (!s) return;
      restoreList(cur, JSON.parse(s) as ListState);
      go(cur);
    };
    // Delete / Backspace on the selected row removes it, Ctrl+Z / Ctrl+Y undo and redo (dropped with this render).
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest("input, textarea, select")) return;
      const k = e.key.toLowerCase();
      if ((e.key === "Delete" || e.key === "Backspace") && selected) {
        e.preventDefault();
        remove(selected);
      } else if (e.ctrlKey && !e.altKey && (k === "z" || k === "y")) {
        e.preventDefault();
        step(k === "y" || e.shiftKey ? "redo" : "undo");
      }
    };
    v.body.addEventListener("keydown", onKey);
    v.onDispose(() => v.body.removeEventListener("keydown", onKey));

    // ---- the list: its name at the right of the bar; its menu switches, creates, renames and deletes
    const listIds = Object.keys(all);
    const listNo = numbered(listIds.includes(id) ? listIds : [...listIds, id])[id].no; // the number it has in WLIB
    noteSheet(id, { opened: new Date().toISOString() });
    const dropList = () => onList((cur) => {
      if (cur === MAIN) return gone(); // its name now belongs to the main list: never delete that one from here
      if (!confirm(t(`Excluir a lista ${cur}?`, `Delete list ${cur}?`))) return;
      if (!deleteList(cur)) return gone();
      go(MAIN);
    });
    const nameItems = (): MenuItem[] => [
      { label: t("Nova lista…", "New Worksheet…"), run: () => editName("new") },
      { label: t("Renomear…", "Rename…"), run: () => editName("rename") },
      ...(id !== MAIN ? [{ label: t("Excluir a lista", "Delete Worksheet"), run: dropList }] : []),
    ];
    const listItems = (): MenuItem[] => [
      ...Object.entries(watchLists()).map(([n, xs]) => ({ label: `${listLabel(n)} (${xs.length})`, checked: n === id, run: () => { if (n !== id) go(n); } })),
      ...nameItems().map((x, i) => (i ? x : { ...x, sep: true })),
      { label: t("Biblioteca (WLIB)", "Worksheet Library (WLIB)"), sep: true, run: () => v.run("WLIB") },
    ];
    const title = el("button", { type: "button", class: "wmon-title", "aria-haspopup": "menu", title: t("Trocar de lista, criar, renomear ou excluir", "Switch, create, rename or delete lists"),
      onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, listItems(), { plain: true, alignRight: true, cls: "fa-menu" }) }, `W ${listNo}: ${name}`);
    /** Inline name field in place of the title: Enter saves, Esc cancels. */
    let openField: HTMLInputElement | null = null;
    const editName = (mode: "rename" | "new") => {
      if (openField?.isConnected) openField.replaceWith(title);
      const initial = mode === "rename" ? name : "";
      const field = el("input", {
        class: "wmon-name-in", value: initial, maxlength: "20", spellcheck: "false",
        placeholder: mode === "new" ? t("<nome da nova lista>", "<new list name>") : "",
        title: t("Enter salva · Esc cancela (letras, números, _ e -)", "Enter saves · Esc cancels (letters, digits, _ and -)"),
      }) as HTMLInputElement;
      const cancel = () => { if (field.isConnected) field.replaceWith(title); };
      field.addEventListener("keydown", (e) => {
        e.stopPropagation();
        if (e.key === "Escape") { e.preventDefault(); cancel(); return; }
        if (e.key !== "Enter") return;
        e.preventDefault();
        const n = cleanName(field.value);
        const cur = mode === "rename" ? current() : null;
        if (mode === "rename" && cur === null) return gone();
        const err = nameError(n, cur);
        if (err) { field.classList.add("wmon-bad"); toast(err); return; }
        if (mode === "rename" && cur !== null) {
          const was = listLabel(cur);
          if (!renameList(cur, n)) return gone();
          toast(t(`Lista renomeada: ${was} → ${n}`, `List renamed: ${was} → ${n}`));
          go(cur === MAIN ? MAIN : n);
          window.dispatchEvent(new CustomEvent(LISTS_EVENT, { detail: me }));
        } else {
          createList(n);
          go(n);
        }
      });
      field.addEventListener("input", () => field.classList.remove("wmon-bad"));
      // Leaving the field untouched cancels; a typed name stays until Enter or Esc.
      field.addEventListener("blur", () => setTimeout(() => { if (upperName(field.value) === initial || cleanName(field.value) === initial) cancel(); }, 150));
      openField = field;
      title.replaceWith(field);
      field.focus();
      field.select();
    };

    // ---- columns
    const every = load<number>("pbb.watch.every", 60);
    adoptD2();
    let keys = adoptOrder(id, colsFor(id));
    let fxPruned = false;
    const gp = groupPref(id);
    const openCols = (anchor: HTMLElement, focusFormula = false) => onList((cur) => {
      void pickColumns(anchor, cur, (now) => (now === null ? gone() : go(now)), listLabel(cur)).then(() => {
        if (focusFormula) (document.querySelector(".colpick .fx-make input") as HTMLInputElement | null)?.focus();
      });
    });
    /** The list's columns from now on: drawn at once, the new ones filled by the refresh that follows. */
    const setKeys = (next: string[], refresh = true) => onList((cur) => {
      saveCols(cur, next);
      keys = next;
      drawGrid();
      if (refresh) void paint(false);
    });
    const dropCol = (key: string, label: string) => {
      setKeys(shownKeys().filter((k) => k !== key), false);
      toast(t(`Coluna ${label} removida · ↶ desfaz`, `Column ${label} removed · ↶ undoes`));
    };
    const addCol = (key: string, at?: number) => {
      const now = shownKeys();
      if (now.length >= MAX_COLS) return toast(t(`A lista já tem ${MAX_COLS} colunas: remova uma (botão direito no cabeçalho).`, `The list already has ${MAX_COLS} columns: remove one (right-click its header).`));
      setKeys(placeKey(now, key, at ?? now.length));
    };
    const fieldSearch = (anchor: HTMLElement, at?: number) => void openFieldSearch(anchor, { keys: shownKeys, add: (k) => addCol(k, at),
      drop: (k) => dropCol(k, colBy(k)?.label ?? k), browse: (fx) => openCols(title, fx) });
    const groupBy = (p: Partial<GroupPref>) => onList((cur) => {
      if (p.on && p.by === "custom" && !cgroupsOf(cur).groups.length && !newGroup(cur)) return; // "My Groups" with none: name the first
      setGroupPref(cur, { ...groupPref(cur), ...p });
      go(cur);
    });
    /** The list is drawn in groups ("My Groups" without any group left is the plain list). */
    const grouped = () => gp.on && !(gp.by === "custom" && !cgroupsOf(id).groups.length);
    const addGroup = () => onList((cur) => { setGroupPref(cur, { ...groupPref(cur), on: true, by: "custom" }); if (newGroup(cur)) go(cur); });
    const ask = (ptText: string, enText: string) => confirm(t(ptText, enText));

    const isFav = () => load<string[]>(WLIB_FAV_KEY, []).includes(id);
    const doRefresh = () => { void paint(false); toast(t("Monitor atualizado", "Watch List refreshed")); };
    const copyLink = () => {
      const cmd = id === MAIN ? "W" : `W @${name}`;
      navigator.clipboard?.writeText(cmd).catch(() => {});
      toast(t(`Link copiado: ${cmd}`, `Link copied: ${cmd}`));
    };
    /** Share = a file anybody can import (WLIB → Import); Send = text to paste in a message; Copy Link = this list's command. */
    const copyText = (text: string, done: string) => {
      const said = () => toast(done);
      navigator.clipboard?.writeText(text).then(said, () => toast(t("A área de transferência recusou a cópia.", "The clipboard refused the copy.")));
    };
    const shareFile = () => onList((cur) => {
      const x = sheetOf(cur);
      if (!x?.tickers.length) return toast(t("A lista está vazia.", "The list is empty."));
      saveFile(`W_${x.name}.json`, shareText([x], new Date().toISOString()));
      noteSheet(cur, { shared: new Date().toISOString() });
      toast(t(`Planilha ${x.name} salva em W_${x.name}.json: quem receber a abre em WLIB → Importar.`, `Worksheet ${x.name} saved as W_${x.name}.json: whoever gets it opens it in WLIB → Import.`));
    });
    const sendItems = (): MenuItem[] => {
      const x = sheetOf(current() ?? id);
      if (!x?.tickers.length) return [{ label: t("A lista está vazia", "The list is empty"), disabled: true, run: () => undefined }];
      const sent = () => noteSheet(current() ?? id, { shared: new Date().toISOString() });
      return [
        { label: t("Copiar como texto (mensagem)", "Copy as Text (message)"), run: () => { copyText(plainText(x), t(`Texto da planilha ${x.name} copiado`, `Worksheet ${x.name} copied as text`)); sent(); } },
        { label: t("Copiar para importar (JSON)", "Copy to Import (JSON)"), run: () => { copyText(shareText([x], new Date().toISOString()), t(`Planilha ${x.name} copiada: cole em WLIB → Importar`, `Worksheet ${x.name} copied: paste it in WLIB → Import`)); sent(); } },
        { label: t("Salvar arquivo (.json)", "Save File (.json)"), run: shareFile },
      ];
    };
    /** The states this list had before, newest first; choosing one brings it back (↶ undoes). */
    const versionItems = (): MenuItem[] => {
      const log = versionsOf(id);
      if (log.length < 2) return [{ label: t("Nenhuma versão anterior guardada", "No earlier version kept yet"), disabled: true, run: () => undefined }];
      const at = new Intl.DateTimeFormat(t("pt-BR", "en-US"), { timeZone: settings.tz, day: "2-digit", month: "2-digit", year: "2-digit", hour: "2-digit", minute: "2-digit" });
      return log.map((x, i) => ({ x, d: versionDiff(log[i - 1]?.s ?? null, x.s), i })).reverse().map(({ x, d, i }, k) => {
        const few = (xs: string[], sign: string) => xs.slice(0, 3).map((y) => `${sign}${symOf(y)}`).join(" ") + (xs.length > 3 ? ` … (${xs.length})` : "");
        const what = i === 0 ? "" : [few(d.added, "+"), few(d.removed, "−"), d.cols ? t("colunas", "columns") : ""].filter(Boolean).join(" ") || t("grupos e formato", "groups and format");
        return { label: `${at.format(new Date(x.at))}  ${x.s.list.length} ${t("ativos", "securities")}${what ? `  ${what}` : ""}`, checked: k === 0, head: k === 0 ? t("VERSÕES GUARDADAS", "SAVED VERSIONS") : undefined,
          run: () => onList((cur) => {
            if (k === 0) return toast(t("Esta é a versão em uso.", "This is the version in use."));
            restoreList(cur, x.s);
            go(cur);
            toast(t("Versão restaurada · ↶ desfaz", "Version restored · ↶ undoes"));
          }) };
      });
    };
    const exportItems = (): MenuItem[] => [
      { label: "Excel / CSV (.csv)", run: () => v.exportCsv?.() },
      { label: t("Copiar o comando da lista", "Copy Worksheet Link"), run: copyLink },
      { label: t("Arquivo para importar (.json)", "File to Import (.json)"), run: shareFile },
    ];
    const everyItems = (): MenuItem[] => EVERY.map((sec, i) => ({ label: t(`A cada ${sec} s`, `Every ${sec} s`), checked: sec === every, head: i ? undefined : t("ATUALIZAR", "REFRESH"),
      run: () => { save("pbb.watch.every", sec); onList((cur) => go(cur)); } }));
    const flagItem = (): MenuItem => ({ label: t("Marcas d / xd", "d / xd Marks"), checked: !flagHidden(id), run: () => onList((cur) => { setFlagHidden(cur, !flagHidden(cur)); drawGrid(); }) });
    const groupItems = (): MenuItem[] => [
      { label: t("Sem grupos", "No Groups"), checked: !grouped(), run: () => groupBy({ on: false }) },
      ...GROUP_NS.map((k) => ({ label: `Top / Bottom ${k}`, checked: gp.on && (gp.by ?? "rank") === "rank" && gp.n === k, run: () => groupBy({ on: true, n: k, by: "rank" }) })),
      { label: t("Por setor", "By Sector"), checked: gp.on && gp.by === "sector", run: () => groupBy({ on: true, by: "sector" }) },
      { label: t("Meus grupos", "My Groups"), checked: gp.on && gp.by === "custom", run: () => groupBy({ on: true, by: "custom" }) },
    ];
    /** What feeds the rows on screen: the terminal's "Exchange Permissions". */
    const permissionItems = (): MenuItem[] => {
      const by = new Map<string, { n: number; delayed: boolean }>();
      for (const r of last?.rows ?? []) {
        if (!r.source) continue;
        const x = by.get(r.source) ?? { n: 0, delayed: !!r.delayed };
        by.set(r.source, { n: x.n + 1, delayed: x.delayed || !!r.delayed });
      }
      return [...[...by].map(([src, x]) => ({ label: `${src} — ${x.delayed ? t("atrasada", "delayed") : t("ao vivo", "live")} (${x.n})`, disabled: true, run: () => undefined })),
        { label: t("Fontes de dados (SOURCES)", "Data Sources (SOURCES)"), sep: by.size > 0, run: () => v.run("SOURCES") }];
    };

    // ---- the crimson bar
    const bar = redBar({
      acts: [
        menuAct(null, t("Opções", "Options"), () => [
          { label: t("Biblioteca de planilhas (WLIB)", "Worksheet Library (WLIB)"), run: () => v.run("WLIB") },
          { label: t("Modelos de planilhas (WSL)", "Sample Library (WSL)"), run: () => v.run("WSL") },
          { label: t("Colunas e fórmulas…", "Columns & Formulas…"), sep: true, run: () => setTimeout(() => openCols(title)) },
          ...groupItems().map((x, i) => (i ? x : { ...x, sep: true })),
          ...(id === MAIN ? [{ label: t("Restaurar a lista padrão", "Reset Default List"), sep: true, run: () => { if (ask("Restaurar a lista padrão do monitor?", "Reset the monitor to the default list?")) go(MAIN, DEFAULT_WATCH); } }] : []),
        ]),
        menuAct(null, t("Exportar", "Export"), exportItems),
        menuAct(null, t("Configurações", "Settings"), () => [...everyItems(), { ...flagItem(), sep: true }, { label: t("Médias dos grupos", "Group Averages"), checked: !!gp.avg, run: () => groupBy({ avg: !gp.avg }) }], false),
      ],
      right: [title],
    });

    // ---- the ribbon: File | News | Analytics | Edit | Format | Formulas, each with its two rows of buttons
    const rib = { tab: "file" as RibbonTab, closed: false, ...load<{ tab?: RibbonTab; closed?: boolean }>("pbb.watch.ribbon", {}) };
    const caret = () => el("i", { class: "wmon-caret", "aria-hidden": "true" });
    const btn = (label: string, run: (a: HTMLElement) => void, o: { on?: boolean; off?: boolean; arrow?: boolean; tip?: string } = {}) =>
      el("button", { type: "button", class: `wmon-gbtn${o.on ? " on" : ""}`, disabled: o.off, title: o.tip, "aria-pressed": o.on === undefined ? undefined : String(o.on),
        onclick: (e: Event) => run(e.currentTarget as HTMLElement) }, el("span", {}, label), o.arrow ? caret() : null);
    const drop = (label: string, items: () => MenuItem[], off = false) => btn(label, (a) => openMenu(a, items(), { plain: true }), { arrow: true, off });
    const block = (...rows: HTMLElement[][]) => el("div", { class: "wmon-block" }, ...rows.map((r) => el("div", { class: "wmon-brow" }, ...r)));
    const removeItems = (): MenuItem[] => shownKeys().map((k) => ({ label: colBy(k)?.label ?? k, run: () => dropCol(k, colBy(k)?.label ?? k) }));
    /** Whole sets of columns, in place of the list's (↶ brings them back). */
    const setItems = (): MenuItem[] => [
      ...COLUMN_SETS.map(([, ptName, enName, ks]) => ({ label: t(ptName, enName), checked: ks.join() === keys.join(), run: () => setKeys([...ks]) })),
      { label: "FactSet", checked: FS_SET.join() === keys.join(), run: () => setKeys([...FS_SET]) },
    ];
    const strip = el("div", { class: "wmon-strip" });
    const strips: Record<RibbonTab, () => HTMLElement[]> = {
      file: () => [
        block([btn(t("Ver biblioteca", "View Library"), () => v.run("WLIB"))],
          [drop(t("Criar", "Create"), () => [{ label: t("Nova lista…", "New Worksheet…"), run: () => editName("new") }, { label: t("Novo grupo…", "New Group…"), run: addGroup },
            { label: t("Coluna personalizada…", "Custom Column…"), run: () => setTimeout(() => openCols(title, true)) }])]),
        block([btn(t("Enviar", "Send"), (a) => openMenu(a, sendItems(), { plain: true })), btn(t("Compartilhar", "Share"), shareFile, { tip: t("Salva a planilha num arquivo que se importa na WLIB", "Saves the worksheet to a file that WLIB imports") })], [btn(t("Copiar link", "Copy Link"), copyLink)]),
        block([btn(t("Atualizar", "Refresh"), doRefresh)], [drop(t("Renomear", "Rename"), () => nameItems().slice(1))]),
        block([drop(t("Exportar", "Export"), exportItems)], [btn(`${isFav() ? "★" : "☆"} ${t("Favorita", "Favorite")}`, () => {
          const s = new Set(load<string[]>(WLIB_FAV_KEY, []));
          if (!s.delete(id)) s.add(id);
          save(WLIB_FAV_KEY, [...s]);
          paintStrip();
        })]),
        block([btn(t("Permissões das bolsas", "Exchange Permissions"), (a) => openMenu(a, permissionItems(), { plain: true }))], [btn(t("Versões anteriores", "View Older Versions"), (a) => openMenu(a, versionItems(), { plain: true }))]),
        block([btn(t("Abrir no Launchpad", "Open in Launchpad"), () => v.run(`LP W${id === MAIN ? "" : ` @${id}`}`))], []),
      ],
      news: () => [
        block([btn("Worksheet Feed", () => { feedOpen = !feedOpen; void paintFeed(); paintStrip(); }, { on: feedOpen })],
          [btn(t("Notícias do ativo", "Company News"), () => (selected ? v.run(`${selected} CN`) : toast(t("Selecione uma linha", "Select a row"))))]),
        block([btn(t("Principais notícias", "Top News"), () => v.run("TOP"))], [btn(t("Busca de notícias", "News Search"), () => v.run("NSE"))]),
      ],
      analytics: () => [
        block([btn(t("Sem grupos", "No Groups"), () => groupBy({ on: false }), { on: !grouped() })],
          [btn(t("Meus grupos", "My Groups"), () => groupBy({ on: true, by: "custom" }), { on: grouped() && gp.by === "custom" })]),
        block(GROUP_NS.map((k) => btn(`Top ${k}`, () => groupBy({ on: true, n: k, by: "rank" }), { on: gp.on && (gp.by ?? "rank") === "rank" && gp.n === k, tip: `Top / Bottom ${k} (%1D)` })),
          [btn(t("Por setor", "By Sector"), () => groupBy({ on: true, by: "sector" }), { on: gp.on && gp.by === "sector" })]),
        block([btn(t("+ Novo grupo…", "+ New Group…"), addGroup)], [btn(t("Médias", "Averages"), () => groupBy({ avg: !gp.avg }), { on: !!gp.avg, off: !grouped() })]),
        block([btn(t("Correlação", "Correlation"), () => (list.length < 2 ? toast(t("A correlação pede ao menos dois ativos.", "Correlation needs at least two securities.")) : v.run(`CORR ${list.slice(0, 20).join(" ")} MATRIX`)), { tip: list.length > 20 ? t("Os 20 primeiros ativos da lista", "The first 20 securities of the list") : undefined })], [btn(t("Resultados", "Earnings"), () => v.run(`ERN @${name}`))]),
      ],
      edit: () => [
        block([btn(t("Adicionar ticker", "Add Ticker"), () => addBox()?.focus())],
          [btn(t("Remover o selecionado", "Remove Selected"), () => (selected ? remove(selected) : toast(t("Selecione uma linha", "Select a row"))))]),
        block([btn(t("Desfazer", "Undo"), () => step("undo"), { off: !history.canUndo }), btn(t("Refazer", "Redo"), () => step("redo"), { off: !history.canRedo })],
          [btn(t("Renomear…", "Rename…"), () => editName("rename"))]),
        block([btn(t("Nova lista…", "New Worksheet…"), () => editName("new"))], [btn(t("Excluir a lista", "Delete Worksheet"), dropList, { off: id === MAIN })]),
      ],
      format: () => [
        block([btn(t("Colunas…", "Columns…"), (a) => openCols(a))], [btn(t("Inserir coluna", "Insert Column"), () => { const th = scroll.querySelector<HTMLElement>("th.wmon-fill"); if (th) fieldSearch(th); })]),
        block([drop(t("Remover coluna", "Remove Column"), removeItems)], [btn(t("Colunas padrão", "Default Columns"), () => onList((cur) => { saveCols(cur, null); savePerList(WIDTH_KEY, cur, null); go(cur); }))]),
        block([drop(t("Conjuntos de colunas", "Column Sets"), setItems)], [drop(t("Agrupar", "Group"), groupItems)]),
        block([btn(t("Larguras automáticas", "Automatic Widths"), () => onList((cur) => { savePerList(WIDTH_KEY, cur, null); drawGrid(); }))],
          [btn(t("Marcas d / xd", "d / xd Marks"), () => { flagItem().run(); paintStrip(); }, { on: !flagHidden(id) })]),
      ],
      formulas: () => [
        block([btn(t("Coluna personalizada…", "Custom Column…"), (a) => openCols(a, true))],
          [drop(t("Editar fórmula", "Edit Formula"), () => fxShown().map((c) => ({ label: c.label, run: () => setTimeout(() => editFormula(c.key)) })), !fxShown().length)]),
        block([btn(t("Todas as fórmulas…", "All Formulas…"), (a) => openCols(a, true))],
          [drop(t("Remover coluna", "Remove Column"), () => fxShown().map((c) => ({ label: c.label, run: () => dropCol(c.key, c.label) })), !fxShown().length)]),
      ],
    };
    const keepRib = () => save("pbb.watch.ribbon", { tab: rib.tab, closed: rib.closed });
    const tabs = RIBBON.map(([k, ptName, enName]) => el("button", { type: "button", class: "wmon-ribbtn", "data-tab": k,
      onclick: () => { rib.closed = rib.tab === k && !rib.closed; rib.tab = k; keepRib(); paintStrip(); } }, t(ptName, enName)));
    const arrow = (d: string) => svgEl(13, 11, ["path", { d, fill: "none", stroke: "currentColor", "stroke-width": 1.8, "stroke-linejoin": "round" }]);
    const foldBtn = el("button", { type: "button", class: "wmon-ribbtn wmon-ribic wmon-fold", onclick: () => { rib.closed = !rib.closed; keepRib(); paintStrip(); } },
      arrow("M2.5 5.2 6.5 1.6l4 3.6M2.5 9.6l4-3.6 4 3.6"));
    const undoBtn = el("button", { type: "button", class: "wmon-ribbtn wmon-ribic", title: t("Desfazer (Ctrl+Z)", "Undo (Ctrl+Z)"), onclick: () => step("undo") }, arrow("M5 1.2 1.8 4.2 5 7.2M2 4.2h5.4c2.6 0 4 1.6 4 4.6"));
    const redoBtn = el("button", { type: "button", class: "wmon-ribbtn wmon-ribic", title: t("Refazer (Ctrl+Y)", "Redo (Ctrl+Y)"), onclick: () => step("redo") }, arrow("M8 1.2l3.2 3L8 7.2M11 4.2H5.6C3 4.2 1.6 5.8 1.6 8.8"));
    function paintUndo() {
      undoBtn.toggleAttribute("disabled", !history.canUndo);
      redoBtn.toggleAttribute("disabled", !history.canRedo);
    }
    function paintStrip() {
      for (const b of tabs) {
        const on = b.dataset.tab === rib.tab;
        b.classList.toggle("on", on && !rib.closed);
        b.setAttribute("aria-pressed", String(on && !rib.closed));
      }
      foldBtn.classList.toggle("shut", rib.closed);
      foldBtn.title = rib.closed ? t("Mostrar os botões", "Show the buttons") : t("Recolher os botões", "Fold the buttons");
      strip.hidden = rib.closed;
      if (!rib.closed) strip.replaceChildren(...(strips[rib.tab] ?? strips.file)());
    }
    v.tool.replaceChildren(head(bar, el("div", { class: "wmon-ribbon", role: "toolbar" }, ...tabs, foldBtn, undoBtn, redoBtn), strip));
    v.subtitle(`${name} (${list.length})`);

    // Collapsible bottom Worksheet Feed news strip
    let feedOpen = false;
    const feedBody = el("div", { class: "wmon-wfeed-body", hidden: true });
    const feedTog = el("span", { class: "wmon-wfeed-tog", "aria-hidden": "true" }, arrow("M2.5 5.2 6.5 1.6l4 3.6M2.5 9.6l4-3.6 4 3.6"));
    let feedLoaded = false;
    const paintFeed = async () => {
      feedBody.hidden = !feedOpen;
      feedTog.classList.toggle("shut", !feedOpen);
      if (!feedOpen || feedLoaded) return;
      feedBody.replaceChildren(el("div", { class: "wmon-wfeed-msg" }, t("Carregando Worksheet Feed…", "Loading Worksheet Feed…")));
      try {
        const d = await api("/api/news?limit=30", { signal: v.signal });
        const allNews: any[] = d?.groups ?? [];
        const symSet = new Set(list.map((x) => symOf(x).toUpperCase()));
        const matched = allNews.filter((g) => (g.tickers ?? []).some((tk: string) => symSet.has(tk.toUpperCase())));
        const show = (matched.length ? matched : allNews).slice(0, 8);
        feedLoaded = true;
        const other = !matched.length && show.length ? el("div", { class: "wmon-wfeed-msg" }, t("Nenhuma notícia recente dos ativos da lista; as últimas do mercado:", "No recent story on this list's securities; the market's latest:")) : null;
        feedBody.replaceChildren(...(other ? [other] : []), ...(show.length ? show.map((g) => el("div", {
          class: "wmon-wfeed-row",
          onclick: () => openStory(v, show, show.indexOf(g), newsPrefs()),
        },
          el("span", { class: "wmon-wf-tm" }, newsTime(g.published_at ?? g.latest)),
          el("span", { class: "wmon-wf-hl", title: g.title }, g.title),
          el("span", { class: "wmon-wf-src" }, g.publisher ?? "")))
          : [el("div", { class: "wmon-wfeed-msg" }, t("Sem notícias recentes para os ativos da lista.", "No recent news for this worksheet."))]));
      } catch (e) {
        if (v.signal.aborted) return;
        feedBody.replaceChildren(el("div", { class: "wmon-wfeed-msg" }, `${t("Feed indisponível", "Worksheet Feed unavailable")}: ${(e as Error).message} `,
          el("button", { type: "button", class: "wmon-gbtn", onclick: () => void paintFeed() }, t("Tentar de novo", "Retry"))));
      }
    };
    const feed = el("div", { class: "wmon-wfeed" },
      el("div", { class: "wmon-wfeed-hd", onclick: () => { feedOpen = !feedOpen; void paintFeed(); if (rib.tab === "news") paintStrip(); } }, el("span", {}, "Worksheet Feed"), el("span", { class: "wmon-sp" }), feedTog),
      feedBody);
    const scroll = el("div", { class: "wmon-scroll" });
    const shell = el("div", { class: "wmon-shell" }, scroll, feed);

    v.tabMenu?.(() => [
      { label: t("Novo grupo…", "New group…"), head: t("MEUS GRUPOS", "MY GROUPS"), run: addGroup },
      { label: t("Adicionar ticker…", "Add ticker…"), run: () => setTimeout(() => addBox()?.focus()) },
      { label: t("Colunas…", "Columns…"), run: () => setTimeout(() => openCols(title)) },
      ...nameItems().map((x, i) => (i ? x : { ...x, sep: true })),
      { label: t("Biblioteca (WLIB)", "View Library (WLIB)"), run: () => v.run("WLIB") },
    ]);

    // Flash-on-update: each price is compared with this panel's previous refresh.
    const prev = new Map<string, number>();
    const flash = (r: any) => {
      const p = prev.get(r.ticker);
      return p == null || r.last == null || p === r.last ? "" : r.last > p ? " flash-up" : " flash-down";
    };
    let last: { rows: any[]; bench: any; defs: FieldDef[]; fx: Map<string, Col<any>> } | null = null;
    let sort = perList<WSort>(SORT_KEY, id);
    const auto: Record<string, number> = {}; // widths that values asked for, this render
    const collapsed = collapsedOf(id);

    /** The columns of the list that exist now (a deleted formula or field is left out), in order. */
    function gridCols(): WCol[] {
      const rows = last?.rows ?? [], defs = last?.defs ?? [];
      const scale = (key: string, floor: number) => barScale(rows.map((r) => r[key]), floor);
      const sDay = scale("r1d", 0.005), s1m = scale("r1m", 0.02), sNet = scale("chg", 0.05), sYtd = scale("rytd", 0.05);
      const heat = (x: number) => (x ? `wmon-h ${x > 0 ? "up" : "dn"}${Math.abs(x) >= 0.03 ? " hi" : ""}` : "wmon-v");
      const builtin = new Map<string, WCol>(([
        { key: "d2", label: t("2 dias", "2Day"), num: true, fmt: (_, r) => el("span", { class: "wmon-d2", "data-tk": r.ticker }, d2Graph(r.ticker)), raw: (r) => r.r1d, cls: () => "wmon-sp60 wmon-d2c",
          headTitle: t("Pregão anterior em branco; hoje em verde acima e vermelho abaixo do fechamento anterior (15 min, Yahoo)", "Previous session in white; today green above and red below the previous close (15 min, Yahoo)") },
        { key: "spark", label: t("60 dias", "60Day"), num: true, fmt: (s) => (s?.length ? sparkline(s, 70, 16) : ""), raw: (r) => (r.spark?.length ? r.spark[r.spark.length - 1] / r.spark[0] - 1 : null),
          cls: () => "wmon-sp60", headTitle: t("Fechamentos dos últimos 60 pregões", "Closes of the last 60 sessions") },
        { key: "last", label: t("Último preço", "Last Price"), num: true, fmt: (x, r) => (x == null ? "" : el("span", { class: "wmon-px" }, tickArrow(r), num(x), r.delay_kind === "eod" ? el("i", { class: "wmon-c" }, "c") : null)),
          cls: (_, r) => `${xdInChange(r) ? "wmon-v" : pxClass(r.chg)}${flash(r)}` },
        { key: "r1d", label: "%1D", num: true, fmt: (x) => signedPct(x), cls: heat, headTitle: t("Variação percentual do dia (célula cheia)", "1-day percentage change (filled cell)") },
        { key: "zscore", label: "%1D (z-score)", num: true, fmt: (x) => (x == null ? "" : dropZero(`${x > 0 ? "+" : ""}${num(x, 2)}`)),
          cls: (x) => `wmon-v${x >= 1.5 ? " wmon-zup" : x <= -1.5 ? " wmon-zdn" : ""}`,
          headTitle: t("Desvio-padrão da variação do dia vs últimos 60 pregões (borda quando |z| ≥ 1,5)", "1-day move z-score vs trailing 60 sessions (outlined when |z| ≥ 1.5)") },
        { key: "r1d_bar", label: "%1D", num: true, fmt: (x) => barCell(x, sDay, dropZero(signedPct(x))), cls: () => "wmon-bar", headTitle: t("Variação do dia em barra", "Day's change as a bar") },
        { key: "r1m", label: "%1M", num: true, fmt: (x) => barCell(x, s1m, signedPct(x)), cls: () => "wmon-bar" },
        { key: "chg", label: "Net", num: true, fmt: (x) => barCell(x, sNet, signedNum(x)), cls: (_, r) => `wmon-bar${flash(r)}`,
          title: (r) => (xdInChange(r) ? t("Dia de data ex: a variação inclui a queda do provento", "Ex-date: the change includes the payout drop") : undefined), headTitle: t("Variação do dia em preço", "Day's net change") },
        { key: "rytd", label: "%YTD", num: true, fmt: (x) => barCell(x, sYtd, signedPct(x)), cls: () => "wmon-bar" },
        { key: "chg_tx", label: t("Var líq", "Net Chg"), num: true, fmt: (_, r) => signedNum(r.chg), raw: (r) => r.chg, cls: (_, r) => `${pxClass(r.chg)}${flash(r)}`, headTitle: t("Variação do dia em preço", "Day's net change") },
        { key: "pchg", label: t("%Var", "%Chg"), num: true, raw: (r) => r.r1d, headTitle: t("Variação do dia, com a barra em escala da lista", "Day's change, its bar on the list's scale"),
          fmt: (_, r) => (r.r1d == null ? "" : el("span", { class: "wmon-pc" }, el("i", { class: r.r1d >= 0 ? "up" : "dn", style: { width: `${(barShare(r.r1d, sDay).pct * 0.4).toFixed(1)}%` } }), signedPct(r.r1d))),
          cls: (_, r) => `wmon-pcc ${pxClass(r.r1d)}` },
        { key: "time", label: t("Hora", "Time"), num: true, fmt: (_, r) => quoteTime(r.time, r.date, settings.tz, settings.lang === "en"), raw: (r) => r.time ?? r.date, title: (r) => (r.time ? dateTime(r.time) : date(r.date)),
          headTitle: t("Hora da cotação; a data do pregão quando não é de hoje ou a fonte não informa a hora", "Time of the quote; the session's date when it is not today's or the source gives no time") },
        ...([["open", "Abertura", "Open"], ["high", "Máxima", "High"], ["low", "Mínima", "Low"], ["prev", "Fech. ant.", "Prev Close"], ["high52", "Máx. 52s", "52Wk High"], ["low52", "Mín. 52s", "52Wk Low"]] as const)
          .map(([key, ptName, enName]): WCol => ({ key, label: t(ptName, enName), num: true, fmt: (x) => (x == null ? "" : num(x)) })),
        { key: "rvol", label: t("Vol rel", "Rel Vol"), num: true, fmt: (x) => (x == null ? "" : dropZero(num(x, 2))), headTitle: t("Volume do pregão / média de 20 pregões", "Session volume / 20-session average") },
        { key: "avg_volume20", label: t("Vol médio 20", "20D Avg Vol"), num: true, fmt: (x) => (x == null ? "" : big(x)) },
        { key: "volume", label: "Volume", num: true, fmt: (x) => (x == null ? "" : num(x, 0)) },
        { key: "ern_next", label: t("Resultado", "Earnings"), num: true, raw: (r) => r.ern_next, why: (r) => r._ern_why,
          fmt: (x) => (x ? el("span", { class: "wmon-ind" }, el("i", { class: "wmon-fpop-ind wht", "aria-hidden": "true" }, "E"), quoteTime(null, x, settings.tz, settings.lang === "en")) : ""),
          cls: (_, r) => (r._ern?.status === "estimado" ? "wmon-v wmon-est" : "wmon-v"),
          title: (r) => [date(r.ern_next), r._ern?.period, r._ern?.hour, r._ern?.status === "estimado" ? t("data estimada", "estimated date") : r._ern?.status].filter(Boolean).join(" · "),
          headTitle: t("Próximo resultado (ERN: calendário da CVM, Finnhub ou 8-K + 52 semanas). Itálico = estimado", "Next results date (ERN: CVM calendar, Finnhub or 8-K + 52 weeks). Italics = estimated") },
        { key: "sanc", label: t("Sanções", "Sanctions"), num: false, raw: (r) => r.sanc, why: (r) => r._sanc_why,
          fmt: (x, r) => (x == null ? "" : x ? el("span", { class: "wmon-ind" }, el("i", { class: "wmon-fpop-ind red", "aria-hidden": "true" }, "●"), r._sanc.program) : t("nenhuma", "none")),
          cls: (x) => (x ? "wmon-down" : "wmon-tx wmon-mut"),
          title: (r) => `${r.sanc ? `${r._sanc.entity}${r._sanc.alias ? ` (${r._sanc.alias})` : ""} — ${r._sanc.list}: ${r._sanc.program}` : t("Nenhuma coincidência de nome nas listas da OFAC", "No name match on the OFAC lists")}\n`
            + t(`Coincidência de nome (SDN e consolidada, listas de ${date(sancDate)}); confirme em sanctionssearch.ofac.treas.gov`, `Name match (SDN and consolidated, lists of ${date(sancDate)}); confirm at sanctionssearch.ofac.treas.gov`),
          headTitle: t("Nome do emissor nas listas da OFAC (SDN e consolidada)", "Issuer's name on the OFAC lists (SDN and consolidated)") },
        { key: "date", label: t("Data", "Date"), num: true, fmt: date, cls: () => "wmon-v" },
        { key: "name", label: t("Nome", "Name"), fmt: (x, r) => x ?? r.error ?? "", kind: "text", title: (r) => r.name ?? undefined },
      ] as WCol[]).map((c) => [c.key, c]));
      const cols = keys.map((k): WCol | null => {
        const d = defs.find((x) => x.key === k) ?? (isFsField(k) ? FS_DEFS.find((x) => x.key === k) : undefined); // a FactSet column stays without a key, saying why
        return builtin.get(k) ?? last?.fx.get(k) ?? (isFxKey(k) || !d || LOCAL_FIELDS.includes(d) ? null : extraCol(d));
      }).filter((c): c is WCol => !!c);
      return cols;
    }
    const shownKeys = () => { const k = gridCols().map((c) => c.key); return [...k, ...keys.filter((x) => !k.includes(x))]; };
    const colBy = (key: string) => gridCols().find((c) => c.key === key);
    const fxShown = () => gridCols().filter((c) => isFxKey(c.key));
    const addBox = () => scroll.querySelector<HTMLInputElement>(".wmon-new input");
    /** Opens the column picker on a formula's card. */
    const editFormula = (key: string) => onList((cur) => {
      const label = colBy(key)?.label ?? "";
      void pickColumns(title, cur, (now) => (now === null ? gone() : go(now)), listLabel(cur)).then(() => {
        const row = [...document.querySelectorAll<HTMLElement>(".colpick .fx-item")].find((x) => x.querySelector(".fx-name")?.textContent === label);
        row?.querySelector<HTMLElement>("button")?.click();
      });
    });
    const deleteFormula = async (key: string, label: string) => {
      if (!ask(`Excluir a fórmula ${label} de todas as listas?`, `Delete the formula ${label} from every list?`)) return;
      try {
        await post(`/api/monitor/formulas/${key.slice(2)}/delete`, {});
        setKeys(shownKeys().filter((k) => k !== key));
      } catch (e) {
        toast((e as Error).message);
      }
    };

    const setSort = (s: WSort | null) => { sort = s; onList((cur) => { savePerList(SORT_KEY, cur, s); drawGrid(); }); };
    const at = (e: MouseEvent, items: MenuItem[]) => { // a menu at the pointer
      const a = el("span", { style: { position: "fixed", left: `${e.clientX}px`, top: `${e.clientY}px`, width: "0", height: "0" } });
      document.body.append(a);
      openMenu(a, items, { plain: true });
      setTimeout(() => a.remove());
    };
    /** Right-click on a header. The columns the list can lose come first: that is what it is opened for. */
    const headMenu = (e: MouseEvent, th: HTMLElement, c: WCol | null, i: number) => {
      e.preventDefault();
      e.stopPropagation();
      const now = shownKeys(), key = c?.key ?? "ticker", widths = perList<Record<string, number>>(WIDTH_KEY, id) ?? {};
      const sorts: MenuItem[] = [
        { label: t("Ordem decrescente", "Sort Descending"), checked: sort?.key === key && sort.dir < 0, sep: !!c, run: () => setSort({ key, dir: -1 }) },
        { label: t("Ordem crescente", "Sort Ascending"), checked: sort?.key === key && sort.dir > 0, run: () => setSort({ key, dir: 1 }) },
        ...(sort ? [{ label: t("Ordem da lista", "List Order"), run: () => setSort(null) }] : []),
      ];
      at(e, [
        ...(c ? [
          { label: t(`Remover a coluna ${c.label}`, `Remove Column ${c.label}`), head: c.label, run: () => dropCol(c.key, c.label) },
          ...(isFxKey(c.key) ? [{ label: t("Editar a fórmula…", "Edit Formula…"), run: () => setTimeout(() => editFormula(c.key)) },
            { label: t("Excluir a fórmula…", "Delete Formula…"), run: () => void deleteFormula(c.key, c.label) }] : []),
          { label: t("Inserir coluna à esquerda…", "Insert Column Left…"), sep: true, run: () => setTimeout(() => fieldSearch(headCell(c.key) ?? th, i)) },
          { label: t("Inserir coluna à direita…", "Insert Column Right…"), run: () => setTimeout(() => fieldSearch(headCell(c.key) ?? th, i + 1)) },
          { label: t("Mover para a esquerda", "Move Left"), disabled: i <= 0, run: () => setKeys(placeKey(now, c.key, i - 1), false) },
          { label: t("Mover para a direita", "Move Right"), disabled: i >= now.length - 1, run: () => setKeys(placeKey(now, c.key, i + 1), false) },
        ] : []),
        ...sorts,
        ...(c && widths[c.key] ? [{ label: t("Largura automática", "Automatic Width"), run: () => onList((cur) => { const w = { ...widths }; delete w[c.key]; savePerList(WIDTH_KEY, cur, Object.keys(w).length ? w : null); drawGrid(); }) }] : []),
        ...(c ? [] : [{ ...flagItem(), sep: true }]),
        { label: t("Colunas e fórmulas…", "Columns & Formulas…"), sep: true, run: () => setTimeout(() => openCols(headCell(key) ?? th)) },
        { label: t("Colunas padrão", "Default Columns"), run: () => onList((cur) => { saveCols(cur, null); savePerList(WIDTH_KEY, cur, null); go(cur); }) },
      ]);
    };
    const headCell = (key: string) => scroll.querySelector<HTMLElement>(`th[data-key="${CSS.escape(key)}"]`);

    /** Groups of the grouped view: Top N / Bottom N / Everything Else, sectors, or the user's own. */
    const sectionsOf = (rows: any[]) => {
      const ranked = rows.filter((r) => r.r1d != null).sort((a, b) => b.r1d - a.r1d);
      if (gp.by === "sector") {
        // One group per sector, alphabetical ("Sem setor" last); inside, by %1D (ranked order, then rows without it).
        const bySec = new Map<string, { id: string; label: string; rows: any[] }>();
        for (const r of [...ranked, ...rows.filter((r) => r.r1d == null)]) {
          const g = r.group ?? { id: "na", pt: "Sem setor", en: "No sector" };
          const s = bySec.get(g.id) ?? { id: `sec:${g.id}`, label: t(g.pt, g.en), rows: [] };
          s.rows.push(r);
          bySec.set(g.id, s);
        }
        return [...bySec.values()].sort((a, b) => Number(a.id === "sec:na") - Number(b.id === "sec:na") || a.label.localeCompare(b.label, "pt-BR"));
      }
      if (gp.by === "custom") {
        // The user's groups in their order, then "Sem grupo"; inside, the list's own order.
        const cg = cgroupsOf(id);
        const known = new Set(cg.groups.map((g) => g.id));
        return [
          ...cg.groups.map((g) => ({ id: `cg:${g.id}`, label: g.name, rows: rows.filter((r) => cg.of[r.ticker] === g.id) })),
          { id: "cg:", label: t("Sem grupo", "Ungrouped"), rows: rows.filter((r) => !known.has(cg.of[r.ticker])) },
        ];
      }
      const N = gp.n, nTop = Math.min(N, Math.ceil(ranked.length / 2)), nBot = Math.min(N, ranked.length - nTop);
      return [
        { id: "top", label: `Top ${N}`, rows: ranked.slice(0, nTop) },
        { id: "bottom", label: `Bottom ${N}`, rows: ranked.slice(ranked.length - nBot).reverse() },
        { id: "rest", label: t("Demais", "Everything Else"), rows: [...ranked.slice(nTop, ranked.length - nBot), ...rows.filter((r) => r.r1d == null)] },
      ];
    };

    /** The whole grid. Columns are as wide as their reference width or their widest value; the blank one at the end takes
     *  what is left of the panel, so nothing stretches. */
    function drawGrid() {
      const byGroup = grouped();
      const rows = last?.rows ?? [], bench = byGroup && gp.by !== "custom" ? last?.bench : null;
      const cols = gridCols(), custom = byGroup && gp.by === "custom";
      const saved = perList<Record<string, number>>(WIDTH_KEY, id) ?? {};
      const widthOf = (c: WCol) => saved[c.key] ?? Math.max(auto[c.key] ?? 0, colWidth(c.key, c.kind));
      const tickerW = saved.ticker ?? Math.max(auto.ticker ?? 0, LEAD.ticker);
      const tbl = el("table", { class: `grid wmon${byGroup ? " wmon-groups" : ""}`, role: "grid" });
      const colEls = [LEAD.sig, LEAD.bell, LEAD.tag, tickerW, ...cols.map(widthOf)].map((w) => el("col", { style: { width: `${w}px` } }));
      const fit = () => { tbl.style.minWidth = `${colEls.reduce((s, c) => s + parseFloat(c.style.width), 0) + FILL_W}px`; };
      fit();

      // ---- header
      const th = (key: string, label: string | Node, o: { cls?: string; tip?: string; c?: WCol; i?: number; col?: number; grip?: boolean; plain?: boolean }) => {
        const cell = el("th", { class: `${o.cls ?? ""}${sort?.key === key ? " sorted" : ""}`.trim(), "data-key": key, title: o.tip, "aria-sort": sort?.key === key ? (sort.dir > 0 ? "ascending" : "descending") : "none",
          onclick: o.plain ? undefined : () => { if (!tbl.dataset.resizing) setSort(nextWSort(sort, key)); },
          oncontextmenu: (e: MouseEvent) => headMenu(e, cell, o.c ?? null, o.i ?? 0) },
          typeof label === "string" ? el("span", { class: "wmon-hl" }, label) : label) as HTMLElement;
        if (o.grip) {
          const n = o.col!;
          const grip = el("span", { class: "col-grip", title: t("Arraste: largura · duplo clique: automática", "Drag: width · double-click: automatic") });
          const write = (w: number | null) => onList((cur) => {
            const all = { ...(perList<Record<string, number>>(WIDTH_KEY, cur) ?? {}) };
            if (w === null) delete all[key];
            else all[key] = w;
            savePerList(WIDTH_KEY, cur, Object.keys(all).length ? all : null);
          });
          grip.addEventListener("click", (e) => e.stopPropagation());
          grip.addEventListener("dblclick", (e) => { e.stopPropagation(); write(null); drawGrid(); });
          grip.addEventListener("pointerdown", (e) => {
            if (e.button !== 0) return;
            e.preventDefault();
            e.stopPropagation();
            const x0 = e.clientX, w0 = cell.getBoundingClientRect().width;
            let w = w0;
            document.body.classList.add("resizing-col");
            const move = (ev: PointerEvent) => { w = Math.max(MIN_W, Math.round(w0 + ev.clientX - x0)); colEls[n].style.width = `${w}px`; fit(); };
            const up = () => {
              document.removeEventListener("pointermove", move);
              document.body.classList.remove("resizing-col");
              if (Math.abs(w - w0) > 1) write(w);
            };
            document.addEventListener("pointermove", move);
            document.addEventListener("pointerup", up, { once: true });
          });
          cell.append(grip);
        }
        return cell;
      };
      const hrow = el("tr", {},
        th("rvol", barsHead(), { cls: "wmon-ic", tip: t("Volume do pregão / média de 20 pregões", "Session volume / 20-session average") }),
        th("bell", bellIcon(), { cls: "wmon-ic", plain: true, tip: t("Alertas: passe o mouse na linha e clique no sino", "Alerts: hover a row and click its bell") }),
        th("tag", gaugeIcon(false), { cls: "wmon-ic wmon-tagh", plain: true }),
        th("ticker", "Ticker", { cls: "wmon-tkh", tip: t(...FLAG_LEGEND), grip: true, col: 3 }),
        ...cols.map((c, i) => th(c.key, c.label, { cls: `${c.num ? "n" : ""}${isFxKey(c.key) ? " wmon-fx" : ""}${isFsField(c.key) && fsFault ? " wmon-fault" : ""}`.trim(), tip: isFsField(c.key) && fsFault ? `${fsFault}\n${c.headTitle ?? ""}` : c.headTitle ?? c.label, c, i, grip: true, col: 4 + i })),
        el("th", { class: "wmon-fill", title: t("Clique para buscar um campo e inserir uma coluna", "Click to search for a field and insert a column"),
          onclick: (e: Event) => fieldSearch(e.currentTarget as HTMLElement), oncontextmenu: (e: MouseEvent) => {
            e.preventDefault();
            const here = e.currentTarget as HTMLElement;
            at(e, [{ label: t("Inserir coluna…", "Insert Column…"), run: () => setTimeout(() => fieldSearch(here)) }, { label: t("Colunas e fórmulas…", "Columns & Formulas…"), run: () => setTimeout(() => openCols(here)) }]);
          } }, el("span", { class: "wmon-hl" }, t("Buscar campo", "Search for field"))));
      const tbody = el("tbody");
      tbl.append(el("colgroup", {}, ...colEls, el("col")), el("thead", {}, hrow), tbody);
      movableColumns(tbl, hrow, 4, (from, to) => setKeys(placeKey(shownKeys(), cols[from].key, to), false), 4 + cols.length);

      // ---- rows
      const picks: { tr: HTMLElement; r: any }[] = [];
      const select = (tr: HTMLElement, r: any) => {
        tbody.querySelectorAll("tr.sel").forEach((x) => x.classList.remove("sel"));
        tr.classList.add("sel");
        selected = r.ticker;
        v.link(r.ticker);
      };
      const flip = (sid: string) => {
        if (collapsed.has(sid)) collapsed.delete(sid);
        else collapsed.add(sid);
        const cur = current();
        if (cur !== null) saveCollapsed(cur, collapsed); // a deleted list: just repaint
        drawGrid();
      };
      const toggle = (sid: string) => el("span", { class: `wmon-tog${collapsed.has(sid) ? " shut" : ""}`, title: collapsed.has(sid) ? t("Expandir", "Expand") : t("Recolher", "Collapse"),
        "aria-expanded": String(!collapsed.has(sid)), onclick: (e: Event) => { e.stopPropagation(); flip(sid); } });
      const order = (xs: any[]) => {
        if (!sort) return xs;
        const c = cols.find((x) => x.key === sort!.key);
        return sortedBy(xs, (r) => (c?.raw ? c.raw(r) : r[sort!.key]), sort.dir);
      };
      const rowFor = (r: any, lead?: HTMLElement) => el("tr", { class: r.ticker === selected ? "sel" : "", "data-sec": r.ticker, style: { cursor: "pointer" } },
        el("td", { class: "wmon-ic" }, volGlyph(r)),
        el("td", { class: "wmon-ic" }, el("button", { type: "button", class: "wmon-bell", tabindex: "-1", title: t(`Criar alerta para ${r.ticker} (SALT)`, `Create alert for ${r.ticker} (SALT)`),
          onclick: (e: Event) => { e.stopPropagation(); v.run(`SALT ${r.ticker}`); } }, bellIcon())),
        el("td", { class: "wmon-ic" }, gaugeIcon(true)),
        el("td", { class: "wmon-tkc", title: `${secLabel(r.ticker)}${r.name ? ` · ${r.name}` : ""}` },
          el("span", { class: "wmon-tk" }, lead ?? null, el("span", { class: "wmon-sym" }, symOf(r.ticker)), flagHidden(id) ? null : flagOf(r))),
        cols.map((c) => cellFor(c, r)),
        el("td", { class: "wmon-fillc" }));
      const addRow = (r: any, sid: string) => {
        const tr = rowFor(r);
        tr.addEventListener("click", () => select(tr, r));
        tr.addEventListener("contextmenu", (e) => { e.preventDefault(); select(tr, r); rowMenu(e, r, sid); });
        if (custom) {
          tr.draggable = true;
          tr.addEventListener("dragstart", (e) => {
            e.dataTransfer?.setData("text/pbb-ticker", r.ticker);
            if (e.dataTransfer) e.dataTransfer.effectAllowed = "move";
            document.body.classList.add("wmon-dragging");
          });
          tr.addEventListener("dragend", () => document.body.classList.remove("wmon-dragging"));
          dropOn(tr, sid);
        }
        picks.push({ tr, r });
        tbody.append(tr);
      };

      // My groups: rows drag onto a group (its header or any of its rows); right-click menus move, rename, delete.
      const gidOf = (sid: string) => sid.slice(3) || null; // "cg:<id>" -> id, "cg:" -> no group
      const regroup = (ticker: string, sid: string) => onList((cur) => { assignGroup(cur, ticker, gidOf(sid)); drawGrid(); });
      function dropOn(tr: HTMLElement, sid: string) {
        if (!custom) return;
        tr.addEventListener("dragover", (e) => { if (e.dataTransfer?.types.includes("text/pbb-ticker")) { e.preventDefault(); tr.classList.add("wmon-drop"); } });
        tr.addEventListener("dragleave", () => tr.classList.remove("wmon-drop"));
        tr.addEventListener("drop", (e) => {
          e.preventDefault();
          tr.classList.remove("wmon-drop");
          const tk = e.dataTransfer?.getData("text/pbb-ticker");
          if (tk) regroup(tk, sid);
        });
      }
      function rowMenu(e: MouseEvent, r: any, sid: string) {
        const cg = custom ? cgroupsOf(id) : null;
        at(e, [
          ...ROW_FNS.map(([fn, ptName, enName], i) => ({ label: `${fn.padEnd(6)} ${t(ptName, enName)}`, head: i ? undefined : secLabel(r.ticker), run: () => v.run(`${r.ticker} ${fn}`) })),
          { label: t("Criar alerta (SALT)", "Create Alert (SALT)"), run: () => v.run(`SALT ${r.ticker}`) },
          ...(cg ? [...cg.groups.map((g, i) => ({ label: g.name, checked: sid === `cg:${g.id}`, sep: i === 0, head: i === 0 ? t("MOVER PARA", "MOVE TO") : undefined, run: () => regroup(r.ticker, `cg:${g.id}`) })),
            { label: t("Sem grupo", "Ungrouped"), checked: sid === "cg:", run: () => regroup(r.ticker, "cg:") },
            { label: t("Novo grupo…", "New group…"), run: () => onList((cur) => { if (newGroup(cur, r.ticker)) drawGrid(); }) }] : []),
          { label: t(`Remover ${symOf(r.ticker)} da lista`, `Remove ${symOf(r.ticker)} from the List`), sep: true, run: () => remove(r.ticker) },
        ]);
      }
      const plain: MenuItem = { label: t("Ver sem grupos", "View without Groups"), run: () => groupBy({ on: false }) };
      const groupMenu = (e: MouseEvent, sid: string) => {
        const gid = custom ? gidOf(sid) : null;
        if (!gid) return at(e, [...(custom ? [{ label: t("Novo grupo…", "New group…"), run: () => onList((cur) => { if (newGroup(cur)) drawGrid(); }) }] : []), plain]);
        const cg = cgroupsOf(id);
        const edit = (fn: (g: CustomGroups, i: number) => void) => onList((cur) => {
          const g = cgroupsOf(cur);
          const i = g.groups.findIndex((x) => x.id === gid);
          if (i < 0) return;
          fn(g, i);
          saveCgroups(cur, g);
          drawGrid();
        });
        const i = cg.groups.findIndex((x) => x.id === gid);
        at(e, [
          { label: t("Renomear…", "Rename…"), run: () => edit((g, j) => { const n = groupName(prompt(t("Novo nome do grupo:", "New group name:"), g.groups[j].name)); if (n) g.groups[j].name = n; }) },
          { label: t("Mover para cima", "Move up"), disabled: i <= 0, run: () => edit((g, j) => { if (j > 0) [g.groups[j - 1], g.groups[j]] = [g.groups[j], g.groups[j - 1]]; }) },
          { label: t("Mover para baixo", "Move down"), disabled: i >= cg.groups.length - 1,
            run: () => edit((g, j) => { if (j < g.groups.length - 1) [g.groups[j + 1], g.groups[j]] = [g.groups[j], g.groups[j + 1]]; }) },
          { label: t("Excluir o grupo (as ações vão para Sem grupo)", "Delete the group (its stocks become ungrouped)"), sep: true,
            run: () => edit((g, j) => {
              for (const k of Object.keys(g.of)) if (g.of[k] === gid) delete g.of[k];
              g.groups.splice(j, 1);
              if (g.groups.length) return;
              gp.on = false; // the last one: back to the plain list
              setGroupPref(current() ?? id, { ...groupPref(current() ?? id), on: false }); // inside edit(): one step for the undo
              setTimeout(paintStrip);
            }) },
          { label: t("Novo grupo…", "New group…"), sep: true, run: () => onList((cur) => { if (newGroup(cur)) drawGrid(); }) },
          plain,
        ]);
      };
      const avgFmt: Record<string, (x: number) => string> = { last: (x) => num(x), chg: signedNum, r1d: signedPct, r1d_bar: signedPct, r1m: signedPct, rytd: signedPct, volume: (x) => num(x, 0), zscore: (x) => dropZero(num(x, 2)) };
      const averages = (xs: any[]) => el("tr", { class: "wmon-avg" }, el("td", { colspan: "3" }), el("td", { class: "wmon-tkc" }, el("span", { class: "wmon-avglbl" }, t("Média", "Average"))),
        cols.map((c) => {
          const f = own(avgFmt, c.key) ? avgFmt[c.key] : c.num && !["date", "spark", "d2"].includes(c.key) ? (x: number) => String(c.fmt ? c.fmt(x, {}) ?? "" : x) : null;
          const vs = xs.map((r) => r[c.key]).filter((x): x is number => typeof x === "number" && Number.isFinite(x));
          return el("td", { class: c.num ? "n" : "", title: f && vs.length ? t(`Média simples de ${vs.length} ativos`, `Simple mean of ${vs.length} securities`) : undefined },
            f && vs.length ? f(vs.reduce((a, x) => a + x, 0) / vs.length) : "");
        }), el("td", { class: "wmon-fillc" }));

      if (!byGroup) for (const r of order(rows)) addRow(r, "");
      else {
        if (bench) {
          const tr = rowFor(bench, toggle("all"));
          tr.classList.add("wmon-root");
          tr.addEventListener("click", () => { selected = null; v.link(bench.ticker ?? BENCH); });
          tbody.append(tr);
        }
        if (!(bench && collapsed.has("all"))) for (const s of sectionsOf(rows)) {
          const gtr = el("tr", { class: "wmon-grp", onclick: () => flip(s.id), title: custom ? t("Arraste ações para cá · botão direito: renomear, ordenar, excluir, ver sem grupos", "Drag stocks here · right-click: rename, reorder, delete, view without groups") : t("Botão direito: ver sem grupos", "Right-click: view without groups") },
            el("td", { colspan: String(5 + cols.length) }, el("span", { class: "wmon-glabel" }, toggle(s.id), `${s.label} (${s.rows.length})`)));
          dropOn(gtr, s.id);
          gtr.addEventListener("contextmenu", (e) => { e.preventDefault(); groupMenu(e, s.id); });
          tbody.append(gtr);
          if (collapsed.has(s.id)) continue;
          if (gp.avg) tbody.append(averages(s.rows));
          for (const r of order(s.rows)) addRow(r, s.id);
        }
      }
      // The blank row: type a security to add it.
      const box = secBox({ cls: "wmon-new", label: "", placeholder: t("<adicionar ticker>", "<Add Ticker>"), pick: addTickers });
      tbody.append(el("tr", { class: "wmon-addrow" }, el("td", { colspan: "3" }), el("td", { class: "wmon-tkc" }, box), cols.map(() => el("td")), el("td", { class: "wmon-fillc" })));

      // "<n> <GO>" picks the n-th visible security row (see PanelManager.pickNumber).
      tbl.dataset.numbered = "1";
      (tbl as any).pick = (n: number) => {
        const p = picks[n - 1];
        if (!p) return false;
        select(p.tr, p.r);
        return true;
      };
      if (!shell.isConnected) fill(v.body, shell);
      scroll.replaceChildren(tbl);
      // Values wider than their column: it grows to them (once; the width is kept for the next refreshes).
      if (tbl.offsetWidth) {
        let grew = false;
        ["ticker", ...cols.map((c) => c.key)].forEach((key, i) => {
          if (saved[key]) return;
          const hl = hrow.children[3 + i].querySelector<HTMLElement>(".wmon-hl"), wide = parseFloat(colEls[3 + i].style.width);
          let need = hl && wide < HEAD_W ? Math.min(hl.scrollWidth - hl.clientWidth, HEAD_W - wide) : 0; // a long name is shown in full, up to a point
          for (const { tr } of picks) {
            const td = tr.children[3 + i] as HTMLElement;
            const over = td.scrollWidth - td.clientWidth;
            if (over > 0) need = Math.max(need, over);
          }
          if (need <= 0) return;
          const w = Math.min(MAX_AUTO_W, Math.ceil(parseFloat(colEls[3 + i].style.width) + need + 2));
          if (w <= parseFloat(colEls[3 + i].style.width)) return;
          auto[key] = w;
          colEls[3 + i].style.width = `${w}px`;
          grew = true;
        });
        if (grew) fit();
      }
      if (addingIn === v.panelId) {
        addingIn = null;
        box.querySelector("input")?.focus();
      }
    }

    /** FactSet's figures of a row (the list's own price), or why there are none. */
    let fsFault = "", fsTold = "", fx: FxRate | undefined;
    const setFs = (r: any, f: ReturnType<typeof fsHeld>, fault: string) =>
      Object.assign(r, fsValues(r.ticker, f, r.last, fx), { _fs_fy: f?.fy1?.label, _fs_fx: fx && f?.currency ? fx.note(f.currency, r.ticker) : "", _fs_why: fsReason(r.ticker, f, fx) || (f ? "" : fault) });
    let fsBusy = false;
    const loadFs = async () => {
      const cur = last;
      if (fsBusy || !cur || !keys.some(isFsField)) return;
      fsBusy = true;
      try {
        if (!(await fsConfigured())) fsFault = t("FactSet: sem chave — cadastre em SOURCES", "FactSet: no key — add it in SOURCES");
        else {
          const fwd = await fsForwardMemo(cur.rows.map((r) => r.ticker), v.signal);
          if (!fx && [...fwd].some(([tk, f]) => !f.error && fsReason(tk, f))) fx = await fsFx(); // figures in another currency than the price
          const why = new Set([...fwd.values()].map((f) => f.error ?? ""));
          fsFault = why.size === 1 && !why.has("") ? fsReason(cur.rows.find((r) => fwd.get(r.ticker)?.error)?.ticker ?? "", [...fwd.values()][0]) : "";
        }
      } catch (e) {
        if ((e as any)?.name === "AbortError" || v.signal.aborted) return;
        fsFault = `FactSet: ${(e as Error).message}`;
      } finally {
        fsBusy = false;
      }
      for (const r of last?.rows ?? []) setFs(r, fsHeld(r.ticker), fsFault);
      drawGrid();
      if (fsFault && fsFault !== fsTold) toast((fsTold = fsFault), 6000);
    };

    /** The Earnings and Sanctions columns, drawn when they come. */
    let indBusy = false, indFault = "", indTold = "";
    const loadInd = async () => {
      const cur = last, ern = keys.includes("ern_next"), sanc = keys.includes("sanc");
      if (indBusy || !cur || !(ern || sanc)) return;
      indBusy = true;
      const faults = await Promise.all([ern ? loadErn(cur.rows.map((r) => r.ticker), v.signal) : null, sanc ? loadSanc(cur.rows, v.signal) : null]);
      indBusy = false;
      if (v.signal.aborted) return;
      indFault = faults.filter(Boolean).join(" · ");
      for (const r of last?.rows ?? []) setIndicators(r, indFault);
      drawGrid();
      if (indFault && indFault !== indTold) toast((indTold = indFault), 6000);
    };

    /** Fetches the two-day graphs that are missing or old, a few at a time, and draws each in its cell when it comes. */
    let d2Busy = false;
    const loadD2 = async () => {
      if (d2Busy || !keys.includes("d2") || !last) return;
      const due = [...last.rows, ...(last.bench ? [last.bench] : [])].map((r) => r.ticker as string).filter((tk) => d2Sym(tk) && Date.now() - (d2.get(tk)?.at ?? 0) > D2_MS);
      if (!due.length) return;
      d2Busy = true;
      try {
        const m = await import("./markets");
        d2Draw = m.split2Day;
        await m.pool(due, 3, async (tk) => {
          if (v.signal.aborted) return;
          const bars = await m.intraday5d(d2Sym(tk)!);
          d2.set(tk, { bars: bars.length ? bars : d2.get(tk)?.bars ?? [], at: Date.now() });
          const svg = d2Graph(tk);
          if (svg) scroll.querySelector(`.wmon-d2[data-tk="${CSS.escape(tk)}"]`)?.replaceChildren(svg);
        });
      } catch { /* the column stays blank */ }
      d2Busy = false;
    };

    const paint = async (first: boolean) => {
      // Don't swap the table out from under a column being dragged or resized; the next tick catches up.
      if (!first && ["moving-col", "resizing-col", "wmon-dragging"].some((c) => document.body.classList.contains(c))) return;
      if (first && list.length) loading(v, "brapi / COTAHIST");
      try {
        const defs = await fieldsList();
        if (!list.length) {
          last = { rows: [], bench: null, defs, fx: new Map() };
          return drawGrid();
        }
        const extra = keys.filter((k) => !BUILTIN_COLS.has(k) && !isFsField(k) && !isFxKey(k));
        const v2 = extra.filter((key) => defs.some((def) => def.key === key && def.data === "v2"));
        const legacy = extra.filter((key) => !v2.includes(key));
        // Ticked formula columns: asked as formulas=<ids>, read from f_<id>; one deleted elsewhere is dropped silently.
        const fxAll = keys.some(isFxKey) ? await loadFormulas() : null;
        const fxOn = (fxAll ?? []).filter((f) => keys.includes(fxKey(f.id)));
        const fxCols = new Map(fxOn.map((f) => [fxKey(f.id), fxCol(f, defs)]));
        if (fxAll && !fxPruned && fxOn.length < keys.filter(isFxKey).length) {
          fxPruned = true;
          keys = keys.filter((k) => !isFxKey(k) || fxCols.has(k));
          const cur = current();
          if (cur) saveCols(cur, keys);
        }
        // The worker answers for MAX_ROWS tickers and accepts the benchmark as one more: a longer list is asked in
        // pieces of MAX_ROWS, the first one with BENCH (the grouped view's root row).
        const pieces: string[][] = [];
        for (let i = 0; i < list.length; i += MAX_ROWS) pieces.push(list.slice(i, i + MAX_ROWS));
        const got = await Promise.allSettled(pieces.map((part, i) => api(`/api/monitor?${qs({ tickers: (i === 0 && grouped() ? [...part, BENCH] : part).join(","), fields: legacy.join(",") || undefined,
                                                         formulas: fxOn.map((f) => f.id).join(",") || undefined,
                                                         group: grouped() && gp.by === "sector" ? "sector" : undefined })}`, { signal: v.signal, timeoutMs: list.length > MAX_ROWS ? 90_000 : undefined })));
        const failed = got.find((x): x is PromiseRejectedResult => x.status === "rejected");
        if (failed && got.every((x) => x.status === "rejected")) throw failed.reason;
        if (v.signal.aborted) return;
        // A piece that failed keeps the rows of the refresh before, else the rows say why they are empty.
        const before = new Map<string, any>((last?.rows ?? []).map((r) => [r.ticker, r]));
        const rows: any[] = got.flatMap((x, i) => (x.status === "fulfilled" ? x.value.rows.slice(0, pieces[i].length)
          : pieces[i].map((tk) => before.get(tk) ?? { ticker: tk, name: String((x.reason as Error)?.message ?? x.reason) })));
        const first0 = got[0];
        const bench = grouped() ? (first0.status === "fulfilled" ? first0.value.rows[pieces[0].length] ?? null : last?.bench ?? null) : null;
        const d: { time: string | null; rows: any[] } = { time: (got.find((x) => x.status === "fulfilled") as PromiseFulfilledResult<any>).value.time, rows: [...rows, ...(bench ? [bench] : [])] };
        for (const r of [...rows, ...(bench ? [bench] : [])]) {
          noteTick(r);
          r.zscore = zScoreOf(r);
          r.r1d_bar = r.r1d;
        }
        for (const r of rows) setIndicators(r, indFault);
        for (const r of rows) setFs(r, fsHeld(r.ticker), fsFault); // what is in memory now; the rest comes after the list is drawn
        last = { rows, bench, defs, fx: fxCols };
        drawGrid();
        if (v2.length) {
          const snapshot = last;
          void Promise.allSettled(pieces.map((part) => api(`/api/monitor?${qs({
            tickers: part.join(","), fields: v2.join(","), data: "v2",
          })}`, { signal: v.signal }))).then((results) => {
            if (v.signal.aborted || last !== snapshot) return;
            const byTicker = new Map(rows.map((row) => [row.ticker, row]));
            for (const result of results) {
              if (result.status === "fulfilled") {
                for (const row of result.value.rows) {
                  const target = byTicker.get(row.ticker);
                  if (target) Object.assign(target, row);
                }
              }
            }
            drawGrid();
            if (first && results.some((r) => r.status === "rejected" || r.value.unavailable.length)) {
              toast(t("Alguns campos adicionais estão indisponíveis", "Some additional fields are unavailable"));
            }
          });
        }
        void loadD2();
        void loadFs();
        void loadInd();
        if (first) paintStrip(); // the Formulas tab lists the columns
        for (const r of rows) if (r.last != null) prev.set(r.ticker, r.last);
        const cols = gridCols();
        const exportCols: Col<any>[] = [
          // FactSet columns are display-only: never in the CSV/TSV export or SNAP.
          { key: "ticker", label: "Ticker" },
          ...cols.filter((c) => c.key === "recommendation").map((c): Col<any> => ({ ...c, raw: (r) => reco(r.recommendation)?.label ?? null })),
          ...cols.filter((c) => c.key !== "recommendation").filter((c) => !["d2", "spark", "r1d_bar"].includes(c.key) && !isFsField(c.key)).map((c) => ({ ...c, raw: c.raw ?? ((r: any) => r[c.key]) })),
          { key: "flag", label: "flag", raw: (r) => (r.xd ? "xd" : r.delayed ? "d" : "") },
          { key: "rvol", label: "rvol" },
        ];
        v.setExport(() => tableExport(`monitor_${name}`, rows, exportCols));
        const srcs = [...new Set(d.rows.map((r: any) => r.source).filter(Boolean))].join(" · ");
        v.status({ source: srcs || "—", ingested: d.time,
                   base: t("clique = carregar no grupo · botão direito = menu · Del = remover · d = não é ao vivo · xd = data ex (variação inclui o provento)",
                           "click = load into group · right-click = menu · Del = remove · d = not live · xd = ex-date (change includes the payout)"),
                   badge: failed ? "stale" : "fresh", badgeText: failed ? t("parcial", "partial") : `${every} s` });
        if (failed && first) toast(t(`Parte da lista não respondeu: ${(failed.reason as Error).message}`, `Part of the list did not answer: ${(failed.reason as Error).message}`), 6000);
      } catch (e) {
        if (first) showError(v, e);
      }
    };
    track();
    paintStrip();
    void paintFeed();
    await paint(true);
    v.every(every * 1000, () => paint(false));
  },
});

const pctSigned = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, 2)}`);

// ------------------------------------------------------------------ GD (graphic dashboard)
function bars(values: number[], w = 120, h = 34, color = "var(--chart-volume)"): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("width", String(w));
  svg.setAttribute("height", String(h));
  const max = Math.max(...values, 1);
  const bw = w / Math.max(values.length, 1);
  values.forEach((v, i) => {
    const r = document.createElementNS(ns, "rect");
    const bh = (v / max) * (h - 2);
    r.setAttribute("x", (i * bw).toFixed(1));
    r.setAttribute("y", (h - bh).toFixed(1));
    r.setAttribute("width", Math.max(1, bw - 1).toFixed(1));
    r.setAttribute("height", bh.toFixed(1));
    r.setAttribute("fill", color);
    svg.append(r);
  });
  return svg;
}

function rangeBar(lo: number, hi: number, cur: number): HTMLElement {
  const p = hi > lo ? Math.min(1, Math.max(0, (cur - lo) / (hi - lo))) : 0.5;
  return el("div", { style: { position: "relative", height: "8px", margin: "10px 2px 4px", borderRadius: "var(--r-xs)", background: "var(--bg-active)" } },
    el("div", { style: { position: "absolute", left: `calc(${(p * 100).toFixed(1)}% - 2px)`, top: "-4px", width: "4px", height: "16px",
                         borderRadius: "var(--r-xs)", background: "var(--accent)" } }));
}

function tile(title: string, period: string, value: Node | string, cls = "", chart?: Node | null, sub?: string, onclick?: () => void) {
  return el("div", { class: "tile", onclick },
    el("div", { class: "t" }, el("span", {}, title), el("span", { class: "u" }, period)),
    el("div", { class: `v ${cls}` }, value),
    sub ? el("div", { class: "m" }, sub) : null,
    chart ?? null);
}

/** A tile whose data comes from a slower source: a placeholder now, swapped in place when `make` resolves (null removes
 *  it). A failure leaves "—" with the reason on hover; the click still opens the function, which explains in full. */
function lateTile(v: View, title: string, period: string, open: () => void, make: () => Promise<HTMLElement | null>): HTMLElement {
  const box = tile(title, period, "…", "muted", null, undefined, open);
  make().then((n) => { if (!v.signal.aborted) n ? box.replaceWith(n) : box.remove(); },
    (e) => {
      if (v.signal.aborted || e?.name === "AbortError") return;
      const n = tile(title, period, "—", "", null, t("sem dados", "no data"), open);
      n.title = String(e?.message ?? e);
      box.replaceWith(n);
    });
  return box;
}

const gdPct = (x: number, d = 2) => `${x > 0 ? "+" : ""}${pct(x, d)}`;

/** Bars around a zero line, one per value; `mark` is drawn in the accent colour (GD's own security among its peers). */
function zeroBars(values: number[], mark: number): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg", w = 120, h = 34, mid = h / 2;
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("width", String(w));
  svg.setAttribute("height", String(h));
  svg.setAttribute("aria-hidden", "true");
  const max = Math.max(...values.map(Math.abs), 1e-9);
  const bw = w / Math.max(values.length, 1);
  values.forEach((x, i) => {
    const r = document.createElementNS(ns, "rect");
    const bh = Math.max(1, (Math.abs(x) / max) * (mid - 1));
    r.setAttribute("x", (i * bw).toFixed(1));
    r.setAttribute("y", (x >= 0 ? mid - bh : mid).toFixed(1));
    r.setAttribute("width", Math.max(1, bw - 2).toFixed(1));
    r.setAttribute("height", bh.toFixed(1));
    r.setAttribute("fill", i === mark ? "var(--accent)" : x >= 0 ? "var(--up)" : "var(--down)");
    svg.append(r);
  });
  const axis = document.createElementNS(ns, "line");
  axis.setAttribute("x1", "0"); axis.setAttribute("x2", String(w));
  axis.setAttribute("y1", String(mid)); axis.setAttribute("y2", String(mid));
  axis.setAttribute("stroke", "var(--border-strong)");
  svg.append(axis);
  return svg;
}

/** GD's tiles from slower sources, built only when shown: 1M implied vol (HIVG), 1D change against the peers' average
 *  (COMP's free TradingView path), the FY1 EPS consensus and the research coverage with its 90-day rating changes (ANR,
 *  Yahoo), the two-day intraday price (W's 2Day graph), the borrow rate / short interest (SI) and the ATS share (FINRA). */
function gdLateTiles(v: View, s: string, cur: string): Record<string, () => HTMLElement> {
  const ivTitle = t("Vol. impl. 1M", "1M Imp Vol");
  const iv = () => lateTile(v, ivTitle, "1Y", () => v.run(`${s} HIVG`), async () => {
    // watch=0: read only; a B3 name joins the daily-snapshot list when the user opens HIVG, not by opening GD.
    const d = await api<any>(`/api/hivg/${s}?${qs({ period: "1Y", watch: 0 })}`, { signal: v.signal, timeoutMs: 60_000 });
    const st = d.stats ?? {};
    const open = () => v.run(`${s} HIVG`);
    if (st.iv == null)
      return tile(ivTitle, "1Y", "—", "", null, st.rv != null ? `RV ${pct(st.rv, 1)} · ${t("sem IV registrada", "no IV recorded")}` : t("sem IV registrada", "no IV recorded"), open);
    const sub = [st.rv != null ? `RV ${pct(st.rv, 1)}` : null, st.percentile != null ? `pct ${num(st.percentile * 100, 0)}` : null].filter(Boolean).join(" · ");
    const n = tile(ivTitle, d.kind === "b3" ? "21DU" : d.index ?? "30D", pct(st.iv, 1), "", sparkline(d.iv ?? [], 120, 34, "var(--accent)"), sub || undefined, open);
    if (d.kind !== "b3" && d.index && d.underlying !== s) n.title = t(`Índice ${d.index} da Cboe (referência de ${d.underlying ?? s})`, `Cboe ${d.index} index (reference for ${d.underlying ?? s})`);
    return n;
  });

  const peerTitle = t("1D %Var vs pares", "1D %Chg vs peers");
  const peers = () => lateTile(v, peerTitle, "1D", () => v.run(`${s} COMP`), async () => {
    const d = await api<any>(`/api/compfree/${encodeURIComponent(s)}?${qs({ n: 8 })}`, { signal: v.signal, timeoutMs: 60_000 });
    const me = d.target?.change_1d as number | null | undefined;
    const rows = (d.peers ?? []).filter((r: any) => r.change_1d != null) as { ticker: string; change_1d: number }[];
    if (me == null || !rows.length) throw new Error(t("sem variação dos pares", "no peer changes"));
    const avg = rows.reduce((a, r) => a + r.change_1d, 0) / rows.length;
    const diff = me - avg;
    const all = [...rows.map((r) => r.change_1d), me].sort((a, b) => b - a);
    const n = tile(peerTitle, "1D", `${diff > 0 ? "+" : ""}${num(diff * 100, 2)} pp`, signClass(diff), zeroBars(all, all.indexOf(me)),
      `${gdPct(me)} · ${t("média", "avg")} ${gdPct(avg)} (n=${rows.length})`, () => v.run(`${s} COMP`));
    n.title = `${t("Pares", "Peers")}: ${rows.map((r) => `${r.ticker} ${gdPct(r.change_1d)}`).join(", ")} · TradingView`;
    return n;
  });

  // One request feeds both ANR tiles.
  let anr: Promise<any> | null = null;
  const analyst = () => (anr ??= api<any>(`/api/analyst/${encodeURIComponent(s)}`, { signal: v.signal, timeoutMs: 60_000 }));

  const epsTitle = t("LPA estimado", "EPS estimate");
  const eps = () => lateTile(v, epsTitle, "FY1", () => v.run(`${s} ANR`), async () => {
    const d = await analyst();
    const p = d.periods?.fy1 ?? null, p2 = d.periods?.fy2 ?? null;
    if (p?.eps == null) throw new Error(t("sem consenso de LPA", "no EPS consensus"));
    const ccy = p.currency ? curSym(p.currency) : cur;
    const pts = [p.eps_year_ago, p.eps, p2?.eps].filter((x): x is number => x != null);
    const sub = [`FY ${String(p.end ?? "").slice(0, 4)}`, p.eps_n != null ? `${num(p.eps_n, 0)} ${t("anal.", "est.")}` : null,
                 p.eps_rev_30d != null ? `30D ${gdPct(p.eps_rev_30d, 1)}` : null].filter(Boolean).join(" · ");
    const n = tile(epsTitle, "FY1", `${ccy} ${num(p.eps, 2)}`, "", pts.length >= 2 ? sparkline(pts, 120, 34, "var(--chart-line)") : null, sub, () => v.run(`${s} ANR`));
    n.title = t(`Consenso de LPA (Yahoo): ano anterior → FY1 → FY2`, `EPS consensus (Yahoo): prior year → FY1 → FY2`);
    return n;
  });

  const resTitle = t("Cobertura", "Research");
  const research = () => lateTile(v, resTitle, "90D", () => v.run(`${s} ANR`), async () => {
    const d = await analyst();
    const n = d.rec?.n as number | null;
    if (!n) throw new Error(t("sem cobertura de analistas", "no analyst coverage"));
    const cut = new Date(Date.now() - 90 * 864e5).toISOString().slice(0, 10);
    const recent = (d.actions ?? []).filter((a: any) => a.date >= cut);
    const up = recent.filter((a: any) => a.action === "up").length, down = recent.filter((a: any) => a.action === "down").length;
    const buy = d.rec?.buy_pct as number | null;
    const sub = `${t("Rec.", "Rtg chg")} ${up}↑ ${down}↓${buy != null ? ` · ${t("compra", "buy")} ${pct(buy, 0)}` : ""}`;
    const node = tile(resTitle, "90D", `${num(n, 0)} ${t("analistas", "analysts")}`, "", null, sub, () => v.run(`${s} ANR`));
    node.title = recent.slice(0, 8).map((a: any) => `${a.date} ${a.firm ?? ""}: ${a.from ?? "—"} → ${a.to ?? "—"}`).join("\n") || t("Sem mudanças de recomendação em 90 dias", "No rating changes in 90 days");
    return node;
  });

  const pxTitle = t("Preço", "Price");
  const px2d = () => lateTile(v, pxTitle, "2D", () => v.run(`${s} CHART 3D`), async () => {
    const sym = d2Sym(s);
    if (!sym) throw new Error(t("sem barras intradiárias para este ativo", "no intraday bars for this security"));
    const m = await import("./markets");
    const bs = await m.intraday5d(sym);
    if (!bs.length) throw new Error(t("sem barras intradiárias", "no intraday bars"));
    const n = tile(pxTitle, "2D", num(bs[bs.length - 1].close), "", m.split2Day(bs, 120, 34, allDay(s)), undefined, () => v.run(`${s} CHART 3D`));
    n.title = t("Pregão anterior e o de hoje, barras de 15 min (Yahoo, atrasado)", "Previous session and today's, 15-min bars (Yahoo, delayed)");
    return n;
  });

  // "Finance rate": a B3 stock's average borrow rate (B3 lending), a US stock's short interest (FINRA), as in SI.
  const lendTitle = t("Aluguel / vendido", "Borrow / short");
  const lend = () => lateTile(v, lendTitle, "", () => v.run(`${s} SI`), async () => {
    const d = await api<any>(`/api/si/${s}`, { signal: v.signal, timeoutMs: 60_000 });
    const L = d.latest ?? {}, hist = d.history ?? [], open = () => v.run(`${s} SI`);
    if (d.market === "BR") {
      if (L.tkr_avg == null) throw new Error(t("sem taxa de aluguel recente", "no recent borrow rate"));
      const sub = [L.pct_free_float != null ? `${pct(L.pct_free_float, 1)} ${t("do free float", "of float")}` : null,
                   L.days_to_cover != null ? `${num(L.days_to_cover, 1)} ${t("dias", "days")}` : null].filter(Boolean).join(" · ");
      return tile(t("Taxa de aluguel", "Borrow rate"), "B3", pct(L.tkr_avg, 2), "", sparkline(hist.map((h: any) => h.tkr_avg ?? null), 120, 34, "var(--accent)"), sub || undefined, open);
    }
    if (L.pct_shares == null && L.short_qty == null) throw new Error(t("sem short interest", "no short interest"));
    const sub = [L.days_to_cover != null ? `${num(L.days_to_cover, 1)} ${t("dias p/ cobrir", "days to cover")}` : null, L.date ? date(L.date) : null].filter(Boolean).join(" · ");
    return tile(t("Short interest", "Short interest"), "FINRA", L.pct_shares != null ? pct(L.pct_shares, 2) : big(L.short_qty), "",
      sparkline(hist.map((h: any) => h.pct_shares ?? h.short_qty ?? null), 120, 34, "var(--accent)"), sub || undefined, open);
  });

  // ATS dark pools (US): the week's ATS volume as a share of consolidated volume, the top venues, the non-ATS OTC share.
  const ats = () => lateTile(v, "ATS Dark", "1W", () => v.run(`${s} SI`), async () => {
    const d = await api<any>(`/api/ats/${s}`, { signal: v.signal, timeoutMs: 60_000 });
    const L = d.latest;
    if (!L) throw new Error(t("sem semanas da FINRA", "no FINRA weeks"));
    const venue = (x: any) => String(x.name ?? x.mpid ?? "").replace(/^[A-Z0-9]{4}\s+/, "");
    const rows = el("div", { class: "gd-ats" }, ...(L.venues ?? []).slice(0, 3).map((x: any) =>
      el("div", {}, el("span", {}, venue(x)), el("span", {}, x.share != null ? pct(x.share, 1) : big(x.shares)))));
    const sub = [L.otc_share != null ? `${t("Outros OTC", "Other OTC")} ${pct(L.otc_share, 0)}` : null, L.week ? `${t("sem.", "wk")} ${date(L.week)}` : null].filter(Boolean).join(" · ");
    const n = tile("ATS Dark", "1W", L.ats_share != null ? pct(L.ats_share, 1) : big(L.ats), "", rows, sub || undefined, () => v.run(`${s} SI`));
    n.title = t("FINRA OTC Transparency: volume semanal em ATS (dark pools) e fora de bolsa sem ATS, como fração do volume consolidado; publicado 2 a 4 semanas depois.",
                "FINRA OTC Transparency: weekly ATS (dark pool) and non-ATS off-exchange volume as a share of consolidated volume; published 2 to 4 weeks later.");
    return n;
  });

  return { iv, peers, eps, research, px2d, lend, ats };
}

/** GD's tiles: key, menu label, on by default. This order is the default order. */
export const GD_TILES: [key: string, pt: string, en: string, on: boolean][] = [
  ["px", "Preço (60 pregões)", "Price (60 sessions)", true], ["chg", "Variação 1D", "1D %Chg", true], ["avat", "Volume médio 20D", "20D AVAT", true],
  ["vol30", "Volatilidade 30D", "30D vol", true], ["r52", "Faixa de 52 semanas", "52-week range", true], ["div", "Proventos 12m", "Dividends 12M", true],
  ["mcap", "Valor de mercado", "Market cap", true], ["doc", "Último documento", "Latest filing", true], ["fin", "Demonstrações", "Financials", true],
  ["cons", "Consenso", "Consensus", true], ["pe", "P/L", "P/E", true], ["coin", "Rank (cripto)", "Rank (crypto)", true],
  ["iv", "Vol. implícita 1M", "1M implied vol", true], ["peers", "Variação 1D vs pares", "1D %Chg vs peers", true],
  ["eps", "LPA estimado (FY1)", "EPS estimate (FY1)", true], ["research", "Cobertura e mudanças de recomendação", "Research and rating changes", true],
  ["px2d", "Preço (2 dias, intradiário)", "Price (2 days, intraday)", false], ["lend", "Aluguel / short interest", "Borrow rate / short interest", false],
  ["ats", "ATS / dark pools (EUA)", "ATS dark pools (US)", false],
];
const GD_SAVED = "pbb.gd.tiles";
const isGdKey = (k: string) => GD_TILES.some((g) => g[0] === k);
/** The tiles shown, in order: a TILES:a,b,c tail (a template or a saved panel), else the user's Options, else the defaults. */
export function gdChosen(tails: string[], saved: unknown): string[] {
  const tail = tails.find((x) => x.toUpperCase().startsWith("TILES:"));
  if (tail) return [...new Set(tail.slice(6).toLowerCase().split(",").filter(isGdKey))];
  if (Array.isArray(saved) && saved.length) return [...new Set((saved as string[]).filter(isGdKey))];
  return GD_TILES.filter((g) => g[3]).map((g) => g[0]);
}

register({
  name: "GD",
  title: ["Painel gráfico", "Graphic dashboard"],
  needsSecurity: true,
  usage: "<TICKER> GD [TILES:px2d,iv,chg,peers,…]",
  examples: ["PETR4 GD", "AAPL.US GD TILES:px2d,iv,chg,peers,lend,eps,avat,ats,research"],
  help: [
    "Painel com blocos: preço, variação do dia, volume médio de 20 pregões, volatilidade de 30 dias anualizada, faixa de 52 semanas, proventos 12m e dividend yield, valor de mercado, último documento CVM; e, quando chegam das fontes mais lentas, volatilidade implícita de 1 mês (HIVG; numa ação da B3 só aparece depois que o HIVG começou a registrar), variação do dia contra a média dos pares (TradingView, como no COMP), LPA estimado do próximo ano fiscal e cobertura de analistas com as mudanças de recomendação em 90 dias (Yahoo, como no ANR). Clique num bloco para abrir a função correspondente; passe o mouse para ver os detalhes. Opções liga e desliga blocos (a ordem é a da escolha) e tem mais: preço de 2 dias intradiário, taxa de aluguel (B3) ou short interest (EUA), como no SI, e ATS / dark pools (EUA, FINRA, semanal). Um modelo escolhe os blocos com TILES:px2d,iv,chg,… (chaves: px, px2d, chg, avat, vol30, r52, div, mcap, doc, fin, cons, pe, coin, iv, peers, eps, research, lend, ats).",
    "Tile dashboard: price, 1-day change, 20-session average volume, 30-day annualised volatility, 52-week range, trailing dividends and yield, market cap, latest CVM filing; and, as the slower sources answer, 1-month implied volatility (HIVG; for a B3 stock it shows once HIVG has started recording it), the day's change against the peers' average (TradingView, as in COMP), the next fiscal year's EPS estimate and analyst coverage with the 90-day rating changes (Yahoo, as in ANR). Click a tile to open the related function; hover for details. Options turns tiles on and off (the order is the order you pick) and has more: a 2-day intraday price, the borrow rate (B3) or short interest (US), as in SI, and ATS / dark pools (US, FINRA, weekly). A template picks tiles with TILES:px2d,iv,chg,… (keys: px, px2d, chg, avat, vol30, r52, div, mcap, doc, fin, cons, pe, coin, iv, peers, eps, research, lend, ats).",
  ],
  async render(v) {
    const s = v.ctx.security!;
    // The shared security header (price, change, market state, freshness) from the bars loaded below: no second request.
    const hd = securityHeader(v, { sec: s, own: false });
    loading(v, "brapi / CVM");
    try {
      const [p, sec, docs] = await Promise.all([
        api<PricesV1>(`/api/prices/${s}`, { signal: v.signal }),
        api(`/api/security/${s}`, { signal: v.signal }).catch(() => null),
        api(`/api/docs/${s}`, { signal: v.signal }).catch(() => null),
      ]);
      const b = p.bars.filter((x): x is PriceBarV1 & { close: number } => x.close != null);
      hd.update(b.length ? { ...quoteFromBars(b)!, currency: sec?.security?.currency ?? p.security?.currency ?? null, source: p.sources.join(" + "),
                             ingested: p.ingested_at ?? null, stale: !!(p.metadata?.stale ?? p.stale_reason) } : null);
      if (b.length < 2) return emptyState(v, `Sem preços para ${s}`, `No prices for ${s}`, ["IMPORT"]);
      const last = b[b.length - 1], prev = b[b.length - 2];
      const chg = last.close / prev.close - 1;
      const vols = b.slice(-20).map((x: any) => x.volume ?? 0);
      const avat = vols.reduce((a: number, x: number) => a + x, 0) / vols.length;
      const rets = b.slice(-31).map((x: any, i: number, a: any[]) => (i ? Math.log(x.close / a[i - 1].close) : 0)).slice(1);
      const mean = rets.reduce((a: number, x: number) => a + x, 0) / rets.length;
      const vol30 = Math.sqrt(rets.reduce((a: number, x: number) => a + (x - mean) ** 2, 0) / (rets.length - 1)) * Math.sqrt(sec?.security?.days_per_year ?? 252);
      const q = sec?.quote ?? {};
      const hi52 = q.high52 ?? Math.max(...b.map((x: any) => x.high ?? x.close));
      const lo52 = q.low52 ?? Math.min(...b.map((x: any) => x.low ?? x.close));
      const yearAgo = new Date(Date.now() - 365 * 864e5).toISOString().slice(0, 10);
      const divs = (p.dividends ?? []).filter((d: any) => d.ex_date >= yearAgo);
      const dps = divs.reduce((a: number, d: any) => a + (d.rate ?? 0), 0);
      const lastDoc = docs?.items?.[0];
      const closes = b.slice(-60).map((x: any) => x.close);
      const dayRets = b.slice(-30).map((x: any, i: number, a: any[]) => (i ? x.close / a[i - 1].close - 1 : 0)).slice(1);
      const retBars = el("div", { style: { display: "flex", alignItems: "flex-end", height: "34px", gap: "1px" } },
        dayRets.map((r: number) => el("span", { style: { flex: "1", height: `${Math.min(100, Math.abs(r) * 1500)}%`, background: r >= 0 ? "var(--up)" : "var(--down)" } })));
      v.subtitle(sec?.security?.name ?? "");
      const cur = curSym(sec?.security?.currency);
      const equity = !sec?.coin;
      const late = equity ? gdLateTiles(v, s, cur) : {};
      // Every tile by key; null = nothing to show for this security (no consensus, no P/E, not a coin, not a US stock…).
      const make: Record<string, () => HTMLElement | null> = {
        px: () => tile(t("Preço", "Price"), "60D", num(last.close), "", sparkline(closes, 120, 34, "var(--chart-line)"), undefined, () => v.run(`${s} CHART`)),
        chg: () => tile("1D %Chg", "30D", `${chg > 0 ? "+" : ""}${pct(chg, 2)}`, signClass(chg), retBars),
        avat: () => tile("20D AVAT", "20D", big(avat), "", bars(vols)),
        vol30: () => tile(t("Volat. 30D", "30D Vol"), t("anual.", "ann."), pct(vol30, 1), "", sparkline(rets, 120, 34, "var(--accent)")),
        r52: () => tile(t("52s Máx/Mín", "52wk High/Low"), "52W", el("span", {}, el("span", { class: "up" }, num(hi52)), " / ", el("span", { class: "down" }, num(lo52))), "", rangeBar(lo52, hi52, last.close)),
        div: () => tile(t("Proventos 12m", "Dividends 12M"), "12M", `${cur} ${num(dps, 2)}`, "", null, `DY ${pct(dps / last.close, 2)} · ${divs.length} ${t("eventos", "events")}`, () => v.run(`${s} DIV`)),
        mcap: () => tile(t("Valor de mercado", "Market cap"), "", q.market_cap ? `${cur} ${big(q.market_cap)}` : "—", "", null, q.volume ? `Vol ${big(q.volume)}` : undefined, () => v.run(`${s} DESC`)),
        doc: () => tile(t("Último documento", "Latest filing"), sec?.security?.market === "US" ? "SEC" : "CVM", lastDoc ? date(lastDoc.delivered) : "—", "", null, lastDoc ? `${lastDoc.category}: ${lastDoc.subject}`.slice(0, 70) : undefined, () => v.run(`${s} CN`)),
        fin: () => tile(t("Demonstrações", "Financials"), "DFP", el("span", { class: "lbl" }, "FIN »"), "", null, t("DRE · Balanço · DFC", "IS · BS · CF"), () => v.run(`${s} FIN`)),
        cons: () => {
          if (!sec?.consensus) return null;
          const c = sec.consensus;
          const n = c.strongBuy + c.buy + c.hold + c.sell + c.strongSell;
          const score = n ? (c.strongBuy * 5 + c.buy * 4 + c.hold * 3 + c.sell * 2 + c.strongSell) / n : null;
          return tile(t("Consenso", "Consensus"), c.period?.slice(0, 7) ?? "", score ? num(score, 2) : "—", score && score >= 3.5 ? "up" : score && score < 2.5 ? "down" : "",
            null, `${c.strongBuy + c.buy} ${t("compra", "buy")} · ${c.hold} ${t("neutro", "hold")} · ${c.sell + c.strongSell} ${t("venda", "sell")}`, () => v.run(`${s} DESC`));
        },
        pe: () => (sec?.metrics?.pe != null ? tile("P/E", "TTM", num(sec.metrics.pe, 1), "", null, `EV/EBITDA ${sec.metrics.ev_ebitda != null ? num(sec.metrics.ev_ebitda, 1) : "—"} · Beta ${sec.metrics.beta != null ? num(sec.metrics.beta, 2) : "—"}`) : null),
        coin: () => (sec?.coin ? tile("Rank", "CoinGecko", `#${sec.coin.rank ?? "—"}`, "", null, `${t("cap.", "mcap")} ${big(sec.coin.mcap)} · ATH ${num(sec.coin.ath)}`) : null),
        ...late,
        ...(sec?.security?.market === "US" || /\.US$/i.test(s) ? {} : { ats: () => null }),
      };
      const chosen = gdChosen(v.ctx.tails, load<unknown>(GD_SAVED, null));
      // Options: tick a tile to show it (it joins at the end; untick and tick again to move one to the end), or go back to the
      // defaults. A TILES: tail (a template's panel) wins over the saved choice, so the menu then edits the tail instead.
      const byTail = v.ctx.tails.some((x) => x.toUpperCase().startsWith("TILES:"));
      const apply = (keys: string[]) => {
        if (byTail) return v.retail([...v.ctx.tails.filter((x) => !x.toUpperCase().startsWith("TILES:")), `TILES:${keys.join(",")}`]);
        save(GD_SAVED, keys);
        v.retail(v.ctx.tails);
      };
      (v.menu ?? v.tool).replaceChildren(menuAct(null, t("Opções", "Options"), () => [
        ...GD_TILES.map(([k, pt, en], i): MenuItem => ({ label: t(pt, en), checked: chosen.includes(k), ...(i ? {} : { head: t("BLOCOS", "TILES") }),
          run: () => apply(chosen.includes(k) ? chosen.filter((x) => x !== k) : [...chosen, k]) })),
        { label: t("Todos os blocos", "All tiles"), sep: true, run: () => apply(GD_TILES.map((g) => g[0])) },
        { label: t("Blocos padrão", "Default tiles"), run: () => { if (byTail) apply(gdChosen([], null)); else { save(GD_SAVED, null); v.retail(v.ctx.tails); } } },
      ], true));
      fill(v.body,
        // The security (ticker, market, name) is shown once, in the panel header; no hero repeating it here.
        el("div", { class: "tiles", style: { gridTemplateColumns: "repeat(auto-fill, minmax(150px, 1fr))", gap: "8px", padding: "8px var(--pad)" } },
          ...chosen.map((k) => make[k]?.() ?? null)));
      v.status({ source: p.sources.join(" + ") + " · CVM", event: last.date, ingested: p.ingested_at, badge: "fresh", badgeText: t("calculado", "computed") });
    } catch (e) {
      hd.update(null);
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ CN / NEWS
/** "16:05" for today, "27/10" otherwise (display time zone). */
function newsTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  const day = (x: Date) => new Intl.DateTimeFormat("en-CA", { timeZone: settings.tz }).format(x);
  const fmt = day(d) === day(new Date()) ? { hour: "2-digit", minute: "2-digit" } as const : { day: "2-digit", month: "2-digit" } as const;
  return new Intl.DateTimeFormat("pt-BR", { timeZone: settings.tz, ...fmt }).format(d);
}

const tickerChips = (v: View, tickers: string[]) =>
  tickers.length ? el("span", {}, ...tickers.slice(0, 3).map((tk) => el("a", { href: "#", class: "tkchip", "data-sec": tk, title: t(`Carregar ${tk} no grupo · botão direito: funções · arraste para outro painel`, `Load ${tk} into the group · right-click: functions · drag onto another panel`),
    onclick: (e: Event) => { e.preventDefault(); e.stopPropagation(); v.link(tk); } }, tk)), tickers.length > 3 ? el("span", { class: "muted" }, ` +${tickers.length - 3}`) : null) : null;

/** A Finnhub (US, crypto) or CVM IPE item as a feed row, in the Brazil feed's story shape, so every region shares
 *  one table. `raw` keeps the item (filings open in the document viewer from it). */
function flatRow(r: any, region: string): any {
  const doc = region === "DOCS";
  return { key: `${doc ? "doc" : "fh"}:${r.link || r.subject}`, title: r.subject || r.type || "", summary: null, region,
           kind: doc ? "oficial" : "imprensa", category: doc ? r.category : null, publisher: doc ? "CVM" : r.category || "Finnhub",
           tickers: doc && r.ticker ? [r.ticker] : [], topics: [], others: [], latest: r.time ?? r.delivered, url: r.link,
           alert: !!r.alert, raw: r };
}

/** "16:05" today, "27/10" otherwise; a bare date (CVM filings) shows as the day. */
const rowTime = (x: string | null | undefined) => (x && /^\d{4}-\d{2}-\d{2}$/.test(x) ? `${x.slice(8, 10)}/${x.slice(5, 7)}` : newsTime(x));

/** The feed: one row per story (first publication), other outlets as "+N"; AI relevance bars first. */
function storyTable(v: View, groups: any[], prefs: NewsPrefs) {
  const cols: Col<any>[] = [
    { key: "rel", label: t("Rel.", "Rel."), width: "40px", fmt: (_, g) => relBars(rated(verdictOf(g.key), prefs)), raw: (g) => rated(verdictOf(g.key), prefs)?.score ?? "" },
    { key: "title", label: t("Manchete", "Headline"), cls: () => "nws-h",
      fmt: (x, g) => el("span", {}, g.kind === "oficial" && g.category ? el("span", { class: "muted" }, `${g.category}: `) : null,
        ...headlineText(x, verdictOf(g.key), prefs),
        g.others.length ? el("span", { class: "also", title: g.others.map((o: any) => `${o.publisher}: ${o.title}`).join("\n") }, `  +${g.others.length}`) : null),
      title: (g) => [g.title, shownTr(verdictOf(g.key), prefs) ? `${t("Tradução", "Translation")}: ${shownTr(verdictOf(g.key), prefs)}` : "", g.summary,
                     rated(verdictOf(g.key), prefs)?.why ? `${t("Relevância", "Relevance")} ${verdictOf(g.key)!.score}/5 — ${verdictOf(g.key)!.why}` : "",
                     g.others.length ? `${t("Também em", "Also in")}: ${g.others.map((o: any) => o.publisher).join(", ")}` : ""].filter(Boolean).join("\n\n") },
    // Tickers wrap onto extra lines rather than being cut: the row grows, the headline keeps its "…".
    { key: "tickers", label: "Ticker", width: "72px", cls: () => "wrap", fmt: (x) => tickerChips(v, x), raw: (g) => g.tickers.join(" ") },
    { key: "topics", label: t("Tema", "Topic"), width: "96px", fmt: (x: string[]) => el("span", { class: "muted" }, x.slice(0, 2).map(topicName).join(", ")), raw: (g) => g.topics.join(" ") },
    { key: "publisher", label: t("Fonte", "Src"), width: "96px", cls: (_, g) => (g.kind === "oficial" ? "oficial" : "") },
    // Stories are ordered by their latest update (a new outlet picking it up bumps it), so show that time.
    { key: "latest", label: t("Hora", "Time"), width: "64px", num: true, fmt: (x) => rowTime(x), raw: (g) => g.latest,
      title: (g) => `${t("primeira publicação", "first published")} ${rowTime(g.published_at ?? g.collected_at ?? g.latest)} · ${g.publisher}` },
  ];
  // kit: false — a news feed keeps its order (the story reader follows the row by index)
  return el("div", { class: "nws-list" }, table(groups, cols, { numbered: true, fit: true, kit: false,
    rowClass: (g) => [g.alert ? "alert" : "", relClass(rated(verdictOf(g.key), prefs))].filter(Boolean).join(" "),
    // Regulator filings open in the in-terminal viewer; a story in the reader over the list (storyreader.ts).
    onRow: (g) => (g.raw && canView(g.url) ? openDoc(v, g.raw, () => v.retail(v.ctx.tails)) : openStory(v, groups, groups.indexOf(g), prefs)) }));
}

const TOPICS: Record<string, string> = {
  mercados: "Mercados", empresas: "Empresas", inflacao: "Inflação", juros: "Juros", cambio: "Câmbio", pib: "PIB", emprego: "Emprego",
  fiscal: "Fiscal", atividade: "Atividade", credito: "Crédito", regulacao: "Regulação",
};
const TOPICS_EN: Record<string, string> = {
  mercados: "Markets", empresas: "Companies", inflacao: "Inflation", juros: "Interest rates", cambio: "FX", pib: "GDP", emprego: "Jobs",
  fiscal: "Fiscal", atividade: "Activity", credito: "Credit", regulacao: "Regulation",
};
/** Topic label in the terminal language (the worker's ids are Portuguese). */
const topicName = (k: string): string => t(TOPICS[k] ?? k, TOPICS_EN[k] ?? TOPICS[k] ?? k);
/** Off-topic reasons the worker reports (news_filter.py), by terminal language. */
const OFF_REASONS: Record<string, [pt: string, en: string]> = {
  patrocinado: ["patrocinado", "sponsored"], esporte: ["esporte", "sports"], loteria: ["loteria", "lottery"],
  entretenimento: ["entretenimento", "entertainment"], "ciência e saúde": ["ciência e saúde", "science & health"],
  "estilo de vida": ["estilo de vida", "lifestyle"], carreira: ["carreira", "careers"], variedades: ["variedades", "miscellany"],
};
const offReason = (k: string): string => { const r = OFF_REASONS[k]; return r ? t(r[0], r[1]) : k; };

register({
  name: "CN",
  title: ["Notícias da companhia", "Company news"],
  needsSecurity: true,
  usage: "<TICKER> CN",
  help: [
    "Notícias e documentos da companhia: manchetes da imprensa e dos órgãos oficiais que citam o ticker (feed Brasil, agrupado por fato) junto com os documentos IPE da CVM (fatos relevantes em vermelho). Para EUA: notícias Finnhub + documentos da SEC. Clique ou número + Enter abre a matéria.",
    "Company news and filings: press and official headlines mentioning the ticker (Brazil feed, grouped by story) together with CVM IPE filings (material facts in red). US: Finnhub news + SEC filings. Click or number + Enter opens the story.",
  ],
  async render(v) {
    const s = v.ctx.security!;
    loading(v, "CVM + feed");
    try {
      const br = !s.includes(".");
      const [docs, news] = await Promise.all([
        api(`/api/docs/${s}`, { signal: v.signal }).catch(() => ({ items: [] })),
        br ? api(`/api/news?ticker=${encodeURIComponent(s)}&hours=720`, { signal: v.signal }).catch(() => ({ groups: [] })) : Promise.resolve({ groups: [] }),
      ]);
      const items = [
        ...docs.items.map((x: any) => ({ when: x.time ?? x.delivered, title: x.subject || x.type, src: x.src ?? (br ? "CVM" : "SEC"), category: x.category,
                                         link: x.link, alert: x.alert ?? x.category === "Fato Relevante", delivered: x.delivered, reference: x.reference,
                                         version: x.version, subject: x.subject || x.type })),
        ...news.groups.map((g: any) => ({ when: g.published_at ?? g.collected_at, title: g.title, src: g.publisher, category: null, link: g.url, alert: g.alert,
                                          others: g.others, story: g })),
      ].sort((a, b) => String(b.when).localeCompare(String(a.when)));
      if (!items.length) return emptyState(v, "Sem notícias no período", "No news in this period");
      const cols: Col<any>[] = [
        { key: "title", label: t("Manchete", "Headline"), fmt: (x, r) => el("span", {}, r.category ? el("span", { class: "muted" }, `${r.alert ? "*" : ""}${r.category}: `) : null, x,
            r.others?.length ? el("span", { class: "also" }, `  +${r.others.length}`) : null),
          title: (r) => `${r.category ? `${r.category}: ` : ""}${r.title ?? ""}` },
        { key: "src", label: t("Fonte", "Src"), width: "110px" },
        { key: "when", label: t("Data", "Date"), width: "92px", num: true, fmt: (x) => newsTime(x) },
      ];
      fill(v.body, table(items, cols, { numbered: true, fit: true, kit: false, rowClass: (r) => (r.alert ? "alert" : ""),
        onRow: (r) => r.story?.brapi_id ? openStory(v, news.groups, news.groups.indexOf(r.story), newsPrefs())
          : (canView(r.link) ? openDoc(v, r, () => v.retail(v.ctx.tails)) : r.link && window.open(r.link, "_blank", "noopener")) }));
      v.setExport(() => tableExport(`${s}_noticias`, items, cols));
      v.status({ source: br ? (news.source_used === "brapi" ? "CVM IPE + brapi" : "CVM IPE + feed Brasil") : "SEC + Finnhub", base: news.brapi_error, badge: "fresh", badgeText: `${items.length}` });
    } catch (e) {
      showError(v, e);
    }
  },
});

// NEWS tails: regions (BR, US, CRYPTO, DOCS; none = BR), OFICIAL or IMPRENSA, T:<topic> and P:<outlet> (several of
// each = any of them), FONTES, and one Q:<term> per search term ("_" stands for a space, "|" for "or"). Regions,
// kinds, topics and outlets are multiple choices in Opções. A feed ("Criar feed") is a named panel tab holding such tails.
const NEWS_REGIONS: [id: string, pt: string, en: string][] = [
  ["BR", "Brasil", "Brazil"], ["US", "EUA", "US"], ["CRYPTO", "Cripto", "Crypto"],
  ["GLOBAL", "Cobertura global (GDELT)", "Global coverage (GDELT)"], ["DOCS", "Docs CVM", "CVM filings"],
];
const REGION_IDS = NEWS_REGIONS.map(([r]) => r);
const KINDS: [id: string, pt: string, en: string][] = [["oficial", "Oficiais", "Official"], ["imprensa", "Imprensa", "Press"]];
const qTail = (word: string) => (word.trim() ? `Q:${word.trim().replace(/\s*\|\s*/g, "|").replace(/\s+/g, "_")}` : "");
const qLabel = (term: string) => term.replace(/_/g, " ").replace(/\|/g, " | ");
/** The "AI" mark: two sparkles (coloured by news.css from the tokens). */
const SPARK = '<svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true" focusable="false">'
  + '<path d="M6.4 3.2 7.5 6.5 10.8 7.6 7.5 8.7 6.4 12 5.3 8.7 2 7.6 5.3 6.5Z"/><path d="M11.6 2.2 12.1 3.7 13.6 4.2 12.1 4.7 11.6 6.2 11.1 4.7 9.6 4.2 11.1 3.7Z"/></svg>';
/** Opções menus are multiple choice: picking an item re-renders the panel, and this reopens the menu on the new
 *  render of the same panel, so the user keeps ticking. */
let newsMenuAgain: { panel: number; menu: "opts" | "topic" | "pub" } | null = null;

register({
  name: "NEWS",
  title: ["Notícias do mercado", "Market news"],
  aliases: ["N"],
  tails: ["BR", "US", "CRYPTO", "GLOBAL", "DOCS", "OFICIAL", "IMPRENSA", "FONTES"],
  usage: "NEWS [BR] [US] [CRYPTO] [GLOBAL] [DOCS] [FONTES] [OFICIAL|IMPRENSA] [Q:termo]",
  help: [
    "Brasil: releases oficiais (IBGE, BCB — incluindo comunicados e atas do Copom em vermelho —, CVM) e manchetes de 11 veículos por RSS, coletados a cada 5–15 min. Conteúdo patrocinado, esporte, loteria, entretenimento, ciência/saúde, estilo de vida, carreira e variedades ficam fora (filtro de tema do Soar). Matérias sobre o mesmo fato são agrupadas: a primeira publicação aparece e '+N' mostra os outros veículos. Temas e tickers por dicionário; clique no ticker para carregá-lo no grupo. Só título, link e lead — a matéria abre no site do veículo. EUA/Cripto: Finnhub. Docs CVM: documentos IPE. Opções: escolha várias regiões (aparecem juntas, por hora), tipos, temas e fontes — o menu fica aberto enquanto você marca; tipo, tema e fonte filtram o feed Brasil. Barra de busca: busca nas manchetes (Enter adiciona um termo; use | para OU) e os filtros ativos (× remove). Criar feed: abre a busca atual numa aba nova com nome (a engrenagem da aba renomeia ou limpa o feed). IA (Claude Haiku 5.5, effort médio, requer ANTHROPIC_API_KEY): cada manchete recebe relevância de 1 a 5 (barras; 4–5 em negrito, 5 em vermelho) e tradução ('Tradução:') só quando está em outro idioma que o do terminal — o idioma é conferido antes, sem reescrever manchetes que já estão em português; ordenar por relevância e ocultar as pouco relevantes ficam em Opções. Resumo IA: resumo por tema das manchetes das últimas 24 h deste feed.",
    "Brazil: official releases (IBGE, BCB — Copom statements and minutes in red —, CVM) and headlines from 11 outlets via RSS, polled every 5–15 min. Sponsored, sports, lottery, entertainment, science/health, lifestyle, careers and miscellany are filtered out (Soar topic filter). Stories about the same event are grouped: the first publication shows and '+N' lists the other outlets. Topics and tickers by dictionary; click a ticker to load it into the group. Title, link and lead only — the story opens on the outlet's site. US/Crypto: Finnhub. CVM Docs: IPE filings. Options: pick several regions (shown together, by time), kinds, topics and outlets — the menu stays open while you tick; kind, topic and outlet filter the Brazil feed. Search bar: search the headlines (Enter adds a term; | means or) and the active filters (× removes). Create feed: opens the current search in a new named tab (the tab's gear renames or clears the feed). AI (Claude Haiku 5.5, medium effort, needs ANTHROPIC_API_KEY): each headline gets a 1–5 relevance (bars; 4–5 in bold, 5 in red) and a translation ('Translation:') only when it is in another language than the terminal's — the language is checked first, and headlines already in English are never rewritten; sorting by relevance and hiding minor stories are in Options. AI summary: a by-theme summary of this feed's last 24 h of headlines.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const regions = REGION_IDS.filter((r) => tails.includes(r));
    if (!regions.length) regions.push("BR");
    const hasBR = regions.includes("BR");
    const kinds = KINDS.map(([k]) => k).filter((k) => tails.includes(k.toUpperCase()));
    const topics = tails.filter((x) => x.startsWith("T:")).map((x) => x.slice(2).toLowerCase());
    const pubs = tails.filter((x) => x.startsWith("P:")).map((x) => x.slice(2).replace(/_/g, " "));
    const qTails = tails.filter((x) => x.startsWith("Q:") && x.length > 2);
    const q = qTails.map((x) => x.slice(2)).join(";");
    const showSources = hasBR && tails.includes("FONTES");
    const prefs = newsPrefs();
    const again = newsMenuAgain?.panel === v.panelId ? newsMenuAgain.menu : null;
    newsMenuAgain = null;
    const set = (drop: (x: string) => boolean, add?: string) =>
      v.retail([...tails.filter((x) => !drop(x) && x !== add), ...(add ? [add] : [])]);
    /** Re-render with `next` and reopen `menu` (multiple choice). */
    const tick = (menu: "opts" | "topic" | "pub", next: string[]) => { newsMenuAgain = { panel: v.panelId, menu }; v.retail(next); };
    const withRegions = (rs: string[]) => [...(rs.length === 1 && rs[0] === "BR" ? [] : REGION_IDS.filter((r) => rs.includes(r))),
                                           ...tails.filter((x) => !REGION_IDS.includes(x))];
    const toggleRegion = (r: string) => {
      const next = regions.includes(r) ? regions.filter((x) => x !== r) : [...regions, r];
      tick("opts", next.length ? withRegions(next) : tails); // at least one region stays
    };
    // No kind tail = both kinds; unticking one leaves the other; unticking the last brings both back.
    const kindOn = (k: string) => !kinds.length || kinds.includes(k);
    const toggleKind = (k: string) => {
      const on = KINDS.map(([x]) => x).filter((x) => (x === k ? !kindOn(x) : kindOn(x)));
      tick("opts", [...tails.filter((x) => x !== "OFICIAL" && x !== "IMPRENSA" && !x.startsWith("P:")), ...(on.length === 1 ? [on[0].toUpperCase()] : [])]);
    };
    const toggleTail = (menu: "topic" | "pub", tail: string) => tick(menu, tails.includes(tail) ? tails.filter((x) => x !== tail) : [...tails, tail]);
    const pubTail = (p: string) => `P:${p.toUpperCase().replace(/ /g, "_")}`;
    let feed: any = null; // latest Brazil feed response (its topics and outlets fill the Opções menus)

    // ---- menu row: Criar feed | Opções ▾ | Abrir busca
    const input = el("input", { class: "nws-q", spellcheck: "false", "aria-label": t("Buscar nas manchetes", "Search the headlines"),
                                placeholder: t("Buscar nas manchetes… (Enter adiciona; | = ou)", "Search the headlines… (Enter adds; | = or)") }) as HTMLInputElement;
    const createFeed = () => {
      const name = prompt(t("Nome do novo feed (aparece na aba):", "New feed name (shown on its tab):"))?.trim();
      if (!name) return;
      const words = prompt(t("Termos da busca, separados por vírgula (| = ou; ex.: dólar|câmbio, Copom). Vazio = sem busca.",
                             "Search terms, comma-separated (| = or; e.g. dollar|FX, Fed). Empty = no search."), qTails.map((x) => qLabel(x.slice(2))).join(", "));
      if (words == null) return;
      const ctx = { fn: "NEWS", tails: [...tails.filter((x) => !x.startsWith("Q:") && x !== "FONTES"), ...words.split(",").map(qTail).filter(Boolean)] };
      if (v.newTab) v.newTab(ctx, name);
      else v.retail(ctx.tails);
    };
    const pref = (p: Partial<NewsPrefs>) => { saveNewsPrefs(p); tick("opts", tails); };
    const optsBtn = el("button", { type: "button", class: "nws-mi", onclick: () => openMenu(optsBtn, optionItems(), { plain: true }) },
      t("Opções", "Options"), el("span", { class: "nws-caret" }, "▾"));
    // A menu item runs on mousedown, and that same mousedown then reaches the document handler that closes menus:
    // the next menu opens after it.
    const nextMenu = (items: () => MenuItem[]) => setTimeout(() => { if (!v.signal.aborted) openMenu(optsBtn, items(), { plain: true }); });
    const summary = (ids: string[], name: (x: string) => string, all: string) =>
      ids.length ? ids.slice(0, 2).map(name).join(", ") + (ids.length > 2 ? ` +${ids.length - 2}` : "") : all;
    const pubName = (p: string) => feed?.publishers?.find((x: string) => x.toUpperCase() === p.toUpperCase()) ?? p;
    const optionItems = (): MenuItem[] => [
      ...NEWS_REGIONS.map(([r, pt, en], i) => ({ label: t(pt, en), checked: regions.includes(r), ...(i ? {} : { head: t("Regiões", "Regions") }),
                                                  run: () => toggleRegion(r) })),
      ...(hasBR ? [
        ...KINDS.map(([k, pt, en], i) => ({ label: t(pt, en), checked: kindOn(k), ...(i ? {} : { head: t("Tipo (Brasil)", "Kind (Brazil)"), sep: true }),
                                            run: () => toggleKind(k) })),
        { label: `${t("Temas", "Topics")}: ${summary(topics, topicName, t("todos", "all"))} …`, sep: true, run: () => nextMenu(topicItems) },
        { label: `${t("Fontes", "Outlets")}: ${summary(pubs, pubName, t("todas", "all"))} …`, run: () => nextMenu(pubItems) },
      ] : []),
      // Translation and rating are separate switches (one model call serves both); the sort works with neither.
      { label: t("Traduzir manchetes em outro idioma para o português (IA)", "Translate headlines in other languages into English (AI)"), checked: prefs.translate,
        head: t("Inteligência artificial (Claude Haiku 5.5)", "Artificial intelligence (Claude Haiku 5.5)"), sep: true, run: () => pref({ translate: !prefs.translate }) },
      { label: t("Classificar a relevância (IA)", "Rate relevance (AI)"), checked: prefs.rate, run: () => pref({ rate: !prefs.rate }) },
      { label: t("Ordenar por relevância", "Sort by relevance"), checked: prefs.sort === "rel", head: t("Ordem", "Order"), sep: true,
        run: () => pref({ sort: prefs.sort === "rel" ? "time" : "rel" }) },
      { label: t("Só as relevantes (4–5)", "Relevant only (4–5)"), checked: prefs.rate && prefs.min >= 4, disabled: !prefs.rate, run: () => pref({ min: prefs.min >= 4 ? 0 : 4 }) },
      ...(hasBR ? [
        { label: t("Fontes do feed…", "Feed sources…"), checked: showSources, head: "Feed", sep: true, run: () => set((x) => x === "FONTES", showSources ? undefined : "FONTES") },
      ] : []),
    ];
    const topicItems = (): MenuItem[] => [
      { label: t("Todos os temas", "All topics"), checked: !topics.length, head: t("Temas (Brasil)", "Topics (Brazil)"), run: () => tick("topic", tails.filter((x) => !x.startsWith("T:"))) },
      ...(feed?.topics ?? []).map((tp: any) => ({ label: `${TOPICS[tp.id] ? topicName(tp.id) : tp.label} (${tp.stories})`, checked: topics.includes(tp.id), run: () => toggleTail("topic", `T:${tp.id.toUpperCase()}`) })),
      { label: t("◂ Opções", "◂ Options"), sep: true, run: () => nextMenu(optionItems) },
    ];
    // The tail is stored upper-case (P:G1, P:MONEY_TIMES): match outlet names case-insensitively.
    const pubItems = (): MenuItem[] => [
      { label: t("Todas as fontes", "All sources"), checked: !pubs.length, head: t("Fontes (Brasil)", "Outlets (Brazil)"), run: () => tick("pub", tails.filter((x) => !x.startsWith("P:"))) },
      ...(feed?.publishers ?? []).map((p: string) => ({ label: p, checked: pubs.some((x) => x.toUpperCase() === p.toUpperCase()), run: () => toggleTail("pub", pubTail(p)) })),
      { label: t("◂ Opções", "◂ Options"), sep: true, run: () => nextMenu(optionItems) },
    ];
    (v.menu ?? v.tool).replaceChildren(
      el("button", { type: "button", class: "nws-mi", title: t("Abrir a busca atual numa aba nova, com nome", "Open the current search in a new named tab"), onclick: createFeed }, t("Criar feed", "Create feed")),
      optsBtn,
      el("button", { type: "button", class: "nws-mi", title: t("Buscar nas manchetes", "Search the headlines"), onclick: () => input.focus() }, t("Abrir busca", "Open search")),
      hasBR ? el("button", { type: "button", class: "nws-mi", title: t("Aceleração de cobertura por ativo, temas repetidos e eventos multifonte (NSIG)", "Coverage acceleration by security, repeated themes and multi-source events (NSIG)"), onclick: () => v.run("NSIG") }, t("Sinais", "Signals")) : "");
    v.tabGear?.((anchor) => openMenu(anchor, [
      { label: t("Renomear feed…", "Rename feed…"), run: () => v.renameTab?.() },
      { label: t("Editar a busca", "Edit the search"), run: () => input.focus() },
      { label: t("Salvar como novo feed…", "Save as a new feed…"), run: createFeed },
      { label: t("Limpar busca e filtros", "Clear search and filters"), sep: true, run: () => v.retail(withRegions(regions).filter((x) => REGION_IDS.includes(x))) },
    ], { plain: true }), t("Configurar este feed", "Set up this feed"));
    if (again === "opts") requestAnimationFrame(() => { if (!v.signal.aborted) openMenu(optsBtn, optionItems(), { plain: true }); });
    // Right-click on the tab or the header: the menu row's actions and every option.
    v.tabMenu?.(() => [
      { label: t("Criar feed…", "Create feed…"), run: () => setTimeout(createFeed) },
      { label: t("Abrir busca", "Open search"), run: () => setTimeout(() => input.focus()) },
      ...(hasBR ? [{ label: t("✦ Resumo IA", "✦ AI summary"), run: () => newsBrief(v, undefined, false, q || undefined) },
                   { label: t("Sinais de notícias (NSIG)", "News signals (NSIG)"), run: () => v.run("NSIG") }] : []),
      ...optionItems().map((it, i) => (i ? it : { ...it, sep: true })),
    ]);

    // ---- search bar: active filters and search terms as tokens (× removes), then the search field
    const token = (label: string, drop: () => void) => el("span", { class: "nws-tok" }, label,
      el("button", { type: "button", class: "nws-x", title: t("Remover", "Remove"), "aria-label": t(`Remover ${label}`, `Remove ${label}`), onclick: drop }, "×"));
    const tokens = [
      ...(regions.length === 1 && hasBR ? [] : regions.map((r) => {
        const [, pt, en] = NEWS_REGIONS.find(([x]) => x === r)!;
        return token(t(pt, en), () => v.retail(withRegions(regions.length > 1 ? regions.filter((x) => x !== r) : ["BR"])));
      })),
      ...(hasBR ? KINDS.filter(([k]) => kinds.length === 1 && kinds[0] === k).map(([, pt, en]) =>
        token(t(pt, en), () => set((x) => x === "OFICIAL" || x === "IMPRENSA" || x.startsWith("P:")))) : []),
      ...(hasBR ? topics.map((tp) => token(topicName(tp), () => set((x) => x === `T:${tp.toUpperCase()}`))) : []),
      ...(hasBR ? pubs.map((p) => token(p, () => set((x) => x === pubTail(p)))) : []),
      ...qTails.map((qt) => token(qLabel(qt.slice(2)), () => set((x) => x === qt))),
    ];
    input.addEventListener("keydown", (e) => {
      e.stopPropagation(); // typing here never reaches the panel's or the terminal's keys
      if (e.key === "Enter" && input.value.trim()) {
        e.preventDefault();
        set(() => false, qTail(input.value));
      } else if (e.key === "Backspace" && !input.value && qTails.length) {
        set((x) => x === qTails[qTails.length - 1]);
      } else if (e.key === "Escape") input.blur();
    });
    const portfolio = v.ctx.tails.includes("PORT");
    const newsFilter = (key: string, label: string, values: string[]) => {
      const head = key + "=";
      const current = v.ctx.tails.find((x) => x.startsWith(head))?.slice(head.length).toLowerCase() ?? "";
      return el("select", { class: "field", "aria-label": label,
        onchange: (e: Event) => {
          const value = (e.currentTarget as HTMLSelectElement).value;
          v.retail([...v.ctx.tails.filter((x) => !x.startsWith(head)), ...(value ? [head + value.toUpperCase()] : [])]);
        } }, el("option", { value: "" }, label),
        ...values.map((x) => el("option", { value: x, selected: x === current }, x)));
    };
    const newsParam = (key: string) => v.ctx.tails.find((x) => x.startsWith(key + "="))?.split("=")[1].toLowerCase();
    const aiSt = el("span", { class: "nws-aist" });
    const HINT_KEY = "pbb.news.keyhint.dismissed";
    const hintGone = () => { try { return localStorage.getItem(HINT_KEY) === "1"; } catch { return false; } };
    const paintAi = () => {
      const noKey = aiWanted(prefs) && !!aiState.disabled;
      aiSt.classList.toggle("off", !aiWanted(prefs) || !!aiState.error);
      aiSt.title = `${t("Cada manchete é classificada uma vez por Claude Haiku 5.5 (effort médio); só as que estão em outro idioma são traduzidas; custo nesta sessão", "Each headline is rated once by Claude Haiku 5.5 (medium effort); only those in another language are translated; cost this session")} US$ ${aiState.cost.toFixed(4)}`;
      aiSt.classList.toggle("busy", !!aiState.pending && aiWanted(prefs) && !noKey);
      if (noKey) {
        // A hint, not a permanent warning: the text opens SOURCES, the × hides it for good (remembered per browser).
        if (hintGone()) { aiSt.replaceChildren(); aiSt.title = ""; return; }
        aiSt.replaceChildren(
          aiKeyCard({ compact: true }),
          el("button", { type: "button", class: "nws-aix", title: t("Dispensar esta dica", "Dismiss this hint"), "aria-label": t("Dispensar", "Dismiss"),
                         onclick: () => { try { localStorage.setItem(HINT_KEY, "1"); } catch { /* storage unavailable: hidden for this view only */ } aiSt.replaceChildren(); aiSt.title = ""; } }, "×"));
        return;
      }
      aiSt.textContent = !aiWanted(prefs) ? t("IA desligada (Opções)", "AI off (Options)")
        : aiState.error ? `IA: ${aiState.error}`
        : `${prefs.rate && prefs.translate ? t("Relevância e tradução", "Relevance and translation") : prefs.rate ? t("Relevância", "Relevance") : t("Tradução", "Translation")}: Claude Haiku 5.5 · ${ratedNow()} ${t("analisadas", "checked")}`
          + (aiState.pending ? ` · ${t(`analisando ${aiState.pending}…`, `checking ${aiState.pending}…`)}` : "");
    };
    // One row as on the reference: the News tab, AI summary, the search field (filter tokens + input), the AI status.
    v.tool.replaceChildren(
      el("span", { class: "seg nws-tabs" }, el("button", { type: "button", class: "on", "aria-pressed": "true", tabindex: "-1" }, t("Notícias", "News"))),
      hasBR ? el("button", { type: "button", class: "btn nws-ai", onclick: () => newsBrief(v, undefined, false, q || undefined),
        title: t("Resumo por IA das manchetes das últimas 24 h do feed Brasil, por tema, com links", "AI summary of the Brazil feed's last 24 h of headlines, by theme, with links") },
        (() => { const s = el("span", { class: "nws-spark" }); s.innerHTML = SPARK; return s; })(), t("Resumo IA", "AI summary")) : "",
      el("div", { class: "nws-search", onclick: (e: Event) => { if (e.target === e.currentTarget) input.focus(); } }, ...tokens, input),
      ...(hasBR ? [
        el("button", { class: "chip", "aria-pressed": String(portfolio),
          onclick: () => v.retail(portfolio ? v.ctx.tails.filter((x) => x !== "PORT") : [...v.ctx.tails, "PORT"]) }, t("Carteira", "Portfolio")),
        newsFilter("EVENT", t("Tipo de evento", "Event type"), "earnings dividends guidance mna financing buyback rating analyst management legal_regulatory operations market_move macro other".split(" ")),
        newsFilter("SENT", t("Sentimento", "Sentiment"), ["positive", "neutral", "negative", "mixed"]),
        newsFilter("IMPORTANCE", t("Importância mínima", "Minimum importance"), ["1", "2", "3", "4", "5"]),
      ] : []),
      aiSt);
    paintAi();
    const keepScroll = (draw: () => void) => { const s = v.body.scrollTop; draw(); v.body.scrollTop = s; };
    const regionLabel = (r: string) => { const [, pt, en] = NEWS_REGIONS.find(([x]) => x === r)!; return t(pt, en); };
    loading(v, regions.map(regionLabel).join(" + "));

    // Every region is fetched each minute (the worker caches Finnhub and the CVM file); rows from several regions
    // merge into one list by time.
    const fetchRegion = (r: string) => (r === "BR"
      ? api(`/api/news?${qs({ kind: kinds.length === 1 ? kinds[0] : "", topic: topics.join(","), publisher: pubs.join(","), q,
          scope: portfolio ? "portfolio" : undefined, eventTypes: newsParam("EVENT"),
          sentiment: newsParam("SENT"), minImportance: newsParam("IMPORTANCE") })}`, { signal: v.signal })
      : api(`/api/news?${qs({ limit: 200, region: r, q })}`, { signal: v.signal }));
    const paint = async (first: boolean) => {
      const got = await Promise.all(regions.map((r) => fetchRegion(r).then((d) => ({ r, d }), (e) => ({ r, e }))));
      if (v.signal.aborted) return;
      const ok = got.filter((x): x is { r: string; d: any } => "d" in x);
      const failed = got.filter((x): x is { r: string; e: any } => "e" in x);
      if (!ok.length) return first ? showError(v, failed[0].e) : undefined;
      const br = ok.find((x) => x.r === "BR")?.d;
      if (br) {
        feed = br;
        if (br.brapi_error) aiSt.title = br.brapi_error;
      }
      const all = ok.flatMap(({ r, d }) => (r === "BR" ? d.groups.map((g: any) => ({ ...g, region: r })) : d.items.map((x: any) => flatRow(x, r))));
      if (ok.length > 1) all.sort((a: any, b: any) => (Date.parse(b.latest) || 0) - (Date.parse(a.latest) || 0));
      const draw = () => {
        if (showSources && br) return fill(v.body, sourcesTable(v, br.sources ?? []));
        const rows = arrange(all, (g: any) => g.key, prefs, storyWeight);
        if (portfolio) rows.sort((a: any, b: any) => (b.importance ?? Number(!!b.alert)) - (a.importance ?? Number(!!a.alert)));
        fill(v.body, rows.length ? storyTable(v, rows, prefs)
          : el("div", { class: "empty" }, all.length ? t("Nenhuma notícia relevante (4–5) agora — veja Opções.", "No relevant (4–5) news right now — see Options.")
            : t("Nenhuma notícia com esses filtros (a primeira coleta leva ~1 min).", "No news with these filters (the first poll takes ~1 min).")));
        v.setExport(() => ({ name: "noticias", header: ["hora", "regiao", "fonte", "manchete", "traducao", "relevancia", "tickers", "temas", "url", "tambem_em"],
          rows: rows.map((g: any) => [g.published_at ?? g.collected_at ?? g.latest, g.region, g.publisher, g.title, shownTr(verdictOf(g.key), prefs), rated(verdictOf(g.key), prefs)?.score ?? "",
                                      g.tickers.join(" "), g.topics.join(" "), g.url, g.others.map((o: any) => o.publisher).join(" ")]) }));
      };
      first ? draw() : keepScroll(draw);
      const hiddenTotal = br ? Object.values((br.hidden ?? {}) as Record<string, number>).reduce((a, n) => a + n, 0) : 0;
      const newsTab = v.tool.querySelector(".nws-tabs button");
      if (newsTab) newsTab.setAttribute("title", br && hiddenTotal
        ? `${t("Fora do tema", "Off-topic")}: ${Object.entries(br.hidden as Record<string, number>).map(([k, n]) => `${offReason(k)} ${n}`).join(", ")}` : "");
      const counts = ok.map(({ r, d }) => `${regionLabel(r)} ${r === "BR" ? d.total_groups : d.items.length}`);
      v.status({ source: [...new Set([br?.source_used === "brapi" ? "brapi" : br ? t(`${br.sources.filter((s: any) => s.enabled).length} fontes`, `${br.sources.filter((s: any) => s.enabled).length} sources`) : "",
                          ...ok.filter((x) => x.r !== "BR").map((x) => (x.r === "DOCS" ? "CVM IPE" : x.r === "GLOBAL" ? "GDELT" : "Finnhub"))])].filter(Boolean).join(" + "),
                 base: [regions.length > 1 ? counts.join(" · ") : br ? `${br.total_groups} ${t("notícias", "stories")} · ${Array.isArray(br.items) ? br.items.length : br.items} ${t("matérias", "items")}` : `${all.length} ${t("notícias", "stories")}`,
                        br ? `${hiddenTotal} ${t("fora do tema", "off-topic")}` : "",
                        br?.brapi_error,
                        ...failed.map((x) => `${regionLabel(x.r)}: ${t("erro", "error")} — ${String(x.e?.message ?? x.e)}`)].filter(Boolean).join(" · "),
                 badge: failed.length ? "stale" : "fresh", badgeText: t("ao vivo", "live") });
      if (first && (again === "topic" || again === "pub")) openMenu(optsBtn, again === "topic" ? topicItems() : pubItems(), { plain: true });
      if (!showSources && aiWanted(prefs)) {
        // In display order, so the rows on screen are checked (and translated) first — but every row: with
        // "relevant only" (min) the unrated rows are hidden and still need rating to ever show up.
        rankItems(arrange(all, (g: any) => g.key, { ...prefs, min: 0 }, storyWeight).map((g: any) => ({ id: g.key, title: g.title, summary: g.summary, source: g.publisher })),
                  v.signal, () => { paintAi(); keepScroll(draw); }, () => { if (!v.signal.aborted) paintAi(); })
          .then(() => { if (!v.signal.aborted) paintAi(); });
      }
    };
    await paint(true);
    v.every(60_000, () => paint(false));
  },
});

function sourcesTable(v: View, sources: any[]) {
  const cols: Col<any>[] = [
    { key: "enabled", label: t("Ativa", "On"), fmt: (on, s) => {
        const cb = el("input", { type: "checkbox", checked: on, title: t("Ligar/desligar a fonte", "Turn source on/off") }) as HTMLInputElement;
        cb.addEventListener("click", (e) => e.stopPropagation());
        cb.addEventListener("change", async () => { await post(`/api/news/sources/${s.id}`, { enabled: cb.checked }); v.retail(v.ctx.tails); });
        return cb;
      } },
    { key: "publisher", label: t("Fonte", "Source") },
    { key: "name", label: t("Feed", "Feed") },
    { key: "kind", label: t("Tipo", "Kind") },
    { key: "poll_minutes", label: t("Intervalo", "Every"), num: true, fmt: (x) => `${x} min` },
    { key: "last_count", label: t("Itens", "Items"), num: true },
    { key: "last_ok", label: t("Última coleta OK", "Last OK"), fmt: (x) => (x ? newsTime(x) : "—") },
    { key: "last_error", label: t("Erro", "Error"), cls: () => "down" },
    { key: "licence", label: t("Termos", "Terms"), cls: () => "muted" },
  ];
  return el("div", {},
    el("div", { class: "form" }, el("button", { class: "btn primary", onclick: async () => {
      toast(t("Consultando todas as fontes…", "Polling all sources…"));
      const r = await post("/api/news/poll", {});
      toast(t(`${r.new} novas · ${r.clustered} agrupadas · ${r.off_topic} fora do tema`, `${r.new} new · ${r.clustered} grouped · ${r.off_topic} off-topic`));
      v.retail(v.ctx.tails);
    } }, t("Coletar agora", "Poll now"))),
    table(sources, cols));
}

// ------------------------------------------------------------------ CRYPTO (market monitor)
register({
  name: "CRYPTO",
  title: ["Monitor cripto", "Crypto monitor"],
  tails: ["USD", "BRL", "EUR"],
  aliases: ["CRYP"],
  usage: "CRYPTO [USD|BRL|EUR]",
  help: [
    "As maiores criptomoedas por valor de mercado (CoinGecko): preço, variação 1h/24h/7d/30d/1a em células coloridas, valor de mercado, volume, distância da máxima histórica e minigráfico de 7 dias. Cabeçalho com valor de mercado total e dominância do BTC. Clique ou número + Enter carrega a moeda no grupo. Atualiza a cada 2 min.",
    "Largest cryptocurrencies by market cap (CoinGecko): price, 1h/24h/7d/30d/1y change as heat cells, market cap, volume, distance from all-time high and a 7-day sparkline. Header with total market cap and BTC dominance. Click or number + Enter loads the coin into the group. Refreshes every 2 min.",
  ],
  async render(v) {
    const vs = ["BRL", "EUR"].find((x) => v.ctx.tails.includes(x)) ?? "USD";
    v.tool.replaceChildren(el("span", { class: "seg", role: "group", "aria-label": t("Moeda de cotação", "Quote currency") }, ...["USD", "BRL", "EUR"].map((c) =>
      el("button", { type: "button", class: c === vs ? "on" : "", "aria-pressed": String(c === vs), onclick: () => v.retail(c === "USD" ? [] : [c]) }, c))));
    const paint = async (first: boolean) => {
      if (first) loading(v, "CoinGecko");
      try {
        const d = await api(`/api/crypto/markets?vs=${vs}&n=100`, { signal: v.signal });
        const g = d.global;
        const cols: Col<any>[] = [
          { key: "symbol", label: t("Moeda", "Coin") },
          { key: "spark", label: "7D", fmt: (s) => (s?.length ? sparkline(s, 64, 14, "var(--chart-line)") : null), raw: () => null },
          { key: "price", label: `${t("Preço", "Price")} ${vs}`, num: true, fmt: (x) => (x == null ? "—" : num(x, x < 1 ? 6 : 2)) },
          { key: "r1h", label: "%1H", num: true, fmt: pctSigned, heat: true },
          { key: "r24h", label: "%24H", num: true, fmt: pctSigned, heat: true },
          { key: "r7d", label: "%7D", num: true, fmt: pctSigned, heat: true },
          { key: "r30d", label: "%30D", num: true, fmt: pctSigned, heat: true },
          { key: "r1y", label: "%1A", num: true, fmt: pctSigned, heat: true },
          { key: "mcap", label: t("Val. mercado", "Mkt cap"), num: true, fmt: (x) => big(x) },
          { key: "volume", label: "Vol 24h", num: true, fmt: (x) => big(x) },
          { key: "ath_chg", label: t("vs máx.", "vs ATH"), num: true, fmt: (x) => pctSigned(x), cls: (x) => signClass(x) },
          { key: "name", label: t("Nome", "Name") },
        ];
        fill(v.body,
          el("div", { class: "chips", style: { padding: "4px 6px" } },
            el("span", { class: "covchip" }, `${t("Cap. total", "Total mcap")} US$ ${big(g.total_mcap_usd)}`),
            el("span", { class: `covchip ${signClass(g.mcap_change_24h)}` }, `24h ${g.mcap_change_24h != null ? num(g.mcap_change_24h, 2) + "%" : "—"}`),
            el("span", { class: "covchip" }, `BTC ${num(g.btc_dominance, 1)}% · ETH ${num(g.eth_dominance, 1)}%`),
            el("span", { class: "covchip" }, `${g.coins ?? "—"} ${t("moedas", "coins")}`)),
          table(d.rows, cols, { sortable: true, numbered: true, onRow: (r) => v.link(`${r.symbol}-${vs}.CRYPTO`) }));
        v.setExport(() => tableExport(`crypto_${vs}`, d.rows, cols.filter((c) => c.key !== "spark")));
        v.status({ source: d.attribution, base: vs, badge: "fresh", badgeText: t("2 min", "2 min") });
      } catch (e) {
        if (first) showError(v, e);
      }
    };
    await paint(true);
    v.every(120_000, () => paint(false));
  },
});
