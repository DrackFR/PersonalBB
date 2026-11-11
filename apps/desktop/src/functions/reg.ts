// REG — regression workbench (worker regression.py, OB-3.4, analysis pack / statsmodels): y on one or more regressors,
// each a security (returns or levels), a SERIES id or a CALC expression, aligned by date. Tabs: 1) summary (coefficients
// with SE / t / p / 95% CI, fit statistics, diagnostics with the 5% decision, VIF), 2) residuals (residual and
// actual-vs-fitted charts), 3) rolling coefficients and t-statistics, 4) how to read each diagnostic.
// Command: REG <y> ON <x1>,<x2>,… [LEVEL|DIFF|RET|PCT] [D|W|M] [<n>Y] [HC0|HC1|HC3|HAC[<L>]] [AR1] [ROLL<n>] [NOCONST]
// or with keywords: REG SGS:433 ON SGS:4390,PETR4 FREQ=M TR=LEVEL,RET COV=HAC LAGS=6 ROLL=36.
import "./reg.css";
import { api, qs } from "../api";
import { register, withMarket } from "../command";
import { num, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, type Col } from "../ui";
import { box, boxHead, kvStrip, pageTabs } from "../screen";
import { COVS, FREQS, ID_RE, TRS, parseReg as parseRegTails, pDecimals, splitTop, toTails, type Spec } from "../reg-logic";

const YEARS = ["3Y", "5Y", "10Y", "15Y", "20Y"];
const asId = (s: string) => { const u = s.trim().toUpperCase(); return ID_RE.test(u) ? (u.includes(":") ? u : withMarket(u)[0]) : s.trim(); };
const parseReg = (tails: string[]) => parseRegTails(tails, asId);

register({
  name: "REG",
  title: ["Regressão (OLS / GLS-AR1)", "Regression (OLS / GLS-AR1)"],
  aliases: ["OLS"],
  needs: ["analysis"],
  tails: [...TRS, ...COVS, ...FREQS, ...YEARS, "ON", "AR1", "NOCONST"],
  usage: "REG <y> ON <x1>,<x2>,… [LEVEL|DIFF|RET|PCT] [D|W|M] [<n>Y] [HC0|HC1|HC3|HAC[<L>]] [AR1] [ROLL<n>] [NOCONST]",
  examples: ["REG SGS:433 ON SGS:4390,PETR4 M", "REG PETR4 ON ^BVSP,USDBRL=X HC3", "REG SGS:432 ON SGS:433 LEVEL HAC6", "REG PETR4 ON ^BVSP W ROLL52"],
  help: [
    "Regressão linear de y sobre um ou mais regressores. Cada série é um ativo (retornos logarítmicos por padrão), um id do SERIES (SGS:, FRED:, … em nível por padrão) ou uma expressão do CALC. As séries são transformadas, reamostradas (D/W/M: último valor do período) e alinhadas por data (junção interna; as linhas descartadas são informadas). Erros-padrão: não robustos (padrão), HC0/HC1/HC3 (White) ou HAC (Newey–West, defasagens L); AR1 estima por GLS com erros AR(1) (iterativo). ROLL<n> ajusta janelas móveis de n observações. Resultado: coeficientes com EP, t, p e IC 95%, n, gl, R², R² ajustado, F, AIC/BIC, e diagnósticos de resíduos com a decisão a 5%: Durbin–Watson (autocorrelação de 1ª ordem), Breusch–Godfrey (autocorrelação até a defasagem dada), Breusch–Pagan e White (heterocedasticidade), Jarque–Bera (normalidade), FIV por regressor e número de condição (multicolinearidade). Avisos: regressão entre níveis não estacionários (espúria), FIV alto, resíduos autocorrelacionados com EP não robustos. Precisa do pacote 'analysis'.",
    "Linear regression of y on one or more regressors. Each series is a security (log returns by default), a SERIES id (SGS:, FRED:, … in levels by default) or a CALC expression. Series are transformed, resampled (D/W/M: last value of the period) and aligned by date (inner join; dropped rows are reported). Standard errors: non-robust (default), HC0/HC1/HC3 (White) or HAC (Newey–West, L lags); AR1 fits by GLS with AR(1) errors (iterated). ROLL<n> fits rolling windows of n observations. Output: coefficients with SE, t, p and 95% CI, n, df, R², adjusted R², F, AIC/BIC, and residual diagnostics with the 5% decision: Durbin–Watson (first-order autocorrelation), Breusch–Godfrey (autocorrelation up to the given lag), Breusch–Pagan and White (heteroskedasticity), Jarque–Bera (normality), VIF per regressor and the condition number (multicollinearity). Warnings: regression between non-stationary levels (spurious), high VIF, autocorrelated residuals with non-robust SEs. Needs the 'analysis' pack.",
  ],
  async render(v) {
    const p = parseReg(v.ctx.tails);
    if (!p.y && v.ctx.security) p.y = v.ctx.security;
    const go = (o: Partial<Spec>) => {
      const q = { ...p, ...o };
      v.retail(toTails(q));
    };
    const yIn = el("input", { class: "field rg-y", value: p.y ?? "", placeholder: t("y (PETR4, SGS:433)", "y (PETR4, SGS:433)") }) as HTMLInputElement;
    const xIn = el("input", { class: "field rg-x", value: p.x.join(","), placeholder: t("x1,x2,… (SGS:4390,^BVSP)", "x1,x2,… (SGS:4390,^BVSP)") }) as HTMLInputElement;
    const enter = (e: KeyboardEvent) => {
      if (e.key !== "Enter") return;
      go({ y: asId(yIn.value), x: splitTop(xIn.value).map(asId) });
    };
    yIn.addEventListener("keydown", enter);
    xIn.addEventListener("keydown", enter);
    const chip = (label: string, on: boolean, title: string, run: () => void) => el("button", { class: `chip ${on ? "on" : ""}`, "aria-pressed": String(on), title, onclick: run }, label);
    v.tool.replaceChildren(yIn, el("span", { class: "cap" }, "ON"), xIn, el("span", { class: "tb-gap" }),
      ...TRS.filter((x) => x !== "LOGRET").map((x) => chip(x, p.tr === x, t("Transformação de todas as variáveis", "Transform of every variable"), () => go({ tr: p.tr === x ? undefined : x }))),
      el("span", { class: "tb-gap" }),
      ...FREQS.map((f) => chip(f, p.freq === f, t("Reamostrar pelo último valor do período", "Resample by last value of the period"), () => go({ freq: p.freq === f ? undefined : f }))),
      el("span", { class: "tb-gap" }),
      ...["HC3", "HAC"].map((c) => chip(c, p.cov === c, t("Erros-padrão robustos", "Robust standard errors"), () => go({ cov: p.cov === c ? undefined : c }))),
      chip("AR1", p.method === "GLSAR", t("GLS com erros AR(1)", "GLS with AR(1) errors"), () => go({ method: p.method ? undefined : "GLSAR" })));
    if (!p.y || !p.x.length) {
      fill(v.body, el("div", { class: "scr-page" }, el("div", { class: "scr-note" },
        t("Informe y e os regressores: REG SGS:433 ON SGS:4390,PETR4 M (IPCA sobre outra série e um ativo, mensal), REG PETR4 ON ^BVSP HC3 (beta com erros robustos).",
          "Type y and the regressors: REG SGS:433 ON SGS:4390,PETR4 M (IPCA on another series and a stock, monthly), REG PETR4 ON ^BVSP HC3 (beta with robust errors)."))));
      return;
    }
    loading(v, t("séries, alinhamento e diagnósticos (statsmodels)", "series, alignment and diagnostics (statsmodels)"));
    try {
      const d = await api(`/api/reg?${qs({
        y: p.y, x: p.x.join(","), tr: p.tr, freq: p.freq, years: p.years, cov: p.cov, lags: p.lags, method: p.method === "GLSAR" ? "GLSAR" : undefined,
        roll: p.roll, bg: p.bg, const: p.noconst ? "0" : undefined })}`, { signal: v.signal });
      v.subtitle(`${d.y} ~ ${d.regressors.join(" + ")}`);
      renderReg(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ helpers

const fmt = (x: number | null | undefined) => (x == null ? "—" : num(x, Math.abs(x) >= 1e6 ? 0 : Math.abs(x) >= 1000 ? 1 : Math.abs(x) >= 10 ? 3 : Math.abs(x) >= 0.01 ? 4 : 6));
const fmtP = (p: number | null | undefined) => (p == null ? "—" : p < 0.0001 ? t("< 0,0001", "< 0.0001") : num(p, pDecimals(p)));   // 4 significant digits
const pcls = (p: number | null | undefined) => (p == null ? "" : p < 0.05 ? "down" : "up");
const NS = "http://www.w3.org/2000/svg";

/** A line chart over dates (x is the index; the date labels come from `dates`). Reference horizontal lines are dashed. */
function lineChart(dates: string[], lines: { name: string; ys: (number | null)[]; cls: string }[], refs: { y: number; label?: string }[] = [], w = 760, h = 200): SVGSVGElement {
  const s = document.createElementNS(NS, "svg");
  s.setAttribute("viewBox", `0 0 ${w} ${h}`);
  s.setAttribute("class", "rg-svg");
  const add = (tag: string, attrs: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
    if (text != null) e.textContent = text;
    s.append(e);
    return e;
  };
  const all = [...lines.flatMap((l) => l.ys.filter((y): y is number => y != null)), ...refs.map((r) => r.y)];
  if (!all.length || dates.length < 2) return s;
  let lo = Math.min(...all), hi = Math.max(...all);
  if (lo === hi) { lo -= 1; hi += 1; }
  const pad = (hi - lo) * 0.05;
  lo -= pad; hi += pad;
  const L = 52, R = 8, T = 8, B = 20;
  const X = (i: number) => L + (i / (dates.length - 1)) * (w - L - R);
  const Y = (y: number) => T + (1 - (y - lo) / (hi - lo)) * (h - T - B);
  for (let i = 0; i <= 4; i++) {
    const y = lo + ((hi - lo) * i) / 4;
    add("line", { x1: L, x2: w - R, y1: Y(y), y2: Y(y), class: "rg-grid" });
    add("text", { x: L - 4, y: Y(y) + 3, "text-anchor": "end", class: "rg-ax" }, fmt(y));
  }
  for (let i = 0; i <= 4; i++) {
    const k = Math.round(((dates.length - 1) * i) / 4);
    add("text", { x: X(k), y: h - 6, "text-anchor": i === 0 ? "start" : i === 4 ? "end" : "middle", class: "rg-ax" }, dates[k].slice(0, 10));
  }
  for (const r of refs) add("line", { x1: L, x2: w - R, y1: Y(r.y), y2: Y(r.y), class: r.y === 0 ? "rg-zero" : "rg-ref" });
  for (const l of lines) {
    const seg: string[] = [];
    l.ys.forEach((y, i) => { if (y != null) seg.push(`${X(i).toFixed(1)},${Y(y).toFixed(1)}`); });
    add("polyline", { points: seg.join(" "), class: l.cls });
  }
  return s;
}
const fig = (s: SVGSVGElement) => el("div", { class: "rg-fig" }, s);
const legend = (items: [string, string][]) => el("div", { class: "rg-leg" }, ...items.map(([cls, name]) => el("span", {}, el("i", { class: cls }), name)));

// ------------------------------------------------------------------ the screen

function renderReg(v: View, d: any) {
  const f = d.fit;
  const covLabel = d.method === "GLSAR" ? `GLS-AR(1) ρ̂ = ${num(d.rho, 3)}` : d.cov === "nonrobust" ? t("EP não robustos", "non-robust SE") : d.cov === "HAC" ? `HAC (Newey–West, L = ${d.lags})` : d.cov;
  const dw = d.diagnostics.dw;
  const fLabel = d.method === "GLSAR" ? "F (GLS)" : f.f_robust ? t("F (Wald, robusto)", "F (Wald, robust)") : "F";
  const fTip = f.f_nonrobust != null && f.f_robust ? t(`F não robusto: ${fmt(f.f_nonrobust)} (p ${fmtP(f.f_nonrobust_p)})`, `Non-robust F: ${fmt(f.f_nonrobust)} (p ${fmtP(f.f_nonrobust_p)})`)
    : d.method === "GLSAR" ? t(`GLS: ${f.n_used} observações usadas (a 1ª se perde no filtro AR); R², F e EP do modelo transformado`, `GLS: ${f.n_used} observations used (the 1st is lost to the AR filter); R², F and SD of the transformed model`) : "";
  const strip = kvStrip([
    [t("Modelo", "Model"), covLabel],
    ["n", `${f.n} · ${t("gl", "df")} ${f.df_resid}`],
    [d.method === "GLSAR" ? t("R² (transformado)", "R² (transformed)") : "R²", `${num(f.r2, 4)}${f.r2_uncentered ? "*" : ""} · ${t("aj.", "adj.")} ${num(f.r2_adj, 4)}`],
    ...(f.r2_original != null ? [[t("R² (original)", "R² (original)"), num(f.r2_original, 4)] as [string, string]] : []),
    [fLabel, `${fmt(f.f)} (p ${fmtP(f.f_p)})`],
    f.aic == null ? null : ["AIC / BIC", `${num(f.aic, 1)} / ${num(f.bic, 1)}`],
    ["DW", num(dw.stat, 3)],
    [d.method === "GLSAR" ? t("EP resíduo (transf.)", "Resid. SD (transf.)") : t("EP resíduo", "Resid. SD"), fmt(f.resid_sd)],
    ...(f.resid_sd_original != null ? [[t("EP resíduo (orig.)", "Resid. SD (orig.)"), fmt(f.resid_sd_original)] as [string, string]] : []),
  ], `${fTip ? fTip + ". " : ""}${t("* R² não centrado (sem intercepto). DW é só referência (veja Breusch–Godfrey). AIC/BIC: k conta os coeficientes sem σ² (difere em 2 do AIC(lm) do R).",
       "* uncentred R² (no intercept). DW is a reference only (see Breusch–Godfrey). AIC/BIC: k counts the coefficients without σ² (differs by 2 from R's AIC(lm)).")}`);
  const warns = (d.warnings as any[]).map((w) => el("div", { class: w.level === "warn" ? "" : "rg-info" }, `${w.level === "warn" ? "⚠" : "ℹ"} ${t(w.pt, w.en)}`));
  const warnBox = warns.length ? el("div", { class: "note warn rg-warn" }, ...warns) : null;

  const coefCols: Col<any>[] = [
    { key: "name", label: t("Variável", "Variable") },
    { key: "coef", label: t("Coef.", "Coef."), num: true, fmt },
    { key: "se", label: "EP", num: true, fmt, headTitle: t(`Erro-padrão (${covLabel})`, `Standard error (${covLabel})`) },
    { key: "t", label: "t", num: true, fmt: (x) => num(x, 3) },
    { key: "p", label: "p", num: true, fmt: fmtP, cls: (_v, r) => pcls(r.p) },
    { key: "ci_lo", label: t("IC 95% inf.", "95% CI low"), num: true, fmt },
    { key: "ci_hi", label: t("IC 95% sup.", "95% CI high"), num: true, fmt },
  ];
  const vifBy: Record<string, number> = Object.fromEntries((d.vif as any[]).map((x) => [x.name, x.vif]));
  const vifCols: Col<any>[] = [
    { key: "name", label: t("Regressor", "Regressor") },
    { key: "vif", label: "VIF", num: true, fmt: (x) => num(x, 2), cls: (_v, r) => (r.vif > 10 ? "down" : "") },
    { key: "r", label: t("Leitura", "Reading"), cls: () => "muted", fmt: (_x, r) => (r.vif > 10 ? t("multicolinearidade forte", "strong multicollinearity") : r.vif > 5 ? t("moderada", "moderate") : t("baixa", "low")) },
  ];
  void vifBy;

  const diagRows: { name: string; stat: string; df: string; p: number | null; h0: string; dec: string; rej: boolean | null }[] = [];
  for (const key of ["dw", "bg", "bp", "white", "jb"]) {
    const g = d.diagnostics[key];
    if (!g) continue;
    if (g.error) { diagRows.push({ name: g.name, stat: "—", df: "", p: null, h0: "", dec: g.error, rej: null }); continue; }
    if (key === "dw") {
      diagRows.push({ name: g.name, stat: num(g.stat, 4), df: "", p: null, h0: t("sem autocorrelação de 1ª ordem (DW ≈ 2)", "no first-order autocorrelation (DW ≈ 2)"),
        dec: t(`referência (sem p-valor; veja Breusch–Godfrey): ρ̂ ≈ ${num(g.rho_hat, 3)}`, `reference only (no p-value; see Breusch–Godfrey): ρ̂ ≈ ${num(g.rho_hat, 3)}`),
        rej: null });
    } else {
      diagRows.push({ name: g.name, stat: `LM = ${num(g.stat, 3)}`, df: `χ²(${g.df})`, p: g.p, h0: t(`H0: ${g.h0_pt}`, `H0: ${g.h0_en}`), dec: t(g.pt, g.en), rej: g.reject });
    }
  }
  const diagCols: Col<any>[] = [
    { key: "name", label: t("Teste", "Test") },
    { key: "stat", label: t("Estatística", "Statistic"), num: true },
    { key: "df", label: t("Dist.", "Dist.") },
    { key: "p", label: "p", num: true, fmt: fmtP, cls: (_v, r) => pcls(r.p) },
    { key: "h0", label: t("Hipótese nula", "Null hypothesis") },
    { key: "dec", label: t("Decisão a 5%", "Decision at 5%"), cls: (_v, r) => (r.rej == null ? "muted" : r.rej ? "down" : "up") },
  ];
  const cond = d.cond;
  const alignRows = (d.align.series as any[]).map((s, i) => ({ name: s.name, tr: d.inputs[i]?.tr ?? "", obs: s.obs, used: s.used, dropped: s.dropped }));
  const alignCols: Col<any>[] = [
    { key: "name", label: t("Série", "Series") }, { key: "tr", label: t("Transf.", "Transform") },
    { key: "obs", label: t("Obs. após transf.", "Obs. after transform"), num: true }, { key: "used", label: t("Usadas", "Used"), num: true },
    { key: "dropped", label: t("Descartadas", "Dropped"), num: true, cls: (_v, r) => (r.dropped ? "down" : "") },
  ];

  const page1 = () => el("div", { class: "scr-page rg-page" }, warnBox,
    box(boxHead(1, t("Coeficientes", "Coefficients")), table(d.coefs, coefCols),
      el("div", { class: "scr-note" }, t(`Variável dependente: ${d.y}. t com ${f.df_resid} graus de liberdade; ${covLabel}. Amostra ${d.align.first ?? ""} … ${d.align.last ?? ""}.`,
        `Dependent variable: ${d.y}. t with ${f.df_resid} degrees of freedom; ${covLabel}. Sample ${d.align.first ?? ""} … ${d.align.last ?? ""}.`))),
    box(boxHead(2, t("Diagnósticos dos resíduos", "Residual diagnostics")), table(diagRows, diagCols),
      el("div", { class: "scr-note" }, t("Verde: não rejeita H0 a 5% (nada a corrigir); vermelho: rejeita (a hipótese do modelo falha — veja a aba Ajuda). Não rejeitar não prova que H0 vale.",
        "Green: H0 not rejected at 5% (nothing to fix); red: rejected (the model assumption fails — see the Help tab). Not rejecting does not prove H0."))),
    el("div", { class: "rg-two" },
      box(boxHead(3, t("Multicolinearidade", "Multicollinearity")), table(d.vif, vifCols),
        el("div", { class: "scr-note" }, t(`Número de condição: ${fmt(cond.unscaled)} (matriz original) · ${fmt(cond.scaled)} (colunas equilibradas; > 30 sugere quase-singularidade, Belsley).`,
          `Condition number: ${fmt(cond.unscaled)} (raw matrix) · ${fmt(cond.scaled)} (equilibrated columns; > 30 suggests near-singularity, Belsley).`))),
      box(boxHead(4, t("Amostra e alinhamento", "Sample and alignment")), table(alignRows, alignCols),
        el("div", { class: "scr-note" }, (d.freq ? t(`Reamostrado para ${d.freq} (último valor do período) e junção interna dos NÍVEIS por período.`, `Resampled to ${d.freq} (last value of the period) with an inner join of the LEVELS by period.`)
          : t("Junção interna dos NÍVEIS pela data exata; para séries de frequências diferentes use D, W ou M.", "Inner join of the LEVELS on the exact date; for series of different frequencies use D, W or M."))
          + " " + t(`As transformações são calculadas depois da junção (mesmo horizonte para todas). Linhas descartadas por salto de período: ${d.align.span_dropped}. Datas duplicadas removidas: ${(d.align.duplicates as any[]).reduce((a, x) => a + x.rows, 0)}.`,
            `Transforms are computed after the join (same horizon for every variable). Rows dropped for a period gap: ${d.align.span_dropped}. Duplicate dates removed: ${(d.align.duplicates as any[]).reduce((a, x) => a + x.rows, 0)}.`)))));

  const S = d.series;
  const page2 = () => el("div", { class: "scr-page rg-page" },
    box(boxHead(1, t("Resíduos", "Residuals")), fig(lineChart(S.dates, [{ name: "e", ys: S.resid, cls: "rg-line" }], [{ y: 0 }])),
      el("div", { class: "scr-note" }, t("Resíduos = y − ŷ. Procure tendência, ondas (autocorrelação), variância que muda no tempo (heterocedasticidade) e picos isolados.",
        "Residuals = y − ŷ. Look for trends, waves (autocorrelation), variance that changes over time (heteroskedasticity) and isolated spikes."))),
    box(boxHead(2, t("Observado × ajustado", "Actual × fitted")), legend([["rg-a", t("observado", "actual")], ["rg-b", t("ajustado", "fitted")]]),
      fig(lineChart(S.dates, [{ name: "y", ys: S.y, cls: "rg-line" }, { name: "ŷ", ys: S.fitted, cls: "rg-fit" }]))));

  const R = d.rolling;
  const page3 = () => {
    if (!R) return el("div", { class: "scr-page" }, el("div", { class: "scr-note" },
      t("Adicione ROLL<n> ao comando (ex.: REG PETR4 ON ^BVSP W ROLL52) para ajustar janelas móveis de n observações.", "Add ROLL<n> to the command (e.g. REG PETR4 ON ^BVSP W ROLL52) to fit rolling windows of n observations.")));
    return el("div", { class: "scr-page rg-page" },
      ...R.series.map((s: any, i: number) => box(boxHead(i + 1, t(`${s.name}: coeficiente móvel (janela ${R.window})`, `${s.name}: rolling coefficient (window ${R.window})`)),
        fig(lineChart(R.dates, [{ name: s.name, ys: s.beta, cls: "rg-line" }], [{ y: 0 }], 760, 150)),
        el("div", { class: "rg-sub" }, t("t móvel (linhas tracejadas: ±1,96)", "rolling t (dashed lines: ±1.96)")),
        fig(lineChart(R.dates, [{ name: "t", ys: s.t, cls: "rg-fit" }], [{ y: 1.96 }, { y: -1.96 }, { y: 0 }], 760, 110)))),
      el("div", { class: "scr-note" }, t("t móvel com erros-padrão não robustos em cada janela; janelas sobrepostas não são independentes. Coeficientes que mudam de sinal ou saem da faixa indicam instabilidade (quebra estrutural).",
        "Rolling t uses non-robust standard errors in each window; overlapping windows are not independent. Coefficients that change sign or leave their band indicate instability (a structural break).")));
  };

  const H = (pt: string, en: string, ptx: string, enx: string) => el("div", { class: "rg-help" }, el("b", {}, t(pt, en)), el("div", {}, t(ptx, enx)));
  const page4 = () => el("div", { class: "scr-page rg-page" }, box(boxHead(1, t("Como ler cada diagnóstico", "How to read each diagnostic")),
    H("Coeficientes, t e p", "Coefficients, t and p", "t = coef/EP; o p é a probabilidade, se o coeficiente verdadeiro fosse 0, de ver um |t| tão grande (distribuição t, gl = n − k). IC 95% = coef ± t·EP. Com EP robustos o t é assintótico.", "t = coef/SE; p is the probability, if the true coefficient were 0, of a |t| this large (t distribution, df = n − k). 95% CI = coef ± t·SE. With robust SEs t is asymptotic."),
    H("R², R² ajustado, F", "R², adjusted R², F", "R² = fração da variância de y explicada; o ajustado penaliza regressores a mais. F testa se TODOS os coeficientes (exceto o intercepto) são zero. Em níveis de séries com tendência o R² é alto por construção — veja o aviso de regressão espúria.", "R² = share of y's variance explained; the adjusted one penalises extra regressors. F tests whether ALL coefficients (except the intercept) are zero. With trending levels R² is high by construction — see the spurious-regression warning."),
    H("Durbin–Watson", "Durbin–Watson", "Soma dos quadrados das diferenças dos resíduos sobre a soma dos quadrados: ≈ 2(1 − ρ̂). Perto de 2 = sem autocorrelação de 1ª ordem; < 1,5 positiva (EP subestimados, t inflados). Sem p-valor exato (depende dos regressores) e inválido com y defasado como regressor.", "Sum of squared residual differences over the sum of squares: ≈ 2(1 − ρ̂). Near 2 = no first-order autocorrelation; < 1.5 positive (understated SEs, inflated t). No exact p-value (depends on the regressors) and invalid with a lagged y as regressor."),
    H("Breusch–Godfrey", "Breusch–Godfrey", "H0: sem autocorrelação serial até a defasagem escolhida. LM = n·R² da regressão auxiliar do resíduo sobre os regressores e os resíduos defasados, χ² com tantos gl quanto defasagens. Vale também com y defasado. Se rejeita: use HAC (Newey–West) ou AR1.", "H0: no serial correlation up to the chosen lag. LM = n·R² of the auxiliary regression of the residual on the regressors and lagged residuals, χ² with as many df as lags. Also valid with a lagged y. If it rejects: use HAC (Newey–West) or AR1."),
    H("Breusch–Pagan e White", "Breusch–Pagan and White", "H0: variância constante dos erros. Breusch–Pagan (forma de Koenker): LM = n·R² de e² sobre os regressores (só heterocedasticidade linear). White: e² sobre regressores, quadrados e produtos (forma geral, menos potente). Se rejeita: use HC3 (ou HAC). Os p-valores supõem independência.", "H0: constant error variance. Breusch–Pagan (Koenker form): LM = n·R² of e² on the regressors (linear heteroskedasticity only). White: e² on regressors, squares and cross-products (general form, less powerful). If it rejects: use HC3 (or HAC). The p-values assume independence."),
    H("Jarque–Bera", "Jarque–Bera", "H0: resíduos normais (assimetria 0, curtose 3). JB = n/6·(S² + (K−3)²/4), χ²(2). Importa para t/F exatos em amostras pequenas; com n grande os testes são assintóticos e a normalidade importa menos.", "H0: normal residuals (skewness 0, kurtosis 3). JB = n/6·(S² + (K−3)²/4), χ²(2). It matters for exact t/F in small samples; with large n the tests are asymptotic and normality matters less."),
    H("VIF e número de condição", "VIF and condition number", "VIF_j = 1/(1 − R²_j), com R²_j da regressão de x_j nos demais regressores: > 5 moderado, > 10 forte — os coeficientes individuais ficam instáveis (o EP cresce √VIF vezes). O número de condição das colunas equilibradas > 30 também indica quase-singularidade.", "VIF_j = 1/(1 − R²_j), with R²_j from regressing x_j on the other regressors: > 5 moderate, > 10 strong — individual coefficients become unstable (the SE grows √VIF times). A condition number of the equilibrated columns > 30 also indicates near-singularity."),
    H("EP robustos: HC e HAC", "Robust SEs: HC and HAC", "HC0/HC1/HC3 (White) corrigem heterocedasticidade (HC3 é a mais prudente em amostras pequenas). HAC (Newey–West, pesos de Bartlett, L defasagens) corrige também autocorrelação até L. Os coeficientes não mudam, só EP, t, p e IC.", "HC0/HC1/HC3 (White) correct heteroskedasticity (HC3 is the most prudent in small samples). HAC (Newey–West, Bartlett weights, L lags) also corrects autocorrelation up to L. Coefficients do not change, only SE, t, p and CI."),
    H("GLS-AR(1)", "GLS-AR(1)", "Estima ρ dos resíduos e reestima os coeficientes por mínimos quadrados generalizados, iterando até convergir (no máximo 10 vezes). Eficiente se os erros são mesmo AR(1); com outra dependência, prefira OLS + HAC.", "Estimates ρ from the residuals and re-estimates the coefficients by generalised least squares, iterating to convergence (at most 10 times). Efficient if the errors really are AR(1); with other dependence prefer OLS + HAC."),
    H("Regressão espúria", "Spurious regression", "Duas séries em nível com raiz unitária (passeios aleatórios) regredidas uma sobre a outra dão R² alto e t enormes sem relação alguma (Granger–Newbold, 1974). Sinais: KPSS rejeita estacionariedade e R² > DW. Use DIFF/RET ou teste de cointegração (PAIR).", "Two unit-root level series (random walks) regressed on each other give a high R² and huge t with no relation at all (Granger–Newbold, 1974). Signs: KPSS rejects stationarity and R² > DW. Use DIFF/RET or a cointegration test (PAIR).")));

  const tabs = pageTabs(v, [
    { label: t("Resumo", "Summary"), build: page1 },
    { label: t("Resíduos", "Residuals"), build: page2 },
    { label: t("Beta móvel", "Rolling beta"), build: page3 },
    { label: t("Ajuda", "Help"), build: page4 },
  ], { strip, key: "reg" });
  fill(v.body, tabs.el);
}
