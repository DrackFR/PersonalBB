// HELP (two-column help page), LAST, IMPORT (manual COTAHIST drop), STATUS.
import { api, post } from "../api";
import { loadHelp, lookup, registry } from "../command";
import { big, date, t } from "../format";
import { history, settings } from "../state";
import { el, fill, loading, showError, table, toast } from "../ui";
import { register } from "../command";
import "./system.css";
import { openOnboarding } from "../onboarding";
import type { FnDef } from "../types";
import { applyBodyToAll, fontAvailable, loadFontFile, resetAllFonts, resetFont, roleFont, useSystemFont, type FontRole } from "../fonts";

/** Theme label for FONTS (the :theme values are "dark" / "light"). */
const themeName = (th: "dark" | "light") => (th === "light" ? t("Claro", "Light") : t("Escuro", "Dark"));

const visible = () => [...registry.values()].filter((d) => !d.name.includes("."));

// ---- HELP: a two-column help page (user capture 2026-11-11). Left: search, GUIDE (Quick Start, Command Syntax,
// Asset Classes) and REFERENCE (Keyboard, Commands, Functions), "Get started" (the onboarding assistant) and "Guide"
// (the README) at its foot. Right: the page. The search looks through every page section and every function.
// "HELP <FN>" opens the same layout on Functions with that function's detail.

/** The full written guide (opened in the browser). */
const GUIDE_URL = "https://github.com/DrackFR/PersonalBB#readme";

type HelpPage = "quick" | "syntax" | "assets" | "keys" | "commands" | "functions" | "credits";
const NAV: { group: [string, string]; pages: [HelpPage, string, string][] }[] = [
  { group: ["Guia", "Guide"], pages: [["quick", "Início rápido", "Quick Start"], ["syntax", "Sintaxe dos comandos", "Command Syntax"], ["assets", "Classes de ativos", "Asset Classes"]] },
  { group: ["Referência", "Reference"], pages: [["keys", "Teclado", "Keyboard"], ["commands", "Comandos", "Commands"], ["functions", "Funções", "Functions"], ["credits", "Créditos", "Credits"]] },
];
const pageTitle = (p: HelpPage) => { for (const g of NAV) for (const [id, pt, en] of g.pages) if (id === p) return t(pt, en); return ""; };
/** The page open last, kept across re-renders (language switch, panel refresh). */
let lastPage: HelpPage = "quick";

type Kid = Node | string | null | false | undefined;
const kbd = (...keys: string[]) => el("span", { class: "hlp-keys" }, ...keys.flatMap((k, i) => [i ? el("span", { class: "hlp-or" }, "/") : null, el("kbd", {}, k)]));
const code = (s: string) => el("code", {}, s);
const sec = (head: string | null, ...body: Kid[]) => el("section", { class: "hlp-sec" }, head ? el("h4", { class: "hlp-h" }, head) : null, ...body);
const para = (...kids: Kid[]) => el("p", {}, ...kids);
const steps = (...items: [string, ...Kid[]][]) => el("ol", { class: "hlp-steps" }, ...items.map(([b, ...rest]) => el("li", {}, el("b", {}, b), " ", ...rest)));
/** Two- or three-column reference rows: first cell in the fixed font (a key, a command, an example). */
const rows = (items: Kid[][]) => el("div", { class: "hlp-rows", role: "list" }, ...items.map((r) =>
  el("div", { class: "hlp-row", role: "listitem" }, ...r.map((c, i) => el("span", { class: i === 0 ? "k" : i === 1 ? "d" : "x" }, c)))));

function quickStart(): Node[] {
  return [
    sec(t("Abrir a linha de comando", "Open the command line"),
      steps(
        [t("Clique na linha de comando da barra de cima.", "Click the top-bar command line."), t("Ela aceita um ticker, um código de função ou uma busca.", "It takes a ticker, a function code or a search.")],
        [t("Use a tecla de comando.", "Press the command key."), t("Hoje ", "Currently "), kbd("Ctrl+K", "F2", "/"), t(" — ou comece a digitar letras fora de um campo; ", " — or just start typing letters outside a field; "), kbd(">"), t(" abre a linha de comando do próprio painel.", " opens the panel's own command line.")],
        [t("Use um atalho.", "Use a shortcut."), t("As funções favoritas fixadas na barra de cima abrem com um clique; ", "The favourite functions pinned in the top bar open in one click; "), kbd("Ctrl+Shift+1–9"), t(" as executa pelo teclado.", " runs them from the keyboard.")])),
    sec(t("Carregar um ativo", "Load a security"),
      para(t("Digite um ticker, por exemplo ", "Type a ticker, for example "), code("PETR4"), t(", e Enter. Um ticker sozinho mantém a função do painel (ou abre DESC); acrescente uma função para trocá-la: ", ", and Enter. A bare ticker keeps the panel's function (or opens DESC); add a function to change it: "), code("PETR4 CHART"),
        t(". O ticker digitado vai também para os outros painéis do mesmo grupo (A–F) que não estejam fixados (⊡).", ". The typed ticker also goes to the other unpinned panels of the same group (A–F)."))),
    sec(t("Ajuda de uma função", "Help on a function"),
      para(kbd("F1"), t(" abre a ajuda da função do painel ativo; ", " opens the help of the active panel's function; "), code(t("HELP <FUNÇÃO>", "HELP <FUNCTION>")), t(" a de qualquer outra; o ícone ? no cabeçalho do painel faz o mesmo.", " any other; the ? icon in the panel header does the same."))),
    sec(t("Janelas e abas", "Windows and tabs"),
      para(t("Cada painel é uma janela livre: arraste pelo cabeçalho, redimensione por qualquer borda ou canto, sobreponha; o clique traz para a frente. Com o encaixe ligado (",
             "Every panel is a free window: drag it by its header, resize it from any edge or corner, overlap them; a click brings one to the front. With snapping on ("), code(":snap on"),
        t(" ou menu do workspace), arraste até uma borda (metade) ou canto (quarto) para encaixar — as janelas encaixadas se reorganizam juntas, a borda entre elas redimensiona as duas, e arrastar uma para fora a solta. Shift ao arrastar: encaixa ao lado de um painel encaixado (bordas) ou troca os dois (meio). Esc cancela.",
          " or the workspace menu), drag to a side (half) or corner (quarter) to snap — snapped windows re-arrange together, the border between two resizes both, and dragging one away frees it. Shift while dragging: snap beside a snapped panel (edges) or swap the two (middle). Esc cancels.")),
      para(t("Abas: arraste uma aba para reordenar, para outro painel (ela muda de painel), para a área de trabalho vazia (vira um painel) ou para fora da janela do app (vira uma janela própria); duplo clique renomeia, botão do meio fecha, botão direito tem o resto. Ativos: botão direito em qualquer ticker (W, notícias, cabeçalho do painel…) abre as funções dele; arraste-o para outro painel para carregá-lo ali.",
             "Tabs: drag a tab to reorder, onto another panel (it moves there), onto the empty desktop (it becomes a panel) or out of the app window (a window of its own); double-click renames, middle-click closes, right-click has the rest. Securities: right-click any ticker (W, news, the panel header…) for its functions; drag it onto another panel to load it there.")),
      para(t("Workspaces guardam também as janelas destacadas e o lugar delas em cada monitor. Janelas independentes (menu do workspace ou ", "Workspaces also keep the popped-out windows and their place on each monitor. Independent windows (workspace menu or "), code(":windows on"),
        t("): cada painel vira uma janela própria e esta janela vira uma barra fina com a linha de comando — o comando vai para a última janela usada; desligar traz todas de volta como painéis.",
          "): every panel becomes a window of its own and this window becomes a thin bar with the command line — commands go to the window used last; turning it off brings them all back as panels."))),
  ];
}

function syntax(): Node[] {
  return [
    sec(t("Formas", "Forms"),
      rows([
        [code(t("[TICKER [MERCADO]] [QUALIF.] FUNÇÃO [opções…]", "[TICKER [MARKET]] [QUALIFIER] FUNCTION [options…]")), t("Ativo primeiro, depois a função.", "Security first, then the function.")],
        [code(t("FUNÇÃO [TICKER] [opções…]", "FUNCTION [TICKER] [options…]")), t("Função primeiro; sem ticker, usa o do painel.", "Function first; with no ticker, the panel's one.")],
        [code("TICKER"), t("Mantém a função do painel (ou DESC).", "Keeps the panel's function (or DESC).")],
        [code(t(":ajuste valor", ":setting value")), t("Um ajuste do terminal — ver Comandos.", "A terminal setting — see Commands.")],
        [code(t("pergunta em palavras?", "a question in words?")), t("Várias palavras terminando em ? abrem a busca com IA (SEAR).", "Several words ending in ? open the AI search (SEAR).")],
      ])),
    sec(t("Exemplos", "Examples"),
      rows([
        [code("PETR4"), t("Ação da B3 na função do painel.", "B3 stock in the panel's function.")],
        [code("PETR4 CHART"), t("Gráfico da PETR4.", "PETR4 chart.")],
        [code("CHART PETR4 VS IBOV INDEX"), t("Gráfico comparando com o Ibovespa.", "Chart against the Ibovespa.")],
        [code("AAPL US DESC"), t("Ação americana.", "US stock.")],
        [code("USDBRL CURNCY"), t("Câmbio (F11 acrescenta CURNCY).", "FX rate (F11 adds CURNCY).")],
        [code("IBOV INDEX MEMB"), t("Membros de um índice.", "Index members.")],
        [code("HELP CHART"), t("Ajuda de uma função.", "Help on one function.")],
      ])),
    sec(t("Opções e aliases", "Options and aliases"),
      para(t("As palavras depois da função são as opções dela; a linha de uso de cada função (HELP <FUNÇÃO>) as lista. Tab completa a função ou o ticker. Com ", "The words after the function are its options; each function's usage line (HELP <FUNCTION>) lists them. Tab completes the function or the ticker. With "),
        code(":alias on"), t(" os códigos alternativos de algumas funções também valem.", " some functions' alternative codes work too."))),
  ];
}

function assetClasses(): Node[] {
  return [
    sec(t("Mercados", "Markets"),
      rows([
        [code("PETR4"), t("Ação, FII ou BDR da B3", "B3 stock, REIT or BDR"), "PETR4 BZ Equity"],
        [code("AAPL US"), t("Ação americana", "US stock"), "AAPL US Equity"],
        [code("IBOV INDEX"), t("Índice (também CDI, SELIC, IPCA)", "Index (also CDI, SELIC, IPCA)"), "IBOV Index"],
        [code("USDBRL CURNCY"), t("Câmbio", "Currency"), "USDBRL Curncy"],
        [code("BRENT CMDTY"), t("Commodity (WTI, GOLD…)", "Commodity (WTI, GOLD…)"), "BRENT Comdty"],
        [code("BTC CRYPTO"), t("Cripto (BTC-USD também)", "Crypto (BTC-USD too)"), "BTC-USD Crypto"],
        [code("ANT PERP"), t("Perpétuo / mercado de previsão", "Perpetual / prediction market"), "ANT Perp"],
        [code("SAP.DE · 7203.T · EURUSD=X"), t("Yahoo Finance pelo sufixo da bolsa", "Yahoo Finance by exchange suffix"), "SAP.DE Equity"],
        [code("^N225 YF"), t("Índice do Yahoo (YF explícito)", "Yahoo index (explicit YF)"), "^N225 Index"],
        [code("BOND …"), t("Títulos públicos (F9 Govt)", "Government bonds (F9 Govt)"), "BOND"],
        [code(t("NOME.CIX", "NAME.CIX")), t("Índice próprio (CIX)", "Custom index (CIX)"), t("NOME Index", "NAME Index")],
      ])),
    sec(t("Qualificadores e teclas de setor", "Qualifiers and sector keys"),
      para(t("Depois do ticker podem vir os qualificadores ", "A ticker may be followed by the qualifiers "), code("EQ FX FUT IDX FUND BOND MACRO"),
        t(". Teclas de função: depois do ticker, ", ". Function keys: after a ticker, "), kbd("F8"), " Equity, ", kbd("F10"), " Index, ", kbd("F11"), " Curncy ", t("e", "and"), " ", kbd("F12"), " Comdty ",
        t("acrescentam o setor e ", "add the sector and "), kbd("F9"), t(" Govt leva ao BOND; Enter executa. Com a linha vazia abrem o panorama: MOST, CURVE BR, WEI, CROSS e GLCO.",
          " Govt goes to BOND; Enter runs it. On an empty line they open the overview: MOST, CURVE BR, WEI, CROSS and GLCO."))),
    sec(t("Fontes e limites", "Sources and limits"),
      para(t("Dados oficiais: CVM (ODbL), BCB SGS. Cotações: brapi (gratuito ≈3 meses) e arquivos COTAHIST da B3 baixados manualmente (IMPORT) — a B3 proíbe coleta automatizada, por isso nada é raspado. FRED requer chave gratuita. 'DEMO3' é uma companhia fictícia de teste (FIXTURE). Não há dados em tempo real, consenso ou preços avaliados.",
             "Official data: CVM (ODbL), BCB SGS. Prices: brapi (free ≈3 months) and manually downloaded B3 COTAHIST files (IMPORT) — B3 forbids automated collection, so nothing is scraped. FRED needs a free key. 'DEMO3' is a fictional test company (FIXTURE). No real-time data, consensus or evaluated prices."))),
  ];
}

/** Attribution the licences ask for. The charts' own TradingView logo is off (charts.ts): this page and the status bar's
 *  "Charts by TradingView" link carry the notice and the link to tradingview.com instead, as the library's licence allows. */
function credits(): Node[] {
  const link = (href: string, text: string) => el("a", { href, target: "_blank", rel: "noopener" }, text);
  return [sec("TradingView Lightweight Charts™",
    para(t("Os gráficos do PersonalBB são desenhados com a biblioteca TradingView Lightweight Charts™ (licença Apache 2.0).",
           "PersonalBB's charts are drawn with the TradingView Lightweight Charts™ library (Apache License 2.0).")),
    para("TradingView Lightweight Charts™ — Copyright © TradingView, Inc. ", link("https://www.tradingview.com/", "https://www.tradingview.com/")),
    para(t("Produto criado pela TradingView: ", "Product created by TradingView: "), link("https://www.tradingview.com/lightweight-charts/", "tradingview.com/lightweight-charts")),
    para(t("Inclui partes do tslib (© Microsoft Corporation, licença BSD Zero Clause).", "Includes parts of tslib (© Microsoft Corporation, BSD Zero Clause License)."))),
  ];
}

function keyboard(): Node[] {
  return [
    sec(t("Linha de comando", "Command line"),
      rows([
        [kbd("Ctrl+K", "F2", "/"), t("Abrir a linha de comando e a busca", "Open the command line and search")],
        [kbd(">"), t("Linha de comando do painel em foco", "The focused panel's command line")],
        [kbd("Tab"), t("Completar", "Complete")],
        [kbd("Enter"), t("Executar", "Run")],
        [kbd("Esc"), t("Limpar / voltar ao painel", "Clear / back to the panel")],
        [kbd("F8", "F9", "F10", "F11", "F12"), t("Teclas de setor: Equity, Govt, Index, Curncy, Comdty", "Sector keys: Equity, Govt, Index, Curncy, Comdty")],
        [code(":keys app|bloomberg"), t("Teclas amarelas (Configurações › Geral): do app (F2 busca, F9 Govt, F12 Comdty) ou do terminal (F2 Govt, F3 Corp, F5 M-Mkt, F9 Cmdty, F12 Port)",
                                       "Yellow keys (Settings › General): the app's (F2 search, F9 Govt, F12 Comdty) or the terminal's (F2 Govt, F3 Corp, F5 M-Mkt, F9 Cmdty, F12 Port)")],
        [kbd("Ctrl+Shift+1–9"), t("Comandos favoritos", "Favourite commands")],
      ])),
    sec(t("Painéis e workspaces", "Panels and workspaces"),
      rows([
        [kbd("F1"), t("Ajuda da função do painel ativo", "Help on the active panel's function")],
        [kbd("Alt+←"), t("Voltar", "Back")],
        [kbd("Ctrl+1–9"), t("Ir ao painel n (ou trazer a janela n)", "Go to panel n (or raise window n)")],
        [kbd("Ctrl+T"), t("Novo painel", "New panel")],
        [kbd("Ctrl+Shift+N"), t("Novo painel em janela própria", "New panel in its own window")],
        [kbd("Ctrl+Shift+T"), t("Reabrir o último painel fechado", "Reopen the last closed panel")],
        [kbd("Ctrl+Z", "Ctrl+Shift+Z"), t("Desfazer / refazer o layout dos painéis", "Undo / redo the panel layout")],
        [kbd("Ctrl+Tab", "Ctrl+Shift+Tab"), t("Workspace seguinte / anterior", "Next / previous workspace")],
        [kbd(t("Ctrl+roda", "Ctrl+wheel"), "Ctrl+=", "Ctrl+-", "Ctrl+0"), t("Zoom do painel", "Panel zoom")],
      ])),
    sec(t("Dados", "Data"),
      rows([
        [kbd("Ctrl+Shift+E"), t("Exportar a tabela em CSV", "Export the table as CSV")],
        [kbd("Ctrl+C"), t("Copiar a tabela (TSV) quando nada está selecionado", "Copy the table (TSV) when nothing is selected")],
      ])),
  ];
}

function commands(): Node[] {
  return [
    sec(t("Shell", "Shell"),
      rows([
        [code("NEW [WINDOW]"), t("Novo painel (ou em janela própria)", "New panel (or in its own window)")],
        [code("CLOSE"), t("Fechar o painel ativo", "Close the active panel")],
        [code("TEMPLATE | TPL [EARNINGS|MACRO|PORTFOLIO|DEEP] [ativo]"), t("Novo workspace de painéis ligados para uma tarefa (também no + das abas)", "New workspace of linked panels for a task (also in the tab strip's +)")],
        [code("LAYOUT 2x2|1+2|3x1|1|AUTO|CASCADE"), t("Arranjo dos painéis", "Panel arrangement")],
        [code("FLOAT"), t("Soltar / encaixar o painel ativo", "Free / snap the active panel")],
        [code("GROUP A–F"), t("Grupo de ligação do painel (sem letra: nenhum)", "The panel's link group (no letter: none)")],
        [code("PIN"), t("Fixar: o painel não segue o grupo", "Pin: the panel does not follow its group")],
        [code("BACK"), t("Voltar", "Back")],
        [code("CLEAR"), t("Limpar o painel", "Clear the panel")],
        [code("LAST"), t("Últimos comandos; clique para repetir", "Recent commands; click to rerun")],
      ])),
    sec(t("Ajustes", "Settings"),
      rows([
        [code(":lang pt|en"), t("Idioma", "Language")],
        [code(":tz <IANA>|market"), t("Fuso horário", "Time zone")],
        [code(":theme dark|light"), t("Tema (também em Opções › Tema)", "Theme (also in Options › Theme)")],
        [code(":palette default|cb"), t("Paleta (cb: daltônicos)", "Palette (cb: colour-blind)")],
        [code(":alias on|off"), t("Códigos alternativos das funções", "Functions' alternative codes")],
        [code(":snap on|off"), t("Encaixe das janelas", "Window snapping")],
        [code(":windows on|off"), t("Janelas independentes", "Independent windows")],
        [code(":ribbon on|off"), t("Faixa de cotações", "Quote ribbon")],
      ])),
  ];
}

function fnRows(defs: FnDef[], open: (name: string) => void) {
  return el("div", { class: "cmd-list", role: "list" }, ...defs.map((d) =>
    el("a", { href: "#", class: "cmd-row", role: "listitem", onclick: (e: Event) => { e.preventDefault(); open(d.name); } },
      el("span", { class: "mn" }, d.name), el("span", { class: "tt" }, t(...d.title)), el("span", { class: "us", title: d.usage }, d.usage))));
}

register({
  name: "HELP",
  title: ["Ajuda", "Help"],
  usage: "HELP [FUNÇÃO]",
  help: ["Ajuda do terminal: início rápido, sintaxe dos comandos, classes de ativos, teclado, comandos e o catálogo de funções, com busca; HELP <FUNÇÃO> abre a ajuda detalhada de uma função.",
         "Terminal help: quick start, command syntax, asset classes, keyboard, commands and the function catalogue, searchable; HELP <FUNCTION> opens one function's detailed help."],
  async render(v) {
    const first = v.ctx.tails[0] && lookup(v.ctx.tails[0]);
    // The boot registry has only the first sentence of the help of functions not loaded yet: the full texts (one small
    // chunk, once) are fetched in the background — the layout is drawn at once and the current page repainted when they
    // arrive (the detail page and the search need them); if that fails the first sentence stays.
    let page: HelpPage = first ? "functions" : lastPage;
    let detail: FnDef | undefined = first ? lookup(first.name) ?? first : undefined;

    const main = el("div", { class: "hlp-main" });
    const navItems = new Map<HelpPage, HTMLButtonElement>();
    const search = el("input", { type: "search", class: "field hlp-search", placeholder: t("Buscar", "Search"), "aria-label": t("Buscar na ajuda", "Search help"), spellcheck: "false" }) as HTMLInputElement;
    // HELP <text> that is not a function (the command search's Help Search row): open with the search filled in
    if (v.ctx.tails.length && !first) search.value = v.ctx.tails.join(" ").toLowerCase();
    const nav = el("nav", { class: "hlp-nav", "aria-label": t("Ajuda", "Help") }, ...NAV.map((g) => [
      el("div", { class: "hlp-group" }, t(...g.group)),
      ...g.pages.map(([id, pt, en]) => {
        const b = el("button", { type: "button", class: "hlp-nav-i", onclick: () => { search.value = ""; detail = undefined; go(id); } }, t(pt, en)) as HTMLButtonElement;
        navItems.set(id, b);
        return b;
      }),
    ]));
    const side = el("aside", { class: "hlp-side" }, search, nav,
      el("div", { class: "hlp-foot" },
        el("button", { type: "button", class: "btn hlp-cta", onclick: () => openOnboarding() }, t("Primeiros passos", "Get started"), el("span", { class: "hlp-arr", "aria-hidden": "true" }, "↗")),
        el("a", { class: "btn hlp-guide", href: GUIDE_URL, target: "_blank", rel: "noopener noreferrer" }, t("Guia", "Guide"), el("span", { class: "hlp-arr", "aria-hidden": "true" }, "↗"))));

    const openFn = (name: string) => { search.value = ""; detail = lookup(name); v.subtitle(name); go("functions"); };
    const head = (title: string, lead?: Kid) => [el("h2", { class: "hlp-title" }, title), lead ? el("p", { class: "hlp-lead" }, lead) : null];
    const build = (p: HelpPage): Node[] => p === "quick" ? quickStart() : p === "syntax" ? syntax() : p === "assets" ? assetClasses() : p === "keys" ? keyboard() : p === "commands" ? commands()
      : p === "credits" ? credits() : [sec(null, fnRows(visible(), openFn))];
    const leads: Record<HelpPage, () => string> = {
      quick: () => t("O PersonalBB é um terminal financeiro de painéis. Use a linha de comando para digitar comandos, buscar ativos e abrir funções.",
                     "PersonalBB is a panel-first financial terminal. Use the command line to enter commands, search securities and open functions."),
      syntax: () => t("Um comando nomeia um ativo, uma função, ou os dois, seguidos das opções da função.", "A command names a security, a function or both, followed by the function's options."),
      assets: () => t("Como digitar cada tipo de ativo, e o rótulo que o painel mostra.", "How to type each kind of security, and the label the panel shows."),
      keys: () => t("Atalhos de teclado do terminal.", "The terminal's keyboard shortcuts."),
      commands: () => t("Comandos do shell, que agem sobre os painéis, e ajustes que começam com dois-pontos.", "Shell commands, which act on the panels, and settings that start with a colon."),
      functions: () => t(`${visible().length} funções. Clique em uma para a ajuda detalhada.`, `${visible().length} functions. Click one for its detailed help.`),
      credits: () => t("Software de terceiros cujas licenças pedem atribuição.", "Third-party software whose licences ask for attribution."),
    };

    function paintDetail(d: FnDef) {
      fill(main,
        el("button", { type: "button", class: "btn ghost sm hlp-back", onclick: () => { detail = undefined; v.subtitle(""); go("functions"); } }, t("← Funções", "← Functions")),
        ...head(`${d.name} — ${t(...d.title)}`),
        sec(t("Uso", "Usage"), para(code(d.usage))),
        sec(t("Descrição", "Description"), para(t(...d.help))),
        d.aliases?.length ? sec(t("Aliases (com :alias on)", "Aliases (with :alias on)"), para(code(d.aliases.join(", ")))) : null,
        el("p", {}, el("button", { type: "button", class: "btn sm", onclick: () => v.run(d.name) }, t(`Abrir ${d.name}`, `Open ${d.name}`))));
    }

    function paintSearch(q: string) {
      const needle = q.toLowerCase();
      const hits: Node[] = [];
      for (const g of NAV) for (const [id] of g.pages) {
        if (id === "functions") continue;
        for (const s of build(id)) {
          if (!(s instanceof HTMLElement) || !s.textContent?.toLowerCase().includes(needle)) continue;
          const label = el("button", { type: "button", class: "hlp-from", onclick: () => { search.value = ""; go(id); } }, pageTitle(id));
          s.prepend(label);
          hits.push(s);
        }
      }
      // Name hits first, then title, then usage / help / aliases (as the gallery ranks them).
      const has = (xs: string[]) => xs.some((x) => x.toLowerCase().includes(needle));
      const rank = (d: FnDef) => d.name.toLowerCase().startsWith(needle) ? 0 : has([d.name]) ? 1 : has(d.title) ? 2 : has([d.usage, ...d.help, ...(d.aliases ?? [])]) ? 3 : -1;
      const fns = visible().map((d) => [rank(d), d] as const).filter(([r]) => r >= 0).sort((a, b) => a[0] - b[0]).map(([, d]) => d);
      fill(main, ...head(t(`Resultados para “${q}”`, `Results for “${q}”`)),
        ...hits,
        fns.length ? sec(`${t("Funções", "Functions")} · ${fns.length}`, fnRows(fns, openFn)) : null,
        !hits.length && !fns.length ? el("p", { class: "hlp-lead" }, t("Nada encontrado.", "Nothing found.")) : null);
    }

    function go(p: HelpPage) {
      page = p;
      lastPage = p;
      for (const [id, b] of navItems) { const on = id === p && !search.value.trim(); b.classList.toggle("on", on); b.toggleAttribute("aria-current", on); }
      if (search.value.trim()) return paintSearch(search.value.trim());
      if (p === "functions" && detail) return paintDetail(detail);
      fill(main, ...head(pageTitle(p), leads[p]()), ...build(p));
      main.scrollTop = 0;
    }

    search.addEventListener("input", () => go(page));
    search.addEventListener("keydown", (e) => { if (e.key === "Escape" && search.value) { e.preventDefault(); e.stopPropagation(); search.value = ""; go(page); } });
    if (detail) v.subtitle(detail.name);
    v.body.replaceChildren(el("div", { class: "hlp" }, side, main));
    go(page);
    v.status({ source: "PersonalBB", base: settings.lang === "en" ? "en-US" : "pt-BR" });
    void loadHelp().then(() => {
      if (v.signal.aborted) return;
      if (detail) detail = lookup(detail.name) ?? detail; // the registry entry now carries the full text
      const top = main.scrollTop;
      go(page);
      main.scrollTop = top;
    }, (e: unknown) => console.warn(e));
  },
});

register({
  name: "LAST",
  title: ["Histórico de comandos", "Command history"],
  usage: "LAST",
  help: ["Últimos comandos executados; clique para repetir.", "Recent commands; click to rerun."],
  render(v) {
    v.body.replaceChildren(history.length
      ? table(history.map((h, i) => ({ i: i + 1, cmd: h })), [{ key: "i", label: "#", num: true }, { key: "cmd", label: t("Comando", "Command") }],
          { onRow: (r) => v.run(r.cmd) })
      : el("div", { class: "empty" }, t("Sem histórico", "No history")));
  },
});

register({
  name: "IMPORT",
  title: ["Importar COTAHIST (manual)", "Import COTAHIST (manual)"],
  usage: "IMPORT",
  help: [
    "Arraste um arquivo COTAHIST_AAAA.ZIP / COTAHIST_DDDMMAAAA.ZIP (ou .TXT) baixado manualmente do site da B3. O arquivo é lido localmente; o mercado à vista (lote padrão) entra como 'B3 COTAHIST (manual)' e tem prioridade nos gráficos.",
    "Drop a COTAHIST_YYYY.ZIP / COTAHIST_DDMMYYYY.ZIP (or .TXT) file downloaded by hand from B3. It is parsed locally; the round-lot cash market is stored as 'B3 COTAHIST (manual)' and takes priority in charts.",
  ],
  render(v) {
    const input = el("input", { type: "file", accept: ".zip,.txt,.ZIP,.TXT", multiple: true, style: { display: "none" } }) as HTMLInputElement;
    const log = el("div");
    const drop = el("div", { class: "drop", tabindex: "0", onclick: () => input.click(), onkeydown: (e: KeyboardEvent) => e.key === "Enter" && input.click() },
      el("div", { class: "drop-t" }, t("Fonte requer download manual — solte o arquivo aqui", "Source requires manual download — drop the file here")),
      el("div", {}, t("ou clique para escolher · ", "or click to choose · "),
        el("a", { href: "https://www.b3.com.br/pt_br/market-data-e-indices/servicos-de-dados/market-data/historico/mercado-a-vista/cotacoes-historicas/",
                  target: "_blank", rel: "noopener noreferrer", onclick: (e: Event) => e.stopPropagation() }, t("abrir página da B3", "open B3 page"))));
    const files = async (list: FileList | null) => {
      for (const f of Array.from(list ?? [])) {
        const row = el("div", { class: "note" }, `${f.name}: ${t("importando…", "importing…")} (${big(f.size)} bytes)`);
        log.prepend(row);
        try {
          const r = await post("/api/import/cotahist", await f.arrayBuffer(), { "X-Filename": f.name });
          row.textContent = `${f.name}: ${r.rows} ${t("linhas", "rows")}, ${r.tickers} tickers, ${date(r.first)} → ${date(r.last)}`;
          toast(t("COTAHIST importado", "COTAHIST imported"));
        } catch (e) {
          row.textContent = `${f.name}: ${(e as Error).message}`;
          row.className = "note warn";
        }
      }
    };
    input.addEventListener("change", () => files(input.files));
    drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
    drop.addEventListener("dragleave", () => drop.classList.remove("over"));
    drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); files(e.dataTransfer?.files ?? null); });
    v.body.replaceChildren(drop, input, log,
      el("div", { class: "note" }, t("A B3 declara que seus dados não podem ser coletados automaticamente; este terminal só lê arquivos que você mesmo baixou.",
                                     "B3 states its data may not be collected automatically; this terminal only reads files you downloaded yourself.")));
    v.status({ source: "B3 COTAHIST (manual)", badge: "manual", badgeText: "Manual" });
  },
});

register({
  name: "FONTS",
  title: ["Fontes e tema", "Fonts and theme"],
  usage: "FONTS",
  help: [
    "Uma fonte por tipo de texto: texto padrão (corpo, tabelas, notícias, rótulos), cabeçalhos (barras de título, cabeçalhos de tabela, menus, seções), números (células numéricas, preços, blocos do GD, GMM, horas do CLOCK), linha de comando e campos, e monoespaçada (SQL do QL, códigos, chaves). Para cada um, use uma fonte instalada no Windows (nome + Usar) ou carregue um arquivo (.ttf/.otf/.woff/.woff2); Padrão volta à fonte do tema — os outros tipos seguem o texto padrão enquanto estiverem em Padrão (Aplicar a todos faz isso de uma vez). As fontes proprietárias de terminais comerciais não são distribuídas com o app; se você tiver licença e a fonte instalada, informe o nome. Os arquivos ficam apenas neste computador. Tema: :theme dark | light (escuro, claro); Opções › Tema alterna escuro ↔ claro.",
    "One font per kind of text: default text (body, tables, news, labels), headers (title bars, table headers, menus, sections), numbers (numeric cells, prices, GD tiles, GMM, CLOCK times), command line & fields, and fixed (QL SQL, code, keys). For each, use a font installed on Windows (name + Use) or load a file (.ttf/.otf/.woff/.woff2); Default goes back to the theme font — the other kinds follow default text while on Default (Apply to all does that in one go). Commercial terminals' proprietary fonts are not shipped with the app; if you are licensed and have it installed, enter its name. Files stay on this computer only. Theme: :theme dark | light; Options › Theme toggles dark ↔ light.",
  ],
  render(v) {
    // Every font change re-renders this screen (and the chart panels) through the FONTS_CHANGED event (main.ts).
    const refresh = (quiet = false) => { if (!quiet) toast(t("Fonte aplicada", "Font applied")); };
    const describe = (role: FontRole) => {
      const c = roleFont(role);
      if (c.source === "default") {
        if (role === "body") return t("padrão do tema", "theme default");
        if (role === "fixed") return t("padrão (segue o texto padrão; sem ele, monoespaçada do tema)", "default (follows default text; otherwise the theme's monospace)");
        return t("padrão (igual ao texto padrão)", "default (same as default text)");
      }
      return `${c.source === "file" ? t("arquivo", "file") : t("instalada", "installed")}: ${c.name}`;
    };
    const roles: { role: FontRole; label: string; stack: string; sample: string }[] = [
      { role: "body", label: t("Texto padrão", "Default text"), stack: "var(--sans)",
        sample: t("Petrobras PN · Notícias, tabelas e rótulos", "Petrobras PN · News, tables and labels") },
      { role: "head", label: t("Cabeçalhos", "Headers"), stack: "var(--stack-head)",
        sample: t("PETR4 BZ Equity · Gráfico de preços", "PETR4 BZ Equity · Price chart") },
      { role: "num", label: t("Números", "Numbers"), stack: "var(--stack-num)", sample: "52,20  +1,24%  1.234.567,89  0O 1lI" },
      { role: "cmd", label: t("Linha de comando e campos", "Command line & fields"), stack: "var(--stack-cmd)", sample: "PETR4 CHART YTD VS CDI.IDX" },
      { role: "fixed", label: t("Monoespaçada", "Fixed"), stack: "var(--fixed)", sample: "SELECT ticker, close FROM price_bar" },
    ];
    const row = ({ role, label, stack, sample }: (typeof roles)[number]) => {
      const c = roleFont(role);
      const file = el("input", { type: "file", accept: ".ttf,.otf,.woff,.woff2", style: { display: "none" } }) as HTMLInputElement;
      file.addEventListener("change", async () => {
        const f = file.files?.[0];
        if (!f) return;
        try { await loadFontFile(role, f); refresh(); } catch { toast(t("Arquivo não é uma fonte válida", "Not a valid font file")); }
      });
      const sysName = el("input", { class: "field", placeholder: t("fonte instalada, ex.: Segoe UI, Consolas", "installed font, e.g. Segoe UI, Consolas"),
                                    "aria-label": t("Fonte instalada", "Installed font"), value: c.source === "system" ? c.name : "" }) as HTMLInputElement;
      const useSys = async () => {
        const name = sysName.value.trim();
        // An empty field is not a reset (that is "Padrão"): it would also delete an uploaded file.
        if (!name) return toast(t("Digite o nome de uma fonte instalada", "Type the name of an installed font"));
        const missing = !fontAvailable(name);
        if (missing) toast(t(`“${name}” não parece instalada — usando fallback`, `“${name}” does not seem installed — using fallback`));
        await useSystemFont(role, name);
        refresh(missing); // keep the warning on screen
      };
      sysName.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); useSys(); } });
      return el("div", { class: "sys-row", "data-font-role": role },
        el("div", { class: "sys-l" }, el("b", {}, label), el("span", {}, describe(role)),
          el("div", { class: `sys-sample ${role === "num" ? "num" : ""}`, style: { fontFamily: stack } }, sample)),
        el("div", { class: "sys-c" },
          sysName,
          el("button", { class: "btn", onclick: useSys }, t("Usar", "Use")),
          el("button", { class: "btn primary", onclick: () => file.click() }, t("Carregar arquivo…", "Load file…")), file,
          el("button", { class: "btn", onclick: async () => { await resetFont(role); refresh(); } }, t("Padrão", "Default")),
          role === "body"
            ? el("button", { class: "btn", title: t("Os outros tipos de texto voltam ao padrão e passam a usar a fonte do texto padrão", "The other kinds of text go back to default and follow the default-text font"),
                             onclick: async () => { await applyBodyToAll(); refresh(); } }, t("Aplicar a todos", "Apply to all"))
            : null));
    };
    v.body.replaceChildren(el("div", { class: "sys-page" },
      el("h3", { class: "sys-h" }, t("Tema", "Theme")),
      el("div", { class: "sys-row" },
        el("div", { class: "sys-l" }, el("b", {}, t("Tema", "Theme")), el("span", {}, t("Escuro ou claro; Opções › Tema também alterna.", "Dark or light; Options › Theme toggles it too."))),
        el("div", { class: "sys-c" }, el("div", { class: "seg", role: "group", "aria-label": t("Tema", "Theme") },
          ...(["dark", "light"] as const).map((th) => el("button", { type: "button", "aria-pressed": String(settings.theme === th), class: settings.theme === th ? "on" : "",
                                                                      onclick: () => v.run(`:theme ${th}`) }, themeName(th)))))),
      el("h3", { class: "sys-h" }, t("Fontes", "Fonts")),
      ...roles.map(row),
      el("div", { class: "sys-row" },
        el("div", { class: "sys-l" }, el("b", {}, t("Restaurar padrão", "Reset all")), el("span", {}, t("Todos os tipos de texto voltam à fonte do tema.", "Every kind of text goes back to the theme font."))),
        el("div", { class: "sys-c" }, el("button", { class: "btn", onclick: async () => { await resetAllFonts(); refresh(); } }, t("Restaurar padrão", "Reset all")))),
      el("div", { class: "note" }, t("Arquivos de fonte comerciais costumam ter licença restrita: carregue apenas fontes que você tem direito de usar.",
                                     "Commercial font files are usually restrictively licensed: load only fonts you are entitled to use."))));
    v.status({ source: t("preferências locais", "local preferences"), badge: "manual", badgeText: "local" });
  },
});

register({
  name: "STATUS",
  title: ["Estado do worker", "Worker status"],
  usage: "STATUS",
  help: ["Modo, diretórios, uso do cache bruto (teto 20 GiB) e contagem de registros.", "Mode, directories, raw cache usage (20 GiB cap) and row counts."],
  async render(v) {
    loading(v, "worker");
    try {
      const s = await api("/api/status", { signal: v.signal });
      const row = (label: string, desc: string, val: string) => el("div", { class: "sys-row" },
        el("div", { class: "sys-l" }, el("b", {}, label), el("span", {}, desc)), el("div", { class: "sys-val" }, val));
      v.body.replaceChildren(el("div", { class: "sys-page" },
        el("h3", { class: "sys-h" }, t("Worker", "Worker")),
        row(t("Modo", "Mode"), t("De onde o worker tira os dados.", "Where the worker takes its data from."), s.mode),
        row(t("Dados (cache imutável)", "Data (immutable cache)"), t("Pasta dos dados públicos baixados.", "Folder of the downloaded public data."), s.data_dir),
        row(t("Estado (sqlite)", "State (sqlite)"), t("Pasta do banco com as suas informações.", "Folder of the database with your own records."), s.state_dir),
        row(t("Cache bruto", "Raw cache"), t("Arquivos brutos guardados, com o teto de espaço.", "Stored raw files, with the space cap."),
            `${big(s.raw_cache.bytes)}B · ${s.raw_cache.files} ${t("arquivos", "files")} · ${t("teto", "cap")} ${big(s.raw_cache.limit_bytes)}B`),
        row(t("Cadastro", "Registry"), t("Tickers no cadastro de ativos.", "Tickers in the security registry."), s.universe.tickers + (s.universe.error ? ` (${s.universe.error})` : "")),
        el("h3", { class: "sys-h" }, t("Registros", "Records")),
        el("div", { class: "sys-counts" }, ...Object.entries(s.counts).map(([k, n]) => el("div", { class: "kvt" }, el("span", {}, k), el("span", {}, String(n)))))));
      v.status({ source: "worker", badge: "fresh", badgeText: "ok" });
    } catch (e) {
      showError(v, e);
    }
  },
});
