// Bond relative value and spread monitors (worker: bondrv.py).
//   BLRV (FIRV, CCA)  credit relative value: US ICE BofA index OAS by rating / maturity / region with percentile and
//                     z-score; Brazil debentures against the sovereign curve and same-index peers
//   TED               funding spreads: AA CP − T-bill (TED stand-in), SOFR − bill, EFFR − SOFR, EURIBOR − €STR, CDI − Selic
//   SS                Brazilian swap spreads: DI1 zero − fixed-rate bond yield; NTN-B breakevens
//   MSM               spread monitor: one tile per key spread
//   MOSB              most-active bonds: SND debenture trades (Brazil), TRACE volumes and breadth (US)
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el, fill, table, tableExport, type Col } from "../ui";
import { card, kpi, lineChart, PALETTE } from "./altdata";
import { comp, money, notesOf, pair, signed } from "./bondkit";
import { errorsNote, source, tabs } from "./ratesxkit";

const bp0 = (x: number | null | undefined, d = 0) => (x == null || !Number.isFinite(x) ? "—" : num(x, d));
const FAM: Record<string, [string, string]> = { pre: ["Prefixado", "Fixed"], ipca: ["IPCA +", "IPCA +"], igpm: ["IGP-M +", "IGP-M +"],
  di_spread: ["DI + spread", "DI + spread"], di_pct: ["% do DI", "% of DI"] };
const famName = (f: string) => (FAM[f] ? t(...FAM[f]) : f);
const GROUPS: Record<string, [string, string]> = { rating: ["Por rating", "By rating"], maturity: ["Por prazo (IG)", "By maturity (IG)"], region: ["Regiões", "Regions"] };

function skeleton(out: HTMLElement) { fill(out, el("div", { class: "skeleton" }, el("div"), el("div"))); }
function fail(out: HTMLElement, e: unknown) { fill(out, el("div", { class: "alt-note rx-err" }, String((e as Error)?.message ?? e))); }
const badge = (r: any) => (r.fixture ? "fixture" : r.stale ? "stale" : "fresh") as "fixture" | "stale" | "fresh";

/** Level, changes and where the last value sits in its 5-year range (shared by credit, diffs and money rows). */
const statCols = <T extends Record<string, any>>(): Col<T>[] => [
  { key: "last", label: t("Último (bp)", "Last (bp)"), num: true, fmt: (x) => bp0(x, 0) },
  { key: "chg_1w", label: "Δ 1S", num: true, fmt: (x) => signed(x, 0), headTitle: t("variação em 1 semana (bp)", "1-week change (bp)") },
  { key: "chg_1m", label: "Δ 1M", num: true, fmt: (x) => signed(x, 0) },
  { key: "chg_3m", label: "Δ 3M", num: true, fmt: (x) => signed(x, 0) },
  { key: "chg_1y", label: "Δ 1A", num: true, fmt: (x) => signed(x, 0) },
  { key: "pct_window", label: t("Pctl 5A", "5Y pctl"), num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 0))),
    headTitle: t("percentil do último valor nos últimos 5 anos", "percentile of the last value over 5 years") },
  { key: "z_window", label: "z 5A", num: true, fmt: (x) => signed(x, 2, t("z-score em 5 anos", "5-year z-score")) },
  { key: "min_window", label: t("Mín 5A", "5Y min"), num: true, fmt: (x) => bp0(x) },
  { key: "max_window", label: t("Máx 5A", "5Y max"), num: true, fmt: (x) => bp0(x) },
  { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
];

// ------------------------------------------------------------------ BLRV

async function renderCredit(v: View) {
  type M = "US" | "BR";
  let market: M = (v.ctx.tails.map((x) => x.toUpperCase()).find((x) => x === "US" || x === "BR") as M) ?? load<M>("blrv:market", "US");
  let fam = load<string>("blrv:fam", "");
  let q = "";
  const out = el("div", { class: "alt-root" });
  v.body.replaceChildren(out);
  const draw = async () => {
    save("blrv:market", market); save("blrv:fam", fam);
    const extra: Node[] = [];
    if (market === "BR") {
      const sel = el("select", { class: "field" }, [["", "Todas", "All"], ["di_spread", "DI + spread", "DI + spread"], ["ipca", "IPCA +", "IPCA +"],
        ["pre", "Prefixadas", "Fixed rate"], ["di_pct", "% do DI", "% of DI"]].map(([id, pt, en]) => el("option", { value: id, selected: id === fam }, t(pt, en)))) as HTMLSelectElement;
      sel.addEventListener("change", () => { fam = sel.value; draw(); });
      const s = el("input", { class: "field", type: "search", value: q, placeholder: t("código ou emissor", "code or issuer"), style: { width: "170px" } }) as HTMLInputElement;
      s.addEventListener("keydown", (e) => { if ((e as KeyboardEvent).key === "Enter") { q = s.value.trim(); draw(); } });
      extra.push(sel, s);
    }
    v.tool.replaceChildren(tabs([["US", "EUA (índices)", "US (indices)"], ["BR", "Brasil (debêntures)", "Brazil (debentures)"]] as const, market,
      (m) => { market = m; draw(); }), ...extra);
    skeleton(out);
    try {
      const r: any = await api(`/api/bondrv/credit?${qs({ market, index: market === "BR" ? fam || undefined : undefined, q: market === "BR" ? q || undefined : undefined })}`,
        { signal: v.signal, timeoutMs: 120_000 });
      market === "US" ? showUS(r) : showBR(r);
      v.status({ source: r.source, event: r.date ?? null, ingested: r.ingested_at ?? null, badge: badge(r) });
    } catch (e) { fail(out, e); }
  };

  function showUS(r: any) {
    const cols: Col<any>[] = [{ key: "name", label: t("Índice (OAS)", "Index (OAS)"), fmt: (x) => pair(x) }, ...statCols<any>()];
    const groups = Object.keys(GROUPS).map((g) => card(t(...GROUPS[g]), table(r.rows.filter((x: any) => x.group === g), cols, { kit: false })));
    const dcols: Col<any>[] = [{ key: "id", label: t("Diferença", "Differential") }, ...statCols<any>()];
    const hist = Object.entries(r.history ?? {}) as [string, [string, number][]][];
    const names = Object.fromEntries(r.rows.map((x: any) => [x.id, pair(x.name)]));
    const chart = hist.length ? lineChart(v, 220, hist.map(([id, pts], i) => ({ name: names[id] ?? id, color: PALETTE[i % PALETTE.length],
      dates: pts.map((p) => p[0]), values: pts.map((p) => p[1]) })), (x) => `${num(x, 0)} bp`) : null;
    fill(out, el("div", { class: "bk-grid" }, ...groups),
      card(t("Diferenças entre índices (comprimir / abrir)", "Index differentials (compression / decompression)"), table(r.diffs, dcols, { kit: false })),
      chart ? card(t("Histórico (bp)", "History (bp)"), chart.wrap) : null,
      source(r), ...notesOf(r.notes));
    chart?.draw();
    v.setExport(() => tableExport("blrv_us", r.rows.map((x: any) => ({ ...x, name: pair(x.name) })), cols));
  }

  function showBR(r: any) {
    const scols: Col<any>[] = [
      { key: "family", label: t("Indexador", "Index"), fmt: (x) => famName(x) },
      { key: "count", label: t("Papéis", "Issues"), num: true },
      { key: "p25_spread_bp", label: "P25 (bp)", num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 0))) },
      { key: "median_spread_bp", label: t("Mediana (bp)", "Median (bp)"), num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 0))) },
      { key: "p75_spread_bp", label: "P75 (bp)", num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 0))) },
    ];
    const cols: Col<any>[] = [
      { key: "code", label: t("Código", "Code") },
      { key: "name", label: t("Emissor", "Issuer") },
      { key: "family", label: t("Índice", "Index"), fmt: (x) => famName(x) },
      { key: "maturity", label: t("Vencimento", "Maturity"), fmt: (x) => date(x) },
      { key: "duration", label: "Dur (DU)", num: true, fmt: (x) => bp0(x) },
      { key: "rate", label: t("Taxa ANBIMA", "ANBIMA rate"), num: true, fmt: (x) => (x == null ? "—" : num(x, 4)) },
      { key: "benchmark", label: t("Referência", "Benchmark") },
      { key: "benchmark_rate", label: t("Taxa ref.", "Bench. rate"), num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 4))) },
      { key: "spread_bp", label: "Spread (bp)", num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 0))) },
      { key: "residual_bp", label: t("vs pares (bp)", "vs peers (bp)"), num: true, fmt: (x) => signed(x, 1, t("taxa − curva da família", "rate − family curve")) },
      { key: "residual_z", label: "z", num: true, fmt: (x) => signed(x, 2) },
    ];
    const sov = r.benchmark ?? {};
    fill(out, 
      card(`${t("Spread por indexador", "Spread by index")} · ${date(r.date)}`, table(r.summary, scols, { kit: false })),
      card(`${t("Debêntures", "Debentures")} · ${r.count}`, el("div", { class: "bk-tbl tall" }, table(r.rows, cols, {}))),
      errorsNote(sov.error ? { [t("curva soberana", "sovereign curve")]: sov.error } : null),
      source(r), sov.source ? source(sov, `${t("curva soberana", "sovereign curve")} ${date(sov.date)}`) : null, ...notesOf(r.notes));
    v.setExport(() => tableExport("blrv_br", r.rows, cols));
  }
  await draw();
}

// ------------------------------------------------------------------ TED (funding spreads)

async function renderMoney(v: View) {
  const out = el("div", { class: "alt-root" });
  v.tool.replaceChildren();
  v.body.replaceChildren(out);
  skeleton(out);
  try {
    const r: any = await api("/api/bondrv/money?years=5", { signal: v.signal, timeoutMs: 120_000 });
    const cols: Col<any>[] = [{ key: "name", label: t("Spread", "Spread"), fmt: (x, row) => el("span", { title: pair(row.desc) }, pair(x)) },
      { key: "region", label: t("Região", "Region") }, ...statCols<any>()];
    const live = r.series.filter((s: any) => (s.points ?? []).length);
    const daily = live.filter((s: any) => s.id !== "EURIBOR_ESTR");
    const chart = daily.length ? lineChart(v, 240, daily.map((s: any, i: number) => ({ name: pair(s.name), color: PALETTE[i % PALETTE.length],
      dates: s.points.map((p: any) => p[0]), values: s.points.map((p: any) => p[1]) })), (x) => `${num(x, 0)} bp`) : null;
    const eu = live.find((s: any) => s.id === "EURIBOR_ESTR");
    const euChart = eu ? lineChart(v, 160, [{ name: pair(eu.name), color: PALETTE[3], dates: eu.points.map((p: any) => p[0]), values: eu.points.map((p: any) => p[1]) }],
      (x) => `${num(x, 0)} bp`) : null;
    fill(out, 
      el("div", { class: "alt-kpis" }, ...r.series.map((s: any) => kpi(pair(s.name), s.last == null ? "—" : `${num(s.last, 0)} bp`,
        s.chg_1m == null ? (s.date ? date(s.date) : "") : `Δ1M ${s.chg_1m > 0 ? "+" : ""}${num(s.chg_1m, 0)} · ${date(s.date)}`, "", pair(s.desc)))),
      card(t("Spreads de financiamento", "Funding spreads"), table(r.series, cols, { kit: false })),
      chart ? card(t("Histórico diário (bp)", "Daily history (bp)"), chart.wrap) : null,
      euChart ? card(t("Zona do euro, mensal (bp)", "Euro area, monthly (bp)"), euChart.wrap) : null,
      errorsNote(r.errors), ...Object.entries(r.sources ?? {}).map(([k, s]: [string, any]) => source(s, k)), ...notesOf(r.notes));
    chart?.draw(); euChart?.draw();
    v.status({ source: r.source, ingested: r.sources?.FRED?.ingested_at ?? null, badge: badge(r) });
    v.setExport(() => tableExport("ted_spreads", r.series.map((s: any) => ({ ...s, name: pair(s.name) })), cols));
  } catch (e) { fail(out, e); }
}

// ------------------------------------------------------------------ SS (swap spreads)

async function renderSwap(v: View) {
  const out = el("div", { class: "alt-root" });
  v.tool.replaceChildren();
  v.body.replaceChildren(out);
  skeleton(out);
  try {
    const r: any = await api("/api/bondrv/swap", { signal: v.signal, timeoutMs: 90_000 });
    const cols: Col<any>[] = [
      { key: "name", label: t("Título", "Bond") },
      { key: "maturity", label: t("Vencimento", "Maturity"), fmt: (x) => date(x) },
      { key: "du", label: "DU", num: true },
      { key: "years", label: t("Anos", "Years"), num: true, fmt: (x) => num(x, 2) },
      { key: "bond_rate", label: t("Taxa do título %", "Bond yield %"), num: true, fmt: (x) => num(x, 3) },
      { key: "di", label: t("DI1 zero %", "DI1 zero %"), num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 3), t("interpolado na curva DI1", "interpolated on the DI1 curve"))) },
      { key: "swap_spread_bp", label: "Swap spread (bp)", num: true, fmt: (x) => signed(x, 1) },
      { key: "breakeven", label: t("Inflação implícita %", "Breakeven %"), num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 2))) },
    ];
    const nom = r.rows.filter((x: any) => x.swap_spread_bp != null);
    const chart = nom.length > 1 ? lineChart(v, 200, [{ name: "Swap spread (bp)", color: PALETTE[0], dates: nom.map((x: any) => x.maturity),
      values: nom.map((x: any) => x.swap_spread_bp) }], (x) => `${num(x, 0)} bp`) : null;
    fill(out, 
      card(`${t("Swap spreads Brasil (DI1 − título)", "Brazil swap spreads (DI1 − bond)")} · ${date(r.date)}`, table(r.rows, cols, { kit: false })),
      chart ? card(t("Swap spread por vencimento", "Swap spread by maturity"), chart.wrap) : null,
      ...((r.sources ?? []) as any[]).map((s) => source(s)), ...notesOf(r.notes));
    chart?.draw();
    v.status({ source: r.source, event: r.date, badge: badge(r) });
    v.setExport(() => tableExport("ss_br", r.rows, cols));
  } catch (e) { fail(out, e); }
}

// ------------------------------------------------------------------ MSM (spread monitor)

async function renderMonitor(v: View) {
  const out = el("div", { class: "alt-root" });
  v.tool.replaceChildren();
  v.body.replaceChildren(out);
  skeleton(out);
  const [cr, mo, sw] = await Promise.allSettled([
    api("/api/bondrv/credit?market=US", { signal: v.signal, timeoutMs: 120_000 }),
    api("/api/bondrv/money?years=5", { signal: v.signal, timeoutMs: 120_000 }),
    api("/api/bondrv/swap", { signal: v.signal, timeoutMs: 90_000 }),
  ]);
  if (v.signal.aborted) return;
  const tile = (label: string, s: any, title?: string) => kpi(label, s?.last == null ? "—" : `${num(s.last, 0)} bp`,
    s?.last == null ? "" : `Δ1M ${s.chg_1m == null ? "—" : (s.chg_1m > 0 ? "+" : "") + num(s.chg_1m, 0)} · pctl ${s.pct_window == null ? "—" : num(s.pct_window, 0)}`,
    s?.z_window == null ? "" : s.z_window > 1 ? "rx-down" : s.z_window < -1 ? "rx-up" : "", title);
  const errs: Record<string, string> = {};
  const blocks: (Node | null)[] = [];
  if (cr.status === "fulfilled") {
    const r: any = cr.value;
    const pick = (id: string) => r.rows.find((x: any) => x.id === id) ?? r.diffs.find((x: any) => x.id === id);
    blocks.push(card(t("Crédito EUA (OAS ICE BofA)", "US credit (ICE BofA OAS)"), el("div", { class: "alt-kpis" },
      ...[["BAMLC0A0CM", "IG"], ["BAMLC0A4CBBB", "BBB"], ["BAMLH0A0HYM2", "HY"], ["BAMLH0A3HYC", "CCC"], ["BAMLEMCBPIOAS", "EM corp"],
        ["BAMLHE00EHYIOAS", "Euro HY"], ["HY−IG", "HY − IG"], ["BBB−A", "BBB − A"]].map(([id, lab]) => tile(lab, pick(id))))), source(r));
  } else errs[t("crédito", "credit")] = String((cr.reason as Error)?.message ?? cr.reason);
  if (mo.status === "fulfilled") {
    const r: any = mo.value;
    blocks.push(card(t("Financiamento", "Funding"), el("div", { class: "alt-kpis" }, ...r.series.map((s: any) => tile(pair(s.name), s, pair(s.desc))))),
      errorsNote(r.errors));
  } else errs[t("financiamento", "funding")] = String((mo.reason as Error)?.message ?? mo.reason);
  if (sw.status === "fulfilled") {
    const r: any = sw.value;
    const nom = r.rows.filter((x: any) => x.swap_spread_bp != null);
    const near = (y: number) => nom.reduce((b: any, x: any) => (!b || Math.abs(x.years - y) < Math.abs(b.years - y) ? x : b), null);
    blocks.push(card(`${t("Swap spreads Brasil", "Brazil swap spreads")} · ${date(r.date)}`, el("div", { class: "alt-kpis" },
      ...[1, 2, 5, 10].map((y) => near(y)).filter(Boolean).filter((x: any, i: number, a: any[]) => a.indexOf(x) === i)
        .map((x: any) => kpi(`${x.name}`, `${num(x.swap_spread_bp, 0)} bp`, `${num(x.years, 1)} ${t("anos", "yrs")}`, "rx-calc")))));
  } else errs["swap"] = String((sw.reason as Error)?.message ?? sw.reason);
  fill(out, ...blocks, errorsNote(errs),
    el("div", { class: "alt-note" }, t("Cores: z-score em 5 anos acima de +1 (spread largo) em vermelho, abaixo de −1 em verde. Detalhe em BLRV, TED e SS.",
      "Colours: 5-year z-score above +1 (wide spread) in red, below −1 in green. Detail in BLRV, TED and SS.")));
  v.status({ source: "FRED (ICE BofA) + NY Fed + ECB + BCB + B3", badge: "fresh" });
}

// ------------------------------------------------------------------ MOSB (most active)

async function renderActive(v: View) {
  type M = "BR" | "US";
  let market: M = (v.ctx.tails.map((x) => x.toUpperCase()).find((x) => x === "US" || x === "BR") as M) ?? load<M>("mosb:market", "BR");
  const out = el("div", { class: "alt-root" });
  v.body.replaceChildren(out);
  const draw = async () => {
    save("mosb:market", market);
    v.tool.replaceChildren(tabs([["BR", "Brasil (debêntures)", "Brazil (debentures)"], ["US", "EUA (TRACE)", "US (TRACE)"]] as const, market,
      (m) => { market = m; draw(); }));
    skeleton(out);
    try {
      const r: any = await api(`/api/bondrv/active?${qs({ market, top: 100 })}`, { signal: v.signal, timeoutMs: 120_000 });
      market === "BR" ? showBR(r) : showUS(r);
      v.status({ source: r.source, event: r.date ?? r.asof ?? null, ingested: r.ingested_at ?? null, badge: badge(r) });
    } catch (e) { fail(out, e); }
  };
  function showBR(r: any) {
    const cols: Col<any>[] = [
      { key: "code", label: t("Código", "Code") },
      { key: "issuer", label: t("Emissor", "Issuer") },
      { key: "volume", label: t("Volume R$", "Volume BRL"), num: true, fmt: (x) => comp(money(x), t("quantidade × PU médio", "quantity × average PU")) },
      { key: "trades", label: t("Negócios", "Trades"), num: true },
      { key: "qty", label: t("Quantidade", "Quantity"), num: true, fmt: (x) => num(x, 0) },
      { key: "pu_min", label: t("PU mín", "Min PU"), num: true, fmt: (x) => num(x, 2) },
      { key: "pu_avg", label: t("PU médio", "Avg PU"), num: true, fmt: (x) => num(x, 2) },
      { key: "pu_max", label: t("PU máx", "Max PU"), num: true, fmt: (x) => num(x, 2) },
      { key: "spread_pu_pct", label: t("Amplitude %", "Range %"), num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 2))) },
      { key: "pct_curve", label: t("% PU curva", "% of accrual PU"), num: true, fmt: (x) => (x == null ? "—" : num(x, 2)) },
      { key: "index_label", label: t("Índice", "Index") },
      { key: "rate", label: t("Taxa ANBIMA", "ANBIMA rate"), num: true, fmt: (x) => (x == null ? "—" : num(x, 4)) },
      { key: "maturity", label: t("Vencimento", "Maturity"), fmt: (x) => date(x) },
    ];
    const tt = r.totals ?? {};
    fill(out, 
      el("div", { class: "alt-kpis" },
        kpi(t("Papéis negociados", "Bonds traded"), num(tt.instruments, 0), date(r.date)),
        kpi(t("Volume", "Volume"), `R$ ${money(tt.volume)}`),
        kpi(t("Negócios", "Trades"), num(tt.trades, 0)),
        kpi(t("Top 10 no volume", "Top 10 share"), tt.top10_share == null ? "—" : `${num(tt.top10_share, 1)}%`)),
      card(`${t("Debêntures mais negociadas", "Most active debentures")} · ${date(r.date)}`, el("div", { class: "bk-tbl tall" }, table(r.items, cols, {}))),
      source(r), ...notesOf(r.notes));
    v.setExport(() => tableExport("mosb_br", r.items, cols));
  }
  function showUS(r: any) {
    const mcols: Col<any>[] = [
      { key: "category", label: t("Categoria", "Category") },
      { key: "trades", label: t("Negócios", "Trades"), num: true, fmt: (x) => num(x, 0) },
      { key: "par_mn", label: t("Valor de face (US$ mi)", "Par (US$ mn)"), num: true, fmt: (x) => num(x, 0) },
      { key: "avg_trades", label: t("Negócios/dia", "Trades/day"), num: true, fmt: (x) => num(x, 0) },
      { key: "avg_par_mn", label: t("Face/dia (US$ mi)", "Par/day (US$ mn)"), num: true, fmt: (x) => num(x, 0) },
    ];
    const b = r.breadth;
    const bcols: Col<any>[] = [
      { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
      { key: "category", label: t("Categoria", "Category") },
      { key: "securities", label: t("Títulos", "Securities"), num: true, fmt: (x) => num(x, 0) },
      { key: "volume_mn", label: t("Volume (US$ mi)", "Volume (US$ mn)"), num: true, fmt: (x) => num(x, 0) },
      { key: "advances", label: t("Altas", "Advances"), num: true, fmt: (x) => num(x, 0) },
      { key: "declines", label: t("Baixas", "Declines"), num: true, fmt: (x) => num(x, 0) },
      { key: "high", label: t("Máx 52s", "52w highs"), num: true, fmt: (x) => num(x, 0) },
      { key: "low", label: t("Mín 52s", "52w lows"), num: true, fmt: (x) => num(x, 0) },
    ];
    fill(out, 
      card(`${t("Volumes TRACE do mês", "TRACE monthly volumes")} · ${date(r.asof)}`, (r.monthly ?? []).length ? table(r.monthly, mcols, { kit: false })
        : el("div", { class: "alt-note" }, t("Sem dados mensais.", "No monthly data."))),
      card(t("Amplitude diária — corporativos", "Daily breadth — corporates"), b?.rows?.length ? table(b.rows.slice(0, 30), bcols, { kit: false })
        : el("div", { class: "alt-note" }, b?.status ?? t("indisponível", "unavailable"))),
      errorsNote(r.errors), source(r), ...notesOf(r.notes));
    v.setExport(() => tableExport("mosb_us", r.monthly ?? [], mcols));
  }
  await draw();
}

register({
  name: "BLRV", title: ["Valor relativo de crédito", "Credit relative value"], usage: "BLRV [US|BR]", tails: ["US", "BR"],
  examples: ["BLRV", "BLRV BR", "FIRV", "CCA"], aliases: ["FIRV", "CCA"],
  help: [
    "Valor relativo de crédito. EUA: spreads OAS dos índices ICE BofA por rating, prazo e região, com variação, percentil e z-score em 5 anos e as diferenças entre degraus (BBB−A, HY−IG, CCC−B). Brasil: cada debênture contra a curva soberana na mesma duration (NTN-B para IPCA+, LTN/NTN-F para prefixados; DI+ é o próprio spread) e contra a curva dos pares do mesmo indexador (resíduo e z-score). Níveis de índice nos EUA: spreads por papel exigem TRACE por CUSIP ou cotações pagas.",
    "Credit relative value. US: ICE BofA index OAS by rating, maturity and region, with changes, percentile and z-score over 5 years and the differentials between rungs (BBB−A, HY−IG, CCC−B). Brazil: each debenture against the sovereign curve at the same duration (NTN-B for IPCA+, LTN/NTN-F for fixed rate; DI+ is its own spread) and against its same-index peers' curve (residual and z-score). US at index level: per-bond spreads need per-CUSIP TRACE or paid quotes.",
  ],
  render: (v) => renderCredit(v),
});
register({
  name: "TED", title: ["Spreads de financiamento (TED)", "Funding spreads (TED)"], usage: "TED", examples: ["TED"],
  help: [
    "Spreads de financiamento de curto prazo. O TED clássico (LIBOR 3M − T-bill) acabou com a LIBOR; aqui: CP financeiro AA 3M − T-bill 3M (substituto do TED), SOFR − T-bill, Fed funds − SOFR, EURIBOR 3M − €STR e CDI − Selic, com nível, variações, percentil e z-score em 5 anos e o histórico. Fontes: FRED, NY Fed, BCE (via FRED) e BCB.",
    "Short-term funding spreads. The classic TED spread (3M LIBOR − T-bill) ended with LIBOR; here: 3M AA financial CP − 3M T-bill (TED stand-in), SOFR − T-bill, Fed funds − SOFR, 3M EURIBOR − €STR and CDI − Selic, with level, changes, percentile and z-score over 5 years and the history. Sources: FRED, NY Fed, ECB (via FRED) and BCB.",
  ],
  render: (v) => renderMoney(v),
});
register({
  name: "SS", title: ["Swap spreads", "Swap spreads"], usage: "SS", examples: ["SS"],
  help: [
    "Swap spreads do Brasil: taxa zero do DI1 (swap DI × pré) menos a taxa de cada LTN e NTN-F no mesmo prazo (DU/252), e a inflação implícita das NTN-B. Positivo = o título rende menos que o swap. Não há swap spread americano: a curva de swaps SOFR não é publicada de graça para clientes automáticos.",
    "Brazil swap spreads: DI1 zero rate (DI × fixed swap) minus each LTN and NTN-F yield at the same tenor (DU/252), plus NTN-B breakevens. Positive = the bond yields less than the swap. There is no US swap spread: the SOFR swap curve is not published free to automated clients.",
  ],
  render: (v) => renderSwap(v),
});
register({
  name: "MSM", title: ["Monitor de spreads", "Spread monitor"], usage: "MSM", examples: ["MSM"],
  help: [
    "Painel de spreads em blocos: crédito americano (IG, BBB, HY, CCC, emergentes, Euro HY, HY−IG, BBB−A), financiamento (CP − T-bill, SOFR − T-bill, Fed funds − SOFR, EURIBOR − €STR, CDI − Selic) e swap spreads do Brasil em 1, 2, 5 e 10 anos. Cada bloco mostra o nível, a variação em 1 mês e o percentil em 5 anos; vermelho = spread largo (z > 1), verde = estreito (z < −1). Detalhes em BLRV, TED e SS.",
    "Spread dashboard in tiles: US credit (IG, BBB, HY, CCC, EM, Euro HY, HY−IG, BBB−A), funding (CP − T-bill, SOFR − T-bill, Fed funds − SOFR, EURIBOR − €STR, CDI − Selic) and Brazil swap spreads at 1, 2, 5 and 10 years. Each tile shows the level, 1-month change and 5-year percentile; red = wide (z > 1), green = tight (z < −1). Details in BLRV, TED and SS.",
  ],
  render: (v) => renderMonitor(v),
});
register({
  name: "MOSB", title: ["Títulos mais negociados", "Most active bonds"], usage: "MOSB [BR|US]", tails: ["BR", "US"], examples: ["MOSB", "MOSB US"],
  help: [
    "Títulos mais negociados. Brasil: debêntures do mercado secundário registradas na B3 (SND) no último dia útil com negócios, por volume, com número de negócios, PU mínimo, médio e máximo, amplitude e a taxa indicativa ANBIMA. EUA: volumes mensais TRACE por categoria e, com chave FINRA, a amplitude diária dos corporativos; a lista por CUSIP da FINRA não é oferecida a clientes automáticos.",
    "Most active bonds. Brazil: secondary-market debentures registered at B3 (SND) on the latest business day with trades, by volume, with trade count, min/average/max PU, range and the ANBIMA indicative rate. US: TRACE monthly volumes by category and, with a FINRA key, daily corporate breadth; FINRA's per-CUSIP list is not offered to automated clients.",
  ],
  render: (v) => renderActive(v),
});
