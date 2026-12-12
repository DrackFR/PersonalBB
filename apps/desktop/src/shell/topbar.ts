// The top bar (Moderno look, 2026-12-12). In the main window everything sits in ONE bar, the workspace strip
// (shell/wstabs.ts): the PersonalBB lockup, the workspace tabs and "+", the wide search "Buscar ou perguntar à IA (Ctrl+K)"
// with the ✦ IA button (`cmd`, moved there by main.ts) and, at the right end, HIST, Menu de Funções, language, theme and
// the avatar, whose menu is the old "≡ Options" (`right`). The navigation row and the Launchpad strip below are hidden
// there (every panel header carries the same controls); a popped-out window, which has no workspace strip, keeps the
// navigation row, the search under it and "≡ Opções".
// What the rows were on the terminal chrome (2026-11-24), still true for the popped-out window:
//  * the navigation row (.tb-nav, solid charcoal): ‹ › of the active panel, its security ▾ (recent securities, related
//    functions — the last one used when the function takes none), its function ▾ (picker) and "Related Functions Menu";
//    "✉ Message", pop out ▾ and the yellow "? ▾" help at the right. The panel parts hide while no panel is open.
//  * the command line (.tb-cmd inside .tb-cmd-row): a black box with a steel-blue edge over the left ~58 % of the row, the
//    solid blue ▶ prompt and #cmd, which search.ts drives, with a blue block cursor drawn where the text ends. Empty when
//    idle; the hint shows only while the search dropdown is open.
//  * "BLP <GO> to Open in Launchpad" (.tb-blp-row): opens the active function as a window of its own; at its right, the
//    Launcher. Not in popped-out windows.
//  * the window controls (`right`): the person (profile: account, sign-in, sync; a dot when the account needs attention), collapse to
//    the Launcher and "≡ Options", which main.ts moves to the right end of the workspace tab strip (shell/wstabs.ts). ≡ Options holds everything the old icon strip did: panel and app actions
//    (host.optionsItems), workspaces, windows, Launchpad, function menu, favourites, history, notices, market hours,
//    settings, theme, language, shortcuts and the account. A popped-out (?solo=) window has no tab strip: there it stays
//    at the right of the navigation row, after a "popped-out panel" label.
// Empty parts of the rows stay a window drag region in Tauri (drag.js skips buttons and inputs); the command line opts
// out (data-tauri-drag-region="false") so clicking its prompt or padding focuses the input instead of moving the window.
// The person carries a dot when the account needs attention (license ending, pending password change, offline), ≡ Options one
// when notices are unseen; both repaint whenever account.ts re-reads the session.
import "./shell.css";
import "../design/classic/shell.css";
import "../design/classic/extra.css";
import { accountAlert, SESSION_EVENT } from "../account";
import { isTauri } from "../api";
import { THEME_SET, setTheme, type Theme } from "../design/theme";
import { secLabel } from "../command";
import { t } from "../format";
import { history, settings } from "../state";
import { openMenu, type MenuItem } from "../menus";
import { titlebarMenuItems } from "../titlebar";
import { el } from "../ui";
import { addFavorite, favorites, manageFavorites } from "./favorites";
import { markets, marketTitle } from "./markets";
import { openShortcuts } from "./shortcuts";

/** 16 px line icons (stroke = currentColor) shared by the shell and the panel headers (panels.ts, functions/ai.ts).
 *  Names are part of that contract: add new ones, never rename. */
const ICONS: Record<string, string> = {
  search: '<circle cx="7" cy="7" r="4.5"/><path d="M10.5 10.5L14 14"/>',
  chevron: '<path d="M4.5 6.5L8 10l3.5-3.5"/>',
  plus: '<path d="M8 3v10M3 8h10"/>',
  clock: '<circle cx="8" cy="8" r="5.5"/><path d="M8 5v3.2l2.2 1.4"/>',
  grid: '<rect x="2.5" y="2.5" width="4.5" height="4.5" rx="1"/><rect x="9" y="2.5" width="4.5" height="4.5" rx="1"/>' +
        '<rect x="2.5" y="9" width="4.5" height="4.5" rx="1"/><rect x="9" y="9" width="4.5" height="4.5" rx="1"/>',
  globe: '<circle cx="8" cy="8" r="5.5"/><path d="M2.5 8h11M8 2.5c1.7 1.6 2.5 3.4 2.5 5.5S9.7 11.9 8 13.5M8 2.5C6.3 4.1 5.5 5.9 5.5 8s.8 3.9 2.5 5.5"/>',
  moon: '<path d="M13 9.6A5.5 5.5 0 0 1 6.4 3 5.5 5.5 0 1 0 13 9.6z"/>',
  user: '<circle cx="8" cy="5.5" r="2.5"/><path d="M3 13.5c.8-2.4 2.7-3.5 5-3.5s4.2 1.1 5 3.5"/>',
  link: '<path d="M6.8 9.2l2.4-2.4M7.2 4.6l.9-.9a2.5 2.5 0 0 1 3.5 3.5l-.9.9M8.8 11.4l-.9.9a2.5 2.5 0 0 1-3.5-3.5l.9-.9"/>',
  gear: '<circle cx="8" cy="8" r="2"/><path d="M8 1.8v1.6M8 12.6v1.6M1.8 8h1.6M12.6 8h1.6M3.6 3.6l1.1 1.1M11.3 11.3l1.1 1.1M3.6 12.4l1.1-1.1M11.3 4.7l1.1-1.1"/><circle cx="8" cy="8" r="4.4"/>',
  help: '<circle cx="8" cy="8" r="5.5"/><path d="M6.5 6.4a1.6 1.6 0 0 1 3.1.6c0 1.1-1.6 1.3-1.6 2.4"/><path d="M8 11.3v.2"/>',
  popout: '<path d="M9.5 2.5h4v4M13.5 2.5L8 8M11.5 9.5v4h-9v-9h4"/>',
  max: '<rect x="3" y="3" width="10" height="10" rx="1.2"/>',
  restore: '<rect x="2.5" y="5.5" width="8" height="8" rx="1.2"/><path d="M5.5 3h7.5v7.5"/>',
  close: '<path d="M4 4l8 8M12 4l-8 8"/>',
  pin: '<path d="M9.6 2.4l4 4-1.9.9-2.5 2.5.4 2.6-1 1-6-6 1-1 2.6.4 2.5-2.5z"/><path d="M5 11l-2.6 2.6"/>',
  // added with the UI rewrite (2026-11-11)
  sparkle: '<path d="M8 1.8l1.5 4.7 4.7 1.5-4.7 1.5L8 14.2l-1.5-4.7L1.8 8l4.7-1.5z"/>',
  sun: '<circle cx="8" cy="8" r="2.8"/><path d="M8 1.8v1.4M8 12.8v1.4M1.8 8h1.4M12.8 8h1.4M3.6 3.6l1 1M11.4 11.4l1 1M3.6 12.4l1-1M11.4 4.6l1-1"/>',
  bell: '<path d="M4.2 11V7.4a3.8 3.8 0 0 1 7.6 0V11l1.2 1.3H3z"/><path d="M6.6 13.6a1.5 1.5 0 0 0 2.8 0"/>',
  layout: '<rect x="2.5" y="2.5" width="11" height="11" rx="1.2"/><path d="M8 2.5v11M8 8h5.5"/>',
  menu: '<path d="M3 4.5h10M3 8h10M3 11.5h10"/>',
  star: '<path d="M8 2.6L9.44 6.42L13.52 6.61L10.33 9.16L11.41 13.09L8 10.85L4.59 13.09L5.67 9.16L2.48 6.61L6.56 6.42Z"/>',
  min: '<path d="M3.5 8h9"/>',
  more: '<circle cx="3.5" cy="8" r=".6"/><circle cx="8" cy="8" r=".6"/><circle cx="12.5" cy="8" r=".6"/>',
  // added with the top bar of reference 23 (2026-11-11)
  history: '<path d="M2.8 8a5.2 5.2 0 1 0 1.5-3.7"/><path d="M2.6 2.8v2.4H5"/><path d="M8 5.2v3l2 1.3"/>',
  windows: '<rect x="2" y="3.5" width="8.5" height="7" rx="1"/><path d="M5.5 3.5V2.5h8.5v7h-3.5"/>',
  cog: '<path d="M6.9 1.8h2.2l.4 1.7 1.2.5 1.5-.9 1.6 1.6-.9 1.5.5 1.2 1.7.4v2.2l-1.7.4-.5 1.2.9 1.5-1.6 1.6-1.5-.9-1.2.5-.4 1.7H6.9' +
       'l-.4-1.7-1.2-.5-1.5.9-1.6-1.6.9-1.5-.5-1.2-1.7-.4V6.9l1.7-.4.5-1.2-.9-1.5 1.6-1.6 1.5.9 1.2-.5z"/><circle cx="8" cy="8" r="2"/>',
  // added with the terminal chrome and the Launchpad bar (2026-11-24)
  mail: '<rect x="1.8" y="3.4" width="12.4" height="9.2"/><path d="M2.2 4l5.8 4.8L13.8 4"/>',
  launchpad: '<rect x="1.8" y="2.6" width="12.4" height="3.2"/><rect x="1.8" y="8.2" width="5.4" height="5.2"/><rect x="8.8" y="8.2" width="5.4" height="5.2"/>',
  save: '<path d="M2.5 2.5h9l2 2v9h-11z"/><path d="M5 2.5v3.6h5.2V2.5M4.8 13.5V9h6.4v4.5"/>',
  folder: '<path d="M1.8 12.8V3.4h4.4l1.4 1.8h6.6v7.6z"/>',
  undo: '<path d="M5.6 2.8L2.8 5.6l2.8 2.8"/><path d="M3 5.6h6.2a3.6 3.6 0 0 1 0 7.2H6.4"/>',
  redo: '<path d="M10.4 2.8l2.8 2.8-2.8 2.8"/><path d="M13 5.6H6.8a3.6 3.6 0 0 0 0 7.2h2.8"/>',
  back: '<path d="M10 3L5 8l5 5"/>',
  fwd: '<path d="M6 3l5 5-5 5"/>',
  // added with the terminal's window controls (rows 1 to 3)
  collapse: '<path d="M2 2l4 4M6.2 3v3.2H3M14 2l-4 4M9.8 3v3.2H13M2 14l4-4M3 9.8h3.2V13M14 14l-4-4M13 9.8H9.8V13"/>',
  expand: '<path d="M6.2 6.2L2 2M2 5.2V2h3.2M9.8 6.2L14 2M10.8 2H14v3.2M6.2 9.8L2 14M2 10.8V14h3.2M9.8 9.8L14 14M14 10.8V14h-3.2"/>',
  dblchev: '<path d="M4 3.5l4 4 4-4M4 8.5l4 4 4-4"/>',
  mailfill: '<path fill="currentColor" stroke="none" d="M1.2 3.2h13.6L8 9z"/><path fill="currentColor" stroke="none" d="M1.2 4.9v8h13.6v-8L8 10.6z"/>',
  export: '<path d="M12.5 6.5v-4h-10v10.5h5"/><path class="ic-go" d="M8 10.8h6M11.6 8l2.8 2.8-2.8 2.8"/>',
  lpout: '<path d="M9.5 5V1.8H1.8v7.7H5"/><path d="M5.2 5.2l5.6 5.6M11 7v4H7"/><path stroke-dasharray="2 1.8" d="M14.2 6.5v7.7H6.5"/>',
};

/** An inline SVG icon (16 px by default) inside a span, for buttons. */
export function svgIcon(name: keyof typeof ICONS | string, size = 16): HTMLElement {
  const s = el("span", { class: "ico", "aria-hidden": "true" });
  s.innerHTML = `<svg width="${size}" height="${size}" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" ` +
    `stroke-linecap="round" stroke-linejoin="round" focusable="false">${ICONS[name] ?? ""}</svg>`;
  return s;
}

export interface WorkspaceInfo { name: string; label: string; builtin: boolean; edited: boolean; recipe?: boolean;
  /** Mnemonic its tab shows before the name: the active panel's function (the open workspace) or the first panel's. */
  fn?: string | null }

/** What the navigation row shows for the active panel (panels.ts navInfo). */
export interface PanelNav { security: string | null; fn: string | null; title: string; takesSecurity: boolean; back: boolean; fwd: boolean }
export type NavAct = "back" | "fwd" | "sec" | "fn" | "related" | "popout" | "help" | "message";

/** What the shell rows need from main.ts (workspaces live there; the panel manager runs commands). */
export interface TopbarHost {
  solo: boolean;
  workspaces(): WorkspaceInfo[];
  current(): string;
  openWorkspace(name: string): void;
  newWorkspace(): void;
  saveWorkspaceAs(): void;
  /** Rename the current workspace (to: the new name, else asked in a prompt). */
  renameWorkspace(to?: string): void;
  /** Copy the current workspace (its live panels) under a new name and open the copy. */
  duplicateWorkspace(): void;
  deleteWorkspace(): void;
  restoreWorkspace(): void;
  setLayout(l: typeof settings.layout): void;
  /** Window snapping on/off (settings.snap). */
  setSnap(on: boolean): void;
  cascade(): void;
  newPanel(where: "grid" | "window"): void;
  run(cmd: string): void;
  openGallery(): void;
  /** User menu items (FONTS, SOURCES, STATUS, HELP, USERS, then account.ts accountMenuItems()). */
  userItems(): MenuItem[];
  /** Signed-in user's display name, or null (no account on this copy). */
  userName(): string | null;
  /** The active panel's command line (null: no panel or an empty one), for ★ FAV › Adicionar. */
  activeCommand(): string | null;
  /** Independent windows (each panel a window, this one the bar), as on the Bloomberg terminal. */
  winMode(): boolean;
  setWinMode(on: boolean): void;
  /** Unseen ALRT filings and triggered SALT alerts (the bell; the status bar shows the same badges). */
  notices(): { alrt: number; salt: number };
  /** The settings (gear): the settings window on its General section. */
  openSettings(): void;
  /** The navigation row: the active panel (null: none) and what its controls do (menus hang from `anchor`). */
  nav?(): PanelNav | null;
  navAct?(act: NavAct, anchor: HTMLElement): void;
  /** ≡ Options: the active panel's and the app's actions (the title bar's own menu when absent). */
  optionsItems?(): MenuItem[];
  /** LP (the Launcher, a window of its own) and BLP (the active function as one). */
  launchpad?(cmd: "LP" | "BLP"): void;
  /** Open the Launcher and take this window off the screen (a browser tab stays). */
  collapse?(): void;
  /** ✦ IA: open the assistant (ASK) with the text typed in the search, or empty. */
  ai?(text: string): void;
  /** Whether an AI key is connected (null: not known yet); the ✦ IA button shows it. */
  aiReady?(): boolean | null;
}

export interface Topbar {
  /** The navigation row, the command line and the Launchpad strip. */
  root: HTMLElement;
  input: HTMLInputElement;
  /** The search box (search icon, #cmd, ✦ IA): in the command row until main.ts moves it into the workspace strip. */
  cmd: HTMLElement;
  /** The window controls (launcher toggle, ≡ Options): in the navigation row until main.ts moves them into the workspace
   *  tab strip. */
  right: HTMLElement;
  /** Repaint names, pills and texts (workspace switch, language change, sign-in, new notices). */
  paint(): void;
}

/** The two themes: [value, pt, en]. */
export const THEMES: [Theme, string, string][] = [["dark", "Moderno", "Modern"], ["classic", "Clássico", "Classic"]];

/** Options of the host listed in ≡ Options itself; more than this many open as a group. */
const INLINE = 16;

/** The workspace list and actions (today's workspace menu): the tab strip's context menu and its ▾ button. */
export function workspaceItems(host: TopbarHost): MenuItem[] {
  const list = host.workspaces();
  const cur = list.find((w) => w.name === host.current());
  const own = list.filter((w) => !w.recipe), recipes = list.filter((w) => w.recipe);
  const item = (w: WorkspaceInfo, head?: string): MenuItem => ({ label: w.label + (w.builtin && w.edited ? " *" : ""), checked: w.name === host.current(),
                                                                head, run: () => host.openWorkspace(w.name) });
  return [
    ...own.map((w, i) => item(w, i === 0 ? t("WORKSPACES", "WORKSPACES") : undefined)),
    ...recipes.map((w, i) => ({ ...item(w, i === 0 ? t("RECEITAS", "RECIPES") : undefined), sep: i === 0 })),
    { label: t("Novo workspace vazio", "New empty workspace"), run: () => host.newWorkspace(), sep: true, head: t("ESTE WORKSPACE", "THIS WORKSPACE") },
    { label: t("Salvar como…", "Save as…"), run: () => host.saveWorkspaceAs() },
    { label: t("Duplicar", "Duplicate"), run: () => host.duplicateWorkspace() },
    ...(cur && !cur.builtin ? [
      { label: t("Renomear…", "Rename…"), run: () => host.renameWorkspace() },
      { label: t("Excluir", "Delete"), run: () => host.deleteWorkspace() },
    ] : []),
    ...(cur?.builtin ? [{ label: t("Restaurar padrão", "Restore default"), disabled: !cur.edited, run: () => host.restoreWorkspace() }] : []),
    ...windowItems(host),
  ];
}

/** Windows and panels: independent windows, snapping, arrangements, new panel (the layout button and the menus above). */
export function windowItems(host: TopbarHost): MenuItem[] {
  const layouts: [string, string, typeof settings.layout][] = [
    ["Organizar 2×2", "Arrange 2×2", "2x2"], ["Organizar 1+2", "Arrange 1+2", "1p2"], ["Organizar 3 lado a lado", "Arrange 3 side by side", "3x1"],
    ["Organizar automático", "Arrange automatically", "auto"]];
  return [
    { label: t("Janelas independentes (estilo Bloomberg)", "Independent windows (Bloomberg style)"), checked: host.winMode(), sep: true, head: t("JANELAS", "WINDOWS"),
      run: () => host.setWinMode(!host.winMode()) },
    // Arranging panels inside this window: not in independent windows (there are no panels here then).
    ...(host.winMode() ? [] : [
      { label: t("Encaixar janelas (como no Windows)", "Snap windows (like Windows)"), checked: settings.snap, run: () => host.setSnap(!settings.snap) },
      ...layouts.map(([pt, en, l]) => ({ label: t(pt, en), checked: false, run: () => host.setLayout(l) })),
      { label: t("Cascata", "Cascade"), checked: false, run: () => host.cascade() },
      { label: t("Redefinir layout", "Reset layout"), checked: false, run: () => host.run("LAYOUT RESET") },
      { label: t("Só o painel ativo", "Active panel only"), checked: settings.layout === "1", run: () => host.setLayout(settings.layout === "1" ? "auto" : "1") },
    ]),
    { label: host.winMode() ? t("Nova janela de painel (Ctrl+T)", "New panel window (Ctrl+T)") : t("Novo painel (Ctrl+T)", "New panel (Ctrl+T)"),
      run: () => host.newPanel("grid"), sep: true, head: t("PAINÉIS", "PANELS") },
    ...(host.winMode() ? [] : [{ label: t("Novo painel em janela (Ctrl+Shift+N)", "New panel in a window (Ctrl+Shift+N)"), run: () => host.newPanel("window") }]),
  ];
}

export function createTopbar(host: TopbarHost): Topbar {
  const input = el("input", { id: "cmd", type: "text", spellcheck: "false", autocomplete: "off" }) as HTMLInputElement;
  const soloLbl = el("span", { class: "tb-solo" });
  const prompt = el("span", { class: "tb-prompt", "aria-hidden": "true" }, svgIcon("search", 14));
  const aiDot = el("i", { class: "tb-ai-dot", hidden: true });
  const aiTx = el("span", { class: "tb-ai-t" });
  const aiBtn = el("button", { type: "button", class: "tb-ai", onclick: () => { const q = input.value.trim(); input.value = ""; host.ai?.(q); } },
    svgIcon("sparkle", 13), aiTx, aiDot);
  const caret = el("i", { class: "tb-caret", "aria-hidden": "true" });
  const mirror = el("span", { class: "tb-mirror", "aria-hidden": "true" });
  const cmdBox = el("div", { class: "tb-cmd", "data-tauri-drag-region": "false",
                             onmousedown: (e: MouseEvent) => {
                               // the prompt and the padding focus the input (search.ts adds its spinner here)
                               const tg = e.target as Element;
                               if (tg === cmdBox || prompt.contains(tg)) { e.preventDefault(); input.focus(); }
                             } },
    prompt, input, mirror, caret, ...(host.ai ? [aiBtn] : []));

  // The block cursor: a mirror of the text before the insertion point gives its place; hidden while text is selected.
  function placeCaret() {
    const a = input.selectionStart ?? input.value.length, b = input.selectionEnd ?? a;
    caret.hidden = a !== b && document.activeElement === input;
    mirror.textContent = input.value.slice(0, b);
    caret.style.left = `${Math.min(input.offsetLeft + mirror.offsetWidth - input.scrollLeft, Math.max(0, cmdBox.clientWidth - 12))}px`;
  }
  for (const ev of ["input", "keyup", "click", "focus", "blur", "select", "scroll"]) input.addEventListener(ev, placeCaret);
  input.addEventListener("keydown", () => requestAnimationFrame(placeCaret));
  document.addEventListener("selectionchange", () => { if (document.activeElement === input) placeCaret(); });

  // ---- the navigation row ----
  const act = (a: NavAct) => (e: MouseEvent) => host.navAct?.(a, e.currentTarget as HTMLElement);
  const dd = () => el("i", { class: "tbn-dd", "aria-hidden": "true" });
  const navBack = el("button", { type: "button", class: "tbn-ib tbn-go", onclick: act("back") }, svgIcon("back", 14));
  const navFwd = el("button", { type: "button", class: "tbn-ib tbn-go", onclick: act("fwd") }, svgIcon("fwd", 14));
  const navSec = el("button", { type: "button", class: "tbn-b tbn-sec", "aria-haspopup": "menu", onclick: act("sec") });
  const navFn = el("button", { type: "button", class: "tbn-b tbn-fn", "aria-haspopup": "dialog", onclick: act("fn") });
  const navRel = el("button", { type: "button", class: "tbn-b tbn-rel", "data-rfm": "", "aria-haspopup": "dialog", onclick: act("related") });
  const bar = () => el("i", { class: "tbn-sep", "aria-hidden": "true" });
  const navPanel = el("span", { class: "tbn-panel" }, navBack, navFwd, bar(), navSec, bar(), navFn, bar(), navRel);
  const msgTx = el("span", { class: "tbn-mtx" });
  const navMsg = el("button", { type: "button", class: "tbn-b tbn-msg", onclick: act("message") }, svgIcon("mailfill", 14), msgTx);
  const navPopBtn = el("button", { type: "button", class: "tbn-ib tbn-pop", onclick: act("popout") }, svgIcon("export", 15));
  const navPopDd = el("button", { type: "button", class: "tbn-ib tbn-popdd", "aria-haspopup": "menu",
                                  onclick: (e: MouseEvent) => openMenu(e.currentTarget as HTMLElement, popItems(), { plain: true, alignRight: true }) }, dd());
  const navPop = el("span", { class: "tbn-popwrap" }, navPopBtn, navPopDd);
  const navHelp = el("button", { type: "button", class: "tbn-help", "aria-haspopup": "menu", onclick: act("help") }, "?", dd());

  // ---- the window controls (moved into the workspace tab strip by main.ts) ----
  const userDot = el("i", { class: "tb-dot warn", hidden: true });
  const userBtn = el("button", { type: "button", class: "tb-ib tb-user", "aria-haspopup": "menu",
                                 onclick: () => openMenu(userBtn, host.userItems(), { plain: true, alignRight: true }) }, svgIcon("user", 15), userDot);
  const launchBtn = el("button", { type: "button", class: "tb-ib tb-launch", onclick: () => host.collapse?.() }, svgIcon("collapse", 15));
  const optTx = el("span");
  const optDot = el("i", { class: "tb-dot", hidden: true });
  const optBtn = el("button", { type: "button", class: "tb-opts", "aria-haspopup": "menu", onclick: () => openOptions() }, svgIcon("menu", 14), optTx, optDot);
  // The main window's right end, as in the reference: HIST, Menu de Funções, language, theme, avatar (its menu is Options).
  const histTx = el("span"), galTx = el("span");
  const histBtn = el("button", { type: "button", class: "tb-tx tb-hist", "aria-haspopup": "menu",
                                 onclick: () => openMenu(histBtn, histItems(), { plain: true, alignRight: true }) }, svgIcon("history", 15), histTx);
  const galBtn = el("button", { type: "button", class: "tb-tx tb-gal", onclick: () => host.openGallery() }, svgIcon("grid", 15), galTx);
  const langBtn = el("button", { type: "button", class: "tb-ib tb-lang", onclick: () => host.run(`:lang ${settings.lang === "en" ? "pt" : "en"}`) }, svgIcon("globe", 15));
  const themeBtn = el("button", { type: "button", class: "tb-ib tb-theme", onclick: () => { setTheme(settings.theme === "classic" ? "dark" : "classic"); paint(); } });
  const avatarTx = el("b");
  const avatarDot = el("i", { class: "tb-dot", hidden: true });
  const avatarBtn = el("button", { type: "button", class: "tb-avatar", "aria-haspopup": "menu", onclick: () => openOptions() }, avatarTx, avatarDot);
  // Moderno: the reference's right end (the person and the Launcher button live in the avatar's menu). Clássico: the
  // person, the Launcher button and "≡ Options", as the terminal chrome had them. paint() swaps them with the theme.
  const right = el("div", { class: "tb-right", "data-tauri-drag-region": "false" });
  const classic = () => settings.theme === "classic";
  const rightEnd = () => (host.solo ? [optBtn] : classic() ? [userBtn, launchBtn, optBtn] : [histBtn, galBtn, langBtn, themeBtn, avatarBtn]);
  const optAnchor = () => (host.solo || classic() ? optBtn : avatarBtn);

  // ---- "BLP <GO> to Open in Launchpad" ----
  const blpBtn = el("button", { type: "button", class: "tb-blp", onclick: () => host.launchpad?.("BLP") });
  const blpOut = el("button", { type: "button", class: "tb-blp-out", onclick: () => host.launchpad?.("LP") }, svgIcon("lpout", 16));
  const blpRow = el("div", { class: "tb-blp-row", hidden: true }, blpBtn, blpOut);

  const root = el("div", { class: "tb-root" },
    el("div", { class: "tb-nav", "data-tauri-drag-region": "deep" },
      ...(host.solo ? [soloLbl] : []), navPanel, el("span", { class: "tbn-end" }, navMsg, ...(host.solo ? [] : [navPop]), navHelp), right),
    el("div", { class: "tb-cmd-row" }, cmdBox),
    blpRow);

  /** The ▾ beside the pop-out mark. */
  function popItems(): MenuItem[] {
    return [
      { label: t("Destacar o painel em uma nova janela", "Pop the panel out into a new window"), run: () => host.navAct?.("popout", navPopDd) },
      { label: t("Abrir no Launchpad (BLP)", "Open in Launchpad (BLP)"), run: () => host.launchpad?.("BLP") },
      { label: t("Abrir o Launcher (LP)", "Open the Launcher (LP)"), run: () => host.launchpad?.("LP") },
      { label: t("Janelas independentes (estilo Bloomberg)", "Independent windows (Bloomberg style)"), checked: host.winMode(), sep: true,
        run: () => host.setWinMode(!host.winMode()) },
    ];
  }

  // ---- ≡ Options: one short menu; the long groups open in its place ("▸"), with "◂ Options" to come back ----
  const drop = (items: MenuItem[]) => openMenu(optAnchor(), items, { plain: true, alignRight: true });
  function openOptions() { drop(optionsMenu()); }
  /** An item that opens `items` in the menu's place (menu items run on mousedown, whose document handler would close a
   *  menu opened right here). */
  const group = (label: string, items: () => MenuItem[], extra: Partial<MenuItem> = {}): MenuItem => ({ ...extra, label: `${label} ▸`,
    run: () => setTimeout(() => drop([{ label: `◂ ${t("Opções", "Options")}`, run: () => setTimeout(openOptions, 0) },
      ...items().map((it, i) => (i === 0 ? { ...it, sep: true } : it))]), 0) });

  function optionsMenu(): MenuItem[] {
    const n = host.notices(), unseen = n.alrt + n.salt;
    const own = (host.optionsItems ?? titlebarMenuItems)();
    const name = host.userName(), alert = name ? accountAlert() : null;
    const panel = t("Painel", "Panel");
    const built: MenuItem[] = [
      ...(host.solo ? [] : [
        { label: t("Launcher (LP)", "Launcher (LP)"), head: "LAUNCHPAD", run: () => host.launchpad?.("LP") },
        ...(host.collapse && isTauri ? [{ label: t("Recolher para o Launcher", "Collapse to the Launcher"), run: () => host.collapse?.() }] : []),
        { label: t("Abrir esta função no Launchpad (BLP)", "Open this function in Launchpad (BLP)"), disabled: !host.activeCommand(), run: () => host.launchpad?.("BLP") },
        group("Workspaces", () => workspaceItems(host), { head: t("TELA", "SCREEN"), sep: true }),
        group(t("Janelas e painéis", "Windows and panels"), () => windowItems(host)),
      ]),
      ...(own.length > INLINE ? [group(panel, () => own)] : []),
      { label: t("Menu de Funções", "Function Menu"), run: () => host.openGallery(), head: t("FUNÇÕES", "FUNCTIONS"), sep: !host.solo },
      group(t("Favoritos", "Favorites"), favItems),
      group(t("Histórico de comandos", "Command history"), histItems),
      group(`${t("Avisos", "Notices")}${unseen ? ` · ${unseen}` : ""}`, noticeItems),
      { label: t("Mensagens", "Messages"), run: () => host.navAct?.("message", optAnchor()) },
      ...(markets.length ? [group(t("Horários de mercado", "Market hours"), marketItems)] : []),
      ...(host.ai ? [{ label: t("Assistente de IA (ASK)", "AI assistant (ASK)"), run: () => host.ai?.("") }] : []),
      { label: t("Configurações…", "Settings…"), run: () => host.openSettings(), head: t("PREFERÊNCIAS", "PREFERENCES"), sep: true },
      ...THEMES.map(([th, pt, en]) => ({ label: `${t("Tema", "Theme")}: ${t(pt, en)}`, checked: settings.theme === th, run: () => { setTheme(th); paint(); } })),
      { label: settings.lang === "en" ? "Português (pt-BR)" : "English (en-US)", run: () => host.run(`:lang ${settings.lang === "en" ? "pt" : "en"}`) },
      { label: t("Atalhos de teclado (?)", "Keyboard shortcuts (?)"), run: () => setTimeout(() => openShortcuts(host.nav?.()?.fn ?? undefined), 0) },
      group(`${t("Conta", "Account")}${name ? ` · ${name}` : ""}${alert ? ` · ${alert}` : ""}`, () => host.userItems(), { sep: true }),
    ];
    if (!own.length || own.length > INLINE) return built;
    const seen = new Set(built.map((it) => it.label));
    const extra = own.filter((it) => !seen.has(it.label));
    return [...extra.map((it, i) => (i === 0 ? { ...it, head: it.head ?? panel.toUpperCase() } : it)), ...built.map((it, i) => (i === 0 && extra.length ? { ...it, sep: true } : it))];
  }

  function favItems(): MenuItem[] {
    const list = favorites(), cur = host.activeCommand()?.trim() ?? "";
    return [
      ...(list.length ? list.map((f, i) => ({ label: `${f.label || f.cmd}${i < 9 ? `  (Ctrl+Shift+${i + 1})` : ""}`, run: () => host.run(f.cmd) }))
        : [{ label: t("Nenhum favorito ainda", "No favorites yet"), disabled: true, run: () => {} }]),
      { label: cur ? t(`★ Adicionar “${cur}”`, `★ Add “${cur}”`) : t("★ Adicionar o comando do painel ativo", "★ Add the active panel's command"), sep: true,
        disabled: !cur || list.some((f) => f.cmd.toUpperCase() === cur.toUpperCase()), run: () => { addFavorite(cur); } },
      { label: t("Gerenciar favoritos…", "Manage favorites…"), run: () => setTimeout(() => manageFavorites((c) => host.run(c)), 0) },
    ];
  }

  function histItems(): MenuItem[] {
    const h = history.slice(0, 20);
    if (!h.length) return [{ label: t("Nenhum comando ainda", "No commands yet"), disabled: true, run: () => {} }];
    return h.map((c, i) => ({ label: c, head: i === 0 ? t("RECENTES", "RECENT") : undefined, run: () => host.run(c) }));
  }

  function noticeItems(): MenuItem[] {
    const n = host.notices();
    return [
      { label: `${t("Fatos relevantes / 8-K das suas listas", "Material facts / 8-Ks for your lists")} (ALRT)${n.alrt ? ` · ${n.alrt}` : ""}`,
        head: t("AVISOS", "NOTICES"), run: () => host.run("ALRT NL") },
      { label: `${t("Alertas de preço e notícia", "Price and news alerts")} (SALT)${n.salt ? ` · ${n.salt}` : ""}`, run: () => host.run("SALT") },
      { label: `${t("Notícias", "News")} (NEWS)`, run: () => host.run("NEWS") },
    ];
  }

  /** Open / closed markets and the time in the settings' zone (:tz). */
  function marketItems(): MenuItem[] {
    const locale = settings.lang === "en" ? "en-US" : "pt-BR";
    const opts: Intl.DateTimeFormatOptions = { dateStyle: "medium", timeStyle: "medium" };
    let now: string;
    try { now = new Intl.DateTimeFormat(locale, { ...opts, timeZone: settings.tz }).format(new Date()); }
    catch { now = new Intl.DateTimeFormat(locale, opts).format(new Date()); } // an unknown :tz value: the computer's zone
    return [
      ...markets.map((m) => ({ label: marketTitle(m).split(" · ").slice(0, 2).join(" · "), swatch: m.open ? "var(--up)" : "var(--text-faint)", disabled: true, run: () => {} })),
      { label: `${now} · ${settings.tz} (:tz)`, disabled: true, sep: true, run: () => {} },
    ];
  }

  // Idle: "Buscar ou perguntar à IA (Ctrl+K)", as in the reference; while the search dropdown is open, what can be typed.
  const paintHint = () => {
    const open = input.getAttribute("aria-expanded") === "true";
    // Clássico: an empty black box while idle, as on the terminal.
    if (classic()) input.placeholder = open ? t("Buscar ativos, funções ou comandos (PETR4 CHART)", "Search securities, functions or commands (PETR4 CHART)") : "";
    else input.placeholder = open
      ? t("Ativo, função, comando (PETR4 CHART) ou uma pergunta para a IA", "Security, function, command (PETR4 CHART) or a question for the AI")
      : host.ai ? t("Buscar ou perguntar à IA (Ctrl+K)", "Search or ask the AI (Ctrl+K)") : t("Buscar (Ctrl+K)", "Search (Ctrl+K)");
  };

  /** The active panel in the navigation row. The security and the related functions show on market-wide functions too. */
  function paintNav() {
    const n = host.nav?.() ?? null;
    navPanel.hidden = !n;
    navPop.hidden = !n;
    if (n) {
      navBack.disabled = !n.back;
      navFwd.disabled = !n.fwd;
      navSec.replaceChildren(el("span", { class: "tbn-t" }, n.security ? secLabel(n.security) : t("Ativo", "Security")), dd());
      navFn.replaceChildren(el("span", { class: "tbn-t" }, n.fn ?? t("Função", "Function")), dd());
      navRel.replaceChildren(el("span", { class: "tbn-t" }, t("Menu de funções relacionadas", "Related Functions Menu")), svgIcon("dblchev", 14));
      navBack.title = t("Voltar (Alt+←)", "Back (Alt+←)");
      navFwd.title = t("Avançar (Alt+→)", "Forward (Alt+→)");
      navSec.title = t("Ativo do painel: recentes e funções relacionadas", "The panel's security: recent ones and related functions");
      navFn.title = `${n.title ? `${n.title} · ` : ""}${t("escolher a função do painel", "choose the panel's function")}`;
      navRel.title = t("Menu de funções relacionadas", "Related Functions Menu");
      for (const b of [navBack, navFwd]) b.setAttribute("aria-label", b.title);
    }
    msgTx.textContent = t("Mensagens", "Message");
    navMsg.title = t("Mensagens e avisos", "Messages and notices");
    navPopBtn.title = t("Destacar o painel ativo em uma nova janela", "Pop the active panel out into a new window");
    navPopDd.title = t("Destacar, Launchpad, janelas", "Pop out, Launchpad, windows");
    navHelp.title = t("Ajuda", "Help");
    for (const b of [navMsg, navPopBtn, navPopDd, navHelp]) b.setAttribute("aria-label", b.title);
  }

  /** The window controls and the Launchpad strip. */
  function paintWindow() {
    const n = host.notices(), alert = host.userName() ? accountAlert() : null;
    optTx.textContent = t("Opções", "Options");
    optDot.hidden = !(n.alrt + n.salt || (host.solo && alert));
    optDot.classList.toggle("warn", host.solo && !!alert);
    userDot.hidden = !alert;
    userBtn.title = [host.userName() ?? t("Conta", "Account"), alert].filter(Boolean).join(" · ");
    userBtn.setAttribute("aria-label", userBtn.title);
    optBtn.title = [t("Opções: painel, workspaces, janelas, favoritos, configurações, conta", "Options: panel, workspaces, windows, favorites, settings, account"),
      n.alrt + n.salt ? `ALRT ${n.alrt} · SALT ${n.salt}` : null, host.solo ? alert : null].filter(Boolean).join(" · ");
    // a browser tab cannot leave the screen: there the button only opens the Launcher
    launchBtn.title = isTauri ? t("Recolher para o Launcher", "Collapse to the Launcher") : t("Abrir o Launcher", "Open the Launcher");
    launchBtn.setAttribute("aria-label", launchBtn.title);
    blpRow.hidden = classic() ? host.solo : true; // the Launchpad strip is part of the classic chrome only (Options and BLP open it in both)
    const end = rightEnd();
    if (right.children.length !== end.length || end.some((b, i) => right.children[i] !== b)) right.replaceChildren(...end);
    paintHint();
    histTx.textContent = "HIST";
    histBtn.title = t("Histórico de comandos", "Command history");
    galTx.textContent = t("Menu de Funções", "Function Menu");
    galBtn.title = t("Todas as funções, por categoria", "Every function, by category");
    langBtn.title = settings.lang === "en" ? "Português (pt-BR)" : "English (en-US)";
    themeBtn.replaceChildren(svgIcon("moon", 15));
    themeBtn.title = t("Mudar para o tema Clássico (terminal)", "Switch to the Classic (terminal) theme");
    const who = host.userName();
    avatarTx.textContent = (who ?? "S").trim().charAt(0).toUpperCase() || "S";
    avatarDot.hidden = !(n.alrt + n.salt || alert);
    avatarDot.classList.toggle("warn", !!alert && !(n.alrt + n.salt));
    avatarBtn.title = [who ?? t("Opções e conta", "Options and account"), n.alrt + n.salt ? `ALRT ${n.alrt} · SALT ${n.salt}` : null, alert].filter(Boolean).join(" · ");
    for (const b of [histBtn, galBtn, langBtn, themeBtn, avatarBtn]) b.setAttribute("aria-label", b.title);
    const ready = host.aiReady?.() ?? null;
    aiTx.textContent = t("IA", "AI");
    aiDot.hidden = ready !== false;
    aiBtn.classList.toggle("off", ready === false);
    aiBtn.title = ready === false ? t("Conectar a IA (chave da Anthropic ou da OpenAI)", "Connect the AI (an Anthropic or OpenAI key)")
      : t("Perguntar à IA: ela responde, abre telas e monta painéis (ASK)", "Ask the AI: it answers, opens screens and builds panels (ASK)");
    aiBtn.setAttribute("aria-label", aiBtn.title);
    blpBtn.textContent = t("BLP <GO> para abrir no Launchpad", "BLP <GO> to Open in Launchpad");
    blpBtn.title = t("Abrir a função ativa em uma janela própria (BLP)", "Open the active function in a window of its own (BLP)");
    blpOut.title = t("Abrir o Launcher (LP)", "Open the Launcher (LP)");
    blpOut.setAttribute("aria-label", blpOut.title);
  }
  new MutationObserver(paintHint).observe(input, { attributes: true, attributeFilter: ["aria-expanded"] });

  function paint() {
    soloLbl.textContent = t("Painel destacado", "Popped-out panel");
    paintHint();
    paintNav();
    paintWindow();
    placeCaret();
    const f2 = settings.yellowKeys !== "bloomberg"; // F2 is the Govt key then
    input.setAttribute("aria-label", f2 ? t("Busca e linha de comando (Ctrl+K, F2 ou /)", "Search and command line (Ctrl+K, F2 or /)") : t("Busca e linha de comando (Ctrl+K ou /)", "Search and command line (Ctrl+K or /)"));
    cmdBox.title = f2 ? t("Ctrl+K, F2 ou / focam a busca", "Ctrl+K, F2 or / focus the search") : t("Ctrl+K ou / focam a busca", "Ctrl+K or / focus the search");
  }
  addEventListener(SESSION_EVENT, paint);
  addEventListener(THEME_SET, paint); // the Settings screen and :theme change it too
  paint();
  requestAnimationFrame(placeCaret); // the rows have a place only after the caller mounts them
  return { root, input, cmd: cmdBox, right, paint };
}
