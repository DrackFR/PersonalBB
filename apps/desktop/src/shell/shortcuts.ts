// The keyboard cheat sheet ("?" outside a field, or the "? Atalhos" hint in the status bar): the shortcuts of the active
// panel's function first, then the global ones. A function contributes its own through registerShortcuts().
import "./shortcuts.css";
import { openModal } from "../account";
import { t } from "../format";
import { settings } from "../state";
import { el } from "../ui";

export interface ShortcutItem { keys: string[]; pt: string; en: string }

const GLOBAL: ShortcutItem[] = [
  { keys: ["Ctrl+K", "F2", "/"], pt: "Buscar ativos, funções e comandos (foca a linha de comando)", en: "Search securities, functions and commands (focuses the command line)" },
  { keys: ["↑", "↓", "Home", "End", "Enter"], pt: "Em um menu aberto: navegar e executar; → abre um grupo ▸, ← volta", en: "In an open menu: move and run; → opens a ▸ group, ← goes back" },
  { keys: ["↑", "↓", "Enter", "Tab"], pt: "Na busca: navegar, executar, completar a última palavra", en: "In the search: move, run, complete the last word" },
  { keys: ["Ctrl+←", "Ctrl+→"], pt: "Na busca: alternar entre Buscar e Perguntar ao ASK", en: "In the search: switch between Search and Ask ASK" },
  { keys: ["F1"], pt: "Ajuda da função do painel ativo, ao lado dele", en: "Help for the active panel's function, beside it" },
  { keys: ["Alt+←", "Alt+→"], pt: "Voltar à tela anterior do painel / avançar", en: "Back to the panel's previous screen / forward" },
  { keys: ["PgUp", "PgDn"], pt: "Página anterior / próxima da tela (ou rolar o painel)", en: "Previous / next page of the screen (or scroll the panel)" },
  { keys: ["Ctrl+P"], pt: "Imprimir o painel ativo", en: "Print the active panel" },
  { keys: ["Ctrl+T"], pt: "Novo painel (divide o ativo)", en: "New panel (splits the active one)" },
  { keys: ["Ctrl+Shift+N"], pt: "Novo painel em janela própria", en: "New panel in its own window" },
  { keys: ["Ctrl+1–9"], pt: "Ativar o painel de número 1–9", en: "Activate panel number 1–9" },
  { keys: ["Ctrl+Tab", "Ctrl+Shift+Tab"], pt: "Próximo / anterior workspace", en: "Next / previous workspace" },
  { keys: ["Ctrl+Shift+1–9"], pt: "Executar o favorito de número 1–9", en: "Run favourite number 1–9" },
  { keys: ["Ctrl+Shift+E"], pt: "Exportar o painel ativo em CSV", en: "Export the active panel as CSV" },
  { keys: ["Ctrl+=", "Ctrl+-", "Ctrl+0"], pt: "Zoom do painel ativo: aumentar, diminuir, normal (Ctrl+roda também)", en: "Active panel zoom: larger, smaller, reset (Ctrl+wheel too)" },
  { keys: ["Esc"], pt: "Fechar menu, busca ou diálogo; limpa a mensagem de erro da linha", en: "Close a menu, the search or a dialog; clears the command-line error" },
  { keys: ["?"], pt: "Abrir esta lista (fora de campos de texto)", en: "Open this list (outside text fields)" },
  { keys: ["Botão direito", "Botão do meio"], pt: "Em um link de função: abrir em novo painel ou em nova janela", en: "On a function link: open in a new panel or a new window" },
  { keys: ["A–Z"], pt: "Digitar em qualquer lugar começa um comando", en: "Typing anywhere starts a command" },
];

/** The yellow market-sector keys as they are set (Settings › General). */
const EQUITY: ShortcutItem = { keys: ["F8"], pt: "Equity: após um ticker, acrescenta EQUITY; sozinho, abre MOST", en: "Equity: after a ticker adds EQUITY; alone opens MOST" };
const govt = (k: string): ShortcutItem => ({ keys: [k], pt: "Govt: transforma a linha em BOND; sozinho, abre CURVE BR", en: "Govt: turns the line into BOND; alone opens CURVE BR" });
const cmdty = (k: string): ShortcutItem => ({ keys: [k], pt: "Cmdty: após um ticker, acrescenta CMDTY; sozinho, abre GLCO", en: "Cmdty: after a ticker adds CMDTY; alone opens GLCO" });
const INDEX_FX: ShortcutItem[] = [
  { keys: ["F10"], pt: "Index: após um ticker, acrescenta INDEX; sozinho, abre WEI", en: "Index: after a ticker adds INDEX; alone opens WEI" },
  { keys: ["F11"], pt: "Curncy: após um ticker, acrescenta CURNCY; sozinho, abre CROSS", en: "Curncy: after a ticker adds CURNCY; alone opens CROSS" }];
const yellow = (): ShortcutItem[] => (settings.yellowKeys === "bloomberg"
  ? [govt("F2"), { keys: ["F3"], pt: "Corp: abre DEB", en: "Corp: opens DEB" }, { keys: ["F5"], pt: "M-Mkt: abre SWAP", en: "M-Mkt: opens SWAP" }, EQUITY, cmdty("F9"), ...INDEX_FX,
     { keys: ["F12"], pt: "Port: abre PORT", en: "Port: opens PORT" }]
  : [EQUITY, govt("F9"), ...INDEX_FX, cmdty("F12")]);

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
  { keys: ["Alt+T", "Alt+A", "Alt+N", "Alt+E"], pt: "Cruz de leitura, barra de desenho, notícias ou eventos no gráfico", en: "Toggle crosshair readout, drawing bar, news or key events" },
  { keys: ["Alt+D", "Alt+L", "Alt+P", "Alt+I"], pt: "Perfil de distribuição, escala log, % ou invertida", en: "Toggle distribution profile, log, percent or inverted scale" },
  { keys: ["Alt+Shift+E", "Alt+Shift+T"], pt: "Modo apresentação ou gráficos prontos e templates", en: "Open presentation export or chart apps & templates" },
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
      ...rows([...GLOBAL.map((s) => (s.keys.includes("F2") && settings.yellowKeys === "bloomberg" ? { ...s, keys: s.keys.filter((k) => k !== "F2") } : s)), ...yellow(), ...extra])));
}
