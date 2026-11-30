// WEI (world equity indices by region, in the terminal's layout) and MOST (B3 / crypto movers).
// WEI reads /api/wei (brapi; the international indices need the paid token) and completes it from Yahoo Finance through
// the price routes: the daily history (volatility, returns), the last sessions at 15 minutes (the 2-day sparkline and the
// Δ AVAT) and, without a token, the quote itself. Adv/Dcl is counted from the members of each index (/api/wei/breadth:
// TradingView's index sets). A figure no source gives reads "—", and its cell says why.
import "./wei.css";
import { api, qs } from "../api";
import type { PricesV1 } from "../contracts.gen";
import { register, yahooEsc } from "../command";
import { big, num, pct, signClass, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { IDX_TAILS, MOST_MARKETS, MOST_OF } from "./mostmarkets";
import { actBtn, head, menuAct, numberKeys, pickField, redBar } from "../screen";
import { load, save } from "../state";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";

const signed = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);

// ------------------------------------------------------------------ intraday sparkline (shared with FXIP)

export interface IBar { time: number; close: number; volume: number }
const NS = "http://www.w3.org/2000/svg";
const svgEl = (tag: string, attrs: Record<string, string | number>) => {
  const n = document.createElementNS(NS, tag);
  for (const [k, x] of Object.entries(attrs)) n.setAttribute(k, String(x));
  return n;
};

/** Bars split in trading sessions: a gap above four hours starts one ("fx": the UTC day does, the market has no close). */
export function sessions(bars: IBar[], fx = false): IBar[][] {
  const out: IBar[][] = [];
  bars.forEach((b, i) => {
    const p = bars[i - 1];
    const cut = !p || (fx ? Math.floor(b.time / 86400) !== Math.floor(p.time / 86400) : b.time - p.time > 4 * 3600);
    if (cut) out.push([b]); else out[out.length - 1].push(b);
  });
  return out;
}

/** The terminal's two-day sparkline: the previous day in white at the left, today's at the right, green above the previous
 *  close and red below it, with a divider between them. `n` = points of a whole day (today may have fewer so far). */
export function twoDay(prev: number[], now: number[], w = 86, h = 18, n = Math.max(prev.length, now.length)): SVGSVGElement {
  const svg = svgEl("svg", { width: w, height: h, viewBox: `0 0 ${w} ${h}`, class: "wei-spark", "aria-hidden": "true" }) as SVGSVGElement;
  if (prev.length < 2 || !now.length) return svg;
  const all = [...prev, ...now];
  const lo = Math.min(...all), span = Math.max(...all) - lo || 1;
  const mid = w / 2, y = (p: number) => h - 2 - ((p - lo) / span) * (h - 4);
  const pt = (x: number, p: number) => `${x.toFixed(1)},${y(p).toFixed(1)}`;
  svg.append(svgEl("line", { x1: mid, x2: mid, y1: 0, y2: h, class: "wei-sd" }),
    svgEl("polyline", { points: prev.map((p, i) => pt(1 + (i / Math.max(1, prev.length - 1)) * (mid - 3), p)).join(" "), class: "wei-s0" }));
  const ref = prev[prev.length - 1];
  const xr = (i: number) => mid + 1 + (i / Math.max(1, n - 1)) * (w - mid - 2);
  const seg = (x0: number, p0: number, x1: number, p1: number, up: boolean) => svg.append(svgEl("polyline", { points: `${pt(x0, p0)} ${pt(x1, p1)}`, class: up ? "wei-s1 up" : "wei-s1 down" }));
  for (let i = 1; i < now.length; i++) {
    const a = now[i - 1], b = now[i];
    if ((a - ref) * (b - ref) < 0) {  // crosses the previous close: two colours
      const xc = xr(i - 1) + (xr(i) - xr(i - 1)) * ((ref - a) / (b - a));
      seg(xr(i - 1), a, xc, ref, a >= ref);
      seg(xc, ref, xr(i), b, b >= ref);
    } else seg(xr(i - 1), a, xr(i), b, (a + b) / 2 >= ref);
  }
  return svg;
}
/** twoDay of the last two sessions of intraday bars. */
export function split2Day(bars: IBar[], w = 86, h = 18, fx = false): SVGSVGElement {
  const ss = sessions(bars, fx);
  return twoDay((ss[ss.length - 2] ?? []).map((b) => b.close), (ss[ss.length - 1] ?? []).map((b) => b.close), w, h);
}

const intraMemo = new Map<string, { at: number; p: Promise<IBar[]> }>();
/** The last sessions at 15 minutes of a Yahoo symbol (five by default, a month for "1mo"), kept three minutes; [] when the
 *  source has none. */
export function intraday5d(sym: string, range: "5d" | "1mo" = "5d"): Promise<IBar[]> {
  const key = `${sym}|${range}`, hit = intraMemo.get(key);
  if (hit && Date.now() - hit.at < 180_000) return hit.p;
  const p = api(`/api/bars/${encodeURIComponent(yahooEsc(sym))}?${qs({ interval: "15m", range })}`)
    .then((d): IBar[] => (d.bars ?? []).filter((b: any) => b.close != null).map((b: any) => ({ time: b.time, close: b.close, volume: b.volume ?? 0 })))
    .catch((): IBar[] => []);
  intraMemo.set(key, { at: Date.now(), p });
  return p;
}

/** Runs the jobs a few at a time. */
export async function pool<T>(items: T[], n: number, job: (x: T) => Promise<void>): Promise<void> {
  let i = 0;
  await Promise.all(Array.from({ length: Math.min(n, items.length) }, async () => { while (i < items.length) await job(items[i++]); }));
}

type Close = { date: string; close: number };
const dailyMemo = new Map<string, { at: number; p: Promise<Close[]> }>();
/** Two years of daily closes of a Yahoo symbol, kept ten minutes; [] when the source has none. */
function daily(sym: string): Promise<Close[]> {
  const hit = dailyMemo.get(sym);
  if (hit && Date.now() - hit.at < 600_000) return hit.p;
  const p = api<PricesV1>(`/api/prices/${encodeURIComponent(yahooEsc(sym))}?${qs({ years: 2 })}`)
    .then((d): Close[] => d.bars.filter((b) => b.close != null && b.close > 0).map((b) => ({ date: b.date, close: b.close as number })))
    .catch((): Close[] => []);
  dailyMemo.set(sym, { at: Date.now(), p });
  return p;
}

interface AdvDcl { adv: number; dcl: number; unch: number; n: number; members: number; at: string | null; stale?: boolean }
const advMemo = new Map<string, { at: number; a: AdvDcl | null; why?: string }>();
/** Members up and down today of every index of `syms` (Yahoo symbols), kept five minutes; a failed call leaves the reason. */
async function breadth(syms: string[], signal: AbortSignal): Promise<void> {
  const due = syms.filter((x) => Date.now() - (advMemo.get(x)?.at ?? 0) > 300_000);
  if (!due.length) return;
  try {
    const d = await api(`/api/wei/breadth?${qs({ ids: due.join(",") })}`, { signal, timeoutMs: 60_000 });
    for (const x of due) advMemo.set(x, { at: Date.now(), a: d.rows?.[x] ?? null, why: d.errors?.[x] });
  } catch (e) {
    if (signal.aborted) return;
    for (const x of due) advMemo.set(x, { at: Date.now() - 240_000, a: advMemo.get(x)?.a ?? null, why: (e as Error).message }); // asked again in a minute
  }
}

// ------------------------------------------------------------------ WEI

/** One index: Yahoo / brapi symbol, the terminal's name, currency, its future; `brapi`: no Yahoo history; `more`: not in
 *  the Standard view (All Indices shows it). */
interface Idx { sym: string; name: string; ccy: string; fut?: string; brapi?: boolean; more?: boolean }
interface Region { n: number; id: string; pt: string; en: string; rows: Idx[] }
const I = (sym: string, name: string, ccy: string, fut?: string, o: { brapi?: boolean; more?: boolean } = {}): Idx => ({ sym, name, ccy, fut, ...o });
const MORE_IDX = { more: true };
const REGIONS: Region[] = [
  { n: 1, id: "am", pt: "Américas", en: "Americas", rows: [I("^DJI", "DOW JONES", "USD", "YM=F"), I("^GSPC", "S&P 500", "USD", "ES=F"), I("^IXIC", "NASDAQ", "USD", "NQ=F"),
    I("^GSPTSE", "S&P/TSX Comp", "CAD"), I("^MXX", "S&P/BMV IPC", "MXN"), I("^BVSP", "IBOVESPA", "BRL"),
    I("^RUT", "RUSSELL 2000", "USD", "RTY=F", MORE_IDX), I("^IBX50", "IBrX 50", "BRL", undefined, { brapi: true, more: true }), I("^MERV", "MERVAL", "ARS", undefined, MORE_IDX)] },
  { n: 2, id: "eu", pt: "EMEA", en: "EMEA", rows: [I("^STOXX50E", "Euro Stoxx 50", "EUR"), I("^FTSE", "FTSE 100", "GBP"), I("^FCHI", "CAC 40", "EUR"), I("^GDAXI", "DAX", "EUR"),
    I("^IBEX", "IBEX 35", "EUR"), I("FTSEMIB.MI", "FTSE MIB", "EUR"), I("^OMX", "OMX STKH30", "SEK"), I("^SSMI", "SWISS MKT", "CHF"), I("^AEX", "AEX", "EUR", undefined, MORE_IDX)] },
  { n: 3, id: "as", pt: "Ásia/Pacífico", en: "Asia/Pacific", rows: [I("^N225", "NIKKEI", "JPY", "NKD=F"), I("^HSI", "HANG SENG", "HKD"), I("000300.SS", "CSI 300", "CNY"), I("^AXJO", "S&P/ASX 200", "AUD"),
    I("000001.SS", "SHANGHAI", "CNY", undefined, MORE_IDX), I("^KS11", "KOSPI", "KRW", undefined, MORE_IDX), I("^TWII", "TAIEX", "TWD", undefined, MORE_IDX), I("^BSESN", "SENSEX", "INR", undefined, MORE_IDX)] },
];
/** The other groups of /api/wei, kept below the equity regions. */
const MORE: [n: number, id: string][] = [[4, "rv"], [5, "fx"], [6, "cm"], [7, "cr"]];
/** What the News menu searches for an index whose own name is no headline word. */
const NEWS_TERM: Record<string, string> = { "^GSPTSE": "Canada|Toronto|TSX", "^MXX": "Mexico", "^BVSP": "Ibovespa", "^IBX50": "Ibovespa|B3", "^MERV": "Argentina|Merval", "^RUT": "Russell|small-cap",
  "^STOXX50E": "Euro_Stoxx|Europe", "^FTSE": "FTSE", "^FCHI": "CAC_40|France", "^GDAXI": "DAX|Germany", "^IBEX": "IBEX|Spain", "FTSEMIB.MI": "Italy|Milan", "^OMX": "Sweden|Stockholm", "^SSMI": "Swiss|Switzerland",
  "^AEX": "Netherlands|Amsterdam|ASML", "^N225": "Nikkei|Japan", "^HSI": "Hang_Seng|Hong_Kong", "000300.SS": "China|CSI_300", "^AXJO": "Australia|ASX", "000001.SS": "Shanghai|China", "^KS11": "Kospi|Korea",
  "^TWII": "Taiwan", "^BSESN": "Sensex|India|Nifty", "^DJI": "Dow", "^GSPC": "S&P_500", "^IXIC": "Nasdaq" };
const REGION_NEWS: Record<string, string> = { am: "NEWS US", eu: "NEWS US Q:Europe|ECB|DAX|FTSE|CAC|Stoxx", as: "NEWS US Q:Asia|China|Japan|Nikkei|Hang_Seng|Korea" };
/** Groups of rates and currencies: a return converted to another currency means nothing there. */
const NO_CUR = new Set(["rv", "fx"]);
const SPANS = ["1W", "1M", "3M", "6M", "YTD", "1Y"] as const;
type Span = typeof SPANS[number];
const CURS = ["LCL", "USD", "BRL", "EUR", "GBP", "JPY"] as const;
const WINS = [5, 10, 20] as const;
/** `v`: the generation of the defaults; what an older one stored is dropped, except the hidden groups. */
interface Opts { v: 2; movers: boolean; vol: boolean; fut: boolean; heat: boolean; avat: boolean; win: typeof WINS[number]; ratios: boolean; all: boolean; span: Span; cur: typeof CURS[number]; hide: string[] }
const WEI_KEY = "pbb.wei.opts";
const DEFAULTS: Opts = { v: 2, movers: true, vol: true, fut: false, heat: false, avat: false, win: 10, ratios: false, all: false, span: "3M", cur: "USD", hide: [] };
/** The terminal's column names of the return ("%3Mo"). */
const SPAN_COL: Record<Span, [pt: string, en: string]> = { "1W": ["%1S", "%1Wk"], "1M": ["%1M", "%1Mo"], "3M": ["%3M", "%3Mo"], "6M": ["%6M", "%6Mo"], YTD: ["%Ano", "%Ytd"], "1Y": ["%1A", "%1Yr"] };
/** A figure without digit grouping, as on the terminal ("34774.69"). */
function plain(x: number, d: number): string {
  return new Intl.NumberFormat(t("pt-BR", "en-US"), { useGrouping: false, minimumFractionDigits: d, maximumFractionDigits: d }).format(x);
}

interface Q { last: number | null; chg: number | null; pct: number | null; time: string | null }
/** The time of a figure: "13:31" today, "09/01" otherwise (a bare date stays a date). */
function clock(x: string | number | null): string {
  if (x == null) return "—";
  const loc = t("pt-BR", "en-US");
  if (typeof x === "string" && /^\d{4}-\d{2}-\d{2}$/.test(x)) return t(`${x.slice(8)}/${x.slice(5, 7)}`, `${x.slice(5, 7)}/${x.slice(8)}`);
  const d = typeof x === "number" ? new Date(x * 1000) : new Date(x);
  if (Number.isNaN(d.getTime())) return "—";
  return new Intl.DateTimeFormat(loc, d.toDateString() === new Date().toDateString() ? { hour: "2-digit", minute: "2-digit", hour12: false } : { day: "2-digit", month: "2-digit" }).format(d);
}
/** Change of `last` against the last close on or before the span's start. */
function spanReturn(bars: Close[], last: number | null, span: Span): number | null {
  if (last == null || bars.length < 30) return null;
  const now = new Date();
  const back = (days: number) => new Date(now.getTime() - days * 864e5).toISOString().slice(0, 10);
  const from = span === "YTD" ? `${now.getFullYear() - 1}-12-31` : back({ "1W": 7, "1M": 31, "3M": 92, "6M": 183, "1Y": 365 }[span]);
  const b = [...bars].reverse().find((x) => x.date <= from);
  return b ? last / b.close - 1 : null;
}
/** Annualised close-to-close volatility (%) of the last n sessions. */
function volOf(bars: Close[], n: number): number | null {
  const w = bars.slice(-n - 1);
  if (w.length < n + 1) return null;
  const r = w.slice(1).map((b, i) => Math.log(b.close / w[i].close));
  const m = r.reduce((a, b) => a + b, 0) / n;
  return Math.sqrt((r.reduce((a, b) => a + (b - m) ** 2, 0) / (n - 1)) * 252) * 100;
}
/** Δ AVAT: today's volume so far against the average of the `n` sessions before at the same bar (null: no volume). */
function avat(bars: IBar[], n: number): number | null {
  const ss = sessions(bars).slice(-n - 1);
  const now = ss[ss.length - 1];
  if (!now || ss.length < 3) return null;
  const cum = (s: IBar[]) => s.slice(0, now.length).reduce((a, b) => a + b.volume, 0);
  const past = ss.slice(0, -1).map(cum).filter((x) => x > 0);
  const avg = past.reduce((a, b) => a + b, 0) / (past.length || 1), x = cum(now);
  return past.length >= 2 && x > 0 && avg > 0 ? x / avg - 1 : null;
}

register({
  name: "WEI",
  title: ["Mercados mundiais", "World markets"],
  usage: "WEI",
  help: [
    "Índices de ações por região no leiaute do terminal — 1) Américas, 2) EMEA, 3) Ásia/Pacífico — com o minigráfico de dois pregões (ontem em branco à esquerda, hoje à direita: verde acima do fechamento anterior, vermelho abaixo), último, variação, %Var, Δ AVAT (volume de hoje contra a média dos pregões anteriores no mesmo horário), volatilidade de 10 e 30 dias e retorno em 1S, 1M, 3M, 6M, no ano ou 1A, em moeda local ou convertido (USD, BRL, EUR, GBP, JPY), e os membros em alta / em baixa de cada índice (TradingView; os membros do S&P/TSX vêm da carteira do ETF iShares XIC). Caixas: Movimento de 2 dias, Volatilidade, Razões (contra o S&P 500), Futuros, %Var colorida e Δ AVAT. Abaixo: juros e volatilidade, moedas, commodities e bitcoin. Atualiza a cada 60 s. Fontes: brapi (índices internacionais exigem o token pago) e Yahoo Finance (cotações sem token, histórico e intradiário). Cotações com atraso. Clique no nome abre o gráfico (GP); no número, a descrição (DES); no resto da linha, marca o índice (o menu Notícias busca por ele). Botão direito: gráfico, descrição, membros em MOST, notícias. 'c' ao lado da hora = pregão encerrado.",
    "Equity indices by region in the terminal's layout — 1) Americas, 2) EMEA, 3) Asia/Pacific — with the two-session sparkline (yesterday in white at the left, today at the right: green above the previous close, red below), last, net change, %Chg, Δ AVAT (today's volume against the earlier sessions' average at the same time), 10- and 30-day volatility and the 1W, 1M, 3M, 6M, YTD or 1Y return, in local currency or converted (USD, BRL, EUR, GBP, JPY), and each index's advancing / declining members (TradingView; S&P/TSX members come from the iShares XIC ETF holdings). Check boxes: 2-Day Movers, Volatility, Ratios (against the S&P 500), Futures, filled %Chg and Δ AVAT. Below: rates and volatility, currencies, commodities and bitcoin. Refreshes every 60 s. Sources: brapi (international indices need the paid token) and Yahoo Finance (quotes without a token, history and intraday). Delayed quotes. Clicking a name opens the chart (GP); the number, the description (DES); the rest of the row marks the index (the News menu searches for it). Right-click: chart, description, members in MOST, news. 'c' beside the time = session closed.",
  ],
  async render(v) {
    const kept = load<Partial<Opts>>(WEI_KEY, {});
    const o: Opts = { ...DEFAULTS, ...(kept.v === DEFAULTS.v ? kept : Array.isArray(kept.hide) ? { hide: kept.hide } : {}) };
    const quotes = new Map<string, Q>();
    const hist = new Map<string, Close[]>();
    const intra = new Map<string, IBar[]>();
    let sel: string | null = null;  // the marked row's symbol
    let groups: any[] = [], limited = false, source = "Yahoo Finance", fetched: string | null = null;
    const set = (p: Partial<Opts>) => {
      const refetch = (p.fut !== undefined && p.fut !== o.fut) || (p.all !== undefined && p.all !== o.all);
      Object.assign(o, p);
      save(WEI_KEY, o);
      controls();
      paint();
      void (async () => { if (refetch) { await fetchQuotes(); paint(); } await fetchExtra(); })().catch(() => undefined);
    };
    const symOf = (x: Idx) => (o.fut && x.fut ? x.fut : x.sym);
    const rowsOf = (r: Region) => r.rows.filter((x) => o.all || !x.more);
    const shownRows = () => REGIONS.filter((r) => !o.hide.includes(r.id)).flatMap((r) => rowsOf(r).map((x) => ({ r, x, sym: symOf(x) })));
    const moreGroups = () => MORE.flatMap(([n, id]) => { const g = groups.find((x) => x.id === id); return g && !o.hide.includes(id) ? [{ n, g }] : []; });

    // ---- crimson bar, amber controls and check boxes
    const ctl = el("div", { class: "wei-ctl" });
    const hideItem = (id: string, label: string): MenuItem => ({ label, checked: !o.hide.includes(id),
      run: () => set({ hide: o.hide.includes(id) ? o.hide.filter((h) => h !== id) : [...o.hide, id] }) });
    const idxOf = (sym: string | null) => (sym ? REGIONS.flatMap((r) => r.rows.map((x) => ({ r, x }))).find(({ x }) => x.sym === sym || x.fut === sym) : undefined);
    /** Headlines of an index: Brazil's feed for the Brazilian ones, the US / world feed for the others. */
    const newsCmd = (x: Idx) => `NEWS ${x.ccy === "BRL" ? "BR" : "US"} Q:${NEWS_TERM[x.sym] ?? x.name.replace(/\s+/g, "_")}`;
    const newsItems = (): MenuItem[] => {
      const m = idxOf(sel);
      return [
        ...(m ? [{ label: `${m.x.name}: ${t("manchetes", "headlines")}`, head: t("ÍNDICE MARCADO", "MARKED INDEX"), run: () => v.run(newsCmd(m.x)) }] : []),
        ...REGIONS.filter((r) => !o.hide.includes(r.id)).map((r, i): MenuItem => ({ label: t(r.pt, r.en), run: () => v.run(REGION_NEWS[r.id]), ...(i ? {} : { head: t("REGIÕES", "REGIONS"), sep: !!m }) })),
        { label: t("Brasil", "Brazil"), run: () => v.run("NEWS BR") },
        { label: t("Principais notícias | TOP", "Top News | TOP"), sep: true, run: () => v.run("TOP") },
        { label: "First Word | FIRS", run: () => v.run("FIRS") },
        { label: t("Todas as notícias | NEWS", "All News | NEWS"), run: () => v.run("NEWS") },
      ];
    };
    const newsBtn = menuAct(null, t("Notícias", "News"), newsItems);
    const setBtn = menuAct(null, t("Configurações", "Settings"), () => [
      ...[...REGIONS.map((r) => hideItem(r.id, t(r.pt, r.en))),
        ...MORE.flatMap(([, id]) => { const g = groups.find((x) => x.id === id); return g ? [hideItem(id, t(g.name, g.name_en))] : []; })]
        .map((it, i) => (i === 0 ? { ...it, head: t("SEÇÕES", "SECTIONS") } : it)),
      { label: t("Células de variação preenchidas", "Filled change cells"), checked: o.heat, sep: true, head: t("EXIBIÇÃO", "DISPLAY"), run: () => set({ heat: !o.heat }) },
      { label: t("Todos os índices", "All indices"), checked: o.all, run: () => set({ all: !o.all }) },
      ...CURS.map((c, i): MenuItem => ({ label: c === "LCL" ? t("Moeda local", "Local currency") : c, checked: o.cur === c, run: () => set({ cur: c }), ...(i ? {} : { sep: true, head: t("MOEDA", "CURRENCY") }) })),
      { label: t("Atualizar agora", "Refresh now"), sep: true, run: () => void tick(false, true) },
      { label: t("Abrir no Launchpad | LP WEI", "Open in Launchpad | LP WEI"), run: () => v.run("LP WEI") },
      { label: t("Mapa do mercado | MMAP REGIAO", "Market map | MMAP REGIAO"), run: () => v.run("MMAP REGIAO") },
      { label: t("Maiores oscilações | MOST", "Movers | MOST"), sep: true, run: () => v.run("MOST") },
      { label: t("Restaurar padrão", "Restore defaults"), run: () => set({ ...DEFAULTS, hide: [] }) }]);
    const lpTip = t("Abrir no Launchpad (LP WEI)", "Open in Launchpad (LP WEI)");
    const lpLine = el("div", { class: "wei-lp" }, el("button", { type: "button", class: "wei-lp-go", title: lpTip, onclick: () => v.run("LP WEI") }, "LP <GO>"),
      t(" para abrir no Launchpad", " to Open in Launchpad"));
    v.tool.replaceChildren(head(lpLine, redBar({ acts: [newsBtn, setBtn],
      right: [el("button", { type: "button", class: "wei-lp-title", title: lpTip, onclick: () => v.run("LP WEI") }, t("Índices de ações mundiais", "World Equity Indices"))] }), ctl));
    function controls() {
      const box = (k: "movers" | "vol" | "ratios" | "fut" | "avat", label: string, title?: string) => {
        const i = el("input", { type: "checkbox", checked: o[k] }) as HTMLInputElement;
        i.addEventListener("change", () => set({ [k]: i.checked } as Partial<Opts>));
        return el("label", { class: "bb-opt", title }, i, label);
      };
      const win = pickField(`${o.win}D`, () => WINS.map((n) => ({ label: `${n}D`, checked: n === o.win, run: () => set({ win: n }) })), "wei-win") as HTMLButtonElement;
      win.disabled = !o.avat;
      win.title = t("Janela do AVAT, em pregões", "AVAT window, in sessions");
      fill(ctl,
        pickField(o.fut ? t("Futuros", "Futures") : o.all ? t("Todos", "All") : t("Padrão", "Standard"), () => [
          { label: t("Padrão", "Standard"), checked: !o.fut && !o.all, run: () => set({ fut: false, all: false }) },
          { label: t("Todos os índices", "All indices"), checked: !o.fut && o.all, run: () => set({ fut: false, all: true }) },
          { label: t("Futuros", "Futures"), checked: o.fut, run: () => set({ fut: true }) },
          { label: t("Maiores oscilações (MOST)", "Movers (MOST)"), sep: true, run: () => v.run("MOST") }], "wei-std"),
        box("movers", t("Movimento", "Movers"), t("Minigráfico de dois pregões: ontem em branco, hoje verde acima e vermelho abaixo do fechamento anterior", "Two-session sparkline: yesterday in white, today green above and red below the previous close")),
        box("vol", t("Volatilidade", "Volatility")),
        box("ratios", t("Razões", "Ratios"), t("Retorno relativo ao S&P 500 no período", "Return relative to the S&P 500 over the period")),
        box("fut", t("Futuros", "Futures"), t("Futuro no lugar do índice, onde há um", "The future instead of the index, where there is one")),
        el("span", { class: "wei-avat" }, box("avat", "Δ AVAT", t("Volume de hoje contra a média dos pregões anteriores no mesmo horário (onde a fonte dá volume)", "Today's volume against the earlier sessions' average at the same time (where the source gives volume)")), win),
        pickField(`%${t("Var", "Chg")} ${o.span}`, () => SPANS.map((x) => ({ label: `%${t("Var", "Chg")} ${x}`, checked: x === o.span, run: () => set({ span: x }) }))),
        pickField(o.cur, () => CURS.map((c) => ({ label: c, checked: c === o.cur, run: () => set({ cur: c }) }))));
    }
    controls();

    // ---- the table
    const secOf = (sym: string) => (sym === "BTC-USD" ? "BTC-USD.CRYPTO" : yahooEsc(sym));
    const openChart = (sym: string) => v.run(`${secOf(sym)} CHART 1Y`);
    const openDes = (sym: string) => v.run(`${secOf(sym)} DESC`);
    /** Return of one unit of `ccy` in `cur` over the span; pairs Yahoo does not carry go through the dollar. */
    const fxRet = (ccy: string, cur: string = o.cur): number | null => {
      if (ccy === cur) return 0;
      const pair = (x: string, y: string) => { const h = hist.get(`${x}${y}=X`); return h?.length ? spanReturn(h, h[h.length - 1].close, o.span) : null; };
      const direct = pair(ccy, cur);
      if (direct != null || ccy === "USD" || cur === "USD") return direct;
      const a = pair(ccy, "USD"), b = pair("USD", cur);
      return a == null || b == null ? null : (1 + a) * (1 + b) - 1;
    };
    /** %Chg: the figure with its small bar (or a filled cell). */
    const pctCell = (x: number | null): HTMLElement => {
      if (x == null) return el("td", { class: "n missing" }, "—");
      if (o.heat) return el("td", { class: `n ${x > 0 ? "heat-up" : x < 0 ? "heat-down" : ""}` }, signed(x));
      return el("td", { class: `n wei-bar ${signClass(x)}` }, x === 0 ? null : el("i", { class: x > 0 ? "up" : "down", style: { width: `${Math.min(36, Math.abs(x) * 2200).toFixed(1)}px` } }), el("span", {}, signed(x)));
    };
    const advCell = (cash: string | null) => {
      const m = cash ? advMemo.get(cash) : undefined, a = m?.a;
      if (a) return el("td", { class: "wei-c wei-ad", title: `${t(`${a.adv} em alta, ${a.dcl} em baixa, ${a.unch} estáveis; ${a.n} de ${a.members} membros cotados`, `${a.adv} up, ${a.dcl} down, ${a.unch} unchanged; ${a.n} of ${a.members} members quoted`)} · TradingView${a.at ? ` ${clock(a.at)}` : ""}${a.stale ? t(" (cache)", " (cached)") : ""}` },
        el("span", {}, el("span", {}, String(a.adv)), "/", el("span", {}, String(a.dcl))));
      return el("td", { class: "wei-c missing", title: cash ? m?.why ?? (m ? t("sem lista de membros", "no member list") : t("carregando…", "loading…")) : t("só índices de ações", "equity indices only") }, "—");
    };
    /** The session is over when the last 15-minute bar is older than 40 minutes (a market without a close never is). */
    const closed = (sym: string, ib: IBar[]) => ib.length > 0 && !sym.endsWith("=X") && sym !== "BTC-USD" && Date.now() / 1000 - ib[ib.length - 1].time > 2400;
    const rowMenu = (e: MouseEvent, name: string, sym: string, cash: string | null) => {
      e.preventDefault();
      e.stopPropagation();
      mark(sym);
      const m = cash ? idxOf(cash) : undefined, a = el("span", { style: { position: "fixed", left: `${e.clientX}px`, top: `${e.clientY}px`, width: "0", height: "0" } });
      document.body.append(a);
      openMenu(a, [
        { label: t("Gráfico (GP)", "Chart (GP)"), head: name, run: () => openChart(sym) },
        { label: t("Descrição (DES)", "Description (DES)"), run: () => openDes(sym) },
        ...(cash && MOST_OF[cash] ? [{ label: t("Maiores oscilações do índice (MOST)", "The index's movers (MOST)"), run: () => v.run(`MOST ${MOST_OF[cash]}`) }] : []),
        ...(m ? [{ label: t("Notícias", "News"), run: () => v.run(newsCmd(m.x)) }] : []),
        { label: t("Carregar no grupo", "Load into the group"), sep: true, run: () => v.link(secOf(sym)) },
      ], { plain: true });
      setTimeout(() => a.remove());
    };
    function mark(sym: string) {
      sel = sym;
      v.body.querySelectorAll<HTMLElement>(".wei-tbl tr[data-sym]").forEach((x) => x.classList.toggle("sel", x.dataset.sym === sym));
    }
    /** `j`: joined to the cell before (the terminal draws no rule between the two). */
    const signCell = (x: number | null, d = 2, j = "") => el("td", { class: `n ${x == null ? "missing" : signClass(x)} ${j}` }, signed(x, d));
    const volCell = (x: number | null, j = "") => el("td", { class: `n ${x == null ? "missing" : "wei-tm"} ${j}` }, num(x));
    const decimals = (x: number) => (Math.abs(x) < 50 ? 4 : 2);
    const th = (label: string, cls = "n") => el("th", { class: cls }, label);
    /** A panel under ~1000 px leaves out the 10D / 30D volatility and the currency-converted return, so the table fits
     *  instead of scrolling sideways (they come back when the panel widens: the ResizeObserver below repaints). */
    let narrow = v.body.clientWidth > 0 && v.body.clientWidth < 1000;
    const showVol = () => o.vol && !narrow, showCur = () => !narrow;
    const heads = () => [th(t("Índice", "Index"), "wei-ix"), ...(o.movers ? [th(t("2 dias", "2Day"), "wei-2d")] : []), th(t("Valor", "Value")), th(t("Var líq", "Net Chg")), th(t("%Var", "%Chg"), "wei-c"),
      ...(o.avat ? [th("Δ AVAT")] : []), th(t("Hora", "Time")), th(t("Alta/Baixa", "Adv/Dcl"), "wei-c"), ...(showVol() ? [th("10D Vol"), th("30D Vol")] : []),
      th(t(...SPAN_COL[o.span])), ...(showCur() ? [th(`${t(...SPAN_COL[o.span])}${t(" moeda", "Cur")}`)] : []), ...(o.ratios ? [th("vs S&P")] : [])];
    const section = (n: number, label: string, cols: number) => el("tr", { class: "wei-sec" }, el("td", { colspan: String(cols) }, `${n}) ${label}`));
    const rowOf = (n: number, name: string, sym: string, ccy: string, cash: string | null) => {
      const q = quotes.get(sym), h = hist.get(sym) ?? [], ib = intra.get(sym) ?? [];
      const last = q?.last ?? null, r = spanReturn(h, last, o.span);
      const fx = o.cur === "LCL" ? 0 : fxRet(ccy);
      const sp = o.ratios ? spanReturn(hist.get("^GSPC") ?? [], quotes.get("^GSPC")?.last ?? null, o.span) : null;
      return el("tr", { class: sel === sym ? "sel" : "", "data-sec": secOf(sym), "data-sym": sym, onclick: () => mark(sym), oncontextmenu: (e: MouseEvent) => rowMenu(e, name, sym, cash) },
        el("td", { class: "wei-nm" }, el("button", { type: "button", class: "wei-n", title: t("Descrição (DES)", "Description (DES)"), onclick: () => openDes(sym) }, `${n})`),
          el("button", { type: "button", class: "wei-name", title: `${sym} · ${t("gráfico (GP)", "chart (GP)")}`, onclick: () => openChart(sym) }, name)),
        o.movers ? el("td", { class: "wei-2d" }, ib.length ? split2Day(ib, 86, 18, sym.endsWith("=X") || sym === "BTC-USD") : null) : null,
        el("td", { class: `n wei-j ${last == null ? "missing" : "wei-val"}` }, last == null ? "—" : plain(last, decimals(last)), last == null ? null : el("span", { class: "wei-d", title: t("com atraso", "delayed") }, "d")),
        el("td", { class: `n wei-j ${q?.chg == null ? "missing" : signClass(q.chg)}` }, q?.chg == null ? "—" : `${q.chg > 0 ? "+" : ""}${plain(q.chg, decimals(last ?? 0))}`),
        pctCell(q?.pct ?? null),
        o.avat ? signCell(avat(ib, o.win), 2) : null,
        el("td", { class: "n wei-tm" }, clock(ib.length ? ib[ib.length - 1].time : q?.time ?? null), closed(sym, ib) ? el("span", { class: "wei-d", title: t("pregão encerrado", "session closed") }, "c") : null),
        advCell(cash),
        ...(showVol() ? [volCell(volOf(h, 10)), volCell(volOf(h, 30), "wei-j")] : []),
        o.heat ? pctCell(r) : signCell(r),
        showCur() ? signCell(r == null || fx == null ? null : (1 + r) * (1 + fx) - 1, 2, "wei-j") : null,
        o.ratios ? signCell(r == null || sp == null ? null : (1 + r) / (1 + sp) - 1) : null);
    };
    const ro = new ResizeObserver(() => {
      const w = v.body.clientWidth, now = w > 0 && w < 1000;
      if (w > 0 && now !== narrow) { narrow = now; paint(); }
    });
    ro.observe(v.body);
    v.onDispose(() => ro.disconnect());
    let numbered = new Map<number, string>();
    function paint() {
      numbered = new Map();
      const hs = heads();
      const body: HTMLElement[] = [];
      const add = (n: number, name: string, sym: string, ccy: string, cash: string | null = null) => { numbered.set(n, sym); body.push(rowOf(n, name, sym, ccy, cash)); };
      for (const r of REGIONS) {
        if (o.hide.includes(r.id)) continue;
        body.push(section(r.n, t(r.pt, r.en), hs.length));
        rowsOf(r).forEach((x, i) => add(r.n * 10 + 1 + i, o.fut && x.fut ? `${x.name} FUT` : x.name, symOf(x), x.ccy, x.sym));
      }
      for (const { n, g } of moreGroups()) {
        body.push(section(n, t(g.name, g.name_en), hs.length));
        g.rows.forEach((x: any, i: number) => add(n * 10 + 1 + i, t(x.name, x.name_en), x.symbol, NO_CUR.has(g.id) ? "" : x.currency));
      }
      const s = v.body.scrollTop;
      fill(v.body, el("div", { class: "wei" },
        el("table", { class: `grid wei-tbl${narrow ? " narrow" : ""}` }, el("thead", {}, el("tr", {}, ...hs)), el("tbody", {}, ...body)),
        limited ? el("div", { class: "note" }, t("Sem token brapi: índices pelo Yahoo Finance; juros, moedas e commodities exigem o token (SOURCES).", "No brapi token: indices from Yahoo Finance; rates, currencies and commodities need the token (SOURCES).")) : null));
      v.body.scrollTop = s;
      const line = (region: string, name: string, sym: string, ccy: string, cash = "") => {
        const q = quotes.get(sym), h = hist.get(sym) ?? [], a = advMemo.get(cash)?.a;
        return [region, name, sym, q?.last, q?.chg, q?.pct, spanReturn(h, q?.last ?? null, o.span), avat(intra.get(sym) ?? [], o.win), volOf(h, 10), volOf(h, 30), ccy, a?.adv, a?.dcl];
      };
      v.setExport(() => ({ name: "mercados_mundiais",
        header: [t("Região", "Region"), t("Índice", "Index"), "symbol", t("Último", "Last"), t("Variação", "Net Chg"), "%1D", `%${o.span}`, "AVAT", "10D vol", "30D vol", t("Moeda", "Ccy"), t("Altas", "Adv"), t("Baixas", "Dcl")],
        rows: [...shownRows().map(({ r, x, sym }) => line(t(r.pt, r.en), x.name, sym, x.ccy, x.sym)),
               ...moreGroups().flatMap(({ g }) => g.rows.map((x: any) => line(t(g.name, g.name_en), t(x.name, x.name_en), x.symbol, x.currency)))] }));
    }
    let raf = 0;
    const later = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(() => { if (!v.signal.aborted) paint(); }); };

    /** The quotes: /api/wei, and Yahoo for what it does not carry. */
    async function fetchQuotes(): Promise<void> {
      let err: unknown = null;
      const wei = await api("/api/wei", { signal: v.signal }).catch((e) => { err = e; return null; });
      if (wei) {
        groups = wei.groups ?? [];
        limited = !!wei.limited;
        fetched = wei.fetched_at ?? null;
        for (const g of groups) for (const r of g.rows) if (r.last != null) quotes.set(r.symbol, { last: r.last, chg: r.chg ?? null, pct: r.pct ?? null, time: r.time ?? null });
      }
      const have = new Set<string>(groups.flatMap((g: any) => g.rows.filter((r: any) => r.last != null).map((r: any) => r.symbol as string)));
      const miss = shownRows().filter(({ x, sym }) => !have.has(sym) && !x.brapi).map((x) => x.sym);
      if (miss.length) {
        const d = await api(`/api/quotes?${qs({ ids: miss.map((s) => `${s}.YF`).join(",") })}`, { signal: v.signal, timeoutMs: 60_000 }).catch((e) => { err ??= e; return null; });
        for (const r of d?.rows ?? []) if (r.last != null) quotes.set(String(r.id).replace(/\.YF$/, ""), { last: r.last, chg: r.chg ?? null, pct: r.pct ?? null, time: r.time ?? r.date ?? null });
        fetched ??= d?.time ?? null;
      }
      source = [have.size ? "brapi" : "", miss.length ? "Yahoo Finance" : ""].filter(Boolean).join(" + ") || "—";
      if (!quotes.size && err) throw err;
    }
    /** History and intraday of the rows shown, a few at a time; the table fills in as they arrive. */
    async function fetchExtra(): Promise<void> {
      void breadth(shownRows().map(({ x }) => x.sym), v.signal).then(later);
      const syms = [...new Set([...shownRows().filter(({ x }) => !x.brapi).map((x) => x.sym), ...moreGroups().flatMap(({ g }) => g.rows.map((r: any) => r.symbol as string)), "^GSPC"])];
      await pool(syms, 4, async (s) => {
        if (v.signal.aborted) return;
        const [h, i] = await Promise.all([daily(s), o.movers || o.avat ? intraday5d(s, o.avat ? "1mo" : "5d") : Promise.resolve<IBar[]>([])]);
        if (h.length) hist.set(s, h);
        if (i.length) intra.set(s, i);
        later();
      });
      const cur = o.cur;
      const ccys = [...new Set(shownRows().map(({ x }) => x.ccy))].filter((c) => c !== cur);
      const pull = async (pair: string) => { if (!hist.get(pair)?.length) hist.set(pair, await daily(pair)); };
      if (cur !== "LCL") await pool(ccys, 3, async (c) => {
        if (v.signal.aborted) return;
        await pull(`${c}${cur}=X`);
        if (!hist.get(`${c}${cur}=X`)?.length && c !== "USD" && cur !== "USD") { await pull(`${c}USD=X`); await pull(`USD${cur}=X`); }
        later();
      });
    }
    numberKeys(v, (n) => {
      const s = numbered.get(n);
      if (s) { openChart(s); return true; }
      if (n === 97) { v.run("MOST"); return true; }
      const btn = n === 94 ? newsBtn : n === 95 || n === 96 ? setBtn : null;
      if (!btn) return false;
      setTimeout(() => btn.click());
      return true;
    });
    const tick = async (first: boolean, fresh = false) => {
      if (first) loading(v, "brapi / Yahoo Finance");
      if (fresh) { advMemo.clear(); intraMemo.clear(); dailyMemo.clear(); }
      try {
        await fetchQuotes();
        if (v.signal.aborted) return;
        paint();
        v.status({ source, ingested: fetched, base: t("atraso de minutos · nome = GP · número = DES", "minutes delay · name = GP · number = DES"), badge: "fresh", badgeText: "60 s" });
        const extras = fetchExtra().catch(() => undefined);
        if (!first) await extras;
      } catch (e) {
        if (first) showError(v, e);
        else if (!v.signal.aborted) v.status({ source, ingested: fetched, base: (e as Error).message, badge: "stale", badgeText: t("falha na atualização", "refresh failed") });
      }
    };
    await tick(true);
    v.every(60_000, () => tick(false));
    v.onDispose(() => cancelAnimationFrame(raf));
  },
});

// ------------------------------------------------------------------ MOST
const KINDS: [string, string, string][] = [["stock", "Ações", "Stocks"], ["fund", "Fundos (FII/ETF)", "Funds (REIT/ETF)"], ["bdr", "BDRs", "BDRs"]];
/** The list shown: all three side by side (default) or one at full width with the name column. */
const VIEWS: [string, string, string][] = [["all", "Todos", "All"], ["gainers", "Altas", "Gainers"], ["losers", "Baixas", "Losers"], ["active", "Mais negociados", "Most traded"]];
const VIEW_KEY = "pbb.most.view";

register({
  name: "MOST",
  title: ["Maiores altas, baixas e mais negociados", "Movers and most active"],
  aliases: ["MOV", "MRR"],
  tails: ["B3", "CRYPTO", "STOCK", "FUND", "BDR", "IBOV", "US", "CAN", "MEX", "UK", "GER", "FRA", "ITA", "ESP", "NLD", "SWI", "SWE", "JPN", "HKG", "CHN", "IND", "KOR", "TWN", "AUS",
    "SPX", "INDU", "NDX", "CCMP", "RTY", "MEXBOL", "UKX", "DAX", "CAC", "IBEX", "FTSEMIB", "OMX", "SMI", "AEX", "NKY", "HSI", "CSI300", "ASX200", "KOSPI", "SENSEX", "NIFTY"],
  usage: "MOST [B3|CRYPTO|US|UK|GER|FRA|JPN|HKG|…] [STOCK|FUND|BDR] [IBOV|SPX|NDX|INDU|DAX|UKX|NKY|…]",
  help: [
    "Maiores altas, maiores baixas e mais negociados do dia. B3: ranking da brapi (atraso ~15 min) só entre papéis líquidos — sem lotes fracionários (…F), com volume financeiro mínimo (ações R$ 5 mi, fundos R$ 1 mi, BDRs R$ 0,5 mi) e valor de mercado mínimo de R$ 300 mi para ações. IBOV restringe à carteira do Ibovespa. Cripto: top 100 da CoinGecko por valor de mercado, variação em 24 h. EUA e mais 17 bolsas: TradingView (atraso ~15 min), listagens primárias acima de um valor de mercado e de um volume financeiro mínimos em US$, ou só os membros de um índice (SPX, NDX, INDU, CCMP, RTY, DAX, UKX, NKY, HSI…). Clique no ticker para carregá-lo no grupo.",
    "Top gainers, top losers and most traded of the day. B3: brapi ranking (~15 min delay) among liquid names only — no fractional lots (…F), a minimum traded value (stocks R$ 5 mn, funds R$ 1 mn, BDRs R$ 0.5 mn) and a R$ 300 mn minimum market cap for stocks. IBOV restricts to the Ibovespa portfolio. Crypto: CoinGecko top 100 by market cap, 24 h change. US and 17 other exchanges: TradingView (~15 min delay), primary listings above a minimum market cap and traded value in US$, or only an index's members (SPX, NDX, INDU, CCMP, RTY, DAX, UKX, NKY, HSI…). Click a ticker to load it into the group.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const crypto = tails.includes("CRYPTO");
    const idxTail = tails.find((x) => x in IDX_TAILS) ?? null;
    const world = MOST_MARKETS.find((m) => m.tail === (idxTail ? IDX_TAILS[idxTail].tail : tails.find((x) => MOST_MARKETS.some((y) => y.tail === x)))) ?? null;
    const b3 = !crypto && !world;
    const kind = (["STOCK", "FUND", "BDR"].find((x) => tails.includes(x)) ?? "STOCK").toLowerCase();
    const ibov = tails.includes("IBOV");
    const subType = el("select", { class: "field sm", "aria-label": t("Subtipo", "Subtype") },
      ...["", ...({ stock: ["stock", "unit"], fund: ["fii", "etf"], bdr: ["bdr"] }[kind] ?? [])]
        .map((value) => el("option", { value }, value.toUpperCase() || t("Todos os subtipos", "All subtypes"))));
    const sector = el("select", { class: "field sm", "aria-label": t("Setor", "Sector") },
      el("option", { value: "" }, t("Todos os setores", "All sectors")));
    const sortBy = el("select", { class: "field sm", "aria-label": t("Ordenar lista de negociação", "Sort active list") },
      ...[["", t("Volume em R$", "Traded value")], ["volume", t("Quantidade", "Volume")],
        ["change", t("Variação", "Change")], ["marketCap", t("Valor de mercado", "Market cap")]].map(([value, label]) => el("option", { value }, label)));
    for (const control of [subType, sector, sortBy]) control.addEventListener("change", () => void paint(false));
    const go = (o: { crypto?: boolean; kind?: string; ibov?: boolean; tail?: string }) => {
      const c = o.crypto ?? crypto, k = o.kind ?? kind, i = o.ibov ?? ibov;
      if (o.tail) return v.retail([o.tail]);
      v.retail(c ? ["CRYPTO"] : [k.toUpperCase(), ...(i && k === "stock" ? ["IBOV"] : [])]);
    };
    // Segmented controls as on the reference (Active | Gainers | Losers …): the list shown (all three side by side, or
    // one at full width, kept per user), the market, the kind of security; Ibovespa is a toggle.
    let view = VIEWS.some(([k]) => k === load<string>(VIEW_KEY, "all")) ? load<string>(VIEW_KEY, "all") : "all";
    let last: any = null;
    const segBtn = (on: boolean, label: string, click: () => void, title?: string) =>
      el("button", { type: "button", class: on ? "on" : "", "aria-pressed": String(on), title, onclick: click }, label);
    const viewSeg = el("span", { class: "seg", role: "group", "aria-label": t("Lista exibida", "List shown") });
    const setView = (k: string) => {
      view = k;
      save(VIEW_KEY, k);
      paintViewSeg();
      if (last) draw(last);
    };
    const paintViewSeg = () => viewSeg.replaceChildren(...VIEWS.map(([k, pt, en]) => segBtn(view === k, t(pt, en), () => setView(k))));
    paintViewSeg();
    // WEI's crimson bar, then the segmented controls on one line.
    const ctl = el("div", { class: "fa-line most-ctl" }, viewSeg, el("span", { class: "tb-sep" }),
      el("span", { class: "seg", role: "group" }, segBtn(b3, "B3", () => go({ crypto: false })), segBtn(world?.tail === "US", t("EUA", "US"), () => go({ tail: "US" })), segBtn(crypto, t("Cripto", "Crypto"), () => go({ crypto: true }))),
      pickField(world && world.tail !== "US" ? t(world.pt, world.en) : t("Outros mercados", "Other markets"), () => MOST_MARKETS.filter((m) => m.tail !== "US").map((m) => ({ label: `${t(m.pt, m.en)} (${m.tail})`, checked: m === world, run: () => go({ tail: m.tail }) }))),
      ...(world ? [pickField(idxTail ? IDX_TAILS[idxTail].name : t("Todos os listados", "All listed"), () => [{ label: t("Todos os listados", "All listed"), checked: !idxTail, run: () => go({ tail: world.tail }) },
        ...Object.entries(IDX_TAILS).filter(([, x]) => x.tail === world.tail).map(([k, x], i) => ({ label: `${x.name} (${k})`, checked: k === idxTail, sep: i === 0, run: () => go({ tail: k }) }))])] : []),
      ...(!b3 ? [] : [
        el("span", { class: "seg", role: "group" }, ...KINDS.map(([k, pt, en]) => segBtn(kind === k, t(pt, en), () => go({ kind: k, ibov: false })))),
        subType, sector, sortBy,
        kind === "stock" ? el("button", { type: "button", class: `chip ${ibov ? "on" : ""}`, "aria-pressed": String(ibov), onclick: () => go({ ibov: !ibov }),
                                          title: t("Só papéis da carteira do Ibovespa", "Ibovespa members only") }, "Ibovespa") : null,
      ]));
    v.tool.replaceChildren(head(redBar({
      acts: [
        menuAct(95, t("Personalizar", "Custom"), () => VIEWS.map(([k, pt, en]) => ({ label: t(pt, en), checked: view === k, run: () => setView(k) }))),
        menuAct(96, t("Configurações", "Settings"), () => [
          { label: "B3", checked: b3, head: t("MERCADO", "MARKET"), run: () => go({ crypto: false }) }, { label: t("EUA", "US"), checked: world?.tail === "US", run: () => go({ tail: "US" }) },
          { label: t("Cripto", "Crypto"), checked: crypto, run: () => go({ crypto: true }) },
          { label: t("Só Ibovespa", "Ibovespa only"), checked: ibov, disabled: !b3 || kind !== "stock", sep: true, run: () => go({ ibov: !ibov }) },
          { label: t("Atualizar agora", "Refresh now"), sep: true, run: () => void paint(false) }]),
        actBtn(97, t("Índices mundiais | WEI", "World indices | WEI"), () => v.run("WEI")),
      ],
      right: [t("Maiores oscilações", "Most Active")],
    }), ctl));
    numberKeys(v, (n) => {
      const btn = n >= 95 && n <= 97 ? v.tool.querySelector<HTMLElement>(`.fa-bar [data-n="${n}"]`) : null;
      if (!btn) return false;
      setTimeout(() => btn.click());
      return true;
    });
    const draw = (d: any) => {
      const cur = d.currency === "USD" ? "US$" : "R$";
      const one = view !== "all";
      const cols = (main: "change_pct" | "traded"): Col<any>[] => [
        { key: "ticker", label: "Ticker", width: "96px", fmt: (x) => x.replace(/\.(CRYPTO|US|YF)$/, ""), title: (r) => r.name ?? undefined },
        ...(one ? [{ key: "name", label: t("Nome", "Name"), cls: () => "lbl", fmt: (x: any) => x ?? "—" } as Col<any>] : []),
        { key: "close", label: t("Último", "Last"), num: true, width: "78px", fmt: (x) => num(x, x < 1 ? 4 : 2), title: (r) => r.currency ?? undefined },
        ...(one && world ? [{ key: "currency", label: t("Moeda", "Ccy"), width: "48px", fmt: (x: any) => x ?? "—" } as Col<any>, { key: "market_cap", label: t("Valor merc. US$", "Mkt cap US$"), num: true, width: "96px", fmt: (x: any) => (x == null ? "—" : big(x)) } as Col<any>] : []),
        { key: "change_pct", label: "%", num: true, width: "64px", heat: main === "change_pct", fmt: (x) => signed(x), cls: (x) => (main === "change_pct" ? "" : signClass(x)) },
        ...(b3 && main === "traded" && sortBy.value === "volume" ? [
          { key: "volume", label: t("Quantidade", "Volume"), num: true, fmt: (x: number) => big(x) } as Col<any>] : []),
        ...(b3 && main === "traded" && sortBy.value === "marketCap" ? [
          { key: "market_cap", label: t("Val. mercado", "Market cap"), num: true, fmt: (x: number) => big(x) } as Col<any>] : []),
        { key: "traded", label: t(`Vol. ${cur}`, `Value ${cur}`), num: true, width: one ? "110px" : undefined, fmt: (x) => (x == null ? "—" : big(x)) },
      ];
      const block = (title: string, rows: any[], main: "change_pct" | "traded") => el("div", {},
        el("div", { class: "sect" }, title),
        rows.length ? table(rows, cols(main), { fit: true, numbered: true, onRow: (r) => v.link(r.ticker) }) : el("div", { class: "empty" }, "—"));
      const blocks: Record<string, () => HTMLElement> = {
        gainers: () => block(t("Maiores altas", "Top gainers"), d.gainers, "change_pct"),
        losers: () => block(t("Maiores baixas", "Top losers"), d.losers, "change_pct"),
        active: () => block(sortBy.value ? sortBy.selectedOptions[0].text : t("Mais negociados", "Most traded"), d.active, "traded"),
      };
      const s = v.body.scrollTop;
      fill(v.body, one ? blocks[view]() : el("div", { class: "cols" }, blocks.gainers(), blocks.losers(), blocks.active()),
        el("div", { class: "note" }, world ? (d.index
            ? t(`${d.universe} de ${d.listed} membros do ${d.index_name} com negócio hoje.`, `${d.universe} of ${d.listed} ${d.index_name} members traded today.`)
            : t(`${d.universe} listagens primárias (${t(world.pt, world.en)}) com valor de mercado ≥ US$ ${big(d.filter.min_mcap)} e volume ≥ US$ ${big(d.filter.min_traded)}; preço na moeda local.`,
                `${d.universe} primary listings (${t(world.pt, world.en)}) with market cap ≥ US$ ${big(d.filter.min_mcap)} and value ≥ US$ ${big(d.filter.min_traded)}; price in local currency.`)) : crypto
          ? t("Variação em 24 h entre as 100 maiores criptos por valor de mercado.", "24 h change among the 100 largest coins by market cap.")
          : t(`${d.universe} papéis líquidos de ${d.listed} listados (volume ≥ R$ ${big(d.filter.min_traded)}${d.filter.min_mcap ? `, valor de mercado ≥ R$ ${big(d.filter.min_mcap)}` : ""}).`,
              `${d.universe} liquid names out of ${d.listed} listed (traded ≥ R$ ${big(d.filter.min_traded)}${d.filter.min_mcap ? `, market cap ≥ R$ ${big(d.filter.min_mcap)}` : ""}).`)));
      v.body.scrollTop = s;
      v.setExport(() => tableExport("movers", [...d.gainers, ...d.losers, ...d.active], cols("change_pct").filter((c) => c.key !== "name")));
    };
    let request = 0;
    const paint = async (first: boolean) => {
      const current = ++request;
      if (first) loading(v, crypto ? "CoinGecko" : world ? "TradingView" : "brapi");
      try {
        const d = await api(`/api/movers?${qs({ market: crypto ? "CRYPTO" : world?.id ?? "B3", type: b3 ? kind : undefined,
          subType: b3 ? subType.value || undefined : undefined, sector: b3 ? sector.value || undefined : undefined,
          sortBy: b3 ? sortBy.value || undefined : undefined, universe: world ? (idxTail ? IDX_TAILS[idxTail].sym : undefined) : ibov ? "IBOV" : undefined })}`, { signal: v.signal });
        if (current !== request || v.signal.aborted) return;
        if (b3 && sector.options.length === 1) {
          for (const value of d.sectors ?? []) sector.append(el("option", { value }, value));
        }
        last = d;
        draw(d);
        v.status({ source: d.source, ingested: d.as_of, base: t("clique = carregar no grupo", "click = load into group"), badge: d.stale ? "stale" : "fresh", badgeText: d.stale ? "cache" : "3 min" });
      } catch (e) {
        if (current !== request || v.signal.aborted) return;
        if (first) showError(v, e);
        else v.status({ source: last?.source ?? "—", ingested: last?.as_of, base: (e as Error).message, badge: "stale", badgeText: t("falha na atualização", "refresh failed") });
      }
    };
    await paint(true);
    v.every(180_000, () => paint(false));
  },
});
