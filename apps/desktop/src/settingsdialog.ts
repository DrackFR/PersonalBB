// Settings window (user's request, 2026-11-02; laid out after reference 8 in the UI rewrite of 2026-11-11): the
// technical functions open apart from the panels — a nav list at the left (Geral, Conectores, Aparência, Estado,
// API local, Usuários), the chosen screen at the right under its underlined heading, and a "Concluir" button at the
// bottom right.
//  * Inside the Tauri app: its own OS window (label "settings"), which is this same app opened with ?settings=<FN>
//    (main.ts stops after mounting this page). It has the slim title bar of the other windows; closing it only hides
//    it, and asking for a settings function again switches its section and shows it at once.
//  * In a plain browser: a modal over the panels (title bar with ×, Esc closes, the bar drags it).
// Each function section renders an ordinary function (FnDef.render) into a View whose body is the content area, so the
// functions themselves are unchanged. A command run from inside switches section when it is another settings
// function, applies in place when it is a setting (:theme…), otherwise it runs in the main window's panels (the modal
// closes). "Geral" is drawn here: workspace options, language and the ticker ribbon, as rows
// "label + description left, control right".
import "./settingsdialog.css";
import { isTauri } from "./api";
import { registry } from "./command";
import { appearanceRows, workspaceRows } from "./appearance";
import { setTheme, type Theme } from "./design/theme";
import { t } from "./format";
import { session } from "./login";
import { notifyToggle } from "./notify";
import { load, settings } from "./state";
import { setTitlebarLabel } from "./titlebar";
import { viewRefresh } from "./refresh";
import type { Ctx, View } from "./types";
import { el } from "./ui";
import { winModeOn } from "./windows";

interface Tab { fn: string; label: [string, string]; admin?: boolean; local?: boolean; /** theme, palette and widget rows drawn above the function */ appearance?: boolean }
const TABS: Tab[] = [
  { fn: "GERAL", label: ["Geral", "General"], local: true },
  { fn: "SOURCES", label: ["Conectores", "Connectors"] },
  { fn: "FONTS", label: ["Aparência", "Appearance"], appearance: true },
  { fn: "STATUS", label: ["Estado", "Status"] },
  { fn: "APIDOC", label: ["API local", "Local API"] },
  { fn: "USERS", label: ["Usuários", "Users"], admin: true },
];
/** Functions that open in the settings window rather than in a panel ("Geral" is not a function). */
export const SETTINGS_FNS = new Set(TABS.filter((x) => !x.local).map((x) => x.fn));

const LABEL = "settings";
type Msg = { type: "tab"; fn: string; tails: string[] } | { type: "run"; cmd: string };
const channel: BroadcastChannel | null = "BroadcastChannel" in window ? new BroadcastChannel("pbb-settings") : null;

let modal: { show: (ctx: Ctx) => void } | null = null;

/** Main window: open the settings on `ctx.fn` (its own window in Tauri, a modal in a browser). `run` executes the
 *  commands the settings send back to the panels. */
export function openSettings(ctx: Ctx, run: (cmd: string) => void): void {
  if (!isTauri) return openModal(ctx, run);
  void openWindow(ctx).catch((e) => {
    console.warn("settings window:", e);
    openModal(ctx, run); // no window (permissions, platform): the modal still works
  });
}

/** Main window: run the commands the settings window sends (e.g. a link to a function that opens in a panel). */
export function listenSettings(run: (cmd: string) => void): void {
  channel?.addEventListener("message", (e: MessageEvent<Msg>) => { if (e.data?.type === "run") run(e.data.cmd); });
}

async function openWindow(ctx: Ctx) {
  const { WebviewWindow } = await import("@tauri-apps/api/webviewWindow");
  const existing = await WebviewWindow.getByLabel(LABEL);
  if (existing) {
    // Kept alive (hidden) after the first opening: switching section and showing it is instant.
    channel?.postMessage({ type: "tab", fn: ctx.fn, tails: ctx.tails } satisfies Msg);
    await existing.show();
    await existing.unminimize().catch(() => {});
    await existing.setFocus();
    return;
  }
  const url = `index.html?settings=${encodeURIComponent([ctx.fn, ...ctx.tails].join(" "))}`;
  // The window's own background before the page paints: the desk colour of the current theme.
  const bg = getComputedStyle(document.documentElement).getPropertyValue("--bg-base").trim() || undefined;
  const w = new WebviewWindow(LABEL, { url, title: t("PersonalBB — Configurações", "PersonalBB — Settings"), width: 960, height: 680,
                                       minWidth: 600, minHeight: 400, backgroundColor: bg, decorations: false, shadow: true, dragDropEnabled: false });
  await new Promise<void>((ok, fail) => {
    w.once("tauri://created", () => ok());
    w.once("tauri://error", (e) => fail(new Error(String(e.payload))));
  });
}

/** Settings window (?settings=<FN …>): the whole page is the settings screen. */
export function mountSettingsPage(cmd: string): void {
  const [fn = "SOURCES", ...tails] = cmd.trim().split(/\s+/);
  document.body.classList.add("settings-window");
  document.getElementById("app")?.setAttribute("hidden", "");
  // Closing (×, Concluir, Alt+F4) only hides the window, so the next opening is instant; the app ends with the main
  // window (main.rs), so a hidden settings window never keeps it running.
  const hide = async () => {
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    await getCurrentWindow().hide();
  };
  if (isTauri) void import("@tauri-apps/api/window").then(({ getCurrentWindow }) =>
    getCurrentWindow().onCloseRequested((e) => { e.preventDefault(); void hide(); }));
  const send = (c: string) => channel?.postMessage({ type: "run", cmd: c } satisfies Msg);
  const ui = build({ fn: fn.toUpperCase(), tails }, "page", {
    run: send,
    apply: send,
    close: () => void (isTauri ? hide() : window.close()),
    titled: (s) => { setTitlebarLabel(s); document.title = `${s} — PersonalBB`; },
  });
  document.body.append(ui.root);
  channel?.addEventListener("message", (e: MessageEvent<Msg>) => { if (e.data?.type === "tab") ui.show({ fn: e.data.fn, tails: e.data.tails }); });
}

function openModal(ctx: Ctx, run: (cmd: string) => void) {
  if (modal) return modal.show(ctx);
  let ui: ReturnType<typeof build>;
  const onKey = (e: KeyboardEvent) => {
    if (e.key === "Escape" && !document.querySelector(".menu")) { e.preventDefault(); e.stopPropagation(); shut(); }
  };
  const shut = () => {
    ui.dispose();
    overlay.remove();
    document.removeEventListener("keydown", onKey, true);
    modal = null;
  };
  ui = build(ctx, "modal", { run: (c) => { shut(); run(c); }, apply: run, close: shut, titled: () => {} });
  const overlay = el("div", { class: "sd-overlay" }, ui.root);
  overlay.addEventListener("mousedown", (e) => { if (e.target === overlay) shut(); });
  document.addEventListener("keydown", onKey, true);
  document.body.append(overlay);
  modal = { show: ui.show };
}

interface BuildHost {
  /** Run a command in the main window's panels (the modal closes). */
  run: (cmd: string) => void;
  /** Apply a setting command in the main window and stay here (the Geral and Aparência rows). */
  apply: (cmd: string) => void;
  close: () => void;
  titled: (s: string) => void;
}

function build(ctx: Ctx, mode: "modal" | "page", host: BuildHost) {
  const admin = !!session?.signed_in && session.role === "admin";
  const tabs = TABS.filter((x) => !x.admin || admin || ctx.fn === x.fn);
  const title = el("span", { class: "sd-title" });
  const nav = el("nav", { class: "sd-nav", role: "tablist", "aria-orientation": "vertical" });
  const heading = el("h2", { class: "sd-h" });
  const tool = el("div", { class: "sd-tool" });
  const body = el("div", { class: "sd-body", tabindex: "-1" });
  const statusEl = el("span", { class: "sd-status" });
  const done = el("button", { type: "button", class: "btn primary sd-done", onclick: () => host.close() }, t("Concluir", "Done"));
  const close = el("button", { type: "button", class: "ibtn sd-x", title: t("Fechar (Esc)", "Close (Esc)"), "aria-label": t("Fechar", "Close"),
                               onclick: () => host.close() }, "✕");
  const head = el("div", { class: "sd-head" }, title, close);
  const pane = el("div", { class: "sd-pane" }, heading, tool, body, el("div", { class: "sd-foot" }, statusEl, done));
  const root = el("div", { class: `sd-win${mode === "page" ? " sd-page" : ""}`, role: "dialog", "aria-modal": mode === "modal" ? "true" : "false" },
    ...(mode === "modal" ? [head] : []), el("div", { class: "sd-main" }, nav, pane));

  let abort: AbortController | null = null;
  let disposers: (() => void)[] = [];
  const dispose = () => {
    abort?.abort();
    disposers.forEach((d) => { try { d(); } catch { /* ignore */ } });
    disposers = [];
  };
  const show = (c: Ctx) => {
    dispose();
    const tab = tabs.find((x) => x.fn === c.fn) ?? tabs.find((x) => !x.local) ?? tabs[0];
    const name = `${t("Configurações", "Settings")} — ${t(...tab.label)}`;
    title.textContent = name;
    heading.textContent = t(...tab.label);
    host.titled(name);
    nav.replaceChildren(...tabs.map((x) => el("button", {
      type: "button", role: "tab", class: `sd-tab${x === tab ? " on" : ""}`, "aria-selected": String(x === tab),
      onclick: () => show({ fn: x.fn, tails: [] }) }, t(...x.label))));
    tool.replaceChildren();
    statusEl.replaceChildren();
    body.replaceChildren();
    body.scrollTop = 0;
    abort = new AbortController();
    const again = () => show({ fn: tab.fn, tails: [] });
    // In the settings window the main window stores the change when its message arrives: redraw a moment later.
    const applyCmd = (cmd: string) => { host.apply(cmd); if (mode === "page") applyLocalSetting(cmd); setTimeout(again, mode === "page" ? 250 : 0); };
    if (tab.local) {
      general(body, applyCmd, again);
      return;
    }
    // The Appearance page: theme, palette and widget rows first, then the fonts (the FONTS function) under them.
    const content = tab.appearance ? el("div", { class: "sd-fn" }) : body;
    if (tab.appearance) body.replaceChildren(...appearanceSection(applyCmd, again), content);
    const view: View = {
      panelId: 0,
      ctx: { ...c, fn: tab.fn },
      body: content,
      tool,
      signal: abort.signal,
      status: (s) => { statusEl.textContent = [s.source, s.base, s.badgeText].filter(Boolean).join(" · "); },
      subtitle: () => {},
      run: (cmd) => {
        const line = cmd.trim();
        // Settings commands (:theme, :lang…) apply here and the section redraws.
        if (line.startsWith(":")) {
          host.run(line);
          if (mode === "page") applyLocalSetting(line);
          return show(c);
        }
        const [fn, ...tails] = line.split(/\s+/);
        if (fn && SETTINGS_FNS.has(fn.toUpperCase())) return show({ fn: fn.toUpperCase(), tails });
        host.run(line);
      },
      retail: (tails) => show({ ...c, tails }),
      link: () => {},
      setExport: () => {},
      onDispose: (fn) => { disposers.push(fn); },
      every: viewRefresh(root, abort.signal),
    };
    const def = registry.get(tab.fn);
    if (!def) { body.append(el("div", { class: "err" }, `${tab.fn}?`)); return; }
    Promise.resolve(def.render(view)).catch((e) => {
      if (e?.name !== "AbortError") body.replaceChildren(el("div", { class: "err" }, String(e?.message ?? e)));
    });
  };

  if (mode === "modal") {
    // Drag by the title bar (kept inside the window).
    head.addEventListener("pointerdown", (e) => {
      if ((e.target as HTMLElement).closest("button")) return;
      const r = root.getBoundingClientRect();
      const dx = e.clientX - r.left, dy = e.clientY - r.top;
      head.setPointerCapture(e.pointerId);
      const move = (ev: PointerEvent) => {
        root.style.left = `${Math.max(0, Math.min(innerWidth - r.width, ev.clientX - dx))}px`;
        root.style.top = `${Math.max(0, Math.min(innerHeight - 40, ev.clientY - dy))}px`;
        root.style.transform = "none";
      };
      head.addEventListener("pointermove", move);
      head.addEventListener("pointerup", () => head.removeEventListener("pointermove", move), { once: true });
    });
  }
  show(ctx);
  queueMicrotask(() => body.focus());
  return { root, show, dispose };
}

type RowFn = (label: string, desc: string, control: HTMLElement) => HTMLElement;
const seg = <T extends string>(value: T, options: [T, string][], pick: (v: T) => void) =>
  el("div", { class: "seg", role: "radiogroup" }, ...options.map(([v, label]) =>
    el("button", { type: "button", role: "radio", class: v === value ? "on" : "", "aria-checked": String(v === value),
                   onclick: () => { if (v !== value) pick(v); } }, label)));
const row: RowFn = (label, desc, control) =>
  el("div", { class: "sd-row" }, el("div", { class: "sd-row-l" }, el("div", { class: "sd-row-t" }, label), el("div", { class: "sd-row-d" }, desc)),
    el("div", { class: "sd-row-c" }, control));

/** The Appearance page's rows (they used to sit in Geral): theme, colour-blind palette, widget style, tab colour and
 *  shape, colour themes. The theme applies at once in this window (setTheme saves it; the other windows follow the
 *  stored setting). */
function appearanceSection(apply: (cmd: string) => void, repaint: () => void): HTMLElement[] {
  const cb = load<string>("pbb.palette", "default") === "cb";
  return [
    el("h3", { class: "sd-sec" }, t("Tema e cores", "Theme and colours")),
    row(t("Tema", "Theme"), t("Moderno (o visual PersonalBB) ou Clássico (o visual de terminal de antes), em todas as janelas. Opções › Tema também alterna.",
                              "Modern (the Moderno look) or Classic (the terminal look from before), in every window. Options › Theme switches it too."),
        seg<Theme>(settings.theme === "classic" ? "classic" : "dark", [["dark", t("Moderno", "Modern")], ["classic", t("Clássico", "Classic")]], (th) => { setTheme(th); repaint(); })),
    row(t("Paleta para daltonismo", "Colour-blind palette"), t("Alta e baixa em azul e laranja em vez de verde e vermelho.",
                                                               "Up and down in blue and orange instead of green and red."),
        seg(cb ? "cb" : "default", [["default", t("Padrão", "Default")], ["cb", t("Azul/laranja", "Blue/orange")]], (v) => apply(`:palette ${v}`))),
    // Widget style, font, widget tab colour / shape, colour theme (user captures 2026-11-12).
    ...appearanceRows(row, repaint),
    el("h3", { class: "sd-sec" }, t("Fontes", "Fonts")),
  ];
}

/** "Geral": the preferences that live in commands (:lang, :ribbon, the workspace options), as reference 8's rows.
 *  Everything about looks is on the Appearance page. */
function general(body: HTMLElement, apply: (cmd: string) => void, _repaint: () => void) {
  const ribbon = load<boolean>("pbb.ribbon", true) !== false;
  body.replaceChildren(
    el("h3", { class: "sd-sec" }, t("Área de trabalho", "Workspace")),
    ...workspaceRows(row, apply),
    el("h3", { class: "sd-sec" }, t("Preferências", "Preferences")),
    row(t("Idioma", "Language"), t("Idioma das telas, das funções e da análise.", "Language of the screens, functions and analysis."),
        seg(settings.lang === "en" ? "en" : "pt", [["pt", "Português"], ["en", "English"]], (v) => apply(`:lang ${v}`))),
    row(t("Faixa de cotações e manchetes", "Ticker ribbon"), t("Cotações da lista W e manchetes rolando acima da barra de status.",
                                                               "W list quotes and headlines scrolling above the status bar."),
        seg(ribbon ? "on" : "off", [["on", t("Ligada", "On")], ["off", t("Desligada", "Off")]], (v) => apply(`:ribbon ${v}`))),
    row(t("Fuso horário", "Time zone"), t("Horas das telas, do relógio e dos avisos (:tz). Outro fuso: o nome IANA, ex. Europe/Paris.",
                                          "Times on the screens, the clock and the notices (:tz). Another zone: its IANA name, e.g. Europe/Paris."),
        tzPicker((z) => apply(`:tz ${z}`))),
    row(t("Atalhos do terminal (aliases)", "Terminal aliases"), t("DES, GP, FA… abrem DESC, CHART, FIN (:alias).", "DES, GP, FA… open DESC, CHART, FIN (:alias)."),
        seg(settings.aliases ? "on" : "off", [["on", t("Ligados", "On")], ["off", t("Desligados", "Off")]], (v) => apply(`:alias ${v}`))),
    row(t("Teclas amarelas F2–F12", "Yellow keys F2–F12"), t("Do app: F2 busca, F8 Equity, F9 Govt, F10 Index, F11 Curncy, F12 Cmdty. Do terminal: F2 Govt, F3 Corp, F5 M-Mkt, F8 Equity, F9 Cmdty, F10 Index, F11 Curncy, F12 Port (a busca fica em Ctrl+K e /).",
                                                                "The app's: F2 search, F8 Equity, F9 Govt, F10 Index, F11 Curncy, F12 Cmdty. The terminal's: F2 Govt, F3 Corp, F5 M-Mkt, F8 Equity, F9 Cmdty, F10 Index, F11 Curncy, F12 Port (search stays on Ctrl+K and /)."),
        seg(settings.yellowKeys === "bloomberg" ? "bloomberg" : "app", [["app", t("Do app", "App")], ["bloomberg", t("Do terminal", "Terminal")]], (v) => apply(`:keys ${v}`))),
    row(t("Favoritos na linha de comando", "Favourites by the command line"), t("Os botões dos comandos favoritos à direita da linha de comando (sempre em Opções › Favoritos).",
                                                                             "The favourite commands' buttons at the right of the command line (always in Options › Favorites)."),
        seg(settings.favBar === false ? "off" : "on", [["on", t("Visíveis", "Shown")], ["off", t("Ocultos", "Hidden")]], (v) => apply(`:favbar ${v}`))),
    row(t("Avisos", "Notices"), t("Avisos de novos alertas, SALT e notícias urgentes; ao ligar, o sistema pede permissão para notificar.",
                                  "Notices of new alerts, SALT and breaking news; switching on asks the system for permission to notify."),
        notifyToggle()),
    row(t("Janelas independentes", "Independent windows"), t("Cada painel numa janela própria; a janela principal vira a barra (:windows).",
                                                            "Each panel in a window of its own; the main window becomes the bar (:windows)."),
        seg(winModeOn() ? "on" : "off", [["on", t("Ligadas", "On")], ["off", t("Desligadas", "Off")]], (v) => apply(`:windows ${v}`))),
    el("p", { class: "sd-more" }, t("Tema, cores, widgets e fontes: Aparência. Chaves e fontes de dados: Conectores.",
                                    "Theme, colours, widgets and fonts: Appearance. Keys and data sources: Connectors.")),
  );
}

/** Common time zones, then a field for any other IANA name. */
const ZONES: [string, string][] = [["America/Sao_Paulo", "São Paulo"], ["America/New_York", "New York"], ["Europe/London", "London"],
  ["Europe/Berlin", "Frankfurt"], ["Asia/Tokyo", "Tokyo"], ["Asia/Hong_Kong", "Hong Kong"], ["UTC", "UTC"]];
const validZone = (z: string) => { try { new Intl.DateTimeFormat("en", { timeZone: z }); return true; } catch { return false; } };
function tzPicker(pick: (zone: string) => void): HTMLElement {
  const cur = settings.tz || "America/Sao_Paulo";
  const known = ZONES.some(([z]) => z === cur);
  const other = el("input", { class: "field", value: known ? "" : cur, placeholder: "Europe/Paris", spellcheck: "false", "aria-label": t("Outro fuso (IANA)", "Other zone (IANA)"),
                              style: { width: "130px" } }) as HTMLInputElement;
  const sel = el("select", { class: "field ap-sel", "aria-label": t("Fuso horário", "Time zone"),
                             onchange: () => { if (sel.value) pick(sel.value); else other.focus(); } },
    ...ZONES.map(([z, l]) => el("option", { value: z, selected: z === cur }, l)),
    el("option", { value: "", selected: !known }, t("Outro…", "Other…"))) as HTMLSelectElement;
  other.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key !== "Enter") return;
    const z = other.value.trim();
    if (validZone(z)) pick(z);
    else { other.setCustomValidity(t("Fuso desconhecido", "Unknown time zone")); other.reportValidity(); }
  });
  other.addEventListener("input", () => other.setCustomValidity(""));
  return el("span", { style: { display: "inline-flex", gap: "6px", alignItems: "center" } }, sel, other);
}

/** In the settings window, :theme and :lang also apply to this window; the main window applies (and saves) them for
 *  itself when it runs the same command. Values come from the FONTS buttons and the Geral rows. */
function applyLocalSetting(line: string) {
  const [key = "", value = ""] = line.slice(1).trim().split(/\s+/);
  if (key.toLowerCase() === "theme" && value) {
    // Two themes: dark and light ("claro"); any other name is dark.
    const th: Theme = /^(light|claro|modern-light)/i.test(value) ? "light" : "dark";
    settings.theme = th;
    document.documentElement.dataset.theme = th;
  } else if (key.toLowerCase() === "lang" && (value === "pt" || value === "en")) settings.lang = value;
  else if (key.toLowerCase() === "palette") {
    if (value === "cb") document.documentElement.dataset.palette = "cb";
    else delete document.documentElement.dataset.palette;
  }
}
