// CHART (price history), SERIES (macro time series) and MACRO (monitor tiles).
import {
  CandlestickSeries, HistogramSeries, LineSeries, createChart, type IChartApi, type Time,
} from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, signClass, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, sparkline } from "../ui";

const PERIODS = ["1M", "3M", "6M", "YTD", "1Y", "2Y", "5Y", "MAX"];

function cutoff(p: string): string {
  const d = new Date();
  if (p === "YTD") return `${d.getFullYear()}-01-01`;
  if (p === "MAX") return "0000";
  const n = Number(p.slice(0, -1));
  if (p.endsWith("M")) d.setMonth(d.getMonth() - n);
  else d.setFullYear(d.getFullYear() - n);
  return d.toISOString().slice(0, 10);
}

const cssVar = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

function makeChart(v: View, box: HTMLElement): IChartApi {
  const chart = createChart(box, {
    autoSize: true,
    layout: { background: { color: cssVar("--bg-panel") }, textColor: cssVar("--text-secondary"),
              fontFamily: cssVar("--mono"), attributionLogo: true },
    grid: { vertLines: { color: cssVar("--chart-grid") }, horzLines: { color: cssVar("--chart-grid") } },
    rightPriceScale: { borderColor: cssVar("--border") },
    timeScale: { borderColor: cssVar("--border") },
    crosshair: { mode: 0 },
    localization: { locale: "pt-BR", priceFormatter: (p: number) => num(p) },
  });
  v.onDispose(() => chart.remove());
  return chart;
}

function periodChips(v: View, current: string, extra: HTMLElement[] = []) {
  v.tool.replaceChildren(
    ...PERIODS.map((p) => el("button", { class: `chip ${p === current ? "on" : ""}`,
      onclick: () => v.retail([...v.ctx.tails.filter((x) => !PERIODS.includes(x)), p]) }, p)),
    ...extra);
}

// ------------------------------------------------------------------ CHART
register({
  name: "CHART",
  title: ["Gráfico de preços", "Price chart"],
  needsSecurity: true,
  tails: [...PERIODS, "ADJ", "RAW", "CANDLE", "VS"],
  aliases: ["GP", "G"],
  usage: "<TICKER> CHART [1M|3M|6M|YTD|1Y|2Y|5Y|MAX] [CANDLE] [ADJ] [VS <TICKER>]",
  help: [
    "Linha de preço diária + volume (CANDLE para candles). VS <TICKER> sobrepõe outro ativo em linha pontilhada, ambos rebaseados a 100. Fontes: COTAHIST importado manualmente (IMPORT) tem prioridade; brapi completa os últimos ~3 meses. ADJ sobrepõe a série ajustada por proventos calculada internamente (fator 1 − D/P na data-com). A base é impressa no gráfico.",
    "Daily price line + volume (CANDLE for candles). VS <TICKER> overlays another security as a dotted line, both rebased to 100. Manually imported COTAHIST (IMPORT) takes priority; brapi fills the last ~3 months. ADJ overlays the in-house dividend-adjusted series (factor 1 − D/P on the cum date). The base is printed on the chart.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const period = tails.find((x) => PERIODS.includes(x)) ?? "1Y";
    const adj = tails.includes("ADJ");
    const candle = tails.includes("CANDLE");
    const vsAt = tails.indexOf("VS");
    const vs = vsAt >= 0 ? tails[vsAt + 1] : undefined;
    const toggle = (k: string) => v.retail(tails.includes(k) ? tails.filter((x) => x !== k) : [...tails, k]);
    const vsInput = el("input", { placeholder: t("vs ticker", "vs ticker"), value: vs ?? "", style: { width: "80px", textTransform: "uppercase" } }) as HTMLInputElement;
    vsInput.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const base = vsAt >= 0 ? [...tails.slice(0, vsAt), ...tails.slice(vsAt + 2)] : tails;
      v.retail(vsInput.value.trim() ? [...base, "VS", vsInput.value.trim().toUpperCase()] : base);
    });
    periodChips(v, period, [
      el("span", { style: { width: "6px" } }),
      el("button", { class: `chip ${candle ? "on" : ""}`, title: t("Candles", "Candles"), onclick: () => toggle("CANDLE") }, "Candle"),
      el("button", { class: `chip ${adj ? "on" : ""}`, title: t("Sobrepor série ajustada por proventos", "Overlay dividend-adjusted series"), onclick: () => toggle("ADJ") }, "ADJ"),
      vsInput,
      el("button", { class: "chip", title: t("Importar COTAHIST (manual)", "Import COTAHIST (manual)"), onclick: () => v.run("IMPORT") }, "IMPORT"),
    ]);
    loading(v, "brapi / COTAHIST");
    try {
      const [d, dv] = await Promise.all([
        api(`/api/prices/${v.ctx.security}`, { signal: v.signal }),
        vs ? api(`/api/prices/${vs}`, { signal: v.signal }).catch(() => null) : Promise.resolve(null),
      ]);
      const from = cutoff(period);
      const bars = d.bars.filter((b: any) => b.date >= from && b.close != null);
      if (!bars.length) {
        return emptyState(v, `Sem preços para ${v.ctx.security} — importe um COTAHIST (B3, download manual)`,
          `No prices for ${v.ctx.security} — import a COTAHIST file (B3, manual download)`, ["IMPORT"]);
      }
      const last = bars[bars.length - 1], first = bars[0];
      const chg = last.close / first.close - 1;
      const cmp = dv ? dv.bars.filter((b: any) => b.date >= first.date && b.close != null) : [];
      const norm = cmp.length > 0;
      const base = norm ? t("base: rebaseado a 100", "base: rebased to 100")
        : adj ? t("base: ajustado por proventos (JCP bruto)", "base: dividend-adjusted (gross JCP)") : t("base: não ajustado", "base: unadjusted");
      const legend = el("div", { class: "chart-legend" },
        el("span", { style: { background: "var(--chart-line)", display: "inline-block", width: "8px", height: "8px", marginRight: "4px" } }),
        `${v.ctx.security} BZ Equity  ${num(last.close)} `, el("span", { class: signClass(chg) }, `${chg > 0 ? "+" : ""}${num(chg * 100, 2)}%`),
        norm ? el("span", {}, "   ", el("span", { style: { borderTop: "2px dotted #aaa", display: "inline-block", width: "14px", verticalAlign: "middle", marginRight: "4px" } }),
          `${vs} BZ Equity  ${num(cmp[cmp.length - 1].close)} ${num((cmp[cmp.length - 1].close / cmp[0].close - 1) * 100, 2)}%`) : null,
        el("div", { class: "muted" }, `${d.sources.join(" + ")} · ${base} · BRL`));
      const box = el("div", { class: "chart-box" });
      v.body.replaceChildren(el("div", { class: "chart-wrap" }, legend, box));
      const chart = makeChart(v, box);
      const scale = (x: number, b0: number) => (norm ? (x / b0) * 100 : x);
      if (candle && !norm) {
        const candles = chart.addSeries(CandlestickSeries, {
          upColor: cssVar("--up"), downColor: cssVar("--down"), borderVisible: false, wickUpColor: cssVar("--up"), wickDownColor: cssVar("--down"),
        });
        candles.setData(bars.map((b: any) => ({ time: b.date as Time, open: b.open ?? b.close, high: b.high ?? b.close, low: b.low ?? b.close, close: b.close })));
      } else {
        const line = chart.addSeries(LineSeries, { color: cssVar("--chart-line"), lineWidth: 1, priceLineVisible: false });
        line.setData(bars.map((b: any) => ({ time: b.date as Time, value: scale(b.close, first.close) })));
      }
      if (norm) {
        const cl = chart.addSeries(LineSeries, { color: "#9a9a9a", lineWidth: 1, lineStyle: 1, priceLineVisible: false });
        cl.setData(cmp.map((b: any) => ({ time: b.date as Time, value: scale(b.close, cmp[0].close) })));
      }
      if (adj && !norm) {
        const line = chart.addSeries(LineSeries, { color: cssVar("--editable"), lineWidth: 1, title: "ADJ", priceLineVisible: false });
        line.setData(bars.map((b: any) => ({ time: b.date as Time, value: b.adj_close })));
      }
      const vol = chart.addSeries(HistogramSeries, { priceScaleId: "", priceFormat: { type: "volume" }, color: cssVar("--chart-volume"), lastValueVisible: false, priceLineVisible: false });
      vol.priceScale().applyOptions({ scaleMargins: { top: 0.88, bottom: 0 } });
      vol.setData(bars.map((b: any) => ({ time: b.date as Time, value: b.volume ?? 0 })));
      chart.timeScale().fitContent();
      v.setExport(() => ({ name: `${v.ctx.security}_${period}`, header: ["date", "open", "high", "low", "close", "adj_close", "volume", "source"],
        rows: bars.map((b: any) => [b.date, b.open, b.high, b.low, b.close, b.adj_close, b.volume, b.source]) }));
      const src = d.sources.join(" + ");
      v.status({ source: src, event: last.date, ingested: d.ingested_at, base,
                 ...sourceBadge(src, d.ingested_at, 60 * 24, (d.errors ?? []).length > 0) });
      if (d.errors?.length) v.subtitle(t("aviso: ", "warning: ") + d.errors[0]);
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ SERIES
register({
  name: "SERIES",
  title: ["Série temporal", "Time series"],
  tails: PERIODS,
  usage: "SERIES SGS:<código> | FRED:<id> [período]",
  help: [
    "Gráfico de uma série macro: SGS do Banco Central (ex.: SGS:432 Selic meta, SGS:13522 IPCA 12m) ou FRED (exige FRED_API_KEY).",
    "Chart of a macro series: BCB SGS (e.g. SGS:432 Selic target, SGS:13522 IPCA 12m) or FRED (needs FRED_API_KEY).",
  ],
  async render(v) {
    const id = v.ctx.tails.find((x) => x.includes(":"));
    if (!id) return emptyState(v, "Informe a série, ex.: SERIES SGS:432", "Give a series id, e.g. SERIES SGS:432", ["SERIES SGS:432", "SERIES SGS:1"]);
    const period = v.ctx.tails.find((x) => PERIODS.includes(x)) ?? "5Y";
    periodChips(v, period);
    loading(v, id.split(":")[0]);
    try {
      const years = period === "MAX" ? 25 : Math.max(1, Math.ceil(Number(period.slice(0, -1)) / (period.endsWith("M") ? 12 : 1)) || 1);
      const s = await api(`/api/series/${encodeURIComponent(id)}?${qs({ years })}`, { signal: v.signal });
      const from = cutoff(period);
      const obs = s.obs.filter((o: any) => o.date >= from && o.value !== null);
      if (!obs.length) return emptyState(v, "Série sem observações no período", "No observations in this period");
      v.subtitle(`${s.label} (${s.unit})`);
      const box = el("div", { class: "chart-box" });
      const last = obs[obs.length - 1];
      v.body.replaceChildren(el("div", { class: "chart-wrap" },
        el("div", { class: "chart-legend" }, `${s.label} · ${num(last.value, 4)} ${s.unit} · ${date(last.date)} · ${s.source}`), box));
      const chart = makeChart(v, box);
      const line = chart.addSeries(LineSeries, { color: cssVar("--editable"), lineWidth: 2, priceFormat: { type: "price", precision: 4, minMove: 0.0001 } });
      line.setData(obs.map((o: any) => ({ time: o.date as Time, value: o.value })));
      chart.timeScale().fitContent();
      v.setExport(() => ({ name: id.replace(":", "_"), header: ["date", "value"], rows: obs.map((o: any) => [o.date, o.value]) }));
      v.status({ source: s.source, event: last.date, ingested: s.ingested_at, base: s.unit, ...sourceBadge(s.source, s.ingested_at, 60 * 12, s.stale) });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ MACRO
register({
  name: "MACRO",
  title: ["Monitor macro", "Macro monitor"],
  tails: ["BR", "US"],
  aliases: ["ECO"],
  usage: "MACRO BR | MACRO US",
  help: [
    "Painel de indicadores: BR via SGS/BCB (Selic, CDI, IPCA, IGP-M, PTAX, reservas, IBC-Br); US via FRED (requer chave gratuita em FRED_API_KEY). Cada bloco mostra data do evento, horário de ingestão e selo de atualização. Clique para abrir o gráfico.",
    "Indicator board: BR via BCB SGS (Selic, CDI, IPCA, IGP-M, PTAX, reserves, IBC-Br); US via FRED (free key in FRED_API_KEY). Each tile shows event date, ingestion time and a freshness badge. Click to chart.",
  ],
  async render(v) {
    const region = v.ctx.tails[0] === "US" ? "US" : "BR";
    v.tool.replaceChildren(...["BR", "US"].map((r) =>
      el("button", { class: `chip ${r === region ? "on" : ""}`, onclick: () => v.retail([r]) }, r)));
    loading(v, region === "BR" ? "BCB SGS" : "FRED");
    try {
      const d = await api(`/api/macro/${region}`, { signal: v.signal });
      const tiles = d.tiles.map((x: any) => {
        if (x.error) {
          return el("div", { class: "tile", style: { borderColor: "var(--down)" } },
            el("div", { class: "t" }, x.id), el("div", { class: "m", style: { whiteSpace: "normal" } }, x.error));
        }
        const delta = x.last && x.prev ? x.last.value - x.prev.value : null;
        const fresh = sourceBadge(x.source, x.ingested_at, 60 * 12, x.stale);
        return el("div", { class: "tile", tabindex: "0", title: `${x.id} · ${t("ingerido", "ingested")} ${x.ingested_at ?? "—"}`,
                           onclick: () => v.run(`SERIES ${x.id}`), onkeydown: (e: KeyboardEvent) => e.key === "Enter" && v.run(`SERIES ${x.id}`) },
          el("div", { class: "t" }, `${x.label} · ${x.unit}`),
          el("div", { class: "m" },
            el("span", { class: "v" }, x.last ? num(x.last.value, x.unit.includes("mi") || x.unit === "índice" ? 1 : x.unit.includes("R$") ? 4 : 2) : "—"),
            sparkline(x.spark, 70, 22)),
          el("div", { class: "m" },
            el("span", { class: signClass(delta) }, delta !== null ? `${delta >= 0 ? "+" : ""}${num(delta, 2)}` : ""),
            el("span", {}, x.last ? date(x.last.date) : ""),
            el("span", { class: `badge ${fresh.badge}` }, fresh.badgeText ?? "")));
      });
      fill(v.body, el("div", { class: "tiles" }, tiles),
        region === "BR" ? el("div", { class: "note" }, t("Focus (expectativas) e calendário de divulgações: pendentes (Fase 2 do roteiro).", "Focus expectations and release calendar: pending (roadmap phase 2).")) : null);
      v.setExport(() => ({ name: `macro_${region}`, header: ["id", "label", "unit", "date", "value", "source", "ingested_at"],
        rows: d.tiles.filter((x: any) => x.last).map((x: any) => [x.id, x.label, x.unit, x.last.date, x.last.value, x.source, x.ingested_at]) }));
      const ing = d.tiles.map((x: any) => x.ingested_at).filter(Boolean).sort()[0];
      const src = d.tiles[0]?.source ?? "";
      v.status({ source: src, ingested: ing, ...sourceBadge(src, ing, 60 * 12) });
    } catch (e) {
      showError(v, e);
    }
  },
});
