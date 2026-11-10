// SEAS — seasonality, as the launchpad "Custom Seasonality" chart: each calendar year's path rebased to the previous
// year's last close (% change, so years are comparable), the current year as a thick orange line and the previous
// years in blues, months on the time axis, a value tag per line on the right axis and a legend box at the bottom.
import { LineSeries, type ISeriesApi, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import type { PricesV1 } from "../contracts.gen";
import { register } from "../command";
import { date, num, t } from "../format";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge } from "../ui";
import { cssVar, makeChart } from "./charts";
import "./chartgrid.css";
import "./seassig.css";

const BACK = ["1Y", "2Y", "3Y", "4Y", "5Y"];
const REF = 2000; // leap year: every calendar day (29 Feb included) maps onto one shared axis
/** Current year, then 1..5 years ago (reference: orange, light blue, blue, steel blue, navy, slate). */
const COLORS = ["#f0a830", "#a9cbf7", "#6a97de", "#5a7ab1", "#3f5f8f", "#6b7488"];
/** Theme override for the previous years' lines (dark theme: greys, so they never read like its navy current year). */
const pastColors = () => cssVar("--chart-seas-past").split(",").map((x) => x.trim()).filter(Boolean);
/** Dashed average line: white, or the theme's --chart-seas-avg (modern-light: dark ink on the white panel). */
const avgColor = () => cssVar("--chart-seas-avg") || "#ffffff";

interface Prefs { n: number; avg: boolean; freq: "DAILY" | "WEEKLY"; sig: boolean; sigYears: number }
const prefs = (): Prefs => ({ n: 3, avg: false, freq: "DAILY", sig: true, sigYears: 15, ...load<Partial<Prefs>>("pbb.seas", {}) });

interface Pt { time: string; value: number }
interface Line {
  key: string; label: string; color: string; width: 1 | 2 | 3; dashed?: boolean;
  pts: Pt[]; last: number | null; issues: string[]; series?: ISeriesApi<"Line">;
}

const loc = () => (settings.lang === "en" ? "en-US" : "pt-BR");
const monShort = (m: number) => {
  const s = new Intl.DateTimeFormat(loc(), { month: "short", timeZone: "UTC" }).format(new Date(Date.UTC(REF, m - 1, 1))).replace(".", "");
  return s.charAt(0).toUpperCase() + s.slice(1);
};
/** "2000-03-15" (or the chart's BusinessDay / timestamp forms) -> [month, day]. */
function md(time: Time | string): [number, number] {
  if (typeof time === "string") return [+time.slice(5, 7), +time.slice(8, 10)];
  if (typeof time === "number") { const d = new Date(time * 1000); return [d.getUTCMonth() + 1, d.getUTCDate()]; }
  return [time.month, time.day];
}
const dayLabel = (time: Time | string) => {
  const [m, d] = md(time);
  return settings.lang === "en" ? `${monShort(m)} ${d}` : `${d} ${monShort(m)}`;
};
const signed = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, d)}`);

/** Last point at or before `time` (points are sorted by time). */
function valueAt(pts: Pt[], time: string): number | null {
  let lo = 0, hi = pts.length - 1, hit = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (pts[mid].time <= time) { hit = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return hit >= 0 ? pts[hit].value : null;
}

register({
  name: "SEAS",
  title: ["Sazonalidade", "Seasonality"],
  needsSecurity: true,
  aliases: ["SEAG"],
  tails: [...BACK, "AVG", "NOAVG", "DAILY", "WEEKLY", "SIG", "NOSIG"],
  examples: ["PETR4 SEAS", "IBOV.IDX SEAS", "USDBRL.FX SEAS", "BRENT.CMD SEAS 5Y AVG"],
  usage: "<TICKER> SEAS [1Y|2Y|3Y|4Y|5Y] [AVG] [WEEKLY] [NOSIG]",
  help: [
    "Sazonalidade: o caminho de cada ano civil rebaseado no último fechamento do ano anterior (variação %, para os anos ficarem comparáveis), com o ano atual em laranja e os N anos anteriores em tons de azul (1Y–5Y; padrão 3). AVG acrescenta a média dos anos anteriores (linha branca tracejada). Eixo de meses Jan–Dez, etiqueta com o último valor de cada linha no eixo direito e legenda com o acumulado no ano (YTD) do ano atual e o resultado de cada ano anterior; passe o mouse para ler todos os anos na mesma data. 'Chart Content' ou um clique na legenda liga/desliga linhas. Funciona com ações (preço de fechamento, sem proventos) e com índices, commodities e câmbio (IBOV.IDX, BRENT.CMD, USDBRL.FX, CDI.IDX). Anos sem histórico suficiente aparecem marcados como incompletos (ex.: sem o fechamento do ano anterior a base vira o 1º pregão do ano). Abaixo do gráfico, a significância por mês (e por dia da semana no modo diário) sobre 10–30 anos: média, mediana, % de alta, t e p contra zero e contra os demais meses (Welch), IC 95% por bootstrap e p ajustado por Holm; ● marca o mês com p de Holm < 5% contra zero e ○ contra os demais. NOSIG oculta.",
    "Seasonality: each calendar year's path rebased to the previous year's last close (% change, so years are comparable), with the current year in orange and the N previous years in blues (1Y–5Y; default 3). AVG adds the average of the previous years (dashed white line). Jan–Dec month axis, a tag with each line's last value on the right axis and a legend with the current year's YTD and each previous year's full-year result; hover to read every year on the same date. 'Chart Content' or a click on the legend toggles lines. Works for equities (closing price, dividends not reinvested) and for indices, commodities and FX (IBOV.IDX, BRENT.CMD, USDBRL.FX, CDI.IDX). Years without enough history are flagged as incomplete (e.g. without the prior year's close the base becomes the year's first session). Below the chart, per-month (and per-weekday in daily mode) significance over 10–30 years: mean, median, % up, t and p vs zero and vs the other months (Welch), bootstrap 95% CI and Holm-adjusted p; ● marks a month with Holm p < 5% vs zero and ○ vs the rest. NOSIG hides it.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    const p = prefs();
    const tails = v.ctx.tails;
    const back = tails.find((x) => BACK.includes(x));
    const n = back ? +back[0] : Math.min(5, Math.max(1, p.n));
    const avg = tails.includes("AVG") ? true : tails.includes("NOAVG") ? false : p.avg;
    const freq: "DAILY" | "WEEKLY" = tails.includes("WEEKLY") ? "WEEKLY" : tails.includes("DAILY") ? "DAILY" : p.freq;
    const sig = tails.includes("NOSIG") ? false : tails.includes("SIG") ? true : p.sig;
    const go = (o: Partial<Prefs>) => {
      const q = { n, avg, freq, sig, sigYears: p.sigYears, ...o };
      save("pbb.seas", q);
      v.retail([`${q.n}Y`, ...(q.avg ? ["AVG"] : []), ...(q.freq === "WEEKLY" ? ["WEEKLY"] : []), ...(q.sig ? [] : ["NOSIG"])]);
    };
    const hidden = new Set<string>();
    const ccBtn = el("button", { class: "seas-cc", title: t("Linhas exibidas", "Lines shown") }, "« Chart Content");
    const freqSel = el("select", { class: "cgrid-freq", title: t("Frequência dos pontos", "Point frequency"),
      onchange: (e: Event) => go({ freq: (e.target as HTMLSelectElement).value as Prefs["freq"] }) },
      el("option", { value: "DAILY" }, t("Diário", "Daily")), el("option", { value: "WEEKLY" }, t("Semanal", "Weekly"))) as HTMLSelectElement;
    freqSel.value = freq;
    v.tool.replaceChildren(
      ...BACK.map((b, i) => el("button", { class: `chip ${n === i + 1 ? "on" : ""}`, onclick: () => go({ n: i + 1 }),
        title: t(`Ano atual + ${i + 1} ano(s) anterior(es)`, `Current year + ${i + 1} previous year(s)`) }, b)),
      el("button", { class: `chip ${avg ? "on" : ""}`, onclick: () => go({ avg: !avg }), disabled: n < 2 ? true : undefined,
        title: t("Média dos anos anteriores (linha branca tracejada)", "Average of the previous years (dashed white line)") }, t("Média", "Avg")),
      freqSel,
      el("button", { class: `chip ${sig ? "on" : ""}`, onclick: () => go({ sig: !sig }),
        title: t("Significância estatística por mês / dia da semana (abaixo do gráfico)", "Statistical significance by month / weekday (below the chart)") }, t("Signif.", "Signif.")),
      el("span", { class: "seas-sp" }),
      ccBtn,
    );
    loading(v, "brapi / BCB SGS / FRED");
    let d: any;
    try {
      d = await api<PricesV1>(`/api/prices/${encodeURIComponent(sec)}?${qs({ years: n + 2 })}`, { signal: v.signal });
    } catch (e) {
      return showError(v, e);
    }
    const all: { date: string; close: number }[] = (d.bars ?? []).filter((b: any) => b.close != null && b.date)
      .map((b: any) => ({ date: String(b.date).slice(0, 10), close: +b.close }));
    if (!all.length) {
      return emptyState(v, `Sem histórico de preços para ${sec}${d.errors?.length ? ` — ${d.errors[0]}` : ""}`,
        `No price history for ${sec}${d.errors?.length ? ` — ${d.errors[0]}` : ""}`, [`${sec} CHART`]);
    }
    const Y = +all[all.length - 1].date.slice(0, 4);
    const firstDate = all[0].date;
    // Weekly: the last close of each 7-day block counted from 1 Jan, so no point crosses into another year.
    const pick = (ys: typeof all) => {
      if (freq === "DAILY") return ys;
      const out: typeof all = [];
      let last = -1;
      for (const b of ys) {
        const doy = Math.floor((Date.parse(`${b.date}T00:00:00Z`) - Date.UTC(+b.date.slice(0, 4), 0, 1)) / 864e5);
        const k = Math.floor(doy / 7);
        if (k === last) out[out.length - 1] = b;
        else { out.push(b); last = k; }
      }
      return out;
    };

    const lines: Line[] = [];
    for (let k = 0; k <= n; k++) {
      const y = Y - k;
      const label = k === 0 ? `${y} YTD` : `${t(k === 1 ? "1 ANO ATRÁS" : `${k} ANOS ATRÁS`, k === 1 ? "1 YR AGO" : `${k} YRS AGO`)} (${y})`;
      const line: Line = { key: String(y), label, color: (k === 0 ? cssVar("--chart-accent") : pastColors()[k - 1]) || COLORS[k], width: k === 0 ? 3 : k <= 3 ? 2 : 1, pts: [], last: null, issues: [] };
      lines.push(line);
      const ys = all.filter((b) => b.date.startsWith(`${y}-`));
      if (!ys.length) {
        line.issues.push(t(`${y}: sem dados (histórico desde ${date(firstDate)})`, `${y}: no data (history starts ${date(firstDate)})`));
        continue;
      }
      const prev = [...all].reverse().find((b) => b.date < `${y}-01-01`);
      const baseOk = !!prev && prev.date >= `${y - 1}-07-01`;
      const base = baseOk ? prev!.close : ys[0].close;
      if (!baseOk) line.issues.push(t(`${y}: sem o fechamento de ${y - 1} — base = 1º pregão (${date(ys[0].date)})`, `${y}: no ${y - 1} close — base = first session (${date(ys[0].date)})`));
      else if (ys[0].date > `${y}-02-15`) line.issues.push(t(`${y}: dados só a partir de ${date(ys[0].date)}`, `${y}: data only from ${date(ys[0].date)}`));
      if (k > 0 && ys[ys.length - 1].date < `${y}-12-15`) line.issues.push(t(`${y}: dados até ${date(ys[ys.length - 1].date)}`, `${y}: data up to ${date(ys[ys.length - 1].date)}`));
      const pts = pick(ys).map((b) => ({ time: `${REF}${b.date.slice(4)}`, value: (b.close / base - 1) * 100 }));
      if (baseOk && pts[0].time > `${REF}-01-01`) pts.unshift({ time: `${REF}-01-01`, value: 0 }); // every line starts at 0 on 1 Jan
      line.pts = pts;
      line.last = pts[pts.length - 1].value;
    }
    // Average of the previous years: on each day, the mean of every year that has started (values carried forward).
    if (avg && n >= 2) {
      const past = lines.slice(1).filter((l) => l.pts.length);
      const times = [...new Set(past.flatMap((l) => l.pts.map((x) => x.time)))].sort();
      const pts: Pt[] = [];
      for (const tm of times) {
        const vals = past.filter((l) => l.pts[0].time <= tm).map((l) => valueAt(l.pts, tm)).filter((x): x is number => x != null);
        if (vals.length >= Math.min(2, past.length)) pts.push({ time: tm, value: vals.reduce((s, x) => s + x, 0) / vals.length });
      }
      lines.push({ key: "avg", label: t(`MÉDIA ${past.length}A`, `AVG ${past.length}Y`), color: avgColor(), width: 1, dashed: true, pts,
        last: pts.length ? pts[pts.length - 1].value : null, issues: past.length < n ? [t(`média sobre ${past.length} de ${n} anos`, `average over ${past.length} of ${n} years`)] : [] });
    }

    // ---- chart
    const root = el("div", { class: "seas" });
    const chartWrap = el("div", { class: "seas-chart" });
    const box = el("div", { class: "seas-box" });
    const legend = el("div", { class: "seas-legend" });
    chartWrap.append(box, legend);
    const issues = lines.flatMap((l) => l.issues);
    fill(v.body, root);
    root.append(chartWrap, el("div", { class: "seas-years" }, `${t("Ano civil", "Calendar year")} ${Y}`));
    if (issues.length) root.append(el("div", { class: "seas-note" }, `${t("Incompleto", "Incomplete")}: ${issues.join(" · ")}`));
    if (sig) root.append(sigPanel(v, sec, freq, p.sigYears, (sigYears) => go({ sigYears })));
    const chart = makeChart(v, box);
    chart.applyOptions({
      timeScale: {
        fixLeftEdge: true, fixRightEdge: true, lockVisibleTimeRangeOnResize: true,
        tickMarkFormatter: (time: Time, type: number) => (type <= 1 ? monShort(md(time)[0]) : ""),
      },
      rightPriceScale: { scaleMargins: { top: 0.06, bottom: 0.2 } },
      localization: { locale: loc(), priceFormatter: (x: number) => num(x, 2), timeFormatter: (time: Time) => dayLabel(time) },
    });
    // Older years first so the current year draws on top.
    for (const l of [...lines].reverse()) {
      if (!l.pts.length) continue;
      l.series = chart.addSeries(LineSeries, {
        color: l.color, lineWidth: l.width, lineStyle: l.dashed ? 2 : 0, priceLineVisible: false, lastValueVisible: true,
        crosshairMarkerVisible: true, crosshairMarkerRadius: 3, priceFormat: { type: "price", precision: 2, minMove: 0.01 },
      });
      l.series.setData(l.pts.map((x) => ({ time: x.time as Time, value: x.value })));
    }
    // A full Jan..Dec axis even early in the year: the past years cover it; fit everything.
    chart.timeScale().fitContent();

    // ---- legend: "Normalized" + one item per line (hover reads every line on the same date)
    const norm = el("span", { class: "seas-norm" });
    const vals = new Map<string, HTMLElement>();
    const items = lines.map((l) => {
      const val = el("span", { class: "seas-val" });
      vals.set(l.key, val);
      const item = el("span", { class: "seas-item", title: [l.label, ...l.issues].join("\n"),
        onclick: () => toggle(l.key) },
        el("i", { class: `seas-sw ${l.dashed ? "dash" : ""}`, style: l.dashed ? {} : { background: l.color } }),
        l.label, l.issues.length && l.pts.length ? el("span", { class: "seas-inc", title: l.issues.join("\n") }, "*") : null, val);
      if (!l.pts.length) item.classList.add("off");
      return item;
    });
    legend.append(norm, ...items);
    const paintLegend = (time?: string) => {
      norm.textContent = time
        ? `${t("Variação % em", "Change % on")} ${dayLabel(time)}`
        : t("Normalizado no fech. do ano anterior (= 0%)", "Normalized to prior year-end close (= 0%)");
      for (const l of lines) {
        const x = time ? (l.pts.length && l.pts[0].time <= time ? valueAt(l.pts, time) : null) : l.last;
        vals.get(l.key)!.textContent = l.pts.length ? signed(x) : t("sem dados", "no data");
      }
    };
    paintLegend();
    chart.subscribeCrosshairMove((param) => {
      if (!param.time || !param.point || param.point.x < 0) return paintLegend();
      const [m, dd] = md(param.time as Time);
      paintLegend(`${REF}-${String(m).padStart(2, "0")}-${String(dd).padStart(2, "0")}`);
    });
    const toggle = (key: string) => {
      const l = lines.find((x) => x.key === key);
      if (!l?.series) return;
      if (hidden.has(key)) hidden.delete(key); else hidden.add(key);
      l.series.applyOptions({ visible: !hidden.has(key) });
      items[lines.indexOf(l)].classList.toggle("off", hidden.has(key));
    };

    // ---- Chart Content: checkboxes per line. One popup per render; the button toggles it and an outside click
    // closes it, and every way of closing also drops the outside-click handler.
    let pop: HTMLElement | null = null;
    const outside = (e: MouseEvent) => {
      if (pop?.contains(e.target as Node) || ccBtn.contains(e.target as Node)) return;
      closePop();
    };
    const closePop = () => {
      pop?.remove();
      pop = null;
      ccBtn.classList.remove("open");
      document.removeEventListener("mousedown", outside);
    };
    v.onDispose(closePop);
    ccBtn.addEventListener("click", () => {
      if (pop?.isConnected) return closePop();
      closePop();
      pop = el("div", { class: "seas-pop" },
        ...lines.filter((l) => l.series).map((l) => {
          const box = el("input", { type: "checkbox" }) as HTMLInputElement;
          box.checked = !hidden.has(l.key);
          box.addEventListener("change", () => toggle(l.key));
          return el("label", {}, box, el("i", { class: "seas-sw", style: { background: l.dashed ? "transparent" : l.color, borderTop: l.dashed ? "2px dashed #fff" : "" } }), l.label);
        }));
      const r = ccBtn.getBoundingClientRect();
      Object.assign(pop.style, { top: `${r.bottom + 2}px`, left: `${Math.max(4, Math.min(r.right - 200, innerWidth - 210))}px` });
      document.body.append(pop);
      ccBtn.classList.add("open");
      setTimeout(() => { if (pop) document.addEventListener("mousedown", outside); });
    });

    const s = d.security ?? {};
    v.subtitle([s.name ?? sec, t(`ano atual + ${n} anteriores`, `current year + ${n} previous`)].join(" · "));
    const srcs: string[] = d.sources ?? [];
    // Index / commodity / FX series (also bare aliases such as CDI or BRENT) are not share prices: no dividend caveat.
    const cls = String(s.market ?? s.class ?? "");
    const macro = cls ? ["INDEX", "CMDTY", "FX"].includes(cls) : /\.(IDX|CMD|FX)$/.test(sec);
    v.status({
      source: srcs.join(", ") || undefined, ingested: d.ingested_at,
      base: [t("variação % sobre o último fechamento do ano anterior", "% change over the previous year's last close"),
        !macro ? t("preço de fechamento, sem proventos", "closing price, no dividends") : null,
        freq === "WEEKLY" ? t("semanal", "weekly") : t("diário", "daily")].filter(Boolean).join(" · "),
      ...sourceBadge(srcs[0], d.ingested_at, 24 * 60),
    });
    v.setExport(() => ({
      name: `sazonalidade_${sec}`,
      header: [t("Linha", "Line"), t("Data (mês-dia)", "Date (month-day)"), t("Var % vs fech. ano anterior", "% vs prior year-end close")],
      rows: lines.flatMap((l) => l.pts.map((x) => [l.label, x.time.slice(5), +x.value.toFixed(4)])),
    }), { manifests: [d.manifest] });
  },
});

// ------------------------------------------------------------------ significance (worker seasstats.py)

const SIG_YEARS = [10, 15, 20, 30];
const sgn = (x: number | null | undefined, d: number) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x * 100, d)}%`);
const pv = (x: number | null | undefined) => (x == null ? "—" : x < 0.001 ? "<0,001" : num(x, 3));

/** Strip under the chart: per-month (and per-weekday when daily) mean, median, % up, t, p, Holm p, vs-rest and the
 *  bootstrap CI; ● = Holm p < 5% vs zero, ○ = vs the other groups. Loads after the chart, which never waits for it. */
function sigPanel(v: View, sec: string, freq: "DAILY" | "WEEKLY", years: number, setYears: (y: number) => void): HTMLElement {
  const box = el("div", { class: "seas-sig" }, el("div", { class: "seas-sig-h" }, t("calculando significância…", "computing significance…")));
  const yrSel = el("select", { class: "seas-sig-yr", title: t("Anos de histórico para a estatística", "Years of history for the statistics"),
    onchange: (e: Event) => setYears(+(e.target as HTMLSelectElement).value) },
    ...SIG_YEARS.map((y) => el("option", { value: String(y) }, t(`${y} anos`, `${y} years`)))) as HTMLSelectElement;
  yrSel.value = String(years);
  const now = new Date();
  const curDay = now.getDay() - 1;  // 0 = Monday, as the worker
  api(`/api/seas/sig/${encodeURIComponent(sec)}?${qs({ years })}`, { signal: v.signal }).then((d: any) => {
    const sigM = d.months.filter((r: any) => r.sig || r.sig_vs);
    const sigD = freq === "DAILY" ? d.weekdays.filter((r: any) => r.sig || r.sig_vs) : [];
    const an = d.months_anova ?? {};
    box.replaceChildren(
      el("div", { class: "seas-sig-h" },
        el("b", {}, t("Significância", "Significance")),
        yrSel,
        el("span", {}, `${d.first ?? "—"} → ${d.last ?? "—"} · ${d.n_months} ${t("meses", "months")}${freq === "DAILY" ? ` · ${d.n_days} ${t("pregões", "sessions")}` : ""}`),
        el("span", { title: t("ANOVA de um fator: as 12 médias mensais são iguais?", "One-way ANOVA: are the 12 monthly means equal?") },
          `ANOVA p ${pv(an.p)}`),
        el("span", { class: sigM.length || sigD.length ? "seas-sig-yes" : "" },
          sigM.length || sigD.length
            ? `${t("Significativos (Holm 5%)", "Significant (Holm 5%)")}: ${[...sigM, ...sigD].map((r: any) => t(r.pt, r.en)).join(", ")}`
            : t("Nenhum mês significativo após Holm (5%)", "No month significant after Holm (5%)"))),
      el("div", { class: "seas-sig-grid" },
        groupTable(d.months, now.getMonth() + 1, 2),
        freq === "DAILY" ? groupTable(d.weekdays, curDay, 3) : null),
      el("div", { class: "seas-sig-note" },
        el("span", { class: "seas-sig-dot" }), t(" p de Holm < 5% contra zero · ", " Holm p < 5% vs zero · "),
        el("span", { class: "seas-sig-dot vs" }), t(" contra os demais (Welch) · ", " vs the rest (Welch) · "),
        t(d.method?.pt ?? "", d.method?.en ?? ""),
        d.adjusted ? "" : t(" Fechamento sem proventos, como o gráfico.", " Closing price without proceeds, as the chart.")));
  }).catch((e) => {
    if ((e as any)?.name === "AbortError") return;
    box.replaceChildren(el("div", { class: "seas-sig-h" }, el("b", {}, t("Significância", "Significance")), yrSel,
      el("span", { class: "seas-sig-err" }, e instanceof Error ? e.message : String(e))));
  });
  return box;
}

function groupTable(rows: any[], current: number, digits: number): HTMLTableElement {
  const mark = (r: any) => (r.sig || r.sig_vs ? "on" : "");
  const head = el("tr", {}, el("th", {}, ""), ...rows.map((r) => el("th", {
    class: [r.id === current ? "cur" : "", mark(r)].join(" "),
    title: `${t(r.pt, r.en)} · n ${r.n}${r.first_year ? ` (${r.first_year}–${r.last_year})` : ""}`,
  }, t(r.pt, r.en), r.sig ? el("span", { class: "seas-sig-dot" }) : null, r.sig_vs ? el("span", { class: "seas-sig-dot vs" }) : null)));
  const cs = (x: number | null | undefined) => (x == null ? "" : x > 0 ? "up" : x < 0 ? "down" : "");
  const line = (label: string, title: string, cell: (r: any) => [string, string?]) =>
    el("tr", {}, el("th", { scope: "row", title }, label), ...rows.map((r) => {
      const [txt, cls] = cell(r);
      return el("td", { class: [cls ?? "", mark(r)].join(" ") }, txt);
    }));
  return el("table", { class: "seas-sig-t" }, el("thead", {}, head), el("tbody", {},
    line(t("Média", "Mean"), t("Retorno médio", "Mean return"), (r) => [sgn(r.mean, digits), cs(r.mean)]),
    line(t("Mediana", "Median"), t("Retorno mediano", "Median return"), (r) => [sgn(r.median, digits), cs(r.median)]),
    line(t("% alta", "% up"), t("Parcela de retornos > 0", "Share of returns > 0"), (r) => [r.hit == null ? "—" : `${num(r.hit * 100, 0)}%`]),
    line("t", t("t de Student contra zero", "Student t vs zero"), (r) => [r.t == null ? "—" : num(r.t, 2)]),
    line("p", t("p bicaudal contra zero, sem ajuste", "Two-sided p vs zero, unadjusted"), (r) => [pv(r.p)]),
    line("p Holm", t("p contra zero ajustado por Holm entre os grupos", "p vs zero, Holm-adjusted across the groups"), (r) => [pv(r.p_holm), r.sig ? "strong" : ""]),
    line(t("vs demais", "vs rest"), t("Diferença para a média dos demais grupos · p de Welch ajustado por Holm", "Difference to the other groups' mean · Holm-adjusted Welch p"),
      (r) => [r.diff_vs == null ? "—" : `${sgn(r.diff_vs, digits)} · ${pv(r.p_vs_holm)}`, r.sig_vs ? "strong" : ""]),
    line("IC 95%", t("Intervalo de confiança da média por bootstrap (semente fixa)", "Bootstrap confidence interval of the mean (fixed seed)"),
      (r) => [r.ci_lo == null ? "—" : `${sgn(r.ci_lo, digits)} … ${sgn(r.ci_hi, digits)}`, r.ci_lo > 0 ? "up" : r.ci_hi < 0 ? "down" : ""]),
    line("n", t("Observações", "Observations"), (r) => [String(r.n)])));
}
