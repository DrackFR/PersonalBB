// CCRV — commodity curve analysis: the listed month contracts of a root (worker commcurve.py) against the same contracts at
// past sessions and against other roots, with the difference of a pair as bars below. Real settlements and delayed last
// prices only; nothing is interpolated.
import { HistogramSeries, LineSeries, type ISeriesApi, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import type { PricesV1, SeriesV1 } from "../contracts.gen";
import { register, secLabel } from "../command";
import { date as fmtDate, num, t } from "../format";
import { openMenu } from "../menus";
import { head, menuAct, numberKeys, redBar } from "../screen";
import { stillMatches } from "../shell/marks";
import { secBox, type SecChoice } from "../shell/secbox";
import { securityHeader } from "../shell/sechead";
import { load, save } from "../state";
import type { View } from "../types";
import { el, emptyState, loading, showError, sourceBadge, toast } from "../ui";
import { cssVar, makeChart, rebuildOnTheme } from "./charts";
import { icon, popover } from "./charttools";
import { addDays, byMonth, difference, monthEnds, monthGrid, monthTime, rootWord, slope } from "./commcore";
import { commCurve, commRoots, curveTime, plotStrip, rootCommands, rootName, timeText, unitText, type CurveData, type RootSpec } from "./commkit";
import "./ccrv.css";

const PERIODS = { "1D": 1, "1W": 7, "1M": 30, "6M": 183, "1Y": 365, "5Y": 1826 } as const;
type Period = keyof typeof PERIODS;
const COUNTS = [12, 24, 60, 0] as const;
interface Prefs { dots: boolean; axis: boolean; grid: boolean; count: number }
const prefs = (): Prefs => ({ dots: true, axis: true, grid: true, count: 0, ...load<Partial<Prefs>>("pbb.ccrv", {}) });

/** One line of the plot: a root at a date (null = now). */
interface Entry { key: string; root: string; day: string | null; period?: Period; color: string; on: boolean; data?: CurveData; error?: string; loading?: boolean; series?: ISeriesApi<"Line"> }

const today = () => new Date().toISOString().slice(0, 10);
/** B3 roots are not the CDI / USDBRL series their spot comes from: no header and no GP of those. */
const secOf = (r: RootSpec) => (r.src === "b3" ? null : r.sec);
const curveLabel = (r: RootSpec) => (secOf(r) ? secLabel(secOf(r)!) : `${r.root} Comdty`);
const digits = (x: number) => (Math.abs(x) < 10 ? 4 : Math.abs(x) < 1000 ? 2 : 1);

register({
  name: "CCRV",
  title: ["Análise de curva de commodities", "Commodity Curve Analysis"],
  tails: ["WTI", "BRENT", "NG", "TTF", "GASOIL", "COPPER", "GOLD", "CORN", "SOYBEANS", "COFFEE", "SUGAR", "EUA", "BGI", "DI1", "DOL"],
  usage: "CCRV [WTI|BRENT|NG|TTF|COPPER|…|DI1|DOL]",
  examples: ["CCRV WTI", "CCRV NG", "CCRV DI1"],
  help: ["Curva dos contratos mensais listados de uma commodity (ou de DI1 e DOL): o último negócio da sessão, com atraso, ou o ajuste mais recente de cada vencimento. 1D a 5Y e outra data mostram os ajustes dos mesmos contratos naquele pregão; 'Incluir curva' compara com outra commodity. As barras abaixo são a diferença de um par, mês a mês, sem interpolar. Contratos já vencidos saem da fonte e faltam na ponta curta das datas antigas.",
    "Curve of the listed month contracts of a commodity (or of DI1 and DOL): the running session's last trade, delayed, or each maturity's latest settlement. 1D to 5Y and a custom date show the settlements of the same contracts at that session; 'Add Curve' compares another commodity. The bars below are the difference of a pair, month by month, never interpolated. Contracts that have expired leave the source and are missing at the short end of old dates."],
  async render(v) {
    rebuildOnTheme(v);
    loading(v, "Yahoo · ICE · B3");
    let roots: RootSpec[];
    try { roots = await commRoots(v.signal); } catch (e) { return showError(v, e); }
    const asked = v.ctx.tails[0] ?? "WTI";
    const w = rootWord(asked);
    const spec = roots.find((r) => r.root === w) ?? roots.find((r) => r.alias.includes(w));
    if (!spec) {
      return emptyState(v, `${asked}: sem curva de vencimentos nas fontes gratuitas (Yahoo: NYMEX, COMEX, CBOT, ICE US, CME; ICE: Brent, WTI, gasóleo, TTF, EUA; B3).`,
        `${asked}: no listed strip in the free sources (Yahoo: NYMEX, COMEX, CBOT, ICE US, CME; ICE: Brent, WTI, gasoil, TTF, EUA; B3).`, ["CCRV WTI", "CCRV NG", "CCRV TTF", "CCRV DI1"]);
    }
    await renderCurve(v, spec, roots);
  },
});

async function renderCurve(v: View, spec: RootSpec, roots: RootSpec[]) {
  const p = prefs();
  const sec = secOf(spec);
  const hd = sec ? securityHeader(v, { sec, own: false }) : null;
  // Curve colours: white for the live curve, the terminal's blue for the first comparison, then the series tokens.
  const palette = [cssVar("--bb-blue-hi"), cssVar("--series-2"), cssVar("--series-3"), cssVar("--series-4"), cssVar("--series-5"), cssVar("--series-6")];
  const amber = cssVar("--chart-accent");
  const live: Entry = { key: `${spec.root}@live`, root: spec.root, day: null, color: cssVar("--chart-line"), on: true };
  const entries: Entry[] = [live];
  let pair: [string, string] | null = null; // keys of the difference (a − b); null = the last comparison − the first line
  let viewTable = false, showSpot = false;
  let spot: { points: { month: string; value: number }[]; note: string } | null = null;
  const byRoot = (r: string) => roots.find((x) => x.root === r)!;

  try { live.data = await commCurve(spec.root, null, v.signal); } catch (e) {
    hd?.update(null);
    v.status({ source: spec.src === "b3" ? "brapi Pro" : spec.src === "ice" ? "ICE" : "Yahoo Finance", badge: "error" });
    return showError(v, e);
  }
  if (v.signal.aborted) return;
  if (live.data.points.length < 2) {
    return emptyState(v, `${rootName(spec)}: a fonte não devolveu contratos com preço recente (${live.data.source}).`,
      `${rootName(spec)}: the source returned no contract with a recent price (${live.data.source}).`, ["CCRV WTI"]);
  }

  // ---- head
  const btn = (text: string, run: () => void, on = false, cls = "") => el("button", { type: "button", class: `${cls} ${on ? "on" : ""}`.trim(), onclick: run }, text);
  const liveBtn = btn(t("Ao vivo", "Live"), () => { live.on = !live.on; draw(); }, true);
  liveBtn.title = t("Mostra / esconde a curva atual (atualiza a cada 60 s)", "Shows / hides the current curve (refreshes every 60 s)");
  const color = () => palette.find((c) => !entries.some((e) => e.color === c)) ?? palette[(entries.length - 1) % palette.length];
  const addEntry = (root: string, day: string | null, period?: Period) => {
    const key = `${root}@${day ?? "live"}`;
    const had = entries.find((e) => e.key === key);
    if (had) { had.on = true; return void draw(); }
    const e: Entry = { key, root, day, period, color: color(), on: true };
    entries.push(e);
    void fetchEntry(e);
  };
  const drop = (e: Entry) => {
    if (e === live) return;
    entries.splice(entries.indexOf(e), 1);
    if (e.series) chart.removeSeries(e.series);
    if (pair?.includes(e.key)) pair = null;
    draw();
  };
  const periodBtns = (Object.keys(PERIODS) as Period[]).map((k) => [k, btn(k, () => {
    const had = entries.find((e) => e.period === k);
    if (had) return drop(had);
    addEntry(spec.root, addDays(live.data!.asOf ?? today(), -PERIODS[k]), k);
  })] as const);
  const custom = btn(t("Outra data", "Custom"), () => { togglePanel(true); dateIn.focus(); try { dateIn.showPicker(); } catch { /* not allowed here */ } });
  const dateIn = el("input", { class: "bb-amber-input", type: "date", max: addDays(today(), -1), min: addDays(today(), -5 * 366), "aria-label": t("Data histórica", "Historical date"),
    onkeydown: (e: KeyboardEvent) => { e.stopPropagation(); if (e.key === "Enter") addDate(); } });
  const addDate = () => { if (dateIn.value && dateIn.checkValidity()) addEntry(spec.root, dateIn.value); };
  const spotWhy = spec.src === "ice" && !spec.sec && spec.root !== "TTF" ? t("Sem série à vista gratuita para esta curva", "No free spot series for this curve") : "";
  const spotIn = el("input", { type: "checkbox", disabled: !!spotWhy, onchange: () => { showSpot = spotIn.checked; void loadSpot(); } });
  const tableBtn = btn(t("Ver tabela", "View Table"), () => { viewTable = !viewTable; draw(); });
  // Add Curve: the security field with the list of curves
  const choices = (typed: string): SecChoice[] => roots.filter((r) => r.root !== spec.root).map((r) => ({ id: r.root, label: `${r.root} Comdty`, name: `${rootName(r)} (${unitText(r.unit)})` }))
    .filter((c) => stillMatches(typed, { label: `${c.id} ${c.label}`, name: c.name }));
  const addBox = secBox({ label: "", placeholder: t("Incluir curva", "Add Curve"), choices, pick: (id) => {
    const r = roots.find((x) => x.root === rootWord(id)) ?? roots.find((x) => x.alias.includes(rootWord(id)));
    if (!r) return toast(t(`${id}: sem curva de vencimentos`, `${id}: no listed strip`));
    addEntry(r.root, null);
  }, cls: "cr-add" });
  const foldBtn = btn("«", () => togglePanel());
  foldBtn.setAttribute("aria-label", t("Abrir / fechar o painel", "Open / close the panel"));
  const curvesBtn = btn(t("Curvas/Datas", "Curves/Dates"), () => togglePanel(), false, "cr-curves");
  const gear: HTMLElement = el("button", { type: "button", class: "cr-gear", title: t("Opções do gráfico", "Chart options"), "aria-label": t("Opções do gráfico", "Chart options"), onclick: () => popover(gear, gearBody()) }, icon("cog"));
  const panel = el("aside", { class: "cr-options", hidden: true });
  const togglePanel = (open = panel.hidden) => {
    panel.hidden = !open;
    foldBtn.textContent = open ? "»" : "«";
    curvesBtn.classList.toggle("on", open);
  };
  v.tool.replaceChildren(head(
    redBar({
      box: secBox({ sec: sec ?? undefined, label: curveLabel(spec), pick: (id) => v.run(`CCRV ${id}`),
        choices: (typed) => roots.map((r) => ({ id: r.root, label: curveLabel(r), name: `${rootName(r)} (${unitText(r.unit)})` })).filter((c) => stillMatches(typed, { label: `${c.id} ${c.label}`, name: c.name })) }),
      acts: [menuAct(96, t("Ações", "Actions"), () => [
        { label: t("Exportar CSV", "Export CSV"), run: () => v.exportCsv?.() },
        { label: t("Ajustar o gráfico", "Fit plot"), run: () => chart.timeScale().fitContent() },
        { label: t("Tirar as comparações", "Remove comparisons"), disabled: entries.length < 2, run: () => { for (const e of entries.slice(1)) drop(e); } },
        ...rootCommands(v, { root: spec.root, sec, cot: spec.cot, b3: spec.src === "b3", family: !["RATES", "FX", "FOREST"].includes(spec.cls) }).filter((m) => !m.label.startsWith("CCRV")).map((m, i) => ({ ...m, sep: i === 0 })),
      ])],
      right: [t("Análise de curva de commodities", "Commodity Curve Analysis")],
    }),
    el("div", { class: "cr-controls" }, el("div", { class: "seg cr-seg" }, liveBtn, ...periodBtns.map(([, b]) => b), custom),
      el("label", { title: spotWhy || t("Fechamentos mensais da série à vista / do contrato contínuo antes da curva", "Month-end closes of the spot / continuous series before the curve") }, spotIn, t("Spot histórico", "Historical Spot")),
      el("div", { class: "seg" }, tableBtn), el("span", { class: "cr-spacer" }), addBox, el("div", { class: "seg" }, foldBtn, curvesBtn, gear))));
  numberKeys(v, (n) => {
    if (n !== 96) return false;
    setTimeout(() => v.tool.querySelector<HTMLElement>('.fa-bar [data-n="96"]')?.click());
    return true;
  });

  // ---- body
  const label = el("div", { class: "cr-legend" }), spreadLabel = el("div", { class: "cr-legend cr-legend2" });
  const plot = el("div", { class: "cr-plot" }), unit = el("span", { class: "cr-unit" }, unitText(spec.unit));
  const area = el("div", { class: "cr-plot-area" }, plot, label, spreadLabel, unit);
  const tableBox = el("div", { class: "cr-table", hidden: true });
  const note = el("span", { class: "cr-note", role: "status" });
  v.body.replaceChildren(el("section", { class: "cr" }, el("div", { class: "cr-main" }, area, tableBox, panel), note));

  const chart = makeChart(v, plot);
  const grid = chart.addSeries(LineSeries, { visible: false, priceLineVisible: false, lastValueVisible: false }); // whitespace only: the month grid
  // the spread pane keeps its own scale: 2 decimals (the shared 4-decimal formatter left it one "0.0000" label)
  const spread = chart.addSeries(HistogramSeries, { color: palette[0], priceLineVisible: false, lastValueVisible: false,
    priceFormat: { type: "custom", minMove: 0.01, formatter: (x: number) => num(x, Math.abs(x) < 1 ? 3 : 2) } }, 1);
  const spotLine = chart.addSeries(LineSeries, { color: amber, lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false });
  chart.applyOptions({ timeScale: { rightOffset: 2, fixLeftEdge: true, tickMarkFormatter: (x: Time) => timeText(x).slice(2, 7) }, layout: { panes: { separatorColor: cssVar("--border") } },
    localization: { timeFormatter: (x: Time) => timeText(x).slice(0, 7), priceFormatter: (x: number) => num(x, digits(x)) } });
  const placeSpread = () => { if (!v.signal.aborted) spreadLabel.style.top = `${chart.panes()[0].getHeight() + 5}px`; };
  const ro = new ResizeObserver(() => requestAnimationFrame(placeSpread));
  ro.observe(plot);
  v.onDispose(() => ro.disconnect());
  const shown = () => entries.filter((e) => e.on && e.data?.points.length);
  const strip = plotStrip(v, { chart, wrap: area, box: plot, key: `ccrv.${spec.root}`, series: () => shown()[0]?.series ?? grid,
    read: (time) => {
      const m = time.slice(0, 7);
      const rows = shown().flatMap((e): [string, string, string][] => {
        const x = e.data!.points.find((q) => q.month === m);
        return x ? [[`${x.symbol} · ${x.kind === "last" ? t("últ.", "last") : t("ajuste", "settle")} ${fmtDate(x.date)}`, num(x.value, digits(x.value)), e.color]] : [];
      });
      return rows.length ? { head: m, rows } : null;
    } });

  async function fetchEntry(e: Entry) {
    e.loading = true;
    e.error = undefined;
    draw();
    try { e.data = await commCurve(e.root, e.day, v.signal); } catch (err) {
      if ((err as any)?.name === "AbortError" || v.signal.aborted) return;
      e.error = err instanceof Error ? err.message : String(err);
    }
    e.loading = false;
    if (e.data && e.data.points.length < 2 && !e.error) {
      e.error = t(`sem ajuste dos contratos ainda listados em ${fmtDate(e.day)}`, `no settlement of the contracts still listed at ${fmtDate(e.day)}`);
    }
    if (!v.signal.aborted) draw();
  }

  async function loadSpot() {
    if (showSpot && !spot) {
      const first = byMonth(live.data!.points)[0].month;
      try {
        if (spec.root === "DI1") {
          const s = await api<SeriesV1>("/api/series/SGS:4389?years=2", { signal: v.signal });
          spot = { points: monthEnds(s.obs.map((x) => ({ date: x.date, close: x.value })), first), note: `CDI ${t("anualizado", "annualised")} · ${s.source ?? "BCB SGS 4389"}` };
        } else {
          const id = spec.root === "TTF" ? "TTF_F.YF" : spec.sec!;
          const d = await api<PricesV1>(`/api/prices/${encodeURIComponent(id)}?${qs({ years: 2 })}`, { signal: v.signal });
          const k = spec.root === "DOL" ? 1000 : 1;
          spot = { points: monthEnds(d.bars.map((b) => ({ date: b.date, close: b.close == null ? null : b.close * k })), first), note: `${secLabel(id)} · ${d.sources.join(" + ")}` };
        }
      } catch (e) {
        if (v.signal.aborted) return;
        spot = { points: [], note: e instanceof Error ? e.message : String(e) };
      }
    }
    if (!v.signal.aborted) draw();
  }

  const legendLine = (c: string, text: string) => el("div", {}, el("i", { style: { background: c } }), text);
  const title = (e: Entry) => {
    const r = byRoot(e.root), d = e.data;
    if (!d) return `${rootName(r)} : ${e.day ? fmtDate(e.day) : t("ao vivo", "Live Data")}`;
    return e.day === null
      ? `${rootName(r)} : ${spec.src === "b3" ? t("Ajuste", "Settlement") : t("Dados atuais (com atraso)", "Live Data (delayed)")} : ${curveTime(d)}${d.fixture ? " : FIXTURE" : ""}`
      : `${rootName(r)} : ${t("Ajuste", "Settlement")} : ${d.asOf ? fmtDate(d.asOf) : "—"}`;
  };
  const currentPair = (): [Entry, Entry] | null => {
    const s = shown();
    if (pair) {
      const a = s.find((e) => e.key === pair![0]), b = s.find((e) => e.key === pair![1]);
      if (a && b && a !== b) return [a, b];
    }
    return s.length > 1 ? [s[s.length - 1], s[0]] : null;
  };
  const cut = (pts: CurveData["points"]) => { const x = byMonth(pts); return p.count ? x.slice(0, p.count) : x; };
  let rows: (string | number | null | undefined)[][] = [];
  let header: string[] = [];
  let firstFit = true;

  function draw() {
    if (v.signal.aborted) return;
    liveBtn.classList.toggle("on", live.on);
    for (const [k, b] of periodBtns) b.classList.toggle("on", entries.some((e) => e.period === k));
    custom.classList.toggle("on", entries.some((e) => e.day && !e.period));
    tableBtn.classList.toggle("on", viewTable);
    tableBox.hidden = !viewTable;
    area.hidden = viewTable;
    const s = shown();
    const mainUnit = s[0] ? byRoot(s[0].root).unit : spec.unit;
    const left = s.some((e) => byRoot(e.root).unit !== mainUnit);
    chart.applyOptions({ leftPriceScale: { visible: left }, grid: { vertLines: { visible: p.grid }, horzLines: { visible: p.grid } } });
    for (const e of entries) {
      const use = s.includes(e);
      if (use && !e.series) e.series = chart.addSeries(LineSeries, { color: e.color, lineWidth: 1, pointMarkersRadius: 2, priceLineVisible: false, lastValueVisible: false });
      if (!e.series) continue;
      const ccyLeft = byRoot(e.root).unit !== mainUnit;
      e.series.applyOptions({ visible: use, pointMarkersVisible: p.dots, priceScaleId: ccyLeft ? "left" : "right" });
      if (use) e.series.setData(cut(e.data!.points).map((x) => ({ time: monthTime(x.month) as Time, value: x.value })));
    }
    const months = s.flatMap((e) => cut(e.data!.points).map((x) => x.month));
    if (showSpot && spot) months.push(...spot.points.map((x) => x.month));
    months.sort();
    grid.setData(months.length ? monthGrid(months[0], months[months.length - 1]).map((m) => ({ time: monthTime(m) as Time })) : []);
    spotLine.setData(showSpot && spot ? spot.points.map((x) => ({ time: monthTime(x.month) as Time, value: x.value })) : []);
    const pr = currentPair();
    const same = !!pr && byRoot(pr[0].root).unit === byRoot(pr[1].root).unit;
    const diff = pr && same ? difference(cut(pr[0].data!.points), cut(pr[1].data!.points)) : [];
    spread.setData(diff.map((x) => ({ time: monthTime(x.month) as Time, value: x.value })));
    spread.applyOptions({ color: pr?.[0].color ?? palette[0] });
    chart.panes()[0].setStretchFactor(diff.length ? 3.5 : 20);
    chart.panes()[1]?.setStretchFactor(1);
    requestAnimationFrame(placeSpread);
    unit.hidden = !p.axis;
    unit.textContent = unitText(mainUnit);
    label.replaceChildren(...entries.filter((e) => e.on).map((e) => legendLine(e.color, e.loading ? `${title(e)} …` : e.error ? `${title(e)} — ${e.error}` : title(e))),
      ...(showSpot && spot?.points.length ? [legendLine(amber, `${t("Spot histórico", "Historical Spot")} : ${spot.note}`)] : []));
    spreadLabel.replaceChildren(...(pr && diff.length ? [legendLine(pr[0].color, `${title(pr[0])} - ${title(pr[1])}`)] : []));
    paintTable(s, pr && same ? pr : null);
    paintPanel(pr);
    const d = live.data!;
    const sl = slope(d.points);
    note.textContent = [...new Set([
      `${d.source} · ${d.delay || t("ajustes", "settlements")}`,
      sl ? `${sl.value >= 0 ? "Contango" : "Backwardation"} ${sl.months}m: ${sl.value > 0 ? "+" : ""}${num(sl.value, digits(sl.value))} (${sl.pct > 0 ? "+" : ""}${num(sl.pct * 100, 1)}%)` : "",
      d.unpriced ? t(`${d.unpriced} contrato(s) sem preço recente fora da curva`, `${d.unpriced} contract(s) without a recent price left out`) : "",
      ...d.errors,
      ...s.flatMap((e) => e.data!.errors),
      s.some((e) => e.day && e.data!.only_listed) ? t("Datas passadas: só contratos ainda listados (os vencidos saem da fonte)", "Past dates: only contracts still listed (expired ones leave the source)") : "",
      s.some((e) => e.data!.sampled) ? t("B3: vencimentos amostrados no histórico", "B3: sampled maturities in the history") : "",
      pr && !same ? t("A diferença exige a mesma unidade", "The difference needs the same unit") : "",
      showSpot && spot && !spot.points.length ? `${t("Spot", "Spot")}: ${spot.note}` : ""])].filter(Boolean).join(" · ");
    if (firstFit || s.length) { chart.timeScale().fitContent(); firstFit = false; }
    strip.place();
    v.status({ source: [...new Set(s.map((e) => e.data!.source))].join(" + ") || d.source, event: d.asOf, ingested: d.ingested_at, base: `${unitText(spec.unit)} · ${d.delay}`,
      ...(d.fixture ? { badge: "fixture" as const } : sourceBadge(d.source, d.ingested_at, spec.src === "b3" ? 60 * 18 : 15, d.stale)) });
  }

  function paintTable(s: Entry[], pr: [Entry, Entry] | null) {
    const maps = s.map((e) => new Map(cut(e.data!.points).map((x) => [x.month, x])));
    const months = [...new Set(maps.flatMap((m) => [...m.keys()]))].sort();
    const colName = (e: Entry) => `${e.root} ${e.day === null ? t("atual", "live") : fmtDate(e.data!.asOf)}`;
    header = [t("Vencimento", "Contract month"), t("Contrato", "Contract"), t("Último dia", "Last trading day"), ...s.map((e) => `${colName(e)} (${unitText(byRoot(e.root).unit)})`),
      ...(pr ? [`${t("Diferença", "Difference")} ${colName(pr[0])} − ${colName(pr[1])}`] : [])];
    const dv = pr ? new Map(difference(cut(pr[0].data!.points), cut(pr[1].data!.points)).map((x) => [x.month, x.value])) : new Map<string, number>();
    const first = (m: string) => maps.map((x) => x.get(m)).find(Boolean)!;
    rows = months.map((m) => [m, first(m).symbol, first(m).expiry, ...maps.map((x) => x.get(m)?.value), ...(pr ? [dv.get(m)] : [])]);
    if (!viewTable) return;
    const nText = 3;
    tableBox.replaceChildren(el("table", { class: "grid" }, el("thead", {}, el("tr", {}, ...header.map((h, i) => el("th", { scope: "col", class: i >= nText ? "n" : "" }, h)))),
      el("tbody", {}, ...rows.map((r, k) => {
        const x = first(months[k]);
        return el("tr", { class: x.sec ? "cr-go" : "", "data-sec": x.sec ?? undefined, title: x.sec ? `${x.sec} GP` : undefined, onclick: () => { if (x.sec) v.run(`${x.sec} GP`); } },
          ...r.map((c, i) => el("td", { class: i >= nText ? "n" : "" }, typeof c === "number" ? num(c, digits(c)) : i === 2 && c ? `${fmtDate(c)}${x.expiry_rule ? "*" : ""}` : c ?? "—")));
      }))), el("div", { class: "cr-foot" }, t("* data pela regra da bolsa (a fonte não informa)", "* date from the exchange rule (not given by the source)")));
  }

  function paintPanel(pr: [Entry, Entry] | null) {
    const s = shown();
    const pick = (i: 0 | 1) => {
      const sel = el("select", { class: "bb-amber-input", "aria-label": i ? t("Menos", "Minus") : t("Curva", "Curve"), onchange: () => {
        const cur = pr ? ([pr[0].key, pr[1].key] as [string, string]) : (["", ""] as [string, string]);
        cur[i] = sel.value;
        if (cur[0] === cur[1]) cur[i ? 0 : 1] = s.find((e) => e.key !== sel.value)?.key ?? "";
        pair = cur;
        draw();
      } }, ...s.map((e) => el("option", { value: e.key }, `${e.root} ${e.day === null ? t("atual", "live") : fmtDate(e.data!.asOf)}`)));
      if (pr) sel.value = pr[i].key;
      sel.disabled = s.length < 2;
      return sel;
    };
    const line = (e: Entry) => el("div", { class: "cr-line" },
      el("label", {}, el("input", { type: "checkbox", checked: e.on, onchange: (x: Event) => { e.on = (x.target as HTMLInputElement).checked; draw(); } }), el("i", { style: { background: e.color } }),
        el("span", { title: e.error ?? title(e) }, `${e.root} ${e.day === null ? t("atual", "live") : fmtDate(e.data?.asOf ?? e.day)}${e.loading ? " …" : e.error ? " ⚠" : ""}`)),
      e.error ? el("button", { type: "button", title: t("Tentar de novo", "Retry"), onclick: () => void fetchEntry(e) }, "↻") : null,
      e === live ? null : el("button", { type: "button", title: t("Tirar", "Remove"), "aria-label": t("Tirar", "Remove"), onclick: () => drop(e) }, "×"));
    panel.replaceChildren(el("div", { class: "cr-sec" }, t("Curvas", "Curves")), ...entries.filter((e) => e.day === null).map(line),
      el("div", { class: "cr-sec" }, t("Datas", "Dates")), ...entries.filter((e) => e.day !== null).map(line),
      el("div", { class: "cr-row" }, dateIn, el("button", { type: "button", class: "btn sm", onclick: addDate }, t("Incluir data", "Add date"))),
      el("div", { class: "cr-sec" }, t("Diferença", "Difference")), el("div", { class: "cr-row" }, pick(0), el("span", {}, "−"), pick(1)));
  }

  function gearBody() {
    const set = (o: Partial<Prefs>) => { Object.assign(p, o); save("pbb.ccrv", p); draw(); };
    const chk = (text: string, key: "dots" | "axis" | "grid") => el("label", { class: "ct-row" }, el("input", { type: "checkbox", checked: p[key], onchange: (e: Event) => set({ [key]: (e.target as HTMLInputElement).checked }) }), text);
    const n: HTMLElement = el("button", { type: "button", class: "btn sm", onclick: () => openMenu(n, COUNTS.map((c) => ({ label: c ? t(`${c} vencimentos`, `${c} vertices`) : t("Todos", "All"), checked: p.count === c,
      run: () => { set({ count: c }); n.textContent = c ? String(c) : t("Todos", "All"); } })), { plain: true, cls: "fa-menu" }) }, p.count ? String(p.count) : t("Todos", "All"));
    return el("div", { class: "ct-pop-body" }, chk(t("Marcas dos vencimentos", "Vertex markers"), "dots"), chk(t("Unidade no eixo", "Axis unit"), "axis"), chk(t("Grade", "Grid"), "grid"),
      el("div", { class: "ct-row" }, el("span", { class: "ct-lbl" }, t("Vencimentos", "Vertices")), n));
  }

  v.setExport(() => ({ name: `curve_${spec.root}_${live.data!.asOf ?? ""}`, header, rows }));
  const feedHead = () => {
    const d = live.data!, f = byMonth(d.points)[0];
    hd?.update({ last: f.value, chg: f.prev == null ? null : f.value - f.prev, pct: f.prev ? (f.value / f.prev - 1) * 100 : null, currency: spec.currency === "USX" ? null : spec.currency,
      date: d.epoch ? new Date(d.epoch * 1000).toISOString() : d.asOf, source: d.source, ingested: d.ingested_at, stale: d.stale, open: f.open, high: f.high, low: f.low, bid: f.bid, ask: f.ask, volume: f.volume });
  };
  feedHead();
  v.subtitle(`${rootName(spec)} · ${unitText(spec.unit)}`);
  draw();
  addEntry(spec.root, addDays(live.data.asOf ?? today(), -PERIODS["1M"]), "1M");
  // The live curve follows the market while it is shown.
  let busy = false;
  const timer = setInterval(async () => {
    if (!live.on || busy || document.hidden) return;
    busy = true;
    try {
      const d = await commCurve(spec.root, null, v.signal);
      if (v.signal.aborted || d.points.length < 2) return;
      live.data = d;
      for (const e of entries) if (e !== live && e.day === null && e.on) e.data = await commCurve(e.root, null, v.signal).catch(() => e.data!);
      const range = chart.timeScale().getVisibleLogicalRange();
      draw();
      if (range) chart.timeScale().setVisibleLogicalRange(range);
      feedHead();
    } catch { /* the next tick asks again; the note keeps the time of the data shown */ } finally { busy = false; }
  }, 60_000);
  v.onDispose(() => clearInterval(timer));
}
