// Panel manager: a desktop of panel windows (any number, zero = empty workspace). Every panel is a free window that
// can be dragged by its header and resized from any edge or corner, over the others; with window snapping on
// (settings.snap, like Windows' Snap) windows dragged to a side or corner snap into a layout that re-arranges itself.
// Also: colour-linked groups (A–F), pin, back-stack, per-panel status line, export. The search/command line writes into the
// active panel (or opens a panel when there is none); a security change is broadcast to other unpinned panels in the
// same group.
// Panel header (modern shell, one 28 px row): [link icon in the group colour ▾ group menu] [security ▾ related
// functions] [function ▾ picker] [title] [state pill] … [number] [gear = Options (90 Actions · 91 Output · 92 Settings)]
// [? help] [↗ pop out] [□ maximise] [× close]. The red numbered action bar (.pact) stays in the DOM but is hidden;
// "90 GO" etc. open those menus anchored to the gear.
import { api, exportManifests } from "./api";
import type { PriceBarV1, PricesV1 } from "./contracts.gen";
import { ctxToCommand, lookup, parse, registry, secLabel } from "./command";
import { openSettings, SETTINGS_FNS } from "./settingsdialog";
import { big, curSym, date, dateTime, num, t } from "./format";
import { closeMenu, menuOpen, openMenu, pickMenu, type MenuItem } from "./menus";
import { svgIcon } from "./shell/topbar";
import { secPill, subscribeMarkets } from "./shell/markets";
import { load, pushHistory, save, settings, saveSettings, type Settings } from "./state";
import type { Ctx, ExportData, StatusInfo, View } from "./types";
import { downloadCsv, el, emptyState, sparkline, toast, toTsv } from "./ui";
import { nextSteps } from "./nextsteps";
import { openRelated } from "./relatedmenu";
import { pickFunction } from "./fnpicker";
import { saveSnapshot } from "./functions/tools";
import { WINDOW_ID, WINMODE_KEY, channel, closeThisWindow, openPanelWindow, post, raiseThisWindow, setMainWindowBar, windowRect, winModeOn,
         type WinMsg, type WinRect } from "./windows";
import { isTauri } from "./api";
import { ribbonOn, setRibbon } from "./shell/ribbon";
import { at, autoInsert, dropAt, ids, insert, isQuad, mapIds, preset, prune, rects, remove, replace, splits, tidy, transpose,
         type Rect, type Side, type Target, type Tile } from "./tiling";
import { GAP, cascade as cascadeBoxes, clampMove, covered, freeSpot, magnetMove, magnetResize, resizePx, tileBox, tilePx,
         toBox, toPx, zoneAt, type Box, type Dir, type Px } from "./desktop";

/** Display label in the terminal convention (command.ts, shared with the screen kit): "PETR4 BZ Equity". */
export { secLabel };
const shortLabel = (sec: string) => secLabel(sec).replace(/ (Equity|Crypto|Index|Comdty|Curncy)$/, "");

interface Quote { last: number | null; chg: number | null; pct: number | null; vol: number | null; open: number | null; high: number | null; low: number | null; date: string | null;
                 /** last closes for the sparkline (oldest first), the quote currency and source */ spark: number[]; currency: string | null; source: string | null }
const quoteCache = new Map<string, { at: number; q: Promise<Quote> }>();

/** Last bar + previous close from the worker's price endpoint, cached for 60 s per security. */
function quoteFor(sec: string): Promise<Quote> {
  const hit = quoteCache.get(sec);
  if (hit && Date.now() - hit.at < 60_000) return hit.q;
  const q = api<PricesV1>(`/api/prices/${sec}`).then((d) => {
    const bars = d.bars.filter((b): b is PriceBarV1 & { close: number } => b.close != null);
    const last = bars[bars.length - 1], prev = bars[bars.length - 2];
    if (!last) throw new Error("no bars");
    const chg = prev ? last.close - prev.close : null;
    return { last: last.close, chg, pct: prev && chg != null ? (chg / prev.close) * 100 : null, vol: last.volume ?? null,
             open: last.open ?? null, high: last.high ?? null, low: last.low ?? null, date: last.date,
             spark: bars.slice(-30).map((b: any) => b.close), currency: d.security?.currency ?? null, source: last.source ?? null };
  });
  q.catch(() => quoteCache.delete(sec));
  quoteCache.set(sec, { at: Date.now(), q });
  return q;
}

/** Colour palette for up/down (":palette"): "cb" swaps green/red for blue/orange, which colour-blind users tell apart.
 *  Stored apart from the theme (it combines with every theme) and applied as <html data-palette="cb">; the CSS tokens
 *  --up/--down/--heat-up/--heat-down change with it, so tables, cells and charts (which read the tokens when drawn) follow. */
const PALETTE_KEY = "pbb.palette";
type Palette = "default" | "cb";
const PALETTE_WORDS: Record<string, Palette> = { cb: "cb", daltonico: "cb", "daltônico": "cb", colorblind: "cb", "blue-orange": "cb",
  default: "default", padrao: "default", "padrão": "default", normal: "default", "green-red": "default" };
export const palette = (): Palette => (load<string>(PALETTE_KEY, "default") === "cb" ? "cb" : "default");
function applyPalette(p: Palette) {
  if (p === "cb") document.documentElement.dataset.palette = "cb";
  else delete document.documentElement.dataset.palette;
}

export const GROUPS = ["A", "B", "C", "D", "E", "F"] as const;
type Group = (typeof GROUPS)[number] | null;

interface PanelState {
  id: number;
  group: Group;
  pinned: boolean;
  ctx: Ctx | null;
  back: Ctx[];
  /** Token of the separate window this panel was popped out to (its slot here shows a placeholder). */
  detached?: string;
  /** Free-window rectangle (fractions of the desktop). While the panel is snapped into the layout this is the size it
   *  goes back to when dragged out. Every loaded panel has one; saves from the tiled era had none for tiled panels. */
  float?: Box;
  /** Stacking order: the higher, the more in front. */
  z?: number;
  /** Tabs (the strip under the header, "+" adds one). Each keeps its own command, back-stack and name; the active
   *  tab's command and back-stack are the live ctx/back above, so its entry here may be stale. Absent = one tab. */
  tabs?: PanelTab[];
  /** Index of the active tab. */
  tab?: number;
  /** Content zoom (Ctrl+wheel over the panel; 1 = 100%). */
  zoom?: number;
}

/** Drag data type of a security (W rows, ticker chips, [data-sec] elements): dropping it on a panel loads it there. */
export const TICKER_DRAG = "text/pbb-ticker";
const ZOOMS = [0.7, 0.8, 0.9, 1, 1.1, 1.2, 1.35, 1.5, 1.75, 2];

interface PanelTab {
  ctx: Ctx | null;
  back: Ctx[];
  /** Name given by the user (double-click the tab); unnamed tabs show their function. */
  name?: string;
}

/** A workspace (formerly "view"): its panels (each with its free-window rectangle), the last layout preset and the
 *  snapped layout (null when no panel is snapped). */
export interface ViewDef {
  layout: typeof settings.layout;
  panels: PanelState[];
  tree?: Tile | null;
  /** The workspace's own windows on the other monitors (popped-out panels) and where they were, as Bloomberg views
   *  span every screen. Absent in saves from before: opening such a workspace leaves open windows alone. */
  windows?: SavedWindow[];
}

export interface SavedWindow { panel: PanelState; rect: WinRect }

const P = (id: number, group: Group, fn: string, security?: string, tails: string[] = []): PanelState =>
  ({ id, group, pinned: false, ctx: { fn, security, tails }, back: [] });

/** Recipes ("receitas"): a common task opened as one workspace whose panels share link group A, so a ticker typed in
 *  any of them reaches the others. Keys are namespaced ("recipe:…") so they never collide with a workspace the user
 *  saved under the same words. Panel: [function, security?, tails?]. */
type RecipePanel = [fn: string, security?: string, tails?: string[]];
export interface Recipe { key: string; label: [pt: string, en: string]; blurb: [pt: string, en: string]; panels: RecipePanel[] }
export const RECIPES: Recipe[] = [
  { key: "recipe:company", label: ["Analisar empresa", "Analyse a company"],
    blurb: ["Descrição, demonstrações, gráfico, comparáveis, documentos e estimativas do mesmo ativo", "Description, financials, chart, comparables, filings and estimates of one security"],
    panels: [["DESC", "PETR4"], ["FIN", "PETR4"], ["CHART", "PETR4"], ["COMP", "PETR4"], ["DOCS", "PETR4"], ["EST", "PETR4"]] },
  { key: "recipe:portfolio", label: ["Revisar carteira", "Review the portfolio"],
    blurb: ["Posições, desempenho, risco, exposições e atribuição", "Positions, performance, risk, exposures and attribution"],
    panels: [["PORT"], ["PERF"], ["RISK"], ["EXPO"], ["ATTR"]] },
  { key: "recipe:macro", label: ["Macro do dia", "Today's macro"],
    blurb: ["Monitor global, agenda, Focus e curva de juros", "Global monitor, calendar, Focus survey and the yield curve"],
    panels: [["GMM"], ["CAL"], ["FOCUS"], ["CURVE", undefined, ["BR"]]] },
  { key: "recipe:flow", label: ["Fluxo", "Flows"],
    blurb: ["Fluxo cambial, liquidez e dólar", "FX flows, liquidity and the dollar"],
    panels: [["FLOW"], ["LIQ"], ["USD"]] },
  { key: "recipe:credit", label: ["Crédito privado", "Private credit"],
    blurb: ["Debêntures, spreads de crédito e a curva", "Debentures, credit spreads and the curve"],
    panels: [["DEB"], ["CRED"], ["CURVE", undefined, ["BR"]]] },
  { key: "recipe:quant", label: ["Fatores e quant", "Factors and quant"],
    blurb: ["Fatores, fatores Brasil, backtest por regras e vol-targeting", "Factors, Brazil factors, rule back-test and vol targeting"],
    panels: [["FACT"], ["FCTR"], ["RBT", "PETR4"], ["VTGT"]] },
  { key: "recipe:options", label: ["Opções", "Options"],
    blurb: ["Grade de opções, superfície de vol, vol implícita histórica e backtest de estratégias", "Option chain, vol surface, implied-vol history and strategy back-test"],
    panels: [["OPT", "PETR4"], ["IVS", "PETR4"], ["HIVG", "PETR4"], ["OBT", "PETR4"]] },
];
/** Arrangement by panel count: 3 = one large and two stacked, 4 = 2×2, more = an even grid. */
const recipeLayout = (n: number): ViewDef["layout"] => (n === 3 ? "1p2" : n === 4 ? "2x2" : "auto");
const recipeView = (r: Recipe): ViewDef =>
  ({ layout: recipeLayout(r.panels.length), panels: r.panels.map(([fn, sec, tails], i) => P(i + 1, "A", fn, sec, tails ?? [])) });

/** Built-in workspaces (templates). User workspaces, and edited built-ins (same name), are saved in localStorage. */
export const VIEWS: Record<string, ViewDef> = {
  Main: { layout: "2x2", panels: [P(1, "B", "W"), P(2, "B", "CHART", "PETR4", ["3M", "VS", "VALE3"]), P(3, "B", "GD", "PETR4"), P(4, null, "NEWS")] },
  "Sec Analysis": { layout: "2x2", panels: [P(1, "B", "DESC", "PETR4"), P(2, "B", "FIN", "PETR4"), P(3, "B", "CHART", "PETR4"), P(4, "B", "CN", "PETR4")] },
  Macro: { layout: "2x2", panels: [P(1, "C", "MACRO", undefined, ["BR"]), P(2, "C", "SERIES", undefined, ["SGS:432"]), P(3, "C", "SERIES", undefined, ["SGS:1"]), P(4, null, "BOND", undefined, ["NTN-B", "2035"])] },
  ...Object.fromEntries(RECIPES.map((r) => [r.key, recipeView(r)])),
};

/** On-screen names of the built-in workspaces (the keys above are stored in pbb.view / pbb.views and never change). */
export const VIEW_LABELS: Record<string, [pt: string, en: string]> = {
  Main: ["Principal", "Main"], "Sec Analysis": ["Análise de ativo", "Security analysis"], Macro: ["Macro", "Macro"],
  ...Object.fromEntries(RECIPES.map((r) => [r.key, r.label])),
};

class Panel {
  root: HTMLElement;
  titleEl: HTMLElement;
  toolEl: HTMLElement;
  bodyEl: HTMLElement;
  statusEl: HTMLElement;
  /** Footer halves: the status line (source · ingested · badge) and the next-step links. */
  infoEl: HTMLElement;
  nextEl: HTMLElement;
  gchip: HTMLElement;
  pill: HTMLElement;
  maxBtn: HTMLButtonElement | null;
  abort: AbortController | null = null;
  disposers: (() => void)[] = [];
  exporter: (() => ExportData) | null = null;
  exportManifests: unknown[] = [];  // C12: declared with setExport, sent by SNAP
  lastStatus: StatusInfo | null = null;

  actEl: HTMLElement;
  quoteEl: HTMLElement;
  secSel: HTMLElement;
  /** The panel's own command line (Terminal Classic: blue arrow, block caret, under the header). */
  cmdEl: HTMLElement;
  cmdIn: HTMLInputElement;
  /** Commands left by "<" (back), for ">" (forward); a new command clears them. */
  fwd: Ctx[] = [];
  private goingFwd = false;
  /** The subtitle the shown function set (View.subtitle); cleared when the panel shows something else. */
  fnSub = "";
  /** The open "Related Functions Menu" overlay (relatedmenu.ts). */
  related: { pick: (n: number) => boolean; close: () => void } | null = null;
  quoteSeq = 0;
  /** Function menu row (View.menu) and the tab strip under it. */
  menuEl: HTMLElement;
  tabsEl: HTMLElement;
  /** Gear the function put on the active tab (View.tabGear). */
  gear: { fn: (anchor: HTMLElement) => void; title: string } | null = null;
  /** The function's own right-click entries (View.tabMenu). */
  fnMenu: (() => MenuItem[]) | null = null;

  constructor(public s: PanelState, private mgr: PanelManager) {
    this.gchip = el("button", { type: "button", class: "gchip",
                                onclick: (e: Event) => { e.stopPropagation(); openMenu(e.currentTarget as HTMLElement, this.groupItems(), { plain: true }); } });
    this.secSel = el("span", { class: "secsel", role: "button",
                               onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, this.relatedItems()) });
    this.pill = el("span", { class: "spill", hidden: true });
    // Titles and aria-labels are set in paintChrome(), so a language switch (which re-shows panels) updates them.
    const iconBtn = (name: string, run: (b: HTMLElement) => void, cls = "") =>
      el("button", { type: "button", class: `pib ${cls}`,
                     onclick: (e: Event) => { e.stopPropagation(); run(e.currentTarget as HTMLElement); } }, svgIcon(name));
    this.maxBtn = mgr.solo ? null : iconBtn("max", () => this.mgr.toggleMax(this), "pmax");
    const opts = iconBtn("gear", (b) => openMenu(b, this.optionItems()), "opts");
    const navBtn = (cls: string, text: string, run: () => void) =>
      el("button", { type: "button", class: `pnav ${cls}`, onclick: (e: Event) => { e.stopPropagation(); run(); } }, text);
    this.titleEl = el("div", { class: "ptitle" },
      navBtn("pback", "<", () => this.goBack()),
      navBtn("pfwd", ">", () => this.goForward()),
      this.gchip,
      this.secSel,
      el("span", { class: "fn pick", role: "button",
                   onclick: (e: Event) => { e.stopPropagation(); this.pickFn(e.currentTarget as HTMLElement); } }),
      el("span", { class: "sub" }),
      el("span", { class: "prel", role: "button", onclick: (e: Event) => { e.stopPropagation(); this.openRelatedMenu(e.currentTarget as HTMLElement); } }),
      this.pill,
      el("span", { class: "pn" }, String(s.id)),
      el("span", { class: "tools" },
        opts,
        iconBtn("help", () => this.mgr.run(`HELP ${this.s.ctx?.fn ?? ""}`.trim(), this), "phelp"),
        mgr.solo ? null : iconBtn("popout", () => this.mgr.detach(this), "ppop"),
        this.maxBtn,
        iconBtn("close", () => (mgr.solo ? closeThisWindow() : this.mgr.closePanel(this)), "pclose")));
    const bar = (n: number, label: string, items: () => MenuItem[]) =>
      el("button", { "data-menu": n, onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, items()) }, `${n}) ${label} ▾`);
    this.actEl = el("div", { class: "pact" },
      el("span", { class: "pact-sec", "data-sec": "" }),
      bar(90, "Actions", () => this.actionItems()),
      bar(91, "Output", () => this.outputItems()),
      bar(92, "Settings", () => this.settingsItems()),
      el("span", { class: "ptl" }));
    // Command line of this panel: what is typed here runs here (the top bar's line runs in the active panel).
    this.cmdIn = el("input", { class: "pcmd-in", type: "text", spellcheck: "false", autocomplete: "off" }) as HTMLInputElement;
    const mirror = el("span", { class: "pcmd-mirror", "aria-hidden": "true" });
    const caret = el("span", { class: "pcmd-caret", "aria-hidden": "true" });
    const moveCaret = () => {
      mirror.textContent = this.cmdIn.value.slice(0, this.cmdIn.selectionStart ?? this.cmdIn.value.length);
      caret.style.left = `${Math.max(0, mirror.offsetWidth - this.cmdIn.scrollLeft)}px`;
    };
    for (const ev of ["input", "keyup", "click", "focus", "select"]) this.cmdIn.addEventListener(ev, moveCaret);
    this.cmdIn.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        e.stopPropagation();
        const cmd = this.cmdIn.value.trim();
        this.cmdIn.value = "";
        moveCaret();
        if (cmd) this.mgr.run(cmd, this);
      } else if (e.key === "Escape") {
        e.stopPropagation();
        this.cmdIn.value = "";
        moveCaret();
        this.cmdIn.blur();
      }
    });
    this.cmdEl = el("div", { class: "pcmd", onclick: () => this.cmdIn.focus() },
      el("div", { class: "pcmd-box" }, el("span", { class: "pcmd-ar" }), el("span", { class: "pcmd-wrap" }, this.cmdIn, mirror, caret)));
    this.quoteEl = el("div", { class: "pquote" });
    this.menuEl = el("div", { class: "pmenu" });
    this.tabsEl = el("div", { class: "ptabs", role: "tablist" });
    this.toolEl = el("div", { class: "ptool" });
    this.bodyEl = el("div", { class: "pbody", tabindex: "0" });
    this.infoEl = el("span", { class: "pst" });
    this.nextEl = el("nav", { class: "pnext", hidden: true });
    this.statusEl = el("div", { class: "pstatus" }, this.infoEl, this.nextEl);
    // Resize handles of a free window: four edges and four corners (hidden while snapped); the bottom-right corner is
    // also the visible grip.
    const grips = (["n", "s", "e", "w", "nw", "ne", "sw", "se"] as Dir[]).map((d) =>
      el("div", { class: `rz rz-${d}${d === "se" ? " fresize" : ""}`, onpointerdown: (e: PointerEvent) => this.mgr.resizeWindow(this, d, e) }));
    this.root = el("section", { class: "panel", "data-id": s.id, role: "region", "aria-label": t(`Painel ${s.id}`, `Panel ${s.id}`),
                                onmousedown: () => this.mgr.activate(this) },
      this.titleEl, this.cmdEl, this.menuEl, this.tabsEl, this.actEl, this.quoteEl, this.toolEl, this.bodyEl, this.statusEl, ...grips);
    const control = (e: Event) => (e.target as HTMLElement).closest("button, .fn, .secsel, .prel, .opts, .gchip, .spill, input, select");
    this.titleEl.addEventListener("dblclick", (e) => { if (!control(e) && !mgr.solo) this.mgr.toggleMax(this); });
    this.titleEl.addEventListener("contextmenu", (e) => {
      if ((e.target as HTMLElement).closest("[data-sec]")) return; // the header's security: secactions.ts
      e.preventDefault();
      this.mgr.activate(this);
      const at = el("span", { style: { position: "fixed", left: `${e.clientX}px`, top: `${e.clientY}px`, width: "0", height: "0" } });
      document.body.append(at);
      openMenu(at, this.tabItems(this.tabIndex()), { plain: true });
      setTimeout(() => at.remove(), 0); // the menu has its position already
    });
    this.titleEl.addEventListener("pointerdown", (e) => {
      if (e.button === 0 && !control(e)) this.mgr.beginDrag(this, e);
    });
    this.root.addEventListener("keydown", (e) => {
      if (e.ctrlKey && e.key.toLowerCase() === "c" && !window.getSelection()?.toString() && this.exporter) {
        navigator.clipboard?.writeText(toTsv(this.exporter())).then(() => toast(t("Tabela copiada (TSV)", "Table copied (TSV)")));
      }
    });
    // Ctrl+wheel zooms this panel's content (not the whole window, as the WebView would).
    this.root.addEventListener("wheel", (e) => {
      if (!e.ctrlKey) return;
      e.preventDefault();
      this.stepZoom(e.deltaY < 0 ? 1 : -1);
    }, { passive: false });
    // Drops: a tab dragged from another panel moves here; a security (W row, ticker chip…) loads into this panel.
    this.root.addEventListener("dragover", (e) => {
      const tab = this.mgr.dragTab;
      if (tab ? tab.panel !== this : e.dataTransfer?.types.includes(TICKER_DRAG)) {
        e.preventDefault();
        this.root.classList.add("pdrop");
      }
    });
    this.root.addEventListener("dragleave", (e) => { if (!this.root.contains(e.relatedTarget as Node)) this.root.classList.remove("pdrop"); });
    this.root.addEventListener("drop", (e) => {
      this.root.classList.remove("pdrop");
      if (e.defaultPrevented) return; // taken inside (a W group row, the tab strip)
      if (this.mgr.dragTab) {
        e.preventDefault();
        return this.mgr.dropTab(this);
      }
      const sec = e.dataTransfer?.getData(TICKER_DRAG);
      if (sec) {
        e.preventDefault();
        this.mgr.dropSecurity(this, sec);
      }
    });
    // The tab strip: a dragged tab drops between tabs (a bar marks the spot).
    this.tabsEl.addEventListener("dragover", (e) => {
      if (!this.mgr.dragTab) return;
      e.preventDefault();
      this.markTabDrop(this.tabDropIndex(e.clientX));
    });
    this.tabsEl.addEventListener("dragleave", (e) => { if (!this.tabsEl.contains(e.relatedTarget as Node)) this.markTabDrop(null); });
    this.tabsEl.addEventListener("drop", (e) => {
      if (!this.mgr.dragTab) return;
      e.preventDefault();
      const at = this.tabDropIndex(e.clientX);
      this.markTabDrop(null);
      this.mgr.dropTab(this, at);
    });
    this.paintChrome();
    this.applyZoom();
  }

  // ---- zoom ----
  stepZoom(dir: 1 | -1 | 0) {
    const cur = this.s.zoom ?? 1;
    const i = ZOOMS.findIndex((z) => z >= cur - 1e-6);
    const next = dir === 0 ? 1 : ZOOMS[Math.min(ZOOMS.length - 1, Math.max(0, (i < 0 ? 3 : i) + dir))];
    if (next === cur) return;
    this.s.zoom = next === 1 ? undefined : next;
    this.applyZoom();
    this.mgr.persist();
    toast(t(`Zoom do painel ${this.s.id}: ${Math.round(next * 100)}% (Ctrl+0 volta a 100%)`, `Panel ${this.s.id} zoom: ${Math.round(next * 100)}% (Ctrl+0 resets)`), 1600);
  }

  /** CSS zoom on the panel's content (header and tab strip stay at their size, as in the terminal). */
  applyZoom() {
    const z = this.s.zoom && this.s.zoom !== 1 ? String(this.s.zoom) : "";
    for (const n of [this.bodyEl, this.toolEl, this.quoteEl]) n.style.zoom = z;
    this.root.classList.toggle("zoomed", !!z);
  }

  /** Where a tab dropped at clientX goes in the strip (before the first tab whose middle is to its right). */
  private tabDropIndex(x: number): number {
    const tabs = [...this.tabsEl.querySelectorAll<HTMLElement>(".ptab")];
    const i = tabs.findIndex((b) => { const r = b.getBoundingClientRect(); return x < r.left + r.width / 2; });
    return i < 0 ? tabs.length : i;
  }

  private markTabDrop(at: number | null) {
    const tabs = [...this.tabsEl.querySelectorAll<HTMLElement>(".ptab, .ptab-add")];
    tabs.forEach((b, i) => b.classList.toggle("pt-drop", i === at));
  }

  paintChrome() {
    const g = this.s.group;
    this.gchip.replaceChildren(svgIcon(this.s.pinned ? "pin" : "link", 14), ...(g ? [el("b", {}, g)] : []));
    this.gchip.style.color = g ? `var(--g-${g.toLowerCase()})` : "";
    this.gchip.classList.toggle("on", !!g);
    this.gchip.classList.toggle("pinned", this.s.pinned);
    this.gchip.title = `${g ? t(`Grupo ${g}`, `Group ${g}`) : t("Sem grupo", "No group")}${this.s.pinned ? t(" · fixado", " · pinned") : ""}` +
      t(" — clique para trocar o grupo ou fixar", " — click to change the group or pin");
    const def = this.s.ctx && registry.get(this.s.ctx.fn);
    const sec = this.s.ctx?.security;
    (this.titleEl.querySelector(".fn") as HTMLElement).textContent = this.s.ctx ? this.s.ctx.fn : t("Função", "Function");
    const sub = this.titleEl.querySelector(".sub") as HTMLElement;
    if (this.fnSub) { sub.textContent = this.fnSub; sub.dataset.fn = "1"; }
    else {
      sub.textContent = def ? t(...def.title) + (this.s.ctx!.tails.length ? " · " + this.s.ctx!.tails.join(" ") : "") : "";
      delete sub.dataset.fn;
    }
    // "PETR4 BZ" + " Equity" (the yellow-key word shows in Terminal Classic, as in the terminal's header).
    const kind = sec ? secLabel(sec).slice(shortLabel(sec).length) : "";
    this.secSel.replaceChildren(sec ? shortLabel(sec) : t("sem ativo", "no security"), ...(kind ? [el("span", { class: "ss-kind" }, kind)] : []));
    // The security in the header is a [data-sec] element: right-click for its functions, drag it onto another panel.
    if (sec) this.secSel.dataset.sec = sec;
    else delete this.secSel.dataset.sec;
    this.secSel.title = `${sec ? `${secLabel(sec)} · ` : ""}${t("funções relacionadas", "related functions")}`;
    // Functions that take no security (BOND, MACRO, NEWS…) show no security selector.
    this.secSel.style.display = def && !def.needsSecurity ? "none" : "";
    (this.actEl.querySelector(".ptl") as HTMLElement).textContent = def ? t(...def.title) : "";
    // The red bar opens with the security in an amber box (when the function takes one), as on every terminal screen.
    const box = this.actEl.querySelector(".pact-sec") as HTMLElement;
    box.textContent = sec && def?.needsSecurity ? secLabel(sec) : "";
    box.hidden = !box.textContent;
    if (sec) box.dataset.sec = sec;
    const labels: Record<string, [string, string]> = { 90: ["Ações", "Actions"], 91: ["Saída", "Output"], 92: ["Configurações", "Settings"] };
    this.actEl.querySelectorAll<HTMLElement>("[data-menu]").forEach((b) => {
      const n = b.dataset.menu!;
      b.replaceChildren(el("span", { class: "nmark" }, `${n})`), ` ${t(...labels[n])}`, el("span", { class: "pact-dd" }, "▾"));
    });
    (this.titleEl.querySelector(".prel") as HTMLElement).replaceChildren(t("Funções relacionadas", "Related Functions Menu"), el("span", { class: "prel-ar" }, "»"));
    (this.titleEl.querySelector(".pback") as HTMLButtonElement).disabled = !this.s.back.length;
    (this.titleEl.querySelector(".pfwd") as HTMLButtonElement).disabled = !this.fwd.length;
    this.cmdIn.setAttribute("aria-label", t(`Linha de comando do painel ${this.s.id}`, `Panel ${this.s.id} command line`));
    this.paintTips();
    this.paintPill();
    this.paintMaxIcon();
    this.paintTabs();
  }

  // ---- tabs ----
  /** The tabs with the live command in the active one (a copy: saved workspaces share these arrays). */
  tabsNow(): PanelTab[] {
    const tabs = (this.s.tabs?.length ? this.s.tabs : [{ ctx: null, back: [] }]).map((x) => ({ ...x }));
    const i = this.tabIndex(tabs.length);
    tabs[i] = { ...tabs[i], ctx: this.s.ctx, back: this.s.back };
    return tabs;
  }

  tabIndex(n = this.s.tabs?.length || 1): number {
    return Math.min(Math.max(this.s.tab ?? 0, 0), n - 1);
  }

  /** Store the tabs; one unnamed tab is stored as no tabs at all. */
  private setTabs(tabs: PanelTab[], i: number) {
    if (tabs.length > 1 || tabs[0]?.name) {
      this.s.tabs = tabs;
      this.s.tab = i;
    } else {
      delete this.s.tabs;
      delete this.s.tab;
    }
  }

  tabLabel(x: PanelTab): string {
    if (x.name) return x.name;
    if (!x.ctx) return t("Nova aba", "New tab");
    const def = registry.get(x.ctx.fn);
    if (x.ctx.security && def?.needsSecurity) return `${shortLabel(x.ctx.security)} ${x.ctx.fn}`;
    return def ? t(...def.title) : x.ctx.fn;
  }

  /** Tab text as on the terminal: the function's mnemonic in small bold, then the security ("DES PETR4 BZ Equity") or,
   *  for functions without one, their title ("TOP Notícias"). Named tabs show their name. */
  tabParts(x: PanelTab, label: string): (string | HTMLElement)[] {
    if (x.name || !x.ctx) return [label];
    const def = registry.get(x.ctx.fn);
    const rest = x.ctx.security && def?.needsSecurity ? secLabel(x.ctx.security) : def ? t(...def.title) : "";
    return [el("b", { class: "ptab-fn" }, x.ctx.fn), rest ? ` ${rest}` : ""];
  }

  private openTab(tabs: PanelTab[], i: number) {
    this.setTabs(tabs, i);
    this.s.back = [...tabs[i].back];
    this.fwd = [];  // ">" belongs to the tab whose history it came from
    const ctx = tabs[i].ctx;
    if (ctx) this.show(ctx, false);
    else {
      this.showEmpty();
      this.mgr.persist();
    }
  }

  /** "+": a new empty tab; the command line then writes into it. Opens `ctx` instead when given (NEWS "Criar feed"). */
  addTab(ctx: Ctx | null = null, name?: string) {
    const tabs = this.tabsNow();
    tabs.push({ ctx, back: [], ...(name ? { name } : {}) });
    this.openTab(tabs, tabs.length - 1);
    this.mgr.activate(this);
    if (!ctx) document.getElementById("cmd")?.focus();
  }

  switchTab(i: number) {
    if (i !== this.tabIndex()) this.openTab(this.tabsNow(), i);
  }

  closeTab(i: number) {
    if (this.tabsNow().length > 1) this.removeTab(i);
  }

  /** Take tab i out (closing, or moving it to another panel) and return it; with no tab left the panel shows empty
   *  (callers moving the last tab close the panel instead). */
  removeTab(i: number): PanelTab {
    const tabs = this.tabsNow();
    const cur = this.tabIndex(tabs.length);
    const [tab] = tabs.splice(i, 1);
    if (!tabs.length) {
      this.setTabs([{ ctx: null, back: [] }], 0);
      this.s.back = [];
      this.fwd = [];
      this.showEmpty();
    } else if (i === cur) this.openTab(tabs, Math.min(i, tabs.length - 1));
    else {
      this.setTabs(tabs, cur > i ? cur - 1 : cur);
      this.paintTabs();
    }
    this.mgr.persist();
    return tab;
  }

  /** Put a tab (moved from another panel) at position `at` and show it. */
  insertTab(tab: PanelTab, at = Infinity) {
    const tabs = this.tabsNow();
    const pos = Math.min(at, tabs.length);
    tabs.splice(pos, 0, { ...tab, back: [...tab.back] });
    this.openTab(tabs, pos);
    this.mgr.activate(this);
  }

  /** Reorder within the strip; the active tab stays active (no re-render). */
  moveTabTo(i: number, at: number) {
    const tabs = this.tabsNow();
    const active = tabs[this.tabIndex(tabs.length)];
    const [tab] = tabs.splice(i, 1);
    tabs.splice(at > i ? at - 1 : at, 0, tab);
    this.setTabs(tabs, tabs.indexOf(active));
    this.paintTabs();
    this.mgr.persist();
  }

  closeOtherTabs(i: number) {
    const tabs = this.tabsNow();
    if (i === this.tabIndex(tabs.length)) {
      this.setTabs([tabs[i]], 0);
      this.paintTabs();
      this.mgr.persist();
    } else this.openTab([tabs[i]], 0);
  }

  duplicateTab(i: number) {
    const tabs = this.tabsNow();
    tabs.splice(i + 1, 0, { ...tabs[i], back: [] });
    this.openTab(tabs, i + 1);
  }

  /** Name a tab (an empty name goes back to the function's name). */
  renameTab(i: number, name?: string) {
    const tabs = this.tabsNow();
    const v = name ?? prompt(t("Nome da aba:", "Tab name:"), this.tabLabel(tabs[i]));
    if (v == null) return;
    tabs[i] = { ...tabs[i], name: v.trim() || undefined };
    this.setTabs(tabs, this.tabIndex(tabs.length));
    this.paintTabs();
    this.mgr.persist();
  }

  /** Right-click entries of the function on screen: its own (View.tabMenu) or else its toolbar's buttons, then the
   *  security's main functions; headed by the function's name. */
  fnItems(): MenuItem[] {
    const ctx = this.s.ctx;
    const def = ctx && registry.get(ctx.fn);
    if (!ctx || !def) return [];
    let own: MenuItem[] = [];
    try { own = this.fnMenu?.() ?? []; } catch { own = []; }
    if (!own.length) {
      // No menu of its own: the toolbar's (and menu row's) buttons, as they are now (pressed = checked).
      const btns = [...this.menuEl.querySelectorAll<HTMLButtonElement>("button"), ...this.toolEl.querySelectorAll<HTMLButtonElement>("button")]
        .filter((b) => b.offsetParent && (b.textContent ?? "").trim() && !b.closest(".nws-tok"));
      own = btns.slice(0, 24).map((b) => ({ label: (b.textContent ?? "").replace(/\s+/g, " ").trim(), disabled: b.disabled,
        ...(b.classList.contains("on") || b.getAttribute("aria-pressed") === "true" ? { checked: true } : {}), run: () => b.click() }));
    }
    const sec = def.needsSecurity ? ctx.security : undefined;
    const rel: MenuItem[] = sec ? ([["DESC", "Descrição", "Description"], ["CHART", "Gráfico", "Chart"], ["CN", "Notícias", "News"],
      ["FIN", "Demonstrações", "Financials"]] as [string, string, string][]).filter(([fn]) => fn !== ctx.fn && registry.has(fn))
      .map(([fn, pt, en], k) => ({ label: `${fn} — ${t(pt, en)}`, ...(k ? {} : { head: shortLabel(sec), sep: true }), run: () => this.mgr.run(`${sec} ${fn}`, this) })) : [];
    const head = `${ctx.fn} · ${t(...def.title)}`;
    return [...own.map((it, k) => (k ? it : { ...it, head: it.head ?? head })), ...rel];
  }

  tabItems(i: number): MenuItem[] {
    const n = this.tabsNow().length;
    const fn = i === this.tabIndex(n) ? this.fnItems() : [];
    const panel: MenuItem[] = [
      { label: t("Nova aba", "New tab"), run: () => this.addTab() },
      { label: t("Renomear aba…", "Rename tab…"), run: () => this.renameTab(i) },
      { label: t("Duplicar aba", "Duplicate tab"), run: () => this.duplicateTab(i) },
      ...(this.mgr.solo ? [] : [
        { label: t("Mover para um painel novo", "Move to a new panel"), disabled: n < 2, run: () => this.mgr.tearOffTab(this, i, "free"), sep: true },
        { label: t("Mover para uma janela própria", "Move to a window of its own"), run: () => this.mgr.tearOffTab(this, i, "window") },
      ]),
      { label: t("Fechar aba", "Close tab"), disabled: n < 2, run: () => this.closeTab(i), sep: true },
      { label: t("Fechar as outras abas", "Close the other tabs"), disabled: n < 2, run: () => this.closeOtherTabs(i) },
    ];
    // The function's entries first; the tab's own follow under their heading.
    return [...fn, ...panel.map((it, k) => (k ? it : { ...it, head: t("ABA", "TAB"), sep: fn.length > 0 }))];
  }

  /** Tab strip: one tab per command kept in this panel, the active one lit, then "+". Double-click renames,
   *  middle-click closes, right-click opens the tab menu. */
  paintTabs() {
    const tabs = this.tabsNow();
    const cur = this.tabIndex(tabs.length);
    this.tabsEl.replaceChildren(...tabs.map((x, i) => {
      const label = this.tabLabel(x);
      const tab = el("button", { type: "button", class: `ptab${i === cur ? " on" : ""}`, role: "tab", "aria-selected": String(i === cur),
                                 title: `${label}${x.ctx ? ` — ${ctxToCommand(x.ctx)}` : ""}\n${t("Duplo clique renomeia · botão do meio fecha · botão direito: menu",
                                   "Double-click renames · middle-click closes · right-click: menu")}`,
                                 onclick: () => this.switchTab(i) },
        el("span", { class: "ptab-l" }, ...this.tabParts(x, label)),
        i === cur && tabs.length > 1 ? el("span", { class: "ptab-x", role: "button", title: t("Fechar aba", "Close tab"),
          onclick: (e: Event) => { e.stopPropagation(); this.closeTab(i); } }, "×") : null,
        i === cur && this.gear ? el("span", { class: "ptab-g", role: "button", title: this.gear.title,
          onclick: (e: Event) => { e.stopPropagation(); this.gear?.fn(e.currentTarget as HTMLElement); } }, svgIcon("gear", 12)) : null);
      // Drag: reorder in this strip, drop on another panel (moves there), on the desktop (a new window there) or
      // outside the app window (a window of its own).
      tab.draggable = !this.mgr.solo;
      tab.addEventListener("dragstart", (e) => {
        e.dataTransfer?.setData("text/plain", label);
        if (e.dataTransfer) e.dataTransfer.effectAllowed = "move";
        this.mgr.dragTab = { panel: this, index: i, dropped: false };
        document.body.classList.add("ptab-dragging");
      });
      tab.addEventListener("dragend", (e) => this.mgr.endTabDrag(e));
      tab.addEventListener("dblclick", (e) => { e.stopPropagation(); this.renameTab(i); });
      tab.addEventListener("auxclick", (e) => { if (e.button === 1) { e.preventDefault(); this.closeTab(i); } });
      tab.addEventListener("contextmenu", (e) => { e.preventDefault(); openMenu(tab, this.tabItems(i), { plain: true }); });
      return tab;
    }), el("button", { type: "button", class: "ptab-add", title: t("Nova aba neste painel", "New tab in this panel"),
                       "aria-label": t("Nova aba", "New tab"), onclick: () => this.addTab() }, "+"));
  }

  /** Header tooltips / aria-labels in the current language (repainted on every show, so :lang reaches them). */
  paintTips() {
    const q = (sel: string) => this.root.querySelector<HTMLElement>(sel);
    const tip = (n: HTMLElement | null, s: string, aria = true) => {
      if (!n) return;
      n.title = s;
      if (aria) n.setAttribute("aria-label", s);
    };
    tip(q(".ptitle .opts"), t("Opções — 90 Ações · 91 Saída · 92 Configurações", "Options — 90 Actions · 91 Output · 92 Settings"));
    tip(q(".ptitle .phelp"), t("Ajuda desta função (F1)", "Help on this function (F1)"));
    tip(q(".ptitle .ppop"), t("Destacar em uma nova janela (este espaço fica com um painel vazio)", "Pop out into a new window (this slot becomes an empty panel)"));
    tip(this.maxBtn, t("Maximizar / restaurar (duplo clique no cabeçalho)", "Maximise / restore (double-click the header)"));
    tip(q(".ptitle .pclose"), this.mgr.solo ? t("Fechar esta janela", "Close this window") : t("Fechar painel", "Close panel"));
    tip(q(".ptitle .fn"), t("Escolher a função deste painel", "Choose this panel's function"), false);
    tip(q(".ptitle .pn"), t("Número do painel (Ctrl+número ativa)", "Panel number (Ctrl+number activates)"), false);
    this.root.querySelectorAll<HTMLElement>(".rz").forEach((g) => tip(g, t("Arraste para redimensionar", "Drag to resize"), false));
    this.root.setAttribute("aria-label", t(`Painel ${this.s.id}`, `Panel ${this.s.id}`));
  }

  /** AO VIVO / ATRASO / FECHADO for security functions (market of the security; shell/markets.ts). */
  paintPill() {
    const def = this.s.ctx && registry.get(this.s.ctx.fn);
    const p = def?.needsSecurity ? secPill(this.s.ctx?.security) : null;
    this.pill.hidden = !p;
    this.pill.className = `spill ${p?.kind ?? ""}`;
    this.pill.textContent = p?.text ?? "";
    this.pill.title = p?.title ?? "";
  }

  paintMaxIcon() {
    if (!this.maxBtn) return;
    const on = this.mgr.maxed === this;
    this.maxBtn.replaceChildren(svgIcon(on ? "restore" : "max"));
    this.maxBtn.classList.toggle("on", on);
  }

  // ---- numbered menus ----
  /** Gear menu: the three numbered menus in one, with section titles (numbers run on across the sections). */
  optionItems(): MenuItem[] {
    const part = (head: string, items: MenuItem[], first = false) => items.map((it, i) => (i ? it : { ...it, head, sep: !first }));
    return [
      ...part(t("90 · AÇÕES", "90 · ACTIONS"), this.actionItems(), true),
      ...part(t("91 · SAÍDA", "91 · OUTPUT"), this.outputItems()),
      ...part(t("92 · CONFIGURAÇÕES", "92 · SETTINGS"), this.settingsItems()),
    ];
  }

  /** Link icon menu: group A–F / none, pin. */
  groupItems(): MenuItem[] {
    return [
      ...GROUPS.map((g) => ({ label: t(`Grupo ${g}`, `Group ${g}`), swatch: `var(--g-${g.toLowerCase()})`, checked: this.s.group === g,
                              run: () => this.setGroup(g) })),
      { label: t("Sem grupo (não vinculado)", "No group (not linked)"), checked: this.s.group === null, run: () => this.setGroup(null) },
      { label: t("Fixar (não segue o grupo)", "Pin (ignore the group)"), checked: this.s.pinned, sep: true, run: () => this.togglePin() },
    ];
  }

  actionItems(): MenuItem[] {
    return [
      { label: t("Voltar", "Back"), run: () => this.goBack() },
      { label: this.s.pinned ? t("Desafixar painel", "Unpin panel") : t("Fixar painel", "Pin panel"), run: () => this.togglePin() },
      { label: t("Trocar grupo de vínculo", "Change link group"), run: () => this.cycleGroup() },
      { label: t("Maximizar / restaurar", "Maximise / restore"), run: () => this.mgr.toggleMax(this) },
      { label: t("Escolher função…", "Choose function…"), run: () => this.pickFn(this.titleEl.querySelector(".fn") as HTMLElement) },
      ...(this.mgr.solo ? (winModeOn() ? [] : [{ label: t("Anexar à janela principal", "Attach to the main window"), run: () => this.mgr.adoptIntoMain() }])
        : [...(settings.snap ? [{ label: this.mgr.isSnapped(this) ? t("Desencaixar (janela livre)", "Unsnap (free window)") : t("Encaixar no layout", "Snap into the layout"),
                                  run: () => this.mgr.toggleSnap(this) }] : []),
           { label: t("Destacar em nova janela", "Pop out into a new window"), run: () => this.mgr.detach(this) },
           { label: t("Fechar painel", "Close panel"), run: () => this.mgr.closePanel(this) }]),
      { label: t("Recarregar", "Refresh"), run: () => this.s.ctx && this.show(this.s.ctx, false) },
      { label: t("Ajuda desta função", "Help on this function"), run: () => this.mgr.run(`HELP ${this.s.ctx?.fn ?? ""}`, this) },
      { label: t("Limpar painel", "Clear panel"), run: () => this.showEmpty(), sep: true },
    ];
  }

  outputItems(): MenuItem[] {
    return [
      { label: t("Excel / CSV", "Excel / CSV"), run: () => this.exportCsv() },
      { label: t("Copiar tabela (TSV)", "Copy table (TSV)"), run: () => this.copyTsv() },
      { label: t("Imprimir", "Print"), run: () => window.print() },
      { label: t("Snapshot reproduzível (SNAP)", "Reproducible snapshot (SNAP)"), run: () => (this.exporter && this.s.ctx
          ? void saveSnapshot({ ctx: this.s.ctx }, { data: this.exporter(), status: this.lastStatus ?? undefined,
              manifests: this.exportManifests })
          : toast(t("Nada para salvar neste painel", "Nothing to snapshot in this panel"))) },
    ];
  }

  settingsItems(): MenuItem[] {
    return [
      { label: t("Fontes e tema…", "Fonts and theme…"), run: () => this.mgr.run("FONTS", this) },
      { label: "The Terminal", checked: settings.theme === "classic", run: () => this.mgr.run(":theme classic") },
      { label: "Alternative Terminal", checked: settings.theme === "dark", run: () => this.mgr.run(":theme dark") },
      { label: t("Faixa de abas cinza", "Grey tab strip"), checked: settings.tabStrip !== "black", sep: true, run: () => this.mgr.run(":tabs grey") },
      { label: t("Faixa de abas preta", "Black tab strip"), checked: settings.tabStrip === "black", run: () => this.mgr.run(":tabs black") },
      { label: settings.lang === "en" ? "Português" : "English", run: () => this.mgr.run(`:lang ${settings.lang === "en" ? "pt" : "en"}`) },
      { label: settings.aliases ? t("Desligar aliases", "Aliases off") : t("Ligar aliases (DES, GP, FA…)", "Aliases on (DES, GP, FA…)"), run: () => this.mgr.run(`:alias ${settings.aliases ? "off" : "on"}`) },
      { label: palette() === "cb" ? t("Paleta para daltonismo (azul/laranja): ligada (desligar)", "Colour-blind palette (blue/orange): on (turn off)")
                                  : t("Paleta para daltonismo (azul/laranja): desligada (ligar)", "Colour-blind palette (blue/orange): off (turn on)"),
        run: () => this.mgr.run(`:palette ${palette() === "cb" ? "default" : "cb"}`) },
      { label: ribbonOn() ? t("Faixa de cotações e manchetes: ligada (desligar)", "Ticker ribbon: on (turn off)") : t("Faixa de cotações e manchetes: desligada (ligar)", "Ticker ribbon: off (turn on)"),
        run: () => this.mgr.run(`:ribbon ${ribbonOn() ? "off" : "on"}`) },
      { label: settings.snap ? t("Encaixe de janelas: ligado (desligar)", "Window snapping: on (turn off)") : t("Encaixe de janelas: desligado (ligar)", "Window snapping: off (turn on)"),
        run: () => this.mgr.setSnap(!settings.snap), sep: true },
      { label: t("Organizar 2×2", "Arrange 2×2"), run: () => this.mgr.setLayout("2x2") },
      { label: t("Organizar 1+2", "Arrange 1+2"), run: () => this.mgr.setLayout("1p2") },
      { label: t("Organizar 3 lado a lado", "Arrange 3 side by side"), run: () => this.mgr.setLayout("3x1") },
      { label: t("Organizar automático", "Arrange automatically"), run: () => this.mgr.setLayout("auto") },
      { label: t("Cascata", "Cascade"), run: () => this.mgr.cascade() },
      { label: t("Só o painel ativo (layout 1)", "Active panel only (layout 1)"), run: () => this.mgr.setLayout("1") },
    ];
  }

  /** "Related Functions Menu »": the terminal's security menu over the panel (a plain menu without a security). */
  openRelatedMenu(anchor: HTMLElement) {
    const sec = this.s.ctx?.security;
    if (this.related && this.root.querySelector(".rfm")) { this.related.close(); this.related = null; return; }
    if (!sec) return openMenu(anchor, this.relatedItems());
    this.mgr.activate(this);
    this.related = openRelated(this.root, this.quoteEl.classList.contains("on") ? this.quoteEl : this.cmdEl, {
      security: sec, current: this.s.ctx?.fn,
      run: (cmd) => this.mgr.run(cmd, this),
      runInTab: (cmd) => { const p = parse(cmd, this.s.ctx ?? undefined); if (p.kind === "fn") this.addTab(p.ctx); },
      gallery: () => window.dispatchEvent(new CustomEvent("pbb:gallery")),
    });
  }

  relatedItems(): MenuItem[] {
    const sec = this.s.ctx?.security;
    if (!sec) return [{ label: t("Digite um ticker na linha de comando", "Type a ticker in the command line"), run: () => document.getElementById("cmd")?.focus() }];
    const fns: [string, string, string][] = [
      ["DESC", "Descrição", "Description"], ["FIN", "Demonstrações (anual)", "Financials (annual)"], ["FIN Q", "Demonstrações (trimestral)", "Financials (quarterly)"],
      ["CHART", "Gráfico", "Chart"], ["CHART ADJ", "Gráfico ajustado", "Adjusted chart"], ["DIV", "Proventos", "Dividends"], ["DOCS", "Documentos CVM", "CVM filings"],
    ];
    return fns.map(([cmd, pt, en]) => ({ label: `${cmd.padEnd(10)} ${t(pt, en)}`, run: () => this.mgr.run(`${sec} ${cmd}`, this) }));
  }

  /** Pick the function by hand; security functions keep this panel's current security. */
  pickFn(anchor: HTMLElement) {
    pickFunction(anchor, this.s.ctx?.fn, (d) => {
      const sec = this.s.ctx?.security;
      this.mgr.run(d.needsSecurity && sec ? `${sec} ${d.name}` : d.name, this);
    });
  }

  /** Placeholder while the panel lives in another window. */
  showDetached() {
    this.dispose();
    this.paintChrome();
    this.paintQuote(undefined);
    this.toolEl.replaceChildren();
    this.paintFooter(null);
    const what = this.s.ctx ? ctxToCommand(this.s.ctx) : "";
    this.bodyEl.replaceChildren(el("div", { class: "empty" },
      el("div", {}, t("Painel destacado em outra janela", "Panel popped out into another window"), what ? ` (${what})` : ""),
      el("div", { class: "ex" },
        el("button", { class: "chip", onclick: () => this.mgr.reattach(this) }, t("Trazer de volta", "Bring back")))));
  }

  copyTsv() {
    if (!this.exporter) return toast(t("Nada para copiar", "Nothing to copy"));
    navigator.clipboard?.writeText(toTsv(this.exporter())).then(() => toast(t("Tabela copiada (TSV)", "Table copied (TSV)")));
  }

  /** Quote line: large "Last / Chg / %Chg / Vol / Op / Hi / Lo" strip for security functions. */
  async paintQuote(sec: string | undefined) {
    const seq = ++this.quoteSeq;
    if (!sec) {
      this.quoteEl.classList.remove("on");
      return;
    }
    this.quoteEl.classList.add("on");
    this.quoteEl.replaceChildren(el("span", { class: "tk" }, secLabel(sec)));
    try {
      const q = await quoteFor(sec);
      if (seq !== this.quoteSeq) return;
      const chg = q.chg, pctv = q.pct;
      const cls = chg == null ? "" : chg > 0 ? "up" : chg < 0 ? "down" : "";
      const item = (l: string, v: string, c = "") => el("span", { class: "pq-i" }, el("span", { class: "l" }, l), el("span", { class: `v ${c}` }, v));
      // Two lines, as on the terminal's quote: ticker, currency, ↑/↓ price, change, sparkline — then the market state,
      // time (d = delayed), volume, open / high / low and traded value. No bid/ask: the sources give none.
      const pill = secPill(sec);
      const bars = el("span", { class: `pq-bars ${pill?.kind ?? ""}`, title: pill?.title ?? "" },
        ...[1, 2, 3, 4, 5].map((i) => el("i", { style: { height: `${2 + i * 2}px` } })));
      const value = q.vol != null && q.last != null ? q.vol * q.last : null;
      const when = q.date ? (q.date.length > 10 ? q.date.slice(11, 16) : date(q.date)) : "—";
      const spark = q.spark.length > 2 ? sparkline(q.spark, 64, 16, chg != null && chg < 0 ? "var(--down)" : "var(--up)") : null;
      if (spark) spark.classList.add("pq-spark");
      this.quoteEl.replaceChildren(
        el("div", { class: "pq-1" },
          el("span", { class: "tk" }, shortLabel(sec)),
          el("span", { class: "pq-cur" }, curSym(q.currency)),
          el("span", { class: `pq-px ${cls}` }, chg != null && chg !== 0 ? (chg > 0 ? "↑" : "↓") : "", num(q.last)),
          el("span", { class: `pq-chg ${cls}` }, chg == null ? "—" : `${chg > 0 ? "+" : ""}${num(chg)}`),
          el("span", { class: `pq-pct ${cls}` }, pctv == null ? "" : `${pctv > 0 ? "+" : ""}${num(pctv)}%`),
          spark),
        el("div", { class: "pq-2" },
          bars,
          item("At", when, ""), el("span", { class: "pq-d", title: pill?.title ?? "" }, pill?.kind === "delayed" ? "d" : pill?.kind === "closed" ? "c" : ""),
          item("Vol", q.vol != null ? big(q.vol) : "—"),
          item("O", num(q.open)), item("H", num(q.high)), item("L", num(q.low)),
          item("Val", value != null ? big(value) : "—"),
          q.source ? el("span", { class: "pq-src" }, q.source) : null));
      const tip = this.quoteEl.querySelector(".pq-i:last-of-type") as HTMLElement | null;
      if (tip) tip.title = t("Valor negociado ≈ volume × último preço", "Traded value ≈ volume × last price");
    } catch {
      if (seq === this.quoteSeq) this.quoteEl.append(el("span", { class: "l muted" }, t(" sem cotação", " no quote")));
    }
  }

  cycleGroup() {
    const i = this.s.group ? GROUPS.indexOf(this.s.group) : -1;
    this.setGroup(i === GROUPS.length - 1 ? null : GROUPS[i + 1]);
  }

  setGroup(g: Group) {
    this.s.group = g;
    this.paintChrome();
    this.mgr.persist();
  }

  togglePin() {
    this.s.pinned = !this.s.pinned;
    this.paintChrome();
    this.mgr.persist();
  }

  goBack() {
    const prev = this.s.back.pop();
    if (!prev) return;
    if (this.s.ctx) this.fwd.push(this.s.ctx);
    this.show(prev, false);
  }

  /** ">" of the header: the command "<" went back from. */
  goForward() {
    const next = this.fwd.pop();
    if (!next) return;
    this.goingFwd = true;
    try { this.show(next, true); } finally { this.goingFwd = false; }
  }

  exportCsv() {
    if (!this.exporter) return toast(t("Nada para exportar neste painel", "Nothing to export in this panel"));
    const c = this.s.ctx!;
    downloadCsv(this.exporter(), [`PersonalBB ${ctxToCommand(c)}`, `exportado ${new Date().toISOString()}`]);
  }

  /** Clear the status line and offer the next steps for `ctx` (none for an empty or popped-out panel): small links
   *  that open a related function in this panel, so it keeps its link group. */
  paintFooter(ctx: Ctx | null) {
    this.infoEl.replaceChildren();
    const steps = nextSteps(ctx, (fn) => registry.get(fn));
    this.nextEl.hidden = !steps.length;
    this.nextEl.setAttribute("aria-label", t("Próximos passos", "Next steps"));
    this.nextEl.replaceChildren(...(steps.length ? [el("span", { class: "pnext-h", "aria-hidden": "true" }, t("Próximo:", "Next:"))] : []),
      ...steps.map(({ fn, cmd }) => {
        const title = t(...registry.get(fn)!.title);
        return el("button", { type: "button", class: "pnext-a", title: `${cmd} — ${title}`, "aria-label": `${fn}: ${title}`,
                              onclick: () => this.mgr.run(cmd, this) }, fn);
      }));
  }

  setStatus(s: StatusInfo) {
    this.lastStatus = s; // kept for SNAP: the snapshot records the source/ingested stamp shown
    const parts: (string | Node)[] = [];
    if (s.source) parts.push(`${t("fonte", "source")} ${s.source}`);
    if (s.event) parts.push(`${t("evento", "event")} ${date(s.event)}`);
    if (s.published) parts.push(`${t("publicado", "published")} ${date(s.published)}`);
    if (s.ingested) parts.push(`${t("ingerido", "ingested")} ${dateTime(s.ingested)}`);
    if (s.base) parts.push(s.base);
    const nodes: Node[] = [];
    parts.forEach((p, i) => {
      if (i) nodes.push(document.createTextNode(" · "));
      nodes.push(typeof p === "string" ? document.createTextNode(p) : p);
    });
    if (s.badge) nodes.push(el("span", { class: `badge ${s.badge}` }, s.badgeText ?? s.badge));
    this.infoEl.replaceChildren(...nodes);
  }

  dispose() {
    this.fnSub = "";
    this.related?.close();
    this.related = null;
    this.abort?.abort();
    this.disposers.forEach((d) => { try { d(); } catch { /* ignore */ } });
    this.disposers = [];
    this.exporter = null;
    this.exportManifests = [];
    this.lastStatus = null;
    this.gear = null;
    this.fnMenu = null;
    this.menuEl.replaceChildren();
  }

  show(ctx: Ctx, pushBack = true) {
    if (pushBack && !this.goingFwd) this.fwd = [];
    if (pushBack && this.s.ctx) {
      this.s.back.push(this.s.ctx);
      if (this.s.back.length > 20) this.s.back.shift();
    }
    this.dispose();
    this.s.ctx = ctx;
    this.paintChrome();
    this.mgr.persist();
    const def = registry.get(ctx.fn);
    // Tab row: orange security field first, then the function's own tabs/inputs.
    const inner = el("span", { style: { display: "contents" } });
    this.toolEl.replaceChildren(...(def?.needsSecurity && ctx.security ? [el("span", { class: "secfield" }, secLabel(ctx.security))] : []), inner);
    this.paintFooter(ctx);
    this.paintQuote(def?.needsSecurity ? ctx.security : undefined);
    this.abort = new AbortController();
    const signal = this.abort.signal;
    const view: View = {
      panelId: this.s.id,
      ctx,
      body: this.bodyEl,
      tool: inner,
      signal: this.abort.signal,
      status: (s) => this.setStatus(s),
      subtitle: (s) => { this.fnSub = s; const n = this.titleEl.querySelector(".sub") as HTMLElement; n.textContent = s; n.dataset.fn = s ? "1" : ""; },
      run: (cmd) => this.mgr.run(cmd, this),
      retail: (tails) => this.show({ ...ctx, tails }, false),
      link: (security) => {
        if (this.s.group) this.mgr.broadcast(this, security);
        else toast(t("Painel sem grupo — defina um grupo (A–F) para vincular", "Panel has no group — set one (A–F) to link"));
      },
      setExport: (fn, o) => { this.exporter = fn; this.exportManifests = exportManifests(o); },
      onDispose: (fn) => { this.disposers.push(fn); },
      menu: this.menuEl,
      tabGear: (fn, title) => {
        if (signal.aborted) return;
        this.gear = { fn, title };
        this.paintTabs();
      },
      newTab: (c, name) => this.addTab(c, name),
      tabMenu: (items) => { if (!signal.aborted) this.fnMenu = items; },
      renameTab: (name) => this.renameTab(this.tabIndex(), name),
    };
    if (!def) return emptyState(view, `Função desconhecida: ${ctx.fn}`, `Unknown function: ${ctx.fn}`, ["HELP"]);
    if (def.needsSecurity && !ctx.security) {
      return emptyState(view, "Nenhum ativo carregado — digite um ticker e Enter", "No security loaded — type a ticker and press Enter",
        def.examples ?? [`PETR4 ${def.name}`, `DEMO3 ${def.name}`]);
    }
    // Optional Python packs (packs.ts, lazy): the install card replaces the function until its packs are there.
    const again = () => { if (!signal.aborted) this.show(ctx, false); };
    const packCard = async (id: string) => (await import("./packs")).showPackCard(view, id, again);
    const run = async () => {
      if (def.needs?.length) {
        const { missingFor } = await import("./packs");
        const miss = await missingFor(def.needs);
        if (signal.aborted) return;
        if (miss.length) return packCard(miss[0]);
      }
      await def.render(view);
    };
    run().catch(async (e) => {
      if (e?.name === "AbortError" || signal.aborted) return;
      const { isPackMissing, packOf } = await import("./packs-logic");
      const id = isPackMissing(e) ? packOf(e) ?? def.needs?.[0] : undefined;
      if (id) return packCard(id);
      console.error(e);
      this.bodyEl.replaceChildren(el("div", { class: "err" }, String(e?.message ?? e)));
    });
  }

  showEmpty() {
    this.dispose();
    this.s.ctx = null;
    this.paintChrome();
    this.paintQuote(undefined);
    this.toolEl.replaceChildren();
    this.paintFooter(null);
    this.bodyEl.replaceChildren(el("div", { class: "empty" },
      t("Painel vazio — digite um comando (ex.: ", "Empty panel — type a command (e.g. "),
      el("code", {}, "PETR4 DESC"), ")"));
  }
}

/** :tabs words: the tab strip's background. */
const TAB_STRIP: Record<string, "grey" | "black"> = { grey: "grey", gray: "grey", cinza: "grey", black: "black", preto: "black", preta: "black" };

/** :theme words: The Terminal ("classic") and Alternative Terminal ("dark"); removed themes map to The Terminal. */
const THEME_WORDS: Record<string, "classic" | "dark"> = {
  classic: "classic", classico: "classic", terminal: "classic", "the-terminal": "classic",
  dark: "dark", escuro: "dark", alternative: "dark", alt: "dark", "alternative-terminal": "dark",
  modern: "classic", moderno: "classic", "modern-light": "classic", "moderno-claro": "classic", light: "classic", navy: "classic", slate: "classic",
};

export class PanelManager {
  panels: Panel[] = [];
  /** Active panel; null in an empty workspace. */
  active: Panel | null = null;
  maxed: Panel | null = null;
  /** Builds the empty-workspace screen shown in #grid when there are no panels (set by main.ts). */
  emptyView: (() => HTMLElement) | null = null;
  private storeKey: string;
  /** Highest stacking number in use (the front window has it). */
  private zTop = 0;
  /** Snapped layout (window snapping on): the panels in this split tree fill their zones and re-arrange together;
   *  every other panel is a free window at s.float. Negative leaves are empty zones. Null = nothing snapped. */
  private tree: Tile | null = null;
  /** Snap Assist overlay (offerAssist) and the listeners that close it. */
  private assist: { node: HTMLElement; off: () => void } | null = null;
  /** Drop preview while dragging with snapping on. */
  private previewEl: HTMLElement | null = null;
  private animTimer = 0;

  /** solo: token of a popped-out window, which holds just that one panel under its own storage key. */
  constructor(private gridEl: HTMLElement, private onChange: () => void, readonly solo: string | null = null) {
    this.storeKey = solo ? `pbb.solo.${solo}` : "pbb.panels";
    applyPalette(palette());
    const saved = load<PanelState[] | null>(this.storeKey, null);
    // An empty saved list is an empty workspace (kept as such); nothing saved yet starts with the Main workspace.
    const states = solo ? (saved?.length ? saved.slice(0, 1) : [P(1, null, "HELP")]) : Array.isArray(saved) ? saved : VIEWS.Main.panels;
    for (const s of states) {
      const p = new Panel({ ...s, back: s.back ?? [], ...(solo ? { detached: undefined } : {}) }, this);
      this.panels.push(p);
      gridEl.append(p.root);
    }
    if (!solo) {
      this.settle(load<Tile | null>("pbb.tree", null), settings.layout);
      this.renumber();
    }
    // The front-most window is active (before the layout: layout "1" shows the active panel).
    const front = this.front();
    if (front) this.activate(front);
    this.applyLayout();
    for (const p of this.panels) (p.s.detached ? p.showDetached() : p.s.ctx ? p.show(p.s.ctx, false) : p.showEmpty());
    if (solo && !this.panels[0].s.ctx) setTimeout(() => this.panels[0].pickFn(this.panels[0].titleEl.querySelector(".fn") as HTMLElement), 50);
    channel?.addEventListener("message", (e: MessageEvent<WinMsg>) => this.onMessage(e.data));
    // Windows report where they are (every 3 s and when asked); the main window keeps the list, so a workspace saves
    // and restores them, and the app reopens them at the next start (Tauri: the browser blocks unrequested pop-ups).
    if (solo) {
      const alive = () => post({ type: "alive", token: solo, rect: windowRect() });
      alive();
      setInterval(alive, 3000);
      // The bar's command line writes into the window the user worked in last.
      const focused = () => post({ type: "focus", token: solo });
      window.addEventListener("focus", focused);
      window.addEventListener("pointerdown", focused, true);
      if (document.hasFocus()) focused();
    } else {
      post({ type: "ping" });
      setTimeout(() => this.settleWindows(), 900);
      if (this.winMode) void this.enterBar();
    }
    subscribeMarkets(() => this.panels.forEach((p) => p.paintPill()));
    // ASK screen awareness (functions/aichart.ts ASK_PANELS_EVENT): the open panels' commands, never their data.
    if (!solo) window.addEventListener("pbb:ask-panels", (e) => {
      const d = (e as CustomEvent).detail as { panels: { slot: number; fn: string; security?: string; tails?: string[]; active?: boolean; detached?: boolean }[] };
      d.panels = this.panels.filter((p) => p.s.ctx && !p.root.hidden).map((p) => ({
        slot: p.s.id, fn: p.s.ctx!.fn, security: p.s.ctx!.security, tails: [...p.s.ctx!.tails],
        active: p === this.active, detached: !!p.s.detached }));
    });
    if (solo) window.addEventListener("pagehide", () => post({ type: "closed", token: solo }));
    else {
      window.addEventListener("resize", () => setTimeout(() => this.paintSplitters(), 0));
      // A tab dropped on the bare desktop becomes a free window there.
      gridEl.addEventListener("dragover", (e) => {
        if (!this.dragTab || e.target !== gridEl) return;
        e.preventDefault();
        gridEl.classList.add("desk-drop");
      });
      gridEl.addEventListener("dragleave", (e) => { if (e.target === gridEl) gridEl.classList.remove("desk-drop"); });
      gridEl.addEventListener("drop", (e) => {
        const d = this.dragTab;
        if (!d || e.target !== gridEl) return;
        e.preventDefault();
        gridEl.classList.remove("desk-drop");
        d.dropped = true;
        this.tearOffTab(d.panel, d.index, "free", { x: e.clientX, y: e.clientY });
      });
    }
  }

  // ---------------------------------------------------------------- separate windows
  async detach(p: Panel) {
    if (this.solo || p.s.detached) return;
    const token = `${Date.now().toString(36)}${p.s.id}`;
    save(`pbb.solo.${token}`, [{ ...p.s, back: [], detached: undefined }]);
    const title = p.s.ctx ? `${ctxToCommand(p.s.ctx)} — PersonalBB` : "PersonalBB";
    if (!(await openPanelWindow(token, title))) {
      try { localStorage.removeItem(`pbb.solo.${token}`); } catch { /* storage unavailable */ }
      return toast(t("Não foi possível abrir a janela (pop-ups bloqueados?)", "Could not open the window (pop-ups blocked?)"));
    }
    // The panel now lives in its window; its slot here starts over as an empty panel (same place and group),
    // so popping out never costs a slot. Closing the window ends that panel; "Attach" brings it back as a new one.
    if (this.maxed === p) this.toggleMax(p);
    p.s.back = [];
    p.fwd = [];
    delete p.s.tabs;  // the tabs went with the window
    delete p.s.tab;
    p.showEmpty();
    this.persist();
  }

  /** Bring a popped-out panel back with whatever it was showing in its window, and close that window. */
  reattach(p: Panel, closeWindow = true) {
    const token = p.s.detached;
    if (!token) return;
    const latest = load<PanelState[] | null>(`pbb.solo.${token}`, null)?.[0];
    if (closeWindow) post({ type: "close", token });
    try { localStorage.removeItem(`pbb.solo.${token}`); } catch { /* storage unavailable */ }
    p.s.detached = undefined;
    if (latest) {
      p.s.group = latest.group;
      p.s.pinned = latest.pinned;
      p.s.tabs = latest.tabs;
      p.s.tab = latest.tab;
    }
    const ctx = latest?.ctx ?? p.s.ctx;
    ctx ? p.show(ctx, false) : p.showEmpty();
    this.persist();
  }

  private onMessage(m: WinMsg) {
    if (m.type === "link") {
      if (m.from === WINDOW_ID) return;
      this.followLink(m.group, m.security, null);
    } else if (m.type === "close" && this.solo === m.token) {
      closeThisWindow();
    } else if (m.type === "ping" && this.solo) {
      post({ type: "alive", token: this.solo, rect: windowRect() });
    } else if (m.type === "run" && this.solo === m.token) {
      this.run(m.cmd);
    } else if (m.type === "raise" && this.solo === m.token) {
      void raiseThisWindow();
    } else if (m.type === "return" && this.solo) {
      this.adoptIntoMain();
    } else if (m.type === "focus" && !this.solo) {
      this.focusWin = m.token;
    } else if (m.type === "alive" && !this.solo) {
      this.liveWindows.set(m.token, { rect: m.rect, at: Date.now() });
      this.saveWindowLayout();
    } else if (m.type === "closed" && !this.solo) {
      this.liveWindows.delete(m.token);
      this.saveWindowLayout();
      const p = this.panels.find((x) => x.s.detached === m.token);
      if (p) this.reattach(p, false);
      // A panel created directly in a window just goes away with it.
      else try { localStorage.removeItem(`pbb.solo.${m.token}`); } catch { /* storage unavailable */ }
    } else if (m.type === "adopt" && !this.solo) {
      const p = this.panels.find((x) => x.s.detached === m.token);
      if (p) return this.reattach(p, false);
      const s = m.state as PanelState;
      // Independent windows: there is no grid to come back to, so the panel opens as a window again.
      if (this.winMode) return void this.openWindows([{ panel: { ...s, back: [] }, rect: { ...windowRect(), w: 960, h: 620 } }]);
      this.addPanel("grid", { ...s, id: this.nextId(), back: [], detached: undefined, float: undefined, z: undefined });
    }
  }

  // ---------------------------------------------------------------- windows on the other monitors
  /** Open panel windows (token → last reported place), main window only. */
  private liveWindows = new Map<string, { rect: WinRect; at: number }>();
  private layoutTimer = 0;

  /** The open windows with their panels (from their own storage keys) and places. */
  windowsNow(): SavedWindow[] {
    const now = Date.now();
    return [...this.liveWindows].filter(([, w]) => now - w.at < 15_000).flatMap(([token, w]) => {
      const s = load<PanelState[] | null>(`pbb.solo.${token}`, null)?.[0];
      return s ? [{ panel: { ...s, back: [], detached: undefined, tabs: s.tabs?.map((x) => ({ ...x, back: [] })) }, rect: w.rect }] : [];
    });
  }

  /** The windows as they are now, kept for the next start (not synced: places belong to this computer's screens). */
  private saveWindowLayout() {
    clearTimeout(this.layoutTimer);
    this.layoutTimer = window.setTimeout(() => save("pbb.winlayout", this.windowsNow()), 1000);
  }

  /** After the start-up ping: no window answered (a fresh start), so reopen the last session's windows where they
   *  were (Tauri only); storage of windows that no longer exist is dropped. */
  private settleWindows() {
    const live = new Set(this.liveWindows.keys());
    try {
      for (const k of Object.keys(localStorage)) if (k.startsWith("pbb.solo.") && !live.has(k.slice(9))) localStorage.removeItem(k);
    } catch { /* storage unavailable */ }
    if (live.size || !isTauri) return;
    void this.openWindows(load<SavedWindow[]>("pbb.winlayout", []));
  }

  private async openWindows(list: SavedWindow[]) {
    for (const [i, w] of list.entries()) {
      const token = `${Date.now().toString(36)}r${i}`;
      save(`pbb.solo.${token}`, [{ ...w.panel, id: 1, detached: undefined }]);
      const title = w.panel.ctx ? `${ctxToCommand(w.panel.ctx)} — PersonalBB` : "PersonalBB";
      if (!(await openPanelWindow(token, title, w.rect.w, w.rect.h, { x: w.rect.x, y: w.rect.y }))) {
        try { localStorage.removeItem(`pbb.solo.${token}`); } catch { /* storage unavailable */ }
      }
    }
  }

  // ---------------------------------------------------------------- independent windows (Bloomberg panels)
  /** Every panel a window of its own and this window a thin command bar (main window only). */
  get winMode(): boolean {
    return !this.solo && winModeOn();
  }

  /** Window the user worked in last: the bar's command line runs there. */
  private focusWin: string | null = null;

  /** Turn independent windows on (each panel opens as its own window where it was on screen; this window becomes the
   *  bar) or off (every window comes back as a panel and this window regains its size). */
  async setWinMode(on: boolean) {
    if (this.solo || on === this.winMode) return;
    if (on) {
      const list = this.panels.map((p) => ({ panel: this.windowState(p), rect: this.screenRectOf(p) }));
      save(WINMODE_KEY, true);
      for (const p of this.panels) {
        p.dispose();
        p.root.remove();
      }
      this.panels = [];
      this.active = this.maxed = null;
      this.tree = null;
      this.persist();
      await this.enterBar();
      await this.openWindows(list);
      this.saveWindowLayout();
      toast(t("Janelas independentes: cada painel é uma janela; a linha de comando escreve na última janela usada",
              "Independent windows: every panel is a window; the command line writes into the window used last"), 6000);
    } else {
      save(WINMODE_KEY, false);
      document.body.classList.remove("winbar");
      await setMainWindowBar(false);
      post({ type: "return" }); // each window comes back as a panel (adopt) and closes
      this.applyLayout();
    }
    this.onChange();
  }

  /** This window as the bar: the desktop is hidden and the window shrinks to the bar's height (Tauri). */
  private async enterBar() {
    document.body.classList.add("winbar");
    await new Promise((r) => requestAnimationFrame(r));
    await setMainWindowBar(true, Math.ceil(document.documentElement.scrollHeight) + 2);
  }

  private windowState(p: Panel): PanelState {
    return { ...p.s, id: 1, back: [], detached: undefined, float: undefined, z: undefined,
             tabs: p.s.tabs ? p.tabsNow().map((x) => ({ ...x, back: [] })) : undefined };
  }

  /** Where a panel is on the screens: its place in this window, plus room for the window's own command line. */
  private screenRectOf(p: Panel): WinRect {
    const b = this.boxOf(p) ?? { x: 0.1, y: 0.1, w: 0.5, h: 0.6 };
    const g = this.gridEl.getBoundingClientRect();
    const top = window.screenY + (window.outerHeight - window.innerHeight);
    return { x: window.screenX + g.left + b.x * g.width, y: top + g.top + b.y * g.height,
             w: Math.max(420, b.w * g.width), h: Math.max(300, b.h * g.height + 56) };
  }

  /** A workspace's panel box (fractions) on the bar's screen, under the bar. */
  private boxToScreen(b: Box): WinRect {
    const sc = window.screen as Screen & { availLeft?: number; availTop?: number };
    const x0 = sc.availLeft ?? 0, y0 = Math.max(sc.availTop ?? 0, window.screenY + window.outerHeight);
    const W = sc.availWidth, H = Math.max(300, (sc.availTop ?? 0) + sc.availHeight - y0);
    return { x: x0 + b.x * W, y: y0 + b.y * H, w: Math.max(420, b.w * W), h: Math.max(300, b.h * H) };
  }

  /** A command typed in the bar: into the window used last (that window reads a bare ticker with its own function);
   *  with none, a new window. */
  private runInWindow(input: string, ctx: Ctx | null) {
    const token = this.focusWin && this.liveWindows.has(this.focusWin) ? this.focusWin : [...this.liveWindows.keys()].at(-1);
    if (token) return post({ type: "run", token, cmd: input });
    if (!ctx) return toast(t("Nenhuma janela de painel aberta", "No panel window open"));
    pushHistory(ctxToCommand(ctx));
    void this.addPanel("window", { ...this.blank(), id: 1, ctx });
  }

  /** Panel windows open now (the bar's status line). */
  get windowCount(): number {
    const now = Date.now();
    return [...this.liveWindows.values()].filter((w) => now - w.at < 15_000).length;
  }

  /** Ctrl+1…9 in the bar: bring the n-th window to the front. */
  raiseWindow(i: number) {
    const token = [...this.liveWindows.keys()][i];
    if (token) post({ type: "raise", token });
  }

  /** A workspace that has its own windows: the open ones close and the workspace's reopen where they were. */
  private replaceWindows(list: SavedWindow[]) {
    for (const token of this.liveWindows.keys()) {
      post({ type: "close", token });
      try { localStorage.removeItem(`pbb.solo.${token}`); } catch { /* storage unavailable */ }
    }
    this.liveWindows.clear();
    void this.openWindows(list).then(() => this.saveWindowLayout());
  }

  // ---------------------------------------------------------------- desktop geometry
  /** Desktop size in px (#grid; the window size before the first layout). */
  private size() {
    const g = this.gridEl.getBoundingClientRect();
    return { W: g.width || innerWidth || 1, H: g.height || innerHeight || 1 };
  }

  private byId(id: number) {
    return this.panels.find((p) => p.s.id === id);
  }

  /** Front-most window (highest in the stacking order). */
  private front(): Panel | null {
    return this.panels.reduce<Panel | null>((a, p) => (!a || (p.s.z ?? 0) > (a.s.z ?? 0) ? p : a), null);
  }

  /** In the snapped layout (as opposed to a free window). */
  isSnapped(p: Panel) {
    return !!this.tree && ids(this.tree).includes(p.s.id);
  }

  /** Settle a loaded workspace. Saves from the tiled era have tiled panels without a free rectangle: they go into the
   *  snapped layout as they were. Every panel then gets a free rectangle (a snapped one: the size it returns to when
   *  dragged out); with snapping off, the snapped panels become free windows exactly where they are. */
  private settle(tree: Tile | null, layout: Settings["layout"]) {
    const legacy = this.panels.filter((p) => !p.s.float).map((p) => p.s.id);
    let t = prune(tree, this.panels.map((p) => p.s.id));
    if (legacy.length) {
      if (!t) t = preset(layout === "1" ? "auto" : layout, legacy);
      else for (const id of legacy) if (!ids(t).includes(id)) t = insert(t, ids(t).at(-1) ?? id, id, "row");
    }
    this.tree = t;
    const r = t ? rects(t) : null;
    for (const p of this.panels) p.s.float ??= this.restoreSize(r?.get(p.s.id));
    if (!settings.snap) this.unsnapAll();
    this.stack();
  }

  /** Free size of a panel that has none yet: a bit smaller than its tile and centred on it (or a default window). */
  private restoreSize(tile?: Rect): Box {
    const { W, H } = this.size();
    const clamp = (v: number, a: number, b: number) => Math.min(Math.max(v, a), b);
    if (!tile) return { x: 0.27, y: 0.2, w: 0.46, h: 0.56 };
    const w = clamp((tile.x1 - tile.x0) * 0.85, Math.min(1, 380 / W), 0.6), h = clamp((tile.y1 - tile.y0) * 0.85, Math.min(1, 260 / H), 0.7);
    const x = clamp((tile.x0 + tile.x1) / 2 - w / 2, 0, 1 - w), y = clamp((tile.y0 + tile.y1) / 2 - h / 2, 0, 1 - h);
    return { x, y, w, h };
  }

  /** Every snapped panel becomes a free window exactly where it is (snapping turned off, cascade). */
  private unsnapAll() {
    if (!this.tree) return;
    const { W, H } = this.size();
    for (const [id, r] of rects(this.tree)) {
      const p = this.byId(id);
      if (p) p.s.float = tileBox(r, W, H);
    }
    this.tree = null;
  }

  /** Number the stacking order 1…n (keeping the saved order). */
  private stack() {
    const order = [...this.panels].sort((a, b) => (a.s.z ?? 0) - (b.s.z ?? 0));
    order.forEach((p, i) => { p.s.z = i + 1; });
    this.zTop = order.length;
  }

  /** Bring a window to the front (and keep the order for the next start). */
  private raise(p: Panel) {
    if (this.zTop && p.s.z === this.zTop) return;
    p.s.z = ++this.zTop;
    if (!this.single()) p.root.style.zIndex = String(2 * p.s.z);
    this.zSplitters();
    save(this.storeKey, this.panels.map((q) => q.s));
  }

  /** Where a panel is on the desktop (snapped: its tile; free: its rectangle). */
  private boxOf(q: Panel): Box | null {
    const r = this.tree && rects(this.tree).get(q.s.id);
    const { W, H } = this.size();
    return r ? tileBox(r, W, H) : q.s.float ?? null;
  }

  /** The other visible windows in px (magnetic edges). */
  private pxOthers(p: Panel, W: number, H: number): Px[] {
    const r = this.tree ? rects(this.tree) : null;
    return this.panels.filter((q) => q !== p && !q.root.hidden && (r?.has(q.s.id) || q.s.float)).map((q) => {
      const tile = r?.get(q.s.id);
      return tile ? tilePx(tile, W, H) : toPx(q.s.float!, W, H);
    });
  }

  /** Spot for a new window: where it covers the open windows least; when every spot covers a lot, a cascade step
   *  from the active window. */
  private freePlace(): Box {
    const { W, H } = this.size();
    const mx = GAP / W, my = GAP / H;
    const w = Math.min(1 - 2 * mx, Math.max(0.42, 520 / W)), h = Math.min(1 - 2 * my, Math.max(0.5, 340 / H));
    const others = this.panels.map((q) => this.boxOf(q)).filter((b): b is Box => !!b);
    const spot = freeSpot(w, h, others, mx, my);
    const a = this.active && this.boxOf(this.active);
    if (a && covered(spot, others) > 0.3 * w * h) {
      const x = a.x + 28 / W, y = a.y + 28 / H;
      return x + w <= 1 - mx && y + h <= 1 - my ? { x, y, w, h } : { x: mx, y: my, w, h };
    }
    return spot;
  }

  // ---------------------------------------------------------------- adding and closing panels
  nextId() {
    return this.panels.length + 1;
  }

  /** New panel: a free window in the emptiest spot (with snapping on and panels snapped, it joins the layout), or
   *  straight into its own window. */
  async addPanel(where: "grid" | "window", from?: PanelState) {
    if (this.solo) return;
    if (this.winMode) where = "window";
    const s: PanelState = from ?? this.blank();
    if (where === "window") {
      const token = `${Date.now().toString(36)}w${s.id}`;
      save(`pbb.solo.${token}`, [s]);
      if (!(await openPanelWindow(token, "PersonalBB"))) {
        try { localStorage.removeItem(`pbb.solo.${token}`); } catch { /* storage unavailable */ }
        toast(t("Não foi possível abrir a janela (pop-ups bloqueados?)", "Could not open the window (pop-ups blocked?)"));
      }
      return;
    }
    const p = this.createPanel(s);
    if (!s.ctx) setTimeout(() => p.pickFn(p.titleEl.querySelector(".fn") as HTMLElement), 50);
  }

  private blank(): PanelState {
    return { id: this.nextId(), group: this.active?.s.group ?? null, pinned: false, ctx: null, back: [] };
  }

  /** Add a panel to the desktop at once. Snapping on with panels snapped: it joins the layout (an empty zone first,
   *  else half of the active snapped panel) — the windows re-arrange; otherwise a free window in the emptiest spot.
   *  `free`: always a free window (at s.float when given: a tab torn off onto the desktop). */
  createPanel(s: PanelState, free = false): Panel {
    s.id = this.nextId();
    s.z = undefined;
    const p = new Panel(s, this);
    this.panels.push(p);
    this.gridEl.append(p.root);
    this.maxed = null;
    if (settings.layout === "1") settings.layout = "auto";
    if (!free && settings.snap && this.tree) {
      const near = [this.active, ...[...this.panels].reverse()].find((q): q is Panel => !!q && q !== p && this.isSnapped(q));
      const { W, H } = this.size();
      const tile = near ? rects(this.tree).get(near.s.id) : undefined;
      this.tree = autoInsert(this.tree, s.id, near?.s.id ?? null, W / H);
      s.float ??= this.restoreSize(tile);
    } else s.float ??= this.freePlace();
    this.raise(p);
    this.animate();
    this.applyLayout();
    s.ctx ? p.show(s.ctx, false) : p.showEmpty();
    this.activate(p);
    this.persist();
    return p;
  }

  /** Run a command in a new panel (function gallery: Shift/Ctrl click or "+"). */
  runInNewPanel(cmd: string) {
    if (this.solo) return this.run(cmd);
    if (this.winMode) {
      const p = parse(cmd);
      return p.kind === "fn" ? void this.addPanel("window", { ...this.blank(), id: 1, ctx: p.ctx }) : this.run(cmd);
    }
    this.run(cmd, this.createPanel(this.blank()));
  }

  /** The panel an element sits in (null outside panels: top bar, ribbon). */
  panelOf(node: Element | null): Panel | null {
    const id = Number(node?.closest<HTMLElement>(".panel")?.dataset.id);
    return (id && this.byId(id)) || null;
  }

  // ---------------------------------------------------------------- dragging tabs and securities
  /** The tab being dragged (same window only). */
  dragTab: { panel: Panel; index: number; dropped: boolean } | null = null;

  /** A dragged tab dropped on a panel: reordered in its own strip, else moved to that panel (`at` = strip position;
   *  dropped on the body it goes last). Moving a panel's only tab closes that panel, as in the terminal. */
  dropTab(to: Panel, at?: number) {
    const d = this.dragTab;
    if (!d) return;
    d.dropped = true;
    if (d.panel === to) {
      if (at !== undefined) to.moveTabTo(d.index, at);
      return;
    }
    const last = d.panel.tabsNow().length < 2;
    const tab = d.panel.tabsNow()[d.index];
    to.insertTab(tab, at);
    if (last) this.closePanel(d.panel);
    else d.panel.removeTab(d.index);
  }

  /** A tab drag ended. Dropped on nothing inside the window: nothing happens; dropped outside the app window: the tab
   *  becomes a window of its own (Bloomberg's tear-off). */
  endTabDrag(e: DragEvent) {
    const d = this.dragTab;
    this.dragTab = null;
    document.body.classList.remove("ptab-dragging");
    this.gridEl.classList.remove("desk-drop");
    for (const p of this.panels) p.root.classList.remove("pdrop");
    if (!d || d.dropped || this.solo) return;
    const outside = e.screenX < window.screenX || e.screenY < window.screenY || e.screenX > window.screenX + window.outerWidth
      || e.screenY > window.screenY + window.outerHeight || (e.clientX <= 0 && e.clientY <= 0);
    if (outside && this.panels.includes(d.panel)) this.tearOffTab(d.panel, d.index, "window", { x: e.screenX, y: e.screenY });
  }

  /** Tab i becomes a panel of its own: a free window on the desktop (centred on `at`, client px) or a separate
   *  window. A panel's only tab: the panel itself pops out (window) or stays (desktop: drag its header instead). */
  tearOffTab(from: Panel, i: number, where: "free" | "window", at?: { x: number; y: number }) {
    if (this.solo) return;
    if (from.tabsNow().length < 2) {
      if (where === "window") void this.detach(from);
      return;
    }
    const tab = from.removeTab(i);
    const s: PanelState = { ...this.blank(), ctx: tab.ctx, back: [...tab.back], ...(tab.name ? { tabs: [{ ...tab }], tab: 0 } : {}) };
    if (where === "window") {
      void this.addPanel("window", s);
      return;
    }
    if (at) {
      const g = this.gridEl.getBoundingClientRect();
      const { W, H } = this.size();
      const w = Math.min(0.9, Math.max(0.3, 520 / W)), h = Math.min(0.9, Math.max(0.35, 340 / H));
      const cx = (at.x - g.left) / W, cy = (at.y - g.top) / H;
      s.float = { x: Math.min(Math.max(cx - w / 2, 0), 1 - w), y: Math.min(Math.max(cy - 12 / H, 0), 1 - h), w, h };
    }
    this.createPanel(s, true);
  }

  /** A security dropped on a panel: security functions show it (CHART stays CHART), others open its DESC there;
   *  W keeps its own drops (rows into groups). */
  dropSecurity(p: Panel, sec: string) {
    if (p.s.ctx?.fn === "W") return toast(t("Para pôr no W, digite o ticker no campo <ADICIONAR TICKER>", "To add to W, type the ticker in <ADD TICKER>"));
    this.activate(p);
    this.run(sec, p);
  }

  /** Close a panel (a snapped one's neighbours take its zone); panels renumber 1…n and the front-most window becomes
   *  active. Closing the last panel leaves the empty workspace. */
  closePanel(p: Panel) {
    if (p.s.detached) {
      post({ type: "close", token: p.s.detached });
      try { localStorage.removeItem(`pbb.solo.${p.s.detached}`); } catch { /* storage unavailable */ }
    }
    const snapped = this.isSnapped(p);
    p.dispose();
    p.root.remove();
    this.panels.splice(this.panels.indexOf(p), 1);
    if (snapped) this.tree = tidy(remove(this.tree!, p.s.id));
    if (this.maxed === p) this.maxed = null;
    if (this.active === p) {
      this.active = null;
      const next = this.front();
      if (next) this.activate(next);
    }
    this.renumber();
    if (snapped) this.animate();
    this.applyLayout();
    this.persist();
  }

  /** Menu / FLOAT (snapping on): take a snapped panel out of the layout (back to its free size; its neighbours fill
   *  the zone) or snap a free one in (an empty zone, else half of the active snapped panel; alone, the desktop). */
  toggleSnap(p: Panel) {
    if (this.solo) return;
    if (!settings.snap) {
      return toast(t("Encaixe de janelas desligado — ligue no menu do workspace ou com :snap on", "Window snapping is off — turn it on in the workspace menu or with :snap on"));
    }
    this.maxed = null;
    if (this.isSnapped(p)) this.tree = tidy(remove(this.tree!, p.s.id));
    else {
      const near = [this.active, ...this.panels].find((q): q is Panel => !!q && q !== p && this.isSnapped(q));
      const { W, H } = this.size();
      this.tree = autoInsert(this.tree, p.s.id, near?.s.id ?? null, W / H);
    }
    if (settings.layout === "1") settings.layout = "auto";
    this.animate();
    this.applyLayout();
    this.activate(p);
    this.persist();
  }

  /** Panel numbers run 1…n and stay with their windows (moving one never renumbers); closing one closes the gap. */
  private renumber() {
    if (this.solo) return;
    const order = [...this.panels].sort((a, b) => a.s.id - b.s.id);
    const map = new Map(order.map((p, i) => [p.s.id, i + 1]));
    this.tree = this.tree && mapIds(this.tree, map);
    for (const p of order) {
      p.s.id = map.get(p.s.id)!;
      p.root.dataset.id = String(p.s.id);
      p.root.setAttribute("aria-label", t(`Painel ${p.s.id}`, `Panel ${p.s.id}`));
      (p.titleEl.querySelector(".pn") as HTMLElement).textContent = String(p.s.id);
      this.gridEl.append(p.root); // DOM order = number order (tab order, Ctrl+1…9)
    }
    this.panels = order;
  }

  // ---------------------------------------------------------------- moving and resizing windows
  /** Drag a window by its header. A free window moves anywhere, over the others. With snapping on: the pointer at a
   *  side or corner of the desktop snaps it to that half or quarter (the layout makes room); Shift over a snapped panel
   *  puts it beside that panel (edges) or swaps the two (middle); elsewhere its sides stick to nearby edges. A snapped
   *  or maximised window being dragged takes its free size (its neighbours fill the zone when it is dropped free).
   *  Esc cancels. */
  beginDrag(p: Panel, e: PointerEvent) {
    if (this.solo || (settings.layout === "1" && !this.maxed)) return;
    const g = this.gridEl.getBoundingClientRect();
    const W = g.width, H = g.height;
    const x0 = e.clientX, y0 = e.clientY, pointerId = e.pointerId;
    const handle = e.currentTarget as HTMLElement;
    p.s.float ??= this.restoreSize();
    const before: Box = { ...p.s.float };
    let started = false, shift = e.shiftKey, last = { x: x0, y: y0 }, wasSnapped = false;
    let size = { w: 0, h: 0 }, grab = { x: 0, y: 0 };
    let box: Px | null = null, target: Target | null = null, shown = "";
    const tip = el("div", { class: "snap-tip" },
      t("Borda ou canto: encaixar · Shift: ao lado de um painel encaixado · Esc: cancelar", "Side or corner: snap · Shift: beside a snapped panel · Esc: cancel"));
    const start = () => {
      started = true;
      const r0 = p.root.getBoundingClientRect();
      wasSnapped = this.isSnapped(p);
      const resized = wasSnapped || this.maxed === p;
      if (this.maxed) {
        this.maxed = null;
        this.applyLayout();
      }
      this.closeAssist();
      size = { w: p.s.float!.w * W, h: p.s.float!.h * H };
      // Coming out of a tile or a maximised view the window takes its free size; the pointer keeps its place across the
      // header (as in Windows).
      grab = resized ? { x: ((x0 - r0.left) / r0.width) * size.w, y: Math.min(y0 - r0.top, 14) } : { x: x0 - r0.left, y: y0 - r0.top };
      try { handle.setPointerCapture(pointerId); } catch { /* pointer already gone */ }
      document.body.classList.add("dragging-panel");
      p.root.classList.add("moving", "floating");
      p.root.classList.remove("snapped");
      this.raise(p);
      if (settings.snap) this.gridEl.append(tip);
    };
    const update = () => {
      const px = last.x - g.left, py = last.y - g.top;
      let b = clampMove({ l: px - grab.x, t: py - grab.y, w: size.w, h: size.h }, W, H);
      target = settings.snap ? this.snapTarget(p, px, py, shift, W, H) : null;
      if (settings.snap && !target) b = magnetMove(b, this.pxOthers(p, W, H), W, H);
      box = b;
      this.setPx(p, b);
      const key = target ? JSON.stringify(target) : "";
      if (key !== shown) {
        shown = key;
        this.showPreview(p, target, before);
      }
    };
    const move = (ev: PointerEvent) => {
      last = { x: ev.clientX, y: ev.clientY };
      shift = ev.shiftKey;
      if (!started) {
        if (Math.hypot(ev.clientX - x0, ev.clientY - y0) < 6) return;
        start();
      }
      update();
    };
    const keys = (ev: KeyboardEvent) => {
      if (!started) return;
      if (ev.key === "Escape") {
        ev.preventDefault();
        ev.stopPropagation();
        finish(true);
      } else if (ev.key === "Shift" && shift !== (ev.type === "keydown")) {
        shift = ev.type === "keydown";
        update();
      }
    };
    const finish = (cancel: boolean) => {
      document.removeEventListener("pointermove", move);
      document.removeEventListener("pointerup", up);
      document.removeEventListener("pointercancel", cancelled);
      document.removeEventListener("keydown", keys, true);
      document.removeEventListener("keyup", keys, true);
      try { handle.releasePointerCapture(pointerId); } catch { /* not captured */ }
      if (!started) return;
      started = false;
      document.body.classList.remove("dragging-panel");
      p.root.classList.remove("moving");
      tip.remove();
      this.showPreview(p, null, before);
      if (cancel || !box) return this.applyLayout();
      if (target) {
        const res = dropAt(this.tree, p.s.id, target);
        this.tree = res.tree;
        const out = res.evicted !== undefined ? this.byId(res.evicted) : undefined;
        if (out) out.s.float = before; // swapped with a free window: that panel takes the dragged window's free place
      } else {
        p.s.float = toBox(box, W, H);
        if (wasSnapped) this.tree = tidy(remove(this.tree!, p.s.id));
      }
      if (target || wasSnapped) this.animate();
      this.applyLayout();
      this.activate(p);
      this.persist();
      if (target) this.offerAssist();
    };
    const up = () => finish(false);
    const cancelled = () => finish(true);
    document.addEventListener("pointermove", move);
    document.addEventListener("pointerup", up);
    document.addEventListener("pointercancel", cancelled);
    document.addEventListener("keydown", keys, true);
    document.addEventListener("keyup", keys, true);
  }

  /** Snap target under the pointer: a desktop side or corner, or (Shift) a snapped panel's edge / middle or an empty
   *  zone. */
  private snapTarget(p: Panel, px: number, py: number, shift: boolean, W: number, H: number): Target | null {
    const zone = zoneAt(px, py, W, H);
    if (zone) return { zone };
    if (!shift || !this.tree) return null;
    const fx = (px - GAP) / (W - 2 * GAP), fy = (py - GAP) / (H - 2 * GAP);
    for (const [id, b] of rects(this.tree)) {
      if (id === p.s.id || fx < b.x0 || fx > b.x1 || fy < b.y0 || fy > b.y1) continue;
      if (id < 0) return { at: id, side: "center" };
      const ex = (fx - b.x0) / (b.x1 - b.x0), ey = (fy - b.y0) / (b.y1 - b.y0);
      // Outer quarter of each side = beside; the middle = swap.
      const edge = Math.min(ex, 1 - ex, ey, 1 - ey);
      const side: Side | "center" = edge > 0.25 ? "center" : edge === ex ? "left" : edge === 1 - ex ? "right" : edge === ey ? "top" : "bottom";
      return { at: id, side };
    }
    return null;
  }

  /** Where the drop would put every snapped panel: the dragged one filled, the others outlined with their number. */
  private showPreview(p: Panel, target: Target | null, before: Box) {
    this.previewEl?.remove();
    this.previewEl = null;
    p.root.classList.toggle("dragged", !!target);
    if (!target) return;
    const res = dropAt(this.tree, p.s.id, target);
    const name = (q: Panel) => (q.s.ctx ? ctxToCommand(q.s.ctx) : "");
    const layer = el("div", { class: "snap-preview" });
    for (const [id, r] of res.tree ? rects(res.tree) : []) {
      const q = id > 0 ? this.byId(id) : undefined;
      if (!q) continue;
      const b = el("div", { class: q === p ? "drop-hint" : "drop-ghost" }, el("b", {}, String(id)), el("span", {}, name(q)));
      this.place(b, r);
      layer.append(b);
    }
    const out = res.evicted !== undefined ? this.byId(res.evicted) : undefined;
    if (out) {
      const b = el("div", { class: "drop-ghost" }, el("b", {}, String(out.s.id)), el("span", {}, name(out)));
      this.placeBox(b, before);
      layer.append(b);
    }
    this.gridEl.append(layer);
    this.previewEl = layer;
  }

  /** Resize a free window from an edge or corner (with snapping on, the sides being dragged stick to nearby edges). */
  resizeWindow(p: Panel, dir: Dir, e: PointerEvent) {
    if (e.button !== 0 || this.solo || this.single() || this.isSnapped(p) || !p.s.float) return;
    e.preventDefault();
    e.stopPropagation();
    this.activate(p);
    const g = this.gridEl.getBoundingClientRect();
    const W = g.width, H = g.height;
    const s = toPx(p.s.float, W, H);
    const minW = Math.min(220, W), minH = Math.min(120, H);
    const others = settings.snap ? this.pxOthers(p, W, H) : [];
    const x0 = e.clientX, y0 = e.clientY;
    const h = e.currentTarget as HTMLElement;
    h.setPointerCapture(e.pointerId);
    document.body.classList.add("resizing");
    document.body.dataset.rz = dir;
    let b = s;
    const move = (ev: PointerEvent) => {
      b = resizePx(s, dir, ev.clientX - x0, ev.clientY - y0, W, H, minW, minH);
      if (settings.snap) b = magnetResize(b, dir, others, W, H, minW, minH);
      this.setPx(p, b);
    };
    const up = () => {
      h.removeEventListener("pointermove", move);
      h.removeEventListener("pointerup", up);
      h.removeEventListener("lostpointercapture", up);
      document.body.classList.remove("resizing");
      delete document.body.dataset.rz;
      p.s.float = toBox(b, W, H);
      this.placeFloat(p);
      this.persist();
      window.dispatchEvent(new Event("resize"));
    };
    h.addEventListener("pointermove", move);
    h.addEventListener("pointerup", up);
    h.addEventListener("lostpointercapture", up);
  }

  // ---------------------------------------------------------------- Snap Assist
  /** Snap Assist (as in Windows): after a snap leaves empty zones, each zone lists the free windows; picking one snaps
   *  it there (and the next empty zone asks again). Esc, a press elsewhere or any layout change closes it. */
  private offerAssist() {
    this.closeAssist();
    if (!settings.snap || !this.tree || this.single()) return;
    const free = this.panels.filter((q) => !this.isSnapped(q));
    const zones = [...rects(this.tree)].filter(([id]) => id < 0);
    if (!free.length || !zones.length) return;
    const node = el("div", { class: "snap-assist" });
    for (const [id, r] of zones) {
      const z = el("div", { class: "sa-zone" },
        el("button", { type: "button", class: "sa-x", title: t("Fechar (Esc)", "Close (Esc)"), "aria-label": t("Fechar", "Close"),
                       onclick: () => this.closeAssist() }, svgIcon("close", 12)),
        el("p", { class: "sa-h" }, t("Encaixar aqui", "Snap here")),
        ...free.slice(0, 8).map((q) => el("button", { type: "button", class: "sa-btn", onclick: () => this.fillZone(q, id) },
          el("b", {}, String(q.s.id)), el("span", {}, q.s.ctx ? ctxToCommand(q.s.ctx) : t("Painel vazio", "Empty panel")))));
      this.place(z, r);
      node.append(z);
    }
    const down = (ev: Event) => { if (!(ev.target as Element | null)?.closest?.(".sa-zone")) this.closeAssist(); };
    const key = (ev: KeyboardEvent) => { if (ev.key === "Escape") this.closeAssist(); };
    document.addEventListener("pointerdown", down, true);
    document.addEventListener("keydown", key, true);
    this.gridEl.append(node);
    this.assist = { node, off: () => { document.removeEventListener("pointerdown", down, true); document.removeEventListener("keydown", key, true); } };
  }

  private closeAssist() {
    if (!this.assist) return;
    this.assist.off();
    this.assist.node.remove();
    this.assist = null;
  }

  private fillZone(q: Panel, zone: number) {
    if (!this.tree) return;
    this.tree = dropAt(this.tree, q.s.id, { at: zone, side: "center" }).tree;
    this.animate();
    this.applyLayout();
    this.activate(q);
    this.persist();
    this.offerAssist();
  }

  /** In a panel window: hand the panel to the main window's desktop and close this window. */
  adoptIntoMain() {
    if (!this.solo) return;
    post({ type: "adopt", token: this.solo, state: { ...this.panels[0].s, back: [], float: undefined } });
    closeThisWindow();
  }

  // ---------------------------------------------------------------- snapped layout
  // Snapped panels are leaves of a split tree (tiling.ts). Each border belongs to one split, so dragging it only
  // resizes the panels on its two sides. A 2×2 block's middle border is drawn as two segments; dragging one turns
  // the block the other way first, so only that pair moves (Shift drags the whole line).

  private saveTree() {
    if (!this.solo) save("pbb.tree", this.tree);
  }

  /** Absolute position from a fractional rectangle: GAP outer margin, GAP between neighbours (shared by both sides). */
  private place(el: HTMLElement, r: Rect | null) {
    if (!r) return ["position", "left", "top", "width", "height"].forEach((k) => el.style.removeProperty(k));
    const start = (v: number) => `calc(${GAP}px + (100% - ${2 * GAP}px) * ${v}${v > 0 ? ` + ${GAP / 2}px` : ""})`;
    const size = (a: number, b: number) => `calc((100% - ${2 * GAP}px) * ${b - a}${a > 0 ? ` - ${GAP / 2}px` : ""}${b < 1 ? ` - ${GAP / 2}px` : ""})`;
    Object.assign(el.style, { position: "absolute", left: start(r.x0), top: start(r.y0), width: size(r.x0, r.x1), height: size(r.y0, r.y1) });
  }

  /** Absolute position from a free-window box (percentages, so it follows the app window's size). */
  private placeBox(el: HTMLElement, f: Box) {
    const pc = (v: number) => `${(v * 100).toFixed(3)}%`;
    Object.assign(el.style, { position: "absolute", left: pc(f.x), top: pc(f.y), width: pc(f.w), height: pc(f.h) });
  }

  private placeFloat(p: Panel) {
    this.placeBox(p.root, p.s.float ?? (p.s.float = this.restoreSize()));
  }

  /** Live position in px while dragging or resizing. */
  private setPx(p: Panel, b: Px) {
    Object.assign(p.root.style, { position: "absolute", left: `${b.l}px`, top: `${b.t}px`, width: `${b.w}px`, height: `${b.h}px` });
  }

  /** Let the windows glide to their new places (arrange, snap, close) — never while a pointer drags them. */
  private animate() {
    this.gridEl.classList.add("anim");
    clearTimeout(this.animTimer);
    this.animTimer = window.setTimeout(() => this.gridEl.classList.remove("anim"), 260);
  }

  /** The panel shown alone (pop-out window, maximised panel, layout "1"), or null when the desktop shows all. */
  private single(): Panel | null {
    return this.solo ? this.panels[0] ?? null : this.maxed ?? (settings.layout === "1" ? this.active ?? this.panels[0] ?? null : null);
  }

  private placeAll() {
    const single = this.single();
    const r = !single && this.tree ? rects(this.tree) : null;
    for (const p of this.panels) {
      const tile = r?.get(p.s.id);
      p.root.classList.toggle("floating", !single && !tile);
      p.root.classList.toggle("snapped", !!tile);
      if (single) {
        this.place(p.root, null);
        p.root.style.removeProperty("z-index");
        continue;
      }
      if (tile) this.place(p.root, tile);
      else this.placeFloat(p);
      p.root.style.zIndex = String(2 * (p.s.z ?? 0));
    }
  }

  /** Border handles: one per split (two segments for a 2×2 block), placed with the same formulas as the panels; each
   *  sits just above the panels it separates in the stacking order. */
  paintSplitters() {
    this.gridEl.querySelectorAll(":scope > .split").forEach((x) => x.remove());
    if (this.single() || this.solo || !this.tree) return;
    const pos = (v: number) => `calc(${GAP}px + (100% - ${2 * GAP}px) * ${v})`;
    const len = (a: number, b: number) => `calc((100% - ${2 * GAP}px) * ${b - a})`;
    for (const { node, box, path } of splits(this.tree)) {
      const row = node.dir === "row";
      const line = row ? box.x0 + (box.x1 - box.x0) * node.r : box.y0 + (box.y1 - box.y0) * node.r;
      const [p0, p1] = row ? [box.y0, box.y1] : [box.x0, box.x1];
      const seg = (a: number, b: number): Record<string, string> => (row ? { left: pos(line), top: pos(a), height: len(a, b) } : { top: pos(line), left: pos(a), width: len(a, b) });
      if (isQuad(node)) {
        const k = (r: number) => p0 + (p1 - p0) * r;
        this.borderHandle(path, 0, seg(p0, k(Math.min(node.a.r, node.b.r))));
        this.borderHandle(path, 1, seg(k(Math.max(node.a.r, node.b.r)), p1));
      } else this.borderHandle(path, null, seg(p0, p1));
    }
    this.zSplitters();
  }

  /** A border handle sits just above the front-most panel it touches (under free windows in front of them). */
  private zSplitters() {
    if (!this.tree) return;
    for (const h of this.gridEl.querySelectorAll<HTMLElement>(":scope > .split")) {
      const zs = ids(at(this.tree, h.dataset.path ?? "")).map((id) => this.byId(id)?.s.z ?? 0);
      h.style.zIndex = String(2 * Math.max(0, ...zs) + 1);
    }
  }

  /** Double-click a border: arrange the snapped panels in the current preset again (equal sizes, no empty zones). */
  private resetSizes() {
    const list = this.tree ? ids(this.tree) : [];
    this.tree = list.length ? preset(settings.layout === "1" ? "auto" : settings.layout, list) : null;
    this.animate();
    this.applyLayout();
    this.persist();
  }

  private borderHandle(path: string, seg: 0 | 1 | null, pos: Record<string, string>) {
    const node = at(this.tree!, path) as Tile & { t: "split" };
    const dir = node.dir === "row" ? "v" : "h";
    const h = el("div", { class: `split ${dir}`, "data-path": path, title: seg === null
      ? t("Arraste para redimensionar os painéis vizinhos · duplo clique reorganiza", "Drag to resize the neighbouring panels · double-click re-arranges")
      : t("Arraste para redimensionar só este par · Shift: a linha inteira · duplo clique reorganiza", "Drag to resize just this pair · Shift: the whole line · double-click re-arranges") });
    Object.assign(h.style, pos);
    let target = path;
    let box: Rect = { x0: 0, x1: 1, y0: 0, y1: 1 };
    this.dragHandle(h, dir, (shift) => {
      target = path;
      if (seg !== null && !shift) {
        // Turn the 2×2 block so this segment's pair is a split of its own, then move only that pair.
        this.tree = replace(this.tree!, path, transpose(at(this.tree!, path)));
        target = path + (seg === 0 ? "a" : "b");
      }
      box = splits(this.tree!).find((x) => x.path === target)?.box ?? box;
    }, (f) => {
      const n = at(this.tree!, target);
      if (n.t !== "split") return;
      const [p0, p1] = n.dir === "row" ? [box.x0, box.x1] : [box.y0, box.y1];
      const min = Math.min(0.45, 0.06 / (p1 - p0)); // keep every panel at least ~6% of the screen
      const r = Math.min(Math.max((f - p0) / (p1 - p0), min), 1 - min);
      this.tree = replace(this.tree!, target, { ...n, r });
      this.placeAll();
    });
  }

  /** Drag plumbing: pointer capture, live update, save and redraw the handles when released. */
  private dragHandle(h: HTMLElement, dir: "v" | "h", onStart: (shift: boolean) => void, onMove: (f: number) => void) {
    h.addEventListener("dblclick", () => this.resetSizes());
    h.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      h.setPointerCapture(e.pointerId);
      document.body.classList.add("resizing");
      onStart(e.shiftKey);
      const g = this.gridEl.getBoundingClientRect();
      const move = (ev: PointerEvent) => {
        onMove(dir === "v" ? (ev.clientX - g.left - GAP) / (g.width - 2 * GAP) : (ev.clientY - g.top - GAP) / (g.height - 2 * GAP));
        // Move only the held handle: rebuilding the handles here would drop the pointer capture and end the drag.
        if (dir === "v") h.style.left = `${ev.clientX - g.left}px`;
        else h.style.top = `${ev.clientY - g.top}px`;
      };
      const up = () => {
        h.removeEventListener("pointermove", move);
        h.removeEventListener("pointerup", up);
        h.removeEventListener("lostpointercapture", up);
        document.body.classList.remove("resizing");
        this.saveTree();
        window.dispatchEvent(new Event("resize"));
        setTimeout(() => this.paintSplitters(), 0);
      };
      h.addEventListener("pointermove", move);
      h.addEventListener("pointerup", up);
      h.addEventListener("lostpointercapture", up);
    });
    this.gridEl.append(h);
  }

  // ---------------------------------------------------------------- workspaces
  /** Replace the panels with a workspace (any number of panels, zero included). Panels popped out into their own
   *  windows keep running there as independent windows. */
  applyView(view: ViewDef) {
    if (this.solo) return;
    if (this.winMode) {
      // Independent windows: the panels (placed as their layout would place them, under the bar) and the saved
      // windows all open as windows.
      const tiles = rects(preset(view.layout === "1" ? "auto" : view.layout, view.panels.map((_, i) => i + 1)));
      const boxOfTile = (r?: Rect): Box => (r ? { x: r.x0, y: r.y0, w: r.x1 - r.x0, h: r.y1 - r.y0 } : { x: 0.1, y: 0.1, w: 0.5, h: 0.6 });
      const placed = view.panels.map((s, i) => ({ panel: { ...s, id: 1, back: [], detached: undefined, float: undefined, z: undefined },
        rect: this.boxToScreen(s.float ?? boxOfTile(tiles.get(i + 1))) }));
      settings.layout = view.layout;
      saveSettings();
      return this.replaceWindows([...placed, ...(view.windows ?? [])]);
    }
    this.maxed = null;
    for (const p of this.panels) {
      p.dispose();
      p.root.remove();
    }
    this.panels = [];
    this.active = null;
    view.panels.forEach((s, i) => {
      const p = new Panel({ ...s, id: i + 1, back: [], detached: undefined, float: s.float ? { ...s.float } : undefined }, this);
      this.panels.push(p);
      this.gridEl.append(p.root);
    });
    settings.layout = view.layout;
    saveSettings();
    this.settle(view.tree ? structuredClone(view.tree) : null, view.layout);
    this.renumber();
    const front = this.front();
    if (front) this.activate(front);
    this.applyLayout();
    for (const p of this.panels) p.s.ctx ? p.show(p.s.ctx, false) : p.showEmpty();
    this.persist();
    if (view.windows) this.replaceWindows(view.windows);
  }

  snapshot(): ViewDef {
    return { layout: settings.layout, tree: this.tree ? structuredClone(this.tree) : null,
             panels: this.panels.map((p) => ({ ...p.s, back: [], detached: undefined, float: p.s.float ? { ...p.s.float } : undefined,
                                               tabs: p.s.tabs ? p.tabsNow().map((x) => ({ ...x, back: [] })) : undefined })),
             windows: this.solo ? undefined : this.windowsNow() };
  }

  /** A workspace still arranged as its layout preset: snapped into it, or free windows just where it puts them
   *  (main.ts: a built-in workspace left this way needs no saved override). */
  inPreset(v: ViewDef): boolean {
    if (!v.panels.length) return !v.tree;
    if (!v.tree && v.panels.every((p) => !p.float)) return true; // tiled-era save: arranged by the preset on load
    const tree = preset(v.layout === "1" ? "auto" : v.layout, v.panels.map((p) => p.id));
    if (v.tree) return JSON.stringify(v.tree) === JSON.stringify(tree);
    const { W, H } = this.size();
    const r = rects(tree);
    const near = (a: number, b: number) => Math.abs(a - b) < 0.006;
    return v.panels.every((p) => {
      const tile = r.get(p.id), f = p.float;
      if (!tile || !f) return false;
      const b = tileBox(tile, W, H);
      return near(f.x, b.x) && near(f.y, b.y) && near(f.w, b.w) && near(f.h, b.h);
    });
  }

  persist() {
    save(this.storeKey, this.panels.map((p) => p.s));
    this.saveTree();
    this.onChange();
  }

  activate(p: Panel) {
    this.raise(p);
    if (this.active === p) return;
    this.active?.root.classList.remove("active");
    this.active = p;
    p.root.classList.add("active");
    this.onChange();
  }

  activateIndex(i: number) {
    const p = this.panels[i];
    if (!p) return;
    if (settings.layout === "1" || this.maxed) {
      this.maxed = this.maxed ? p : null;
      this.activate(p);
      this.applyLayout();
    }
    this.activate(p);
    p.bodyEl.focus();
  }

  applyLayout() {
    this.closeAssist();
    const single = this.single();
    this.gridEl.classList.toggle("l-1", !!single);
    this.gridEl.classList.toggle("desk", !single);
    this.placeAll();
    this.panels.forEach((p) => {
      p.root.hidden = !!single && p !== single;
      // Full-screen function look only when a panel fills the screen.
      p.root.classList.toggle("full", p === single);
      p.paintMaxIcon();
    });
    this.paintEmpty();
    window.dispatchEvent(new Event("resize"));
    setTimeout(() => this.paintSplitters(), 0);
  }

  /** Empty workspace screen (main window, zero panels); rebuild = repaint its texts (language change). */
  paintEmpty(rebuild = false) {
    const cur = this.gridEl.querySelector(":scope > .ws-empty");
    if (rebuild || this.panels.length || this.solo) cur?.remove();
    if (!this.panels.length && !this.solo && this.emptyView && !this.gridEl.querySelector(":scope > .ws-empty")) this.gridEl.append(this.emptyView());
  }

  /** Arrange every window in a preset (2×2 and 3 need their panel count; otherwise Auto); "1" shows the active panel
   *  alone. With snapping on the windows snap into the arrangement; off, they are free windows placed in it. */
  setLayout(l: typeof settings.layout) {
    if (this.solo) return;
    const need: Record<string, number> = { "2x2": 4, "1p2": 3, "3x1": 3 };
    const list = this.panels.map((p) => p.s.id);
    if (need[l] && need[l] !== list.length) {
      toast(t(`Este layout é para ${need[l]} painéis — usando Auto com ${list.length}`, `This layout is for ${need[l]} panels — using Auto with ${list.length}`));
      l = "auto";
    }
    settings.layout = l;
    this.maxed = null;
    saveSettings();
    if (l !== "1" && list.length) {
      const tree = preset(l, list);
      if (settings.snap) this.tree = tree;
      else {
        const { W, H } = this.size();
        for (const [id, r] of rects(tree)) {
          const p = this.byId(id);
          if (p) p.s.float = tileBox(r, W, H);
        }
        this.tree = null;
      }
      this.animate();
    }
    this.applyLayout();
    this.persist();
  }

  /** Cascade every window (free, one size, stepping down and right in stacking order); snapped ones leave the layout. */
  cascade() {
    if (this.solo || !this.panels.length) return;
    const { W, H } = this.size();
    const w = Math.min(1, Math.max(0.55, 520 / W)), h = Math.min(1, Math.max(0.6, 340 / H));
    const order = [...this.panels].sort((a, b) => (a.s.z ?? 0) - (b.s.z ?? 0));
    cascadeBoxes(order.length, W, H, w, h).forEach((b, i) => { order[i].s.float = b; });
    this.tree = null;
    this.maxed = null;
    if (settings.layout === "1") {
      settings.layout = "auto";
      saveSettings();
    }
    this.animate();
    this.applyLayout();
    this.persist();
  }

  /** Window snapping on/off (a setting, like Windows' "Snap windows"). Off: every snapped panel stays where it is as a
   *  free window. On: nothing moves until a window is dragged to a side or corner (or the windows are arranged). */
  setSnap(on: boolean) {
    settings.snap = on;
    saveSettings();
    if (!this.solo && !on) this.unsnapAll();
    this.applyLayout();
    this.persist();
    toast(on ? t("Encaixe ligado: arraste uma janela até uma borda ou canto (Shift: ao lado de um painel encaixado)", "Snapping on: drag a window to a side or corner (Shift: beside a snapped panel)")
             : t("Encaixe desligado: janelas livres", "Snapping off: free windows"));
  }

  toggleMax(p: Panel) {
    if (this.solo) return;
    this.maxed = this.maxed === p ? null : p;
    this.activate(p);
    this.applyLayout();
  }

  /** Execute a command line in a panel (default: active; a function with no panel open creates one). */
  run(input: string, target: Panel | null = this.active) {
    if (this.winMode) {
      // The bar: settings and shell commands run here; functions, tickers and "n <GO>" go to the window used last.
      const p = parse(input);
      if (/^\s*\d{1,3}\s*$/.test(input) && !menuOpen()) return this.runInWindow(input, null);
      if (p.kind === "fn" && !SETTINGS_FNS.has(p.ctx.fn)) return this.runInWindow(input, p.ctx);
    }
    const n = /^\s*(\d{1,3})\s*$/.exec(input)?.[1];
    if (n) return this.pickNumber(Number(n), target);
    closeMenu();
    // FLOAT: take the panel out of the snapped layout / snap it in (shell-only command, handled before the parser)
    if (/^\s*(FLOAT|FLUTUAR)\s*$/i.test(input)) return target ? this.toggleSnap(target) : toast(t("Nenhum painel aberto", "No panel open"));
    const p = parse(input, target?.s.ctx ?? undefined);
    switch (p.kind) {
      case "error":
        if (p.message) toast(p.message);
        return;
      case "setting":
        return this.setting(p.key, p.value);
      case "shell":
        return this.shell(p.name, p.args, target);
      case "fn": {
        // Settings and technical functions open in the settings pop-up (settingsdialog.ts), not in a panel.
        if (SETTINGS_FNS.has(p.ctx.fn) && !this.solo) {
          pushHistory(ctxToCommand(p.ctx));
          return openSettings(p.ctx, (cmd) => this.run(cmd));
        }
        if (!target) {
          if (this.solo) return;
          target = this.createPanel(this.blank());
        }
        if (target.s.detached) return toast(t("Este painel está em outra janela — use “Trazer de volta”", "This panel is in another window — use “Bring back”"));
        pushHistory(ctxToCommand(p.ctx));
        // Add-ons with a tab of their own (FnDef.ownTab, e.g. KRNS AI): go back to the add-on's tab in this panel if it
        // has one; otherwise a panel showing something else keeps it and gains a tab (an empty tab is used as it is).
        if (lookup(p.ctx.fn)?.ownTab && target.s.ctx?.fn !== p.ctx.fn) {
          const at = target.tabsNow().findIndex((x, i) => i !== target!.tabIndex() && x.ctx?.fn === p.ctx.fn);
          if (at >= 0 || target.s.ctx) {
            if (at >= 0) target.switchTab(at);
            else target.addTab(p.ctx);
            this.activate(target);
            return this.onChange();
          }
        }
        target.show(p.ctx);
        this.activate(target);
        if (p.explicitSecurity && p.ctx.security && target.s.group) this.broadcast(target, p.ctx.security);
        this.onChange();
      }
    }
  }

  /** "<number> <GO>": 90/91/92 open the panel menus; otherwise pick an item of the open
   *  menu, a numbered row in the active panel, or a numbered news line (400+). */
  pickNumber(n: number, target: Panel | null) {
    if (menuOpen() && pickMenu(n)) return;
    if (target?.related?.pick(n)) return;  // the Related Functions Menu takes "<n> <GO>" while open
    closeMenu();
    if (!target) return toast(t("Nenhum painel aberto", "No panel open"));
    if (n >= 90 && n <= 92) {
      const btn = target.actEl.querySelector<HTMLElement>(`[data-menu="${n}"]`)!;
      const anchor = btn.offsetParent ? btn : (target.titleEl.querySelector(".opts") as HTMLElement);
      const items = n === 90 ? target.actionItems() : n === 91 ? target.outputItems() : target.settingsItems();
      return openMenu(anchor, items);
    }
    for (const tbl of target.bodyEl.querySelectorAll<HTMLTableElement>("table[data-numbered]")) {
      if ((tbl as any).pick?.(n)) return;
    }
    if (window.dispatchEvent(new CustomEvent("pbb:number", { detail: n, cancelable: true }))) toast(`${n}) —`);
  }

  /** Linked groups: other unpinned panels in the same group follow the new security. */
  broadcast(from: Panel, security: string) {
    this.followLink(from.s.group!, security, from);
    post({ type: "link", from: WINDOW_ID, group: from.s.group!, security }); // panels in other windows follow too
  }

  private followLink(group: string, security: string, from: Panel | null) {
    for (const q of this.panels) {
      if (q === from || q.s.group !== group || q.s.pinned || q.s.detached || !q.s.ctx) continue;
      const def = lookup(q.s.ctx.fn);
      if (def?.needsSecurity && q.s.ctx.security !== security) q.show({ ...q.s.ctx, security });
    }
  }

  shell(name: string, args: string[], target: Panel | null) {
    if (name === "NEW") return this.addPanel(/^(WIN|WINDOW|JANELA)$/.test(args[0] ?? "") ? "window" : "grid");
    if (name === "LAYOUT") {
      if (args[0] === "CASCADE" || args[0] === "CASCATA") return this.cascade();
      const map: Record<string, typeof settings.layout> = { "2X2": "2x2", "1+2": "1p2", "1P2": "1p2", "3": "3x1", "3X1": "3x1", "1": "1", AUTO: "auto" };
      const l = map[args[0] ?? ""];
      return l ? this.setLayout(l) : toast("LAYOUT 2x2 | 1+2 | 3x1 | 1 | AUTO | CASCADE");
    }
    if (!target) return toast(t("Nenhum painel aberto", "No panel open"));
    if (name === "GROUP") {
      const g = (args[0] ?? "").toUpperCase();
      target.s.group = (GROUPS as readonly string[]).includes(g) ? (g as Group) : null;
      target.paintChrome();
      return this.persist();
    }
    if (name === "PIN") return target.togglePin();
    if (name === "BACK") return target.goBack();
    if (name === "CLEAR") return target.showEmpty();
    if (name === "CLOSE") return this.closePanel(target);
  }

  setting(key: string, value: string) {
    const v = value.toLowerCase();
    if (key === "snap" && (v === "on" || v === "off")) return this.setSnap(v === "on");
    if ((key === "windows" || key === "janelas") && (v === "on" || v === "off")) return void this.setWinMode(v === "on");
    if (key === "tabs" && TAB_STRIP[v]) {
      // The panel tab strip: grey (default) or black, as on the terminal's newer windows.
      settings.tabStrip = TAB_STRIP[v];
      document.documentElement.dataset.tabs = settings.tabStrip;
      saveSettings();
      return toast(`:tabs ${settings.tabStrip}`);
    }
    if (key === "ribbon" && (v === "on" || v === "off")) {
      setRibbon(v === "on");
      return toast(`:ribbon ${v}`);
    }
    if (key === "lang" && (v === "pt" || v === "en")) settings.lang = v;
    else if (key === "tz") settings.tz = value === "market" || !value ? "America/Sao_Paulo" : value;
    else if (key === "alias") settings.aliases = v === "on";
    else if (key === "palette" && PALETTE_WORDS[v]) {
      save(PALETTE_KEY, PALETTE_WORDS[v]);
      applyPalette(PALETTE_WORDS[v]);
    }
    else if (key === "theme" && THEME_WORDS[v]) {
      // Two themes: The Terminal ("classic", also "terminal") and Alternative Terminal ("dark", "alternative").
      // The removed ones (modern, navy…) still answer, quietly, with The Terminal.
      const th = THEME_WORDS[v];
      settings.theme = th;
      document.documentElement.dataset.theme = th;
    } else return toast(":lang pt|en · :tz <IANA> · :alias on|off · :snap on|off · :windows on|off · :ribbon on|off · :theme classic|dark (The Terminal | Alternative Terminal) · :palette default|cb");
    saveSettings();
    toast(`:${key} ${key === "theme" ? settings.theme : key === "palette" ? palette() : value}`);
    for (const p of this.panels) (p.s.ctx ? p.show(p.s.ctx, false) : p.showEmpty());
    this.paintEmpty(true);
    this.onChange();
  }
}
