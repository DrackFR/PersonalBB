// The terminal's action bar for screens that already have a toolbar of their own: the crimson bar with the security,
// 96) Actions (refresh and the functions next to this one), 97) Export (the table the panel exports, as CSV or on the
// clipboard) and 98) Settings (the same choices as the toolbar row under it). The toolbar stays; the bar only reaches it.
import { t } from "../format";
import type { MenuItem } from "../menus";
import { head, menuAct, numberKeys, redBar } from "../screen";
import type { ExportData, View } from "../types";
import { el, toast, toTsv } from "../ui";

export interface ActBar {
  title: string;
  sec?: string;
  /** Functions of the Actions menu: mnemonic (with its tails) and what it opens. Run with the security in front. */
  fns?: [cmd: string, label: string][];
  /** Commands of the Actions menu that take no security. */
  cmds?: [cmd: string, label: string][];
  /** Refresh of the Actions menu; default: the panel's own reload. */
  refresh?: () => void;
  /** More entries of the Settings menu, after the toolbar's. */
  settings?: () => MenuItem[];
  acts?: HTMLElement[];
}

interface State { acts: HTMLElement[]; exporter: (() => ExportData) | null }
const states = new WeakMap<View, State>();

/** The view's state: number keys registered once, and the exporter the function declares kept for the clipboard. */
function stateOf(v: View): State {
  let s = states.get(v);
  if (s) return s;
  s = { acts: [], exporter: null };
  states.set(v, s);
  const own = s, declare = v.setExport.bind(v);
  v.setExport = (fn, o) => { own.exporter = fn; declare(fn, o); };
  numberKeys(v, (n) => {
    const b = own.acts.find((x) => x.dataset.n === String(n));
    if (!b) return false;
    setTimeout(() => b.click());  // after numberKeys has closed the menus of the number just typed
    return true;
  });
  return s;
}

/** The choices of a toolbar row as menu entries: its selects, segmented controls and toggle chips. */
export function toolbarItems(row: HTMLElement): MenuItem[] {
  const out: MenuItem[] = [];
  row.querySelectorAll<HTMLElement>("select, .seg, button.chip, .fa-pick").forEach((c) => {
    const name = c.title || c.getAttribute("aria-label") || (c.previousElementSibling?.matches(".cap, .lbl, label") ? c.previousElementSibling.textContent : "") || "";
    if (c instanceof HTMLSelectElement) {
      [...c.options].forEach((o, i) => out.push({ label: o.textContent ?? o.value, checked: o.value === c.value, sep: i === 0 && out.length > 0,
        head: i === 0 && name ? name : undefined, disabled: c.disabled || o.disabled,
        run: () => { c.value = o.value; c.dispatchEvent(new Event("change", { bubbles: true })); } }));
    } else if (c.matches(".fa-pick")) {
      out.push({ label: `${c.textContent ?? ""} …`, run: () => setTimeout(() => c.click()) });
    } else {
      const bs = c.matches("button") ? [c as HTMLButtonElement] : [...c.querySelectorAll<HTMLButtonElement>("button")];
      bs.forEach((b, i) => out.push({ label: b.textContent || b.title, checked: b.classList.contains("on"), sep: i === 0 && !c.matches("button") && out.length > 0,
        head: i === 0 && !c.matches("button") && name ? name : undefined, disabled: b.disabled, run: () => b.click() }));
    }
  });
  return out;
}

/** head(red bar, row) — put it in v.tool. `row` is the screen's toolbar (an element, or its controls). */
export function withBar(v: View, o: ActBar, ...row: (HTMLElement | null | undefined | false)[]): HTMLElement {
  const st = stateOf(v);
  const kids = row.filter((x): x is HTMLElement => !!x);
  const bar = kids.length === 1 && kids[0].matches(".toolbar, .fa-line, .fa-stack, .seg, .tabs, .pf-suite") ? kids[0] : kids.length ? el("div", { class: "toolbar" }, ...kids) : null;
  const actions = (): MenuItem[] => [
    { label: t("Atualizar", "Refresh"), run: () => (o.refresh ? o.refresh() : v.reload ? v.reload() : v.retail(v.ctx.tails)) },
    ...(o.fns ?? []).map(([cmd, label], i): MenuItem => ({ label: `${label} (${cmd.split(" ")[0]})`, sep: i === 0, run: () => v.run(o.sec ? `${o.sec} ${cmd}` : cmd) })),
    ...(o.cmds ?? []).map(([cmd, label], i): MenuItem => ({ label: `${label} (${cmd.split(" ")[0]})`, sep: i === 0, run: () => v.run(cmd) })),
  ];
  const exports = (): MenuItem[] => [
    { label: "Excel (.csv)", disabled: !st.exporter || !v.exportCsv, run: () => v.exportCsv?.() },
    { label: t("Área de transferência (TSV)", "Clipboard (TSV)"), disabled: !st.exporter,
      run: () => st.exporter && navigator.clipboard?.writeText(toTsv(st.exporter())).then(() => toast(t("Tabela copiada (TSV)", "Table copied (TSV)")),
        () => toast(t("A área de transferência recusou a cópia", "The clipboard refused the copy"))) },
  ];
  const settings = (): MenuItem[] => {
    const items = [...(bar ? toolbarItems(bar) : []), ...(o.settings?.() ?? [])];
    return items.length ? items : [{ label: t("Esta tela não tem opções", "This screen has no options"), disabled: true, run: () => {} }];
  };
  st.acts = [...(o.acts ?? []), menuAct(96, t("Ações", "Actions"), actions), menuAct(97, t("Exportar", "Export"), exports), menuAct(98, t("Configurações", "Settings"), settings)];
  return head(redBar({ sec: o.sec, acts: st.acts, right: [o.title] }), bar);
}

/** The footer strip: "Suggested Functions │ FA Financial analysis │ …" (the one of DESC). */
export const suggestedStrip = (items: [fn: string, text: string, run: () => void][]) =>
  el("div", { class: "bb-suggested-bar", role: "navigation", "aria-label": t("Funções sugeridas", "Suggested functions") },
    el("span", { class: "lbl" }, t("Funções sugeridas", "Suggested Functions")),
    ...items.map(([fn, text, run]) => el("button", { type: "button", title: text, onclick: run }, el("b", {}, fn), el("span", {}, text))));
