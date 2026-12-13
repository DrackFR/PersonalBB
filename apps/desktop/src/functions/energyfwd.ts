// Energy curves side by side: futures monitor (NRGF), strip calculator (NRGS), crude swaps (CLOP), swap strips and crack
// swaps (SWPP), composite quotes across exchanges and spot (CMBQ) and the energy and oil menus (NRG, OIL).
// Worker commcurve.py: GET /api/comm/energy; physical grades: GET /api/nrgp/grades.
//   NRGF [CL|BZ|B|HO|RB|G|NG|TTF]    NRGS [ROOT] [YYYY-MM] [YYYY-MM]    CLOP    SWPP    CMBQ    NRG    OIL
import { api } from "../api";
import { register } from "../command";
import { t } from "../format";
import type { View } from "../types";
import { el, fill, table, type Col } from "../ui";
import { composite, crack321, GASOIL_GALLONS_PER_TONNE, isMonth, stripOver } from "./energycalc";
import { chart, COLORS, n, notes, page, scroll, section, signed, stat, stats, status, wrap, type Prov } from "./energykit";

interface Point { month: string; value: number; prev: number | null; volume: number | null; date: string | null; kind: string; sec: string | null }
interface Strip { value: number; prev: number | null; months: number; from: string; to: string }
interface Curve { root: string; group: string; name_pt: string; name_en: string; unit: string; exchange: string; asOf: string | null; source: string;
  stale: boolean; points: Point[]; strips: { m1: Strip | null; m3: Strip | null; m6: Strip | null; m12: Strip | null; years: Record<string, Strip> };
  spot: { id: string; date: string; value: number } | null }
interface Energy extends Prov { rows: Curve[] }
interface Grade { id: string; name_pt: string; name_en: string; freq: string; date: string; last: number; diff: number | null }

const name = (r: { name_pt: string; name_en: string }) => t(r.name_pt, r.name_en);
const calc = (x: number | null | undefined, digits = 2) => el("span", { class: "nrg-calc" }, n(x, digits));
const digitsOf = (unit: string) => (/gal/i.test(unit) ? 4 : 2);
const front = (c: Curve | undefined) => c?.points[0] ?? null;
const change = (p: { value: number; prev: number | null } | null | undefined) => (p && p.prev != null ? p.value - p.prev : null);

/** Fetch the curves once and paint; the footer says where they came from. */
async function curves(v: View, what: string, paint: (d: Energy) => void) {
  await page<Energy>(v, "CME · ICE · EIA", "/api/comm/energy", (d) => {
    paint(d);
    status(v, d, 24 * 60, what);
  });
}

const foot = (d: Energy) => notes(d, t("Último preço ou ajuste de cada contrato listado; só entram contratos com preço recente. Médias de faixa calculadas aqui. Cotações de balcão (swaps de corretoras) são pagas",
  "Latest price or settlement of each listed contract; only contracts with a recent price. Strip averages computed here. OTC broker swap quotes are paid data"));

/** The strip columns every swap table shares. */
function periods(rows: Curve[]): { key: string; label: string; of: (c: Curve) => Strip | null }[] {
  const years = [...new Set(rows.flatMap((c) => Object.keys(c.strips.years)))].sort().slice(0, 4);
  return [
    { key: "m1", label: t("1º mês", "Front"), of: (c) => c.strips.m1 },
    { key: "m3", label: t("3 meses", "3 months"), of: (c) => c.strips.m3 },
    { key: "m6", label: t("6 meses", "6 months"), of: (c) => c.strips.m6 },
    { key: "m12", label: t("12 meses", "12 months"), of: (c) => c.strips.m12 },
    ...years.map((y) => ({ key: `y${y}`, label: `${t("Ano", "Cal")} ${y}`, of: (c: Curve) => c.strips.years[y] ?? null })),
  ];
}

function stripTable(rows: Curve[], run: (root: string) => void) {
  const cols: Col<Curve>[] = [
    { key: "name", label: t("Contrato", "Contract"), fmt: (_, c) => `${c.root} · ${name(c)}`, raw: (c) => c.root },
    { key: "unit", label: t("Unidade", "Unit") },
    ...periods(rows).map((p): Col<Curve> => ({ key: p.key, label: p.label, num: true,
      fmt: (_, c) => { const s = p.of(c); return s ? calc(s.value, digitsOf(c.unit)) : "—"; },
      raw: (c) => p.of(c)?.value ?? null,
      title: (c) => { const s = p.of(c); return s ? `${s.from} → ${s.to} (${s.months})` : undefined; } })),
  ];
  return scroll(table<Curve>(rows, cols, { onRow: (c) => run(c.root) }));
}

const exportStrips = (v: View, rows: Curve[], file: string) => v.setExport(() => {
  const ps = periods(rows);
  return { name: file, header: ["root", "unit", ...ps.map((p) => p.key)], rows: rows.map((c) => [c.root, c.unit, ...ps.map((p) => p.of(c)?.value ?? null)]) };
});

// ------------------------------------------------------------------ NRGF: futures monitor

async function monitor(v: View) {
  await curves(v, t("futuros de energia", "energy futures"), (d) => {
    let root = d.rows.find((c) => v.ctx.tails.some((x) => x.toUpperCase() === c.root))?.root ?? d.rows[0].root;
    const host = el("div", {});
    const draw = () => {
      const c = d.rows.find((x) => x.root === root)!;
      const digits = digitsOf(c.unit);
      fill(host,
        el("div", { class: "chips" }, ...d.rows.map((x) => el("button", { type: "button", class: x.root === root ? "chip on" : "chip",
          onclick: () => { root = x.root; draw(); } }, x.root))),
        section(`${name(c)} · ${c.exchange} · ${c.unit}`,
          chart({ labels: c.points.map((p) => p.month), digits, lines: [
            { name: t("curva", "curve"), color: COLORS[0], values: c.points.map((p) => p.value) },
            { name: t("anterior", "previous"), color: COLORS[3], dash: "5 4", values: c.points.map((p) => p.prev) }] }),
          scroll(table<Point>(c.points, [
            { key: "month", label: t("Vencimento", "Month") },
            { key: "value", label: t("Preço", "Price"), num: true, fmt: (x) => n(x, digits) },
            { key: "chg", label: t("Variação", "Change"), num: true, fmt: (_, p) => signed(change(p), digits), raw: (p) => change(p) },
            { key: "prev", label: t("Anterior", "Previous"), num: true, fmt: (x) => n(x, digits) },
            { key: "volume", label: "Volume", num: true, fmt: (x) => n(x, 0) },
            { key: "date", label: t("Data", "Date") },
            { key: "kind", label: t("Tipo", "Kind"), fmt: (x) => (x === "settle" ? t("ajuste", "settlement") : t("último", "last")) },
          ], { sec: (p) => p.sec }), "tall")));
    };
    draw();
    wrap(v,
      stats(...d.rows.map((c) => stat(`${c.root} · ${front(c)?.month ?? "—"}`, n(front(c)?.value, digitsOf(c.unit)), signed(change(front(c)), digitsOf(c.unit)), name(c)))),
      host, foot(d));
    v.setExport(() => ({ name: "nrgf", header: ["root", "month", "price", "previous", "volume", "date"],
      rows: d.rows.flatMap((c) => c.points.map((p) => [c.root, p.month, p.value, p.prev, p.volume, p.date])) }));
  });
}

// ------------------------------------------------------------------ NRGS: strip calculator

async function calculator(v: View) {
  await curves(v, t("calculadora de faixas", "strip calculator"), (d) => {
    const words = v.ctx.tails.map((x) => x.toUpperCase());
    let root = d.rows.find((c) => words.includes(c.root))?.root ?? d.rows[0].root;
    const typed = words.filter(isMonth).sort();
    let from = typed[0] ?? "", to = typed[1] ?? typed[0] ?? "";
    const host = el("div", {});
    const draw = () => {
      const c = d.rows.find((x) => x.root === root)!;
      const months = c.points.map((p) => p.month);
      if (!from || from < months[0]) from = months[0];
      if (!to || to < from) to = months[Math.min(months.length - 1, months.indexOf(from) + 11)] ?? from;
      const got = stripOver(c.points, from, to);
      const digits = digitsOf(c.unit);
      const pick = (value: string, set: (x: string) => void, list: string[], label: string) => el("label", {}, label,
        el("select", { class: "field sm", onchange: (e: Event) => { set((e.target as HTMLSelectElement).value); draw(); } },
          ...list.map((m) => el("option", { value: m, selected: m === value }, m))));
      fill(host,
        el("div", { class: "nrg-conv" },
          el("label", {}, t("Contrato", "Contract"), el("select", { class: "field sm", onchange: (e: Event) => { root = (e.target as HTMLSelectElement).value; draw(); } },
            ...d.rows.map((x) => el("option", { value: x.root, selected: x.root === root }, `${x.root} · ${name(x)}`)))),
          pick(from, (x) => { from = x; if (to < from) to = from; }, months, t("De", "From")),
          pick(to, (x) => { to = x; }, months.filter((m) => m >= from), t("Até", "To"))),
        got ? stats(
          stat(t("Média da faixa", "Strip average"), el("span", { class: "nrg-calc" }, `${n(got.average, digits)} ${c.unit}`), signed(got.change, digits, t(" vs anterior", " vs previous"))),
          stat(t("Meses", "Months"), String(got.months.length), `${got.months[0]} → ${got.months[got.months.length - 1]}`),
          stat(t("Faixa dos contratos", "Contract range"), `${n(got.low, digits)} – ${n(got.high, digits)}`),
          c.spot ? stat(`${t("À vista (EIA)", "Spot (EIA)")} · ${c.spot.date}`, n(c.spot.value, digits), signed(got.average - c.spot.value, digits, t(" faixa − vista", " strip − spot"))) : null)
          : el("div", { class: "empty" }, t("Nenhum contrato listado nessa janela.", "No listed contract in that window.")),
        got && got.missing.length ? el("div", { class: "nrg-note" }, `${t("Sem preço recente, fora da média", "No recent price, left out of the average")}: ${got.missing.join(", ")}`) : null);
      v.setExport(() => ({ name: `nrgs_${c.root}`, header: ["root", "month", "price"],
        rows: c.points.filter((p) => p.month >= from && p.month <= to).map((p) => [c.root, p.month, p.value]) }));
    };
    wrap(v, host, section(t("Faixas padrão", "Standard strips"), stripTable(d.rows, (r) => { root = r; from = ""; to = ""; draw(); })), foot(d));
    draw();
  });
}

// ------------------------------------------------------------------ CLOP and SWPP: swaps

async function crudeSwaps(v: View) {
  await curves(v, t("swaps de petróleo", "crude swaps"), (d) => {
    const crude = d.rows.filter((c) => c.group === "crude");
    const wti = crude.find((c) => c.root === "CL"), brent = crude.find((c) => c.root === "B") ?? crude.find((c) => c.root === "BZ");
    const spreads = wti && brent ? periods(crude).map((p) => {
      const a = p.of(brent), b = p.of(wti);
      return { period: p.label, brent: a?.value ?? null, wti: b?.value ?? null, spread: a && b ? a.value - b.value : null };
    }) : [];
    const host = el("div", {});
    wrap(v,
      section(t("Swaps de petróleo por período (média dos vencimentos)", "Crude swaps by period (mean of the contract months)"), stripTable(crude, (r) => v.run(`NRGS ${r}`))),
      spreads.length ? section(t("Swap do diferencial Brent − WTI", "Brent − WTI differential swap"), scroll(table(spreads, [
        { key: "period", label: t("Período", "Period") },
        { key: "brent", label: "Brent", num: true, fmt: (x) => calc(x) },
        { key: "wti", label: "WTI", num: true, fmt: (x) => calc(x) },
        { key: "spread", label: "Brent − WTI", num: true, fmt: (x) => el("span", { class: "nrg-calc" }, signed(x, 2)) },
      ], { kit: false }))) : null,
      host, foot(d));
    exportStrips(v, crude, "clop");
    void api<{ rows: Grade[] }>("/api/nrgp/grades", { signal: v.signal, timeoutMs: 180_000 }).then((g) => fill(host,
      section(t("Mercado físico: tipos à vista", "Physical market: spot grades"), scroll(table<Grade>(g.rows, [
        { key: "name", label: t("Tipo", "Grade"), fmt: (_, r) => name(r), raw: (r) => name(r) },
        { key: "last", label: "US$/bbl", num: true, fmt: (x) => n(x, 2) },
        { key: "diff", label: "vs Brent", num: true, fmt: (x) => el("span", { class: "nrg-calc" }, signed(x, 2)) },
        { key: "freq", label: t("Frequência", "Frequency"), fmt: (x) => (x === "D" ? t("diária", "daily") : t("mensal", "monthly")) },
        { key: "date", label: t("Data", "Date") },
      ], { kit: false }))))).catch((e) => { if (!v.signal.aborted) fill(host, el("div", { class: "empty" }, String((e as Error).message ?? e))); });
  });
}

async function swapMenu(v: View) {
  await curves(v, t("faixas de swaps de energia", "energy swap strips"), (d) => {
    const by = (root: string) => d.rows.find((c) => c.root === root);
    const rb = by("RB"), ho = by("HO"), cl = by("CL");
    const cracks = rb && ho && cl ? periods([cl]).map((p) => {
      const a = p.of(rb), b = p.of(ho), c = p.of(cl);
      // only when all three strips cover the same months
      const same = a && b && c && a.from === c.from && a.to === c.to && b.from === c.from && b.to === c.to;
      return { period: p.label, gasoline: a?.value ?? null, distillate: b?.value ?? null, crude: c?.value ?? null,
        crack: same ? crack321(a.value, b.value, c.value) : null };
    }) : [];
    wrap(v,
      section(t("Faixas por mercado (clique para a calculadora)", "Strips by market (click for the calculator)"), stripTable(d.rows, (r) => v.run(`NRGS ${r}`))),
      cracks.length ? section(t("Swap do crack 3-2-1 (US$/bbl)", "3-2-1 crack swap (US$/bbl)"), scroll(table(cracks, [
        { key: "period", label: t("Período", "Period") },
        { key: "gasoline", label: "RB US$/gal", num: true, fmt: (x) => calc(x, 4) },
        { key: "distillate", label: "HO US$/gal", num: true, fmt: (x) => calc(x, 4) },
        { key: "crude", label: "CL US$/bbl", num: true, fmt: (x) => calc(x) },
        { key: "crack", label: "3-2-1", num: true, fmt: (x) => calc(x) },
      ], { kit: false }))) : null,
      el("div", { class: "chips" }, ...[["CLOP", t("swaps de petróleo", "crude swaps")], ["CFVL", t("curva e volatilidade", "curve and volatility")], ["NRGF", t("vencimentos", "contract months")]]
        .map(([code, label]) => el("button", { type: "button", class: "chip", onclick: () => v.run(code) }, `${code} · ${label}`))),
      foot(d));
    exportStrips(v, d.rows, "swpp");
  });
}

// ------------------------------------------------------------------ CMBQ: composite quotes

interface Venue { venue: string; price: number | null; prev: number | null; month: string | null }
interface Composite { product: string; unit: string; venues: Venue[]; mid: number | null; low: number | null; high: number | null; spot: number | null;
  spot_date: string | null }

/** One product quoted on every venue the app reads, converted to a common unit where needed. */
function composites(rows: Curve[]): Composite[] {
  const by = (root: string) => rows.find((c) => c.root === root);
  const venue = (root: string, label: string, scale = 1): Venue => {
    const p = front(by(root));
    return { venue: label, price: p ? p.value / scale : null, prev: p?.prev != null ? p.prev / scale : null, month: p?.month ?? null };
  };
  const spec: [string, string, Venue[], string][] = [
    [t("Petróleo WTI", "WTI crude"), "US$/bbl", [venue("CL", "NYMEX CL")], "CL"],
    [t("Petróleo Brent", "Brent crude"), "US$/bbl", [venue("B", "ICE B"), venue("BZ", "NYMEX BZ")], "BZ"],
    [t("Destilado / gasóleo", "Heating oil / gasoil"), "US$/gal", [venue("HO", "NYMEX HO"), venue("G", "ICE G (÷312,6)", GASOIL_GALLONS_PER_TONNE)], "HO"],
    [t("Gasolina", "Gasoline"), "US$/gal", [venue("RB", "NYMEX RB")], "RB"],
    [t("Gás natural EUA", "US natural gas"), "US$/MMBtu", [venue("NG", "NYMEX NG")], "NG"],
    [t("Gás Europa", "European gas"), "EUR/MWh", [venue("TTF", "TTF")], "TTF"],
  ];
  return spec.map(([product, unit, venues, spotRoot]) => {
    const got = composite(venues.map((x) => x.price));
    const spot = by(spotRoot)?.spot ?? null;
    return { product, unit, venues, mid: got?.mid ?? null, low: got?.low ?? null, high: got?.high ?? null, spot: spot?.value ?? null,
      spot_date: spot?.date ?? null };
  }).filter((r) => r.mid != null);
}

async function compositeScreen(v: View) {
  await curves(v, t("cotação composta", "composite quotes"), (d) => {
    const rows = composites(d.rows);
    wrap(v,
      scroll(table<Composite>(rows, [
        { key: "product", label: t("Produto", "Product") },
        { key: "unit", label: t("Unidade", "Unit") },
        { key: "mid", label: t("Composta", "Composite"), num: true, fmt: (x, r) => calc(x, digitsOf(r.unit)) },
        { key: "low", label: t("Menor", "Low"), num: true, fmt: (x, r) => n(x, digitsOf(r.unit)) },
        { key: "high", label: t("Maior", "High"), num: true, fmt: (x, r) => n(x, digitsOf(r.unit)) },
        { key: "venues", label: t("Praças (1º vencimento)", "Venues (front month)"), raw: () => null,
          fmt: (_, r) => r.venues.map((x) => `${x.venue} ${x.price == null ? "—" : n(x.price, digitsOf(r.unit))} (${x.month ?? "—"})`).join(" · ") },
        { key: "spot", label: t("À vista", "Spot"), num: true, fmt: (x, r) => n(x, digitsOf(r.unit)), title: (r) => r.spot_date ?? undefined },
        { key: "basis", label: t("Composta − vista", "Composite − spot"), num: true, raw: (r) => (r.mid != null && r.spot != null ? r.mid - r.spot : null),
          fmt: (_, r) => el("span", { class: "nrg-calc" }, signed(r.mid != null && r.spot != null ? r.mid - r.spot : null, digitsOf(r.unit))) },
      ], { kit: false })),
      el("div", { class: "nrg-note" }, t("Composta = média simples do primeiro vencimento de cada bolsa (vencimentos podem diferir; o mês vai ao lado). Gasóleo ICE convertido de US$/t a US$/gal com 312,6 galões por tonelada.",
        "Composite = simple mean of each exchange's front month (months can differ; each is shown). ICE gasoil converted from US$/t to US$/gal at 312.6 gallons a tonne.")),
      foot(d));
    v.setExport(() => ({ name: "cmbq", header: ["product", "unit", "composite", "low", "high", "spot", "spot_date"],
      rows: rows.map((r) => [r.product, r.unit, r.mid, r.low, r.high, r.spot, r.spot_date]) }));
  });
}

// ------------------------------------------------------------------ NRG and OIL: menus

type Item = [code: string, pt: string, en: string];

const OIL_MENU: Item[] = [
  ["CRUD", "Tipos de petróleo à vista", "Spot crude grades"], ["CLOP", "Swaps de petróleo", "Crude swaps"],
  ["CRKS", "Margens de refino", "Refining margins"], ["REFO", "Refino e paradas", "Refining and outages"],
  ["DOE", "Estoques semanais (EIA)", "Weekly stocks (EIA)"], ["APIS", "Boletim do API e consenso", "API bulletin and consensus"],
  ["OPEC", "Produção da OPEP", "OPEC production"], ["ENST", "Estatísticas mundiais", "World statistics"], ["RIG", "Sondas", "Rigs"],
  ["NRGF CL", "Futuros por vencimento", "Futures by month"], ["CPF", "Consenso de preços", "Price consensus"],
  ["ENRG PETROLEO", "Notícias de petróleo", "Oil news"],
];

const MENU: Item[] = [
  ["OIL", "Mercado de petróleo", "Oil markets"], ["ENRG", "Notícias de energia", "Energy news"],
  ["CRUD", "Tipos de petróleo à vista", "Spot crude grades"], ["NATG", "Gás físico e eletricidade por praça", "Physical gas and power by hub"],
  ["BTU", "Todos os combustíveis por MMBtu", "Every fuel per MMBtu"], ["COAL", "Carvão físico e API2", "Physical coal and API2"],
  ["CRKS", "Margens de refino", "Refining margins"], ["CARC", "Arbitragem entre praças", "Arbitrage between hubs"],
  ["NRGF", "Futuros por vencimento", "Futures by month"], ["NRGS", "Calculadora de faixas", "Strip calculator"],
  ["CLOP", "Swaps de petróleo", "Crude swaps"], ["SWPP", "Faixas e swaps de crack", "Strips and crack swaps"],
  ["CMBQ", "Cotação composta", "Composite quotes"], ["CFVL", "Curva e volatilidade", "Curve and volatility"],
  ["DOE", "Estatísticas semanais (EIA)", "Weekly statistics (EIA)"], ["APIS", "Boletim do API e consenso", "API bulletin and consensus"],
  ["NRGZ", "Fundamentos de gás", "Gas fundamentals"], ["LNG", "Cargas de GNL", "LNG cargoes"], ["BURN", "Queima de gás", "Gas burn"],
  ["ENST", "Estatísticas mundiais", "World statistics"], ["RIG", "Sondas", "Rigs"], ["REFO", "Refino", "Refining"],
  ["OPEC", "Produção da OPEP", "OPEC production"], ["BIOM", "Biocombustíveis", "Biofuels"], ["CPFC", "Projeções e consenso", "Forecasts and consensus"],
  ["RVP", "Valor relativo", "Relative value"], ["ELXN", "Eletricidade", "Power"], ["UNTC", "Conversor de unidades", "Unit converter"],
];

async function menu(v: View, items: Item[], title: string, roots: string[] | null) {
  const quotes = el("div", { class: "nrg-sec" });
  const grades = el("div", { class: "nrg-sec" });
  wrap(v,
    quotes,
    section(title, el("div", { class: "nrg-menu" }, ...items.map(([code, pt, en]) =>
      el("button", { type: "button", class: "chip", onclick: () => v.run(code) }, el("b", {}, code), " ", t(pt, en))))),
    grades);
  if (roots) {
    void api<{ rows: Grade[] }>("/api/nrgp/grades", { signal: v.signal, timeoutMs: 180_000 }).then((g) => fill(grades,
      section(t("Físico: tipos à vista", "Physical: spot grades"), scroll(table<Grade>(g.rows, [
        { key: "name", label: t("Tipo", "Grade"), fmt: (_, r) => name(r), raw: (r) => name(r) },
        { key: "last", label: "US$/bbl", num: true, fmt: (x) => n(x, 2) },
        { key: "diff", label: "vs Brent", num: true, fmt: (x) => el("span", { class: "nrg-calc" }, signed(x, 2)) },
        { key: "date", label: t("Data", "Date") },
      ], { kit: false }))))).catch((e) => { if (!v.signal.aborted) fill(grades, el("div", { class: "empty" }, String((e as Error).message ?? e))); });
  }
  v.status({ source: t("menu de energia", "energy menu"), ingested: null, base: t("sem dados próprios", "no data of its own") });
  fill(quotes, el("div", { class: "nrg-note" }, t("carregando cotações…", "loading quotes…")));
  try {
    const d = await api<Energy>("/api/comm/energy", { signal: v.signal, timeoutMs: 180_000 });
    if (v.signal.aborted) return;
    fill(quotes, stats(...d.rows.filter((c) => !roots || roots.includes(c.root)).map((c) => stat(`${c.root} · ${front(c)?.month ?? "—"}`, `${n(front(c)?.value, digitsOf(c.unit))} ${c.unit}`,
      signed(change(front(c)), digitsOf(c.unit)), name(c)))), notes(d));
    status(v, d, 24 * 60, t("cotações do primeiro vencimento", "front-month quotes"));
  } catch (e) {
    if (!v.signal.aborted) fill(quotes, el("div", { class: "empty" }, String((e as Error).message ?? e)));
  }
}

// ------------------------------------------------------------------ commands

register({
  name: "NRGF",
  title: ["Futuros de energia por vencimento", "Energy futures by contract month"],
  tails: ["CL", "BZ", "B", "HO", "RB", "G", "NG", "TTF"],
  usage: "NRGF [CL | BZ | B | HO | RB | G | NG | TTF]",
  examples: ["NRGF", "NRGF NG"],
  help: [
    "Monitor dos futuros de energia: WTI, Brent, gasóleo de aquecimento, gasolina RBOB, gasóleo ICE, gás Henry Hub e TTF, vencimento a vencimento, com variação, volume e a curva contra a anterior.",
    "Energy futures monitor: WTI, Brent, heating oil, RBOB gasoline, ICE gasoil, Henry Hub and TTF gas, month by month, with change, volume and the curve against the previous one.",
  ],
  render: (v) => monitor(v),
});

register({
  name: "NRGS",
  title: ["Calculadora de faixas de energia", "Energy strip calculator"],
  tails: ["CL", "BZ", "B", "HO", "RB", "G", "NG", "TTF"],
  usage: "NRGS [CONTRATO] [AAAA-MM] [AAAA-MM]",
  examples: ["NRGS", "NRGS NG 2027-01 2027-03"],
  help: [
    "Preço médio de uma faixa de vencimentos (por exemplo, o inverno do gás ou o ano de 2027): média, variação, mínimo e máximo dos contratos, comparação com o preço à vista e as faixas padrão de 1, 3, 6 e 12 meses e por ano.",
    "Average price of a strip of contract months (a gas winter or calendar 2027, say): average, change, low and high of the contracts, the difference to spot and the standard 1, 3, 6, 12 month and calendar strips.",
  ],
  render: (v) => calculator(v),
});

register({
  name: "CLOP",
  title: ["Swaps e físico de petróleo", "Crude swaps and physical"],
  usage: "CLOP",
  examples: ["CLOP"],
  help: [
    "Petróleo: swaps por período (média dos vencimentos de WTI e Brent), o swap do diferencial Brent−WTI e os preços físicos dos tipos à vista.",
    "Crude oil: swaps by period (mean of the WTI and Brent contract months), the Brent−WTI differential swap and the physical spot grades.",
  ],
  render: (v) => crudeSwaps(v),
});

register({
  name: "SWPP",
  title: ["Faixas de swaps de energia", "Energy swap strips"],
  usage: "SWPP",
  examples: ["SWPP"],
  help: [
    "Preço de referência de swaps de energia: média dos vencimentos listados por faixa (1, 3, 6, 12 meses e anos) em todos os mercados e o swap do crack 3-2-1. São referências calculadas de futuros, não cotações de balcão.",
    "Reference prices of energy swaps: mean of the listed contract months by strip (1, 3, 6, 12 months and calendar years) in every market and the 3-2-1 crack swap. References computed from futures, not OTC quotes.",
  ],
  render: (v) => swapMenu(v),
});

register({
  name: "CMBQ",
  title: ["Cotação composta de energia", "Composite energy quotes"],
  usage: "CMBQ",
  examples: ["CMBQ"],
  help: [
    "Cada produto de energia em todas as bolsas que o app lê (NYMEX, ICE) com a cotação composta, o intervalo entre praças e a diferença para o preço à vista da EIA.",
    "Each energy product on every exchange the app reads (NYMEX, ICE) with the composite quote, the range across venues and the difference to the EIA spot price.",
  ],
  render: (v) => compositeScreen(v),
});

register({
  name: "NRG",
  title: ["Menu de energia", "Energy menu"],
  usage: "NRG",
  examples: ["NRG"],
  help: [
    "Porta de entrada do mercado de energia: as cotações do primeiro vencimento e os atalhos para todas as telas de petróleo, gás, carvão, biocombustíveis e eletricidade. NRG US é a ação (NRG Energy); NRG sozinho é este menu.",
    "Entry point of the energy market: front-month quotes and shortcuts to every oil, gas, coal, biofuel and power screen. NRG US is the stock (NRG Energy); NRG alone is this menu.",
  ],
  render: (v) => menu(v, MENU, t("Telas de energia", "Energy screens"), null),
});

register({
  name: "OIL",
  title: ["Menu do mercado de petróleo", "Oil markets menu"],
  usage: "OIL",
  examples: ["OIL"],
  help: [
    "Mercado de petróleo num só lugar: futuros de WTI, Brent, gasolina e destilados, os tipos físicos à vista e os atalhos para swaps, refino, estoques, API, OPEP, estatísticas, sondas e notícias. OIL US é a ação; OIL sozinho é este menu.",
    "The oil market in one place: WTI, Brent, gasoline and distillate futures, the physical spot grades and shortcuts to swaps, refining, stocks, API, OPEC, statistics, rigs and news. OIL US is the stock; OIL alone is this menu.",
  ],
  render: (v) => menu(v, OIL_MENU, t("Telas de petróleo", "Oil screens"), ["CL", "BZ", "B", "HO", "RB", "G"]),
});
