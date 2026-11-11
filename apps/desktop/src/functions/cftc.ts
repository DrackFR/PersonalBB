// CFTC — Commitments of Traders positioning screen (worker: cotscreen.py, GET /api/cftc/screen and
// /api/cftc/contract/<id>). A curated universe (FX incl. BRL, grains, softs, livestock, energy, metals, US equity
// indices and VIX, US rates) ranked by how extreme the chosen trader class's net position is against its own history
// (percentile or COT index over 1Y / 3Y / 5Y), the week's movers in % of open interest, and one contract's history per
// class (net positions, open interest, rolling percentile band, the last weeks and the latest report's breakdown).
// The code COT is the multi-asset quote table (quotes.ts); this one is CFTC (alias POSN). Every choice is a tail token:
//   CFTC [SPEC|AM|HEDGE|NONCOMM|COMM|NONREPT|MM|PM|SWAP|LEV|DEALER|OTHER] [1Y|3Y|5Y] [EXT10|EXT15|EXT20|EXT25]
//        [PCT|IDX] [NET|OIPCT] [<contract id or CFTC code>]
import "./cftc.css";
import { HistogramSeries, LineSeries, type ISeriesApi, type SeriesType, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import type { MenuItem } from "../menus";
import { boxHead, head, kvStrip, menuAct, numberKeys, pageTabs, redBar, subsRow } from "../screen";
import type { ExportData, View } from "../types";
import { el, fill, loading, showError, sourceBadge, sparkline, table, tableExport, type Col } from "../ui";
import { onThemeChange } from "../design/theme";
import { cssVar, makeChart } from "./charts";

// ---------------------------------------------------------------- tails

const WINDOWS = ["1Y", "3Y", "5Y"];
const CLASSES: [key: string, pt: string, en: string][] = [
  ["SPEC", "Especuladores (MM / lev. funds)", "Speculators (MM / lev. funds)"],
  ["AM", "Gestores (asset managers, TFF)", "Asset managers (TFF)"],
  ["HEDGE", "Produtores/hedgers (PM / dealers)", "Producers/hedgers (PM / dealers)"],
  ["NONCOMM", "Não comerciais (legado)", "Non-commercial (legacy)"],
  ["COMM", "Comerciais (legado)", "Commercial (legacy)"],
  ["NONREPT", "Não reportáveis (legado)", "Non-reportable (legacy)"],
  ["MM", "Managed money (desagregado)", "Managed money (disaggregated)"],
  ["PM", "Produtores/comerciantes (desagregado)", "Producer/merchant (disaggregated)"],
  ["SWAP", "Swap dealers (desagregado)", "Swap dealers (disaggregated)"],
  ["LEV", "Leveraged funds (TFF)", "Leveraged funds (TFF)"],
  ["DEALER", "Dealers/intermediários (TFF)", "Dealer/intermediary (TFF)"],
  ["OTHER", "Outros reportáveis (D ou T)", "Other reportables (D or T)"],
];
const EXTS: [tail: string, lo: number, hi: number][] = [["EXT10", 10, 90], ["EXT15", 15, 85], ["EXT20", 20, 80], ["EXT25", 25, 75]];
/** Universe ids of cotscreen.UNIVERSE (the worker also accepts any CFTC contract market code). */
const IDS = ["BRL", "DXY", "EUR", "JPY", "MXN", "SOY", "SOYOIL", "SOYMEAL", "CORN", "WHEAT", "KCWHEAT", "SUGAR", "COFFEE",
  "COTTON", "OJ", "LCATTLE", "FCATTLE", "WTI", "BRENT", "NATGAS", "GOLD", "SILVER", "COPPER", "ES", "NQ", "RTY", "VIX",
  "TU", "FV", "TY", "US", "SOFR", "FF"];
const CODE = /^\d[0-9A-Z]{5}$/;
/** cotscreen.MIN_OBS: a window with fewer weeks gives no percentile / COT index. */
const MIN_OBS = 26;

interface Parsed { cls: string; window: string; ext: string; rank: "PCT" | "IDX"; basis: "NET" | "OIPCT"; contract: string | null }

function parseTails(tails: string[]): Parsed {
  const tk = tails.map((x) => x.toUpperCase());
  return {
    cls: tk.find((x) => CLASSES.some(([k]) => k === x)) ?? "SPEC",
    window: tk.find((x) => WINDOWS.includes(x)) ?? "3Y",
    ext: tk.find((x) => EXTS.some(([e]) => e === x)) ?? "EXT15",
    rank: tk.includes("IDX") ? "IDX" : "PCT",
    basis: tk.includes("OIPCT") ? "OIPCT" : "NET",
    contract: tk.find((x) => IDS.includes(x) || CODE.test(x)) ?? null,
  };
}

const toTails = (p: Parsed) => [p.cls, p.window, p.ext, p.rank, p.basis, ...(p.contract ? [p.contract] : [])]
  .filter((x) => !["SPEC", "3Y", "EXT15", "PCT", "NET"].includes(x));

function query(p: Parsed) {
  const [, lo, hi] = EXTS.find(([e]) => e === p.ext)!;
  return qs({ cls: p.cls, window: p.window, lo, hi, rank: p.rank === "IDX" ? "index" : "pctile", basis: p.basis === "OIPCT" ? "pct_oi" : "net" });
}

// ---------------------------------------------------------------- formatting

type N = number | null | undefined;
const f0 = (x: N) => (x == null ? "—" : num(x, 0));
const f1 = (x: N) => (x == null ? "—" : num(x, 1));
const sg0 = (x: N) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, 0)}`);
const sg1 = (x: N) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, 1)}`);
const pc1 = (x: N) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, 1)}%`);
const updn = (x: N) => (x == null ? "" : x > 0 ? "scr-up" : x < 0 ? "scr-down" : "");
const extCls = (e: string | null | undefined) => (e === "high" ? "cft-hi" : e === "low" ? "cft-lo" : "");
const tx = (o: { pt: string; en: string } | null | undefined) => (o ? t(o.pt, o.en) : "");
const notesText = (r: any) => ((r?.notes ?? []) as { pt: string; en: string }[]).map(tx).join(" · ");
const metricKey = (p: Parsed) => (p.rank === "IDX" ? "index" : "pctile");
const metricName = (p: Parsed) => (p.rank === "IDX" ? t("Índice COT", "COT index") : t("Percentil", "Percentile"));
const repShort = (r: string | null | undefined) => (r === "L" ? t("Leg.", "Leg.") : r === "D" ? t("Desag.", "Disagg.") : r === "T" ? "TFF" : "—");

/** A 0–100 reading with a thin bar and the extreme colour. */
function gauge(x: N, extreme: string | null | undefined) {
  if (x == null) return el("span", { class: "muted" }, "—");
  // the kit's .bar-fill: a proportional bar behind the figure, green at the high extreme, red at the low one
  return el("span", { class: `cft-g bar-fill l ${extreme === "high" ? "up" : extreme === "low" ? "down" : ""} ${extCls(extreme)}`,
                      style: `--fill: ${Math.max(0, Math.min(100, x))}%` },
    el("b", {}, num(x, 0)));
}

// The UI keeps the last answer per query for a minute: switching tab or re-rendering does not refetch.
const memo = new Map<string, { at: number; d: any }>();
async function cachedApi(path: string, v: View): Promise<any> {
  const hit = memo.get(path);
  if (hit && Date.now() - hit.at < 60_000) return hit.d;
  const d = await api(path, { signal: v.signal, timeoutMs: 120_000 });
  memo.set(path, { at: Date.now(), d });
  return d;
}

/** Tab to open on the next render of each panel (row click → detail; menu changes keep the tab). Keyed by panel:
 *  every render gets a new View object, and two CFTC panels must not consume each other's pending tab. */
const nextTab = new Map<number, number>();

// ---------------------------------------------------------------- ranking and movers

function cmpCol(g: string, label: string, p: Parsed, field: "metric" | "chg"): Col<any> {
  return {
    key: `cmp_${g}_${field}`, label, num: true,
    raw: (r) => (field === "metric" ? r.compare?.[g]?.[metricKey(p)] : r.compare?.[g]?.chg_pct_oi) ?? null,
    fmt: (_x, r) => {
      const c = r.compare?.[g];
      if (!c) return el("span", { class: "muted", title: t("Classe inexistente neste relatório", "No such class in this report") }, "—");
      return field === "metric" ? gauge(c[metricKey(p)], c.extreme) : el("span", { class: updn(c.chg_pct_oi) }, pc1(c.chg_pct_oi));
    },
  };
}

function contractCol(): Col<any> {
  return {
    key: "name", label: t("Contrato", "Contract"), raw: (r) => `${r.id} ${t(r.pt, r.en)}`,
    title: (r) => [r.cftc_name, `CFTC ${r.code}`, tx(r.note)].filter(Boolean).join(" · "),
    fmt: (_x, r) => el("span", { class: "cft-name" }, el("b", {}, r.id), " ", el("span", { class: "cft-nm" }, t(r.pt, r.en)),
      r.lagging ? el("span", { class: "cft-tag", title: notesText(r) }, t("defasado", "lagging")) : null),
  };
}

function rankingCols(p: Parsed): Col<any>[] {
  const mk = metricKey(p);
  return [
    contractCol(),
    { key: "sector", label: t("Setor", "Sector"), fmt: (_x, r) => t(r.sector_pt, r.sector_en) },
    { key: "report", label: t("Rel.", "Rep."), fmt: (x, r) => el("span", { title: r.class_pt ? t(r.class_pt, r.class_en) : notesText(r) }, repShort(x)),
      headTitle: t("Relatório usado: Leg. = legado, Desag. = desagregado (commodities), TFF = financeiros",
                   "Report used: Leg. = legacy, Disagg. = disaggregated (commodities), TFF = financials") },
    { key: "net", label: t("Líquido", "Net"), num: true, cls: (x) => updn(x), fmt: (x) => sg0(x),
      headTitle: t("Comprado − vendido (contratos)", "Long − short (contracts)") },
    { key: "net_pct_oi", label: "% OI", num: true, cls: (x) => updn(x), fmt: (x) => pc1(x),
      headTitle: t("Líquido ÷ contratos em aberto", "Net ÷ open interest") },
    { key: "chg_net", label: t("Δ sem.", "Δ wk"), num: true, cls: (x) => updn(x), fmt: (x) => sg0(x),
      headTitle: t("Variação do líquido contra o relatório anterior (— quando a semana anterior falta)",
                   "Change in net against the previous report (— when the previous week is missing)") },
    { key: "chg_pct_oi", label: t("Δ % OI", "Δ % OI"), num: true, cls: (x) => updn(x), fmt: (x) => pc1(x),
      headTitle: t("100 × Δ líquido ÷ OI atual", "100 × Δ net ÷ current OI") },
    { key: mk, label: metricName(p), num: true, fmt: (x, r) => gauge(x, r.extreme),
      title: (r) => (r[mk] == null ? notesText(r) : `n = ${r.n}${r.partial ? ` · ${notesText(r)}` : ""}`) },
    { key: mk === "pctile" ? "index" : "pctile", label: mk === "pctile" ? t("Índ. COT", "COT idx") : t("Pctl", "Pctl"), num: true,
      fmt: (x) => f0(x) },
    cmpCol("SPEC", t("Espec.", "Spec."), p, "metric"),
    cmpCol("AM", t("Gest.", "AM"), p, "metric"),
    cmpCol("HEDGE", t("Hedg.", "Hedg."), p, "metric"),
    { key: "spark", label: t("Líquido 52s", "Net 52w"), raw: () => null,
      fmt: (x, r) => (x?.length ? sparkline(x, 76, 16, r.net >= 0 ? "var(--up)" : "var(--down)") : el("span", { class: "muted" }, "—")) },
    { key: "as_of", label: t("Data", "Date"), fmt: (x) => (x ? date(x) : "—") },
  ];
}

function moversCols(p: Parsed): Col<any>[] {
  return [
    contractCol(),
    { key: "report", label: t("Rel.", "Rep."), fmt: (x) => repShort(x) },
    { key: "chg_pct_oi", label: t("Δ % OI", "Δ % OI"), num: true, cls: (x) => updn(x), fmt: (x) => pc1(x),
      headTitle: t("100 × Δ líquido na semana ÷ OI atual — ordem padrão por |Δ|", "100 × the week's Δ net ÷ current OI — default order by |Δ|") },
    { key: "chg_net", label: t("Δ líquido", "Δ net"), num: true, cls: (x) => updn(x), fmt: (x) => sg0(x) },
    { key: "chg_share_pp", label: t("Δ fatia (pp)", "Δ share (pp)"), num: true, cls: (x) => updn(x), fmt: (x) => sg1(x),
      headTitle: t("Variação de líquido % OI em pontos percentuais (inclui a variação do OI)",
                   "Change in net % OI in percentage points (includes the change in OI)") },
    { key: "net", label: t("Líquido", "Net"), num: true, cls: (x) => updn(x), fmt: (x) => sg0(x) },
    { key: "net_pct_oi", label: "% OI", num: true, cls: (x) => updn(x), fmt: (x) => pc1(x) },
    { key: metricKey(p), label: metricName(p), num: true, fmt: (x, r) => gauge(x, r.extreme) },
    cmpCol("SPEC", t("Espec. Δ%OI", "Spec. Δ%OI"), p, "chg"),
    cmpCol("AM", t("Gest. Δ%OI", "AM Δ%OI"), p, "chg"),
    cmpCol("HEDGE", t("Hedg. Δ%OI", "Hedg. Δ%OI"), p, "chg"),
    { key: "as_of", label: t("Data", "Date"), fmt: (x) => (x ? date(x) : "—") },
  ];
}

function legend(p: Parsed, d: any) {
  const pr = d.params;
  return el("div", { class: "cft-legend" },
    el("span", { class: "cft-k" }, t("Classe", "Class")), el("span", {}, tx(d.class)),
    el("span", { class: "cft-k" }, t("Janela", "Window")), el("span", {}, p.window),
    el("span", { class: "cft-k" }, t("Extremos", "Extremes")),
    el("span", { class: "cft-lo" }, `≤ ${num(pr.lo, 0)}`), el("span", { class: "cft-hi" }, `≥ ${num(pr.hi, 0)}`),
    el("span", {}, `(${metricName(p)}${p.basis === "OIPCT" ? t(", base % OI", ", % OI basis") : t(", base contratos", ", contracts basis")})`),
    el("span", { class: "cft-k" }, t("Fórmula", "Formula")),
    el("span", { class: "cft-f" }, p.rank === "IDX" ? t("100 × (x − mín) ÷ (máx − mín)", "100 × (x − min) ÷ (max − min)")
      : t("100 × (#{x < x atual} + ½ #{x = x atual}) ÷ n", "100 × (#{x < current x} + ½ #{x = current x}) ÷ n")),
    el("span", { class: "cft-k" }, t("sem variação na janela → —", "no variation in the window → —")));
}

function rankingPage(p: Parsed, d: any, open: (id: string) => void): HTMLElement {
  return el("div", { class: "cft-page" }, legend(p, d),
    table(d.rows, rankingCols(p), { sortable: true, numbered: true, onRow: (r) => open(r.id),
                                    rowClass: (r) => (r.extreme ? `cft-row-${r.extreme}` : r.net == null ? "cft-row-null" : "") }));
}

function moversPage(p: Parsed, d: any, open: (id: string) => void): HTMLElement {
  const rows = [...(d.rows as any[])].sort((a, b) => (a.chg_pct_oi == null ? 1 : 0) - (b.chg_pct_oi == null ? 1 : 0)
    || Math.abs(b.chg_pct_oi ?? 0) - Math.abs(a.chg_pct_oi ?? 0));
  return el("div", { class: "cft-page" },
    el("div", { class: "cft-legend" }, el("span", { class: "cft-k" }, t("Maiores variações da semana", "Biggest weekly changes")),
      el("span", {}, `${tx(d.class)} · ${t("ordenado por |Δ % OI|", "sorted by |Δ % OI|")} · ${t("relatório de", "report of")} ${date(d.report.as_of)}`)),
    table(rows, moversCols(p), { sortable: true, numbered: true, onRow: (r) => open(r.id),
                                 rowClass: (r) => (r.chg_pct_oi == null ? "cft-row-null" : "") }));
}

// ---------------------------------------------------------------- detail

/** A token's value for the chart canvas (lightweight-charts needs a value, not a var()), read when the chart is built. */
const col = (name: string) => () => cssVar(name);
const C = { amber: col("--series-2"), cyan: col("--series-6"), pale: col("--series-7"),
            up: col("--up"), down: col("--down"), muted: col("--text-muted"), line: col("--chart-line") };
const CLASS_COLOR: Record<string, () => string> = {
  noncomm: C.amber, m_money: C.amber, lev_money: C.amber, comm: C.cyan, prod_merc: C.cyan, dealer: C.cyan,
  asset_mgr: C.up, swap: C.pale, other_rept: C.muted, nonrept: C.line,
};

function detailChart(v: View, p: Parsed, d: any, rep: any, stem: string): HTMLElement {
  const box = el("div", { class: "cft-chart" });
  const labels = el("div", { class: "cft-labels" });
  const wrap = el("div", { class: "cft-chartwrap" }, box, labels);
  const pct = p.basis === "OIPCT";
  const sel = rep.classes[stem];
  const lo = d.params.lo, hi = d.params.hi;
  const stop = onThemeChange(() => { if (wrap.isConnected) wrap.replaceWith(detailChart(v, p, d, rep, stem)); });
  v.onDispose(stop);
  requestAnimationFrame(() => {
    if (!box.isConnected) return;
    const chart = makeChart(v, box);
    const dates: string[] = rep.dates;
    const pts = (xs: N[]) => dates.flatMap((x, i) => (xs[i] == null ? [] : [{ time: x as Time, value: xs[i] as number }]));
    const fmt0 = (x: number) => (pct ? `${num(x, 1)}%` : num(x, 0));
    const lines: { s: ISeriesApi<SeriesType>; name: string; color: string; vals: N[]; fmt: (x: number) => string; pane: number }[] = [];
    for (const [k, c] of Object.entries(rep.classes as Record<string, any>)) {
      const vals: N[] = pct ? c.net_pct_oi : c.net;
      const color = (CLASS_COLOR[k] ?? C.line)();
      const s = chart.addSeries(LineSeries, { color, lineWidth: (k === stem ? 2 : 1) as any, priceLineVisible: false, lastValueVisible: k === stem,
                                              crosshairMarkerVisible: false, priceFormat: { type: "custom", formatter: fmt0, minMove: 0.01 } }, 0);
      s.setData(pts(vals));
      lines.push({ s, name: t(c.pt, c.en), color, vals, fmt: fmt0, pane: 0 });
      if (k === stem) {
        const st = c.stats;
        const band = [[st.band_hi, `p${num(hi, 0)}`], [st.band_lo, `p${num(lo, 0)}`], [st.max, t("máx", "max")], [st.min, t("mín", "min")]] as [N, string][];
        for (const [y, title] of band) {
          if (y != null) s.createPriceLine({ price: y, color, lineWidth: 1, lineStyle: title.startsWith("p") ? 2 : 3, axisLabelVisible: true, title });
        }
      }
    }
    const zero = lines[0]?.s;
    zero?.createPriceLine({ price: 0, color: C.muted(), lineWidth: 1, lineStyle: 1, axisLabelVisible: false, title: "" });
    const oi = chart.addSeries(HistogramSeries, { color: C.muted(), priceLineVisible: false, lastValueVisible: true,
                                                  priceFormat: { type: "custom", formatter: (x: number) => num(x, 0), minMove: 1 } }, 1);
    oi.setData(pts(rep.oi));
    lines.push({ s: oi, name: t("Contratos em aberto", "Open interest"), color: C.muted(), vals: rep.oi, fmt: (x) => num(x, 0), pane: 1 });
    const rp = chart.addSeries(LineSeries, { color: C.amber(), lineWidth: 1, priceLineVisible: false, lastValueVisible: true,
                                             crosshairMarkerVisible: false, priceFormat: { type: "custom", formatter: (x: number) => num(x, 0), minMove: 1 } }, 2);
    const rvals: N[] = p.rank === "IDX" ? sel.rolling_index : sel.rolling_pctile;
    const rpart: boolean[] = sel.rolling_partial ?? [];
    const amber = C.amber(), muted = C.muted();
    rp.setData(dates.flatMap((x, i) => (rvals[i] == null ? [] : [{ time: x as Time, value: rvals[i] as number, color: rpart[i] ? muted : amber }])));
    for (const y of [lo, hi]) rp.createPriceLine({ price: y, color: y === lo ? C.down() : C.up(), lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "" });
    lines.push({ s: rp, name: `${metricName(p)} ${p.window}`, color: C.amber(), vals: rvals, fmt: (x) => num(x, 0), pane: 2 });
    const ps = chart.panes();
    ps[0]?.setStretchFactor(2.4);
    ps[1]?.setStretchFactor(0.8);
    ps[2]?.setStretchFactor(1);
    chart.timeScale().fitContent();
    const partNote = rpart.some(Boolean) ? t(" · cinza: janela parcial (< 90% das semanas)", " · grey: partial window (< 90% of its weeks)") : "";
    const titles = [t(pct ? "Líquido por classe (% OI)" : "Líquido por classe (contratos)", pct ? "Net by class (% OI)" : "Net by class (contracts)"),
                    t("Contratos em aberto", "Open interest"), t(`${metricName(p)} móvel (${p.window})`, `Rolling ${metricName(p).toLowerCase()} (${p.window})`) + partNote];
    const heads = [0, 1, 2].map((pi) => {
      const items = lines.filter((l) => l.pane === pi);
      const vals = items.map((l) => el("b", { style: { color: l.color } }));
      const node = el("div", { class: "cft-lab" }, el("span", { class: "cft-lt" }, titles[pi]),
        ...items.flatMap((l, j) => (pi === 0 ? [el("span", { class: "cft-ln" }, l.name), vals[j]] : [vals[j]])));
      return { node, items, vals };
    });
    labels.replaceChildren(...heads.map((h) => h.node));
    const show = (i: number) => heads.forEach((h) => h.items.forEach((l, j) => {
      const x = l.vals[i];
      h.vals[j].textContent = x == null ? "—" : l.fmt(x);
    }));
    show(dates.length - 1);
    chart.subscribeCrosshairMove((prm) => {
      const i = prm.time ? dates.indexOf(String(prm.time)) : -1;
      show(i >= 0 ? i : dates.length - 1);
    });
    const place = () => {
      let y = 0;
      chart.panes().forEach((pn, i) => { if (heads[i]) heads[i].node.style.top = `${y + 2}px`; y += pn.getHeight() + 1; });
    };
    const ro = new ResizeObserver(() => requestAnimationFrame(place));
    ro.observe(box);
    v.onDispose(() => ro.disconnect());
    requestAnimationFrame(place);
  });
  return wrap;
}

function groupsTable(d: any, p: Parsed): HTMLElement {
  const rows = Object.entries(d.groups as Record<string, any>).map(([g, x]) => {
    const st = x.report ? d.reports[x.report]?.classes[x.stem]?.stats : null;
    const cls = x.report ? d.reports[x.report]?.classes[x.stem] : null;
    return { g, group: t(x.pt, x.en), cls: cls ? `${t(cls.pt, cls.en)} (${repShort(x.report)})` : tx(x.reason) || "—",
             net: st?.net ?? null, net_pct_oi: st?.net_pct_oi ?? null, chg_net: st?.chg_net ?? null, chg_pct_oi: st?.chg_pct_oi ?? null,
             pctile: st?.pctile ?? null, index: st?.index ?? null, extreme: st?.extreme ?? null };
  });
  const legacy = d.reports.L?.classes;
  if (legacy) {
    for (const k of ["noncomm", "comm", "nonrept"]) {
      const st = legacy[k].stats;
      rows.push({ g: k, group: t("Legado", "Legacy"), cls: t(legacy[k].pt, legacy[k].en), net: st.net, net_pct_oi: st.net_pct_oi,
                  chg_net: st.chg_net, chg_pct_oi: st.chg_pct_oi, pctile: st.pctile, index: st.index, extreme: st.extreme });
    }
  }
  const cols: Col<any>[] = [
    { key: "group", label: t("Grupo", "Group") },
    { key: "cls", label: t("Classe (relatório)", "Class (report)") },
    { key: "net", label: t("Líquido", "Net"), num: true, cls: (x) => updn(x), fmt: (x) => sg0(x) },
    { key: "net_pct_oi", label: "% OI", num: true, cls: (x) => updn(x), fmt: (x) => pc1(x) },
    { key: "chg_net", label: t("Δ sem.", "Δ wk"), num: true, cls: (x) => updn(x), fmt: (x) => sg0(x) },
    { key: "chg_pct_oi", label: "Δ % OI", num: true, cls: (x) => updn(x), fmt: (x) => pc1(x) },
    { key: "pctile", label: t("Percentil", "Percentile"), num: true, fmt: (x, r) => (p.rank === "PCT" ? gauge(x, r.extreme) : f0(x)) },
    { key: "index", label: t("Índice COT", "COT index"), num: true, fmt: (x, r) => (p.rank === "IDX" ? gauge(x, r.extreme) : f0(x)) },
  ];
  return table(rows, cols, { fit: false });
}

function weeksTable(rep: any, stem: string, p: Parsed, weeks = 26): HTMLElement {
  const n = rep.dates.length;
  const from = Math.max(0, n - weeks);
  const stems = Object.keys(rep.classes);
  const sel = rep.classes[stem];
  const rows = [];
  for (let i = n - 1; i >= from; i--) {
    const prevOk = i > 0 && (Date.parse(rep.dates[i]) - Date.parse(rep.dates[i - 1])) / 86_400_000 <= 10;
    const r: Record<string, any> = { date: rep.dates[i], oi: rep.oi[i],
      doi: prevOk && rep.oi[i] != null && rep.oi[i - 1] != null ? rep.oi[i] - rep.oi[i - 1] : null,
      pct: sel.net_pct_oi[i], rp: p.rank === "IDX" ? sel.rolling_index[i] : sel.rolling_pctile[i], rpart: !!sel.rolling_partial?.[i] };
    for (const k of stems) {
      const x = rep.classes[k].net;
      r[k] = x[i];
      r[`${k}_chg`] = prevOk && x[i] != null && x[i - 1] != null ? x[i] - x[i - 1] : null;
    }
    rows.push(r);
  }
  const cols: Col<any>[] = [
    { key: "date", label: t("Data (terça)", "Date (Tuesday)"), fmt: (x) => date(x) },
    { key: "oi", label: "OI", num: true, fmt: (x) => f0(x) },
    { key: "doi", label: "Δ OI", num: true, cls: (x) => updn(x), fmt: (x) => sg0(x) },
    ...stems.map((k): Col<any> => ({ key: k, label: t(rep.classes[k].pt, rep.classes[k].en), num: true, cls: (x) => `${updn(x)}${k === stem ? " cft-sel" : ""}`,
                                     fmt: (x) => sg0(x), title: (r) => `Δ ${sg0(r[`${k}_chg`])}` })),
    { key: `${stem}_chg`, label: t("Δ sel.", "Δ sel."), num: true, cls: (x) => updn(x), fmt: (x) => sg0(x),
      headTitle: t("Variação semanal da classe selecionada (— quando falta a semana anterior)", "Weekly change of the selected class (— when the previous week is missing)") },
    { key: "pct", label: t("% OI sel.", "% OI sel."), num: true, cls: (x) => updn(x), fmt: (x) => pc1(x) },
    { key: "rp", label: `${metricName(p)} ${p.window}`, num: true, fmt: (x, r) => (x == null ? f0(x) : `${f0(x)}${r.rpart ? "*" : ""}`),
      cls: (_x, r) => (r.rpart ? "cft-part" : ""),
      title: (r) => (r.rpart ? t("Janela parcial: menos de 90% das semanas esperadas", "Partial window: fewer than 90% of the expected weeks") : undefined),
      headTitle: t(`Na janela móvel que termina em cada semana; — com menos de ${MIN_OBS} semanas ou sem variação; * janela parcial (< 90% das semanas)`,
                   `Over the trailing window ending each week; — below ${MIN_OBS} weeks or without variation; * partial window (< 90% of its weeks)`) },
  ];
  return table(rows, cols, { sortable: false, fit: false });
}

function latestTable(d: any): HTMLElement | null {
  const lt = d.latest;
  if (!lt?.reports) return null;
  const rows: any[] = [];
  for (const [name, r] of Object.entries(lt.reports as Record<string, any>)) {
    const rn = name === "legacy" ? t("Legado", "Legacy") : name === "disaggregated" ? t("Desagregado", "Disaggregated") : "TFF";
    for (const c of r.classes) rows.push({ rep: rn, ...c, date: r.date });
  }
  const cols: Col<any>[] = [
    { key: "rep", label: t("Relatório", "Report") },
    { key: "label", label: t("Classe", "Class") },
    { key: "long", label: t("Comprado", "Long"), num: true, fmt: (x) => f0(x) },
    { key: "short", label: t("Vendido", "Short"), num: true, fmt: (x) => f0(x) },
    { key: "spread", label: "Spread", num: true, fmt: (x) => f0(x) },
    { key: "net", label: t("Líquido", "Net"), num: true, cls: (x) => updn(x), fmt: (x) => sg0(x) },
    { key: "chg_long", label: t("Δ comp.", "Δ long"), num: true, cls: (x) => updn(x), fmt: (x) => sg0(x) },
    { key: "chg_short", label: t("Δ vend.", "Δ short"), num: true, cls: (x) => updn(x), fmt: (x) => sg0(x) },
    { key: "pct_long", label: t("% OI comp.", "% OI long"), num: true, fmt: (x) => f1(x) },
    { key: "pct_short", label: t("% OI vend.", "% OI short"), num: true, fmt: (x) => f1(x) },
    { key: "traders_long", label: t("Traders comp.", "Traders long"), num: true, fmt: (x) => f0(x) },
    { key: "traders_short", label: t("Traders vend.", "Traders short"), num: true, fmt: (x) => f0(x) },
    { key: "date", label: t("Data", "Date"), fmt: (x) => (x ? date(x) : "—") },
  ];
  return table(rows, cols, { fit: false });
}

function detailPage(v: View, p: Parsed, pick: () => HTMLElement, setExport: (fn: () => ExportData) => void): HTMLElement {
  const root = el("div", { class: "cft-page cft-detail" });
  if (!p.contract) {
    root.append(el("div", { class: "note" }, t("Clique num contrato do ranking ou dos movimentos, ou digite CFTC <contrato> (ex.: CFTC BRL, CFTC GOLD, CFTC 043602).",
                                              "Click a contract in the ranking or movers, or type CFTC <contract> (e.g. CFTC BRL, CFTC GOLD, CFTC 043602).")), pick());
    return root;
  }
  root.append(el("div", { class: "note" }, t(`Carregando ${p.contract}…`, `Loading ${p.contract}…`)));
  void (async () => {
    try {
      const d = await cachedApi(`/api/cftc/contract/${encodeURIComponent(p.contract!)}?${query(p)}`, v);
      const repKey: string | null = d.selected.report ?? (d.groups.SPEC?.report ?? (d.reports.L ? "L" : null));
      const stem: string | null = d.selected.stem ?? (repKey ? (d.groups.SPEC?.stem ?? "noncomm") : null);
      const rep = repKey ? d.reports[repKey] : null;
      if (!rep || !stem) {
        fill(root, el("div", { class: "note" }, t("Sem relatórios para este contrato.", "No reports for this contract.")), pick());
        return;
      }
      const st = rep.classes[stem].stats;
      const title = d.id ? `${d.id} — ${t(d.pt, d.en)}` : d.cftc_name ?? d.code;
      const warn = d.selected.reason ? el("div", { class: "note cft-warn" },
        t(`${tx(d.class)}: ${tx(d.selected.reason)} — mostrando ${t(rep.classes[stem].pt, rep.classes[stem].en)}.`,
          `${tx(d.class)}: ${tx(d.selected.reason)} — showing ${t(rep.classes[stem].pt, rep.classes[stem].en)}.`)) : null;
      const strip = kvStrip([
        [t("Contrato", "Contract"), title],
        ["CFTC", `${d.code}${d.cftc_name ? ` · ${d.cftc_name}` : ""}`],
        [t("Relatório", "Report"), t(rep.name_pt, rep.name_en)],
        [t("Classe", "Class"), t(rep.classes[stem].pt, rep.classes[stem].en)],
        [t("Data", "Date"), date(st.as_of)],
        ["OI", f0(st.oi)],
        [t("Líquido", "Net"), sg0(st.net), updn(st.net)],
        ["% OI", pc1(st.net_pct_oi), updn(st.net_pct_oi)],
        [t("Δ sem.", "Δ wk"), sg0(st.chg_net), updn(st.chg_net)],
        [t("Percentil", "Percentile"), f0(st.pctile), extCls(p.rank === "PCT" ? st.extreme : null)],
        [t("Índice COT", "COT index"), f0(st.index), extCls(p.rank === "IDX" ? st.extreme : null)],
        [t("Janela", "Window"), `${p.window} · n=${st.n}${st.partial ? t(" parcial", " partial") : ""}`],
      ], notesText(st));
      fill(root,
        warn,
        el("div", { class: "cft-dhead" }, strip),
        d.note ? el("div", { class: "note" }, tx(d.note)) : null,
        detailChart(v, p, d, rep, stem),
        boxHead(null, t("Grupos comparáveis e legado (última semana)", "Comparable groups and legacy (latest week)")),
        groupsTable(d, p),
        boxHead(null, t("Últimas 26 semanas", "Last 26 weeks")),
        weeksTable(rep, stem, p),
        d.latest ? boxHead(null, t(`Último relatório completo — posições, variações e traders (CFTC, ${date(d.latest.date)})`,
                                   `Latest full report — positions, changes and traders (CFTC, ${date(d.latest.date)})`)) : null,
        latestTable(d),
        d.errors?.length ? el("div", { class: "note cft-err" }, d.errors.map((e: any) => `${e.report}: ${e.error}`).join(" · ")) : null);
      setExport(() => ({
        name: `cftc_${(d.id ?? d.code).toLowerCase()}_${repKey}`,
        header: ["date", "oi", ...Object.keys(rep.classes).map((k) => `net_${k}`), `net_pct_oi_${stem}`, `rolling_${metricKey(p)}_${p.window}`,
                 "rolling_partial"],
        rows: rep.dates.map((x: string, i: number) => [x, rep.oi[i], ...Object.keys(rep.classes).map((k) => rep.classes[k].net[i]),
                                                         rep.classes[stem].net_pct_oi[i], (p.rank === "IDX" ? rep.classes[stem].rolling_index : rep.classes[stem].rolling_pctile)[i],
                                                         rep.classes[stem].rolling_partial?.[i] ? 1 : 0]),
      }));
    } catch (e) {
      if ((e as any)?.name === "AbortError") return;
      fill(root, el("div", { class: "err", role: "alert" }, el("strong", {}, t("Falha ao consultar a CFTC", "CFTC request failed")),
        el("div", {}, e instanceof Error ? e.message : String(e))));
    }
  })();
  return root;
}

// ---------------------------------------------------------------- definitions

function defsPage(d: any): HTMLElement {
  const mapRows = (d.mapping as any[]).map((m) => ({ group: t(m.pt, m.en), L: m.L ? t(m.L.pt, m.L.en) : null, D: m.D ? t(m.D.pt, m.D.en) : null,
                                                     T: m.T ? t(m.T.pt, m.T.en) : null }));
  const na = () => el("span", { class: "muted", title: t("Classe inexistente neste relatório", "No such class in this report") }, t("— (não existe)", "— (none)"));
  const mapCols: Col<any>[] = [
    { key: "group", label: t("Grupo comparável", "Comparable group") },
    { key: "L", label: t("Legado (todos)", "Legacy (all)"), fmt: (x) => x ?? na() },
    { key: "D", label: t("Desagregado (commodities)", "Disaggregated (commodities)"), fmt: (x) => x ?? na() },
    { key: "T", label: t("TFF (financeiros)", "TFF (financials)"), fmt: (x) => x ?? na() },
  ];
  const ds = Object.entries(d.datasets as Record<string, any>);
  return el("div", { class: "cft-defs" },
    el("div", { class: "cft-dh" }, t("Mapeamento das classes", "Class mapping")),
    el("p", {}, t("As classes NÃO são idênticas entre relatórios. Commodities usam o relatório desagregado; financeiros, o TFF; NONCOMM/COMM/NONREPT usam o legado para todos.",
                  "Classes are NOT identical across reports. Commodities use the disaggregated report; financials, TFF; NONCOMM/COMM/NONREPT use the legacy report for every contract.")),
    table(mapRows, mapCols, { fit: false }),
    el("div", { class: "cft-dh" }, t("Método", "Method")),
    el("p", {}, tx(d.method)),
    el("div", { class: "cft-dh" }, t("Premissas e limitações", "Assumptions and limitations")),
    ...(d.assumptions as any[]).map((a) => el("p", {}, tx(a))),
    el("div", { class: "cft-dh" }, t("Dados", "Data")),
    el("p", {}, t(`CFTC Commitments of Traders (publicreporting.cftc.gov, Socrata), relatórios só de futuros, ${d.history_years} anos de histórico; uma consulta por relatório para o universo inteiro, guardada até o próximo relatório.`,
                  `CFTC Commitments of Traders (publicreporting.cftc.gov, Socrata), futures-only reports, ${d.history_years} years of history; one query per report for the whole universe, kept until the next report.`)),
    ...ds.map(([k, x]) => el("p", {}, `${t(x.name_pt, x.name_en)} (${x.dataset}): ${t("último relatório", "latest report")} ${date(x.as_of)} · ${x.contracts} ${t("contratos", "contracts")} · `
      + `${t("lido em", "read")} ${x.ingested_at ? x.ingested_at.slice(0, 16).replace("T", " ") : "—"}${x.stale ? t(" (cópia antiga: falha na atualização)", " (old copy: refresh failed)") : ""}${k === "L" ? "" : ""}`)),
    d.errors?.length ? el("p", { class: "cft-err" }, (d.errors as any[]).map((e) => `${e.report}: ${e.error}`).join(" · ")) : null);
}

// ---------------------------------------------------------------- header

function strip(d: any) {
  const r = d.report;
  const status = r.stale
    ? t(`ATRASADO · ${r.weeks_behind ?? "?"} sem.`, `LATE · ${r.weeks_behind ?? "?"} wk`)
    : t("em dia", "current");
  return kvStrip([
    [t("Posição de", "Positions as of"), r.as_of ? `${date(r.as_of)} (${t("terça", "Tue")})` : "—"],
    [t("Divulgado", "Released"), r.released ? `${date(r.released)}${r.holiday_week ? t(" (feriado)", " (holiday)") : ""}` : "—"],
    [t("Próximo", "Next"), r.next_as_of ? `${date(r.next_as_of)} → ${date(r.next_release)}` : "—"],
    [t("Status", "Status"), status, r.stale ? "scr-down" : ""],
    [t("Extremos", "Extremes"), `${d.summary.high} ↑ / ${d.summary.low} ↓`],
    [t("Com dados", "With data"), `${d.summary.with_data}/${d.summary.count}`],
  ], t("Data de divulgação estimada pelo calendário: sexta 15:30 ET; com feriado federal na semana, o próximo dia útil",
       "Release date estimated from the calendar: Friday 15:30 ET; with a federal holiday in the week, the next business day"));
}

// ---------------------------------------------------------------- function

register({
  name: "CFTC",
  title: ["Posicionamento CFTC (COT)", "CFTC positioning (COT)"],
  aliases: ["POSN"],
  tails: [...WINDOWS, ...CLASSES.map(([k]) => k), ...EXTS.map(([e]) => e), "PCT", "IDX", "NET", "OIPCT", ...IDS],
  usage: "CFTC [SPEC|AM|HEDGE|NONCOMM|COMM|NONREPT|MM|PM|SWAP|LEV|DEALER|OTHER] [1Y|3Y|5Y] [EXT10|EXT15|EXT20|EXT25] [PCT|IDX] [NET|OIPCT] [<contrato>]",
  examples: ["CFTC", "CFTC HEDGE 5Y", "CFTC AM", "CFTC BRL", "CFTC NONCOMM 1Y IDX", "CFTC GOLD OIPCT"],
  help: [
    "Posicionamento dos relatórios Commitments of Traders da CFTC (só futuros, posições de terça divulgadas na sexta 15:30 ET) para um universo fixo: "
    + "real, índice do dólar, euro, iene, peso mexicano; soja, óleo e farelo, milho, trigo SRW e HRW, açúcar nº 11, café C, algodão, suco de laranja, boi gordo, "
    + "feeder cattle; WTI, Brent (NYMEX), gás natural, ouro, prata, cobre; E-mini S&P 500, Nasdaq-100, Russell 2000, VIX; Treasuries de 2, 5 e 10 anos e bond, "
    + "SOFR 3 meses (sucessor do Eurodólar) e fed funds. Para cada contrato e classe: posição líquida (comprado − vendido), líquido em % dos contratos em aberto, "
    + "variação semanal (contratos e % OI; nula quando falta a semana anterior), índice COT = 100 × (líquido − mín) ÷ (máx − mín) e percentil = posto empírico "
    + "médio (100 × (semanas com líquido < o atual + ½ semanas iguais) ÷ semanas; nulo se a janela não varia) na janela de 1, 3 (padrão) ou 5 anos; extremos em ≤ 15 / ≥ 85 (EXT10/EXT20/EXT25 mudam os limiares; "
    + "IDX ordena pelo índice COT; OIPCT calcula sobre o líquido em % OI). Classes: SPEC especuladores (managed money nas commodities, leveraged funds nos financeiros), "
    + "AM gestores (asset managers, só no TFF), HEDGE produtores/hedgers (producer/merchant nas commodities, dealers nos financeiros); NONCOMM/COMM/NONREPT usam o "
    + "relatório legado para todos; MM/PM/SWAP o desagregado; LEV/DEALER o TFF. As classes não são idênticas entre relatórios: o mapeamento aparece na aba 4. "
    + "Aba 1: ranking pelo extremo (distância de 50), com as três classes comparáveis lado a lado e a minissérie de 52 semanas; aba 2: maiores variações da semana em % OI; "
    + "aba 3: detalhe de um contrato (clique numa linha ou CFTC <contrato>): líquido de cada classe, OI e percentil móvel com as faixas, as últimas 26 semanas e o "
    + "último relatório completo (comprado, vendido, spread, traders). O cabeçalho mostra a data da posição, a divulgação (estimada pelo calendário: feriado "
    + "federal na quarta, quinta ou sexta adia para o próximo dia útil) e se o relatório está atrasado. Dados guardados até o próximo relatório (uma consulta por relatório para o universo inteiro).",
    "Positioning from the CFTC Commitments of Traders reports (futures only, Tuesday positions released Friday 15:30 ET) for a fixed universe: "
    + "Brazilian real, dollar index, euro, yen, Mexican peso; soybeans, soybean oil and meal, corn, SRW and HRW wheat, sugar No. 11, coffee C, cotton, orange juice, "
    + "live and feeder cattle; WTI, Brent (NYMEX), natural gas, gold, silver, copper; E-mini S&P 500, Nasdaq-100, Russell 2000, VIX; 2-, 5- and 10-year Treasuries and "
    + "the bond, 3-month SOFR (Eurodollar's successor) and fed funds. For each contract and class: net position (long − short), net as % of open interest, weekly "
    + "change (contracts and % OI; null when the previous week is missing), COT index = 100 × (net − min) ÷ (max − min) and percentile = empirical rank "
    + "mid-rank (100 × (weeks with net < current + ½ equal weeks) ÷ weeks; null when the window does not vary) over a 1-, 3- (default) or 5-year window; extremes at ≤ 15 / ≥ 85 (EXT10/EXT20/EXT25 change the thresholds; "
    + "IDX ranks by the COT index; OIPCT computes on net % OI). Classes: SPEC speculators (managed money in commodities, leveraged funds in financials), "
    + "AM asset managers (TFF only), HEDGE producers/hedgers (producer/merchant in commodities, dealers in financials); NONCOMM/COMM/NONREPT use the legacy report "
    + "for every contract; MM/PM/SWAP the disaggregated one; LEV/DEALER TFF. Classes are not identical across reports: the mapping is on tab 4. "
    + "Tab 1: ranking by extremeness (distance from 50), with the three comparable classes side by side and a 52-week sparkline; tab 2: the week's biggest moves in % OI; "
    + "tab 3: one contract (click a row or CFTC <contract>): each class's net, OI and the rolling percentile with its bands, the last 26 weeks and the latest full "
    + "report (long, short, spread, traders). The header shows the positions date, the release (estimated from the calendar: a federal holiday on Wednesday, "
    + "Thursday or Friday moves it to the next business day) and whether the report is late. Data is kept until the next report (one query per report for the whole universe).",
  ],
  async render(v) {
    const p = parseTails(v.ctx.tails);
    // a typed command opens the detail with a contract, the ranking without one (not the saved tab: an empty detail)
    const tabStart = nextTab.get(v.panelId) ?? (p.contract ? 2 : 0);
    nextTab.delete(v.panelId);
    let tabs: ReturnType<typeof pageTabs> | null = null;
    const go = (q: Partial<Parsed>, tab?: number) => {
      const next = tab ?? tabs?.current();
      if (next == null) nextTab.delete(v.panelId);
      else nextTab.set(v.panelId, next);
      v.retail(toTails({ ...p, ...q }));
    };
    const open = (id: string) => go({ contract: id }, 2);
    const clsItems = (): MenuItem[] => CLASSES.map(([k, pt, en], i) => ({ label: `${k} — ${t(pt, en)}`, checked: p.cls === k, run: () => go({ cls: k }),
                                                                           head: i === 0 ? t("Grupos comparáveis", "Comparable groups") : i === 3 ? t("Classes de um relatório", "Classes of one report") : undefined,
                                                                           sep: i === 3 }));
    const extItems = (): MenuItem[] => EXTS.map(([e, lo, hi]) => ({ label: `≤ ${lo} / ≥ ${hi}`, checked: p.ext === e, run: () => go({ ext: e }) }));
    const metItems = (): MenuItem[] => [
      { label: t("Percentil (posto empírico)", "Percentile (empirical rank)"), checked: p.rank === "PCT", run: () => go({ rank: "PCT" }), head: t("Ordenar por", "Rank by") },
      { label: t("Índice COT (mín–máx)", "COT index (min–max)"), checked: p.rank === "IDX", run: () => go({ rank: "IDX" }) },
      { label: t("Líquido em contratos", "Net in contracts"), checked: p.basis === "NET", run: () => go({ basis: "NET" }), sep: true, head: t("Base", "Basis") },
      { label: t("Líquido em % do OI", "Net as % of OI"), checked: p.basis === "OIPCT", run: () => go({ basis: "OIPCT" }) },
    ];
    const ctrItems = (): MenuItem[] => [
      { label: t("Nenhum (ranking)", "None (ranking)"), checked: !p.contract, run: () => go({ contract: null }, 0) },
      ...IDS.map((id, i) => ({ label: id, checked: p.contract === id, run: () => go({ contract: id }, 2), sep: i === 0 })),
    ];
    const bCls = menuAct(96, t("Classe", "Class"), clsItems);
    const bExt = menuAct(97, t("Limiares", "Thresholds"), extItems);
    const bMet = menuAct(98, t("Métrica", "Metric"), metItems);
    const bCtr = menuAct(99, t("Contrato", "Contract"), ctrItems);
    const right = el("span", {}, t("Posicionamento CFTC — Commitments of Traders", "CFTC positioning — Commitments of Traders"));
    const subs = subsRow(WINDOWS.map((w, i) => ({ label: w, n: 11 + i, on: w === p.window, run: () => go({ window: w }) })));
    const hdr = el("div", { class: "cft-hdr" });
    v.tool.replaceChildren(head(redBar({ acts: [bCls, bExt, bMet, bCtr], right: [right] }), subs, hdr));
    numberKeys(v, (n) => {
      if (n >= 11 && n < 11 + WINDOWS.length) { go({ window: WINDOWS[n - 11] }); return true; }
      const b = ({ 96: bCls, 97: bExt, 98: bMet, 99: bCtr } as Record<number, HTMLElement>)[n];
      if (b) { b.click(); return true; }
      return false;
    });
    loading(v, t("CFTC · relatórios legado, desagregado e TFF", "CFTC · legacy, disaggregated and TFF reports"));
    try {
      const d = await cachedApi(`/api/cftc/screen?${query(p)}`, v);
      hdr.replaceChildren(strip(d));
      let detailExport: (() => ExportData) | null = null;
      const pick = () => el("div", { class: "cft-pick" }, ...IDS.map((id) => el("button", { class: "chip", onclick: () => open(id) }, id)));
      tabs = pageTabs(v, [
        { label: t("Ranking de extremos", "Extremes ranking"), build: () => rankingPage(p, d, open) },
        { label: t("Movimentos da semana", "Weekly movers"), build: () => moversPage(p, d, open) },
        { label: p.contract ? t(`Detalhe ${p.contract}`, `Detail ${p.contract}`) : t("Detalhe", "Detail"),
          build: () => detailPage(v, p, pick, (fn) => { detailExport = fn; }) },
        { label: t("Mapa de classes e método", "Class map & method"), build: () => defsPage(d) },
      ], { key: "cftc", start: tabStart });
      fill(v.body, tabs.el);
      const exportCols: Col<any>[] = [
        { key: "id", label: "id" }, { key: "code", label: "cftc_code" }, { key: "report", label: "report" }, { key: "class_en", label: "class" },
        { key: "as_of", label: "as_of" }, { key: "oi", label: "oi" }, { key: "net", label: "net" }, { key: "net_pct_oi", label: "net_pct_oi" },
        { key: "chg_net", label: "chg_net" }, { key: "chg_pct_oi", label: "chg_pct_oi" }, { key: "pctile", label: `pctile_${p.window}` },
        { key: "index", label: `cot_index_${p.window}` }, { key: "n", label: "weeks_in_window" }, { key: "extreme", label: "extreme" },
        { key: "partial", label: "partial" }, { key: "missing", label: "missing", raw: (r) => (r.missing ?? []).join(" ") },
      ];
      v.setExport(() => (tabs?.current() === 2 && detailExport ? detailExport()
        : tableExport(`cftc_${p.cls.toLowerCase()}_${p.window.toLowerCase()}`, d.rows, exportCols)));
      v.subtitle(`${tx(d.class)} · ${p.window}`);
      v.status({
        source: d.source,
        base: `${d.summary.with_data}/${d.summary.count} ${t("contratos", "contracts")} · ${t("posição de", "as of")} ${date(d.report.as_of)}`,
        ingested: d.ingested_at,
        ...sourceBadge(d.source, d.ingested_at, 4 * 24 * 60, d.stale),
        ...(d.report.stale ? { badge: "stale" as const, badgeText: t(`relatório atrasado ${d.report.weeks_behind} sem.`, `report ${d.report.weeks_behind} wk late`) } : {}),
      });
    } catch (e) {
      showError(v, e);
    }
  },
});
