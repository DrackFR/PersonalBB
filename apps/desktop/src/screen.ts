// The screen kit for functions (styles: screen.css), in the terminal's look: the crimson bar with the security on amber
// and the screen's numbered menus (redBar: "94) Suggested Charts"), the line of amber fields under it (pickField),
// folder tabs (tabsRow) and sub-tabs (subsRow), page tabs (pageTabs), "<n> <GO>" keys for all of them
// (numberKeys), and the sections with a numbered header and a "| GP »" link (boxHead / box / kvRow / kvStrip / fnLink).
// The API is the one the classic screens were built on (FIN, DES, TOP, NSN, SEAR, MODL, WSL…).
import { secLabel } from "./command";
import { t } from "./format";
import { closeMenu, openMenu, type MenuItem } from "./menus";
import { secBox } from "./shell/secbox";
import type { View } from "./types";
import { el } from "./ui";

type Kid = string | HTMLElement | null | undefined | false;

/** "PETR4 BZ Equity", "AAPL US Equity", "CDI Index" — the security at the left of the toolbar. */
export const equityLabel = secLabel;

/** "key 96" — the tooltip part that names the number key of a control. */
const keyTip = (n: number | null | undefined) => (n == null ? null : t(`tecla ${n}`, `key ${n}`));
const tip = (...parts: (string | null | undefined)[]) => parts.filter(Boolean).join(" · ") || undefined;

/** The small filled caret of menu buttons and pick fields (currentColor). */
export function chevron(cls = "fa-dd"): HTMLElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 8 5");
  svg.setAttribute("width", "8");
  svg.setAttribute("height", "5");
  svg.setAttribute("aria-hidden", "true");
  const p = document.createElementNS(ns, "path");
  p.setAttribute("d", "M.5.5h7L4 4.5z");
  p.setAttribute("fill", "currentColor"); // the default black fill vanished on the dark theme
  svg.append(p);
  return el("span", { class: cls }, svg);
}

/** The printed number of a control or section ("94)"). */
const numMark = (n: number | null | undefined) => (n == null ? null : el("span", { class: "scr-n", "aria-hidden": "true" }, `${n})`));

/** A button of the red bar ("96) Actions ▾"); `n` is its number key ("96 <GO>"). */
export function actBtn(n: number | null, label: string, run: (anchor: HTMLElement) => void, o: { arrow?: boolean; disabled?: boolean; title?: string } = {}) {
  return el("button", { type: "button", class: "btn sm ghost fa-act", "data-n": n ?? "", disabled: o.disabled, title: tip(o.title, keyTip(n)),
                        onclick: (e: Event) => run(e.currentTarget as HTMLElement) },
    numMark(n), el("span", { class: "fa-l" }, label), o.arrow ? chevron() : null);
}

/** A toolbar button that opens a menu. */
export const menuAct = (n: number | null, label: string, items: () => MenuItem[], arrow = true) =>
  actBtn(n, label, (a) => openMenu(a, items(), { plain: true, cls: "fa-menu" }), { arrow });

/** The pop-out mark at the left of the bar's title: the panel in a window of its own; in a window, a copy of it in another one
 *  (panels.ts popOut). */
function popMark(): HTMLElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("width", "13");
  svg.setAttribute("height", "13");
  svg.setAttribute("aria-hidden", "true");
  const p = document.createElementNS(ns, "path");
  p.setAttribute("d", "M9.5 2h4.5v4.5M14 2 7.5 8.5M12 9.5V14H2V4h4.5");
  svg.append(p);
  const label = t("Destacar em uma nova janela", "Pop out into a new window");
  return el("button", { type: "button", class: "scr-popout", title: label, "aria-label": label,
                        onclick: (e: Event) => (e.currentTarget as HTMLElement).dispatchEvent(new CustomEvent("pbb:popout", { bubbles: true })) }, svg);
}

/** The screen's crimson bar: [security on amber: a field, secbox.ts] 94) buttons … the screen's title (and page) at the
 *  right. `box`: an amber box of the screen's own (secBox with its own list). */
export function redBar(o: { sec?: string; box?: HTMLElement; acts: HTMLElement[]; right?: Kid[] }) {
  const right = (o.right ?? []).filter(Boolean) as (string | HTMLElement)[];
  return el("div", { class: "fa-bar scr-bar", role: "toolbar" },
    o.box ?? (o.sec ? secBox({ sec: o.sec }) : null),
    ...o.acts,
    el("span", { class: "fa-title" }, right.length ? popMark() : null, ...right));
}

/** The fixed header of a screen (placed in v.tool): toolbar, field line, tabs. */
export const head = (...rows: Kid[]) => el("div", { class: "fa-head" }, ...rows.filter(Boolean) as HTMLElement[]);

export interface TabSpec { label: string; on: boolean; run: () => void; n?: number | null; disabled?: boolean }

/** Folder tabs (kit.css "folder tabs": charcoal, slanted at the right, the open one light grey). */
export const tabsRow = (tabs: TabSpec[]) =>
  el("div", { class: "seg fa-tabs", role: "tablist" }, ...tabs.map((x) =>
    el("button", { type: "button", class: `fa-tab${x.on ? " on" : ""}`, role: "tab", "aria-selected": String(x.on), disabled: x.disabled,
                   title: keyTip(x.n) ?? undefined, onclick: x.run }, numMark(x.n), x.label)));

/** Sub-tabs: under the tabs, a grey band flush with the open one, the open sub-tab a blue block (a dark row on their own). */
export const subsRow = (tabs: TabSpec[]) =>
  el("div", { class: "fa-subs", role: "tablist" }, ...tabs.map((x) =>
    el("button", { type: "button", class: `fa-sub${x.on ? " on" : ""}`, role: "tab", "aria-selected": String(x.on), disabled: x.disabled,
                   title: keyTip(x.n) ?? undefined, onclick: x.run }, numMark(x.n), x.label)));

/** A select-like field: black text on amber and a dark cap with the chevron; a click (or Enter / Space) opens its choices. */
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

/** Section header: "8) Price Chart | GP »" — its number key, the title and the link to the function that opens the
 *  section in full. */
export function boxHead(n: number | null, title: string, link?: { label: string; run: () => void }) {
  return el("div", { class: "sect scr-bh", "data-n": n ?? "", title: link ? undefined : keyTip(n) ?? undefined },
    el("span", { class: "scr-bt" }, numMark(n), title),
    link ? mnChip(link.label, link.run, title, n) : null);
}

/** A section: header and rows. */
export const box = (header: HTMLElement | null, ...rows: Kid[]) =>
  el("section", { class: "scr-box" }, header, ...rows.filter(Boolean) as HTMLElement[]);

const isMissing = (x: Kid) => x === null || x === undefined || x === "" || x === false;

/** Label (amber, left) and value (white, right) on one line; `extra` sits after the label (a date, a currency); a
 *  missing value reads "—". */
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
    el("span", { class: "scr-flt" }, numMark(n), label), el("span", { class: "mn scr-bl" }, fn));

/** A screen's page wrapper. The classic screens were laid out at a fixed width and zoomed to the panel; the new ones
 *  reflow (CSS grid), so this is a plain full-width wrapper now. The arguments stay for the existing callers. */
export function fitCenter(_v: View, content: HTMLElement, _natural = 1000): HTMLElement {
  content.classList.add("scr-fit-in");
  return el("div", { class: "scr-fit" }, content);
}

/** The page line above a screen ("<Back> to Return"). */
export const hintLine = (text: string) => el("div", { class: "scr-hint" }, text);

export const backHint = () => hintLine(t("<Voltar> para retornar", "<Back> to Return"));

/** One line of label/value pairs across the top of a screen ("Vol 54,00%  Percentil p93  σ∞ 41,6% …"): amber labels,
 *  white values. `cls` colours the value (scr-up / scr-down). */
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
                     title: o.keys !== false ? keyTip(j + 1) ?? undefined : undefined, onclick: () => show(j) }, o.keys !== false ? numMark(j + 1) : null, p.label)));
  };
  // PAGE FWD / PAGE BACK (PgDn / PgUp, panels.ts page): the next page while there is one and the page is fully scrolled
  const onPage = (e: Event) => {
    const dir = (e as CustomEvent<number>).detail;
    if (!root.isConnected || root.offsetParent === null) return;
    const pg = built[cur];
    const scroller = pg && [pg, ...pg.querySelectorAll<HTMLElement>("*")].find((n) => n.scrollHeight > n.clientHeight + 2 && /auto|scroll/.test(getComputedStyle(n).overflowY));
    if (scroller && (dir > 0 ? scroller.scrollHeight - scroller.clientHeight - scroller.scrollTop > 2 : scroller.scrollTop > 2)) return;
    let i = cur + dir;
    while (pages[i]?.disabled) i += dir;
    if (!pages[i]) return;
    e.preventDefault();
    show(i);
  };
  v.body.addEventListener("pbb:page", onPage);
  v.onDispose(() => v.body.removeEventListener("pbb:page", onPage));
  if (o.keys !== false) numberKeys(v, (n) => (n >= 1 && n <= pages.length && !pages[n - 1].disabled ? (show(n - 1), true) : false));
  const root = el("div", { class: "scr-pages" }, o.strip ?? null, strip, host);
  show(cur);
  return { el: root, show, current: () => cur };
}
