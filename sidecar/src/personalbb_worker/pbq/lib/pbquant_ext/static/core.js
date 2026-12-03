// PBQuant Desktop shell: shared helpers (DOM builder, icons, language and theme, formatting, API calls, dialogs,
// menus, toasts). Plain ES module, no build step, no third-party code. Every node is built with createElement and
// textContent: data never goes through innerHTML.

// ---- paths ----------------------------------------------------------------------------------------------------------
// The shell lives at <base>/pbquant/…; <base> is "" unless Jupyter runs with a base_url.
const at = location.pathname.indexOf("/pbquant");
export const BASE = at > 0 ? location.pathname.slice(0, at) : "";
export const SHELL = BASE + "/pbquant";
export const url = (p) => BASE + p;
/** URL-encode each segment of a slash-separated path. */
export const encPath = (p) => String(p).split("/").filter((s) => s !== "").map(encodeURIComponent).join("/");

// ---- DOM ------------------------------------------------------------------------------------------------------------
/**
 * h("div.cls#id", {attrs, on: {click}}, ...children). Attribute values are set with setAttribute / properties;
 * children are nodes, strings (text nodes) or arrays; null/false are skipped.
 */
export function h(tag, attrs, ...kids) {
  let m = /^([a-z0-9-]+)?((?:[.#][\w-]+)*)$/i.exec(tag);
  const el = document.createElement((m && m[1]) || "div");
  if (m && m[2]) for (const part of m[2].match(/[.#][\w-]+/g)) {
    if (part[0] === ".") el.classList.add(part.slice(1)); else el.id = part.slice(1);
  }
  if (attrs && (typeof attrs !== "object" || attrs instanceof Node || Array.isArray(attrs))) { kids.unshift(attrs); attrs = null; }
  if (attrs) for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "on") { for (const [ev, fn] of Object.entries(v)) el.addEventListener(ev, fn); }
    else if (k === "class") { for (const c of String(v).split(/\s+/)) if (c) el.classList.add(c); }
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k === "dataset") Object.assign(el.dataset, v);
    else if (k in el && !k.startsWith("aria") && k !== "list" && k !== "form" && typeof v !== "string") el[k] = v;
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  add(el, kids);
  return el;
}
function add(el, kids) {
  for (const k of kids) {
    if (k === null || k === undefined || k === false) continue;
    if (Array.isArray(k)) add(el, k);
    else el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  }
}
export const clear = (el) => { while (el.firstChild) el.firstChild.remove(); return el; };
export const swap = (el, ...kids) => { clear(el); add(el, kids); return el; };

// ---- icons (24-unit stroke paths, drawn with currentColor) ------------------------------------------------------------
const ICONS = {
  plus: ["M12 5v14", "M5 12h14"],
  rename: ["M4 20h4l10-10-4-4L4 16z", "M13.5 6.5l4 4"],
  copy: ["M8 8h11v12H8z", "M5 16V4h11"],
  send: ["M4 12l16-8-6 16-3-7z", "M11 13l9-9"],
  import: ["M12 3v12", "M7 10l5 5 5-5", "M4 15v5h16v-5"],
  camera: ["M4 8h4l2-3h4l2 3h4v11H4z", "M12 17a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7z"],
  revert: ["M4 5v5h5", "M5 10a8 8 0 1 1 1 6"],
  trash: ["M5 7h14", "M10 7V4h4v3", "M7 7l1 13h8l1-13"],
  check: ["M5 12l5 5 9-10"],
  refresh: ["M20 6v5h-5", "M19 11a7 7 0 1 0-2 5"],
  search: ["M10.5 17a6.5 6.5 0 1 0 0-13 6.5 6.5 0 0 0 0 13z", "M15.5 15.5L20 20"],
  down: ["M6 9l6 6 6-6"],
  left2: ["M11 6l-6 6 6 6", "M18 6l-6 6 6 6"],
  right2: ["M6 6l6 6-6 6", "M13 6l6 6-6 6"],
  help: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M9.5 9a2.5 2.5 0 1 1 3.5 2.3c-.7.3-1 .9-1 1.7", "M12 17h.01"],
  tour: ["M3 6l6-2 6 2 6-2v14l-6 2-6-2-6 2z", "M9 4v14", "M15 6v14"],
  gear: ["M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z", "M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1"],
  external: ["M14 4h6v6", "M20 4l-9 9", "M18 14v6H4V6h6"],
  open: ["M7 4l12 8-12 8z"],
  x: ["M6 6l12 12", "M18 6L6 18"],
  kernel: ["M7 7h10v10H7z", "M10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4"],
  info: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M12 11v6", "M12 7.5h.01"],
  apps: ["M4 4h7v7H4z", "M13 4h7v7h-7z", "M4 13h7v7H4z", "M13 13h7v7h-7z"],
  folder: ["M3 6h7l2 2h9v11H3z"],
  publish: ["M12 15V4", "M7 9l5-5 5 5", "M5 20h14"],
  warn: ["M12 3l10 18H2z", "M12 10v5", "M12 18h.01"],
  book: ["M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z", "M4 19V5"],
};
const SVGNS = "http://www.w3.org/2000/svg";
export function icon(name, cls = "ico") {
  const svg = document.createElementNS(SVGNS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  svg.setAttribute("class", cls);
  for (const d of ICONS[name] || []) {
    const p = document.createElementNS(SVGNS, "path");
    p.setAttribute("d", d);
    svg.append(p);
  }
  return svg;
}

// ---- preferences: language and theme --------------------------------------------------------------------------------
const store = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode: the choice lasts for this page */ } },
};
export const prefs = store;
const q = new URLSearchParams(location.search);
for (const [param, key, ok] of [["lang", "pbquant.lang", ["pt", "en"]], ["theme", "pbquant.theme", ["dark", "light"]]]) {
  const v = (q.get(param) || "").toLowerCase();
  if (ok.includes(v)) store.set(key, v);
}
export let lang = store.get("pbquant.lang") === "en" ? "en" : "pt";
export let theme = store.get("pbquant.theme") === "light" ? "light" : "dark";
export const LI = () => (lang === "en" ? 1 : 0);
export const locale = () => (lang === "en" ? "en-US" : "pt-BR");
export function applyPrefs() {
  document.documentElement.lang = lang === "en" ? "en" : "pt-BR";
  document.documentElement.dataset.theme = theme;
}
export function setLang(v) { lang = v === "en" ? "en" : "pt"; store.set("pbquant.lang", lang); applyPrefs(); }
export function setTheme(v) { theme = v === "light" ? "light" : "dark"; store.set("pbquant.theme", theme); applyPrefs(); }

let STRINGS = {};
export async function loadStrings() {
  const r = await fetch(SHELL + "/static/i18n.json", { credentials: "same-origin" });
  if (!r.ok) throw new Error("i18n.json: HTTP " + r.status);
  STRINGS = await r.json();
}
/** Text for a key in the current language; {name} placeholders are filled from vars. */
export function t(key, vars) {
  const pair = STRINGS[key];
  let s = pair ? pair[LI()] || pair[0] : key;
  if (vars) s = s.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? String(vars[k]) : m));
  return s;
}
/** Pick the current language from a [pt, en] pair (as the API sends them); plain strings pass through. */
export function L(v) {
  if (Array.isArray(v)) return v[LI()] || v[0] || "";
  return v == null ? "" : String(v);
}

// ---- formatting -----------------------------------------------------------------------------------------------------
export const fmtNum = (n, d = 0) => new Intl.NumberFormat(locale(), { minimumFractionDigits: d, maximumFractionDigits: d }).format(n);
export function fmtBytes(b) {
  if (b == null || isNaN(b)) return "—";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0, v = Number(b);
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return fmtNum(v, i === 0 || v >= 100 ? 0 : 1) + " " + u[i];
}
const sameDay = (a, b) => a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
export function fmtTime(sec) {
  return new Intl.DateTimeFormat(locale(), { hour: "2-digit", minute: "2-digit" }).format(new Date(sec * 1000));
}
export function fmtDate(sec) {
  if (!sec) return "—";
  return new Intl.DateTimeFormat(locale(), { day: "2-digit", month: "short", year: "numeric" }).format(new Date(sec * 1000));
}
/** "Today 10:32", "Yesterday 09:15", or "14 Apr 2025 10:32". */
export function fmtWhen(sec) {
  if (!sec) return "—";
  const d = new Date(sec * 1000), now = new Date();
  const y = new Date(now); y.setDate(now.getDate() - 1);
  if (sameDay(d, now)) return t("date.today") + " " + fmtTime(sec);
  if (sameDay(d, y)) return t("date.yesterday") + " " + fmtTime(sec);
  return new Intl.DateTimeFormat(locale(), { day: "2-digit", month: "2-digit", year: "numeric" }).format(d) + " " + fmtTime(sec);
}
export const fmtFull = (sec) => (sec ? new Intl.DateTimeFormat(locale(), { dateStyle: "full", timeStyle: "short" }).format(new Date(sec * 1000)) : "");
export function fmtDuration(s) {
  s = Math.max(0, Math.floor(s));
  const d = Math.floor(s / 86400), hh = Math.floor((s % 86400) / 3600), mm = Math.floor((s % 3600) / 60);
  if (d) return `${d}d ${hh}h`;
  if (hh) return `${hh}h ${String(mm).padStart(2, "0")}m`;
  return `${mm}m ${String(s % 60).padStart(2, "0")}s`;
}

// ---- API ------------------------------------------------------------------------------------------------------------
export class ApiError extends Error {
  constructor(status, message, data) { super(message); this.status = status; this.data = data; }
  get workerDown() { return this.status === 0 || this.status === 502 || this.status === 503 || this.status === 504; }
}
/** Jupyter wants the _xsrf cookie value back in X-XSRFToken on every non-GET request. */
export function xsrf() {
  const m = document.cookie.match(/(?:^|;\s*)_xsrf=([^;]*)/);
  return m ? decodeURIComponent(m[1]) : "";
}
/**
 * fetch + JSON. path is absolute from the site root without the base ("/pbquant/api/projects", "/api/kernels").
 * Throws ApiError with a message in the current language.
 */
export async function api(path, { method = "GET", body, signal } = {}) {
  const headers = { Accept: "application/json" };
  const opts = { method, headers, credentials: "same-origin", cache: "no-store", signal };
  if (body !== undefined) { headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
  if (method !== "GET" && method !== "HEAD") { const x = xsrf(); if (x) headers["X-XSRFToken"] = x; }
  let r;
  try { r = await fetch(url(path), opts); }
  catch (e) {
    if (e && e.name === "AbortError") throw e;
    throw new ApiError(0, t("err.network"));
  }
  let data = null;
  if (r.status !== 204) {
    const txt = await r.text();
    if (txt) { try { data = JSON.parse(txt); } catch { data = null; } }
  }
  if (!r.ok) throw new ApiError(r.status, errorText(r.status, data), data);
  return data;
}
/** GET a static JSON file of the shell (full path, base included). */
export async function fetchJSON(full) {
  let r;
  try { r = await fetch(full, { credentials: "same-origin", cache: "no-cache" }); } catch { throw new ApiError(0, t("err.network")); }
  if (!r.ok) throw new ApiError(r.status, errorText(r.status, null));
  return r.json();
}
function errorText(status, data) {
  if (status === 502 || status === 503 || status === 504) return t("err.worker_down");
  if (status === 401 || status === 403) return (data && data.error) ? `${t("err.auth")} (${data.error})` : t("err.auth");
  if (data && typeof data.error === "string" && data.error) return data.error;
  if (data && typeof data.message === "string" && data.message) return data.message;
  if (status === 404) return t("err.not_found");
  return t("err.http", { status });
}

// ---- state boxes (loading / empty / error) ----------------------------------------------------------------------------
export function stateBox(kind, text, retry) {
  const box = h("div.state", { class: "state-" + kind, role: kind === "error" ? "alert" : "status" },
    kind === "loading" ? h("span.spin", { "aria-hidden": "true" }) : kind === "error" ? icon("warn") : null,
    h("span.state-text", text));
  if (retry) box.append(h("button.btn.sm", { type: "button", on: { click: retry } }, icon("refresh"), t("act.retry")));
  return box;
}
export const loading = () => stateBox("loading", t("state.loading"));
export function errorBox(err, retry) {
  const msg = err instanceof ApiError || (err && err.message) ? err.message : String(err);
  return stateBox("error", msg, retry);
}

// ---- toasts ---------------------------------------------------------------------------------------------------------
let toastHost;
export function toast(text, kind = "ok", ms = 4500) {
  if (!toastHost) { toastHost = h("div.toasts", { role: "status", "aria-live": "polite" }); document.body.append(toastHost); }
  const el = h("div.toast", { class: "toast-" + kind }, text);
  toastHost.append(el);
  setTimeout(() => el.remove(), ms);
}

// ---- dialogs (native <dialog>: focus stays inside, Escape closes) ----------------------------------------------------
/**
 * dialog({title, body: Node|Node[], actions: [{label, kind: "primary"|"danger"|"", run: async () => result|false}],
 *         cancel: label|false, wide}) → Promise(result of the action, or null when cancelled).
 * An action's run() may throw: the message is shown in the dialog and it stays open. Returning false keeps it open.
 */
export function dialog({ title, body, actions = [], cancel = t("act.cancel"), wide = false, initial }) {
  return new Promise((resolve) => {
    const err = h("div.dlg-err", { role: "alert" });
    const foot = h("div.dlg-foot");
    const dlg = h("dialog.dlg", { class: wide ? "wide" : null, "aria-labelledby": "dlg-title" },
      h("form.dlg-form", { method: "dialog", on: { submit: (e) => { e.preventDefault(); const p = actions.find((a) => a.default) || actions[0]; if (p) runAction(p); } } },
        h("div.dlg-head", h("span#dlg-title", title),
          h("button.ibtn.sm", { type: "button", "aria-label": t("act.close"), on: { click: () => close(null) } }, icon("x"))),
        h("div.dlg-body", body), err, foot));
    let done = false;
    const close = (v) => { if (done) return; done = true; dlg.close(); dlg.remove(); resolve(v); };
    dlg.addEventListener("cancel", (e) => { e.preventDefault(); close(null); });
    const btns = [];
    async function runAction(a) {
      if (btns.some((b) => b.disabled)) return;
      err.textContent = "";
      btns.forEach((b) => (b.disabled = true));
      try {
        const v = a.run ? await a.run() : true;
        if (v === false) { btns.forEach((b) => (b.disabled = false)); return; }
        close(v === undefined ? true : v);
      } catch (e) {
        err.textContent = e && e.message ? e.message : String(e);
        btns.forEach((b) => (b.disabled = false));
        const field = dlg.querySelector(".dlg-body input:not([type=radio]):not([readonly]), .dlg-body textarea, .dlg-body select");
        (field || btns[btns.length - 1] || dlg).focus(); // the clicked button was disabled meanwhile: focus fell to <body>
      }
    }
    if (cancel !== false) foot.append(h("button.btn", { type: "button", on: { click: () => close(null) } }, cancel));
    for (const a of actions) {
      const b = h("button.btn", { type: a.default || a === actions[0] ? "submit" : "button", class: a.kind || null,
        on: { click: (e) => { e.preventDefault(); runAction(a); } } }, a.label);
      btns.push(b);
      foot.append(b);
    }
    document.body.append(dlg);
    dlg.showModal();
    const first = initial ? dlg.querySelector(initial) : dlg.querySelector(".dlg-body input, .dlg-body select, .dlg-body textarea");
    (first || btns[btns.length - 1] || dlg).focus();
    if (first && first.select) first.select();
  });
}
export function confirmDlg({ title, text, ok, kind = "primary" }) {
  return dialog({ title, body: Array.isArray(text) ? text.map((p) => h("p", p)) : h("p", text), actions: [{ label: ok, kind, run: () => true }] });
}
/** A labelled text field for dialogs. */
export function fieldRow(label, input, hint) {
  const id = "f" + Math.random().toString(36).slice(2, 8);
  input.id = id;
  return h("div.frow", h("label", { for: id }, label), input, hint ? h("div.hint", hint) : null);
}

// ---- dropdown menus -------------------------------------------------------------------------------------------------
/**
 * menuButton(button, () => items): items are {label, run, disabled, sep, hint, danger} or nodes. Arrow keys move,
 * Enter/Space run, Escape closes and gives focus back to the button.
 */
export function menuButton(btn, build) {
  btn.setAttribute("aria-haspopup", "menu");
  btn.setAttribute("aria-expanded", "false");
  let menu = null;
  const close = (focus) => {
    if (!menu) return;
    menu.remove(); menu = null;
    btn.setAttribute("aria-expanded", "false"); btn.classList.remove("open");
    document.removeEventListener("pointerdown", outside, true);
    if (focus) btn.focus();
  };
  const outside = (e) => { if (menu && !menu.contains(e.target) && !btn.contains(e.target)) close(false); };
  const open = async (focusFirst) => {
    const items = await build();
    menu = h("div.menu", { role: "menu" });
    for (const it of items) {
      if (!it) continue;
      if (it instanceof Node) { menu.append(it); continue; }
      if (it.sep) { menu.append(h("div.menu-sep", { role: "separator" })); continue; }
      if (it.heading) { menu.append(h("div.menu-head", it.heading)); continue; }
      const mi = h("button.menu-item", { type: "button", role: it.checked !== undefined ? "menuitemradio" : "menuitem", tabindex: "-1",
        "aria-checked": it.checked !== undefined ? String(!!it.checked) : null, disabled: !!it.disabled, class: it.danger ? "danger" : null,
        title: it.title || null,
        on: { click: () => { close(true); it.run && it.run(); } } },
        it.icon ? icon(it.icon) : h("span.ico-sp"), h("span.mi-label", it.label), it.hint ? h("span.mi-hint", it.hint) : null);
      menu.append(mi);
    }
    menu.addEventListener("keydown", (e) => {
      const list = [...menu.querySelectorAll(".menu-item:not(:disabled), .menu [data-menu-focus]")];
      const i = list.indexOf(document.activeElement);
      if (e.key === "ArrowDown") { e.preventDefault(); (list[(i + 1) % list.length] || list[0])?.focus(); }
      else if (e.key === "ArrowUp") { e.preventDefault(); (list[(i - 1 + list.length) % list.length] || list[0])?.focus(); }
      else if (e.key === "Home") { e.preventDefault(); list[0]?.focus(); }
      else if (e.key === "End") { e.preventDefault(); list[list.length - 1]?.focus(); }
      else if (e.key === "Escape" || e.key === "Tab") { e.preventDefault(); close(true); }
    });
    document.body.append(menu);
    const r = btn.getBoundingClientRect();
    const mw = menu.offsetWidth;
    menu.style.top = Math.round(r.bottom + 1) + "px";
    menu.style.left = Math.round(Math.max(4, Math.min(r.left, innerWidth - mw - 4))) + "px";
    btn.setAttribute("aria-expanded", "true"); btn.classList.add("open");
    document.addEventListener("pointerdown", outside, true);
    const first = menu.querySelector(".menu-item:not(:disabled), [data-menu-focus]");
    if (focusFirst && first) first.focus(); else menu.tabIndex = -1, (first || menu).focus();
  };
  btn.addEventListener("click", () => (menu ? close(true) : open(true)));
  btn.addEventListener("keydown", (e) => { if (e.key === "ArrowDown" && !menu) { e.preventDefault(); open(true); } });
  window.addEventListener("blur", () => close(false));
  window.addEventListener("resize", () => close(false));
  return { close, refresh: async () => { if (menu) { close(false); await open(true); } } };
}

// ---- small pieces ---------------------------------------------------------------------------------------------------
/** A text span that truncates with an ellipsis and shows the whole text as a tooltip. */
export const trunc = (text, tag = "span") => h(tag + ".trunc", { title: text }, text);
/** The wordmark: "PB" bold, "Quant" regular, "Desktop" light. */
export const brand = () => h("span.brand", h("b", "PB"), "Quant", h("span.brand-d", " Desktop"));
/** Open a shell page in a new window/tab (the terminal's webview opens these as new windows). */
export function openWindow(path) {
  // not "noopener": with it window.open returns null even when the window opened, and the fallback below would then
  // also navigate this page away
  const w = window.open(url(path), "_blank");
  if (w) { try { w.opener = null; } catch { /* ignore */ } } else location.assign(url(path));
}
/** Settings menu items shared by every page: theme and language. Calls onChange after a change. */
export function prefItems(onChange) {
  return [
    { heading: t("pref.theme") },
    { label: t("pref.dark"), checked: theme === "dark", run: () => { setTheme("dark"); onChange("theme"); } },
    { label: t("pref.light"), checked: theme === "light", run: () => { setTheme("light"); onChange("theme"); } },
    { sep: true },
    { heading: t("pref.lang") },
    { label: "Português (Brasil)", checked: lang === "pt", run: () => { setLang("pt"); onChange("lang"); } },
    { label: "English", checked: lang === "en", run: () => { setLang("en"); onChange("lang"); } },
  ];
}
export function debounce(fn, ms = 150) {
  let tm;
  return (...a) => { clearTimeout(tm); tm = setTimeout(() => fn(...a), ms); };
}
/** Strip diacritics and lower-case, for search. */
export const fold = (s) => String(s || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
