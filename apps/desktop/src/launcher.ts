// The Launcher (LP): a window of its own on the desktop (index.html?launcher=1) holding only the Launchpad bar
// (shell/lpbar.ts). It opens components — one panel in one window each (lpwindows.ts) — and keeps track of them:
//  * the open page's windows: where they are and what they show (each reports itself every 3 s over the channel; its panel
//    is in pbb.solo.<token>). Everything is kept as it changes (pbb.lp.session), so the Launcher and its windows come back
//    as they were at the next start (Tauri; a browser blocks windows nobody clicked for, so there it is a click away);
//  * views (pbb.lp.views): the windows of every page under a name. Opening a view replaces the windows; pages are sets of
//    windows of one view, one set on the screens at a time;
//  * tile, cascade, undo / redo, bring to front, minimise, close. A window the user moves, resizes or changes marks the view as
//    modified (title "*", the question before another view opens) and can be undone;
//  * Options also locks the view (its windows can no longer be moved, resized, closed or added to), exports / imports views as
//    files (another computer) and picks the view that opens at start.
// Closing the Launcher (×) leaves its windows open; "Exit Launchpad" closes them too and brings them back next time.
import { applyAppearance } from "./appearance";
import { isTauri } from "./api";
import { ctxToCommand, parse, registry } from "./command";
import { applyFonts } from "./fonts";
import { t } from "./format";
import { type Area, type LpPanel, type LpSession, type LpView, type LpWin, LpHistory, areaBelow, boxRect, cascadeRects, cleanSession, cleanViews, diffWins, firstPage,
         fitIn, freshTokens, isLpToken, newLpToken, nextName, parseLp, readViewFile, sameRect, tileRects, tokenTime, userChanged, viewFile } from "./lpwin-core";
import { LP_DEFAULT, LP_DOCK_KEY, LP_LOCK_KEY, LP_POS_KEY, LP_SIZES_KEY, ask, componentPanel, dropComponent, lpDockOn, newComponent, openLpWindow, openTerminal, screenArea, soloKey } from "./lpwindows";
import { type MenuItem } from "./menus";
import { VIEWS, VIEW_LABELS, launchpadView, type ViewDef } from "./panels";
import { SETTINGS_FNS, openSettings } from "./settingsdialog";
import { createLpBar } from "./shell/lpbar";
import { load, pushHistory, save, settings } from "./state";
import { preset, rects } from "./tiling";
import { channel, closeThisWindow, minimizeThisWindow, post, raiseThisWindow, windowRect, type ComponentGeometry, type Frame, type WinMsg, type WinRect } from "./windows";
import { migrateViews } from "./wsversion";

const NO_FRAME: Frame = { l: 0, t: 0, w: 0, h: 0 };
const SESSION = "pbb.lp.session", VIEWS_KEY = "pbb.lp.views", TOP_KEY = "pbb.lp.top", SEC_KEY = "pbb.lp.lastSecurity";
const START_KEY = "pbb.lp.startView";
/** User changes closer than this make one undo step. */
const BURST_MS = 800;
/** A window that said "closed" may only be reloading, or the whole app may be ending: it counts as closed after this. */
const GONE_MS = 1500;
const SILENT_MS = 90_000;

interface Open {
  win: LpWin;
  /** Place asked for last (opening, tiling): a size other than this was chosen by the user. */
  asked: WinRect;
  frame: Frame;
  geometry?: ComponentGeometry;
  /** While an app-requested move is in flight, keep the requested rect for history and ignore queued heartbeats. */
  placing?: { until: number; physical?: WinRect };
  at: number;
  alive: boolean;
  /** When it said it was closing (0: it did not). */
  gone: number;
  /** The lock state it was told last (Options › Lock view). */
  locked?: boolean;
}

export function mountLauncherPage(): void {
  const page = () => t("Página", "Page");
  let s: LpSession = cleanSession(load<unknown>(SESSION, null), "View 1", page());
  const views = (): Record<string, LpView> => cleanViews(load<unknown>(VIEWS_KEY, {}), page());
  const hist = new LpHistory();
  const open = new Map<string, Open>();
  /** Windows told to close (again when they report: one still loading misses the first message). */
  const closing = new Set<string>();
  /** Windows of the last session that a browser did not let reopen by themselves. */
  let lost: LpWin[] = [];

  // ---------------------------------------------------------------------------------------------- the windows
  function refresh(o: Open): LpWin {
    const p = load<LpPanel[] | null>(soloKey(o.win.token), null)?.[0];
    if (p) o.win.panel = componentPanel(p.ctx ?? null, p);
    return o.win;
  }
  const now = (): LpWin[] => [...open.values()].map(refresh).map((w) => structuredClone(w));
  const historyWin = (o: Open): LpWin => structuredClone({ ...o.win, physical: o.geometry?.physical ?? o.placing?.physical });
  const historyNow = (): LpWin[] => [...open.values()].map((o) => { refresh(o); return historyWin(o); });
  const area = (): Area => areaBelow(screenArea(), barRect());
  const barRect = (): WinRect => ({ ...windowRect(), h: barH || LP_DEFAULT.h });

  const label = (w: LpWin) => {
    const ctx = w.panel.ctx, def = ctx ? registry.get(ctx.fn) : undefined;
    return ctx ? `${ctx.security ? ctxToCommand({ ...ctx, tails: [] }) : `${ctx.fn} ${def ? t(...def.title) : ""}`}`.trim() : t("Componente", "Component");
  };

  async function openAll(list: LpWin[]) {
    let blocked = 0;
    for (const w of list) {
      closing.delete(w.token);
      const { physical, ...win } = w;
      open.set(w.token, { win, asked: win.rect, frame: NO_FRAME, at: Date.now(), alive: false, gone: 0 });
      let ok = await openLpWindow(w);
      if (!ok && isTauri) { // a window with this token may still be closing
        await new Promise((r) => setTimeout(r, 600));
        ok = await openLpWindow(w);
      }
      if (!ok) {
        open.delete(w.token);
        blocked++;
      }
    }
    if (blocked) bar.note(isTauri ? t(`${blocked} janela(s) não abriram`, `${blocked} window(s) did not open`)
      : t("O navegador bloqueou a janela — permita pop-ups deste endereço", "The browser blocked the window — allow pop-ups for this address"), 8000);
    keep();
    bar.paint();
    return list.length - blocked;
  }

  function close(tokens: Iterable<string>) {
    for (const token of [...tokens]) {
      open.delete(token);
      closing.add(token);
      post({ type: "close", token });
    }
  }

  /** The windows become these ones (a page, a view): new tokens, as the old windows may still be closing. */
  async function replace(list: LpWin[]) {
    close(open.keys());
    hist.clear();
    lost = [];
    keep();
    bar.paint();
    await openAll(freshTokens(list));
  }

  /** The arrangement of an undo / redo: same windows, opened, closed and moved as needed. */
  function apply(want: LpWin[]) {
    const d = diffWins(historyNow(), want);
    close(d.close);
    for (const w of d.move) move(w.token, w.rect, w.physical);
    dirty();
    void openAll(d.open);
  }

  function move(token: string, rect: WinRect, physical?: WinRect) {
    const o = open.get(token);
    if (!o) return;
    o.win.rect = o.asked = rect;
    o.geometry = undefined;
    if (isTauri) o.placing = { until: Date.now() + 2000, physical };
    post({ type: "move", token, rect, physical });
  }

  function arrange(rectsOf: (n: number, a: Area) => WinRect[]) {
    if (!unlocked()) return;
    const tokens = [...open.keys()];
    if (!tokens.length) return bar.note(t("Nenhuma janela aberta", "No window open"));
    hist.push(historyNow());
    rectsOf(tokens.length, area()).forEach((r, i) => {
      // `r` is what shows on the screen: without the app's invisible border, with a browser's own bars
      const f = open.get(tokens[i])!.frame;
      move(tokens[i], { x: r.x - f.l, y: r.y - f.t, w: r.w - f.w, h: r.h - f.h });
      post({ type: "raise", token: tokens[i] });
    });
    dirty();
    setTimeout(() => void raiseThisWindow(), 250);
  }

  channel?.addEventListener("message", (e: MessageEvent<WinMsg>) => {
    const m = e.data;
    if (m.type === "lp-ping") post({ type: "lp-alive" });
    else if (m.type === "lp-raise") void raiseThisWindow();
    else if (m.type === "lp-close") void leave();
    else if (m.type === "alive" && isLpToken(m.token)) alive(m);
    else if (m.type === "closed" && isLpToken(m.token)) closed(m.token);
    else if (m.type === "lp-dock-peers" && !m.rects && isTauri && !locked() && lpDockOn() && open.has(m.token)) {
      const rects = [...open.values()].flatMap((o) => o.win.token !== m.token && o.alive && !o.gone && o.geometry ? [o.geometry.visible] : []);
      post({ ...m, rects });
    }
  });

  function alive({ token, rect, frame, geometry, change }: Extract<WinMsg, { type: "alive" }>) {
    if (closing.has(token)) return void post({ type: "close", token });
    let o = open.get(token);
    const known = !!o;
    if (!o) {
      const p = load<LpPanel[] | null>(soloKey(token), null)?.[0];
      o = { win: { token, rect, panel: componentPanel(p?.ctx ?? null, p ?? {}) }, asked: rect, frame: NO_FRAME, at: 0, alive: true, gone: 0 };
      open.set(token, o);
    }
    const pending = (o.placing?.until ?? 0) > Date.now() && !change;
    const first = !known || !o.alive, had = o.win.panel.ctx?.security;
    const was = o.win.rect, priorGeometry = o.geometry;
    const moved = !pending && (geometry && priorGeometry
      ? !sameRect(priorGeometry.physical, geometry.physical, 0)
      : !sameRect(was, rect, geometry ? 0 : 4));
    // the arrangement before this report: the undo step of a change the user made in the window
    const before = [...open.values()].map(historyWin);
    const cmdWas = o.win.panel.ctx ? ctxToCommand(o.win.panel.ctx) : null;
    Object.assign(o, { at: Date.now(), alive: true, gone: 0, frame: frame ?? o.frame });
    if (o.locked !== locked()) { o.locked = locked(); post({ type: "lock", token, on: o.locked }); }
    if (!pending) {
      o.win.rect = rect;
      o.geometry = geometry;
      o.placing = undefined;
    }
    refresh(o);
    const cmd = o.win.panel.ctx ? ctxToCommand(o.win.panel.ctx) : null;
    const finalGesture = change === "gesture" && moved;
    // The native gesture reports only once, after docking, and even sub-CSS-pixel changes can be undone.
    const reportedRect = pending || change === "placement" || (geometry && !priorGeometry) ? was : rect;
    if (!first && (finalGesture || userChanged({ rect: was, asked: o.asked, cmd: cmdWas }, reportedRect, cmd, false))) userChange(before, finalGesture);
    const fn = o.win.panel.ctx?.fn;
    if (moved && fn && !sameRect({ ...o.asked, x: 0, y: 0 }, { ...rect, x: 0, y: 0 }, 8)) {
      save(LP_SIZES_KEY, { ...load<Record<string, unknown>>(LP_SIZES_KEY, {}), [fn]: { w: Math.round(rect.w), h: Math.round(rect.h) } });
    }
    const sec = o.win.panel.ctx?.security;
    if (sec && known && sec !== had) save(SEC_KEY, sec);
    if (!known) bar.paint();
    if (!known || moved || sec !== had) keep();
  }

  function closed(token: string) {
    if (closing.delete(token)) return dropComponent(token);
    const o = open.get(token);
    if (!o) return;
    const at = (o.gone = Date.now());
    setTimeout(() => {
      if (open.get(token)?.gone !== at) return; // it reloaded: it reported again
      hist.push(historyNow());
      open.delete(token);
      dropComponent(token);
      dirty();
    }, GONE_MS);
  }

  // A window that stopped reporting (its process died) leaves the list; a minimised one answers the ping.
  setInterval(() => {
    const t0 = Date.now();
    if ([...open.values()].some((o) => o.alive && t0 - o.at > 12_000)) post({ type: "ping" });
    for (const [token, o] of open) if (t0 - o.at > SILENT_MS) { open.delete(token); keep(); bar.paint(); }
  }, 10_000);

  // ---------------------------------------------------------------------------------------------- session
  let timer = 0;
  /** Exit Launchpad has kept the session: nothing that happens while its windows close changes it. */
  let exiting = false;
  function keepNow() {
    clearTimeout(timer);
    if (exiting) return;
    s.pages[s.cur].windows = now();
    save(SESSION, s);
  }
  function keep() {
    clearTimeout(timer);
    timer = window.setTimeout(keepNow, 500);
  }
  function dirty() {
    s.dirty = true;
    keep();
    bar.paint();
  }
  /** A window the user moved, resized or changed: one undo step per burst of changes, and the view is modified. */
  let burst = 0;
  function userChange(before: LpWin[], discrete = false) {
    if (discrete || !burst) hist.push(before);
    clearTimeout(burst);
    burst = window.setTimeout(() => { burst = 0; }, BURST_MS);
    dirty();
  }

  // ---------------------------------------------------------------------------------------------- lock
  const locked = (): boolean => load<boolean>(LP_LOCK_KEY, false) === true;
  function setLocked(on: boolean) {
    save(LP_LOCK_KEY, on);
    for (const [token, o] of open) { o.locked = on; post({ type: "lock", token, on }); }
    bar.note(on ? t("View bloqueada: as janelas não se movem, não mudam de tamanho nem fecham", "View locked: its windows cannot be moved, resized or closed")
      : t("View desbloqueada", "View unlocked"));
    bar.paint();
  }
  /** False (with a note) while the view is locked. */
  function unlocked(): boolean {
    if (!locked()) return true;
    bar.note(t("A view está bloqueada (Opções › Bloquear view)", "The view is locked (Options › Lock View)"));
    return false;
  }

  /** After the start: take the windows still open, bring back the ones of the last session. */
  async function settle() {
    post({ type: "lp-alive" });
    post({ type: "ping" });
    await new Promise((r) => setTimeout(r, 1200));
    const stored = (token: string) => { try { return localStorage.getItem(soloKey(token)) !== null; } catch { return false; } };
    // Options › Open this view at start: that view, unless the last session was that view and its windows are still kept
    const start = load<string | null>(START_KEY, null), startView = start ? views()[start] : undefined;
    if (startView && !open.size && !(s.saved && s.view === start && s.pages[s.cur].windows.some((w) => stored(w.token)))) {
      s.exited = false;
      return void await load_({ ...startView, view: start!, saved: true, dirty: false });
    }
    const want = s.pages[s.cur].windows.filter((w) => !open.has(w.token) && (s.exited || stored(w.token)));
    for (const w of want) {
      const p = s.exited ? null : load<LpPanel[] | null>(soloKey(w.token), null)?.[0];
      if (p) w.panel = componentPanel(p.ctx ?? null, p);
    }
    // storage of windows that are gone (not of one opened a moment ago, which has not reported yet)
    try {
      const keepTokens = new Set([...open.keys(), ...want.map((w) => w.token)]);
      for (const k of Object.keys(localStorage)) {
        const token = k.startsWith("pbb.solo.") ? k.slice(9) : "";
        if (isLpToken(token) && !keepTokens.has(token) && Date.now() - tokenTime(token) > 60_000) dropComponent(token);
      }
    } catch { /* storage unavailable */ }
    s.exited = false;
    if (!want.length) return keep();
    if (isTauri) return void await openAll(freshTokens(want));
    lost = want;
    bar.note(t(`Clique para reabrir ${want.length} janela(s) da última sessão`, `Click to reopen ${want.length} window(s) of the last session`), 0);
  }
  function reopenLost() {
    const list = lost;
    lost = [];
    bar.note("", 1);
    if (list.length) void openAll(freshTokens(list));
  }

  // ---------------------------------------------------------------------------------------------- components
  const lastSecurity = (): string | undefined => load<string | null>(SEC_KEY, null) ?? load<string | null>(`pbb.lastSecurity.${load("pbb.view", "Main")}`, null)
    ?? [...open.values()].map((o) => o.win.panel.ctx?.security).find(Boolean);

  async function inTerminal(cmd: string) {
    if (!(await ask({ type: "main-run", cmd }, (m) => m.type === "main-alive"))) bar.note(t("Abra o Terminal para usar este comando (Opções)", "Open the Terminal to use this command (Options)"));
  }

  function add(cmd: string): boolean {
    const lp = parseLp(cmd);
    if (lp?.act === "open") return true;
    if (lp?.act === "close") { void leave(); return true; }
    if (!unlocked()) return false;
    if (lp?.act === "component") {
      if (lp.cmd) return add(lp.cmd);
      return true;
    }
    const p = parse(cmd);
    if (p.kind === "error") {
      bar.note(p.suggest ? `${p.message} ${p.suggest}`.trim() : p.message || t("Comando não reconhecido", "Command not recognised"));
      return false;
    }
    if (p.kind !== "fn") { void inTerminal(cmd); return true; }
    if (SETTINGS_FNS.has(p.ctx.fn)) {
      if (isTauri) openSettings(p.ctx, (c) => void inTerminal(c));
      else void inTerminal(cmd);
      return true;
    }
    const security = p.ctx.security ?? (registry.get(p.ctx.fn)?.needsSecurity ? lastSecurity() : undefined);
    const ctx = { ...p.ctx, ...(security ? { security } : {}) };
    if (p.ctx.security) save(SEC_KEY, p.ctx.security);
    pushHistory(ctxToCommand(ctx));
    hist.push(historyNow());
    const win = newComponent(ctx, [...open.values()].map((o) => o.win.rect), area());
    void openAll([win]).then((n) => { if (n) dirty(); });
    return true;
  }

  // ---------------------------------------------------------------------------------------------- views and pages
  /** Keep or drop unsaved changes before the windows are replaced; false: cancelled. */
  async function settleChanges(): Promise<boolean> {
    if (!s.dirty || !open.size) return true;
    const n = await bar.askChoice(t(`Salvar as mudanças em “${s.view}”?`, `Save the changes to “${s.view}”?`), [t("Salvar", "Save"), t("Não salvar", "Don't save")]);
    if (n === 0) return saveView();
    return n === 1;
  }

  async function load_(next: Omit<LpSession, "exited">) {
    s = { ...structuredClone(next), exited: false };
    await replace(s.pages[s.cur].windows);
  }

  async function saveView(as = false): Promise<boolean> {
    const all = views();
    let name = s.view;
    if (as || !s.saved) {
      const typed = await bar.askText(t("Nome da view", "View name"), name);
      if (!typed) return false;
      const same = Object.keys(all).find((k) => k.toUpperCase() === typed.toUpperCase() && !(s.saved && k === s.view && !as));
      if (same && await bar.askChoice(t(`Substituir a view “${same}”?`, `Replace the view “${same}”?`), [t("Substituir", "Replace")]) !== 0) return false;
      name = same ?? typed;
    }
    s.pages[s.cur].windows = now();
    save(VIEWS_KEY, { ...all, [name]: { cur: s.cur, pages: structuredClone(s.pages) } satisfies LpView });
    Object.assign(s, { view: name, saved: true, dirty: false });
    keepNow();
    bar.paint();
    bar.note(t(`View “${name}” salva`, `View “${name}” saved`));
    return true;
  }

  async function openView(name: string) {
    if (!(await settleChanges())) return;
    const v = views()[name];
    if (v) await load_({ ...v, view: name, saved: true, dirty: false });
  }

  async function newView() {
    if (!(await settleChanges())) return;
    const names = [...Object.keys(views()), s.view];
    await load_({ view: nextName(names, "View"), saved: false, dirty: false, cur: 0, pages: [firstPage(`${page()} 1`)] });
    bar.input.focus();
  }

  async function renameView() {
    const typed = await bar.askText(t("Novo nome da view", "New view name"), s.view);
    if (!typed || typed === s.view) return;
    const all = views();
    if (Object.keys(all).some((k) => k.toUpperCase() === typed.toUpperCase() && k !== s.view)) return bar.note(t(`Já existe uma view “${typed}”`, `A view “${typed}” already exists`));
    if (s.saved && all[s.view]) {
      const v = all[s.view];
      delete all[s.view];
      save(VIEWS_KEY, { ...all, [typed]: v });
    }
    s.view = typed;
    keep();
    bar.paint();
  }

  async function deleteView() {
    if (await bar.askChoice(t(`Excluir a view “${s.view}”? As janelas continuam abertas.`, `Delete the view “${s.view}”? Its windows stay open.`), [t("Excluir", "Delete")]) !== 0) return;
    const all = views();
    delete all[s.view];
    save(VIEWS_KEY, all);
    Object.assign(s, { saved: false, dirty: true });
    keep();
    bar.paint();
  }

  /** A workspace of the Terminal as windows: each panel where it is on the desk, over the whole screen. */
  function workspaceWindows(v: ViewDef): LpWin[] {
    const a = area(), list = v.panels.filter((p) => p.ctx);
    const tree = v.tree ?? (v.panels.every((p) => p.float) ? null : preset(v.layout === "1" ? "auto" : v.layout, v.panels.map((p) => p.id)));
    const tiles = tree ? rects(tree) : null;
    const cascade = cascadeRects(list.length, a);
    return list.map((p, i) => {
      const r = tiles?.get(p.id);
      const rect = r ? boxRect({ x: r.x0, y: r.y0, w: r.x1 - r.x0, h: r.y1 - r.y0 }, a) : p.float ? boxRect(p.float, a) : cascade[i];
      return { token: newLpToken(), rect: fitIn(rect, a), panel: componentPanel(p.ctx, structuredClone(p) as Partial<LpPanel>) };
    });
  }
  async function openWorkspace(name: string, v: ViewDef) {
    if (!(await settleChanges())) return;
    await load_({ view: name, saved: false, dirty: true, cur: 0, pages: [{ name: `${page()} 1`, windows: workspaceWindows(v) }] });
  }
  function workspaceItems(anchor: HTMLElement): MenuItem[] {
    const own = migrateViews(load("pbb.views", {})) as Record<string, ViewDef>;
    const names = [...Object.keys(VIEWS).filter((n) => n !== "Home" && !n.startsWith("recipe:")), ...Object.keys(own).filter((n) => !(n in VIEWS))];
    return [{ label: "◂ Views", run: () => setTimeout(() => bar.menu(anchor, viewItems(anchor)), 0) },
      ...names.map((n, i): MenuItem => {
        const v = own[n] ?? VIEWS[n], lbl = n in VIEWS && VIEW_LABELS[n] ? t(...VIEW_LABELS[n]) : n;
        return { label: lbl, disabled: !v.panels.some((p) => p.ctx), sep: i === 0, head: i === 0 ? t("Abrir workspace em janelas", "Open workspace as windows") : undefined, run: () => void openWorkspace(lbl, v) };
      })];
  }

  function viewItems(anchor: HTMLElement): MenuItem[] {
    const names = Object.keys(views());
    return [
      ...names.map((n, i): MenuItem => ({ label: n, checked: s.saved && n === s.view, head: i === 0 ? "Views" : undefined, run: () => void openView(n) })),
      { label: t("Launchpad padrão", "Default Launchpad"), checked: false, sep: names.length > 0, run: () => void openWorkspace("Launchpad", launchpadView()) },
      { label: `${t("Workspaces do Terminal", "Terminal workspaces")} ▸`, checked: false, run: () => setTimeout(() => bar.menu(anchor, workspaceItems(anchor)), 0) },
      ...(lost.length ? [{ label: t(`Reabrir janelas da última sessão (${lost.length})`, `Reopen the last session's windows (${lost.length})`), checked: false, run: reopenLost }] : []),
      { label: t("Nova view", "New View"), checked: false, sep: true, run: () => void newView() },
      { label: t("Salvar view como…", "Save View As…"), checked: false, run: () => void saveView(true) },
    ];
  }

  async function openPage(i: number) {
    if (i === s.cur || !s.pages[i]) return;
    s.pages[s.cur].windows = now();
    s.cur = i;
    await replace(s.pages[i].windows);
  }
  async function addPage() {
    s.pages.push(firstPage(nextName(s.pages.map((p) => p.name), page())));
    s.dirty = true;
    await openPage(s.pages.length - 1);
    bar.input.focus();
  }
  async function renamePage(i: number) {
    const typed = await bar.askText(t("Nome da página", "Page name"), s.pages[i]?.name ?? "");
    if (!typed || !s.pages[i]) return;
    s.pages[i].name = typed;
    dirty();
  }
  async function deletePage(i: number) {
    const p = s.pages[i];
    if (!p || s.pages.length < 2) return;
    const n = i === s.cur ? open.size : p.windows.length;
    if (n && await bar.askChoice(t(`Excluir a página “${p.name}” e fechar ${n} janela(s)?`, `Delete the page “${p.name}” and close its ${n} window(s)?`), [t("Excluir", "Delete")]) !== 0) return;
    if (i === s.cur) {
      s.pages.splice(i, 1);
      s.cur = Math.max(0, i - 1);
      s.dirty = true;
      return replace(s.pages[s.cur].windows);
    }
    s.pages.splice(i, 1);
    if (s.cur > i) s.cur--;
    dirty();
  }

  // ---------------------------------------------------------------------------------------------- options
  function windowItems(anchor: HTMLElement): MenuItem[] {
    return [{ label: `◂ ${t("Opções", "Options")}`, run: () => setTimeout(() => bar.menu(anchor, optionItems(anchor), { alignRight: true }), 0) },
      ...[...open.values()].map((o, i): MenuItem => ({ label: label(refresh(o)), sep: i === 0, head: i === 0 ? t("Trazer para a frente", "Bring to front") : undefined,
                                                       run: () => void post({ type: "raise", token: o.win.token }) }))];
  }

  function optionItems(anchor: HTMLElement): MenuItem[] {
    const n = open.size, none = !n;
    return [
      { label: t("Nova view", "New View"), head: "Launchpad", run: () => void newView() },
      { label: t("Salvar view", "Save View"), run: () => void saveView() },
      { label: t("Salvar view como…", "Save View As…"), run: () => void saveView(true) },
      { label: t("Renomear view…", "Rename View…"), run: () => void renameView() },
      { label: t("Excluir view", "Delete View"), disabled: !s.saved, run: () => void deleteView() },
      { label: t("Bloquear view", "Lock View"), checked: locked(), run: () => setLocked(!locked()) },
      { label: t("Abrir esta view ao iniciar", "Open this view at start"), checked: !!s.saved && load<string | null>(START_KEY, null) === s.view, disabled: !s.saved,
        run: () => toggleStart() },
      { label: t("Exportar view (arquivo)…", "Export View (file)…"), run: () => exportView() },
      { label: t("Importar views (arquivo)…", "Import Views (file)…"), run: () => importViews() },
      { label: `${t("Janelas abertas", "Open windows")} (${n}) ▸`, disabled: none, sep: true, head: t("Janelas", "Windows"),
        run: () => setTimeout(() => bar.menu(anchor, windowItems(anchor), { alignRight: true }), 0) },
      ...(isTauri ? [{ label: t("Encaixar janelas", "Snap windows"), checked: lpDockOn(), run: () => save(LP_DOCK_KEY, !lpDockOn()) }] : []),
      { label: t("Lado a lado", "Tile"), disabled: none, run: () => arrange((k, a) => tileRects(k, a)) },
      { label: t("Organizar em 2 colunas", "Tile in 2 columns"), disabled: none, run: () => arrange((k, a) => tileRects(k, a, 2)) },
      { label: t("Organizar em 3 colunas", "Tile in 3 columns"), disabled: none, run: () => arrange((k, a) => tileRects(k, a, 3)) },
      { label: t("Cascata", "Cascade"), disabled: none, run: () => arrange(cascadeRects) },
      { label: t("Trazer todas para a frente", "Bring all to front"), disabled: none, run: () => { for (const k of open.keys()) post({ type: "raise", token: k }); setTimeout(() => void raiseThisWindow(), 250); } },
      ...(isTauri ? [{ label: t("Minimizar todas", "Minimize all"), disabled: none, run: () => { for (const k of open.keys()) post({ type: "minimize", token: k }); } }] : []),
      { label: t("Fechar todas as janelas", "Close all windows"), disabled: none || locked(), run: () => { if (!unlocked()) return; hist.push(historyNow()); close(open.keys()); dirty(); } },
      ...(isTauri ? [{ label: t("Sempre à frente", "Always on top"), checked: load(TOP_KEY, false), sep: true, run: () => void setTop(!load(TOP_KEY, false)) }] : []),
      { label: t("Abrir o Terminal", "Open the Terminal"), sep: !isTauri, run: () => void openTerminal() },
      ...(isTauri ? [{ label: t("Configurações…", "Settings…"), run: () => openSettings({ fn: "GERAL", tails: [] }, (c) => void inTerminal(c)) }] : []),
      { label: t("Sair do Launchpad (fecha as janelas)", "Exit Launchpad (closes its windows)"), sep: true, run: () => void exit() },
    ];
  }

  function toggleStart() {
    const on = load<string | null>(START_KEY, null) !== s.view;
    save(START_KEY, on ? s.view : null);
    bar.note(on ? t(`“${s.view}” abre ao iniciar o Launchpad`, `“${s.view}” opens when the Launchpad starts`)
      : t("Nenhuma view fixa ao iniciar: volta a última sessão", "No view at start: the last session comes back"));
  }

  /** The current view (as it is now, saved or not) as a file for another computer. */
  function exportView() {
    s.pages[s.cur].windows = now();
    const blob = new Blob([viewFile({ [s.view]: { cur: s.cur, pages: structuredClone(s.pages) } })], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${s.view.replace(/[^\w\- ]+/g, "_").trim() || "view"}.lpview.json`;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
    bar.note(t(`View “${s.view}” exportada`, `View “${s.view}” exported`));
  }
  /** Views from a file (Export View of this or another computer): added under free names. */
  function importViews() {
    const input = document.createElement("input");
    input.type = "file";
    input.accept = ".json,application/json";
    input.onchange = async () => {
      const file = input.files?.[0];
      if (!file) return;
      const all = views();
      const got = readViewFile(await file.text(), Object.keys(all), page());
      if ("error" in got) return bar.note(got.error === "empty" ? t("O arquivo não tem views com janelas", "The file has no view with windows")
        : t("Este arquivo não é uma view exportada do Launchpad", "This file is not a view exported from the Launchpad"), 6000);
      save(VIEWS_KEY, { ...all, ...got.views });
      const names = Object.keys(got.views);
      bar.note(t(`Importada(s): ${names.join(", ")} — em Views`, `Imported: ${names.join(", ")} — under Views`), 6000);
      bar.paint();
    };
    input.click();
  }

  async function setTop(on: boolean) {
    save(TOP_KEY, on);
    if (!isTauri) return;
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    await getCurrentWindow().setAlwaysOnTop(on).catch((e) => console.warn("always on top:", e));
  }

  /** Close the Launcher only: its windows stay, and are its own again when it reopens. */
  async function leave() {
    keepNow();
    post({ type: "lp-gone" });
    await closeThisWindow();
  }
  async function exit() {
    s.exited = true;
    keepNow();
    exiting = true;
    for (const token of open.keys()) post({ type: "close", token });
    open.clear();
    await new Promise((r) => setTimeout(r, 200));
    post({ type: "lp-gone" });
    await closeThisWindow();
  }

  // ---------------------------------------------------------------------------------------------- this window
  let barH = 0, grown = 0, sizing = Promise.resolve();
  const settled = (h: number) => new Promise<void>((ok) => {
    const t0 = Date.now();
    const look = () => (Math.abs(innerHeight - h) <= 3 || Date.now() - t0 > 900 ? ok() : setTimeout(look, 16));
    look();
  });
  async function setSize(h: number, dy = 0) {
    if (isTauri) {
      const { getCurrentWindow } = await import("@tauri-apps/api/window");
      const { LogicalPosition, LogicalSize } = await import("@tauri-apps/api/dpi");
      const w = getCurrentWindow();
      if (dy) await w.setPosition(new LogicalPosition(Math.round(window.screenX), Math.round(window.screenY + dy)));
      await w.setSize(new LogicalSize(Math.ceil(bar.root.offsetWidth), Math.ceil(h)));
    } else {
      try { window.resizeTo(outerWidth, outerHeight - innerHeight + Math.ceil(h)); } catch { /* a tab, not a pop-up */ }
    }
    await settled(h);
  }
  /** Room for `px` of list or menu under the bar — above it when the screen ends below. */
  function room(px: number): Promise<void> {
    sizing = sizing.then(async () => {
      if (px <= grown) return;
      const a = screenArea(), y = window.screenY, below = a.y + a.h - (y + (grown && document.body.classList.contains("lp-up") ? innerHeight : barH));
      const up = isTauri && (grown ? document.body.classList.contains("lp-up") : below < px && y - a.y > px);
      const more = px - grown;
      grown = px;
      if (up) document.body.classList.add("lp-up");
      await setSize(barH + px, up ? -more : 0);
    }).catch((e) => console.warn("launcher size:", e));
    return sizing;
  }
  function shrink() {
    sizing = sizing.then(async () => {
      if (!grown || bar.busy()) return;
      const back = grown;
      grown = 0;
      const up = document.body.classList.contains("lp-up");
      document.body.classList.remove("lp-up");
      await setSize(barH, up ? back : 0);
    }).catch((e) => console.warn("launcher size:", e));
  }
  let shrinkAt = 0;
  new MutationObserver(() => {
    clearTimeout(shrinkAt);
    shrinkAt = window.setTimeout(shrink, 120);
  }).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["hidden"] });

  const bar = createLpBar({
    title: () => `${s.view}${s.saved ? (s.dirty ? " *" : "") : ` (${t("Nova view", "New view")})`}`,
    saveView: () => void saveView(),
    viewItems,
    optionItems,
    add,
    library: () => { add(registry.has("WLIB") ? "WLIB" : "WSL"); },
    undo: () => { const to = hist.undo(historyNow()); if (to) apply(to); },
    redo: () => { const to = hist.redo(historyNow()); if (to) apply(to); },
    canUndo: () => hist.canUndo,
    canRedo: () => hist.canRedo,
    pages: () => ({ cur: s.cur, names: s.pages.map((p) => p.name) }),
    openPage: (i) => void openPage(i),
    addPage: () => void addPage(),
    pageItems: (i) => [
      { label: t("Renomear página…", "Rename page…"), run: () => void renamePage(i) },
      { label: t("Excluir página", "Delete page"), disabled: s.pages.length < 2, run: () => void deletePage(i) },
    ],
    minimize: () => void minimizeThisWindow(),
    close: () => void leave(),
    room,
    noteClick: reopenLost,
  });
  document.body.append(bar.root);
  bar.paint();

  /** The window is as large as its bar. */
  let fitted = "";
  function fit() {
    barH = Math.ceil(bar.root.offsetHeight);
    const key = `${bar.root.offsetWidth}x${barH}`;
    if (grown || key === fitted) return;
    fitted = key;
    sizing = sizing.then(() => setSize(barH)).catch((e) => console.warn("launcher size:", e));
  }
  new ResizeObserver(fit).observe(bar.root);
  fit();

  // Where the Launcher is, for the next time.
  let pos = "";
  setInterval(() => {
    if (grown) return;
    const p = { x: Math.round(window.screenX), y: Math.round(window.screenY), w: Math.round(outerWidth) };
    if (JSON.stringify(p) === pos || p.x < -20_000) return; // (a minimised window reports -32000)
    pos = JSON.stringify(p);
    save(LP_POS_KEY, p);
  }, 1500);

  // Settings changed in another window (theme, language, fonts): follow them.
  addEventListener("storage", (e) => {
    if (e.key === VIEWS_KEY) return bar.paint();
    if (e.key !== "pbb.settings" || !e.newValue) return;
    try {
      Object.assign(settings, JSON.parse(e.newValue));
      document.documentElement.dataset.theme = settings.theme;
      applyFonts();
      applyAppearance();
      bar.paint();
    } catch { /* not ours to fix */ }
  });
  // Typing anywhere writes into <Add Component>.
  document.addEventListener("keydown", (e) => {
    const inField = e.target instanceof HTMLInputElement;
    if (!inField && !e.ctrlKey && !e.altKey && !e.metaKey && /^[a-zA-Z0-9]$/.test(e.key)) bar.input.focus();
    else if (e.ctrlKey && !e.altKey && e.key.toLowerCase() === "z" && !inField) {
      e.preventDefault();
      const to = e.shiftKey ? hist.redo(historyNow()) : hist.undo(historyNow());
      if (to) apply(to);
    } else if (e.ctrlKey && e.key.toLowerCase() === "s") {
      e.preventDefault();
      void saveView();
    }
  });
  addEventListener("pagehide", () => { keepNow(); post({ type: "lp-gone" }); });
  document.title = "Launchpad";
  if (load(TOP_KEY, false)) void setTop(true);
  bar.input.focus();
  void settle();
}
