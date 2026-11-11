// NOWC (worker: nowcast.py): nowcast of the IBC-Br month-on-month change from earlier monthly indicators — one-factor
// bridge with a ragged edge — with each indicator's contribution, the quarter (and GDP) it implies and the
// pseudo out-of-sample track record. TERMP (worker: termprem.py, sources/nyfed.py): the NY Fed ACM Treasury term
// premium, Brazil's ex-ante real rate (1-year pré − Focus IPCA 12 months ahead) and a Taylor rule vs the Selic.
import "./altdata.css";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { PALETTE, card, gap, kpi, lineChart, note, signedNum, sourceLine } from "./altdata";
import { seg } from "./macrokit";

const month = (m: string | null | undefined) => (m ? `${m.slice(5, 7)}/${m.slice(0, 4)}` : "—");
const pp = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, d)}%`);
const bp = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, 0)} bp`);

/** Horizontal contribution bars around zero, with the total underneath. */
function bars(items: { name: string; value: number; title?: string }[], total: { name: string; value: number }) {
  const max = Math.max(...items.map((i) => Math.abs(i.value)), Math.abs(total.value), 1e-9);
  const row = (name: string, value: number, cls = "", title?: string) =>
    el("div", { class: `alt-bar-row ${cls}`, title },
      el("span", { class: "alt-bar-name" }, name),
      el("span", { class: "alt-bar-track" },
        el("span", { class: `alt-bar ${value >= 0 ? "up" : "down"}`, style: { width: `${(Math.abs(value) / max) * 100}%` } })),
      el("span", { class: `alt-bar-val ${signClass(value)}` }, pp(value, 2)));
  return el("div", { class: "alt-bars" }, ...items.map((i) => row(i.name, i.value, "", i.title)), row(total.name, total.value, "total"));
}

// ------------------------------------------------------------------ NOWC

register({
  name: "NOWC",
  aliases: ["NOWCAST"],
  title: ["Nowcast do IBC-Br", "IBC-Br nowcast"],
  usage: "NOWC",
  examples: ["NOWC"],
  help: [
    "Nowcast da variação mensal do IBC-Br dessazonalizado (prévia mensal do PIB) a partir de indicadores que saem antes: produção industrial, varejo, fluxo de veículos pesados (ABCR), emprego formal (CAGED), carga de energia (ONS) e exportações em volume (Comex Stat). Modelo de um fator: dessazonaliza as séries sem ajuste (decomposição clássica), padroniza as variações mensais, extrai o 1º componente principal e faz a regressão-ponte IBC-Br m/m = a + b·fator + c·mês anterior. Com borda irregular (nem todo indicador saiu), o fator usa só os disponíveis. Mostra a contribuição de cada indicador (somam o nowcast), a banda de ±1,96 desvio dos resíduos (subestima a incerteza), o trimestre implícito, o PIB trimestral pela ponte com o IBC-Br e o histórico fora da amostra (últimos 36 meses, reestimado mês a mês com dados revisados) contra um AR(1).",
    "Nowcast of the seasonally adjusted IBC-Br (monthly GDP proxy) month-on-month change from indicators released earlier: industrial production, retail, heavy-vehicle traffic (ABCR), formal employment (CAGED), electric load (ONS) and export volume (Comex Stat). One-factor model: unadjusted series are seasonally adjusted (classical decomposition), monthly changes standardised, the first principal component extracted and bridged: IBC-Br m/m = a + b·factor + c·previous month. With a ragged edge (not every indicator out yet) the factor uses the available ones only. Shows each indicator's contribution (they add up to the nowcast), a ±1.96 residual-sd band (understates the uncertainty), the implied quarter, quarterly GDP through its bridge with the IBC-Br, and the out-of-sample record (last 36 months, re-estimated each month on revised data) against an AR(1).",
  ],
  async render(v) {
    v.tool.replaceChildren(el("span", { class: "alt-lbl" }, t("IBC-Br m/m · modelo de um fator", "IBC-Br m/m · one-factor model")));
    loading(v, t("indicadores mensais (BCB, ONS, Comex Stat)", "monthly indicators (BCB, ONS, Comex Stat)"));
    let d: any;
    try {
      d = await api("/api/nowcast", { signal: v.signal, timeoutMs: 120_000 });
    } catch (e) {
      return showError(v, e);
    }
    const label = (id: string) => (d.labels[id] ? t(d.labels[id][0], d.labels[id][1]) : id);
    const q = d.quarter;
    const ncCards = (d.nowcasts as any[]).map((n) => card(
      `${t("Contribuições", "Contributions")} · ${month(n.month)} · ${t("cobertura", "coverage")} ${pct(n.coverage, 0)}`,
      bars([...n.contributions.map((c: any) => ({ name: label(c.id), value: c.contrib, title: `z = ${num(c.z, 2)}` })),
            { name: n.lag_is_nowcast ? t("Mês anterior (nowcast)", "Previous month (nowcast)") : t("Mês anterior (IBC-Br)", "Previous month (IBC-Br)"),
              value: n.lag_contrib },
            { name: t("Constante", "Constant"), value: n.const }],
           { name: t("Nowcast m/m", "Nowcast m/m"), value: n.value }),
      n.missing.length ? note(`${t("Ainda sem dado", "Not out yet")}: ${n.missing.map(label).join(", ")}`) : null));
    const h = d.history;
    const hist = lineChart(v, 220, [
      { name: t("IBC-Br m/m (efetivo)", "IBC-Br m/m (actual)"), color: PALETTE[1], dates: h.months, values: h.actual, bars: true },
      { name: t("Nowcast fora da amostra", "Out-of-sample nowcast"), color: PALETTE[0], dates: h.months, values: h.nowcast },
      { name: "AR(1)", color: PALETTE[4], dates: h.months, values: h.ar1, dashed: true, width: 1 }], (x) => `${num(x, 1)}%`);
    const indCols: Col<any>[] = [
      { key: "id", label: t("Indicador", "Indicator"), fmt: (x) => label(x) },
      { key: "loading", label: t("Peso no fator", "Factor loading"), num: true, fmt: (x) => num(x, 2) },
      { key: "last", label: t("Último mês", "Latest month"), fmt: (x) => month(x) },
      { key: "mean", label: t("Média m/m", "Mean m/m"), num: true, fmt: (x) => pp(x, 2) },
      { key: "sd", label: t("Desvio m/m", "Sd m/m"), num: true, fmt: (x) => num(x, 2) },
      { key: "sa_here", label: t("Dessaz. aqui", "SA here"), fmt: (x) => (x ? t("sim", "yes") : t("não (já vem)", "no (published SA)")) },
      { key: "source", label: t("Fonte", "Source"), fmt: (x, r) => (x === "sgs" ? `SGS ${r.code}` : x === "caged" ? `CAGED (SGS ${r.code})` : x === "ons" ? "ONS" : "Comex Stat") },
    ];
    const b = d.bridge;
    const R = h.rmse;
    const errs = Object.entries(d.errors ?? {}) as [string, string][];
    fill(v.body, el("div", { class: "alt-root" },
      el("div", { class: "alt-kpis" },
        ...(d.nowcasts as any[]).map((n) => kpi(`${t("Nowcast", "Nowcast")} · ${month(n.month)}`, pp(n.value), `95%: ${pp(n.lo)} ${t("a", "to")} ${pp(n.hi)}`, signClass(n.value))),
        kpi(`${t("Último IBC-Br", "Latest IBC-Br")} · ${month(d.last_print)}`, pp(d.actual.mom[d.actual.mom.length - 1])),
        q.qoq != null ? kpi(`${t("Trimestre", "Quarter")} ${q.quarter} (IBC-Br)`, pp(q.qoq), `${t("anualizado", "annualised")} ${pp(q.annualised, 1)}`, signClass(q.qoq),
                            Object.entries(q.sources).map(([m, s]) => `${month(m)}: ${s}`).join(" · ")) : null,
        q.gdp ? kpi(`${t("PIB", "GDP")} ${q.quarter} t/t`, pp(q.gdp.qoq), `95%: ${pp(q.gdp.lo)} ${t("a", "to")} ${pp(q.gdp.hi)}`, signClass(q.gdp.qoq),
                    t(`Ponte PIB t/t = ${num(q.gdp.alpha, 2)} + ${num(q.gdp.beta, 2)} × IBC-Br t/t (R² ${num(q.gdp.r2, 2)}, ${q.gdp.n} trimestres)`,
                      `Bridge GDP q/q = ${num(q.gdp.alpha, 2)} + ${num(q.gdp.beta, 2)} × IBC-Br q/q (R² ${num(q.gdp.r2, 2)}, ${q.gdp.n} quarters)`)) : null,
        kpi(t("Erro fora da amostra", "Out-of-sample error"), R.model != null ? `${num(R.model, 2)} pp` : "—",
            `AR(1) ${num(R.ar1, 2)} · ${t("média", "mean")} ${num(R.mean, 2)} · n ${R.n}`, R.model != null && R.ar1 != null && R.model < R.ar1 ? "up" : "",
            t("Raiz do erro quadrático médio do nowcast de cada mês, reestimado só com dados anteriores", "Root mean squared error of each month's nowcast, re-estimated with earlier data only"))),
      el("div", { class: "alt-grid2" }, ...ncCards),
      card(t("Histórico fora da amostra (m/m, %)", "Out-of-sample record (m/m, %)"), hist.wrap),
      card(`${t("Indicadores", "Indicators")} · ${t("fator explica", "factor explains")} ${pct(d.factor.share, 0)} ${t("da variância", "of the variance")} · ${month(d.factor.since)}–${month(d.factor.until)} (${d.factor.n} ${t("meses", "months")})`,
        table(d.indicators, indCols),
        note(t(`Ponte: IBC-Br m/m = ${num(b.const, 3)} + ${num(b.beta_factor, 3)} × fator + ${num(b.beta_lag, 3)} × mês anterior · R² ${num(b.r2, 2)} · desvio dos resíduos ${num(b.sigma, 2)} pp · ${b.n} meses`,
               `Bridge: IBC-Br m/m = ${num(b.const, 3)} + ${num(b.beta_factor, 3)} × factor + ${num(b.beta_lag, 3)} × previous month · R² ${num(b.r2, 2)} · residual sd ${num(b.sigma, 2)} pp · ${b.n} months`))),
      d.dropped?.length ? note(`${t("Fora (histórico curto)", "Left out (short history)")}: ${d.dropped.map(label).join(", ")}`) : null,
      errs.length ? note(`${t("Indisponível", "Unavailable")}: ${errs.map(([k, e]) => `${k === "GDP" ? t("PIB", "GDP") : label(k)} (${e})`).join(" · ")}`, "alt-err") : null,
      note(t("A banda ignora a incerteza dos parâmetros e do fator. O histórico usa os dados revisados de hoje, não as safras disponíveis em cada mês.",
             "The band ignores parameter and factor uncertainty. The record uses today's revised data, not the vintages available each month.")),
      sourceLine(d.sources?.IBCBR, d.fixture, `IBC-Br SGS ${d.target.code}`)));
    hist.draw();
    v.setExport(() => tableExport("nowcast_historico", h.months.map((m: string, i: number) => ({ month: m, actual: h.actual[i], nowcast: h.nowcast[i], ar1: h.ar1[i] })),
      [{ key: "month", label: t("Mês", "Month") }, { key: "actual", label: "IBC-Br m/m", num: true }, { key: "nowcast", label: "Nowcast", num: true },
       { key: "ar1", label: "AR(1)", num: true }]));
    const ib = d.sources?.IBCBR ?? {};
    v.status({ source: d.fixture ? "FIXTURE" : "BCB SGS + ONS + Comex Stat", event: d.last_print, ingested: ib.fetched_at,
               ...sourceBadge(ib.source, ib.fetched_at, 60 * 24, ib.stale) });
  },
});

// ------------------------------------------------------------------ TERMP

const WINDOWS = ["5Y", "10Y", "20Y", "MAX"];

function parseTermp(tails: string[]) {
  const val = (k: string) => tails.find((x) => x.startsWith(`${k}=`))?.slice(k.length + 1);
  return { window: tails.find((x) => WINDOWS.includes(x)) ?? "10Y", two: tails.includes("HP2"),
           r_star: val("R"), a_pi: val("API"), a_y: val("AY") };
}

function acmCard(v: View, a: any) {
  const L = a.latest;
  const c10 = L.curve[9];
  const chart = lineChart(v, 240, [
    { name: t("Rendimento ajustado 10a", "10y fitted yield"), color: PALETTE[1], dates: a.dates, values: a.lines.Y10 },
    { name: t("Juro curto esperado 10a (neutro ao risco)", "10y expected short rate (risk-neutral)"), color: PALETTE[2], dates: a.dates, values: a.lines.RNY10, dashed: true },
    { name: t("Prêmio a termo 10a", "10y term premium"), color: PALETTE[0], dates: a.dates, values: a.lines.TP10, width: 2 }], (x) => `${num(x, 2)}%`);
  const tp = lineChart(v, 160, [2, 5, 10].map((n, i) => ({ name: `TP ${n}a`, color: PALETTE[[3, 4, 0][i]], dates: a.dates, values: a.lines[`TP${n}`] })),
    (x) => `${num(x, 2)}%`);
  const cols: Col<any>[] = [
    { key: "n", label: t("Prazo", "Maturity"), fmt: (x) => `${x}${t("a", "y")}` },
    { key: "y", label: t("Rendimento", "Yield"), num: true, fmt: (x) => `${num(x, 2)}%` },
    { key: "rny", label: t("Juro esperado", "Expected rate"), num: true, fmt: (x) => `${num(x, 2)}%` },
    { key: "tp", label: t("Prêmio", "Premium"), num: true, heat: true, fmt: (x) => `${num(x, 2)}%` },
  ];
  return {
    wrap: card(`${t("Prêmio a termo dos Treasuries (ACM, NY Fed)", "Treasury term premium (ACM, NY Fed)")} · ${date(L.date)}`,
      el("div", { class: "alt-kpis" },
        kpi(t("Prêmio 10a", "10y premium"), `${num(c10.tp, 2)}%`, `1M ${bp(L.chg_bp.TP["1M"])} · 1A ${bp(L.chg_bp.TP["1Y"])}`, signClass(c10.tp)),
        kpi(t("Rendimento 10a", "10y yield"), `${num(c10.y, 2)}%`, `1M ${bp(L.chg_bp.Y["1M"])} · 1A ${bp(L.chg_bp.Y["1Y"])}`),
        kpi(t("Juro esperado 10a", "10y expected rate"), `${num(c10.rny, 2)}%`, `1M ${bp(L.chg_bp.RNY["1M"])} · 1A ${bp(L.chg_bp.RNY["1Y"])}`),
        kpi(t("Percentil do prêmio", "Premium percentile"), pct(L.tp10_pctl, 0), `${t("faixa", "range")} ${num(L.tp10_min, 2)}% ${t("a", "to")} ${num(L.tp10_max, 2)}%`)),
      chart.wrap, tp.wrap, table(L.curve, cols),
      note(t("Rendimento = juro curto esperado (neutro ao risco) + prêmio a termo, modelo afim de 5 fatores de Adrian, Crump e Moench.",
             "Yield = expected short rate (risk-neutral) + term premium, Adrian, Crump and Moench 5-factor affine model.")),
      sourceLine(a.meta, a.fixture)),
    draw: () => { chart.draw(); tp.draw(); },
  };
}

function brCards(v: View, d: any, go: (p: Partial<ReturnType<typeof parseTermp>>) => void, o: ReturnType<typeof parseTermp>) {
  const r = d.real;
  const tay = d.taylor;
  const P = tay.params;
  const L = tay.latest;
  const real = lineChart(v, 220, [
    { name: t("Pré 1 ano (swap DI × pré 360d)", "1-year pré (DI × pré swap 360d)"), color: PALETTE[1], dates: r.dates, values: r.di },
    { name: t("IPCA esperado 12 meses (Focus)", "Expected IPCA 12 months (Focus)"), color: PALETTE[3], dates: r.dates, values: r.infl, dashed: true },
    { name: t("Juro real ex-ante", "Ex-ante real rate"), color: PALETTE[0], dates: r.dates, values: r.real }], (x) => `${num(x, 2)}%`);
  const rows = tay.rows as any[];
  const months = rows.map((x) => x.month);
  const rule = lineChart(v, 240, [
    { name: t("Selic meta", "Selic target"), color: PALETTE[1], dates: months, values: rows.map((x) => x.selic) },
    { name: t("Regra de Taylor", "Taylor rule"), color: PALETTE[0], dates: months, values: rows.map((x) => x.taylor) },
    { name: t("Hiato do produto", "Output gap"), color: PALETTE[2], dates: months, values: rows.map((x) => x.gap), bars: true }], (x) => `${num(x, 1)}%`);
  const input = (k: "r_star" | "a_pi" | "a_y", tag: string, value: number, title: string) => {
    const i = el("input", { class: "field sm num alt-in", value: String(value), title }) as HTMLInputElement;
    i.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && i.value.trim() && Number.isFinite(Number(i.value.replace(",", ".")))) go({ [k]: i.value.replace(",", ".") });
    });
    return [el("span", { class: "alt-lbl" }, tag), i];
  };
  const cols: Col<any>[] = [
    { key: "month", label: t("Mês", "Month"), fmt: (x) => month(x) },
    { key: "selic", label: "Selic", num: true, fmt: (x) => `${num(x, 2)}%` },
    { key: "taylor", label: "Taylor", num: true, fmt: (x) => `${num(x, 2)}%` },
    { key: "gap_pp", label: t("Taylor − Selic", "Taylor − Selic"), num: true, heat: true, fmt: (x) => signedNum(x, 2) },
    { key: "infl", label: t("IPCA esp. 12m", "Exp. IPCA 12m"), num: true, fmt: (x) => `${num(x, 2)}%` },
    { key: "target", label: t("Meta", "Target"), num: true, fmt: (x) => `${num(x, 2)}%` },
    { key: "gap", label: t("Hiato", "Gap"), num: true, fmt: (x, row) => `${signedNum(x, 2)}${row.gap_carried ? "*" : ""}`,
      headTitle: t("* = último hiato conhecido repetido (IBC-Br ainda não saiu)", "* = last known gap carried (IBC-Br not out yet)") },
    { key: "real", label: t("Juro real", "Real rate"), num: true, fmt: (x) => `${num(x, 2)}%` },
    { key: "stance", label: t("Real − r*", "Real − r*"), num: true, heat: true, fmt: (x) => signedNum(x, 2) },
  ];
  const last12 = [...rows].reverse().slice(0, 12);
  return {
    wraps: [
      card(`${t("Juro real ex-ante no Brasil", "Brazil ex-ante real rate")} · ${date(r.latest?.date)}`,
        el("div", { class: "alt-kpis" },
          kpi(t("Juro real ex-ante", "Ex-ante real rate"), r.latest ? `${num(r.latest.real, 2)}%` : "—", undefined, signClass(r.latest?.real)),
          kpi(t("Pré 1 ano", "1-year pré"), r.latest ? `${num(r.latest.di, 2)}%` : "—"),
          kpi(t("IPCA esperado 12m", "Expected IPCA 12m"), r.latest ? `${num(r.latest.infl, 2)}%` : "—")),
        real.wrap,
        note(t("(1 + pré 1 ano) ÷ (1 + IPCA esperado nos próximos 12 meses) − 1; Focus suavizado, base de 30 dias, o último divulgado em cada dia.",
               "(1 + 1-year pré) ÷ (1 + IPCA expected over the next 12 months) − 1; smoothed Focus, 30-day base, the latest released on each day."))),
      card(el("span", { class: "alt-hrow" }, `${t("Regra de Taylor vs Selic", "Taylor rule vs Selic")} · ${month(L?.month)}`, gap(),
             ...input("r_star", "r*", P.r_star, t("Juro real neutro, % a.a. (Enter)", "Neutral real rate, % p.a. (Enter)")),
             ...input("a_pi", "aπ", P.a_pi, t("Peso do desvio da inflação esperada da meta (Enter)", "Weight of expected inflation minus target (Enter)")),
             ...input("a_y", "ay", P.a_y, t("Peso do hiato do produto (Enter)", "Weight of the output gap (Enter)")), gap(),
             seg([{ label: t("Hiato em tempo real", "Real-time gap"), on: !o.two, run: () => go({ two: false }), title: t("HP unilateral: cada mês só com dados até ele", "One-sided HP: each month with data up to it only") },
                  { label: t("Hiato revisado", "Revised gap"), on: o.two, run: () => go({ two: true }), title: t("HP bilateral na amostra toda (usa o futuro)", "Two-sided HP on the whole sample (uses the future)") }], "sm")),
        L ? el("div", { class: "alt-kpis" },
          kpi(t("Taylor", "Taylor"), `${num(L.taylor, 2)}%`, `${t("Selic", "Selic")} ${num(L.selic, 2)}%`),
          kpi(t("Taylor − Selic", "Taylor − Selic"), `${signedNum(L.gap_pp, 2)} pp`, undefined, signClass(L.gap_pp)),
          kpi(t("Hiato do produto", "Output gap"), `${signedNum(L.gap, 2)}%`, L.gap_carried ? t(`último: ${month(tay.last_gap)}`, `latest: ${month(tay.last_gap)}`) : undefined),
          kpi(t("Postura (real − r*)", "Stance (real − r*)"), `${signedNum(L.stance, 2)} pp`,
              L.stance == null ? undefined : L.stance > 0 ? t("contracionista", "contractionary") : t("expansionista", "expansionary"))) : null,
        rule.wrap,
        table(last12, cols),
        note(t(`i* = r* + π_e + ${num(P.a_pi, 2)} (π_e − meta) + ${num(P.a_y, 2)} × hiato. π_e = Focus IPCA 12 meses à frente; meta do CMN do ano; hiato = log do IBC-Br dessazonalizado menos a tendência HP (λ = 129.600).`,
               `i* = r* + π_e + ${num(P.a_pi, 2)} (π_e − target) + ${num(P.a_y, 2)} × gap. π_e = Focus IPCA 12 months ahead; CMN target of the year; gap = log of the SA IBC-Br minus its HP trend (λ = 129,600).`))),
    ],
    draw: () => { real.draw(); rule.draw(); },
  };
}

register({
  name: "TERMP",
  aliases: ["ACM", "TAYLOR"],
  title: ["Prêmio a termo, juro real e regra de Taylor", "Term premium, real rate and Taylor rule"],
  usage: "TERMP [5Y|10Y|20Y|MAX] [HP2] [R=5] [API=0.5] [AY=0.5]",
  examples: ["TERMP", "TERMP 20Y", "TERMP R=4.5 HP2"],
  help: [
    "Prêmio a termo dos Treasuries pelo modelo ACM do NY Fed (rendimento = juro curto esperado + prêmio, prazos de 1 a 10 anos), com variação em 1 mês e 1 ano e o percentil do prêmio de 10 anos na janela. Juro real ex-ante no Brasil: pré de 1 ano (swap DI × pré 360 dias, BCB SGS 7806) deflacionado pela mediana Focus do IPCA dos próximos 12 meses. Regra de Taylor mensal: i* = r* + π_e + aπ (π_e − meta) + ay × hiato, com r* (R=, padrão 5%), pesos API= e AY= (padrão 0,5), meta do CMN do ano e hiato do IBC-Br pelo filtro HP — em tempo real (unilateral, padrão) ou revisado (HP2, bilateral) — comparada com a Selic meta; postura = juro real − r*.",
    "US Treasury term premium from the NY Fed ACM model (yield = expected short rate + premium, maturities 1 to 10 years), with 1-month and 1-year changes and the 10-year premium's percentile in the window. Brazil ex-ante real rate: 1-year pré (DI × pré swap 360 days, BCB SGS 7806) deflated by the Focus median IPCA over the next 12 months. Monthly Taylor rule: i* = r* + π_e + aπ (π_e − target) + ay × gap, with r* (R=, default 5%), weights API= and AY= (default 0.5), the year's CMN target and the IBC-Br HP gap — real-time (one-sided, default) or revised (HP2, two-sided) — against the Selic target; stance = real rate − r*.",
  ],
  async render(v) {
    const o = parseTermp(v.ctx.tails);
    const go = (p: Partial<typeof o>) => {
      const n = { ...o, ...p };
      v.retail([...(n.window === "10Y" ? [] : [n.window]), ...(n.two ? ["HP2"] : []), ...(n.r_star ? [`R=${n.r_star}`] : []),
                ...(n.a_pi ? [`API=${n.a_pi}`] : []), ...(n.a_y ? [`AY=${n.a_y}`] : [])]);
    };
    v.tool.replaceChildren(seg(WINDOWS.map((w) => ({ label: w, on: w === o.window, run: () => go({ window: w }) }))));
    loading(v, "NY Fed ACM · BCB SGS · Focus");
    let d: any;
    try {
      d = await api(`/api/termp?${qs({ window: o.window, gap: o.two ? "two" : "one", r_star: o.r_star, a_pi: o.a_pi, a_y: o.a_y })}`, { signal: v.signal });
    } catch (e) {
      return showError(v, e);
    }
    const acm = d.acm ? acmCard(v, d.acm) : null;
    const br = d.taylor ? brCards(v, d, go, o) : null;
    fill(v.body, el("div", { class: "alt-root" },
      acm?.wrap ?? null,
      ...(br?.wraps ?? []),
      d.errors.acm ? note(`${t("ACM indisponível", "ACM unavailable")}: ${d.errors.acm}`, "alt-err") : null,
      d.errors.br ? note(`${t("Brasil indisponível", "Brazil unavailable")}: ${d.errors.br}`, "alt-err") : null,
      d.br_meta ? sourceLine({ source: d.br_meta.source, url: d.br_meta.url }, d.fixture) : null));
    acm?.draw();
    br?.draw();
    if (d.taylor) {
      const cols: Col<any>[] = ["month", "selic", "taylor", "gap_pp", "infl", "target", "gap", "real", "stance"].map((k) => ({ key: k, label: k, num: k !== "month" }));
      v.setExport(() => tableExport("taylor", d.taylor.rows, cols));
    }
    const meta = d.acm?.meta;
    v.status({ source: d.fixture ? "FIXTURE" : "NY Fed · BCB", event: d.acm?.latest?.date ?? d.real?.latest?.date, ingested: meta?.fetched_at,
               base: `${o.window}${o.two ? " · HP2" : ""}`, ...sourceBadge(meta?.source, meta?.fetched_at, 60 * 24 * 2, meta?.stale) });
  },
});
