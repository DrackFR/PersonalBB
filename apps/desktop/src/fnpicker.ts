// Function picker: a searchable list of every registered function, opened from a panel's title,
// so a panel's content can be chosen by hand instead of typed on the command line. Look of the command search
// (reference 9): mnemonic in --mnemonic, title, muted first sentence of the help, an Enter hint on the selected row
// (design/panel.css, .fnpick).
import { hasFullHelp, loadHelp, registry } from "./command";
import { t } from "./format";
import type { FnDef } from "./types";
import { el } from "./ui";

let open: { root: HTMLElement; off: () => void } | null = null;

const fold = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

export function closePicker() {
  open?.off();
  open?.root.remove();
  open = null;
}

export function pickFunction(anchor: HTMLElement, current: string | undefined, onPick: (fn: FnDef) => void) {
  closePicker();
  const defs = [...new Map([...registry.values()].map((d) => [d.name, d])).values()].sort((a, b) => a.name.localeCompare(b.name));
  const input = el("input", { class: "fnp-in", spellcheck: "false", autocomplete: "off", "aria-label": t("Buscar função", "Search functions"),
                              placeholder: t("buscar função (ex.: gráfico, dividendos, FIN)", "search functions (e.g. chart, dividends, FIN)") }) as HTMLInputElement;
  const list = el("ul", { role: "listbox" });
  const root = el("div", { class: "fnpick", role: "dialog", "aria-label": t("Escolher função", "Choose function") },
    el("div", { class: "fnp-top" }, el("span", { class: "fnp-ar", "aria-hidden": "true" }, ">"), input),
    el("div", { class: "fnp-h" }, t("FUNÇÕES", "FUNCTIONS")), list);
  /** First sentence of the help (the muted description of each row). */
  const blurb = (d: FnDef) => { const h = t(...d.help); const m = /^(.{12,}?[.;:])\s/.exec(h); return (m ? m[1] : h).slice(0, 160); };
  let shown: FnDef[] = [];
  let sel = 0;
  const paint = () => {
    const q = fold(input.value.trim());
    shown = defs.filter((d) => !q || fold(`${d.name} ${d.title[0]} ${d.title[1]} ${(d.aliases ?? []).join(" ")}`).includes(q));
    sel = Math.min(sel, Math.max(shown.length - 1, 0));
    list.replaceChildren(...shown.map((d, i) => el("li", {
      class: `${i === sel ? "on" : ""} ${d.name === current ? "cur" : ""}`, role: "option", "aria-selected": String(i === sel),
      title: t(...d.help).slice(0, 400),
      onmousedown: (e: Event) => { e.preventDefault(); choose(d); },
      onmousemove: () => { if (sel !== i) { sel = i; mark(); } },
    }, el("b", {}, d.name), el("span", { class: "fnp-t" }, t(...d.title)), el("span", { class: "fnp-d" }, blurb(d)),
       d.needsSecurity ? el("i", {}, t("ativo", "security")) : null, el("kbd", {}, "Enter ↵"))));
    list.children[sel]?.scrollIntoView({ block: "nearest" });
  };
  /** Move the highlight without rebuilding the list (mouse over a row). */
  const mark = () => [...list.children].forEach((li, j) => { li.classList.toggle("on", j === sel); li.setAttribute("aria-selected", String(j === sel)); });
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
