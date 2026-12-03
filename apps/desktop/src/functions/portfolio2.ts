// EXPO: exposure of the LEDGER portfolio by sector, asset class, currency, factor and regime / vol state (worker
// exposure.py). SCEN: scenario shocks (Ibovespa, USDBRL, DI 1y, Brent, S&P 500) through per-holding OLS betas, presets
// and historical replays (worker scenarios.py). Bars and tables only (no chart library). Layout of reference 5: the
// suite's page tabs, a navigator with the report definition (SCEN: also the shocks), KPI cards, bar cards and grouped
// tables (portfolio.ts helpers, portfolio2.css). Colours are tokens.
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el, emptyState, loading, showError, table, tableExport, type Col } from "../ui";
import { bookRows, card, expandable, findable, groupHead, kpiCard, navigator, navRow, navSec, reportShell, setExceptions, shownCols, staged, SUITE_CMDS, suiteTabs } from "./portfolio";

/** EXPO's classifications for the aggregate table (navigator "Classification"); the choice is kept per user. */
const CLS_KEY = "pbb.expo.cls";
const CLASSES: [id: string, bucket: string, pt: string, en: string][] = [
  ["sector", "by_sector", "Setor (B3 / brapi)", "Sector (B3 / brapi)"], ["class", "by_class", "Classe de ativo", "Asset class"],
  ["ccy", "by_currency", "Moeda (exposição econômica)", "Currency (economic exposure)"], ["regime", "by_regime", "Regime HMM", "HMM regime"],
  ["vol", "by_vol_state", "Estado de vol (GARCH)", "Vol state (GARCH)"],
  // from other routes, fetched only when chosen (portview.ts extraGrouping): LOOK's final issuers / sectors, SEGM's activities
  ["lt_issuer", "", "Look-through: emissor final", "Look-through: final issuer"], ["lt_sector", "", "Look-through: setor (brapi)", "Look-through: sector (brapi)"],
  ["activity", "", "Atividade econômica (fontes de receita)", "Economic activity (revenue sources)"],
];
import "./portfolio2.css";
import { withBar } from "./actbar";
import { portfolioTickerNotice } from "./brapitkr";
import { extraGrouping, lookKpi, type ExtraGrouping } from "./portview";
import { renderScenGrid, scenPages } from "./scengrid";

/** EXPO's notice about held codes brapi v2 sees as renamed / unknown / not covered: one check per panel render. */
const tickerNotices = new WeakMap<View, HTMLElement>();
const tickerNotice = (v: View) => tickerNotices.get(v) ?? (tickerNotices.set(v, portfolioTickerNotice(v)).get(v) as HTMLElement);

const signed = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const brl = (x: number | null | undefined) => (x == null ? "—" : `R$ ${big(x)}`);
const sbrl = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : x < 0 ? "−" : ""}R$ ${big(Math.abs(x))}`);
const REGIME_COLORS: Record<string, string> = { alta: "var(--up)", lateral: "var(--text-muted)", baixa: "var(--warn)", crash: "var(--down)" };
const VOL_COLORS: Record<string, string> = { calm: "var(--up)", transition: "var(--warn)", stress: "var(--down)" };
const PALETTE = [1, 2, 3, 4, 5, 6, 7, 8].map((i) => `var(--series-${i})`);
const NEUTRAL = "var(--text-muted)";

interface Bucket { id: string; pt: string; en: string; mv: number; weight: number; n: number; tickers: string[] }

const kpi = (label: string, value: string, sub?: string, cls = "") => kpiCard(label, value, sub, cls);

/** Horizontal weight bars (one row per bucket). */
function bars(buckets: Bucket[], color: (b: Bucket, i: number) => string, title: string) {
  const mx = Math.max(0.0001, ...buckets.map((b) => b.weight));
  return card(title, null,
    buckets.length ? el("div", { class: "px-bars" }, ...buckets.map((b, i) =>
      el("div", { class: "px-bar", title: `${t(b.pt, b.en)}: ${pct(b.weight, 1)} · ${brl(b.mv)} · ${b.tickers.join(", ")}` },
        el("span", { class: "px-bl" }, el("i", { style: { background: color(b, i) } }), t(b.pt, b.en)),
        el("span", { class: "px-bt" }, el("i", { style: { width: `${(b.weight / mx) * 100}%`, background: color(b, i) } })),
        el("span", { class: "px-bv" }, pct(b.weight, 1)))))
      : el("div", { class: "pf-empty" }, "—"));
}

/** Diverging bars around zero: [{label, value, title}] scaled to the largest |value|. */
function diverging(items: { label: string; value: number | null; text: string; title?: string; onclick?: () => void }[]) {
  const mx = Math.max(1e-12, ...items.map((x) => Math.abs(x.value ?? 0)));
  return el("div", { class: "px-div" }, ...items.map((x) => {
    const w = x.value == null ? 0 : (Math.abs(x.value) / mx) * 50;
    const neg = (x.value ?? 0) < 0;
    return el("div", { class: `px-drow${x.onclick ? " click" : ""}`, title: x.title, onclick: x.onclick },
      el("span", { class: "px-dl" }, x.label),
      el("span", { class: "px-dt" }, el("span", { class: "px-d0" }),
        el("i", { class: neg ? "neg" : "pos", style: { width: `${w}%`, left: neg ? `${50 - w}%` : "50%" } })),
      el("span", { class: `px-dv ${signClass(x.value)}` }, x.text));
  }));
}

const chip = (text: string, color: string, title?: string) =>
  el("span", { class: "px-chip", title, style: { color } }, text);

// ------------------------------------------------------------------ EXPO

register({
  name: "EXPO",
  title: ["Exposição da carteira", "Portfolio exposure"],
  tails: ["FACT"],
  usage: "EXPO [FACT]",
  help: [
    "Exposição das posições atuais do LEDGER (somadas entre contas, no último fechamento; caixa fora; USD convertido pela PTAX) por setor (classificação da B3 via carteira do IBrA; FIIs, ETFs/fundos e BDRs pelas listas da B3/brapi; ações EUA e cripto pelo mercado), classe de ativo, moeda econômica (BDRs contam como USD: o preço acompanha a ação estrangeira e o câmbio) e fator. Beta de cada posição contra o Ibovespa por regressão diária de 1 ano e beta da carteira = Σ peso × beta. Fatores: regressão mensal do excesso de retorno sobre o CDI nos fatores do FACT (mercado, tamanho, valor, momento, baixa volatilidade) para a carteira e para cada posição com ≥ 24 meses — usa o painel do FACT em cache; “Calcular fatores” (ou EXPO FACT) roda o painel (baixa ~100 históricos, 20–60 s na primeira vez). Regime e estado de volatilidade de cada posição: HMM do REGM (10 anos, 4 estados; probabilidade filtrada no último pregão) e estado do VOLS (σ GARCH atual vs percentis 50/85 do próprio histórico) — ajustados na amostra toda. Concentração: índice de Herfindahl e número efetivo de posições 1/HHI. Clique numa posição para abrir o REGM dela.",
    "Exposure of the current LEDGER holdings (summed across accounts, at the last close; cash left out; USD converted at PTAX) by sector (B3's classification via the IBrA portfolio; REITs, ETFs/funds and BDRs from B3/brapi lists; US equities and crypto by market), asset class, economic currency (BDRs count as USD: their price follows the foreign share and the exchange rate) and factor. Each holding's beta to the Ibovespa from a 1-year daily regression; portfolio beta = Σ weight × beta. Factors: monthly regression of excess return over CDI on FACT's factors (market, size, value, momentum, low volatility) for the portfolio and for each holding with ≥ 24 months — uses FACT's cached panel; “Compute factors” (or EXPO FACT) runs the panel (downloads ~100 histories, 20–60 s the first time). Regime and vol state of each holding: REGM's HMM (10 years, 4 states; filtered probability at the last bar) and the VOLS state (current GARCH σ vs the 50th/85th percentiles of its own history) — fitted on the whole sample. Concentration: Herfindahl index and effective number of holdings 1/HHI. Click a holding to open its REGM.",
  ],
  async render(v) {
    const compute = v.ctx.tails.includes("FACT");
    v.tool.replaceChildren(withBar(v, { title: t("Exposição da carteira", "Portfolio Exposure"), cmds: SUITE_CMDS("EXPO") }, suiteTabs(v, "EXPO")));
    const st = staged({ factors: compute ? "FACT" : "", cls: load<string>(CLS_KEY, "sector") },
      (s) => { save(CLS_KEY, s.cls); v.retail(s.factors ? ["FACT"] : []); });
    const asOf = el("span", { class: "pf-nav-v" }, "—");
    const sh = reportShell(v, navigator(t("Navegador de exposição", "Exposure Navigator"), st.apply,
      navSec(t("Definição do relatório", "Report Definition"), ...bookRows(),
        navRow(t("Data-base", "As of"), asOf),
        navRow(t("Fatores", "Factors"), st.seg("factors", [["", t("cache", "cached"), t("Usa o painel do FACT em cache", "Uses FACT's cached panel")],
          ["FACT", t("calcular", "compute"), t("Calcula o painel de fatores do FACT se não estiver em cache (20–60 s)", "Computes FACT's factor panel when not cached (20–60 s)")]]))),
      navSec(t("Classificação", "Classification"), st.select("cls", CLASSES.map(([id, , pt, en]) => [id, t(pt, en)]))),
      navSec(t("Relacionadas", "Related"), el("div", { class: "pf-nav-links" },
        el("button", { class: "btn sm", onclick: () => v.run("FACT"), title: t("Pesquisa de fatores", "Factor research") }, "FACT"),
        el("button", { class: "btn sm", onclick: () => v.run("FRSK"), title: t("Risco fatorial", "Factor risk") }, "FRSK"),
        el("button", { class: "btn sm", onclick: () => v.run("LOOK"), title: t("Look-through: fundos e ETFs abertos até os ativos finais", "Look-through: funds and ETFs opened to the final assets") }, "LOOK"),
        el("button", { class: "btn sm", onclick: () => v.run("SEGM PORT N1"), title: t("Exposição econômica por atividade (fontes de receita)", "Economic exposure by activity (revenue sources)") }, "SEGM"))),
      st.foot));
    sh.into(() => loading(v, t("preços das posições, setores e betas", "holding prices, sectors and betas")));
    let d: any;
    try {
      // exposure tables first; the per-holding HMM + GARCH fits (slow when the caches are cold) come in a second request
      d = await api(`/api/expo?${qs({ factors: compute ? 1 : undefined })}`, { signal: v.signal });
      if (d.empty) return sh.into(() => emptyState(v, "Sem posições — registre operações em LEDGER", "No holdings — record trades in LEDGER", ["LEDGER"]));
      drawExpo(v, sh, d, "pending");
      asOf.textContent = date(d.as_of);
    } catch (e) {
      return sh.into(() => showError(v, e));
    }
    try {
      const full = await api(`/api/expo?${qs({ factors: compute ? 1 : undefined, states: 1 })}`, { signal: v.signal });
      if (!full.empty) drawExpo(v, sh, full, "done");
    } catch (e) {
      if (v.signal.aborted) return;
      drawExpo(v, sh, d, `${t("Regime/vol indisponíveis", "Regime/vol unavailable")}: ${e instanceof Error ? e.message : String(e)}`);
    }
  },
});

type Shell = ReturnType<typeof reportShell>;

/** states: "pending" while the regime/vol request runs, "done" once it is in, else the error text of that request. */
function drawExpo(v: View, sh: Shell, d: any, states: string) {
  const rows: any[] = d.holdings;
  const usd = (d.by_currency as Bucket[]).filter((b) => b.id !== "BRL").reduce((s, b) => s + b.weight, 0);
  const c = d.concentration;
  const fac = d.factors ?? {};
  const fids: string[] = fac.available ? (fac.portfolio?.regressors ?? []) : [];

  const kpis = el("div", { class: "kpis sm" },
    kpi(t("Valor investido", "Invested value"), brl(d.value), `${d.n} ${t("posições", "holdings")}`),
    kpi(t("Beta Ibovespa", "Ibovespa beta"), num(d.beta.portfolio, 2), t(`diário 1A · cobre ${pct(d.beta.coverage, 0)}`, `daily 1Y · covers ${pct(d.beta.coverage, 0)}`)),
    kpi(t("Nº efetivo", "Effective N"), num(c.effective_n, 1), `HHI ${num(c.hhi, 3)}`),
    kpi(t("Maior peso", "Largest weight"), pct(c.top1, 1), t(`top 5: ${pct(c.top5, 0)}`, `top 5: ${pct(c.top5, 0)}`)),
    lookKpi(v),
    kpi(t("Fora do real", "Non-BRL"), pct(usd, 1), t("USD (inclui BDRs) + cripto", "USD (incl. BDRs) + crypto")));

  const cards = el("div", { class: "pf-cards" },
    bars(d.by_sector, (_b, i) => PALETTE[i % PALETTE.length], t("Setor", "Sector")),
    bars(d.by_class, (_b, i) => PALETTE[(i + 1) % PALETTE.length], t("Classe de ativo", "Asset class")),
    bars(d.by_currency, (b) => (b.id === "BRL" ? "var(--series-3)" : b.id === "USD" ? "var(--series-1)" : "var(--series-2)"), t("Moeda (exposição econômica)", "Currency (economic exposure)")),
    d.by_regime.length ? bars(d.by_regime, (b) => REGIME_COLORS[b.id] ?? NEUTRAL, t("Regime HMM (peso)", "HMM regime (weight)")) : null,
    d.by_vol_state.length ? bars(d.by_vol_state, (b) => VOL_COLORS[b.id] ?? NEUTRAL, t("Estado de volatilidade (GARCH)", "Volatility state (GARCH)")) : null);

  // factor card
  let facCard: HTMLElement;
  if (fac.available && fac.portfolio?.coef) {
    const coef = (fac.portfolio.coef as any[]).filter((x) => x.factor !== "ALPHA");
    const alpha = (fac.portfolio.coef as any[]).find((x) => x.factor === "ALPHA");
    const name = (id: string) => { const f = (fac.factors as any[]).find((x) => x.id === id); return f ? t(f.pt, f.en) : id; };
    facCard = card(t("Exposição a fatores (FACT, mensal)", "Factor exposure (FACT, monthly)"), null,
      diverging(coef.map((x) => ({ label: x.factor, value: x.beta, text: num(x.beta, 2),
        title: `${name(x.factor)} · β ${num(x.beta, 3)} · t ${num(x.t, 2)}${Math.abs(x.t ?? 0) < 2 ? t(" (não significativo a 5%)", " (not significant at 5%)") : ""}` }))),
      el("div", { class: "pf-foot2" },
        `α ${signed(alpha?.beta, 1)} ${t("a.a.", "p.a.")} (t ${num(alpha?.t, 1)}) · R² ${num(fac.portfolio.r2, 2)} · ${fac.portfolio.n_months} ${t("meses", "months")} `,
        `(${fac.portfolio.since} – ${fac.portfolio.until}) · ${t("painel", "panel")} ${fac.panel.n} ${t("ações", "stocks")} ${fac.panel.mode} · ${t("calculado em", "computed on")} ${date(fac.computed_at)}`));
  } else {
    const msg = fac.note ? t(fac.note.pt, fac.note.en) : fac.error ? `${t("Fatores indisponíveis", "Factors unavailable")}: ${fac.error}`
      : fac.portfolio?.reason ?? fac.portfolio?.error ?? t("Sem regressão de fatores", "No factor regression");
    facCard = card(t("Exposição a fatores (FACT, mensal)", "Factor exposure (FACT, monthly)"), null,
      el("div", { class: "pf-empty" }, msg),
      !fac.available ? el("button", { class: "btn sm pf-self", onclick: () => v.retail(["FACT"]) }, t("Calcular fatores", "Compute factors")) : null);
  }

  const cols: Col<any>[] = [
    { key: "ticker", label: "Ticker" },
    { key: "weight", label: t("Peso", "Weight"), num: true, fmt: (x) => pct(x, 1) },
    { key: "mv", label: t("Valor", "Value"), num: true, fmt: (x) => brl(x) },
    { key: "sector_pt", label: t("Setor", "Sector"), fmt: (_x, r) => t(r.sector_pt, r.sector_en), raw: (r) => t(r.sector_pt, r.sector_en) },
    { key: "asset_class", label: t("Classe", "Class"), fmt: (x) => t(CLASS_PT[x] ?? x, CLASS_EN[x] ?? x) },
    { key: "ccy", label: t("Moeda", "Ccy"), fmt: (x) => (x === "CRYPTO" ? t("Cripto", "Crypto") : x) },
    { key: "beta", label: "β IBOV", num: true, fmt: (x) => num(x, 2), title: (r) => (r.r2 != null ? `R² ${num(r.r2, 2)} · n ${r.n}` : undefined) },
    { key: "regime_pt", label: t("Regime HMM", "HMM regime"), raw: (r) => r.regime_pt ?? null,
      fmt: (_x, r) => (r.regime ? el("span", {}, chip(t(r.regime_pt, r.regime_en), REGIME_COLORS[r.regime] ?? NEUTRAL), " ", pct(r.regime_prob, 0)) : r.regime_error ? "—" : "—"),
      title: (r) => (r.regime ? t(`Viterbi: ${r.regime_viterbi_pt} desde ${date(r.regime_since)} (${r.regime_days} pregões) · dado de ${date(r.regime_as_of)}`,
                                  `Viterbi: ${r.regime_viterbi_en} since ${date(r.regime_since)} (${r.regime_days} sessions) · data as of ${date(r.regime_as_of)}`) : r.regime_error) },
    { key: "vol_state_pt", label: t("Estado vol", "Vol state"), raw: (r) => r.vol_state_pt ?? null,
      fmt: (_x, r) => (r.vol_state ? chip(t(r.vol_state_pt, r.vol_state_en), VOL_COLORS[r.vol_state] ?? NEUTRAL) : "—"),
      title: (r) => (r.vol_state ? t(`há ${r.vol_spell} pregões · dado de ${date(r.vol_as_of)}`, `for ${r.vol_spell} sessions · data as of ${date(r.vol_as_of)}`) : r.vol_error) },
    { key: "garch_vol", label: t("σ GARCH", "GARCH σ"), num: true, fmt: (x) => (x == null ? "—" : `${num(x, 1)}%`) },
    { key: "vol_pct", label: t("Pctl σ", "σ pctl"), num: true, fmt: (x) => (x == null ? "—" : num(x, 0)),
      headTitle: t("Percentil do σ atual no histórico do próprio ativo", "Percentile of today's σ in the asset's own history") },
    ...fids.map((f): Col<any> => ({ key: `f_${f}`, label: f, num: true, raw: (r) => r.factor?.coef?.[f]?.beta ?? null,
      fmt: (_x, r) => { const cf = r.factor?.coef?.[f]; return cf ? el("span", { class: Math.abs(cf.t ?? 0) >= 2 ? "pf-sig" : "pf-ns" }, num(cf.beta, 2)) : "—"; },
      title: (r) => { const cf = r.factor?.coef?.[f]; return cf ? `t ${num(cf.t, 2)} · R² ${num(r.factor.r2, 2)} · ${r.factor.n_months} ${t("meses", "months")}` : undefined; },
      headTitle: t("Beta mensal ao fator (negrito: |t| ≥ 2)", "Monthly factor beta (bold: |t| ≥ 2)") })),
  ];
  const GRP: Record<string, string> = { weight: t("Posição", "Position"), mv: t("Posição", "Position"), sector_pt: t("Classificação", "Classification"),
    asset_class: t("Classificação", "Classification"), ccy: t("Classificação", "Classification"), beta: t("Risco", "Risk"), regime_pt: t("Risco", "Risk"),
    vol_state_pt: t("Risco", "Risk"), garch_vol: t("Risco", "Risk"), vol_pct: t("Risco", "Risk"), ...Object.fromEntries(fids.map((f) => [`f_${f}`, t("Fatores (β mensal)", "Factors (monthly β)")])) };
  const shown = shownCols("EXPO", cols);
  const tbl = findable(groupHead(table(rows, shown, { sortable: true, onRow: (r) => v.run(`${r.ticker} REGM`) }), shown, (k) => GRP[k] ?? null));

  // Aggregate table (reference 5): Total, then one row per class of the chosen classification, each opening onto
  // its holdings. Portfolio side only (no benchmark weights for exposure).
  const clsId = load<string>(CLS_KEY, "sector");
  const cdef = CLASSES.find((x) => x[0] === clsId) ?? CLASSES[0];
  const buckets: Bucket[] = d[cdef[1]] ?? [];
  const aggRows: any[] = [{ id: "_total", pt: "Total", en: "Total", weight: buckets.reduce((s, b) => s + b.weight, 0), mv: buckets.reduce((s, b) => s + b.mv, 0),
                     n: buckets.reduce((s, b) => s + b.n, 0), tickers: [], _total: true }, ...buckets];
  const WG = t("% Peso", "% Wgt");
  const aggCols: Col<any>[] = [
    { key: "pt", label: t("Classe", "Class"), fmt: (_x, r) => t(r.pt, r.en) },
    { key: "weight", label: "Port", num: true, fmt: (x) => num(x * 100, 2) },
    { key: "mv", label: "R$", num: true, fmt: (x) => big(x) },
    { key: "n", label: t("Posições", "Holdings"), num: true },
  ];
  const byTk = new Map(rows.map((r) => [r.ticker, r]));
  const extra = cdef[1] === "";
  const agg = extra ? extraAgg(v, cdef[0], d.value) : buckets.length ? expandable(groupHead(table(aggRows, aggCols, { rowClass: (r: any) => (r._total ? "risk-total" : "") }), aggCols,
    (k) => (k === "weight" ? [WG] : k === "mv" ? [t("Valor", "Value")] : null)),
    (i) => aggRows[i]._total ? [] : (aggRows[i].tickers as string[]).map((tk) => {
      const h = byTk.get(tk);
      return el("tr", {}, el("td", { class: "pf-cl" }, tk), el("td", { class: "n" }, h ? num(h.weight * 100, 2) : "—"),
        el("td", { class: "n" }, h ? big(h.mv) : "—"), el("td", {}, ""));
    })) : el("div", { class: "pf-empty" }, t("Sem dados para esta classificação (ainda calculando ou indisponível).", "No data for this classification (still computing or unavailable)."));
  if (agg instanceof HTMLTableElement) agg.classList.add("pf-find");

  const notes: string[] = [];
  if (d.fx_note) notes.push(t(d.fx_note, "USD converted at the PTAX closing (sell) rate"));
  if (d.unpriced?.length) notes.push(t(`Sem preço (fora): ${d.unpriced.join(", ")}`, `No price (left out): ${d.unpriced.join(", ")}`));
  if (d.excluded?.length) notes.push(t(`Moeda não suportada (fora): ${d.excluded.join(", ")}`, `Unsupported currency (left out): ${d.excluded.join(", ")}`));
  const errs = Object.entries(d.errors ?? {});
  if (errs.length) notes.push(errs.map(([k, e]) => `${k}: ${e}`).join(" · "));
  if (states === "pending") notes.push(t("Calculando regime (HMM) e estado de vol (GARCH) de cada posição…", "Computing each holding's regime (HMM) and vol state (GARCH)…"));
  else if (states !== "done") notes.push(states);
  else if (d.states_for < d.n) notes.push(t(`Regime/vol calculados para as ${d.states_for} maiores posições.`, `Regime/vol computed for the ${d.states_for} largest holdings.`));

  sh.show(el("div", { class: "pf-page" }, tickerNotice(v),
    card(t(`Exposição agregada — ${t(cdef[2], cdef[3])}`, `Aggregate exposure — ${t(cdef[2], cdef[3])}`), null, agg),
    kpis, cards, facCard,
    card(t("Posições — clique para abrir o REGM", "Holdings — click to open REGM"), null, tbl),
    el("div", { class: "note" },
      t("Pesos sobre o valor investido (sem caixa). Setor: B3 (IBrA) / listas B3 e brapi; BDRs como exposição em USD. Regime (HMM) e estado de vol (GARCH) ajustados em toda a amostra de 10 anos — descrevem o presente, não preveem. ",
        "Weights of the invested value (no cash). Sector: B3 (IBrA) / B3 and brapi lists; BDRs as USD exposure. Regime (HMM) and vol state (GARCH) fitted on the whole 10-year sample — they describe the present, not forecast. "),
      ...notes.map((n) => el("div", {}, n)))));
  v.subtitle(`${brl(d.value)} · β ${num(d.beta.portfolio, 2)} · ${t("N efetivo", "eff. N")} ${num(c.effective_n, 1)}`);
  sh.bar.loaded(cols);
  setExceptions(v, [
    ...(d.unpriced ?? []).map((x: string) => t(`${x}: sem preço — fora`, `${x}: no price — left out`)),
    ...(d.excluded ?? []).map((x: string) => t(`${x}: moeda não suportada — fora`, `${x}: unsupported currency — left out`)),
    ...rows.filter((r) => r.beta == null).map((r) => t(`${r.ticker}: sem beta (histórico insuficiente ou Ibovespa ausente)`, `${r.ticker}: no beta (short history or no Ibovespa)`)),
    ...Object.entries(d.errors ?? {}).map(([k, e]) => `${k}: ${e}`),
  ]);
  v.setExport(() => tableExport("expo", rows, cols));
  v.status({ source: t("LEDGER + preços CHART + B3/brapi + REGM/VOLS", "LEDGER + CHART prices + B3/brapi + REGM/VOLS"),
             base: `${d.as_of} · ${d.seconds}s`, ingested: undefined, badge: "fresh", badgeText: t("calculado", "computed") });
}

/** Aggregate table of a classification EXPO does not compute (look-through, economic activity): "…" until its route
 *  answers, then Total + one row per bucket opening onto its parts; a failing route leaves a short note. */
const extraCache = new WeakMap<View, Map<string, Promise<ExtraGrouping>>>();
function extraAgg(v: View, id: string, value: number): HTMLElement {
  const box = el("div", { class: "pf-empty" }, t("Carregando…", "Loading…"));
  const per = extraCache.get(v) ?? (extraCache.set(v, new Map()).get(v) as Map<string, Promise<ExtraGrouping>>);
  const p = per.get(id) ?? (per.set(id, extraGrouping(id, value)).get(id) as Promise<ExtraGrouping>);
  p.then((g) => {
    if (v.signal.aborted) return;
    if (!g.buckets.length) { box.textContent = t("Sem dados para esta classificação.", "No data for this classification."); return; }
    const rows: any[] = [{ id: "_total", pt: "Total", en: "Total", weight: g.buckets.reduce((s, b) => s + b.weight, 0), mv: null, n: null, _total: true, kids: [] }, ...g.buckets];
    const cols: Col<any>[] = [
      { key: "pt", label: t("Classe", "Class"), fmt: (_x, r) => t(r.pt, r.en || r.pt) },
      { key: "weight", label: "Port", num: true, fmt: (x) => num(x * 100, 2) },
      { key: "mv", label: "R$", num: true, fmt: (x) => (x == null ? "—" : big(x)) },
      { key: "n", label: t("Partes", "Parts"), num: true, fmt: (x) => (x ? String(x) : "") },
    ];
    const tbl = expandable(groupHead(table(rows, cols, { rowClass: (r: any) => (r._total ? "risk-total" : "") }), cols,
      (k) => (k === "weight" ? [t("% Peso", "% Wgt")] : k === "mv" ? [t("Valor", "Value")] : null)),
      (i) => (rows[i].kids as [string, number][]).map(([label, w]) => el("tr", {}, el("td", { class: "pf-cl" }, label),
        el("td", { class: "n" }, num(w * 100, 2)), el("td", { class: "n" }, big(w * value)), el("td", {}, ""))));
    tbl.classList.add("pf-find");
    box.replaceWith(el("div", { class: "pf-scroll" }, tbl), el("div", { class: "pf-foot2" }, g.source, " ", g.note));
  }).catch((e) => {
    per.delete(id);
    if (!v.signal.aborted) box.textContent = `${t("Indisponível", "Unavailable")}: ${e instanceof Error ? e.message : String(e)}`;
  });
  return box;
}

const CLASS_PT: Record<string, string> = { br_eq: "Ações BR", fii: "FII", fund: "ETF/fundo", bdr: "BDR", us_eq: "Ações EUA", crypto: "Cripto", macro: "Macro" };
const CLASS_EN: Record<string, string> = { br_eq: "BR equity", fii: "REIT", fund: "ETF/fund", bdr: "BDR", us_eq: "US equity", crypto: "Crypto", macro: "Macro" };

// ------------------------------------------------------------------ SCEN

const FIDS = ["IBOV", "USD", "DI", "BRENT", "SPX"];
const WINDOWS = ["1Y", "2Y", "3Y"];
const SHOCK_KEY = "pbb.scen.shocks";
const DEFAULT_SHOCKS: Record<string, number> = { IBOV: -10, USD: 8, DI: 150, BRENT: 0, SPX: 0 };

register({
  name: "SCEN",
  title: ["Cenários da carteira", "Portfolio scenarios"],
  tails: [...WINDOWS, "D", "W", ...FIDS.map((f) => `-${f}`), "GRID"],
  usage: "SCEN [1Y|2Y|3Y] [D|W] [-IBOV|-USD|-DI|-BRENT|-SPX] | SCEN GRID",
  help: [
    "Cenários de choque nas posições atuais do LEDGER. Para cada posição, regressão múltipla (MQO com intercepto) dos retornos em reais (USD convertido pela PTAX) nos movimentos dos fatores: Ibovespa, dólar (USDBRL PTAX), DI1 de 1 ano (variação da taxa do vértice de 252 DU da curva DI1 — histórico local do CURVE BR, cerca de 1 ano), Brent e S&P 500, na janela escolhida (padrão 2 anos), semanal (padrão: fechamentos de B3, PTAX, Brent e S&P em horários diferentes enviesam betas diários para zero) ou diária. P&L do cenário = valor × Σ beta × choque (choques em %, DI em pontos-base); posições sem histórico suficiente ficam sem P&L (nunca assumido). Cenários prontos (Risco Brasil, commodities, juros, aversão global, rali) e históricos: os movimentos reais dos fatores em 2008, Joesley Day, greve de 2018, Covid-19, aperto do Fed de 2022 e estresse fiscal de 2024 aplicados aos betas de hoje, ao lado do retorno realizado de cada posição na mesma janela. Linear e estático: sem convexidade, sem mudança de correlação. Retire um fator com -FATOR (ex.: SCEN -DI usa a janela inteira sem o DI).",
    "Shock scenarios on the current LEDGER holdings. For each holding, a multiple regression (OLS with intercept) of its BRL returns (USD converted at PTAX) on the factor moves: Ibovespa, US dollar (USDBRL PTAX), 1-year DI1 (change of the 252-business-day vertex rate of the DI1 curve — CURVE BR's local history, about 1 year), Brent and S&P 500, over the chosen window (default 2 years), weekly (default: B3, PTAX, Brent and S&P close at different times, which biases daily betas toward zero) or daily. Scenario P&L = value × Σ beta × shock (shocks in %, DI in basis points); holdings without enough history get no P&L (never assumed). Presets (Brazil risk, commodities, rates, global risk-off, rally) and historical replays: the factors' actual moves in 2008, Joesley Day, the 2018 strike, Covid-19, the 2022 Fed tightening and the 2024 fiscal stress applied to today's betas, next to each holding's realised return over the same window. Linear and static: no convexity, no correlation change. Drop a factor with -FACTOR (e.g. SCEN -DI uses the full window without DI).",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    if (tails.some((x) => x.toUpperCase() === "GRID")) {  // historical / factor-shock grid by class (scengrid.ts)
      v.tool.replaceChildren(withBar(v, { title: t("Cenários", "Scenario Analysis"), cmds: SUITE_CMDS("SCEN") }, suiteTabs(v, "SCEN")));
      return renderScenGrid(v);
    }
    const window = tails.find((x) => WINDOWS.includes(x)) ?? "2Y";
    const freq = tails.includes("D") ? "D" : "W";
    const off = new Set(FIDS.filter((f) => tails.includes(`-${f}`)));
    const go = (o: { window?: string; freq?: string; off?: Set<string> }) => {
      const w = o.window ?? window, f = o.freq ?? freq, of = o.off ?? off;
      v.retail([...(w !== "2Y" ? [w] : []), ...(f !== "W" ? [f] : []), ...[...of].map((x) => `-${x}`)]);
    };
    v.tool.replaceChildren(withBar(v, { title: t("Cenários", "Scenario Analysis"), cmds: SUITE_CMDS("SCEN") }, suiteTabs(v, "SCEN")));
    const shockHost = el("div", { class: "pf-nav-s" });
    const st = staged({ window, freq, off: FIDS.filter((f) => off.has(f)).join(",") },
      (s) => go({ window: s.window, freq: s.freq, off: new Set(s.off.split(",").filter(Boolean)) }));
    const asOf = el("span", { class: "pf-nav-v" }, "—");
    const facChips = el("div", { class: "chips" }, ...FIDS.map((f) => {
      const b: HTMLElement = el("button", { type: "button", class: `chip ${off.has(f) ? "" : "on"}`, "aria-pressed": String(!off.has(f)),
        title: t("Incluir/retirar o fator do modelo", "Include/drop the factor"),
        onclick: () => {
          const n = new Set(st.val.off.split(",").filter(Boolean));
          n.has(f) ? n.delete(f) : n.add(f);
          st.set("off", FIDS.filter((x) => n.has(x)).join(","));
          b.classList.toggle("on", !n.has(f));
          b.setAttribute("aria-pressed", String(!n.has(f)));
        } }, f);
      return b;
    }));
    const sh = reportShell(v, navigator(t("Navegador de cenários", "Scenario Navigator"), st.apply,
      navSec(t("Definição do relatório", "Report Definition"), ...bookRows(),
        navRow(t("Data-base", "As of"), asOf),
        navRow(t("Janela", "Window"), st.seg("window", WINDOWS.map((w) => [w, w, t("Janela de estimação", "Estimation window")]))),
        navRow(t("Frequência", "Frequency"), st.seg("freq", [["W", t("semanal", "weekly")], ["D", t("diário", "daily")]]))),
      navSec(t("Fatores", "Factors"), facChips),
      st.foot,
      shockHost));
    if (off.size === FIDS.length)
      return sh.into(() => emptyState(v, "Nenhum fator selecionado — inclua ao menos um fator", "No factor selected — include at least one factor", ["SCEN"]));
    sh.into(() => loading(v, t("preços das posições e dos fatores (Ibovespa, PTAX, DI1, Brent, S&P)", "holding and factor prices (Ibovespa, PTAX, DI1, Brent, S&P)")));
    try {
      const d = await api(`/api/scen?${qs({ window, freq, factors: FIDS.filter((f) => !off.has(f)).join(",") })}`, { signal: v.signal });
      if (d.empty) return sh.into(() => emptyState(v, "Sem posições — registre operações em LEDGER", "No holdings — record trades in LEDGER", ["LEDGER"]));
      drawScen(v, sh, shockHost, d);
      sh.main.prepend(scenPages(v, "SHOCK", tails));
      asOf.textContent = date(d.as_of);
    } catch (e) {
      sh.into(() => showError(v, e));
    }
  },
});

function drawScen(v: View, sh: Shell, shockHost: HTMLElement, d: any) {
  const used: string[] = d.used;
  const facs: any[] = d.factors;
  const fname = (id: string) => { const f = facs.find((x) => x.id === id); return f ? t(f.pt, f.en) : id; };
  const unit = (id: string) => (facs.find((x) => x.id === id)?.unit === "bp" ? "bp" : "%");
  const toModel = (id: string, x: number) => (unit(id) === "bp" ? x / 10000 : x / 100);
  const models: any[] = d.models;
  const why = (r: any): string | undefined => (r.reason == null ? undefined : typeof r.reason === "string" ? r.reason : t(r.reason.pt, r.reason.en));
  const shocks: Record<string, number> = { ...DEFAULT_SHOCKS, ...load<Record<string, number>>(SHOCK_KEY, {}) };

  // ---- shock inputs
  const inputs: Record<string, HTMLInputElement> = {};
  shockHost.replaceChildren(el("div", { class: "pf-nav-h" }, t("Choques", "Shocks")),
    ...facs.map((f) => {
      const inp = el("input", { type: "number", step: f.unit === "bp" ? "25" : "1", value: String(shocks[f.id] ?? 0), class: "field num",
        disabled: !used.includes(f.id), oninput: () => recalc() }) as HTMLInputElement;
      inputs[f.id] = inp;
      return el("label", { class: `px-shock${used.includes(f.id) ? "" : " off"}`,
        title: used.includes(f.id) ? `${fname(f.id)} · ${f.source ?? ""}` : (f.error ?? t("fora do modelo", "not in the model")) },
        el("span", { class: "px-sl" }, f.id, el("small", {}, fname(f.id))), inp, el("span", { class: "px-su" }, f.unit));
    }),
    el("div", { class: "px-presets" },
      ...(d.presets as any[]).map((p) => el("button", { class: "chip", title: Object.entries(p.shocks).map(([k, x]) => `${k} ${(x as number) > 0 ? "+" : ""}${x}${unit(k)}`).join(" · "),
        onclick: () => { for (const f of FIDS) inputs[f].value = String(p.shocks[f] ?? 0); recalc(); } }, t(p.pt, p.en))),
      el("button", { class: "chip", onclick: () => { for (const f of FIDS) inputs[f].value = "0"; recalc(); } }, t("Zerar", "Reset"))));
  const cardH = (title: string) => el("div", { class: "card-h" }, el("span", {}, title));

  const total = el("div", { class: "kpis sm" });
  const byHolding = el("section", { class: "card pf-card" });
  const byFactor = el("section", { class: "card pf-card" });

  // ---- beta table (P&L column refreshed by recalc)
  const pnlOf = new Map<string, number | null>();
  const cols: Col<any>[] = [
    { key: "ticker", label: "Ticker" },
    { key: "weight", label: t("Peso", "Weight"), num: true, fmt: (x) => pct(x, 1) },
    ...used.map((f): Col<any> => ({ key: `b_${f}`, label: `β ${f}`, num: true, raw: (r) => r.betas?.[f] ?? null,
      fmt: (_x, r) => (r.betas ? el("span", { class: Math.abs(r.t?.[f] ?? 0) >= 2 ? "pf-sig" : "pf-ns" }, num(r.betas[f], f === "DI" ? 1 : 2)) : "—"),
      title: (r) => (r.betas ? `t ${num(r.t?.[f], 2)} · ${t("erro-padrão", "std. error")} ${num(r.se?.[f], 3)}` : why(r)),
      headTitle: f === "DI" ? t("Retorno por 1,00 de variação da taxa (−2 = −0,02% por bp)", "Return per 1.00 rate change (−2 = −0.02% per bp)")
                            : t("Negrito: |t| ≥ 2", "Bold: |t| ≥ 2") })),
    { key: "r2", label: "R²", num: true, fmt: (x) => num(x, 2) },
    { key: "resid_vol", label: t("Vol resid.", "Resid. vol"), num: true, fmt: (x) => pct(x, 0), headTitle: t("Volatilidade anualizada não explicada pelos fatores", "Annualised volatility the factors leave unexplained") },
    { key: "n", label: "n", num: true, fmt: (x) => num(x, 0), title: (r) => (r.start ? `${date(r.start)} – ${date(r.end)}` : undefined) },
    { key: "pnl", label: t("P&L cenário", "Scenario P&L"), num: true, raw: (r) => pnlOf.get(r.ticker) ?? null,
      fmt: (_x, r) => { const p = pnlOf.get(r.ticker); return p == null ? (why(r) ?? "—") : sbrl(p); }, cls: (_x, r) => signClass(pnlOf.get(r.ticker)) },
  ];
  const tblBox = el("div", { class: "pf-scroll" });

  const recalc = () => {
    const s: Record<string, number> = {};
    for (const f of FIDS) s[f] = parseFloat(inputs[f].value.replace(",", ".")) || 0;
    save(SHOCK_KEY, s);
    let tot = 0, mvMod = 0, mvAll = 0;
    const fac: Record<string, number> = Object.fromEntries(used.map((f) => [f, 0]));
    pnlOf.clear();
    for (const m of models) {
      mvAll += m.mv;
      if (!m.betas) { pnlOf.set(m.ticker, null); continue; }
      let r = 0;
      for (const f of used) { const c = m.betas[f] * toModel(f, s[f]); r += c; fac[f] += c * m.mv; }
      pnlOf.set(m.ticker, r * m.mv);
      tot += r * m.mv;
      mvMod += m.mv;
    }
    total.replaceChildren(
      kpi(t("P&L do cenário", "Scenario P&L"), sbrl(tot), t(`sobre ${brl(mvAll)} investidos`, `on ${brl(mvAll)} invested`), signClass(tot)),
      kpi(t("Retorno da carteira", "Portfolio return"), signed(mvAll ? tot / mvAll : null, 2), t("valor investido total", "total invested value"), signClass(tot)),
      kpi(t("Cobertura do modelo", "Model coverage"), pct(mvAll ? mvMod / mvAll : null, 0), t(`${models.filter((m) => m.betas).length}/${models.length} posições`, `${models.filter((m) => m.betas).length}/${models.length} holdings`)),
      ...used.map((f) => kpi(`β ${f} ${t("carteira", "portf.")}`, num(d.portfolio_beta[f], f === "DI" ? 1 : 2), fname(f))));
    byHolding.replaceChildren(cardH(t("P&L por posição", "P&L by holding")),
      diverging(models.map((m) => ({ label: m.ticker, value: pnlOf.get(m.ticker) ?? null,
        text: pnlOf.get(m.ticker) == null ? "—" : sbrl(pnlOf.get(m.ticker)), title: why(m), onclick: () => v.run(`${m.ticker} BETA`) }))));
    byFactor.replaceChildren(cardH(t("P&L por fator", "P&L by factor")),
      diverging(used.map((f) => ({ label: f, value: fac[f], text: sbrl(fac[f]),
        title: `${fname(f)}: ${s[f] > 0 ? "+" : ""}${s[f]}${unit(f)}` }))));
    const shown = shownCols("SCEN", cols);
    tblBox.replaceChildren(findable(groupHead(table(models, shown, { sortable: true, onRow: (r) => v.run(`${r.ticker} BETA`) }), shown,
      (k) => (k.startsWith("b_") ? t("Betas", "Betas") : ["r2", "resid_vol", "n"].includes(k) ? t("Ajuste", "Fit") : k === "pnl" ? t("Cenário", "Scenario") : null))));
  };

  // ---- historical replays
  const hrows = (d.historical as any[]).map((h) => ({ ...h, label: t(h.pt, h.en) }));
  const mvFmt = (h: any, f: string) => { const x = h.moves[f]; return x == null ? "—" : f === "DI" ? `${x > 0 ? "+" : ""}${num(x * 10000, 0)}bp` : signed(x, 1); };
  const hcols: Col<any>[] = [
    { key: "label", label: t("Cenário", "Scenario"), title: (h) => `${date(h.start)} → ${date(h.end)}` },
    { key: "start", label: t("Janela", "Window"), fmt: (_x, h) => `${date(h.start)} → ${date(h.end)}` },
    ...FIDS.map((f): Col<any> => ({ key: `m_${f}`, label: f, num: true, raw: (h) => h.moves[f] ?? null, fmt: (_x, h) => mvFmt(h, f),
      cls: (_x, h) => signClass(h.moves[f]) })),
    { key: "model_ret", label: t("Modelo %", "Model %"), num: true, fmt: (x) => signed(x, 1), cls: (x) => signClass(x),
      headTitle: t("Movimentos reais dos fatores × betas de hoje (posições modeladas)", "Actual factor moves × today's betas (modelled holdings)"),
      title: (h) => (h.missing_factors.length ? t(`sem dado na janela: ${h.missing_factors.join(", ")}`, `no data in the window: ${h.missing_factors.join(", ")}`) : undefined) },
    { key: "model_pnl", label: t("Modelo R$", "Model R$"), num: true, fmt: (x) => sbrl(x), cls: (x) => signClass(x) },
    { key: "realised_ret", label: t("Realizado %", "Realised %"), num: true, fmt: (x) => signed(x, 1), cls: (x) => signClass(x),
      headTitle: t("Retorno de cada posição na janela, nas quantidades de hoje (só posições com preço na época)", "Each holding's return over the window at today's quantities (only holdings priced then)"),
      title: (h) => t(`${h.realised_n} posições com preço na janela (${pct(h.realised_coverage, 0)} do valor)`, `${h.realised_n} holdings priced in the window (${pct(h.realised_coverage, 0)} of value)`) },
    { key: "realised_pnl", label: t("Realizado R$", "Realised R$"), num: true, fmt: (x) => sbrl(x), cls: (x) => signClass(x) },
  ];
  const htbl = groupHead(table(hrows, hcols, { onRow: (h) => {
    for (const f of FIDS) {
      const x = h.moves[f];
      inputs[f].value = x == null ? "0" : String(Math.round(f === "DI" ? x * 10000 : x * 1000) / (f === "DI" ? 1 : 10));
    }
    recalc();
  } }), hcols, (k) => (k.startsWith("m_") ? t("Movimento dos fatores", "Factor moves") : k.startsWith("model") ? t("Modelo (betas de hoje)", "Model (today's betas)")
    : k.startsWith("realised") ? t("Realizado", "Realised") : null));

  const notes: string[] = (d.notes ?? []).map((n: any) => (typeof n === "string" ? n : t(n.pt, n.en)));
  for (const f of facs) if (f.requested && !f.used && f.error) notes.push(`${f.id}: ${f.error}`);
  if (d.fx_note) notes.push(t(d.fx_note, "USD converted at the PTAX closing (sell) rate"));
  if (d.unpriced?.length) notes.push(t(`Sem preço (fora): ${d.unpriced.join(", ")}`, `No price (left out): ${d.unpriced.join(", ")}`));
  if (d.excluded?.length) notes.push(t(`Moeda não suportada (fora): ${d.excluded.join(", ")}`, `Unsupported currency (left out): ${d.excluded.join(", ")}`));

  sh.show(el("div", { class: "pf-page" },
    total, el("div", { class: "pf-cards two" }, byHolding, byFactor),
    card(t(`Betas (${d.freq === "W" ? "semanais" : "diários"}, ${d.window}) — clique para abrir o BETA`, `Betas (${d.freq === "W" ? "weekly" : "daily"}, ${d.window}) — click to open BETA`), null, tblBox),
    card(t("Cenários históricos — clique para carregar os movimentos nos choques", "Historical scenarios — click to load the moves into the shocks"), null, htbl),
    el("div", { class: "note" },
      t("Modelo linear e estático: P&L = valor × Σ β × choque, sem intercepto, sem convexidade (opções), sem mudança de correlação. Betas estimados no passado; R² baixo = fatores explicam pouco do ativo. Fontes: ",
        "Linear, static model: P&L = value × Σ β × shock, no intercept, no convexity (options), no correlation change. Betas estimated on the past; low R² = the factors explain little of the asset. Sources: "),
      facs.filter((f) => f.source).map((f) => `${f.id} ${f.source}`).join(" · "),
      ...notes.map((n) => el("div", {}, n)))));
  recalc();
  v.subtitle(`${used.join(" · ")} · ${d.window} ${d.freq}`);
  sh.bar.loaded(cols);
  setExceptions(v, [
    ...models.filter((m) => !m.betas).map((m) => `${m.ticker}: ${why(m) ?? t("sem modelo", "no model")}`),
    ...facs.filter((f) => f.requested && !f.used && f.error).map((f) => `${f.id}: ${f.error}`),
    ...(d.unpriced ?? []).map((x: string) => t(`${x}: sem preço — fora`, `${x}: no price — left out`)),
    ...(d.excluded ?? []).map((x: string) => t(`${x}: moeda não suportada — fora`, `${x}: unsupported currency — left out`)),
  ]);
  v.setExport(() => tableExport("scen_betas", models, cols));
  v.status({ source: t("LEDGER + Ibovespa/PTAX/DI1/Brent/S&P", "LEDGER + Ibovespa/PTAX/DI1/Brent/S&P"), base: `${d.as_of} · ${d.seconds}s`,
             badge: "fresh", badgeText: t("calculado", "computed") });
}
