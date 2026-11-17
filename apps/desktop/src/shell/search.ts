// Command-line search (Ctrl K): the dropdown under the command input, after reference 9. Two tabs — "Buscar"
// (sections COMANDO, ATIVOS, FUNÇÕES, RECENTES; securities come from /api/search with their kind and market and a
// readable one-liner from the worker's searchdesc.py) and "Perguntar ao ASK" (Enter opens ASK with the text). Each row:
// the full command at the left (security part secondary, function mnemonics in the mnemonic colour), the title and a
// muted description, and an "Enter ↵" hint on the selected row. Owns every input/keydown handler of #cmd: arrows
// move, Enter runs, Tab completes (the last word is completed, earlier words kept), Esc clears and closes, Ctrl+←/→
// switch tabs. The dropdown lives in <body> with fixed position, under the command row.
import "./search.css";
import { api } from "../api";
import { looksLikeTicker, lookup, macroId, parse, QUALIFIERS, registry, secLabel, withMarket } from "../command";
import { t } from "../format";
import { history, settings } from "../state";
import { el } from "../ui";
import { argHint, formatHint } from "./arghint";
import { matchRecentSecurities, rankFunctions, rankSecurities } from "./fuzzy";
import { isInternal } from "./internalfn";
import { cancelPrices, peek, priceText, wantPrices } from "./lastprice";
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
type Section = "ask" | "cmd" | "sec" | "rsec" | "fn" | "recent";
interface Row {
  section: Section;
  /** "Ask ASK: <text>" (plain language that is not a command): Enter sends the text to ASK. */
  ask?: boolean;
  /** Text the input takes when the row is accepted. */
  value: string;
  /** Left column: the command as it will run (cmd, fn, recent rows: `value`; securities: the ticker). */
  key: string;
  under?: string;        // left column, after the ticker (market)
  main: string;          // title (primary)
  sub?: string;          // muted description after the title
  /** Securities: kind and market, quiet caps at the right. */
  chips?: string[];
  /** Securities: a recent one (the ↺ glyph); `noPx` = no last price to look up (the demo security). */
  recent?: boolean;
  noPx?: boolean;
}

const SECTION_LABEL: Record<Section, [string, string]> = {
  ask: ["Perguntar ao ASK", "Ask ASK"], cmd: ["Comando", "Command"], sec: ["Ativos", "Securities"], fn: ["Funções", "Functions"], recent: ["Recentes", "Recent"],
  rsec: ["Ativos recentes", "Recent securities"],
};
/** The market name from searchdesc.py is Portuguese; the English one for those that differ. */
const MARKET_EN: Record<string, string> = { "Cripto": "Crypto", "Índice": "Index", "Moeda": "FX" };

const norm = (s: string) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toUpperCase();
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
  enter: '<path d="M20 5v7a3 3 0 0 1-3 3H6"/><path d="m10 11-4 4 4 4"/>',
  recent: '<path d="M3 12a9 9 0 1 0 3-6.7"/><path d="M3 4v5h5"/><path d="M12 8v4l3 2"/>',
};

/** Wires the dropdown to the input; returns open(), which shows it for the current text (Ctrl+K / F2 / "/" while the
 *  input already has focus, when no focus event fires). */
export function installSearch(input: HTMLInputElement, host: SearchHost): () => void {
  let tab: "search" | "ask" = "search";
  let rows: Row[] = [];
  let sel = -1;
  let seq = 0;
  let busy: AbortController | null = null;
  let timer = 0;
  let pending = false; // securities are being fetched: an empty list means "not yet", not "nothing found"
  const cache = new Map<string, SecHit[]>(); // last terms typed (backspace is instant)
  const known = new Map<string, SecHit>();   // every security the search answered with, to describe the recent ones
  let hint = "";                              // argument hint of the function typed (arghint.ts), "" = none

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
                   onmousedown: (e: Event) => { e.preventDefault(); setTab(id); } }, SVG(icon, 13), tabTx[id]);
  const tabs = el("div", { class: "sx-tabs", role: "tablist" }, tabBtn("search", ICON.search), tabBtn("ask", ICON.ask));
  const list = el("div", { class: "sx-list", role: "listbox", id: "sx-list" });
  const hintEl = el("div", { class: "sx-hint", hidden: true, "aria-live": "polite" });
  const keys = el("span", { class: "sx-keys" });
  const galTx = el("span");
  const foot = el("div", { class: "sx-foot" },
    keys,
    el("button", { class: "sx-gal", type: "button", tabindex: "-1",
                   onmousedown: (e: Event) => { e.preventDefault(); close(); input.blur(); host.openGallery(); } },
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
  const drop = el("div", { class: "sx", hidden: true }, tabs, hintEl, list, foot);
  document.body.append(drop);
  input.setAttribute("autocomplete", "off");
  input.setAttribute("spellcheck", "false");
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-controls", "sx-list");
  input.setAttribute("aria-expanded", "false");

  const isOpen = () => !drop.hidden;

  function place() {
    const r = box.getBoundingClientRect();
    const w = Math.min(Math.max(r.width, 760), innerWidth - 16);
    drop.style.width = `${w}px`;
    drop.style.left = `${Math.max(8, Math.min(r.left, innerWidth - w - 8))}px`;
    drop.style.top = `${r.bottom + 5}px`;
    drop.style.maxHeight = `${Math.max(200, innerHeight - r.bottom - 16)}px`;
  }

  function open() {
    if (drop.hidden) {
      drop.hidden = false;
      input.setAttribute("aria-expanded", "true");
    }
    place();
  }

  function close() {
    drop.hidden = true;
    input.setAttribute("aria-expanded", "false");
    rows = [];
    sel = -1;
    stopBusy();
    cancelPrices();
  }

  function stopBusy() {
    clearTimeout(timer);
    busy?.abort();
    busy = null;
    spin.hidden = true;
    box.classList.remove("sx-busy");
  }

  function setTab(id: "search" | "ask") {
    tab = id;
    sel = -1;
    update();
  }

  // ---- rows
  /** A command line drawn as in reference 9: function mnemonics in the mnemonic colour, the rest (security, tails)
   *  secondary. */
  function cmdText(line: string): HTMLElement[] {
    return line.split(/(\s+)/).filter(Boolean).map((w) =>
      /^\s+$/.test(w) ? el("span", {}, " ") : el("span", { class: registry.has(w.toUpperCase()) ? "sx-mn" : "sx-arg" }, w));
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
    const tks = rows.filter((r) => (r.section === "sec" || r.section === "rsec") && !r.noPx).map((r) => r.key);
    wantPrices(tks, () => list.querySelectorAll<HTMLElement>(".sx-px").forEach(fillPx));
  }

  function rowEl(r: Row, i: number) {
    if (r.ask) {
      return el("div", { class: "sx-row sx-ask", role: "option", id: `sx-o${i}`, "aria-selected": i === sel ? "true" : "false",
                         onmousedown: (e: Event) => { e.preventDefault(); accept(i, true); },
                         onmousemove: () => { if (sel !== i) { sel = i; mark(); } } },
        el("div", { class: "sx-k" }, SVG(ICON.ask, 15), el("span", { class: "sx-mn" }, "ASK")),
        el("div", { class: "sx-m" }, el("span", { class: "sx-main" }, r.main), r.sub ? el("span", { class: "sx-sub" }, r.sub) : null),
        el("div", { class: "sx-end" }, el("kbd", { class: "sx-enter" }, "Enter ↵")));
    }
    const sec = r.section === "sec" || r.section === "rsec";
    const left = sec
      ? el("div", { class: "sx-k" }, r.recent ? el("span", { class: "sx-glyph", "aria-hidden": "true", title: t("Aberto recentemente", "Opened recently") }, "↺") : null,
          el("span", { class: "sx-tk" }, r.key), r.under ? el("span", { class: "sx-arg" }, ` ${r.under}`) : null)
      : el("div", { class: "sx-k" }, r.section === "recent" ? el("span", { class: "sx-glyph", "aria-hidden": "true" }, "↺") : null, ...cmdText(r.key));
    const mid = el("div", { class: "sx-m" }, el("span", { class: "sx-main" }, r.main), r.sub ? el("span", { class: "sx-sub" }, r.sub) : null);
    const end = el("div", { class: "sx-end" },
      sec && !r.noPx ? pxEl(r.key) : null,
      r.chips?.length ? el("span", { class: "sx-chips" }, r.chips.join(" · ")) : null,
      el("kbd", { class: "sx-enter" }, "Enter ↵"));
    return el("div", { class: `sx-row sx-${r.section}`, role: "option", id: `sx-o${i}`, "aria-selected": i === sel ? "true" : "false",
                       onmousedown: (e: Event) => { e.preventDefault(); accept(i, true); },
                       onmousemove: () => { if (sel !== i) { sel = i; mark(); } } }, left, mid, end);
  }

  /** Selection change without rebuilding the list (hover, arrows). */
  function mark() {
    list.querySelectorAll<HTMLElement>(".sx-row").forEach((n, i) => n.setAttribute("aria-selected", i === sel ? "true" : "false"));
    const cur = sel >= 0 ? list.querySelector<HTMLElement>(`#sx-o${sel}`) : null;
    cur?.scrollIntoView({ block: "nearest" });
    if (cur) input.setAttribute("aria-activedescendant", cur.id);
    else input.removeAttribute("aria-activedescendant");
  }

  function paint() {
    labels();
    tabs.querySelectorAll<HTMLElement>(".sx-tab").forEach((b) => b.classList.toggle("on", b.dataset.tab === tab));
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
    mark();
    open();
    refreshPrices();
  }

  function paintAsk() {
    const q = input.value.trim();
    rows = [];
    list.replaceChildren(
      el("div", { class: "sx-h" }, "ASK"),
      q ? el("div", { class: "sx-row sx-ask", role: "option", "aria-selected": "true",
                      onmousedown: (e: Event) => { e.preventDefault(); askNow(); } },
            el("div", { class: "sx-k" }, SVG(ICON.ask, 15), el("span", { class: "sx-mn" }, "ASK")),
            el("div", { class: "sx-m" }, el("span", { class: "sx-main" }, `“${q}”`),
              el("span", { class: "sx-sub" }, t("Enter abre o ASK com esta pergunta", "Enter opens ASK with this question"))),
            el("div", { class: "sx-end" }, el("kbd", { class: "sx-enter" }, "Enter ↵")))
        : el("div", { class: "sx-empty" }, t("Escreva uma pergunta em linguagem natural — por exemplo: como foi o resultado da PETR4 no último trimestre?",
                                             "Write a question in plain language — e.g. how did PETR4's last quarter go?")),
      el("div", { class: "sx-note" }, t("O ASK responde com os dados do terminal e cita as fontes; usa a sua chave Anthropic (custo por uso).",
                                        "ASK answers from the terminal's data and cites its sources; it uses your Anthropic key (pay per use).")));
    input.removeAttribute("aria-activedescendant");
    open();
  }

  // ---- data
  function secRow(s: SecHit, join: (v: string) => string): Row {
    const en = settings.lang === "en";
    const desc = (en ? s.desc_en : s.desc) || s.desc || s.name || "";
    const kind = (en ? s.kind_en : s.kind) || s.kind;
    const value = join(s.ticker);
    const mkt = s.market ? (en ? MARKET_EN[s.market] ?? s.market : s.market) : "";
    // Crypto / index / commodity (and FX in English) name the same word as kind and market: show it once.
    const showKind = !!kind && kind.toLowerCase() !== mkt.toLowerCase();
    return { section: "sec", value, key: s.ticker, main: desc || secLabel(s.ticker), recent: s.recent, noPx: !!s.fixture,
             sub: [value !== s.ticker ? `→ ${value}` : "", s.name && !desc.includes(s.name) ? s.name : "", s.fixture ? t("demonstração", "demo") : ""]
               .filter(Boolean).join(" · ") || undefined,
             chips: [showKind ? kind : "", mkt].filter((c): c is string => !!c) };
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
    // Plain language (docs/ai-screens.md §3): not a command and several words → the first row asks ASK.
    if (p.kind === "error" && plainText(raw)) {
      return { section: "ask", ask: true, value: raw, key: "ASK", main: t(`Perguntar ao ASK: “${raw}”`, `Ask ASK: “${raw}”`),
               sub: t("não é um comando — Enter envia ao ASK", "not a command — Enter sends it to ASK") };
    }
    if (p.kind !== "fn") return null;
    // A question for SEAR keeps the words as typed (the parser keeps them; the row's value must too).
    if (p.ctx.fn === "SEAR" && p.ctx.tails[0]) {
      const q = p.ctx.tails[0];
      return { section: "cmd", value: raw, key: "SEAR", main: t(`Pesquisar: ${q}`, `Search: ${q}`), sub: t("Pesquisa com IA (SEAR)", "AI search (SEAR)") };
    }
    // A lone or partial security ("PET") parses as "PET DESC": only show complete forms.
    if (!lookup(tokens[0]) && (tokens.length < 2 || !looksLikeTicker(tokens[0]))) return null;
    const def = registry.get(p.ctx.fn);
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

  function localRows(raw: string, q: string): { head: Row[]; fns: Row[]; recent: Row[]; last: string; join: (v: string) => string; partialSec: boolean } {
    const words = q.split(/\s+/);
    const last = words[words.length - 1];
    const prefix = words.slice(0, -1).join(" ");
    const join = (v: string) => (prefix ? `${prefix} ${v}` : v);
    const cmdRow = commandRow(raw);
    const fnRow = (d: { name: string; title: [string, string]; help: [string, string] }): Row =>
      ({ section: "fn", value: join(d.name), key: join(d.name), main: t(...d.title), sub: firstSentence(t(...d.help)) });
    const fns: Row[] = last.startsWith(":") ? [] : rankFunctions(last, registry.values(), { limit: 8, skip: isInternal, recency: fnRecency })
      .map((r) => fnRow(r.item));
    const recent = history.filter((h) => h.startsWith(q) && h !== q).slice(0, 5).map(recentRow);
    // "CHART PET": function first, the security possibly still being typed. The command row is then preselected only
    // when a result is exactly the typed ticker (see pickSel in update()).
    const partialSec = !!cmdRow && words.length === 2 && !!lookup(words[0]) && looksLikeTicker(last);
    return { head: cmdRow ? [cmdRow] : [], fns, recent, last, join, partialSec };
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

  function update() {
    const mine = ++seq;
    stopBusy();
    if (tab === "ask") return paint();
    const raw = input.value.trim().replace(/\s+/g, " ");
    const q = raw.toUpperCase();
    if (!q) {
      // Nothing typed: the latest commands, then the securities opened lately (with their exchange and last price).
      rows = [...history.slice(0, 5).map(recentRow),
              ...recentSecs().slice(0, 6).map((tk) => ({ ...secRow(recentHit(tk), (x: string) => x), section: "rsec" as Section }))];
      sel = -1;
      hint = "";
      return paint();
    }
    const { head, fns, recent, last, join, partialSec } = localRows(raw, q);
    // under plain text a security row opens the security alone (the other words are not a command)
    const compose = (secs: SecHit[]) => [...head, ...secs.slice(0, 8).map((s) => secRow(s, head[0]?.ask ? (x: string) => x : join)), ...fns, ...recent];
    hint = argHintOf(raw);
    // Preselection: the command row; for a function-first command whose security may be partial ("CHART PET") the
    // first security row instead (Tab/Enter complete to CHART PETR4), unless a result is exactly the typed ticker.
    // Plain text that names a security ("banco do brasil", "petrobras pn"): the security row is preselected, the ASK
    // row stays first.
    const named = (secs: SecHit[] | undefined) => (!head[0]?.ask || !secs) ? -1
      : secs.slice(0, 8).findIndex((s) => [s.name, s.desc, s.desc_en].some((x) => !!x && norm(x).includes(norm(raw))));
    const pickSel = (secs: SecHit[] | undefined) => {
      if (!rows.length || !head.length) return -1;
      const k = named(secs);
      if (k >= 0) return rows.findIndex((r) => r.section === "sec") + k;
      if (!partialSec || secs?.some((s) => s.ticker.toUpperCase() === last)) return 0;
      return rows.findIndex((r) => r.section === "sec");
    };
    const wantsSecs = last.length >= 2 && !last.startsWith(":") && !/^\d+$/.test(last); // digits = CVM-code lookup
    const hit = wantsSecs ? cache.get(last) : undefined;
    const hits = withRecents(hit ?? [], last);
    rows = compose(hits);
    sel = pickSel(hits);
    pending = wantsSecs && !hit;
    paint();
    if (!wantsSecs || hit) return;
    // Securities: debounced, the previous request cancelled; spinner while it runs.
    timer = window.setTimeout(async () => {
      const ctl = new AbortController();
      busy = ctl;
      spin.hidden = false;
      box.classList.add("sx-busy");
      try {
        const res = await api<{ items: SecHit[] }>(`/api/search?q=${encodeURIComponent(last)}`, { signal: ctl.signal });
        cache.set(last, res.items ?? []);
        if (cache.size > 60) cache.delete(cache.keys().next().value!);
        for (const s of res.items ?? []) known.set(s.ticker, s);
        if (known.size > 300) known.delete(known.keys().next().value!);
        if (mine !== seq || tab !== "search") return;
        pending = false;
        const keep = sel >= 0 ? rows[sel]?.value : undefined;
        const all = withRecents(res.items ?? [], last);
        rows = compose(all);
        // Selection untouched since the preselection (none yet, or still the command row): pick again with the results.
        sel = (partialSec || head[0]?.ask) && (!keep || keep === head[0]?.value) ? pickSel(all)
          : keep ? rows.findIndex((r) => r.value === keep) : -1;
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
    if (r.ask) {
      if (execute) askNow();  // the text as typed (its case kept) goes to ASK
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
    input.value = "";
    host.run(v);
  }

  function askNow() {
    const q = input.value.trim();
    if (!q) return;
    try {
      sessionStorage.setItem(ASK_PENDING, q);
    } catch {
      /* storage blocked: ASK opens without the question */
    }
    input.value = "";
    close();
    tab = "search";
    host.ask(q);
  }

  // Open on focus only when the user caused it (a click on the input, a key such as Ctrl+K or type-anywhere): not on
  // the boot focus, nor when the window regains focus with #cmd still the active element.
  let intent = 0;
  const noteIntent = () => { intent = performance.now(); };
  addEventListener("pointerdown", noteIntent, true);
  addEventListener("keydown", noteIntent, true);
  input.addEventListener("input", () => update());
  input.addEventListener("focus", () => { if (performance.now() - intent < 500) update(); });
  input.addEventListener("blur", () => setTimeout(() => { if (document.activeElement !== input) close(); }, 120));
  addEventListener("resize", () => { if (isOpen()) place(); });
  input.addEventListener("keydown", (e) => {
    if (e.ctrlKey && (e.key === "ArrowRight" || e.key === "ArrowLeft")) {
      e.preventDefault();
      setTab(e.key === "ArrowRight" ? "ask" : "search");
    } else if ((e.key === "ArrowDown" || e.key === "ArrowUp") && tab === "search") {
      if (!isOpen()) {
        e.preventDefault();
        return update();
      }
      if (!rows.length) return;
      e.preventDefault();
      sel = (sel + (e.key === "ArrowDown" ? 1 : -1) + rows.length + (sel < 0 && e.key === "ArrowUp" ? 1 : 0)) % rows.length;
      mark();
    } else if (e.key === "Tab" && !e.shiftKey && tab === "search" && rows.length) {
      e.preventDefault();
      accept(sel >= 0 ? sel : 0);
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (tab === "ask") askNow();
      else if (sel >= 0) accept(sel, true);
      else submit();
    } else if (e.key === "Escape") {
      e.preventDefault();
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
