// ANR — Analyst Recommendations (worker: analyst.py, GET /api/analyst/<ticker>): Yahoo Finance's consensus for one
// name — the buy / hold / sell split now and in the three months before, the recommendation mean, the price-target
// range against the current price, the EPS / revenue consensus for the next quarters and fiscal years with their
// revisions, and the broker rating changes (firm, from → to, target).
// Tails: <TICKER> ANR
import "./anr.css";
import { api } from "../api";
import { register } from "../command";
import { big, date, num, pct, t } from "../format";
import { box, boxHead, kvStrip } from "../screen";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, tableExport, type Col } from "../ui";
import { withBar } from "./actbar";

type N = number | null;
interface Month { period: string; month: string | null; strong_buy: number; buy: number; hold: number; sell: number; strong_sell: number; total: number }
interface Per { label: string; end: string; currency: string | null; eps: N; eps_low: N; eps_high: N; eps_n: N; eps_year_ago: N; eps_growth: N; up_30d: N; down_30d: N;
  eps_rev_30d: N; eps_rev_90d: N; revenue: N; revenue_n: N; revenue_growth: N }
interface Action { date: string; firm: string | null; from: string | null; to: string | null; action: string | null; target: N; prior_target: N; target_action: string | null }
interface Data {
  ticker: string; symbol: string; market: string; name: string | null; currency: string | null; price: N;
  rec: { mean: N; key: string | null; n: N; buy: N; hold: N; sell: N; buy_pct: N };
  trend: Month[]; target: { mean: N; median: N; low: N; high: N; upside: N };
  periods: Record<"q1" | "q2" | "fy1" | "fy2", Per | null>; forward_pe: N; forward_eps: N; trailing_pe: N; ltg: N;
  actions: Action[]; source: string; ingested_at: string; stale?: boolean;
}

const REC: Record<string, [string, string]> = {
  strong_buy: ["Compra forte", "Strong buy"], buy: ["Compra", "Buy"], hold: ["Neutro", "Hold"],
  underperform: ["Abaixo do mercado", "Underperform"], sell: ["Venda", "Sell"], strong_sell: ["Venda forte", "Strong sell"], none: ["—", "—"],
};
const ACT: Record<string, [string, string]> = {
  up: ["Elevação", "Upgrade"], down: ["Rebaixamento", "Downgrade"], init: ["Início", "Initiated"], main: ["Mantida", "Maintained"], reit: ["Reiterada", "Reiterated"],
};
const signed = (x: N, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const cls = (x: N) => (x == null ? "" : x > 0 ? "up" : x < 0 ? "down" : "");
const monthLabel = (m: string | null) => (m ? new Date(`${m}-15T00:00:00Z`).toLocaleDateString(t("pt-BR", "en-US"), { month: "short", year: "2-digit", timeZone: "UTC" }) : "—");

register({
  name: "ANR",
  title: ["Recomendações de analistas", "Analyst Recommendations"],
  needsSecurity: true,
  usage: "<TICKER> ANR",
  examples: ["AAPL.US ANR", "PETR4 ANR", "SAP.DE.YF ANR"],
  help: [
    "Consenso de analistas de um ativo, do Yahoo Finance (não oficial, uso pessoal): a divisão compra / neutro / venda neste mês e "
    + "nos três anteriores, a recomendação média (1 = compra forte … 5 = venda), o intervalo de preços-alvo contra o preço atual, o "
    + "consenso de LPA e receita dos próximos trimestres e anos fiscais com as revisões de 30 e 90 dias, e as mudanças de "
    + "recomendação das corretoras (casa, de → para, alvo). Vale para B3, EUA e qualquer bolsa com cobertura no Yahoo.",
    "Analyst consensus for one name, from Yahoo Finance (unofficial, personal use): the buy / hold / sell split this month and the "
    + "three before, the recommendation mean (1 = strong buy … 5 = sell), the price-target range against the current price, the EPS "
    + "and revenue consensus for the next quarters and fiscal years with their 30- and 90-day revisions, and the brokers' rating "
    + "changes (firm, from → to, target). Works for B3, the US and any exchange Yahoo covers.",
  ],
  async render(v: View) {
    const sec = v.ctx.security!;
    loading(v, "Yahoo Finance");
    let d: Data;
    const get = (refresh: boolean) => api<Data>(`/api/analyst/${encodeURIComponent(sec)}${refresh ? "?refresh=1" : ""}`, { signal: v.signal, timeoutMs: 60_000 });
    try { d = await get(false); } catch (e) { showError(v, e); return; }
    const cur = d.currency ?? "";
    const px = (x: N) => (x == null ? "—" : num(x, 2));
    const refBtn = el("button", { class: "ibtn sm", title: t("Buscar de novo no Yahoo (ignora o cache)", "Fetch again from Yahoo (skips the cache)"),
      onclick: async () => { try { await get(true); v.retail(v.ctx.tails); } catch (e) { showError(v, e); } } }, "↻");
    fill(v.tool, withBar(v, { sec, title: t("Recomendações de analistas", "Analyst Recommendations"), refresh: () => refBtn.click(), fns: [["EE", t("Resultados e estimativas", "Earnings & estimates")], ["EEG", t("Gráfico de estimativas", "Estimates graph")], ["EST", t("Suas estimativas", "Your estimates")], ["COMP", t("Empresas comparáveis", "Comparable companies")]] }, el("div", { class: "toolbar anr-tool" }, el("span", { class: "anr-name" }, d.name ?? d.ticker),
      el("span", { class: "cap" }, t("Fonte", "Source")), el("span", {}, "Yahoo Finance"),
      el("span", { class: "tb-spacer" }), el("span", { class: "cap" }, "Cur"), el("span", {}, cur), refBtn)));

    const r = d.rec, tg = d.target;
    const strip = kvStrip([
      [t("Recomendação", "Rating"), r.key ? t(...(REC[r.key] ?? [r.key, r.key])) : null],
      [t("Média (1–5)", "Mean (1–5)"), r.mean == null ? null : num(r.mean, 2)],
      [t("Compra / Neutro / Venda", "Buy / Hold / Sell"), r.buy == null ? null : `${r.buy} / ${r.hold} / ${r.sell}`],
      [t("Analistas", "Analysts"), r.n == null ? null : String(r.n)],
      [t("Preço", "Price"), px(d.price)],
      [t("Alvo médio", "Mean target"), px(tg.mean)],
      [t("Potencial", "Upside"), signed(tg.upside), cls(tg.upside) === "up" ? "scr-up" : cls(tg.upside) === "down" ? "scr-down" : undefined],
      [t("P/L 12M à frente", "Fwd 12M P/E"), d.forward_pe == null ? null : `${num(d.forward_pe, 1)}x`],
    ]);

    // ---- distribution by month (stacked bars)
    const bands: [keyof Month, string][] = [["strong_buy", "sb"], ["buy", "b"], ["hold", "h"], ["sell", "s"], ["strong_sell", "ss"]];
    const dist = box(boxHead(null, t("Distribuição das recomendações", "Recommendation distribution")),
      d.trend.length ? el("div", { class: "anr-dist" }, ...d.trend.map((m) => el("div", { class: "anr-drow" },
        el("span", { class: "anr-dm" }, monthLabel(m.month)),
        el("div", { class: "anr-bar" }, ...bands.filter(([k]) => (m[k] as number) > 0).map(([k, c]) =>
          el("span", { class: `anr-seg ${c}`, style: { flex: String(m[k]) }, title: `${t(...REC[k as string])}: ${m[k]}` }, String(m[k])))),
        el("span", { class: "anr-dn" }, String(m.total)))),
        el("div", { class: "anr-lg" }, ...bands.map(([k, c]) => el("span", {}, el("i", { class: `anr-seg ${c}` }), t(...REC[k as string])))))
        : el("div", { class: "anr-empty" }, t("O Yahoo não tem a divisão das recomendações para este ativo.", "Yahoo has no rating split for this name.")));

    // ---- target range
    const lo = Math.min(...[tg.low, d.price, tg.high].filter((x): x is number => x != null));
    const hi = Math.max(...[tg.low, d.price, tg.high].filter((x): x is number => x != null));
    const at = (x: number) => `${hi > lo ? ((x - lo) / (hi - lo)) * 100 : 50}%`;
    const range = box(boxHead(null, t("Preço-alvo", "Price target")),
      tg.low != null && tg.high != null ? el("div", { class: "anr-range" },
        el("div", { class: "anr-track" },
          el("span", { class: "anr-span", style: { left: at(tg.low), width: `calc(${at(tg.high)} - ${at(tg.low)})` } }),
          tg.mean != null ? el("span", { class: "anr-mk mean", style: { left: at(tg.mean) }, title: `${t("Média", "Mean")} ${px(tg.mean)}` }) : null,
          d.price != null ? el("span", { class: "anr-mk px", style: { left: at(d.price) }, title: `${t("Preço", "Price")} ${px(d.price)}` }) : null),
        el("div", { class: "anr-rl" }, el("span", {}, `${t("Mín.", "Low")} ${px(tg.low)}`), el("span", {}, `${t("Mediana", "Median")} ${px(tg.median)}`),
          el("span", {}, `${t("Máx.", "High")} ${px(tg.high)}`)),
        el("div", { class: "anr-rk" }, el("span", {}, el("i", { class: "anr-mk mean" }), `${t("Alvo médio", "Mean target")} ${px(tg.mean)}`),
          el("span", {}, el("i", { class: "anr-mk px" }), `${t("Preço atual", "Current price")} ${px(d.price)}`)))
        : el("div", { class: "anr-empty" }, t("Sem preços-alvo no Yahoo.", "No price targets on Yahoo.")));

    // ---- estimates
    const pers = (["q1", "q2", "fy1", "fy2"] as const).map((k) => d.periods[k]).filter((p): p is Per => !!p);
    const th = (s: string, n = true) => el("th", { class: n ? "n" : "" }, s);
    const td = (s: string, c = "") => el("td", { class: `n ${c}`.trim() }, s);
    const est = box(boxHead(null, t("Consenso de estimativas", "Consensus estimates"), { label: "EE", run: () => v.run(`${sec} EE`) }),
      pers.length ? el("table", { class: "grid anr-grid" },
        el("thead", {}, el("tr", {}, th(t("Período", "Period"), false), th(t("LPA", "EPS")), th(t("Mín.", "Low")), th(t("Máx.", "High")), th("#"),
          th(t("Cresc.", "Growth")), th(t("Rev. 30d", "Rev. 30d")), th(t("Rev. 90d", "Rev. 90d")), th("↑/↓ 30d"), th(t("Receita", "Revenue")), th(t("Cresc.", "Growth")))),
        el("tbody", {}, ...pers.map((p) => el("tr", {}, el("td", {}, p.label, p.currency && p.currency !== cur ? el("span", { class: "anr-cur", title: t("Consenso em outra moeda que a do preço", "Consensus in another currency than the price") }, ` ${p.currency}`) : null), td(px(p.eps)), td(px(p.eps_low)), td(px(p.eps_high)),
          td(p.eps_n == null ? "—" : String(p.eps_n)), td(signed(p.eps_growth), cls(p.eps_growth)), td(signed(p.eps_rev_30d), cls(p.eps_rev_30d)),
          td(signed(p.eps_rev_90d), cls(p.eps_rev_90d)), td(p.up_30d == null && p.down_30d == null ? "—" : `${p.up_30d ?? 0} / ${p.down_30d ?? 0}`),
          td(p.revenue == null ? "—" : big(p.revenue, 2)), td(signed(p.revenue_growth), cls(p.revenue_growth))))))
        : el("div", { class: "anr-empty" }, t("Sem consenso de estimativas no Yahoo.", "No consensus estimates on Yahoo.")),
      d.ltg != null ? el("div", { class: "anr-foot" }, `${t("Crescimento de LPA de longo prazo (5 anos)", "Long-term EPS growth (5 years)")}: ${pct(d.ltg, 1)}`) : null);

    // ---- rating changes
    const acts = box(boxHead(null, t("Mudanças de recomendação", "Rating changes")),
      d.actions.length ? el("div", { class: "anr-scroll" }, el("table", { class: "grid anr-grid" },
        el("thead", {}, el("tr", {}, th(t("Data", "Date"), false), th(t("Casa", "Firm"), false), th(t("Ação", "Action"), false),
          th(t("De", "From"), false), th(t("Para", "To"), false), th(t("Alvo", "Target")), th(t("Alvo anterior", "Prior target")))),
        el("tbody", {}, ...d.actions.map((a) => el("tr", {}, el("td", {}, date(a.date)), el("td", {}, a.firm ?? "—"),
          el("td", { class: a.action === "up" ? "up" : a.action === "down" ? "down" : "" }, a.action ? t(...(ACT[a.action] ?? [a.action, a.action])) : "—"),
          el("td", {}, a.from ?? "—"), el("td", {}, a.to ?? "—"), td(a.target ? px(a.target) : "—"), td(a.prior_target ? px(a.prior_target) : "—"))))))
        : el("div", { class: "anr-empty" }, t("O Yahoo não lista mudanças de recomendação para este ativo.", "Yahoo lists no rating changes for this name.")));

    fill(v.body, el("div", { class: "anr" }, strip, el("div", { class: "anr-row" }, dist, range), est, acts));

    v.subtitle(`${d.name ?? d.ticker} · ${d.symbol}`);
    const cols: Col<Action>[] = [
      { key: "date", label: t("Data", "Date") }, { key: "firm", label: t("Casa", "Firm") }, { key: "action", label: t("Ação", "Action") },
      { key: "from", label: t("De", "From") }, { key: "to", label: t("Para", "To") }, { key: "target", label: t("Alvo", "Target"), num: true },
      { key: "prior_target", label: t("Alvo anterior", "Prior target"), num: true }];
    v.setExport(() => tableExport(`anr_${d.ticker}`, d.actions, cols));
    v.status({ source: d.source, ingested: d.ingested_at, base: cur, ...sourceBadge(d.source, d.ingested_at, 6 * 60, !!d.stale) });
  },
});
