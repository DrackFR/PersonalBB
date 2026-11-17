// The shell's two top rows (user reference 23, 2026-11-11):
//  * the command row (this module's root, a 28 px row of #app on --bg-topbar): the command line at the left ("> "
//    prompt + #cmd, which search.ts drives; idle placeholder "/ TO OPEN SEARCH"), and centred in the row the outline ★
//    (favourites menu) followed by the favourites as small neutral shortcut buttons (blue on hover) (favorites.ts). Nothing else.
//  * the right-hand controls (`right`), which main.ts moves to the right end of the workspace tab strip
//    (shell/wstabs.ts): market pills, then small icons — settings (gear), workspaces / windows / layout, the function
//    menu, command history, the clock (settings.tz), notices (bell), language, theme and the account avatar. A
//    popped-out (?solo=) window has no tab strip: there they stay at the right of the command row, without the
//    workspace, settings and notice controls, after a "popped-out panel" label.
// Empty parts of the rows stay a window drag region in Tauri (drag.js skips buttons and inputs); the command line opts
// out (data-tauri-drag-region="false") so clicking its prompt or padding focuses the input instead of moving the window.
// The avatar carries a dot when the account needs attention (license ending, pending password change, offline) and
// repaints whenever account.ts re-reads the session.
import "./shell.css";
import { accountAlert, SESSION_EVENT } from "../account";
import { setTheme, type Theme } from "../design/theme";
import { t } from "../format";
import { history, settings } from "../state";
import { openMenu, type MenuItem } from "../menus";
import { el } from "../ui";
import { markets, marketTitle, subscribeMarkets } from "./markets";
import { favoritesBar } from "./favorites";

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
};

/** An inline SVG icon (16 px by default) inside a span, for buttons. */
export function svgIcon(name: keyof typeof ICONS | string, size = 16): HTMLElement {
  const s = el("span", { class: "ico", "aria-hidden": "true" });
  s.innerHTML = `<svg width="${size}" height="${size}" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" ` +
    `stroke-linecap="round" stroke-linejoin="round" focusable="false">${ICONS[name] ?? ""}</svg>`;
  return s;
}

export interface WorkspaceInfo { name: string; label: string; builtin: boolean; edited: boolean; recipe?: boolean }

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
}

export interface Topbar {
  /** The command row. */
  root: HTMLElement;
  input: HTMLInputElement;
  /** The right-hand controls: in the command row until main.ts moves them into the workspace tab strip. */
  right: HTMLElement;
  /** Repaint names, pills and texts (workspace switch, language change, sign-in, new notices). */
  paint(): void;
}

/** The two themes: [value, pt, en]. */
export const THEMES: [Theme, string, string][] = [["dark", "Escuro", "Dark"], ["light", "Claro", "Light"]];

const otherTheme = (): Theme => (settings.theme === "light" ? "dark" : "light");
const themeLabel = (th: Theme) => { const x = THEMES.find(([v]) => v === th)!; return t(x[1], x[2]); };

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
  const prompt = el("span", { class: "tb-prompt", "aria-hidden": "true" }, ">");
  const cmdBox = el("div", { class: "tb-cmd", "data-tauri-drag-region": "false",
                             onmousedown: (e: MouseEvent) => {
                               // the prompt and the padding focus the input (search.ts adds its spinner here)
                               const tg = e.target as Element;
                               if (tg === cmdBox || tg === prompt) { e.preventDefault(); input.focus(); }
                             } },
    prompt, input);
  const left = el("div", { class: "tb-left" }, ...(host.solo ? [soloLbl] : []), cmdBox);

  const centre = favoritesBar(() => host.activeCommand(), (c) => host.run(c));
  centre.classList.add("tb-centre");

  // ---- the right-hand controls (moved into the workspace tab strip by main.ts) ----
  const ib = (icon: string, onclick: (e: MouseEvent) => void, extra = "") =>
    el("button", { type: "button", class: `tb-ib${extra ? ` ${extra}` : ""}`, onclick }, svgIcon(icon, 14));
  const menuAt = (e: MouseEvent, items: MenuItem[]) => openMenu(e.currentTarget as HTMLElement, items, { plain: true, alignRight: true });
  const pills = el("div", { class: "tb-mkts" });
  const sep = el("span", { class: "tb-sep", "aria-hidden": "true" });
  const gearBtn = ib("cog", () => host.openSettings());
  // Workspaces, recipes, this workspace's actions, windows and layout (the tab strip's right-click menu, too).
  const layoutBtn = ib("windows", (e) => menuAt(e, workspaceItems(host)));
  const fnBtn = ib("grid", () => host.openGallery());
  const histBtn = ib("history", (e) => menuAt(e, histItems()));
  const clock = el("span", { class: "tb-clock", role: "timer", "aria-live": "off" });
  const bellDot = el("i", { class: "tb-dot", hidden: true });
  const bellBtn = ib("bell", (e) => menuAt(e, noticeItems()), "tb-bell");
  bellBtn.append(bellDot);
  const langBtn = ib("globe", () => host.run(`:lang ${settings.lang === "en" ? "pt" : "en"}`));
  const themeMenu = (b: HTMLElement) => openMenu(b,
    THEMES.map(([th, pt, en], i) => ({ label: t(pt, en), checked: settings.theme === th, head: i === 0 ? t("TEMA", "THEME") : undefined,
                                      run: () => { setTheme(th); paint(); } })), { plain: true, alignRight: true });
  const themeBtn = el("button", { type: "button", class: "tb-ib",
                                  onclick: () => { setTheme(otherTheme()); paint(); },
                                  oncontextmenu: (e: MouseEvent) => { e.preventDefault(); themeMenu(e.currentTarget as HTMLElement); } });
  const avatar = el("button", { type: "button", class: "tb-avatar", onclick: (e: MouseEvent) => menuAt(e, host.userItems()) });
  const right = el("div", { class: "tb-right", "data-tauri-drag-region": "false" },
    pills, sep,
    ...(host.solo ? [] : [gearBtn, layoutBtn]), fnBtn, histBtn, clock, ...(host.solo ? [] : [bellBtn]), langBtn, themeBtn, avatar);

  const root = el("div", { class: "tb-root", "data-tauri-drag-region": "deep" }, left, centre, right);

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

  function paintPills() {
    pills.replaceChildren(...markets.map((m) =>
      el("span", { class: `tb-mkt ${m.open ? "open" : "closed"}`, title: marketTitle(m) }, el("i"), m.market)));
    sep.hidden = !markets.length;
  }
  subscribeMarkets(paintPills);

  // The clock (5:55:08 PM / 17:55:08) in the time zone of the settings (:tz), ticking every second.
  let fmt: { key: string; time: Intl.DateTimeFormat; full: Intl.DateTimeFormat } | null = null;
  function tick() {
    const locale = settings.lang === "en" ? "en-US" : "pt-BR", key = `${locale}|${settings.tz}`;
    if (fmt?.key !== key) {
      try {
        fmt = { key, time: new Intl.DateTimeFormat(locale, { timeZone: settings.tz, hour: "numeric", minute: "2-digit", second: "2-digit" }),
                full: new Intl.DateTimeFormat(locale, { timeZone: settings.tz, dateStyle: "full", timeStyle: "long" }) };
      } catch { // an unknown :tz value: the computer's zone
        fmt = { key, time: new Intl.DateTimeFormat(locale, { hour: "numeric", minute: "2-digit", second: "2-digit" }),
                full: new Intl.DateTimeFormat(locale, { dateStyle: "full", timeStyle: "long" }) };
      }
    }
    const now = new Date();
    clock.textContent = fmt.time.format(now);
    clock.title = `${fmt.full.format(now)} · ${settings.tz} (:tz)`;
  }
  tick();
  setInterval(tick, 1000);

  // Idle: the quiet "/ TO OPEN SEARCH"; while the search dropdown is open, the full description.
  const hint = () => `/ ${t("PARA ABRIR A BUSCA", "TO OPEN SEARCH")}`;
  const fullHint = () => t("Buscar ativos, funções ou comandos (PETR4 CHART)", "Search securities, functions or commands (PETR4 CHART)");
  const paintHint = () => { input.placeholder = input.getAttribute("aria-expanded") === "true" ? fullHint() : hint(); };
  new MutationObserver(paintHint).observe(input, { attributes: true, attributeFilter: ["aria-expanded"] });

  function paint() {
    soloLbl.textContent = t("Painel destacado", "Popped-out panel");
    paintHint();
    input.setAttribute("aria-label", t("Busca e linha de comando (Ctrl+K, F2 ou /)", "Search and command line (Ctrl+K, F2 or /)"));
    cmdBox.title = t("Ctrl+K, F2 ou / focam a busca", "Ctrl+K, F2 or / focus the search");
    gearBtn.title = t("Configurações", "Settings");
    layoutBtn.title = t("Workspaces, janelas e organização dos painéis", "Workspaces, windows and panel layout");
    fnBtn.title = t("Menu de Funções", "Function Menu");
    histBtn.title = t("Histórico de comandos", "Command history");
    const n = host.notices();
    bellDot.hidden = !(n.alrt + n.salt);
    bellBtn.title = n.alrt + n.salt ? t(`Avisos: ALRT ${n.alrt} · SALT ${n.salt}`, `Notices: ALRT ${n.alrt} · SALT ${n.salt}`) : t("Avisos", "Notices");
    langBtn.title = settings.lang === "en" ? "Português (pt-BR)" : "English (en-US)";
    themeBtn.replaceChildren(svgIcon(settings.theme === "light" ? "sun" : "moon", 14));
    themeBtn.title = `${t("Tema", "Theme")}: ${themeLabel(settings.theme)} · ${t("clique", "click")}: ${themeLabel(otherTheme())} · ${t("botão direito: temas", "right-click: themes")}`;
    for (const b of [gearBtn, layoutBtn, fnBtn, histBtn, bellBtn, langBtn, themeBtn]) b.setAttribute("aria-label", b.title);
    const name = host.userName();
    const initials = name ? name.split(/[\s._@-]+/).filter(Boolean).slice(0, 2).map((w) => w[0]!.toUpperCase()).join("") : "";
    avatar.replaceChildren(initials ? el("span", {}, initials) : svgIcon("user", 13));
    avatar.classList.toggle("anon", !initials);
    const alert = name ? accountAlert() : null;
    avatar.classList.toggle("alert", !!alert);
    avatar.title = name ? `${name} · ${alert ? `${alert} · ` : ""}${t("conta, fontes, ajuda", "account, fonts, help")}` : t("Configurações e ajuda", "Settings and help");
    avatar.setAttribute("aria-label", avatar.title);
    paintPills();
    tick();
  }
  addEventListener(SESSION_EVENT, paint);
  paint();
  return { root, input, right, paint };
}
