// FWCM / GC3D / ICVS (worker: fwcm.py; math in ratesmath.py). Forward matrix (start × tenor, par or zero forwards) with
// the zero, 3M-forward and par curves; the curve-history surface (date × tenor heat map plus tenor lines); and curve
// comparisons across dates or regions with changes in bp. US Treasury, ECB euro-area spot, B3 DI1.
import { api, qs } from "../api";
import { register } from "../command";
import { date, t } from "../format";
import type { View } from "../types";
import { el, loading, showError, sourceBadge } from "../ui";
import { card, lineChart as dateChart } from "./altdata";
import { lineChart } from "./pachart";
import { bp, calc, errorsNote, heatGrid, n, pc, pick, source, tabs, tenorLabel, tr } from "./ratesxkit";

const REGIONS = [["US", "EUA (Treasury)", "US (Treasury)"], ["EU", "Euro (BCE)", "Euro (ECB)"], ["BR", "Brasil (DI1)", "Brazil (DI1)"]] as const;
// swap / OIS curves of WS (swapcurves.py, DTCC SDR prints) accepted as regions too
const SWAPS = ["USD-SOFR", "EUR-ESTR", "EUR-EURIBOR", "GBP-SONIA", "JPY-TONA", "CHF-SARON", "CAD-CORRA", "AUD-BBSW", "USD-FF", "AUD-AONIA",
  "NZD-BKBM", "SEK-STIBOR", "NOK-NIBOR", "DKK-CIBOR", "PLN-WIBOR", "CZK-PRIBOR", "HUF-BUBOR", "ZAR-ZARONIA", "ZAR-JIBAR", "MXN-TIIE", "BRL-CDI",
  "CLP-CAMARA", "COP-IBR", "KRW-CD", "INR-MIBOR", "SGD-SORA", "THB-THOR", "CNY-REPO", "HKD-HIBOR", "TWD-TAIBOR", "MYR-KLIBOR", "ILS-SHIR"];
const SWAP_CHIPS = SWAPS.slice(0, 8);
type Region = string;
const COLORS = ["var(--series-2)", "var(--series-6)", "var(--series-1)", "var(--series-3)", "var(--series-5)", "var(--series-4)"];
const regionOf = (tails: string[]): Region => tails.map((x) => x.toUpperCase()).find((x) => SWAPS.includes(x)) ?? pick(tails, REGIONS.map((x) => x[0]), "US");
const tailVal = (tails: string[], key: string) => { const i = tails.findIndex((x) => x.toUpperCase() === key); return i >= 0 ? tails[i + 1] : undefined; };

function regionBar(v: View, region: Region, extra: string[] = []) {
  const swaps = el("div", { class: "rx-chips" }, el("span", { class: "rx-muted" }, t("Swaps:", "Swaps:")),
    ...SWAP_CHIPS.map((x) => el("button", { class: `chip${x === region ? " on" : ""}`, title: t("Curva de swap do repositório DTCC (WS)", "Swap curve from the DTCC repository (WS)"),
      onclick: () => v.retail([x, ...extra]) }, x)));
  return el("div", { class: "rx-chips" }, tabs(REGIONS, region as any, (x) => v.retail([x, ...extra])), swaps);
}

// ------------------------------------------------------------------ FWCM

async function renderMatrix(v: View) {
  const region = regionOf(v.ctx.tails);
  const kind = region === "BR" ? "zero" : v.ctx.tails.some((x) => x.toUpperCase() === "ZERO") ? "zero" : "par";
  const kindBar = region === "BR" ? null : tabs([["par", "Par forward", "Par forward"], ["zero", "Zero forward", "Zero forward"]] as const, kind,
    (k) => v.retail([region, k.toUpperCase()]));
  v.tool.replaceChildren(regionBar(v, region, kind === "zero" ? ["ZERO"] : []), ...(kindBar ? [kindBar] : []));
  loading(v, tr(REGIONS.find((x) => x[0] === region)!.slice(1) as [string, string]));
  let d: any;
  try { d = await api(`/api/fwcm?${qs({ region, kind })}`, { signal: v.signal, timeoutMs: 120_000 }); } catch (e) { return showError(v, e); }
  const rowLabels = d.matrix.map((r: any) => (r.start === 0 ? t("Spot", "Spot") : `${tenorLabel(r.start)} fwd`));
  const grid = heatGrid(rowLabels, d.tenors.map((x: number) => tenorLabel(x)), d.matrix.map((r: any) => r.rates), (x) => (x == null ? "—" : n(x, 3)),
    { corner: t("início \\ prazo", "start \\ tenor"),
      title: (i, j) => `${rowLabels[i]} × ${tenorLabel(d.tenors[j])}: ${pc(d.matrix[i].rates[j], 3)}` });
  const xs = d.curve.map((p: any) => p.years);
  const series = [{ name: "Zero", color: "var(--series-2)", values: d.curve.map((p: any) => p.zero) },
    { name: t("Forward 3M", "3M forward"), color: "var(--series-6)", values: d.curve.map((p: any) => p.fwd3m), dash: true }];
  if (d.curve.some((p: any) => p.par != null)) series.push({ name: "Par", color: "var(--series-1)", values: d.curve.map((p: any) => p.par) });
  const chart = lineChart(xs, series, { yFmt: (x) => pc(x, 2), xFmt: (x) => `${x}${t("a", "y")}`, numericX: true, dots: true, height: 240 });
  const root = el("div", { class: "alt-root" },
    card(`${t("Matriz de forwards", "Forward matrix")} · ${kind === "par" ? t("par forward", "par forward") : t("zero forward", "zero forward")} · ${date(d.date)}`,
      grid,
      el("div", { class: "alt-note" }, `${t("Composição", "Compounding")}: ${d.compounding}. `
        + (kind === "par" ? t(`Taxa par de um título bullet com início futuro, cupom ${d.par_freq === 2 ? "semestral" : "anual"}.`,
          `Par rate of a forward-starting bullet, ${d.par_freq === 2 ? "semiannual" : "annual"} coupon.`)
          : t("Taxa zero entre o início e o início + prazo.", "Zero rate between start and start + tenor."))
        + ` ${t("Células vazias: além do último vértice", "Blank cells: past the last node")} (${n(d.last_years, 1)}${t("a", "y")}).`),
      el("div", { class: "alt-note" }, tr([d.method.pt, d.method.en])), source(d)),
    card(t("Curvas zero, forward 3M e par (calculadas)", "Zero, 3M forward and par curves (computed)"), chart));
  v.body.replaceChildren(root);
  v.status({ source: d.source, event: d.date, ...sourceBadge(d.source ?? "FWCM", d.ingested_at, 360, !!d.stale) });
}

// ------------------------------------------------------------------ GC3D

async function renderSurface(v: View) {
  const region = regionOf(v.ctx.tails);
  const yrs = ["1", "2", "5", "10"].filter((y) => (region === "BR" ? Number(y) <= 3 : SWAPS.includes(region) ? y === "1" : true));
  const years = yrs.includes(tailVal(v.ctx.tails, "Y") ?? "") ? tailVal(v.ctx.tails, "Y")! : "1";
  const step = pick(v.ctx.tails, ["W", "M"] as const, "W");
  const ctl = (r: Region, y: string, s: string) => v.retail([r, "Y", y, s]);
  v.tool.replaceChildren(regionBar(v, region, ["Y", years, step]),
    tabs(yrs.map((y) => [y, `${y}a`, `${y}y`] as const), years, (y) => ctl(region, y, step)),
    tabs([["W", "Semanal", "Weekly"], ["M", "Mensal", "Monthly"]] as const, step, (s) => ctl(region, years, s)));
  loading(v, t("histórico de curvas", "curve history"));
  let d: any;
  try { d = await api(`/api/fwcm/surface?${qs({ region, years, step })}`, { signal: v.signal, timeoutMs: 240_000 }); } catch (e) { return showError(v, e); }
  const tenors: string[] = d.tenors.map((x: any) => x[0]);
  // newest first in the grid; at most ~60 rows so it stays readable (the chart has every date)
  const every = Math.max(1, Math.ceil(d.dates.length / 60));
  const idx = d.dates.map((_: string, i: number) => i).filter((i: number) => (d.dates.length - 1 - i) % every === 0).reverse();
  const grid = heatGrid(idx.map((i: number) => date(d.dates[i])), tenors, idx.map((i: number) => d.values[i]), (x) => (x == null ? "" : n(x, 2)),
    { corner: t("data \\ prazo", "date \\ tenor"), compact: true });
  const pickT = (want: number[]) => want.map((w) => d.tenors.findIndex((x: any) => Math.abs(x[1] - w) < 1e-6)).filter((i: number) => i >= 0);
  const show = pickT(region === "BR" ? [0.25, 1, 2, 5, 10] : SWAPS.includes(region) ? [1, 2, 5, 10, 30].map((y) => d.tenors.find((x: any) => Math.round(x[1]) === y && x[1] >= 0.99)?.[1] ?? -1) : [0.25, 2, 5, 10, 30]);
  const b = dateChart(v, 240, show.map((j, k) => ({ name: tenors[j], color: COLORS[k], dates: d.dates, values: d.values.map((row: any) => row[j]) })), (x) => pc(x, 2));
  const slopeI = pickT([2]), longI = pickT([10]);
  const pend = d.pending ? el("div", { class: "alt-note" }, t(`Sessões ainda não baixadas: ${d.pending} (cada abertura baixa mais algumas).`, `Sessions not downloaded yet: ${d.pending} (each opening downloads a few more).`)) : null;
  const blocks: (Node | null)[] = [card(`${t("Superfície", "Surface")} · ${d.kind} · ${d.dates.length} ${t("datas", "dates")}`, b.wrap, pend, source(d))];
  if (slopeI.length && longI.length) {
    const s = dateChart(v, 160, [{ name: "2s10s (bp)", color: "var(--series-1)", dates: d.dates,
      values: d.values.map((r: any) => (r[slopeI[0]] != null && r[longI[0]] != null ? (r[longI[0]] - r[slopeI[0]]) * 100 : null)) }], (x) => n(x, 0));
    blocks.push(card(t("Inclinação 2s10s (calculada)", "2s10s slope (computed)"), s.wrap));
    requestAnimationFrame(s.draw);
  }
  blocks.push(card(t("Mapa de calor (data × prazo, %)", "Heat map (date × tenor, %)"), grid,
    every > 1 ? el("div", { class: "alt-note" }, t(`Uma linha a cada ${every} datas.`, `One row every ${every} dates.`)) : null));
  v.body.replaceChildren(el("div", { class: "alt-root" }, ...blocks.filter(Boolean) as Node[]));
  requestAnimationFrame(b.draw);
  v.status({ source: d.source, ...sourceBadge(d.source ?? "GC3D", d.ingested_at, 360, !!d.stale) });
}

// ------------------------------------------------------------------ ICVS

async function renderCompare(v: View) {
  const tails = v.ctx.tails;
  const regionsMode = tails.some((x) => x.toUpperCase() === "REGIONS");
  const region = regionOf(tails);
  const dates = tails.filter((x) => /^\d{4}-\d{2}-\d{2}$/.test(x)).slice(0, 6);
  v.tool.replaceChildren(
    tabs([["DATES", "Datas", "Dates"], ["REGIONS", "Regiões", "Regions"]] as const, regionsMode ? "REGIONS" : "DATES",
      (m) => v.retail(m === "REGIONS" ? ["REGIONS"] : [region])),
    ...(regionsMode ? [] : [regionBar(v, region, dates)]));
  loading(v, t("curvas", "curves"));
  let d: any;
  const picked = tails.map((x) => x.toUpperCase()).filter((x) => SWAPS.includes(x) || REGIONS.some((r) => r[0] === x)).slice(0, 6);
  const query = regionsMode ? { regions: (picked.length >= 2 ? picked : ["US", "EU", "BR"]).join(",") } : { region, dates: dates.join(",") };
  try { d = await api(`/api/fwcm/compare?${qs(query)}`, { signal: v.signal, timeoutMs: 240_000 }); } catch (e) { return showError(v, e); }
  const series = d.series.filter((s: any) => s.points.length);
  const xs = [...new Set(series.flatMap((s: any) => s.points.map((p: any) => p.years)))].sort((a: any, b: any) => a - b) as number[];
  const at = (s: any, x: number) => s.points.find((p: any) => p.years === x)?.rate ?? null;
  const lbl = (s: any) => (d.mode === "regions" ? `${s.region} · ${date(s.date)}` : date(s.date ?? s.label));
  const chart = lineChart(xs, series.map((s: any, i: number) => ({ name: lbl(s), color: COLORS[i % COLORS.length], values: xs.map((x) => at(s, x)) })),
    { yFmt: (x) => pc(x, 2), xFmt: (x) => `${x}${t("a", "y")}`, numericX: true, dots: true, height: 260 });
  // table: tenor rows × series columns, then the bp changes vs the first
  const head = el("tr", {}, el("th", {}, t("Prazo", "Tenor")), ...series.map((s: any) => el("th", { class: "num" }, lbl(s))),
    ...d.spreads.map((sp: any) => el("th", { class: "num" }, `Δ ${d.mode === "regions" ? sp.label : date(series.find((s: any) => s.label === sp.label)?.date)} (bp)`)));
  const body = xs.map((x) => el("tr", {}, el("td", {}, tenorLabel(x)), ...series.map((s: any) => el("td", { class: "num" }, pc(at(s, x), 3))),
    ...d.spreads.map((sp: any) => { const p = sp.points.find((q: any) => q.years === x); return el("td", { class: "num" }, calc(bp(p?.bp))); })));
  const tbl = el("table", { class: "grid" }, el("thead", {}, head), el("tbody", {}, ...body));
  const pickers = d.mode === "dates" ? el("div", { class: "alt-note" },
    t("Datas: escreva até 6 datas AAAA-MM-DD depois da função (ex.: ICVS US 2025-01-02 2026-06-30). Padrão: hoje, 1M, 6M e 1A atrás; cada data usa o último pregão até ela.",
      "Dates: type up to 6 YYYY-MM-DD dates after the function (e.g. ICVS US 2025-01-02 2026-06-30). Default: today, 1M, 6M and 1Y ago; each date uses the last session on or before it.")) : null;
  v.body.replaceChildren(el("div", { class: "alt-root" },
    card(d.mode === "regions" ? t("Curvas por região (publicadas)", "Curves by region (as published)") : t("Curvas por data", "Curves by date"), chart, pickers,
      d.mode === "regions" ? el("div", { class: "alt-note" }, t("EUA: par; euro: spot zero (contínua); Brasil: DI1 (anual DU/252); swaps: taxa fixa negociada (DTCC) — convenções diferentes, compare com cuidado. Escolha as curvas depois de REGIONS (ex.: ICVS REGIONS US USD-SOFR = spread swap × Treasury).",
        "US: par; euro: spot zero (continuous); Brazil: DI1 (annual DU/252); swaps: traded fixed rate (DTCC) — different conventions, compare with care. Pick the curves after REGIONS (e.g. ICVS REGIONS US USD-SOFR = swap spread vs Treasuries).")) : null,
      errorsNote(d.errors)),
    card(t("Taxas e variações", "Rates and changes"), tbl, d.mode === "dates" ? source(d) : null)));
  v.status({ source: d.source ?? "US · EU · BR", ...sourceBadge(d.source ?? "ICVS", d.ingested_at ?? d.fetched_at, 360, !!d.stale) });
}

const REG_HELP: [string, string] = ["Mercados: US (Treasury par, zero por bootstrap), EU (curva spot AAA do BCE, Svensson, composição contínua), BR (DI1 da B3, DU/252, flat-forward) e as curvas de swap de WS (USD-SOFR, EUR-ESTR, EUR-EURIBOR, GBP-SONIA, JPY-TONA… — negócios públicos do repositório DTCC; histórico a partir das sessões guardadas).",
  "Markets: US (Treasury par, zero by bootstrap), EU (ECB AAA spot curve, Svensson, continuous compounding), BR (B3 DI1, DU/252, flat-forward) and the swap curves of WS (USD-SOFR, EUR-ESTR, EUR-EURIBOR, GBP-SONIA, JPY-TONA… — public DTCC repository trades; history from the stored sessions)."];

register({
  name: "FWCM",
  title: ["Matriz de forwards", "Forward matrix"],
  usage: "FWCM [US|EU|BR|USD-SOFR|EUR-ESTR|GBP-SONIA|…] [ZERO]",
  tails: ["US", "EU", "BR", "ZERO", ...SWAPS],
  examples: ["FWCM", "FWCM EU ZERO", "FWCM BR", "FWCM USD-SOFR"],
  aliases: ["FWCV", "CRVF", "FRDN", "FPA"],
  help: [`Matriz de forwards calculada da curva do dia: linhas = início (spot, 3M … 10A), colunas = prazo (1 a 30A). Par forward = taxa de um título bullet com início futuro; zero forward = taxa zero entre as duas datas. Abaixo, as curvas zero, forward 3M e par. ${REG_HELP[0]}`,
    `Forward matrix computed from the day's curve: rows = start (spot, 3M … 10Y), columns = tenor (1 to 30Y). Par forward = the rate of a forward-starting bullet; zero forward = the zero rate between the two dates. Below, the zero, 3M forward and par curves. ${REG_HELP[1]}`],
  render: (v) => renderMatrix(v),
});

register({
  name: "GC3D",
  title: ["Superfície histórica da curva", "Curve history surface"],
  usage: "GC3D [US|EU|BR|USD-SOFR|…] [Y 1|2|5|10] [W|M]",
  tails: ["US", "EU", "BR", "Y", "1", "2", "3", "5", "10", "W", "M", ...SWAPS],
  examples: ["GC3D", "GC3D US Y 5 M", "GC3D BR"],
  aliases: ["GC"],
  help: [`Histórico da curva como superfície data × prazo: linhas de prazos selecionados, inclinação 2s10s e mapa de calor (semanal ou mensal, 1 a 10 anos; Brasil até 3 anos, com os ajustes DI1 guardados localmente). ${REG_HELP[0]}`,
    `Curve history as a date × tenor surface: lines for selected tenors, 2s10s slope and heat map (weekly or monthly, 1 to 10 years; Brazil up to 3 years, from the locally stored DI1 settlements). ${REG_HELP[1]}`],
  render: (v) => renderSurface(v),
});

register({
  name: "ICVS",
  title: ["Comparação de curvas", "Curve comparison"],
  usage: "ICVS [US|EU|BR|USD-SOFR|…] [AAAA-MM-DD …] · ICVS REGIONS [curvas…]",
  tails: ["US", "EU", "BR", "REGIONS", ...SWAPS],
  examples: ["ICVS", "ICVS BR", "ICVS US 2025-01-02 2026-06-30", "ICVS REGIONS", "ICVS GBP-SONIA", "ICVS REGIONS US USD-SOFR"],
  aliases: ["FMCI", "CG", "CRV", "CMX"],
  help: [`Curvas de até 6 datas (padrão: hoje, 1M, 6M e 1A atrás) com as variações em bp por prazo, ou as curvas atuais de EUA, euro e Brasil lado a lado. ${REG_HELP[0]}`,
    `Curves on up to 6 dates (default: today, 1M, 6M and 1Y ago) with bp changes per tenor, or the current US, euro and Brazil curves side by side. ${REG_HELP[1]}`],
  render: (v) => renderCompare(v),
});
