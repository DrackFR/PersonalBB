// Panel manager: a desktop of panel windows (any number, zero = empty workspace). Every panel is a free window that
// can be dragged by its header and resized from any edge or corner, over the others; with window snapping on
// (settings.snap, like Windows' Snap) windows dragged to a side or corner snap into a layout that re-arranges itself.
// Also: colour-linked groups (A–F), pin, back-stack, per-panel status line, export. The search/command line writes into the
// active panel (or opens a panel when there is none); a security change is broadcast to other unpinned panels in the
// same group.
// Panel frame (Launchpad look, 2026-11-24, design/panel.css): one dark title line (--h-title) — at the left [mnemonic]
// [function title ▾ picker] [subtitle] [state pill] [on hover / focus only:
// number, ‹ ›, function gear, >_ command line, ? help]; in the middle [⋮ drag handle] [security field] [▾ recent securities,
// lists, related functions] [∞ link group];
// at the right [quote, charts only] [≡ Options, yellow while the panel is active or under the pointer: Actions · Output ·
// Settings — "90/91/92 GO" open those sections] [↗ pop out] [□ maximise] [× close]; under it the two quote rows, the
// function's menu row, its tab strip (only with several or named tabs), the tool row, the body and the footer.
import { showCommandError } from "./shell/cmderror";
import { bindView, exportManifests, viewSettled } from "./api";
import { ptArm, ptBegin, ptFail, ptRequest, ptSettle, ptStale } from "./paneltiming";
import { quoteFor } from "./shell/quotecache";
import { installSearch } from "./shell/search";
import { ctxToCommand, lookup, parse, registry, retailCtx, secLabel, takesSecurity, usesSecurity, viewCtx } from "./command";
import { openSettings, SETTINGS_FNS } from "./settingsdialog";
import { big, curSym, date, dateTime, num, srcText, t } from "./format";
import { closeMenu, menuOpen, openMenu, pickMenu, type MenuItem } from "./menus";
import { svgIcon } from "./shell/topbar";
import { setTheme, type Theme } from "./design/theme";
import { terminalFrame, terminalFrames } from "./shell/bbterm";
import { secPill, subscribeMarkets } from "./shell/markets";
import { history, load, pushHistory, save, settings, saveSettings, type Settings } from "./state";
import type { Ctx, ExportData, StatusInfo, View } from "./types";
import { downloadCsv, el, emptyState, flashTick, showError, sparkline, toast, toTsv } from "./ui";
import { nextSteps } from "./nextsteps";
import { warmOnHover } from "./prefetch";
import { viewRefresh } from "./refresh";
import { openRelated, type GalleryAsk } from "./relatedmenu";
import { carry, relatedFor } from "./shell/relfns";
import { subscribeQuote } from "./shell/quotestream";
import { secBox } from "./shell/secbox";
import { recentSecurities } from "./shell/recents";
import { downloadXlsx, joined, metaLines, panelData, printPanel } from "./shell/panelexport";
import "./shell/psec.css";
import { pickFunction } from "./fnpicker";
import { caption, listMenuItems, mayHoldList, readList, startListDrag, type PbbList } from "./listdrag";
import type { SnapshotPayload } from "./functions/tools";
import { canAskAbout, explainPanel, fxRedo, fxReopen, fxUndo } from "./panelfx";
import { ClosedStack, LAYOUT_HISTORY_LIMIT, LayoutHistory, layoutSig, type LayoutSnap } from "./panelfx-core";
import { WINDOW_ID, WINMODE_KEY, channel, closeThisWindow, lockThisWindow, minimizeThisWindow, openPanelWindow, post, raiseThisWindow,
         setMainWindowBar, toggleMaxThisWindow, windowRect, winModeOn, type WinMsg, type WinNav, type WinRect } from "./windows";
import { componentRect, placeComponent, reportComponent } from "./lp-dock";
import { isLpToken, parseLp } from "./lpwin-core";
import { ask, dropComponent, newComponent, openLpWindow, openTerminal, screenArea } from "./lpwindows";
import { isTauri } from "./api";
import { ribbonOn, setRibbon } from "./shell/ribbon";
import { at, autoInsert, dropAt, ids, insert, isQuad, mapIds, preset, prune, rects, remove, replace, splits, tidy, transpose,
         validTree, type Rect, type Side, type Target, type Tile } from "./tiling";
import { GAP, OLD_GAP, cascade as cascadeBoxes, clampMove, covered, freeSpot, magnetMove, magnetResize, resizePx, tileBox, tilePx,
         toBox, toPx, zoneAt, gridMove, gridResize, anyVisible, deskSize, repairBoxes, type Box, type Dir, type Px } from "./desktop";

/** SNAP: the tools chunk (functions/tools.ts) loads on the first snapshot; the payload is read at click time. */
const snapshotPanel = (v: { ctx: Ctx }, payload: SnapshotPayload): void => {
  void import("./functions/tools").then((m) => m.saveSnapshot(v, payload));
};

/** Display label in the terminal convention (command.ts, shared with the screen kit): "PETR4 BZ Equity". */
export { secLabel };
const shortLabel = (sec: string) => secLabel(sec).replace(/ (Equity|Crypto|Index|Comdty|Curncy)$/, "");

/** Panel-only glyphs (the top bar's svgIcon set has no chevrons, kebab or prompt): same 16-unit grid and stroke. */
const PANEL_ICONS: Record<string, string> = {
  // the list handle (View.setList, listdrag.ts): three rows with a grip
  list: '<path d="M6.5 4.5h7M6.5 8h7M6.5 11.5h7"/><path d="M2.5 3.5v1.2M2.5 7.4v1.2M2.5 11.3v1.2" stroke-width="1.8"/>',
  back: '<path d="M9.8 3.8L5.6 8l4.2 4.2"/>',
  fwd: '<path d="M6.2 3.8L10.4 8l-4.2 4.2"/>',
  more: '<circle cx="8" cy="3.6" r="1.1" fill="currentColor" stroke="none"/><circle cx="8" cy="8" r="1.1" fill="currentColor" stroke="none"/>' +
        '<circle cx="8" cy="12.4" r="1.1" fill="currentColor" stroke="none"/>',
  prompt: '<path d="M3 4.5L6.5 8 3 11.5M8.5 11.5h4.5"/>',
};
const pIcon = (name: string, size = 14): HTMLElement => {
  if (!PANEL_ICONS[name]) return svgIcon(name, size);
  const s = el("span", { class: "ico", "aria-hidden": "true" });
  s.innerHTML = `<svg width="${size}" height="${size}" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" ` +
    `stroke-linecap="round" stroke-linejoin="round" focusable="false">${PANEL_ICONS[name]}</svg>`;
  return s;
};

/** Functions whose quote sits in the title line (reference 17) instead of a second "PETR4 BZ …" strip under it;
 *  the secondary figures (At, O/H/L, Val, source) move to its tooltip. */
const TITLE_QUOTE = new Set(["CHART", "DESC", "FIN", "GD"]);

// The 60 s quote cache (quoteFor) lives in shell/quotecache.ts: the shared security header reads the same request.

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

/** W's list while the user has stored none (launchpad.ts DEFAULT_WATCH). */
const DEFAULT_WATCH = ["PETR4", "VALE3", "ITUB4", "MGLU3", "DEMO3"];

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
  /** Tabs (the strip under the header, shown only with several or named tabs). Functions add them (View.newTab, add-ons
   *  with ownTab), saves from before 2026-11-11 may hold user-made ones; the user no longer adds tabs by hand (a new
   *  screen is a workspace tab of the window). Each keeps its own command, back-stack and name; the active tab's
   *  command and back-stack are the live ctx/back above, so its entry here may be stale. Absent = one tab. */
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
  Home: { layout: "auto", panels: [P(1, null, "HOME")] },  // the start-of-day screen (functions/home.ts); the app opens on it
  Main: { layout: "2x2", panels: [P(1, "B", "W"), P(2, "B", "CHART", "PETR4", ["3M", "VS", "VALE3"]), P(3, "B", "GD", "PETR4"), P(4, null, "NEWS")] },
  "Sec Analysis": { layout: "2x2", panels: [P(1, "B", "DESC", "PETR4"), P(2, "B", "FIN", "PETR4"), P(3, "B", "CHART", "PETR4"), P(4, "B", "CN", "PETR4")] },
  Macro: { layout: "2x2", panels: [P(1, "C", "MACRO", undefined, ["BR"]), P(2, "C", "SERIES", undefined, ["SGS:432"]), P(3, "C", "SERIES", undefined, ["SGS:1"]), P(4, null, "BOND", undefined, ["NTN-B", "2035"])] },
  ...Object.fromEntries(RECIPES.map((r) => [r.key, recipeView(r)])),
};

/** The Launcher's default view (launcher.ts opens each panel as a window): first word, chart, description, market map, world
 *  indices, worksheet library. Each slot names the function and what stands in for it while its module is not there. */
export function launchpadView(): ViewDef {
  const slot = (id: number, group: Group, names: string[], float: Box): PanelState => {
    const fn = names.find((n) => registry.has(n)) ?? names[names.length - 1];
    return { ...P(id, group, fn, registry.get(fn)?.needsSecurity ? "PETR4" : undefined), float, z: id };
  };
  return { layout: "auto", tree: null, panels: [
    slot(1, "A", ["FIRS", "TOP", "NEWS"], { x: 0.005, y: 0.008, w: 0.325, h: 0.48 }),
    slot(2, "A", ["GP", "CHART"], { x: 0.334, y: 0.098, w: 0.325, h: 0.39 }),
    slot(3, "A", ["DESC"], { x: 0.663, y: 0.098, w: 0.332, h: 0.39 }),
    slot(4, null, ["IMAP", "MMAP"], { x: 0.005, y: 0.496, w: 0.37, h: 0.496 }),
    slot(5, null, ["WEI"], { x: 0.379, y: 0.496, w: 0.28, h: 0.496 }),
    slot(6, null, ["WLIB", "WSL"], { x: 0.663, y: 0.496, w: 0.332, h: 0.496 }),
  ] };
}

/** On-screen names of the built-in workspaces (the keys above are stored in pbb.view / pbb.views and never change). */
export const VIEW_LABELS: Record<string, [pt: string, en: string]> = {
  Home: ["Início", "Home"], Main: ["Principal", "Main"], "Sec Analysis": ["Análise de ativo", "Security analysis"], Macro: ["Macro", "Macro"],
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
  /** The ⋮ button: one menu with the Actions / Output / Settings sections ("90/91/92 GO" open one section here). */
  optsBtn: HTMLElement;
  /** The function's gear (View.tabGear, e.g. the NEWS feed settings), shown in the title line while set. */
  gearBtn: HTMLElement;
  abort: AbortController | null = null;
  disposers: (() => void)[] = [];
  exporter: (() => ExportData) | null = null;
  /** The list the screen shows (View.setList): the title line's list handle drags it. */
  lister: (() => PbbList | null) | null = null;
  listBtn: HTMLElement;
  exportManifests: unknown[] = [];  // C12: declared with setExport, sent by SNAP
  lastStatus: StatusInfo | null = null;
  /** Some answer on screen is the last good copy (api.ts bindView): the status line shows a stale badge. */
  staleInfo: { savedAt: number; error?: string } | null = null;
  /** The next show() reuses answers fetched this recently (ms) instead of fetching again (after a stale refresh). */
  reuseNext = 0;

  quoteEl: HTMLElement;
  /** Slot of the shared security header (View.header, shell/sechead.ts): one compact strip between the tab strip and
   *  the function's own toolbar; hidden while no function has mounted one. */
  headEl: HTMLElement;
  /** Compact quote in the title line (charts, reference 17). */
  tquoteEl: HTMLElement;
  /** The security of the title line: its field (secbox.ts), its drop-down and the drag handle left of it. */
  secSel: HTMLElement;
  private secCaret: HTMLElement;
  private secGrip: HTMLElement;
  /** The terminal's title line (shell/bbterm.ts). */
  private frame!: ReturnType<typeof terminalFrame>;
  /** The security the field shows (undefined: not drawn yet). */
  private secDrawn: string | null | undefined = undefined;
  /** Stop following the running quote of the strip. */
  private quoteOff: (() => void) | null = null;
  /** "Suggested Functions" strip above the footer (panels wide enough; hidden while the screen has one of its own). */
  sugEl: HTMLElement;
  /** The command field under the window header. */
  cmdEl: HTMLElement;
  cmdIn: HTMLInputElement;
  private showSearch: () => void;
  private cmdToggle: HTMLButtonElement;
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
    this.secCaret = el("button", { type: "button", class: "psec-dd", "aria-haspopup": "menu",
                                   onclick: (e: Event) => { e.stopPropagation(); openMenu(this.secCaret, this.securityItems(), { plain: true }); } });
    this.secSel = el("span", { class: "secsel psec", "data-tauri-drag-region": "false" });
    this.secGrip = el("span", { class: "pgrip", "aria-hidden": "true", "data-tauri-drag-region": "false" }, "⁞");
    this.pill = el("span", { class: "spill", hidden: true });
    // Titles and aria-labels are set in paintChrome(), so a language switch (which re-shows panels) updates them.
    const iconBtn = (name: string, run: (b: HTMLElement) => void, cls = "") =>
      el("button", { type: "button", class: `pib ${cls}`,
                     onclick: (e: Event) => { e.stopPropagation(); run(e.currentTarget as HTMLElement); } }, pIcon(name));
    this.maxBtn = mgr.solo && !mgr.lp ? null : iconBtn("max", () => (mgr.lp ? void (mgr.locked || toggleMaxThisWindow()) : this.mgr.toggleMax(this)), "pmax");
    this.optsBtn = el("button", { type: "button", class: "pib opts",
                                  onclick: (e: Event) => { e.stopPropagation(); openMenu(e.currentTarget as HTMLElement, this.optionItems()); } },
      pIcon("menu", 12), el("span", { class: "opts-t" }));
    this.gearBtn = iconBtn("gear", (b) => this.gear?.fn(b), "pgear");
    this.gearBtn.hidden = true;
    // The list handle: drag it onto another panel or into PBQuant; a click shows the same choices as a menu.
    this.listBtn = el("button", { type: "button", class: "pib plist", draggable: "true", hidden: true, "data-tauri-drag-region": "false",
      onclick: (e: Event) => {
        e.stopPropagation();
        const list = this.lister?.();
        if (!list?.items.length) return void toast(t("A lista está vazia", "The list is empty"));
        openMenu(e.currentTarget as HTMLElement, listMenuItems(list, { here: (cmd) => this.mgr.run(cmd, this), dropped: false }), { plain: true });
      },
      ondragstart: (e: DragEvent) => {
        e.stopPropagation();
        const list = this.lister?.();
        if (!list?.items.length) { e.preventDefault(); return; }
        this.mgr.dragList = this;
        startListDrag(e, list);
      },
      ondragend: () => { this.mgr.dragList = null; } }, pIcon("list"));
    const navBtn = (cls: string, icon: string, run: () => void) =>
      el("button", { type: "button", class: `pnav ${cls}`, onclick: (e: Event) => { e.stopPropagation(); run(); } }, pIcon(icon, 13));
    // Command line of this panel: what is typed here runs here (the top bar's line runs in the active panel).
    this.cmdIn = el("input", { class: "pcmd-in", type: "text", spellcheck: "false", autocomplete: "off" }) as HTMLInputElement;
    this.cmdToggle = el("button", { type: "button", class: "pw-cmd-prompt",
      onmousedown: (e: Event) => e.preventDefault(),
      onclick: () => {
        if (this.root.classList.contains("cmd-on") && document.activeElement === this.cmdIn) this.closeCmd();
        else this.openCmd();
      } }, "▶") as HTMLButtonElement;
    const caret = el("i", { class: "pw-cmd-caret", "aria-hidden": "true" });
    const mirror = el("span", { class: "pw-cmd-mirror", "aria-hidden": "true" });
    this.cmdEl = el("div", { class: "pw-cmd", "data-tauri-drag-region": "false" }, this.cmdToggle, this.cmdIn, mirror, caret);
    const placeCaret = () => {
      const start = this.cmdIn.selectionStart ?? this.cmdIn.value.length;
      const end = this.cmdIn.selectionEnd ?? start;
      caret.hidden = start !== end;
      mirror.textContent = this.cmdIn.value.slice(0, end);
      const offset = Math.max(0, Math.min(mirror.offsetWidth - this.cmdIn.scrollLeft, this.cmdIn.clientWidth - 7));
      caret.style.left = `${this.cmdIn.offsetLeft + offset}px`;
    };
    for (const ev of ["input", "keyup", "click", "focus", "select", "scroll"]) this.cmdIn.addEventListener(ev, placeCaret);
    this.cmdIn.addEventListener("blur", () => this.root.classList.remove("cmd-on"));
    this.tquoteEl = el("span", { class: "ptq", hidden: true });
    // Left: what the panel shows. Middle: its security and link group. Right: Options, pop out, maximise, close. The rest
    // of the tools (number, back / forward, function gear, >_, ?) show at the left while the pointer is over the title
    // line or the focus is in it, and are in Options.
    this.titleEl = el("div", { class: "ptitle" },
      el("span", { class: "pleft" },
        el("span", { class: "fnm", "aria-hidden": "true" }),
        el("span", { class: "fn pick", role: "button", tabindex: "0",
                     onclick: (e: Event) => { e.stopPropagation(); this.pickFn(e.currentTarget as HTMLElement); },
                     onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") this.pickFn(e.currentTarget as HTMLElement); } }),
        el("span", { class: "sub" }),
        this.pill,
        el("span", { class: "phov" },
          el("span", { class: "pn" }, String(s.id)),
          navBtn("pback", "back", () => this.goBack()),
          navBtn("pfwd", "fwd", () => this.goForward()),
          this.gearBtn,
          iconBtn("prompt", () => this.openCmd(), "pcmdbtn"),
          iconBtn("help", () => this.mgr.help(this), "phelp"))),
      el("span", { class: "pmid" },
        this.secGrip,
        this.secSel,
        this.gchip),
      el("span", { class: "pright" },
        this.tquoteEl,
        el("span", { class: "tools" },
          this.listBtn,
          this.optsBtn,
          mgr.solo && !mgr.lp ? null : iconBtn("popout", () => void (mgr.lp ? this.mgr.toTerminal() : this.mgr.detach(this)), "ppop"),
          this.maxBtn,
          iconBtn("close", () => (mgr.solo ? void this.mgr.closeWindow() : this.mgr.closePanel(this)), "pclose"))));
    this.quoteEl = el("div", { class: "pquote" });
    this.menuEl = el("div", { class: "pmenu" });
    this.tabsEl = el("div", { class: "ptabs", role: "tablist" });
    this.headEl = el("div", { class: "psechead", hidden: true });
    this.toolEl = el("div", { class: "ptool" });
    this.bodyEl = el("div", { class: "pbody", tabindex: "0" });
    this.infoEl = el("span", { class: "pst" });
    this.nextEl = el("nav", { class: "pnext", hidden: true });
    this.statusEl = el("div", { class: "pstatus" }, this.infoEl, this.nextEl);
    this.sugEl = el("nav", { class: "bb-suggested-bar psug", hidden: true });
    // Resize handles of a free window: four edges and four corners (hidden while snapped); the bottom-right corner is
    // also the visible grip.
    const grips = (["n", "s", "e", "w", "nw", "ne", "sw", "se"] as Dir[]).map((d) =>
      el("div", { class: `rz rz-${d}${d === "se" ? " fresize" : ""}`, onpointerdown: (e: PointerEvent) => this.mgr.resizeWindow(this, d, e) }));
    this.root = el("section", { class: "panel", "data-id": s.id, role: "region", "aria-label": t(`Painel ${s.id}`, `Panel ${s.id}`),
                                onmousedown: () => this.mgr.activate(this) },
      this.titleEl, this.cmdEl, this.quoteEl, this.menuEl, this.tabsEl, this.headEl, this.toolEl, this.bodyEl, this.sugEl, this.statusEl, ...grips);
    this.frame = terminalFrame(this.root, this.titleEl, () => this.mgr.run("IB", this));
    // a short panel keeps its room for the screen: the suggested functions stay in the footer
    new ResizeObserver(() => this.root.classList.toggle("pshort", this.root.clientHeight < 360)).observe(this.root);
    this.showSearch = installSearch(this.cmdIn, {
      // the terminal's line steps aside once the command runs (shell/bbterm.css)
      run: (cmd) => { placeCaret(); this.mgr.run(cmd, this); if (this.root.classList.contains("bbterm")) this.closeCmd(); },
      ask: () => { placeCaret(); this.mgr.run("ASK", this); },
      openGallery: () => {
        this.mgr.activate(this);
        window.dispatchEvent(new CustomEvent("pbb:gallery"));
      },
      leave: () => this.closeCmd(),
    }, { compact: true, clearOnRun: true });
    this.root.addEventListener("focusin", () => this.mgr.activate(this));
    const control = (e: Event) => (e.target as HTMLElement).closest("button, .fn, .secsel, .pgrip, .opts, .gchip, .spill, .ptq, input, select");
    // Double-click to fullscreen (Settings → Workspace, on by default).
    this.titleEl.addEventListener("dblclick", (e) => { if (!control(e) && !mgr.solo && settings.dblFull !== false) this.mgr.toggleMax(this); });
    this.titleEl.addEventListener("contextmenu", (e) => {
      if ((e.target as HTMLElement).closest("[data-sec], input")) return; // the header's security: secactions.ts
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
      const tgt = e.target as HTMLElement;
      const ctrlG = e.ctrlKey && !e.altKey && !e.metaKey && !e.shiftKey && e.key.toLowerCase() === "g";
      const shortcut = !e.ctrlKey && !e.altKey && !e.metaKey && (e.key === "/" || e.key === ">") &&
        !tgt.closest("input, textarea, select, [contenteditable]");
      if (!e.defaultPrevented && (ctrlG || shortcut)) {
        e.preventDefault();
        e.stopPropagation();
        this.openCmd();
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
      const types = e.dataTransfer?.types ?? [];
      if (tab ? tab.panel !== this : types.includes(TICKER_DRAG) || (mayHoldList(types) && this.mgr.dragList !== this)) {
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
      const dt = e.dataTransfer;
      // A whole list (another panel's list handle, a PBQuant grid): what to do with it is asked in a menu.
      const list = dt && mayHoldList(dt.types) ? readList(dt.types, (k) => dt.getData(k), false) : null;
      if (list && list.items.length > 1) {
        e.preventDefault();
        if (this.mgr.dragList === this) return;
        this.mgr.activate(this);
        const at = el("span", { style: { position: "fixed", left: `${e.clientX}px`, top: `${e.clientY}px`, width: "0", height: "0" } });
        document.body.append(at);
        openMenu(at, listMenuItems(list, { here: (cmd) => this.mgr.run(cmd, this), load: (id) => this.mgr.dropSecurity(this, id), dropped: true }), { plain: true });
        setTimeout(() => at.remove(), 0);
        toast(t(`Lista recebida: ${caption(list)}`, `List received: ${caption(list)}`), 2000);
        return;
      }
      const sec = dt?.getData(TICKER_DRAG) || (list?.items.length === 1 ? list.items[0].id : "");
      if (sec) {
        e.preventDefault();
        this.mgr.dropSecurity(this, sec);
      }
    });
    // A security typed in the title line or on the amber box of the screen's bar (secbox.ts).
    this.root.addEventListener("pbb:load-security", (e) => this.mgr.dropSecurity(this, (e as CustomEvent<string>).detail));
    // The pop-out mark of a screen's crimson bar (screen.ts): the panel's own window, or a copy of it in another one.
    this.root.addEventListener("pbb:popout", () => void this.mgr.popOut(this));
    // DESC's own "Related Functions Menu" button on the title line (des.ts).
    this.root.addEventListener("pbb:related", (e) => this.openRelatedMenu(e.target as HTMLElement));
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

  /** Focus the window's command line, or the terminal command line when the window chrome is tucked away. */
  openCmd() {
    this.mgr.activate(this);
    if (this.cmdEl.hidden) {
      const cmd = document.getElementById("cmd");
      cmd?.focus();
      cmd?.click();
      return;
    }
    this.root.classList.add("cmd-on");
    this.cmdIn.focus();
    if (this.cmdIn.getAttribute("aria-expanded") !== "true") this.showSearch();
  }

  closeCmd() {
    if (document.activeElement === this.cmdIn) this.bodyEl.focus();
    this.root.classList.remove("cmd-on");
  }

  chromeAnchor(anchor = this.optsBtn) {
    return this.titleEl.hidden ? document.getElementById("cmd") ?? this.bodyEl : anchor;
  }

  /** PAGE FWD / PAGE BACK: the screen takes the key ("pbb:page", cancelable: screen.ts pageTabs), else its longest scrolled part
   *  moves a page. False when nothing moved. */
  page(dir: 1 | -1): boolean {
    if (!this.bodyEl.dispatchEvent(new CustomEvent("pbb:page", { detail: dir, cancelable: true }))) return true;
    const room = (n: HTMLElement) => (dir > 0 ? n.scrollHeight - n.clientHeight - n.scrollTop : n.scrollTop);
    const scrolls = (n: HTMLElement) => n.scrollHeight > n.clientHeight + 2 && /auto|scroll/.test(getComputedStyle(n).overflowY);
    const list = [this.bodyEl, ...this.bodyEl.querySelectorAll<HTMLElement>("div, section, main, article")].filter((n) => n.offsetParent && n.clientHeight > 60 && scrolls(n) && room(n) > 1);
    const best = list.sort((a, b) => b.clientHeight * b.clientWidth - a.clientHeight * a.clientWidth)[0];
    if (!best) return false;
    best.scrollBy({ top: dir * Math.max(40, best.clientHeight - 40) });
    return true;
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
    const tabs = [...this.tabsEl.querySelectorAll<HTMLElement>(".ptab")];
    tabs.forEach((b, i) => b.classList.toggle("pt-drop", i === at));
  }

  paintChrome() {
    const g = this.s.group;
    // Link group: the ∞ mark in the group's colour with its letter (grey without a group), a pin mark when pinned.
    this.gchip.replaceChildren(el("span", { class: "ginf", "aria-hidden": "true", style: g ? { color: `var(--g-${g.toLowerCase()})` } : {} }, "∞"),
      ...(g ? [el("span", { class: "gletter", style: { color: `var(--g-${g.toLowerCase()})` } }, g)] : []),
      ...(this.s.pinned ? [svgIcon("pin", 11)] : []));
    this.gchip.classList.toggle("on", !!g);
    this.gchip.classList.toggle("pinned", this.s.pinned);
    this.gchip.title = `${g ? t(`Grupo ${g}`, `Group ${g}`) : t("Sem grupo", "No group")}${this.s.pinned ? t(" · fixado", " · pinned") : ""}` +
      t(" — clique para trocar o grupo ou fixar", " — click to change the group or pin");
    this.gchip.setAttribute("aria-label", this.gchip.title);
    const def = this.s.ctx && registry.get(this.s.ctx.fn);
    const sec = this.s.ctx?.security;
    // "FIRS First Word": the mnemonic, then the function's title.
    (this.titleEl.querySelector(".fnm") as HTMLElement).textContent = this.s.ctx?.fn ?? "";
    (this.titleEl.querySelector(".fn") as HTMLElement).textContent = !this.s.ctx ? t("Função", "Function") : def ? t(...def.title) : this.s.ctx.fn;
    this.paintSub();
    // The security is a field (type another one: secbox.ts), also a [data-sec] element: right-click for its functions, drag
    // it — or the handle left of it — onto another panel.
    if (this.secDrawn !== (sec ?? null)) {
      this.secDrawn = sec ?? null;
      const box = secBox({ ...(sec ? { sec } : { label: "", placeholder: t("ativo", "security") }), cls: "ptitle-sec" });
      this.secSel.replaceChildren(el("span", { class: "psec-t", hidden: true }, sec ? secLabel(sec) : ""), box, this.secCaret);
    }
    if (sec) this.secGrip.dataset.sec = sec;
    else delete this.secGrip.dataset.sec;
    this.secGrip.title = sec ? t("Arraste para carregar o ativo em outro painel", "Drag to load the security in another panel") : "";
    this.secCaret.title = t("Ativos recentes, listas e funções relacionadas", "Recent securities, lists and related functions");
    this.secCaret.setAttribute("aria-label", this.secCaret.title);
    // Functions that take no security (BOND, MACRO, NEWS…) show no security selector.
    this.secSel.hidden = !!def && !takesSecurity(def);
    (this.optsBtn.querySelector(".opts-t") as HTMLElement).textContent = t("Opções", "Options");
    // Bare functions (FQ): the title bar floats over the body and shows only under the pointer (panel.css .panel.bare).
    this.root.classList.toggle("bare", !!def?.bare);
    (this.titleEl.querySelector(".pback") as HTMLButtonElement).disabled = !this.s.back.length;
    (this.titleEl.querySelector(".pfwd") as HTMLButtonElement).disabled = !this.fwd.length;
    this.cmdIn.setAttribute("aria-label", t(`Linha de comando do painel ${this.s.id}`, `Panel ${this.s.id} command line`));
    this.cmdIn.placeholder = t("Buscar ou executar neste painel", "Search or run in this panel");
    this.cmdToggle.title = t("Busca do painel (/ ou Ctrl+G)", "Panel search (/ or Ctrl+G)");
    this.cmdToggle.setAttribute("aria-label", this.cmdToggle.title);
    this.gearBtn.hidden = !this.gear;
    this.root.classList.toggle("pnoctx", !this.s.ctx);
    this.frame.paint(this.s.ctx?.fn ?? null, sec && !this.secSel.hidden ? sec : null);
    this.paintTips();
    this.paintPill();
    this.paintMaxIcon();
    this.paintTabs();
  }

  /** Subtitle: what the function reported (View.subtitle) or the command's tails ("3M VS VALE3"). */
  paintSub() {
    const sub = this.titleEl.querySelector(".sub") as HTMLElement;
    const ctx = this.s.ctx;
    const rest = this.fnSub || (ctx?.tails.length ? ctx.tails.join(" ") : "");
    sub.replaceChildren(...(rest ? [el("span", { class: "sub-t" }, rest)] : []));
    sub.title = ctx ? [ctxToCommand(ctx), this.fnSub].filter(Boolean).join(" — ") : "";
    if (this.fnSub) sub.dataset.fn = "1";
    else delete sub.dataset.fn;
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

  /** A tab a function opens (View.newTab, e.g. NEWS "Criar feed"; add-ons with FnDef.ownTab). The user has no "new tab"
   *  of their own any more (2026-11-11): a new screen is a workspace tab, "open in new tab" opens a new panel. */
  addTab(ctx: Ctx, name?: string) {
    const tabs = this.tabsNow();
    tabs.push({ ctx, back: [], ...(name ? { name } : {}) });
    this.openTab(tabs, tabs.length - 1);
    this.mgr.activate(this);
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

  /** A copy of tab i in a new panel of the workspace (it used to be a new tab here; the user no longer adds tabs). */
  duplicateTab(i: number) {
    const x = this.tabsNow()[i];
    if (this.mgr.solo || !x?.ctx) return;
    this.mgr.createPanel({ id: 0, group: this.s.group, pinned: false, ctx: { ...x.ctx, tails: [...x.ctx.tails] }, back: [] });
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
    const rel: MenuItem[] = sec ? relatedFor(sec).filter((x) => x.fn !== ctx.fn).slice(0, 5)
      .map((x, k) => ({ label: `${x.fn} — ${x.title}`, ...(k ? {} : { head: shortLabel(sec), sep: true }), run: () => this.mgr.run(x.cmd, this) })) : [];
    const head = `${ctx.fn} · ${t(...def.title)}`;
    return [...own.map((it, k) => (k ? it : { ...it, head: it.head ?? head })), ...rel];
  }

  tabItems(i: number): MenuItem[] {
    const n = this.tabsNow().length;
    const fn = i === this.tabIndex(n) ? this.fnItems() : [];
    const panel: MenuItem[] = [
      { label: t("Renomear aba…", "Rename tab…"), run: () => this.renameTab(i) },
      ...(this.mgr.solo ? [] : [
        { label: t("Duplicar em um painel novo", "Duplicate into a new panel"), disabled: !this.tabsNow()[i]?.ctx, run: () => this.duplicateTab(i) },
        { label: t("Mover para um painel novo", "Move to a new panel"), disabled: n < 2, run: () => this.mgr.tearOffTab(this, i, "free"), sep: true },
        { label: t("Mover para uma janela própria", "Move to a window of its own"), run: () => this.mgr.tearOffTab(this, i, "window") },
      ]),
      { label: t("Fechar aba", "Close tab"), disabled: n < 2, run: () => this.closeTab(i), sep: true },
      { label: t("Fechar as outras abas", "Close the other tabs"), disabled: n < 2, run: () => this.closeOtherTabs(i) },
    ];
    // The function's entries first; the tab's own follow under their heading.
    return [...fn, ...panel.map((it, k) => (k ? it : { ...it, head: t("ABA", "TAB"), sep: fn.length > 0 }))];
  }

  /** Tab strip: one tab per command kept in this panel, the active one lit; shown only with several tabs or a named
   *  one. Double-click renames, middle-click closes, right-click opens the tab menu, drag moves. */
  paintTabs() {
    const tabs = this.tabsNow();
    const cur = this.tabIndex(tabs.length);
    this.tabsEl.hidden = !(tabs.length > 1 || tabs[0]?.name);
    this.gearBtn.hidden = !this.gear;
    if (this.gear) this.gearBtn.title = this.gear.title;
    this.tabsEl.replaceChildren(...tabs.map((x, i) => {
      const label = this.tabLabel(x);
      const tab = el("button", { type: "button", class: `ptab${i === cur ? " on" : ""}`, role: "tab", "aria-selected": String(i === cur),
                                 title: `${label}${x.ctx ? ` — ${ctxToCommand(x.ctx)}` : ""}\n${t("Duplo clique renomeia · botão do meio fecha · botão direito: menu",
                                   "Double-click renames · middle-click closes · right-click: menu")}`,
                                 onclick: () => this.switchTab(i) },
        el("span", { class: "ptab-l" }, ...this.tabParts(x, label)),
        tabs.length > 1 ? el("span", { class: "ptab-x", role: "button", title: t("Fechar aba", "Close tab"), "aria-label": t("Fechar aba", "Close tab"),
          onclick: (e: Event) => { e.stopPropagation(); this.closeTab(i); } }, svgIcon("close", 10)) : null);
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
    }));
  }

  /** Header tooltips / aria-labels in the current language (repainted on every show, so :lang reaches them). */
  paintTips() {
    const q = (sel: string) => this.root.querySelector<HTMLElement>(sel);
    const tip = (n: HTMLElement | null, s: string, aria = true) => {
      if (!n) return;
      n.title = s;
      if (aria) n.setAttribute("aria-label", s);
    };
    tip(q(".ptitle .opts"), t("Opções do painel — Ações (90), Saída (91), Configurações (92)", "Panel options — Actions (90), Output (91), Settings (92)"));
    tip(q(".ptitle .pback"), t("Voltar (Alt+←)", "Back (Alt+←)"));
    tip(q(".ptitle .pfwd"), t("Avançar (Alt+→)", "Forward (Alt+→)"));
    tip(q(".ptitle .pcmdbtn"), t("Linha de comando deste painel (tecla >)", "This panel's command line (> key)"));
    tip(q(".ptitle .phelp"), t("Ajuda desta função (F1)", "Help on this function (F1)"));
    tip(q(".ptitle .ppop"), this.mgr.lp ? t("Levar para o Terminal (esta janela fecha)", "Move into the Terminal (this window closes)")
      : t("Destacar em uma nova janela (este espaço fica com um painel vazio)", "Pop out into a new window (this slot becomes an empty panel)"));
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
    const on = this.mgr.lp ? this.mgr.winMaxed : this.mgr.maxed === this;
    this.maxBtn.replaceChildren(pIcon(on ? "restore" : "max"));
    this.maxBtn.classList.toggle("on", on);
  }

  // ---- the ⋮ menu ----
  /** The ⋮ menu: Actions, Output and Settings (the old numbered menus 90/91/92) as titled sections of one menu. */
  optionItems(): MenuItem[] {
    const part = (head: string, items: MenuItem[], first = false) => items.map((it, i) => (i ? it : { ...it, head, sep: !first }));
    return [
      ...part(t("AÇÕES", "ACTIONS"), this.actionItems(false), true),
      ...part(t("SAÍDA", "OUTPUT"), this.outputItems()),
      ...part(t("CONFIGURAÇÕES", "SETTINGS"), this.settingsItems()),
      ...part(t("JANELA", "WINDOW"), this.windowItems()),
    ];
  }

  /** Link group menu: group A–F / none, pin. */
  groupItems(): MenuItem[] {
    return [
      ...GROUPS.map((g) => ({ label: t(`Grupo ${g}`, `Group ${g}`), swatch: `var(--g-${g.toLowerCase()})`, checked: this.s.group === g,
                              run: () => this.setGroup(g) })),
      { label: t("Sem grupo (não vinculado)", "No group (not linked)"), checked: this.s.group === null, run: () => this.setGroup(null) },
      { label: t("Fixar (não segue o grupo)", "Pin (ignore the group)"), checked: this.s.pinned, sep: true, run: () => this.togglePin() },
    ];
  }

  actionItems(includeWindow = true): MenuItem[] {
    return [
      { label: t("Voltar", "Back"), disabled: !this.s.back.length, run: () => this.goBack() },
      { label: t("Avançar", "Forward"), disabled: !this.fwd.length, run: () => this.goForward() },
      { label: this.s.pinned ? t("Desafixar painel", "Unpin panel") : t("Fixar painel", "Pin panel"), run: () => this.togglePin() },
      { label: t("Trocar grupo de vínculo", "Change link group"), run: () => this.cycleGroup() },
      { label: t("Escolher função…", "Choose function…"), run: () => this.pickFn(this.chromeAnchor(this.titleEl.querySelector<HTMLElement>(".fn") ?? this.optsBtn)) },
      ...(this.relatedSecurity() || this.s.ctx ? [{ label: t("Funções relacionadas…", "Related functions…"), run: () => this.openRelatedMenu(this.chromeAnchor(this.secSel)) }] : []),
      { label: t("Busca do painel (/ ou Ctrl+G)", "Panel search (/ or Ctrl+G)"), run: () => this.openCmd() },
      // AF-4 (aiscreen-ui): "Ask AI about this panel" — functions/ai.ts takes the panel's mark (data-ask-ref, stable while
      // panels are renumbered) and command; not on ASK, SEAR, RTN or a panel popped out / of a popped-out window.
      ...(this.s.ctx && !this.mgr.solo && !this.s.detached && !["ASK", "SEAR", "RTN", "ROUTINES", "ROTINAS"].includes(this.s.ctx.fn)
        ? [{ label: t("Perguntar à IA sobre este painel", "Ask AI about this panel"), run: () => {
            this.root.dataset.askRef ||= `p${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;
            window.dispatchEvent(new CustomEvent("pbb:ask-about-panel", { detail: { ref: this.root.dataset.askRef, label: ctxToCommand(this.s.ctx!) } }));
          } }] : []),
      // "Explain this panel": the panel's command goes to ASK as a question (panelfx.ts); the needs-key card shows without a key.
      ...(canAskAbout(this.s.ctx, !!this.mgr.solo, !!this.s.detached)
        ? [{ label: t("Explicar este painel (ASK)", "Explain this panel (ASK)"), run: () => void explainPanel(this) }] : []),
      ...(this.gear ? [{ label: `${this.gear.title}…`, run: () => this.gear?.fn(this.chromeAnchor(this.gearBtn.hidden ? this.optsBtn : this.gearBtn)) }] : []),
      { label: t("Recarregar", "Refresh"), run: () => this.s.ctx && this.show(this.s.ctx, false) },
      { label: t("Ajuda desta função (F1)", "Help on this function (F1)"), run: () => this.mgr.help(this) },
      { label: t("Limpar painel", "Clear panel"), run: () => this.showEmpty(), sep: true },
      ...(includeWindow ? this.windowItems() : []),
    ];
  }

  windowItems(): MenuItem[] {
    if (this.mgr.lp) return [
      { label: t("Levar para o Terminal", "Move into the Terminal"), run: () => void this.mgr.toTerminal() },
      { label: t("Maximizar / restaurar", "Maximise / restore"), run: () => void toggleMaxThisWindow() },
      ...(isTauri ? [{ label: t("Minimizar", "Minimize"), run: () => void minimizeThisWindow() }] : []),
      { label: t("Abrir o Launcher (LP)", "Open the Launcher (LP)"), run: () => this.mgr.run("LP") },
      { label: t("Abrir uma cópia em outra janela", "Open a copy in another window"), disabled: !this.s.ctx, run: () => void this.mgr.popOut(this) },
      { label: t("Fechar janela", "Close window"), disabled: this.mgr.locked, run: () => void this.mgr.closeWindow() },
    ];
    if (this.mgr.solo) return [
      ...(winModeOn() ? [] : [{ label: t("Anexar à janela principal", "Attach to the main window"), run: () => void this.mgr.adoptIntoMain() }]),
      { label: t("Abrir uma cópia em outra janela", "Open a copy in another window"), disabled: !this.s.ctx, run: () => void this.mgr.popOut(this) },
      { label: t("Fechar janela", "Close window"), run: () => void this.mgr.closeWindow() },
    ];
    // One screen per tab (2026-12-12): the tab closes; another screen opens in a Launchpad window.
    if (this.mgr.onePanel) return [
      { label: t("Abrir no Launchpad (BLP)", "Open in Launchpad (BLP)"), disabled: !this.s.ctx, run: () => void this.mgr.detach(this) },
      { label: t("Fechar a aba", "Close the tab"), run: () => this.mgr.closePanel(this) },
    ];
    return [
      { label: t("Maximizar / restaurar", "Maximise / restore"), run: () => this.mgr.toggleMax(this) },
      ...(settings.snap ? [{
        label: this.mgr.isSnapped(this) ? t("Desencaixar (janela livre)", "Unsnap (free window)") : t("Encaixar no layout", "Snap into the layout"),
        run: () => this.mgr.toggleSnap(this),
      }] : []),
      { label: t("Destacar em nova janela", "Pop out into a new window"), run: () => this.mgr.detach(this) },
      { label: t("Fechar painel", "Close panel"), run: () => this.mgr.closePanel(this) },
        { label: t("Reabrir último painel fechado (Ctrl+Shift+T)", "Reopen last closed panel (Ctrl+Shift+T)"), disabled: !this.mgr.closedCount, sep: true,
          run: () => fxReopen(this.mgr) },
        { label: t("Desfazer layout (Ctrl+Z)", "Undo layout (Ctrl+Z)"), disabled: !this.mgr.canUndoLayout, run: () => fxUndo(this.mgr) },
        { label: t("Refazer layout (Ctrl+Shift+Z)", "Redo layout (Ctrl+Shift+Z)"), disabled: !this.mgr.canRedoLayout, run: () => fxRedo(this.mgr) },
    ];
  }

  outputItems(): MenuItem[] {
    return [
      { label: "Excel (.xlsx)", run: () => this.exportXlsx() },
      { label: "CSV (Ctrl+Shift+E)", run: () => this.exportCsv() },
      { label: t("Copiar tabela (TSV)", "Copy table (TSV)"), run: () => this.copyTsv() },
      { label: t("Copiar como imagem", "Copy as image"), run: () => void import("./panelimage").then((m) => m.copyPanelImage(this.root, this.s.ctx)) },
      { label: t("Salvar PNG", "Save PNG"), run: () => void import("./panelimage").then((m) => m.savePanelPng(this.root, this.s.ctx)) },
      { label: t("Imprimir (Ctrl+P)", "Print (Ctrl+P)"), run: () => this.print() },
      { label: t("Snapshot reproduzível (SNAP)", "Reproducible snapshot (SNAP)"), run: () => {
          const data = joined(this.data());
          if (!data || !this.s.ctx) return toast(t("Nada para salvar neste painel", "Nothing to snapshot in this panel"));
          snapshotPanel({ ctx: this.s.ctx }, { data, status: this.lastStatus ?? undefined, manifests: this.exportManifests });
        } },
    ];
  }

  settingsItems(): MenuItem[] {
    return [
      { label: t("Fontes e tema…", "Fonts and theme…"), run: () => this.mgr.run("FONTS", this) },
      { label: settings.lang === "en" ? "Português" : "English", sep: true, run: () => this.mgr.run(`:lang ${settings.lang === "en" ? "pt" : "en"}`) },
      { label: settings.aliases ? t("Desligar aliases", "Aliases off") : t("Ligar aliases (DES, GP, FA…)", "Aliases on (DES, GP, FA…)"), run: () => this.mgr.run(`:alias ${settings.aliases ? "off" : "on"}`) },
      { label: palette() === "cb" ? t("Paleta para daltonismo (azul/laranja): ligada (desligar)", "Colour-blind palette (blue/orange): on (turn off)")
                                  : t("Paleta para daltonismo (azul/laranja): desligada (ligar)", "Colour-blind palette (blue/orange): off (turn on)"),
        run: () => this.mgr.run(`:palette ${palette() === "cb" ? "default" : "cb"}`) },
      { label: ribbonOn() ? t("Faixa de cotações e manchetes: ligada (desligar)", "Ticker ribbon: on (turn off)") : t("Faixa de cotações e manchetes: desligada (ligar)", "Ticker ribbon: off (turn on)"),
        run: () => this.mgr.run(`:ribbon ${ribbonOn() ? "off" : "on"}`) },
    ];
  }

  /** "Related Functions Menu »": the terminal's menu over the panel — of its security, or of its function when that takes none
   *  (a plain menu in an empty panel). */
  openRelatedMenu(anchor: HTMLElement) {
    const def = this.s.ctx ? registry.get(this.s.ctx.fn) : undefined;
    const last = this.relatedSecurity() ?? null;
    const sec = def && !def.needsSecurity && !(usesSecurity(def) && this.s.ctx?.security) ? null : last;
    if (this.related && document.querySelector(".rfm")) { this.related.close(); this.related = null; return; }
    if (!sec && !def) return openMenu(anchor, this.relatedItems());
    this.mgr.activate(this);
    const below = this.quoteEl.classList.contains("on") ? this.quoteEl : this.cmdEl.hidden ? null : this.cmdEl;
    this.related = openRelated(this.root, below, {
      security: sec, current: this.s.ctx?.fn, last,
      run: (cmd) => this.mgr.run(cmd, this),
      // The arrow mark used to open a new tab here; tabs are no longer made by hand, so it opens a new panel.
      runInNewPanel: (cmd) => this.mgr.runInNewPanel(cmd),
      gallery: (o) => window.dispatchEvent(new CustomEvent<GalleryAsk>("pbb:gallery", { detail: o })),
    });
  }

  /** The functions of the panel's security, by its asset class (shell/relfns.ts). */
  relatedItems(): MenuItem[] {
    const sec = this.relatedSecurity();
    if (!sec) return [{ label: t("Buscar um ativo", "Search for a security"), run: () => this.openCmd() }];
    return [...relatedFor(sec).map((x) => ({ label: `${x.fn.padEnd(10)} ${x.title}`, run: () => this.mgr.run(x.cmd, this) })),
      // The full "Related Functions Menu" overlay (it had its own link in the old header).
      { label: t("Todas as funções relacionadas… »", "All related functions… »"), sep: true, run: () => this.openRelatedMenu(this.chromeAnchor(this.secSel)) }];
  }

  /** The ▾ beside the security (title line, navigation row): recent securities, the W lists, then its functions. `anchor` is
   *  where a list opens. */
  securityItems(anchor: HTMLElement = this.secCaret): MenuItem[] {
    const cur = this.s.ctx?.security, def = this.s.ctx ? registry.get(this.s.ctx.fn) : undefined;
    const load_ = (sec: string) => this.mgr.dropSecurity(this, sec);
    const recent = recentSecurities(history, (c) => { const x = parse(c); return x.kind === "fn" && x.explicitSecurity ? x.ctx.security : undefined; })
      .filter((s) => s !== cur).slice(0, 8);
    const main = load<unknown>("pbb.watch", []), named = load<unknown>("pbb.lists", {});
    const lists: [string, string[]][] = [[load<string>("pbb.watch.name", "") || "W", Array.isArray(main) ? main as string[] : []],
      ...(named && typeof named === "object" ? Object.entries(named as Record<string, string[]>) : [])];
    const back = () => setTimeout(() => openMenu(anchor, this.securityItems(anchor), { plain: true }), 0);
    const listItems = (name: string, ids: string[]): MenuItem[] => [{ label: `◂ ${t("Listas", "Lists")}`, run: () => void back() },
      ...ids.slice(0, 60).map((s, i): MenuItem => ({ label: secLabel(s), checked: s === cur, ...(i ? {} : { sep: true, head: name }), run: () => load_(s) })),
      { label: t("Abrir a lista no W", "Open the list in W"), checked: false, sep: true, run: () => this.mgr.runInNewPanel(name === lists[0][0] ? "W" : `W @${name}`) }];
    const open = lists.filter(([, ids]) => Array.isArray(ids) && ids.length);
    return [
      { label: t("Buscar ou digitar um ativo…", "Search or type a security…"), run: () => setTimeout(() => this.editSecurity(), 0) },
      ...recent.map((s, i): MenuItem => ({ label: secLabel(s), ...(i ? {} : { sep: true, head: t("Ativos recentes", "Recent securities") }), run: () => load_(s) })),
      ...open.slice(0, 8).map(([name, ids], i): MenuItem => ({ label: `${name} (${ids.length}) ▸`, ...(i ? {} : { sep: true, head: t("Listas", "Lists") }),
        run: () => void setTimeout(() => openMenu(anchor, listItems(name, ids), { plain: true }), 0) })),
      ...(cur && def && usesSecurity(def) ? [{ label: t("Tirar o filtro do ativo", "Clear the security filter"), sep: true, run: () => this.s.ctx && this.show({ fn: this.s.ctx.fn, tails: this.s.ctx.tails }) }] : []),
      ...(this.relatedSecurity() ? this.relatedItems().map((it, i) => (i === 0 ? { ...it, sep: true, head: secLabel(this.relatedSecurity()!) } : it)) : []),
    ];
  }

  /** Start typing in the title line's security field (the command line when the title is hidden). */
  editSecurity() {
    const box = this.secSel.hidden || !this.secSel.offsetParent ? null : this.secSel.querySelector<HTMLInputElement>("input");
    if (box) { this.mgr.activate(this); box.focus(); } else this.openCmd();
  }

  private relatedSecurity() {
    return this.s.ctx?.security ?? (this.mgr.active === this ? this.mgr.navInfo()?.security : null);
  }

  /** Pick the function by hand; security functions keep this panel's current security. */
  pickFn(anchor: HTMLElement) {
    pickFunction(anchor, this.s.ctx?.fn, (d) => {
      const sec = this.relatedSecurity();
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

  /** What the panel exports: the table its function declared, else what it shows (shell/panelexport.ts). */
  data() {
    return panelData(this.exporter, this.bodyEl, this.s.ctx);
  }

  copyTsv() {
    const d = joined(this.data());
    if (!d) return toast(t("Nada para copiar", "Nothing to copy"));
    navigator.clipboard?.writeText(toTsv(d)).then(() => toast(t("Tabela copiada (TSV)", "Table copied (TSV)")),
      () => toast(t("A área de transferência recusou a tabela", "The clipboard refused the table")));
  }

  exportXlsx() {
    void downloadXlsx(this.data(), this.s.ctx, this.lastStatus);
  }

  /** Print this panel only. */
  print() {
    if (!this.s.ctx) return toast(t("Nada para imprimir neste painel", "Nothing to print in this panel"));
    void printPanel(this.root, this.s.ctx, this.lastStatus);
  }

  /** Quote for security functions: two rows under the title (ticker, last, change, %, sparkline; then the state, At /
   *  Vol / O / H / L / Val and the source); charts carry it in the title line instead, the secondary figures in its
   *  tooltip. */
  async paintQuote(sec: string | undefined) {
    const seq = ++this.quoteSeq;
    this.quoteOff?.();
    this.quoteOff = null;
    const inTitle = !!sec && !this.titleEl.hidden && TITLE_QUOTE.has(this.s.ctx?.fn ?? "");
    this.tquoteEl.hidden = true;
    this.tquoteEl.replaceChildren();
    if (!sec) {
      this.quoteEl.classList.remove("on");
      return;
    }
    this.quoteEl.classList.toggle("on", !inTitle);
    this.quoteEl.replaceChildren(el("span", { class: "pq-1" }, el("i", { class: "pq-tag", "aria-hidden": "true" }), el("span", { class: "tk" }, shortLabel(sec))));
    let drawn: number | null = null;
    // The running quote (quotestream.ts) repaints the strip in place, with the tick flash, and the LIVE pill.
    this.quoteOff = subscribeQuote(sec, (tk, prev) => {
      if (seq !== this.quoteSeq) return;
      this.paintPill();
      if (!prev || drawn === null || tk.last === null || tk.last === drawn) return;
      const was = drawn, up = tk.last - was;
      void draw().catch(() => {}).then(() => flashTick(this.root.querySelector(inTitle ? ".ptq .pq-px" : ".pquote .pq-px") ?? this.quoteEl, up));
    }, () => this.root.offsetParent !== null);
    const draw = async () => {
      const q = await quoteFor(sec);
      if (seq !== this.quoteSeq) return;
      drawn = q.last;
      const chg = q.chg, pctv = q.pct;
      const cls = chg == null ? "" : chg > 0 ? "up" : chg < 0 ? "down" : "";
      const item = (l: string, v: string, tip = "") => el("span", { class: "pq-i", ...(tip ? { title: tip } : {}) }, el("span", { class: "l" }, l), el("span", { class: "v" }, v));
      // Ticker, currency, ▲/▼ price, change, sparkline — then the market state, time (d = delayed, c = closed), volume,
      // open / high / low and traded value. No bid/ask: the sources give none.
      const pill = secPill(sec);
      const bars = el("span", { class: `pq-bars ${pill?.kind ?? ""}`, title: pill?.title ?? "" },
        ...[1, 2, 3, 4, 5].map((i) => el("i", { style: { height: `${2 + i * 2}px` } })));
      const value = q.vol != null && q.last != null ? q.vol * q.last : null;
      const when = q.date ? (q.date.length > 10 ? q.date.slice(11, 16) : date(q.date)) : "—";
      const arrow = chg != null && chg !== 0 ? el("span", { class: "pq-ar" }, chg > 0 ? "↑" : "↓") : null;
      const px = () => el("span", { class: `pq-px ${cls}` }, el("span", { class: "pq-cur" }, curSym(q.currency)), arrow?.cloneNode(true) ?? "", num(q.last));
      const chgEl = () => el("span", { class: `pq-chg ${cls}` }, chg == null ? "—" : `${chg > 0 ? "+" : ""}${num(chg)}`);
      const pctEl = () => el("span", { class: `pq-pct ${cls}` }, pctv == null ? "" : `${pctv > 0 ? "+" : ""}${num(pctv)}%`);
      const valTip = t("Valor negociado ≈ volume × último preço", "Traded value ≈ volume × last price");
      if (inTitle) {
        this.tquoteEl.replaceChildren(px(), chgEl(), pctEl(), item("Vol", q.vol != null ? big(q.vol) : "—"));
        this.tquoteEl.title = [`${secLabel(sec)}${pill ? ` · ${pill.text}` : ""}`, `At ${when}`, `O ${num(q.open)}  H ${num(q.high)}  L ${num(q.low)}`,
          `Val ${value != null ? big(value) : "—"} (${valTip})`, q.source ? `${t("fonte", "source")} ${q.source}` : ""].filter(Boolean).join("\n");
        this.tquoteEl.hidden = false;
        return;
      }
      const spark = q.spark.length > 2 ? sparkline(q.spark, 64, 14, chg != null && chg < 0 ? "var(--down)" : "var(--up)") : null;
      if (spark) spark.classList.add("pq-spark");
      this.quoteEl.replaceChildren(
        el("span", { class: "pq-1" }, el("i", { class: "pq-tag", "aria-hidden": "true" }), el("span", { class: "tk", "data-sec": sec, title: secLabel(sec) }, shortLabel(sec)),
          px(), chgEl(), pctEl(), spark ?? ""),
        el("span", { class: "pq-2" },
          bars,
          item(t("Às", "At"), when), el("span", { class: "pq-d", title: pill?.title ?? "" }, pill?.kind === "delayed" ? "d" : pill?.kind === "closed" ? "c" : ""),
          item("Vol", q.vol != null ? big(q.vol) : "—"),
          item("O", num(q.open)), item("H", num(q.high)), item("L", num(q.low)),
          item("Val", value != null ? big(value) : "—", valTip),
          ...(q.source ? [el("span", { class: "pq-src" }, q.source)] : [])));
    };
    try {
      await draw();
    } catch {
      if (seq !== this.quoteSeq) return;
      if (inTitle) {
        this.tquoteEl.replaceChildren(el("span", { class: "pq-none" }, t("sem cotação", "no quote")));
        this.tquoteEl.hidden = false;
      } else this.quoteEl.append(el("span", { class: "pq-none" }, t("sem cotação", "no quote")));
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
    const p = this.data(), d = joined(p);
    if (!d) return toast(t("Nada para exportar neste painel", "Nothing to export in this panel"));
    downloadCsv(d, metaLines(this.s.ctx, this.lastStatus, p.own));
  }

  /** Clear the status line and offer the next steps for `ctx` (none for an empty or popped-out panel): small links
   *  that open a related function in this panel, so it keeps its link group. */
  paintFooter(ctx: Ctx | null) {
    this.infoEl.replaceChildren();
    this.infoEl.removeAttribute("title");
    const steps = nextSteps(ctx, (fn) => registry.get(fn), ctx ? (fn) => carry(ctx, fn) : undefined);
    this.paintSuggested(ctx, steps);
    this.nextEl.hidden = !steps.length;
    this.nextEl.setAttribute("aria-label", t("Próximos passos", "Next steps"));
    this.nextEl.replaceChildren(...(steps.length ? [el("span", { class: "pnext-h", "aria-hidden": "true" }, t("Próximo:", "Next:"))] : []),
      ...steps.map(({ fn, cmd, warm }) => {
        const title = t(...registry.get(fn)!.title);
        return el("button", { type: "button", class: "pnext-a", title: `${cmd} — ${title}`, "aria-label": `${fn}: ${title}`, "data-cmd": cmd,
                              onclick: () => this.mgr.run(cmd, this), ...warmOnHover(warm) }, fn);
      }));
  }

  /** The same steps as the terminal's "Suggested Functions" strip (psec.css hides it on narrow or short panels, which keep the
   *  links of the footer, and on screens that draw their own). Not in a component window, nor on HOME. */
  private paintSuggested(ctx: Ctx | null, steps: ReturnType<typeof nextSteps>) {
    const def = ctx ? registry.get(ctx.fn) : undefined;
    const on = steps.length > 0 && !this.mgr.lp && !!def && !def.bare && ctx!.fn !== "HOME";
    this.sugEl.hidden = !on;
    this.root.classList.toggle("has-psug", on);
    if (!on) return this.sugEl.replaceChildren();
    this.sugEl.setAttribute("aria-label", t("Funções sugeridas", "Suggested functions"));
    this.sugEl.replaceChildren(el("span", { class: "lbl" }, t("Funções sugeridas", "Suggested Functions")),
      ...steps.map(({ fn, cmd, warm }) => el("button", { type: "button", title: cmd, "data-cmd": cmd, onclick: () => this.mgr.run(cmd, this), ...warmOnHover(warm) },
        el("b", {}, fn), el("span", {}, t(...registry.get(fn)!.title)))));
  }

  setStatus(s: StatusInfo) {
    this.lastStatus = s; // kept for SNAP: the snapshot records the source/ingested stamp shown
    // The line shows the source and one freshness stamp (ingested, else published, else event), ellipsised as one
    // span; the other stamps and the function's note (base: often a long breakdown, e.g. NEWS's off-topic counts) go
    // to the tooltip with everything else, so the line never breaks mid-word or crowds the NEXT chips. A status with
    // neither source nor stamp shows its note instead.
    const src = s.source ? `${t("fonte", "source")} ${srcText(s.source)}` : "";
    const ev = s.event ? `${t("evento", "event")} ${date(s.event)}` : "";
    const pub = s.published ? `${t("publicado", "published")} ${date(s.published)}` : "";
    const ing = s.ingested ? `${t("ingerido", "ingested")} ${dateTime(s.ingested)}` : "";
    const all = [src, ev, pub, ing, s.base ?? ""].filter(Boolean);
    let shown = [src, ing || pub || ev].filter(Boolean);
    if (!shown.length && s.base) shown = [s.base];
    const nodes: Node[] = [];
    if (shown.length) nodes.push(el("span", { class: "pst-txt" }, shown.join(" · ")));
    if (all.length > shown.length) nodes.push(el("span", { class: "pst-more", "aria-hidden": "true" }, "+"));
    this.infoEl.title = all.join("\n");
    const st = this.staleInfo;
    if (st) {
      // Last good copy on screen (api.ts bindView): this badge wins over the function's own; click = load again.
      const at = new Date(st.savedAt).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
      nodes.push(el("button", { type: "button", class: "badge stale", style: { border: "0", cursor: "pointer" },
        title: (st.error ? `${st.error}\n` : "") + t("Dados em cache — clique para carregar de novo", "Cached data — click to load again"),
        onclick: () => this.s.ctx && this.show(this.s.ctx, false) },
        st.error ? t(`Cache · ${at} · falha`, `Cached · ${at} · failed`) : t(`Cache · ${at} · atualizando…`, `Cached · ${at} · refreshing…`)));
    } else if (s.badge) nodes.push(el("span", { class: `badge ${s.badge}` }, s.badgeText ?? s.badge));
    this.infoEl.replaceChildren(...nodes);
    // The shared security header (shell/sechead.ts) shows the same stamps in its freshness dot's popover.
    this.headEl.dispatchEvent(new CustomEvent("pbb:status", { detail: { status: s, cached: st } }));
  }

  dispose() {
    this.quoteOff?.();
    this.quoteOff = null;
    this.fnSub = "";
    this.related?.close();
    this.related = null;
    this.abort?.abort();
    this.disposers.forEach((d) => { try { d(); } catch { /* ignore */ } });
    this.disposers = [];
    this.exporter = null;
    this.exportManifests = [];
    this.lister = null;
    this.paintList();
    this.lastStatus = null;
    this.staleInfo = null;
    this.gear = null;
    this.fnMenu = null;
    this.menuEl.replaceChildren();
    this.headEl.replaceChildren();
    this.headEl.hidden = true;
    this.root.classList.remove("has-sechead");
  }

  /** Show the list handle while the screen has declared a list (its title says how many items, read when drawn). */
  paintList() {
    const list = this.lister?.() ?? null;
    this.listBtn.hidden = !list;
    this.listBtn.title = list ? `${caption(list)} — ${t("arraste para outro painel ou para o PBQuant; clique para opções", "drag onto another panel or into PBQuant; click for options")}` : "";
    this.listBtn.setAttribute("aria-label", t("Lista: arrastar ou opções", "List: drag or options"));
  }

  destroy() {
    this.cmdIn.blur();
    this.dispose();
    this.root.remove();
  }

  show(ctx: Ctx, pushBack = true) {
    if (pushBack && !this.goingFwd) this.fwd = [];
    if (pushBack && this.s.ctx) {
      this.s.back.push(this.s.ctx);
      if (this.s.back.length > 20) this.s.back.shift();
    }
    this.dispose();
    this.s.ctx = ctx;
    if (this === this.mgr.active) this.mgr.rememberSecurity(ctx.security);
    this.paintChrome();
    this.mgr.persist();
    if (this.mgr.solo) this.mgr.postAlive(); // the bar's navigation row, the Launcher's list
    const def = registry.get(ctx.fn);
    // Tool row: the function's own tabs/inputs (the security is in the title line; the row hides while empty).
    const inner = el("span", { style: { display: "contents" } });
    this.toolEl.replaceChildren(inner);
    this.paintFooter(ctx);
    this.paintQuote(def?.needsSecurity && !def.bare ? ctx.security : undefined);
    this.abort = new AbortController();
    const signal = this.abort.signal;
    const timing = ptArm(this.reuseNext > 0); // panel timing (paneltiming.ts): the clock starts here
    // Retry once + last good answer for this render's GETs (api.ts); a stale refresh re-shows with reuse.
    bindView(signal, {
      stale: (info) => {
        if (signal.aborted) return;
        if (info) ptStale(signal);
        this.staleInfo = info;
        this.setStatus(this.lastStatus ?? {});
      },
      reload: () => { if (!signal.aborted) { this.reuseNext = 15_000; this.show(ctx, false); } },
      request: () => ptRequest(signal),
    }, { reuseMs: this.reuseNext });
    this.reuseNext = 0;
    const view: View = {
      panelId: this.s.id,
      ctx: viewCtx(ctx),
      body: this.bodyEl,
      tool: inner,
      signal: this.abort.signal,
      status: (s) => this.setStatus(s),
      subtitle: (s) => { this.fnSub = s; this.paintSub(); },
      run: (cmd) => this.mgr.run(cmd, this),
      retail: (tails) => this.show(retailCtx(ctx, tails), false),
      reload: () => { if (!signal.aborted) this.show(ctx, false); },
      linkGroup: () => (this.s.pinned || this.s.detached ? null : this.s.group),
      link: (security) => {
        if (this.s.group) this.mgr.broadcast(this, security);
        else toast(t("Painel sem grupo — defina um grupo (A–F) para vincular", "Panel has no group — set one (A–F) to link"));
      },
      setExport: (fn, o) => { this.exporter = fn; this.exportManifests = exportManifests(o); },
      setList: (fn) => { if (!signal.aborted) { this.lister = fn; this.paintList(); } },
      exportCsv: () => this.exportCsv(),
      onDispose: (fn) => { this.disposers.push(fn); },
      every: viewRefresh(this.root, signal),
      menu: this.menuEl,
      header: this.headEl,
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
    ptBegin(ctx.fn, signal, timing);
    const run = async () => {
      if (def.needs?.length) {
        const { missingFor } = await import("./packs");
        const miss = await missingFor(def.needs);
        if (signal.aborted) return;
        if (miss.length) return packCard(miss[0]);
      }
      await def.render(view);
      if (ctx.fn === "HELP" && ctx.tails.length && !lookup(ctx.tails[0]) && !signal.aborted) {
        const search = this.bodyEl.querySelector<HTMLInputElement>(".hlp-search");
        if (search) {
          search.value = ctx.tails.join(" ");
          search.dispatchEvent(new Event("input"));
        }
      }
      viewSettled(signal);
      ptSettle(signal, !!this.bodyEl.firstElementChild?.matches("div.err[role=alert]")); // the function showed its own error card
    };
    run().catch(async (e) => {
      viewSettled(signal);
      if (e?.name === "AbortError" || signal.aborted) return;
      const { isPackMissing, packOf } = await import("./packs-logic");
      const id = isPackMissing(e) ? packOf(e) ?? def.needs?.[0] : undefined;
      if (id) return packCard(id);
      ptFail(signal);
      console.error(e);
      showError(view, e); // with a Retry button (ui.ts)
    });
  }

  showEmpty() {
    this.dispose();
    this.s.ctx = null;
    this.paintChrome();
    this.paintQuote(undefined);
    this.toolEl.replaceChildren();
    this.paintFooter(null);
    this.bodyEl.replaceChildren(el("div", { class: "empty pempty" },
      el("div", {}, t("Painel vazio — digite um comando (ex.: ", "Empty panel — type a command (e.g. "), el("code", {}, "PETR4 DESC"), ")"),
      el("div", { class: "ex" },
        el("button", { type: "button", class: "btn sm", onclick: (e: Event) => this.pickFn(e.currentTarget as HTMLElement) }, t("Escolher função…", "Choose function…")))));
  }
}

/** :tabs words (the old tab strip's grey/black background): still accepted, no visual meaning in the new look. */
const TAB_STRIP: Record<string, "grey" | "black"> = { grey: "grey", gray: "grey", cinza: "grey", black: "black", preto: "black", preta: "black" };

/** :theme words: Moderno ("dark", the default) and Clássico ("classic", the terminal look); the words of the retired
 *  light theme answer with Moderno. */
const THEME_WORDS: Record<string, Theme> = {
  modern: "dark", moderno: "dark", dark: "dark", escuro: "dark", navy: "dark", slate: "dark",
  classic: "classic", classico: "classic", "clássico": "classic", terminal: "classic", "the-terminal": "classic", bloomberg: "classic",
  alternative: "classic", alt: "classic", "alternative-terminal": "classic",
  light: "dark", claro: "dark", "modern-light": "dark", "moderno-claro": "dark",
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
  /** This window is a Launchpad component (a window of its own opened by the Launcher). */
  readonly lp: boolean;
  /** A component window is maximised (its □ / restore mark). */
  winMaxed = false;
  private lastSecurity: string | null = null;
  private securityKey: string;

  /** solo: token of a popped-out window, which holds just that one panel under its own storage key. */
  constructor(private gridEl: HTMLElement, private onChange: () => void, readonly solo: string | null = null) {
    this.lp = isLpToken(solo);
    this.storeKey = solo ? `pbb.solo.${solo}` : "pbb.panels";
    this.securityKey = this.securityStoreKey();
    this.lastSecurity = load<string | null>(this.securityKey, null);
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
    if (!solo) this.hist.reset(this.layoutSnap());
    if (solo && !this.panels[0].s.ctx) setTimeout(() => this.panels[0].pickFn(this.panels[0].titleEl.querySelector(".fn") as HTMLElement), 50);
    channel?.addEventListener("message", (e: MessageEvent<WinMsg>) => this.onMessage(e.data));
    // Windows report where they are (every 3 s and when asked); the main window keeps the list, so a workspace saves
    // and restores them, and the app reopens them at the next start (Tauri: the browser blocks unrequested pop-ups).
    if (solo) {
      const alive = () => this.postAlive();
      alive();
      setInterval(alive, 3000);
      // The bar's command line writes into the window the user worked in last.
      const focused = () => post({ type: "focus", token: solo });
      window.addEventListener("focus", focused);
      window.addEventListener("pointerdown", focused, true);
      if (document.hasFocus()) focused();
    } else {
      post({ type: "ping" });
      post({ type: "main-alive" });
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
      window.addEventListener("resize", () => {
        setTimeout(() => this.paintSplitters(), 0);
        this.checkDesk();
      });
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
  postAlive() {
    if (this.solo && !this.lp) post({ type: "nav", token: this.solo, nav: this.navInfo() });
    if (this.solo && this.lp) reportComponent(this.solo);
    else if (this.solo) post({ type: "alive", token: this.solo, rect: windowRect() });
  }

  /** This window's panel goes to the main window (opened first when it is closed) and the window closes once it is there: a
   *  component's "Move into the Terminal", a popped-out panel's "Attach to the main window". */
  async toTerminal() {
    const token = this.solo, p = this.panels[0];
    if (!token || !p) return;
    if (this.locked) return toast(t("A view está bloqueada: desbloqueie no Launcher", "The view is locked: unlock it in the Launcher"));
    const move = () => ask({ type: "adopt", token, state: { ...p.s, back: [], float: undefined } }, (m) => m.type === "adopted" && m.token === token, 900);
    let done = await move();
    if (!done) {
      await openTerminal();
      for (let i = 0; i < 15 && !done; i++) {
        await new Promise((r) => setTimeout(r, 600));
        done = await move();
      }
    }
    if (!done) return toast(t("O Terminal não respondeu", "The Terminal did not answer"));
    void openTerminal();
    dropComponent(token); // (a popped-out panel's storage is the main window's to drop: it answered)
    await closeThisWindow();
  }

  /** A component of a locked view (Launcher › Lock view): it stays where it is and open. */
  locked = false;
  private setLocked(on: boolean) {
    if (on === this.locked) return;
    this.locked = on;
    document.body.classList.toggle("lp-locked", on);
    const title = this.panels[0]?.titleEl;
    if (title && isTauri) title.setAttribute("data-tauri-drag-region", on ? "false" : "deep");
    void lockThisWindow(on);
  }

  /** Close this panel window (its × and menu). */
  async closeWindow() {
    if (this.locked) return toast(t("A view está bloqueada: desbloqueie no Launcher", "The view is locked: unlock it in the Launcher"));
    await closeThisWindow();
  }

  /** The panel in a window of its own: the main window's panel moves there; a panel that already is a window opens a copy. */
  async popOut(p: Panel) {
    if (!this.solo) return this.detach(p);
    if (!p.s.ctx) return;
    if (!(await this.openCopy({ ...p.s.ctx, tails: [...p.s.ctx.tails] }, p.s.group))) toast(t("Não foi possível abrir a janela (pop-ups bloqueados?)", "Could not open the window (pop-ups blocked?)"));
  }

  /** `ctx` in another window, from a window: a component opens a component, a popped-out panel another panel window. */
  private async openCopy(ctx: Ctx, group: Group = null): Promise<boolean> {
    if (this.lp) return openLpWindow(newComponent(ctx, [componentRect()], screenArea(), { group }));
    const token = `${Date.now().toString(36)}c${Math.random().toString(36).slice(2, 5)}`;
    save(`pbb.solo.${token}`, [{ ...this.blank(), id: 1, group, ctx }]);
    const r = windowRect();
    const ok = await openPanelWindow(token, `${ctxToCommand(ctx)} — PersonalBB`, r.w, r.h, { x: r.x + 28, y: r.y + 28 });
    if (!ok) try { localStorage.removeItem(`pbb.solo.${token}`); } catch { /* storage unavailable */ }
    return ok;
  }

  async detach(p: Panel) {
    if (this.onePanel) { if (p.s.ctx) this.host.launchpad?.(p.s.ctx); return; }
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
      this.postAlive();
    } else if ("token" in m && isLpToken(m.token) && !this.solo && m.type !== "adopt") {
      // the Launcher's windows are its own: never listed, restored or taken back here
    } else if (m.type === "move" && this.lp && this.solo === m.token) {
      void placeComponent(m.rect, m.physical).then(() => this.postAlive());
    } else if (m.type === "lock" && this.lp && this.solo === m.token) {
      this.setLocked(m.on);
    } else if (m.type === "act" && this.solo === m.token && !this.lp) {
      this.act(m.act);
    } else if (m.type === "nav" && !this.solo) {
      this.winNav.set(m.token, m.nav);
      if (this.winMode && m.token === this.focusToken()) this.onChange();
    } else if (m.type === "minimize" && this.lp && this.solo === m.token) {
      void minimizeThisWindow();
    } else if (m.type === "main-ping" && !this.solo) {
      post({ type: "main-alive" });
    } else if (m.type === "main-raise" && !this.solo) {
      void raiseThisWindow();
    } else if (m.type === "main-run" && !this.solo) {
      post({ type: "main-alive" });
      this.run(m.cmd);
    } else if (m.type === "run" && this.solo === m.token) {
      this.run(m.cmd);
    } else if (m.type === "raise" && this.solo === m.token) {
      void raiseThisWindow();
    } else if (m.type === "return" && this.solo && !this.lp) {
      void this.adoptIntoMain();
    } else if (m.type === "focus" && !this.solo) {
      const was = this.focusWin;
      this.focusWin = m.token;
      if (this.winMode && was !== m.token) this.onChange();
    } else if (m.type === "alive" && !this.solo) {
      this.liveWindows.set(m.token, { rect: m.rect, at: Date.now() });
      this.saveWindowLayout();
    } else if (m.type === "closed" && !this.solo) {
      this.liveWindows.delete(m.token);
      this.winNav.delete(m.token);
      if (this.winMode) this.onChange();
      this.saveWindowLayout();
      const p = this.panels.find((x) => x.s.detached === m.token);
      if (p) this.reattach(p, false);
      // A panel created directly in a window just goes away with it.
      else try { localStorage.removeItem(`pbb.solo.${m.token}`); } catch { /* storage unavailable */ }
    } else if (m.type === "adopt" && !this.solo) {
      post({ type: "adopted", token: m.token });
      if (this.adopted.has(m.token)) return; // asked again before the answer came
      this.adopted.add(m.token);
      const p = this.panels.find((x) => x.s.detached === m.token);
      if (p) return this.reattach(p, false);
      const s = m.state as PanelState;
      // Independent windows: there is no grid to come back to, so the panel opens as a window again.
      if (this.winMode) return void this.openWindows([{ panel: { ...s, back: [] }, rect: { ...windowRect(), w: 960, h: 620 } }]);
      this.addPanel("grid", { ...s, id: this.nextId(), back: [], detached: undefined, float: undefined, z: undefined });
    }
  }

  /** Windows whose panel came here (toTerminal). */
  private adopted = new Set<string>();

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
      for (const k of Object.keys(localStorage)) if (k.startsWith("pbb.solo.") && !isLpToken(k.slice(9)) && !live.has(k.slice(9))) localStorage.removeItem(k);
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
    return !this.solo && !this.onePanel && winModeOn();
  }

  /** What the main window does where it used to add a panel (2026-12-12, user request: the terminal's tabs). Each workspace
   *  tab holds one screen: a new screen is a new tab (newScreen), a screen of its own window a Launchpad component
   *  (launchpad), closing the screen closes its tab (closeScreen). Set by main.ts. */
  host: { newScreen?(ctx: Ctx | null): void; launchpad?(ctx: Ctx): void; closeScreen?(): void } = {};
  get onePanel(): boolean { return !this.solo && !!this.host.newScreen; }

  /** Window the user worked in last: the bar's command line runs there. */
  private focusWin: string | null = null;

  /** Turn independent windows on (each panel opens as its own window where it was on screen; this window becomes the
   *  bar) or off (every window comes back as a panel and this window regains its size). */
  async setWinMode(on: boolean) {
    if (this.solo || on === this.winMode) return;
    if (on) {
      const list = this.panels.map((p) => ({ panel: this.windowState(p), rect: this.screenRectOf(p) }));
      save(WINMODE_KEY, true);
      for (const p of this.panels) p.destroy();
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
    const b = this.boxOf(p);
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

  /** What the navigation row shows for each window (nav messages). */
  private winNav = new Map<string, WinNav | null>();
  /** The window the bar acts on: the one used last. */
  private focusToken(): string | undefined {
    return this.focusWin && this.liveWindows.has(this.focusWin) ? this.focusWin : [...this.liveWindows.keys()].at(-1);
  }

  /** The navigation row's and the keys' actions on the active panel — in the bar, on the window used last. */
  act(what: Extract<WinMsg, { type: "act" }>["act"]) {
    if (this.winMode) {
      const token = this.focusToken();
      if (!token) return toast(t("Nenhuma janela de painel aberta", "No panel window open"));
      post({ type: "act", token, act: what });
      if (what !== "export" && what !== "back" && what !== "fwd") post({ type: "raise", token });
      return;
    }
    const p = this.active;
    if (!p) return toast(t("Nenhum painel aberto", "No panel open"));
    if (what === "back") p.goBack();
    else if (what === "fwd") p.goForward();
    else if (what === "related") p.openRelatedMenu(p.chromeAnchor(p.secSel));
    else if (what === "fn") p.pickFn(p.chromeAnchor(p.titleEl.querySelector<HTMLElement>(".fn") ?? p.optsBtn));
    else if (what === "sec") { const a = p.chromeAnchor(p.secSel); openMenu(a, p.securityItems(a), { plain: true }); }
    else if (what === "export") p.exportCsv();
    else if (what === "print") p.print();
    else if (what === "help") this.help(p);
    else if (what === "popout") void this.popOut(p);
  }

  /** A command typed in the bar: into the window used last (that window reads a bare ticker with its own function);
   *  with none, a new window. */
  private runInWindow(input: string, ctx: Ctx | null) {
    const token = this.focusToken();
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
    // Never the raw measure of a hidden or collapsed desk: an 8×8 px desk turned a 2×2 preset into x:1, y:1, w:-1, h:-1
    // for every panel (tilePx's 8 px margins), which was saved and restored off-screen (desktop.ts deskSize).
    const g = this.gridEl.getBoundingClientRect();
    const { W, H } = deskSize(g.width, g.height, innerWidth, innerHeight);
    return { W, H };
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
    // Boxes that cannot be shown are replaced and saved at once (a reload must not bring them back).
    if (this.repairFloats(layout)) save(this.storeKey, this.panels.map((p) => p.s));
    const legacy = this.panels.filter((p) => !p.s.float).map((p) => p.s.id);
    let t = prune(validTree(tree), this.panels.map((p) => p.s.id));
    if (this.panels.length === 1 && legacy.length === 1) {
      this.tree = null;
      this.stack();
      return;
    }
    if (legacy.length) {
      if (!t) t = preset(layout === "1" ? "auto" : layout, legacy);
      else for (const id of legacy) if (!ids(t).includes(id)) t = insert(t, ids(t).at(-1) ?? id, id, "row");
    }
    this.tree = t;
    const r = t ? rects(t) : null;
    for (const p of this.panels) p.s.float ??= this.restoreSize(r?.get(p.s.id));
    if (!settings.snap) this.unsnapAll();
    this.respace(layout);
    this.stack();
  }

  /** Desk gap 3 → 8 px (UI rewrite, 2026-11-11): free windows that are still exactly where a layout preset put them
   *  with the old 3 px gap (every panel within 1.5 px of its preset place: never moved or resized since) take the same
   *  preset with the new gap, so the grey desk shows between them. A desk with any panel moved, resized, snapped or
   *  overlapping is left exactly as saved. Runs on every load (start-up and workspace switch); after the first pass
   *  the panels no longer match the old gap, so it never repeats. */
  private respace(layout: Settings["layout"]) {
    if (this.solo || this.tree || !this.panels.length) return;
    const { W, H } = this.size();
    const r = rects(preset(layout === "1" ? "auto" : layout, this.panels.map((p) => p.s.id)));
    const tx = 1.5 / W, ty = 1.5 / H;
    const near = (a: number, b: number, tol: number) => Math.abs(a - b) <= tol;
    const asOld = this.panels.every((p) => {
      const tile = r.get(p.s.id), f = p.s.float;
      if (!tile || !f) return false;
      const b = tileBox(tile, W, H, OLD_GAP);
      return near(f.x, b.x, tx) && near(f.y, b.y, ty) && near(f.w, b.w, tx) && near(f.h, b.h, ty);
    });
    if (!asOld) return;
    for (const p of this.panels) p.s.float = tileBox(r.get(p.s.id)!, W, H);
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

  /** Restored free rectangles that cannot be shown (non-finite, too small, off the desk: a layout saved while the
   *  desk had no size) take the layout preset's place for that panel (desktop.ts repairBoxes). Panels without one
   *  (tiled-era saves) are left to settle. Returns how many were repaired. */
  private repairFloats(layout: Settings["layout"]): number {
    const list = this.panels.filter((p) => p.s.float != null);
    if (this.solo || !list.length) return 0;
    const { W, H } = this.size();
    const r = rects(preset(layout === "1" ? "auto" : layout, this.panels.map((p) => p.s.id)));
    const { boxes, bad } = repairBoxes(list.map((p) => p.s.float), list.map((p) => tileBox(r.get(p.s.id)!, W, H)));
    list.forEach((p, i) => { p.s.float = boxes[i]; });
    return bad.length;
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
  private boxOf(q: Panel): Box {
    const r = this.tree && rects(this.tree).get(q.s.id);
    const { W, H } = this.size();
    return r ? tileBox(r, W, H) : q.s.float ?? this.restoreSize();
  }

  /** The other visible windows in px (magnetic edges). */
  private pxOthers(p: Panel, W: number, H: number): Px[] {
    const r = this.tree ? rects(this.tree) : null;
    return this.panels.filter((q) => q !== p && !q.root.hidden).map((q) => {
      const tile = r?.get(q.s.id);
      return tile ? tilePx(tile, W, H) : toPx(q.s.float ?? this.restoreSize(), W, H);
    });
  }

  /** Spot for a new window: where it covers the open windows least; when every spot covers a lot, a cascade step
   *  from the active window. */
  private freePlace(panel: Panel): Box {
    const { W, H } = this.size();
    const mx = GAP / W, my = GAP / H;
    const w = Math.min(1 - 2 * mx, Math.max(0.42, 520 / W)), h = Math.min(1 - 2 * my, Math.max(0.5, 340 / H));
    const others = this.panels.filter((q) => q !== panel).map((q) => this.boxOf(q));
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
    if (this.onePanel) return this.host.newScreen!(from?.ctx ?? null);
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
    if (!s.ctx) setTimeout(() => {
      if (p.root.isConnected) p.pickFn(p.chromeAnchor(p.titleEl.querySelector(".fn") as HTMLElement));
    }, 50);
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
    } else if (free || this.panels.length > 1) s.float ??= this.freePlace(p);
    this.raise(p);
    this.animate();
    this.applyLayout();
    s.ctx ? p.show(s.ctx, false) : p.showEmpty();
    this.activate(p);
    this.persist();
    return p;
  }

  /** A command as a panel to open, with the security in use when the function needs one (null: not a function that opens in a
   *  panel). */
  private newCtx(cmd: string): Ctx | null {
    const sec = this.active?.s.ctx?.security ?? this.navInfo()?.security ?? undefined;
    const p = parse(cmd, sec ? { fn: "", security: sec, tails: [] } : undefined);
    return p.kind === "fn" && !SETTINGS_FNS.has(p.ctx.fn) ? p.ctx : null;
  }

  /** Run a command in a new panel (function gallery: Shift/Ctrl click or "+"); a window opens another window. */
  runInNewPanel(cmd: string) {
    const ctx = this.newCtx(cmd);
    if (!ctx || parseLp(cmd)) return this.run(cmd);
    if (this.onePanel) return this.host.newScreen!(ctx);
    if (this.solo || this.winMode) {
      void this.runInNewWindow(cmd).then((ok) => { if (!ok) toast(t("Não foi possível abrir a janela (pop-ups bloqueados?)", "Could not open the window (pop-ups blocked?)")); });
      return;
    }
    this.run(ctxToCommand(ctx), this.createPanel(this.blank()));
  }

  /** Run a command in a window of its own; false when it could not open. */
  async runInNewWindow(cmd: string): Promise<boolean> {
    const ctx = this.newCtx(cmd);
    if (!ctx || parseLp(cmd)) { this.run(cmd); return true; }
    pushHistory(ctxToCommand(ctx));
    if (this.onePanel && this.host.launchpad) { this.host.launchpad(ctx); return true; }
    if (this.solo) return this.openCopy(ctx);
    const token = `${Date.now().toString(36)}w${Math.random().toString(36).slice(2, 5)}`;
    save(`pbb.solo.${token}`, [{ ...this.blank(), id: 1, ctx }]);
    const ok = await openPanelWindow(token, `${ctxToCommand(ctx)} — PersonalBB`);
    if (!ok) try { localStorage.removeItem(`pbb.solo.${token}`); } catch { /* storage unavailable */ }
    return ok;
  }

  /** Help on a panel's function, beside it: an open HELP panel takes it, else a new one opens — at the right half when the panel is
   *  alone on the desk —; from a window, in another window. The panel keeps its screen. */
  help(p: Panel | null = this.active) {
    const fn = p?.s.ctx?.fn;
    const cmd = fn && fn !== "HELP" ? `HELP ${fn}` : "HELP";
    if (fn === "HELP" || !p || !p.s.ctx) return this.run("HELP", p);
    const open = this.panels.find((x) => x !== p && x.s.ctx?.fn === "HELP" && !x.s.detached);
    if (open && !this.maxed) return this.run(cmd, open);
    if (this.solo || this.winMode || this.onePanel) return this.runInNewPanel(cmd);
    if (this.maxed) this.toggleMax(this.maxed);
    const alone = this.panels.length === 1;
    const tree = this.tree;
    const q = this.createPanel(this.blank(), alone);
    if (alone) {
      // side by side: snapped when windows snap, else two free windows in the same places
      const side: Tile = { t: "split", dir: "row", r: 0.62, a: { t: "leaf", id: p.s.id }, b: { t: "leaf", id: q.s.id } };
      if (settings.snap || tree) this.tree = side;
      else {
        const { W, H } = this.size();
        for (const [id, r] of rects(side)) { const x = this.byId(id); if (x) x.s.float = tileBox(r, W, H); }
      }
      this.animate();
      this.applyLayout();
      this.persist();
    }
    this.run(cmd, q);
  }

  /** Click something and catch the first command it would run in a panel instead of running it (linkmenu.ts); null: none. */
  capture(click: () => void): string | null {
    this.caught = { cmd: null };
    try { click(); } finally { const c = this.caught; this.caught = null; if (c) this.lastCaught = c.cmd; }
    return this.lastCaught;
  }
  private caught: { cmd: string | null } | null = null;
  private lastCaught: string | null = null;

  /** The command of a Launchpad component: `cmd` ("FIRS", "PETR4 GP") or, without one, the active panel's, with the
   *  security in use when it needs one. Null when it is not a function that opens in a panel. */
  componentCtx(cmd: string | null): Ctx | null {
    // in independent windows the active panel is the window used last (its panel is in its own storage key)
    const inWindow = this.winMode ? load<PanelState[] | null>(`pbb.solo.${this.focusToken() ?? ""}`, null)?.[0]?.ctx ?? null : null;
    const cur = this.active?.s.ctx ?? inWindow;
    const p = cmd ? parse(cmd, cur ?? undefined) : null;
    const ctx = p ? (p.kind === "fn" ? p.ctx : null) : cur;
    if (!ctx || ctx.fn === "LP" || SETTINGS_FNS.has(ctx.fn)) return null;
    const security = ctx.security ?? (registry.get(ctx.fn)?.needsSecurity ? this.lastSecurity ?? this.panels.find((q) => q.s.ctx?.security)?.s.ctx?.security : undefined);
    return { ...ctx, tails: [...ctx.tails], ...(security ? { security } : {}) };
  }

  activePanelOptions(): MenuItem[] {
    return this.active?.optionItems() ?? [];
  }

  private securityStoreKey() {
    return this.solo ? `pbb.lastSecurity.solo.${this.solo}` : `pbb.lastSecurity.${load("pbb.view", "Main")}`;
  }

  rememberSecurity(security: string | undefined) {
    if (!security) return;
    // The workspace can be renamed without rebuilding its panels.
    const key = this.securityStoreKey();
    if (this.lastSecurity === security && key === this.securityKey) return;
    this.securityKey = key;
    this.lastSecurity = security;
    save(key, security);
  }

  /** What the window's navigation row shows for the active panel (null: no panel). */
  navInfo(): WinNav | null {
    if (this.winMode) return this.winNav.get(this.focusToken() ?? "") ?? null;
    const p = this.active;
    if (!p) return null;
    const def = p.s.ctx && registry.get(p.s.ctx.fn);
    return { security: p.s.ctx?.security ?? this.lastSecurity, fn: p.s.ctx?.fn ?? null, title: def ? t(...def.title) : "", takesSecurity: !def || !!def.needsSecurity,
             back: p.s.back.length > 0, fwd: p.fwd.length > 0 };
  }

  /** The panel an element sits in (null outside panels: top bar, ribbon). */
  panelOf(node: Element | null): Panel | null {
    const id = Number(node?.closest<HTMLElement>(".panel")?.dataset.id);
    return (id && this.byId(id)) || null;
  }

  // ---------------------------------------------------------------- dragging tabs and securities
  /** The tab being dragged (same window only). */
  dragTab: { panel: Panel; index: number; dropped: boolean } | null = null;
  /** The panel whose list handle is being dragged (its own drop is ignored). */
  dragList: Panel | null = null;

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
    if (last) this.closePanel(d.panel, false);  // the tab lives on in the other panel: nothing to reopen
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
    if (this.onePanel) {
      if (where === "window") return void this.detach(from);
      if (from.tabsNow().length < 2) return;
      const tab = from.removeTab(i);
      return this.host.newScreen!(tab.ctx);
    }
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
    this.activate(p);
    const ctx = p.s.ctx;
    if (ctx?.fn === "W") return this.addToList(p, sec);
    const def = ctx ? registry.get(ctx.fn) : undefined;
    // a screen that filters by a security (FIRS, DS…) keeps its function and takes the security as its filter
    if (ctx && def && usesSecurity(def)) {
      const x = parse(sec);
      const id = x.kind === "fn" && x.ctx.security ? x.ctx.security : sec;
      pushHistory(ctxToCommand({ ...ctx, security: id }));
      p.show({ ...ctx, security: id });
      if (p.s.group) this.broadcast(p, id);
      return this.onChange();
    }
    this.run(sec, p);
  }

  /** A security dropped on W joins the list on screen: W takes it itself ("pbb:w-add"), else it goes to the stored list. */
  private addToList(p: Panel, raw: string) {
    const x = parse(raw);
    const sec = x.kind === "fn" && x.ctx.security ? x.ctx.security : raw;
    const ask = new CustomEvent("pbb:w-add", { detail: { sec }, cancelable: true });
    if (!p.bodyEl.dispatchEvent(ask)) return;
    const at = p.s.ctx?.tails.find((w) => w.startsWith("@"))?.slice(1);
    const named = load<Record<string, string[]>>("pbb.lists", {});
    const name = at ? Object.keys(named).find((k) => k.toUpperCase() === at.toUpperCase()) : undefined;
    const list = name ? named[name] : load<string[] | null>("pbb.watch", null) ?? DEFAULT_WATCH;
    if (list.includes(sec)) return toast(t(`${secLabel(sec)} já está na lista`, `${secLabel(sec)} is already in the list`));
    if (name) save("pbb.lists", { ...named, [name]: [...list, sec] });
    else save("pbb.watch", [...list, sec]);
    window.dispatchEvent(new CustomEvent("pbb:lists"));
    toast(t(`${secLabel(sec)} adicionado a ${name ?? "W"}`, `${secLabel(sec)} added to ${name ?? "W"}`));
    if (p.s.ctx) p.show(p.s.ctx, false);
  }

  /** Close a panel (a snapped one's neighbours take its zone); panels renumber 1…n and the front-most window becomes
   *  active. Closing the last panel leaves the empty workspace. */
  closePanel(p: Panel, remember = true) {
    if (this.onePanel && this.panels.length === 1) return this.host.closeScreen!();
    if (remember) this.rememberClosed(p);
    if (p.s.detached) {
      post({ type: "close", token: p.s.detached });
      try { localStorage.removeItem(`pbb.solo.${p.s.detached}`); } catch { /* storage unavailable */ }
    }
    const snapped = this.isSnapped(p);
    p.destroy();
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
    if (this.onePanel) return; // the screen fills its tab
    if (this.solo || (settings.layout === "1" && !this.maxed)) return;
    const g = this.gridEl.getBoundingClientRect();
    const W = g.width, H = g.height;
    const x0 = e.clientX, y0 = e.clientY, pointerId = e.pointerId;
    const handle = e.currentTarget as HTMLElement;
    const before: Box = { ...p.s.float ?? this.restoreSize() };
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
      size = { w: before.w * W, h: before.h * H };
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
      if (settings.gridSnap && !target) b = gridMove(b, settings.gridSize ?? 5, W, H); // snap to grid wins over magnets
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
    if (this.onePanel) return;
    if (e.button !== 0 || this.solo || this.single() || this.isSnapped(p)) return;
    e.preventDefault();
    e.stopPropagation();
    this.activate(p);
    const g = this.gridEl.getBoundingClientRect();
    const W = g.width, H = g.height;
    const s = toPx(p.s.float ?? this.restoreSize(), W, H);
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
      if (settings.gridSnap) b = gridResize(b, dir, settings.gridSize ?? 5, W, H, minW, minH);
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

  /** In a panel window: hand the panel to the main window's desktop and close this window once it has it. */
  async adoptIntoMain() {
    if (this.solo) await this.toTerminal();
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
    this.placeBox(p.root, p.s.float ?? this.restoreSize());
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
    if (this.onePanel) return this.active ?? this.panels[0] ?? null;
    if (this.solo) return this.panels[0] ?? null;
    return this.maxed ?? this.terminalPanel() ?? (settings.layout === "1" ? this.active ?? this.panels[0] ?? null : null);
  }

  private terminalPanel(): Panel | null {
    const p = this.panels[0];
    const fullTile = this.tree?.t === "leaf" && this.tree.id === p?.s.id;
    return !this.solo && this.panels.length === 1 && p && (fullTile || (!this.tree && !p.s.float)) ? p : null;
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
    this.securityKey = this.securityStoreKey();
    this.lastSecurity = load<string | null>(this.securityKey, null);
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
    for (const p of this.panels) p.destroy();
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
    this.hist.reset(this.layoutSnap());  // another workspace: undo does not reach back into the previous one
    if (view.windows) this.replaceWindows(view.windows);
  }

  // ---------------------------------------------------------------- undo for the desk (panelfx.ts, panelfx-core.ts)
  /** The last panels closed in this window (Ctrl+Shift+T reopens them, most recent first). */
  private closed = new ClosedStack<{ state: PanelState; snapped: boolean }>(20);
  /** Layout history of the open workspace: panel set, window places and snapped tree (Ctrl+Z / Ctrl+Shift+Z). */
  private hist = new LayoutHistory<LayoutSnap<PanelState>>(LAYOUT_HISTORY_LIMIT, layoutSig);
  /** A panel object keeps its uid while it lives; panel numbers shift when one closes. */
  private fxUid = new WeakMap<Panel, number>();
  private fxNext = 1;
  private fxBusy = false;

  get closedCount(): number { return this.closed.size; }
  get canUndoLayout(): boolean { return !this.solo && this.hist.canUndo; }
  get canRedoLayout(): boolean { return !this.solo && this.hist.canRedo; }

  private uidOf(p: Panel): number {
    let u = this.fxUid.get(p);
    if (u === undefined) {
      u = this.fxNext++;
      this.fxUid.set(p, u);
    }
    return u;
  }

  /** A panel's state as a copy that can outlive it (no popped-out token, no stacking order). */
  private cloneState(p: Panel): PanelState {
    return structuredClone({ ...p.s, back: [...p.s.back], detached: undefined, z: undefined,
                             tabs: p.s.tabs ? p.tabsNow().map((x) => ({ ...x, back: [...x.back] })) : undefined });
  }

  private rememberClosed(p: Panel) {
    if (this.solo || !p.s.ctx) return;
    this.closed.push({ state: this.cloneState(p), snapped: this.isSnapped(p) });
  }

  /** Reopen the last closed panel (its command, back-stack, group, pin, tabs and window place); false when none. */
  reopenClosed(): boolean {
    if (this.solo) return false;
    const c = this.closed.pop();
    if (!c) return false;
    if (this.winMode) {
      void this.addPanel("window", { ...c.state, id: 1, float: undefined });
      return true;
    }
    this.createPanel({ ...c.state, id: this.nextId() }, !c.snapped);
    return true;
  }

  layoutSnap(): LayoutSnap<PanelState> {
    return { layout: settings.layout, tree: this.tree ? structuredClone(this.tree) : null, maxed: this.maxed ? this.uidOf(this.maxed) : null,
             panels: this.panels.map((p) => ({ uid: this.uidOf(p), id: p.s.id, z: p.s.z, float: p.s.float ? { ...p.s.float } : undefined, state: this.cloneState(p) })) };
  }

  undoLayout(): boolean { return this.stepLayout(-1); }
  redoLayout(): boolean { return this.stepLayout(1); }

  private stepLayout(dir: -1 | 1): boolean {
    if (this.solo || this.winMode) return false;
    this.hist.commit(this.layoutSnap());  // anything not recorded yet
    const target = dir < 0 ? this.hist.undo() : this.hist.redo();
    if (!target) return false;
    this.restoreLayout(target);
    this.hist.rebase(this.layoutSnap());
    return true;
  }

  /** Put the desk back as `snap` has it: panels that still exist keep their content and take their old place, panels
   *  closed since are recreated from their saved state, panels opened since are closed. */
  private restoreLayout(snap: LayoutSnap<PanelState>) {
    this.fxBusy = true;
    try {
      this.maxed = null;
      const want = new Set(snap.panels.map((sp) => sp.uid));
      const keep = new Map<number, Panel>();
      let orphan = 1000;
      for (const p of [...this.panels]) {
        const uid = this.uidOf(p);
        if (want.has(uid)) keep.set(uid, p);
        else if (p.s.detached) p.s.id = ++orphan;  // popped out since: its window lives on
        else {
          p.destroy();
          this.panels.splice(this.panels.indexOf(p), 1);
        }
      }
      const fresh: Panel[] = [];
      for (const sp of snap.panels) {
        const p = keep.get(sp.uid);
        if (p) {
          p.s.id = sp.id;
          if (sp.float) p.s.float = { ...sp.float };
          p.s.z = sp.z;
        } else if (!sp.state.detached) {
          const np = new Panel({ ...structuredClone(sp.state), id: sp.id, detached: undefined, z: sp.z, float: sp.float ? { ...sp.float } : undefined }, this);
          this.fxUid.set(np, sp.uid);
          this.panels.push(np);
          this.gridEl.append(np.root);
          fresh.push(np);
        }
      }
      settings.layout = snap.layout as Settings["layout"];
      saveSettings();
      this.settle(snap.tree ? structuredClone(snap.tree as Tile) : null, settings.layout);
      this.renumber();
      this.maxed = snap.maxed === null ? null : this.panels.find((p) => this.uidOf(p) === snap.maxed) ?? null;
      if (this.active && !this.panels.includes(this.active)) this.active = null;
      const front = this.active ?? this.front();
      if (front) this.activate(front);
      this.animate();
      this.applyLayout();
      for (const p of fresh) p.s.ctx ? p.show(p.s.ctx, false) : p.showEmpty();
      this.persist();
    } finally {
      this.fxBusy = false;
    }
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
    if (!this.solo && !this.fxBusy && !this.winMode) this.hist.commit(this.layoutSnap());
    this.onChange();
  }

  activate(p: Panel) {
    this.raise(p);
    this.rememberSecurity(p.s.ctx?.security);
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
    const terminal = this.terminalPanel();
    this.gridEl.classList.toggle("terminal-single", !!terminal);
    this.panels.forEach((p) => {
      // Clássico: the lone panel keeps its own title line, right under the tab strip (shell/bbterm.ts).
      const hidden = p === terminal && !terminalFrames();
      if (hidden || (single && p !== single)) p.cmdIn.blur();
      if (p.titleEl.hidden !== hidden) {
        p.titleEl.hidden = hidden;
        p.cmdEl.hidden = hidden;
        const ctx = p.s.ctx;
        const def = ctx && registry.get(ctx.fn);
        if (def?.needsSecurity && !def.bare) void p.paintQuote(ctx?.security);
      }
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
    const cur = this.gridEl.querySelector(":scope > .ws-empty:not(.ws-lost)");
    if (rebuild || this.panels.length || this.solo) cur?.remove();
    if (!this.panels.length && !this.solo && this.emptyView &&
        !this.gridEl.querySelector(":scope > .ws-empty:not(.ws-lost)")) this.gridEl.append(this.emptyView());
    if (rebuild) {
      this.lostEl?.remove();
      this.lostEl = null;
    }
    this.checkDesk();
  }

  /** Empty-desk guard (the saved-layout bug of 2026-11-17): panels are open but none shows on the desk (all off-screen
   *  or collapsed), so the desk would look empty while the status bar counts panels. An overlay then offers Reset
   *  layout. Checked after the layout settles (the windows glide for ~260 ms) and on every resize; never while the
   *  desk itself has no usable size (hidden, independent windows), where nothing could show anyway. */
  private lostEl: HTMLElement | null = null;
  private lostTimer = 0;
  private checkDesk() {
    if (this.solo) return;
    clearTimeout(this.lostTimer);
    this.lostTimer = window.setTimeout(() => {
      const g = this.gridEl.getBoundingClientRect();
      const ready = !this.winMode && this.panels.length > 0 && deskSize(g.width, g.height).ok;
      const shown = this.panels.filter((p) => !p.root.hidden).map((p) => {
        const r = p.root.getBoundingClientRect();
        return { l: r.left - g.left, t: r.top - g.top, w: r.width, h: r.height };
      });
      if (!ready || anyVisible(shown, g.width, g.height)) {
        this.lostEl?.remove();
        this.lostEl = null;
        return;
      }
      if (this.lostEl?.isConnected) return;
      const n = this.panels.length;
      this.lostEl = el("div", { class: "ws-empty ws-lost", role: "alert" },
        el("div", { class: "ws-empty-in" },
          el("h2", {}, t("Nenhum painel visível", "No panel visible")),
          el("p", {}, t(`${n} ${n === 1 ? "painel aberto está" : "painéis abertos estão"} fora da área visível (layout salvo inválido).`,
                        `${n} open ${n === 1 ? "panel is" : "panels are"} outside the visible area (invalid saved layout).`)),
          el("div", { class: "ws-ex" },
            el("button", { type: "button", class: "btn primary ws-btn", onclick: () => this.resetLayout() }, t("Redefinir layout", "Reset layout")))));
      this.gridEl.append(this.lostEl);
    }, 320);
  }

  /** Reset layout (LAYOUT RESET, the menus, the empty-desk button): nothing maximised, every panel back on the desk in
   *  the layout preset (Auto when the preset does not fit the panel count), its free size included. */
  resetLayout() {
    if (this.solo || this.winMode || !this.panels.length) return;
    const need: Record<string, number> = { "2x2": 4, "1p2": 3, "3x1": 3 };
    let l = settings.layout === "1" ? "auto" : settings.layout;
    if (need[l] && need[l] !== this.panels.length) l = "auto";
    const { W, H } = this.size();
    const r = rects(preset(l, this.panels.map((p) => p.s.id)));
    for (const p of this.panels) p.s.float = tileBox(r.get(p.s.id)!, W, H);
    this.lostEl?.remove();
    this.lostEl = null;
    this.setLayout(l);
    toast(t("Layout redefinido", "Layout reset"));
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
    if (this.caught) { // a link being read, not followed (capture)
      this.caught.cmd ??= input;
      return;
    }
    // LP / BLP: the Launcher, a window of its own, and the components it opens (lpwindows.ts); any window can ask for them.
    const lp = parseLp(input);
    if (lp) {
      closeMenu();
      pushHistory(input.trim().toUpperCase());
      return void window.dispatchEvent(new CustomEvent("pbb:launchpad", { detail: lp }));
    }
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
    const ctx = target?.s.ctx;
    const remembered = target === this.active ? this.lastSecurity : null;
    const p = parse(input, remembered && !ctx?.security ? { fn: ctx?.fn ?? "", tails: ctx?.tails ?? [], security: remembered } : ctx ?? undefined);
    switch (p.kind) {
      case "error":
        if (p.message) showCommandError(p.message, p.suggest);
        return;
      case "setting":
        return this.setting(p.key, p.value);
      case "shell":
        return this.shell(p.name, p.args, target);
      case "fn": {
        // Settings and technical functions open in the settings pop-up (settingsdialog.ts), not in a panel.
        if (SETTINGS_FNS.has(p.ctx.fn)) {
          pushHistory(ctxToCommand(p.ctx));
          return openSettings(p.ctx, (cmd) => void this.fromSettings(cmd));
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

  /** A command the settings send back: a setting applies here (every window follows the stored one); a function opens in the main
   *  window — in this one when that is closed. */
  private async fromSettings(cmd: string) {
    if (!this.solo || cmd.trim().startsWith(":")) return this.run(cmd);
    if (!(await ask({ type: "main-run", cmd }, (m) => m.type === "main-alive"))) this.run(cmd);
  }

  /** "<number> <GO>": an item of the open menu, the Related Functions Menu, then the active screen. 90/91/92 open the
   *  Actions / Output / Settings section of the panel's ⋮ menu only when the screen has no use of its own for them (FXIP
   *  numbers its tabs 90-92); other numbers pick a numbered row or news line (400+) of the active panel. */
  pickNumber(n: number, target: Panel | null) {
    if (menuOpen() && pickMenu(n)) return;
    if (target?.related?.pick(n)) return;  // the Related Functions Menu takes "<n> <GO>" while open
    closeMenu();
    if (!target) return toast(t("Nenhum painel aberto", "No panel open"));
    /** True when a screen handled the number (numberKeys listeners answer for the active panel only). */
    const offered = () => !window.dispatchEvent(new CustomEvent("pbb:number", { detail: n, cancelable: true }));
    if (n >= 90 && n <= 92) {
      if (offered()) return;
      const items = n === 90 ? target.actionItems() : n === 91 ? target.outputItems() : target.settingsItems();
      const head = n === 90 ? t("AÇÕES", "ACTIONS") : n === 91 ? t("SAÍDA", "OUTPUT") : t("CONFIGURAÇÕES", "SETTINGS");
      return openMenu(target.chromeAnchor(), items.map((it, i) => (i ? it : { ...it, head })));
    }
    for (const tbl of target.bodyEl.querySelectorAll<HTMLTableElement>("table[data-numbered]")) {
      if ((tbl as any).pick?.(n)) return;
    }
    if (!offered()) toast(`${n}) —`);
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
      if (def && takesSecurity(def) && q.s.ctx.security !== security) q.show({ ...q.s.ctx, security });
    }
  }

  shell(name: string, args: string[], target: Panel | null) {
    if (name === "NEW") return this.addPanel(/^(WIN|WINDOW|JANELA)$/.test(args[0] ?? "") ? "window" : "grid");
    // Workspace templates (TEMPLATE | TPL | MODELO [name [ticker]]): main.ts builds a new workspace (shell/tplmenu.ts)
    if (name === "TEMPLATE" || name === "TPL" || name === "MODELO") return void window.dispatchEvent(new CustomEvent("pbb:template", { detail: args }));
    if (name === "LAYOUT") {
      if (args[0] === "CASCADE" || args[0] === "CASCATA") return this.cascade();
      if (args[0] === "RESET" || args[0] === "REDEFINIR") return this.resetLayout();
      const map: Record<string, typeof settings.layout> = { "2X2": "2x2", "1+2": "1p2", "1P2": "1p2", "3": "3x1", "3X1": "3x1", "1": "1", AUTO: "auto" };
      const l = map[args[0] ?? ""];
      return l ? this.setLayout(l) : toast("LAYOUT 2x2 | 1+2 | 3x1 | 1 | AUTO | CASCADE | RESET");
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
      // The old tab strip's grey/black background: still accepted and kept, with nothing to show (the look has one tab strip only).
      settings.tabStrip = TAB_STRIP[v];
      return saveSettings();
    }
    if (key === "ribbon" && (v === "on" || v === "off")) {
      setRibbon(v === "on");
      return toast(`:ribbon ${v}`);
    }
    if (key === "lang" && (v === "pt" || v === "en")) settings.lang = v;
    else if (key === "tz") settings.tz = value === "market" || !value ? "America/Sao_Paulo" : value;
    else if (key === "alias") settings.aliases = v === "on";
    else if (key === "keys" && (v === "app" || v === "bloomberg" || v === "terminal")) settings.yellowKeys = v === "app" ? "app" : "bloomberg";
    else if (key === "favbar" && (v === "on" || v === "off")) {
      settings.favBar = v === "on" ? undefined : false;
      saveSettings();
      window.dispatchEvent(new CustomEvent("pbb:favs")); // the bar of this window (favorites.ts FAVS_EVENT)
      return toast(`:favbar ${v}`);
    }
    else if (key === "palette" && PALETTE_WORDS[v]) {
      save(PALETTE_KEY, PALETTE_WORDS[v]);
      applyPalette(PALETTE_WORDS[v]);
    }
    else if (key === "theme" && THEME_WORDS[v]) {
      // Two themes: Moderno (default) and Clássico (THEME_WORDS).
      setTheme(THEME_WORDS[v]);
    } else return toast(t(":lang pt|en · :tz <IANA> · :alias on|off · :snap on|off · :windows on|off · :ribbon on|off · :theme modern|classic (moderno | clássico) · :palette default|cb · :keys app|bloomberg · :favbar on|off",
                          ":lang pt|en · :tz <IANA> · :alias on|off · :snap on|off · :windows on|off · :ribbon on|off · :theme modern|classic · :palette default|cb · :keys app|bloomberg · :favbar on|off"));
    saveSettings();
    toast(`:${key} ${key === "theme" ? settings.theme : key === "palette" ? palette() : value}`);
    if (key !== "theme") this.redraw(); // a theme change draws again by itself (main.ts, THEME_SET)
  }

  /** Draw every panel again (a setting changed here or in another window). */
  redraw() {
    for (const p of this.panels) (p.s.detached ? p.showDetached() : p.s.ctx ? p.show(p.s.ctx, false) : p.showEmpty());
    this.paintEmpty(true);
    this.onChange();
  }
}
