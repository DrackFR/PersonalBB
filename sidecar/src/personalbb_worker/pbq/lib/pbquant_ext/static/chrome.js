// Router and the page chrome shared by every page (top bar, settings menu).
import { h, icon, t, SHELL, url, clear, menuButton, prefItems, applyPrefs, brand } from "./core.js";
import { fontDlg } from "./fonts.js";

const PAGES = {
  mgmt: () => import("./mgmt.js"),
  help: () => import("./help.js"),
  project: () => import("./frames.js"),
  app: () => import("./frames.js"),
};

let current = null; // {dispose?}

/** Which page a path belongs to: {page, rest: [segments after the page prefix]}. */
export function parse(pathname = location.pathname) {
  const i = pathname.indexOf("/pbquant");
  const segs = (i >= 0 ? pathname.slice(i + 8) : pathname).split("/").filter(Boolean).map((s) => {
    try { return decodeURIComponent(s); } catch { return s; }
  });
  if (segs.length === 0) return { page: "mgmt", rest: [] };
  if (segs[0] === "help") return { page: "help", rest: segs.slice(1) };
  if (segs[0] === "project" && segs.length >= 2) return { page: "project", rest: [segs.slice(1).join("/")] };
  if (segs[0] === "app" && segs.length >= 2) return { page: "app", rest: [segs.slice(1).join("/")] };
  return { page: "missing", rest: segs };
}

export async function route() {
  const root = document.getElementById("app");
  const { page, rest } = parse();
  if (current && current.dispose) { try { current.dispose(); } catch { /* ignore */ } }
  current = null;
  document.body.dataset.page = page;
  if (page === "missing") {
    clear(root).append(topBar(t("page.notfound")), h("main.notfound", h("h1", t("page.notfound")),
      h("p", t("page.notfound_text")), h("p", h("a.link", { href: SHELL + "/" }, t("page.mgmt")))));
    return;
  }
  const mod = await PAGES[page]();
  clear(root);
  current = (await mod.render(root, page, rest)) || null;
}

/** Same-window navigation inside the shell (help pages). */
export function navigate(path, { replace = false } = {}) {
  const full = path.startsWith(SHELL) ? path : url(path);
  if (replace) history.replaceState(null, "", full); else history.pushState(null, "", full);
  route().then(() => { if (!replace) window.scrollTo(0, 0); });
}
/** A link that navigates inside the shell without a reload (Ctrl/middle click still open a new tab). */
export function navLink(path, text, cls = "link") {
  const a = h("a", { href: url(path), class: cls }, text);
  a.addEventListener("click", (e) => {
    if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    navigate(path);
  });
  return a;
}

/** Top bar: "PBQuant Desktop - <page>" at the left, controls at the right. */
export function topBar(pageName, ...right) {
  return h("header.topbar", { "data-tour": "topbar" },
    h("div.tb-title", brand(), h("span.tb-dash", " - "), h("span.tb-page", pageName)),
    h("div.tb-right", right));
}
/** The gear menu with theme and language. onChange("theme"|"lang"); a language change re-renders the page. */
export function settingsButton(onTheme) {
  const b = h("button.tb-btn.tb-icon", { type: "button", title: t("pref.title"), "aria-label": t("pref.title") }, icon("gear"));
  menuButton(b, () => [...prefItems((what) => {
    if (what === "lang") route();
    else { applyPrefs(); if (onTheme) onTheme(); }
  }), { sep: true }, { label: t("pref.font"), run: () => { fontDlg(); } }]);
  return b;
}
export const tbSep = () => h("span.tb-sep", { "aria-hidden": "true" });
