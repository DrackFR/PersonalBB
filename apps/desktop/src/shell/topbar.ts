// Top bar of the modern shell (one thin 36 px row, after references/nofiting-2026-10-31/15.png): workspace selector
// "<name> ▾" and "+" on the left, the search box (#cmd; search.ts drives it) in the centre, market pills, HIST, function
// menu, language, theme and user on the right. Inside the Tauri app it is mounted into the window title bar
// (titlebar.ts mountTitlebarContent), in a plain browser it is the first row of #app. In a popped-out (?solo=) window
// the workspace controls are replaced by a "popped-out panel" label.
// Empty parts of the bar stay a window drag region (Tauri drag.js skips buttons and inputs); the search box opts out
// (data-tauri-drag-region="false") so clicking its icon or padding focuses the input instead of moving the window.
// The avatar carries a dot when the account needs attention (license ending, pending password change, offline) and
// repaints whenever account.ts re-reads the session.
import "./shell.css";
import { accountAlert, SESSION_EVENT } from "../account";
import { t } from "../format";
import { history, settings } from "../state";
import { openMenu, type MenuItem } from "../menus";
import { el } from "../ui";
import { markets, marketTitle, subscribeMarkets } from "./markets";
import { favoritesButton } from "./favorites";

/** 16 px line icons (stroke = currentColor) shared by the top bar and the panel headers. */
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
};

/** An inline SVG icon (16 px by default) inside a span, for buttons. */
export function svgIcon(name: keyof typeof ICONS | string, size = 16): HTMLElement {
  const s = el("span", { class: "ico", "aria-hidden": "true" });
  s.innerHTML = `<svg width="${size}" height="${size}" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" ` +
    `stroke-linecap="round" stroke-linejoin="round" focusable="false">${ICONS[name] ?? ""}</svg>`;
  return s;
}

export interface WorkspaceInfo { name: string; label: string; builtin: boolean; edited: boolean }

/** What the top bar needs from main.ts (workspaces live there; the panel manager runs commands). */
export interface TopbarHost {
  solo: boolean;
  workspaces(): WorkspaceInfo[];
  current(): string;
  openWorkspace(name: string): void;
  newWorkspace(): void;
  saveWorkspaceAs(): void;
  renameWorkspace(): void;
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
}

export interface Topbar {
  root: HTMLElement;
  input: HTMLInputElement;
  /** Repaint names, pills and texts (workspace switch, language change, sign-in). */
  paint(): void;
}

export const THEMES: [typeof settings.theme, string, string][] = [
  ["modern", "Moderno", "Modern"], ["modern-light", "Moderno claro", "Modern light"],
  ["terminal", "Terminal", "Terminal"], ["classic", "Terminal Classic", "Terminal Classic"],
  ["navy", "Marinho", "Navy"], ["dark", "Escuro", "Dark"],
];

/** Moon button (after references/nofiting-2026-10-31/15): in the modern themes a click toggles dark ↔ light; in
 *  terminal / navy / dark it opens the theme list, as before. A right-click always opens the list. */
const isModernTheme = () => settings.theme === "modern" || settings.theme === "modern-light";

export function createTopbar(host: TopbarHost): Topbar {
  const input = el("input", { id: "cmd", type: "text", spellcheck: "false", autocomplete: "off" }) as HTMLInputElement;
  const wsName = el("span", { class: "tb-wsname" });
  const wsBtn = el("button", { type: "button", class: "tb-ws", onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, wsItems(), { plain: true }) },
    wsName, svgIcon("chevron", 14));
  const addBtn = el("button", { type: "button", class: "tb-ib", onclick: () => host.newWorkspace() }, svgIcon("plus"));
  const soloLbl = el("span", { class: "tb-solo" });
  const left = el("div", { class: "tb-left" }, ...(host.solo ? [soloLbl] : [wsBtn, addBtn]));

  const kbd = el("kbd", { class: "tb-kbd" }, "Ctrl K");
  const search = el("div", { class: "tb-search", "data-tauri-drag-region": "false",
                             onmousedown: (e: MouseEvent) => {
                               // the icon, the hint and the padding focus the input (search.ts may add its own parts here)
                               const tg = e.target as Element;
                               if (tg === search || tg.closest(".tb-search > .ico, .tb-search > .tb-kbd")) { e.preventDefault(); input.focus(); }
                             } },
    svgIcon("search", 14), input, kbd);

  const pills = el("div", { class: "tb-mkts" });
  const histBtn = el("button", { type: "button", class: "tb-tx", onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, histItems(), { plain: true, alignRight: true }) },
    svgIcon("clock", 14), el("span", { class: "tb-txt" }, "HIST"));
  const fnLbl = el("span", { class: "tb-txt" });
  const fnBtn = el("button", { type: "button", class: "tb-tx", onclick: () => host.openGallery() }, svgIcon("grid", 14), fnLbl);
  const langBtn = el("button", { type: "button", class: "tb-ib", onclick: () => host.run(`:lang ${settings.lang === "en" ? "pt" : "en"}`) }, svgIcon("globe"));
  const themeMenu = (b: HTMLElement) => openMenu(b,
    THEMES.map(([th, pt, en], i) => ({ label: t(pt, en), checked: settings.theme === th, head: i === 0 ? t("TEMA", "THEME") : undefined,
                                      run: () => host.run(`:theme ${th}`) })), { plain: true, alignRight: true });
  const themeTitle = () => isModernTheme()
    ? `${settings.theme === "modern" ? t("Tema claro", "Light theme") : t("Tema escuro", "Dark theme")} · ${t("botão direito: todos os temas", "right-click: all themes")}`
    : t("Tema", "Theme");
  const themeBtn = el("button", { type: "button", class: "tb-ib",
                                  onclick: (e: Event) => {
                                    if (!isModernTheme()) return themeMenu(e.currentTarget as HTMLElement);
                                    host.run(`:theme ${settings.theme === "modern" ? "modern-light" : "modern"}`);
                                    themeBtn.title = themeTitle();
                                  },
                                  oncontextmenu: (e: MouseEvent) => { e.preventDefault(); themeMenu(e.currentTarget as HTMLElement); } },
    svgIcon("moon"));
  const avatar = el("button", { type: "button", class: "tb-avatar", onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, host.userItems(), { plain: true, alignRight: true }) });
  const favBtn = favoritesButton(() => host.activeCommand(), (c) => host.run(c));
  const right = el("div", { class: "tb-right" }, pills, favBtn, histBtn, fnBtn, langBtn, themeBtn, avatar);

  const root = el("div", { class: "tb-root", "data-tauri-drag-region": "deep" }, left, search, right);

  function wsItems(): MenuItem[] {
    const list = host.workspaces();
    const cur = list.find((w) => w.name === host.current());
    const layouts: [string, string, typeof settings.layout][] = [
      ["Organizar 2×2", "Arrange 2×2", "2x2"], ["Organizar 1+2", "Arrange 1+2", "1p2"], ["Organizar 3 lado a lado", "Arrange 3 side by side", "3x1"],
      ["Organizar automático", "Arrange automatically", "auto"]];
    return [
      ...list.map((w, i) => ({ label: w.label + (w.builtin && w.edited ? " *" : ""), checked: w.name === host.current(),
                               head: i === 0 ? t("WORKSPACES", "WORKSPACES") : undefined, run: () => host.openWorkspace(w.name) })),
      { label: t("Novo workspace vazio", "New empty workspace"), run: () => host.newWorkspace(), sep: true },
      { label: t("Salvar como…", "Save as…"), run: () => host.saveWorkspaceAs() },
      ...(cur && !cur.builtin ? [
        { label: t("Renomear…", "Rename…"), run: () => host.renameWorkspace() },
        { label: t("Excluir", "Delete"), run: () => host.deleteWorkspace() },
      ] : []),
      ...(cur?.builtin ? [{ label: t("Restaurar padrão", "Restore default"), disabled: !cur.edited, run: () => host.restoreWorkspace() }] : []),
      { label: t("Janelas independentes (estilo Bloomberg)", "Independent windows (Bloomberg style)"), checked: host.winMode(), sep: true, head: t("JANELAS", "WINDOWS"),
        run: () => host.setWinMode(!host.winMode()) },
      // Arranging panels inside this window: not in independent windows (there are no panels here then).
      ...(host.winMode() ? [] : [
        { label: t("Encaixar janelas (como no Windows)", "Snap windows (like Windows)"), checked: settings.snap, run: () => host.setSnap(!settings.snap) },
        ...layouts.map(([pt, en, l]) => ({ label: t(pt, en), checked: false, run: () => host.setLayout(l) })),
        { label: t("Cascata", "Cascade"), checked: false, run: () => host.cascade() },
        { label: t("Só o painel ativo", "Active panel only"), checked: settings.layout === "1", run: () => host.setLayout(settings.layout === "1" ? "auto" : "1") },
      ]),
      { label: host.winMode() ? t("Nova janela de painel (Ctrl+T)", "New panel window (Ctrl+T)") : t("Novo painel (Ctrl+T)", "New panel (Ctrl+T)"),
        run: () => host.newPanel("grid"), sep: true, head: t("PAINÉIS", "PANELS") },
      ...(host.winMode() ? [] : [{ label: t("Novo painel em janela (Ctrl+Shift+T)", "New panel in a window (Ctrl+Shift+T)"), run: () => host.newPanel("window") }]),
    ];
  }

  function histItems(): MenuItem[] {
    const h = history.slice(0, 20);
    if (!h.length) return [{ label: t("Nenhum comando ainda", "No commands yet"), disabled: true, run: () => {} }];
    return h.map((c, i) => ({ label: c, head: i === 0 ? t("RECENTES", "RECENT") : undefined, run: () => host.run(c) }));
  }

  function paintPills() {
    pills.replaceChildren(...markets.map((m) =>
      el("span", { class: `tb-mkt ${m.open ? "open" : "closed"}`, title: marketTitle(m) }, el("i"), m.market)));
  }
  subscribeMarkets(paintPills);

  function paint() {
    const cur = host.solo ? null : host.workspaces().find((w) => w.name === host.current());
    wsName.textContent = cur?.label ?? host.current();
    soloLbl.textContent = t("Painel destacado", "Popped-out panel");
    wsBtn.title = t("Workspaces e layout", "Workspaces and layout");
    addBtn.title = t("Novo workspace vazio", "New empty workspace");
    input.placeholder = t("Buscar ativos, funções ou comandos (PETR4 CHART)", "Search securities, functions or commands (PETR4 CHART)");
    input.setAttribute("aria-label", t("Busca e linha de comando", "Search and command line"));
    kbd.title = t("Ctrl+K, F2 ou / focam a busca", "Ctrl+K, F2 or / focus the search");
    histBtn.title = t("Histórico de comandos", "Command history");
    fnLbl.textContent = t("Menu de Funções", "Function Menu");
    fnBtn.title = t("Galeria de funções", "Function gallery");
    langBtn.title = settings.lang === "en" ? "Português (pt-BR)" : "English (en-US)";
    themeBtn.title = themeTitle();
    const name = host.userName();
    const initials = name ? name.split(/[\s._@-]+/).filter(Boolean).slice(0, 2).map((w) => w[0]!.toUpperCase()).join("") : "";
    avatar.replaceChildren(initials ? el("span", {}, initials) : svgIcon("user"));
    avatar.classList.toggle("anon", !initials);
    const alert = name ? accountAlert() : null;
    avatar.classList.toggle("alert", !!alert);
    avatar.title = name ? `${name} · ${alert ? `${alert} · ` : ""}${t("conta, fontes, ajuda", "account, fonts, help")}` : t("Configurações e ajuda", "Settings and help");
    paintPills();
  }
  addEventListener(SESSION_EVENT, paint);
  paint();
  return { root, input, paint };
}
