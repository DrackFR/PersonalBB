// TRA: price return vs total return (proceeds reinvested) for up to 8 securities of any market, rebased.
import { LineSeries, type Time } from "lightweight-charts";
import { apiContract, qs } from "../api";
import { MARKETS, register, withMarket } from "../command";
import { num, pct, signClass, t } from "../format";
import { el, emptyState, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { cssVar, makeChart } from "./charts";

const PERIODS = ["1M", "3M", "6M", "YTD", "1Y", "3Y", "5Y", "10Y", "MAX"];
const TABLE = ["1M", "3M", "6M", "YTD", "1Y", "3Y", "5Y", "10Y"];
const LONG = ["3Y", "5Y", "10Y"];
const COLORS = ["", "#ffb000", "#4da6ff", "#e05cff", "#4caf50", "#ff6b6b", "#00c8c8", "#c8a2ff"];
const MAX = 8;
const signed = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);

/** Security ids among command tails (market tokens folded in: "SPY US" → SPY.US). */
function securities(tails: string[], self: string): string[] {
  const out: string[] = [];
  for (let i = 0; i < tails.length; i++) {
    const x = tails[i];
    if (PERIODS.includes(x) || x === "PR" || x === "TR" || MARKETS[x] || !/^\^?[A-Z0-9][A-Z0-9.\-]*$/.test(x)) continue;
    const [id, used] = withMarket(x, tails[i + 1]);
    i += used;
    if (id !== self && !out.includes(id)) out.push(id);
  }
  return out;
}

register({
  name: "TRA",
  aliases: ["RET"],
  title: ["Retorno total comparado", "Total return comparison"],
  needsSecurity: true,
  tails: [...PERIODS, "PR", "TR"],
  usage: "<TICKER> TRA [OUTRO OUTRO …] [1M|3M|6M|YTD|1Y|3Y|5Y|10Y|MAX] [PR]",
  help: [
    "Compara até 8 ativos de qualquer mercado (B3, EUA com US, cripto, índices como ^BVSP) em retorno total — proventos reinvestidos no fechamento da data ex — ou só preço (PR). Mostra o gráfico rebaseado, a contribuição dos proventos (retorno total − preço), retorno anualizado, volatilidade, queda máxima, dividend yield 12 meses, retornos por período (3Y+ anualizados) e por ano civil (* = ano parcial). Brasil: proventos brutos da brapi (JCP antes do IR), em ações atuais; COTAHIST importado é convertido pelos desdobramentos/grupamentos/bonificações. EUA: dividendos e desdobramentos da Tiingo. Ibovespa já é um índice de retorno total.",
    "Compares up to 8 securities from any market (B3, US with US, crypto, indices such as ^BVSP) on total return — proceeds reinvested at the ex-date close — or price only (PR). Shows the rebased chart, the contribution of proceeds (total − price return), annualised return, volatility, max drawdown, 12-month dividend yield, returns by period (3Y+ annualised) and by calendar year (* = partial year). Brazil: gross brapi proceeds (JCP before tax) in current shares; imported COTAHIST is restated for splits/reverse splits/bonuses. US: Tiingo dividends and splits. Ibovespa is already a total-return index.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const self = v.ctx.security!;
    const period = tails.find((x) => PERIODS.includes(x)) ?? "1Y";
    const mode: "tr" | "pr" = tails.includes("PR") ? "pr" : "tr";
    const peers = securities(tails, self).slice(0, MAX - 1);
    const go = (o: { peers?: string[]; period?: string; mode?: string }) => {
      const per = o.period ?? period;
      v.retail([...(o.peers ?? peers), ...(per !== "1Y" ? [per] : []), ...((o.mode ?? mode) === "pr" ? ["PR"] : [])]);
    };
    const add = el("input", { placeholder: t("+ ativo (VALE3, SPY US, ^BVSP)", "+ security (VALE3, SPY US, ^BVSP)"),
                              style: { width: "170px", textTransform: "uppercase" } }) as HTMLInputElement;
    add.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const extra = securities(add.value.trim().toUpperCase().split(/[\s,]+/).filter(Boolean), self).filter((x) => !peers.includes(x));
      if (extra.length) go({ peers: [...peers, ...extra].slice(0, MAX - 1) });
    });
    v.tool.replaceChildren(
      ...PERIODS.map((p) => el("button", { class: `chip ${p === period ? "on" : ""}`, onclick: () => go({ period: p }) }, p)),
      el("span", { style: { width: "6px" } }),
      el("button", { class: `chip ${mode === "tr" ? "on" : ""}`, onclick: () => go({ mode: "tr" }),
                     title: t("Proventos reinvestidos na data ex", "Proceeds reinvested on the ex date") }, t("Retorno total", "Total return")),
      el("button", { class: `chip ${mode === "pr" ? "on" : ""}`, onclick: () => go({ mode: "pr" }) }, t("Só preço", "Price only")),
      el("span", { style: { width: "6px" } }), add);

    const ids = [self, ...peers];
    loading(v, t("preços e proventos", "prices and proceeds"));
    try {
      const d = await apiContract("tra.v1", `/api/tra?${qs({ tickers: ids.join(","), period })}`, { signal: v.signal });
      const items = d.items;
      if (!items.length) return emptyState(v, `Sem histórico: ${Object.values(d.errors).join("; ")}`, `No history: ${Object.values(d.errors).join("; ")}`);
      const color = (tk: string) => COLORS[ids.indexOf(tk)] || cssVar("--chart-line");
      const swatch = (tk: string) => el("span", { style: { color: color(tk) } }, "■ ");
      const drop = (tk: string) => go({ peers: peers.filter((p) => p !== tk) });

      // One chip per security: its return in the current mode; × removes a comparison.
      const chips = el("div", { class: "chips", style: { padding: "4px 6px" } },
        ...items.map((a) => el("span", { class: `covchip ${signClass(a.metrics[mode])}`, title: a.name ?? a.ticker },
          swatch(a.ticker), `${a.ticker} `, el("b", {}, signed(a.metrics[mode])),
          a.ticker !== self ? el("a", { href: "#", style: { marginLeft: "6px" }, onclick: (e: Event) => { e.preventDefault(); drop(a.ticker); } }, "×") : null)),
        ...Object.entries(d.errors).map(([tk, msg]) => el("span", { class: "covchip down", title: String(msg) }, `${tk}: ${t("sem dados", "no data")}`,
          tk !== self ? el("a", { href: "#", style: { marginLeft: "6px" }, onclick: (e: Event) => { e.preventDefault(); drop(tk); } }, "×") : null)));

      const box = el("div", { class: "chart-box" });
      const legend = el("div", { class: "chart-legend" }, mode === "tr"
        ? t("Retorno total, % desde ", "Total return, % since ") : t("Só preço, % desde ", "Price only, % since "),
        items[0].metrics.since.split("-").reverse().join("/"),
        mode === "tr" && items[0].metrics.div_contrib ? `   ┄ ${self} ${t("só preço", "price only")}` : "");
      const chartArea = el("div", { style: { position: "relative", height: "300px" } }, el("div", { class: "chart-wrap" }, legend, box));

      const sumCols: Col<any>[] = [
        { key: "ticker", label: "Ticker", fmt: (x) => el("span", {}, swatch(x), x), raw: (r) => r.ticker, title: (r) => r.name ?? undefined },
        { key: "tr", label: t("Retorno total", "Total return"), num: true, fmt: (x) => signed(x), cls: (x) => signClass(x) },
        { key: "pr", label: t("Preço", "Price"), num: true, fmt: (x) => signed(x), cls: (x) => signClass(x) },
        { key: "div_contrib", label: t("Proventos (p.p.)", "Proceeds (pp)"), num: true, fmt: (x) => signed(x),
          headTitle: t("Retorno total − retorno de preço", "Total return − price return") },
        { key: "tr_ann", label: t("Total a.a.", "Total p.a."), num: true, fmt: (x) => signed(x), cls: (x) => signClass(x),
          headTitle: t("Anualizado (só com 1 ano ou mais)", "Annualised (one year or longer only)") },
        { key: "vol", label: t("Vol. anual", "Ann. vol"), num: true, fmt: (x) => (x == null ? "—" : pct(x, 1)) },
        { key: "max_drawdown", label: t("Queda máx.", "Max DD"), num: true, fmt: (x) => pct(x, 1), cls: () => "down" },
        { key: "dy_12m", label: "DY 12m", num: true, fmt: (x) => (x == null ? "—" : pct(x, 2)),
          headTitle: t("Proventos pagos nos últimos 12 meses ÷ último preço", "Proceeds over the last 12 months ÷ last price") },
        { key: "n_divs", label: t("Nº proventos", "# proceeds"), num: true, fmt: (x) => num(x, 0) },
        { key: "since", label: t("Desde", "Since"), fmt: (x, r) => `${x.split("-").reverse().join("/")}${r.partial ? " *" : ""}`,
          title: (r) => (r.partial ? t("Histórico menor que o período", "History shorter than the period") : undefined) },
      ];
      const sumRows = items.map((a) => ({ ticker: a.ticker, name: a.name, partial: a.partial, ...a.metrics }));

      const perCols: Col<any>[] = [
        { key: "ticker", label: "Ticker", fmt: (x) => el("span", {}, swatch(x), x), raw: (r) => r.ticker },
        ...TABLE.map((k): Col<any> => ({ key: k, label: LONG.includes(k) ? `${k} ${t("a.a.", "p.a.")}` : k, num: true, heat: true, fmt: (x) => signed(x) })),
      ];
      const perRows = items.map((a) => ({ ticker: a.ticker,
        ...Object.fromEntries(TABLE.map((k) => [k, a.periods[k] ? a.periods[k]![LONG.includes(k) ? (`${mode}_ann` as const) : mode] : null])) }));

      const years = [...new Set(items.flatMap((a) => a.years.map((y: any) => y.year as number)))].sort((x, y) => y - x).slice(0, 10);
      const yrCols: Col<any>[] = [
        { key: "ticker", label: "Ticker", fmt: (x) => el("span", {}, swatch(x), x), raw: (r) => r.ticker },
        ...years.map((y): Col<any> => ({ key: String(y), label: String(y), num: true, heat: true, raw: (r) => r[y]?.v,
          fmt: (x) => (x == null ? "—" : `${signed(x.v)}${x.partial ? "*" : ""}`) })),
      ];
      const yrRows = items.map((a) => ({ ticker: a.ticker,
        ...Object.fromEntries(a.years.map((y: any) => [String(y.year), { v: y[mode], partial: y.partial }])) }));

      const bases = [...new Set(items.map((a) => `${a.kind === "br" ? "B3" : a.kind === "us" ? "EUA" : a.kind === "crypto" ? "Cripto" : a.kind === "yf" ? "Yahoo" : a.kind === "cmdty" ? "Commodity" : a.kind === "fx" ? t("Câmbio", "FX") : t("Índice", "Index")}: ${a.basis}`))];
      const notes = items.flatMap((a) => a.notes.map((n: string) => `${a.ticker}: ${n}`));
      // Contract tra.v1: currencies, end dates or proceeds that make the comparison partial.
      const m = d.metadata;
      if (m?.null_reasons.currency) notes.push(m.null_reasons.currency);
      if (m?.partial_reason) notes.push(m.partial_reason);
      fill(v.body, chips, chartArea,
        table(sumRows, sumCols, { sortable: true }),
        el("div", { class: "sect" }, mode === "tr" ? t("Retorno total por período", "Total return by period") : t("Retorno de preço por período", "Price return by period")),
        table(perRows, perCols, { sortable: true }),
        el("div", { class: "sect" }, t("Por ano civil (* = parcial)", "By calendar year (* = partial)")),
        table(yrRows, yrCols),
        el("div", { class: "note" }, bases.join(" · "), notes.length ? ` · ${notes.join(" · ")}` : ""));

      const chart = makeChart(v, box);
      const pctFmt = { type: "custom" as const, formatter: (x: number) => `${num(x, 1)}%`, minMove: 0.01 };
      const pts = (a: any, s: number[]) => a.dates.map((dt: string, i: number) => ({ time: dt as Time, value: (s[i] - 1) * 100 }));
      // Comparisons first so the main security is drawn on top.
      for (const a of [...items].reverse()) {
        chart.addSeries(LineSeries, { color: color(a.ticker), lineWidth: a.ticker === self ? 2 : 1, priceLineVisible: false, priceFormat: pctFmt })
          .setData(pts(a, a[mode]));
      }
      const main = items.find((a) => a.ticker === self);
      if (mode === "tr" && main?.metrics.div_contrib) {
        chart.addSeries(LineSeries, { color: color(self), lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false, priceFormat: pctFmt })
          .setData(pts(main, main.pr));
      }
      chart.timeScale().fitContent();
      v.subtitle(main?.name ?? self);
      if (m?.usage.export !== false) v.setExport(() => tableExport(`retorno_${ids.join("_")}_${period}`, sumRows, sumCols), { manifests: [d.manifest] });
      v.status({ source: [...new Set(items.flatMap((a) => a.sources))].join(" + "),
                 base: `${mode === "tr" ? t("retorno total", "total return") : t("só preço", "price only")} · ${period}`,
                 ...(m?.stale ? { badge: "stale" as const, badgeText: t("desatualizado", "stale") } : { badge: "fresh" as const, badgeText: t("calculado", "computed") }) });
    } catch (e) {
      showError(v, e);
    }
  },
});
