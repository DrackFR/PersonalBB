// Top-bar search (Ctrl K): the dropdown under the command input. Two tabs — "Buscar" (sections COMANDO, ATIVOS,
// FUNÇÕES, RECENTES; securities come from /api/search with a market/kind chip and a readable one-liner from the
// worker's searchdesc.py) and "Perguntar ao ASK" (Enter opens ASK with the text). In the modern themes (modern,
// modern-light) the functions section reads FERRAMENTAS and the rows carry badges instead of chips: ATIVO + market
// (B3, US, CRIPTO…) + kind (AÇÃO PN…) on securities, FERRAMENTA on functions; the other themes keep the chips. Owns every input/keydown handler
// of #cmd: arrows move, Enter runs, Tab completes (the last word is completed, earlier words kept), Esc clears and
// closes, Ctrl+←/→ switch tabs. The dropdown lives in <body> with fixed position, so it works both inside the Tauri
// title bar and in the plain-browser top row.
import "./search.css";
import { api } from "../api";
import { looksLikeTicker, lookup, parse, registry } from "../command";
import { t } from "../format";
import { history, settings } from "../state";
import { el } from "../ui";
import { isInternal } from "./gallery";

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

interface SecHit { ticker: string; name?: string | null; market?: string; kind?: string; kind_en?: string; desc?: string; desc_en?: string; fixture?: boolean }
type Section = "cmd" | "sec" | "fn" | "recent";
interface Row {
  section: Section;
  /** Text the input takes when the row is accepted. */
  value: string;
  key: string;           // left column, bold (ticker, mnemonic, ↵ / ↺)
  under?: string;        // left column, small (market)
  main: string;          // description line
  sub?: string;          // muted second line
  chips?: string[];
  /** Modern themes: badges in place of the chips (`tone` picks the style: type / market / kind). */
  badges?: Badge[];
}
interface Badge { text: string; tone: "type" | "mkt" | "kind" }

const SECTION_LABEL: Record<Section, [string, string]> = {
  cmd: ["Comando", "Command"], sec: ["Ativos", "Securities"], fn: ["Funções", "Functions"], recent: ["Recentes", "Recent"],
};
/** Modern themes: ATIVOS / FERRAMENTAS (functions are presented as tools there). */
const SECTION_LABEL_MODERN: Record<Section, [string, string]> = {
  cmd: ["Comando", "Command"], sec: ["Ativos", "Assets"], fn: ["Ferramentas", "Tools"], recent: ["Recentes", "Recent"],
};
/** The market chip from searchdesc.py is Portuguese; the English badge for the ones that differ. */
const MARKET_EN: Record<string, string> = { "Cripto": "Crypto", "Índice": "Index", "Moeda": "FX" };
/** modern / modern-light: read on every paint, so a theme switch reaches an open dropdown on its next paint. */
const isModern = () => (document.documentElement.dataset.theme ?? "").startsWith("modern");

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
  const cache = new Map<string, SecHit[]>(); // last terms typed (backspace is instant)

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
  const drop = el("div", { class: "sx", hidden: true }, tabs, list, foot);
  document.body.append(drop);
  input.setAttribute("autocomplete", "off");
  input.setAttribute("spellcheck", "false");
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-controls", "sx-list");
  input.setAttribute("aria-expanded", "false");

  const isOpen = () => !drop.hidden;

  function place() {
    const r = box.getBoundingClientRect();
    const w = Math.min(Math.max(r.width, 560), innerWidth - 16);
    drop.style.width = `${w}px`;
    drop.style.left = `${Math.max(8, Math.min(r.left, innerWidth - w - 8))}px`;
    drop.style.top = `${r.bottom + 4}px`;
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
  function rowEl(r: Row, i: number) {
    const left = el("div", { class: "sx-k" }, el("b", {}, r.key), r.under ? el("small", {}, r.under) : null);
    const mid = el("div", { class: "sx-m" }, el("div", { class: "sx-main" }, r.main), r.sub ? el("div", { class: "sx-sub" }, r.sub) : null);
    const chips = isModern()
      ? (r.badges?.length ? el("div", { class: "sx-badges" }, ...r.badges.map((b) => el("span", { class: `sx-badge sx-b-${b.tone}` }, b.text))) : null)
      : r.chips?.length ? el("div", { class: "sx-chips" }, ...r.chips.map((c) => el("span", { class: "sx-chip" }, c))) : null;
    return el("div", { class: `sx-row sx-${r.section}`, role: "option", id: `sx-o${i}`, "aria-selected": i === sel ? "true" : "false",
                       onmousedown: (e: Event) => { e.preventDefault(); accept(i, true); },
                       onmousemove: () => { if (sel !== i) { sel = i; mark(); } } }, left, mid, chips);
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
    if (tab === "ask") return paintAsk();
    const nodes: HTMLElement[] = [];
    const sections = isModern() ? SECTION_LABEL_MODERN : SECTION_LABEL;
    let last: Section | null = null;
    rows.forEach((r, i) => {
      if (r.section !== last) nodes.push(el("div", { class: "sx-h" }, t(...sections[r.section])));
      last = r.section;
      nodes.push(rowEl(r, i));
    });
    if (!nodes.length) {
      nodes.push(el("div", { class: "sx-empty" }, input.value.trim()
        ? t("Nada encontrado. Enter executa o texto como comando; Ctrl+→ pergunta ao ASK.", "Nothing found. Enter runs the text as a command; Ctrl+→ asks ASK.")
        : t("Digite um ticker (PETR4), uma função (CHART) ou um comando (PETR4 CHART).", "Type a ticker (PETR4), a function (CHART) or a command (PETR4 CHART).")));
    }
    list.replaceChildren(...nodes);
    mark();
    open();
  }

  function paintAsk() {
    const q = input.value.trim();
    rows = [];
    list.replaceChildren(
      el("div", { class: "sx-h" }, "ASK"),
      q ? el("div", { class: "sx-row sx-ask", role: "option", "aria-selected": "true",
                      onmousedown: (e: Event) => { e.preventDefault(); askNow(); } },
            el("div", { class: "sx-k" }, SVG(ICON.ask, 16)),
            el("div", { class: "sx-m" }, el("div", { class: "sx-main" }, `“${q}”`),
              el("div", { class: "sx-sub" }, t("Enter abre o ASK com esta pergunta", "Enter opens ASK with this question"))),
            isModern() ? el("div", { class: "sx-badges" }, el("span", { class: "sx-badge sx-b-type" }, "Enter"))
              : el("div", { class: "sx-chips" }, el("span", { class: "sx-chip" }, "Enter")))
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
    return { section: "sec", value, key: s.ticker, under: s.market || undefined, main: desc,
             sub: [value !== s.ticker ? `→ ${value}` : "", s.name && !desc.includes(s.name) ? s.name : "", s.fixture ? t("demonstração", "demo") : ""]
               .filter(Boolean).join(" · ") || undefined,
             chips: [kind, s.market].filter((c): c is string => !!c),
             // Kind first: ATIVO and the market then line up at the right edge, row after row (kinds vary in width).
             badges: [showKind ? { text: kind!, tone: "kind" } : null, { text: t("Ativo", "Asset"), tone: "type" },
                      mkt ? { text: mkt, tone: "mkt" } : null]
               .filter((b): b is Badge => !!b) };
  }

  /** "PETR4 CHART", "CHART PETR4", ":theme modern", "LAYOUT 2X2" — the text as a whole is a command. */
  function commandRow(raw: string): Row | null {
    const q = raw.toUpperCase();
    const p = parse(raw);
    const tokens = q.split(/\s+/);
    // Settings keep their case (":theme modern"); everything else is upper-cased by the parser anyway.
    if (p.kind === "setting") return p.key ? { section: "cmd", value: raw, key: "↵", main: t(`Executar ${raw}`, `Run ${raw}`), sub: t("ajuste", "setting") } : null;
    if (p.kind === "shell") return { section: "cmd", value: q, key: "↵", main: t(`Executar ${q}`, `Run ${q}`), sub: t("comando da área de trabalho", "workspace command") };
    if (p.kind !== "fn") return null;
    // A question for SEAR keeps the words as typed (the parser keeps them; the row's value must too).
    if (p.ctx.fn === "SEAR" && p.ctx.tails[0]) {
      const q = p.ctx.tails[0];
      return { section: "cmd", value: raw, key: "↵", main: t(`Pesquisar: ${q}`, `Search: ${q}`), sub: t("Pesquisa com IA (SEAR)", "AI search (SEAR)") };
    }
    // A lone or partial security ("PET") parses as "PET DESC": only show complete forms.
    if (!lookup(tokens[0]) && (tokens.length < 2 || !looksLikeTicker(tokens[0]))) return null;
    const def = registry.get(p.ctx.fn);
    return { section: "cmd", value: q, key: "↵", main: t(`Executar ${q}`, `Run ${q}`), sub: def ? t(...def.title) : undefined,
             chips: p.ctx.security ? [p.ctx.security] : undefined,
             badges: p.ctx.security ? [{ text: p.ctx.security, tone: "mkt" }] : undefined };
  }

  function localRows(raw: string, q: string): { head: Row[]; fns: Row[]; recent: Row[]; last: string; join: (v: string) => string; partialSec: boolean } {
    const words = q.split(/\s+/);
    const last = words[words.length - 1];
    const prefix = words.slice(0, -1).join(" ");
    const join = (v: string) => (prefix ? `${prefix} ${v}` : v);
    const cmdRow = commandRow(raw);
    const fnRow = (d: { name: string; title: [string, string]; help: [string, string] }): Row =>
      ({ section: "fn", value: join(d.name), key: d.name, main: t(...d.title), sub: firstSentence(t(...d.help)),
         badges: [{ text: t("Ferramenta", "Tool"), tone: "type" }] });
    const fns: Row[] = [];
    const seen = new Set<string>();
    for (const d of registry.values()) {
      if (d.name.startsWith(last) && !isInternal(d)) { fns.push(fnRow(d)); seen.add(d.name); }
    }
    // Title words too ("GRAFICO" finds CHART), after the mnemonic matches.
    if (last.length >= 3 && !last.startsWith(":")) {
      const nl = norm(last);
      for (const d of registry.values()) {
        if (!seen.has(d.name) && !isInternal(d) && (norm(d.title[0]).includes(nl) || norm(d.title[1]).includes(nl))) fns.push(fnRow(d));
      }
    }
    const recent = history.filter((h) => h.startsWith(q) && h !== q).slice(0, 5)
      .map((h): Row => ({ section: "recent", value: h, key: "↺", main: h }));
    // "CHART PET": function first, the security possibly still being typed. The command row is then preselected only
    // when a result is exactly the typed ticker (see pickSel in update()).
    const partialSec = !!cmdRow && words.length === 2 && !!lookup(words[0]) && looksLikeTicker(last);
    return { head: cmdRow ? [cmdRow] : [], fns: fns.slice(0, 8), recent, last, join, partialSec };
  }

  function update() {
    const mine = ++seq;
    stopBusy();
    if (tab === "ask") return paint();
    const raw = input.value.trim().replace(/\s+/g, " ");
    const q = raw.toUpperCase();
    if (!q) {
      rows = history.slice(0, 8).map((h): Row => ({ section: "recent", value: h, key: "↺", main: h }));
      sel = -1;
      return paint();
    }
    const { head, fns, recent, last, join, partialSec } = localRows(raw, q);
    const compose = (secs: SecHit[]) => [...head, ...secs.slice(0, 8).map((s) => secRow(s, join)), ...fns, ...recent];
    // Preselection: the command row; for a function-first command whose security may be partial ("CHART PET") the
    // first security row instead (Tab/Enter complete to CHART PETR4), unless a result is exactly the typed ticker.
    const pickSel = (secs: SecHit[] | undefined) => {
      if (!rows.length || !head.length) return -1;
      if (!partialSec || secs?.some((s) => s.ticker.toUpperCase() === last)) return 0;
      return rows.findIndex((r) => r.section === "sec");
    };
    const wantsSecs = last.length >= 2 && !last.startsWith(":") && !/^\d+$/.test(last); // digits = CVM-code lookup
    const hit = wantsSecs ? cache.get(last) : undefined;
    rows = compose(hit ?? []);
    sel = pickSel(hit);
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
        if (mine !== seq || tab !== "search") return;
        const keep = sel >= 0 ? rows[sel]?.value : undefined;
        rows = compose(res.items ?? []);
        // Selection untouched since the preselection (none yet, or still the command row): pick again with the results.
        sel = partialSec && (!keep || keep === head[0]?.value) ? pickSel(res.items)
          : keep ? rows.findIndex((r) => r.value === keep) : -1;
        paint();
      } catch {
        /* worker offline or request replaced: functions/history only */
      } finally {
        if (busy === ctl) stopBusy();
      }
    }, 90);
  }

  // ---- actions
  function accept(i: number, execute = false) {
    const r = rows[i];
    if (!r) return;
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
