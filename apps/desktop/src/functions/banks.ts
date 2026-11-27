import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import { el, fill, loading, showError, sourceBadge, table, type Col } from "../ui";
import { withBar } from "./actbar";
import { datedSource, historyLine, noRows, percent } from "./ratescredit";

export const IFDATA_TICKERS = new Set([
  "ITUB4", "BBDC4", "BBAS3", "SANB11", "BPAC11", "BRSR6", "ABCB4", "BMGB4", "ROXO34",
]);

type Metric = "assets" | "credit" | "income" | "basel" | "npl_proxy" | "roe";
type Bank = Record<Metric | "liabilities" | "funding" | "equity" | "cet1" | "tier1" | "problem_pct" | "capital" | "rwa" | "scr_total", number | null> & {
  ticker: string; name: string; date: string; period: number; bcb_code: string; credit_code: string;
  credit_scope: "prudential" | "financial"; npl_basis: "scr_default" | "risk_e_h";
  risk_buckets: Record<string, number | null>;
};
interface Board {
  rows: Bank[]; periods: string[]; source: string; asof: string | null; url: string;
  ingested_at?: string; stale?: boolean; errors: Record<string, string>;
}

const brlBn = (v: number | null) => v == null ? "\u2014" : num(v / 1e9, 2);
const inputPeriod = (tails: string[]) => tails.find((x) => /^\d{6}$/.test(x));
const basis = (r: Bank) => r.npl_basis === "scr_default"
  ? t("Inadimplência SCR / carteira SCR · prudencial", "SCR default / SCR portfolio · prudential")
  : t("E–H / carteira SCR · financeiro", "E–H / SCR portfolio · financial");
const chartMetrics: [Metric, string, string][] = [
  ["assets", "Ativos (R$ bi)", "Assets (BRL bn)"], ["credit", "Crédito (R$ bi)", "Credit (BRL bn)"],
  ["income", "Lucro reportado (R$ bi)", "Reported income (BRL bn)"], ["basel", "Basileia (%)", "Basel (%)"],
  ["npl_proxy", "Risco de crédito (%)", "Credit risk (%)"], ["roe", "ROE 12m (%)", "TTM ROE (%)"],
];

function columns(history: boolean): Col<Bank>[] {
  const money = (key: string, a: string, b: string): Col<Bank> => ({ key, label: t(a, b), num: true, fmt: brlBn });
  return [
    history ? { key: "date", label: t("Data-base", "As of"), fmt: (d) => date(d) } :
      { key: "ticker", label: t("Ticker", "Ticker"), title: (r) => r.bcb_code },
    { key: "name", label: t("Instituição", "Institution") },
    money("assets", "Ativos (R$ bi)", "Assets (BRL bn)"), money("credit", "Crédito (R$ bi)", "Credit (BRL bn)"),
    { key: "npl_proxy", label: t("Risco de crédito", "Credit risk"), num: true, fmt: percent, title: basis },
    { key: "basel", label: "Basel", num: true, fmt: percent },
    { key: "roe", label: t("ROE 12m", "TTM ROE"), num: true, fmt: percent },
    money("income", "Lucro reportado (R$ bi)", "Reported income (BRL bn)"),
    money("equity", "PL (R$ bi)", "Equity (BRL bn)"), money("liabilities", "Passivo exigível (R$ bi)", "Liabilities (BRL bn)"),
    money("funding", "Captações (R$ bi)", "Funding (BRL bn)"),
    { key: "cet1", label: "CET1", num: true, fmt: percent },
    { key: "tier1", label: "Tier 1", num: true, fmt: percent },
    money("capital", "Capital regulatório (R$ bi)", "Regulatory capital (BRL bn)"), money("rwa", "RWA (R$ bi)", "RWA (BRL bn)"),
    { key: "problem_pct", label: t("Ativos problemáticos", "Problem assets"), num: true, fmt: percent },
  ];
}

register({
  name: "BANKS",
  title: ["Bancos brasileiros · IF.data", "Brazilian banks · IF.data"],
  usage: "BANKS [ITUB4] [YYYYMM]",
  help: [
    "Compara balanço, lucro, capital regulatório e crédito dos conglomerados. Clique num ticker para abrir seu histórico trimestral. Dezembro/2024 encerra os graus AA–H. A partir de março/2025, a métrica é a inadimplência informada no SCR.",
    "Compare prudential conglomerate financials, income, regulatory capital and credit. Open a ticker for quarterly history. December 2024 is the last AA–H quarter. From March 2025, the screen uses reported SCR default.",
  ],
  async render(v) {
    const ticker = v.ctx.tails.find((x) => IFDATA_TICKERS.has(x)) ?? "";
    const period = inputPeriod(v.ctx.tails);
    v.tool.replaceChildren(withBar(v, { title: t("Bancos brasileiros", "Brazilian banks"),
      cmds: [...(ticker ? [["BANKS", t("Comparáveis", "Peers")] as [string, string]] : []),
        ["SERIES IPEA:JPM366_EMBI366 MAX", "EMBI+ BR"]] }));
    loading(v, "BCB IF.data");
    try {
      const d: Board = await api(`/api/banks?${qs({ ticker, period })}`, { signal: v.signal, timeoutMs: 60_000 });
      const pick = el("select", { class: "field", "aria-label": t("Trimestre", "Quarter"),
        onchange: (e: Event) => v.run(`BANKS ${ticker} ${(e.target as HTMLSelectElement).value}`.trim()) },
        ...d.periods.map((p) => el("option", { value: p, selected: p === (period ?? d.periods[0]) },
          `${p.slice(0, 4)} Q${Number(p.slice(4)) / 3}`)));
      if (!d.rows.length) {
        fill(v.body, datedSource(d.source, d.asof, d.url), noRows());
        return;
      }
      const chartBox = el("div", { class: "ratescredit-chart", role: "img" });
      const selected = d.rows[0];
      const risk = d.rows.flatMap((row) => Object.entries(row.risk_buckets).map(([bucket, value]) => ({
        date: row.date, bucket, value, share: value != null && row.scr_total ? 100 * value / row.scr_total : null,
        scope: row.credit_scope === "prudential" ? t("Prudencial", "Prudential") : t("Financeiro", "Financial"),
        code: row.credit_code,
      })));
      const chartPicker = el("select", { class: "field", "aria-label": t("Indicador do gráfico", "Chart metric") },
        ...chartMetrics.map(([key, pt, en]) => el("option", { value: key }, t(pt, en))));
      fill(v.body, 
        datedSource(d.source, d.asof, d.url),
        el("div", { class: "toolbar" }, pick, ticker ? chartPicker : null),
        el("div", { class: "ratescredit-grid" },
          table(d.rows, columns(!!ticker), { sortable: !ticker, kit: false, sec: (r) => r.ticker,
            onRow: ticker ? undefined : (r) => v.run(`BANKS ${r.ticker} ${period ?? ""}`.trim()) })),
        el("div", { class: "ratescredit-note" },
          t("ROE = lucro de quatro trimestres / PL médio. O lucro reportado acumula por semestre. ROXO34 cobre Nu Brasil.",
            "ROE = four-quarter income / average equity. Reported income accumulates within each half-year. ROXO34 covers Nu Brazil.")),
        ticker ? chartBox : null,
        ticker ? el("div", { class: "sect" }, t("Carteira SCR por categoria", "SCR portfolio by category")) : null,
        ticker ? el("div", { class: "ratescredit-note" },
          t("AA–H até 2024 (conglomerado financeiro). Carteiras C1–C5 e inadimplência a partir de 2025 (prudencial).",
            "AA–H through 2024 (financial conglomerate). C1–C5 portfolios and reported default from 2025 (prudential).")) : null,
        ticker ? el("div", { class: "ratescredit-grid" }, table(risk, [
          { key: "date", label: t("Data-base", "As of"), fmt: (d) => date(d) },
          { key: "code", label: t("Código BCB", "BCB code") }, { key: "scope", label: t("Escopo", "Scope") },
          { key: "bucket", label: t("Categoria", "Category") },
          { key: "value", label: t("Saldo (R$ bi)", "Balance (BRL bn)"), fmt: brlBn, num: true },
          { key: "share", label: "% SCR", fmt: percent, num: true },
        ], { kit: false })) : null,
        Object.keys(d.errors).length ? el("div", { class: "ratescredit-note" }, Object.values(d.errors).join(" · ")) : null);
      if (ticker) {
        const paint = historyLine(v, chartBox);
        const draw = () => {
          const key = (chartPicker as HTMLSelectElement).value as Metric;
          const isMoney = key === "assets" || key === "credit" || key === "income";
          paint(d.rows.map((r) => ({ date: r.date, value: key === "npl_proxy" && r.npl_basis !== selected.npl_basis
            ? null : r[key] == null ? null : r[key] / (isMoney ? 1e9 : 1) })),
            `${selected.name} · ${(chartPicker as HTMLSelectElement).selectedOptions[0].textContent} · ${d.source}`);
        };
        chartPicker.addEventListener("change", draw);
        draw();
      }
      v.status({ source: d.source, event: d.asof ?? undefined, ingested: d.ingested_at,
        ...sourceBadge(d.source, d.ingested_at, 1440, d.stale) });
    } catch (e) { showError(v, e); }
  },
});
