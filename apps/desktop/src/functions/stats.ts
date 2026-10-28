// HP (historical price table), BETA (regression vs benchmark), CORR (correlation matrix).
import { api, qs } from "../api";
import { register, withMarket } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import { secLabel } from "../panels";
import { load } from "../state";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { PERIODS, cutoff, resample } from "./charts";

const pctSigned = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const chipRow = (v: View, options: [string, string][], current: string, group: string[]) =>
  options.map(([tail, label]) => el("button", { class: `chip ${tail === current ? "on" : ""}`,
    onclick: () => v.retail([...v.ctx.tails.filter((x) => !group.includes(x)), tail]) }, label));

// ------------------------------------------------------------------ HP
const HP_FREQ: [string, string][] = [["DAILY", "D"], ["WEEKLY", "W"], ["MONTHLY", "M"]];

register({
  name: "HP",
  title: ["Histórico de preços", "Historical prices"],
  needsSecurity: true,
  tails: [...PERIODS, ...HP_FREQ.map((f) => f[0])],
  usage: "<TICKER> HP [1M…MAX] [DAILY|WEEKLY|MONTHLY]",
  help: [
    "Tabela de preços: abertura, máxima, mínima, fechamento, variação, volume, fechamento ajustado por proventos e fonte de cada barra; diária, semanal ou mensal. Resumo do período no topo. Exportável (Ctrl+Shift+E).",
    "Price table: open, high, low, close, change, volume, dividend-adjusted close and source of each bar; daily, weekly or monthly. Period summary on top. Exportable (Ctrl+Shift+E).",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const period = tails.find((x) => PERIODS.includes(x)) ?? "3M";
    const freq = tails.find((x) => HP_FREQ.some((f) => f[0] === x)) ?? "DAILY";
    v.tool.replaceChildren(...chipRow(v, PERIODS.map((p) => [p, p]), period, PERIODS), el("span", { style: { width: "6px" } }),
      ...chipRow(v, HP_FREQ, freq, HP_FREQ.map((f) => f[0])));
    loading(v, "brapi / COTAHIST");
    try {
      const d = await api(`/api/prices/${v.ctx.security}`, { signal: v.signal });
      const daily = d.bars.filter((b: any) => b.date >= cutoff(period) && b.close != null);
      const bars = freq === "DAILY" ? daily : resample(daily, freq as "WEEKLY" | "MONTHLY");
      if (!bars.length) return emptyState(v, "Sem preços no período", "No prices in this period", ["IMPORT"]);
      const rows = bars.map((b: any, i: number) => ({ ...b, chg: i ? b.close / bars[i - 1].close - 1 : null })).reverse();
      const first = bars[0], last = bars[bars.length - 1];
      const vols = bars.map((b: any) => b.volume).filter((x: any) => x != null);
      const cols: Col<any>[] = [
        { key: "date", label: t("Data", "Date"), fmt: date },
        { key: "open", label: t("Abertura", "Open"), num: true, fmt: (x) => num(x) },
        { key: "high", label: t("Máxima", "High"), num: true, fmt: (x) => num(x) },
        { key: "low", label: t("Mínima", "Low"), num: true, fmt: (x) => num(x) },
        { key: "close", label: t("Fechamento", "Close"), num: true, fmt: (x) => num(x) },
        { key: "chg", label: "Var %", num: true, fmt: (x) => pctSigned(x), heat: true },
        { key: "volume", label: "Volume", num: true, fmt: (x) => (x == null ? "—" : num(x, 0)) },
        { key: "adj_close", label: t("Ajustado", "Adjusted"), num: true, fmt: (x) => num(x) },
        { key: "source", label: t("Fonte", "Source"), cls: () => "muted" },
      ];
      fill(v.body,
        el("div", { class: "chips", style: { padding: "4px 6px" } },
          el("span", { class: `covchip ${signClass(last.close - first.close)}` }, `${t("Retorno", "Return")} ${pctSigned(last.close / first.close - 1)}`),
          el("span", { class: "covchip" }, `${t("Máx", "High")} ${num(Math.max(...bars.map((b: any) => b.high ?? b.close)))}`),
          el("span", { class: "covchip" }, `${t("Mín", "Low")} ${num(Math.min(...bars.map((b: any) => b.low ?? b.close)))}`),
          vols.length ? el("span", { class: "covchip" }, `${t("Vol. médio", "Avg vol")} ${big(vols.reduce((a: number, x: number) => a + x, 0) / vols.length)}`) : null,
          el("span", { class: "covchip" }, `${bars.length} ${t("barras", "bars")}`)),
        table(rows, cols, { sortable: true }));
      v.setExport(() => tableExport(`${v.ctx.security}_HP_${period}`, rows, cols));
      v.status({ source: d.sources.join(" + "), event: last.date, ingested: d.ingested_at, base: `${d.security?.currency ?? "BRL"} · ${freq}`,
                 badge: "fresh", badgeText: t("histórico", "history") });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ BETA
const B_PERIODS = ["6M", "1Y", "2Y", "3Y", "5Y"];
const B_FREQ: [string, string][] = [["D", t("Diário", "Daily")], ["W", t("Semanal", "Weekly")], ["M", t("Mensal", "Monthly")]];

function scatter(points: { x: number; y: number }[], alpha: number, beta: number, w = 360, h = 300): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("width", String(w));
  svg.setAttribute("height", String(h));
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  const xs = points.map((p) => p.x), ys = points.map((p) => p.y);
  const lim = (a: number[]) => Math.max(Math.abs(Math.min(...a)), Math.abs(Math.max(...a)), 1e-6) * 1.08;
  const lx = lim(xs), ly = lim(ys);
  const pad = 28;
  const X = (x: number) => pad + ((x + lx) / (2 * lx)) * (w - pad - 8);
  const Y = (y: number) => 8 + ((ly - y) / (2 * ly)) * (h - pad - 8);
  const add = (tag: string, attrs: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(ns, tag);
    for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
    if (text) e.textContent = text;
    svg.append(e);
  };
  add("rect", { x: 0, y: 0, width: w, height: h, fill: "#000" });
  add("line", { x1: X(-lx), y1: Y(0), x2: X(lx), y2: Y(0), stroke: "#333" });
  add("line", { x1: X(0), y1: Y(-ly), x2: X(0), y2: Y(ly), stroke: "#333" });
  for (const p of points) add("circle", { cx: X(p.x), cy: Y(p.y), r: 2.2, fill: "#ffa028", "fill-opacity": 0.75 });
  add("line", { x1: X(-lx), y1: Y(alpha - beta * lx), x2: X(lx), y2: Y(alpha + beta * lx), stroke: "#fff", "stroke-width": 1.5 });
  add("text", { x: w - 8, y: Y(0) - 4, fill: "#8c8c8c", "font-size": 10, "text-anchor": "end" }, "benchmark →");
  add("text", { x: X(0) + 4, y: 18, fill: "#8c8c8c", "font-size": 10 }, "↑ ativo");
  return svg;
}

register({
  name: "BETA",
  title: ["Beta histórico", "Historical beta"],
  needsSecurity: true,
  tails: [...B_PERIODS, "D", "W", "M", "VS"],
  usage: "<TICKER> BETA [6M|1Y|2Y|3Y|5Y] [D|W|M] [VS <BENCHMARK>]",
  help: [
    "Regressão dos retornos do ativo contra um benchmark (padrão: Ibovespa para B3, SPY para EUA, BTC para cripto): beta bruto e ajustado (Blume: 0,67β + 0,33), alfa anualizado, R², correlação, erro-padrão do beta, volatilidades e o gráfico de dispersão com a reta. Retornos simples sobre fechamentos ajustados, só datas em que os dois negociaram.",
    "Regression of the security's returns on a benchmark (default: Ibovespa for B3, SPY for US, BTC for crypto): raw and adjusted beta (Blume: 0.67β + 0.33), annualised alpha, R², correlation, standard error of beta, volatilities and the scatter plot with the fitted line. Simple returns on adjusted closes, common trading dates only.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const period = tails.find((x) => B_PERIODS.includes(x)) ?? "2Y";
    const freq = tails.find((x) => ["D", "W", "M"].includes(x)) ?? "W";
    const vsAt = tails.indexOf("VS");
    const bench = vsAt >= 0 ? tails[vsAt + 1] : undefined;
    const benchInput = el("input", { placeholder: t("benchmark (padrão)", "benchmark (default)"), value: bench ?? "", style: { width: "120px", textTransform: "uppercase" },
                                     title: t("Ex.: ^BVSP, IVVB11, SPY US, BTC CRYPTO", "E.g. ^BVSP, IVVB11, SPY US, BTC CRYPTO") }) as HTMLInputElement;
    benchInput.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const base = vsAt >= 0 ? [...tails.slice(0, vsAt), ...tails.slice(vsAt + 2)] : tails;
      const parts = benchInput.value.trim().toUpperCase().split(/\s+/);
      v.retail(parts[0] ? [...base, "VS", withMarket(parts[0], parts[1])[0]] : base);
    });
    v.tool.replaceChildren(...chipRow(v, B_PERIODS.map((p) => [p, p]), period, B_PERIODS), el("span", { style: { width: "6px" } }),
      ...chipRow(v, B_FREQ, freq, ["D", "W", "M"]), el("span", { style: { width: "6px" } }), benchInput);
    loading(v, t("preços do ativo e do benchmark", "security and benchmark prices"));
    try {
      const d = await api(`/api/beta/${v.ctx.security}?${qs({ period, freq, bench })}`, { signal: v.signal });
      const kv = (k: string, val: string, cls = "") => [el("dt", {}, k), el("dd", { class: cls }, val)];
      fill(v.body,
        el("div", { class: "sect" }, `${secLabel(v.ctx.security!)} vs ${d.bench_label} · ${period} · ${B_FREQ.find((f) => f[0] === freq)![1]}`),
        el("div", { style: { display: "flex", gap: "16px", padding: "8px", flexWrap: "wrap", alignItems: "flex-start" } },
          scatter(d.points, d.alpha, d.beta_raw),
          el("dl", { class: "kv", style: { fontSize: "14px" } },
            ...kv(t("Beta bruto", "Raw beta"), num(d.beta_raw, 3)),
            ...kv(t("Beta ajustado", "Adjusted beta"), num(d.beta_adj, 3)),
            ...kv(t("Alfa (anual.)", "Alpha (ann.)"), pctSigned(d.alpha_ann), signClass(d.alpha_ann)),
            ...kv("R²", num(d.r2, 3)),
            ...kv(t("Correlação", "Correlation"), num(d.corr, 3)),
            ...kv(t("Erro-padrão β", "Std error β"), num(d.se_beta, 3)),
            ...kv(t("Vol. anual ativo", "Security vol (ann.)"), pct(d.vol_sec, 1)),
            ...kv(t("Vol. anual bench.", "Benchmark vol (ann.)"), pct(d.vol_bench, 1)),
            ...kv(t("Observações", "Observations"), String(d.n)))));
      v.setExport(() => ({ name: `${v.ctx.security}_beta`, header: ["date", "bench_return", "security_return"], rows: d.points.map((p: any) => [p.date, p.x, p.y]) }));
      v.status({ source: d.sources.join(" · "), base: t("retornos simples, fechamento ajustado", "simple returns, adjusted closes"), badge: "fresh", badgeText: t("calculado", "computed") });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ CORR
register({
  name: "CORR",
  title: ["Matriz de correlação", "Correlation matrix"],
  tails: [...B_PERIODS, "D", "W", "M"],
  usage: "CORR [TICKER …] [6M…5Y] [D|W|M]   (sem tickers: lista do monitor W + Ibovespa)",
  help: [
    "Correlação dos retornos entre ativos (até 20), em células coloridas: verde = positiva, vermelho = negativa. Sem tickers, usa a lista do monitor W mais o Ibovespa. Aceita 'AAPL US', 'BTC CRYPTO', '^BVSP'.",
    "Return correlation between securities (up to 20) as heat cells: green = positive, red = negative. Without tickers it uses the W monitor list plus the Ibovespa. Accepts 'AAPL US', 'BTC CRYPTO', '^BVSP'.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const period = tails.find((x) => B_PERIODS.includes(x)) ?? "1Y";
    const freq = tails.find((x) => ["D", "W", "M"].includes(x)) ?? "D";
    const raw = tails.filter((x) => !B_PERIODS.includes(x) && !["D", "W", "M"].includes(x));
    const list: string[] = [];
    for (let i = 0; i < raw.length; i++) {
      const [id, used] = withMarket(raw[i], raw[i + 1]);
      list.push(id);
      i += used;
    }
    const tickers = list.length ? list : [...load<string[]>("pbb.watch", ["PETR4", "VALE3", "ITUB4", "MGLU3"]), "^BVSP"];
    const input = el("input", { class: "wide", value: list.join(" "), placeholder: t("tickers separados por espaço (vazio = monitor W)", "space-separated tickers (empty = W monitor)") }) as HTMLInputElement;
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") v.retail([...input.value.trim().toUpperCase().split(/\s+/).filter(Boolean), period, freq]);
    });
    v.tool.replaceChildren(...chipRow(v, B_PERIODS.map((p) => [p, p]), period, B_PERIODS), el("span", { style: { width: "6px" } }),
      ...chipRow(v, B_FREQ, freq, ["D", "W", "M"]), input);
    loading(v, t("preços", "prices"));
    try {
      const d = await api(`/api/corr?${qs({ tickers: tickers.join(","), period, freq })}`, { signal: v.signal });
      const cell = (x: number | null, n: number) => {
        if (x == null) return el("td", { class: "n missing", title: `${n} obs` }, "—");
        const a = Math.min(1, Math.abs(x));
        const bg = x >= 0 ? `rgba(30, 125, 36, ${0.15 + 0.85 * a})` : `rgba(160, 28, 28, ${0.15 + 0.85 * a})`;
        return el("td", { class: "n", style: { background: bg, color: "#fff" }, title: `${n} obs` }, num(x, 2));
      };
      const tbl = el("table", { class: "grid" },
        el("thead", {}, el("tr", {}, el("th", {}, ""), ...d.labels.map((l: string) => el("th", { class: "n" }, l.replace(/\.(US|CRYPTO)$/, ""))))),
        el("tbody", {}, ...d.names.map((_: string, i: number) => el("tr", {},
          el("td", { class: "lbl" }, d.labels[i].replace(/\.(US|CRYPTO)$/, "")), ...d.matrix[i].map((x: number | null, j: number) => cell(x, d.obs[i][j]))))));
      fill(v.body, tbl,
        Object.keys(d.errors).length ? el("div", { class: "note" }, `${t("Sem dados", "No data")}: ${Object.entries(d.errors).map(([k, e]) => `${k} (${e})`).join("; ")}`) : null);
      v.setExport(() => ({ name: "correlacao", header: ["", ...d.labels], rows: d.matrix.map((r: any[], i: number) => [d.labels[i], ...r]) }));
      v.status({ source: t("retornos simples, fechamento ajustado", "simple returns, adjusted closes"), base: `${period} · ${freq}`, badge: "fresh", badgeText: `${d.names.length}×${d.names.length}` });
    } catch (e) {
      showError(v, e);
    }
  },
});
