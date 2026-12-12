// IRR — return ranking (worker irr.py): a WEI index's members, a whole market or a W list ranked by return over
// 1D / 1W / 1M / YTD / 1Y with a sector filter. Index and market rankings are price returns (TradingView scanner);
// "TR" adds total return for the names listed; a W list is computed from each security's history (total and price).
//   IRR [<index>|US|UK…|@<W list>] [1D|1W|1M|YTD|1Y] [TR] [S=<sector_with_underscores>]
import "./irr.css";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, pct, signClass, t } from "../format";
import type { MenuItem } from "../menus";
import { numberKeys, pickField, subsRow } from "../screen";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { withBar } from "./actbar";
import { watchListTickers } from "./launchpad";

const PERIODS = ["1D", "1W", "1M", "YTD", "1Y"];
const ALIASES: Record<string, string> = { IBOV: "^BVSP", IBOVESPA: "^BVSP", SPX: "^GSPC", NDX: "^NDX", DJI: "^DJI", IBX50: "^IBX50" };
const UNIVERSES: [string, string, string][] = [
  ["^BVSP", "Ibovespa", "Ibovespa"], ["^IBX50", "IBrX 50", "IBrX 50"], ["^GSPC", "S&P 500", "S&P 500"], ["^NDX", "Nasdaq 100", "Nasdaq 100"],
  ["^DJI", "Dow Jones", "Dow Jones"], ["^RUT", "Russell 2000", "Russell 2000"], ["US", "EUA (mercado)", "US (market)"],
  ["UK", "Reino Unido (mercado)", "UK (market)"], ["DE", "Alemanha (mercado)", "Germany (market)"], ["JP", "Japão (mercado)", "Japan (market)"],
];

interface Row { ticker: string; name?: string | null; sector?: string | null; currency?: string | null; last?: number | null;
  r: Record<string, number | null>; pr?: Record<string, number | null>; tr?: number | null; date?: string }
interface Sector { sector: string; n: number; median: number; mean: number; up: number }
interface Data {
  universe: string; name?: string | null; kind: string; period: string; basis: "price" | "total"; sector: string | null;
  count: number; ranked: number; missing: number; up: number; down: number; median: number | null; sectors: Sector[];
  leaders: Row[]; laggards: Row[]; source: string; as_of: string; stale: boolean;
  errors: { ticker: string; error: string }[]; notes: [string, string][];
}

const sectorTail = (s: string) => `S=${s.toUpperCase().replace(/\s+/g, "_")}`;

function parse(tails: string[]) {
  const up = tails.map((x) => x.toUpperCase());
  const at = tails.find((x) => x.startsWith("@"));
  const sectorWord = up.find((x) => x.startsWith("S="));
  const words = up.filter((x) => !x.startsWith("S=") && !x.startsWith("@") && x !== "TR" && !PERIODS.includes(x));
  return {
    period: PERIODS.find((p) => up.includes(p)) ?? "1D", tr: up.includes("TR"), list: at ? at.slice(1) : null,
    universe: ALIASES[words[0]] ?? words[0] ?? "^BVSP", sector: sectorWord ? sectorWord.slice(2).replace(/_/g, " ") : null,
  };
}

const toTails = (p: ReturnType<typeof parse>) => [
  ...(p.list != null ? [`@${p.list}`] : [p.universe]), p.period, ...(p.tr ? ["TR"] : []), ...(p.sector ? [sectorTail(p.sector)] : [])];

const pc = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, 2)}`);

function rankTable(v: View, d: Data, rows: Row[], trColumn: boolean): HTMLElement {
  const cols: Col<any>[] = [
    { key: "ticker", label: "Ticker" },
    { key: "name", label: t("Nome", "Name"), fmt: (x) => el("span", { class: "irr-name" }, x ?? "—") },
    { key: "sector", label: t("Setor", "Sector"), fmt: (x) => x ?? "—" },
    { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => (x == null ? "—" : num(x, 2)) },
    ...PERIODS.map((p): Col<any> => ({ key: `r${p}`, label: p, num: true, cls: (x) => signClass(x), fmt: (x) => pc(x),
      headTitle: d.basis === "total" ? t("Retorno total", "Total return") : t("Retorno de preço", "Price return") })),
    ...(trColumn ? [{ key: "tr", label: `TR ${d.period}`, num: true, cls: (x: any) => signClass(x), fmt: (x: any) => pc(x),
      headTitle: t("Retorno total (proventos reinvestidos)", "Total return (distributions reinvested)") } as Col<any>] : []),
  ];
  const flat = rows.map((r) => ({ ...r, ...Object.fromEntries(PERIODS.map((p) => [`r${p}`, r.r[p]])) }));
  return table(flat, cols, { sortable: true, numbered: true, sec: (r) => r.ticker, onRow: (r) => v.link(r.ticker), fit: false });
}

register({
  name: "IRR",
  title: ["Ranking de retornos", "Return rankings"],
  tails: ["1D", "1W", "1M", "YTD", "1Y", "TR", "^BVSP", "^IBX50", "^GSPC", "^NDX", "^DJI", "^RUT", "IBOV", "SPX", "US", "UK", "DE", "JP"],
  usage: "IRR [^BVSP|^GSPC|^NDX|US|UK…|@<lista W>] [1D|1W|1M|YTD|1Y] [TR]",
  examples: ["IRR", "IRR ^GSPC YTD", "IRR US 1M", "IRR @CARTEIRA 1Y"],
  help: [
    "Os maiores ganhos e perdas de um universo em 1 dia, 1 semana, 1 mês, no ano ou em 12 meses, com filtro por setor e a mediana de cada setor. Universos: membros de um índice (Ibovespa por padrão, S&P 500, Nasdaq 100…), um mercado inteiro (US, UK…) ou uma lista do W (@LISTA). Índices e mercados usam o scanner do TradingView: são retornos de preço, sem dividendos; TR soma o retorno total (proventos reinvestidos, como no TRA) dos primeiros de cada lado. Numa lista W tudo é calculado do histórico de cada ativo, com retorno total. Clique numa linha para carregar o ativo no grupo. 11–15 <GO> trocam o período. (Ranking do dia: MOST.)",
    "A universe's biggest gains and losses over 1 day, 1 week, 1 month, year to date or 12 months, with a sector filter and each sector's median. Universes: the members of an index (Ibovespa by default, S&P 500, Nasdaq 100…), a whole market (US, UK…) or a W list (@LIST). Indices and markets come from the TradingView scanner: they are price returns, without dividends; TR adds the total return (distributions reinvested, as in TRA) for the first names on each side. A W list is computed entirely from each security's history, with total return. Click a row to load the security into the group. 11–15 <GO> pick the period. (Today's movers: MOST.)",
  ],
  async render(v) {
    const p = parse(v.ctx.tails);
    const go = (q: Partial<typeof p>) => v.retail(toTails({ ...p, ...q }));
    const tickers = p.list != null ? watchListTickers(p.list) : [];
    if (p.list != null && !tickers.length) {
      fill(v.body, el("div", { class: "note" }, t(`Lista @${p.list} vazia ou inexistente no W.`, `List @${p.list} is empty or not in W.`)));
      return;
    }
    const uniLabel = p.list != null ? `@${p.list}` : UNIVERSES.find((u) => u[0] === p.universe) ? t(UNIVERSES.find((u) => u[0] === p.universe)![1], UNIVERSES.find((u) => u[0] === p.universe)![2]) : p.universe;
    const uniPick = pickField(uniLabel, () => UNIVERSES.map(([id, pt, en]): MenuItem => ({ label: t(pt, en), checked: p.list == null && p.universe === id,
      run: () => go({ universe: id, list: null, sector: null }) })));
    let sectors: Sector[] = [];
    const secPick = pickField(p.sector ?? t("Todos os setores", "All sectors"), () => [
      { label: t("Todos os setores", "All sectors"), checked: !p.sector, run: () => go({ sector: null }) },
      ...sectors.filter((s) => s.sector !== "—").map((s): MenuItem => ({ label: s.sector, checked: s.sector.toUpperCase() === p.sector, run: () => go({ sector: s.sector }) })),
    ]);
    const trChip = p.list != null ? null : el("button", { type: "button", class: `chip ${p.tr ? "on" : ""}`, "aria-pressed": String(p.tr),
      title: t("Retorno total (proventos) dos primeiros de cada lado", "Total return (distributions) of the first names on each side"), onclick: () => go({ tr: !p.tr }) }, "TR");
    v.tool.replaceChildren(
      withBar(v, { title: t("Ranking de retornos", "Return rankings"), fns: [["MOST", t("Movimentos do dia", "Day's movers")], ["TRA", t("Retorno total", "Total return")]] },
        el("div", { class: "toolbar" }, uniPick, secPick, trChip)),
      subsRow(PERIODS.map((x, i) => ({ label: x, n: 11 + i, on: x === p.period, run: () => go({ period: x }) }))));
    numberKeys(v, (n) => {
      if (n >= 11 && n <= 10 + PERIODS.length) { go({ period: PERIODS[n - 11] }); return true; }
      return false;
    });
    loading(v, p.list != null ? t("histórico de cada ativo", "each security's history") : "TradingView");
    let d: Data;
    try {
      d = await api<Data>(`/api/irr?${qs({ universe: p.list != null ? undefined : p.universe, tickers: p.list != null ? tickers.join(",") : undefined,
        period: p.period, sector: p.sector ?? undefined, tr: p.tr ? 1 : undefined })}`, { signal: v.signal, timeoutMs: 300_000 });
    } catch (e) {
      showError(v, e);
      return;
    }
    sectors = d.sectors;
    const trCol = p.tr && d.basis === "price";
    const secCols: Col<any>[] = [
      { key: "sector", label: t("Setor", "Sector") },
      { key: "n", label: "N", num: true },
      { key: "median", label: t("Mediana", "Median"), num: true, cls: (x) => signClass(x), fmt: (x) => pc(x) },
      { key: "mean", label: t("Média", "Mean"), num: true, cls: (x) => signClass(x), fmt: (x) => pc(x) },
      { key: "up", label: t("Em alta", "Up"), num: true },
    ];
    fill(v.body, el("div", { class: "irr-page" },
      el("div", { class: "irr-head" },
        el("span", {}, t(`${d.ranked} de ${d.count} com retorno ${d.period}`, `${d.ranked} of ${d.count} with a ${d.period} return`)),
        el("span", { class: "up" }, `▲ ${d.up}`), el("span", { class: "down" }, `▼ ${d.down}`),
        el("span", {}, t("mediana ", "median ") + pc(d.median)),
        el("span", { class: "irr-basis" }, d.basis === "total" ? t("retorno total", "total return") : t("retorno de preço", "price return"))),
      el("div", { class: "irr-cols" },
        el("section", {}, el("div", { class: "sect" }, t("Maiores ganhos", "Leaders")), rankTable(v, d, d.leaders, trCol)),
        el("section", {}, el("div", { class: "sect" }, t("Maiores perdas", "Laggards")), rankTable(v, d, d.laggards, trCol))),
      d.sectors.length > 1 ? el("div", { class: "sect" }, t("Setores (universo inteiro)", "Sectors (whole universe)")) : null,
      d.sectors.length > 1 ? table(d.sectors, secCols, { sortable: true, onRow: (r) => go({ sector: r.sector }) }) : null,
      ...d.notes.map((n) => el("div", { class: "note" }, t(...n))),
      ...d.errors.slice(0, 10).map((e) => el("div", { class: "note" }, `${e.ticker}: ${e.error}`))));
    v.subtitle(`${d.name ?? uniLabel} · ${d.period}${d.sector ? ` · ${d.sector}` : ""}`);
    v.status({ source: d.source, ...sourceBadge(d.source, d.as_of, 15, d.stale), event: d.leaders[0]?.date ?? undefined,
      base: d.basis === "total" ? t("retorno total", "total return") : t("retorno de preço", "price return"), ingested: d.as_of });
    const all = [...d.leaders, ...d.laggards.filter((r) => !d.leaders.some((x) => x.ticker === r.ticker))];
    v.setExport(() => tableExport(`irr_${d.universe}_${d.period}`,
      all.map((r) => ({ ...r, ...Object.fromEntries(PERIODS.map((x) => [`r${x}`, r.r[x]])), asof: r.date ? date(r.date) : "" })),
      [{ key: "ticker", label: "ticker" }, { key: "name", label: "name" }, { key: "sector", label: "sector" },
        ...PERIODS.map((x) => ({ key: `r${x}`, label: x })), { key: "tr", label: "total_return" }]));
  },
});
