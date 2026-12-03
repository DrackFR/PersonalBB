// Workspaces of the portfolio suite (the "Workspace" row of the Portfolio & Risk Analytics reference screens): a named,
// saved set of "portfolio vs benchmark" tabs and of the views shown. The current tab drives the benchmark (and TEV's
// portfolio) of every view of the suite; a view's navigator that picks another benchmark updates the tab and marks
// the workspace "unsaved" until Save Configuration. Stored locally (state.ts), like the other screen preferences.
import "./pa-frame.css";
import { t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { load, save } from "../state";
import { el, toast } from "../ui";

/** B3 indices a suite view can use as benchmark (members.py codes). */
export const PA_BENCHES: [code: string, pt: string, en: string][] = [
  ["IBOV", "Ibovespa", "Ibovespa"], ["IBXX", "IBrX 100", "IBrX 100"], ["IBXL", "IBrX 50", "IBrX 50"], ["IBRA", "IBrA (amplo)", "IBrA (broad)"],
  ["SMLL", "Small Cap", "Small Cap"], ["MLCX", "MidLarge Cap", "MidLarge Cap"], ["IDIV", "Dividendos (IDIV)", "Dividends (IDIV)"],
  ["IFNC", "Financeiro (IFNC)", "Financials (IFNC)"], ["IMAT", "Materiais (IMAT)", "Materials (IMAT)"], ["ICON", "Consumo (ICON)", "Consumer (ICON)"],
  ["IEEX", "Energia Elétrica (IEE)", "Electric Utilities (IEE)"], ["UTIL", "Utilidade Pública", "Utilities"], ["IMOB", "Imobiliário", "Real Estate"],
];
export const isBench = (x: string) => PA_BENCHES.some((b) => b[0] === x.toUpperCase());
const benchName = (c: string) => { const b = PA_BENCHES.find((x) => x[0] === c); return b ? t(b[1], b[2]) : c; };

/** pf: "ledger" (every account of the LEDGER) or "proposal:<POPT task>" (the task's last run). */
export interface Pair { pf: string; bench: string }
interface Ws { pairs: Pair[]; cur: number; hidden: string[] }
interface Store { active: string; def: string; fav: string[]; saved: Record<string, Ws>; work: Ws; dirty: boolean }

const KEY = "pbb.pa.ws";
const FIRST = "Padrão";
const fresh = (): Ws => ({ pairs: [{ pf: "ledger", bench: "IBOV" }], cur: 0, hidden: [] });
const copy = (w: Ws): Ws => ({ pairs: w.pairs.map((p) => ({ ...p })), cur: w.cur, hidden: [...w.hidden] });

function store(): Store {
  const s = load<Store | null>(KEY, null);
  if (s && s.work && s.saved && s.active in s.saved && s.work.pairs?.length) return { ...s, fav: s.fav ?? [] };
  return { active: FIRST, def: FIRST, fav: [], saved: { [FIRST]: fresh() }, work: fresh(), dirty: false };
}
const put = (s: Store) => { save(KEY, s); repaint(); };

/** Re-draws every workspace strip on screen (several panels can show the suite). */
const painters = new Set<() => void>();
function repaint() {
  for (const p of [...painters]) p();
}

export const pairLabel = (p: Pair) => `${p.pf === "ledger" ? "LEDGER" : `POPT · ${p.pf.slice(9)}`} vs ${benchName(p.bench)}`;

/** The current tab of the active workspace. */
export function wsPair(): Pair {
  const s = store();
  return s.work.pairs[s.work.cur] ?? s.work.pairs[0] ?? { pf: "ledger", bench: "IBOV" };
}

/** A view showed another benchmark / portfolio: the current tab follows it (the workspace becomes unsaved). */
export function wsSync(p: Partial<Pair>) {
  const s = store();
  const cur = s.work.pairs[s.work.cur];
  if (!cur) return;
  let changed = false;
  for (const k of ["pf", "bench"] as const) {
    const x = p[k];
    if (x && cur[k] !== x) { cur[k] = x; changed = true; }
  }
  if (changed) { s.dirty = true; put(s); }
}

/** Views the active workspace hides (unticked on the view tabs). */
export const wsHidden = () => new Set(store().work.hidden);

export function wsToggleView(fn: string, on: boolean) {
  const s = store();
  const h = new Set(s.work.hidden);
  if (on) h.delete(fn); else h.add(fn);
  s.work.hidden = [...h];
  s.dirty = true;
  put(s);
}

function saveAs(s: Store, name: string) {
  s.saved[name] = copy(s.work);
  s.active = name;
  s.dirty = false;
  put(s);
  toast(t(`Área de trabalho "${name}" salva`, `Workspace "${name}" saved`));
}

const STAR = "M8 1.6l1.9 4.1 4.5.5-3.4 3 1 4.4L8 11.3 4 13.6l1-4.4-3.4-3 4.5-.5z";
function star(filled: boolean) {
  const ns = "http://www.w3.org/2000/svg";
  const s = document.createElementNS(ns, "svg");
  s.setAttribute("viewBox", "0 0 16 16");
  const p = document.createElementNS(ns, "path");
  p.setAttribute("d", STAR);
  p.setAttribute("fill", filled ? "currentColor" : "none");
  p.setAttribute("stroke", "currentColor");
  p.setAttribute("stroke-width", "1.2");
  p.setAttribute("stroke-linejoin", "round");
  s.append(p);
  return s;
}

/** Row 1 (Workspace ▾ ☆ ☐ Default · Save Configuration ▾ · ⚠ Unsaved updates.) and row 2 (portfolio-vs-benchmark
 *  tabs, +). onPair runs after the current tab changes (the view re-renders for it). */
export function wsBar(onPair: () => void): HTMLElement {
  const root = el("div", { class: "px-wsbox" });
  const paint = () => {
    const s = store();
    const names = [...new Set([...s.fav.filter((n) => n in s.saved), ...Object.keys(s.saved).sort()])];
    const sel = el("select", { class: "field sm px-ws-sel", "aria-label": t("Área de trabalho", "Workspace"),
      onchange: () => {
        const n = sel.value;
        if (s.dirty && !confirm(t("Descartar as alterações não salvas?", "Discard the unsaved updates?"))) { sel.value = s.active; return; }
        s.active = n; s.work = copy(s.saved[n]); s.dirty = false; put(s); onPair();
      } }, ...names.map((n) => el("option", { value: n, selected: n === s.active }, n))) as HTMLSelectElement;
    const isFav = s.fav.includes(s.active);
    const favBtn = el("button", { type: "button", class: `ibtn sm px-ws-fav${isFav ? " on" : ""}`, "aria-pressed": String(isFav),
      title: t("Favorita (primeiro na lista)", "Favourite (first in the list)"),
      onclick: () => { s.fav = isFav ? s.fav.filter((n) => n !== s.active) : [s.active, ...s.fav]; put(s); } }, star(isFav));
    const def = el("input", { type: "checkbox", checked: s.def === s.active,
      onchange: () => { s.def = def.checked ? s.active : FIRST; put(s); } }) as HTMLInputElement;
    const saveBtn: HTMLElement = el("div", { class: "px-split" },
      el("button", { type: "button", class: "btn sm", title: t("Salva a área de trabalho", "Saves the workspace"), onclick: () => saveAs(s, s.active) },
        el("span", { class: "px-disk", "aria-hidden": "true" }), t("Salvar configuração", "Save Configuration")),
      el("button", { type: "button", class: "btn sm px-split-c", "aria-haspopup": "menu", title: t("Mais opções", "More options"),
        onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, [
          { label: t("Salvar como…", "Save as…"), run: () => { const n = prompt(t("Nome da área de trabalho", "Workspace name"), ""); if (n?.trim()) saveAs(s, n.trim()); } },
          { label: t("Renomear…", "Rename…"), run: () => {
            const n = prompt(t("Novo nome", "New name"), s.active)?.trim();
            if (!n || n === s.active || n in s.saved) return;
            s.saved[n] = s.saved[s.active]; delete s.saved[s.active];
            if (s.def === s.active) s.def = n;
            s.fav = s.fav.map((x) => (x === s.active ? n : x));
            s.active = n; put(s);
          } },
          { label: t("Descartar alterações", "Discard updates"), disabled: !s.dirty, run: () => { s.work = copy(s.saved[s.active]); s.dirty = false; put(s); onPair(); } },
          { label: t("Excluir", "Delete"), disabled: Object.keys(s.saved).length < 2, sep: true, run: () => {
            if (!confirm(t(`Excluir a área de trabalho "${s.active}"?`, `Delete workspace "${s.active}"?`))) return;
            delete s.saved[s.active];
            s.active = s.def in s.saved ? s.def : Object.keys(s.saved)[0];
            s.work = copy(s.saved[s.active]); s.dirty = false; put(s); onPair();
          } },
        ], { plain: true }) }, "▾"));
    const row1 = el("div", { class: "px-ws" },
      el("span", { class: "px-ws-title" }, t("Análise de carteira e risco", "Portfolio & Risk Analytics")),
      el("span", { class: "px-ws-l" }, t("Área de trabalho", "Workspace")), sel, favBtn,
      el("label", { class: "px-ws-def" }, def, t("Padrão", "Default")), saveBtn,
      s.dirty ? el("span", { class: "px-unsaved", role: "status" }, el("span", { class: "px-warn", "aria-hidden": "true" }, "⚠"),
        t("Alterações não salvas.", "Unsaved updates.")) : null);
    const tabs = s.work.pairs.map((p, i) => el("div", { class: `px-pair${i === s.work.cur ? " on" : ""}`, role: "tab", "aria-selected": String(i === s.work.cur) },
      el("button", { type: "button", class: "px-pair-b", onclick: () => { if (i === s.work.cur) return; s.work.cur = i; s.dirty = true; put(s); onPair(); } }, pairLabel(p)),
      s.work.pairs.length > 1 ? el("button", { type: "button", class: "px-pair-x", title: t("Fechar aba", "Close tab"),
        onclick: () => { s.work.pairs.splice(i, 1); s.work.cur = Math.min(s.work.cur, s.work.pairs.length - 1); s.dirty = true; put(s); onPair(); } }, "×") : null));
    const add: HTMLElement = el("button", { type: "button", class: "px-pair-add", title: t("Nova aba: carteira vs benchmark", "New tab: portfolio vs benchmark"),
      "aria-haspopup": "menu", onclick: () => {
        const cur = wsPair();
        const items: MenuItem[] = PA_BENCHES.map(([c], k) => ({ label: pairLabel({ pf: cur.pf, bench: c }), head: k === 0 ? t("Nova aba", "New tab") : undefined,
          run: () => { s.work.pairs.push({ pf: cur.pf, bench: c }); s.work.cur = s.work.pairs.length - 1; s.dirty = true; put(s); onPair(); } }));
        if (cur.pf !== "ledger") items.unshift({ label: pairLabel({ pf: "ledger", bench: cur.bench }), run: () => {
          s.work.pairs.push({ pf: "ledger", bench: cur.bench }); s.work.cur = s.work.pairs.length - 1; s.dirty = true; put(s); onPair(); } });
        openMenu(add, items, { plain: true });
      } }, "+");
    root.replaceChildren(row1, el("div", { class: "px-pairs", role: "tablist" }, ...tabs, add));
  };
  // later store changes repaint the strip while it is on screen; a strip that left the document drops out
  const painter = () => { if (!root.isConnected) { painters.delete(painter); return; } paint(); };
  painters.add(painter);
  paint();
  return root;
}
