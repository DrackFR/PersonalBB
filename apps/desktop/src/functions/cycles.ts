// CYCL and INFL — macro cycles and inflation (worker cycles.py / inflation.py).
// CYCL layout after the "Ciclos globais" widget (references/nofiting-2026-10-31/21 and 19): toolbar with the label, an
// "All" group dropdown, a "1 país" toggle and the country dropdown; a four-quadrant chart centred on the axes with the
// phase names in the corners (Recuperação top-left, Expansão top-right, Recessão bottom-left, Desaceleração
// bottom-right), the leading indicator on the axes, "1 país" bottom-left and the source bottom-right. Below it, the
// country table (phase, months in phase, last date — OECD data lags ~2 months).
// INFL: IPCA by group (contribution, monthly heatmap), cores, diffusion, breakdowns, breakeven (CURVE BR data), US CPI.
import { LineSeries, type IChartApi, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, signClass, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, sparkline, table, tableExport, type Col } from "../ui";
import { pageTabs } from "../screen";
import { lightInk, makeChart } from "./charts";
import "./cycles.css";

// ------------------------------------------------------------------ shared

const NS = "http://www.w3.org/2000/svg";
function svg(w: number, h: number, cls: string) {
  const s = document.createElementNS(NS, "svg");
  s.setAttribute("viewBox", `0 0 ${w} ${h}`);
  s.setAttribute("class", cls);
  const add = (tag: string, attrs: Record<string, string | number>, text?: string, parent: Element = s) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
    if (text != null) e.textContent = text;
    parent.append(e);
    return e;
  };
  return { s, add };
}
const tip = (e: Element, text: string) => e.append(Object.assign(document.createElementNS(NS, "title"), { textContent: text }));
const MONTHS_PT = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"];
const MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
/** "2026-09" / "2026-09-01" → "set/26" (pt) or "Sep 26" (en). */
const mlabel = (ym: string | null | undefined) => {
  if (!ym) return "—";
  const y = ym.slice(2, 4), m = parseInt(ym.slice(5, 7)) - 1;
  return t(`${MONTHS_PT[m]}/${y}`, `${MONTHS_EN[m]} ${y}`);
};
const sgn = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, d)}`);
const pp = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${num(x, d)}%`);
const chip = (label: string, on: boolean, click: () => void, title?: string) =>
  el("button", { class: `chip ${on ? "on" : ""}`, onclick: click, title }, label);
const kpi = (label: string, value: string, sub?: string | Node, title?: string, cls = "") =>
  el("div", { class: "cy-kpi", title }, el("div", { class: "cy-kl" }, label), el("div", { class: `cy-kv ${cls}` }, value),
    sub != null ? el("div", { class: "cy-ks" }, sub) : null);
const noteList = (notes: { pt: string; en: string }[] | undefined) =>
  (notes ?? []).map((n) => el("div", { class: "note" }, t(n.pt, n.en)));

// ------------------------------------------------------------------ CYCL

interface Country {
  code: string; name: string; name_en: string; group: string; kind: "cli" | "ibc"; series: string; source: string;
  date: string; level: number; x: number; y: number; phase: Phase; months: number; prev_phase: Phase | null; since: string;
  trail: [string, number, number][]; spark: number[]; x_pctl: number | null; stale: boolean;
}
type Phase = "recovery" | "expansion" | "slowdown" | "recession";
const PHASE_COLOR: Record<Phase, string> = { recovery: "#3b82f6", expansion: "#22c55e", slowdown: "#f59e0b", recession: "#ef4444" };
const PHASE_NAME: Record<Phase, [string, string]> = {
  recovery: ["Recuperação", "Recovery"], expansion: ["Expansão", "Expansion"],
  slowdown: ["Desaceleração", "Slowdown"], recession: ["Recessão", "Recession"],
};
const phaseName = (p: Phase | null | undefined) => (p ? t(...PHASE_NAME[p]) : "—");
const GROUPS: [string, string, string][] = [["ALL", "Todos", "All"], ["DM", "Desenvolvidos", "Developed"], ["EM", "Emergentes", "Emerging"]];
const TRAILS = ["6M", "12M", "24M"];
const CODES = ["USA", "BRA", "CHN", "DEU", "JPN", "GBR", "FRA", "ITA", "ESP", "CAN", "AUS", "KOR", "IND", "MEX", "IDN", "TUR", "ZAF", "G7", "IBC"];
const codeOf = (tok: string) => (tok === "IBC" ? "BRA-IBC" : tok);
const cname = (c: Country) => t(c.name, c.name_en);

register({
  name: "CYCL",
  aliases: ["CICLOS", "GLCY"],
  title: ["Ciclos globais", "Global business cycles"],
  tails: [...GROUPS.map((g) => g[0]), ...TRAILS, "1P", ...CODES],
  usage: "CYCL [ALL|DM|EM] [1P] [USA|BRA|CHN|…|IBC] [6M|12M|24M]",
  examples: ["CYCL", "CYCL 1P BRA", "CYCL EM 24M"],
  help: [
    "Quadrante do ciclo econômico por país. Eixo x: nível do indicador antecedente composto da OCDE (CLI, ajustado em amplitude; tendência de longo prazo = 100) menos 100 — acima ou abaixo da tendência. Eixo y: variação do CLI em 6 meses (momento). Fases: Expansão (acima da tendência e subindo), Desaceleração (acima e caindo), Recessão (abaixo e caindo), Recuperação (abaixo e subindo). Dados mensais da OCDE via FRED (séries <PAÍS>LOLITOAASTSAM; defasagem de ~1–2 meses: cada linha mostra a própria data). Brasil também pelo IBC-Br dessazonalizado (BCB SGS 24364): hiato em % em relação a uma tendência Hodrick–Prescott unilateral (λ = 129 600; a tendência de cada mês usa só dados até aquele mês) — medida diferente do CLI, mostrada como ponto próprio. O caminho do país selecionado mostra os últimos 6/12/24 meses com seta no ponto atual. 'Todos / Desenvolvidos / Emergentes' filtra os pontos; '1 país' mostra só o selecionado. A tabela traz fase, meses consecutivos na fase, fase anterior e a data do último dado; clique numa linha para selecionar o país.",
    "Business-cycle quadrant per country. x axis: the OECD Composite Leading Indicator (CLI, amplitude adjusted; long-term trend = 100) minus 100 — above or below trend. y axis: 6-month change of the CLI (momentum). Phases: Expansion (above trend and rising), Slowdown (above and falling), Recession (below and falling), Recovery (below and rising). Monthly OECD data via FRED (<COUNTRY>LOLITOAASTSAM series; ~1–2 month lag: each row shows its own date). Brazil is also shown from seasonally adjusted IBC-Br (BCB SGS 24364): the % gap to a one-sided Hodrick–Prescott trend (λ = 129,600; each month's trend uses data up to that month only) — a different measure from the CLI, plotted as its own point. The selected country's path shows the last 6/12/24 months with an arrow at the current point. 'All / Developed / Emerging' filters the points; '1 country' shows only the selected one. The table lists phase, consecutive months in the phase, previous phase and the last data date; click a row to select the country.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const st = {
      group: tails.find((x) => GROUPS.some((g) => g[0] === x)) ?? "ALL",
      one: tails.includes("1P"),
      code: codeOf(tails.find((x) => CODES.includes(x)) ?? "BRA"),
      trail: parseInt(tails.find((x) => TRAILS.includes(x)) ?? "12M"),
    };
    loading(v, "OECD CLI (FRED) · BCB SGS");
    try {
      const d = await api(`/api/cycl?${qs({ trail: 24 })}`, { signal: v.signal });
      drawCycl(v, d, st);
    } catch (e) {
      showError(v, e);
    }
  },
});

function drawCycl(v: View, d: any, st: { group: string; one: boolean; code: string; trail: number }) {
  const all: Country[] = d.countries;
  if (!all.some((c) => c.code === st.code)) st.code = all[0]?.code;
  const byCode = new Map(all.map((c) => [c.code, c]));
  const quad = el("div", { class: "cy-quad" });
  const tblBox = el("div", { class: "cy-tbl" });
  const sideCard = el("div", { class: "cy-card" });

  const groupSel = el("select", { class: "dark-select cy-sel", title: t("Grupo de países", "Country group"),
    onchange: (e: Event) => { st.group = (e.target as HTMLSelectElement).value; redraw(); } },
    ...GROUPS.map(([k, pt, en]) => el("option", { value: k, selected: k === st.group }, t(pt, en))));
  const oneBtn = el("button", { class: `chip cy-one ${st.one ? "on" : ""}`, title: t("Mostrar só o país selecionado", "Show only the selected country"),
    onclick: () => { st.one = !st.one; oneBtn.classList.toggle("on", st.one); redraw(); } }, el("i", { class: "cy-dot" }), t("1 país", "1 country"));
  const ctySel = el("select", { class: "dark-select cy-sel", title: t("País", "Country"),
    onchange: (e: Event) => { st.code = (e.target as HTMLSelectElement).value; redraw(); } },
    ...all.map((c) => el("option", { value: c.code, selected: c.code === st.code }, `${c.kind === "ibc" ? "BR" : c.code.slice(0, 3)} ${cname(c)}`)));
  const trailChips = el("span", { class: "cy-chips" });
  const drawChips = () => trailChips.replaceChildren(...TRAILS.map((x) => chip(x, parseInt(x) === st.trail, () => { st.trail = parseInt(x); redraw(); },
    t("Meses de caminho", "Months of path"))));
  v.tool.replaceChildren(el("span", { class: "cy-tlabel" }, t("Ciclos", "Global"), el("br"), t("globais", "cycles")), groupSel, oneBtn, ctySel, trailChips);

  const visible = () => all.filter((c) => (st.one ? c.code === st.code
    : st.group === "ALL" || (st.group === "DM" ? c.group === "dm" || c.group === "agg" : c.group === "em") || c.code === st.code));

  const cols: Col<Country>[] = [
    { key: "name", label: t("País", "Country"), fmt: (_x, r) => el("span", {}, el("b", { class: "cy-code" }, r.kind === "ibc" ? "IBC" : r.code), cname(r)) },
    { key: "phase", label: t("Fase", "Phase"), fmt: (x: Phase) => el("span", { class: "cy-chip", style: { color: PHASE_COLOR[x], borderColor: PHASE_COLOR[x] } }, phaseName(x)),
      raw: (r) => phaseName(r.phase) },
    { key: "level", label: t("Nível", "Level"), num: true, fmt: (x, r) => (r.kind === "ibc" ? `${sgn(x)}%` : num(x, 2)),
      headTitle: t("CLI (tendência = 100); IBC-Br: hiato % vs tendência HP unilateral", "CLI (trend = 100); IBC-Br: % gap to one-sided HP trend") },
    { key: "y", label: t("Δ 6m", "6m Δ"), num: true, fmt: (x) => sgn(x), cls: (x) => signClass(x) },
    { key: "months", label: t("Meses na fase", "Months in phase"), num: true, fmt: (x) => num(x, 0) },
    { key: "since", label: t("Desde", "Since"), fmt: (x) => mlabel(x) },
    { key: "prev_phase", label: t("Fase anterior", "Previous phase"), fmt: (x: Phase | null) => (x ? el("span", { style: { color: PHASE_COLOR[x] } }, phaseName(x)) : "—"),
      raw: (r) => phaseName(r.prev_phase) },
    { key: "date", label: t("Último dado", "Last data"), fmt: (x, r) => el("span", { class: r.date < (d.asof ?? "") ? "cy-lag" : "" }, mlabel(x)) },
    { key: "spark", label: t("36 meses", "36 months"), fmt: (x: number[], r) => sparkline(x, 70, 16, PHASE_COLOR[r.phase]), raw: () => "" },
  ];

  function redraw() {
    drawChips();
    ctySel.value = st.code;
    const vis = visible();
    const sel = byCode.get(st.code);
    quad.replaceChildren(quadrant(vis, sel, st.trail, d, st.one));
    tblBox.replaceChildren(table(vis, cols, { sortable: true, rowClass: (r) => (r.code === st.code ? "cy-selrow" : ""),
      onRow: (r) => { st.code = r.code; redraw(); } }));
    sideCard.replaceChildren(...(sel ? detail(sel, st.trail) : []));
  }

  fill(v.body, el("div", { class: "cy-root" },
    el("div", { class: "cy-top" }, quad, sideCard),
    el("div", { class: "sect" }, t("Países — clique para selecionar", "Countries — click to select")),
    tblBox,
    el("div", { class: "note" }, t(
      `x = CLI − 100 (OCDE, ajustado em amplitude; tendência = 100) · y = variação em ${d.mom_months} meses · IBC-Br: hiato % vs tendência HP unilateral (λ = 129 600), escala diferente do CLI. Dados mensais com defasagem (OCDE ~1–2 meses): datas por linha; em laranja, os que estão atrás do mês mais recente (${mlabel(d.asof)}).`,
      `x = CLI − 100 (OECD, amplitude adjusted; trend = 100) · y = ${d.mom_months}-month change · IBC-Br: % gap to a one-sided HP trend (λ = 129,600), a different scale from the CLI. Monthly data with a lag (OECD ~1–2 months): dates per row; in orange, those behind the latest month (${mlabel(d.asof)}).`)),
    ...noteList(d.notes)));
  redraw();

  v.subtitle(`${t("dados até", "data to")} ${mlabel(d.asof)}`);
  v.setExport(() => tableExport("cycl", visible(), cols.filter((c) => c.key !== "spark")));
  v.status({ source: "OECD CLI (FRED) · BCB SGS 24364", base: t("mensal", "monthly"), ingested: d.computed_at,
             ...sourceBadge("FRED", d.ingested_at, 24 * 60, d.stale) });
}

function quadrant(vis: Country[], sel: Country | undefined, trail: number, d: any, one: boolean): SVGSVGElement {
  const W = 640, H = 400, P = 26;
  const { s, add } = svg(W, H, "cy-svg");
  const tr = sel ? sel.trail.slice(-(trail + 1)) : [];
  const xs = [...vis.map((c) => c.x), ...tr.map((p) => p[1])], ys = [...vis.map((c) => c.y), ...tr.map((p) => p[2])];
  const nice = (m: number) => { const r = Math.max(0.5, m * 1.18); const st = r > 4 ? 1 : r > 2 ? 0.5 : 0.25; return Math.ceil(r / st) * st; };
  const xr = nice(Math.max(0, ...xs.map(Math.abs))), yr = nice(Math.max(0, ...ys.map(Math.abs)));
  const X = (x: number) => W / 2 + (x / xr) * (W / 2 - P), Y = (y: number) => H / 2 - (y / yr) * (H / 2 - P);

  // tinted quadrants + phase names in the corners
  const q: [Phase, number, number, "start" | "end"][] = [["recovery", P + 8, P + 14, "start"], ["expansion", W - P - 8, P + 14, "end"],
    ["recession", P + 8, H - P - 8, "start"], ["slowdown", W - P - 8, H - P - 8, "end"]];
  for (const [ph, , , ] of q) {
    const left = ph === "recovery" || ph === "recession", top = ph === "recovery" || ph === "expansion";
    add("rect", { x: left ? P : W / 2, y: top ? P : H / 2, width: W / 2 - P, height: H / 2 - P, fill: PHASE_COLOR[ph], "fill-opacity": 0.045 });
  }
  for (const [ph, x, y, anchor] of q) add("text", { x, y, "text-anchor": anchor, class: "cy-qname", fill: PHASE_COLOR[ph] }, phaseName(ph).toUpperCase());

  // axes through the origin with ticks (as in the reference)
  add("line", { x1: P, y1: H / 2, x2: W - P, y2: H / 2, class: "cy-axis" });
  add("line", { x1: W / 2, y1: P, x2: W / 2, y2: H - P, class: "cy-axis" });
  const step = (r: number) => (r > 4 ? 1 : r > 2 ? 0.5 : 0.25);
  for (let x = -xr; x <= xr + 1e-9; x += step(xr)) {
    if (Math.abs(x) < 1e-9) continue;
    add("line", { x1: X(x), y1: H / 2 - 3, x2: X(x), y2: H / 2 + 3, class: "cy-axis" });
    add("text", { x: X(x), y: H / 2 + 13, "text-anchor": "middle", class: "cy-tick" }, num(x, step(xr) < 1 ? 2 : 0));
  }
  for (let y = -yr; y <= yr + 1e-9; y += step(yr)) {
    if (Math.abs(y) < 1e-9) continue;
    add("line", { x1: W / 2 - 3, y1: Y(y), x2: W / 2 + 3, y2: Y(y), class: "cy-axis" });
    add("text", { x: W / 2 - 6, y: Y(y) + 3, "text-anchor": "end", class: "cy-tick" }, num(y, step(yr) < 1 ? 2 : 0));
  }
  add("text", { x: W - P, y: H / 2 - 6, "text-anchor": "end", class: "cy-axlab" }, t("nível do indicador antecedente − 100 →", "leading indicator level − 100 →"));
  add("text", { x: 0, y: 0, transform: `translate(${W / 2 + 12}, ${P + 4}) rotate(90)`, class: "cy-axlab" }, t("← momento (Δ 6m)", "← momentum (6m Δ)"));

  // selected country's path with an arrow at the current point
  if (sel && tr.length > 1) {
    const g = add("g", {});
    const n = tr.length;
    for (let i = 1; i < n; i++) {
      const a = tr[i - 1], b = tr[i];
      add("line", { x1: X(a[1]), y1: Y(a[2]), x2: X(b[1]), y2: Y(b[2]), class: "cy-trail", "stroke-opacity": 0.25 + 0.75 * (i / (n - 1)) }, undefined, g);
    }
    tr.slice(0, -1).forEach((p, i) => {
      const c = add("circle", { cx: X(p[1]), cy: Y(p[2]), r: 2.2, class: "cy-tdot", "fill-opacity": 0.3 + 0.7 * (i / (n - 1)) }, undefined, g);
      tip(c, `${mlabel(p[0])} · x ${sgn(p[1])} · Δ6m ${sgn(p[2])}`);
    });
    const a = tr[n - 2], b = tr[n - 1];
    const ang = Math.atan2(Y(b[2]) - Y(a[2]), X(b[1]) - X(a[1]));
    const hx = X(b[1]), hy = Y(b[2]), L = 9;
    add("path", { d: `M${hx},${hy} L${hx - L * Math.cos(ang - 0.45)},${hy - L * Math.sin(ang - 0.45)} L${hx - L * Math.cos(ang + 0.45)},${hy - L * Math.sin(ang + 0.45)} Z`,
                  class: "cy-arrow" }, undefined, g);
    const p0 = tr[0];
    add("text", { x: X(p0[1]) + 5, y: Y(p0[2]) - 5, class: "cy-tlab" }, mlabel(p0[0]), g);
  }

  // country points
  for (const c of vis) {
    const isSel = sel && c.code === sel.code;
    const g = add("g", { class: `cy-pt ${isSel ? "sel" : ""}` });
    const shape = c.kind === "ibc"
      ? add("rect", { x: X(c.x) - 4, y: Y(c.y) - 4, width: 8, height: 8, transform: `rotate(45 ${X(c.x)} ${Y(c.y)})`, fill: PHASE_COLOR[c.phase] }, undefined, g)
      : add("circle", { cx: X(c.x), cy: Y(c.y), r: isSel ? 5.5 : 4, fill: PHASE_COLOR[c.phase] }, undefined, g);
    tip(shape, `${cname(c)} · ${phaseName(c.phase)} · ${mlabel(c.date)}\nx ${sgn(c.x)} · Δ6m ${sgn(c.y)} · ${c.months} ${t("meses na fase", "months in phase")}`);
    add("text", { x: X(c.x) + 7, y: Y(c.y) + 3.5, class: "cy-lab" }, c.kind === "ibc" ? "IBC-Br" : c.code, g);
  }
  add("text", { x: 4, y: H - 4, class: "cy-foot" }, one ? t("1 país", "1 country") : `${vis.length} ${t("séries", "series")}`);
  add("text", { x: W - 4, y: H - 4, "text-anchor": "end", class: "cy-foot" }, `OECD CLI · FRED · ${mlabel(d.asof)}`);
  return s;
}

function detail(c: Country, trail: number): Node[] {
  const col = PHASE_COLOR[c.phase];
  const tr = c.trail.slice(-(trail + 1));
  const first = tr[0];
  return [
    el("div", { class: "cy-h" }, cname(c), el("span", {}, c.kind === "ibc" ? "IBC-Br · SGS 24364" : c.series.replace("FRED:", ""))),
    el("div", { class: "cy-big" }, el("span", { class: "cy-chip big", style: { color: col, borderColor: col, background: `color-mix(in srgb, ${col} 14%, transparent)` } },
      phaseName(c.phase).toUpperCase())),
    el("div", { class: "cy-sub" }, t(`${c.months} ${c.months === 1 ? "mês" : "meses"} na fase · desde ${mlabel(c.since)}`,
      `${c.months} ${c.months === 1 ? "month" : "months"} in phase · since ${mlabel(c.since)}`)),
    el("div", { class: "cy-kpis" },
      kpi(c.kind === "ibc" ? t("Hiato", "Gap") : "CLI", c.kind === "ibc" ? `${sgn(c.x)}%` : num(c.level, 2), mlabel(c.date)),
      kpi(t("Δ 6m", "6m Δ"), sgn(c.y), undefined, undefined, signClass(c.y)),
      kpi(t("Percentil x", "x pctile"), c.x_pctl == null ? "—" : num(c.x_pctl * 100, 0), t("no histórico", "in history"),
        t("Percentil do nível atual no histórico baixado (~15 anos)", "Percentile of the current level in the fetched history (~15 years)")),
      kpi(t("Fase anterior", "Prev. phase"), phaseName(c.prev_phase))),
    first ? el("div", { class: "cy-sub" }, t(`Caminho: ${mlabel(first[0])} → ${mlabel(c.date)} (${tr.length - 1} meses)`,
      `Path: ${mlabel(first[0])} → ${mlabel(c.date)} (${tr.length - 1} months)`)) : null,
    c.stale ? el("div", { class: "cy-sub cy-lag" }, t("cópia em cache (fonte falhou)", "cached copy (source failed)")) : null,
  ].filter(Boolean) as Node[];
}

// ------------------------------------------------------------------ INFL

const WINDOWS = ["12M", "24M", "36M"];
const LINES: [string, string, string, string][] = [
  ["ipca", "IPCA 12m", "IPCA 12m", "#ff8a1f"],
  ["core5", "Média 5 núcleos 12m", "Mean of 5 cores 12m", "#a78bfa"],
  ["servicos", "Serviços 12m", "Services 12m", "#38bdf8"],
  ["us_cpi", "CPI EUA a/a", "US CPI YoY", "#f4f4f5"],
  ["us_core", "CPI núcleo EUA a/a", "US core CPI YoY", "#71717a"],
];
/** US CPI's near-white line takes the dark chart ink in modern-light (white panel); every other colour is kept. */
const ink = (col: string) => (col === "#f4f4f5" ? lightInk(col) : col);

register({
  name: "INFL",
  // Not "IPCA": that bare token is the IPCA.IDX security (command.ts MACRO_IDS), e.g. "IPCA CHART".
  aliases: ["CPI"],
  title: ["Inflação — IPCA e CPI", "Inflation — IPCA and CPI"],
  tails: WINDOWS,
  usage: "INFL [12M|24M|36M]",
  help: [
    "Painel de inflação. Brasil: IPCA do mês e em 12 meses (SGS 433 / 13522), por grupo (SGS 1635–1643) com peso e contribuição em p.p. (pesos mensais da tabela 7060 do IBGE SIDRA; sem os pesos as contribuições ficam em branco), mapa de calor mensal por grupo, núcleos do BCB (MS, MA, EX0, EX1, EX2, EX3, EX-FE, DP, P55 e a média de EX0, EX3, MS, DP e P55), preços livres, monitorados e serviços, índice de difusão (SGS 21379) com a média de 12 meses, e a meta contínua do CMN (3,0% ± 1,5 p.p. desde 2025). Acumulados em 12 meses = Π(1 + mensal) − 1, só com 12 meses consecutivos. Inflação implícita (breakeven) dos títulos IPCA+ contra o DI1 e contra os prefixados do Tesouro (mesmos dados do CURVE BR; requer brapi Pro). EUA: CPI cheio e núcleo (FRED CPIAUCSL / CPILFESL, dessazonalizados) a/a, m/m e 3 meses anualizado.",
    "Inflation dashboard. Brazil: IPCA for the month and 12 months (SGS 433 / 13522), by group (SGS 1635–1643) with weight and contribution in pp (monthly weights from IBGE SIDRA table 7060; without them contributions stay blank), a monthly heatmap by group, BCB cores (MS, MA, EX0, EX1, EX2, EX3, EX-FE, DP, P55 and the mean of EX0, EX3, MS, DP and P55), market, regulated and services prices, the diffusion index (SGS 21379) with its 12-month mean, and the CMN's continuous target (3.0% ± 1.5 pp since 2025). 12-month figures = Π(1 + monthly) − 1, only over 12 consecutive months. Implied inflation (breakeven) of IPCA+ titles against DI1 and against Tesouro prefixados (the same data as CURVE BR; needs brapi Pro). US: CPI headline and core (FRED CPIAUCSL / CPILFESL, seasonally adjusted) YoY, MoM and 3-month annualised.",
  ],
  async render(v) {
    const win = v.ctx.tails.find((x) => WINDOWS.includes(x)) ?? "24M";
    v.tool.replaceChildren(...WINDOWS.map((w) => chip(w, w === win, () => v.retail(w === "24M" ? [] : [w]), t("Meses no mapa de calor", "Months in the heatmap"))),
      el("span", { style: { width: "8px" } }),
      chip("CURVE BR", false, () => v.run("CURVE BR")), chip("FOCUS", false, () => v.run("FOCUS")), chip("CYCL", false, () => v.run("CYCL")));
    loading(v, "BCB SGS · IBGE SIDRA · FRED");
    try {
      const d = await api(`/api/infl?${qs({ months: parseInt(win) })}`, { signal: v.signal });
      drawInfl(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

/** Diverging colour for a monthly % change: blue below 0, neutral near 0.3, warm above. */
function heat(x: number | null | undefined): string {
  if (x == null) return "transparent";
  if (x < 0) return `rgba(59, 130, 246, ${Math.min(0.85, 0.2 + Math.abs(x) / 1.2)})`;
  const a = Math.min(0.9, Math.max(0.06, (x - 0.15) / 1.4));
  return x < 0.15 ? "rgba(161, 161, 170, .12)" : `rgba(239, 68, 68, ${a})`;
}

function heatmap(rows: { label: string; months: (number | null)[]; bold?: boolean }[], window: string[]) {
  return el("div", { class: "cy-heat", style: { gridTemplateColumns: `minmax(150px, 1.4fr) repeat(${window.length}, minmax(30px, 1fr))` } },
    el("span", { class: "cy-hh" }, ""),
    ...window.map((m) => el("span", { class: "cy-hh" }, mlabel(m))),
    ...rows.flatMap((r) => [
      el("span", { class: `cy-hl ${r.bold ? "b" : ""}`, title: r.label }, r.label),
      ...r.months.map((x, i) => el("span", { class: "cy-hc", style: { background: heat(x) }, title: `${r.label} · ${mlabel(window[i])}: ${pp(x)}` },
        x == null ? "" : num(x, 2))),
    ]));
}

function drawInfl(v: View, d: any) {
  const h = d.headline, us = d.us as any[];
  const core5 = d.cores.find((c: any) => c.key === "MED5");
  const serv = d.parts.find((c: any) => c.key === "servicos");
  const tg = d.target;
  const inBand = h.acc12_official != null && h.acc12_official >= tg.lo && h.acc12_official <= tg.hi;
  const diff = d.diffusion;

  const kpis = el("div", { class: "cy-kpis wide" },
    kpi(t(`IPCA ${mlabel(d.last)}`, `IPCA ${mlabel(d.last)}`), pp(h.m), t(`ano ${pp(h.ytd)}`, `YTD ${pp(h.ytd)}`)),
    kpi(t("IPCA 12 meses", "IPCA 12 months"), pp(h.acc12_official ?? h.acc12), t(`ant. ${pp(h.acc12_prev)} · meta ${num(tg.center, 1)}% ± ${num(tg.hi - tg.center, 1)}`,
      `prev. ${pp(h.acc12_prev)} · target ${num(tg.center, 1)}% ± ${num(tg.hi - tg.center, 1)}`), t("SGS 13522 (oficial)", "SGS 13522 (official)"), inBand ? "" : "down"),
    kpi(t("Núcleos (média 5) 12m", "Cores (mean of 5) 12m"), pp(core5?.acc12), t(`mês ${pp(core5?.m)}`, `month ${pp(core5?.m)}`)),
    kpi(t("Serviços 12m", "Services 12m"), pp(serv?.acc12), t(`mês ${pp(serv?.m)}`, `month ${pp(serv?.m)}`)),
    kpi(t("Difusão", "Diffusion"), pp(diff.last, 1), t(`média 12m ${pp(diff.avg12, 1)}`, `12m avg ${pp(diff.avg12, 1)}`),
      t("% dos itens do IPCA com alta de preço (SGS 21379)", "% of IPCA items with a price rise (SGS 21379)"), diff.last != null && diff.avg12 != null && diff.last > diff.avg12 ? "down" : ""),
    ...us.map((u) => kpi(t(u.name, u.name_en), pp(u.yoy), t(`${mlabel(u.last_month)} · m/m ${pp(u.mom)}`, `${mlabel(u.last_month)} · MoM ${pp(u.mom)}`))));

  // ---- chart: 12-month rates with the target band
  const box = el("div", { class: "chart-box" });
  const legend = el("div", { class: "cy-legend" }, ...LINES.map(([, pt, en, col]) => el("span", {}, el("i", { style: { background: ink(col) } }), t(pt, en))),
    el("span", {}, el("i", { class: "dash" }), t("meta CMN (bandas)", "CMN target (bands)")));
  const chartBox = el("div", { class: "cy-chart" }, el("div", { class: "chart-wrap" }, box), legend);

  // ---- groups table
  const maxC = Math.max(0.01, ...d.groups.map((g: any) => Math.abs(g.contrib ?? 0)));
  const gcols: Col<any>[] = [
    { key: "name", label: t("Grupo", "Group"), fmt: (_x, r) => t(r.name, r.name_en) },
    { key: "weight", label: t("Peso", "Weight"), num: true, fmt: (x) => pp(x, 1), headTitle: t(`Peso mensal (SIDRA 7060, ${mlabel(d.weights_period)})`, `Monthly weight (SIDRA 7060, ${mlabel(d.weights_period)})`) },
    { key: "m", label: mlabel(d.last), num: true, fmt: (x) => pp(x), cls: (x) => (x < 0 ? "down" : "") },
    { key: "contrib", label: t("Contrib. p.p.", "Contrib. pp"), num: true, fmt: (x) => (x == null ? "—" : el("span", { class: "cy-cbar" },
        el("i", { style: { width: `${(Math.abs(x) / maxC) * 100}%`, background: x < 0 ? "var(--down)" : "var(--accent)" } }), num(x, 3))) },
    { key: "ytd", label: t("No ano", "YTD"), num: true, fmt: (x) => pp(x) },
    { key: "acc12", label: t("12 meses", "12 months"), num: true, fmt: (x) => pp(x) },
    { key: "acc12_prev", label: t("12m ant.", "12m prev."), num: true, fmt: (x) => pp(x) },
  ];
  const groups = table(d.groups, gcols, { sortable: true, footer: [{ rows: [{ name: "IPCA", name_en: "IPCA", weight: 100, m: h.m,
    contrib: d.groups.every((g: any) => g.contrib != null) ? d.groups.reduce((s: number, g: any) => s + g.contrib, 0) : null,
    ytd: h.ytd, acc12: h.acc12, acc12_prev: h.acc12_prev }] }] });

  const hm = heatmap([{ label: "IPCA", months: h.months, bold: true }, ...d.groups.map((g: any) => ({ label: t(g.name, g.name_en), months: g.months })),
    ...d.parts.map((p: any) => ({ label: t(p.name, p.name_en), months: p.months })),
    { label: t("Média 5 núcleos", "Mean of 5 cores"), months: core5?.months ?? [], bold: true }], d.window);

  // ---- cores table
  const ccols: Col<any>[] = [
    { key: "key", label: t("Núcleo", "Core"), fmt: (x, r) => el("span", { title: t(r.name, r.name_en) }, el("b", { class: "cy-code" }, x), t(r.name, r.name_en)) },
    { key: "m", label: mlabel(d.last), num: true, fmt: (x) => pp(x) },
    { key: "acc12", label: t("12 meses", "12 months"), num: true, fmt: (x) => pp(x) },
    { key: "acc12_prev", label: t("12m ant.", "12m prev."), num: true, fmt: (x) => pp(x) },
    { key: "d12", label: "Δ", num: true, fmt: (_x, r) => (r.acc12 != null && r.acc12_prev != null ? sgn(r.acc12 - r.acc12_prev) : "—"),
      cls: (_x, r) => (r.acc12 != null && r.acc12_prev != null ? (r.acc12 > r.acc12_prev ? "down" : "up") : "") },
    { key: "months", label: t("Mensal", "Monthly"), fmt: (x: (number | null)[]) => sparkline(x, 80, 16), raw: () => "" },
  ];
  const cores = table([...d.cores, ...d.parts], ccols, { rowClass: (r) => (r.key === "MED5" ? "cy-bold" : "") });

  // ---- diffusion bars
  const dh: [string, number][] = (diff.hist as [string, number][]).slice(-d.window.length);
  const dW = 560, dH = 120;
  const { s: dsvg, add } = svg(dW, dH, "cy-svg");
  if (dh.length) {
    const lo = Math.min(30, ...dh.map((p) => p[1])), hi = Math.max(80, ...dh.map((p) => p[1]));
    const bw = (dW - 30) / dh.length;
    const Yd = (x: number) => dH - 14 - ((x - lo) / (hi - lo)) * (dH - 24);
    for (const g of [40, 50, 60, 70]) if (g > lo && g < hi) {
      add("line", { x1: 26, x2: dW, y1: Yd(g), y2: Yd(g), class: "cy-grid" });
      add("text", { x: 22, y: Yd(g) + 3, "text-anchor": "end", class: "cy-tick" }, String(g));
    }
    dh.forEach(([m, x], i) => {
      const r = add("rect", { x: 28 + i * bw + 1, y: Yd(x), width: Math.max(1, bw - 2), height: dH - 14 - Yd(x), class: "cy-dbar" });
      tip(r, `${mlabel(m)}: ${pp(x, 1)}`);
      if (i % Math.ceil(dh.length / 8) === 0) add("text", { x: 28 + i * bw + bw / 2, y: dH - 2, "text-anchor": "middle", class: "cy-tick" }, mlabel(m));
    });
    if (diff.avg12 != null) {
      add("line", { x1: 26, x2: dW, y1: Yd(diff.avg12), y2: Yd(diff.avg12), class: "cy-avg" });
      add("text", { x: dW - 2, y: Yd(diff.avg12) - 3, "text-anchor": "end", class: "cy-tick" }, t(`média 12m ${num(diff.avg12, 1)}`, `12m avg ${num(diff.avg12, 1)}`));
    }
  }

  // ---- US
  const ucols: Col<any>[] = [
    { key: "name", label: t("Série", "Series"), fmt: (_x, r) => el("span", {}, el("b", { class: "cy-code" }, r.code), t(r.name, r.name_en)) },
    { key: "last_month", label: t("Mês", "Month"), fmt: (x) => mlabel(x) },
    { key: "mom", label: t("m/m", "MoM"), num: true, fmt: (x) => pp(x) },
    { key: "ann3m", label: t("3m anualiz.", "3m ann."), num: true, fmt: (x) => pp(x) },
    { key: "yoy", label: t("a/a", "YoY"), num: true, fmt: (x) => pp(x) },
    { key: "yoy_prev", label: t("a/a ant.", "prev. YoY"), num: true, fmt: (x) => pp(x) },
  ];

  const beiBox = el("div", { class: "cy-bei" }, el("div", { class: "cy-sub" }, t("carregando breakeven (Tesouro Direto · DI1)…", "loading breakeven (Tesouro Direto · DI1)…")));

  // Terminal layout: the headline figures on top, the sections in numbered tabs instead of a long scroll —
  // 1) chart, groups and cores, 2) monthly heatmap and diffusion, 3) US CPI and implied inflation.
  const pg = (...kids: (HTMLElement | SVGSVGElement | null)[]) => el("div", { class: "cy-root" }, ...(kids as HTMLElement[]));
  const tabs = pageTabs(v, [
    { label: "IPCA", build: () => pg(chartBox,
        el("div", { class: "cy-grid2" },
          el("div", {}, el("div", { class: "sect" }, t(`IPCA por grupo — ${mlabel(d.last)}`, `IPCA by group — ${mlabel(d.last)}`)), groups),
          el("div", {}, el("div", { class: "sect" }, t("Núcleos e aberturas", "Cores and breakdowns")), cores))) },
    { label: t("Mensal e difusão", "Monthly and diffusion"), build: () => pg(
        el("div", { class: "sect" }, t(`Variação mensal (%) — ${d.window.length} meses`, `Monthly change (%) — ${d.window.length} months`)), hm,
        el("div", { class: "sect" }, t("Índice de difusão (% dos itens em alta)", "Diffusion index (% of items rising)")), dsvg) },
    { label: t("EUA e implícita", "US and implied"), build: () => pg(
        el("div", { class: "sect" }, t("EUA — CPI (FRED, dessazonalizado)", "US — CPI (FRED, seasonally adjusted)")), table(us, ucols),
        el("div", { class: "sect" }, t("Inflação implícita — IPCA+ × DI1 e × prefixados do Tesouro", "Implied inflation — IPCA+ vs DI1 and vs Tesouro prefixados")),
        beiBox,
        el("div", { class: "note" }, t(
          "Acumulados = Π(1 + mensal) − 1 sobre 12 meses consecutivos (o IPCA 12m em destaque é o oficial, SGS 13522). Contribuição = peso × variação do mês / 100. Meta: contínua de 3,0% com intervalo de ± 1,5 p.p. desde jan/2025 (CMN). Mapa: azul = deflação, cinza ≈ estável, vermelho = alta mais forte.",
          "Cumulative = Π(1 + monthly) − 1 over 12 consecutive months (the headline IPCA 12m is the official SGS 13522). Contribution = weight × the month's change / 100. Target: continuous 3.0% with a ± 1.5 pp band since Jan 2025 (CMN). Heatmap: blue = deflation, grey ≈ flat, red = stronger rise.")),
        ...noteList(d.notes)) },
  ], { strip: el("div", { class: "cy-root", style: { flex: "none", paddingBottom: "2px" } }, kpis), start: 0 });
  fill(v.body, tabs.el);

  // chart series
  const c: IChartApi = makeChart(v, box);
  const toTime = (m: string) => `${m}-01` as Time;
  const start = (d.chart.ipca[0]?.[0] as string | undefined) ?? "2000-01";
  for (const [key, , , col] of LINES) {
    const pts = (d.chart[key] ?? []) as [string, number][];
    c.addSeries(LineSeries, { color: ink(col), lineWidth: key === "ipca" ? 2 : 1, priceLineVisible: false, lastValueVisible: true })
      .setData(pts.filter((p) => p[0] >= start).map((p) => ({ time: toTime(p[0]), value: p[1] })));
  }
  const months = (d.chart.ipca as [string, number][]).map((p) => p[0]).filter((m) => m >= tg.since.slice(0, 7));
  for (const lvl of [tg.lo, tg.center, tg.hi]) {
    c.addSeries(LineSeries, { color: lvl === tg.center ? "rgba(34,197,94,.7)" : "rgba(34,197,94,.45)", lineWidth: 1, lineStyle: lvl === tg.center ? 0 : 2,
                              priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false })
      .setData(months.map((m) => ({ time: toTime(m), value: lvl })));
  }
  c.timeScale().fitContent();

  v.subtitle(`IPCA ${mlabel(d.last)} ${pp(h.m)} · 12m ${pp(h.acc12_official ?? h.acc12)}`);
  v.setExport(() => ({ name: `infl_${d.last}`, header: ["serie", ...d.window],
    rows: [["IPCA", ...h.months], ...d.groups.map((g: any) => [g.name, ...g.months]), ...d.parts.map((p: any) => [p.name, ...p.months]),
           ...d.cores.map((k: any) => [k.key, ...k.months])] }));
  v.status({ source: "BCB SGS · IBGE SIDRA 7060 · FRED", base: t("mensal", "monthly"), ingested: d.computed_at,
             ...sourceBadge("BCB SGS", d.ingested_at, 24 * 60, d.stale) });

  loadBei(v, beiBox);
}

async function loadBei(v: View, box: HTMLElement) {
  try {
    const b = await api("/api/infl/bei", { signal: v.signal });
    if (!b.available || !b.rows.length) {
      box.replaceChildren(el("div", { class: "note" }, b.note ? t(b.note.pt, b.note.en) : t("Sem títulos IPCA+ disponíveis.", "No IPCA+ titles available.")));
      return;
    }
    const cols: Col<any>[] = [
      { key: "name", label: t("Título", "Title"), fmt: (x, r) => x ?? r.symbol },
      { key: "maturity", label: t("Vencimento", "Maturity"), fmt: (x) => date(x) },
      { key: "years", label: t("Anos", "Years"), num: true, fmt: (x) => num(x, 1) },
      { key: "real", label: t("IPCA+ (real)", "IPCA+ (real)"), num: true, fmt: (x) => pp(x) },
      { key: "di", label: "DI1", num: true, fmt: (x) => pp(x) },
      { key: "bei_di", label: t("Implícita × DI1", "Implied vs DI1"), num: true, fmt: (x) => pp(x), cls: () => "cy-strong" },
      { key: "pre_td", label: t("Prefixado TD (interp.)", "TD prefixado (interp.)"), num: true, fmt: (x) => pp(x) },
      { key: "bei_td", label: t("Implícita × TD", "Implied vs TD"), num: true, fmt: (x) => pp(x), cls: () => "cy-strong" },
    ];
    box.replaceChildren(table(b.rows, cols, { sortable: true }),
      el("div", { class: "note" }, t(`Tesouro Direto ${date(b.td_date)} · DI1 ${date(b.di_date)}${b.fixture ? " · FIXTURE" : ""}. `, `Tesouro Direto ${date(b.td_date)} · DI1 ${date(b.di_date)}${b.fixture ? " · FIXTURE" : ""}. `),
        t(b.note.pt, b.note.en)));
  } catch (e) {
    if ((e as any)?.name === "AbortError") return;
    box.replaceChildren(el("div", { class: "note" }, t("Breakeven indisponível: ", "Breakeven unavailable: "), e instanceof Error ? e.message : String(e)));
  }
}
