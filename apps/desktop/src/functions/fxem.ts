// OTC: emerging-market country monitor (worker: fxem.py). XECR: every published forecast of the emerging currencies
// (worker: fxecr.py over fxfc's contributors).
import "./altdata.css";
import "./fxfix.css";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, signClass, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sparkline, table, tableExport, type Col } from "../ui";
import { card, chip, gap, note, signedPct } from "./altdata";
import { rateDigits } from "./fxfix-core";

const rate = (v: number | null | undefined) => (v == null ? "—" : num(v, rateDigits(v)));
const lvl = (v: number | null | undefined, d = 2) => (v == null ? "—" : num(v, d));
const REGION = (): [string, string][] => [["ALL", t("Todas", "All")], ["LATAM", t("América Latina", "Latin America")], ["EMEA", "EMEA"], ["ASIA", t("Ásia", "Asia")]];
const flags = (d: any) => [d.fixture ? el("span", { class: "badge fixture" }, "FIXTURE") : null,
  ...(Array.isArray(d.errors) ? d.errors : Object.entries(d.errors ?? {}).map(([k, x]) => `${k}: ${x}`)).slice(0, 12).map((e: string) => note(e, "alt-err"))];
const regionOf = (tails: string[], extra: string[] = []) => ["ALL", "LATAM", "EMEA", "ASIA", ...extra].find((r) => tails.map((x) => x.toUpperCase()).includes(r)) ?? "ALL";

async function otc(v: View) {
  const region = regionOf(v.ctx.tails);
  v.tool.replaceChildren(...REGION().map(([k, label]) => chip(label, k === region, () => v.retail(k === "ALL" ? [] : [k]))));
  loading(v, "Yahoo · BIS · DTCC");
  const d = await api(`/api/fxem?${qs({ region })}`, { signal: v.signal, timeoutMs: 420_000 });
  const rows = d.rows.map((r: any) => ({ ...r, name: t(r.country[0], r.country[1]), m1: r["1m"], d1: r["1d"], w1: r["1w"], y1: r["1y"],
    pol: r.policy?.value ?? null, tm: r.three_month?.value ?? null, ten: r.ten_year?.value ?? null, ndf: r.ndf_3m?.yield ?? null, fix: r.fixing?.value ?? null }));
  const chg = (key: string, label: string): Col<any> => ({ key, label, num: true, heat: true, cls: (x: number) => signClass(x == null ? x : -x), fmt: (x) => signedPct(x, 1) });
  const cols: Col<any>[] = [
    { key: "name", label: t("País", "Country") },
    { key: "pair", label: t("Par", "Pair") },
    { key: "spot", label: "Spot", num: true, fmt: (x, r) => el("span", { title: `${r.spot_source} · ${date(r.date)}` }, rate(x)) },
    { key: "spark", label: t("60 dias", "60 days"), fmt: (x: number[]) => sparkline(x, 70, 18) },
    chg("d1", "1D"), chg("w1", "1S"), chg("m1", "1M"), chg("ytd", t("No ano", "YTD")), chg("y1", "1A"),
    { key: "vol_1m", label: t("Vol. 1M %", "1M vol %"), num: true, cls: () => "agx-calc", fmt: (x) => lvl(x, 1) },
    { key: "pol", label: t("Juro básico", "Policy"), num: true, fmt: (x) => lvl(x) },
    { key: "tm", label: "3M %", num: true, fmt: (x) => lvl(x) },
    { key: "ten", label: "10A %", num: true, fmt: (x) => lvl(x) },
    { key: "ndf", label: t("Yield NDF 3M", "NDF 3M yield"), num: true, cls: () => "agx-calc", fmt: (x) => lvl(x) },
    { key: "fix", label: t("Fixing oficial", "Official fixing"), num: true, fmt: (x, r) => (r.fixing
      ? el("span", { title: `${r.fixing.source} · ${date(r.fixing.date)}` }, rate(x)) : "—") },
  ];
  fill(v.body, el("div", { class: "alt-root" },
    card(t("Monitor de países emergentes (queda em verde = moeda local ganhou)", "Emerging-market monitor (a fall in green = the local currency gained)"),
      el("div", { class: "agx-scroll" }, table(rows, cols, { onRow: (r: any) => v.run(`FXIP ${r.pair}`) }))),
    note(t("Preço indicativo de balcão do Yahoo (sem compra e venda confiáveis para moedas, por isso não mostradas); Colômbia (TRM) e Peru (BCRP) usam a série oficial diária, pois a do Yahoo salta. Juros de BIS, OCDE e swaps da DTCC. Célula vazia = sem fonte gratuita.",
      "Indicative over-the-counter price from Yahoo (its bid and ask are unreliable for currencies, so none is shown); Colombia (TRM) and Peru (BCRP) use the official daily series because Yahoo's jumps. Rates from BIS, OECD and DTCC swaps. Empty cell = no free source.")),
    el("div", { class: "alt-src" }, "Yahoo Finance · TRM · BCRP · BIS · OECD · DTCC"), ...flags(d)));
  v.setExport(() => tableExport(`otc_${region}`, rows, cols.filter((c) => c.key !== "spark")));
  v.status({ source: "Yahoo · BIS · DTCC", event: d.date });
}

async function xecr(v: View) {
  const region = regionOf(v.ctx.tails, ["MIDEAST"]);
  const pick = v.ctx.tails.map((x) => x.toUpperCase().replace("/", "")).find((x) => /^[A-Z]{6}$/.test(x) && x !== "MIDEAST") ?? null;
  v.tool.replaceChildren(...[...REGION(), ["MIDEAST", t("Oriente Médio", "Middle East")] as [string, string]].map(([k, label]) => chip(label, k === region && !pick, () => v.retail(k === "ALL" ? [] : [k]))));
  if (pick) v.tool.append(gap(), el("strong", {}, pick));
  loading(v, t("publicações de bancos e pesquisas", "bank publications and surveys"));
  const d = await api(`/api/fxecr?${qs({ region })}`, { signal: v.signal, timeoutMs: 420_000 });
  const labels: string[] = d.horizons.map((h: any) => h.label);
  const horizonCols = (fmt: (x: number | null, r: any, i: number) => any): Col<any>[] =>
    labels.map((label, i) => ({ key: `h${i}`, label, num: true, fmt: (x: number | null, r: any) => fmt(x, r, i) }));
  const rows = d.rows.map((r: any) => ({ pair: r.pair, region: r.region, spot: r.spot, ...Object.fromEntries(labels.map((_, i) => [`h${i}`, r.median[i]])), r }));
  const cols: Col<any>[] = [
    { key: "pair", label: t("Par", "Pair") },
    { key: "spot", label: "Spot", num: true, fmt: rate },
    ...horizonCols((x, r, i) => {
      if (x == null) return "—";
      const n = r.r.n[i], ch = r.r.change[i];
      return el("span", { class: "agx-cell", title: `${n} ${t("fontes", "sources")}` }, rate(x),
        el("span", { class: "agx-sub" }, ch == null ? `(${n})` : `${signedPct(ch, 1)} (${n})`));
    }),
  ];
  const detail = el("div", {});
  const showPair = (row: any) => {
    const src = row.r.sources.map((s: any) => ({ name: s.name, kind: s.technical ? t("premissa oficial", "official assumption") : s.kind === "bank" ? t("banco", "bank") : s.kind === "survey" ? t("pesquisa", "survey") : t("oficial", "official"),
      date: s.date, url: s.url, interpolated: s.interpolated, ...Object.fromEntries(labels.map((_, i) => [`h${i}`, s.values[i]])) }));
    const scols: Col<any>[] = [
      { key: "name", label: t("Fonte", "Source"), fmt: (x, r) => (r.url ? el("a", { href: r.url, target: "_blank", rel: "noopener noreferrer" }, x) : x) },
      { key: "kind", label: t("Tipo", "Kind") },
      { key: "date", label: t("Publicado", "Published"), fmt: (x) => date(x) },
      ...horizonCols((x) => rate(x)),
    ];
    fill(detail, card(`${row.pair} · ${t("cada fonte", "every source")}`, el("div", { class: "agx-scroll" }, table(src, scols, { fit: true }))),
      src.some((s: any) => s.interpolated) ? note(t("ING: valores nas datas-fim interpolados dos pontos de 1, 3, 6 e 12 meses do artigo.", "ING: values at the period ends are interpolated from the article's 1, 3, 6 and 12 month points.")) : null);
    detail.scrollIntoView({ block: "nearest" });
  };
  fill(v.body, el("div", { class: "alt-root" },
    card(t("Previsões para moedas emergentes: mediana das fontes (variação sobre o spot, nº de fontes)", "Emerging-currency forecasts: median of the sources (change on spot, number of sources)"),
      el("div", { class: "agx-scroll" }, table(rows, cols, { onRow: showPair }))),
    note(t("Fontes públicas: ING THINK (FX Talking), Scotiabank (FX Outlook), pesquisas Focus (BRL) e REM (ARS), OCDE e FMI (premissas técnicas). Sem painel pago de bancos.",
      "Public sources: ING THINK (FX Talking), Scotiabank (FX Outlook), the Focus (BRL) and REM (ARS) surveys, OECD and IMF (technical assumptions). No paid bank panel.")),
    detail,
    el("div", { class: "alt-src" }, `${t("Publicações", "Publications")}:`, ...d.publications.map((p: any) => el("a", { href: p.url || "#", target: "_blank", rel: "noopener noreferrer" },
      `${p.source} ${p.issue ?? date(p.published)}${p.stale ? t(" (cópia antiga)", " (stale)") : ""}`))),
    ...flags(d)));
  if (pick) { const row = rows.find((r: any) => r.pair === pick); if (row) showPair(row); }
  v.setExport(() => tableExport("xecr_forecasts",
    d.rows.flatMap((r: any) => r.sources.map((s: any) => ({ pair: r.pair, source: s.name, date: s.date, ...Object.fromEntries(labels.map((_, i) => [`h${i}`, s.values[i]])) }))),
    [{ key: "pair", label: "pair" }, { key: "source", label: "source" }, { key: "date", label: "date" }, ...labels.map((label, i) => ({ key: `h${i}`, label, num: true }))]));
  v.status({ source: "ING · Scotiabank · Focus · REM · OECD · IMF", event: d.date });
}

const guard = (fn: (v: View) => Promise<void>) => async (v: View) => {
  try { await fn(v); } catch (e) { showError(v, e); }
};

register({
  name: "OTC",
  title: ["Monitor de países emergentes", "Emerging-market monitor"],
  usage: "OTC [LATAM|EMEA|ASIA]",
  tails: ["LATAM", "EMEA", "ASIA"],
  examples: ["OTC", "OTC LATAM"],
  help: [
    "Moedas emergentes por país: preço indicativo de balcão, variações, volatilidade, juro básico, 3 meses e 10 anos, yield implícito no NDF e o fixing do banco central.",
    "Emerging currencies by country: indicative over-the-counter price, moves, volatility, policy, three-month and ten-year rates, NDF implied yield and the central-bank fixing.",
  ],
  render: (v) => guard(otc)(v),
});

register({
  name: "XECR",
  title: ["Previsões de moedas emergentes", "Emerging-currency forecasts"],
  usage: "XECR [ASIA|EMEA|LATAM|MIDEAST] [USDBRL]",
  tails: ["ASIA", "EMEA", "LATAM", "MIDEAST", "USDBRL", "USDMXN", "USDZAR", "USDCNY"],
  examples: ["XECR", "XECR LATAM", "XECR USDBRL"],
  help: [
    "Tabela de previsões das moedas emergentes por trimestre e ano: mediana e cada fonte pública (ING, Scotiabank, Focus, REM, OCDE, FMI) com data e link; exporta para CSV/Excel.",
    "Forecast table of the emerging currencies by quarter and year: median and every public source (ING, Scotiabank, Focus, REM, OECD, IMF) with date and link; exports to CSV/Excel.",
  ],
  render: (v) => guard(xecr)(v),
});
