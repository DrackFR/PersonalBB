// "Related Functions" of a panel (opened from its security's drop-down or the window's navigation row). The lists come from
// shell/relfns.ts: by the security's asset class, or — on a function without one (WEI, TOP…) — the functions related to it
// and the last security's main ones; a small panel gets the one-column menu of reference #35, free-standing over it. The
// terminal's grey-framed window — light title bar, the security in white with the cyan line "Main Menu of Functions >
// Equities" under it, then two columns of numbered functions ("1) DESC  Description": white mnemonic, amber title) under
// their categories (a heading opens that category of the Function Menu), "More Related Functions…" (every function that takes
// a security) and a Close button. An arrow mark on the main ones, Shift+click or Shift+Enter opens the function in a new
// panel; the panel's current function is underlined. Number + <GO>, ↑/↓ + Enter, a click or Esc.
// Styles: design/panel.css, shell/relmenu.css.
import { registry, secLabel } from "./command";
import { t } from "./format";
import { warmUrl } from "./nextsteps";
import { warmOnHover } from "./prefetch";
import { catLabel, catOf, type Cat } from "./shell/fncats";
import { CLASS_NAME, assetClass, columnsFor, commandFor, relTitle, relatedFor, relatedToFn, type RelItem } from "./shell/relfns";
import "./shell/relmenu.css";
import { el } from "./ui";

/** What "More Related Functions…", a heading or a breadcrumb opens in the Function Menu. */
export interface GalleryAsk {
  cat?: Cat | "all";
  /** Cards run with this security. */
  sec?: string;
  /** Only functions that take a security. */
  needsSec?: boolean;
}

export interface RelatedHost {
  /** The menu's security; null: the functions related to `current`, a function without one. */
  security: string | null;
  current?: string;
  /** Function mode: the last security used, offered as a section of its own. */
  last?: string | null;
  run(cmd: string): void;
  /** Open in a new panel of the workspace (the arrow mark; it opened a tab here before 2026-11-11). */
  runInNewPanel(cmd: string): void;
  /** The function gallery (the breadcrumb links, the category headings, "More Related Functions…"). */
  gallery(o: GalleryAsk): void;
}

/** A panel smaller than this shows the one-column menu. */
const SMALL = 420;
/** Two columns of a function without a security: its related functions, then the rest of its category. */
function functionColumns(fn: string, last: string | null): RelItem[][] {
  const list = relatedToFn(fn, last ? 16 : 24).map((code): RelItem => ({ fn: code }));
  const cat = catOf(fn), cut = Math.ceil(list.length / 2);
  const first: RelItem[] = [{ head: [`Relacionadas a ${fn}`, `Related to ${fn}`], cat }, ...list.slice(0, cut)];
  const second: RelItem[] = list.length > cut ? [{ head: catLabel(cat), cat }, ...list.slice(cut)] : [];
  return [first, second];
}

const arrowIcon = () => {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("width", "15");
  svg.setAttribute("height", "15");
  const p = document.createElementNS(ns, "path");
  // A solid arrow pointing up-left with a short shaft (the reference's launch mark)
  p.setAttribute("d", "M2 2 L11 3.2 L8.1 6.1 L14 12 L12 14 L6.1 8.1 L3.2 11 Z");
  svg.append(p);
  return svg;
};

/** Open the menu over `panel` (below its quote lines). Returns a pick(n) for "<n> <GO>" and the closer. */
export function openRelated(panel: HTMLElement, below: HTMLElement | null, host: RelatedHost): { pick: (n: number) => boolean; close: () => void } {
  panel.querySelector(".rfm")?.remove();
  const sec = host.security, fn = host.current ?? "";
  const small = panel.clientWidth < SMALL || panel.clientHeight < SMALL;
  const rows: { n: number; go: () => void; node: HTMLElement; newPanel?: () => void }[] = [];
  let n = 0, sel = -1;
  const run = (cmd: string) => { close(); host.run(cmd); };
  const ask = (o: GalleryAsk) => { close(); host.gallery(o); };
  const row = (code: string, star: boolean, security: string | null): HTMLElement => {
    const def = registry.get(code.split(" ")[0])!;
    const k = ++n;
    const cmd = commandFor(code, security);
    const inNew = () => { close(); host.runInNewPanel(cmd); };
    const node = el("div", { class: `rfm-row${code === host.current ? " on" : ""}`, role: "menuitem", title: cmd, "data-cmd": cmd,
                             onclick: (e: MouseEvent) => (e.shiftKey || e.ctrlKey || e.metaKey ? inNew() : run(cmd)),
                             ...warmOnHover(def.needsSecurity && security ? warmUrl(code, security) : null) },
      el("span", { class: "rfm-ar" }, star ? el("span", { role: "button", title: t("Abrir num novo painel", "Open in a new panel"),
        onclick: (e: Event) => { e.stopPropagation(); inNew(); } }, arrowIcon()) : null),
      el("span", { class: "rfm-n" }, `${k})`),
      el("span", { class: "rfm-fn" }, code),
      el("span", { class: "rfm-d" }, relTitle(code, security)));
    rows.push({ n: k, go: () => run(cmd), node, newPanel: inNew });
    return node;
  };
  const column = (items: RelItem[], security: string | null) => items.map((it) => ("head" in it
    ? el("div", { class: "rfm-head", role: "button", title: t("Abrir o Menu de Funções nesta categoria", "Open the Function Menu on this category"),
                  onclick: () => ask({ cat: it.cat, ...(security ? { sec: security } : {}) }) }, el("span", { class: "rfm-ht" }, t(...it.head)))
    : row(it.fn, !!it.star, security)));
  const label = sec ? secLabel(sec) : fn;
  const def = registry.get(fn);
  let columns: HTMLElement[];
  if (small) {
    // #35: a short list in one column
    const list = sec ? relatedFor(sec).slice(0, 5).map((x) => x.fn) : relatedToFn(fn, 5);
    columns = [el("div", { class: "rfm-col" }, ...list.map((code) => row(code, false, sec)))];
  } else if (sec) columns = columnsFor(sec).map((c) => el("div", { class: "rfm-col" }, ...column(c, sec)));
  else {
    const last = host.last ?? null;
    columns = functionColumns(fn, last).map((c, i) => el("div", { class: "rfm-col" }, ...column(c, null),
      ...(i === 1 && last ? [...column([{ head: [secLabel(last), secLabel(last)], cat: "all" }], last),
                             ...relatedFor(last).slice(0, 5).map((x) => row(x.fn, false, last))] : [])));
  }
  const link = (text: string, o: GalleryAsk) => el("span", { class: "rfm-link", role: "button", onclick: () => ask(o) }, text);
  const moreGo = () => ask(sec ? { cat: "all", sec, needsSec: true } : { cat: catOf(fn) });
  const more = el("div", { class: "rfm-more", role: "menuitem", onclick: moreGo },
    el("span", { class: "rfm-n" }, `${n + 1})`), el("span", { class: "rfm-d" }, t("Mais funções relacionadas…", "More Related Functions…")));
  rows.push({ n: n + 1, go: moreGo, node: more });
  const closeTip = t("Fechar (Esc)", "Close (Esc)");
  const root = el("div", { class: `rfm${small ? " rfm-small" : ""}`, role: "dialog", tabindex: "-1", "aria-label": t("Funções relacionadas", "Related functions") },
    el("div", { class: "rfm-top" }, el("span", {}, t("Funções relacionadas", "Related Functions")),
      el("button", { type: "button", class: "rfm-x", title: closeTip, "aria-label": closeTip, onclick: () => close() }, "×")),
    el("div", { class: "rfm-body" },
      el("div", { class: "rfm-sec" }, label, sec || !def ? null : el("span", { class: "rfm-sect" }, ` ${t(...def.title)}`)),
      el("div", { class: "rfm-crumbs" }, link(t("Menu principal de funções", "Main Menu of Functions"), { cat: "all", ...(sec ? { sec } : {}) }), el("span", { "aria-hidden": "true" }, ">"),
        sec ? link(t(...CLASS_NAME[assetClass(sec)]), { cat: "all", sec, needsSec: true }) : link(t(...catLabel(catOf(fn))), { cat: catOf(fn) })),
      el("div", { class: "rfm-cols" }, ...columns),
      more),
    el("div", { class: "rfm-foot" }, el("button", { type: "button", class: "bb-modal-btn", title: closeTip, onclick: () => close() }, t("Fechar", "Close"))));
  /** Fit the menu to the panel: measured at its natural size, then scaled (CSS zoom) to the room below the quote
   *  lines — smaller in a small window, up to a little larger in a big one; it scrolls only below 60 %. */
  const place = () => {
    if (small) {
      // free-standing: centred over the panel, inside the window
      const p = panel.getBoundingClientRect(), w = root.offsetWidth, hh = root.offsetHeight;
      root.style.left = `${Math.round(Math.max(4, Math.min(p.left + (p.width - w) / 2, innerWidth - w - 4)))}px`;
      root.style.top = `${Math.round(Math.max(4, Math.min(p.top + (p.height - hh) / 2, innerHeight - hh - 4)))}px`;
      root.style.maxHeight = `${innerHeight - 8}px`;
      return;
    }
    const top = below ? below.offsetTop + below.offsetHeight : 0;
    root.style.top = `${top}px`;
    root.style.setProperty("--rfm-top", `${top}px`);
    const st = root.style as CSSStyleDeclaration & { zoom: string };
    st.zoom = "1";
    st.maxHeight = "none";
    st.maxWidth = "none";
    const w = root.offsetWidth, h = root.scrollHeight;
    const aw = panel.clientWidth - 2, ah = panel.clientHeight - top - 2;
    if (!w || !h || aw <= 0 || ah <= 0) return;
    const fitK = Math.min(1.25, aw / w, ah / h) * 0.99;  // a hair under, so rounding never adds a scrollbar
    const k = Math.max(0.6, fitK);
    st.zoom = String(k);
    st.overflow = fitK < 0.6 ? "auto" : "hidden";
    st.maxWidth = `${aw / k}px`;
    st.maxHeight = `${ah / k}px`;
    st.top = `${top / k}px`;  // zoom scales the offset too
  };
  const fit = new ResizeObserver(() => { if (root.isConnected) place(); });
  const mark = (i: number) => {
    sel = (i + rows.length) % rows.length;
    rows.forEach((r, j) => r.node.classList.toggle("sel", j === sel));
    rows[sel].node.scrollIntoView({ block: "nearest" });
  };
  root.addEventListener("keydown", (e) => {
    if (e.key === "Escape") close();
    else if (e.key === "ArrowDown") mark(sel + 1);
    else if (e.key === "ArrowUp") mark(sel < 0 ? rows.length - 1 : sel - 1);
    else if (e.key === "Home") mark(0);
    else if (e.key === "End") mark(rows.length - 1);
    else if (e.key === "Enter" && sel >= 0) (e.shiftKey && rows[sel].newPanel ? rows[sel].newPanel! : rows[sel].go)();
    else return;
    e.preventDefault();
    e.stopPropagation();
  });
  // the control that opened it ([data-rfm]: the navigation row) toggles it itself
  const away = (e: MouseEvent) => { if (!root.contains(e.target as Node) && !(e.target as Element).closest?.("[data-rfm]")) close(); };
  function close() {
    fit.disconnect();
    root.remove();
    document.removeEventListener("mousedown", away, true);
  }
  (small ? document.body : panel).append(root);
  place();
  fit.observe(panel);
  root.focus({ preventScroll: true });
  setTimeout(() => document.addEventListener("mousedown", away, true));
  return {
    pick: (k: number) => {
      const r = rows.find((x) => x.n === k);
      if (!r || !root.isConnected) return false;
      r.go();
      return true;
    },
    close,
  };
}
