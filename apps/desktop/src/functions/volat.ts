// VAT (volume at time) and VBAR (volume bars by interval), from intraday bars. VAT draws today's volume in each time
// slot against the average of the previous sessions and both cumulated (RVOL, projected day); VBAR draws every bar's
// volume coloured by direction under the price, with the session totals and the largest bars. Data and formulas: worker
// volat.py, /api/volat/<sec>.
import { HistogramSeries, LineSeries, type Time, type UTCTimestamp } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { cssVar, onThemeChange } from "../design/theme";
import { big, date, num, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge } from "../ui";
import { makeChart } from "./charts";
import { tokenSeries } from "./seriespaint";
import "./volat.css";

export type VolView = "vat" | "vbar";
export interface VolOpts { bar: string; range: string; days: number }

const BARS_IV: Record<string, string> = { "1MIN": "1m", "2MIN": "2m", "5MIN": "5m", "15MIN": "15m", "30MIN": "30m", "1H": "1h", "90MIN": "90m" };
const RANGES_IV: Record<string, string> = { "1D": "1d", "5D": "5d", "1M": "1mo", "3M": "3mo" };
const DAYS = [5, 10, 20, 40, 60];
const DEFAULTS: Record<VolView, VolOpts> = { vat: { bar: "15MIN", range: "5D", days: 20 }, vbar: { bar: "5MIN", range: "5D", days: 20 } };

/** VAT reads <bar> and <n>D (sessions averaged, 1–60); VBAR reads <bar> and 1D / 5D / 1M / 3M. */
export function volArgs(words: string[], view: VolView): VolOpts {
  const out = { ...DEFAULTS[view] };
  for (const raw of words) {
    const x = raw.toUpperCase();
    const n = /^(\d+)D$/.exec(x);
    if (x in BARS_IV) out.bar = x;
    else if (view === "vbar" && x in RANGES_IV) out.range = x;
    else if (view === "vat" && n) out.days = Math.min(60, Math.max(1, Number(n[1])));
  }
  return out;
}

export function volWords(o: VolOpts, view: VolView): string[] {
  const d = DEFAULTS[view];
  return [...(o.bar !== d.bar ? [o.bar] : []), ...(view === "vbar" && o.range !== d.range ? [o.range] : []),
    ...(view === "vat" && o.days !== d.days ? [`${o.days}D`] : [])];
}

const nf = (x: number | null | undefined, d = 2) => (x == null || !Number.isFinite(x) ? "—" : num(x, d));
const vol = (x: number | null | undefined) => (x == null || !Number.isFinite(x) ? "—" : big(x, 1));
const times = (x: number | null | undefined) => (x == null ? "—" : `${nf(x)}×`);
const hhmm = (m: number) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;

function toolbar(v: View, view: VolView, o: VolOpts) {
  const go = (patch: Partial<VolOpts>) => v.retail(volWords({ ...o, ...patch }, view));
  v.tool.replaceChildren(
    el("label", {}, t("Barra ", "Bar "), el("select", { class: "field sm", "aria-label": t("Tamanho da barra", "Bar size"),
      onchange: (e: Event) => go({ bar: (e.target as HTMLSelectElement).value }) },
      ...Object.keys(BARS_IV).map((b) => el("option", { value: b, selected: b === o.bar }, b)))),
    ...(view === "vbar"
      ? Object.keys(RANGES_IV).map((r) => el("button", { type: "button", class: "chip", "aria-pressed": String(r === o.range), onclick: () => go({ range: r }) }, r))
      : [el("label", {}, t("Média de ", "Average of "), el("select", { class: "field sm", "aria-label": t("Pregões na média", "Sessions averaged"),
        onchange: (e: Event) => go({ days: Number((e.target as HTMLSelectElement).value) }) },
        ...[...new Set([...DAYS, o.days])].sort((x, y) => x - y).map((n) => el("option", { value: n, selected: n === o.days }, t(`${n} pregões`, `${n} sessions`)))))]),
    el("button", { type: "button", class: "btn sm", onclick: () => v.retail(volWords(o, view)) }, t("Atualizar", "Refresh")),
    el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run(`${v.ctx.security ?? ""} ${view === "vat" ? "VBAR" : "VAT"}`) }, view === "vat" ? "VBAR" : "VAT"),
  );
}

const strip = (items: [string, string][]) => el("div", { class: "scr-strip volat-strip" }, ...items.map(([k, val]) =>
  el("span", { class: "scr-si" }, el("span", { class: "scr-k" }, k), el("span", { class: "scr-v" }, val))));

const table = (head: string[], rows: (string | HTMLElement)[][]) => el("table", { class: "grid lined" },
  el("thead", {}, el("tr", {}, ...head.map((h, i) => el("th", { class: i ? "n" : "" }, h)))),
  el("tbody", {}, ...rows.map((r) => el("tr", {}, ...r.map((c, i) => el("td", { class: i ? "n" : "" }, c))))));

const legend = (items: [string, string][]) => el("div", { class: "volat-legend" }, ...items.map(([label, token]) => {
  const s = el("span", {}, label);
  s.style.setProperty("--volat-key", `var(${token})`);
  return s;
}));

function drawVat(v: View, d: any) {
  const chartEl = el("div", { class: "volat-chart" });
  fill(v.body, el("div", { class: "volat" },
    strip([
      [t(`Pregão de ${date(d.date)} até ${d.last_time}`, `Session of ${date(d.date)} to ${d.last_time}`), vol(d.today_total)],
      [t("Média até a hora", "Average to that time"), vol(d.avg_to_time)], ["RVOL", times(d.rvol)],
      [t("Média do pregão inteiro", "Average full session"), vol(d.avg_day)], [t("Projeção do dia", "Projected day"), vol(d.projected)],
      [t("Pregões na média", "Sessions averaged"), `${d.sessions} (${date(d.from)} – ${date(d.to)})`],
    ]),
    legend([[t("Volume de hoje", "Today's volume"), "--series-1"], [t("Média no horário", "Average at time"), "--warn"],
      [t("Acumulado hoje", "Cumulative today"), "--series-3"], [t("Acumulado médio", "Cumulative average"), "--series-4"]]),
    chartEl,
    el("div", { class: "volat-note" }, t(
      `Horários da bolsa (${d.zone === "US" ? "Nova York" : d.zone === "B3" ? "Brasília" : "UTC"}), início de cada barra de ${d.interval}. RVOL = acumulado de hoje ÷ acumulado médio até o mesmo horário; a projeção multiplica o pregão médio pelo RVOL.`,
      `Exchange clock (${d.zone === "US" ? "New York" : d.zone === "B3" ? "Brasília" : "UTC"}), start of each ${d.interval} bar. RVOL = today's cumulative ÷ average cumulative to the same time; the projection scales the average session by RVOL.`)
      + (d.note ? ` ${d.note}` : "")),
    table([t("Hora", "Time"), t("Hoje", "Today"), t("Média", "Average"), t("Hoje ÷ média", "Today ÷ avg"), t("Acum. hoje", "Cum. today"), t("Acum. média", "Cum. avg"), t("Amostras", "Samples")],
      d.rows.map((r: any) => [r.time, vol(r.today), vol(r.avg), times(r.ratio), vol(r.cum_today), vol(r.cum_avg), String(r.samples)])),
  ));

  const chart = makeChart(v, chartEl);
  const label = (x: Time) => hhmm(Math.floor((x as number) / 60));
  chart.applyOptions({ timeScale: { timeVisible: true, tickMarkFormatter: label }, localization: { timeFormatter: label, priceFormatter: (p: number) => big(p, 1) } });
  const at = (r: any) => (r.minute * 60) as UTCTimestamp as Time;
  const points = (key: string) => d.rows.map((r: any) => (r[key] == null ? { time: at(r) } : { time: at(r), value: r[key] }));
  const bar = tokenSeries(v, chart.addSeries(HistogramSeries, { color: cssVar("--series-1"), priceLineVisible: false, lastValueVisible: false }, 0), "--series-1");
  bar.setData(points("today"));
  const line = (key: string, token: string, pane: number) => {
    const s = tokenSeries(v, chart.addSeries(LineSeries, { color: cssVar(token), lineWidth: 2, priceLineVisible: false }, pane), token);
    s.setData(points(key));
  };
  line("avg", "--warn", 0);
  line("cum_today", "--series-3", 1);
  line("cum_avg", "--series-4", 1);
  chart.panes().forEach((p, i) => p.setStretchFactor(i === 0 ? 3 : 2));
  chart.timeScale().fitContent();
  v.setExport(() => ({
    name: `vat_${d.security}_${d.interval}`,
    header: [t("Hora", "Time"), t("Hoje", "Today"), t("Média", "Average"), t("Acum. hoje", "Cum. today"), t("Acum. média", "Cum. avg"), t("Amostras", "Samples")],
    rows: d.rows.map((r: any) => [r.time, r.today, r.avg, r.cum_today, r.cum_avg, r.samples]),
  }));
}

function drawVbar(v: View, d: any) {
  const chartEl = el("div", { class: "volat-chart" });
  const fmt = new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR", { timeZone: "UTC", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  // The exchange's wall clock as if it were UTC, so the axis reads in exchange time.
  const wall = (b: any) => Math.floor(Date.parse(`${b.date}T${hhmm(b.minute)}:00Z`) / 1000);
  const at = (b: any) => wall(b) as UTCTimestamp as Time;
  const last = d.days[d.days.length - 1];
  fill(v.body, el("div", { class: "volat" },
    strip([
      [t(`Volume de ${date(last.date)}`, `Volume on ${date(last.date)}`), vol(last.volume)], [t("VWAP do dia", "Day VWAP"), nf(last.vwap)],
      [t("Último", "Last"), nf(last.close)], [t("Barra média", "Average bar"), vol(d.mean)],
      [t("Barras", "Bars"), String(d.bars.length)],
    ]),
    legend([[t("Preço", "Price"), "--series-1"], ["VWAP", "--warn"], [t("Volume (barra de alta)", "Volume (up bar)"), "--up"], [t("Volume (barra de baixa)", "Volume (down bar)"), "--down"]]),
    chartEl,
    el("div", { class: "volat-note" }, t(`Horários da bolsa; barra de ${d.interval}. Alta = fechamento ≥ abertura; VWAP reinicia a cada pregão (preço típico).`,
      `Exchange clock; ${d.interval} bars. Up = close ≥ open; VWAP restarts every session (typical price).`) + (d.note ? ` ${d.note}` : "")),
    el("div", { class: "volat-tables" },
      table([t("Pregão", "Session"), "Volume", t("Vol. alta", "Up vol."), "VWAP", t("Fech.", "Close"), t("Var. %", "Chg %")],
        [...d.days].reverse().map((r: any) => [date(r.date), vol(r.volume), vol(r.up_volume), nf(r.vwap), nf(r.close), nf(r.change_pct)])),
      table([t("Maiores barras", "Largest bars"), "Volume", t("× média", "× average"), t("Fech.", "Close")],
        d.top.map((r: any) => [fmt.format(new Date(wall(r) * 1000)), vol(r.volume), times(r.multiple), nf(r.close)]))),
  ));

  const chart = makeChart(v, chartEl);
  chart.applyOptions({ timeScale: { timeVisible: true, secondsVisible: false } });
  const line = tokenSeries(v, chart.addSeries(LineSeries, { color: cssVar("--series-1"), lineWidth: 2, priceLineVisible: false }, 0), "--series-1");
  line.setData(d.bars.map((b: any) => ({ time: at(b), value: b.close })));
  const vw = tokenSeries(v, chart.addSeries(LineSeries, { color: cssVar("--warn"), lineWidth: 1, priceLineVisible: false }, 0), "--warn");
  vw.setData(d.bars.map((b: any) => (b.vwap == null ? { time: at(b) } : { time: at(b), value: b.vwap })));
  const hist = chart.addSeries(HistogramSeries, { priceLineVisible: false, lastValueVisible: false, priceFormat: { type: "volume" } }, 1);
  const paint = () => hist.setData(d.bars.map((b: any) => ({ time: at(b), value: b.volume, color: cssVar(b.up ? "--up" : "--down") })));
  paint();
  v.onDispose(onThemeChange(paint));
  chart.panes().forEach((p, i) => p.setStretchFactor(i === 0 ? 3 : 2));
  chart.timeScale().fitContent();
  v.setExport(() => ({
    name: `vbar_${d.security}_${d.interval}`,
    header: [t("Data", "Date"), t("Hora", "Time"), t("Abertura", "Open"), t("Fech.", "Close"), "Volume", "VWAP"],
    rows: d.bars.map((b: any) => [b.date, hhmm(b.minute), b.open, b.close, b.volume, b.vwap]),
  }));
}

function screen(view: VolView) {
  const seqs = new WeakMap<View, number>();
  return async (v: View) => {
    const sec = v.ctx.security!;
    const o = volArgs(v.ctx.tails, view);
    toolbar(v, view, o);
    const seq = (seqs.get(v) ?? 0) + 1;
    seqs.set(v, seq);
    v.subtitle(`${sec} · ${o.bar}`);
    loading(v, sec);
    try {
      const d = await api<any>(`/api/volat/${encodeURIComponent(sec)}?${qs({ view, interval: BARS_IV[o.bar],
        days: view === "vat" ? o.days : undefined, range: view === "vbar" ? RANGES_IV[o.range] : undefined })}`, { signal: v.signal, timeoutMs: 60_000 });
      if (seqs.get(v) !== seq || v.signal.aborted) return;
      if (view === "vat") drawVat(v, d); else drawVbar(v, d);
      v.status({ source: d.source, base: t("barras intradiárias", "intraday bars"), ingested: d.computed_at, ...sourceBadge(d.source, d.computed_at, 30) });
    } catch (e) {
      if (seqs.get(v) === seq) showError(v, e);
    }
  };
}

register({
  name: "VAT",
  title: ["Volume por horário", "Volume at time"],
  needsSecurity: true,
  tails: ["5MIN", "15MIN", "30MIN", "1H", "5D", "10D", "20D", "40D", "60D"],
  usage: "<TICKER> VAT [5MIN|15MIN|30MIN|1H] [<n>D]",
  examples: ["PETR4 VAT", "AAPL.US VAT 30MIN 10D", "BTC-USD.CRYPTO VAT 1H"],
  help: [
    "Padrão intradiário de volume: em cada horário, o volume de hoje contra a média dos pregões anteriores (20D por padrão) e os dois acumulados, com o RVOL (acumulado de hoje ÷ média até a mesma hora) e a projeção do volume do dia. Um pregão entra na média de um horário só quando negociou antes e depois dele. A fonte pode guardar menos história que a pedida (o Yahoo: 60 dias em barras abaixo de 1 hora); a tela diz quantos pregões entraram.",
    "Intraday volume pattern: at each time of day, today's volume against the average of the previous sessions (20D by default) and both cumulated, with RVOL (today's cumulative ÷ average to the same time) and the projected day volume. A session counts at a time only when it traded before and after it. The source may keep less history than asked (Yahoo: 60 days on bars under 1 hour); the screen says how many sessions were used.",
  ],
  render: screen("vat"),
});

register({
  name: "VBAR",
  title: ["Barras de volume por intervalo", "Volume bars by interval"],
  needsSecurity: true,
  tails: ["1MIN", "5MIN", "15MIN", "30MIN", "1H", "1D", "5D", "1M", "3M"],
  usage: "<TICKER> VBAR [1MIN|5MIN|15MIN|30MIN|1H] [1D|5D|1M|3M]",
  examples: ["PETR4 VBAR", "PETR4 VBAR 1MIN 1D", "AAPL.US VBAR 30MIN 1M"],
  help: [
    "Volume negociado por intervalo: o preço com o VWAP de cada pregão e, abaixo, o volume de cada barra em verde (alta) ou vermelho (baixa), os totais por pregão e as maiores barras com o múltiplo da média.",
    "Volume traded by interval: price with each session's VWAP and, below it, each bar's volume in green (up) or red (down), totals by session and the largest bars with their multiple of the average.",
  ],
  render: screen("vbar"),
});
