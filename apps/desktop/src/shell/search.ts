// Search palette for the terminal command line and individual panel windows. The focused input owns the visible
// list and its requests. Arrows move, Enter runs, Tab completes, Escape clears, and Ctrl+←/→ switches Search and ASK.
import "./search.css";
import "../design/classic/search.css";
import { api } from "../api";
import { hasFullHelp, loadHelp, looksLikeTicker, lookup, macroId, parse, QUALIFIERS, registry, secLabel, TICKER_MNEMONICS, withMarket, yellowKeyed } from "../command";
import { t } from "../format";
import { history, load, save, settings } from "../state";
import type { FnDef } from "../types";
import { el } from "../ui";
import { ALL_TEMPLATES } from "../wstemplates";
import { argHint, formatHint } from "./arghint";
import { matchRecentSecurities, rankFunctions, rankSecurities } from "./fuzzy";
import { isInternal } from "./internalfn";
import { cancelPrices, peek, priceText, wantPrices } from "./lastprice";
import { marks } from "./marks";
import { recentSecurities } from "./recents";

export interface SearchHost {
  /** Run a command line in the active panel (or a new one when the workspace is empty). */
  run(cmd: string): void;
  /** Open the function gallery ("Menu de Funções"). */
  openGallery(): void;
  /** Open ASK; the question itself is handed over through sessionStorage (see ASK_PENDING). */
  ask(question: string): void;
  /** Esc on an empty, closed search: give focus back (e.g. to the active panel). Default: blur the input. */
  leave?(): void;
}

/** Same key as functions/ai.ts reads once on render (not imported: ai.ts registers ASK on import, and the
 *  registration order drives HELP and autocomplete). Keeps the question's case, which the command parser loses. */
const ASK_PENDING = "pbb.ask.pending";

interface SecHit { ticker: string; name?: string | null; market?: string; kind?: string; kind_en?: string; desc?: string; desc_en?: string; fixture?: boolean; recent?: boolean }
type Section = "ask" | "cmd" | "chart" | "sec" | "rsec" | "fn" | "saved" | "docs" | "recent";
interface Row {
  section: Section;
  /** "Ask ASK: <text>" (plain language that is not a command): Enter sends the text to ASK. */
  ask?: boolean;
  more?: boolean;
  /** Text the input takes when the row is accepted. */
  value: string;
  /** Left column: the command as it will run (cmd, fn, recent rows: `value`; securities: the ticker). */
  key: string;
  symbol?: string;
  under?: string;        // left column, after the ticker (market)
  main: string;          // title (primary)
  sub?: string;          // muted description after the title
  /** Securities: kind and market, quiet caps at the right. */
  chips?: string[];
  /** Used lately (the ↺ glyph); `noPx` = no last price to look up (the demo security). */
  recent?: boolean;
  /** Enter runs this instead of the value as a command (a headline: the outlet's page). */
  open?: () => void;
  noPx?: boolean;
}

const SECTION_LABEL: Record<Section, [string, string]> = {
  ask: ["Perguntar ao ASK", "Ask ASK"], cmd: ["Comando", "Command"], chart: ["Gráficos", "Charts"], sec: ["ATIVOS", "SECURITIES"], fn: ["Funções", "Functions"],
  recent: ["Recentes", "Recent"], rsec: ["ATIVOS RECENTES", "RECENT SECURITIES"],
  saved: ["Planilhas e espaços de trabalho", "Worksheets & Views"], docs: ["Documentos e notícias", "Documents & News"],
};
/** Securities shown before "More Securities…". */
const SEC_LIMIT = 8;

/** A function of the Charts category. */
const CHART_FNS = new Set(["GP", "CHART", "G", "CCRV", "CURVE", "SEAS"]);
const isChartFn = (d: FnDef) => CHART_FNS.has(d.name) || /gr[áa]fic|chart|graph/i.test(`${d.title[0]} ${d.title[1]}`);

/** The saved graphs of G (functions/graphlib.ts: [{ id, title, trashed }]); anything else in the store is skipped. */
function savedGraphs(): { id: number; title: string }[] {
  const raw = load<unknown>("pbb.graphs", null);
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((g) => (g && !g.trashed && Number.isFinite(Number(g.id)) && typeof g.title === "string" ? [{ id: Number(g.id), title: g.title }] : []));
}

/** Older worksheet stores may hold a map of names to ticker arrays, directly or under `lists`. */
function legacyWorksheets(): [string, string[]][] {
  const raw = load<{ lists?: unknown } | null>("pbb.ws", null);
  const lists = raw?.lists ?? raw;
  if (!lists || typeof lists !== "object" || Array.isArray(lists)) return [];
  return Object.entries(lists).flatMap(([name, tickers]) =>
    name.trim() && Array.isArray(tickers) && tickers.every((ticker) => typeof ticker === "string")
      ? [[name.trim().toUpperCase(), tickers]] : []);
}

/** `text` with the parts that match what is typed in bold (marks.ts). */
const bold = (text: string, words: readonly string[]) => marks(text, words).map((p) => (p.on ? el("b", {}, p.text) : p.text));
/** The market name from searchdesc.py is Portuguese; the English one for those that differ. */
const MARKET_EN: Record<string, string> = { "Cripto": "Crypto", "Índice": "Index", "Moeda": "FX" };

const norm = (s: string) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toUpperCase();
const matchesWords = (query: string, ...fields: string[]) => {
  const words = norm(query).split(/\s+/).filter(Boolean);
  return fields.some((field) => words.every((word) => norm(field).includes(word)));
};
/** First sentence of a help text, for the function rows. */
const firstSentence = (s: string) => (s.match(/^.*?[.!?](\s|$)/)?.[0] ?? s).trim();

const SVG = (d: string, size = 14) => {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24");
  s.setAttribute("width", String(size));
  s.setAttribute("height", String(size));
  s.setAttribute("fill", "none");
  s.setAttribute("stroke", "currentColor");
  s.setAttribute("stroke-width", "1.8");
  s.setAttribute("stroke-linecap", "round");
  s.setAttribute("stroke-linejoin", "round");
  s.innerHTML = d;
  return s;
};
const ICON = {
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  ask: '<path d="M12 3l1.8 4.6L18.5 9l-4.7 1.6L12 15l-1.8-4.4L5.5 9l4.7-1.4z"/><path d="M19 15l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z"/>',
  grid: '<rect x="4" y="4" width="6" height="6" rx="1"/><rect x="14" y="4" width="6" height="6" rx="1"/><rect x="4" y="14" width="6" height="6" rx="1"/><rect x="14" y="14" width="6" height="6" rx="1"/>',
};

let nextId = 0;
let intent = -Infinity;
let dismissCurrent: (() => void) | undefined;
let watchingIntent = false;

/** Wires the dropdown to the input; returns open(), which shows it for the current text (Ctrl+K / F2 / "/" while the
 *  input already has focus, when no focus event fires). */
export function installSearch(input: HTMLInputElement, host: SearchHost, opts: { compact?: boolean; placeholder?: string; clearOnRun?: boolean } = {}): () => void {
  const uid = ++nextId;
  const optionId = (i: number) => `sx-o-${uid}-${i}`;
  const listId = `sx-list-${uid}`;
  let tab: "search" | "ask" = "search";
  let rows: Row[] = [];
  let sel = -1;
  let seq = 0;
  let busy: AbortController | null = null;
  let timer = 0;
  let docTimer = 0;                           // Documents & News: the headlines and filings of the local index (debounced)
  const docCache = new Map<string, Row[]>();
  let pending = false; // securities are being fetched: an empty list means "not yet", not "nothing found"
  const cache = new Map<string, SecHit[]>(); // last terms typed (backspace is instant)
  const known = new Map<string, SecHit>();   // every security the search answered with, to describe the recent ones
  let hint = "";                              // argument hint of the function typed (arghint.ts), "" = none
  let moreSecs = false;                       // "More Securities…" was clicked for the text typed
  let helpPending = false;
  let selectionMoved = () => {};
  const askText = () => input.value.trim().replace(/^(?:\?\s*|ask(?:\s+|$))/i, "");

  // ---- DOM: dropdown in <body>; spinner inside the input's box (the top bar's search wrapper). The language-dependent
  // chrome (spinner, tabs, footer) is filled by labels() on every paint, so a :lang switch reaches it.
  const box = input.parentElement ?? input;
  box.classList.add("sx-host");
  const spinTx = el("span");
  const spin = el("span", { class: "sx-spin", hidden: true, "aria-live": "polite" }, el("i"), spinTx);
  box.append(spin);
  const tabTx = { search: el("span"), ask: el("span") };
  const tabBtn = (id: "search" | "ask", icon: string) =>
    el("button", { class: "sx-tab", type: "button", tabindex: "-1", "data-tab": id,
                   onmousedown: (e: Event) => e.preventDefault(), onclick: () => setTab(id) }, SVG(icon, 13), tabTx[id]);
  const tabs = el("div", { class: "sx-tabs" }, tabBtn("search", ICON.search), tabBtn("ask", ICON.ask));
  const list = el("div", { class: "sx-list", role: "listbox", id: listId });
  const hintEl = el("div", { class: "sx-hint", hidden: true, "aria-live": "polite" });
  const keys = el("span", { class: "sx-keys" });
  const galTx = el("span");
  const foot = el("div", { class: "sx-foot" },
    keys,
    el("button", { class: "sx-gal", type: "button", tabindex: "-1",
                   onmousedown: (e: Event) => e.preventDefault(), onclick: () => { close(); input.blur(); host.openGallery(); } },
      SVG(ICON.grid, 13), galTx));
  function labels() {
    spinTx.textContent = t("Buscando…", "Searching…");
    tabTx.search.textContent = t("Buscar", "Search");
    tabTx.ask.textContent = t("Perguntar ao ASK", "Ask ASK");
    keys.replaceChildren(el("kbd", {}, "↑↓"), t(" navegar ", " move "), el("kbd", {}, "Enter"), t(" executar ", " run "),
      el("kbd", {}, "Tab"), t(" completar ", " complete "), el("kbd", {}, "Esc"), t(" fechar", " close"));
    galTx.textContent = t("Menu de Funções", "Function Menu");
  }
  labels();
  const drop = el("div", { class: opts.compact ? "sx sx-compact" : "sx", hidden: true }, tabs, hintEl, list, foot);
  box.append(drop);
  if (opts.placeholder !== undefined) input.placeholder = opts.placeholder;
  input.setAttribute("autocomplete", "off");
  input.setAttribute("spellcheck", "false");
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-controls", listId);
  input.setAttribute("aria-expanded", "false");

  const isOpen = () => !drop.hidden;
  const panel = opts.compact ? input.closest(".panel") : null;
  const fit = new ResizeObserver(place);

  function place() {
    const r = box.getBoundingClientRect();
    if (!isOpen()) return;
    if (!r.width || !r.height || !input.isConnected) return close();
    const bounds = panel?.getBoundingClientRect();
    const left = Math.max(0, bounds?.left ?? 0);
    const right = Math.min(innerWidth, bounds?.right ?? innerWidth);
    const top = Math.max(0, bounds?.top ?? 0);
    const bottom = Math.min(innerHeight, bounds?.bottom ?? innerHeight);
    const w = Math.min(opts.compact ? r.width : Math.max(620, Math.min(r.width, 920)), right - left);
    if (w <= 0) return close();
    const below = bottom - r.bottom;
    const above = r.top - top;
    const flip = below < 170 && above > below;
    drop.style.width = `${w}px`;
    drop.style.left = `${Math.max(left, Math.min(r.left, right - w))}px`;
    drop.style.top = flip ? "auto" : `${r.bottom}px`;
    drop.style.bottom = flip ? `${innerHeight - r.top}px` : "auto";
    drop.style.maxHeight = `${Math.max(0, flip ? above : below)}px`;
  }

  function open() {
    if (drop.hidden) {
      dismissCurrent?.();
      dismissCurrent = close;
      document.body.append(drop);
      drop.hidden = false;
      input.setAttribute("aria-expanded", "true");
      fit.observe(box);
      if (panel) fit.observe(panel);
      window.addEventListener("resize", place);
    }
    place();
  }

  function close() {
    if (drop.hidden) return;
    ++seq;
    drop.hidden = true;
    box.append(drop);
    fit.disconnect();
    window.removeEventListener("resize", place);
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
    rows = [];
    sel = -1;
    stopBusy();
    if (dismissCurrent === close) {
      dismissCurrent = undefined;
      cancelPrices();
    }
  }

  function stopBusy() {
    clearTimeout(timer);
    clearTimeout(docTimer);
    busy?.abort();
    busy = null;
    spin.hidden = true;
    box.classList.remove("sx-busy");
  }

  function setTab(id: "search" | "ask") {
    if (id === "search" && tab === "ask" && /^(?:\?|ask\s)/i.test(input.value.trimStart())) input.value = askText();
    tab = id;
    sel = -1;
    update();
  }

  // ---- rows
  /** The words typed, folded, for the bold letters. */
  const typed = () => norm(input.value.trim()).split(/\s+/).filter(Boolean);
  /** A command line: function mnemonics white, the rest (security, tails) secondary; matched letters bold. */
  function cmdText(line: string): HTMLElement[] {
    const q = typed();
    return line.split(/(\s+)/).filter(Boolean).map((w) =>
      /^\s+$/.test(w) ? el("span", {}, " ") : el("span", { class: registry.has(w.toUpperCase()) ? "sx-mn" : "sx-arg" }, ...bold(w, q)));
  }

  /** Last price and change of a security row ("—" until the lazy quote arrives, and when it never does). */
  function fillPx(node: HTMLElement) {
    const p = priceText(peek(node.dataset.tk ?? ""));
    node.replaceChildren(el("b", {}, p.price), ...(p.change ? [el("i", { class: p.dir }, p.change)] : []));
    node.title = p.price === "—" ? t("Sem cotação", "No quote") : t("Último preço", "Last price");
  }
  function pxEl(ticker: string) {
    const n = el("span", { class: "sx-px", "data-tk": ticker });
    fillPx(n);
    return n;
  }
  /** Ask for the prices of the securities on screen (debounced, one call) and fill them in place when they arrive. */
  function refreshPrices() {
    if (!isOpen()) return;
    const tks = rows.filter((r) => (r.section === "sec" || r.section === "rsec") && !r.noPx && !r.more).map((r) => r.key);
    wantPrices(tks, () => list.querySelectorAll<HTMLElement>(".sx-px").forEach(fillPx));
  }

  function rowEl(r: Row, i: number) {
    const option = {
      role: "option", id: optionId(i), "aria-selected": String(i === sel),
      onmousedown: (e: Event) => e.preventDefault(),
      onclick: () => accept(i, true),
      onmousemove: () => { if (sel !== i) { selectionMoved(); sel = i; mark(false); } },
    };
    if (r.more) return el("div", { class: "sx-row sx-more", ...option }, r.main, " ›");
    if (r.ask) {
      return el("div", { class: "sx-row sx-ask", ...option },
        el("div", { class: "sx-k" }, SVG(ICON.ask, 15), el("span", { class: "sx-mn" }, "ASK")),
        el("div", { class: "sx-m" }, el("span", { class: "sx-main" }, r.main), r.sub ? el("span", { class: "sx-sub" }, r.sub) : null),
        el("div", { class: "sx-end" }, el("kbd", { class: "sx-enter" }, "Enter ↵")));
    }
    const sec = r.section === "sec" || r.section === "rsec";
    const q = typed();
    const glyph = el("span", { class: "sx-glyph", "aria-hidden": "true", title: t("Usado recentemente", "Used recently") }, r.recent || r.section === "recent" ? "↺" : "");
    const left = sec
      ? el("div", { class: "sx-k" }, glyph, el("span", { class: "sx-tk" }, ...bold(r.symbol ?? r.key, q)), r.under ? el("span", { class: "sx-market" }, r.under) : null)
      : el("div", { class: "sx-k" }, glyph, ...cmdText(r.key));
    const mid = el("div", { class: "sx-m" }, el("span", { class: "sx-main" }, ...bold(r.main, q)), r.sub ? el("span", { class: "sx-sub" }, ...bold(r.sub, q)) : null);
    const end = el("div", { class: "sx-end" },
      sec && !r.noPx ? pxEl(r.key) : null,
      r.chips?.length ? el("span", { class: "sx-chips" }, r.chips.join(" · ")) : null,
      el("kbd", { class: "sx-enter" }, "Enter ↵"));
    // data-cmd: shell/linkmenu.ts gives the row right-click Open / Open in a new panel / Open in a new window and middle-click
    const cmd = !r.open && r.value.trim() ? { "data-cmd": r.value.trim(), title: t("Botão direito: abrir em novo painel ou janela", "Right-click: open in a new panel or window") } : {};
    return el("div", { class: `sx-row sx-${r.section}`, ...option, ...cmd }, left, mid, end);
  }

  /** Selection change without rebuilding the list (hover, arrows). */
  function mark(scroll = true) {
    list.querySelectorAll<HTMLElement>(".sx-row").forEach((n, i) => n.setAttribute("aria-selected", i === sel ? "true" : "false"));
    const cur = sel >= 0 ? list.querySelector<HTMLElement>(`#${optionId(sel)}`) : null;
    if (scroll) cur?.scrollIntoView({ block: "nearest" });
    if (cur) input.setAttribute("aria-activedescendant", cur.id);
    else input.removeAttribute("aria-activedescendant");
  }

  function paint() {
    labels();
    tabs.querySelectorAll<HTMLElement>(".sx-tab").forEach((b) => {
      const on = b.dataset.tab === tab;
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", String(on));
    });
    hintEl.hidden = tab !== "search" || !hint;
    if (!hintEl.hidden) hintEl.replaceChildren(el("span", { class: "sx-hl" }, t("Argumentos", "Arguments")), el("code", {}, hint));
    if (tab === "ask") return paintAsk();
    const nodes: HTMLElement[] = [];
    let last: Section | null = null;
    rows.forEach((r, i) => {
      if (r.section !== last) nodes.push(el("div", { class: "sx-h" }, t(...SECTION_LABEL[r.section])));
      last = r.section;
      nodes.push(rowEl(r, i));
    });
    if (!nodes.length) {
      nodes.push(el("div", { class: "sx-empty" }, input.value.trim() && pending
        ? t("Buscando…", "Searching…")
        : input.value.trim()
        ? t("Nada encontrado. Enter executa o texto como comando; Ctrl+→ pergunta ao ASK.", "Nothing found. Enter runs the text as a command; Ctrl+→ asks ASK.")
        : t("Digite um ticker (PETR4), uma função (CHART) ou um comando (PETR4 CHART).", "Type a ticker (PETR4), a function (CHART) or a command (PETR4 CHART).")));
    }
    list.replaceChildren(...nodes);
    open();
    mark();
    refreshPrices();
  }

  function paintAsk() {
    const q = askText();
    rows = q ? [{ section: "ask", ask: true, value: q, key: "ASK", main: `“${q}”`,
      sub: t("Enter abre o ASK com esta pergunta", "Enter opens ASK with this question") }] : [];
    sel = rows.length ? 0 : -1;
    list.replaceChildren(
      el("div", { class: "sx-h" }, "ASK"),
      rows.length ? rowEl(rows[0], 0)
        : el("div", { class: "sx-empty" }, t("Escreva uma pergunta em linguagem natural — por exemplo: como foi o resultado da PETR4 no último trimestre?",
                                             "Write a question in plain language — e.g. how did PETR4's last quarter go?")),
      el("div", { class: "sx-note" }, t("O ASK responde com os dados do terminal e cita as fontes; usa a sua chave de IA (custo por uso).",
                                        "ASK answers from the terminal's data and cites its sources; it uses your AI key (pay per use).")));
    open();
    mark();
    if (isOpen()) cancelPrices();
  }

  // ---- data
  function secRow(s: SecHit, join: (v: string) => string): Row {
    const en = settings.lang === "en";
    const desc = (en ? s.desc_en : s.desc) || s.desc || s.name || "";
    const kind = (en ? s.kind_en : s.kind) || s.kind;
    const value = join(s.ticker);
    const label = secLabel(macroId(s.ticker) ?? withMarket(s.ticker)[0]);
    const match = /^(.*?) (US Equity|BZ Equity|Equity|Curncy|Comdty|Index|Crypto|Perp)$/.exec(label);
    const mkt = s.market ? (en ? MARKET_EN[s.market] ?? s.market : s.market) : "";
    const marketKey = /^(USD|BRL|EUR)?FX$|MOEDA|CURRENCY/.test(norm(mkt)) ? "FX"
      : /COMMODITY|COMMODITIES|COMDTY/.test(norm(mkt)) ? "Comdty"
      : /^(CRYPTO|CRIPTO)$/.test(norm(mkt)) ? "Crypto"
      : norm(mkt) === "INDICE" || norm(mkt) === "INDEX" ? "Index"
      : match?.[2] === "Curncy" ? "FX" : match?.[2];
    // Crypto / index / commodity (and FX in English) name the same word as kind and market: show it once.
    const showKind = !!kind && kind.toLowerCase() !== mkt.toLowerCase();
    return { section: "sec", value, key: s.ticker, symbol: match?.[1], under: marketKey, main: desc || label, recent: s.recent, noPx: !!s.fixture,
             sub: [value !== s.ticker ? `→ ${value}` : "", s.name && !desc.includes(s.name) ? s.name : "", s.fixture ? t("demonstração", "demo") : ""]
               .filter(Boolean).join(" · ") || undefined,
             chips: [showKind ? kind : "", !marketKey ? mkt : ""].filter((c): c is string => !!c) };
  }

  /** Title of the function a command line runs (recent rows), "" when it is not a function. */
  function titleOf(line: string): string {
    try {
      const p = parse(line);
      const def = p.kind === "fn" ? registry.get(p.ctx.fn) : undefined;
      return def ? t(...def.title) : "";
    } catch {
      return "";
    }
  }
  const recentRow = (h: string): Row => ({ section: "recent", value: h, key: h, main: titleOf(h) });

  /** Text the parser rejected (an unknown function) that reads as plain language: several words, unless it is a
   *  security followed by one word ("PETR4 XYZ", "AAPL US FOO": a mistyped function keeps its error). One word never
   *  gets here (a lone word parses as a security). */
  function plainText(raw: string): boolean {
    const tk = raw.toUpperCase().split(/\s+/).filter(Boolean);
    if (tk.length < 2) return false;
    if (looksLikeTicker(tk[0])) {
      const [, used] = withMarket(tk[0], tk[1]);
      const strong = /\d/.test(tk[0]) || used > 0 || /[.-]/.test(tk[0]) || macroId(tk[0]) !== undefined;
      let i = 1 + used;
      if (tk[i] && QUALIFIERS.has(tk[i])) i++;
      if (strong && tk.length - i <= 1) return false;
    }
    return true;
  }

  /** "PETR4 CHART", "CHART PETR4", ":theme dark", "LAYOUT 2X2" — the text as a whole is a command. */
  function commandRow(raw: string): Row | null {
    const q = raw.toUpperCase();
    const p = parse(raw);
    const tokens = q.split(/\s+/);
    // Settings keep their case (":theme dark"); everything else is upper-cased by the parser anyway.
    if (p.kind === "setting") return p.key ? { section: "cmd", value: raw, key: raw, main: t("Ajuste", "Setting"), sub: t(`Executar ${raw}`, `Run ${raw}`) } : null;
    if (p.kind === "shell") return { section: "cmd", value: q, key: q, main: t("Comando da área de trabalho", "Workspace command"), sub: t(`Executar ${q}`, `Run ${q}`) };
    if (p.kind !== "fn") return null;
    // A question for SEAR keeps the words as typed (the parser keeps them; the row's value must too).
    if (p.ctx.fn === "SEAR" && p.ctx.tails[0]) {
      if (tokens[0] !== "SEAR" && plainText(raw)) return null;
      const q = p.ctx.tails[0];
      return { section: "cmd", value: raw, key: "SEAR", main: t(`Pesquisar: ${q}`, `Search: ${q}`), sub: t("Pesquisa com IA (SEAR)", "AI search (SEAR)") };
    }
    // A lone or partial security ("PET") parses as "PET DESC": only show complete forms.
    const def = registry.get(p.ctx.fn);
    const [, marketTokens] = withMarket(tokens[0], tokens[1]);
    const at = 1 + marketTokens + Number(QUALIFIERS.has(tokens[1 + marketTokens] ?? ""));
    const names = [def?.name, ...(def?.aliases ?? [])];
    if (!names.includes(tokens[0]) && !(looksLikeTicker(tokens[0]) && names.includes(tokens[at]))) return null;
    return { section: "cmd", value: q, key: q, main: def ? t(...def.title) : t(`Executar ${q}`, `Run ${q}`), sub: def ? t(`Executar ${q}`, `Run ${q}`) : undefined };
  }

  /** The security an earlier command line named (history entries put it first: "PETR4 CHART 3M"). */
  const secOfCmd = (cmd: string): string | undefined => {
    const p = parse(cmd);
    return p.kind === "fn" && p.explicitSecurity ? p.ctx.security : undefined;
  };
  const recentSecs = () => recentSecurities(history, secOfCmd);
  /** 0..1 for the functions of the latest commands (1 = the latest): they rank a little higher among equal matches. */
  let recencyFor = "";
  let recencyMap = new Map<string, number>();
  const fnRecency = (name: string) => {
    const key = `${history.length}|${history[0] ?? ""}`;
    if (key !== recencyFor) {
      recencyFor = key;
      recencyMap = new Map();
      history.slice(0, 30).forEach((h, i) => {
        try {
          const p = parse(h);
          if (p.kind === "fn" && !recencyMap.has(p.ctx.fn)) recencyMap.set(p.ctx.fn, 1 - i / 30);
        } catch { /* an old history entry the parser rejects */ }
      });
    }
    return recencyMap.get(name) ?? 0;
  };
  /** Exchange of a security id (Portuguese name, like the worker's), for a recent one the search has not described this session. */
  const marketOf = (id: string) => /\.US$/.test(id) ? "US" : /\.CRYPTO$/.test(id) ? "Cripto" : /\.IDX$/.test(id) ? "Índice"
    : /\.CMD$/.test(id) ? "Commodity" : /\.FX$/.test(id) ? "Moeda" : /\.YF$/.test(id) ? "Yahoo" : "B3";
  const recentHit = (tk: string): SecHit => ({ ...(known.get(tk) ?? { ticker: tk, market: marketOf(tk) }), recent: true });
  /** The search's answer for `last`, reordered (exact ticker first), with the recent securities that match it in front. */
  function withRecents(items: SecHit[], last: string): SecHit[] {
    const rec = recentSecs();
    const mine = matchRecentSecurities(last, rec, 3);
    const seen = new Set(mine.map((x) => x.toUpperCase()));
    const byTicker = new Map(items.map((s) => [s.ticker.toUpperCase(), s]));
    return [...mine.map((tk) => { const h = byTicker.get(tk.toUpperCase()); return h ? { ...h, recent: true } : recentHit(tk); }),
            ...rankSecurities(last, items, rec).filter((s) => !seen.has(s.ticker.toUpperCase()))];
  }

  /** "G 21", "G TERMINAL", or words of a saved graph's title: the graphs to list under Charts. */
  function graphRows(raw: string): Row[] {
    if (!registry.has("G")) return [];
    const words = norm(raw).split(/\s+/).filter(Boolean);
    const byG = words[0] === "G";
    const want = byG ? words.slice(1) : words;
    if (!byG && norm(raw).length < 3) return [];
    const hit = (g: { id: number; title: string }) => {
      const title = norm(g.title);
      return want.every((w) => String(g.id).startsWith(w) || title.split(/\s+/).some((x) => x.startsWith(w)));
    };
    return savedGraphs().filter(hit).slice(0, 5).map((g): Row => ({ section: "chart", value: `G ${g.id}`, key: `G ${g.id}`, main: g.title, sub: t("Meus gráficos e mapas", "My Graphs & Maps") }));
  }

  function savedRows(raw: string): Row[] {
    const listHint = /^(?:W|WLIB)(?:\s+|$)/i;
    const viewHint = /^(?:TPL|TEMPLATE|MODELO)(?:\s+|$)/i;
    const rows: Row[] = [];
    if (!viewHint.test(raw) && registry.has("W")) {
      const query = raw.replace(listHint, "");
      const named = load<Record<string, string[]>>("pbb.lists", {});
      const mainName = load("pbb.watch.name", "") || t("Principal", "Main watchlist");
      const names = new Set([...Object.keys(named ?? {}), ...legacyWorksheets().map(([name]) => name)]);
      names.delete("PRINCIPAL");
      const lists = [["PRINCIPAL", mainName], ...[...names].map((name) => [name, name])];
      for (const [id, title] of lists.filter(([id, title]) => matchesWords(query, id, title)).slice(0, 5)) {
        rows.push({ section: "saved", value: `W ${id}`, key: `W ${id}`, main: title, sub: t("Planilha", "Worksheet") });
      }
    }
    if (!listHint.test(raw)) {
      const query = raw.replace(viewHint, "");
      for (const tpl of ALL_TEMPLATES.filter((d) => matchesWords(query, d.key, ...d.label, ...d.aliases)).slice(0, 5)) {
        const cmd = `TPL ${tpl.key}`;
        rows.push({ section: "saved", value: cmd, key: cmd.toUpperCase(), main: t(...tpl.label), sub: t("Modelo de workspace", "Workspace template") });
      }
    }
    return rows;
  }

  function documentRows(raw: string): Row[] {
    if (raw.length < 2 || !/[\p{L}]/u.test(raw)) return [];
    const actions: [string, string, string][] = [
      ["DS", "Busca de documentos", "Document Search"], ["NSE", "Busca de notícias", "News Search"],
      ["SEAR", "Busca do Terminal", "Terminal Search"], ["HELP", "Busca na ajuda", "Help Search"],
    ];
    return actions.filter(([fn]) => !!lookup(fn)).map(([fn, pt, en]) => ({
      section: "docs", value: `${fn} ${raw}`, key: fn, main: t(pt, en), sub: raw,
    }));
  }

  /** A hit of the local index (/api/nse: Brazil feed, international press and research, CVM filings): a filing opens
   *  in DOCV, a story on the outlet's page; the source and the date go in the description. */
  function docRow(h: any, raw: string): Row {
    const title = String(h.title ?? "").replace(/[\u0002\u0003]/g, "");
    const src = String(h.code || h.publisher || h.source || "").toUpperCase().slice(0, 8);
    const sub = [h.publisher ?? h.source, String(h.date ?? "").slice(0, 10)].filter(Boolean).join(" · ");
    const story = (h.source === "news" || h.source === "bi") && h.link;
    return { section: "docs", key: src || "DOC", main: title, sub, value: !story && h.link ? `DOCV URL:${h.link}` : `NSE ${raw}`,
             ...(story ? { open: () => { window.open(h.link, "_blank", "noopener"); } } : {}) };
  }

  function localRows(raw: string, q: string) {
    const words = q.split(/\s+/);
    const last = words[words.length - 1];
    const prefix = words.slice(0, -1).join(" ");
    const cmdRow = commandRow(raw);
    const prefixFn = words.length === 2 ? lookup(words[0]) : undefined;
    const partialSec = !!prefixFn?.needsSecurity && looksLikeTicker(last) && !prefixFn.tails?.includes(last);
    const [, marketTokens] = withMarket(words[0], words[1]);
    const securityTokens = 1 + marketTokens + Number(QUALIFIERS.has(words[1 + marketTokens] ?? ""));
    const typedTicker = raw.split(/\s+/, 1)[0];
    const securityPrefix = !!prefix && looksLikeTicker(words[0]) && (!lookup(words[0]) || yellowKeyed(words[0], words[1])) &&
      words.length === securityTokens + 1 && (/\d|[.\-]/.test(words[0]) || marketTokens > 0 || !!macroId(words[0]) || /^[A-Z]{1,5}$/.test(typedTicker));
    const context = partialSec || securityPrefix;
    const term = context ? last : raw;
    const join = (v: string) => context ? `${prefix} ${v}` : v;
    const defs = [...registry.values()].filter((d) => !isInternal(d));
    let ranked = q.startsWith(":") || partialSec ? [] : rankFunctions(term, defs, { limit: 8, recency: fnRecency }).map(({ item }) => item);
    if (ranked.length < 8 && term.length >= 3 && !q.startsWith(":") && !partialSec) {
      const helpHits = defs.filter((d) => !ranked.includes(d) && matchesWords(term, ...d.help, d.usage));
      helpHits.sort((a, b) => fnRecency(b.name) - fnRecency(a.name) || a.name.localeCompare(b.name));
      ranked = [...ranked, ...helpHits.slice(0, 8 - ranked.length)];
    }
    const all = ranked.map((d): Row => {
      // A saved-item or free-text query always opens the suggested function by itself.
      const cmd = securityPrefix && d.needsSecurity ? join(d.name) : d.name;
      const help = t(...d.help);
      const excerpt = help.split(/(?<=[.!?])\s+/).find((sentence) => matchesWords(term, sentence));
      return { section: isChartFn(d) ? "chart" : "fn", value: cmd, key: cmd, main: t(...d.title), sub: excerpt ?? firstSentence(help), recent: fnRecency(d.name) > 0 };
    });
    const charts = [...graphRows(raw), ...all.filter((r) => r.section === "chart")], fns = all.filter((r) => r.section === "fn");
    const recent = history.filter((h) => h.startsWith(q) && h !== q).slice(0, 5).map(recentRow);
    const ask: Row | null = !cmdRow && !securityPrefix && !partialSec && plainText(raw) && !!lookup("ASK")
      ? { section: "ask", ask: true, value: raw, key: "ASK", main: raw, sub: t("Abrir como pergunta", "Open as a question") } : null;
    return { cmdRow, charts, fns, recent, ask, term, securityValue: partialSec ? join : (v: string) => v, partialSec };
  }

  /** One line of argument hints for the function typed (from its usage and tails), "" when it names none or none are known. */
  function argHintOf(raw: string): string {
    try {
      const p = parse(raw);
      if (p.kind !== "fn") return "";
      const def = registry.get(p.ctx.fn);
      // The function must be typed, not the default of a bare ticker (PETR4 -> DESC).
      if (!def || !raw.toUpperCase().split(/\s+/).some((w) => lookup(w)?.name === def.name)) return "";
      const h = argHint(def, p.ctx.tails);
      return h ? formatHint(h) : "";
    } catch {
      return "";
    }
  }

  let lastRaw = "";
  function update() {
    const mine = ++seq;
    stopBusy();
    pending = false;
    if (/^(?:\?|ask\s)/i.test(input.value.trimStart())) tab = "ask";
    if (tab === "ask") return paint();
    const raw = input.value.trim().replace(/\s+/g, " ");
    const q = raw.toUpperCase();
    if (raw !== lastRaw) moreSecs = false;
    lastRaw = raw;
    if (!q) {
      // Nothing typed: the latest commands, then the securities opened lately (with their exchange and last price).
      rows = [...history.slice(0, 5).map(recentRow),
              ...recentSecs().slice(0, 6).map((tk) => ({ ...secRow(recentHit(tk), (x: string) => x), section: "rsec" as Section }))];
      sel = -1;
      hint = "";
      return paint();
    }
    if (!hasFullHelp() && !helpPending && raw.length >= 3) {
      helpPending = true;
      void loadHelp().then(() => { if (isOpen() && tab === "search" && sel < 0) update(); }, () => {}).finally(() => { helpPending = false; });
    }
    const { cmdRow, charts, fns, recent, ask, term, securityValue, partialSec } = localRows(raw, q);
    const saved = savedRows(raw);
    const docs = cmdRow ? [] : documentRows(raw);
    const docKey = norm(raw);
    let curSecs: SecHit[] = [];
    const compose = (found: SecHit[]) => {
      // A function code that is also a ticker ("OIL"): the function runs on Enter, as on the terminal; the security
      // with the same code is always offered below it, with its market, so picking it opens "OIL US"
      const secs = !q.includes(" ") && TICKER_MNEMONICS.has(q) && !found.some((s) => norm(s.ticker) === norm(`${q}.US`))
        ? [{ ticker: `${q}.US`, desc: t(`Ativo dos EUA com o código ${q}`, `US security with the code ${q}`),
             desc_en: `US security with the code ${q}` } as SecHit, ...found]
        : found;
      curSecs = secs;
      const more: Row[] = secs.length > SEC_LIMIT && !moreSecs
        ? [{ section: "sec", more: true, value: "", key: "", main: t("Mais ativos…", "More Securities...") }] : [];
      return [...(cmdRow ? [cmdRow] : []), ...(ask ? [ask] : []), ...charts, ...fns,
        ...secs.slice(0, moreSecs ? 40 : SEC_LIMIT).map((s) => secRow(s, securityValue)), ...more, ...saved,
        ...(docs.length ? docCache.get(docKey) ?? [] : []), ...docs, ...recent];
    };
    hint = argHintOf(raw);
    function pickSel(secs: SecHit[]) {
      const firstSec = rows.findIndex((r) => r.section === "sec");
      const graph = /^G\s+(?!\d+$)/.test(q) && charts.find((r) => /^G \d+$/.test(r.value));
      if (graph) return rows.indexOf(graph);
      if (partialSec && firstSec >= 0 && !secs.some((s) => norm(s.ticker) === norm(term))) return firstSec;
      if (cmdRow) return rows.indexOf(cmdRow);
      if (ask) {
        const named = secs.slice(0, SEC_LIMIT).findIndex((s) => [s.name, s.desc, s.desc_en].some((x) => !!x && norm(x).includes(norm(raw))));
        return named >= 0 ? firstSec + named : rows.indexOf(ask);
      }
      return -1;
    }
    const query = norm(term);
    const wantsSecs = query.length >= 2 && !q.startsWith(":") && !/^\d+$/.test(query);
    const hit = wantsSecs ? cache.get(query) : undefined;
    const hits = wantsSecs ? withRecents(hit ?? [], query) : [];
    let moved = false;
    selectionMoved = () => { moved = true; };
    rows = compose(hits);
    sel = pickSel(hits);
    pending = wantsSecs && !hit;
    paint();
    // Documents & News: up to three matching headlines or filings of the local index, above the launchers (no download).
    if (docs.length && raw.length >= 3 && !docCache.has(docKey)) {
      docTimer = window.setTimeout(async () => {
        try {
          const d = await api<any>(`/api/nse?q=${encodeURIComponent(raw)}&limit=3`, { timeoutMs: 8000 });
          docCache.set(docKey, (d.items ?? []).slice(0, 3).map((h: any) => docRow(h, raw)));
        } catch {
          docCache.set(docKey, []);  // worker offline: the launchers stay
        }
        if (docCache.size > 40) docCache.delete(docCache.keys().next().value!);
        if (mine !== seq || tab !== "search" || !isOpen()) return;
        const keep = rows[sel];
        rows = compose(curSecs);
        sel = keep ? rows.findIndex((row) => row.section === keep.section && row.value === keep.value) : -1;
        paint();
      }, 220);
    }
    if (!wantsSecs || hit) return;
    // Securities: debounced, the previous request cancelled; spinner while it runs.
    timer = window.setTimeout(async () => {
      const ctl = new AbortController();
      busy = ctl;
      spin.hidden = false;
      box.classList.add("sx-busy");
      try {
        const res = await api<{ items: SecHit[] }>(`/api/search?q=${encodeURIComponent(term)}`, { signal: ctl.signal });
        if (mine !== seq || tab !== "search") return;
        cache.set(query, res.items ?? []);
        if (cache.size > 60) cache.delete(cache.keys().next().value!);
        for (const s of res.items ?? []) known.set(s.ticker, s);
        if (known.size > 300) known.delete(known.keys().next().value!);
        pending = false;
        const keep = rows[sel];
        const all = withRecents(res.items ?? [], query);
        rows = compose(all);
        sel = moved && keep ? rows.findIndex((row) => row.section === keep.section && row.value === keep.value) : pickSel(all);
        paint();
      } catch {
        /* worker offline or request replaced: functions/history only */
        if (mine === seq && tab === "search") { pending = false; paint(); }
      } finally {
        if (busy === ctl) stopBusy();
      }
    }, 90);
  }

  // ---- actions
  function accept(i: number, execute = false) {
    const r = rows[i];
    if (!r) return;
    if (r.more) {
      moreSecs = true;
      update();
      sel = i;
      mark();
      return;
    }
    if (r.ask) {
      if (execute) askNow();  // the text as typed (its case kept) goes to ASK
      return;
    }
    if (r.open && execute) {
      close();
      r.open();
      return;
    }
    input.value = r.value + (execute ? "" : " ");
    if (execute) submit();
    else update();
  }

  function submit() {
    const v = input.value.trim();
    close();
    if (!v) return;
    if (opts.clearOnRun !== false) input.value = "";
    const worksheet = /^W\s+(.*)$/i.exec(v)?.[1].toUpperCase();
    if (worksheet && worksheet !== "PRINCIPAL") {
      const lists = load<Record<string, string[]> | null>("pbb.lists", null) ?? {};
      if (!Object.hasOwn(lists, worksheet)) {
        const legacy = legacyWorksheets().find(([name]) => name === worksheet);
        if (legacy) save("pbb.lists", { ...lists, [worksheet]: legacy[1] });
      }
    }
    host.run(v);
  }

  function askNow() {
    const q = tab === "ask" ? askText() : input.value.trim();
    if (!q) return;
    try {
      sessionStorage.setItem(ASK_PENDING, q);
    } catch {
      /* storage blocked: ASK opens without the question */
    }
    if (opts.clearOnRun !== false) input.value = "";
    close();
    tab = "search";
    host.ask(q);
  }

  // Open on focus only when the user caused it (a click on the input, a key such as Ctrl+K or type-anywhere): not on
  // the boot focus, nor when the window regains focus with #cmd still the active element.
  if (!watchingIntent) {
    const noteIntent = () => { intent = performance.now(); };
    addEventListener("pointerdown", noteIntent, true);
    addEventListener("keydown", noteIntent, true);
    watchingIntent = true;
  }
  input.addEventListener("input", () => update());
  input.addEventListener("focus", () => { if (performance.now() - intent < 500) update(); });
  input.addEventListener("click", () => { if (!isOpen()) update(); });
  input.addEventListener("blur", close);
  input.addEventListener("keydown", (e) => {
    if (e.isComposing || e.defaultPrevented) return;
    if (e.ctrlKey && (e.key === "ArrowRight" || e.key === "ArrowLeft")) {
      e.preventDefault();
      e.stopPropagation();
      setTab(e.key === "ArrowRight" ? "ask" : "search");
    } else if ((e.key === "ArrowDown" || e.key === "ArrowUp") && tab === "search") {
      e.preventDefault();
      e.stopPropagation();
      if (!isOpen()) {
        return update();
      }
      if (!rows.length) return;
      selectionMoved();
      sel = (sel + (e.key === "ArrowDown" ? 1 : -1) + rows.length + (sel < 0 && e.key === "ArrowUp" ? 1 : 0)) % rows.length;
      mark();
    } else if (e.key === "Tab" && !e.shiftKey && !e.ctrlKey && !e.altKey && !e.metaKey && tab === "search" && rows.length) {
      e.preventDefault();
      e.stopPropagation();
      // nothing selected: the command row, else the first security, else the first row
      const pref = rows.findIndex((r) => r.section === "cmd" || r.section === "ask");
      const sec = rows.findIndex((r) => r.section === "sec" || r.section === "rsec");
      accept(sel >= 0 ? sel : pref >= 0 ? pref : input.value.trim() && sec >= 0 ? sec : 0);
    } else if (e.key === "Enter") {
      e.preventDefault();
      e.stopPropagation();
      if (tab === "ask") askNow();
      else if (sel >= 0) accept(sel, true);
      else submit();
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      if (input.value || isOpen()) {
        input.value = "";
        close();
        tab = "search";
      } else if (host.leave) host.leave();
      else input.blur();
    }
  });

  return () => update();
}
