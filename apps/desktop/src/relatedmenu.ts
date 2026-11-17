// "Related Functions Menu" of a panel (opened from the security in its title line): the breadcrumb "Main Menu of
// Functions > Equities > Analyze <security>" and a close button, then two columns of categories (caps captions) and
// functions in the list style of the function picker (faint row number, mnemonic in --mnemonic, muted title), the
// arrow mark on the main ones (a click on it opens the function in a new panel) and the panel's current function
// marked. Number + <GO>, ↑/↓ + Enter, a click or Esc / the close button. Styles: design/panel.css.
import { registry, secLabel } from "./command";
import { t } from "./format";
import { warmUrl } from "./nextsteps";
import { warmOnHover } from "./prefetch";
import { el } from "./ui";

type Item = [fn: string, star?: boolean] | [head: string, pt: string, en: string];
/** Two columns, numbered top to bottom like the reference; categories are [pt, en] pairs with a leading "#". */
const COLUMNS: Item[][] = [
  [
    ["#", "Visão geral da empresa", "Company Overview"], ["DESC", true], ["TEAR"], ["CN"],
    ["#", "Análise da empresa", "Company Analysis"], ["FIN", true], ["HDS"],
    ["#", "Pesquisa e estimativas", "Research & Estimates"], ["MODL", true], ["DOCS", true], ["EST", true], ["ERN"],
    ["#", "Análise comparativa", "Comparative Analytics"], ["COMP", true], ["DCF"],
    ["#", "Proventos", "Dividends"], ["DIV"],
  ],
  [
    ["#", "Gráficos e relatórios", "Charting & Reporting"], ["CHART", true], ["GD", true], ["SEAS"],
    ["#", "Vigilância do ativo", "Security Surveillance"], ["EVTS"], ["HP"], ["INS"],
    ["#", "Análise de negociação", "Trade Analytics"], ["TRA", true], ["BETA", true], ["GARCH"],
    ["#", "Derivativos", "Derivatives"], ["OPT", true], ["IVS"], ["HIVG", true],
  ],
];

export interface RelatedHost {
  security: string;
  current?: string;
  run(cmd: string): void;
  /** Open in a new panel of the workspace (the arrow mark; it opened a tab here before 2026-11-11). */
  runInNewPanel(cmd: string): void;
  /** The function gallery (the breadcrumb links and the category headings). */
  gallery(): void;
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
  const rows: { n: number; cmd: string | null; node: HTMLElement }[] = [];
  let n = 0, sel = -1;
  const run = (cmd: string | null) => { close(); cmd ? host.run(cmd) : host.gallery(); };
  const columns = COLUMNS.map((col) => el("div", { class: "rfm-col" }, ...col.flatMap((it) => {
    if (it[0] === "#") {
      const k = ++n;
      const node = el("div", { class: "rfm-head", role: "button", onclick: () => run(null) },
        el("span", { class: "rfm-n" }, String(k)), el("span", { class: "rfm-ht" }, t(it[1] as string, it[2] as string)), el("span", { class: "rfm-gt" }, "›"));
      rows.push({ n: k, cmd: null, node });
      return [node];
    }
    const [fn, star] = it as [string, boolean?];
    const def = registry.get(fn);
    if (!def) return [];
    const k = ++n;
    const cmd = def.needsSecurity ? `${host.security} ${fn}` : fn;
    const node = el("div", { class: `rfm-row${fn === host.current ? " on" : ""}`, role: "menuitem", onclick: () => run(cmd),
                                  ...warmOnHover(def.needsSecurity ? warmUrl(fn, host.security) : null) },
      el("span", { class: "rfm-ar" }, star ? el("span", { role: "button", title: t("Abrir num novo painel", "Open in a new panel"),
        onclick: (e: Event) => { e.stopPropagation(); close(); host.runInNewPanel(cmd); } }, arrowIcon()) : null),
      el("span", { class: "rfm-n" }, String(k)),
      el("span", { class: "rfm-fn" }, fn),
      el("span", { class: "rfm-d" }, t(...def.title)));
    rows.push({ n: k, cmd, node });
    return [node];
  })));
  const label = secLabel(host.security);
  const link = (text: string) => el("span", { class: "rfm-link", role: "button", onclick: () => run(null) }, text);
  const root = el("div", { class: "rfm", role: "dialog", tabindex: "-1", "aria-label": t("Funções relacionadas", "Related functions") },
    el("div", { class: "rfm-top" }, el("button", { type: "button", class: "rfm-cancel", title: t("Fechar (Esc)", "Close (Esc)"), onclick: () => close() }, t("Cancelar", "Cancel"), el("span", { class: "rfm-x", "aria-hidden": "true" }, "×"))),
    el("div", { class: "rfm-crumbs" }, el("span", { class: "rfm-home" }, "⌂"),
      link(t("Menu principal de funções", "Main Menu of Functions")), el("span", { class: "rfm-sep" }, "›"),
      link(label.endsWith("Equity") ? t("Ações", "Equities") : label.split(" ").slice(-1)[0]), el("span", { class: "rfm-sep" }, "›"),
      el("span", { class: "rfm-here" }, t(`Analisar ${label}`, `Analyze ${label}`))),
    el("div", { class: "rfm-cols" }, ...columns));
  /** Fit the menu to the panel: measured at its natural size, then scaled (CSS zoom) to the room below the quote
   *  lines — smaller in a small window, up to a little larger in a big one; it scrolls only below 60 %. */
  const place = () => {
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
    else if (e.key === "ArrowUp") mark(sel - 1);
    else if (e.key === "Enter" && sel >= 0) run(rows[sel].cmd);
    else return;
    e.preventDefault();
    e.stopPropagation();
  });
  const away = (e: MouseEvent) => { if (!root.contains(e.target as Node)) close(); };
  function close() {
    fit.disconnect();
    root.remove();
    document.removeEventListener("mousedown", away, true);
  }
  panel.append(root);
  place();
  fit.observe(panel);
  root.focus({ preventScroll: true });
  setTimeout(() => document.addEventListener("mousedown", away, true));
  return {
    pick: (k: number) => {
      const r = rows.find((x) => x.n === k);
      if (!r || !root.isConnected) return false;
      run(r.cmd);
      return true;
    },
    close,
  };
}
