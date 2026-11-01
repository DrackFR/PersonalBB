// EXPO: exposure of the LEDGER portfolio by sector, asset class, currency, factor and regime / vol state (worker
// exposure.py). SCEN: scenario shocks (Ibovespa, USDBRL, DI 1y, Brent, S&P 500) through per-holding OLS betas, presets
// and historical replays (worker scenarios.py). Bars and tables only (no chart library); modern theme tokens.
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, table, tableExport, type Col } from "../ui";
import "./portfolio2.css";

const signed = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const brl = (x: number | null | undefined) => (x == null ? "—" : `R$ ${big(x)}`);
const sbrl = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : x < 0 ? "−" : ""}R$ ${big(Math.abs(x))}`);
const REGIME_COLORS: Record<string, string> = { alta: "#22c55e", lateral: "#8b8b93", baixa: "#ff8a1f", crash: "#ef4444" };
const VOL_COLORS: Record<string, string> = { calm: "#22c55e", transition: "#f59e0b", stress: "#ef4444" };
const PALETTE = ["#ff8a1f", "#60a5fa", "#a78bfa", "#34d399", "#f472b6", "#facc15", "#22d3ee", "#fb7185", "#a3e635", "#94a3b8"];

interface Bucket { id: string; pt: string; en: string; mv: number; weight: number; n: number; tickers: string[] }

const kpi = (label: string, value: string, sub?: string, cls = "") =>
  el("div", { class: "px-kpi" }, el("div", { class: "px-kl" }, label), el("div", { class: `px-kv ${cls}` }, value), sub ? el("div", { class: "px-ks" }, sub) : null);

/** Horizontal weight bars (one row per bucket). */
function bars(buckets: Bucket[], color: (b: Bucket, i: number) => string, title: string) {
  const mx = Math.max(0.0001, ...buckets.map((b) => b.weight));
  return el("div", { class: "px-card" }, el("h4", {}, title),
    buckets.length ? el("div", { class: "px-bars" }, ...buckets.map((b, i) =>
      el("div", { class: "px-bar", title: `${t(b.pt, b.en)}: ${pct(b.weight, 1)} · ${brl(b.mv)} · ${b.tickers.join(", ")}` },
        el("span", { class: "px-bl" }, el("i", { style: { background: color(b, i) } }), t(b.pt, b.en)),
        el("span", { class: "px-bt" }, el("i", { style: { width: `${(b.weight / mx) * 100}%`, background: color(b, i) } })),
        el("span", { class: "px-bv" }, pct(b.weight, 1)))))
      : el("div", { class: "px-empty" }, "—"));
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
  el("span", { class: "px-chip", title, style: { color, borderColor: color, background: `color-mix(in srgb, ${color} 14%, transparent)` } }, text);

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
    v.tool.replaceChildren(
      el("button", { class: `chip ${compute ? "on" : ""}`, onclick: () => v.retail(compute ? [] : ["FACT"]),
                     title: t("Calcula o painel de fatores do FACT se não estiver em cache (20–60 s)", "Computes FACT's factor panel when not cached (20–60 s)") },
        t("Calcular fatores", "Compute factors")),
      el("span", { style: { width: "6px" } }),
      ...["SCEN", "RISK", "FACT", "PORT", "LEDGER"].map((f) => el("button", { class: "chip", onclick: () => v.run(f) }, f)));
    loading(v, t("preços das posições, setores e betas", "holding prices, sectors and betas"));
    let d: any;
    try {
      // exposure tables first; the per-holding HMM + GARCH fits (slow when the caches are cold) come in a second request
      d = await api(`/api/expo?${qs({ factors: compute ? 1 : undefined })}`, { signal: v.signal });
      if (d.empty) return emptyState(v, "Sem posições — registre operações em LEDGER", "No holdings — record trades in LEDGER", ["LEDGER"]);
      drawExpo(v, d, "pending");
    } catch (e) {
      return showError(v, e);
    }
    try {
      const full = await api(`/api/expo?${qs({ factors: compute ? 1 : undefined, states: 1 })}`, { signal: v.signal });
      if (!full.empty) drawExpo(v, full, "done");
    } catch (e) {
      if (v.signal.aborted) return;
      drawExpo(v, d, `${t("Regime/vol indisponíveis", "Regime/vol unavailable")}: ${e instanceof Error ? e.message : String(e)}`);
    }
  },
});

/** states: "pending" while the regime/vol request runs, "done" once it is in, else the error text of that request. */
function drawExpo(v: View, d: any, states: string) {
  const rows: any[] = d.holdings;
  const usd = (d.by_currency as Bucket[]).filter((b) => b.id !== "BRL").reduce((s, b) => s + b.weight, 0);
  const c = d.concentration;
  const fac = d.factors ?? {};
  const fids: string[] = fac.available ? (fac.portfolio?.regressors ?? []) : [];

  const head = el("div", { class: "px-kpis" },
    kpi(t("Valor investido", "Invested value"), brl(d.value), `${d.n} ${t("posições", "holdings")}`),
    kpi(t("Beta Ibovespa", "Ibovespa beta"), num(d.beta.portfolio, 2), t(`diário 1A · cobre ${pct(d.beta.coverage, 0)}`, `daily 1Y · covers ${pct(d.beta.coverage, 0)}`)),
    kpi(t("Nº efetivo", "Effective N"), num(c.effective_n, 1), `HHI ${num(c.hhi, 3)}`),
    kpi(t("Maior peso", "Largest weight"), pct(c.top1, 1), t(`top 5: ${pct(c.top5, 0)}`, `top 5: ${pct(c.top5, 0)}`)),
    kpi(t("Fora do real", "Non-BRL"), pct(usd, 1), t("USD (inclui BDRs) + cripto", "USD (incl. BDRs) + crypto")));

  const cards = el("div", { class: "px-cards" },
    bars(d.by_sector, (_b, i) => PALETTE[i % PALETTE.length], t("Setor", "Sector")),
    bars(d.by_class, (_b, i) => PALETTE[(i + 1) % PALETTE.length], t("Classe de ativo", "Asset class")),
    bars(d.by_currency, (b) => (b.id === "BRL" ? "#22c55e" : b.id === "USD" ? "#60a5fa" : "#f59e0b"), t("Moeda (exposição econômica)", "Currency (economic exposure)")),
    d.by_regime.length ? bars(d.by_regime, (b) => REGIME_COLORS[b.id] ?? "#8b8b93", t("Regime HMM (peso)", "HMM regime (weight)")) : null,
    d.by_vol_state.length ? bars(d.by_vol_state, (b) => VOL_COLORS[b.id] ?? "#8b8b93", t("Estado de volatilidade (GARCH)", "Volatility state (GARCH)")) : null);

  // factor card
  let facCard: HTMLElement;
  if (fac.available && fac.portfolio?.coef) {
    const coef = (fac.portfolio.coef as any[]).filter((x) => x.factor !== "ALPHA");
    const alpha = (fac.portfolio.coef as any[]).find((x) => x.factor === "ALPHA");
    const name = (id: string) => { const f = (fac.factors as any[]).find((x) => x.id === id); return f ? t(f.pt, f.en) : id; };
    facCard = el("div", { class: "px-card px-wide" },
      el("h4", {}, t("Exposição a fatores (FACT, mensal)", "Factor exposure (FACT, monthly)")),
      diverging(coef.map((x) => ({ label: x.factor, value: x.beta, text: num(x.beta, 2),
        title: `${name(x.factor)} · β ${num(x.beta, 3)} · t ${num(x.t, 2)}${Math.abs(x.t ?? 0) < 2 ? t(" (não significativo a 5%)", " (not significant at 5%)") : ""}` }))),
      el("div", { class: "px-foot" },
        `α ${signed(alpha?.beta, 1)} ${t("a.a.", "p.a.")} (t ${num(alpha?.t, 1)}) · R² ${num(fac.portfolio.r2, 2)} · ${fac.portfolio.n_months} ${t("meses", "months")} `,
        `(${fac.portfolio.since} – ${fac.portfolio.until}) · ${t("painel", "panel")} ${fac.panel.n} ${t("ações", "stocks")} ${fac.panel.mode} · ${t("calculado em", "computed on")} ${date(fac.computed_at)}`));
  } else {
    const msg = fac.note ? t(fac.note.pt, fac.note.en) : fac.error ? `${t("Fatores indisponíveis", "Factors unavailable")}: ${fac.error}`
      : fac.portfolio?.reason ?? fac.portfolio?.error ?? t("Sem regressão de fatores", "No factor regression");
    facCard = el("div", { class: "px-card px-wide" }, el("h4", {}, t("Exposição a fatores (FACT, mensal)", "Factor exposure (FACT, monthly)")),
      el("div", { class: "px-empty" }, msg),
      !fac.available ? el("button", { class: "chip", onclick: () => v.retail(["FACT"]) }, t("Calcular fatores", "Compute factors")) : null);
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
      fmt: (_x, r) => (r.regime ? el("span", {}, chip(t(r.regime_pt, r.regime_en), REGIME_COLORS[r.regime] ?? "#8b8b93"), " ", pct(r.regime_prob, 0)) : r.regime_error ? "—" : "—"),
      title: (r) => (r.regime ? t(`Viterbi: ${r.regime_viterbi_pt} desde ${date(r.regime_since)} (${r.regime_days} pregões) · dado de ${date(r.regime_as_of)}`,
                                  `Viterbi: ${r.regime_viterbi_en} since ${date(r.regime_since)} (${r.regime_days} sessions) · data as of ${date(r.regime_as_of)}`) : r.regime_error) },
    { key: "vol_state_pt", label: t("Estado vol", "Vol state"), raw: (r) => r.vol_state_pt ?? null,
      fmt: (_x, r) => (r.vol_state ? chip(t(r.vol_state_pt, r.vol_state_en), VOL_COLORS[r.vol_state]) : "—"),
      title: (r) => (r.vol_state ? t(`há ${r.vol_spell} pregões · dado de ${date(r.vol_as_of)}`, `for ${r.vol_spell} sessions · data as of ${date(r.vol_as_of)}`) : r.vol_error) },
    { key: "garch_vol", label: t("σ GARCH", "GARCH σ"), num: true, fmt: (x) => (x == null ? "—" : `${num(x, 1)}%`) },
    { key: "vol_pct", label: t("Pctl σ", "σ pctl"), num: true, fmt: (x) => (x == null ? "—" : num(x, 0)),
      headTitle: t("Percentil do σ atual no histórico do próprio ativo", "Percentile of today's σ in the asset's own history") },
    ...fids.map((f): Col<any> => ({ key: `f_${f}`, label: f, num: true, raw: (r) => r.factor?.coef?.[f]?.beta ?? null,
      fmt: (_x, r) => { const cf = r.factor?.coef?.[f]; return cf ? el("span", { class: Math.abs(cf.t ?? 0) >= 2 ? "px-sig" : "px-ns" }, num(cf.beta, 2)) : "—"; },
      title: (r) => { const cf = r.factor?.coef?.[f]; return cf ? `t ${num(cf.t, 2)} · R² ${num(r.factor.r2, 2)} · ${r.factor.n_months} ${t("meses", "months")}` : undefined; },
      headTitle: t("Beta mensal ao fator (negrito: |t| ≥ 2)", "Monthly factor beta (bold: |t| ≥ 2)") })),
  ];
  const tbl = table(rows, cols, { sortable: true, onRow: (r) => v.run(`${r.ticker} REGM`) });

  const notes: string[] = [];
  if (d.fx_note) notes.push(t(d.fx_note, "USD converted at the PTAX closing (sell) rate"));
  if (d.unpriced?.length) notes.push(t(`Sem preço (fora): ${d.unpriced.join(", ")}`, `No price (left out): ${d.unpriced.join(", ")}`));
  if (d.excluded?.length) notes.push(t(`Moeda não suportada (fora): ${d.excluded.join(", ")}`, `Unsupported currency (left out): ${d.excluded.join(", ")}`));
  const errs = Object.entries(d.errors ?? {});
  if (errs.length) notes.push(errs.map(([k, e]) => `${k}: ${e}`).join(" · "));
  if (states === "pending") notes.push(t("Calculando regime (HMM) e estado de vol (GARCH) de cada posição…", "Computing each holding's regime (HMM) and vol state (GARCH)…"));
  else if (states !== "done") notes.push(states);
  else if (d.states_for < d.n) notes.push(t(`Regime/vol calculados para as ${d.states_for} maiores posições.`, `Regime/vol computed for the ${d.states_for} largest holdings.`));

  fill(v.body, el("div", { class: "px-root" },
    head, cards, facCard,
    el("div", { class: "sect" }, t("Posições — clique para abrir o REGM", "Holdings — click to open REGM")), tbl,
    el("div", { class: "note" },
      t("Pesos sobre o valor investido (sem caixa). Setor: B3 (IBrA) / listas B3 e brapi; BDRs como exposição em USD. Regime (HMM) e estado de vol (GARCH) ajustados em toda a amostra de 10 anos — descrevem o presente, não preveem. ",
        "Weights of the invested value (no cash). Sector: B3 (IBrA) / B3 and brapi lists; BDRs as USD exposure. Regime (HMM) and vol state (GARCH) fitted on the whole 10-year sample — they describe the present, not forecast. "),
      ...notes.map((n) => el("div", {}, n)))));
  v.subtitle(`${brl(d.value)} · β ${num(d.beta.portfolio, 2)} · ${t("N efetivo", "eff. N")} ${num(c.effective_n, 1)}`);
  v.setExport(() => tableExport("expo", rows, cols));
  v.status({ source: t("LEDGER + preços CHART + B3/brapi + REGM/VOLS", "LEDGER + CHART prices + B3/brapi + REGM/VOLS"),
             base: `${d.as_of} · ${d.seconds}s`, ingested: undefined, badge: "fresh", badgeText: t("calculado", "computed") });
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
  tails: [...WINDOWS, "D", "W", ...FIDS.map((f) => `-${f}`)],
  usage: "SCEN [1Y|2Y|3Y] [D|W] [-IBOV|-USD|-DI|-BRENT|-SPX]",
  help: [
    "Cenários de choque nas posições atuais do LEDGER. Para cada posição, regressão múltipla (MQO com intercepto) dos retornos em reais (USD convertido pela PTAX) nos movimentos dos fatores: Ibovespa, dólar (USDBRL PTAX), DI1 de 1 ano (variação da taxa do vértice de 252 DU da curva DI1 — histórico local do CURVE BR, cerca de 1 ano), Brent e S&P 500, na janela escolhida (padrão 2 anos), semanal (padrão: fechamentos de B3, PTAX, Brent e S&P em horários diferentes enviesam betas diários para zero) ou diária. P&L do cenário = valor × Σ beta × choque (choques em %, DI em pontos-base); posições sem histórico suficiente ficam sem P&L (nunca assumido). Cenários prontos (Risco Brasil, commodities, juros, aversão global, rali) e históricos: os movimentos reais dos fatores em 2008, Joesley Day, greve de 2018, Covid-19, aperto do Fed de 2022 e estresse fiscal de 2024 aplicados aos betas de hoje, ao lado do retorno realizado de cada posição na mesma janela. Linear e estático: sem convexidade, sem mudança de correlação. Retire um fator com -FATOR (ex.: SCEN -DI usa a janela inteira sem o DI).",
    "Shock scenarios on the current LEDGER holdings. For each holding, a multiple regression (OLS with intercept) of its BRL returns (USD converted at PTAX) on the factor moves: Ibovespa, US dollar (USDBRL PTAX), 1-year DI1 (change of the 252-business-day vertex rate of the DI1 curve — CURVE BR's local history, about 1 year), Brent and S&P 500, over the chosen window (default 2 years), weekly (default: B3, PTAX, Brent and S&P close at different times, which biases daily betas toward zero) or daily. Scenario P&L = value × Σ beta × shock (shocks in %, DI in basis points); holdings without enough history get no P&L (never assumed). Presets (Brazil risk, commodities, rates, global risk-off, rally) and historical replays: the factors' actual moves in 2008, Joesley Day, the 2018 strike, Covid-19, the 2022 Fed tightening and the 2024 fiscal stress applied to today's betas, next to each holding's realised return over the same window. Linear and static: no convexity, no correlation change. Drop a factor with -FACTOR (e.g. SCEN -DI uses the full window without DI).",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const window = tails.find((x) => WINDOWS.includes(x)) ?? "2Y";
    const freq = tails.includes("D") ? "D" : "W";
    const off = new Set(FIDS.filter((f) => tails.includes(`-${f}`)));
    const go = (o: { window?: string; freq?: string; off?: Set<string> }) => {
      const w = o.window ?? window, f = o.freq ?? freq, of = o.off ?? off;
      v.retail([...(w !== "2Y" ? [w] : []), ...(f !== "W" ? [f] : []), ...[...of].map((x) => `-${x}`)]);
    };
    v.tool.replaceChildren(
      ...WINDOWS.map((w) => el("button", { class: `chip ${w === window ? "on" : ""}`, onclick: () => go({ window: w }), title: t("Janela de estimação", "Estimation window") }, w)),
      el("span", { style: { width: "6px" } }),
      ...[["W", t("semanal", "weekly")], ["D", t("diário", "daily")]].map(([f, lab]) =>
        el("button", { class: `chip ${f === freq ? "on" : ""}`, onclick: () => go({ freq: f }) }, lab)),
      el("span", { style: { width: "6px" } }),
      ...FIDS.map((f) => el("button", { class: `chip ${off.has(f) ? "" : "on"}`, title: t("Incluir/retirar o fator do modelo", "Include/drop the factor"),
        onclick: () => { const n = new Set(off); n.has(f) ? n.delete(f) : n.add(f); go({ off: n }); } }, f)),
      el("span", { style: { width: "6px" } }),
      ...["EXPO", "RISK"].map((f) => el("button", { class: "chip", onclick: () => v.run(f) }, f)));
    if (off.size === FIDS.length)
      return emptyState(v, "Nenhum fator selecionado — inclua ao menos um fator", "No factor selected — include at least one factor", ["SCEN"]);
    loading(v, t("preços das posições e dos fatores (Ibovespa, PTAX, DI1, Brent, S&P)", "holding and factor prices (Ibovespa, PTAX, DI1, Brent, S&P)"));
    try {
      const d = await api(`/api/scen?${qs({ window, freq, factors: FIDS.filter((f) => !off.has(f)).join(",") })}`, { signal: v.signal });
      if (d.empty) return emptyState(v, "Sem posições — registre operações em LEDGER", "No holdings — record trades in LEDGER", ["LEDGER"]);
      drawScen(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

function drawScen(v: View, d: any) {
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
  const shockBox = el("div", { class: "px-card px-shocks" }, el("h4", {}, t("Choques", "Shocks")),
    ...facs.map((f) => {
      const inp = el("input", { type: "number", step: f.unit === "bp" ? "25" : "1", value: String(shocks[f.id] ?? 0), class: "px-in",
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

  const total = el("div", { class: "px-kpis" });
  const byHolding = el("div", { class: "px-card" });
  const byFactor = el("div", { class: "px-card" });

  // ---- beta table (P&L column refreshed by recalc)
  const pnlOf = new Map<string, number | null>();
  const cols: Col<any>[] = [
    { key: "ticker", label: "Ticker" },
    { key: "weight", label: t("Peso", "Weight"), num: true, fmt: (x) => pct(x, 1) },
    ...used.map((f): Col<any> => ({ key: `b_${f}`, label: `β ${f}`, num: true, raw: (r) => r.betas?.[f] ?? null,
      fmt: (_x, r) => (r.betas ? el("span", { class: Math.abs(r.t?.[f] ?? 0) >= 2 ? "px-sig" : "px-ns" }, num(r.betas[f], f === "DI" ? 1 : 2)) : "—"),
      title: (r) => (r.betas ? `t ${num(r.t?.[f], 2)} · ${t("erro-padrão", "std. error")} ${num(r.se?.[f], 3)}` : why(r)),
      headTitle: f === "DI" ? t("Retorno por 1,00 de variação da taxa (−2 = −0,02% por bp)", "Return per 1.00 rate change (−2 = −0.02% per bp)")
                            : t("Negrito: |t| ≥ 2", "Bold: |t| ≥ 2") })),
    { key: "r2", label: "R²", num: true, fmt: (x) => num(x, 2) },
    { key: "resid_vol", label: t("Vol resid.", "Resid. vol"), num: true, fmt: (x) => pct(x, 0), headTitle: t("Volatilidade anualizada não explicada pelos fatores", "Annualised volatility the factors leave unexplained") },
    { key: "n", label: "n", num: true, fmt: (x) => num(x, 0), title: (r) => (r.start ? `${date(r.start)} – ${date(r.end)}` : undefined) },
    { key: "pnl", label: t("P&L cenário", "Scenario P&L"), num: true, raw: (r) => pnlOf.get(r.ticker) ?? null,
      fmt: (_x, r) => { const p = pnlOf.get(r.ticker); return p == null ? (why(r) ?? "—") : sbrl(p); }, cls: (_x, r) => signClass(pnlOf.get(r.ticker)) },
  ];
  const tblBox = el("div", {});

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
    byHolding.replaceChildren(el("h4", {}, t("P&L por posição", "P&L by holding")),
      diverging(models.map((m) => ({ label: m.ticker, value: pnlOf.get(m.ticker) ?? null,
        text: pnlOf.get(m.ticker) == null ? "—" : sbrl(pnlOf.get(m.ticker)), title: why(m), onclick: () => v.run(`${m.ticker} BETA`) }))));
    byFactor.replaceChildren(el("h4", {}, t("P&L por fator", "P&L by factor")),
      diverging(used.map((f) => ({ label: f, value: fac[f], text: sbrl(fac[f]),
        title: `${fname(f)}: ${s[f] > 0 ? "+" : ""}${s[f]}${unit(f)}` }))));
    tblBox.replaceChildren(table(models, cols, { sortable: true, onRow: (r) => v.run(`${r.ticker} BETA`) }));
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
  const htbl = table(hrows, hcols, { onRow: (h) => {
    for (const f of FIDS) {
      const x = h.moves[f];
      inputs[f].value = x == null ? "0" : String(Math.round(f === "DI" ? x * 10000 : x * 1000) / (f === "DI" ? 1 : 10));
    }
    recalc();
  } });

  const notes: string[] = (d.notes ?? []).map((n: any) => (typeof n === "string" ? n : t(n.pt, n.en)));
  for (const f of facs) if (f.requested && !f.used && f.error) notes.push(`${f.id}: ${f.error}`);
  if (d.fx_note) notes.push(t(d.fx_note, "USD converted at the PTAX closing (sell) rate"));
  if (d.unpriced?.length) notes.push(t(`Sem preço (fora): ${d.unpriced.join(", ")}`, `No price (left out): ${d.unpriced.join(", ")}`));
  if (d.excluded?.length) notes.push(t(`Moeda não suportada (fora): ${d.excluded.join(", ")}`, `Unsupported currency (left out): ${d.excluded.join(", ")}`));

  fill(v.body, el("div", { class: "px-root" },
    el("div", { class: "px-scen-top" }, shockBox, el("div", { class: "px-scen-res" }, total, el("div", { class: "px-cards px-two" }, byHolding, byFactor))),
    el("div", { class: "sect" }, t(`Betas (${d.freq === "W" ? "semanais" : "diários"}, ${d.window}) — clique para abrir o BETA`, `Betas (${d.freq === "W" ? "weekly" : "daily"}, ${d.window}) — click to open BETA`)),
    tblBox,
    el("div", { class: "sect" }, t("Cenários históricos — clique para carregar os movimentos nos choques", "Historical scenarios — click to load the moves into the shocks")),
    htbl,
    el("div", { class: "note" },
      t("Modelo linear e estático: P&L = valor × Σ β × choque, sem intercepto, sem convexidade (opções), sem mudança de correlação. Betas estimados no passado; R² baixo = fatores explicam pouco do ativo. Fontes: ",
        "Linear, static model: P&L = value × Σ β × shock, no intercept, no convexity (options), no correlation change. Betas estimated on the past; low R² = the factors explain little of the asset. Sources: "),
      facs.filter((f) => f.source).map((f) => `${f.id} ${f.source}`).join(" · "),
      ...notes.map((n) => el("div", {}, n)))));
  recalc();
  v.subtitle(`${used.join(" · ")} · ${d.window} ${d.freq}`);
  v.setExport(() => tableExport("scen_betas", models, cols));
  v.status({ source: t("LEDGER + Ibovespa/PTAX/DI1/Brent/S&P", "LEDGER + Ibovespa/PTAX/DI1/Brent/S&P"), base: `${d.as_of} · ${d.seconds}s`,
             badge: "fresh", badgeText: t("calculado", "computed") });
}
