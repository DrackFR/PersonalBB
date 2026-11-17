// The keyboard cheat sheet ("?" outside a field, or the "? Atalhos" hint in the status bar): the shortcuts of the active
// panel's function first, then the global ones. A function contributes its own through registerShortcuts().
import "./shortcuts.css";
import { openModal } from "../account";
import { t } from "../format";
import { el } from "../ui";

export interface ShortcutItem { keys: string[]; pt: string; en: string }

const GLOBAL: ShortcutItem[] = [
  { keys: ["Ctrl+K", "F2", "/"], pt: "Buscar ativos, funções e comandos (foca a linha de comando)", en: "Search securities, functions and commands (focuses the command line)" },
  { keys: ["↑", "↓", "Enter", "Tab"], pt: "Na busca: navegar, executar, completar a última palavra", en: "In the search: move, run, complete the last word" },
  { keys: ["Ctrl+←", "Ctrl+→"], pt: "Na busca: alternar entre Buscar e Perguntar ao ASK", en: "In the search: switch between Search and Ask ASK" },
  { keys: ["F1"], pt: "Ajuda da função do painel ativo", en: "Help for the active panel's function" },
  { keys: ["Alt+←"], pt: "Voltar à tela anterior do painel", en: "Back to the panel's previous screen" },
  { keys: ["Ctrl+T"], pt: "Novo painel (divide o ativo)", en: "New panel (splits the active one)" },
  { keys: ["Ctrl+Shift+N"], pt: "Novo painel em janela própria", en: "New panel in its own window" },
  { keys: ["Ctrl+1–9"], pt: "Ativar o painel de número 1–9", en: "Activate panel number 1–9" },
  { keys: ["Ctrl+Tab", "Ctrl+Shift+Tab"], pt: "Próximo / anterior workspace", en: "Next / previous workspace" },
  { keys: ["Ctrl+Shift+1–9"], pt: "Executar o favorito de número 1–9", en: "Run favourite number 1–9" },
  { keys: ["Ctrl+Shift+E"], pt: "Exportar o painel ativo em CSV", en: "Export the active panel as CSV" },
  { keys: ["Ctrl+=", "Ctrl+-", "Ctrl+0"], pt: "Zoom do painel ativo: aumentar, diminuir, normal (Ctrl+roda também)", en: "Active panel zoom: larger, smaller, reset (Ctrl+wheel too)" },
  { keys: ["F8"], pt: "Equity: após um ticker, acrescenta EQUITY; sozinho, abre MOST", en: "Equity: after a ticker adds EQUITY; alone opens MOST" },
  { keys: ["F9"], pt: "Govt: transforma a linha em BOND; sozinho, abre CURVE BR", en: "Govt: turns the line into BOND; alone opens CURVE BR" },
  { keys: ["F10"], pt: "Index: após um ticker, acrescenta INDEX; sozinho, abre WEI", en: "Index: after a ticker adds INDEX; alone opens WEI" },
  { keys: ["F11"], pt: "Curncy: após um ticker, acrescenta CURNCY; sozinho, abre CROSS", en: "Curncy: after a ticker adds CURNCY; alone opens CROSS" },
  { keys: ["F12"], pt: "Cmdty: após um ticker, acrescenta CMDTY; sozinho, abre GLCO", en: "Cmdty: after a ticker adds CMDTY; alone opens GLCO" },
  { keys: ["Esc"], pt: "Fechar menu, busca ou diálogo; limpa a mensagem de erro da linha", en: "Close a menu, the search or a dialog; clears the command-line error" },
  { keys: ["?"], pt: "Abrir esta lista (fora de campos de texto)", en: "Open this list (outside text fields)" },
  { keys: ["A–Z"], pt: "Digitar em qualquer lugar começa um comando", en: "Typing anywhere starts a command" },
];

const byFn = new Map<string, ShortcutItem[]>();
const extra: ShortcutItem[] = [];

/** Global shortcuts a module owns (panelfx.ts: reopen a closed panel, undo / redo the layout), listed under "Everywhere". */
export function registerGlobalShortcuts(items: ShortcutItem[]): void {
  extra.push(...items);
}

/** A function's own shortcuts, listed first in the cheat sheet while a panel showing `fnCode` is active. Call it once
 *  at load time (a later call for the same function replaces the list). List only keys the function really handles. */
export function registerShortcuts(fnCode: string, items: ShortcutItem[]): void {
  byFn.set(fnCode.toUpperCase(), items);
}

/** The shortcuts registered for a function (empty when it has none). */
export const shortcutsFor = (fnCode: string | undefined): readonly ShortcutItem[] => (fnCode ? byFn.get(fnCode.toUpperCase()) ?? [] : []);

// Keys the panels handle themselves (checked in drawings.ts, chartreplay.ts and the W monitor in launchpad.ts).
registerShortcuts("CHART", [
  { keys: ["Esc"], pt: "Cancelar a ferramenta de desenho ou o ponto de replay; desmarcar o desenho", en: "Cancel the drawing tool or the replay start point; deselect the drawing" },
  { keys: ["Del", "⌫"], pt: "Apagar o desenho selecionado", en: "Delete the selected drawing" },
]);
registerShortcuts("W", [
  { keys: ["Del", "⌫"], pt: "Remover da lista o ativo selecionado", en: "Remove the selected security from the list" },
]);

const rows = (list: readonly ShortcutItem[]) => list.map((s) =>
  el("div", { class: "sc-row" },
    el("span", { class: "sc-keys" }, ...s.keys.map((k) => el("kbd", {}, k))),
    el("span", { class: "sc-what" }, t(s.pt, s.en))));

/** Open the cheat sheet; `fnCode` = the active panel's function (its own shortcuts come first). */
export function openShortcuts(fnCode?: unknown) {
  if (document.querySelector(".sc-sheet")) return;
  const own = shortcutsFor(typeof fnCode === "string" ? fnCode : undefined);  // a click handler passes an event: ignored
  openModal(t("Atalhos de teclado", "Keyboard shortcuts"),
    el("div", { class: "sc-sheet" },
      own.length ? el("div", { class: "sc-h" }, t(`Painel ativo · ${String(fnCode).toUpperCase()}`, `Active panel · ${String(fnCode).toUpperCase()}`)) : null,
      ...(own.length ? rows(own) : []),
      own.length ? el("div", { class: "sc-h" }, t("Em todo o terminal", "Everywhere")) : null,
      ...rows([...GLOBAL, ...extra])));
}
