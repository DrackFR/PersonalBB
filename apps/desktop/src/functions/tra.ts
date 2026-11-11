// TRA: price return vs total return (proceeds reinvested) for up to 8 securities of any market, rebased.
// Layout of reference 5 (portfolio.ts helpers, portfolio2.css): a navigator with the period, the mode and the list of
// securities; the chart and grouped tables in cards at the right. Series colours are tokens (repainted on theme change).
import { LineSeries, type Time } from "lightweight-charts";
import { apiContract, qs } from "../api";
import { MARKETS, register, withMarket } from "../command";
import { num, pct, signClass, t } from "../format";
import { el, emptyState, loading, showError, table, tableExport, type Col } from "../ui";
import { makeChart } from "./charts";
import { load, save } from "../state";
import { openMenu } from "../menus";
import { card, findable, groupHead, kpiCard, navigator, navRow, navSec, reportShell, shownCols, staged, swatch as sw, themeChart } from "./portfolio";

/** The "by period" table's date ranges (navigator Date Ranges: added, removed and reordered by the user). */
const RANGES_KEY = "pbb.tra.ranges";
const savedRanges = () => { const r = load<string[]>(RANGES_KEY, TABLE).filter((x) => TABLE.includes(x)); return r.length ? r : TABLE; };

const PERIODS = ["1M", "3M", "6M", "YTD", "1Y", "3Y", "5Y", "10Y", "MAX"];
const TABLE = ["1M", "3M", "6M", "YTD", "1Y", "3Y", "5Y", "10Y"];
const LONG = ["3Y", "5Y", "10Y"];
/** Colour tokens by position: the main security in the chart's line colour, the comparisons in the series palette. */
const COLORS = ["--chart-line", "--series-2", "--series-1", "--series-4", "--series-3", "--series-5", "--series-6", "--series-8"];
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
    const ids = [self, ...peers];
    const color = (tk: string) => COLORS[ids.indexOf(tk)] || "--chart-line";
    const swatch = (tk: string) => sw(color(tk), "■ ");
    // Staged definition: period, return mode, the comparisons and the date ranges; Apply & Reload (or Enter) runs it.
    const st = staged({ period, mode, peers: peers.join(" "), ranges: savedRanges().join(",") }, (s) => {
      save(RANGES_KEY, s.ranges.split(",").filter(Boolean));
      go({ period: s.period, mode: s.mode, peers: s.peers.split(" ").filter(Boolean) });
    });
    const stPeers = () => st.val.peers.split(" ").filter(Boolean);
    const add = el("input", { class: "field", placeholder: t("+ ativo (VALE3, SPY US, ^BVSP)", "+ security (VALE3, SPY US, ^BVSP)"),
                              style: { textTransform: "uppercase" } }) as HTMLInputElement;
    add.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const extra = securities(add.value.trim().toUpperCase().split(/[\s,]+/).filter(Boolean), self).filter((x) => !stPeers().includes(x));
      if (extra.length) st.set("peers", [...stPeers(), ...extra].slice(0, MAX - 1).join(" "));
    });
    // The securities compared: one line each (colour, ticker, × removes a comparison), the add field under them.
    const secList = el("div", { class: "pf-seclist" });
    const paintSecs = () => secList.replaceChildren(...[self, ...stPeers()].map((tk) => el("div", { class: `pf-sec${ids.includes(tk) ? "" : " staged"}`, "data-sec": tk },
      ids.includes(tk) ? swatch(tk) : el("span", { class: "pf-sw" }, "+ "), el("span", { class: "pf-sec-t" }, tk),
      tk !== self ? el("button", { type: "button", class: "ibtn sm", title: t("Remover da comparação", "Remove from the comparison"),
                                   onclick: () => { st.set("peers", stPeers().filter((p) => p !== tk).join(" ")); paintSecs(); } }, "×") : null)));
    paintSecs();
    add.addEventListener("keydown", (e) => { if (e.key === "Enter") paintSecs(); }, { capture: false });
    // Date Ranges: the columns of the "by period" table, removable and reorderable (drag the ⠿ handle).
    const rangeList = el("div", { class: "pf-ranges" });
    const ranges = () => st.val.ranges.split(",").filter(Boolean);
    const paintRanges = () => {
      const r = ranges();
      rangeList.replaceChildren(el("div", { class: "pf-rh" }, t("Datas selecionadas", "Selected Dates")), ...r.map((k, i) => {
        const row = el("div", { class: "pf-range", draggable: "true", "data-i": String(i) },
          el("span", { class: "pf-grip", title: t("Arraste para reordenar", "Drag to reorder") }, "⠿"), el("span", { class: "pf-sec-t" }, k),
          el("button", { type: "button", class: "ibtn sm", title: t("Remover", "Remove"), disabled: r.length < 2,
                         onclick: () => { st.set("ranges", r.filter((x) => x !== k).join(",")); paintRanges(); } }, "×"));
        row.addEventListener("dragstart", (e) => { e.dataTransfer?.setData("text/plain", String(i)); });
        row.addEventListener("dragover", (e) => e.preventDefault());
        row.addEventListener("drop", (e) => {
          e.preventDefault();
          const from = Number(e.dataTransfer?.getData("text/plain"));
          if (!Number.isFinite(from) || from === i) return;
          const n = [...r];
          const [x] = n.splice(from, 1);
          n.splice(i, 0, x);
          st.set("ranges", n.join(","));
          paintRanges();
        });
        return row;
      }));
    };
    paintRanges();
    const addRange: HTMLElement = el("button", { type: "button", class: "btn sm", "aria-haspopup": "menu",
      onclick: () => openMenu(addRange, TABLE.filter((k) => !ranges().includes(k)).map((k) => ({ label: k, run: () => { st.set("ranges", [...ranges(), k].join(",")); paintRanges(); } })),
        { plain: true }) }, t("Adicionar ▾", "Add ▾"));
    v.tool.replaceChildren();
    const sh = reportShell(v, navigator(t("Navegador de retorno", "Return Navigator"), st.apply,
      navSec(t("Definição do relatório", "Report Definition"),
        navRow(t("Período", "Period"), st.seg("period", PERIODS.map((p) => [p, p]))),
        navRow(t("Retorno", "Return"), st.seg("mode", [["tr", t("Total", "Total"), t("Proventos reinvestidos na data ex", "Proceeds reinvested on the ex date")], ["pr", t("Só preço", "Price only")]]))),
      navSec(t(`Ativos (até ${MAX})`, `Securities (up to ${MAX})`), secList, add),
      navSec(t("Intervalos de datas", "Date Ranges"), el("div", {}, addRange), rangeList),
      st.foot));
    sh.into(() => loading(v, t("preços e proventos", "prices and proceeds")));
    try {
      const d = await apiContract("tra.v1", `/api/tra?${qs({ tickers: ids.join(","), period })}`, { signal: v.signal });
      const items = d.items;
      if (!items.length) return sh.into(() => emptyState(v, `Sem histórico: ${Object.values(d.errors).join("; ")}`, `No history: ${Object.values(d.errors).join("; ")}`));

      // One card per security: its return in the current mode; securities without data stay listed with the reason.
      const chips = el("div", { class: "kpis sm" },
        ...items.map((a) => kpiCard(a.ticker, signed(a.metrics[mode]), a.name ?? null, signClass(a.metrics[mode]), a.name ?? a.ticker)),
        ...Object.entries(d.errors).map(([tk, msg]) => kpiCard(tk, t("sem dados", "no data"), String(msg), "down", String(msg))));
      for (const k of chips.querySelectorAll(".kpi-l")) k.prepend(swatch(k.textContent ?? ""));

      const box = el("div", { class: "chart-box" });
      const legend = el("span", { class: "pf-legend" }, mode === "tr"
        ? t("Retorno total, % desde ", "Total return, % since ") : t("Só preço, % desde ", "Price only, % since "),
        items[0].metrics.since.split("-").reverse().join("/"),
        mode === "tr" && items[0].metrics.div_contrib ? `   ┄ ${self} ${t("só preço", "price only")}` : "");
      const chartArea = el("div", { class: "pf-chart", style: { height: "300px" } }, el("div", { class: "chart-wrap" }, box));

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
        ...savedRanges().map((k): Col<any> => ({ key: k, label: LONG.includes(k) ? `${k} ${t("a.a.", "p.a.")}` : k, num: true, heat: true, fmt: (x) => signed(x) })),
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
      const SG: Record<string, string> = { tr: t("Retorno", "Return"), pr: t("Retorno", "Return"), div_contrib: t("Retorno", "Return"), tr_ann: t("Retorno", "Return"),
        vol: t("Risco", "Risk"), max_drawdown: t("Risco", "Risk"), dy_12m: t("Proventos", "Proceeds"), n_divs: t("Proventos", "Proceeds") };
      sh.show(el("div", { class: "pf-page" }, chips,
        card(t("Retorno acumulado", "Cumulative return"), legend, chartArea),
        card(t("Resumo", "Summary"), null, findable(groupHead(table(sumRows, shownCols("TRA", sumCols), { sortable: true }), shownCols("TRA", sumCols), (k) => SG[k] ?? null))),
        card(mode === "tr" ? t("Retorno total por período", "Total return by period") : t("Retorno de preço por período", "Price return by period"), null,
          findable(groupHead(table(perRows, perCols, { sortable: true }), perCols, (k) => (k === "ticker" ? null : mode === "tr" ? t("Retorno total", "Total return") : t("Só preço", "Price only"))))),
        card(t("Por ano civil (* = parcial)", "By calendar year (* = partial)"), null, findable(table(yrRows, yrCols))),
        el("div", { class: "note" }, bases.join(" · "), notes.length ? ` · ${notes.join(" · ")}` : "")));

      sh.bar.loaded(sumCols);
      const chart = makeChart(v, box);
      const pctFmt = { type: "custom" as const, formatter: (x: number) => `${num(x, 1)}%`, minMove: 0.01 };
      const pts = (a: any, s: number[]) => a.dates.map((dt: string, i: number) => ({ time: dt as Time, value: (s[i] - 1) * 100 }));
      const painted: [any, string][] = [];
      // Comparisons first so the main security is drawn on top.
      for (const a of [...items].reverse()) {
        const s = chart.addSeries(LineSeries, { lineWidth: a.ticker === self ? 2 : 1, priceLineVisible: false, priceFormat: pctFmt });
        s.setData(pts(a, a[mode]));
        painted.push([s, color(a.ticker)]);
      }
      const main = items.find((a) => a.ticker === self);
      if (mode === "tr" && main?.metrics.div_contrib) {
        const s = chart.addSeries(LineSeries, { lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false, priceFormat: pctFmt });
        s.setData(pts(main, main.pr));
        painted.push([s, color(self)]);
      }
      themeChart(v, chart, painted);
      chart.timeScale().fitContent();
      v.subtitle(main?.name ?? self);
      if (m?.usage.export !== false) v.setExport(() => tableExport(`retorno_${ids.join("_")}_${period}`, sumRows, sumCols), { manifests: [d.manifest] });
      v.status({ source: [...new Set(items.flatMap((a) => a.sources))].join(" + "),
                 base: `${mode === "tr" ? t("retorno total", "total return") : t("só preço", "price only")} · ${period}`,
                 ...(m?.stale ? { badge: "stale" as const, badgeText: t("desatualizado", "stale") } : { badge: "fresh" as const, badgeText: t("calculado", "computed") }) });
    } catch (e) {
      sh.into(() => showError(v, e));
    }
  },
});
