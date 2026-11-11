// The screen kit for functions (styles: screen.css): the one-line toolbar with the security and the screen's menus
// (redBar), the line of labelled fields under it (pickField), segmented tabs (tabsRow) and lighter text sub-tabs
// (subsRow), page tabs (pageTabs), "<n> <GO>" keys for all of them (numberKeys), and the sections with a caps header
// and a mnemonic link chip (boxHead / box / kvRow / kvStrip / fnLink). The API is the one the classic screens were built
// on (FIN, DES, TOP, NSN, SEAR, MODL, WSL…); the look is the design system's (docs/ui-design-system.md): numbers are no
// longer printed, the keys still work and every button's tooltip names its key.
import { secLabel } from "./command";
import { t } from "./format";
import { closeMenu, openMenu, type MenuItem } from "./menus";
import type { View } from "./types";
import { el } from "./ui";

type Kid = string | HTMLElement | null | undefined | false;

/** "PETR4 BZ Equity", "AAPL US Equity", "CDI Index" — the security at the left of the toolbar. */
export const equityLabel = secLabel;

/** "key 96" — the tooltip part that names the number key of a control. */
const keyTip = (n: number | null | undefined) => (n == null ? null : t(`tecla ${n}`, `key ${n}`));
const tip = (...parts: (string | null | undefined)[]) => parts.filter(Boolean).join(" · ") || undefined;

/** The small chevron of menu buttons and pick fields (drawn in currentColor). */
export function chevron(cls = "fa-dd"): HTMLElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 8 5");
  svg.setAttribute("width", "8");
  svg.setAttribute("height", "5");
  svg.setAttribute("aria-hidden", "true");
  const p = document.createElementNS(ns, "path");
  p.setAttribute("d", "M.75.75 4 4 7.25.75");
  svg.append(p);
  return el("span", { class: cls }, svg);
}

/** A toolbar button ("Actions ▾"): a small ghost button; `n` is its number key (in the tooltip, not printed). */
export function actBtn(n: number | null, label: string, run: (anchor: HTMLElement) => void, o: { arrow?: boolean; disabled?: boolean; title?: string } = {}) {
  return el("button", { type: "button", class: "btn sm ghost fa-act", "data-n": n ?? "", disabled: o.disabled, title: tip(o.title, keyTip(n)),
                        onclick: (e: Event) => run(e.currentTarget as HTMLElement) },
    label, o.arrow ? chevron() : null);
}

/** A toolbar button that opens a menu. */
export const menuAct = (n: number | null, label: string, items: () => MenuItem[], arrow = true) =>
  actBtn(n, label, (a) => openMenu(a, items(), { plain: true, cls: "fa-menu" }), { arrow });

/** The screen's toolbar: [security] buttons … the screen's title (and page) at the right, muted caps. The name is the
 *  classic one ("red bar"); it is a plain one-line toolbar now. */
export function redBar(o: { sec?: string; acts: HTMLElement[]; right?: Kid[] }) {
  return el("div", { class: "fa-bar scr-bar", role: "toolbar" },
    o.sec ? el("span", { class: "fa-sec", "data-sec": o.sec, title: o.sec }, equityLabel(o.sec)) : null,
    ...o.acts,
    el("span", { class: "fa-title" }, ...(o.right ?? []).filter(Boolean) as (string | HTMLElement)[]));
}

/** The fixed header of a screen (placed in v.tool): toolbar, field line, tabs. */
export const head = (...rows: Kid[]) => el("div", { class: "fa-head" }, ...rows.filter(Boolean) as HTMLElement[]);

export interface TabSpec { label: string; on: boolean; run: () => void; n?: number | null; disabled?: boolean }

/** Segmented tabs (the kit's .seg: joined blocks, the open one filled with the accent). */
export const tabsRow = (tabs: TabSpec[]) =>
  el("div", { class: "seg fa-tabs", role: "tablist" }, ...tabs.map((x) =>
    el("button", { type: "button", class: `fa-tab${x.on ? " on" : ""}`, role: "tab", "aria-selected": String(x.on), disabled: x.disabled,
                   title: keyTip(x.n) ?? undefined, onclick: x.run }, x.label)));

/** Sub-tabs: a lighter row of text tabs under the tabs (the open one in the accent, underlined). */
export const subsRow = (tabs: TabSpec[]) =>
  el("div", { class: "fa-subs", role: "tablist" }, ...tabs.map((x) =>
    el("button", { type: "button", class: `fa-sub${x.on ? " on" : ""}`, role: "tab", "aria-selected": String(x.on), disabled: x.disabled,
                   title: keyTip(x.n) ?? undefined, onclick: x.run }, x.label)));

/** A select-like field: its text and a chevron; a click (or Enter / Space) opens its choices. */
export function pickField(text: string, items: () => MenuItem[], cls = "") {
  const f: HTMLElement = el("button", { type: "button", class: `field sm fa-pick ${cls}`.trim(), "aria-haspopup": "menu",
                                        onclick: () => openMenu(f, items(), { plain: true, cls: "fa-menu" }) },
    el("span", { class: "fa-fld" }, text), chevron("fa-arrow"));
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

/** A function's mnemonic as a small link chip ("CHART", "FIN"); `title` explains it, `n` is its number key. */
export function mnChip(label: string, run: () => void, title?: string, n?: number | null) {
  return el("button", { type: "button", class: "mn scr-bl", title: tip(title, keyTip(n)),
                        onclick: (e: Event) => { e.stopPropagation(); run(); } }, label);
}

/** Section header: the title in caps (the kit's .sect) and, at its right, the link to the function that opens the
 *  section in full as a mnemonic chip. `n` is the number key of that link (tooltip only). */
export function boxHead(n: number | null, title: string, link?: { label: string; run: () => void }) {
  return el("div", { class: "sect scr-bh", title: link ? undefined : keyTip(n) ?? undefined },
    el("span", { class: "scr-bt" }, title),
    link ? mnChip(link.label, link.run, title, n) : null);
}

/** A section: header and rows. */
export const box = (header: HTMLElement | null, ...rows: Kid[]) =>
  el("section", { class: "scr-box" }, header, ...rows.filter(Boolean) as HTMLElement[]);

const isMissing = (x: Kid) => x === null || x === undefined || x === "" || x === false;

/** Label (muted, left) and value (primary, right) on one 20 px line; `extra` sits after the label (a date, a
 *  currency); a missing value reads "—". */
export function kvRow(label: string, value: Kid, extra?: Kid, title?: string) {
  const missing = isMissing(value);
  return el("div", { class: "scr-kv", title },
    el("span", { class: "scr-k" }, label, extra ? el("span", { class: "scr-kx" }, extra) : null),
    el("span", { class: `scr-v${missing ? " missing" : ""}` }, missing ? "—" : value as string | HTMLElement));
}

/** A link line: the label, then the function's mnemonic chip ("Financial statements  FIN"). */
export const fnLink = (n: number | null, label: string, fn: string, run: () => void) =>
  el("div", { class: "scr-fl", role: "button", tabindex: "0", title: tip(`${fn}`, keyTip(n)), onclick: run,
              onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") { e.preventDefault(); run(); } } },
    el("span", { class: "scr-flt" }, label), el("span", { class: "mn scr-bl" }, fn));

/** A screen's page wrapper. The classic screens were laid out at a fixed width and zoomed to the panel; the new ones
 *  reflow (CSS grid), so this is a plain full-width wrapper now. The arguments stay for the existing callers. */
export function fitCenter(_v: View, content: HTMLElement, _natural = 1000): HTMLElement {
  content.classList.add("scr-fit-in");
  return el("div", { class: "scr-fit" }, content);
}

/** The page line above a screen ("<Back> to Return"). */
export const hintLine = (text: string) => el("div", { class: "scr-hint" }, text);

export const backHint = () => hintLine(t("<Voltar> para retornar", "<Back> to Return"));

/** One line of label/value pairs across the top of a screen ("Vol 54,00%  Percentil p93  σ∞ 41,6% …"): muted labels,
 *  primary values. `cls` colours the value (scr-up / scr-down). */
export function kvStrip(pairs: ([string, Kid, string?] | null | false)[], title?: string) {
  return el("div", { class: "scr-strip", title }, ...pairs.filter(Boolean).map((p) => {
    const [k, val, cls] = p as [string, Kid, string?];
    const missing = isMissing(val);
    return el("span", { class: "scr-si" }, el("span", { class: "scr-k" }, k),
      el("span", { class: `scr-v ${missing ? "missing" : cls ?? ""}`.trim() }, missing ? "—" : val as string | HTMLElement));
  }));
}

export interface PageSpec { label: string; build: () => HTMLElement; disabled?: boolean }

/** Page tabs over pages of one screen (the kit's .tabs strip): each page is built the first time it opens and kept
 *  (charts keep their state), the strip stays put and the page fills the rest of the panel — long screens become tabs
 *  instead of a scroll. "<n> <GO>" opens tab n when `keys` is set. Returns the element and a function to open a page. */
export function pageTabs(v: View, pages: PageSpec[], o: { start?: number; keys?: boolean; strip?: HTMLElement | null; key?: string } = {}) {
  const store = o.key ? `pbb.tab.${o.key}` : null;
  let saved = 0;
  try { saved = store ? Number(localStorage.getItem(store) ?? 0) : 0; } catch { /* storage off */ }
  let cur = Math.min(pages.length - 1, Math.max(0, o.start ?? (Number.isFinite(saved) ? saved : 0)));
  const host = el("div", { class: "scr-pages-host" });
  const built: (HTMLElement | null)[] = pages.map(() => null);
  const strip = el("div", { class: "tabs scr-ptabs", role: "tablist" });
  const show = (i: number) => {
    if (i < 0 || i >= pages.length || pages[i].disabled) return;
    cur = i;
    try { if (store) localStorage.setItem(store, String(i)); } catch { /* storage off */ }
    if (!built[i]) { built[i] = el("div", { class: "scr-pg" }, pages[i].build()); host.append(built[i]!); }
    built.forEach((b, j) => { if (b) b.hidden = j !== i; });
    strip.replaceChildren(...pages.map((p, j) =>
      el("button", { type: "button", class: `tab${j === i ? " on" : ""}`, role: "tab", "aria-selected": String(j === i), disabled: p.disabled,
                     title: o.keys !== false ? keyTip(j + 1) ?? undefined : undefined, onclick: () => show(j) }, p.label)));
  };
  if (o.keys !== false) numberKeys(v, (n) => (n >= 1 && n <= pages.length && !pages[n - 1].disabled ? (show(n - 1), true) : false));
  const root = el("div", { class: "scr-pages" }, o.strip ?? null, strip, host);
  show(cur);
  return { el: root, show, current: () => cur };
}
