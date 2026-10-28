// Launchpad-style components: W (monitor/worksheet), GD (graphic dashboard),
// CN (security news) and NEWS (market-wide filings feed with alert rows).
import { api, post, qs } from "../api";
import { register, withMarket } from "../command";
import { big, curSym, date, num, pct, sectorName, signClass, t } from "../format";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sparkline, table, tableExport, toast, type Col } from "../ui";
import { newsBrief } from "./ai";
import { canView, openDoc } from "./docview";

const DEFAULT_WATCH = ["PETR4", "VALE3", "ITUB4", "MGLU3", "DEMO3"];

/** "AAPL US BTC CRYPTO PETR4" -> ["AAPL.US", "BTC-USD.CRYPTO", "PETR4"] (market tokens fold into the id). */
function parseTickers(tokens: string[]): string[] {
  const out: string[] = [];
  for (let i = 0; i < tokens.length; i++) {
    const [id, used] = withMarket(tokens[i].toUpperCase(), tokens[i + 1]?.toUpperCase());
    out.push(id);
    i += used;
  }
  return out;
}

// ------------------------------------------------------------------ W (monitor)
// Named lists: the main list keeps its original key (pbb.watch, also read by CORR); the others live in pbb.lists.
const MAIN = "PRINCIPAL";
const EVERY = [5, 15, 30, 60];
// Custom columns (W): chosen per list from /api/monitor/fields (price columns + fundamentals/consensus from COMP).
const DEFAULT_COLS = ["spark", "last", "chg", "r1d", "r1m", "rytd", "volume", "date", "name"];
const MAX_COLS = 14;
interface FieldDef { key: string; name: string; name_en: string; kind: string; group: string }
let fieldCatalogue: Promise<FieldDef[]> | null = null;
const fieldsList = () => (fieldCatalogue ??= api("/api/monitor/fields").then((d: any) => d.fields as FieldDef[]).catch(() => { fieldCatalogue = null; return []; }));
const colsFor = (list: string): string[] => load<Record<string, string[]>>("pbb.watch.cols", {})[list] ?? DEFAULT_COLS;
const saveCols = (list: string, keys: string[] | null) => {
  const all = load<Record<string, string[]>>("pbb.watch.cols", {});
  if (keys) all[list] = keys;
  else delete all[list];
  save("pbb.watch.cols", all);
};

/** Checkbox popover to choose a list's columns (up to MAX_COLS, in the order ticked). */
async function pickColumns(anchor: HTMLElement, list: string, onDone: () => void) {
  document.querySelector(".colpick")?.remove();
  const defs = await fieldsList();
  let chosen = [...colsFor(list)];
  const count = el("span", { class: "muted" });
  const body = el("div", { class: "colpick-body" });
  const paint = () => {
    count.textContent = `${chosen.length}/${MAX_COLS}`;
    const groups = [...new Set(defs.map((d) => d.group))];
    body.replaceChildren(...groups.map((g) => el("fieldset", {}, el("legend", {}, g),
      ...defs.filter((d) => d.group === g).map((d) => {
        const box = el("input", { type: "checkbox" }) as HTMLInputElement;
        box.checked = chosen.includes(d.key);
        box.disabled = !box.checked && chosen.length >= MAX_COLS;
        box.addEventListener("change", () => {
          chosen = box.checked ? [...chosen, d.key] : chosen.filter((k) => k !== d.key);
          paint();
        });
        return el("label", {}, box, ` ${t(d.name, d.name_en)}`);
      }))));
  };
  const root = el("div", { class: "colpick" },
    el("div", { class: "colpick-head" }, el("b", {}, t(`Colunas — lista ${list}`, `Columns — list ${list}`)), count),
    body,
    el("div", { class: "colpick-foot" },
      el("button", { class: "chip", onclick: () => { saveCols(list, null); root.remove(); onDone(); } }, t("Padrão", "Default")),
      el("button", { class: "chip on", onclick: () => { saveCols(list, chosen); root.remove(); onDone(); } }, t("Aplicar", "Apply"))));
  const r = anchor.getBoundingClientRect();
  Object.assign(root.style, { left: `${Math.min(r.left, innerWidth - 560)}px`, top: `${r.bottom + 2}px` });
  document.body.append(root);
  const outside = (e: MouseEvent) => { if (!root.contains(e.target as Node) && e.target !== anchor) { root.remove(); document.removeEventListener("mousedown", outside); } };
  setTimeout(() => document.addEventListener("mousedown", outside));
  paint();
}

/** Formatting for a custom (non-price) column by its kind. */
function extraCol(d: FieldDef): Col<any> {
  const f = (x: any) => {
    if (x == null) return "—";
    switch (d.kind) {
      case "pct": return pct(x, 1);
      case "multiple": return `${num(x, 2)}x`;
      case "money": return big(x);
      case "price": return num(x);
      case "count": return num(x, 0);
      default: return String(x);
    }
  };
  return { key: d.key, label: t(d.name, d.name_en), num: !["text"].includes(d.kind), fmt: d.key === "sector" ? (x) => sectorName(x) : f, headTitle: t(d.name, d.name_en) };
}
function watchLists(): Record<string, string[]> {
  return { [MAIN]: load<string[]>("pbb.watch", DEFAULT_WATCH), ...load<Record<string, string[]>>("pbb.lists", {}) };
}
function saveWatchList(name: string, items: string[] | null) {
  if (name === MAIN) return save("pbb.watch", items ?? []);
  const o = load<Record<string, string[]>>("pbb.lists", {});
  if (items) o[name] = items;
  else delete o[name];
  save("pbb.lists", o);
}

register({
  name: "W",
  title: ["Monitor", "Monitor"],
  aliases: ["MON", "WATCH"],
  usage: "W [@LISTA] [TICKER …]   ·   W + PETR4   ·   W - PETR4",
  help: [
    "Monitor de ativos em listas nomeadas: último preço, variação, %1D/%1M/%YTD em células coloridas, volume e minigráfico de 60 pregões. O preço pisca verde/vermelho quando muda entre atualizações (a cada 5, 15, 30 ou 60 s). Escolha a lista no seletor, crie (Nova), renomeie ou exclua; cada painel pode mostrar uma lista diferente ('W @DIVIDENDOS'). Clique (ou número da linha + Enter) para carregar o ativo no grupo. Para remover: × na linha, Delete na linha selecionada ou 'W - TICKER'. 'W + TICKER' adiciona (aceita 'AAPL US', 'BTC CRYPTO'). Sem token brapi o histórico gratuito é de ~3 meses, então %YTD pode ficar vazio.",
    "Security monitor with named lists: last price, change, %1D/%1M/%YTD as heat cells, volume and a 60-session sparkline. The price flashes green/red when it changes between refreshes (every 5, 15, 30 or 60 s). Pick the list in the selector, create (New), rename or delete; each panel can show a different list ('W @DIVIDENDS'). Click (or row number + Enter) to load the security into the group. To remove: the × on the row, Delete on the selected row, or 'W - TICKER'. 'W + TICKER' adds (accepts 'AAPL US', 'BTC CRYPTO'). Without a brapi token free history is ~3 months, so %YTD can be blank.",
  ],
  async render(v) {
    let tails = v.ctx.tails;
    let name = MAIN;
    if (tails[0]?.startsWith("@")) {
      name = tails[0].slice(1).toUpperCase() || MAIN;
      tails = tails.slice(1);
    }
    const all = watchLists();
    let list: string[] = all[name] ?? [];
    const [op, ...rest] = tails;
    if (op === "+" && rest.length) list = [...new Set([...list, ...parseTickers(rest)])];
    else if (op === "-" && rest.length) {
      const drop = new Set(parseTickers(rest));
      list = list.filter((x) => !drop.has(x.toUpperCase()));
    } else if (tails.length && op !== "+" && op !== "-") list = parseTickers(tails);
    saveWatchList(name, list);
    all[name] = list;
    const go = (n: string, more: string[] = []) => v.retail(n === MAIN ? more : [`@${n}`, ...more]);

    const add = el("input", { placeholder: t("<adicionar ticker>", "<add ticker>"), style: { width: "120px", textTransform: "uppercase" } }) as HTMLInputElement;
    add.addEventListener("keydown", (e) => { if (e.key === "Enter" && add.value.trim()) go(name, ["+", ...add.value.trim().toUpperCase().split(/[\s,]+/)]); });
    const remove = (ticker: string) => go(name, ["-", ticker]);
    let selected: string | null = null;
    // Delete / Backspace on the selected row removes it from the list.
    v.body.addEventListener("keydown", (e) => {
      if ((e.key === "Delete" || e.key === "Backspace") && selected) {
        e.preventDefault();
        remove(selected);
      }
    });
    const ask = (msg: string, def = "") => (prompt(msg, def) ?? "").trim().toUpperCase().replace(/[^A-Z0-9_-]/g, "").slice(0, 20);
    const picker = el("select", { class: "dark-select", title: t("Lista exibida neste painel", "List shown in this panel"),
                                  onchange: (e: Event) => go((e.target as HTMLSelectElement).value) },
      Object.keys(all).map((n) => el("option", { value: n }, `${n} (${all[n].length})`))) as HTMLSelectElement;
    picker.value = name;
    const every = load<number>("pbb.watch.every", 60);
    const keys = colsFor(name);
    const colsBtn = el("button", { class: "chip", title: t("Escolher as colunas desta lista (até 14)", "Choose this list's columns (up to 14)"),
                                   onclick: (e: Event) => pickColumns(e.currentTarget as HTMLElement, name, () => go(name)) }, t("Colunas", "Columns"));
    v.tool.replaceChildren(...[picker, colsBtn,
      el("button", { class: "chip", onclick: () => { const n = ask(t("Nome da nova lista:", "New list name:")); if (n && !all[n]) { saveWatchList(n, []); go(n); } } },
        t("Nova", "New")),
      name !== MAIN ? el("button", { class: "chip", onclick: () => {
        const n = ask(t("Novo nome da lista:", "New list name:"), name);
        if (n && n !== name && !all[n]) { saveWatchList(n, list); saveWatchList(name, null); go(n); }
      } }, t("Renomear", "Rename")) : null,
      name !== MAIN ? el("button", { class: "chip", onclick: () => {
        if (confirm(t(`Excluir a lista ${name}?`, `Delete list ${name}?`))) { saveWatchList(name, null); go(MAIN); }
      } }, t("Excluir", "Delete")) : null,
      el("span", { style: { width: "6px" } }), add,
      ...EVERY.map((s) => el("button", { class: `chip ${s === every ? "on" : ""}`, title: t("Intervalo de atualização", "Refresh interval"),
                                         onclick: () => { save("pbb.watch.every", s); go(name); } }, `${s}s`)),
      name === MAIN ? el("button", { class: "chip", title: t("Voltar à lista padrão", "Back to the default list"),
                     onclick: () => { if (confirm(t("Restaurar a lista padrão do monitor?", "Reset the monitor to the default list?"))) go(MAIN, DEFAULT_WATCH); } },
        t("Padrão", "Default")) : null].filter((x): x is HTMLElement => x !== null));
    v.subtitle(name === MAIN ? t("Monitor de ações", "Equity monitor") : `${t("Lista", "List")} ${name}`);

    // Flash-on-update: each price is compared with the previous refresh.
    const prev = new Map<string, number>();
    const flash = (_: unknown, r: any) => {
      const p = prev.get(r.ticker);
      return p == null || r.last == null || p === r.last ? "" : r.last > p ? "flash-up" : "flash-down";
    };
    const paint = async (first: boolean) => {
      // Don't swap the table out from under a column being dragged or resized; the next tick catches up.
      if (!first && (document.body.classList.contains("moving-col") || document.body.classList.contains("resizing-col"))) return;
      if (!list.length) {
        if (first) emptyState(v, `Lista ${name} vazia — adicione tickers no campo acima`, `List ${name} is empty — add tickers in the box above`);
        return;
      }
      if (first) loading(v, "brapi / COTAHIST");
      try {
        const defs = await fieldsList();
        const base = new Set(DEFAULT_COLS);
        const extra = keys.filter((k) => !base.has(k));
        const d = await api(`/api/monitor?${qs({ tickers: list.join(","), fields: extra.join(",") || undefined })}`, { signal: v.signal });
        const builtin: Record<string, Col<any>> = {};
        for (const c of [
          { key: "spark", label: "", fmt: (s) => (s?.length ? sparkline(s, 64, 14, "var(--chart-line)") : null), raw: () => null },
          { key: "last", label: t("Último", "Last Price"), num: true, fmt: (x) => num(x), cls: flash },
          { key: "chg", label: "Chg", num: true, fmt: (x) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x)}`), cls: (x, r) => `${signClass(x)} ${flash(x, r)}` },
          { key: "r1d", label: "%1D", num: true, fmt: (x) => pctSigned(x), heat: true },
          { key: "r1m", label: "%1M", num: true, fmt: (x) => pctSigned(x), heat: true },
          { key: "rytd", label: "%YTD", num: true, fmt: (x) => pctSigned(x), heat: true },
          { key: "volume", label: "Volume", num: true, fmt: (x) => (x == null ? "—" : num(x, 0)) },
          { key: "date", label: t("Data", "Date"), fmt: date },
          { key: "name", label: t("Nome", "Name"), fmt: (x, r) => x ?? r.error ?? "", cls: (_, r) => (r.error ? "muted" : "") },
        ] as Col<any>[]) builtin[c.key] = c;
        const cols: Col<any>[] = [
          { key: "ticker", label: "Ticker", fmt: (x) => el("span", {}, x, el("span", { class: "muted" }, " d")) },
          ...keys.map((k) => builtin[k] ?? (defs.find((x) => x.key === k) ? extraCol(defs.find((x) => x.key === k)!) : null)).filter((c): c is Col<any> => !!c),
          { key: "del", label: "", raw: () => null, fmt: (_, r) => el("button", {
              class: "rowdel", title: t(`Remover ${r.ticker} da lista (Delete)`, `Remove ${r.ticker} from the list (Delete)`),
              onclick: (e: Event) => { e.stopPropagation(); remove(r.ticker); } }, "×") },
        ];
        fill(v.body, table(d.rows, cols, { sortable: true, numbered: true, onRow: (r) => { selected = r.ticker; v.link(r.ticker); } }));
        for (const r of d.rows) if (r.last != null) prev.set(r.ticker, r.last);
        v.setExport(() => tableExport(`monitor_${name}`, d.rows, cols.filter((c) => c.key !== "spark")));
        const srcs = [...new Set(d.rows.map((r: any) => r.source).filter(Boolean))].join(" · ");
        v.status({ source: srcs || "—", ingested: d.time, base: t("clique = carregar no grupo", "click = load into group"), badge: "fresh", badgeText: `${every} s` });
      } catch (e) {
        if (first) showError(v, e);
      }
    };
    await paint(true);
    const timer = setInterval(() => paint(false), every * 1000);
    v.onDispose(() => clearInterval(timer));
  },
});

const pctSigned = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, 2)}`);

// ------------------------------------------------------------------ GD (graphic dashboard)
function bars(values: number[], w = 120, h = 34, color = "var(--chart-volume)"): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("width", String(w));
  svg.setAttribute("height", String(h));
  const max = Math.max(...values, 1);
  const bw = w / Math.max(values.length, 1);
  values.forEach((v, i) => {
    const r = document.createElementNS(ns, "rect");
    const bh = (v / max) * (h - 2);
    r.setAttribute("x", (i * bw).toFixed(1));
    r.setAttribute("y", (h - bh).toFixed(1));
    r.setAttribute("width", Math.max(1, bw - 1).toFixed(1));
    r.setAttribute("height", bh.toFixed(1));
    r.setAttribute("fill", color);
    svg.append(r);
  });
  return svg;
}

function rangeBar(lo: number, hi: number, cur: number): HTMLElement {
  const p = hi > lo ? Math.min(1, Math.max(0, (cur - lo) / (hi - lo))) : 0.5;
  return el("div", { style: { position: "relative", height: "10px", margin: "8px 2px 2px", background: "#333" } },
    el("div", { style: { position: "absolute", left: `calc(${(p * 100).toFixed(1)}% - 4px)`, top: "-3px", width: "8px", height: "16px", background: "var(--label)" } }));
}

function tile(title: string, period: string, value: Node | string, cls = "", chart?: Node | null, sub?: string, onclick?: () => void) {
  return el("div", { class: "tile", onclick },
    el("div", { class: "t" }, el("span", {}, title), el("span", { class: "u" }, period)),
    el("div", { class: `v ${cls}` }, value),
    sub ? el("div", { class: "m" }, sub) : null,
    chart ?? null);
}

register({
  name: "GD",
  title: ["Painel gráfico", "Graphic dashboard"],
  needsSecurity: true,
  usage: "<TICKER> GD",
  help: [
    "Painel com blocos: preço, variação do dia, volume médio de 20 pregões, volatilidade de 30 dias anualizada, faixa de 52 semanas, proventos 12m e dividend yield, valor de mercado, último documento CVM. Clique num bloco para abrir a função correspondente.",
    "Tile dashboard: price, 1-day change, 20-session average volume, 30-day annualised volatility, 52-week range, trailing dividends and yield, market cap, latest CVM filing. Click a tile to open the related function.",
  ],
  async render(v) {
    const s = v.ctx.security!;
    loading(v, "brapi / CVM");
    try {
      const [p, sec, docs] = await Promise.all([
        api(`/api/prices/${s}`, { signal: v.signal }),
        api(`/api/security/${s}`, { signal: v.signal }).catch(() => null),
        api(`/api/docs/${s}`, { signal: v.signal }).catch(() => null),
      ]);
      const b = p.bars.filter((x: any) => x.close != null);
      if (b.length < 2) return emptyState(v, `Sem preços para ${s}`, `No prices for ${s}`, ["IMPORT"]);
      const last = b[b.length - 1], prev = b[b.length - 2];
      const chg = last.close / prev.close - 1;
      const vols = b.slice(-20).map((x: any) => x.volume ?? 0);
      const avat = vols.reduce((a: number, x: number) => a + x, 0) / vols.length;
      const rets = b.slice(-31).map((x: any, i: number, a: any[]) => (i ? Math.log(x.close / a[i - 1].close) : 0)).slice(1);
      const mean = rets.reduce((a: number, x: number) => a + x, 0) / rets.length;
      const vol30 = Math.sqrt(rets.reduce((a: number, x: number) => a + (x - mean) ** 2, 0) / (rets.length - 1)) * Math.sqrt(sec?.security?.days_per_year ?? 252);
      const q = sec?.quote ?? {};
      const hi52 = q.high52 ?? Math.max(...b.map((x: any) => x.high ?? x.close));
      const lo52 = q.low52 ?? Math.min(...b.map((x: any) => x.low ?? x.close));
      const yearAgo = new Date(Date.now() - 365 * 864e5).toISOString().slice(0, 10);
      const divs = (p.dividends ?? []).filter((d: any) => d.ex_date >= yearAgo);
      const dps = divs.reduce((a: number, d: any) => a + (d.rate ?? 0), 0);
      const lastDoc = docs?.items?.[0];
      const closes = b.slice(-60).map((x: any) => x.close);
      const dayRets = b.slice(-30).map((x: any, i: number, a: any[]) => (i ? x.close / a[i - 1].close - 1 : 0)).slice(1);
      const retBars = el("div", { style: { display: "flex", alignItems: "flex-end", height: "34px", gap: "1px" } },
        dayRets.map((r: number) => el("span", { style: { flex: "1", height: `${Math.min(100, Math.abs(r) * 1500)}%`, background: r >= 0 ? "var(--up)" : "var(--down)" } })));
      v.subtitle(sec?.security?.name ?? "");
      const cur = curSym(sec?.security?.currency);
      fill(v.body,
        el("div", { class: "sect", style: { color: "var(--accent)", background: "transparent" } },
          `${sec?.security?.name ?? s} (${sec?.security?.market === "US" ? "US" : sec?.security?.market === "CRYPTO" ? t("Cripto", "Crypto") : "B3"})`),
        el("div", { class: "tiles", style: { gridTemplateColumns: "repeat(auto-fill, minmax(128px, 1fr))" } },
          tile(t("Preço", "Price"), "60D", num(last.close), "", sparkline(closes, 120, 34, "var(--chart-line)"), undefined, () => v.run(`${s} CHART`)),
          tile("1D %Chg", "30D", `${chg > 0 ? "+" : ""}${pct(chg, 2)}`, signClass(chg), retBars),
          tile("20D AVAT", "20D", big(avat), "", bars(vols)),
          tile(t("Volat. 30D", "30D Vol"), t("anual.", "ann."), pct(vol30, 1), "", sparkline(rets, 120, 34, "var(--label)")),
          tile(t("52s Máx/Mín", "52wk High/Low"), "52W", el("span", {}, el("span", { class: "up" }, num(hi52)), " / ", el("span", { class: "down" }, num(lo52))), "", rangeBar(lo52, hi52, last.close)),
          tile(t("Proventos 12m", "Dividends 12M"), "12M", `${cur} ${num(dps, 2)}`, "", null, `DY ${pct(dps / last.close, 2)} · ${divs.length} ${t("eventos", "events")}`, () => v.run(`${s} DIV`)),
          tile(t("Valor de mercado", "Market cap"), "", q.market_cap ? `${cur} ${big(q.market_cap)}` : "—", "", null, q.volume ? `Vol ${big(q.volume)}` : undefined, () => v.run(`${s} DESC`)),
          tile(t("Último documento", "Latest filing"), sec?.security?.market === "US" ? "SEC" : "CVM", lastDoc ? date(lastDoc.delivered) : "—", "", null, lastDoc ? `${lastDoc.category}: ${lastDoc.subject}`.slice(0, 70) : undefined, () => v.run(`${s} CN`)),
          tile(t("Demonstrações", "Financials"), "DFP", el("span", { class: "lbl" }, "FIN »"), "", null, t("DRE · Balanço · DFC", "IS · BS · CF"), () => v.run(`${s} FIN`)),
          sec?.consensus ? (() => {
            const c = sec.consensus;
            const n = c.strongBuy + c.buy + c.hold + c.sell + c.strongSell;
            const score = n ? (c.strongBuy * 5 + c.buy * 4 + c.hold * 3 + c.sell * 2 + c.strongSell) / n : null;
            return tile(t("Consenso", "Consensus"), c.period?.slice(0, 7) ?? "", score ? num(score, 2) : "—", score && score >= 3.5 ? "up" : score && score < 2.5 ? "down" : "",
              null, `${c.strongBuy + c.buy} ${t("compra", "buy")} · ${c.hold} ${t("neutro", "hold")} · ${c.sell + c.strongSell} ${t("venda", "sell")}`, () => v.run(`${s} DESC`));
          })() : null,
          sec?.metrics?.pe != null ? tile("P/E", "TTM", num(sec.metrics.pe, 1), "", null, `EV/EBITDA ${sec.metrics.ev_ebitda != null ? num(sec.metrics.ev_ebitda, 1) : "—"} · Beta ${sec.metrics.beta != null ? num(sec.metrics.beta, 2) : "—"}`) : null,
          sec?.coin ? tile("Rank", "CoinGecko", `#${sec.coin.rank ?? "—"}`, "", null, `${t("cap.", "mcap")} ${big(sec.coin.mcap)} · ATH ${num(sec.coin.ath)}`) : null,
        ));
      v.status({ source: p.sources.join(" + ") + " · CVM", event: last.date, ingested: p.ingested_at, badge: "fresh", badgeText: t("calculado", "computed") });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ CN / NEWS
/** "16:05" for today, "27/10" otherwise (display time zone). */
function newsTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  const day = (x: Date) => new Intl.DateTimeFormat("en-CA", { timeZone: settings.tz }).format(x);
  const fmt = day(d) === day(new Date()) ? { hour: "2-digit", minute: "2-digit" } as const : { day: "2-digit", month: "2-digit" } as const;
  return new Intl.DateTimeFormat("pt-BR", { timeZone: settings.tz, ...fmt }).format(d);
}

const tickerChips = (v: View, tickers: string[]) =>
  tickers.length ? el("span", {}, ...tickers.slice(0, 3).map((tk) => el("a", { href: "#", class: "tkchip", title: t(`Carregar ${tk} no grupo`, `Load ${tk} into the group`),
    onclick: (e: Event) => { e.preventDefault(); e.stopPropagation(); v.link(tk); } }, tk)), tickers.length > 3 ? el("span", { class: "muted" }, ` +${tickers.length - 3}`) : null) : null;

/** Legacy flat list (CVM IPE filings, Finnhub US/crypto). */
function newsTable(items: any[], withCompany: boolean, v?: View) {
  const cols: Col<any>[] = [
    { key: "subject", label: t("Manchete", "Headline"), fmt: (x, r) => `${r.alert ? "*" : ""}${r.category}: ${x || ""}`,
      title: (r) => `${r.category}: ${r.subject || ""}` },
    ...(withCompany ? [{ key: "ticker", label: "Ticker", width: "110px", fmt: (x: string, r: any) => x ?? (r.company ?? "").slice(0, 14) } as Col<any>] : []),
    { key: "src", label: t("Fonte", "Src"), width: "90px", raw: (r) => r.src ?? "CVM", fmt: (x) => x ?? "CVM" },
    { key: "delivered", label: t("Data", "Date"), width: "92px", num: true, fmt: date },
  ];
  return table(items, cols, {
    numbered: true,
    fit: true,
    rowClass: (r) => (r.alert ? "alert" : ""),
    // Regulator filings open in the in-terminal viewer; anything else in the browser.
    onRow: (r) => (v && canView(r.link) ? openDoc(v, r, () => v.retail(v.ctx.tails)) : r.link && window.open(r.link, "_blank", "noopener")),
  });
}

/** Grouped Brazilian feed: one row per story (first publication), other outlets as "+N". */
function storyTable(v: View, groups: any[]) {
  const cols: Col<any>[] = [
    { key: "title", label: t("Manchete", "Headline"),
      fmt: (x, g) => el("span", {}, g.kind === "oficial" && g.category ? el("span", { class: "muted" }, `${g.category}: `) : null, x,
        g.others.length ? el("span", { class: "also", title: g.others.map((o: any) => `${o.publisher}: ${o.title}`).join("\n") }, `  +${g.others.length}`) : null),
      title: (g) => [g.title, g.summary, g.others.length ? `${t("Também em", "Also in")}: ${g.others.map((o: any) => o.publisher).join(", ")}` : ""].filter(Boolean).join("\n\n") },
    // Tickers wrap onto extra lines rather than being cut: the row grows, the headline keeps its "…".
    { key: "tickers", label: "Ticker", width: "72px", cls: () => "wrap", fmt: (x) => tickerChips(v, x), raw: (g) => g.tickers.join(" ") },
    { key: "topics", label: t("Tema", "Topic"), width: "96px", fmt: (x: string[]) => el("span", { class: "muted" }, x.slice(0, 2).map((k) => TOPICS[k] ?? k).join(", ")), raw: (g) => g.topics.join(" ") },
    { key: "publisher", label: t("Fonte", "Src"), width: "96px", cls: (_, g) => (g.kind === "oficial" ? "oficial" : "") },
    // Stories are ordered by their latest update (a new outlet picking it up bumps it), so show that time.
    { key: "latest", label: t("Hora", "Time"), width: "64px", num: true, fmt: (x) => newsTime(x), raw: (g) => g.latest,
      title: (g) => `${t("primeira publicação", "first published")} ${newsTime(g.published_at ?? g.collected_at)} · ${g.publisher}` },
  ];
  return table(groups, cols, { numbered: true, fit: true, rowClass: (g) => (g.alert ? "alert" : ""), onRow: (g) => window.open(g.url, "_blank", "noopener") });
}

const TOPICS: Record<string, string> = {
  mercados: "Mercados", empresas: "Empresas", inflacao: "Inflação", juros: "Juros", cambio: "Câmbio", pib: "PIB", emprego: "Emprego",
  fiscal: "Fiscal", atividade: "Atividade", credito: "Crédito", regulacao: "Regulação",
};

register({
  name: "CN",
  title: ["Notícias da companhia", "Company news"],
  needsSecurity: true,
  usage: "<TICKER> CN",
  help: [
    "Notícias e documentos da companhia: manchetes da imprensa e dos órgãos oficiais que citam o ticker (feed Brasil, agrupado por fato) junto com os documentos IPE da CVM (fatos relevantes em vermelho). Para EUA: notícias Finnhub + documentos da SEC. Clique ou número + Enter abre a matéria.",
    "Company news and filings: press and official headlines mentioning the ticker (Brazil feed, grouped by story) together with CVM IPE filings (material facts in red). US: Finnhub news + SEC filings. Click or number + Enter opens the story.",
  ],
  async render(v) {
    const s = v.ctx.security!;
    loading(v, "CVM + feed");
    try {
      const br = !s.includes(".");
      const [docs, news] = await Promise.all([
        api(`/api/docs/${s}`, { signal: v.signal }).catch(() => ({ items: [] })),
        br ? api(`/api/news?ticker=${encodeURIComponent(s)}&hours=720`, { signal: v.signal }).catch(() => ({ groups: [] })) : Promise.resolve({ groups: [] }),
      ]);
      const items = [
        ...docs.items.map((x: any) => ({ when: x.time ?? x.delivered, title: x.subject || x.type, src: x.src ?? (br ? "CVM" : "SEC"), category: x.category,
                                         link: x.link, alert: x.alert ?? x.category === "Fato Relevante", delivered: x.delivered, reference: x.reference,
                                         version: x.version, subject: x.subject || x.type })),
        ...news.groups.map((g: any) => ({ when: g.published_at ?? g.collected_at, title: g.title, src: g.publisher, category: null, link: g.url, alert: g.alert,
                                          others: g.others })),
      ].sort((a, b) => String(b.when).localeCompare(String(a.when)));
      if (!items.length) return emptyState(v, "Sem notícias no período", "No news in this period");
      const cols: Col<any>[] = [
        { key: "title", label: t("Manchete", "Headline"), fmt: (x, r) => el("span", {}, r.category ? el("span", { class: "muted" }, `${r.alert ? "*" : ""}${r.category}: `) : null, x,
            r.others?.length ? el("span", { class: "also" }, `  +${r.others.length}`) : null),
          title: (r) => `${r.category ? `${r.category}: ` : ""}${r.title ?? ""}` },
        { key: "src", label: t("Fonte", "Src"), width: "110px" },
        { key: "when", label: t("Data", "Date"), width: "92px", num: true, fmt: (x) => newsTime(x) },
      ];
      fill(v.body, table(items, cols, { numbered: true, fit: true, rowClass: (r) => (r.alert ? "alert" : ""),
        onRow: (r) => (canView(r.link) ? openDoc(v, r, () => v.retail(v.ctx.tails)) : r.link && window.open(r.link, "_blank", "noopener")) }));
      v.setExport(() => tableExport(`${s}_noticias`, items, cols));
      v.status({ source: br ? "CVM IPE + feed Brasil" : "SEC + Finnhub", badge: "fresh", badgeText: `${items.length}` });
    } catch (e) {
      showError(v, e);
    }
  },
});

register({
  name: "NEWS",
  title: ["Notícias do mercado", "Market news"],
  aliases: ["TOP", "N"],
  tails: ["BR", "US", "CRYPTO", "DOCS", "OFICIAL", "IMPRENSA", "FONTES"],
  usage: "NEWS [US|CRYPTO|DOCS|FONTES] [OFICIAL|IMPRENSA]",
  help: [
    "Brasil: releases oficiais (IBGE, BCB — incluindo comunicados e atas do Copom em vermelho —, CVM) e manchetes de 11 veículos por RSS, coletados a cada 5–15 min. Conteúdo patrocinado, esporte, loteria, entretenimento, ciência/saúde, estilo de vida, carreira e variedades ficam fora (filtro de tema do Soar). Matérias sobre o mesmo fato são agrupadas: a primeira publicação aparece e '+N' mostra os outros veículos. Temas e tickers por dicionário; clique no ticker para carregá-lo no grupo. Só título, link e lead — a matéria abre no site do veículo. EUA/Cripto: Finnhub. Docs CVM: documentos IPE. FONTES: liga/desliga veículos.",
    "Brazil: official releases (IBGE, BCB — Copom statements and minutes in red —, CVM) and headlines from 11 outlets via RSS, polled every 5–15 min. Sponsored, sports, lottery, entertainment, science/health, lifestyle, careers and miscellany are filtered out (Soar topic filter). Stories about the same event are grouped: the first publication shows and '+N' lists the other outlets. Topics and tickers by dictionary; click a ticker to load it into the group. Title, link and lead only — the story opens on the outlet's site. US/Crypto: Finnhub. CVM Docs: IPE filings. FONTES: turn outlets on/off.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const region = ["US", "CRYPTO", "DOCS"].find((r) => tails.includes(r)) ?? "BR";
    const kind = tails.includes("OFICIAL") ? "oficial" : tails.includes("IMPRENSA") ? "imprensa" : "";
    const topic = tails.find((x) => x.startsWith("T:"))?.slice(2).toLowerCase() ?? "";
    const pub = tails.find((x) => x.startsWith("P:"))?.slice(2).replace(/_/g, " ") ?? "";
    const showSources = tails.includes("FONTES");
    const set = (drop: (x: string) => boolean, add?: string) => v.retail([...tails.filter((x) => !drop(x)), ...(add ? [add] : [])]);
    const regionChips = [["BR", "Brasil"], ["US", t("EUA", "US")], ["CRYPTO", t("Cripto", "Crypto")], ["DOCS", "Docs CVM"]].map(([r, l]) =>
      el("button", { class: `chip ${r === region ? "on" : ""}`, onclick: () => v.retail(r === "BR" ? [] : [r]) }, l));
    if (region === "BR") regionChips.push(el("button", { class: "chip", title: t("Resumo por IA das manchetes das últimas 24 h, por tema, com links", "AI brief of the last 24 h of headlines, by theme, with links"),
                                                         onclick: () => newsBrief(v) }, t("✦ Resumo IA", "✦ AI brief")));
    loading(v, region === "BR" ? t("feed Brasil", "Brazil feed") : region === "DOCS" ? "CVM IPE" : "Finnhub");

    if (region !== "BR") {
      v.tool.replaceChildren(...regionChips);
      try {
        const d = await api(`/api/news?limit=200&region=${region}`, { signal: v.signal });
        fill(v.body, newsTable(d.items, true, v));
        v.status({ source: region === "DOCS" ? "CVM IPE" : "Finnhub", ingested: d.meta?.fetched_at, badge: "fresh", badgeText: `${d.items.length}` });
      } catch (e) {
        showError(v, e);
      }
      return;
    }

    const paint = async (first: boolean) => {
      try {
        const d = await api(`/api/news?${qs({ kind, topic, publisher: pub })}`, { signal: v.signal });
        // Toolbar is built once per render: the 60 s refresh only repaints the list (an open dropdown stays open).
        if (first) {
          const pubSel = el("select", { title: t("Veículo ou órgão", "Outlet or agency") },
            el("option", { value: "" }, t("Todas as fontes", "All sources")),
            // The tail is stored upper-case (P:G1, P:MONEY_TIMES): match outlet names case-insensitively.
            ...d.publishers.map((p: string) => el("option", { value: p, selected: p.toUpperCase() === pub.toUpperCase() }, p))) as HTMLSelectElement;
          pubSel.addEventListener("change", () => set((x) => x.startsWith("P:"), pubSel.value ? `P:${pubSel.value.toUpperCase().replace(/ /g, "_")}` : undefined));
          // Topic filter: dark dropdown in the button style (blue while a topic is active), story counts per topic.
          const topicSel = el("select", { class: `dark-select ${topic ? "on" : ""}`, title: t("Tema", "Topic") },
            el("option", { value: "" }, t("Todos os temas", "All topics")),
            ...d.topics.map((tp: any) => el("option", { value: tp.id, selected: tp.id === topic }, `${tp.label} (${tp.stories})`))) as HTMLSelectElement;
          topicSel.addEventListener("change", () => set((x) => x.startsWith("T:"), topicSel.value ? `T:${topicSel.value.toUpperCase()}` : undefined));
          v.tool.replaceChildren(...regionChips, el("span", { style: { width: "6px" } }),
            // Switching Todas/Oficiais/Imprensa also clears the outlet (its list depends on the kind), as in Soar.
            ...[["", t("Todas", "All")], ["OFICIAL", t("Oficiais", "Official")], ["IMPRENSA", t("Imprensa", "Press")]].map(([k, l]) =>
              el("button", { class: `chip ${k.toLowerCase() === kind ? "on" : ""}`,
                             onclick: () => set((x) => x === "OFICIAL" || x === "IMPRENSA" || x.startsWith("P:"), k || undefined) }, l)),
            pubSel, topicSel,
            el("button", { class: `chip ${showSources ? "on" : ""}`, onclick: () => set((x) => x === "FONTES", showSources ? undefined : "FONTES") }, t("Fontes", "Sources")));
        }
        const hiddenTotal = Object.values(d.hidden as Record<string, number>).reduce((a, n) => a + n, 0);
        const scroll = v.body.scrollTop;
        if (showSources) {
          fill(v.body, sourcesTable(v, d.sources));
        } else {
          fill(v.body, d.groups.length ? storyTable(v, d.groups)
            : el("div", { class: "empty" }, t("Nenhuma notícia com esses filtros (a primeira coleta leva ~1 min).", "No news with these filters (the first poll takes ~1 min).")));
          v.setExport(() => ({ name: "noticias", header: ["hora", "fonte", "manchete", "tickers", "temas", "url", "tambem_em"],
            rows: d.groups.map((g: any) => [g.published_at ?? g.collected_at, g.publisher, g.title, g.tickers.join(" "), g.topics.join(" "), g.url,
                                            g.others.map((o: any) => o.publisher).join(" ")]) }));
        }
        if (!first) v.body.scrollTop = scroll;
        v.status({ source: t(`${d.sources.filter((s: any) => s.enabled).length} fontes`, `${d.sources.filter((s: any) => s.enabled).length} sources`),
                   base: `${d.total_groups} ${t("notícias", "stories")} · ${d.items} ${t("matérias", "items")} · ${hiddenTotal} ${t("fora do tema", "off-topic")}`
                     + (hiddenTotal ? ` (${Object.entries(d.hidden).map(([k, n]) => `${k} ${n}`).join(", ")})` : ""),
                   badge: "fresh", badgeText: t("ao vivo", "live") });
      } catch (e) {
        if (first) showError(v, e);
      }
    };
    await paint(true);
    const timer = setInterval(() => paint(false), 60_000);
    v.onDispose(() => clearInterval(timer));
  },
});

function sourcesTable(v: View, sources: any[]) {
  const cols: Col<any>[] = [
    { key: "enabled", label: t("Ativa", "On"), fmt: (on, s) => {
        const cb = el("input", { type: "checkbox", checked: on, title: t("Ligar/desligar a fonte", "Turn source on/off") }) as HTMLInputElement;
        cb.addEventListener("click", (e) => e.stopPropagation());
        cb.addEventListener("change", async () => { await post(`/api/news/sources/${s.id}`, { enabled: cb.checked }); v.retail(v.ctx.tails); });
        return cb;
      } },
    { key: "publisher", label: t("Fonte", "Source") },
    { key: "name", label: t("Feed", "Feed") },
    { key: "kind", label: t("Tipo", "Kind") },
    { key: "poll_minutes", label: t("Intervalo", "Every"), num: true, fmt: (x) => `${x} min` },
    { key: "last_count", label: t("Itens", "Items"), num: true },
    { key: "last_ok", label: t("Última coleta OK", "Last OK"), fmt: (x) => (x ? newsTime(x) : "—") },
    { key: "last_error", label: t("Erro", "Error"), cls: () => "down" },
    { key: "licence", label: t("Termos", "Terms"), cls: () => "muted" },
  ];
  return el("div", {},
    el("div", { class: "form" }, el("button", { class: "btn primary", onclick: async () => {
      toast(t("Consultando todas as fontes…", "Polling all sources…"));
      const r = await post("/api/news/poll", {});
      toast(t(`${r.new} novas · ${r.clustered} agrupadas · ${r.off_topic} fora do tema`, `${r.new} new · ${r.clustered} grouped · ${r.off_topic} off-topic`));
      v.retail(v.ctx.tails);
    } }, t("Coletar agora", "Poll now"))),
    table(sources, cols));
}

// ------------------------------------------------------------------ CRYPTO (market monitor)
register({
  name: "CRYPTO",
  title: ["Monitor cripto", "Crypto monitor"],
  tails: ["USD", "BRL", "EUR"],
  aliases: ["CRYP"],
  usage: "CRYPTO [USD|BRL|EUR]",
  help: [
    "As maiores criptomoedas por valor de mercado (CoinGecko): preço, variação 1h/24h/7d/30d/1a em células coloridas, valor de mercado, volume, distância da máxima histórica e minigráfico de 7 dias. Cabeçalho com valor de mercado total e dominância do BTC. Clique ou número + Enter carrega a moeda no grupo. Atualiza a cada 2 min.",
    "Largest cryptocurrencies by market cap (CoinGecko): price, 1h/24h/7d/30d/1y change as heat cells, market cap, volume, distance from all-time high and a 7-day sparkline. Header with total market cap and BTC dominance. Click or number + Enter loads the coin into the group. Refreshes every 2 min.",
  ],
  async render(v) {
    const vs = ["BRL", "EUR"].find((x) => v.ctx.tails.includes(x)) ?? "USD";
    v.tool.replaceChildren(...["USD", "BRL", "EUR"].map((c) =>
      el("button", { class: `chip ${c === vs ? "on" : ""}`, onclick: () => v.retail(c === "USD" ? [] : [c]) }, c)));
    const paint = async (first: boolean) => {
      if (first) loading(v, "CoinGecko");
      try {
        const d = await api(`/api/crypto/markets?vs=${vs}&n=100`, { signal: v.signal });
        const g = d.global;
        const cols: Col<any>[] = [
          { key: "symbol", label: t("Moeda", "Coin") },
          { key: "spark", label: "7D", fmt: (s) => (s?.length ? sparkline(s, 64, 14, "var(--chart-line)") : null), raw: () => null },
          { key: "price", label: `${t("Preço", "Price")} ${vs}`, num: true, fmt: (x) => (x == null ? "—" : num(x, x < 1 ? 6 : 2)) },
          { key: "r1h", label: "%1H", num: true, fmt: pctSigned, heat: true },
          { key: "r24h", label: "%24H", num: true, fmt: pctSigned, heat: true },
          { key: "r7d", label: "%7D", num: true, fmt: pctSigned, heat: true },
          { key: "r30d", label: "%30D", num: true, fmt: pctSigned, heat: true },
          { key: "r1y", label: "%1A", num: true, fmt: pctSigned, heat: true },
          { key: "mcap", label: t("Val. mercado", "Mkt cap"), num: true, fmt: (x) => big(x) },
          { key: "volume", label: "Vol 24h", num: true, fmt: (x) => big(x) },
          { key: "ath_chg", label: t("vs máx.", "vs ATH"), num: true, fmt: (x) => pctSigned(x), cls: (x) => signClass(x) },
          { key: "name", label: t("Nome", "Name") },
        ];
        fill(v.body,
          el("div", { class: "chips", style: { padding: "4px 6px" } },
            el("span", { class: "covchip" }, `${t("Cap. total", "Total mcap")} US$ ${big(g.total_mcap_usd)}`),
            el("span", { class: `covchip ${signClass(g.mcap_change_24h)}` }, `24h ${g.mcap_change_24h != null ? num(g.mcap_change_24h, 2) + "%" : "—"}`),
            el("span", { class: "covchip" }, `BTC ${num(g.btc_dominance, 1)}% · ETH ${num(g.eth_dominance, 1)}%`),
            el("span", { class: "covchip" }, `${g.coins ?? "—"} ${t("moedas", "coins")}`)),
          table(d.rows, cols, { sortable: true, numbered: true, onRow: (r) => v.link(`${r.symbol}-${vs}.CRYPTO`) }));
        v.setExport(() => tableExport(`crypto_${vs}`, d.rows, cols.filter((c) => c.key !== "spark")));
        v.status({ source: d.attribution, base: vs, badge: "fresh", badgeText: t("2 min", "2 min") });
      } catch (e) {
        if (first) showError(v, e);
      }
    };
    await paint(true);
    const timer = setInterval(() => paint(false), 120_000);
    v.onDispose(() => clearInterval(timer));
  },
});
