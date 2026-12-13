// WS / OIS / NSV / VCUB (worker: swapcurves.py on sources/dtcc_sdr.py). Swap, OIS and zero-coupon inflation-swap curves
// by currency reduced from the trades publicly reported to the DTCC swap data repository: the world swap matrix with
// changes, one curve with its prints, bootstrapped zero / forward curve, forward matrices (computed and traded) and DV01,
// curve history, the OIS-implied overnight path, and swaption normal vols (ATM grid, cube by strike, prints) next to MOVE
// and realised Treasury vol. Rates are public prints, not dealer quotes: computed values in italics, counts shown.
import { api, qs } from "../api";
import { register } from "../command";
import { date, t } from "../format";
import type { View } from "../types";
import { el, loading, showError, sourceBadge, table, type Col } from "../ui";
import { card, lineChart as dateChart } from "./altdata";
import { lineChart } from "./pachart";
import { bp, calc, errorsNote, heatGrid, n, pc, pick, signCls, source, tabs, tailValue, tr } from "./ratesxkit";

const COLORS = ["var(--series-2)", "var(--series-6)", "var(--series-1)", "var(--series-3)", "var(--series-5)", "var(--series-4)"];
const WS_TABS = [["MATRIX", "Matriz", "Matrix"], ["CURVE", "Curva", "Curve"], ["HIST", "Histórico", "History"], ["INFL", "Inflação", "Inflation"]] as const;
type WsTab = (typeof WS_TABS)[number][0];
const KINDS = [["ALL", "Todas", "All"], ["OIS", "OIS", "OIS"], ["IBOR", "IBOR", "IBOR"]] as const;
const CURVE_IDS = ["USD-SOFR", "USD-FF", "EUR-ESTR", "EUR-EURIBOR", "GBP-SONIA", "JPY-TONA", "CHF-SARON", "CAD-CORRA", "AUD-BBSW", "AUD-AONIA",
  "NZD-BKBM", "SEK-STIBOR", "NOK-NIBOR", "DKK-CIBOR", "PLN-WIBOR", "CZK-PRIBOR", "HUF-BUBOR", "ZAR-ZARONIA", "ZAR-JIBAR", "MXN-TIIE",
  "BRL-CDI", "CLP-CAMARA", "COP-IBR", "KRW-CD", "INR-MIBOR", "SGD-SORA", "THB-THOR", "CNY-REPO", "HKD-HIBOR", "TWD-TAIBOR", "MYR-KLIBOR", "ILS-SHIR"];
const INFL_IDS = ["USD-CPI", "EUR-HICPX", "EUR-FRCPI", "GBP-RPI"];
const VOL_CCY = [["USD", "USD", "USD"], ["EUR", "EUR", "EUR"], ["GBP", "GBP", "GBP"], ["JPY", "JPY", "JPY"], ["CHF", "CHF", "CHF"], ["CAD", "CAD", "CAD"], ["AUD", "AUD", "AUD"]] as const;
type VolCcy = (typeof VOL_CCY)[number][0];

const sdrNote = () => el("div", { class: "alt-note" }, t(
  "Fonte: negócios públicos reportados ao repositório DTCC (CFTC parte 43), uma sessão por dia (arquivo do dia seguinte). Não são cotações de dealer: a taxa é a mediana dos últimos negócios filtrados de cada prazo.",
  "Source: public trades reported to the DTCC repository (CFTC part 43), one session a day (file of the next day). Not dealer quotes: the rate is the median of each tenor's last filtered prints."));
const signed = (x: number | null | undefined) => el("span", { class: signCls(x) }, bp(x));
const curveOf = (tails: string[], ids: string[], dflt: string) => tails.map((x) => x.toUpperCase()).find((x) => ids.includes(x)) ?? dflt;

// ------------------------------------------------------------------ WS: matrix

async function renderMatrix(v: View, root: HTMLElement, kind: string, open: (id: string) => void) {
  loading(v, "DTCC SDR");
  let d: any;
  try { d = await api(`/api/swpc?${qs({ kind: kind.toLowerCase() })}`, { signal: v.signal, timeoutMs: 180_000 }); } catch (e) { return showError(v, e); }
  const chgKey = "1D";
  const cols: Col<any>[] = [
    { key: "id", label: t("Curva", "Curve"), fmt: (x, r) => el("a", { href: "#", title: tr(r.name), onclick: (e: Event) => { e.preventDefault(); open(x); } }, x) },
    ...d.tenors.map((tn: string, j: number): Col<any> => ({ key: `t${j}`, label: tn, num: true,
      fmt: (_: unknown, r: any) => r.rates[j] == null ? "—" : el("span", { title: `n = ${r.n[j]} · Δ1D ${bp(r.chg[chgKey]?.[j])} · Δ1S ${bp(r.chg["1W"]?.[j])} · Δ1M ${bp(r.chg["1M"]?.[j])}` }, n(r.rates[j], 3)) })),
  ];
  const chgCols: Col<any>[] = [
    { key: "id", label: t("Curva", "Curve") },
    ...d.tenors.map((tn: string, j: number): Col<any> => ({ key: `c${j}`, label: tn, num: true, fmt: (_: unknown, r: any) => signed(r.chg[chgKey]?.[j]) })),
  ];
  const cmp = d.compare_dates ?? {};
  root.replaceChildren(
    card(`${t("Swaps por moeda (% a.a., taxa fixa)", "Swaps by currency (% p.a., fixed rate)")} · ${date(d.date)}`, table(d.rows, cols, { kit: false }), sdrNote(),
      el("div", { class: "alt-note" }, tr([d.method.pt, d.method.en])), source(d)),
    card(`${t("Variação vs sessão anterior (bp)", "Change vs previous session (bp)")}${cmp["1D"] ? ` · ${date(cmp["1D"])}` : ""}`, table(d.rows, chgCols, { kit: false }),
      el("div", { class: "alt-note" }, t("Passe o mouse numa taxa para ver Δ 1 semana e 1 mês (quando as sessões já estão guardadas) e o número de negócios.",
        "Hover a rate for the 1-week and 1-month changes (once those sessions are stored) and the trade count."))));
  v.status({ source: "DTCC SDR", event: d.date, ...sourceBadge("WS", d.ingested_at ?? d.fetched_at, 1440, false) });
}

// ------------------------------------------------------------------ WS: one curve

function printsTable(rows: any[]) {
  const cols: Col<any>[] = [
    { key: "tenor", label: t("Prazo", "Tenor") },
    { key: "rate", label: t("Taxa", "Rate"), num: true, fmt: (x) => calc(n(x, 4), t("Mediana dos últimos 7 negócios filtrados", "Median of the last 7 filtered prints")) },
    { key: "median", label: t("Mediana dia", "Day median"), num: true, fmt: (x) => n(x, 4) },
    { key: "vwap", label: t("Média pond.", "Notional-wtd"), num: true, fmt: (x) => n(x, 4) },
    { key: "lo", label: t("Mín.", "Low"), num: true, fmt: (x) => n(x, 4) },
    { key: "hi", label: t("Máx.", "High"), num: true, fmt: (x) => n(x, 4) },
    { key: "n", label: "n", num: true },
    { key: "dropped", label: t("Descart.", "Dropped"), num: true },
    { key: "notional", label: t("Nocional (mi)", "Notional (mn)"), num: true, fmt: (x) => n(x, 0) },
    { key: "last_ts", label: t("Último (UTC)", "Last (UTC)"), fmt: (x) => (x ? String(x).slice(11, 16) : "—") },
  ];
  return table(rows, cols, { kit: false });
}

async function renderCurve(v: View, root: HTMLElement, id: string) {
  loading(v, id);
  let d: any;
  try { d = await api(`/api/swpc/curve?${qs({ id })}`, { signal: v.signal, timeoutMs: 180_000 }); } catch (e) { return showError(v, e); }
  const xs = d.curve.map((p: any) => p.years);
  const chart = lineChart(xs, [
    { name: "Zero", color: "var(--series-2)", values: d.curve.map((p: any) => p.zero) },
    { name: t("Forward 3M", "3M forward"), color: "var(--series-6)", values: d.curve.map((p: any) => p.fwd3m), dash: true },
    { name: "Par", color: "var(--series-1)", values: d.curve.map((p: any) => p.par) },
  ], { yFmt: (x) => pc(x, 2), xFmt: (x) => `${x}${t("a", "y")}`, numericX: true, dots: true, height: 240 });
  const fp = d.forward_par;
  const gridPar = heatGrid(fp.rows.map((r: any) => (r.start === "0" ? "Spot" : `${r.start} fwd`)), fp.tenors, fp.rows.map((r: any) => r.rates),
    (x) => (x == null ? "—" : n(x, 3)), { corner: t("início \\ prazo", "start \\ tenor") });
  const ft = d.forward_traded;
  const gridTr = heatGrid(ft.rows.map((r: any) => `${r.start} fwd`), ft.tenors, ft.rows.map((r: any) => r.cells.map((c: any) => c?.rate ?? null)),
    (x) => (x == null ? "" : n(x, 3)), { corner: t("início \\ prazo", "start \\ tenor"),
      title: (i, j) => { const c = ft.rows[i].cells[j]; return c ? `n = ${c.n} · ${t("nocional", "notional")} ${n(c.notional, 0)} mi` : ""; } });
  const dv = d.curve.filter((p: any) => p.dv01_per_mm != null);
  const dvTable = table(dv, [
    { key: "years", label: t("Prazo (anos)", "Tenor (years)"), num: true },
    { key: "par", label: "Par", num: true, fmt: (x) => calc(n(x, 4)) },
    { key: "zero", label: "Zero", num: true, fmt: (x) => calc(n(x, 4)) },
    { key: "fwd1y", label: t("Fwd 1A", "1Y fwd"), num: true, fmt: (x) => calc(n(x, 4)) },
    { key: "df", label: "DF", num: true, fmt: (x) => calc(n(x, 6)) },
    { key: "dv01_per_mm", label: `DV01 / 1 mi (${d.currency})`, num: true, fmt: (x) => calc(n(x, 0), t("Anuidade × 1 bp × 1 milhão", "Annuity × 1 bp × 1 million")) },
  ], { kit: false });
  root.replaceChildren(
    card(`${d.id} · ${tr(d.name)} · ${date(d.date)}`, printsTable(d.tenors), sdrNote(),
      el("div", { class: "alt-note" }, `${t("Perna fixa", "Fixed leg")}: ${d.fixed_leg}. ${tr([d.method.pt, d.method.en])}`), source(d)),
    card(t("Curvas zero, forward 3M e par (bootstrap, calculadas)", "Zero, 3M forward and par curves (bootstrap, computed)"), chart),
    card(t("Forwards par calculados (início × prazo, %)", "Computed forward par swaps (start × tenor, %)"), gridPar),
    card(t("Forwards negociados no dia (início × prazo, %)", "Forward swaps traded today (start × tenor, %)"), gridTr,
      el("div", { class: "alt-note" }, t("Swaps com início 1, 2, 3, 5 ou 10 anos à frente negociados na sessão (mediana); vazio = sem negócio.",
        "Swaps starting 1, 2, 3, 5 or 10 years ahead traded in the session (median); blank = no print."))),
    card(t("Fatores de desconto e DV01 por prazo", "Discount factors and DV01 by tenor"), dvTable));
  v.status({ source: "DTCC SDR", event: d.date, ...sourceBadge("WS", d.ingested_at ?? d.fetched_at, 1440, false) });
}

// ------------------------------------------------------------------ WS: history

async function renderHist(v: View, root: HTMLElement, id: string, sessions: string) {
  loading(v, t("sessões guardadas", "stored sessions"));
  let d: any;
  try { d = await api(`/api/swpc/history?${qs({ id, tenor: INFL_IDS.includes(id) ? "2Y,5Y,10Y" : "2Y,5Y,10Y,30Y", sessions })}`, { signal: v.signal, timeoutMs: 300_000 }); } catch (e) { return showError(v, e); }
  const lines = d.tenors.map((tn: string, i: number) => ({ name: tn, color: COLORS[i % COLORS.length], dates: d.series[tn].map((p: any) => p.date), values: d.series[tn].map((p: any) => p.value) }));
  const b = dateChart(v, 260, lines, (x) => pc(x, 3));
  const pickers = el("div", { class: "rx-chips" }, ...["20", "60", "130", "260"].map((s) => el("button", { class: `chip${s === sessions ? " on" : ""}`, onclick: () => v.retail(["HIST", id, "N", s]) }, `${s} ${t("sessões", "sessions")}`)));
  root.replaceChildren(card(`${id} · ${tr(d.name)} · ${d.sessions} ${t("sessões", "sessions")}`, pickers, b.wrap,
    el("div", { class: "alt-note" }, tr([d.note.pt, d.note.en])), source(d)));
  requestAnimationFrame(b.draw);
  v.status({ source: "DTCC SDR", ...sourceBadge("WS", d.fetched_at, 1440, false) });
}

// ------------------------------------------------------------------ WS: inflation swaps

async function renderInfl(v: View, root: HTMLElement, open: (id: string) => void) {
  loading(v, "DTCC SDR");
  let d: any;
  try { d = await api(`/api/swpc/inflation`, { signal: v.signal, timeoutMs: 180_000 }); } catch (e) { return showError(v, e); }
  const cols: Col<any>[] = [
    { key: "id", label: t("Swap", "Swap"), fmt: (x, r) => el("a", { href: "#", title: tr(r.name), onclick: (e: Event) => { e.preventDefault(); open(x); } }, x) },
    ...d.tenors.map((tn: string, j: number): Col<any> => ({ key: `t${j}`, label: tn, num: true,
      fmt: (_: unknown, r: any) => (r.rates[j] == null ? "—" : el("span", { title: `n = ${r.n[j]} · Δ1D ${bp(r.chg["1D"]?.[j])}` }, n(r.rates[j], 3))) })),
    { key: "fwd5y5y", label: "5A5A", num: true, fmt: (x) => calc(n(x, 3), t("Forward 5 anos daqui a 5, calculado", "5-year forward 5 years ahead, computed")) },
  ];
  root.replaceChildren(card(`${t("Swaps de inflação zero cupom (% a.a.)", "Zero-coupon inflation swaps (% p.a.)")} · ${date(d.date)}`, table(d.rows, cols, { kit: false }),
    sdrNote(), el("div", { class: "alt-note" }, tr([d.method.pt, d.method.en])), source(d)));
  v.status({ source: "DTCC SDR", event: d.date, ...sourceBadge("WS", d.ingested_at ?? d.fetched_at, 1440, false) });
}

function renderWs(dflt: WsTab) {
  return async (v: View) => {
    const tails = v.ctx.tails;
    const tab = pick(tails, WS_TABS.map((x) => x[0]), dflt);
    const kind = pick(tails, KINDS.map((x) => x[0]), "ALL");
    const all = [...CURVE_IDS, ...INFL_IDS];
    const id = curveOf(tails, all, tab === "INFL" ? "USD-CPI" : "USD-SOFR");
    const sessions = ["20", "60", "130", "260"].includes(tailValue(tails, "N") ?? "") ? tailValue(tails, "N")! : "60";
    const go = (x: WsTab) => v.retail([x, ...(x === "CURVE" || x === "HIST" ? [id] : x === "MATRIX" && kind !== "ALL" ? [kind] : [])]);
    v.tool.replaceChildren(tabs(WS_TABS, tab, go), ...(tab === "MATRIX" ? [tabs(KINDS, kind, (k) => v.retail(["MATRIX", k]))] : []));
    const root = el("div", { class: "alt-root" });
    v.body.replaceChildren(root);
    const open = (x: string) => v.retail(["CURVE", x]);
    if (tab === "CURVE") return renderCurve(v, root, INFL_IDS.includes(id) ? "USD-SOFR" : id);
    if (tab === "HIST") return renderHist(v, root, id, sessions);
    if (tab === "INFL") return renderInfl(v, root, (x) => v.retail(["HIST", x]));
    return renderMatrix(v, root, kind, open);
  };
}

const WS_HELP: [string, string] = [
  "Swaps de juros de 32 curvas (SOFR, Fed funds, €STR, EURIBOR, SONIA, TONA, SARON, CORRA, BBSW, STIBOR, NIBOR, WIBOR, TIIE, CDI, ZARONIA, KRW CD, MIBOR, SORA…) a partir dos negócios públicos do repositório DTCC (CFTC): matriz por moeda e prazo com variações, a curva de cada índice com os negócios, curva zero e forward por bootstrap, forwards calculados e negociados e DV01, o histórico das sessões guardadas e os swaps de inflação zero cupom (CPI-U, HICPxT, CPI França, RPI). Swaps B3 (DI × pré, DI × IPCA) continuam em SWAP.",
  "Interest-rate swaps of 32 curves (SOFR, Fed funds, €STR, EURIBOR, SONIA, TONA, SARON, CORRA, BBSW, STIBOR, NIBOR, WIBOR, TIIE, CDI, ZARONIA, KRW CD, MIBOR, SORA…) from the public trades of the DTCC repository (CFTC): matrix by currency and tenor with changes, each index's curve with its prints, bootstrapped zero and forward curve, computed and traded forwards and DV01, the history of stored sessions and zero-coupon inflation swaps (CPI-U, HICPxT, French CPI, RPI). B3 swaps (DI × fixed, DI × IPCA) stay in SWAP.",
];

register({
  name: "WS",
  title: ["Swaps por moeda (DTCC)", "World swaps (DTCC)"],
  usage: "WS [MATRIX|CURVE|HIST|INFL] [ALL|OIS|IBOR] [USD-SOFR|EUR-ESTR|GBP-SONIA|…] [N 20|60|130|260]",
  tails: [...WS_TABS.map((x) => x[0]), ...KINDS.map((x) => x[0]), ...CURVE_IDS, ...INFL_IDS, "N", "20", "60", "130", "260"],
  examples: ["WS", "WS OIS", "WS CURVE EUR-EURIBOR", "WS HIST GBP-SONIA", "WS INFL"],
  aliases: ["IRSB", "SW"],
  help: WS_HELP,
  render: renderWs("MATRIX"),
});

// ------------------------------------------------------------------ OIS: curves + implied overnight path

async function renderOis(v: View) {
  const tab = pick(v.ctx.tails, ["CURVES", "PATH"] as const, "CURVES");
  v.tool.replaceChildren(tabs([["CURVES", "Curvas OIS", "OIS curves"], ["PATH", "Caminho implícito", "Implied path"]] as const, tab, (x) => v.retail([x])));
  const root = el("div", { class: "alt-root" });
  v.body.replaceChildren(root);
  if (tab === "CURVES") return renderMatrix(v, root, "OIS", (x) => v.retail(["CURVE", x]));
  loading(v, t("curvas OIS e fixings overnight", "OIS curves and overnight fixings"));
  let d: any;
  try { d = await api(`/api/swpc/policy`, { signal: v.signal, timeoutMs: 180_000 }); } catch (e) { return showError(v, e); }
  const ends = d.rows[0]?.path.map((p: any) => p.end) ?? [];
  const cols: Col<any>[] = [
    { key: "id", label: "OIS" },
    { key: "on_rate", label: t("Overnight", "Overnight"), num: true, fmt: (x, r) => el("span", { title: `${r.overnight ?? "—"} · ${date(r.on_date)}` }, pc(x, 3)) },
    { key: "policy", label: t("Política", "Policy"), num: true, fmt: (x) => pc(x, 2) },
    ...["1M", "3M", "6M", "1Y", "2Y"].map((k): Col<any> => ({ key: `o${k}`, label: `OIS ${k}`, num: true, fmt: (_: unknown, r: any) => n(r.ois[k], 3) })),
    ...ends.map((e: string, j: number): Col<any> => ({ key: `p${j}`, label: `${t("fwd 3M até", "3M fwd to")} ${e}`, num: true,
      fmt: (_: unknown, r: any) => calc(bp(r.path[j]?.vs_on_bp, 0), `${pc(r.path[j]?.fwd3m, 3)} − overnight`) })),
  ];
  root.replaceChildren(card(`${t("Caminho do overnight implícito nas curvas OIS (bp vs último fixing)", "Overnight path implied by the OIS curves (bp vs the latest fixing)")} · ${date(d.date)}`,
    table(d.rows, cols, { kit: false }), el("div", { class: "alt-note" }, tr([d.method.pt, d.method.en])), errorsNote(d.errors), sdrNote(), source(d)));
  v.status({ source: "DTCC SDR · RFR", event: d.date, ...sourceBadge("OIS", d.ingested_at ?? d.fetched_at, 1440, false) });
}

register({
  name: "OIS",
  title: ["Curvas OIS", "OIS curves"],
  usage: "OIS [CURVES|PATH]",
  tails: ["CURVES", "PATH"],
  examples: ["OIS", "OIS PATH"],
  help: [
    "Curvas OIS (swaps contra a taxa overnight composta) de SOFR, Fed funds, €STR, SONIA, TONA, SARON, CORRA, AONIA, TIIE, CDI, ZARONIA, IBR, MIBOR, SORA, THOR e SHIR a partir dos negócios públicos do repositório DTCC, com variações; aba Caminho implícito: forwards de 3 meses da curva OIS contra o último fixing overnight (RFR) — o quanto o mercado precifica de alta ou corte. Clique numa curva para o detalhe em WS. Fixings e médias compostas em RFR.",
    "OIS curves (swaps against the compounded overnight rate) of SOFR, Fed funds, €STR, SONIA, TONA, SARON, CORRA, AONIA, TIIE, CDI, ZARONIA, IBR, MIBOR, SORA, THOR and SHIR from the public trades of the DTCC repository, with changes; Implied path tab: 3-month forwards from the OIS curve against the latest overnight fixing (RFR) — how much hiking or cutting the market prices. Click a curve for the detail in WS. Fixings and compounded averages are in RFR.",
  ],
  render: async (v: View) => {
    if (v.ctx.tails.some((x) => x.toUpperCase() === "CURVE")) return renderWs("CURVE")(v);
    return renderOis(v);
  },
});

// ------------------------------------------------------------------ NSV / VCUB: swaption vols

async function renderVol(v: View, mode: "ATM" | "CUBE" | "PRINTS") {
  const ccy = pick(v.ctx.tails, VOL_CCY.map((x) => x[0]), "USD" as VolCcy);
  v.tool.replaceChildren(tabs([["ATM", "Grade ATM", "ATM grid"], ["CUBE", "Cubo (strike)", "Cube (strike)"], ["PRINTS", "Negócios", "Prints"]] as const, mode,
    (m) => v.retail([m, ccy])), tabs(VOL_CCY, ccy, (c) => v.retail([mode, c])));
  loading(v, t("swaptions DTCC, MOVE e Treasuries", "DTCC swaptions, MOVE and Treasuries"));
  let d: any;
  try { d = await api(`/api/swpc/vol?${qs({ ccy })}`, { signal: v.signal, timeoutMs: 180_000 }); } catch (e) { return showError(v, e); }
  const blocks: (Node | null)[] = [];
  const method = el("div", { class: "alt-note" }, tr([d.method.pt, d.method.en]));
  const counts = el("div", { class: "alt-note" }, `${t("Swaptions com vol na sessão", "Swaptions with a vol in the session")}: ${Object.entries(d.counts).map(([k, x]) => `${k} ${x}`).join(" · ") || "—"}`);
  if (mode === "ATM") {
    const g = d.atm;
    blocks.push(card(`${t("Vol normal ATM (bp/ano) — vencimento × prazo", "ATM normal vol (bp/yr) — expiry × tenor")} · ${ccy} · ${date(d.date)}`,
      heatGrid(g.expiries, g.tenors, g.vol, (x) => (x == null ? "" : n(x, 1)), { corner: t("venc. \\ prazo", "expiry \\ tenor"),
        title: (i, j) => `n = ${g.n[i][j]}` }), counts, method, source(d)));
  } else if (mode === "CUBE") {
    const rows = d.cube.rows;
    blocks.push(card(`${t("Cubo de vol normal (bp/ano) por distância do strike ao forward (bp)", "Normal vol cube (bp/yr) by strike distance from the forward (bp)")} · ${ccy} · ${date(d.date)}`,
      rows.length ? heatGrid(rows.map((r: any) => `${r.expiry} × ${r.tenor}`), d.cube.moneyness.map((m: number) => (m > 0 ? `+${m}` : `${m}`)), rows.map((r: any) => r.vols),
        (x) => (x == null ? "" : n(x, 1)), { corner: t("venc. × prazo \\ K − F", "expiry × tenor \\ K − F"), title: (i, j) => `n = ${rows[i].n[j]}` })
        : el("div", { class: "alt-note" }, t("Sem swaptions desta moeda na sessão.", "No swaptions of this currency in the session.")), counts, method, source(d)));
  } else {
    const cols: Col<any>[] = [
      { key: "ts", label: "UTC", fmt: (x) => String(x).slice(11, 16) },
      { key: "kind", label: t("Tipo", "Type"), fmt: (x) => ({ P: "Payer", R: "Receiver", S: "Straddle" } as Record<string, string>)[x] ?? x },
      { key: "expiry", label: t("Venc. (anos)", "Expiry (y)"), num: true, fmt: (x) => n(x, 2) },
      { key: "tenor", label: t("Prazo (anos)", "Tenor (y)"), num: true, fmt: (x) => n(x, 1) },
      { key: "strike", label: "Strike", num: true, fmt: (x) => n(x, 3) },
      { key: "fwd", label: "Forward", num: true, fmt: (x) => calc(n(x, 3)) },
      { key: "mny_bp", label: "K − F (bp)", num: true, fmt: (x) => calc(bp(x, 0)) },
      { key: "vol_bp", label: t("Vol (bp/ano)", "Vol (bp/yr)"), num: true, fmt: (x) => calc(n(x, 1)) },
      { key: "notional", label: t("Nocional (mi)", "Notional (mn)"), num: true, fmt: (x) => n(x, 0) },
      { key: "mic", label: t("Local", "Venue") },
    ];
    blocks.push(card(`${t("Swaptions negociadas", "Traded swaptions")} · ${ccy} · ${date(d.date)}`, table([...d.prints].reverse(), cols, { kit: false }), method, source(d)));
  }
  if (d.move) {
    const b = dateChart(v, 180, [{ name: "MOVE", color: "var(--series-6)", dates: d.move.history.map((p: any) => p.date), values: d.move.history.map((p: any) => p.value) }], (x) => n(x, 1));
    blocks.push(card(`MOVE ${n(d.move.last, 2)} (${bp(d.move.chg, 2)}) · ${date(d.move.date)} · 52s ${n(d.move.lo52, 1)}–${n(d.move.hi52, 1)}`, b.wrap,
      el("div", { class: "alt-src" }, `${t("Fonte", "Source")}: ${d.move.source} · ICE BofA MOVE (${t("vol implícita de opções de Treasuries de 1 mês", "1-month Treasury option implied vol")})`)));
    requestAnimationFrame(b.draw);
  }
  if (d.realised) {
    blocks.push(card(t("Vol realizada dos Treasuries (bp/ano, calculada)", "Realised Treasury vol (bp/yr, computed)"), table(d.realised.rows, [
      { key: "tenor", label: t("Prazo", "Tenor") },
      { key: "vol1m", label: "1M", num: true, fmt: (x) => calc(n(x, 1)) },
      { key: "vol3m", label: "3M", num: true, fmt: (x) => calc(n(x, 1)) },
      { key: "vol1y", label: "1A", num: true, fmt: (x) => calc(n(x, 1)) },
    ], { kit: false }), el("div", { class: "alt-src" }, `${t("Desvio-padrão das variações diárias da taxa par × √252", "Std. dev. of daily par-yield changes × √252")} · ${d.realised.source} · ${date(d.realised.date)}`)));
  }
  blocks.push(errorsNote(d.errors));
  v.body.replaceChildren(el("div", { class: "alt-root" }, ...blocks.filter(Boolean) as Node[]));
  v.status({ source: "DTCC SDR · Yahoo · Treasury", event: d.date, ...sourceBadge("NSV", d.ingested_at ?? d.fetched_at, 1440, false) });
}

const VOL_HELP: [string, string] = [
  "Volatilidade de juros: vol normal (bp/ano) implícita nos prêmios das swaptions negociadas publicamente (repositório DTCC) em USD, EUR, GBP, JPY, CHF, CAD e AUD — grade ATM vencimento × prazo, cubo por distância do strike ao forward e a lista de negócios — mais o índice MOVE e a vol realizada dos Treasuries 2/5/10/30 anos. Estimativas a partir de negócios, não cotações de dealer.",
  "Rates volatility: normal vol (bp/yr) implied by the premiums of publicly reported swaption trades (DTCC repository) in USD, EUR, GBP, JPY, CHF, CAD and AUD — ATM expiry × tenor grid, cube by strike distance from the forward and the list of prints — plus the MOVE index and realised 2/5/10/30-year Treasury vol. Estimates from trades, not dealer quotes.",
];
const VOL_TAILS = ["ATM", "CUBE", "PRINTS", ...VOL_CCY.map((x) => x[0])];

register({
  name: "NSV",
  title: ["Monitor de volatilidade de juros", "Rates volatility monitor"],
  usage: "NSV [ATM|CUBE|PRINTS] [USD|EUR|GBP|JPY|CHF|CAD|AUD]",
  tails: VOL_TAILS,
  examples: ["NSV", "NSV EUR", "NSV PRINTS GBP"],
  help: VOL_HELP,
  render: (v: View) => renderVol(v, pick(v.ctx.tails, ["ATM", "CUBE", "PRINTS"] as const, "ATM")),
});

register({
  name: "VCUB",
  title: ["Cubo de volatilidade de juros", "Rates volatility cube"],
  usage: "VCUB [USD|EUR|GBP|JPY|CHF|CAD|AUD]",
  tails: VOL_TAILS,
  examples: ["VCUB", "VCUB EUR"],
  help: VOL_HELP,
  render: (v: View) => renderVol(v, pick(v.ctx.tails, ["ATM", "CUBE", "PRINTS"] as const, "CUBE")),
});
