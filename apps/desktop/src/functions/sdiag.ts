// SDIAG — statistical diagnostics of any series (worker memorystats.py, W2-3 / OB-1.6, stdlib): a security's returns,
// a SERIES id or a CALC expression. Terminal layout: a summary line, then numbered tabs — 1) distribution (histogram vs
// normal, Q–Q, moments with normal-theory and bootstrap standard errors, Jarque–Bera / D'Agostino K²), 2) tails
// (empirical vs Gaussian VaR/ES at 1 % and 5 %, Hill tail index with its plot), 3) dependence (ACF of x and x²,
// Ljung–Box / McLeod–Li), 4) memory (Hurst by R/S with the small-sample bias and DFA against a shuffle null, the
// Lo–MacKinlay variance ratio, ADF/KPSS). Every statistic carries its reading and its limits in pt/en. With the
// `analysis` pack the worker adds `extras` (Shapiro–Wilk, Lilliefors, Anderson–Darling, MLE fits ranked by AIC with the
// implied VaR/ES, OB-3.7); without it `needs_pack` shows a non-blocking install hint (packs.ts).
import "./sdiag.css";
import { api, qs } from "../api";
import { MARKETS, register, withMarket } from "../command";
import { date, num, pct, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, type Col } from "../ui";
import { box, boxHead, kvStrip, pageTabs } from "../screen";

const TRS = ["RET", "PCT", "DIFF", "LEVEL", "AUTO"];
const YEARS = ["1Y", "3Y", "5Y", "10Y", "15Y", "20Y", "30Y"];
const ID_RE = /^(\^?[A-Z0-9.\-]+|[A-Z]+:[A-Z0-9_.]+)$/;
const TR_LABEL: Record<string, [string, string]> = {
  RET: ["log-retornos", "log returns"], PCT: ["retornos simples", "simple returns"], DIFF: ["1ª diferença", "1st difference"],
  LEVEL: ["nível", "level"], AUTO: ["automático", "automatic"] };
const FREQ: Record<string, [string, string]> = { D: ["diária", "daily"], W: ["semanal", "weekly"], M: ["mensal", "monthly"], Q: ["trimestral", "quarterly"], A: ["anual", "annual"] };

/** Tails: [input…, transform, <n>Y, K<n>]. The input is a security (maybe two tokens: "AAPL US"), a SERIES id or a CALC
 *  expression (several tokens: "SGS:432 - SGS:13522"). */
function parseTails(tails: string[]) {
  let tr: string | undefined, years: string | undefined, k: string | undefined;
  const rest: string[] = [];
  for (const x of tails) {
    if (TRS.includes(x)) tr = x;
    else if (/^\d+Y$/.test(x)) years = x.slice(0, -1);
    else if (/^K\d+$/.test(x)) k = x.slice(1);
    else rest.push(x);
  }
  let id: string | undefined, expr: string | undefined;
  if (rest.length === 1 && ID_RE.test(rest[0])) id = rest[0].includes(":") ? rest[0] : withMarket(rest[0])[0];
  else if (rest.length === 2 && ID_RE.test(rest[0]) && MARKETS[rest[1]]) id = withMarket(rest[0], rest[1])[0];
  else if (rest.length) expr = rest.join(" ");
  return { id, expr, tr, years, k, rest };
}

register({
  name: "SDIAG",
  title: ["Diagnóstico estatístico", "Statistical diagnostics"],
  aliases: ["DSTAT", "HURST"],
  tails: [...TRS, ...YEARS],
  usage: "SDIAG <ATIVO|SÉRIE|EXPRESSÃO> [RET|PCT|DIFF|LEVEL|AUTO] [<n>Y] [K<n>]",
  examples: ["SDIAG PETR4", "SDIAG SPY US 10Y", "SDIAG SGS:433", "SDIAG FRED:DGS10 DIFF", "SDIAG ACC(SGS:433,12)"],
  help: [
    "Diagnóstico estatístico de qualquer série: retornos de um ativo (preços ajustados por proventos), um id do SERIES (SGS:, FRED:, WB:, …) ou uma expressão do CALC. Transformação: RET log-retornos (padrão para ativos), PCT retornos simples, DIFF primeira diferença, LEVEL o nível, AUTO (padrão para séries) nível se o KPSS não rejeitar estacionariedade, senão a diferença. 1) Distribuição: histograma contra a normal, Q–Q, média, desvio, assimetria e curtose em excesso com erro-padrão teórico (normal) e por bootstrap, Jarque–Bera e D'Agostino K²; com o pacote analysis (instalável sob demanda): Shapiro–Wilk, Lilliefors, Anderson–Darling e ajustes por máxima verossimilhança (normal, t, normal assimétrica, Laplace) ordenados por AIC, com VaR/ES implícitos. 2) Caudas: VaR e ES empíricos a 1% e 5% nas duas caudas contra a normal; índice de cauda de Hill (k = 5% de n, K<n> muda; só quando a cauda tem ≥ 20 valores) com o gráfico de Hill. 3) Dependência: autocorrelação de x e de x² com Ljung–Box (em x² é o teste de McLeod–Li para efeitos ARCH). 4) Memória: expoente de Hurst por R/S (com o viés de amostra pequena de Anis–Lloyd–Peters e a versão corrigida) e por DFA, comparados à faixa de 30 embaralhamentos da própria série; razão de variâncias de Lo–MacKinlay (z robusto a heterocedasticidade); ADF e KPSS. Cada estatística traz a leitura e os limites. Hurst, razão de variâncias e normalidade sobre o NÍVEL de preços não fazem sentido — use retornos.",
    "Statistical diagnostics of any series: a security's returns (dividend-adjusted prices), a SERIES id (SGS:, FRED:, WB:, …) or a CALC expression. Transform: RET log returns (default for securities), PCT simple returns, DIFF first difference, LEVEL the level, AUTO (default for series) level when KPSS does not reject stationarity, else the difference. 1) Distribution: histogram vs normal, Q–Q, mean, s.d., skewness and excess kurtosis with normal-theory and bootstrap standard errors, Jarque–Bera and D'Agostino K²; with the analysis pack (installable on demand): Shapiro–Wilk, Lilliefors, Anderson–Darling and maximum-likelihood fits (normal, t, skew-normal, Laplace) ranked by AIC, with implied VaR/ES. 2) Tails: empirical VaR and ES at 1% and 5% in both tails vs the normal; Hill tail index (k = 5% of n, K<n> changes it; only when the tail has ≥ 20 values) with the Hill plot. 3) Dependence: autocorrelation of x and x² with Ljung–Box (on x² it is the McLeod–Li test for ARCH effects). 4) Memory: Hurst exponent by R/S (with the Anis–Lloyd–Peters small-sample bias and the corrected value) and by DFA, against the band of 30 shuffles of the series itself; Lo–MacKinlay variance ratio (heteroskedasticity-robust z); ADF and KPSS. Every statistic shows its reading and limits. Hurst, variance ratio and normality on price LEVELS are meaningless — use returns.",
  ],
  async render(v) {
    const p = parseTails(v.ctx.tails);
    if (!p.id && !p.expr && v.ctx.security) p.id = v.ctx.security;
    const go = (o: Partial<{ input: string[]; tr: string | undefined; years: string | undefined; k: string | undefined }>) => {
      const input = o.input ?? p.rest;
      const tr = "tr" in o ? o.tr : p.tr, years = "years" in o ? o.years : p.years, k = "k" in o ? o.k : p.k;
      v.retail([...(input.length ? input : p.id ? [p.id] : []), ...(tr ? [tr] : []), ...(years ? [`${years}Y`] : []), ...(k ? [`K${k}`] : [])]);
    };
    const shown = p.expr ?? p.id ?? "";
    const idIn = el("input", { class: "field sd-id", value: shown, placeholder: t("ativo, série ou expressão (PETR4, SGS:433, ACC(SGS:433,12))", "security, series or expression (PETR4, SGS:433, ACC(SGS:433,12))") }) as HTMLInputElement;
    idIn.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const toks = idIn.value.trim().toUpperCase().split(/\s+/).filter(Boolean);
      if (toks.length) go({ input: toks });
    });
    const kIn = el("input", { class: "field num sd-k", value: p.k ?? "", placeholder: "k", title: t("k do índice de Hill (padrão 5% de n)", "Hill index k (default 5% of n)") }) as HTMLInputElement;
    kIn.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const x = kIn.value.trim();
      go({ k: /^\d+$/.test(x) && Number(x) >= 5 ? x : undefined });
    });
    v.tool.replaceChildren(idIn, el("span", { class: "tb-sep" }),
      ...TRS.map((x) => el("button", { class: `chip ${p.tr === x ? "on" : ""}`, title: t(...TR_LABEL[x]), onclick: () => go({ tr: p.tr === x ? undefined : x }) }, x)),
      el("span", { class: "tb-sep" }),
      ...YEARS.map((y) => el("button", { class: `chip ${p.years === y.slice(0, -1) ? "on" : ""}`, title: t("Janela de histórico", "History window"),
        onclick: () => go({ years: p.years === y.slice(0, -1) ? undefined : y.slice(0, -1) }) }, y)),
      el("span", { class: "tb-sep" }), el("span", { class: "cap sd-lbl" }, "Hill k"), kIn);
    if (!p.id && !p.expr) {
      fill(v.body, el("div", { class: "scr-page" }, el("div", { class: "scr-note" },
        t("Informe um ativo, uma série ou uma expressão: SDIAG PETR4 (log-retornos), SDIAG SGS:433 (IPCA mensal), SDIAG ACC(SGS:433,12) (IPCA 12 meses).",
          "Type a security, a series or an expression: SDIAG PETR4 (log returns), SDIAG SGS:433 (monthly IPCA), SDIAG ACC(SGS:433,12) (12-month IPCA)."))));
      return;
    }
    loading(v, t("histórico e estatísticas (bootstrap e embaralhamentos)", "history and statistics (bootstrap and shuffles)"));
    try {
      const d = await api(`/api/mstats?${qs({ id: p.id, expr: p.expr, tr: p.tr, years: p.years, k: p.k })}`, { signal: v.signal });
      v.subtitle(d.label);
      renderDiag(v, d, () => go({}));
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ helpers

const fmtV = (x: number | null | undefined) => (x == null ? "—" : num(x, Math.abs(x) >= 1000 ? 0 : Math.abs(x) >= 10 ? 2 : Math.abs(x) >= 1 ? 3 : 4));
const fmtP = (p: number | null | undefined) => (p == null ? "—" : p < 0.0001 ? "< 0,0001" : num(p, 4));
const pcls = (p: number | null | undefined, lvl = 0.05) => (p == null ? "" : p < lvl ? "down" : "up");
const NS = "http://www.w3.org/2000/svg";
function svgBox(w: number, h: number) {
  const s = document.createElementNS(NS, "svg");
  s.setAttribute("viewBox", `0 0 ${w} ${h}`);
  s.setAttribute("class", "sd-svg");
  // The drawing scales with its column; capped near its own size so the axis text keeps the body's size (a 300-wide
  // Q–Q plot stretched over a 700 px column drew its labels at 2.3× size).
  s.style.maxWidth = `${Math.round(w * 1.35)}px`;
  const add = (tag: string, attrs: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
    if (text != null) e.textContent = text;
    s.append(e);
    return e;
  };
  return { s, add };
}
const fig = (s: SVGSVGElement) => el("div", { class: "sd-fig" }, s);
const tip = (e: Element, text: string) => e.append(Object.assign(document.createElementNS(NS, "title"), { textContent: text }));
/** A statistic's reading (what the number says here) and its limits (what it cannot say). */
const reading = (now: string, limits: string) => el("div", { class: "sd-read" }, el("div", {}, el("b", {}, t("Leitura: ", "Reading: ")), now),
  el("div", { class: "sd-lim" }, el("b", {}, t("Limites: ", "Limits: ")), limits));

interface Ax { L: number; R: number; T: number; B: number; W: number; H: number; x0: number; x1: number; y0: number; y1: number }
function axes(add: ReturnType<typeof svgBox>["add"], a: Ax, xf: (x: number) => string, yf: (y: number) => string, ticks = 5) {
  const X = (x: number) => a.L + ((x - a.x0) / (a.x1 - a.x0 || 1)) * (a.W - a.L - a.R);
  const Y = (y: number) => a.T + (1 - (y - a.y0) / (a.y1 - a.y0 || 1)) * (a.H - a.T - a.B);
  for (let i = 0; i <= ticks; i++) {
    const y = a.y0 + ((a.y1 - a.y0) * i) / ticks, x = a.x0 + ((a.x1 - a.x0) * i) / ticks;
    add("line", { x1: a.L, x2: a.W - a.R, y1: Y(y), y2: Y(y), class: "sd-grid" });
    add("text", { x: a.L - 4, y: Y(y) + 3, "text-anchor": "end", class: "sd-ax" }, yf(y));
    add("text", { x: X(x), y: a.H - 6, "text-anchor": "middle", class: "sd-ax" }, xf(x));
  }
  return { X, Y };
}

// ------------------------------------------------------------------ the screen

function renderDiag(v: View, d: any, again: () => void) {
  const m = d.moments, isRet = d.tr === "RET" || d.tr === "PCT";
  const fx = (x: number | null | undefined, dg = 2) => (x == null ? "—" : isRet ? pct(x, dg) : fmtV(x));
  const jb = d.jarque_bera, k2 = d.dagostino, hl = d.tails.hill_left, hr = d.tails.hill_right;
  const rs = d.memory.rs, dfa = d.memory.dfa, nul = d.memory.null;
  const freq = FREQ[d.freq] ?? [d.freq, d.freq];
  const strip = kvStrip([
    [d.label, `${t(...TR_LABEL[d.tr])} · ${t(...freq)}`],
    ["n", String(d.n)],
    m.ann ? [t("Vol a.a.", "Ann. vol"), pct(m.ann.vol, 1)] : [t("Desvio", "S.d."), fx(m.sd)],
    [t("Assim.", "Skew"), `${num(m.skew, 2)} ± ${num(m.se_boot.skew, 2)}`],
    [t("Curt. exc.", "Ex. kurt"), `${num(m.kurt, 2)} ± ${num(m.se_boot.kurt, 2)}`],
    ["JB p", fmtP(jb.p), jb.p < 0.05 ? "scr-down" : "scr-up"],
    hl?.alpha ? [t("Hill α (perdas)", "Hill α (losses)"), num(hl.alpha, 2)] : null,
    rs ? ["H (R/S corr.)", num(rs.h_corrected, 2)] : null,
    dfa ? ["DFA α", num(dfa.alpha, 2)] : null,
  ], t("± = erro-padrão por bootstrap", "± = bootstrap standard error"));
  const warn = (d.warnings as string[]).map((w) => ({
    level_nonstationary: t("O nível desta série parece não estacionário (KPSS rejeita): normalidade, Hurst e razão de variâncias sobre ele não têm sentido — use DIFF ou RET.",
                           "This series' level looks non-stationary (KPSS rejects): normality, Hurst and variance ratio on it are meaningless — use DIFF or RET."),
    price_levels: t("Nível de PREÇOS: Hurst ≈ 1 e 'não normalidade' aqui só refletem a tendência do passeio aleatório (o erro clássico). Use RET.",
                    "PRICE levels: Hurst ≈ 1 and 'non-normality' here only reflect the random walk's trend (the classic mistake). Use RET."),
    kurtosis_may_not_exist: t("Índice de cauda ≤ 4: a curtose populacional pode não existir — a curtose amostral e o Jarque–Bera ficam instáveis e crescem com n.",
                              "Tail index ≤ 4: the population kurtosis may not exist — the sample kurtosis and Jarque–Bera are unstable and grow with n."),
    max_obs: t("Série longa: só as 5 000 observações mais recentes.", "Long series: only the 5,000 most recent observations."),
  } as Record<string, string>)[w] ?? w);
  const warnBox = warn.length ? el("div", { class: "sd-warn" }, ...warn.map((w) => el("div", {}, `⚠ ${w}`))) : null;
  const autoNote = d.auto ? t(`AUTO escolheu ${d.auto.chosen === "LEVEL" ? "o nível" : "a 1ª diferença"} (KPSS no nível η = ${d.auto.kpss_level ? num(d.auto.kpss_level.stat, 3) : "—"}).`,
                              `AUTO chose ${d.auto.chosen === "LEVEL" ? "the level" : "the 1st difference"} (KPSS on the level η = ${d.auto.kpss_level ? num(d.auto.kpss_level.stat, 3) : "—"}).`) : "";

  // ---- page 1: distribution
  const momRows = [
    { k: t("Média", "Mean"), v: fx(m.mean, 3), se: fx(m.se.mean, 3), sb: fx(m.se_boot.mean, 3),
      r: m.ann ? t(`${pct(m.ann.mean, 1)} a.a. (×${m.ann.per_year}); t = ${num(m.mean / m.se.mean, 2)}`, `${pct(m.ann.mean, 1)} p.a. (×${m.ann.per_year}); t = ${num(m.mean / m.se.mean, 2)}`) : `t = ${num(m.mean / m.se.mean, 2)}` },
    { k: t("Desvio-padrão", "Std. dev."), v: fx(m.sd, 3), se: fx(m.se.sd, 3), sb: fx(m.se_boot.sd, 3), r: m.ann ? t(`${pct(m.ann.vol, 1)} a.a. (×√${m.ann.per_year})`, `${pct(m.ann.vol, 1)} p.a. (×√${m.ann.per_year})`) : "" },
    { k: t("Assimetria (G1)", "Skewness (G1)"), v: num(m.skew, 3), se: num(m.se.skew, 3), sb: num(m.se_boot.skew, 3),
      r: Math.abs(m.skew) < 2 * m.se_boot.skew ? t("indistinguível de 0", "indistinguishable from 0") : m.skew < 0 ? t("cauda esquerda mais longa (quedas maiores)", "longer left tail (bigger falls)") : t("cauda direita mais longa", "longer right tail") },
    { k: t("Curtose em excesso (G2)", "Excess kurtosis (G2)"), v: num(m.kurt, 3), se: num(m.se.kurt, 3), sb: num(m.se_boot.kurt, 3),
      r: m.kurt > 2 * m.se_boot.kurt ? t("caudas mais pesadas que a normal", "heavier tails than the normal") : t("compatível com a normal", "compatible with the normal") },
    { k: t("Mediana · mín · máx", "Median · min · max"), v: `${fx(m.median)} · ${fx(m.min)} · ${fx(m.max)}`, se: "", sb: "", r: "" },
  ];
  const momCols: Col<any>[] = [
    { key: "k", label: t("Momento", "Moment") }, { key: "v", label: t("Valor", "Value"), num: true },
    { key: "se", label: t("EP normal", "SE normal"), num: true, headTitle: t("Erro-padrão sob normalidade (desvio: fórmula robusta de momentos)", "Standard error under normality (s.d.: robust moment formula)") },
    { key: "sb", label: t(`EP bootstrap (B=${m.se_boot.B})`, `SE bootstrap (B=${m.se_boot.B})`), num: true, headTitle: t("Reamostragem iid: não supõe normalidade, mas ignora a dependência temporal", "iid resampling: no normality assumption, but ignores time dependence") },
    { key: "r", label: t("Leitura", "Reading"), cls: () => "muted" },
  ];
  // ---- extras (analysis pack): Shapiro–Wilk, Lilliefors, Anderson–Darling, distribution fits
  const ex = d.extras;
  const dec = (r: any) => (r.reject_5 ? t("rejeita H0 a 5%", "rejects H0 at 5%") : t("não rejeita H0 a 5%", "does not reject H0 at 5%"));
  const FN: Record<string, string> = { norm: t("Normal", "Normal"), t: "Student-t", skewnorm: t("Normal assimétrica", "Skew-normal"), laplace: "Laplace" };
  const parTxt = (f: any) => Object.entries(f.params as Record<string, number>).map(([k, x]) => `${k} = ${k === "df" || k === "a" ? num(x, 2) : fx(x, 3)}`).join(" · ");
  const packHint = () => el("div", { class: "scr-note sd-pack" },
    t("Shapiro–Wilk, Lilliefors, Anderson–Darling e ajustes de distribuição (normal, t, normal assimétrica, Laplace) precisam do pacote analysis. ",
      "Shapiro–Wilk, Lilliefors, Anderson–Darling and distribution fits (normal, t, skew-normal, Laplace) need the analysis pack. "),
    el("a", { href: "#", class: "sd-packlink", onclick: (e: Event) => { e.preventDefault(); void import("../packs").then((m) => m.showPackCard(v, "analysis", again)); } },
      t("Instalar o pacote analysis", "Install the analysis pack")));
  const extrasTitle = t("Shapiro–Wilk · Lilliefors · Anderson–Darling", "Shapiro–Wilk · Lilliefors · Anderson–Darling");
  const extrasBox = () => {
    if (!ex) return box(boxHead(5, extrasTitle), packHint());
    const sw = ex.shapiro, lf = ex.lilliefors, ad = ex.anderson;
    const c5 = ad.error ? null : (ad.critical as any[]).find((c) => Math.abs(c.level - 0.05) < 1e-9);
    const errRow = (lab: string, r: any) => el("tr", {}, el("td", {}, lab), el("td", { colspan: "5", class: "muted" }, t(`erro: ${r.error}`, `error: ${r.error}`)));
    return box(boxHead(5, extrasTitle),
      el("table", { class: "scr-tbl" },
        el("thead", {}, el("tr", {}, el("th", {}, t("Teste", "Test")), el("th", {}, t("Estatística", "Statistic")), el("th", {}, "p"), el("th", {}, "n"), el("th", {}, t("Decisão a 5%", "Decision at 5%")), el("th", {}, t("Detalhe", "Detail")))),
        el("tbody", {},
          sw.error ? errRow("Shapiro–Wilk W", sw) : el("tr", {}, el("td", {}, "Shapiro–Wilk W"), el("td", {}, num(sw.stat, 4)), el("td", { class: pcls(sw.p) }, fmtP(sw.p)), el("td", {}, String(sw.n)), el("td", {}, dec(sw)),
            el("td", {}, sw.subsampled ? t(`1 a cada ${sw.step} valores (limite n ≤ 5000 do algoritmo)`, `every ${sw.step}th value (the algorithm's n ≤ 5000 limit)`) : t("Royston (1992); válido para 3 ≤ n ≤ 5000", "Royston (1992); valid for 3 ≤ n ≤ 5000"))),
          lf.error ? errRow("Lilliefors D", lf) : el("tr", {}, el("td", {}, "Lilliefors D"), el("td", {}, num(lf.stat, 4)), el("td", { class: pcls(lf.p) }, fmtP(lf.p)), el("td", {}, String(lf.n)), el("td", {}, dec(lf)),
            el("td", {}, t(`KS com média e desvio estimados; p por Dallal–Wilkinson (p da tabela: ${fmtP(lf.p_table)})`, `KS with estimated mean and s.d.; Dallal–Wilkinson p (table p: ${fmtP(lf.p_table)})`))),
          ad.error ? errRow("Anderson–Darling A²", ad) : el("tr", {}, el("td", {}, "Anderson–Darling A²"), el("td", {}, num(ad.stat, 3)), el("td", { class: pcls(ad.p) }, fmtP(ad.p)), el("td", {}, String(ad.n)), el("td", {}, dec(ad)),
            el("td", {}, t(`valor crítico a 5%: ${num(c5?.value, 3)} (Stephens)`, `5% critical value: ${num(c5?.value, 3)} (Stephens)`))))),
      reading(t(`H0: a série é normal (média e desvio estimados). SW ${sw.error ? "—" : dec(sw)}; Lilliefors ${lf.error ? "—" : dec(lf)}; A-D ${ad.error ? "—" : dec(ad)}. Graus de liberdade: nenhum (n = tamanho da amostra).`,
                `H0: the series is normal (mean and s.d. estimated). SW ${sw.error ? "—" : dec(sw)}; Lilliefors ${lf.error ? "—" : dec(lf)}; A-D ${ad.error ? "—" : dec(ad)}. Degrees of freedom: none (n = sample size).`),
        t("Shapiro–Wilk costuma ser o mais potente; A-D pesa as caudas; Lilliefors (KS) tem pouca potência. Com n grande qualquer desvio ínfimo é rejeitado (p minúsculo): olhe o tamanho do desvio (Q–Q), não só o p. p de Lilliefors < 0,001 é extrapolação: leia \"< 0,001\". Dependência temporal (GARCH) distorce os p.",
          "Shapiro–Wilk is usually the most powerful; A-D weighs the tails; Lilliefors (KS) has low power. With large n any tiny departure is rejected (tiny p): look at the size of the departure (Q–Q), not just p. A Lilliefors p < 0.001 is an extrapolation: read \"< 0.001\". Time dependence (GARCH) distorts the p-values.")));
  };
  const fitsBox = () => {
    if (!ex) return null;
    if (ex.fit.error || !(ex.fit.fits as any[]).length) return box(boxHead(6, t("Ajuste de distribuições (máxima verossimilhança)", "Distribution fits (maximum likelihood)")),
      el("div", { class: "scr-note" }, t(`erro: ${ex.fit.error ?? "nenhum ajuste convergiu"}`, `error: ${ex.fit.error ?? "no fit converged"}`)));
    const fitRows = (ex.fit.fits as any[]).map((f) => ({ ...f, nm: FN[f.name] ?? f.name, par: parTxt(f) }));
    const fitCols: Col<any>[] = [
      { key: "rank", label: "#", num: true, fmt: (x) => String(x) },
      { key: "nm", label: t("Distribuição", "Distribution") },
      { key: "par", label: t("Parâmetros (MLE)", "Parameters (MLE)"), cls: () => "muted" },
      { key: "loglik", label: "log L", num: true, fmt: (x) => num(x, 1) },
      { key: "aic", label: "AIC", num: true, fmt: (x) => num(x, 1) },
      { key: "delta_aic", label: "ΔAIC", num: true, fmt: (x) => num(x, 1) },
      { key: "bic", label: "BIC", num: true, fmt: (x) => num(x, 1) },
      { key: "ks", label: t("KS (dist.)", "KS (dist.)"), num: true, fmt: (x) => (x == null ? "—" : num(x, 4)), headTitle: t(...(ex.fit.ks_note as [string, string])) },
    ];
    const best = (ex.fit.fits as any[])[0], tfit = (ex.fit.fits as any[]).find((f) => f.name === "t");
    return box(boxHead(6, t("Ajuste de distribuições (máxima verossimilhança)", "Distribution fits (maximum likelihood)")), table(fitRows, fitCols),
      reading(t(`melhor AIC: ${FN[best.name]}${tfit && best.name === "t" ? ` com ${num(tfit.params.df, 1)} graus de liberdade` : ""}. AIC = 2k − 2 log L, BIC = k ln n − 2 log L (k = nº de parâmetros); menor é melhor, ΔAIC > 10 é diferença forte.`,
                `best AIC: ${FN[best.name]}${tfit && best.name === "t" ? ` with ${num(tfit.params.df, 1)} degrees of freedom` : ""}. AIC = 2k − 2 log L, BIC = k ln n − 2 log L (k = number of parameters); lower is better, ΔAIC > 10 is a strong difference.`),
        t("O melhor dos candidatos pode ser ruim em absoluto (veja o Q–Q e a distância KS). A KS é só descritiva: o p seria inválido com parâmetros estimados. Normal-inversa-gaussiana / hiperbólica generalizada ficaram de fora (ajuste numérico instável). Ajuste iid: ignora a aglomeração de volatilidade.",
          "The best of the candidates may still be poor in absolute terms (see the Q–Q and the KS distance). The KS is descriptive only: its p would be invalid with estimated parameters. Normal-inverse-Gaussian / generalized hyperbolic are left out (unstable numerical fit). iid fit: ignores volatility clustering.")));
  };
  const impliedBox = () => {
    if (!ex || ex.fit.error || !(ex.fit.fits as any[]).length) return null;
    const best = (ex.fit.fits as any[])[0];
    if (!Array.isArray(best.implied)) return box(boxHead(4, t(`VaR e ES implícitos no melhor ajuste (${FN[best.name]})`, `VaR and ES implied by the best fit (${FN[best.name]})`)),
      el("div", { class: "scr-note" }, t(`erro: ${best.implied?.error ?? "indisponível"}`, `error: ${best.implied?.error ?? "unavailable"}`)));
    const inf = (x: number | null) => (x == null ? t("∞ / indefinido", "∞ / undefined") : fx(x));
    const rows = (d.tails.levels as any[]).flatMap((l, i) => {
      const im = best.implied[i];
      return [
        { side: t(`Perdas ${pct(l.q, 0)}`, `Losses ${pct(l.q, 0)}`), ev: l.var_left, mv: im.var_left, ee: l.es_left, me: im.es_left },
        { side: t(`Ganhos ${pct(l.q, 0)}`, `Gains ${pct(l.q, 0)}`), ev: l.var_right, mv: im.var_right, ee: l.es_right, me: im.es_right }];
    });
    const cols: Col<any>[] = [
      { key: "side", label: t("Cauda", "Tail") },
      { key: "ev", label: t("VaR empírico", "Empirical VaR"), num: true, fmt: (x) => fx(x) },
      { key: "mv", label: t(`VaR ${FN[best.name]}`, `VaR ${FN[best.name]}`), num: true, fmt: (x) => fx(x) },
      { key: "ee", label: t("ES empírico", "Empirical ES"), num: true, fmt: (x) => fx(x) },
      { key: "me", label: t(`ES ${FN[best.name]}`, `ES ${FN[best.name]}`), num: true, fmt: (x) => inf(x) },
    ];
    return box(boxHead(4, t(`VaR e ES implícitos no melhor ajuste (${FN[best.name]})`, `VaR and ES implied by the best fit (${FN[best.name]})`)), table(rows, cols),
      reading(t("O ajuste paramétrico suaviza a cauda: a 1% o VaR/ES do modelo usa a amostra inteira, não só os poucos pontos além do quantil.", "The parametric fit smooths the tail: at 1% the model VaR/ES uses the whole sample, not only the few points beyond the quantile."),
        t("Vale só se a família descreve bem a cauda (compare com o empírico e com o Hill); ES de t com df ≤ 1 não existe. Por período, iid, sem escalar por √h.", "Only as good as the family's tail (compare with the empirical value and the Hill index); the ES of a t with df ≤ 1 does not exist. Per period, iid, not scaled by √h.")));
  };

  const page1 = () => el("div", { class: "scr-page sd-page" }, warnBox,
    el("div", { class: "sd-two" },
      box(boxHead(1, t("Histograma × normal", "Histogram × normal")), fig(histSvg(d.hist, fx)), el("div", { class: "scr-note" },
        t("Barras: frequência observada; linha: normal com a mesma média e desvio. Pico mais alto e caudas mais grossas que a linha = curtose positiva.",
          "Bars: observed frequency; line: a normal with the same mean and s.d. A taller peak and fatter tails than the line = positive kurtosis."))),
      box(boxHead(2, "Q–Q normal"), fig(qqSvg(d.qq)), el("div", { class: "scr-note" },
        t("Quantis padronizados da amostra contra os da normal (posições de Blom). Pontos acima da diagonal à direita e abaixo à esquerda = caudas pesadas.",
          "Standardised sample quantiles vs normal quantiles (Blom positions). Points above the diagonal on the right and below on the left = heavy tails.")))),
    box(boxHead(3, t("Momentos", "Moments")), table(momRows, momCols),
      reading(t(`Erros-padrão normais da assimetria/curtose valem só sob normalidade; o bootstrap (${num(m.se_boot.kurt / (m.se.kurt || 1), 1)}× o EP normal da curtose aqui) mostra a incerteza real com caudas pesadas.`,
                `Normal-theory SEs of skewness/kurtosis hold only under normality; the bootstrap (${num(m.se_boot.kurt / (m.se.kurt || 1), 1)}× the normal kurtosis SE here) shows the real uncertainty with heavy tails.`),
        t("Momentos amostrais de ordem 3 e 4 são dominados por poucos pontos extremos; com índice de cauda ≤ 4 a curtose não existe e o valor cresce com n. O bootstrap iid ignora a aglomeração de volatilidade (subestima o EP em séries GARCH).",
          "3rd- and 4th-order sample moments are driven by a few extreme points; with a tail index ≤ 4 the kurtosis does not exist and the value grows with n. The iid bootstrap ignores volatility clustering (understates the SE on GARCH-like series)."))),
    box(boxHead(4, t("Normalidade", "Normality")),
      el("table", { class: "scr-tbl" },
        el("thead", {}, el("tr", {}, el("th", {}, t("Teste", "Test")), el("th", {}, t("Estatística", "Statistic")), el("th", {}, "p"), el("th", {}, t("Detalhe", "Detail")))),
        el("tbody", {},
          el("tr", {}, el("td", {}, "Jarque–Bera"), el("td", {}, num(jb.stat, 2)), el("td", { class: pcls(jb.p) }, fmtP(jb.p)), el("td", {}, `χ²(2) · g1 = ${num(m.g1, 3)}, g2 = ${num(m.g2, 3)}`)),
          k2 ? el("tr", {}, el("td", {}, "D'Agostino K²"), el("td", {}, num(k2.stat, 2)), el("td", { class: pcls(k2.p) }, fmtP(k2.p)),
            el("td", {}, `Z(√b1) = ${num(k2.z_skew, 2)} (p ${fmtP(k2.p_skew)}) · Z(b2) = ${num(k2.z_kurt, 2)} (p ${fmtP(k2.p_kurt)})`)) :
            el("tr", {}, el("td", {}, "D'Agostino K²"), el("td", { colspan: "3" }, t("precisa de n ≥ 20", "needs n ≥ 20"))))),
      reading(jb.p < 0.05 ? t("rejeita a normalidade a 5%.", "rejects normality at 5%.") : t("não rejeita a normalidade a 5% (o que não prova que a série seja normal).", "does not reject normality at 5% (which does not prove the series is normal)."),
        t("Ambos usam só assimetria e curtose (não veem bimodalidade, por exemplo). JB é assintótico: rejeita demais com n < 100 e, com milhares de retornos diários, rejeita quase qualquer série — olhe o tamanho do desvio (Q–Q), não só o p. Shapiro–Wilk, Lilliefors e Anderson–Darling: quadro 5 (pacote analysis). Dependência temporal (GARCH) também distorce os p.",
          "Both use only skewness and kurtosis (they miss bimodality, for instance). JB is asymptotic: over-rejects with n < 100 and, with thousands of daily returns, rejects almost any series — look at the size of the departure (Q–Q), not just p. Shapiro–Wilk, Lilliefors and Anderson–Darling: box 5 (analysis pack). Time dependence (GARCH) also distorts the p-values."))),
    extrasBox(), fitsBox());

  // ---- page 2: tails
  const tRows = (d.tails.levels as any[]).flatMap((l) => [
    { side: t(`Perdas ${pct(l.q, 0)}`, `Losses ${pct(l.q, 0)}`), v: l.var_left, es: l.es_left, gv: l.gauss_var_left, ges: l.gauss_es_left, n: l.n_left },
    { side: t(`Ganhos ${pct(l.q, 0)}`, `Gains ${pct(l.q, 0)}`), v: l.var_right, es: l.es_right, gv: l.gauss_var_right, ges: l.gauss_es_right, n: l.n_right }]);
  const tCols: Col<any>[] = [
    { key: "side", label: t("Cauda", "Tail") },
    { key: "v", label: t("VaR empírico", "Empirical VaR"), num: true, fmt: (x) => fx(x) },
    { key: "gv", label: t("VaR normal", "Normal VaR"), num: true, fmt: (x) => fx(x) },
    { key: "es", label: t("ES empírico", "Empirical ES"), num: true, fmt: (x) => fx(x) },
    { key: "ges", label: t("ES normal", "Normal ES"), num: true, fmt: (x) => fx(x) },
    { key: "ratio", label: "ES ÷ normal", num: true, raw: (r) => (r.ges ? r.es / r.ges : null), fmt: (_, r) => (r.ges ? num(r.es / r.ges, 2) : "—") },
    { key: "n", label: t("Pontos além", "Points beyond"), num: true, fmt: (x) => num(x, 0), headTitle: t("Quantas observações sustentam a estimativa", "How many observations support the estimate") },
  ];
  const hillRow = (lab: string, h: any) => (h ? el("tr", {}, el("td", {}, lab), el("td", {}, num(h.alpha, 2)), el("td", {}, `± ${num(h.se, 2)}`),
    el("td", {}, `${h.k} (${pct(h.share, 1)})`), el("td", {}, fx(h.threshold))) : el("tr", {}, el("td", {}, lab), el("td", { colspan: "4" }, t("cauda curta demais (< 20 valores ou k > metade deles)", "tail too short (< 20 values or k > half of them)"))));
  const alpha = hl?.alpha;
  const page2 = () => el("div", { class: "scr-page sd-page" },
    box(boxHead(1, t("VaR e ES (por período)", "VaR and ES (per period)")), table(tRows, tCols),
      reading(tRows[0].gv ? t(`a ${pct(0.01, 0)}, o ES empírico das perdas é ${num(tRows[0].es / tRows[0].ges, 2)}× o da normal.`, `at ${pct(0.01, 0)}, the empirical loss ES is ${num(tRows[0].es / tRows[0].ges, 2)}× the normal one.`) : "",
        t("Histórico (sem modelo): supõe que o passado representa o futuro e que as observações são intercambiáveis; a 1% repousa em poucos pontos (coluna à direita). Por período da série (diário para ativos), sem escalar por √h.",
          "Historical (model-free): assumes the past represents the future and that observations are exchangeable; at 1% it rests on few points (right column). Per period of the series (daily for securities), not scaled by √h."))),
    el("div", { class: "sd-two" },
      box(boxHead(2, t("Índice de cauda de Hill", "Hill tail index")),
        el("table", { class: "scr-tbl" },
          el("thead", {}, el("tr", {}, el("th", {}, t("Cauda", "Tail")), el("th", {}, "α"), el("th", {}, t("EP", "SE")), el("th", {}, "k"), el("th", {}, t("Limiar (x − média)", "Threshold (x − mean)")))),
          el("tbody", {}, hillRow(t("Perdas", "Losses"), hl), hillRow(t("Ganhos", "Gains"), hr))),
        reading(alpha == null ? "—" : alpha <= 2 ? t("α ≤ 2: variância possivelmente infinita — desvio-padrão e VaR normal enganam.", "α ≤ 2: possibly infinite variance — the s.d. and normal VaR mislead.")
          : alpha <= 4 ? t(`α = ${num(alpha, 1)}: variância finita mas curtose possivelmente infinita (típico de ações: 2,5–4).`, `α = ${num(alpha, 1)}: finite variance but possibly infinite kurtosis (typical of stocks: 2.5–4).`)
          : t(`α = ${num(alpha, 1)}: cauda relativamente fina; valores altos e instáveis no gráfico sugerem cauda não-Pareto (ex.: normal).`, `α = ${num(alpha, 1)}: relatively thin tail; high, drifting values in the plot suggest a non-Pareto tail (e.g. normal).`),
          t("Supõe cauda de Pareto e observações iid; muda com k (veja o gráfico: procure um trecho estável). Aglomeração de volatilidade e amostras curtas viesam α. K<n> na linha de comando muda o k.",
            "Assumes a Pareto tail and iid draws; changes with k (see the plot: look for a stable stretch). Volatility clustering and short samples bias α. K<n> on the command line changes k."))),
      box(boxHead(3, t("Gráfico de Hill (perdas)", "Hill plot (losses)")), hl ? fig(hillSvg(hl)) : el("div", { class: "scr-note" }, "—"))),
    impliedBox());

  // ---- page 3: dependence
  const dep = d.dependence;
  const lbRow = (lab: string, r: any) => el("tr", {}, el("td", {}, lab), el("td", {}, String(r.lags)), el("td", {}, num(r.q, 2)), el("td", { class: pcls(r.p) }, fmtP(r.p)));
  const lb10 = dep.ljung_box.find((r: any) => r.lags === 10) ?? dep.ljung_box[0], ml10 = dep.mcleod_li.find((r: any) => r.lags === 10) ?? dep.mcleod_li[0];
  const page3 = () => el("div", { class: "scr-page sd-page" },
    el("div", { class: "sd-two" },
      box(boxHead(1, t("ACF de x", "ACF of x")), fig(acfSvg(dep.acf, dep.band))),
      box(boxHead(2, t("ACF de x² (volatilidade)", "ACF of x² (volatility)")), fig(acfSvg(dep.acf_sq, dep.band)))),
    box(boxHead(3, "Ljung–Box / McLeod–Li"),
      el("table", { class: "scr-tbl" },
        el("thead", {}, el("tr", {}, el("th", {}, t("Série", "Series")), el("th", {}, t("Defasagens", "Lags")), el("th", {}, "Q"), el("th", {}, "p"))),
        el("tbody", {}, ...dep.ljung_box.map((r: any) => lbRow("x", r)), ...dep.mcleod_li.map((r: any) => lbRow("x² (McLeod–Li)", r)))),
      reading([
        lb10 ? (lb10.p < 0.05 ? t("x tem autocorrelação significativa (previsibilidade linear, ou efeito de microestrutura/negociação esparsa); ", "x has significant autocorrelation (linear predictability, or microstructure / thin-trading effects); ")
                              : t("sem autocorrelação significativa em x; ", "no significant autocorrelation in x; ")) : "",
        ml10 ? (ml10.p < 0.05 ? t("x² autocorrelacionado: volatilidade em aglomerados (efeito ARCH/GARCH — veja GARCH).", "x² autocorrelated: volatility comes in clusters (ARCH/GARCH effect — see GARCH).")
                              : t("x² sem autocorrelação: sem sinal de aglomeração de volatilidade.", "x² uncorrelated: no sign of volatility clustering.")) : ""].join(""),
        t(`Faixa ±1,96/√n = ±${num(dep.band, 3)} supõe ruído branco iid: com heterocedasticidade condicional (GARCH) ela é estreita demais e o Ljung–Box de x rejeita em excesso. Autocorrelação linear não capta dependência não linear.`,
          `The ±1.96/√n = ±${num(dep.band, 3)} band assumes iid white noise: with conditional heteroskedasticity (GARCH) it is too narrow and Ljung–Box on x over-rejects. Linear autocorrelation misses non-linear dependence.`))));

  // ---- page 4: memory
  const vrRows = (d.memory.vr as any[]).map((r) => ({ ...r }));
  const vrCols: Col<any>[] = [
    { key: "q", label: "q", num: true, fmt: (x) => String(x) },
    { key: "vr", label: "VR(q)", num: true, fmt: (x) => num(x, 3) },
    { key: "z", label: "z (iid)", num: true, fmt: (x) => num(x, 2) },
    { key: "p", label: "p", num: true, fmt: (x) => fmtP(x), cls: (x) => pcls(x) },
    { key: "z_robust", label: t("z* (robusto)", "z* (robust)"), num: true, fmt: (x) => num(x, 2) },
    { key: "p_robust", label: "p*", num: true, fmt: (x) => fmtP(x), cls: (x) => pcls(x) },
  ];
  const v2 = vrRows[0];
  const vsig = vrRows.filter((r) => r.p_robust != null && r.p_robust < 0.05), vs = vsig[0];
  const inBand = (h: number, b: number[] | undefined) => (b ? h >= b[0] && h <= b[2] : null);
  const rsIn = rs && nul ? inBand(rs.h, nul.rs) : null, dfaIn = dfa && nul ? inBand(dfa.alpha, nul.dfa) : null;
  const stat = d.stationarity;
  const page4 = () => el("div", { class: "scr-page sd-page" }, d.memory.increments ? null : warnBox,
    el("div", { class: "sd-two" },
      box(boxHead(1, t("Expoente de Hurst", "Hurst exponent")),
        el("table", { class: "scr-tbl" },
          el("thead", {}, el("tr", {}, el("th", {}, t("Método", "Method")), el("th", {}, t("Valor", "Value")), el("th", {}, t("Faixa nula 5–95% (embaralhado)", "Null band 5–95% (shuffled)")))),
          el("tbody", {},
            rs ? el("tr", {}, el("td", {}, t("R/S clássico", "Classical R/S")), el("td", {}, num(rs.h, 3)), el("td", {}, nul ? `${num(nul.rs[0], 3)} – ${num(nul.rs[2], 3)}` : "—")) : null,
            rs ? el("tr", {}, el("td", {}, t("E[R/S] iid (viés)", "iid E[R/S] (bias)")), el("td", {}, num(rs.h_iid, 3)), el("td", {}, "Anis–Lloyd–Peters")) : null,
            rs ? el("tr", {}, el("td", {}, t("R/S corrigido", "Corrected R/S")), el("td", {}, num(rs.h_corrected, 3)), el("td", {}, "0,5 + (H − H iid)")) : null,
            dfa ? el("tr", {}, el("td", {}, "DFA-1 α"), el("td", {}, num(dfa.alpha, 3)), el("td", {}, nul ? `${num(nul.dfa[0], 3)} – ${num(nul.dfa[2], 3)}` : "—")) : null,
            !rs && !dfa ? el("tr", {}, el("td", { colspan: "3" }, t("série curta demais (precisa de ≥ 40 pontos)", "series too short (needs ≥ 40 points)"))) : null)),
        reading(rs ? (rsIn && dfaIn ? t("dentro da faixa dos embaralhamentos: sem evidência de memória (H ≈ 0,5).", "inside the shuffle band: no evidence of memory (H ≈ 0.5).")
              : (rs.h > (nul?.rs[2] ?? 0.6) ? t("acima da faixa: persistência — mas autocorrelação de curto prazo (AR) ou aglomeração também elevam H nesta amostra; não é prova de memória longa.",
                                                 "above the band: persistence — but short-range autocorrelation (AR) or clustering also lift H at this sample size; not proof of long memory.")
                                              : t("abaixo da faixa: antipersistência (reversão).", "below the band: anti-persistence (reversion)."))) : "—",
          t("R/S clássico é viesado para cima em amostras pequenas (≈ 0,55–0,6 para ruído branco); a versão corrigida subtrai a expectativa iid. DFA é menos viesado mas sensível às escalas usadas. Ambos sobre RETORNOS (ou diferenças): sobre preços dão ≈ 1 / 1,5 por construção.",
            "Classical R/S is biased upward in small samples (≈ 0.55–0.6 for white noise); the corrected value subtracts the iid expectation. DFA is less biased but sensitive to the scales used. Both on RETURNS (or differences): on prices they give ≈ 1 / 1.5 by construction."))),
      box(boxHead(2, "log R/S × log n"), rs ? fig(rsSvg(rs, dfa)) : el("div", { class: "scr-note" }, "—"))),
    box(boxHead(3, t("Razão de variâncias (Lo–MacKinlay)", "Variance ratio (Lo–MacKinlay)")), vrRows.length ? table(vrRows, vrCols) : el("div", { class: "scr-note" }, "—"),
      reading(v2 ? (vs ? (vs.vr > 1 ? t(`VR(${vs.q}) = ${num(vs.vr, 2)} > 1 com z* significativo a 5%: autocorrelação positiva até ${vs.q} períodos (momento).`, `VR(${vs.q}) = ${num(vs.vr, 2)} > 1 with z* significant at 5%: positive autocorrelation up to ${vs.q} periods (momentum).`)
                                 : t(`VR(${vs.q}) = ${num(vs.vr, 2)} < 1 com z* significativo a 5%: reversão à média até ${vs.q} períodos.`, `VR(${vs.q}) = ${num(vs.vr, 2)} < 1 with z* significant at 5%: mean reversion up to ${vs.q} periods.`))
                         + (vsig.length < vrRows.length ? t(` Os demais q não são significativos; com ${vrRows.length} testes, um p* isolado perto de 0,05 pode ser acaso.`, ` The other q are not significant; with ${vrRows.length} tests, a lone p* near 0.05 may be chance.`) : "")
                    : t("VR ≈ 1 em todos os q (z* não significativo): compatível com passeio aleatório.", "VR ≈ 1 at every q (z* not significant): compatible with a random walk.")) : "—",
        t("Só faz sentido sobre incrementos (retornos/diferenças). VR(q) − 1 ≈ soma ponderada das autocorrelações até q − 1. Use z* (robusto a heterocedasticidade); vários q testados ao mesmo tempo inflam o erro tipo I.",
          "Only meaningful on increments (returns/differences). VR(q) − 1 ≈ a weighted sum of autocorrelations up to q − 1. Use z* (heteroskedasticity-robust); testing several q at once inflates the type-I error."))),
    box(boxHead(4, t("Estacionariedade da série analisada", "Stationarity of the analysed series")),
      el("table", { class: "scr-tbl" },
        el("thead", {}, el("tr", {}, el("th", {}, "ADF τ"), el("th", {}, "ADF p"), el("th", {}, "KPSS η"), el("th", {}, "KPSS p"))),
        el("tbody", {}, el("tr", {}, el("td", {}, stat.adf ? num(stat.adf.stat, 2) : "—"), el("td", {}, stat.adf ? fmtP(stat.adf.p) : "—"),
          el("td", {}, stat.kpss ? num(stat.kpss.stat, 3) : "—"),
          el("td", {}, stat.kpss ? (stat.kpss.p >= 0.1 ? "≥ 0,10" : stat.kpss.p <= 0.01 ? "≤ 0,01" : num(stat.kpss.p, 3)) : "—")))),
      el("div", { class: "scr-note" }, t("ADF: H0 = raiz unitária (rejeita se τ < −2,86 a 5%). KPSS: H0 = estacionária (rejeita se η > 0,463). ", "ADF: H0 = unit root (rejected if τ < −2.86 at 5%). KPSS: H0 = stationary (rejected if η > 0.463). "), autoNote)));

  const tabs = pageTabs(v, [
    { label: t("Distribuição", "Distribution"), build: page1 },
    { label: t("Caudas", "Tails"), build: page2 },
    { label: t("Dependência", "Dependence"), build: page3 },
    { label: t("Memória", "Memory"), build: page4 },
  ], { strip, key: "sdiag" });
  fill(v.body, tabs.el);
  v.setExport(() => ({ name: `SDIAG_${String(d.id).replace(/[^A-Za-z0-9]+/g, "_")}_${d.tr}`, header: ["date", "x"],
    rows: (d.x_dates as string[]).map((dt, i) => [dt, d.x[i]]) }));
  v.status({ source: `${d.source ?? d.kind} · SDIAG (${ex ? "stdlib + analysis" : "stdlib"})`,
             base: t(`${d.n} obs. ${freq[0]} · ${date(d.first)} → ${date(d.last)} · ${TR_LABEL[d.tr][0]}`, `${d.n} ${freq[1]} obs. · ${date(d.first)} → ${date(d.last)} · ${TR_LABEL[d.tr][1]}`),
             badge: d.stale ? "stale" : "fresh", badgeText: t("calculado", "computed") });
}

// ------------------------------------------------------------------ charts (SVG, theme tokens through CSS classes)

function histSvg(h: { edges: number[]; counts: number[]; normal: number[] | null }, fx: (x: number) => string): SVGSVGElement {
  const { s, add } = svgBox(460, 220);
  const top = Math.max(...h.counts, ...(h.normal ?? [0])) * 1.08 || 1;
  const a: Ax = { L: 36, R: 8, T: 8, B: 22, W: 460, H: 220, x0: h.edges[0], x1: h.edges[h.edges.length - 1], y0: 0, y1: top };
  const { X, Y } = axes(add, a, (x) => fx(x), (y) => num(y, 0), 4);
  h.counts.forEach((c, i) => {
    const x0 = X(h.edges[i]), x1 = X(h.edges[i + 1]);
    tip(add("rect", { x: x0 + 0.5, y: Y(c), width: Math.max(0.5, x1 - x0 - 1), height: Math.max(0, Y(0) - Y(c)), class: "sd-bar" }),
      `${fx(h.edges[i])} … ${fx(h.edges[i + 1])}: ${c}${h.normal ? ` (${t("normal", "normal")} ${num(h.normal[i], 1)})` : ""}`);
  });
  if (h.normal) add("polyline", { points: h.normal.map((y, i) => `${((X(h.edges[i]) + X(h.edges[i + 1])) / 2).toFixed(1)},${Y(y).toFixed(1)}`).join(" "), class: "sd-line" });
  return s;
}

function qqSvg(pts: [number, number][]): SVGSVGElement {
  const { s, add } = svgBox(300, 220);
  const lim = Math.max(3, ...pts.map((p) => Math.max(Math.abs(p[0]), Math.abs(p[1])))) * 1.05;
  const a: Ax = { L: 30, R: 8, T: 8, B: 22, W: 300, H: 220, x0: -lim, x1: lim, y0: -lim, y1: lim };
  const { X, Y } = axes(add, a, (x) => num(x, 0), (y) => num(y, 0), 4);
  add("line", { x1: X(-lim), y1: Y(-lim), x2: X(lim), y2: Y(lim), class: "sd-ref" });
  for (const [z, q] of pts) add("circle", { cx: X(z), cy: Y(q), r: 1.8, class: "sd-dot" });
  return s;
}

function acfSvg(r: number[], band: number): SVGSVGElement {
  const { s, add } = svgBox(460, 170);
  const top = Math.max(0.2, band * 1.4, ...r.map((x) => Math.abs(x)));
  const L = 34, R = 8, T = 8, B = 20, W = 460, H = 170;
  const Y = (x: number) => T + ((top - x) / (2 * top)) * (H - T - B);
  const bw = (W - L - R) / Math.max(1, r.length);
  for (const g of [-top, 0, top]) {
    add("line", { x1: L, x2: W - R, y1: Y(g), y2: Y(g), class: g === 0 ? "sd-zero" : "sd-grid" });
    add("text", { x: L - 4, y: Y(g) + 3, "text-anchor": "end", class: "sd-ax" }, num(g, 2));
  }
  for (const b of [band, -band]) add("line", { x1: L, x2: W - R, y1: Y(b), y2: Y(b), class: "sd-band" });
  r.forEach((x, i) => {
    const x0 = L + i * bw + bw * 0.2;
    tip(add("rect", { x: x0, y: Math.min(Y(x), Y(0)), width: bw * 0.6, height: Math.max(1, Math.abs(Y(x) - Y(0))), class: Math.abs(x) > band ? "sd-bar sd-out" : "sd-bar" }),
      `lag ${i + 1}: ${num(x, 3)}`);
    if (r.length <= 24 || (i + 1) % 5 === 0) add("text", { x: x0 + bw * 0.3, y: H - 6, "text-anchor": "middle", class: "sd-ax" }, String(i + 1));
  });
  return s;
}

function hillSvg(h: { k: number; alpha: number; plot: [number, number][] }): SVGSVGElement {
  const { s, add } = svgBox(460, 200);
  const ys = h.plot.map((p) => p[1]);
  const lo = Math.max(0, Math.min(...ys) * 0.9), hi = Math.min(Math.max(...ys) * 1.05, Math.max(8, h.alpha * 2));
  const a: Ax = { L: 34, R: 8, T: 8, B: 22, W: 460, H: 200, x0: h.plot[0][0], x1: h.plot[h.plot.length - 1][0], y0: lo, y1: hi };
  const { X, Y } = axes(add, a, (x) => num(x, 0), (y) => num(y, 1), 4);
  add("polyline", { points: h.plot.filter((p) => p[1] <= hi).map((p) => `${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join(" "), class: "sd-line" });
  for (const ref of [2, 4]) if (ref > lo && ref < hi) add("line", { x1: a.L, x2: a.W - a.R, y1: Y(ref), y2: Y(ref), class: "sd-band" });
  add("line", { x1: X(h.k), x2: X(h.k), y1: a.T, y2: a.H - a.B, class: "sd-ref" });
  add("text", { x: X(h.k) + 4, y: a.T + 10, class: "sd-ax" }, `k = ${h.k} · α = ${num(h.alpha, 2)}`);
  return s;
}

function rsSvg(rs: { h: number; points: [number, number, number][] }, dfa: { alpha: number; points: [number, number][] } | null): SVGSVGElement {
  const { s, add } = svgBox(360, 220);
  const lx = rs.points.map((p) => Math.log10(p[0]));
  const ly = [...rs.points.flatMap((p) => [Math.log10(p[1]), Math.log10(p[2])])];
  const a: Ax = { L: 34, R: 8, T: 8, B: 22, W: 360, H: 220, x0: Math.min(...lx), x1: Math.max(...lx), y0: Math.min(...ly) - 0.05, y1: Math.max(...ly) + 0.05 };
  const { X, Y } = axes(add, a, (x) => num(Math.pow(10, x), 0), (y) => num(Math.pow(10, y), 1), 4);
  add("polyline", { points: rs.points.map((p) => `${X(Math.log10(p[0])).toFixed(1)},${Y(Math.log10(p[2])).toFixed(1)}`).join(" "), class: "sd-ref" });
  for (const p of rs.points) tip(add("circle", { cx: X(Math.log10(p[0])), cy: Y(Math.log10(p[1])), r: 3, class: "sd-dot" }), `n = ${p[0]}: R/S ${num(p[1], 2)} · E[R/S] iid ${num(p[2], 2)}`);
  add("text", { x: a.L + 4, y: a.T + 10, class: "sd-ax" }, `● R/S (H = ${num(rs.h, 2)})   — E[R/S] iid${dfa ? `   DFA α = ${num(dfa.alpha, 2)}` : ""}`);
  return s;
}
