// The terminal's screen kit for functions (styles: screen.css, classes fa-* and scr-*): the red action bar with the
// security in an amber box and numbered drop-down menus, the line of labelled amber fields under it, numbered tabs and
// blue sub-tabs, "<n> <GO>" keys for them, and the section boxes with a numbered header ("8) Price Chart | GP »").
import { secLabel } from "./command";
import { t } from "./format";
import { closeMenu, openMenu, type MenuItem } from "./menus";
import type { View } from "./types";
import { el } from "./ui";

type Kid = string | HTMLElement | null | undefined | false;

/** "PETR4 BZ Equity", "AAPL US Equity", "CDI Index" — the amber box at the left of the red bar. */
export const equityLabel = secLabel;

const nmark = (n: number | null | undefined) => (n == null ? null : el("span", { class: "nmark" }, `${n})`));

/** A red-bar button: "96) Ações ▾". */
export function actBtn(n: number | null, label: string, run: (anchor: HTMLElement) => void, o: { arrow?: boolean; disabled?: boolean; title?: string } = {}) {
  return el("button", { class: "fa-act", "data-n": n ?? "", disabled: o.disabled, title: o.title,
                        onclick: (e: Event) => run(e.currentTarget as HTMLElement) },
    nmark(n), n == null ? label : ` ${label}`, o.arrow ? el("span", { class: "fa-dd" }, "▾") : null);
}

/** A red-bar button that opens a red drop-down. */
export const menuAct = (n: number | null, label: string, items: () => MenuItem[], arrow = true) =>
  actBtn(n, label, (a) => openMenu(a, items(), { plain: true, cls: "fa-menu" }), { arrow });

/** The red action bar: [amber security box] buttons … right-hand text (the screen's title, "Página 1/4"). */
export function redBar(o: { sec?: string; acts: HTMLElement[]; right?: Kid[] }) {
  return el("div", { class: "fa-bar" },
    o.sec ? el("span", { class: "fa-sec", "data-sec": o.sec }, equityLabel(o.sec)) : null,
    ...o.acts,
    el("span", { class: "fa-title" }, ...(o.right ?? []).filter(Boolean) as (string | HTMLElement)[]));
}

/** The fixed header of a screen (placed in v.tool). */
export const head = (...rows: Kid[]) => el("div", { class: "fa-head" }, ...rows.filter(Boolean) as HTMLElement[]);

export interface TabSpec { label: string; on: boolean; run: () => void; n?: number | null; disabled?: boolean }

/** Grey tabs with slanted edges (the open one light). */
export const tabsRow = (tabs: TabSpec[]) =>
  el("div", { class: "fa-tabs", role: "tablist" }, ...tabs.map((x) =>
    el("button", { class: `fa-tab${x.on ? " on" : ""}`, role: "tab", "aria-selected": String(x.on), disabled: x.disabled, onclick: x.run },
      nmark(x.n), x.n == null ? x.label : ` ${x.label}`)));

/** Blue sub-tabs on the grey band. */
export const subsRow = (tabs: TabSpec[]) =>
  el("div", { class: "fa-subs" }, ...tabs.map((x) =>
    el("button", { class: `fa-sub${x.on ? " on" : ""}`, disabled: x.disabled, onclick: x.run }, nmark(x.n), x.n == null ? x.label : ` ${x.label}`)));

/** An amber field with the grey arrow box; a click opens its choices. */
export function pickField(text: string, items: () => MenuItem[], cls = "") {
  const f: HTMLElement = el("span", { class: `fa-pick ${cls}`, tabindex: "0", onclick: () => openMenu(f, items(), { plain: true, cls: "fa-menu" }) },
    el("span", { class: "fa-fld" }, text), el("span", { class: "fa-arrow" }, "▾"));
  return f;
}

/** "<n> <GO>" for this panel only (while it is the active one): return true when n was handled. */
export function numberKeys(v: View, handle: (n: number) => boolean) {
  const on = (e: Event) => {
    if (!v.body.isConnected || !v.body.closest(".panel.active")) return;
    if (handle((e as CustomEvent<number>).detail)) { e.preventDefault(); closeMenu(); }
  };
  window.addEventListener("pbb:number", on);
  v.onDispose(() => window.removeEventListener("pbb:number", on));
}

/** Section box header: "8) Price Chart | GP »" — the function after the bar opens on click. */
export function boxHead(n: number | null, title: string, link?: { label: string; run: () => void }) {
  return el("div", { class: "scr-bh" }, nmark(n), n == null ? title : ` ${title}`,
    link ? el("span", { class: "scr-bl", role: "button", tabindex: "0", onclick: link.run }, ` | ${link.label} »`) : null);
}

/** A box: header and rows. */
export const box = (header: HTMLElement | null, ...rows: Kid[]) =>
  el("section", { class: "scr-box" }, header, ...rows.filter(Boolean) as HTMLElement[]);

/** Label (amber) and value (white, right-aligned) on one line; `extra` sits after the label (a date, a currency). */
export function kvRow(label: string, value: Kid, extra?: Kid, title?: string) {
  const missing = value === null || value === undefined || value === "" || value === false;
  return el("div", { class: "scr-kv", title },
    el("span", { class: "scr-k" }, label, extra ? el("span", { class: "scr-kx" }, extra) : null),
    el("span", { class: `scr-v${missing ? " muted" : ""}` }, missing ? "—" : value as string | HTMLElement));
}

/** A function link line in white: "6) Demonstrações | FIN »". */
export const fnLink = (n: number | null, label: string, fn: string, run: () => void) =>
  el("div", { class: "scr-fl", role: "button", tabindex: "0", onclick: run }, nmark(n), n == null ? label : ` ${label}`, el("span", { class: "scr-bl" }, ` | ${fn} »`));

/** A screen laid out at a fixed natural width (DES: 1000 px), centred in the panel and scaled (CSS zoom) to the
 *  panel's size, as the terminal draws its pages: larger in a big window, smaller in a small one, always whole in
 *  width and, when it can, in height. Follows panel resizes and content that grows after loading. */
export function fitCenter(v: View, content: HTMLElement, natural = 1000): HTMLElement {
  const box = el("div", { class: "scr-fit" }, content);
  content.classList.add("scr-fit-in");
  content.style.width = `${natural}px`;
  let k = 1;
  const fit = () => {
    if (!box.isConnected) return;
    const st = content.style as CSSStyleDeclaration & { zoom: string };
    st.zoom = "1";
    const w = content.offsetWidth, h = content.scrollHeight;
    const bw = v.body.clientWidth, bh = v.body.clientHeight;
    if (!w || !bw) return;
    const byW = (bw * (bw < 1200 ? 0.97 : 0.86)) / w, byH = (bh - 6) / h;  // narrow windows: use the width
    const next = Math.max(0.72, Math.min(1.9, byW, Math.max(byH, 0.95 * Math.min(byW, 1))));
    k = Math.abs(next - k) < 0.005 ? k : next;
    st.zoom = String(k);
  };
  const ro = new ResizeObserver(() => fit());
  ro.observe(v.body);
  const mo = new MutationObserver(() => requestAnimationFrame(fit));
  mo.observe(content, { childList: true, subtree: true });
  v.onDispose(() => { ro.disconnect(); mo.disconnect(); });
  requestAnimationFrame(fit);
  return box;
}

/** The page line above a screen ("<Back> to Return"). */
export const hintLine = (text: string) => el("div", { class: "scr-hint" }, text);

export const backHint = () => hintLine(t("<Voltar> para retornar", "<Back> to Return"));

/** One line of label/value pairs across the top of a screen ("Vol 54,00%  Percentil p93  σ∞ 41,6% …"): amber labels,
 *  white values, as the terminal's summary lines (instead of KPI cards). `cls` colours the value (scr-up / scr-down). */
export function kvStrip(pairs: ([string, Kid, string?] | null | false)[], title?: string) {
  return el("div", { class: "scr-strip", title }, ...pairs.filter(Boolean).map((p) => {
    const [k, val, cls] = p as [string, Kid, string?];
    return el("span", { class: "scr-si" }, el("span", { class: "scr-k" }, k),
      el("span", { class: `scr-v ${cls ?? ""}` }, val === null || val === undefined || val === false || val === "" ? "—" : val as string | HTMLElement));
  }));
}

export interface PageSpec { label: string; build: () => HTMLElement; disabled?: boolean }

/** Numbered tabs over pages of one screen: each page is built the first time it opens and kept (charts keep their
 *  state), the tab strip stays put and the page fills the rest of the panel — long screens become tabs instead of a
 *  scroll. "<n> <GO>" opens tab n when `keys` is set. Returns the element and a function to open a page. */
export function pageTabs(v: View, pages: PageSpec[], o: { start?: number; keys?: boolean; strip?: HTMLElement | null; key?: string } = {}) {
  const store = o.key ? `pbb.tab.${o.key}` : null;
  let saved = 0;
  try { saved = store ? Number(localStorage.getItem(store) ?? 0) : 0; } catch { /* storage off */ }
  let cur = Math.min(pages.length - 1, Math.max(0, o.start ?? (Number.isFinite(saved) ? saved : 0)));
  const host = el("div", { class: "scr-pages-host" });
  const built: (HTMLElement | null)[] = pages.map(() => null);
  const strip = el("div", { class: "fa-tabs scr-ptabs" });
  const show = (i: number) => {
    if (i < 0 || i >= pages.length || pages[i].disabled) return;
    cur = i;
    try { if (store) localStorage.setItem(store, String(i)); } catch { /* storage off */ }
    if (!built[i]) { built[i] = el("div", { class: "scr-pg" }, pages[i].build()); host.append(built[i]!); }
    built.forEach((b, j) => { if (b) b.hidden = j !== i; });
    strip.replaceChildren(...tabsRow(pages.map((p, j) => ({ label: p.label, n: j + 1, on: j === i, disabled: p.disabled, run: () => show(j) }))).children);
  };
  if (o.keys !== false) numberKeys(v, (n) => (n >= 1 && n <= pages.length && !pages[n - 1].disabled ? (show(n - 1), true) : false));
  const root = el("div", { class: "scr-pages" }, o.strip ?? null, strip, host);
  show(cur);
  return { el: root, show, current: () => cur };
}
