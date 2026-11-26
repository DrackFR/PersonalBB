// Function picker: a searchable list of every registered function, opened from a panel's title,
// so a panel's content can be chosen by hand instead of typed on the command line. Look of the command search
// (reference 9): mnemonic in --mnemonic, title, muted first sentence of the help, an Enter hint on the selected row
// (design/panel.css, .fnpick).
import { hasFullHelp, loadHelp, parse, registry } from "./command";
import { t } from "./format";
import { isInternal } from "./shell/internalfn";
import { history } from "./state";
import type { FnDef } from "./types";
import { el } from "./ui";

let open: { root: HTMLElement; off: () => void } | null = null;

const fold = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

/** The functions of the last commands, newest first (at most eight). */
function recentFns(defs: FnDef[], current: string | undefined): FnDef[] {
  const out: FnDef[] = [];
  for (const cmd of history) {
    let p: ReturnType<typeof parse>;
    try { p = parse(cmd); } catch { continue; }
    const d = p.kind === "fn" ? defs.find((x) => x.name === p.ctx.fn) : undefined;
    if (d && d.name !== current && !out.includes(d)) out.push(d);
    if (out.length === 8) break;
  }
  return out;
}

export function closePicker() {
  open?.off();
  open?.root.remove();
  open = null;
}

export function pickFunction(anchor: HTMLElement, current: string | undefined, onPick: (fn: FnDef) => void) {
  closePicker();
  const defs = [...new Map([...registry.values()].map((d) => [d.name, d])).values()].filter((d) => !isInternal(d)).sort((a, b) => a.name.localeCompare(b.name));
  const recent = recentFns(defs, current);
  const input = el("input", { class: "fnp-in", spellcheck: "false", autocomplete: "off", "aria-label": t("Buscar função", "Search functions"),
                              placeholder: t("buscar função (ex.: gráfico, dividendos, FIN)", "search functions (e.g. chart, dividends, FIN)") }) as HTMLInputElement;
  const list = el("ul", { role: "listbox" });
  const root = el("div", { class: "fnpick", role: "dialog", "aria-label": t("Escolher função", "Choose function") },
    el("div", { class: "fnp-top" }, el("span", { class: "fnp-ar", "aria-hidden": "true" }, ">"), input),
    list);
  /** First sentence of the help (the muted description of each row). */
  const blurb = (d: FnDef) => { const h = t(...d.help); const m = /^(.{12,}?[.;:])\s/.exec(h); return (m ? m[1] : h).slice(0, 160); };
  let shown: FnDef[] = [];
  let sel = 0;
  const paint = () => {
    const q = fold(input.value.trim());
    const hit = (d: FnDef) => fold(`${d.name} ${d.title[0]} ${d.title[1]} ${(d.aliases ?? []).join(" ")}`).includes(q);
    // nothing typed: the functions used last first; typed: the mnemonics that start with it first
    shown = q ? defs.filter(hit).sort((a, b) => Number(fold(b.name).startsWith(q)) - Number(fold(a.name).startsWith(q)) || a.name.localeCompare(b.name))
      : [...recent, ...defs.filter((d) => !recent.includes(d))];
    const head = q ? 0 : recent.length;
    sel = Math.min(sel, Math.max(shown.length - 1, 0));
    list.replaceChildren(...shown.flatMap((d, i) => [
      ...(i === 0 ? [el("li", { class: "fnp-h", role: "presentation" }, head ? t("RECENTES", "RECENT") : t("FUNÇÕES", "FUNCTIONS"))] : []),
      ...(head && i === head ? [el("li", { class: "fnp-h", role: "presentation" }, t("FUNÇÕES", "FUNCTIONS"))] : []), el("li", {
      class: `${i === sel ? "on" : ""} ${d.name === current ? "cur" : ""}`, role: "option", "aria-selected": String(i === sel),
      title: t(...d.help).slice(0, 400),
      onmousedown: (e: Event) => { e.preventDefault(); choose(d); },
      onmousemove: () => { if (sel !== i) { sel = i; mark(); } },
    }, el("b", {}, d.name), el("span", { class: "fnp-t" }, t(...d.title)), el("span", { class: "fnp-d" }, blurb(d)),
       d.needsSecurity ? el("i", {}, t("ativo", "security")) : null, el("kbd", {}, "Enter ↵"))]));
    options()[sel]?.scrollIntoView({ block: "nearest" });
  };
  /** Move the highlight without rebuilding the list (mouse over a row). */
  const options = () => [...list.querySelectorAll<HTMLElement>("li[role=option]")];
  const mark = () => options().forEach((li, j) => { li.classList.toggle("on", j === sel); li.setAttribute("aria-selected", String(j === sel)); });
  const choose = (d: FnDef) => { closePicker(); onPick(d); };
  input.addEventListener("input", () => { sel = 0; paint(); });
  input.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "ArrowDown") { sel = Math.min(sel + 1, shown.length - 1); paint(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { sel = Math.max(sel - 1, 0); paint(); e.preventDefault(); }
    else if (e.key === "Enter" && shown[sel]) choose(shown[sel]);
    else if (e.key === "Escape") closePicker();
  });
  const r = anchor.getBoundingClientRect();
  const w = Math.min(620, innerWidth - 16);
  Object.assign(root.style, { width: `${w}px`, left: `${Math.max(8, Math.min(r.left, innerWidth - w - 8))}px`, top: `${r.bottom + 4}px` });
  document.body.append(root);
  const outside = (e: MouseEvent) => { if (!root.contains(e.target as Node)) closePicker(); };
  setTimeout(() => document.addEventListener("mousedown", outside));
  open = { root, off: () => document.removeEventListener("mousedown", outside) };
  paint();
  input.focus();
  // The tooltips show the help text: the full one once loaded (the boot registry has only first sentences).
  if (!hasFullHelp()) loadHelp().then(() => { if (open?.root === root) paint(); }, () => {});
}
