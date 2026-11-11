// BRDTH — B3 market breadth (worker: breadth.py, GET /api/breadth). For IBOV / IBrA / SMLL (any B3 index of MEMB, a
// B3 sector inside it, or a W list): the header strip with today's readings and the signal flags, then one chart of
// stacked panes on a shared time axis under the index (Ibovespa + equal-weight members): A/D line, McClellan
// oscillator and summation index, % above the 20/50/200-day averages, net new highs/lows, TRIN and up/down volume,
// the Zweig thrust EMA, % of members up over 1M/3M. Tab 2 is the member table (click loads the stock into the
// group), tab 3 the definitions. Every choice is a tail token, so the panel keeps it:
//   BRDTH [IBOV|IBRA|SMLL|<index>|@<W list>|<tickers…>] [FIN|MAT|OIL|…] [6M|1Y|2Y|3Y]
import "./breadth.css";
import { createSeriesMarkers, HistogramSeries, LineSeries, type ISeriesApi, type SeriesType, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, signClass, t } from "../format";
import type { MenuItem } from "../menus";
import { actBtn, head, kvStrip, menuAct, numberKeys, pageTabs, redBar, subsRow } from "../screen";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { onThemeChange, seriesColors } from "../design/theme";
import { cssVar, makeChart } from "./charts";
import { watchListTickers } from "./launchpad";

// ---------------------------------------------------------------- tails

const INDEXES = ["IBOV", "IBRA", "SMLL", "IBXX", "IBXL", "MLCX", "IDIV", "IVBX", "IGCX", "IGCT", "IGNM", "ITAG", "ICO2", "ISEE",
  "IFNC", "IMAT", "INDX", "ICON", "IEEX", "UTIL", "IMOB", "IFIX", "AGFS", "BDRX"];
const INDEX_ALIASES: Record<string, string> = { IBOVESPA: "IBOV", IBRX: "IBXX", IBRX100: "IBXX", IBRX50: "IBXL", SMALL: "SMLL", SMALLCAP: "SMLL" };
const MENU_INDEXES: [code: string, pt: string, en: string][] = [
  ["IBOV", "Ibovespa", "Ibovespa"], ["IBRA", "IBrA (Brasil Amplo)", "IBrA (Brazil Broad)"], ["SMLL", "Small Cap", "Small Cap"],
  ["IBXX", "IBrX 100", "IBrX 100"], ["IBXL", "IBrX 50", "IBrX 50"], ["MLCX", "MidLarge Cap", "MidLarge Cap"], ["IDIV", "Dividendos", "Dividends"],
  ["IFNC", "Financeiro", "Financials"], ["IMAT", "Materiais Básicos", "Basic Materials"], ["INDX", "Industrial", "Industrials"],
  ["ICON", "Consumo", "Consumer"], ["IEEX", "Energia Elétrica", "Electric Utilities"], ["UTIL", "Utilidade Pública", "Utilities"],
  ["IMOB", "Imobiliário", "Real Estate"],
];
const SECTORS = ["OIL", "MAT", "FIN", "UTL", "IND", "NCY", "CYC", "HEA", "TEC", "COM", "OTH"];
const PERIODS: [tail: string, months: number][] = [["6M", 6], ["1Y", 12], ["2Y", 24], ["3Y", 36]];
const B3 = /^[A-Z]{4}\d{1,2}[A-Z]?$/;

interface Parsed { index: string; list: string | null; tickers: string[]; sector: string | null; period: string }

function parseTails(tails: string[]): Parsed {
  const tk = tails.map((x) => x.toUpperCase());
  const period = PERIODS.find(([p]) => tk.includes(p))?.[0] ?? "1Y";
  const sector = tk.find((x) => SECTORS.includes(x)) ?? null;
  const at = tails.find((x) => x.startsWith("@"));
  if (at) return { index: "", list: at.slice(1), tickers: watchListTickers(at.slice(1)), sector: null, period };
  const typed = tk.filter((x) => B3.test(x));
  if (typed.length) return { index: "", list: null, tickers: typed, sector: null, period };
  const index = tk.map((x) => INDEX_ALIASES[x] ?? x).find((x) => INDEXES.includes(x)) ?? "IBOV";
  return { index, list: null, tickers: [], sector, period };
}

const toTails = (p: Parsed) => [
  ...(p.list != null ? [`@${p.list}`] : p.tickers.length ? p.tickers : [p.index]),
  ...(p.sector && p.list == null && !p.tickers.length ? [p.sector] : []), p.period];

// ---------------------------------------------------------------- formatting

type N = number | null | undefined;
const f0 = (x: N) => (x == null ? "—" : num(x, 0));
const f2 = (x: N) => (x == null ? "—" : num(x, 2));
const sg = (x: N, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, d)}`);
const pc = (x: N, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x * 100, d)}%`);
const updn = (x: N) => (x == null ? "" : x > 0 ? "scr-up" : x < 0 ? "scr-down" : "");

// The UI keeps the last answer per query for a minute: switching period or tab re-renders without a new request.
const memo = new Map<string, { at: number; d: any }>();
async function fetchBreadth(p: Parsed, v: View, refresh = false): Promise<any> {
  const q = qs({ universe: p.tickers.length ? undefined : p.index, tickers: p.tickers.length ? p.tickers.join(",") : undefined,
                 sector: p.sector?.toLowerCase() ?? undefined, refresh: refresh ? 1 : undefined });
  const hit = memo.get(q.replace(/&?refresh=1/, ""));
  if (!refresh && hit && Date.now() - hit.at < 60_000) return hit.d;
  const d = await api(`/api/breadth?${q}`, { signal: v.signal, timeoutMs: 240_000 });
  memo.set(q.replace(/&?refresh=1/, ""), { at: Date.now(), d });
  return d;
}

// ---------------------------------------------------------------- chart

interface Line { name: string; key: string; color: () => string; kind?: "line" | "hist" | "dash"; scale?: "left" | "right"; fmt?: (x: number) => string }
interface Pane { id: string; pt: string; en: string; lines: Line[]; levels?: number[]; stretch?: number }

// Chart colours come from the tokens (lightweight-charts needs resolved values, read when the chart is built; the page
// is rebuilt on a theme change).
const C = {
  main: () => cssVar("--chart-line"),
  amber: () => seriesColors()[1],
  cyan: () => seriesColors()[5],
  blue: () => cssVar("--chart-ma50"),
  up: () => cssVar("--up"),
  down: () => cssVar("--down"),
  grey: () => cssVar("--text-muted"),
  violet: () => seriesColors()[3],
};

const PANES: Pane[] = [
  { id: "ix", pt: "Índice", en: "Index", stretch: 2.2, lines: [
    { name: "Ibovespa", key: "index", color: C.main, fmt: (x) => num(x, 0) },
    { name: "EW", key: "ew", color: C.amber, kind: "dash", scale: "left", fmt: (x) => num(x, 1) }] },
  { id: "ad", pt: "Linha A/D", en: "A/D line", lines: [
    { name: "A/D", key: "ad_line", color: C.amber, fmt: (x) => num(x, 0) },
    { name: t("Líq.", "Net"), key: "net", color: C.grey, kind: "hist", scale: "left", fmt: (x) => num(x, 0) }] },
  { id: "mcc", pt: "McClellan", en: "McClellan", levels: [0], lines: [
    { name: "Osc", key: "mcc_osc", color: C.up, kind: "hist", fmt: (x) => num(x, 0) },
    { name: t("Soma", "Sum"), key: "mcc_sum", color: C.cyan, scale: "left", fmt: (x) => num(x, 0) }] },
  { id: "ma", pt: "% acima da média", en: "% above average", levels: [20, 50, 80], lines: [
    { name: "MM20", key: "above20", color: C.cyan, fmt: (x) => num(x, 0) },
    { name: "MM50", key: "above50", color: C.amber, fmt: (x) => num(x, 0) },
    { name: "MM200", key: "above200", color: C.main, fmt: (x) => num(x, 0) }] },
  { id: "hl", pt: "Novas máximas − mínimas", en: "New highs − lows", levels: [0], lines: [
    { name: "52s", key: "net52", color: C.up, kind: "hist", fmt: (x) => num(x, 0) },
    { name: "20d", key: "net20", color: C.cyan, fmt: (x) => num(x, 0) }] },
  { id: "trin", pt: "TRIN (Arms) · vol. alta/baixa", en: "TRIN (Arms) · up/down vol", levels: [1], lines: [
    { name: "TRIN10", key: "trin10", color: C.amber, fmt: (x) => num(x, 2) },
    { name: "TRIN", key: "trin", color: C.grey, kind: "dash", fmt: (x) => num(x, 2) }] },
  { id: "zw", pt: "Thrust de Zweig (MME10 A/(A+D))", en: "Zweig thrust (EMA10 A/(A+D))", levels: [0.4, 0.615], lines: [
    { name: "EMA10", key: "thrust_ema", color: C.violet, fmt: (x) => num(x, 3) }] },
  { id: "pos", pt: "% com retorno positivo", en: "% with positive return", levels: [50], lines: [
    { name: "1M", key: "pos1m", color: C.cyan, fmt: (x) => num(x, 0) },
    { name: "3M", key: "pos3m", color: C.amber, fmt: (x) => num(x, 0) }] },
];

const PANE_KEY = "pbb.brdth.panes";
function shownPanes(): Set<string> {
  try {
    const raw = localStorage.getItem(PANE_KEY);
    if (raw) return new Set(JSON.parse(raw) as string[]);
  } catch { /* storage off */ }
  return new Set(PANES.map((p) => p.id));
}
function saveShown(s: Set<string>) {
  try { localStorage.setItem(PANE_KEY, JSON.stringify([...s])); } catch { /* storage off */ }
}

/** Series values over the period: [dates, {key: values}], A/D line and EW index rebased at the period start. */
function slice(d: any, months: number) {
  const last = d.dates.at(-1);
  if (!last) return { dates: [] as string[], cols: {} as Record<string, N[]> };
  const cut = new Date(`${last}T12:00:00`);
  cut.setMonth(cut.getMonth() - months);
  const from = cut.toISOString().slice(0, 10);
  const i0 = Math.max(0, d.dates.findIndex((x: string) => x >= from));
  const cols: Record<string, N[]> = {};
  for (const [k, xs] of Object.entries(d.series as Record<string, N[]>)) cols[k] = xs.slice(i0);
  cols.index = d.index.values.slice(i0);
  cols.ew = d.ew.slice(i0);
  const base = (xs: N[], mult: boolean) => {
    const b = xs.find((x) => x != null);
    return b == null ? xs : xs.map((x) => (x == null ? null : mult ? (x / b) * 100 : x - b));
  };
  cols.ad_line = base(cols.ad_line, false);
  cols.ew = base(cols.ew, true);
  return { dates: d.dates.slice(i0) as string[], cols };
}

function chartPage(v: View, d: any, months: number): HTMLElement {
  const shown = shownPanes();
  const panes = PANES.filter((p) => shown.has(p.id));
  const { dates, cols } = slice(d, months);
  const box = el("div", { class: "brd-chart" });
  const labels = el("div", { class: "brd-labels" });
  const wrap = el("div", { class: "brd-chartwrap" }, box, labels);
  const chips = el("div", { class: "brd-panes" }, el("span", { class: "brd-k" }, t("Painéis", "Panes")),
    ...PANES.map((p) => el("button", { class: `chip${shown.has(p.id) ? " on" : ""}`, title: t(p.pt, p.en),
      onclick: () => {
        if (shown.has(p.id)) { if (shown.size > 1) shown.delete(p.id); } else shown.add(p.id);
        saveShown(shown);
        page.replaceWith(chartPage(v, d, months));
      } }, t(p.pt, p.en).split(" (")[0])));
  const page = el("div", { class: "brd-cpage" }, chips, wrap);
  const stop = onThemeChange(() => { if (page.isConnected) page.replaceWith(chartPage(v, d, months)); });
  v.onDispose(stop);
  if (!dates.length) {
    wrap.replaceChildren(el("div", { class: "note" }, t("Sem sessões no período.", "No sessions in the period.")));
    return page;
  }
  // Height: the price pane plus ~120 px per indicator pane; the page scrolls when the panel is shorter.
  wrap.style.height = `${Math.max(360, 230 + 118 * (panes.length - 1))}px`;
  requestAnimationFrame(() => {
    if (!box.isConnected) return;
    const chart = makeChart(v, box);
    chart.applyOptions({ leftPriceScale: { visible: false, borderColor: cssVar("--border") }, rightPriceScale: { minimumWidth: 64 } });
    const made: { pane: number; line: Line; s: ISeriesApi<SeriesType>; vals: N[] }[] = [];
    panes.forEach((p, pi) => {
      for (const ln of p.lines) {
        const vals = cols[ln.key] ?? [];
        const fmt = ln.fmt ?? ((x: number) => num(x, 2));
        const opts = { color: ln.color(), priceLineVisible: false, lastValueVisible: ln.scale !== "left", title: "",
                       priceScaleId: ln.scale === "left" ? `l-${p.id}` : "right",
                       priceFormat: { type: "custom" as const, formatter: fmt, minMove: 0.001 } };
        const s = ln.kind === "hist"
          ? chart.addSeries(HistogramSeries, opts, pi)
          : chart.addSeries(LineSeries, { ...opts, lineWidth: ln.kind === "dash" ? 1 : (pi === 0 ? 2 : 1) as any, lineStyle: ln.kind === "dash" ? 2 : 0,
                                          crosshairMarkerVisible: false }, pi);
        const pts = dates.flatMap((x, i) => {
          const y = vals[i];
          if (y == null) return [];
          return ln.kind === "hist" ? [{ time: x as Time, value: y, color: y >= 0 ? C.up() : C.down() }] : [{ time: x as Time, value: y }];
        });
        s.setData(pts as any);
        if (ln.scale === "left") {
          try { chart.priceScale(`l-${p.id}`, pi).applyOptions({ visible: false, scaleMargins: { top: 0.15, bottom: 0.1 } }); } catch { /* old pane */ }
        }
        made.push({ pane: pi, line: ln, s, vals });
      }
      const first = made.find((m) => m.pane === pi && m.line.scale !== "left");
      for (const lv of p.levels ?? []) first?.s.createPriceLine({ price: lv, color: C.grey(), lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: "" });
    });
    // Zweig thrust days: arrows on the index line and on the thrust EMA.
    const thrust = (d.thrust_days as string[]).filter((x) => x >= dates[0]);
    for (const m of made.filter((m) => m.line.key === "index" || m.line.key === "thrust_ema")) {
      createSeriesMarkers(m.s, thrust.map((x) => ({ time: x as Time, position: "belowBar" as const, color: C.violet(), shape: "arrowUp" as const,
                                                    text: m.line.key === "index" ? "Zweig" : "" })));
    }
    const ps = chart.panes();
    panes.forEach((p, i) => ps[i]?.setStretchFactor(p.stretch ?? 1));
    chart.timeScale().fitContent();
    // Pane titles with the values under the crosshair (the last session's otherwise).
    const heads = panes.map((p, pi) => {
      const items = made.filter((m) => m.pane === pi);
      const vals = items.map((m) => el("b", { style: { color: m.line.color() } }));
      const node = el("div", { class: "brd-lab" }, el("span", { class: "brd-lt" }, t(p.pt, p.en)),
        ...items.flatMap((m, j) => [el("span", { class: "brd-ln" }, m.line.name), vals[j]]));
      return { node, items, vals };
    });
    labels.replaceChildren(...heads.map((h) => h.node));
    const show = (i: number) => heads.forEach((h) => h.items.forEach((m, j) => {
      const x = m.vals[i];
      h.vals[j].textContent = x == null ? "—" : (m.line.fmt ?? ((y: number) => num(y, 2)))(x);
    }));
    show(dates.length - 1);
    chart.subscribeCrosshairMove((prm) => {
      const i = prm.time ? dates.indexOf(String(prm.time)) : -1;
      show(i >= 0 ? i : dates.length - 1);
    });
    const place = () => {
      let y = 0;
      chart.panes().forEach((p, i) => { if (heads[i]) heads[i].node.style.top = `${y + 2}px`; y += p.getHeight() + 1; });
    };
    const ro = new ResizeObserver(() => requestAnimationFrame(place));
    ro.observe(box);
    v.onDispose(() => ro.disconnect());
    requestAnimationFrame(place);
  });
  return page;
}

// ---------------------------------------------------------------- members

function membersPage(v: View, d: any): HTMLElement {
  const flags = (r: any) => [r.nh52 ? "H52" : "", r.nl52 ? "L52" : "", !r.nh52 && r.nh20 ? "H20" : "", !r.nl52 && r.nl20 ? "L20" : ""].filter(Boolean).join(" ");
  const rows = (d.members as any[]).map((r) => ({ ...r, flags: flags(r) }));
  const cols: Col<any>[] = [
    { key: "ticker", label: "Ticker" },
    { key: "name", label: t("Nome", "Name"), fmt: (x) => el("span", { class: "brd-name" }, x ?? "") },
    { key: "sector", label: t("Setor", "Sector"), fmt: (x, r) => (x ? t(x, r.sector_en ?? x) : "") },
    { key: "weight", label: t("Peso", "Weight"), num: true, fmt: (x) => (x == null ? "" : `${num(x * 100, 2)}%`) },
    { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => f2(x) },
    { key: "r1d", label: "1D", num: true, heat: true, fmt: (x) => pc(x, 2) },
    { key: "r1m", label: "1M", num: true, heat: true, fmt: (x) => pc(x) },
    { key: "r3m", label: "3M", num: true, heat: true, fmt: (x) => pc(x) },
    { key: "d50", label: t("vs MM50", "vs 50d"), num: true, cls: (x) => signClass(x), fmt: (x) => pc(x),
      headTitle: t("Fechamento ÷ média de 50 pregões − 1", "Close ÷ 50-session average − 1") },
    { key: "d200", label: t("vs MM200", "vs 200d"), num: true, cls: (x) => signClass(x), fmt: (x) => pc(x),
      headTitle: t("Fechamento ÷ média de 200 pregões − 1", "Close ÷ 200-session average − 1") },
    { key: "from_hi", label: t("da máx. 52s", "from 52w hi"), num: true, fmt: (x) => pc(x) },
    { key: "from_lo", label: t("da mín. 52s", "from 52w lo"), num: true, fmt: (x) => pc(x) },
    { key: "flags", label: t("Sinal", "Flag"), cls: (x) => (/H/.test(x) ? "scr-up" : /L/.test(x) ? "scr-down" : ""),
      headTitle: t("H52/L52: nova máxima/mínima de 52 semanas hoje (fechamento); H20/L20: de 20 pregões",
                   "H52/L52: new 52-week high/low today (close); H20/L20: 20-session") },
    { key: "date", label: t("Data", "Date"), fmt: (x) => (x ? date(x) : "—") },
    { key: "bars", label: t("Pregões", "Sessions"), num: true, fmt: (x) => f0(x), headTitle: t("Pregões de histórico guardados", "Stored sessions of history") },
  ];
  return el("div", { class: "brd-mpage" },
    table(rows, cols, { sortable: true, numbered: true, onRow: (r) => v.link(r.ticker), sec: (r) => r.ticker, fit: false }));
}

function defsPage(d: any): HTMLElement {
  return el("div", { class: "brd-defs" },
    el("div", { class: "brd-dh" }, t("Definições", "Definitions")),
    el("p", {}, t(d.definitions.pt, d.definitions.en)),
    el("div", { class: "brd-dh" }, t("Notas", "Notes")),
    ...(d.notes as { pt: string; en: string }[]).map((n) => el("p", {}, t(n.pt, n.en))),
    el("div", { class: "brd-dh" }, t("Dados", "Data")),
    el("p", {}, `${d.source}. ${t("Histórico", "History")}: ${d.history.sessions} ${t("pregões desde", "sessions since")} ${date(d.history.from)}. `
      + t(`Última atualização: ${d.fetch.requests} requisição(ões) brapi (${d.fetch.incremental} incrementais, ${d.fetch.bootstrap} históricos completos).`,
          `Last refresh: ${d.fetch.requests} brapi request(s) (${d.fetch.incremental} incremental, ${d.fetch.bootstrap} full histories).`)),
    d.errors?.length ? el("p", { class: "brd-err" }, d.errors.join(" · ")) : null);
}

// ---------------------------------------------------------------- header

function strip(d: any) {
  const s = d.snapshot ?? {};
  const n = s.now ?? {}, w = s.wk ?? {};
  const delta = (k: string) => (n[k] != null && w[k] != null ? ` (${sg(n[k] - w[k], 0)})` : "");
  return kvStrip([
    [t("Data", "Date"), `${date(d.asof)}${d.partial ? t(" parcial", " partial") : ""}`],
    ["A/D/=", n.adv == null ? "—" : `${n.adv}/${n.dec}/${n.unch}`, updn(n.net)],
    [t("Líq.", "Net"), sg(n.net, 0), updn(n.net)],
    ["McClellan", sg(n.mcc_osc, 1), updn(n.mcc_osc)],
    [t("Soma", "Sum"), f0(n.mcc_sum), updn(n.mcc_sum)],
    ["%>MM20", `${f0(n.above20)}${delta("above20")}`],
    ["%>MM50", `${f0(n.above50)}${delta("above50")}`],
    ["%>MM200", `${f0(n.above200)}${delta("above200")}`],
    [t("Máx/Mín 52s", "52w Hi/Lo"), n.nh52 == null ? "—" : `${n.nh52}/${n.nl52}`, updn(n.net52)],
    [t("Máx/Mín 20d", "20d Hi/Lo"), n.nh20 == null ? "—" : `${n.nh20}/${n.nl20}`, updn(n.net20)],
    ["TRIN", f2(n.trin), n.trin == null ? "" : n.trin > 1 ? "scr-down" : "scr-up"],
    ["TRIN10", f2(n.trin10)],
    [t("Vol↑/↓", "Vol↑/↓"), f2(n.vol_ratio), n.vol_ratio == null ? "" : n.vol_ratio >= 1 ? "scr-up" : "scr-down"],
    ["Zweig", n.thrust_ema == null ? "—" : num(n.thrust_ema, 3)],
    ["%1M+", f0(n.pos1m)],
    ["%3M+", f0(n.pos3m)],
  ], t("Variação em 5 pregões entre parênteses", "5-session change in brackets"));
}

function flagsLine(d: any) {
  const sig = d.signals as { id: string; tone: string; pt: string; en: string }[];
  return el("div", { class: "brd-flags" },
    el("span", { class: "brd-k" }, t("Sinais", "Signals")),
    ...(sig.length ? sig.map((s) => el("span", { class: `brd-flag ${s.tone}` }, t(s.pt, s.en)))
      : [el("span", { class: "brd-none" }, t("nenhum sinal de amplitude hoje", "no breadth signal today"))]));
}

// ---------------------------------------------------------------- function

register({
  name: "BRDTH",
  title: ["Amplitude de mercado (B3)", "Market breadth (B3)"],
  aliases: ["BRD", "BREADTH", "AMPL"],
  tails: [...INDEXES, ...SECTORS, ...PERIODS.map(([p]) => p)],
  usage: "BRDTH [IBOV|IBRA|SMLL|<índice>|@<lista W>|<tickers…>] [FIN|MAT|OIL|UTL|IND|NCY|CYC|HEA|TEC|COM] [6M|1Y|2Y|3Y]",
  examples: ["BRDTH", "BRDTH IBRA 2Y", "BRDTH SMLL", "BRDTH IBOV FIN", "BRDTH @CARTEIRA"],
  help: [
    "Amplitude de mercado da B3 a partir dos preços diários de cada membro: altas/baixas/estáveis e linha A/D (soma acumulada de altas − baixas); "
    + "oscilador McClellan (MME19 − MME39 de (A−D)/(A+D)×1000) e índice de soma (soma acumulada do oscilador); % de membros acima das médias de 20, 50 e 200 pregões; "
    + "novas máximas e mínimas de 52 semanas e de 20 pregões (pelo fechamento) e o saldo; razão de volume alta/baixa (valor negociado das altas ÷ das baixas) e TRIN/Arms "
    + "((A/D) ÷ (vol. alta/vol. baixa): acima de 1 = pressão vendedora; média de 10 dias acima de 1,5 = sobrevenda); thrust de Zweig (MME10 de A/(A+D) passa de "
    + "menos de 0,40 para mais de 0,615 em até 10 pregões — sinal raro de início de alta); % de membros com retorno positivo em 1 e 3 meses. "
    + "O cabeçalho traz as leituras do último pregão (variação de 5 pregões entre parênteses) e os sinais (thrust, cruzamento do McClellan, lavagem abaixo da MM200, "
    + "divergência entre índice e linha A/D). Os gráficos empilham os indicadores sob o Ibovespa e o índice equal-weight dos membros, no mesmo eixo de tempo; 6M/1Y/2Y/3Y "
    + "escolhem o período (11–14 <GO>), os botões de painel escondem/mostram cada indicador. Aba 2: membros (último, 1D, 1M, 3M, distância às MM50/MM200, distância à "
    + "máxima/mínima de 52 semanas, sinais H52/L52) — clique carrega o ativo no grupo. Universo: IBOV (padrão), IBRA, SMLL ou outro índice da B3 (setoriais incluídos), "
    + "um setor dentro do índice (FIN, MAT, OIL, UTL, IND, NCY, CYC, HEA, TEC, COM) ou uma lista do W (@LISTA). Membros = carteira atual da B3: aplicada ao passado, "
    + "tem viés de sobrevivência. Dados: brapi (histórico de 5 anos baixado uma vez em lotes de 20; depois uma requisição a cada 20 membros, no máximo a cada 15 min com "
    + "o pregão aberto e uma vez após o fechamento) e COTAHIST importado. 98 <GO> força a atualização.",
    "B3 market breadth from each member's daily prices: advancers/decliners/unchanged and the A/D line (running sum of advancers − decliners); "
    + "McClellan oscillator (EMA19 − EMA39 of (A−D)/(A+D)×1000) and summation index (running sum of the oscillator); % of members above their 20-, 50- and 200-session averages; "
    + "new 52-week and 20-session highs and lows (closing basis) and their net; up/down volume ratio (traded value of advancers ÷ decliners) and TRIN/Arms "
    + "((A/D) ÷ (up vol/down vol): above 1 = selling pressure; a 10-day average above 1.5 = oversold); Zweig breadth thrust (EMA10 of A/(A+D) goes from below 0.40 to "
    + "above 0.615 within 10 sessions — a rare start-of-rally signal); % of members with a positive 1- and 3-month return. "
    + "The header shows the last session's readings (5-session change in brackets) and the signals (thrust, McClellan zero cross, washout below the 200-day average, "
    + "index vs A/D line divergence). The charts stack the indicators under the Ibovespa and the members' equal-weight index on one time axis; 6M/1Y/2Y/3Y pick the "
    + "period (11–14 <GO>), the pane buttons hide/show each indicator. Tab 2: members (last, 1D, 1M, 3M, distance to the 50/200-day averages, distance to the 52-week "
    + "high/low, H52/L52 flags) — click loads the stock into the group. Universe: IBOV (default), IBRA, SMLL or another B3 index (sector indices too), a sector inside the "
    + "index (FIN, MAT, OIL, UTL, IND, NCY, CYC, HEA, TEC, COM) or a W list (@LIST). Members = B3's current portfolio: applied to the past it carries survivorship bias. "
    + "Data: brapi (a 5-year history downloaded once in batches of 20; then one request per 20 members, at most every 15 min while B3 is open and once after the close) "
    + "and imported COTAHIST. 98 <GO> forces a refresh.",
  ],
  async render(v) {
    const p = parseTails(v.ctx.tails);
    const go = (q: Partial<Parsed>) => v.retail(toTails({ ...p, ...q }));
    const months = PERIODS.find(([x]) => x === p.period)![1];
    if (p.list != null && !p.tickers.length) {
      fill(v.body, el("div", { class: "note" }, t(`Lista @${p.list} vazia ou inexistente no W.`, `List @${p.list} is empty or not in W.`)));
      return;
    }
    const title = p.list != null ? `@${p.list}` : p.tickers.length ? p.tickers.slice(0, 4).join(" ") + (p.tickers.length > 4 ? "…" : "") : p.index;
    let refreshNow = false;
    const uniItems = (): MenuItem[] => MENU_INDEXES.map(([c, pt, en]) => ({ label: `${c} — ${t(pt, en)}`, checked: !p.tickers.length && p.index === c,
                                                                             run: () => go({ index: c, list: null, tickers: [], sector: null }) }));
    let sectors: { id: string; pt: string; en: string }[] = [];
    const secItems = (): MenuItem[] => [
      { label: t("Todos os setores", "All sectors"), run: () => go({ sector: null }) },
      ...sectors.filter((s) => SECTORS.includes(s.id.toUpperCase())).map((s) => ({ label: t(s.pt, s.en), run: () => go({ sector: s.id.toUpperCase() }) })),
    ];
    const bUni = menuAct(96, t("Universo", "Universe"), uniItems);
    const bSec = menuAct(97, t("Setor", "Sector"), secItems);
    const bRef = actBtn(98, t("Atualizar", "Refresh"), () => { refreshNow = true; void paint(); });
    const right = el("span", {}, t(`Amplitude de mercado — ${title}`, `Market breadth — ${title}`));
    const subs = subsRow(PERIODS.map(([x], i) => ({ label: x, n: 11 + i, on: x === p.period, run: () => go({ period: x }) })));
    const hdr = el("div", { class: "brd-hdr" });
    v.tool.replaceChildren(head(redBar({ acts: [bUni, bSec, bRef], right: [right] }), subs, hdr));
    numberKeys(v, (n) => {
      if (n >= 11 && n <= 10 + PERIODS.length) { go({ period: PERIODS[n - 11][0] }); return true; }
      if (n === 96) { bUni.click(); return true; }
      if (n === 97) { bSec.click(); return true; }
      if (n === 98) { bRef.click(); return true; }
      return false;
    });
    const paint = async () => {
      const refresh = refreshNow;
      refreshNow = false;
      loading(v, t("B3 carteira do dia · brapi (preços diários)", "B3 portfolio of the day · brapi (daily prices)"));
      try {
        const d = await fetchBreadth(p, v, refresh);
        sectors = d.universe.sectors ?? [];
        if (d.universe.kind === "sector") right.textContent = t(`Amplitude de mercado — ${d.universe.code} · ${d.universe.sector_name}`,
                                                                 `Market breadth — ${d.universe.code} · ${d.universe.sector_name_en}`);
        else if (d.universe.kind === "index") right.textContent = t(`Amplitude de mercado — ${d.universe.name}`, `Market breadth — ${d.universe.name}`);
        hdr.replaceChildren(strip(d), flagsLine(d));
        const tabs = pageTabs(v, [
          { label: t("Gráficos", "Charts"), build: () => chartPage(v, d, months) },
          { label: t("Membros", "Members"), build: () => membersPage(v, d) },
          { label: t("Definições e notas", "Definitions & notes"), build: () => defsPage(d) },
        ], { key: "brdth" });
        fill(v.body, tabs.el);
        const seriesExport = () => {
          const keys = Object.keys(d.series);
          return { name: `brdth_${d.universe.code.toLowerCase()}`, header: ["date", "ibov", "ew", ...keys],
                   rows: d.dates.map((x: string, i: number) => [x, d.index.values[i], d.ew[i], ...keys.map((k) => d.series[k][i])]) };
        };
        const members = (d.members as any[]);
        v.setExport(() => (tabs.current() === 1
          ? tableExport(`brdth_members_${d.universe.code.toLowerCase()}`, members, [
              { key: "ticker", label: "ticker" }, { key: "name", label: "name" }, { key: "last", label: "last" }, { key: "r1d", label: "r1d" },
              { key: "r1m", label: "r1m" }, { key: "r3m", label: "r3m" }, { key: "d50", label: "d50" }, { key: "d200", label: "d200" },
              { key: "from_hi", label: "from_hi" }, { key: "from_lo", label: "from_lo" }, { key: "nh52", label: "nh52" }, { key: "nl52", label: "nl52" }])
          : seriesExport()));
        const f = d.fetch ?? {};
        v.status({
          source: d.source,
          base: `${d.universe.with_data}/${d.universe.count} ${t("membros", "members")} · ${num(d.history.years, 1)} ${t("anos", "yrs")} · `
            + `${f.requests ?? 0} req brapi${f.skipped === "no_token" ? t(" (sem token)", " (no token)") : ""}`,
          ingested: d.fetched_at,
          ...sourceBadge(d.source, d.fetched_at, 20, d.stale),
          ...(d.partial ? { badge: "fresh" as const, badgeText: t("pregão parcial", "partial session") } : {}),
        });
      } catch (e) {
        showError(v, e);
      }
    };
    await paint();
  },
});
