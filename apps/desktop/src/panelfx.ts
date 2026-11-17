// Panel features glued to the desk (pure parts: panelfx-core.ts; picture: panelimage.ts; state: PanelManager in panels.ts):
//  · "Explain this panel" and "Ask about this" (right-click on a figure) hand a prompt to ASK through the existing screen
//    attachment (functions/ai.ts askAboutPanel); only the panel's command and the figure the user pointed at are written
//    into the prompt, ASK reads the panel's data itself under its own consent, key, budget and personal-data policy.
//  · right-click on a figure → "Create alert from this…" opens SALT in a new panel with the form prefilled.
//  · undo for the desk: Ctrl+Shift+T reopens the last closed panel, Ctrl+Z / Ctrl+Shift+Z (Ctrl+Y) step the layout history.
// ASK and the chart helpers are imported on demand: both register functions on import, and the registration order drives
// HELP and autocomplete (they are loaded long before any click, so the import is free).
import "./panelfx.css";
import { api } from "./api";
import { ctxToCommand } from "./command";
import { t } from "./format";
import { needsKeyCard } from "./needskey";
import { alertFromFigure, explainPrompt, figurePrompt, isPersonalPanel, parseFigure, storeAlertPrefill, type Figure } from "./panelfx-core";
import { registerGlobalShortcuts } from "./shell/shortcuts";
import { openMenu, type MenuItem } from "./menus";
import { settings } from "./state";
import type { Ctx } from "./types";
import { el, toast } from "./ui";
import type { PanelManager } from "./panels";

type PanelT = NonNullable<PanelManager["active"]>;

/** Functions with nothing to explain or whose figures are not the terminal's data (ASK itself, the search, routines). */
const NO_ASK = new Set(["ASK", "IA", "AI", "SEAR", "RTN", "ROUTINES", "ROTINAS"]);

/** "Explain this panel" is offered for this panel. */
export const canAskAbout = (ctx: Ctx | null, solo: boolean, detached: boolean): boolean => !!ctx && !solo && !detached && !NO_ASK.has(ctx.fn.toUpperCase());

let host: PanelManager | null = null;
const lang = () => (settings.lang === "en" ? "en" : "pt");
const run = (cmd: string) => host?.run(cmd);

// ------------------------------------------------------------------ toasts with an action, needs-key card

/** A toast with one button (Refazer / Desfazer); replaces the previous one of its kind. */
export function actionToast(text: string, action: string, onAction: () => void, ms = 6000): void {
  document.querySelectorAll(".fx-toast").forEach((n) => n.remove());
  const n = el("div", { class: "toast fx-toast", role: "status" }, el("span", {}, text),
    el("button", { type: "button", class: "btn sm", onclick: () => { n.remove(); onAction(); } }, action));
  document.body.append(n);
  setTimeout(() => n.remove(), ms);
}

/** The AI key is missing: the shared needs-key card (needskey.ts) in a small popover; its button opens SOURCES. */
function needsKeyPop(): void {
  document.querySelectorAll(".fx-pop").forEach((n) => n.remove());
  const pop = el("div", { class: "fx-pop", role: "alert" });
  pop.append(
    needsKeyCard("anthropic", "Anthropic (Claude)", { run: (c) => { pop.remove(); run(c); },
      why: t("Explicar e perguntar usam a IA com a sua chave; custo por uso.", "Explaining and asking use AI with your key; pay per use.") }),
    el("button", { type: "button", class: "ibtn sm", "aria-label": t("Fechar", "Close"), onclick: () => pop.remove() }, "×"));
  document.body.append(pop);
  setTimeout(() => pop.remove(), 15000);
}

/** The key check before asking: false (after showing the card) when there is none. A worker that does not answer is not
 *  a reason to block: ASK shows its own state. */
async function aiGate(): Promise<{ ok: boolean; allowPortfolio: boolean }> {
  try {
    const st = await api<{ key?: boolean; settings?: { allow_portfolio?: boolean } }>("/api/ai/status");
    if (st && !st.key) {
      needsKeyPop();
      return { ok: false, allowPortfolio: false };
    }
    return { ok: true, allowPortfolio: !!st?.settings?.allow_portfolio };
  } catch {
    return { ok: true, allowPortfolio: false };
  }
}

const askRef = (p: PanelT): string => (p.root.dataset.askRef ||= `p${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`);

async function sendToAsk(p: PanelT, question: string): Promise<void> {
  const ctx = p.s.ctx;
  if (!ctx) return;
  const { askAboutPanel } = await import("./functions/ai");
  askAboutPanel(question, { kind: "screen", ref: askRef(p), label: ctxToCommand(ctx).slice(0, 120) });
}

/** "Explain this panel": ASK opens with the panel attached and the explanation asked. */
export async function explainPanel(p: PanelT): Promise<void> {
  if (!p.s.ctx) return;
  if (!(await aiGate()).ok) return;
  await sendToAsk(p, explainPrompt(ctxToCommand(p.s.ctx), lang()));
}

// ------------------------------------------------------------------ figures

interface Hit { node: HTMLElement; figure: Figure; row: string; col: string; sec: string | undefined }

const textOf = (n: Element | null | undefined): string => (n?.textContent ?? "").replace(/\s+/g, " ").trim();
const isFigureText = (s: string) => !!parseFigure(s, lang());

/** Labels around a figure: for a table cell the first non-numeric cell of its row and the header of its column; for a KPI
 *  tile or a key/value pair the label next to it. */
function labelsOf(node: HTMLElement): { row: string; col: string } {
  const cell = node.closest<HTMLTableCellElement>("td, th");
  if (cell) {
    const tr = cell.parentElement as HTMLTableRowElement | null;
    const rowCell = tr ? [...tr.cells].find((c) => c !== cell && !c.classList.contains("rn") && textOf(c) && !isFigureText(textOf(c))) : undefined;
    const table = cell.closest("table");
    const headRow = table?.tHead?.rows[table.tHead.rows.length - 1] ?? (table?.rows[0]?.cells[0]?.tagName === "TH" ? table.rows[0] : undefined);
    const head = headRow && headRow !== tr ? headRow.cells[cell.cellIndex] : undefined;
    return { row: textOf(rowCell), col: textOf(head).replace(/[▲▼↑↓]/g, "").trim() };
  }
  const kpi = node.closest(".kpi");
  if (kpi) return { row: textOf(kpi.querySelector(".kpi-l")), col: "" };
  const dd = node.closest("dd");
  if (dd?.previousElementSibling?.tagName === "DT") return { row: textOf(dd.previousElementSibling), col: "" };
  const kvt = node.closest(".kvt");
  if (kvt && kvt.firstElementChild && !kvt.firstElementChild.contains(node)) return { row: textOf(kvt.firstElementChild), col: "" };
  const prev = node.previousElementSibling;
  return { row: prev && textOf(prev).length <= 40 && !isFigureText(textOf(prev)) ? textOf(prev) : "", col: "" };
}

/** The figure under the pointer: the outermost element (up to the cell) whose whole text is one number. */
function figureAt(target: EventTarget | null): Hit | null {
  if (!(target instanceof Element)) return null;
  if (target.closest("input, textarea, select, button, a, canvas, svg, [contenteditable], th, thead, .rn, .menu, .toast, .fx-pop, .ptitle, .pstatus")) return null;
  let best: { node: HTMLElement; figure: Figure } | null = null;
  let n: Element | null = target;
  for (let i = 0; n && i < 5 && !n.matches(".panel, .pbody, table, tbody, tr, .kpis, .kv"); n = n.parentElement, i++) {
    const f = parseFigure(textOf(n), lang());
    if (f) best = { node: n as HTMLElement, figure: f };
    else if (best) break;
  }
  if (!best) return null;
  const { row, col } = labelsOf(best.node);
  // A table row that names a security (a ticker chip in it) says which one the figure belongs to.
  const sec = best.node.closest("tr")?.querySelector<HTMLElement>("[data-sec]")?.dataset.sec ?? best.node.closest<HTMLElement>("[data-sec]")?.dataset.sec;
  return { node: best.node, figure: best.figure, row, col, sec };
}

async function askFigure(p: PanelT, hit: Hit): Promise<void> {
  const ctx = p.s.ctx;
  if (!ctx) return;
  const gate = await aiGate();
  if (!gate.ok) return;
  const { PERSONAL_FNS } = await import("./functions/aichart");
  if (!gate.allowPortfolio && isPersonalPanel(ctx.fn, [ctx.security ?? "", ...ctx.tails].join(" "), PERSONAL_FNS)) {
    return toast(t("Este painel mostra dados pessoais: ative “Permitir acesso à carteira” em ASK → Ajustes para perguntar sobre os números dele",
                   "This panel shows personal data: turn on “Allow portfolio access” in ASK → Settings to ask about its figures"), 6000);
  }
  await sendToAsk(p, figurePrompt({ command: ctxToCommand(ctx), figure: hit.figure.text, row: hit.row, col: hit.col }, lang()));
}

/** SALT in a new panel with the form prefilled (kind and value; the user checks them and presses Criar regra). */
function alertFrom(sec: string, hit: Hit): void {
  const pre = alertFromFigure(sec, hit.figure);
  if (!pre || !host) return;
  let store: Storage | null = null;
  try { store = sessionStorage; } catch { /* storage off: SALT opens with the ticker only */ }
  storeAlertPrefill(store, pre);
  host.runInNewPanel(`SALT ${pre.ticker}`);
}

/** Menu entries of a figure: ask, and an alert when a security can be told (the row's ticker, else the panel's). */
function figureItems(p: PanelT, hit: Hit): MenuItem[] {
  const sec = hit.sec ?? p.s.ctx?.security;
  const pre = alertFromFigure(sec, hit.figure);
  return [
    { label: t("Perguntar sobre este número", "Ask about this"), head: hit.figure.text, run: () => void askFigure(p, hit) },
    ...(pre && sec ? [{ label: t("Criar alerta a partir disto…", "Create alert from this…"), run: () => alertFrom(sec, hit) }] : []),
  ];
}

// ------------------------------------------------------------------ undo for the desk

/** Ctrl+Shift+T / menu: reopen the last closed panel. */
export function fxReopen(mgr: PanelManager): void {
  if (!mgr.reopenClosed()) toast(t("Nenhum painel fechado para reabrir", "No closed panel to reopen"));
  else toast(t("Painel reaberto", "Panel reopened"), 2200);
}

/** Ctrl+Z / menu: one step back in the layout history. */
export function fxUndo(mgr: PanelManager): void {
  if (!mgr.undoLayout()) return toast(t("Nada a desfazer no layout", "Nothing to undo in the layout"), 2200);
  actionToast(t("Desfeito", "Undone"), t("Refazer", "Redo"), () => fxRedo(mgr));
}

/** Ctrl+Shift+Z, Ctrl+Y / menu: one step forward. */
export function fxRedo(mgr: PanelManager): void {
  if (!mgr.redoLayout()) return toast(t("Nada a refazer no layout", "Nothing to redo in the layout"), 2200);
  actionToast(t("Refeito", "Redone"), t("Desfazer", "Undo"), () => fxUndo(mgr));
}

registerGlobalShortcuts([
  { keys: ["Ctrl+Shift+T"], pt: "Reabrir o último painel fechado", en: "Reopen the last closed panel" },
  { keys: ["Ctrl+Z"], pt: "Desfazer a última mudança de layout dos painéis (fora de campos de texto)", en: "Undo the last panel layout change (outside text fields)" },
  { keys: ["Ctrl+Shift+Z", "Ctrl+Y"], pt: "Refazer a mudança de layout desfeita", en: "Redo the undone layout change" },
  { keys: ["Botão direito"], pt: "Sobre um número: Perguntar ao ASK sobre ele; Criar alerta", en: "On a figure: Ask ASK about it; Create alert" },
]);

// ------------------------------------------------------------------ wiring

/** Keys and the figure menu; called once from main.ts after installSecurityActions (its contextmenu handler comes first,
 *  so a menu that already handled the event, tablekit, the chart, W rows or a security, is left alone). */
export function installPanelFx(mgr: PanelManager): void {
  host = mgr;
  // One invisible anchor at the pointer, as secactions.ts does.
  const anchor = el("span", { style: { position: "fixed", width: "0", height: "0", pointerEvents: "none" } });
  document.body.append(anchor);

  document.addEventListener("contextmenu", (e) => {
    if (e.defaultPrevented || mgr.solo) return;
    if (window.getSelection()?.toString()) return;      // keep the browser's Copy for selected text
    const p = mgr.panelOf(e.target instanceof Element ? e.target : null);
    if (!p || !p.s.ctx || p.s.detached || NO_ASK.has(p.s.ctx.fn.toUpperCase())) return;
    const hit = figureAt(e.target);
    if (!hit) return;
    e.preventDefault();
    mgr.activate(p);
    anchor.style.left = `${e.clientX}px`;
    anchor.style.top = `${e.clientY}px`;
    openMenu(anchor, figureItems(p, hit), { plain: true });
  });

  document.addEventListener("keydown", (e) => {
    if (mgr.solo || !(e.ctrlKey || e.metaKey) || e.altKey || document.querySelector(".gal-overlay, [role=dialog][aria-modal=true]")) return;
    const k = e.key.toLowerCase();
    if (k === "t" && e.shiftKey) {
      e.preventDefault();
      fxReopen(mgr);
      return;
    }
    // Text fields keep their own undo.
    const f = e.target;
    if (f instanceof HTMLInputElement || f instanceof HTMLSelectElement || f instanceof HTMLTextAreaElement || (f as HTMLElement | null)?.isContentEditable) return;
    if (k === "z" && !e.shiftKey) {
      e.preventDefault();
      fxUndo(mgr);
    } else if ((k === "z" && e.shiftKey) || (k === "y" && !e.shiftKey)) {
      e.preventDefault();
      fxRedo(mgr);
    }
  });
}
