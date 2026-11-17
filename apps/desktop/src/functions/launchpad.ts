// Launchpad-style components: W (monitor/worksheet), GD (graphic dashboard),
// CN (security news) and NEWS (market-wide filings feed with alert rows).
// W styles (volume bars, tick arrow, flags, grouped view) live in monitor.css.
import { api, post, qs } from "../api";
import type { PriceBarV1, PricesV1 } from "../contracts.gen";
import { register, withMarket } from "../command";
import { big, curSym, date, dateTime, num, pct, sectorName, signClass, t } from "../format";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { closeMenu, enterMenu, menuOpen, moveMenu, openMenu, type MenuItem } from "../menus";
import { needsKeyCard } from "../needskey";
import { securityHeader } from "../shell/sechead";
import { quoteFromBars } from "../shell/sechead-logic";
import { el, emptyState, fill, loading, showError, sparkline, table, tableExport, toast, type Col } from "../ui";
import { newsBrief } from "./ai";
import { canView, openDoc } from "./docview";
import { openStory } from "./storyreader";
import { aiState, aiWanted, arrange, headlineText, newsPrefs, rankItems, rated, ratedNow, relBars, relClass, saveNewsPrefs, shownTr, storyWeight, verdictOf, type NewsPrefs } from "./newsai";
import { FS_FIELDS, fsConfigured, fsForwardMemo, fsNotice, fsValues, isFsField } from "./factsetkit";
import { formulaSection, fxCol, fxKey, isFxKey, loadFormulas, watchFxHeads } from "./wformula";
import "./factset.css";
import "./monitor.css";
import "./news.css";

const DEFAULT_WATCH = ["PETR4", "VALE3", "ITUB4", "MGLU3", "DEMO3"];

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
const PER_LIST_KEYS = ["pbb.watch.cols", GROUP_KEY, COLLAPSE_KEY, NOFLAG_KEY, CGROUP_KEY];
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
/** /api/monitor answers for the first 60 tickers (plus the benchmark as a 61st, for the grouped view). */
const MAX_ROWS = 60;
/** Fired on this window after a list rename, so other W panels showing that list follow it. */
const LISTS_EVENT = "pbb:lists";
// Custom columns (W): chosen per list from /api/monitor/fields (price columns + fundamentals/consensus from COMP).
const DEFAULT_COLS = ["spark", "last", "chg", "r1d", "r1m", "rytd", "volume", "date", "name"];
const MAX_COLS = 14;
interface FieldDef { key: string; name: string; name_en: string; kind: string; group: string }
let fieldCatalogue: Promise<FieldDef[]> | null = null;
// FactSet consensus columns (fs_*) join the catalogue when a FactSet key is saved; their values are merged in the browser
// (factsetkit) and kept out of the export, like every FactSet figure.
const FS_GROUP = "FactSet (consenso)ᶠ";
const fieldsList = () => (fieldCatalogue ??= Promise.all([
  api("/api/monitor/fields").then((d: any) => d.fields as FieldDef[]),
  fsConfigured(),
]).then(([fields, fs]) => [...fields, ...(fs ? FS_FIELDS.map(([key, name, name_en, kind]) => ({ key, name, name_en, kind, group: FS_GROUP })) : [])])
  .catch(() => { fieldCatalogue = null; return []; }));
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
  }
  for (const k of Object.keys(renamed)) if (renamed[k] === old) renamed[k] = n; // keep alias chains one hop long
  save(RENAMED_KEY, renamed);
  return true;
}

function createList(n: string) {
  const renamed = load<Record<string, string>>(RENAMED_KEY, {});
  if (own(renamed, n)) { delete renamed[n]; save(RENAMED_KEY, renamed); }
  saveWatchList(n, []);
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
interface GroupPref { on: boolean; n: number; by?: "rank" | "sector" | "custom" }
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
    defs, tickers: () => watchLists()[resolveListId(list) ?? list] ?? [], isOn: (k) => chosen.includes(k), canAdd: () => chosen.length < MAX_COLS,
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

/** Formatting for a custom (non-price) column by its kind. */
function extraCol(d: FieldDef): Col<any> {
  const f = (x: any) => {
    if (x == null) return "—";
    switch (d.kind) {
      case "pct": return pct(x, 1);
      case "multiple": return `${num(x, 2)}x`;
      case "money": return big(x);
      case "price": return num(x);
      case "count": return num(x, 0);
      default: return String(x);
    }
  };
  if (isFsField(d.key)) {
    return { key: d.key, label: t(d.name, d.name_en), num: true, fmt: f, cls: () => "fs-fwd",
             headTitle: `${t(d.name, d.name_en)} — ${t("consenso FactSet; preço da lista", "FactSet consensus; list price")} · ${fsNotice()}`,
             title: (r: any) => r._fs_fy ? `FY1 = ${r._fs_fy}` : undefined };
  }
  return { key: d.key, label: t(d.name, d.name_en), num: !["text"].includes(d.kind), fmt: d.key === "sector" ? (x) => sectorName(x) : f, headTitle: t(d.name, d.name_en) };
}

// ---- row glyphs: volume bars, last-tick arrow, d/xd flag, in-cell % bar
const SVG_NS = "http://www.w3.org/2000/svg";
const todayBrt = () => new Intl.DateTimeFormat("en-CA", { timeZone: "America/Sao_Paulo" }).format(new Date());

/** Five ascending bars; `lit` of them on (white, amber when `hot`). */
function bars5(lit: number, hot = false): SVGSVGElement {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("width", "14");
  svg.setAttribute("height", "11");
  svg.setAttribute("viewBox", "0 0 14 11");
  svg.setAttribute("aria-hidden", "true");
  if (hot) svg.classList.add("wmon-hot");
  for (let i = 0; i < 5; i++) {
    const h = 3 + i * 2;
    const r = document.createElementNS(SVG_NS, "rect");
    r.setAttribute("x", String(i * 3));
    r.setAttribute("y", String(11 - h));
    r.setAttribute("width", "2");
    r.setAttribute("height", String(h));
    r.setAttribute("class", i < lit ? "wmon-on" : "wmon-off");
    svg.append(r);
  }
  return svg;
}

/** Relative-volume glyph: last session's volume / mean of the previous 20 sessions (worker field rvol). */
function volGlyph(r: any): HTMLElement {
  const rv: number | null = r.rvol ?? null;
  const lit = rv == null ? 0 : rv >= 1.75 ? 5 : rv >= 1.2 ? 4 : rv >= 0.8 ? 3 : rv >= 0.45 ? 2 : 1;
  const hot = rv != null && rv >= 3;
  const title = rv == null
    ? t("Volume relativo indisponível (sem volume no pregão ou menos de 5 pregões com volume)", "Relative volume unavailable (no volume in the session or fewer than 5 sessions with volume)")
    : t(`Volume relativo ${num(rv, 2)}× — ${big(r.volume)} em ${date(r.date)} vs média de 20 pregões ${big(r.avg_volume20)}`,
        `Relative volume ${num(rv, 2)}× — ${big(r.volume)} on ${date(r.date)} vs 20-session average ${big(r.avg_volume20)}`)
      + (r.date === todayBrt() ? t(" · pregão de hoje: volume até agora", " · today's session: volume so far") : "")
      + (hot ? t(" · volume incomum (≥ 3×)", " · unusual volume (≥ 3×)") : "");
  return el("span", { class: "wmon-vol", title }, bars5(lit, hot));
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

/** Legend of the Flag column (header tooltip). Meanings from the worker (monitorflags.py). */
const FLAG_LEGEND: [string, string] = [
  "Flag\nd = cotação não é ao vivo: atrasada (brapi, ~15 min), de fim de dia (COTAHIST, Tiingo) ou série diária\n"
    + "xd = data ex de provento em dinheiro (dividendo, JCP, rendimento): a variação do dia inclui a queda do provento\n"
    + "xd contornado = hoje é a data ex, mas o pregão ainda não tem cotação: a variação ainda é a do último pregão, com direito\n"
    + "vazio = cotação ao vivo (Finnhub, cripto)\nPasse o mouse na marca para a data com, o valor e a hora da coleta; Colunas oculta a coluna.",
  "Flag\nd = not a live quote: delayed (brapi, ~15 min), end-of-day (COTAHIST, Tiingo) or a daily series\n"
    + "xd = ex-date of a cash distribution (dividend, JCP, income): the day's change includes the payout drop\n"
    + "outlined xd = today is the ex-date but the session has no quote yet: the change is still the last session's, cum rights\n"
    + "blank = live quote (Finnhub, crypto)\nHover a mark for the cum date, the amount and when it was fetched; Columns hides the column.",
];

/** Flag column: 'xd' on the ex-date of a cash distribution, else 'd' for a delayed / end-of-day source. */
function flagOf(r: any): HTMLElement {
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
  if (!r.xd && !r.delayed) return el("span");
  const kind = r.xd ? (r.xd_pending ? "wmon-fl-xd wmon-fl-pend" : "wmon-fl-xd") : "wmon-fl-d";
  const tip = lines.join("\n");
  return el("span", { class: `wmon-fl ${kind}`, title: tip, "aria-label": tip }, r.xd ? "xd" : "d");
}

/** Ticker cell: volume glyph | ticker (the d / xd flag has its own column). */
const tickerCell = (r: any, label?: string, glyph = true) =>
  el("span", { class: "wmon-tk" }, glyph ? volGlyph(r) : el("span", { class: "wmon-vol" }), el("span", { class: "wmon-sym" }, label ?? r.ticker));

/** % change with a bar from the cell's centre (right = up, left = down), scaled to the largest move shown. The bar is
 *  a translucent wash painted behind the figure (monitor.css), so it never hides a digit. */
function pctBar(x: number | null | undefined, maxAbs: number): Node | string {
  if (x == null) return "—";
  const w = Math.min(50, (Math.abs(x) / maxAbs) * 50);
  return el("span", { class: "wmon-pb" },
    el("i", { class: `wmon-pb-fill ${x >= 0 ? "wmon-pos" : "wmon-neg"}`, style: { width: `${w.toFixed(1)}%` }, "aria-hidden": "true" }),
    el("span", { class: "wmon-pb-tx" }, pctSigned(x)));
}

/** A secondary toolbar control: a chip inline, or an entry of the "⋯" menu once its group folds. `on` marks a toggle
 *  (pressed chip, checked entry). */
interface ToolAct { label: string; menu: string; title?: string; on?: boolean; run: () => void }
/** Chips that fold together, under one heading in the "⋯" menu. */
interface ToolGroup { head: string; acts: ToolAct[] }

/** W toolbar: elements show as they are, each group as a small gap plus its chips. When the row would wrap (narrow
 *  panel), groups fold into one "⋯" menu, the last group first, until the rest fits on one row; the menu offers the
 *  folded groups' actions. A ResizeObserver on the panel decides again on every resize (the panel's size does not
 *  depend on the toolbar, so folding never re-triggers it). */
function foldingToolbar(v: View, slots: (HTMLElement | ToolGroup)[]): () => MenuItem[] {
  const groups = slots.filter((x): x is ToolGroup => !(x instanceof HTMLElement));
  const nodes = new Map(groups.map((g) => [g, [el("span", { class: "wtb-gap" }), ...g.acts.map((a) =>
    el("button", { type: "button", class: `chip${a.on ? " on" : ""}`, title: a.title, "aria-pressed": a.on === undefined ? undefined : String(a.on),
                   onclick: a.run }, a.label))]]));
  const folded = new Set<ToolGroup>();
  const more = el("button", {
    type: "button", class: "chip wtb-more", "aria-haspopup": "menu", title: t("Mais ações", "More actions"), "aria-label": t("Mais ações", "More actions"),
    onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, groups.filter((g) => folded.has(g)).flatMap((g, gi) =>
      g.acts.map((a, i) => ({ label: a.menu, checked: a.on, head: i ? undefined : g.head, sep: gi > 0 && !i, run: a.run }))), { plain: true, alignRight: true }),
    // The open menu is driven from its button: arrows move, Enter picks, Esc closes (Enter with nothing picked toggles it).
    onkeydown: (e: KeyboardEvent) => {
      if (!menuOpen()) return;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") moveMenu(e.key === "ArrowDown" ? 1 : -1);
      else if (e.key === "Escape") closeMenu();
      else if (!(e.key === "Enter" && enterMenu())) return;
      e.preventDefault();
      e.stopPropagation();
    },
  }, "⋯");
  /** Every group's actions as menu entries (folded or not): the tab's right-click menu. */
  const asMenu = (): MenuItem[] => groups.flatMap((g, gi) =>
    g.acts.map((a, i) => ({ label: a.menu, checked: a.on, head: i ? undefined : g.head, sep: gi > 0 && !i, run: a.run })));
  const bar = v.tool;
  bar.classList.add("wtb");
  bar.replaceChildren(...slots.flatMap((x) => (x instanceof HTMLElement ? [x] : nodes.get(x)!)), more);
  const fold = (g: ToolGroup, on: boolean) => {
    if (on) folded.add(g);
    else folded.delete(g);
    for (const n of nodes.get(g)!) n.hidden = on;
  };
  // Items of one row are centred on it (their tops differ by their heights); a wrapped item starts below the first row.
  const wraps = () => {
    const [first, ...rest] = ([...bar.children] as HTMLElement[]).filter((c) => c.offsetParent);
    return !!first && rest.some((c) => c.offsetTop >= first.offsetTop + first.offsetHeight);
  };
  const fit = () => {
    if (!bar.isConnected) return;
    groups.forEach((g) => fold(g, false));
    more.hidden = true;
    if (!wraps()) return;
    more.hidden = false;
    for (let i = groups.length - 1; i >= 0 && wraps(); i--) fold(groups[i], true);
  };
  const panel = bar.closest(".panel");
  if (panel) {
    const ro = new ResizeObserver(fit);
    ro.observe(panel);
    v.onDispose(() => ro.disconnect());
  }
  return asMenu;
}

const pxClass = (x: number | null | undefined) => (x == null || x === 0 ? "" : x > 0 ? "wmon-up" : "wmon-down");
const signedNum = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x)}`);

/** Columns in the user's saved order for this column set (same key as table()'s drag-to-move). */
function orderedCols<T>(cols: Col<T>[]): Col<T>[] {
  const order = load<Record<string, string[]>>("pbb.colorder", {})[cols.map((c) => c.key).join("|")];
  if (!order) return cols;
  const by = new Map(cols.map((c) => [c.key, c]));
  const out = order.map((k) => by.get(k)).filter((c): c is Col<T> => !!c);
  return out.length ? [...out, ...cols.filter((c) => !order.includes(c.key))] : cols;
}

/** One body cell, the way table() draws it ("—" + tooltip when missing, heat cells, per-column classes). */
function cellFor(c: Col<any>, r: any): HTMLTableCellElement {
  const x = r[c.key];
  const shown = c.fmt ? c.fmt(x, r) : x;
  const missing = shown === null || shown === undefined || shown === "" || shown === "—";
  const hv = c.heat ? (c.raw ? c.raw(r) : x) : null;
  const heat = typeof hv === "number" && hv !== 0 ? (hv > 0 ? "heat-up" : "heat-down") : "";
  return el("td", {
    class: [c.num ? "n" : "", missing ? "missing" : heat, c.cls?.(x, r) ?? ""].join(" "),
    title: missing ? t("Não disponível na fonte", "Not available from the source") : c.title?.(r),
  }, missing ? "—" : (shown as any));
}

register({
  name: "W",
  title: ["Monitor", "Monitor"],
  aliases: ["MON"],  // "WATCH" is now the AI watchers function (aiwatch.ts, AF-5.4)
  usage: "W [@LISTA] [TICKER …]   ·   W + PETR4   ·   W - PETR4",
  help: [
    "Monitor de ativos em listas nomeadas: último preço com a seta do último tick (verde ↑ / vermelho ↓ entre atualizações; antes da primeira mudança, a direção vs o fechamento anterior), variação, %1D com barra na célula, %1M/%YTD em células coloridas, volume e minigráfico de 60 pregões. À esquerda do ticker, 5 barras de volume relativo (volume do pregão / média dos 20 anteriores; âmbar ≥ 3×); depois do ticker, 'd' = cotação atrasada ou de fim de dia e 'xd' = data ex de dividendo/JCP (a variação inclui a queda do provento; antes da primeira cotação do dia, avisa que a data ex é hoje). O preço pisca verde/vermelho quando muda entre atualizações (a cada 5, 15, 30 ou 60 s). Grupos 5/10/20: Top N e Bottom N pela variação do dia e Demais, cada um com a média, sob a linha do Ibovespa; '▾' recolhe e '▸' expande; clicar num cabeçalho ordena dentro de cada grupo. Escolha a lista no seletor, crie (Nova), renomeie — inclusive a principal — ou exclua; nomes antigos continuam abrindo a lista ('W @NOME_ANTIGO'). Cada painel pode mostrar uma lista diferente ('W @DIVIDENDOS'). Clique (ou número da linha + Enter) para carregar o ativo no grupo. Para remover: × na linha, Delete na linha selecionada ou 'W - TICKER'. 'W + TICKER' adiciona (aceita 'AAPL US', 'BTC CRYPTO'). Sem token brapi o histórico gratuito é de ~3 meses, então %YTD pode ficar vazio. Colunas → “Colunas por fórmula”: descreva uma coluna em palavras (“dívida líquida sobre EBITDA”) e a IA escreve a fórmula sobre os campos do monitor, com prévia antes de Salvar (ou escreva a fórmula à mão, sem IA); depois ela é calculada sem chamar a IA, conta nas 14 colunas, ordena e exporta como as demais, e o cabeçalho tem a marca fx.",
    "Security monitor with named lists: last price with the last-tick arrow (green ↑ / red ↓ between refreshes; before the first change, the direction vs the previous close), change, %1D with an in-cell bar, %1M/%YTD as heat cells, volume and a 60-session sparkline. Left of the ticker, 5 relative-volume bars (session volume / mean of the previous 20; amber at ≥ 3×); after it, 'd' = delayed or end-of-day quote and 'xd' = dividend/JCP ex-date (the change includes the payout drop; before the day's first quote, it warns that today is the ex-date). The price flashes green/red when it changes between refreshes (every 5, 15, 30 or 60 s). Groups 5/10/20: Top N and Bottom N by the day's change and Everything Else, each with its average, under the Ibovespa row; '▾' collapses and '▸' expands; clicking a header sorts within each group. Pick the list in the selector, create (New), rename — the main list too — or delete; old names keep opening the list ('W @OLD_NAME'). Each panel can show a different list ('W @DIVIDENDS'). Click (or row number + Enter) to load the security into the group. To remove: the × on the row, Delete on the selected row, or 'W - TICKER'. 'W + TICKER' adds (accepts 'AAPL US', 'BTC CRYPTO'). Without a brapi token free history is ~3 months, so %YTD can be blank. Columns → “Formula columns”: describe a column in words (“net debt over EBITDA”) and AI writes the formula over the monitor's fields, with a preview before Save (or write the formula by hand, no AI); it is then computed without calling AI, counts toward the 14 columns, and sorts and exports like the others, its header carrying the fx mark.",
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
    const gone = () => {
      toast(t(`A lista ${name} não existe mais (excluída em outro painel)`, `List ${name} no longer exists (deleted in another panel)`));
      go(MAIN);
    };
    const onList = (fn: (cur: string) => void) => {
      const cur = current();
      if (cur === null) gone();
      else fn(cur);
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

    const add = el("input", { placeholder: t("<adicionar ticker>", "<add ticker>"), style: { width: "150px", textTransform: "uppercase" } }) as HTMLInputElement;
    add.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && add.value.trim()) onList((cur) => go(cur, ["+", ...add.value.trim().toUpperCase().split(/[\s,]+/)]));
    });
    const remove = (ticker: string) => onList((cur) => go(cur, ["-", ticker]));
    let selected: string | null = null;
    // Delete / Backspace on the selected row removes it from the list (listener dropped with this render).
    const onKey = (e: KeyboardEvent) => {
      if ((e.key === "Delete" || e.key === "Backspace") && selected) {
        e.preventDefault();
        remove(selected);
      }
    };
    v.body.addEventListener("keydown", onKey);
    v.onDispose(() => v.body.removeEventListener("keydown", onKey));

    // The lists as tabs (reference: MAIN | TECH | +) while they fit; a longer set of lists keeps the selector.
    const LIST_TABS_MAX = 6;
    const listIds = Object.keys(all);
    const listTitle = t("Lista exibida neste painel", "List shown in this panel");
    const picker: HTMLElement = listIds.length <= LIST_TABS_MAX
      ? el("span", { class: "wtabs", role: "tablist", "aria-label": listTitle },
          ...listIds.map((n) => el("button", { type: "button", role: "tab", class: n === id ? "on" : "", "aria-selected": String(n === id),
                                                title: `${listTitle} · ${listLabel(n)} (${all[n].length})`, onclick: () => { if (n !== id) go(n); } },
            listLabel(n))),
          el("button", { type: "button", class: "wtabs-add", title: t("Nova lista (Enter cria, Esc cancela)", "New list (Enter creates, Esc cancels)"),
                         "aria-label": t("Nova lista", "New list"), onclick: () => editName("new") }, "+"))
      : (() => {
          const sel = el("select", { class: "dark-select", title: listTitle, onchange: (e: Event) => go((e.target as HTMLSelectElement).value) },
            listIds.map((n) => el("option", { value: n }, `${listLabel(n)} (${all[n].length})`))) as HTMLSelectElement;
          sel.value = id;
          return sel;
        })();
    /** Inline name field in place of the list tabs / selector: Enter saves, Esc cancels. */
    let openField: HTMLInputElement | null = null;
    const editName = (mode: "rename" | "new") => {
      if (openField?.isConnected) openField.replaceWith(picker);
      const initial = mode === "rename" ? name : "";
      const field = el("input", {
        class: "wmon-name", value: initial, maxlength: "20", spellcheck: "false",
        placeholder: mode === "new" ? t("<nome da nova lista>", "<new list name>") : "",
        title: t("Enter salva · Esc cancela (letras, números, _ e -)", "Enter saves · Esc cancels (letters, digits, _ and -)"),
      }) as HTMLInputElement;
      const cancel = () => { if (field.isConnected) field.replaceWith(picker); };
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
      picker.replaceWith(field);
      field.focus();
      field.select();
    };
    const every = load<number>("pbb.watch.every", 60);
    const keys = colsFor(id);
    const fxTitles = new Set<string>(); // header tooltips of the shown formula columns: they get the "fx" mark
    v.onDispose(watchFxHeads(v.body, () => fxTitles));
    let fxPruned = false;
    const gp = groupPref(id);
    const colsBtn = el("button", { class: "chip", title: t("Escolher as colunas desta lista (até 14)", "Choose this list's columns (up to 14)"),
                                   onclick: (e: Event) => { const at = e.currentTarget as HTMLElement; onList((cur) => pickColumns(at, cur, (now) => (now === null ? gone() : go(now)), listLabel(cur))); } },
      t("Colunas", "Columns"));
    const dropList = () => onList((cur) => {
      if (cur === MAIN) return gone(); // its name now belongs to the main list: never delete that one from here
      if (!confirm(t(`Excluir a lista ${cur}?`, `Delete list ${cur}?`))) return;
      if (!deleteList(cur)) return gone();
      go(MAIN);
    });
    const groupBy = (p: Partial<GroupPref>) => onList((cur) => { setGroupPref(cur, { ...groupPref(cur), ...p }); go(cur); });
    const toolbarMenu = foldingToolbar(v, [picker, colsBtn,
      { head: t("LISTA", "LIST"), acts: [
        { label: t("Nova", "New"), menu: t("Nova lista…", "New list…"), run: () => editName("new"),
          title: t("Criar uma lista (campo de nome: Enter cria, Esc cancela)", "Create a list (name field: Enter creates, Esc cancels)") },
        { label: t("Renomear", "Rename"), menu: t("Renomear a lista…", "Rename the list…"), run: () => editName("rename"),
          title: t("Renomear esta lista (campo de nome: Enter salva, Esc cancela)", "Rename this list (name field: Enter saves, Esc cancels)") },
        ...(id !== MAIN ? [{ label: t("Excluir", "Delete"), menu: t("Excluir a lista", "Delete the list"), run: dropList }] : [])] },
      { head: t("AGRUPAMENTO", "GROUPING"), acts: [
        { label: t("Grupos", "Groups"), menu: t("Agrupar (Top N / Bottom N)", "Group (Top N / Bottom N)"), on: gp.on,
          title: t("Agrupar: Top N e Bottom N pela variação do dia, Demais; cada grupo com a média", "Group: Top N and Bottom N by the day's change, Everything Else; each with its average"),
          run: () => groupBy({ on: !gp.on }) },
        ...GROUP_NS.map((k): ToolAct => ({ label: String(k), menu: t(`Grupos de ${k}`, `Groups of ${k}`), on: gp.on && (gp.by ?? "rank") === "rank" && gp.n === k,
          title: t(`Grupos de ${k} (Top ${k} / Bottom ${k})`, `Groups of ${k} (Top ${k} / Bottom ${k})`), run: () => groupBy({ on: true, n: k, by: "rank" }) })),
        { label: t("Setor", "Sector"), menu: t("Agrupar por setor", "Group by sector"), on: gp.on && gp.by === "sector",
          title: t("Agrupar por setor (classificação setorial da B3; EUA, cripto, índices e câmbio por tipo), cada setor com a média",
                   "Group by sector (B3 sector classification; US, crypto, indices and FX by kind), each sector with its average"),
          run: () => groupBy({ on: true, by: "sector" }) },
        { label: t("Meus grupos", "My groups"), menu: t("Agrupar pelos meus grupos", "Group by my groups"), on: gp.on && gp.by === "custom",
          title: t("Seus próprios grupos: crie com + Grupo e arraste as ações entre eles (ou botão direito numa linha → Mover para)",
                   "Your own groups: create them with + Group and drag stocks between them (or right-click a row → Move to)"),
          run: () => groupBy({ on: true, by: "custom" }) },
        ...(gp.on && gp.by === "custom" ? [{ label: t("+ Grupo", "+ Group"), menu: t("Novo grupo…", "New group…"),
          title: t("Criar um grupo nesta lista", "Create a group in this list"), run: () => onList((cur) => { if (newGroup(cur)) go(cur); }) } as ToolAct] : [])] },
      add,
      { head: t("ATUALIZAÇÃO", "REFRESH"), acts: EVERY.map((sec): ToolAct => ({ label: `${sec}s`, menu: t(`A cada ${sec} s`, `Every ${sec} s`),
        on: sec === every, title: t("Intervalo de atualização", "Refresh interval"), run: () => { save("pbb.watch.every", sec); onList((cur) => go(cur)); } })) },
      ...(id === MAIN ? [{ head: t("LISTA PADRÃO", "DEFAULT LIST"), acts: [{ label: t("Padrão", "Default"), menu: t("Restaurar a lista padrão", "Reset to the default list"),
        title: t("Voltar à lista padrão", "Back to the default list"),
        run: () => { if (confirm(t("Restaurar a lista padrão do monitor?", "Reset the monitor to the default list?"))) go(MAIN, DEFAULT_WATCH); } }] }] : []),
    ]);
    v.subtitle(`${name} (${list.length})`);
    // Right-click on the tab or the header: the list's actions, plus "Novo grupo" at any time (it switches the list to
    // its own groups), columns and the add field.
    v.tabMenu?.(() => [
      { label: t("Novo grupo…", "New group…"), head: t("MEUS GRUPOS", "MY GROUPS"),
        run: () => onList((cur) => { setGroupPref(cur, { ...groupPref(cur), on: true, by: "custom" }); newGroup(cur); go(cur); }) },
      { label: t("Adicionar ticker…", "Add ticker…"), run: () => setTimeout(() => add.focus()) },
      { label: t("Colunas…", "Columns…"), run: () => setTimeout(() => colsBtn.click()) },
      ...toolbarMenu().map((it, i) => (i ? it : { ...it, sep: true })),
    ]);

    // Flash-on-update: each price is compared with this panel's previous refresh.
    const prev = new Map<string, number>();
    const flash = (_: unknown, r: any) => {
      const p = prev.get(r.ticker);
      return p == null || r.last == null || p === r.last ? "" : r.last > p ? "flash-up" : "flash-down";
    };
    let maxAbs = 0.005;
    let sort: { key: string; dir: number } | null = null; // grouped view: header click sorts within each group
    let last: { rows: any[]; bench: any; cols: Col<any>[] } | null = null;
    const collapsed = collapsedOf(id);

    /** Grouped view (reference monitor): root benchmark row, then Top N / Bottom N / Everything Else, each with
     *  a '-'/'+' toggle and an Average row. Its own <table> styled like table(), same columns and order. */
    const groupedTable = (rows: any[], bench: any, cols: Col<any>[]): HTMLTableElement => {
      const N = gp.n;
      const ranked = rows.filter((r) => r.r1d != null).sort((a, b) => b.r1d - a.r1d);
      const nTop = Math.min(N, Math.ceil(ranked.length / 2));
      const nBot = Math.min(N, ranked.length - nTop);
      let sections = [
        { id: "top", label: `Top ${N}`, rows: ranked.slice(0, nTop) },
        { id: "bottom", label: `Bottom ${N}`, rows: ranked.slice(ranked.length - nBot).reverse() },
        { id: "rest", label: t("Demais", "Everything Else"), rows: [...ranked.slice(nTop, ranked.length - nBot), ...rows.filter((r) => r.r1d == null)] },
      ];
      if (gp.by === "sector") {
        // One group per sector, alphabetical ("Sem setor" last); inside, by %1D (ranked order, then rows without it).
        const bySec = new Map<string, { id: string; label: string; rows: any[] }>();
        for (const r of [...ranked, ...rows.filter((r) => r.r1d == null)]) {
          const g = r.group ?? { id: "na", pt: "Sem setor", en: "No sector" };
          const s = bySec.get(g.id) ?? { id: `sec:${g.id}`, label: t(g.pt, g.en), rows: [] };
          s.rows.push(r);
          bySec.set(g.id, s);
        }
        sections = [...bySec.values()].sort((a, b) => Number(a.id === "sec:na") - Number(b.id === "sec:na") || a.label.localeCompare(b.label, "pt-BR"));
      }
      const custom = gp.by === "custom";
      const cg = custom ? cgroupsOf(id) : null;
      if (cg) {
        // The user's groups in their order, then "Sem grupo"; inside, the list's own order.
        const known = new Set(cg.groups.map((g) => g.id));
        sections = [
          ...cg.groups.map((g) => ({ id: `cg:${g.id}`, label: g.name, rows: rows.filter((r) => cg.of[r.ticker] === g.id) })),
          { id: "cg:", label: t("Sem grupo", "Ungrouped"), rows: rows.filter((r) => !known.has(cg.of[r.ticker])) },
        ];
      }
      if (sort) {
        const col = cols.find((c) => c.key === sort!.key);
        const val = (r: any) => (col?.raw ? col.raw(r) : r[sort!.key]);
        for (const s of sections) s.rows = [...s.rows].sort((a, b) => {
          const x = val(a), y = val(b);
          if (x == null) return 1;
          if (y == null) return -1;
          return (x > y ? 1 : x < y ? -1 : 0) * sort!.dir;
        });
      }
      const tbl = el("table", { class: "grid wmon wmon-groups", role: "grid" });
      const head = el("tr", {}, el("th", { class: "rn" }, ""), cols.map((c) => el("th", {
        class: [c.num ? "n" : "", c.key !== "del" && c.key !== "spark" ? "sortable" : "", c.key === "r1d" ? "wmon-rank" : ""].join(" "),
        "aria-sort": sort?.key === c.key ? (sort.dir > 0 ? "ascending" : "descending") : "none",
        title: c.key === "r1d" ? t("Coluna que define os grupos · clique para ordenar dentro de cada grupo", "Column that defines the groups · click to sort within each group") : c.headTitle,
        onclick: c.key === "del" || c.key === "spark" ? undefined : () => {
          sort = sort?.key === c.key ? { key: c.key, dir: -sort.dir } : { key: c.key, dir: -1 };
          if (last) paintGrouped();
        },
      }, c.key === "ticker" ? [el("span", { class: "wmon-hicon" }, bars5(5)), c.label] : c.label)));
      const tbody = el("tbody");
      tbl.append(el("thead", {}, head), tbody);
      const flip = (sid: string) => {
        if (collapsed.has(sid)) collapsed.delete(sid);
        else collapsed.add(sid);
        const cur = current();
        if (cur !== null) saveCollapsed(cur, collapsed); // a deleted list: just repaint
        paintGrouped();
      };
      const toggle = (sid: string) => el("span", { class: "wmon-tog", title: collapsed.has(sid) ? t("Expandir", "Expand") : t("Recolher", "Collapse"),
        "aria-expanded": String(!collapsed.has(sid)), onclick: (e: Event) => { e.stopPropagation(); flip(sid); } }, collapsed.has(sid) ? "▸" : "▾");
      const picks: { tr: HTMLElement; r: any }[] = [];
      const select = (tr: HTMLElement, r: any) => {
        tbody.querySelectorAll("tr.sel").forEach((x) => x.classList.remove("sel"));
        tr.classList.add("sel");
        selected = r.ticker;
        v.link(r.ticker);
      };
      if (bench) {
        const benchCols = cols.map((c) => (c.key === "r1d" ? { ...c, fmt: (x: number) => pctSigned(x) } : c.key === "ticker"
          ? { ...c, fmt: () => el("span", { class: "wmon-tk" }, el("span", { class: "wmon-vol" }), el("span", { class: "wmon-sym" }, toggle("all"), " ", String(bench.ticker ?? BENCH).replace(/\.IDX$/, ""))) }
          : c.key === "del" ? { ...c, fmt: () => el("span") } : c));
        tbody.append(el("tr", { class: "wmon-root", title: bench.name ?? "", style: { cursor: "pointer" },
                                onclick: () => { selected = null; v.link(bench.ticker ?? BENCH); } },
          el("td", { class: "rn" }), benchCols.map((c) => cellFor(c, bench))));
      }
      const avgFmt: Record<string, (x: number) => string> = { last: (x) => num(x), chg: signedNum, r1d: pctSigned, r1m: pctSigned, rytd: pctSigned, volume: (x) => num(x, 0) };
      // My groups: rows drag onto a group (its header or any of its rows); right-click menus move, rename, delete.
      const gidOf = (sid: string) => sid.slice(3) || null; // "cg:<id>" -> id, "cg:" -> no group
      const regroup = (ticker: string, sid: string) => onList((cur) => { assignGroup(cur, ticker, gidOf(sid)); paintGrouped(); });
      const dropOn = (tr: HTMLElement, sid: string) => {
        if (!custom) return;
        tr.addEventListener("dragover", (e) => { if (e.dataTransfer?.types.includes("text/pbb-ticker")) { e.preventDefault(); tr.classList.add("wmon-drop"); } });
        tr.addEventListener("dragleave", () => tr.classList.remove("wmon-drop"));
        tr.addEventListener("drop", (e) => {
          e.preventDefault();
          tr.classList.remove("wmon-drop");
          const tk = e.dataTransfer?.getData("text/pbb-ticker");
          if (tk) regroup(tk, sid);
        });
      };
      const rowMenu = (anchor: HTMLElement, r: any, sid: string) => openMenu(anchor, [
        ...cg!.groups.map((g, i) => ({ label: g.name, checked: sid === `cg:${g.id}`, head: i === 0 ? t(`MOVER ${r.ticker} PARA`, `MOVE ${r.ticker} TO`) : undefined,
                                        run: () => regroup(r.ticker, `cg:${g.id}`) })),
        { label: t("Sem grupo", "Ungrouped"), checked: sid === "cg:", head: cg!.groups.length ? undefined : t(`MOVER ${r.ticker} PARA`, `MOVE ${r.ticker} TO`),
          run: () => regroup(r.ticker, "cg:") },
        { label: t("Novo grupo…", "New group…"), sep: true, run: () => onList((cur) => { if (newGroup(cur, r.ticker)) paintGrouped(); }) },
      ], { plain: true });
      const groupMenu = (anchor: HTMLElement, sid: string) => {
        const gid = gidOf(sid);
        if (!gid) return;
        const edit = (fn: (g: CustomGroups, i: number) => void) => onList((cur) => {
          const g = cgroupsOf(cur);
          const i = g.groups.findIndex((x) => x.id === gid);
          if (i < 0) return;
          fn(g, i);
          saveCgroups(cur, g);
          paintGrouped();
        });
        const i = cg!.groups.findIndex((x) => x.id === gid);
        openMenu(anchor, [
          { label: t("Renomear…", "Rename…"), run: () => edit((g, j) => { const n = groupName(prompt(t("Novo nome do grupo:", "New group name:"), g.groups[j].name)); if (n) g.groups[j].name = n; }) },
          { label: t("Mover para cima", "Move up"), disabled: i <= 0, run: () => edit((g, j) => { if (j > 0) [g.groups[j - 1], g.groups[j]] = [g.groups[j], g.groups[j - 1]]; }) },
          { label: t("Mover para baixo", "Move down"), disabled: i >= cg!.groups.length - 1,
            run: () => edit((g, j) => { if (j < g.groups.length - 1) [g.groups[j + 1], g.groups[j]] = [g.groups[j], g.groups[j + 1]]; }) },
          { label: t("Excluir o grupo (as ações vão para Sem grupo)", "Delete the group (its stocks become ungrouped)"), sep: true,
            run: () => edit((g, j) => { for (const k of Object.keys(g.of)) if (g.of[k] === gid) delete g.of[k]; g.groups.splice(j, 1); }) },
          { label: t("Novo grupo…", "New group…"), sep: true, run: () => onList((cur) => { if (newGroup(cur)) paintGrouped(); }) },
        ], { plain: true });
      };
      if (!(bench && collapsed.has("all"))) sections.forEach((s) => {
        const gtr = el("tr", { class: "wmon-grp", onclick: () => flip(s.id),
          title: custom ? t("Arraste ações para cá · botão direito: renomear, ordenar, excluir", "Drag stocks here · right-click: rename, reorder, delete") : undefined },
          el("td", { class: "rn" }),
          el("td", { colspan: String(cols.length) }, el("span", { class: "wmon-glabel" }, toggle(s.id), s.label, el("span", { class: "wmon-gn" }, `(${s.rows.length})`))));
        dropOn(gtr, s.id);
        if (custom) gtr.addEventListener("contextmenu", (e) => { e.preventDefault(); groupMenu(gtr, s.id); });
        tbody.append(gtr);
        if (collapsed.has(s.id)) return;
        tbody.append(el("tr", { class: "wmon-avg" }, el("td", { class: "rn" }), cols.map((c) => {
          if (c.key === "ticker") return el("td", {}, el("span", { class: "wmon-tk" }, el("span", { class: "wmon-vol" }), el("span", { class: "wmon-sym wmon-avglbl" }, t("Média", "Average"))));
          const f = own(avgFmt, c.key) ? avgFmt[c.key] : (c.num && !["date", "spark", "del"].includes(c.key) && !DEFAULT_COLS.includes(c.key) ? (x: number) => String(c.fmt ? c.fmt(x, {}) ?? "" : x) : null);
          const xs = s.rows.map((r) => r[c.key]).filter((x): x is number => typeof x === "number" && Number.isFinite(x));
          return el("td", { class: c.num ? "n" : "", title: f && xs.length ? t(`Média simples de ${xs.length} ativos`, `Simple mean of ${xs.length} securities`) : undefined },
            f && xs.length ? f(xs.reduce((a, x) => a + x, 0) / xs.length) : "");
        })));
        for (const r of s.rows) {
          // data-sec: right-click opens the security's functions, dragging drops it on another panel (secactions.ts).
          const tr = el("tr", { class: r.ticker === selected ? "sel" : "", style: { cursor: "pointer" }, "data-sec": r.ticker },
            el("td", { class: "rn" }, `${picks.length + 1})`), cols.map((c) => cellFor(c, r)));
          tr.addEventListener("click", () => select(tr, r));
          if (custom) {
            tr.draggable = true;
            tr.addEventListener("dragstart", (e) => {
              e.dataTransfer?.setData("text/pbb-ticker", r.ticker);
              if (e.dataTransfer) e.dataTransfer.effectAllowed = "move";
              document.body.classList.add("wmon-dragging");
            });
            tr.addEventListener("dragend", () => document.body.classList.remove("wmon-dragging"));
            tr.addEventListener("contextmenu", (e) => { e.preventDefault(); select(tr, r); rowMenu(tr, r, s.id); });
            dropOn(tr, s.id);
          }
          picks.push({ tr, r });
          tbody.append(tr);
        }
      });
      // "<n> <GO>" picks the n-th visible security row (see PanelManager.pickNumber).
      tbl.dataset.numbered = "1";
      (tbl as any).pick = (n: number) => {
        const p = picks[n - 1];
        if (!p) return false;
        select(p.tr, p.r);
        return true;
      };
      return tbl;
    };
    const paintGrouped = () => {
      if (!last) return;
      const top = v.body.scrollTop;
      fill(v.body, groupedTable(last.rows, last.bench, last.cols));
      v.body.scrollTop = top;
    };

    const paint = async (first: boolean) => {
      // Don't swap the table out from under a column being dragged or resized; the next tick catches up.
      if (!first && ["moving-col", "resizing-col", "wmon-dragging"].some((c) => document.body.classList.contains(c))) return;
      if (!list.length) {
        if (first) emptyState(v, `Lista ${name} vazia — adicione tickers no campo acima`, `List ${name} is empty — add tickers in the box above`);
        return;
      }
      if (first) loading(v, "brapi / COTAHIST");
      try {
        const defs = await fieldsList();
        const base = new Set(DEFAULT_COLS);
        const extra = keys.filter((k) => !base.has(k) && !isFsField(k) && !isFxKey(k));
        // Ticked formula columns: asked as formulas=<ids>, read from f_<id>; one deleted elsewhere is dropped silently.
        const fxAll = keys.some(isFxKey) ? await loadFormulas() : null;
        const fxOn = (fxAll ?? []).filter((f) => keys.includes(fxKey(f.id)));
        const fxCols = new Map(fxOn.map((f) => [fxKey(f.id), fxCol(f, defs)]));
        fxTitles.clear();
        for (const c of fxCols.values()) fxTitles.add(c.headTitle!);
        if (fxAll && !fxPruned && fxOn.length < keys.filter(isFxKey).length) {
          fxPruned = true;
          const cur = current();
          if (cur) saveCols(cur, keys.filter((k) => !isFxKey(k) || fxCols.has(k)));
        }
        const wantFs = keys.some(isFsField);
        // The worker answers for MAX_ROWS tickers and accepts the benchmark as one more: with a longer list,
        // [...list, BENCH] would lose the root row, so the grouped view asks for the first MAX_ROWS plus BENCH.
        const shown = list.slice(0, MAX_ROWS);
        const asked = gp.on ? [...shown, BENCH] : list;
        const d = await api(`/api/monitor?${qs({ tickers: asked.join(","), fields: extra.join(",") || undefined,
                                                         formulas: fxOn.map((f) => f.id).join(",") || undefined,
                                                         group: gp.on && gp.by === "sector" ? "sector" : undefined })}`, { signal: v.signal });
        const rows: any[] = d.rows.slice(0, shown.length);
        const bench = gp.on ? d.rows[shown.length] ?? null : null;
        for (const r of [...rows, ...(bench ? [bench] : [])]) noteTick(r);
        if (wantFs) {
          try {
            const fwd = await fsForwardMemo(rows.map((r) => r.ticker), v.signal);
            for (const r of rows) Object.assign(r, fsValues(r.ticker, fwd.get(r.ticker), r.last), { _fs_fy: fwd.get(r.ticker)?.fy1?.label });
          } catch (e) {
            if ((e as any)?.name === "AbortError") throw e; // FactSet down: the columns stay blank, the list still paints
          }
        }
        maxAbs = Math.max(0.005, ...rows.map((r) => Math.abs(r.r1d ?? 0)));
        const builtin: Record<string, Col<any>> = {};
        for (const c of [
          { key: "spark", label: "", fmt: (s) => (s?.length ? sparkline(s, 64, 14, "var(--chart-line)") : null), raw: () => null },
          { key: "last", label: t("Último", "Last Price"), num: true, fmt: (x, r) => (x == null ? "—" : el("span", { class: "wmon-px" }, tickArrow(r), num(x))),
            cls: (_, r) => `${xdInChange(r) ? "" : pxClass(r.chg)} ${flash(_, r)}` },
          { key: "chg", label: "Chg", num: true, fmt: (x) => signedNum(x), cls: (x, r) => `${xdInChange(r) ? "" : pxClass(x)} ${flash(x, r)}`,
            title: (r) => (xdInChange(r) ? t("Dia de data ex: a variação inclui a queda do provento", "Ex-date: the change includes the payout drop") : undefined) },
          { key: "r1d", label: "%1D", num: true, fmt: (x) => pctBar(x, maxAbs), headTitle: t("Variação do dia; barra proporcional à maior variação da lista", "Day's change; bar scaled to the list's largest move") },
          { key: "r1m", label: "%1M", num: true, fmt: (x) => pctSigned(x), heat: true },
          { key: "rytd", label: "%YTD", num: true, fmt: (x) => pctSigned(x), heat: true },
          { key: "volume", label: "Volume", num: true, fmt: (x) => (x == null ? "—" : num(x, 0)) },
          { key: "date", label: t("Data", "Date"), fmt: date, cls: () => "wmon-date" },
          { key: "name", label: t("Nome", "Name"), fmt: (x, r) => x ?? r.error ?? "", cls: (_, r) => `wmon-name${r.error ? " muted" : ""}`,
            title: (r) => r.name ?? undefined },
        ] as Col<any>[]) builtin[c.key] = c;
        const cols: Col<any>[] = [
          { key: "ticker", label: "Ticker", fmt: (_, r) => tickerCell(r), headTitle: t("Barras: volume relativo", "Bars: relative volume") },
          ...(flagHidden(id) ? [] : [{ key: "flag", label: "Flag", fmt: (_: unknown, r: any) => flagOf(r), raw: (r: any) => (r.xd ? "xd" : r.delayed ? "d" : ""),
            headTitle: t(...FLAG_LEGEND) } as Col<any>]),
          // No per-row × button: Delete (or Backspace) removes the selected row.
          // NAME sits next to the ticker and takes the spare width (ellipsis, full name in the tooltip).
          ...[...keys.filter((k) => k === "name"), ...keys.filter((k) => k !== "name")].map((k) => builtin[k] ?? fxCols.get(k) ?? (isFxKey(k) ? undefined : defs.find((x) => x.key === k) ? extraCol(defs.find((x) => x.key === k)!) : null)).filter((c): c is Col<any> => !!c),
        ];
        if (gp.on) {
          last = { rows, bench, cols: orderedCols(cols) };
          paintGrouped();
        } else {
          // kit: false — the monitor has its own Columns picker (per list), sort, export and a refresh every few seconds
          const tbl = table(rows, cols, { sortable: true, numbered: true, kit: false, sec: (r) => r.ticker, onRow: (r) => { selected = r.ticker; v.link(r.ticker); } });
          tbl.classList.add("wmon");
          // Header glyph above the volume bars (table() labels are plain text).
          const at = orderedCols(cols).findIndex((c) => c.key === "ticker");
          tbl.querySelector("thead tr")?.children[at + 1]?.prepend(el("span", { class: "wmon-hicon" }, bars5(5)));
          fill(v.body, tbl);
        }
        for (const r of rows) if (r.last != null) prev.set(r.ticker, r.last);
        const exportCols: Col<any>[] = [
          // FactSet columns are display-only: never in the CSV/TSV export or SNAP.
          ...cols.filter((c) => c.key !== "spark" && c.key !== "del" && c.key !== "flag" && !isFsField(c.key)),
          { key: "flag", label: "flag", raw: (r) => (r.xd ? "xd" : r.delayed ? "d" : "") },
          { key: "rvol", label: "rvol" },
        ];
        v.setExport(() => tableExport(`monitor_${name}`, rows, exportCols));
        const srcs = [...new Set(d.rows.map((r: any) => r.source).filter(Boolean))].join(" · ");
        v.status({ source: srcs || "—", ingested: d.time,
                   base: t("clique = carregar no grupo · Del = remover · d = não é ao vivo · xd = data ex (variação inclui o provento)",
                           "click = load into group · Del = remove · d = not live · xd = ex-date (change includes the payout)"),
                   badge: "fresh", badgeText: `${every} s` });
      } catch (e) {
        if (first) showError(v, e);
      }
    };
    await paint(true);
    const timer = setInterval(() => paint(false), every * 1000);
    v.onDispose(() => clearInterval(timer));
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

register({
  name: "GD",
  title: ["Painel gráfico", "Graphic dashboard"],
  needsSecurity: true,
  usage: "<TICKER> GD",
  help: [
    "Painel com blocos: preço, variação do dia, volume médio de 20 pregões, volatilidade de 30 dias anualizada, faixa de 52 semanas, proventos 12m e dividend yield, valor de mercado, último documento CVM. Clique num bloco para abrir a função correspondente.",
    "Tile dashboard: price, 1-day change, 20-session average volume, 30-day annualised volatility, 52-week range, trailing dividends and yield, market cap, latest CVM filing. Click a tile to open the related function.",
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
      fill(v.body,
        // The security (ticker, market, name) is shown once, in the panel header; no hero repeating it here.
        el("div", { class: "tiles", style: { gridTemplateColumns: "repeat(auto-fill, minmax(150px, 1fr))", gap: "8px", padding: "8px var(--pad)" } },
          tile(t("Preço", "Price"), "60D", num(last.close), "", sparkline(closes, 120, 34, "var(--chart-line)"), undefined, () => v.run(`${s} CHART`)),
          tile("1D %Chg", "30D", `${chg > 0 ? "+" : ""}${pct(chg, 2)}`, signClass(chg), retBars),
          tile("20D AVAT", "20D", big(avat), "", bars(vols)),
          tile(t("Volat. 30D", "30D Vol"), t("anual.", "ann."), pct(vol30, 1), "", sparkline(rets, 120, 34, "var(--accent)")),
          tile(t("52s Máx/Mín", "52wk High/Low"), "52W", el("span", {}, el("span", { class: "up" }, num(hi52)), " / ", el("span", { class: "down" }, num(lo52))), "", rangeBar(lo52, hi52, last.close)),
          tile(t("Proventos 12m", "Dividends 12M"), "12M", `${cur} ${num(dps, 2)}`, "", null, `DY ${pct(dps / last.close, 2)} · ${divs.length} ${t("eventos", "events")}`, () => v.run(`${s} DIV`)),
          tile(t("Valor de mercado", "Market cap"), "", q.market_cap ? `${cur} ${big(q.market_cap)}` : "—", "", null, q.volume ? `Vol ${big(q.volume)}` : undefined, () => v.run(`${s} DESC`)),
          tile(t("Último documento", "Latest filing"), sec?.security?.market === "US" ? "SEC" : "CVM", lastDoc ? date(lastDoc.delivered) : "—", "", null, lastDoc ? `${lastDoc.category}: ${lastDoc.subject}`.slice(0, 70) : undefined, () => v.run(`${s} CN`)),
          tile(t("Demonstrações", "Financials"), "DFP", el("span", { class: "lbl" }, "FIN »"), "", null, t("DRE · Balanço · DFC", "IS · BS · CF"), () => v.run(`${s} FIN`)),
          sec?.consensus ? (() => {
            const c = sec.consensus;
            const n = c.strongBuy + c.buy + c.hold + c.sell + c.strongSell;
            const score = n ? (c.strongBuy * 5 + c.buy * 4 + c.hold * 3 + c.sell * 2 + c.strongSell) / n : null;
            return tile(t("Consenso", "Consensus"), c.period?.slice(0, 7) ?? "", score ? num(score, 2) : "—", score && score >= 3.5 ? "up" : score && score < 2.5 ? "down" : "",
              null, `${c.strongBuy + c.buy} ${t("compra", "buy")} · ${c.hold} ${t("neutro", "hold")} · ${c.sell + c.strongSell} ${t("venda", "sell")}`, () => v.run(`${s} DESC`));
          })() : null,
          sec?.metrics?.pe != null ? tile("P/E", "TTM", num(sec.metrics.pe, 1), "", null, `EV/EBITDA ${sec.metrics.ev_ebitda != null ? num(sec.metrics.ev_ebitda, 1) : "—"} · Beta ${sec.metrics.beta != null ? num(sec.metrics.beta, 2) : "—"}`) : null,
          sec?.coin ? tile("Rank", "CoinGecko", `#${sec.coin.rank ?? "—"}`, "", null, `${t("cap.", "mcap")} ${big(sec.coin.mcap)} · ATH ${num(sec.coin.ath)}`) : null,
        ));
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
                                          others: g.others })),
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
        onRow: (r) => (canView(r.link) ? openDoc(v, r, () => v.retail(v.ctx.tails)) : r.link && window.open(r.link, "_blank", "noopener")) }));
      v.setExport(() => tableExport(`${s}_noticias`, items, cols));
      v.status({ source: br ? "CVM IPE + feed Brasil" : "SEC + Finnhub", badge: "fresh", badgeText: `${items.length}` });
    } catch (e) {
      showError(v, e);
    }
  },
});

// NEWS tails: regions (BR, US, CRYPTO, DOCS; none = BR), OFICIAL or IMPRENSA, T:<topic> and P:<outlet> (several of
// each = any of them), FONTES, and one Q:<term> per search term ("_" stands for a space, "|" for "or"). Regions,
// kinds, topics and outlets are multiple choices in Opções. A feed ("Criar feed") is a named panel tab holding such tails.
const NEWS_REGIONS: [id: string, pt: string, en: string][] = [["BR", "Brasil", "Brazil"], ["US", "EUA", "US"], ["CRYPTO", "Cripto", "Crypto"], ["DOCS", "Docs CVM", "CVM filings"]];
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
  tails: ["BR", "US", "CRYPTO", "DOCS", "OFICIAL", "IMPRENSA", "FONTES"],
  usage: "NEWS [BR] [US] [CRYPTO] [DOCS] [FONTES] [OFICIAL|IMPRENSA] [Q:termo]",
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
          needsKeyCard("anthropic", "Anthropic (IA)", { run: (c) => v.run(c), compact: true }),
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
      aiSt);
    paintAi();
    const keepScroll = (draw: () => void) => { const s = v.body.scrollTop; draw(); v.body.scrollTop = s; };
    const regionLabel = (r: string) => { const [, pt, en] = NEWS_REGIONS.find(([x]) => x === r)!; return t(pt, en); };
    loading(v, regions.map(regionLabel).join(" + "));

    // Every region is fetched each minute (the worker caches Finnhub and the CVM file); rows from several regions
    // merge into one list by time.
    const fetchRegion = (r: string) => (r === "BR"
      ? api(`/api/news?${qs({ kind: kinds.length === 1 ? kinds[0] : "", topic: topics.join(","), publisher: pubs.join(","), q })}`, { signal: v.signal })
      : api(`/api/news?${qs({ limit: 200, region: r, q })}`, { signal: v.signal }));
    const paint = async (first: boolean) => {
      const got = await Promise.all(regions.map((r) => fetchRegion(r).then((d) => ({ r, d }), (e) => ({ r, e }))));
      if (v.signal.aborted) return;
      const ok = got.filter((x): x is { r: string; d: any } => "d" in x);
      const failed = got.filter((x): x is { r: string; e: any } => "e" in x);
      if (!ok.length) return first ? showError(v, failed[0].e) : undefined;
      const br = ok.find((x) => x.r === "BR")?.d;
      if (br) feed = br;
      const all = ok.flatMap(({ r, d }) => (r === "BR" ? d.groups.map((g: any) => ({ ...g, region: r })) : d.items.map((x: any) => flatRow(x, r))));
      if (ok.length > 1) all.sort((a: any, b: any) => (Date.parse(b.latest) || 0) - (Date.parse(a.latest) || 0));
      const draw = () => {
        if (showSources && br) return fill(v.body, sourcesTable(v, br.sources));
        const rows = arrange(all, (g: any) => g.key, prefs, storyWeight);
        fill(v.body, rows.length ? storyTable(v, rows, prefs)
          : el("div", { class: "empty" }, all.length ? t("Nenhuma notícia relevante (4–5) agora — veja Opções.", "No relevant (4–5) news right now — see Options.")
            : t("Nenhuma notícia com esses filtros (a primeira coleta leva ~1 min).", "No news with these filters (the first poll takes ~1 min).")));
        v.setExport(() => ({ name: "noticias", header: ["hora", "regiao", "fonte", "manchete", "traducao", "relevancia", "tickers", "temas", "url", "tambem_em"],
          rows: rows.map((g: any) => [g.published_at ?? g.collected_at ?? g.latest, g.region, g.publisher, g.title, shownTr(verdictOf(g.key), prefs), rated(verdictOf(g.key), prefs)?.score ?? "",
                                      g.tickers.join(" "), g.topics.join(" "), g.url, g.others.map((o: any) => o.publisher).join(" ")]) }));
      };
      first ? draw() : keepScroll(draw);
      const hiddenTotal = br ? Object.values(br.hidden as Record<string, number>).reduce((a, n) => a + n, 0) : 0;
      const newsTab = v.tool.querySelector(".nws-tabs button");
      if (newsTab) newsTab.setAttribute("title", br && hiddenTotal
        ? `${t("Fora do tema", "Off-topic")}: ${Object.entries(br.hidden as Record<string, number>).map(([k, n]) => `${offReason(k)} ${n}`).join(", ")}` : "");
      const counts = ok.map(({ r, d }) => `${regionLabel(r)} ${r === "BR" ? d.total_groups : d.items.length}`);
      v.status({ source: [...new Set([br ? t(`${br.sources.filter((s: any) => s.enabled).length} fontes`, `${br.sources.filter((s: any) => s.enabled).length} sources`) : "",
                          ...ok.filter((x) => x.r !== "BR").map((x) => (x.r === "DOCS" ? "CVM IPE" : "Finnhub"))])].filter(Boolean).join(" + "),
                 base: [regions.length > 1 ? counts.join(" · ") : br ? `${br.total_groups} ${t("notícias", "stories")} · ${br.items} ${t("matérias", "items")}` : `${all.length} ${t("notícias", "stories")}`,
                        br ? `${hiddenTotal} ${t("fora do tema", "off-topic")}` : "",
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
    const timer = setInterval(() => paint(false), 60_000);
    v.onDispose(() => clearInterval(timer));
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
    const timer = setInterval(() => paint(false), 120_000);
    v.onDispose(() => clearInterval(timer));
  },
});
