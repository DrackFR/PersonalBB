import "./design/tokens.css";
import "./design/classic/tokens.css"; // the Clássico theme: each classic file right after its modern twin
import "./design/base.css";
import "./design/kit.css";
import "./design/classic/kit.css";
import "./design/panel.css";
import "./design/classic/panel.css";
import "./screen.css";
import "./design/classic/screen.css";
// Custom window title bar (Tauri only): imported before everything else, so it installs itself (see titlebar.ts)
// before ./functions and the rest evaluate — the window can be moved/closed even during the boot splash and sign-in.
import { installTitlebar, mountTitlebarContent, setTitlebarLabel, setTitlebarMenu } from "./titlebar";
import "./functions";
import { api, isTauri, linkHealth, onLinkHealth, post as apiPost } from "./api";
import { minimizeThisWindow } from "./windows";
import { trackComponent } from "./lp-dock";
import { type LpCommand, isLpToken } from "./lpwin-core";
import { LP_LOCK_KEY, closeLauncher, dropComponent, lpDockOn, newComponent, openLauncher, openLpWindow, screenArea } from "./lpwindows";
import { migrateViews, saveViewSafe, canUndoWorkspace, undoWorkspacePatch, type Workspace } from "./wsversion";
import { mapIds, prune } from "./tiling";
import { applyFonts, FONTS_CHANGED } from "./fonts";
import { THEME_SET } from "./design/theme";
import { SEC_TITLE, secTitle, terminalFrames } from "./shell/bbterm";
import { t } from "./format";
import { PanelManager, RECIPES, VIEW_LABELS, VIEWS, secLabel, type ViewDef } from "./panels";
import { adoptSettings, load, save, settings } from "./state";
import { closeMenu, openMenu, type MenuItem } from "./menus";
import { startAlertBadge } from "./functions/alerts";
import { startSeen } from "./homeseen";
import { startSaltBadge } from "./functions/saltbadge";
import { startBriefNotice } from "./functions/briefbadge";
import { el, fill, toast } from "./ui";
import { licenseGate, session } from "./login";
import { accountMenuItems, startAccount } from "./account";
import { startSync, syncMenuItems } from "./sync";
import { mountUpdateBanner } from "./update";
import { waitForWorker } from "./boot";
import { createTopbar, type NavAct, type TopbarHost, type WorkspaceInfo } from "./shell/topbar";
import "./shell/lpwin.css";
import { createWsTabs } from "./shell/wstabs";
import { AI_CONNECTED, openAiConnect } from "./shell/aiconnect";
import type { TemplateHost, Templates } from "./shell/tplmenu";
import { marketTitle, startMarkets, statusMarkets, subscribeMarkets } from "./shell/markets";
import { installCommandError } from "./shell/cmderror";
import { openShortcuts } from "./shell/shortcuts";
import { installLinkMenu } from "./shell/linkmenu";
import type { GalleryAsk } from "./relatedmenu";
import { installSearch } from "./shell/search";
import type * as GalleryModule from "./shell/gallery";
import { SETTINGS_FNS, listenSettings, mountSettingsPage, openSettings } from "./settingsdialog";
import { applyAppearance } from "./appearance";
import { installSecurityActions } from "./secactions";
import { actionToast, fxRedo, fxReopen, fxUndo, installPanelFx } from "./panelfx";
import { ctxToCommand, parse, registry, takesSecurity } from "./command";
import type { Ctx } from "./types";
import { FAVS_EVENT, favoritesBar, handleFavoriteKey } from "./shell/favorites";
import { mountRibbon } from "./shell/ribbon";
import { NOTIFY_OPEN } from "./notify";

installTitlebar(); // no-op when titlebar.ts already installed it on import

// The function gallery (shell/gallery.ts, a lazy chunk) loads when it is first opened; until then there is nothing to close.
let gallery: typeof GalleryModule | null = null;
const closeGallery = (restoreFocus?: boolean) => gallery?.closeGallery(restoreFocus);

const statusbar = document.getElementById("statusbar")!;
// Workspaces (the former "views"): built-in templates (VIEWS) plus the user's own, and edited built-ins stored under
// the built-in's name (an override; "Restaurar padrão" drops it). Keys kept from the views era: pbb.views (saved
// workspaces), pbb.view (current), pbb.panels / pbb.tree (live state of the current one).
const userViews: Record<string, ViewDef> = migrateViews(load("pbb.views", {}));
let viewBaseline: Record<string, any> = structuredClone(userViews);
let currentView: string = load("pbb.view", "Main");
// Workspace tabs (2026-11-11): the workspaces open as tabs in this window, in order. Absent on the first run after the
// update: the current workspace and the user's saved ones open as tabs. Closing a tab never deletes a workspace.
const TABS_KEY = "pbb.tabs";

let health: { ok: boolean; mode?: string; universe?: { tickers: string } } = { ok: false };

document.documentElement.dataset.theme = settings.theme;
applyFonts();
applyAppearance(); // widget style, tab colour / shape, colour theme, snap to grid (appearance.ts)

// A popped-out panel opens this same app with ?solo=<token>: one panel, no workspace controls. A Launchpad component is one
// with a token of the Launcher's ("lp-…"): no terminal rows either, its panel's title row is the window's (shell/lpwin.css).
// The Launcher (launcher.ts) is this same app with ?launcher=1.
const solo = new URLSearchParams(location.search).get("solo");
const lpWindow = isLpToken(solo);
const launcherPage = !solo && new URLSearchParams(location.search).has("launcher");
if (solo) document.body.classList.add("solo");
if (launcherPage) document.body.classList.add("lp-launcher");
if (isTauri) document.body.classList.add("in-app");

// Wait for the local worker (splash while the shell starts/restarts it) before anything calls the API.
await waitForWorker();

// The settings window (settingsdialog.ts) is this same app opened with ?settings=<FN>: only that screen, no panels,
// top bar or status bar, so everything below is the main window (and popped-out panels) only. The module must still
// finish evaluating there: in the build the lazily loaded functions import this chunk and would wait on it forever.
const settingsCmd = new URLSearchParams(location.search).get("settings");
if (settingsCmd) {
  await licenseGate();
  mountSettingsPage(settingsCmd);
} else if (launcherPage) {
  // Signing in needs more than a bar: the window grows for it (entering reloads the page, which is the bar again).
  new MutationObserver(() => {
    if (isTauri && document.body.classList.contains("login-open")) void import("./windows").then((w) => w.resizeThisWindow(960, 680));
  }).observe(document.body, { attributes: true, attributeFilter: ["class"] });
  await licenseGate();
  // Not awaited: the lazy chunk imports this one, which would wait on it forever.
  void import("./launcher").then((m) => m.mountLauncherPage());
} else {

  // Installed copies ask for username + personal key once per computer (the worker decides whether it is required).
  licenseGate().then(() => {
    startAccount(); // licence banner, account menu state
    if (!solo) void startSync(); // encrypted settings sync (no-op unless signed in with the vault unlocked)
    paintChrome();
  });

  let ready = false;
  // The top bar and tab strip are created further down; licenseGate() above can resolve before that (its
  // paintChrome() then ran into `topbar` in its temporal dead zone and the boot stopped on the splash).
  let chromeBuilt = false;
  const grid = document.getElementById("grid")!;
  const mgr = new PanelManager(grid, () => ready && paintChrome(), solo);
  if (lpWindow) componentWindow();
  installSecurityActions(mgr);
  installLinkMenu(mgr);  // function links: open in a new panel / window
  installPanelFx(mgr);  // after the security menu: figure menu, Ctrl+Shift+T / Ctrl+Z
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

  // A setting changed in another window (the settings window, a popped-out panel, the Launcher): this window follows the stored
  // one. Language, time zone and aliases change what the panels draw, so they are drawn again.
  addEventListener("storage", (e) => {
    if (e.key !== "pbb.settings" || !e.newValue) return;
    const keys = adoptSettings(e.newValue);
    document.documentElement.dataset.theme = settings.theme;
    if (!ready || !keys.length) return;
    if (keys.some((k) => k === "lang" || k === "tz" || k === "aliases" || k === "theme")) mgr.redraw();
    paintChrome();
    dispatchEvent(new CustomEvent(FAVS_EVENT));
  });

  // Font change (FONTS here or in another window): CSS restyles the page at once, but canvas charts and MMAP (labels
  // sized by measuring text) take the font when they are drawn, so those panels are redrawn, and FONTS shows the choices.
  addEventListener(FONTS_CHANGED, () => {
    for (const p of mgr.panels) {
      if (p.s.ctx && (p.s.ctx.fn === "FONTS" || p.bodyEl.querySelector("canvas, .mmap"))) p.show(p.s.ctx, false);
    }
  });

  // The two themes draw a screen differently (title line, quote rows, chart colours): draw them again once the change is in.
  addEventListener(THEME_SET, () => queueMicrotask(() => { mgr.applyLayout(); mgr.redraw(); }));
  addEventListener(SEC_TITLE, () => paintChrome());

  // ------------------------------------------------------------- workspaces
  const wsLabel = (name: string) => (name in VIEWS && VIEW_LABELS[name] ? t(...VIEW_LABELS[name]) : name);
  const recipeKeys = new Set(RECIPES.map((r) => r.key));

  function workspaces(): WorkspaceInfo[] {
    const names = [...Object.keys(VIEWS), ...Object.keys(userViews).filter((n) => !(n in VIEWS))];
    // The open built-in is compared live (edits reach userViews only on a switch), so " *" and "Restaurar padrão"
    // follow the panels as they are now.
    const edited = (name: string) => name in VIEWS && (name === currentView && !solo ? !sameAsTemplate(name, mgr.snapshot()) : name in userViews);
    // The mnemonic of a workspace's tab: the active panel's function here, the first panel's elsewhere.
    const fnOf = (name: string) => (name === currentView && !solo && mgr.panels.length ? mgr.active?.s.ctx?.fn
      : (userViews[name] ?? VIEWS[name])?.panels.find((p) => p.ctx)?.ctx?.fn) ?? null;
    return names.map((name) => ({ name, label: screenLabel(name), builtin: name in VIEWS, edited: edited(name), recipe: recipeKeys.has(name), fn: fnOf(name) }));
  }
  /** A tab reads as the terminal's: what its screen shows — "ALPHABET INC-A Equity" for a security, the function's title
   *  otherwise. A workspace the user named keeps its name. */
  function screenLabel(name: string): string {
    if (!(name in VIEWS) && !screens.has(name) && !/^Workspace \d+$/.test(name)) return name;
    const ctx = name === currentView && !solo && mgr.panels.length ? mgr.active?.s.ctx : (userViews[name] ?? VIEWS[name])?.panels[0]?.ctx;
    if (!ctx) return t("Nova aba", "New Tab");
    const def = registry.get(ctx.fn);
    if (ctx.security && def && takesSecurity(def)) return secTitle(ctx.security, () => paintChrome());
    return def ? t(...def.title) : ctx.fn;
  }

  // ------------------------------------------------------------- workspace tabs
  const wsExists = (name: string) => name in VIEWS || name in userViews;
  let openTabs: string[] = (() => {
    const saved = load<unknown>(TABS_KEY, null);
    const list = Array.isArray(saved) ? saved.filter((n): n is string => typeof n === "string") : [currentView, ...Object.keys(userViews)];
    const out = [...new Set(list)].filter(wsExists);
    if (!out.includes(currentView)) out.push(currentView);
    return out;
  })();
  const saveTabs = () => { if (!solo) save(TABS_KEY, openTabs); };
  if (!solo) saveTabs();
  /** Tabs made by + / a new screen (pbb.screens): closing one drops it (see newScreen below). */
  const screens = new Set<string>(load<string[]>("pbb.screens", []));
  const saveScreens = () => save("pbb.screens", [...screens].filter(wsExists));
  /** Make sure `name` has a tab (a new one goes right after `after`). */
  function ensureTab(name: string, after = currentView) {
    if (openTabs.includes(name)) return;
    const i = openTabs.indexOf(after);
    openTabs.splice(i < 0 ? openTabs.length : i + 1, 0, name);
    saveTabs();
  }
  /** Put `to` in the slot of `from` (rename, save as), dropping any other tab of `to`. */
  function replaceTab(from: string, to: string) {
    const i = openTabs.indexOf(from);
    openTabs = openTabs.filter((n) => n !== to);
    const j = openTabs.indexOf(from);
    if (j >= 0) openTabs[j] = to;
    else openTabs.splice(i < 0 ? openTabs.length : Math.min(i, openTabs.length), 0, to);
    saveTabs();
  }
  /** The tab to show when `name`'s tab goes away: the next one, else the previous one, else Main. */
  const neighbour = (name: string) => { const i = openTabs.indexOf(name); return openTabs[i + 1] ?? openTabs[i - 1] ?? "Main"; };
  function closeTab(name: string) {
    if (solo || openTabs.length <= 1 || !openTabs.includes(name)) return;
    const next = neighbour(name);
    if (name === currentView) openWorkspace(next); // stores the closed workspace's live panels first
    openTabs = openTabs.filter((n) => n !== name);
    saveTabs();
    dropScreen(name);
    paintChrome();
  }
  function setTabs(names: string[]) {
    openTabs = [...new Set(names)].filter(wsExists);
    if (!openTabs.includes(currentView)) openTabs.push(currentView);
    saveTabs();
    paintChrome();
  }
  /** Ctrl+Tab / Ctrl+Shift+Tab: the next / previous tab. */
  function cycleTab(step: number) {
    if (solo || openTabs.length < 2) return;
    const i = openTabs.indexOf(currentView);
    openWorkspace(openTabs[(i + step + openTabs.length) % openTabs.length]!);
  }

  /** A built-in workspace left as its template (same panels and layout, windows still in the preset arrangement, free or
   *  snapped; the stacking order does not count) needs no override. */
  function sameAsTemplate(name: string, v: ViewDef): boolean {
    const tpl = VIEWS[name];
    if (!tpl) return false;
    const norm = (ps: ViewDef["panels"]) => JSON.stringify(ps.map((p) => ({ g: p.group, pin: p.pinned, ctx: p.ctx })));
    // a template of free windows (Launchpad): they are where it puts them; the others: in their layout preset
    const near = (a: number, b: number) => Math.abs(a - b) < 0.006;
    const inPlace = tpl.panels.some((p) => p.float)
      ? !v.tree && v.panels.every((p, i) => { const a = p.float, b = tpl.panels[i]?.float; return !a || !!b && near(a.x, b.x) && near(a.y, b.y) && near(a.w, b.w) && near(a.h, b.h); })
      : mgr.inPreset(v);
    return v.layout === tpl.layout && norm(v.panels) === norm(tpl.panels) && inPlace && !v.windows?.length;
  }

  // First store after the upgrade to workspaces: the live panels may have drifted far from the saved view (views were
  // saved only on "Save View" before), so that store never overwrites the saved entry nor creates a built-in override.
  let legacyLive: boolean = load("pbb.wsLegacy", false);
  function endLegacy() {
    if (!legacyLive) return;
    legacyLive = false;
    save("pbb.wsLegacy", false);
  }

  function persistViews(): boolean {
    const keys = new Set([...Object.keys(viewBaseline), ...Object.keys(userViews)]);
    let stored: Record<string, any>;
    try { stored = JSON.parse(localStorage.getItem("pbb.views") || "{}"); } catch { return false; }
    for (const name of keys) {
      if (JSON.stringify(userViews[name]) === JSON.stringify(viewBaseline[name])) continue;
      const expected = viewBaseline[name]?.version ?? null;
      const actual = stored[name]?.version ?? null;
      if (expected !== actual) {
        if (confirm(t("Workspace alterado em outra janela. Recarregar?", "Workspace changed in another window. Reload?"))) location.reload();
        return false;
      }
    }
    for (const name of keys) {
      if (JSON.stringify(userViews[name]) === JSON.stringify(viewBaseline[name])) continue;
      if (!userViews[name]) { delete stored[name]; localStorage.setItem("pbb.views", JSON.stringify(stored)); }
      else {
        const result = saveViewSafe(name, { ...viewBaseline[name], ...userViews[name] }, viewBaseline[name]?.version);
        if (!result.ok) { toast(t("Conflito de workspace; recarregue a janela", "Workspace conflict; reload the window")); return false; }
        userViews[name] = result.view; stored[name] = result.view;
      }
    }
    viewBaseline = structuredClone(userViews);
    return true;
  }
  window.addEventListener("storage", (event) => {
    if (event.key !== "pbb.views") return;
    try {
      const latest = migrateViews(event.newValue || "{}");
      for (const name of new Set([...Object.keys(userViews), ...Object.keys(latest)])) {
        if (name === currentView) continue;
        if (latest[name]) userViews[name] = latest[name]; else delete userViews[name];
        if (latest[name]) viewBaseline[name] = structuredClone(latest[name]); else delete viewBaseline[name];
      }
      paintChrome();
    } catch { toast(t("Não foi possível ler os workspaces", "Could not read workspaces")); }
  });
  const wsSlug = (s: string) => s.trim().replace(/[^A-Za-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 64);
  window.addEventListener("pbb:workspace-snapshot", (event) => {
    if (solo) return;
    const detail = (event as CustomEvent).detail;
    const saved = viewBaseline[currentView];
    const snap = mgr.snapshot();
    detail.workspace = {
      ...snap,
      id: saved?.id ?? currentView, ws_id: saved?.id ?? currentView, name: currentView, version: saved?.version ?? 1,
      schema_version: 2,
      panels: snap.panels.map((p) => ({
        ...p,
        uid: String(p.id),
        command: p.ctx ? ctxToCommand(p.ctx) : "",
      })),
    };
  });
  let wsUndoBar: HTMLElement | null = null;
  window.addEventListener("pbb:ask-edit-workspace", (event) => {
    const detail = (event as CustomEvent<{ name: string; workspace: Workspace; undone?: boolean }>).detail;
    if (!detail?.workspace || solo) return;
    const prevView = detail.name === currentView ? mgr.snapshot() : (userViews[detail.name] ?? null);
    const oldByKey = new Map<string, any>();
    for (const op of prevView?.panels ?? []) {
      oldByKey.set(String((op as any).uid ?? op.id), op);
      oldByKey.set(String(op.id), op);
    }
    const idMap = new Map<number, number>();
    let allSurvivedFromPrev = true;
    const panels = detail.workspace.panels.map((panel: any, index: number) => {
      const nextId = index + 1;
      const prior = oldByKey.get(String(panel.uid ?? panel.id ?? "")) ?? null;
      if (prior && typeof prior.id === "number") idMap.set(prior.id, nextId);
      else allSurvivedFromPrev = false;
      const parsed = typeof panel.command === "string" ? parse(panel.command) : null;
      return {
        ...(prior ?? {}),
        ...panel,
        id: nextId,
        pinned: !!(panel.pinned ?? prior?.pinned),
        back: Array.isArray(prior?.back) ? prior.back : [],
        ctx: parsed?.kind === "fn" ? parsed.ctx : (panel.ctx ?? prior?.ctx ?? null),
      };
    });
    const newIds = panels.map((p: any) => p.id as number);
    let nextTree = detail.workspace.tree ?? null;
    if (detail.undone && detail.workspace.tree !== undefined) {
      nextTree = detail.workspace.tree ? structuredClone(detail.workspace.tree) : null;
    } else if (!nextTree && prevView?.tree && allSurvivedFromPrev && (detail.workspace.layout ?? prevView.layout) === prevView.layout) {
      nextTree = prune(mapIds(prevView.tree, idMap), newIds);
    }
    const workspace = {
      ...detail.workspace,
      panels,
      tree: nextTree,
      ...(detail.workspace.windows ?? prevView?.windows ? { windows: detail.workspace.windows ?? prevView?.windows } : {}),
    };
    try {
      const all = JSON.parse(localStorage.getItem("pbb.views") || "{}");
      if (all[detail.name]?.version !== workspace.version) throw new Error("conflict");
      all[detail.name] = workspace; localStorage.setItem("pbb.views", JSON.stringify(all));
    } catch { toast(t("Conflito de workspace; recarregue a janela", "Workspace conflict; reload the window")); return; }
    userViews[detail.name] = workspace;
    viewBaseline[detail.name] = structuredClone(workspace);
    if (detail.name === currentView) mgr.applyView(workspace);
    paintChrome();
    wsUndoBar?.remove(); wsUndoBar = null;
    if (!detail.undone && canUndoWorkspace(detail.name)) {
      const undoBtn = el("button", { class: "btn sm", onclick: async () => {
        undoBtn.disabled = true;
        try {
          const res = await undoWorkspacePatch(detail.name, workspace);
          if (res.ok && res.workspace) window.dispatchEvent(new CustomEvent("pbb:ask-edit-workspace", { detail: { name: detail.name, workspace: res.workspace, undone: true } }));
        } catch (err) { toast(String(err)); undoBtn.disabled = false; }
      } }, t("Desfazer", "Undo")) as HTMLButtonElement;
      wsUndoBar = el("div", { class: "note" }, t("Workspace atualizado", "Workspace updated"), " ", undoBtn, " ",
        el("button", { class: "btn sm", onclick: () => { wsUndoBar?.remove(); wsUndoBar = null; } }, "×"));
      document.getElementById("topbar")?.append(wsUndoBar);
    }
  });
  const checkedWorkspace = new Map<string, number>();
  let watchedWsCache: { at: number; ids: Set<string> } | null = null;
  let watchedWsFlight: Promise<Set<string>> | null = null;
  function watchedWorkspaceIds(): Promise<Set<string>> {
    if (watchedWsCache && Date.now() - watchedWsCache.at < 60_000) return Promise.resolve(watchedWsCache.ids);
    if (watchedWsFlight) return watchedWsFlight;
    watchedWsFlight = api<{ items?: { kind?: string; workspace_id?: string | null }[] }>("/api/ai/watch/schedules")
      .then((res) => {
        const ids = new Set<string>();
        for (const it of res?.items ?? []) {
          if (it?.kind === "workspace_check" && it.workspace_id) ids.add(String(it.workspace_id));
        }
        watchedWsCache = { at: Date.now(), ids };
        return ids;
      })
      .catch(() => {
        const ids = new Set<string>();
        watchedWsCache = { at: Date.now(), ids };
        return ids;
      })
      .finally(() => { watchedWsFlight = null; });
    return watchedWsFlight;
  }
  function checkWorkspace(name: string) {
    const id = wsSlug(String((userViews[name] as Partial<Workspace> | undefined)?.id ?? name));
    if (!id || !/^[A-Za-z0-9._-]{1,64}$/.test(id) || Date.now() - (checkedWorkspace.get(id) ?? 0) < 60000) return;
    checkedWorkspace.set(id, Date.now());
    void watchedWorkspaceIds().then((ids) => {
      if (!ids.has(id) || currentView !== name) return;
      return api(`/api/ai/watch/workspace/${encodeURIComponent(id)}/diff`).then((d: any) => {
        if (!d?.has_changes || currentView !== name) return;
        const notice = el("div", { class: "note" }, t("Mudanças desde a última visita", "Changes since last visit"), " ",
          el("button", { class: "btn sm", onclick: () => mgr.run("WATCH SCHED") }, t("Detalhes", "Details")), " ",
          el("button", { class: "btn sm", onclick: () => notice.remove() }, "×"));
        document.getElementById("topbar")?.append(notice);
      });
    }).catch(() => {});
  }

  /** Store the current workspace's panels, layout and tree under its name (built-ins: as an override when edited).
   *  keepCopy: on the first (legacy) store, live panels that differ from the saved entry go to a new workspace. */
  function storeCurrent(keepCopy = true): boolean {
    if (solo) return true;
    const snap = mgr.snapshot();
    if (legacyLive) {
      endLegacy();
      const saved = userViews[currentView];
      const same = currentView in VIEWS ? sameAsTemplate(currentView, snap) : !saved || JSON.stringify(saved) === JSON.stringify(snap);
      if (currentView in VIEWS || saved) {
        if (!same && keepCopy) {
          const name = nextWorkspaceName();
          userViews[name] = snap;
          persistViews();
          toast(t(`Painéis abertos guardados como “${name}”; “${wsLabel(currentView)}” ficou como estava salvo`,
                  `Open panels kept as “${name}”; “${wsLabel(currentView)}” stays as saved`));
        }
        return true;
      }
    }
    if (sameAsTemplate(currentView, snap)) delete userViews[currentView];
    else userViews[currentView] = snap;
    return persistViews();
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
    if (keepCurrent && name !== currentView && !storeCurrent()) return;
    closeGallery();
    ensureTab(name);
    currentView = name;
    save("pbb.view", name);
    mgr.applyView(oneScreen(name, v));
    checkWorkspace(name);
    paintChrome();
  }

  // WSL (template library) opens a ready workspace from inside a panel.
  window.addEventListener("pbb:workspace", (e) => {
    const name = (e as CustomEvent<string>).detail;
    if (!name) return;
    if (solo) return toast(t("Abra workspaces na janela principal", "Open workspaces from the main window"));
    openWorkspace(name);
  });

  // ---- AF-4 (aiscreen-ui): ASK builds whole workspaces (functions/ai.ts ASK_WORKSPACE_EVENT, docs/ai-screens.md §1).
  // ASK sends the parsed panels; this stores them as a user workspace under a free name and adds its tab WITHOUT
  // switching to it (switching disposes the ASK panel mid-answer). op "find": the result for a workspace already
  // stored under `name` (a replayed answer). Undo asks first when the workspace's panels changed since.
  window.addEventListener("pbb:ask-workspace", (e) => {
    type WsPanel = ViewDef["panels"][number];
    type WsTree = NonNullable<ViewDef["tree"]>;
    const d = (e as CustomEvent).detail as { op: "create" | "find"; name: string; layout: string; skipped: string[];
                                              panels: { command: string; ctx: WsPanel["ctx"]; group: string | null }[]; handled?: boolean; result?: unknown };
    if (solo) return;                                   // popped-out window: ASK offers a button and says where
    d.handled = true;
    const panels: WsPanel[] = (d.panels ?? []).filter((x) => x.ctx?.fn).slice(0, 8).map((x, i) => ({
      id: i + 1, group: (x.group && /^[A-F]$/.test(x.group) ? x.group : null) as WsPanel["group"], pinned: false,
      ctx: { fn: x.ctx!.fn, security: x.ctx!.security, tails: [...(x.ctx!.tails ?? [])] }, back: [] }));
    const n = panels.length;
    // layout: auto = the arrangement recipes use for that count; a preset that does not fit the count falls back to it
    const fits = d.layout === "cols" ? n >= 2 && n <= 4 : d.layout === "1p2" ? n === 3 : d.layout === "2x2" ? n === 4 : false;
    const row = (ids: number[]): WsTree => (ids.length === 1 ? { t: "leaf", id: ids[0] }
      : { t: "split", dir: "row", r: 1 / ids.length, a: { t: "leaf", id: ids[0] }, b: row(ids.slice(1)) });
    const view: ViewDef = !fits ? { layout: n === 3 ? "1p2" : n === 4 ? "2x2" : "auto", panels }
      : d.layout === "cols" ? (n === 3 ? { layout: "3x1", panels } : { layout: "auto", panels, tree: row(panels.map((p) => p.id)) })
      : { layout: d.layout as ViewDef["layout"], panels };
    const sig = (v: ViewDef) => JSON.stringify(v.panels.map((p) => [p.group, p.ctx?.fn, p.ctx?.security ?? null, p.ctx?.tails ?? []]));
    const result = (name: string) => ({
      name, created: n, skipped: [] as string[],
      exists: () => name in userViews,
      open: () => { if (name in userViews) openWorkspace(name); },
      undo: (): boolean => {
        if (!(name in userViews)) return true;
        const now = name === currentView ? mgr.snapshot() : userViews[name];
        if (sig(now) !== sig(view) && !confirm(t(`O workspace “${name}” mudou desde que o ASK o criou. Excluir mesmo assim?`,
                                                 `The workspace “${name}” has changed since ASK created it. Delete it anyway?`))) return false;
        const next = neighbour(name);
        delete userViews[name];
        persistViews();
        openTabs = openTabs.filter((x) => x !== name);
        saveTabs();
        if (name === currentView) openWorkspace(wsExists(next) ? next : "Main", false);
        else paintChrome();
        return true;
      },
    });
    if (d.op === "find") { d.result = d.name in userViews && !(d.name in VIEWS) ? result(d.name) : null; return; }
    if (!n) { d.result = { ...result(""), created: 0 }; return; }
    const base = String(d.name ?? "").trim().slice(0, 40) || "ASK";
    let name = base;
    for (let k = 2; wsExists(name); k++) name = `${base} ${k}`;
    userViews[name] = structuredClone(view);
    persistViews();
    ensureTab(name);
    paintChrome();
    d.result = result(name);
  });
  // ---- end AF-4

  function nextWorkspaceName(): string {
    const taken = new Set(workspaces().map((w) => w.name));
    for (let n = 1; ; n++) if (!taken.has(`Workspace ${n}`)) return `Workspace ${n}`;
  }

  function newWorkspace() {
    newScreen(null);
  }

  // ---- One screen per tab (2026-12-12, user request: "exactly as the terminal"). Each workspace tab holds one panel, filling
  // the window under the tab strip; `+`, Ctrl+T and "open in a new panel" open a new tab, a window of its own is a Launchpad
  // component, and closing the screen closes its tab. A workspace saved with several panels opens as one tab per panel.
  // The tabs + made (pbb.screens) are dropped when closed; the user's named workspaces stay saved.
  function dropScreen(name: string) {
    if (!screens.has(name) || name in VIEWS || openTabs.includes(name)) return;
    screens.delete(name);
    delete userViews[name];
    persistViews();
    saveScreens();
  }
  const oneView = (ctx: Ctx | null, from?: ViewDef["panels"][number], windows?: ViewDef["windows"]): ViewDef => ({
    layout: "1", tree: null, ...(windows ? { windows } : {}),
    panels: [{ ...(from ?? {}), id: 1, group: from?.group ?? null, pinned: from?.pinned ?? false, ctx, back: [], float: undefined, z: undefined, detached: undefined }],
  });
  /** `v` as one screen: its other panels become tabs of their own, right after it. */
  function oneScreen(name: string, v: ViewDef): ViewDef {
    if (solo) return v;
    if (!v.panels.length) return oneView(null, undefined, v.windows);
    if (v.panels.length === 1) return v;
    const [first, ...rest] = v.panels;
    let after = name;
    for (const s of rest) {
      if (!s.ctx) continue;
      const n = nextWorkspaceName();
      userViews[n] = oneView(s.ctx, s);
      screens.add(n);
      ensureTab(n, after);
      after = n;
    }
    const one = oneView(first!.ctx, first, v.windows);
    userViews[name] = one;
    persistViews();
    saveScreens();
    return one;
  }
  function newScreen(ctx: Ctx | null) {
    if (solo || !storeCurrent()) return;
    const name = nextWorkspaceName();
    userViews[name] = oneView(ctx);
    screens.add(name);
    persistViews();
    saveScreens();
    openTabs = [...openTabs.filter((n) => n !== name), name]; // + adds at the end, as on the terminal
    saveTabs();
    openWorkspace(name, false);
    if (!ctx) setTimeout(() => mgr.active?.openCmd(), 0);
  }

  // Workspace templates by task (wstemplates.ts, shell/tplmenu.ts): the `+` menu, the gallery cards and the TEMPLATE / TPL
  // command build a NEW workspace of linked panels; the open one is stored as it is first and never overwritten.
  // The popup and its code (shell/tplmenu.ts, wstemplates.ts) are a lazy chunk, created on the first use.
  const tplHost: TemplateHost = {
    solo: !!solo,
    taken: () => new Set(workspaces().map((w) => w.name)),
    create: (name, view) => {
      storeCurrent();
      userViews[name] = view;
      persistViews();
      openWorkspace(name, false);
    },
    newEmpty: newWorkspace,
    activeSecurity: () => mgr.navInfo()?.security ?? undefined,
    askAi: (request) => shellHost.ai?.(request),
  };
  let tplLoaded: Promise<Templates> | null = null;
  const tplLazy = (): Promise<Templates> => (tplLoaded ??= import("./shell/tplmenu").then((m) => m.createTemplates(tplHost)));
  const tplApi: Templates = {
    openMenu: (anchor, opts) => void tplLazy().then((x) => x.openMenu(anchor, opts)),
    open: (key) => void tplLazy().then((x) => x.open(key)),
    command: (args) => void tplLazy().then((x) => x.command(args)),
  };
  window.addEventListener("pbb:template", (e) => tplApi.command((e as CustomEvent<string[]>).detail ?? []));

  /** The name typed (`typed`, from the tab's in-place editor) or asked in a prompt; confirms replacing another workspace. */
  function askName(title: string, initial: string, typed?: string): string | null {
    const name = (typed ?? prompt(title, initial))?.trim();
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
    persistViews();
    replaceTab(currentView, name);
    currentView = name;
    save("pbb.view", name);
    toast(t(`Workspace “${name}” salvo`, `Workspace “${name}” saved`));
    paintChrome();
  }

  function renameWorkspace(to?: string) {
    if (currentView in VIEWS) return;
    const name = askName(t("Novo nome do workspace:", "New workspace name:"), currentView, to);
    if (!name || name === currentView) return paintChrome();
    endLegacy();
    delete userViews[currentView];
    userViews[name] = mgr.snapshot();
    persistViews();
    replaceTab(currentView, name);
    currentView = name;
    save("pbb.view", name);
    paintChrome();
  }

  /** A copy of the current workspace as it is now (its live panels), opened in a new tab next to it. */
  function duplicateWorkspace() {
    if (solo) return;
    const snap = mgr.snapshot();
    storeCurrent();
    const base = `${wsLabel(currentView)} (${t("cópia", "copy")})`;
    let name = base;
    for (let n = 2; name in VIEWS || name in userViews; n++) name = `${base} ${n}`;
    userViews[name] = snap;
    persistViews();
    openWorkspace(name, false);
    toast(t(`“${name}” criado`, `“${name}” created`));
  }

  function deleteWorkspace() {
    if (currentView in VIEWS) return;
    if (!confirm(t(`Excluir o workspace “${currentView}”?`, `Delete the workspace “${currentView}”?`))) return;
    const gone = currentView;
    const next = openTabs.length > 1 ? neighbour(gone) : "Main";
    delete userViews[gone];
    persistViews();
    openTabs = openTabs.filter((n) => n !== gone);
    saveTabs();
    openWorkspace(wsExists(next) ? next : "Main", false);
  }

  if (!solo) {
    mgr.host = {
      newScreen,
      launchpad: (ctx) => openComponent(ctxToCommand(ctx)),
      closeScreen: () => (openTabs.length > 1 ? closeTab(currentView) : mgr.active?.showEmpty()),
    };
    // the open workspace as it was left: one screen
    if (mgr.panels.length !== 1) mgr.applyView(oneScreen(currentView, mgr.snapshot()));
  }

  function restoreWorkspace() {
    if (!(currentView in VIEWS)) return;
    delete userViews[currentView];
    persistViews();
    openWorkspace(currentView, false);
    toast(t("Workspace restaurado ao padrão", "Workspace restored to its default"));
  }

  // ------------------------------------------------------------- Launchpad: the Launcher and its component windows are
  // windows of their own (launcher.ts, lpwindows.ts); this window only opens them. A command from any window (panels.ts run).
  window.addEventListener("pbb:launchpad", (e) => {
    const c = ((e as CustomEvent<LpCommand | null>).detail ?? { act: "open" }) as LpCommand;
    if (c.act === "close") return closeLauncher();
    if (c.act === "component") return openComponent(c.cmd);
    void openLauncher().then((ok) => { if (!ok) toast(popupBlocked()); });
  });
  const popupBlocked = () => t("Não foi possível abrir a janela (pop-ups bloqueados?)", "Could not open the window (pop-ups blocked?)");

  /** BLP: the command (null: the active panel's function) as a component — a window of its own, beside this one. */
  function openComponent(cmd: string | null) {
    const ctx = mgr.componentCtx(cmd);
    if (!ctx) {
      if (cmd) return toast(t(`“${cmd}” não abre em uma janela`, `“${cmd}” does not open in a window`));
      return void openLauncher().then((ok) => { if (!ok) toast(popupBlocked()); });
    }
    const from = cmd ? {} : mgr.active?.s.group ? { group: mgr.active.s.group } : {};
    void openLpWindow(newComponent(ctx, [], screenArea(), from)).then((ok) => { if (!ok) toast(popupBlocked()); });
  }

  /** The Launcher instead of this window: it opens and this one leaves the screen (minimised). */
  function collapseToLauncher() {
    void openLauncher().then((ok) => (ok ? minimizeThisWindow() : toast(popupBlocked())));
  }

  /** A component's name on the taskbar: "FIRS First Word", "CHART PETR4 BZ Equity". */
  function componentTitle() {
    const ctx = mgr.panels[0]?.s.ctx, def = ctx ? registry.get(ctx.fn) : undefined;
    return ctx ? `${ctx.fn} ${ctx.security ? secLabel(ctx.security) : def ? t(...def.title) : ""}`.trim() : "Launchpad";
  }

  /** A component window: no terminal rows; the panel's title row moves the window and carries its buttons. */
  function componentWindow() {
    document.body.classList.add("lpwin");
    const panel = mgr.panels[0];
    const focus = () => document.body.classList.toggle("win-focus", document.hasFocus());
    for (const ev of ["focus", "blur"]) window.addEventListener(ev, focus);
    focus();
    if (!isTauri) return;
    panel.titleEl.setAttribute("data-tauri-drag-region", "deep");
    // drag.js stops a mousedown on the title row before any document listener sees it: close menus and pickers here.
    panel.titleEl.addEventListener("mousedown", (e) => {
      if ((e.target as Element).closest("button, [role='button'], input")) return;
      closeMenu();
      document.body.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
      (document.activeElement as HTMLElement | null)?.blur?.();
    }, true);
    void trackComponent(solo!, () => !mgr.locked && !load<boolean>(LP_LOCK_KEY, false) && lpDockOn()).catch((e) => console.warn("component window:", e));
    void import("@tauri-apps/api/window").then(async ({ getCurrentWindow }) => {
      const w = getCurrentWindow();
      const sync = async () => {
        mgr.winMaxed = await w.isMaximized();
        document.body.classList.toggle("win-max", mgr.winMaxed);
        panel.paintMaxIcon();
      };
      void sync();
      await w.onResized(() => void sync());
      // Closed by the user (×, Alt+F4): its panel is not brought back by the Launcher's next start.
      await w.onCloseRequested(() => dropComponent(solo!));
    }).catch((e) => console.warn("component window:", e));
  }

  // H1: the app opens on HOME, the first tab, unless Settings → Workspace says to reopen the last workspace. Opening it
  // stores the live panels of the workspace the app closed on under that workspace's name, as any switch does.
  if (!solo && settings.startOn !== "last") {
    if (currentView !== "Home") openWorkspace("Home");
    const at = openTabs.indexOf("Home");
    if (at > 0) { openTabs.splice(at, 1); openTabs.unshift("Home"); saveTabs(); }
  }

  // ------------------------------------------------------------- top bar, search, gallery
  window.addEventListener("pbb:gallery", (e) => showGallery((e as CustomEvent<GalleryAsk | null>).detail ?? {}));  // the Related Functions Menu's links
  const showGallery = (ask: GalleryAsk = {}) => void import("./shell/gallery").then((m) => {
    gallery = m;
    m.openGallery({
      run: (cmd, opts) => (opts?.newPanel ? mgr.runInNewPanel(cmd) : mgr.run(cmd)),
      activeSecurity: () => ask.sec ?? mgr.navInfo()?.security ?? undefined,
      target: galleryTarget,
      ...(solo ? {} : { openTemplate: (key: string) => tplApi.open(key), openWorkspace: (name: string) => openWorkspace(name) }),
    }, { cat: ask.cat, needsSec: ask.needsSec });
  });
  /** Where a card of the Function Menu opens: the active panel, the window used last, this window. */
  function galleryTarget(): string {
    const n = mgr.navInfo();
    const what = n?.fn ? ` (${n.security && n.takesSecurity ? `${secLabel(n.security)} ` : ""}${n.fn})` : "";
    if (solo) return t("nesta janela", "in this window") + what;
    if (mgr.winMode) return n ? t("na janela usada por último", "in the window used last") + what : t("em uma nova janela", "in a new window");
    return mgr.active ? `${t("no painel", "in panel")} ${mgr.active.s.id}${what}` : t("em um novo painel", "in a new panel");
  }

  let alertCount = 0, saltCount = 0; // unseen ALRT / SALT items (badges below)
  const isAdmin = () => !!session?.signed_in && session.role === "admin";

  function userItems(): MenuItem[] {
    return [
      ...(session?.signed_in ? [{ label: session.display_name || session.username || "", disabled: true, run: () => {} }] : []),
      { label: t("Fontes e tema (FONTS)", "Fonts and theme (FONTS)"), run: () => mgr.run("FONTS"), sep: !!session?.signed_in },
      { label: t("Fontes de dados (SOURCES)", "Data sources (SOURCES)"), run: () => mgr.run("SOURCES") },
      { label: t("Estado do worker (STATUS)", "Worker status (STATUS)"), run: () => mgr.run("STATUS") },
      { label: t("Ajuda (HELP)", "Help (HELP)"), run: () => mgr.help() },
      ...(isAdmin() ? [{ label: t("Usuários e chaves (USERS)", "Users and keys (USERS)"), run: () => mgr.run("USERS"), sep: true }] : []),
      ...syncMenuItems(),
      ...accountMenuItems(),
    ];
  }

  /** The active panel's controls in the navigation row (topbar.ts). */
  function navAct(act: NavAct, anchor: HTMLElement) {
    const p = mgr.active;
    if (act === "message") {
      if (registry.has("IB")) return mgr.run("IB");
      return openMenu(anchor, [
        { label: `${t("Fatos relevantes / 8-K das suas listas", "Material facts / 8-Ks for your lists")} (ALRT)${alertCount ? ` · ${alertCount}` : ""}`, run: () => mgr.run("ALRT NL") },
        { label: `${t("Alertas de preço e notícia", "Price and news alerts")} (SALT)${saltCount ? ` · ${saltCount}` : ""}`, run: () => mgr.run("SALT") },
      ], { plain: true, alignRight: true });
    }
    if (act === "help") {
      const fn = p?.s.ctx?.fn ?? mgr.navInfo()?.fn ?? undefined;
      return openMenu(anchor, [
        ...(fn ? [{ label: t(`Ajuda de ${fn} (F1)`, `Help on ${fn} (F1)`), run: () => (mgr.winMode ? mgr.act("help") : mgr.help()) }] : []),
        { label: t("Índice da ajuda (HELP)", "Help index (HELP)"), run: () => mgr.run("HELP") },
        { label: t("Atalhos de teclado (?)", "Keyboard shortcuts (?)"), run: () => openShortcuts(fn) },
        { label: t("Menu de Funções", "Function Menu"), run: () => showGallery(), sep: true },
      ], { plain: true, alignRight: true });
    }
    if (mgr.winMode) return mgr.act(act); // the bar: the window used last opens its own menus
    if (!p) return;
    if (act === "back") return p.goBack();
    if (act === "fwd") return p.goForward();
    if (act === "fn") return p.pickFn(anchor);
    if (act === "related") return p.openRelatedMenu(anchor);
    if (act === "popout") return void mgr.popOut(p);
    openMenu(anchor, p.securityItems(anchor), { plain: true });
  }

  /** ≡ Options: the active panel's own items (topbar.ts adds the workspaces, windows, Launchpad, notices, settings and
   *  account). */
  const optionsItems = (): MenuItem[] => mgr.activePanelOptions().map((it, i) =>
    (i === 0 && mgr.active ? { ...it, head: `${t("PAINEL", "PANEL")} ${mgr.active.s.id}${it.head ? ` · ${it.head}` : ""}` } : it));

  const shellHost: TopbarHost = {
    solo: !!solo,
    workspaces,
    current: () => currentView,
    openWorkspace: (name) => openWorkspace(name),
    newWorkspace,
    saveWorkspaceAs,
    renameWorkspace,
    duplicateWorkspace,
    deleteWorkspace,
    restoreWorkspace,
    setLayout: (l) => mgr.setLayout(l),
    setSnap: (on) => mgr.setSnap(on),
    cascade: () => mgr.cascade(),
    newPanel: (where) => void mgr.addPanel(where),
    run: (cmd) => mgr.run(cmd),
    openGallery: () => showGallery(),
    userItems,
    userName: () => (session?.signed_in ? session.display_name || session.username || null : null),
    activeCommand: () => {
      const ctx = mgr.active?.s.ctx ?? mgr.componentCtx(null);
      return ctx ? ctxToCommand(ctx) : null;
    },
    winMode: () => mgr.winMode,
    setWinMode: (on) => void mgr.setWinMode(on).then(() => paintChrome()),
    notices: () => ({ alrt: alertCount, salt: saltCount }),
    openSettings: () => openSettings({ fn: "GERAL", tails: [] }, (c) => mgr.run(c)),
    nav: () => mgr.navInfo(),
    navAct,
    optionsItems,
    launchpad: (cmd) => mgr.run(cmd),
    collapse: collapseToLauncher,
    // ✦ IA: with no key connected, the "Conectar IA" dialog; else ASK (a panel already on ASK takes the question,
    // handed over through sessionStorage the way the search does).
    ai: (q) => {
      const ask = () => {
        if (q) { try { sessionStorage.setItem("pbb.ask.pending", q); } catch { /* storage blocked: ASK opens without it */ } }
        mgr.run("ASK", mgr.panels.find((p) => p.s.ctx?.fn === "ASK" && !p.root.hidden) ?? mgr.active);
      };
      if (aiReady === false) openAiConnect({ onDone: () => { void refreshAi().then(ask); } });
      else ask();
    },
    aiReady: () => aiReady,
  };
  /** Whether an AI key is connected (null until the worker answered); the ✦ IA button shows it. */
  let aiReady: boolean | null = null;
  async function refreshAi() {
    try { aiReady = !!(await api<{ key?: boolean }>("/api/ai/status")).key; } catch { aiReady = null; }
    topbar.paint();
  }
  addEventListener(AI_CONNECTED, () => void refreshAi());
  /** Tab menu › Watch workspace: a daily check of this workspace (aiwatch.py workspace_check; no AI, no cost) on its securities. */
  async function watchWorkspace() {
    const snap = mgr.snapshot();
    const id = wsSlug(String((userViews[currentView] as Partial<Workspace> | undefined)?.id ?? currentView));
    const name = wsLabel(currentView);
    const tickers = [...new Set(snap.panels.map((p) => p.ctx?.security).filter((s): s is string => !!s))];
    const commands = snap.panels.flatMap((p) => (p.ctx ? [ctxToCommand(p.ctx)] : [])).slice(0, 12);
    if (!id) return toast(t("Renomeie o workspace com letras ou números para vigiá-lo", "Rename the workspace with letters or digits to watch it"));
    try {
      if ((await watchedWorkspaceIds()).has(id)) {
        toast(t(`“${name}” já é vigiado`, `“${name}” is already watched`));
        return mgr.runInNewPanel("WATCH SCHED");
      }
      await apiPost("/api/ai/watch/schedules", { kind: "workspace_check", cadence: { type: "daily", time: "08:00" }, enabled: true,
        workspace_id: id, workspace_name: name.slice(0, 80), tickers, panel_commands: commands, summarize: false });
      watchedWsCache = null;
      actionToast(t(`“${name}” será verificado todo dia às 08:00`, `“${name}” will be checked every day at 08:00`), t("Ver", "Open"), () => mgr.runInNewPanel("WATCH SCHED"));
    } catch (e) {
      // the form shows what is missing (no securities, the watcher off…)
      toast(`${t("Não foi possível vigiar", "Could not watch")}: ${e instanceof Error ? e.message : String(e)}`, 6000);
      mgr.runInNewPanel("WATCH SCHED");
    }
  }

  /** Tab menu › Open in Launchpad windows: the workspace's panels as components of their own. */
  async function workspaceInWindows() {
    let n = 0;
    const others: { x: number; y: number; w: number; h: number }[] = [];
    for (const p of mgr.snapshot().panels) {
      if (!p.ctx || SETTINGS_FNS.has(p.ctx.fn)) continue;
      const win = newComponent({ ...p.ctx, tails: [...p.ctx.tails] }, others, screenArea(), { group: p.group });
      if (!(await openLpWindow(win))) { toast(popupBlocked()); break; }
      others.push(win.rect);
      n++;
    }
    if (n) toast(t(`${n} painéis abertos em janelas do Launchpad`, `${n} panels opened as Launchpad windows`));
  }

  const topbar = createTopbar(shellHost);
  // The command row: a row of #app, under the workspace tabs (plain browser) or under the window title bar that holds
  // them (Tauri).
  document.getElementById("topbar")!.append(topbar.root);
  const cmd = topbar.input;
  // Favourite commands (speed keys) at the right of the command row; Settings › General hides them.
  if (!solo) topbar.root.querySelector(".tb-cmd-row")?.append(favoritesBar(() => shellHost.activeCommand(), (c) => mgr.run(c)));
  // Workspace tabs: the main window only (popped-out panels and the settings window have none). The shell's controls
  // (pills, settings, layout, functions, history, clock, notices, language, theme, account) sit at the strip's right
  // end; a popped-out window keeps them at the right of its command row.
  const wsTabs = solo ? null : createWsTabs({ ...shellHost, tabs: () => openTabs, setTabs, closeTab, watchWorkspace, openInWindows: workspaceInWindows }, topbar.right, topbar.cmd);
  if (!solo) checkWorkspace(currentView);
  const tabsRow = document.getElementById("wstabs");
  if (wsTabs && !mountTitlebarContent(wsTabs.root)) tabsRow?.append(wsTabs.root);
  else tabsRow?.remove();

  if (!solo) void refreshAi();
  // Boot focus before the search is wired, so the dropdown does not pop open at launch.
  cmd.focus();
  installCommandError(cmd, (c) => mgr.run(c));
  const openSearch = installSearch(cmd, {
    run: (c) => mgr.run(c),
    openGallery: () => showGallery(),
    // search.ts has put the question in sessionStorage; ASK reads it on render. A panel already on ASK takes it.
    ask: () => mgr.run("ASK", mgr.panels.find((p) => p.s.ctx?.fn === "ASK" && !p.root.hidden) ?? mgr.active),
    leave: () => mgr.active?.bodyEl.focus(),
  });
  startMarkets();
  subscribeMarkets(() => paintStatus());
  if (!solo) {
    mountUpdateBanner();
    // onboarding.ts is a lazy chunk (not needed for the first paint); it keeps the host for HELP's openOnboarding() too.
    void import("./onboarding").then((m) => m.maybeShowOnboarding({ openWorkspace: (name) => openWorkspace(name), run: (cmd) => mgr.run(cmd) }));
    // Personal data in the account (cloud.ts, lazy): banner when another computer's data arrived or both changed.
    void import("./cloud").then((m) => m.watchCloud((cmd) => mgr.run(cmd))).catch(() => undefined);
  }

  // Empty workspace (zero panels): centred instructions and a few starting points (after the reference's empty state).
  mgr.emptyView = () => el("div", { class: "ws-empty" },
    el("div", { class: "ws-empty-in" },
      el("h2", {}, t("Seu workspace está vazio", "Your workspace is empty")),
      el("p", {}, t("Use a busca acima para adicionar painéis como gráficos, análises e chat com IA.",
                    "Use the search above to add panels such as charts, analytics and AI chat.")),
      el("p", { class: "ws-hint" }, t("Pressione ", "Press "), el("kbd", {}, "Ctrl K"), t(" para buscar rapidamente", " to search quickly")),
      el("div", { class: "ws-ex" },
        ...["PETR4 CHART", "W", "ASK"].map((c) => el("button", { type: "button", class: "btn ws-btn", onclick: () => mgr.run(c) }, c)),
        el("button", { type: "button", class: "btn primary ws-btn", onclick: () => showGallery() }, t("Menu de Funções", "Function Menu")))));
  mgr.paintEmpty();

  // Title bar menu (≡ in the Tauri title bar): the active panel's options and the app-level actions.
  setTitlebarMenu(() => document.body.classList.contains("login-open") ? [] : [
    ...(mgr.active ? mgr.active.optionItems().map((it, i) => (i === 0 ? { ...it, head: `${t("PAINEL", "PANEL")} ${mgr.active!.s.id} · ${it.head ?? ""}` } : it)) : []),
    ...(solo ? [] : [
      { label: t("Nova aba (Ctrl+T)", "New tab (Ctrl+T)"), run: () => void mgr.addPanel("grid"), sep: !!mgr.active, head: t("APLICATIVO", "APP") },
      { label: t("Reabrir último painel fechado (Ctrl+Shift+T)", "Reopen last closed panel (Ctrl+Shift+T)"), disabled: !mgr.closedCount, run: () => fxReopen(mgr) },
      { label: t("Desfazer layout (Ctrl+Z)", "Undo layout (Ctrl+Z)"), disabled: !mgr.canUndoLayout, run: () => fxUndo(mgr) },
      { label: t("Refazer layout (Ctrl+Shift+Z)", "Redo layout (Ctrl+Shift+Z)"), disabled: !mgr.canRedoLayout, run: () => fxRedo(mgr) },
      { label: t("Salvar workspace como…", "Save workspace as…"), run: saveWorkspaceAs },
    ]),
    ...userItems().filter((it) => !it.disabled).map((it, i) => (i === 0 ? { ...it, sep: !solo } : it)),
  ]);

  function paintChrome() {
    if (!chromeBuilt) return;  // the final paintChrome() of this module paints once everything exists
    topbar.paint();
    wsTabs?.paint();
    const panel = mgr.active?.s.ctx ? `${mgr.active.s.ctx.security ? `${mgr.active.s.ctx.security} ` : ""}${mgr.active.s.ctx.fn}` : "";
    if (solo && panel) document.title = lpWindow ? componentTitle() : `${panel} — PersonalBB`;
    setTitlebarLabel(solo ? panel : workspaces().find((w) => w.name === currentView)?.label ?? currentView);
    paintStatus();
  }

  // Unread filing alerts (ALRT) for the W lists, polled every 60 s; the main window only (status bar badge and bell).
  if (!solo) startAlertBadge((n) => { alertCount = n; paintStatus(); topbar.paint(); });
  if (!solo) startSeen(); // "last seen" heartbeat for HOME's alerts card (homeseen.ts)
  // Triggered price/news alerts (SALT) not yet seen.
  if (!solo) startSaltBadge((n) => { saltCount = n; paintStatus(); topbar.paint(); });
  if (!solo) startBriefNotice(); // BRIEF: notice when the scheduled morning brief is ready (only with Alerts ▾ → Notify on)
  // Scrolling quotes and top headlines over the footer, and breaking-news notices (score 5); a clicked notice
  // (ALRT, SALT or news) runs its command here.
  if (!solo) {
    mountRibbon(statusbar, (c) => mgr.run(c));
    addEventListener(NOTIFY_OPEN, (e) => mgr.run((e as CustomEvent<string>).detail));
  }

  /** Slim footer: worker state, quiet market status pills (● B3 ● NYSE), ALRT/SALT badges, active panel/windows, shortcuts, time. */
  function paintStatus() {
    const now = new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR", {
      timeZone: settings.tz, hour: "2-digit", minute: "2-digit", day: "2-digit", month: "2-digit",
    }).format(new Date());
    const states = statusMarkets();
    const mkts = states.length
      ? el("span", { class: "sb-mkts" }, ...states.map((m) =>
        el("span", { class: `sb-mkt ${m.open ? "open" : "closed"}`, title: marketTitle(m) }, el("i", { "aria-hidden": "true" }), m.market)))
      : null;
    fill(statusbar,
      workerState(),
      mkts,
      health.universe ? el("span", {}, t("cadastro CVM: ", "CVM registry: ") + health.universe.tickers) : null,
      el("span", {}, mgr.winMode
        ? t(`janelas independentes · ${mgr.windowCount} abertas`, `independent windows · ${mgr.windowCount} open`)
        : mgr.active ? `${t("painel", "panel")} ${mgr.active.s.id}` : t("sem painéis", "no panels")),
      alertCount ? el("span", { class: "alrt-badge", title: t("Novos fatos relevantes / 8-K das suas listas — clique para ver", "New material facts / 8-Ks for your lists — click to view"),
                                onclick: () => mgr.run("ALRT NL") }, `ALRT ${alertCount}`) : null,
      saltCount ? el("span", { class: "alrt-badge", title: t("Alertas de preço/notícia disparados e não vistos — clique para ver", "Price/news alerts triggered and not seen — click to view"),
                               onclick: () => mgr.run("SALT") }, `SALT ${saltCount}`) : null,
      el("span", { class: "sp sc-hint" },
        // the charts' attribution (their own TradingView logo is off: charts.ts); the notice is in HELP → Credits
        el("a", { class: "sb-tv", href: "https://www.tradingview.com/", target: "_blank", rel: "noopener",
                  title: "TradingView Lightweight Charts™ — Copyright © TradingView, Inc. · HELP → " + t("Créditos", "Credits") }, t("Gráficos por TradingView", "Charts by TradingView")),
        el("button", { type: "button", class: "sc-link", title: t("Lista de todos os atalhos (?)", "List of all shortcuts (?)"), onclick: () => openShortcuts(mgr.active?.s.ctx?.fn) },
          el("kbd", {}, "?"), " ", t("Atalhos", "Shortcuts"))),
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

  /** Worker dot: /api/health (polled) and the outcome of the panels' own requests over the last minute (api.ts
   *  linkHealth) — green live, amber slow/errors, red unreachable; back to green after a few good answers. */
  function workerState() {
    const link = linkHealth();
    const [cls, text, tip] = !health.ok || link.state === "down"
      ? ["bad", health.ok ? t("worker inacessível", "worker unreachable") : t("worker offline — exibindo cache do navegador", "worker offline"),
         t("O serviço de dados não responde", "The data service does not answer")]
      : link.state === "degraded"
        ? ["warn", `worker · ${t("lento/erros", "slow/errors")}`,
           t(`${link.failures} falha(s) ou resposta(s) lenta(s) no último minuto`, `${link.failures} failure(s) or slow answer(s) in the last minute`)]
        : ["ok", `worker · ${health.mode}`, ""];
    return el("span", { title: tip || null }, el("span", { class: `dot ${cls}` }), text);
  }
  onLinkHealth((h) => {
    // Unreachable from the panels' requests: confirm with /api/health at once instead of waiting for the next poll.
    if (h === "down") void pollHealth();
    else paintStatus();
  });

  // ------------------------------------------------------------- global keys
  /** The yellow market-sector keys. After a ticker they add its sector (PETR4 <EQUITY>, IBOV <INDEX>, USDBRL <CURNCY>,
   *  BRENT <CMDTY>; Govt turns the line into BOND) and Enter runs it, a function may follow; on an empty command line they open
   *  that market's overview. Settings › General: the app's keys (default) or the terminal's (F2 Govt, F3 Corp, F5 M-Mkt, F9 Cmdty,
   *  F12 Port; the search stays on Ctrl+K and "/"). */
  const APP_KEYS: Record<string, [word: string, overview: string]> = {
    F8: ["EQUITY", "MOST"], F9: ["GOVT", "CURVE BR"], F10: ["INDEX", "WEI"], F11: ["CURNCY", "CROSS"], F12: ["CMDTY", "GLCO"],
  };
  const BBG_KEYS: Record<string, [word: string, overview: string]> = {
    F2: ["GOVT", "CURVE BR"], F3: ["", "DEB"], F5: ["", "SWAP"], F8: ["EQUITY", "MOST"], F9: ["CMDTY", "GLCO"], F10: ["INDEX", "WEI"], F11: ["CURNCY", "CROSS"], F12: ["", "PORT"],
  };
  const sectorKeys = () => (settings.yellowKeys === "bloomberg" ? BBG_KEYS : APP_KEYS);
  function yellowKey(key: string) {
    const [word, overview] = sectorKeys()[key];
    // The line being typed in: a panel's own command line (Terminal Classic), else the top bar's.
    const a = document.activeElement;
    const line = a instanceof HTMLInputElement && a.classList.contains("pcmd-in") ? a : lpWindow ? mgr.active?.cmdIn ?? cmd : cmd;
    const text = line.value.trim().toUpperCase();
    if (!text || !word) return mgr.run(overview); // Corp, M-Mkt and Port name no sector of a ticker here: always their screen
    const base = text.replace(/\s+(EQUITY|GOVT|CORP|INDEX|CURNCY|CMDTY|COMDTY|EQ|IDX|FX|CMD)$/, "");
    line.value = word === "GOVT" ? `${base.startsWith("BOND ") ? base : `BOND ${base}`} ` : `${base} ${word} `;
    line.focus();
    line.dispatchEvent(new Event("input", { bubbles: true }));
  }

  // Where typed commands go: a Launchpad component, and under Clássico the main window, type into the active panel's own
  // line (it shows while it is in use: shell/bbterm.css); otherwise the command line of the top bar.
  const panelLine = () => (lpWindow || (terminalFrames() && !solo && !mgr.winMode) ? mgr.active ?? mgr.panels[0] ?? null : null);
  document.addEventListener("keydown", (e) => {
    if (document.querySelector(".gal-overlay")) return; // the gallery owns the keyboard while open
    if (handleFavoriteKey(e, (c) => mgr.run(c))) return; // Ctrl+Shift+1…9: favourite commands
    const inField = e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement || e.target instanceof HTMLTextAreaElement
      || (e.target as HTMLElement | null)?.isContentEditable;
    if ((e.ctrlKey && e.key.toLowerCase() === "k") || (e.key === "F2" && !sectorKeys().F2) || (!inField && e.key === "/")) {
      e.preventDefault();
      if (panelLine()) {
        panelLine()!.openCmd(); // a component, or a Clássico panel: the panel's own command line
        mgr.active?.cmdIn.select();
      } else {
        cmd.focus();
        cmd.select();
        openSearch(); // #cmd may already have focus (no focus event): open the dropdown explicitly
      }
    } else if (e.key === "F1") {
      e.preventDefault();
      if (mgr.winMode) mgr.act("help"); else mgr.help();
    } else if (!inField && e.key === "?" && !e.ctrlKey && !e.altKey && !e.metaKey) {
      e.preventDefault();
      openShortcuts(mgr.active?.s.ctx?.fn);
    } else if (e.altKey && e.key === "ArrowLeft") {
      e.preventDefault();
      mgr.act("back");
    } else if (e.altKey && e.key === "ArrowRight") {
      e.preventDefault();
      mgr.act("fwd");
    } else if (e.ctrlKey && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "p") {
      e.preventDefault();
      mgr.act("print");
    } else if (!inField && !e.ctrlKey && !e.altKey && !e.metaKey && !e.shiftKey && (e.key === "PageDown" || e.key === "PageUp")) {
      // PAGE FWD / PAGE BACK: the screen's next page, else its body scrolls a page.
      if (mgr.active?.page(e.key === "PageDown" ? 1 : -1)) e.preventDefault();
    } else if (e.ctrlKey && !e.shiftKey && /^[1-9]$/.test(e.key)) {
      e.preventDefault();
      if (mgr.winMode) mgr.raiseWindow(Number(e.key) - 1); // the bar: bring that panel window to the front
      else mgr.activateIndex(Number(e.key) - 1);
    } else if (e.ctrlKey && e.shiftKey && e.key.toLowerCase() === "e") {
      e.preventDefault();
      mgr.act("export");
    } else if (e.ctrlKey && !e.altKey && !e.shiftKey && ["0", "=", "+", "-"].includes(e.key)) {
      // Ctrl+0 / Ctrl+= / Ctrl+-: the active panel's zoom (Ctrl+wheel over a panel does the same).
      e.preventDefault();
      mgr.active?.stepZoom(e.key === "0" ? 0 : e.key === "-" ? -1 : 1);
    } else if (sectorKeys()[e.key] && !e.ctrlKey && !e.altKey && !e.metaKey && !e.shiftKey) {
      e.preventDefault();
      yellowKey(e.key);
    } else if (e.ctrlKey && !e.altKey && !e.metaKey && e.key === "Tab" && !solo) {
      // Ctrl+Tab / Ctrl+Shift+Tab: next / previous workspace tab.
      e.preventDefault();
      cycleTab(e.shiftKey ? -1 : 1);
    } else if (e.ctrlKey && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "t" && !solo) {
      // Ctrl+T: new panel (splits the active one). Ctrl+Shift+T reopens the last closed panel (panelfx.ts).
      e.preventDefault();
      void mgr.addPanel("grid");
    } else if (e.ctrlKey && !e.altKey && e.shiftKey && e.key.toLowerCase() === "n" && !solo) {
      // Ctrl+Shift+N: new panel in its own window (was Ctrl+Shift+T before panelfx.ts).
      e.preventDefault();
      void mgr.addPanel("window");
    } else if (!inField && !e.ctrlKey && !e.altKey && !e.metaKey && /^[a-zA-Z]$/.test(e.key)) {
      // Typing anywhere starts a command, like a terminal (in a component, in its panel's own line).
      const p = panelLine();
      if (p) p.openCmd();
      else cmd.focus();
    }
  });

  setInterval(paintStatus, 30000);
  chromeBuilt = true;
  paintChrome();
}
