// Function picker: a searchable list of every registered function, opened from a panel's title,
// so a panel's content can be chosen by hand instead of typed on the command line.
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
  const input = el("input", { placeholder: t("buscar função (ex.: gráfico, dividendos, FIN)", "search functions (e.g. chart, dividends, FIN)") }) as HTMLInputElement;
  const list = el("ul", { role: "listbox" });
  const root = el("div", { class: "fnpick", role: "dialog" }, input, list);
  let shown: FnDef[] = [];
  let sel = 0;
  const paint = () => {
    const q = fold(input.value.trim());
    shown = defs.filter((d) => !q || fold(`${d.name} ${d.title[0]} ${d.title[1]} ${(d.aliases ?? []).join(" ")}`).includes(q));
    sel = Math.min(sel, Math.max(shown.length - 1, 0));
    list.replaceChildren(...shown.map((d, i) => el("li", {
      class: `${i === sel ? "on" : ""} ${d.name === current ? "cur" : ""}`, role: "option",
      title: t(...d.help).slice(0, 400),
      onmousedown: (e: Event) => { e.preventDefault(); choose(d); },
    }, el("b", {}, d.name), el("span", {}, t(...d.title)), d.needsSecurity ? el("i", {}, t("ativo", "security")) : null)));
    list.children[sel]?.scrollIntoView({ block: "nearest" });
  };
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
  Object.assign(root.style, { left: `${Math.min(r.left, innerWidth - 380)}px`, top: `${r.bottom + 2}px` });
  document.body.append(root);
  const outside = (e: MouseEvent) => { if (!root.contains(e.target as Node)) closePicker(); };
  setTimeout(() => document.addEventListener("mousedown", outside));
  open = { root, off: () => document.removeEventListener("mousedown", outside) };
  paint();
  input.focus();
  // The tooltips show the help text: the full one once loaded (the boot registry has only first sentences).
  if (!hasFullHelp()) loadHelp().then(() => { if (open?.root === root) paint(); }, () => {});
}
