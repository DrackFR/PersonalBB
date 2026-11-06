// Settings window (user's request, 2026-11-02, after Bloomberg's "Advanced Connection Options" window): the technical
// functions open apart from the panels — a row of tabs, the function's own screen and a "Concluir" button at the
// bottom right.
//  * Inside the Tauri app: its own OS window (label "settings"), which is this same app opened with ?settings=<FN>
//    (main.ts stops after mounting this page). It has the thin title bar of the other windows; closing it only hides
//    it, and asking for a settings function again switches its tab and shows it at once.
//  * In a plain browser: a modal over the panels (thin title bar with ×, Esc closes, the bar drags it).
// Each tab renders an ordinary function (FnDef.render) into a View whose body is the content area, so the functions
// themselves are unchanged. A command run from inside switches tab when it is another settings function, applies in
// place when it is a setting (:theme…), otherwise it runs in the main window's panels (the modal closes).
import "./settingsdialog.css";
import { isTauri } from "./api";
import { registry } from "./command";
import { t } from "./format";
import { session } from "./login";
import { settings, type Settings } from "./state";
import { setTitlebarLabel } from "./titlebar";
import type { Ctx, View } from "./types";
import { el } from "./ui";

interface Tab { fn: string; label: [string, string]; admin?: boolean }
const TABS: Tab[] = [
  { fn: "SOURCES", label: ["Conectores", "Connectors"] },
  { fn: "FONTS", label: ["Aparência", "Appearance"] },
  { fn: "STATUS", label: ["Estado", "Status"] },
  { fn: "APIDOC", label: ["API local", "Local API"] },
  { fn: "USERS", label: ["Usuários", "Users"], admin: true },
];
/** Functions that open in the settings window rather than in a panel. */
export const SETTINGS_FNS = new Set(TABS.map((x) => x.fn));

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
    // Kept alive (hidden) after the first opening: switching tab and showing it is instant.
    channel?.postMessage({ type: "tab", fn: ctx.fn, tails: ctx.tails } satisfies Msg);
    await existing.show();
    await existing.unminimize().catch(() => {});
    await existing.setFocus();
    return;
  }
  const url = `index.html?settings=${encodeURIComponent([ctx.fn, ...ctx.tails].join(" "))}`;
  const w = new WebviewWindow(LABEL, { url, title: t("PersonalBB — Configurações", "PersonalBB — Settings"), width: 900, height: 640,
                                       minWidth: 560, minHeight: 380, backgroundColor: "#000000", decorations: false, shadow: true });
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
  const ui = build({ fn: fn.toUpperCase(), tails }, "page", {
    run: (c) => channel?.postMessage({ type: "run", cmd: c } satisfies Msg),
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
  ui = build(ctx, "modal", { run: (c) => { shut(); run(c); }, close: shut, titled: () => {} });
  const overlay = el("div", { class: "sd-overlay" }, ui.root);
  overlay.addEventListener("mousedown", (e) => { if (e.target === overlay) shut(); });
  document.addEventListener("keydown", onKey, true);
  document.body.append(overlay);
  modal = { show: ui.show };
}

function build(ctx: Ctx, mode: "modal" | "page", host: { run: (cmd: string) => void; close: () => void; titled: (s: string) => void }) {
  const admin = !!session?.signed_in && session.role === "admin";
  const tabs = TABS.filter((x) => !x.admin || admin || ctx.fn === x.fn);
  const title = el("span", { class: "sd-title" });
  const tabRow = el("div", { class: "sd-tabs", role: "tablist" });
  const tool = el("div", { class: "sd-tool" });
  const body = el("div", { class: "sd-body", tabindex: "-1" });
  const statusEl = el("span", { class: "sd-status" });
  const done = el("button", { type: "button", class: "sd-done", onclick: () => host.close() }, t("Concluir", "Done"));
  const close = el("button", { type: "button", class: "sd-x", title: t("Fechar (Esc)", "Close (Esc)"), "aria-label": t("Fechar", "Close"),
                               onclick: () => host.close() }, "✕");
  const head = el("div", { class: "sd-head" }, title, close);
  const root = el("div", { class: `sd-win${mode === "page" ? " sd-page" : ""}`, role: "dialog", "aria-modal": mode === "modal" ? "true" : "false" },
    ...(mode === "modal" ? [head] : []), tabRow, tool, body, el("div", { class: "sd-foot" }, statusEl, done));

  let abort: AbortController | null = null;
  let disposers: (() => void)[] = [];
  const dispose = () => {
    abort?.abort();
    disposers.forEach((d) => { try { d(); } catch { /* ignore */ } });
    disposers = [];
  };
  const show = (c: Ctx) => {
    dispose();
    const tab = tabs.find((x) => x.fn === c.fn) ?? tabs[0];
    const name = `${t("Configurações", "Settings")} — ${t(...tab.label)}`;
    title.textContent = name;
    host.titled(name);
    tabRow.replaceChildren(...tabs.map((x) => el("button", {
      type: "button", role: "tab", class: `sd-tab${x === tab ? " on" : ""}`, "aria-selected": String(x === tab),
      onclick: () => show({ fn: x.fn, tails: [] }) }, t(...x.label))));
    tool.replaceChildren();
    statusEl.replaceChildren();
    body.replaceChildren();
    body.scrollTop = 0;
    abort = new AbortController();
    const view: View = {
      panelId: 0,
      ctx: { ...c, fn: tab.fn },
      body,
      tool,
      signal: abort.signal,
      status: (s) => { statusEl.textContent = [s.source, s.base, s.badgeText].filter(Boolean).join(" · "); },
      subtitle: () => {},
      run: (cmd) => {
        const line = cmd.trim();
        // Settings commands (:theme, :lang…) apply here and the tab redraws.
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

/** In the settings window, :theme and :lang also apply to this window; the main window applies (and saves) them for
 *  itself when it runs the same command. Values come from the FONTS buttons, already in their canonical form. */
function applyLocalSetting(line: string) {
  const [key = "", value = ""] = line.slice(1).trim().split(/\s+/);
  if (key.toLowerCase() === "theme" && value) {
    // Two themes: Alternative Terminal ("dark") or The Terminal ("classic", also for any removed theme's name).
    const th: Settings["theme"] = /^(dark|escuro|alt|alternative)/i.test(value) ? "dark" : "classic";
    settings.theme = th;
    document.documentElement.dataset.theme = th;
  } else if (key.toLowerCase() === "lang" && (value === "pt" || value === "en")) settings.lang = value;
}
