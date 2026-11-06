import "./styles.css";
import "./theme-dark.css";
import "./theme-classic.css";
import "./scrollbars.css";
import "./paneltabs.css";
import "./compact.css";
import "./theme-classic-buttons.css";
import "./numbers.css";
import "./screen.css";
import "./standard.css";
import "./theme-alt.css";
// Custom window title bar (Tauri only): imported before everything else, so it installs itself (see titlebar.ts)
// before ./functions and the rest evaluate — the window can be moved/closed even during the boot splash and sign-in.
import { installTitlebar, setTitlebarLabel, setTitlebarMenu } from "./titlebar";
import "./functions";
import { api } from "./api";
import { applyFonts, FONTS_CHANGED } from "./fonts";
import { t } from "./format";
import { PanelManager, VIEWS, type ViewDef } from "./panels";
import { load, save, settings } from "./state";
import type { MenuItem } from "./menus";
import { startAlertBadge } from "./functions/alerts";
import { startSaltBadge } from "./functions/tools";
import { el, fill, toast } from "./ui";
import { licenseGate, session } from "./login";
import { accountMenuItems, startAccount } from "./account";
import { maybeShowOnboarding } from "./onboarding";
import { startSync, syncMenuItems } from "./sync";
import { mountUpdateBanner } from "./update";
import { waitForWorker } from "./boot";
import { createTopbar, type WorkspaceInfo } from "./shell/topbar";
import { startMarkets } from "./shell/markets";
import { installSearch } from "./shell/search";
import { openGallery, closeGallery } from "./shell/gallery";
import { listenSettings, mountSettingsPage } from "./settingsdialog";
import { installSecurityActions } from "./secactions";
import { ctxToCommand } from "./command";
import { handleFavoriteKey } from "./shell/favorites";
import { mountRibbon } from "./shell/ribbon";
import { NOTIFY_OPEN } from "./notify";

installTitlebar(); // no-op when titlebar.ts already installed it on import

const statusbar = document.getElementById("statusbar")!;
// Workspaces (the former "views"): built-in templates (VIEWS) plus the user's own, and edited built-ins stored under
// the built-in's name (an override; "Restaurar padrão" drops it). Keys kept from the views era: pbb.views (saved
// workspaces), pbb.view (current), pbb.panels / pbb.tree (live state of the current one).
const userViews: Record<string, ViewDef> = load("pbb.views", {});
let currentView: string = load("pbb.view", "Main");

let health: { ok: boolean; mode?: string; universe?: { tickers: string } } = { ok: false };

document.documentElement.dataset.theme = settings.theme;
document.documentElement.dataset.tabs = settings.tabStrip ?? "grey";
applyFonts();

// A popped-out panel opens this same app with ?solo=<token>: one panel, no workspace controls.
const solo = new URLSearchParams(location.search).get("solo");
if (solo) document.body.classList.add("solo");

// Wait for the local worker (splash while the shell starts/restarts it) before anything calls the API.
await waitForWorker();

// The settings window (settingsdialog.ts) is this same app opened with ?settings=<FN>: only that screen, no panels,
// top bar or status bar, so everything below is the main window (and popped-out panels) only. The module must still
// finish evaluating there: in the build the lazily loaded functions import this chunk and would wait on it forever.
const settingsCmd = new URLSearchParams(location.search).get("settings");
if (settingsCmd) {
  await licenseGate();
  mountSettingsPage(settingsCmd);
} else {

  // Installed copies ask for username + personal key once per computer (the worker decides whether it is required).
  licenseGate().then(() => {
    startAccount(); // licence banner, account menu state
    if (!solo) void startSync(); // encrypted settings sync (no-op unless signed in with the vault unlocked)
    paintChrome();
  });

  let ready = false;
  const grid = document.getElementById("grid")!;
  const mgr = new PanelManager(grid, () => ready && paintChrome(), solo);
  installSecurityActions(mgr);
  ready = true;
  // Commands the settings window sends back (a setting such as :theme, or a function that opens in a panel).
  if (!solo) listenSettings((cmd) => mgr.run(cmd));

  // ASK opens panels (functions/ai.ts ASK_OPEN_EVENT): the active panel unless it is ASK itself or one ASK just opened, else a new one.
  addEventListener("pbb:ask-open", (e) => {
    const d = (e as CustomEvent).detail as { command: string; where: "active" | "new"; avoid: number[]; handled?: boolean; result?: { panelId: number; undo(): void } | null };
    if (solo) return;                                   // popped-out window: ASK shows a button instead
    d.handled = true;
    const act = mgr.active;
    if (d.where === "active" && act && !act.s.detached && !d.avoid.includes(act.s.id)) {
      const had = act.s.ctx;
      mgr.run(d.command, act);
      if (act.s.ctx === had) return;                    // refused (parse error toast)
      d.result = { panelId: act.s.id, undo: () => (had ? act.goBack() : act.showEmpty()) };
      return;
    }
    const before = new Set(mgr.panels);
    mgr.runInNewPanel(d.command);
    const p = mgr.panels.find((x) => !before.has(x));
    if (!p) return;
    if (!p.s.ctx) { mgr.closePanel(p); return; }        // command refused: drop the empty panel
    d.result = { panelId: p.s.id, undo: () => { if (mgr.panels.includes(p)) mgr.closePanel(p); } };
  });

  // Font change (FONTS here or in another window): CSS restyles the page at once, but canvas charts and MMAP (labels
  // sized by measuring text) take the font when they are drawn, so those panels are redrawn, and FONTS shows the choices.
  addEventListener(FONTS_CHANGED, () => {
    for (const p of mgr.panels) {
      if (p.s.ctx && (p.s.ctx.fn === "FONTS" || p.bodyEl.querySelector("canvas, .mmap"))) p.show(p.s.ctx, false);
    }
  });

  // ------------------------------------------------------------- workspaces
  const BUILTIN_LABEL: Record<string, [string, string]> = { Main: ["Principal", "Main"], "Sec Analysis": ["Análise de ativo", "Security analysis"] };
  const wsLabel = (name: string) => (name in VIEWS && BUILTIN_LABEL[name] ? t(...BUILTIN_LABEL[name]) : name);

  function workspaces(): WorkspaceInfo[] {
    const names = [...Object.keys(VIEWS), ...Object.keys(userViews).filter((n) => !(n in VIEWS))];
    // The open built-in is compared live (edits reach userViews only on a switch), so " *" and "Restaurar padrão"
    // follow the panels as they are now.
    const edited = (name: string) => name in VIEWS && (name === currentView && !solo ? !sameAsTemplate(name, mgr.snapshot()) : name in userViews);
    return names.map((name) => ({ name, label: wsLabel(name), builtin: name in VIEWS, edited: edited(name) }));
  }

  /** A built-in workspace left as its template (same panels and layout, windows still in the preset arrangement, free or
   *  snapped; the stacking order does not count) needs no override. */
  function sameAsTemplate(name: string, v: ViewDef): boolean {
    const tpl = VIEWS[name];
    if (!tpl) return false;
    const norm = (ps: ViewDef["panels"]) => JSON.stringify(ps.map((p) => ({ g: p.group, pin: p.pinned, ctx: p.ctx })));
    return v.layout === tpl.layout && norm(v.panels) === norm(tpl.panels) && mgr.inPreset(v) && !v.windows?.length;
  }

  // First store after the upgrade to workspaces: the live panels may have drifted far from the saved view (views were
  // saved only on "Save View" before), so that store never overwrites the saved entry nor creates a built-in override.
  let legacyLive: boolean = load("pbb.wsLegacy", false);
  function endLegacy() {
    if (!legacyLive) return;
    legacyLive = false;
    save("pbb.wsLegacy", false);
  }

  /** Store the current workspace's panels, layout and tree under its name (built-ins: as an override when edited).
   *  keepCopy: on the first (legacy) store, live panels that differ from the saved entry go to a new workspace. */
  function storeCurrent(keepCopy = true) {
    if (solo) return;
    const snap = mgr.snapshot();
    if (legacyLive) {
      endLegacy();
      const saved = userViews[currentView];
      const same = currentView in VIEWS ? sameAsTemplate(currentView, snap) : !saved || JSON.stringify(saved) === JSON.stringify(snap);
      if (currentView in VIEWS || saved) {
        if (!same && keepCopy) {
          const name = nextWorkspaceName();
          userViews[name] = snap;
          save("pbb.views", userViews);
          toast(t(`Painéis abertos guardados como “${name}”; “${wsLabel(currentView)}” ficou como estava salvo`,
                  `Open panels kept as “${name}”; “${wsLabel(currentView)}” stays as saved`));
        }
        return;
      }
    }
    if (sameAsTemplate(currentView, snap)) delete userViews[currentView];
    else userViews[currentView] = snap;
    save("pbb.views", userViews);
  }

  function openWorkspace(name: string, keepCurrent = true) {
    if (solo) return; // a popped-out window holds one panel: switching here would only rewrite the shared pbb.view
    // The open workspace clicked again: nothing to switch, and re-applying it would drop its unsaved live state.
    if (keepCurrent && name === currentView) {
      closeGallery();
      return;
    }
    const v = userViews[name] ?? VIEWS[name];
    if (!v) return;
    if (keepCurrent && name !== currentView) storeCurrent();
    closeGallery();
    currentView = name;
    save("pbb.view", name);
    mgr.applyView(v);
    paintChrome();
  }

  // WSL (template library) opens a ready workspace from inside a panel.
  window.addEventListener("pbb:workspace", (e) => {
    const name = (e as CustomEvent<string>).detail;
    if (!name) return;
    if (solo) return toast(t("Abra workspaces na janela principal", "Open workspaces from the main window"));
    openWorkspace(name);
  });

  function nextWorkspaceName(): string {
    const taken = new Set(workspaces().map((w) => w.name));
    for (let n = taken.size + 1; ; n++) if (!taken.has(`Workspace ${n}`)) return `Workspace ${n}`;
  }

  function newWorkspace() {
    if (solo) return;
    storeCurrent();
    const name = nextWorkspaceName();
    userViews[name] = { layout: "auto", panels: [], tree: null };
    save("pbb.views", userViews);
    openWorkspace(name, false);
    toast(t(`“${name}” criado — busque um ativo ou função para adicionar painéis`, `“${name}” created — search a security or function to add panels`));
  }

  function askName(title: string, initial: string): string | null {
    const name = prompt(title, initial)?.trim();
    if (!name) return null;
    if (name !== currentView && (name in VIEWS || name in userViews)) {
      if (!confirm(t(`Já existe um workspace “${name}”. Substituir?`, `A workspace “${name}” already exists. Replace it?`))) return null;
    }
    return name;
  }

  function saveWorkspaceAs() {
    const name = askName(t("Nome do workspace:", "Workspace name:"), currentView in VIEWS ? "" : currentView);
    if (!name) return;
    if (name !== currentView) storeCurrent(false); // the live panels are saved under the new name right below
    endLegacy();
    userViews[name] = mgr.snapshot();
    save("pbb.views", userViews);
    currentView = name;
    save("pbb.view", name);
    toast(t(`Workspace “${name}” salvo`, `Workspace “${name}” saved`));
    paintChrome();
  }

  function renameWorkspace() {
    if (currentView in VIEWS) return;
    const name = askName(t("Novo nome do workspace:", "New workspace name:"), currentView);
    if (!name || name === currentView) return;
    endLegacy();
    delete userViews[currentView];
    userViews[name] = mgr.snapshot();
    save("pbb.views", userViews);
    currentView = name;
    save("pbb.view", name);
    paintChrome();
  }

  function deleteWorkspace() {
    if (currentView in VIEWS) return;
    if (!confirm(t(`Excluir o workspace “${currentView}”?`, `Delete the workspace “${currentView}”?`))) return;
    delete userViews[currentView];
    save("pbb.views", userViews);
    openWorkspace("Main", false);
  }

  function restoreWorkspace() {
    if (!(currentView in VIEWS)) return;
    delete userViews[currentView];
    save("pbb.views", userViews);
    openWorkspace(currentView, false);
    toast(t("Workspace restaurado ao padrão", "Workspace restored to its default"));
  }

  // ------------------------------------------------------------- top bar, search, gallery
  window.addEventListener("pbb:gallery", () => showGallery());  // the Related Functions Menu's links
  const showGallery = () => openGallery({
    run: (cmd, opts) => (opts?.newPanel ? mgr.runInNewPanel(cmd) : mgr.run(cmd)),
    activeSecurity: () => mgr.active?.s.ctx?.security,
  });

  const isAdmin = () => !!session?.signed_in && session.role === "admin";
  const helpCmd = () => `HELP ${mgr.active?.s.ctx?.fn ?? ""}`.trim();

  function userItems(): MenuItem[] {
    return [
      ...(session?.signed_in ? [{ label: session.display_name || session.username || "", disabled: true, run: () => {} }] : []),
      { label: t("Fontes e tema (FONTS)", "Fonts and theme (FONTS)"), run: () => mgr.run("FONTS"), sep: !!session?.signed_in },
      { label: t("Fontes de dados (SOURCES)", "Data sources (SOURCES)"), run: () => mgr.run("SOURCES") },
      { label: t("Estado do worker (STATUS)", "Worker status (STATUS)"), run: () => mgr.run("STATUS") },
      { label: t("Ajuda (HELP)", "Help (HELP)"), run: () => mgr.run(helpCmd()) },
      ...(isAdmin() ? [{ label: t("Usuários e chaves (USERS)", "Users and keys (USERS)"), run: () => mgr.run("USERS"), sep: true }] : []),
      ...syncMenuItems(),
      ...accountMenuItems(),
    ];
  }

  const topbar = createTopbar({
    solo: !!solo,
    workspaces,
    current: () => currentView,
    openWorkspace: (name) => openWorkspace(name),
    newWorkspace,
    saveWorkspaceAs,
    renameWorkspace,
    deleteWorkspace,
    restoreWorkspace,
    setLayout: (l) => mgr.setLayout(l),
    setSnap: (on) => mgr.setSnap(on),
    cascade: () => mgr.cascade(),
    newPanel: (where) => void mgr.addPanel(where),
    run: (cmd) => mgr.run(cmd),
    openGallery: showGallery,
    userItems,
    userName: () => (session?.signed_in ? session.display_name || session.username || null : null),
    activeCommand: () => (mgr.active?.s.ctx ? ctxToCommand(mgr.active.s.ctx) : null),
    winMode: () => mgr.winMode,
    setWinMode: (on) => void mgr.setWinMode(on).then(() => paintChrome()),
  });
  // The first row of #app, under the thin window title bar (Tauri) or at the top of the page (plain browser).
  document.getElementById("topbar")!.append(topbar.root);
  const cmd = topbar.input;

  // Boot focus before the search is wired, so the dropdown does not pop open at launch.
  cmd.focus();
  const openSearch = installSearch(cmd, {
    run: (c) => mgr.run(c),
    openGallery: showGallery,
    // search.ts has put the question in sessionStorage; ASK reads it on render. A panel already on ASK takes it.
    ask: () => mgr.run("ASK", mgr.panels.find((p) => p.s.ctx?.fn === "ASK" && !p.root.hidden) ?? mgr.active),
    leave: () => mgr.active?.bodyEl.focus(),
  });
  startMarkets();
  if (!solo) {
    mountUpdateBanner();
    void maybeShowOnboarding({ openWorkspace: (name) => openWorkspace(name), run: (cmd) => mgr.run(cmd) });
  }

  // Empty workspace (zero panels): centred instructions and a few starting points (after the reference's empty state).
  mgr.emptyView = () => el("div", { class: "ws-empty" },
    el("div", { class: "ws-empty-in" },
      el("h2", {}, t("Seu workspace está vazio", "Your workspace is empty")),
      el("p", {}, t("Use a busca acima para adicionar painéis como gráficos, análises e chat com IA.",
                    "Use the search above to add panels such as charts, analytics and AI chat.")),
      el("p", { class: "ws-hint" }, t("Pressione ", "Press "), el("kbd", {}, "Ctrl K"), t(" para buscar rapidamente", " to search quickly")),
      el("div", { class: "ws-ex" },
        ...["PETR4 CHART", "W", "ASK"].map((c) => el("button", { type: "button", class: "ws-btn", onclick: () => mgr.run(c) }, c)),
        el("button", { type: "button", class: "ws-btn primary", onclick: showGallery }, t("Menu de Funções", "Function Menu")))));
  mgr.paintEmpty();

  // Title bar menu (≡; shown only on the sign-in screen): the app-level actions.
  setTitlebarMenu(() => document.body.classList.contains("login-open") ? [] : [
    ...(mgr.active ? mgr.active.optionItems().map((it, i) => (i === 0 ? { ...it, head: `${t("PAINEL", "PANEL")} ${mgr.active!.s.id} · ${it.head ?? ""}` } : it)) : []),
    ...(solo ? [] : [
      { label: t("Novo painel (Ctrl+T)", "New panel (Ctrl+T)"), run: () => void mgr.addPanel("grid"), sep: !!mgr.active, head: t("APLICATIVO", "APP") },
      { label: t("Novo painel em janela (Ctrl+Shift+T)", "New panel in a window (Ctrl+Shift+T)"), run: () => void mgr.addPanel("window") },
      { label: t("Salvar workspace como…", "Save workspace as…"), run: saveWorkspaceAs },
    ]),
    ...userItems().filter((it) => !it.disabled).map((it, i) => (i === 0 ? { ...it, sep: !solo } : it)),
  ]);

  function paintChrome() {
    topbar.paint();
    const panel = mgr.active?.s.ctx ? `${mgr.active.s.ctx.security ? `${mgr.active.s.ctx.security} ` : ""}${mgr.active.s.ctx.fn}` : "";
    if (solo && panel) document.title = `${panel} — PersonalBB`;
    setTitlebarLabel(solo ? panel : workspaces().find((w) => w.name === currentView)?.label ?? currentView);
    paintStatus();
  }

  // Unread filing alerts (ALRT) for the W lists, polled every 60 s; the main window only.
  let alertCount = 0;
  if (!solo) startAlertBadge((n) => { alertCount = n; paintStatus(); });
  // Triggered price/news alerts (SALT) not yet seen.
  let saltCount = 0;
  if (!solo) startSaltBadge((n) => { saltCount = n; paintStatus(); });
  // Scrolling quotes and top headlines over the footer, and breaking-news notices (score 5); a clicked notice
  // (ALRT, SALT or news) runs its command here.
  if (!solo) {
    mountRibbon(statusbar, (c) => mgr.run(c));
    addEventListener(NOTIFY_OPEN, (e) => mgr.run((e as CustomEvent<string>).detail));
  }

  /** Slim footer: worker state, ALRT/SALT badges, active panel, shortcuts, time (B3/NYSE moved to the top bar). */
  function paintStatus() {
    const now = new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR", {
      timeZone: settings.tz, hour: "2-digit", minute: "2-digit", day: "2-digit", month: "2-digit",
    }).format(new Date());
    fill(statusbar,
      el("span", {}, el("span", { class: `dot ${health.ok ? "ok" : "bad"}` }),
        health.ok ? `worker · ${health.mode}` : t("worker offline — exibindo cache do navegador", "worker offline")),
      health.universe ? el("span", {}, t("cadastro CVM: ", "CVM registry: ") + health.universe.tickers) : null,
      el("span", {}, mgr.winMode ? t(`janelas independentes · ${mgr.windowCount} abertas`, `independent windows · ${mgr.windowCount} open`)
        : mgr.active ? `${t("painel", "panel")} ${mgr.active.s.id}` : t("sem painéis", "no panels")),
      alertCount ? el("span", { class: "alrt-badge", title: t("Novos fatos relevantes / 8-K das suas listas — clique para ver", "New material facts / 8-Ks for your lists — click to view"),
                                onclick: () => mgr.run("ALRT NL") }, `ALRT ${alertCount}`) : null,
      saltCount ? el("span", { class: "alrt-badge", title: t("Alertas de preço/notícia disparados e não vistos — clique para ver", "Price/news alerts triggered and not seen — click to view"),
                               onclick: () => mgr.run("SALT") }, `SALT ${saltCount}`) : null,
      el("span", { class: "sp", title: t("Ctrl+roda do mouse ou Ctrl+= / Ctrl+- / Ctrl+0: zoom do painel ativo · F8 Equity, F9 Govt, F10 Index, F11 Curncy, F12 Comdty",
                                         "Ctrl+wheel or Ctrl+= / Ctrl+- / Ctrl+0: active panel zoom · F8 Equity, F9 Govt, F10 Index, F11 Curncy, F12 Comdty") },
        "Ctrl+K · Ctrl+T · F1 · F8–F12 · Alt+← · Ctrl+1–9 · Ctrl+Shift+1–9"),
      el("span", {}, `${now} ${settings.tz === "America/Sao_Paulo" ? "BRT" : settings.tz}`),
    );
  }

  async function pollHealth() {
    try {
      health = await api("/api/health");
    } catch {
      health = { ok: false };
    }
    paintStatus();
  }
  pollHealth();
  setInterval(pollHealth, 30000);

  // ------------------------------------------------------------- global keys
  /** Bloomberg's yellow market-sector keys. After a ticker they add its sector (PETR4 <EQUITY>, IBOV <INDEX>,
   *  USDBRL <CURNCY>, BRENT <CMDTY>; F9 Govt turns the line into BOND) and Enter runs it, a function may follow;
   *  on an empty command line they open that market's overview. */
  const SECTOR_KEYS: Record<string, [word: string, overview: string]> = {
    F8: ["EQUITY", "MOST"], F9: ["GOVT", "CURVE BR"], F10: ["INDEX", "WEI"], F11: ["CURNCY", "CROSS"], F12: ["CMDTY", "GLCO"],
  };
  function yellowKey(key: string) {
    const [word, overview] = SECTOR_KEYS[key];
    // The line being typed in: a panel's own command line (Terminal Classic), else the top bar's.
    const a = document.activeElement;
    const line = a instanceof HTMLInputElement && a.classList.contains("pcmd-in") ? a : cmd;
    const text = line.value.trim().toUpperCase();
    if (!text) return mgr.run(overview);
    const base = text.replace(/\s+(EQUITY|GOVT|CORP|INDEX|CURNCY|CMDTY|COMDTY|EQ|IDX|FX|CMD)$/, "");
    line.value = word === "GOVT" ? `${base.startsWith("BOND ") ? base : `BOND ${base}`} ` : `${base} ${word} `;
    line.focus();
    line.dispatchEvent(new Event("input", { bubbles: true }));
  }

  document.addEventListener("keydown", (e) => {
    if (document.querySelector(".gal-overlay")) return; // the gallery owns the keyboard while open
    if (handleFavoriteKey(e, (c) => mgr.run(c))) return; // Ctrl+Shift+1…9: favourite commands
    const inField = e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement || e.target instanceof HTMLTextAreaElement
      || (e.target as HTMLElement | null)?.isContentEditable;
    if ((e.ctrlKey && e.key.toLowerCase() === "k") || e.key === "F2" || (!inField && e.key === "/")) {
      e.preventDefault();
      cmd.focus();
      cmd.select();
      openSearch(); // #cmd may already have focus (no focus event): open the dropdown explicitly
    } else if (e.key === "F1") {
      e.preventDefault();
      mgr.run(helpCmd());
    } else if (e.altKey && e.key === "ArrowLeft") {
      e.preventDefault();
      mgr.active?.goBack();
    } else if (e.ctrlKey && !e.shiftKey && /^[1-9]$/.test(e.key)) {
      e.preventDefault();
      if (mgr.winMode) mgr.raiseWindow(Number(e.key) - 1); // the bar: bring that panel window to the front
      else mgr.activateIndex(Number(e.key) - 1);
    } else if (e.ctrlKey && e.shiftKey && e.key.toLowerCase() === "e") {
      e.preventDefault();
      mgr.active?.exportCsv();
    } else if (e.ctrlKey && !e.altKey && !e.shiftKey && ["0", "=", "+", "-"].includes(e.key)) {
      // Ctrl+0 / Ctrl+= / Ctrl+-: the active panel's zoom (Ctrl+wheel over a panel does the same).
      e.preventDefault();
      mgr.active?.stepZoom(e.key === "0" ? 0 : e.key === "-" ? -1 : 1);
    } else if (SECTOR_KEYS[e.key] && !e.ctrlKey && !e.altKey && !e.metaKey) {
      e.preventDefault();
      yellowKey(e.key);
    } else if (e.ctrlKey && !e.altKey && e.key.toLowerCase() === "t" && !solo) {
      // Ctrl+T: new panel (splits the active one); Ctrl+Shift+T: new panel in its own window.
      e.preventDefault();
      void mgr.addPanel(e.shiftKey ? "window" : "grid");
    } else if (!inField && !e.ctrlKey && !e.altKey && !e.metaKey && /^[a-zA-Z]$/.test(e.key)) {
      // Typing anywhere starts a command, like a terminal.
      cmd.focus();
    }
  });

  setInterval(paintStatus, 30000);
  paintChrome();
}
