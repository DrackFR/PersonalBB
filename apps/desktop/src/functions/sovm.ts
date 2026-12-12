// SOVM / WIR (worker: sovm.py). Sovereign panel: 10-year yields of 30 countries (OECD monthly via FRED; daily close for
// US, UK, Japan, Canada and Brazil from the official curves), changes, spreads vs Germany and the US, S&P / Moody's /
// Fitch ratings with an average score, IMF WEO debt / GDP; a yield history per country; and government bond and SOFR
// futures quotes (WIR).
import { api, qs } from "../api";
import { register } from "../command";
import { date, t } from "../format";
import type { View } from "../types";
import { el, loading, showError, sourceBadge, table, type Col } from "../ui";
import { card, lineChart } from "./altdata";
import { bp, calc, errorsNote, n, pc, pick, signCls, source, tabs, tr } from "./ratesxkit";

const TABS = [["PANEL", "Painel", "Panel"], ["HIST", "Histórico", "History"], ["FUT", "Futuros", "Futures"]] as const;
type Tab = (typeof TABS)[number][0];
const AGENCIES = [["SP", "S&P"], ["MOODYS", "Moody's"], ["FITCH", "Fitch"]] as const;
const signed = (x: number | null | undefined) => el("span", { class: signCls(x) }, bp(x, 0));

function rating(r: any) {
  if (!r?.rating) return "—";
  const o = r.outlook ? ` (${r.outlook})` : "";
  return el("span", { title: r.date ? `${t("desde", "since")} ${r.date}` : "" }, `${r.rating}${o}`);
}

async function renderPanel(v: View, root: HTMLElement) {
  loading(v, "FRED · Wikipedia · IMF WEO");
  let d: any;
  try { d = await api(`/api/sovm`, { signal: v.signal, timeoutMs: 180_000 }); } catch (e) { return showError(v, e); }
  const cols: Col<any>[] = [
    { key: "name", label: t("País", "Country"), fmt: (x, r) => el("a", { href: "#", onclick: (e: Event) => { e.preventDefault(); v.retail(["HIST", r.iso]); } }, tr(x)) },
    { key: "y10", label: t("10A (mensal)", "10Y (monthly)"), num: true, fmt: (x, r) => el("span", { title: r.month ?? "" }, pc(x, 2)) },
    { key: "month", label: t("Mês", "Month"), fmt: (x) => x ?? "—" },
    { key: "d1m_bp", label: "Δ 1M", num: true, fmt: signed },
    { key: "d12m_bp", label: "Δ 12M", num: true, fmt: signed },
    { key: "vs_de_bp", label: t("vs Alemanha", "vs Germany"), num: true, fmt: (x) => calc(bp(x, 0)) },
    { key: "vs_us_bp", label: t("vs EUA", "vs US"), num: true, fmt: (x) => calc(bp(x, 0)) },
    { key: "daily", label: t("10A diário", "10Y daily"), num: true, fmt: (x) => (x ? el("span", { title: `${x.curve ?? ""} · ${date(x.date)}` }, pc(x.y10, 3)) : "—") },
    { key: "daily", label: t("Diário vs EUA", "Daily vs US"), num: true, fmt: (x) => (x ? calc(bp(x.vs_us_bp, 0)) : "—") },
    ...AGENCIES.map(([k, lbl]): Col<any> => ({ key: "ratings", label: lbl, fmt: (x) => rating(x?.[k]) })),
    { key: "rating_score", label: t("Nota média", "Avg score"), num: true, fmt: (x) => calc(n(x, 1), t("1 = AAA … 22 = D, média das agências", "1 = AAA … 22 = D, average of the agencies")) },
    { key: "debt_gdp", label: t("Dívida/PIB", "Debt/GDP"), num: true,
      fmt: (x, r) => el("span", { title: `${r.debt_year ?? ""}${r.debt_estimate ? ` (${t("estimativa", "estimate")})` : ""}`, class: r.debt_estimate ? "rx-calc" : "" }, x == null ? "—" : `${n(x, 1)}%`) },
  ];
  root.replaceChildren(
    card(t("Soberanos: juro de 10 anos, rating e dívida", "Sovereigns: 10-year yield, rating and debt"), table(d.rows, cols),
      el("div", { class: "alt-note" }, t("10A mensal: média mensal OECD (FRED), comparável entre países; diário: curva oficial do dia (EUA, Reino Unido, Japão, Canadá, Brasil). Ordenado pelo spread vs EUA. Brasil não está na base OECD.",
        "Monthly 10Y: OECD monthly average (FRED), comparable across countries; daily: the day's official curve (US, UK, Japan, Canada, Brazil). Sorted by the spread vs the US. Brazil is not in the OECD set.")),
      el("div", { class: "alt-note" }, `${t("Dívida", "Debt")}: IMF WEO ${d.weo_edition ?? ""} · ${t("Ratings", "Ratings")}: Wikipedia (${t("cada linha com sua data", "each row dated")})`),
      errorsNote(d.errors), source({ source: d.sources?.yields, ingested_at: d.ingested_at, stale: d.stale, fixture: d.fixture })));
  v.status({ source: "FRED · IMF · Wikipedia", ...sourceBadge("SOVM", d.fetched_at, 720, !!d.stale) });
}

async function renderHist(v: View, root: HTMLElement) {
  const iso = v.ctx.tails.map((x) => x.toUpperCase()).find((x) => /^[A-Z]{2}$/.test(x) && x !== "US") ?? (v.ctx.tails.some((x) => x.toUpperCase() === "US") ? "US" : "DE");
  const years = ((): string => { const i = v.ctx.tails.findIndex((x) => x.toUpperCase() === "Y"); return i >= 0 && /^\d+$/.test(v.ctx.tails[i + 1] ?? "") ? v.ctx.tails[i + 1] : "10"; })();
  loading(v, "FRED");
  let h: any;
  try { h = await api(`/api/sovm/history?${qs({ country: iso, years })}`, { signal: v.signal, timeoutMs: 120_000 }); } catch (e) { return showError(v, e); }
  const dates = h.points.map((p: any) => p.date);
  const a = lineChart(v, 240, [{ name: `${tr(h.name)} 10A`, color: "var(--series-2)", dates, values: h.points.map((p: any) => p.y10) }], (x) => pc(x, 2));
  const b = lineChart(v, 180, [
    { name: t("vs Alemanha (bp)", "vs Germany (bp)"), color: "var(--series-6)", dates, values: h.points.map((p: any) => p.vs_de_bp) },
    { name: t("vs EUA (bp)", "vs US (bp)"), color: "var(--series-1)", dates, values: h.points.map((p: any) => p.vs_us_bp) }], (x) => n(x, 0));
  const yrs = el("div", { class: "rx-chips" }, ...["5", "10", "20", "30"].map((y) => el("button", { class: `chip${y === years ? " on" : ""}`, onclick: () => v.retail(["HIST", iso, "Y", y]) }, `${y}${t("a", "y")}`)));
  root.replaceChildren(card(`${tr(h.name)} · ${t("juro de 10 anos (média mensal)", "10-year yield (monthly average)")}`, yrs, a.wrap, source({ ...h, source: `${h.source} · ${h.id}` })),
    card(t("Spreads (calculados)", "Spreads (computed)"), b.wrap));
  requestAnimationFrame(() => { a.draw(); b.draw(); });
  v.status({ source: "FRED", ...sourceBadge("SOVM", h.ingested_at, 720, !!h.stale) });
}

async function renderFut(v: View, root: HTMLElement) {
  loading(v, "Yahoo Finance");
  let d: any;
  try { d = await api(`/api/sovm/futures`, { signal: v.signal, timeoutMs: 60_000 }); } catch (e) { return showError(v, e); }
  const cols: Col<any>[] = [
    { key: "symbol", label: t("Código", "Symbol") },
    { key: "name", label: t("Contrato", "Contract"), fmt: (x) => tr(x) },
    { key: "exchange", label: t("Bolsa", "Exchange") },
    { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => n(x, 4) },
    { key: "chg", label: "Δ", num: true, fmt: (x) => el("span", { class: signCls(x) }, x == null ? "—" : `${x > 0 ? "+" : ""}${n(x, 4)}`) },
    { key: "implied_rate", label: t("Taxa implícita", "Implied rate"), num: true, fmt: (x) => (x == null ? "" : calc(pc(x, 3), "100 − preço / 100 − price")) },
    { key: "expiry", label: t("Vencimento", "Expiry"), fmt: (x) => (x ? date(x) : "—") },
    { key: "volume", label: t("Volume", "Volume"), num: true, fmt: (x) => n(x, 0) },
    { key: "date", label: t("Hora", "Time"), fmt: (x, r) => (x ? `${String(x).replace("T", " ").slice(0, 16)}${r.delay_min ? ` (+${r.delay_min} min)` : ""}` : "—") },
  ];
  root.replaceChildren(card(t("Futuros de títulos e de SOFR", "Bond and SOFR futures"), table(d.rows, cols, { kit: false }),
    el("div", { class: "alt-note" }, `${tr([d.note.pt, d.note.en])} ${d.unavailable.map((u: any) => `${u.symbol} (${tr(u.name)})`).join(", ")}.`),
    d.error ? el("div", { class: "alt-note rx-err" }, d.error) : null, source({ source: d.source })));
  v.status({ source: d.source, ...sourceBadge("WIR", d.fetched_at, 15, false) });
}

function render(dflt: Tab) {
  return async (v: View) => {
    const tab = pick(v.ctx.tails, TABS.map((x) => x[0]), dflt);
    v.tool.replaceChildren(tabs(TABS, tab, (x) => v.retail([x])));
    const root = el("div", { class: "alt-root" });
    v.body.replaceChildren(root);
    if (tab === "HIST") return renderHist(v, root);
    if (tab === "FUT") return renderFut(v, root);
    return renderPanel(v, root);
  };
}

const HELP: [string, string] = [
  "Painel de soberanos: juro de 10 anos de 30 países (média mensal OECD via FRED, mais o fechamento diário de EUA, Reino Unido, Japão, Canadá e Brasil), variações de 1 e 12 meses, spreads contra Alemanha e EUA, ratings de S&P, Moody's e Fitch com nota média, e dívida/PIB do FMI (WEO). Aba Histórico: juro e spreads de um país (HIST DE, HIST IT…). Aba Futuros: futuros de Treasuries e de SOFR (cotação com atraso); Eurex, Gilt e JGB não têm fonte gratuita.",
  "Sovereign panel: 10-year yields of 30 countries (OECD monthly average via FRED, plus the daily close for the US, UK, Japan, Canada and Brazil), 1 and 12-month changes, spreads vs Germany and the US, S&P, Moody's and Fitch ratings with an average score, and IMF WEO debt/GDP. History tab: yield and spreads of one country (HIST DE, HIST IT…). Futures tab: Treasury and SOFR futures (delayed quotes); Eurex, Gilt and JGB have no free feed.",
];

register({ name: "SOVM", title: ["Painel de soberanos", "Sovereign panel"], usage: "SOVM [PANEL|HIST <país> [Y n]|FUT]",
  tails: TABS.map((x) => x[0]), examples: ["SOVM", "SOVM HIST IT", "SOVM FUT"], aliases: ["WBX", "WBMV", "WBIX", "WCDM", "SRSK", "CSDR", "BBT"],
  help: HELP, render: render("PANEL") });
register({ name: "WIR", title: ["Futuros de juros soberanos", "Government rate futures"], usage: "WIR",
  tails: TABS.map((x) => x[0]), examples: ["WIR"], aliases: ["WBF"], help: HELP, render: render("FUT") });
