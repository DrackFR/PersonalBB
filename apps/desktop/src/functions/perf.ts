// PERF: portfolio performance from the manual ledger — time-weighted return vs CDI and a benchmark.
import { LineSeries, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register, withMarket } from "../command";
import { big, num, pct, signClass, t } from "../format";
import { el, emptyState, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { cssVar, makeChart } from "./charts";

const PERIODS = ["1M", "3M", "6M", "YTD", "12M", "ALL"];
const signed = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);

register({
  name: "PERF",
  title: ["Desempenho da carteira", "Portfolio performance"],
  tails: [...PERIODS, "VS"],
  usage: "PERF [1M|3M|6M|YTD|12M|ALL] [VS <BENCHMARK>]",
  help: [
    "Retorno ponderado pelo tempo (TWR) da carteira registrada no LEDGER, comparado ao CDI e a um benchmark (padrão Ibovespa; VS <ticker> para outro). Avaliação diária em dias úteis da B3 com o fechamento de cada ativo; aportes e retiradas não contam como rentabilidade. Se o ledger tiver DEPOSIT/WITHDRAW, esses são os fluxos; senão cada compra é dinheiro novo e vendas/proventos ficam como caixa. Mostra volatilidade anualizada, queda máxima, MWR (TIR) e a tabela de retornos mensais. Lançamentos em outras moedas ficam fora (sem conversão cambial ainda).",
    "Time-weighted return (TWR) of the portfolio recorded in LEDGER, against CDI and a benchmark (default Ibovespa; VS <ticker> for another). Daily valuation on B3 business days at each holding's close; deposits and withdrawals do not count as return. With DEPOSIT/WITHDRAW in the ledger those are the flows; otherwise every purchase is new money and sales/dividends stay as cash. Shows annualised volatility, maximum drawdown, MWR (IRR) and monthly returns. Entries in other currencies are excluded (no FX conversion yet).",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const period = tails.find((x) => PERIODS.includes(x)) ?? "ALL";
    const vsAt = tails.indexOf("VS");
    const bench = vsAt >= 0 ? tails[vsAt + 1] : undefined;
    const benchInput = el("input", { placeholder: "benchmark (^BVSP)", value: bench ?? "", style: { width: "120px", textTransform: "uppercase" },
                                     title: t("Ex.: ^BVSP, IVVB11, BOVA11, SPY US", "E.g. ^BVSP, IVVB11, BOVA11, SPY US") }) as HTMLInputElement;
    benchInput.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const base = vsAt >= 0 ? [...tails.slice(0, vsAt), ...tails.slice(vsAt + 2)] : tails;
      const parts = benchInput.value.trim().toUpperCase().split(/\s+/);
      v.retail(parts[0] ? [...base, "VS", withMarket(parts[0], parts[1])[0]] : base);
    });
    v.tool.replaceChildren(
      ...PERIODS.map((p) => el("button", { class: `chip ${p === period ? "on" : ""}`, onclick: () => v.retail([...tails.filter((x) => !PERIODS.includes(x)), p]) },
        p === "ALL" ? t("Início", "Inception") : p)),
      el("span", { style: { width: "6px" } }), benchInput,
      el("button", { class: "chip", onclick: () => v.run("LEDGER") }, "LEDGER"), el("button", { class: "chip", onclick: () => v.run("PORT") }, "PORT"));
    loading(v, t("preços da carteira, CDI e benchmark", "portfolio prices, CDI and benchmark"));
    try {
      const d = await api(`/api/perf?${qs({ period, bench })}`, { signal: v.signal });
      if (d.empty) return emptyState(v, "Sem lançamentos — registre operações em LEDGER", "No entries — record trades in LEDGER", ["LEDGER"]);
      const m = d.metrics;
      const chip = (label: string, val: string, cls = "") => el("span", { class: `covchip ${cls}` }, `${label} `, el("b", {}, val));
      const box = el("div", { class: "chart-box" });
      const legend = el("div", { class: "chart-legend" },
        el("span", { style: { color: "var(--chart-line)" } }, `■ ${t("Carteira", "Portfolio")} ${signed(m.twr)}`), "   ",
        el("span", { style: { color: "#ffb000" } }, `■ CDI ${signed(m.cdi)}`), "   ",
        m.bench != null ? el("span", { style: { color: "#4da6ff" } }, `■ ${d.bench_label} ${signed(m.bench)}`) : null);
      const chartArea = el("div", { style: { position: "relative", height: "300px" } }, el("div", { class: "chart-wrap" }, legend, box));
      const cols: Col<any>[] = [
        { key: "month", label: t("Mês", "Month") },
        { key: "port", label: t("Carteira", "Portfolio"), num: true, fmt: (x) => signed(x), heat: true },
        { key: "cdi", label: "CDI", num: true, fmt: (x) => signed(x) },
        { key: "bench", label: d.bench_label, num: true, fmt: (x) => signed(x) },
        { key: "excess", label: t("vs CDI (p.p.)", "vs CDI (pp)"), num: true, raw: (r) => (r.port != null && r.cdi != null ? r.port - r.cdi : null),
          fmt: (_, r) => (r.port != null && r.cdi != null ? signed(r.port - r.cdi) : "—"), cls: (_, r) => signClass(r.port - r.cdi) },
      ];
      const months = [...d.monthly].reverse();
      fill(v.body,
        el("div", { class: "chips", style: { padding: "4px 6px" } },
          chip("TWR", signed(m.twr), signClass(m.twr)),
          m.twr_ann != null ? chip(t("a.a.", "p.a."), signed(m.twr_ann), signClass(m.twr_ann)) : null,
          chip("CDI", signed(m.cdi)), chip(t("% do CDI", "% of CDI"), m.pct_cdi == null ? "—" : `${num(m.pct_cdi * 100, 0)}%`),
          chip(d.bench_label, signed(m.bench)), chip(t("Vol. anual", "Ann. vol"), m.vol == null ? "—" : pct(m.vol, 1)),
          chip(t("Queda máx.", "Max DD"), pct(m.max_drawdown, 1), "down"), chip("MWR", m.mwr == null ? "—" : pct(m.mwr, 2)),
          chip(t("Valor", "Value"), `R$ ${big(d.value)}`), chip(t("Desde", "Since"), m.since.split("-").reverse().join("/"))),
        chartArea,
        el("div", { class: "sect" }, t("Retornos mensais", "Monthly returns")),
        table(months, cols),
        el("div", { class: "note" }, d.mode === "conta"
          ? t("Modo conta: aportes (DEPOSIT) e retiradas (WITHDRAW) são os fluxos externos; caixa entra no valor.", "Account mode: DEPOSIT/WITHDRAW are the external flows; cash is part of the value.")
          : t("Modo carteira: cada compra conta como dinheiro novo; vendas e proventos ficam como caixa. Registre DEPOSIT/WITHDRAW no LEDGER para medir a conta inteira.",
              "Portfolio mode: each purchase counts as new money; sales and dividends stay as cash. Record DEPOSIT/WITHDRAW in LEDGER to measure the whole account."),
          d.excluded.length ? ` ${t("Fora do cálculo (outra moeda)", "Excluded (other currency)")}: ${d.excluded.join(", ")}.` : "",
          Object.keys(d.errors).length ? ` ${t("Sem preço (usado o preço da operação)", "No price (trade price used)")}: ${Object.keys(d.errors).join(", ")}.` : ""));
      const chart = makeChart(v, box);
      const pctFmt = { type: "custom" as const, formatter: (x: number) => `${num(x, 1)}%`, minMove: 0.01 };
      const line = (color: string, style = 0) => chart.addSeries(LineSeries, { color, lineWidth: 2, lineStyle: style, priceLineVisible: false, priceFormat: pctFmt });
      const toPts = (s: (number | null)[]) => d.dates.flatMap((dt: string, i: number) => (s[i] == null ? [] : [{ time: dt as Time, value: (s[i]! - 1) * 100 }]));
      line(cssVar("--chart-line")).setData(toPts(d.port));
      line("#ffb000", 2).setData(toPts(d.cdi));
      if (m.bench != null) line("#4da6ff", 1).setData(toPts(d.bench));
      chart.timeScale().fitContent();
      v.setExport(() => tableExport(`desempenho_${period}`, months, cols));
      v.status({ source: t("LEDGER + preços · CDI: BCB SGS 12", "LEDGER + prices · CDI: BCB SGS 12"), base: `TWR · ${period}`, badge: "fresh", badgeText: t("calculado", "computed") });
    } catch (e) {
      showError(v, e);
    }
  },
});
