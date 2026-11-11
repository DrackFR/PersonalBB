// HRH — historical return distribution of a security (worker retstats.py, GET /api/hrh/<ticker>). Reference 29:
// toolbar of parameters + Histogram | Q-Q + export; name line; stats strip; the latest-return line; histogram (red
// below zero, green above) with the fitted normal and the mean; a right rail with SIGMA and the DISTRIBUTION /
// NORMALITY / TAILS / QUANTILES / SAMPLE sections; a price / return series chart at the bottom.
//   HRH <TICKER> [DAILY|WEEKLY|MONTHLY] [3M|6M|1Y|2Y|3Y|5Y|10Y|MAX] [C<n>] [B<n>] [LOG] [CL90|CL95|CL98|CL99] [QQ]
import "./hrh.css";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError } from "../ui";

type N = number | null | undefined;
const NS = "http://www.w3.org/2000/svg";

// ---------------------------------------------------------------- shared drawing helpers (STAT imports them)

/** An SVG element with attributes (and text). */
export function sv(tag: string, attrs: Record<string, string | number | null | undefined>, text?: string): SVGElement {
  const e = document.createElementNS(NS, tag);
  for (const [k, x] of Object.entries(attrs)) if (x != null) e.setAttribute(k, String(x));
  if (text != null) e.textContent = text;
  return e;
}

/** A chart drawn at the host's real pixel size (text stays at body size) and redrawn when the host resizes.
 *  Colours come from CSS classes on tokens, so a theme change repaints without a redraw. */
export function liveSvg(v: View, cls: string, draw: (svg: SVGSVGElement, w: number, h: number) => void): HTMLElement {
  const host = el("div", { class: `rs-plot ${cls}` });
  let frame = 0, lw = 0, lh = 0;
  const paint = () => {
    frame = 0;
    const w = Math.floor(host.clientWidth), h = Math.floor(host.clientHeight);
    if (w < 40 || h < 40 || (w === lw && h === lh)) return;
    lw = w; lh = h;
    const svg = sv("svg", { width: w, height: h, viewBox: `0 0 ${w} ${h}`, role: "img" }) as SVGSVGElement;
    draw(svg, w, h);
    host.replaceChildren(svg);
  };
  const ro = new ResizeObserver(() => { if (!frame) frame = requestAnimationFrame(paint); });
  ro.observe(host);
  v.onDispose(() => { ro.disconnect(); cancelAnimationFrame(frame); });
  return host;
}

/** About n "nice" ticks between lo and hi. */
export function niceTicks(lo: number, hi: number, n = 6): number[] {
  const span = hi - lo || Math.abs(hi) || 1;
  const raw = span / n;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((s) => s >= raw) ?? 10 * mag;
  const out: number[] = [];
  for (let x = Math.ceil(lo / step) * step; x <= hi + step * 1e-9; x += step) out.push(Math.round(x / step) * step || 0);  // || 0: no "-0"
  return out;
}

/** Signed percentage of a fraction ("+0.1150%"). */
export const spct = (x: N, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x * 100, d)}%`);
export const pc = (x: N, d = 2) => (x == null ? "—" : `${num(x * 100, d)}%`);

/** Date-axis ticks: about n evenly spaced indices, labelled yyyy-mm. */
export function dateTicks(dates: string[], n = 6): number[] {
  if (dates.length < 2) return [0];
  return Array.from({ length: n }, (_, i) => Math.round((i * (dates.length - 1)) / (n - 1)));
}

/** One label / value row (kit .kvt); `cls` colours the value. */
export const kvt = (k: string, val: string, cls = "", title?: string) =>
  el("div", { class: "kvt", title }, el("span", {}, k), el("span", { class: `${cls}${val === "—" ? " missing" : ""}`.trim() }, val));

// ---------------------------------------------------------------- tails

const FREQS = ["D", "W", "M"];
/** Command-line words for the frequency ("W" alone is the Monitor function). */
const FREQ_WORD: Record<string, string> = { D: "DAILY", W: "WEEKLY", M: "MONTHLY" };
const WORD_FREQ: Record<string, string> = { DAILY: "D", WEEKLY: "W", MONTHLY: "M", DIARIO: "D", SEMANAL: "W", MENSAL: "M" };
const PERIODS = ["3M", "6M", "1Y", "2Y", "3Y", "5Y", "10Y", "MAX"];
const CLS = ["CL90", "CL95", "CL98", "CL99"];
const BINS = ["AUTO", "B12", "B24", "B36", "B48", "B60"];
const FREQ_UNIT: Record<string, [string, string]> = { D: ["dia", "day"], W: ["semana", "week"], M: ["mês", "month"] };
const FREQ_ADJ: Record<string, [string, string]> = { D: ["diários", "daily"], W: ["semanais", "weekly"], M: ["mensais", "monthly"] };

interface P { freq: string; period: string; calc: number; bins: string; log: boolean; cl: string; qq: boolean }
function parse(tails: string[]): P {
  const u = tails.map((x) => x.toUpperCase());
  const c = u.find((x) => /^C\d+$/.test(x) && !CLS.includes(x));
  const b = u.find((x) => /^B\d+$/.test(x));
  const fw = u.find((x) => WORD_FREQ[x]);
  return { freq: fw ? WORD_FREQ[fw] : "D", period: u.find((x) => PERIODS.includes(x)) ?? "1Y",
           calc: c ? Math.min(60, Math.max(1, Number(c.slice(1)))) : 1, bins: b ?? "AUTO", log: u.includes("LOG"),
           cl: u.find((x) => CLS.includes(x)) ?? "CL95", qq: u.includes("QQ") };
}
const toTails = (p: P) => [p.freq !== "D" ? FREQ_WORD[p.freq] : "", p.period !== "1Y" ? p.period : "", p.calc !== 1 ? `C${p.calc}` : "",
  p.bins !== "AUTO" ? p.bins : "", p.log ? "LOG" : "", p.cl !== "CL95" ? p.cl : "", p.qq ? "QQ" : ""].filter(Boolean);

const memo = new Map<string, { at: number; d: any }>();

register({
  name: "HRH",
  title: ["Distribuição histórica de retornos", "Historical return distribution"],
  needsSecurity: true,
  aliases: ["RETDIST"],
  tails: [...Object.keys(WORD_FREQ), ...PERIODS, ...CLS, "LOG", "SIMPLE", "QQ", "AUTO"],
  usage: "<TICKER> HRH [DAILY|WEEKLY|MONTHLY] [3M…MAX] [C<n>] [B<n>] [LOG] [CL90|CL95|CL98|CL99] [QQ]",
  examples: ["PETR4 HRH", "VALE3 HRH WEEKLY 5Y", "AAPL US HRH 2Y LOG", "DEMO3 HRH"],
  help: [
    "Distribuição histórica dos retornos de um ativo (preços ajustados por proventos): histograma contra a normal ajustada, Q–Q, estatísticas e o retorno mais recente situado na distribuição. Retorno simples P_t/P_{t−c} − 1 ou log ln(P_t/P_{t−c}) sobre c períodos (Calc; c > 1 dá retornos sobrepostos), amostrados por dia, semana (último fechamento da semana) ou mês. Média, mediana, σ amostral (n − 1), vol anualizada σ·√(períodos por ano / c) (252 pregões, 365 cripto, 52 semanas, 12 meses), assimetria G1 e curtose em excesso G2. Normalidade: Anderson–Darling A*² = A²(1 + 0,75/n + 2,25/n²) com o p de D'Agostino–Stephens; χ² de aderência nas classes do histograma contra a normal (classes unidas até esperar ≥ 5; ndf = classes − 3) e seu CL = P(χ² ≤ valor); Jarque–Bera. Normal ao nível CL: p do A–D > 1 − CL; CL do χ² < CL. Caudas: parcela além de média ± kσ contra 2(1 − Φ(k)) da normal. Quantis 1/5/95/99%: amostra (interpolação linear) contra média + z·σ. Retorno mais recente: percentil na amostra, distância em σ, quantas observações foram ao menos tão longe na mesma direção e quantas a normal esperaria n·(1 − Φ(|z|)). Classes: automático (Freedman–Diaconis, 10 a 60) ou fixo. Dado ausente nunca vira zero.",
    "Historical distribution of a security's returns (dividend-adjusted prices): histogram against the fitted normal, Q–Q, statistics and the latest return placed in the distribution. Simple return P_t/P_{t−c} − 1 or log ln(P_t/P_{t−c}) over c periods (Calc; c > 1 gives overlapping returns), sampled daily, weekly (last close of the week) or monthly. Mean, median, sample σ (n − 1), annualised vol σ·√(periods per year / c) (252 sessions, 365 crypto, 52 weeks, 12 months), skewness G1 and excess kurtosis G2. Normality: Anderson–Darling A*² = A²(1 + 0.75/n + 2.25/n²) with the D'Agostino–Stephens p; χ² goodness of fit on the histogram classes against the normal (classes merged until each expects ≥ 5; ndf = classes − 3) and its CL = P(χ² ≤ value); Jarque–Bera. Normal at level CL: A–D p > 1 − CL; χ² CL < CL. Tails: share beyond mean ± kσ against the normal's 2(1 − Φ(k)). Quantiles 1/5/95/99%: sample (linear interpolation) against mean + z·σ. Latest return: its percentile in the sample, its distance in σ, how many observations were at least as far in the same direction and how many the normal would expect, n·(1 − Φ(|z|)). Bins: automatic (Freedman–Diaconis, 10 to 60) or fixed. Missing data never becomes zero.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    const p = parse(v.ctx.tails);
    const go = (o: Partial<P>) => v.retail(toTails({ ...p, ...o }));
    const sel = (cur: string, opts: [string, string][], on: (x: string) => void, title: string) =>
      el("select", { class: "field", title, onchange: (e: Event) => on((e.target as HTMLSelectElement).value) },
        ...opts.map(([val, lab]) => el("option", { value: val, selected: val === cur }, lab)));
    const calcIn = el("input", { class: "field num hrh-calc", value: String(p.calc), inputmode: "numeric",
      title: t("Horizonte do retorno em períodos (1–60)", "Return horizon in periods (1–60)") }) as HTMLInputElement;
    calcIn.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const c = Number(calcIn.value);
      if (Number.isInteger(c) && c >= 1 && c <= 60) go({ calc: c });
    });
    const plotBtns = [["hist", t("Histograma", "Histogram")], ["qq", "Q-Q"]].map(([k, lab]) =>
      el("button", { type: "button", class: (k === "qq") === p.qq ? "on" : "", "aria-pressed": String((k === "qq") === p.qq),
                     onclick: () => go({ qq: k === "qq" }) }, lab));
    const dl = el("button", { class: "ibtn", title: t("Exportar CSV", "Export CSV"), "aria-label": t("Exportar CSV", "Export CSV"),
                              onclick: () => v.exportCsv?.() });
    dl.append(sv("svg", { viewBox: "0 0 16 16", fill: "none", stroke: "currentColor", "stroke-width": 1.4, "stroke-linecap": "round", "stroke-linejoin": "round" }));
    dl.firstElementChild!.append(sv("path", { d: "M8 2.5v7M5 6.8 8 9.8l3-3M3 11v2.5h10V11" }));
    v.tool.replaceChildren(
      sel(p.freq, FREQS.map((f) => [f, t(...({ D: ["Diário", "Daily"], W: ["Semanal", "Weekly"], M: ["Mensal", "Monthly"] } as Record<string, [string, string]>)[f])]),
        (x) => go({ freq: x }), t("Frequência", "Frequency")),
      sel(p.period, PERIODS.map((x) => [x, x]), (x) => go({ period: x }), t("Período", "Period")),
      el("label", {}, t("Calc", "Calc"), calcIn, el("span", { class: "muted" }, t(...FREQ_UNIT[p.freq]))),
      sel(p.bins, BINS.map((b) => [b, b === "AUTO" ? t("Classes auto", "Auto bins") : t(`${b.slice(1)} classes`, `${b.slice(1)} bins`)]),
        (x) => go({ bins: x }), t("Classes do histograma", "Histogram bins")),
      sel(p.log ? "LOG" : "SIMPLE", [["SIMPLE", t("Simples", "Simple")], ["LOG", "Log"]], (x) => go({ log: x === "LOG" }), t("Tipo de retorno", "Return type")),
      sel(p.cl, CLS.map((c) => [c, `CL 0.${c.slice(2)}`]), (x) => go({ cl: x }), t("Nível de confiança dos testes de normalidade", "Confidence level of the normality tests")),
      el("span", { class: "tb-sep" }),
      el("div", { class: "seg", role: "group" }, ...plotBtns),
      el("span", { class: "tb-spacer" }), dl);
    const q = qs({ freq: p.freq, period: p.period, calc: p.calc, bins: p.bins === "AUTO" ? "auto" : p.bins.slice(1),
                   ret: p.log ? "log" : "simple", cl: `0.${p.cl.slice(2)}` });
    const key = `${sec}?${q}`;
    const hit = memo.get(key);
    let d: any = hit && Date.now() - hit.at < 60_000 ? hit.d : null;
    if (!d) {
      loading(v, t("preços ajustados e estatísticas", "adjusted prices and statistics"));
      try {
        d = await api(`/api/hrh/${encodeURIComponent(sec)}?${q}`, { signal: v.signal, timeoutMs: 120_000 });
        memo.set(key, { at: Date.now(), d });
      } catch (e) {
        showError(v, e);
        return;
      }
    }
    paint(v, d, p);
  },
});

// ---------------------------------------------------------------- page

function paint(v: View, d: any, p: P) {
  const st = d.stats, nm = d.normality, lt = d.latest, n = d.n;
  const fq = t(...FREQ_ADJ[d.freq]);
  const yes = (b: boolean | null | undefined) => (b == null ? "—" : b ? t("Sim", "Yes") : t("Não", "No"));
  const head = el("div", { class: "hrh-name" },
    el("button", { class: "mn hrh-tk", onclick: () => v.run(`${d.id} DES`), title: "DES" }, d.id),
    el("span", { class: "hrh-co" }, d.name ?? ""),
    el("span", { class: "hrh-range" }, t(`${n} retornos ${fq}${d.calc > 1 ? ` (${d.calc} períodos)` : ""} · ${date(d.first)} — ${date(d.last)}`,
                                         `${n} ${fq} returns${d.calc > 1 ? ` (${d.calc} periods)` : ""} · ${date(d.first)} — ${date(d.last)}`)));
  const si = (k: string, val: string, cls = "") => el("span", { class: "scr-si" }, el("span", { class: "scr-k" }, k), el("span", { class: `scr-v ${cls}`.trim() }, val));
  const strip = el("div", { class: "scr-strip hrh-strip" },
    si(t("Média", "Mean"), spct(st.mean, 4)), si("Sigma", pc(st.sd, 4)),
    si("A*²", nm.ad ? num(nm.ad.a2_star, 2) : "—"), si("p", nm.ad ? pv(nm.ad.p) : "—"),
    si(t("Normalidade", "Normality"), yes(nm.normal_ad), nm.normal_ad === false ? "down" : ""),
    si("Chi²/Ndf", nm.chi2 ? `${num(nm.chi2.chi2, 2)} / ${nm.chi2.ndf}` : "—"),
    si("CL", nm.chi2 ? num(nm.chi2.cl, 4) : "—"), si(t("Observações", "Observations"), String(n)));
  const today = lt && lt.close != null ? el("div", { class: "hrh-today" },
    el("span", { class: `dot ${lt.live ? "ok" : ""}` }),
    el("span", { class: "hrh-tl" }, lt.live ? t("Hoje", "Today") : date(lt.date)),
    el("span", { class: lt.value >= 0 ? "up" : "down" }, spct(lt.value, 2)),
    el("span", {}, t(`percentil ${num(lt.pct_rank * 100, 0)}`, `${ordinal(Math.round(lt.pct_rank * 100))} percentile`)),
    el("span", { class: "muted" }, "·"), el("span", {}, `${lt.z >= 0 ? "+" : ""}${num(lt.z, 2)}σ`),
    el("span", { class: "muted" }, "·"),
    el("span", {}, t(`${lt.at_least} de ${n} ao menos tão ${lt.direction === "up" ? "altos" : "baixos"}`,
                     `${lt.at_least} of ${n} at least this far ${lt.direction}`)),
    el("span", { class: "muted" }, "·"), el("span", {}, t(`a normal espera ${num(lt.normal_expect, 0)}`, `normal expects ${num(lt.normal_expect, 0)}`)),
    lt.prev_close != null ? el("span", { class: "muted" }, "·") : null,
    lt.prev_close != null ? el("span", {}, `${num(lt.prev_close, 2)} → ${num(lt.close, 2)}`) : null,
    lt.time ? el("span", { class: "muted" }, `· ${String(lt.time).slice(11, 19)}`) : null) : null;

  const legend = el("div", { class: "hrh-leg" },
    el("span", {}, el("i", { class: "hrh-sw-obs" }), t("Observado", "Observed")),
    el("span", {}, el("i", { class: "hrh-sw-fit" }), t("Normal ajustada", "Normal fit")),
    el("span", {}, el("i", { class: "hrh-sw-mean" }), t("Média", "Mean")));
  const main = el("div", { class: "hrh-main" },
    p.qq ? null : legend,
    p.qq ? liveSvg(v, "hrh-qq", (s, w, h) => qqPlot(s, w, h, d.qq)) : liveSvg(v, "hrh-hist", (s, w, h) => histPlot(s, w, h, d)));

  // right rail (reference 29)
  const sect = (title: string, ...rows: HTMLElement[]) => el("section", { class: "hrh-rs" }, el("div", { class: "cap hrh-rh" }, title), ...rows);
  const tails = d.tails.map((x: any) => kvt(t(`Além de ±${x.k}σ`, `Beyond ±${x.k}σ`), `${x.count} (${pc(x.share, 1)}) · ${pc(x.normal, 1)}`));
  const qn = d.quantiles.map((x: any) => kvt(t(`Percentil ${Math.round(x.q * 100)}`, `${ordinal(Math.round(x.q * 100))} percentile`),
    `${spct(x.observed, 2)} · ${spct(x.normal, 2)}`));
  const smp = d.sample;
  const rail = el("aside", { class: "hrh-rail" },
    el("div", { class: "hrh-sig" },
      el("div", {}, el("div", { class: "cap" }, "Sigma"), el("div", { class: "hrh-sigv" }, pc(st.sd, 2))),
      el("div", { class: "hrh-sigm" }, el("div", {}, `${t("Média", "Mean")} ${spct(st.mean, 3)}`),
        el("div", {}, `${t("Normal", "Normal")} ${yes(nm.normal_ad)}`), el("div", {}, `n ${n}`))),
    sect(t("Distribuição", "Distribution"),
      kvt(t("Média", "Mean"), spct(st.mean, 4)), kvt(t("Mediana", "Median"), spct(st.median, 4)),
      kvt("Sigma", pc(st.sd, 4)), kvt(t("Vol anualizada", "Annualized vol"), pc(st.ann_vol, 2)),
      kvt(t("Assimetria", "Skewness"), num(st.skew, 3)), kvt(t("Curtose em excesso", "Excess kurtosis"), num(st.kurt, 3)),
      kvt(t("Melhor período", "Best period"), `${spct(st.best.value, 2)} · ${date(st.best.date)}`, "up"),
      kvt(t("Pior período", "Worst period"), `${spct(st.worst.value, 2)} · ${date(st.worst.date)}`, "down")),
    sect(t("Normalidade", "Normality"),
      kvt("Anderson–Darling A*²", nm.ad ? num(nm.ad.a2_star, 3) : "—"), kvt(t("A–D p-valor", "A–D p-value"), nm.ad ? pv(nm.ad.p) : "—"),
      kvt("Chi² / Ndf", nm.chi2 ? `${num(nm.chi2.chi2, 2)} / ${nm.chi2.ndf}` : "—"), kvt("Chi² CL", nm.chi2 ? num(nm.chi2.cl, 4) : "—"),
      kvt(t(`Normal a ${num(d.cl, 2)}`, `Normal at ${num(d.cl, 2)}`), `${yes(nm.normal_ad)} (A–D) · ${yes(nm.normal_chi2)} (χ²)`, "",
        t("A–D: p > 1 − CL; χ²: CL do teste < CL", "A–D: p > 1 − CL; χ²: the test's CL < CL")),
      kvt("Jarque–Bera / p", `${num(nm.jb.stat, 2)} / ${pv(nm.jb.p)}`)),
    sect(t("Caudas · observado · normal", "Tails · observed · normal"), ...tails),
    sect(t("Quantis · observado · normal", "Quantiles · observed · normal"), ...qn),
    sect(t("Amostra", "Sample"),
      kvt(t("Observações", "Observations"), String(n)), kvt(t("Intervalo", "Range"), `${date(d.first)} — ${date(d.last)}`),
      kvt(t("Períodos de alta / baixa", "Up / down periods"), `${smp.up} (${pc(smp.up / n, 0)}) / ${smp.down}`),
      kvt(t("Classes", "Bins"), `${smp.bins}${smp.bins_auto ? t(" (auto)", " (auto)") : ""}`)));

  // bottom: price / return series
  let series = "price";
  const sHost = el("div", { class: "hrh-series" });
  const sBtns = [["price", t("Série de preços", "Price series")], ["ret", t("Série de retornos", "Return series")]].map(([k, lab]) =>
    el("button", { type: "button", class: k === series ? "on" : "", onclick: () => { series = k; paintSeries(); } }, lab));
  const paintSeries = () => {
    sBtns.forEach((b, i) => { const on = (i === 0) === (series === "price"); b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); });
    fill(sHost, series === "price"
      ? liveSvg(v, "hrh-line", (s, w, h) => linePlot(s, w, h, d.price_dates, d.prices, (x) => num(x, 2), false))
      : liveSvg(v, "hrh-line", (s, w, h) => linePlot(s, w, h, d.dates, d.x, (x) => pc(x, 1), true)));
  };
  paintSeries();
  const bottom = el("div", { class: "hrh-bottom" }, el("div", { class: "seg sm" }, ...sBtns), sHost);

  fill(v.body, el("div", { class: "hrh-page" }, head, strip, today,
    el("div", { class: "hrh-body" }, el("div", { class: "hrh-left" }, main, bottom), rail)));
  v.subtitle(d.name ?? d.id);
  v.setExport(() => ({ name: `${d.id}_HRH_${d.freq}_${d.period}`, header: ["date", "return", d.ret],
    rows: (d.dates as string[]).map((dt, i) => [dt, d.x[i], d.ret]) }));
  v.status({ source: d.source, event: d.last, base: t(`retornos ${d.ret === "log" ? "log" : "simples"} ${fq} · ${d.period}`, `${d.ret} ${fq} returns · ${d.period}`),
             badge: d.source?.includes("FIXTURE") ? "fixture" : "fresh", badgeText: t("calculado", "computed") });
}

const pv = (p: N) => (p == null ? "—" : p < 0.001 ? "<0.001" : num(p, 3));
const ordinal = (k: number) => `${k}${k % 100 >= 11 && k % 100 <= 13 ? "th" : ({ 1: "st", 2: "nd", 3: "rd" } as Record<number, string>)[k % 10] ?? "th"}`;

// ---------------------------------------------------------------- plots

function histPlot(s: SVGSVGElement, w: number, h: number, d: any) {
  const hst = d.hist, st = d.stats, edges: number[] = hst.edges, counts: number[] = hst.counts;
  const L = 52, R = 14, T = 22, B = 40;
  const lo = Math.min(edges[0], d.latest?.value ?? edges[0]), hi = Math.max(edges[edges.length - 1], d.latest?.value ?? edges[0]);
  const bw = edges[1] - edges[0];
  const pdf = (x: number) => (st.sd > 0 ? (d.n * bw * Math.exp(-0.5 * ((x - st.mean) / st.sd) ** 2)) / (st.sd * Math.sqrt(2 * Math.PI)) : 0);
  const top = Math.max(...counts, pdf(st.mean)) * 1.08 || 1;
  const X = (x: number) => L + ((x - lo) / (hi - lo || 1)) * (w - L - R);
  const Y = (c: number) => T + (1 - c / top) * (h - T - B);
  for (const c of niceTicks(0, top, 6)) {
    s.append(sv("line", { x1: L, x2: w - R, y1: Y(c), y2: Y(c), class: "rs-grid" }), sv("text", { x: L - 6, y: Y(c) + 3, "text-anchor": "end", class: "rs-ax" }, num(c, 0)));
  }
  for (const x of niceTicks(lo, hi, Math.max(4, Math.floor((w - L - R) / 80)))) {
    s.append(sv("text", { x: X(x), y: h - B + 14, "text-anchor": "middle", class: "rs-ax" }, pc(x, Math.abs(hi - lo) < 0.05 ? 1 : 0)));
  }
  s.append(sv("text", { x: (L + w - R) / 2, y: h - 6, "text-anchor": "middle", class: "rs-axl" },
    t(`Retorno ${({ D: "diário", W: "semanal", M: "mensal" } as Record<string, string>)[d.freq]} (%)`, `${FREQ_ADJ[d.freq][1]} return (%)`)
      .replace(/^(.)/, (c) => c.toUpperCase())));
  s.append(sv("text", { x: 12, y: (T + h - B) / 2, "text-anchor": "middle", class: "rs-axl", transform: `rotate(-90 12 ${(T + h - B) / 2})` },
    t("Ocorrências", "Occurrences")));
  counts.forEach((c, i) => {
    const a = edges[i], b = edges[i + 1];
    const r = sv("rect", { x: X(a) + 0.5, y: Y(c), width: Math.max(1, X(b) - X(a) - 1), height: Math.max(0, Y(0) - Y(c)),
                          class: (a + b) / 2 < 0 ? "hrh-bar dn" : "hrh-bar up" });
    r.append(sv("title", {}, `${pc(a, 2)} … ${pc(b, 2)}: ${c}`));
    s.append(r);
  });
  if (st.sd > 0) {
    const pts = Array.from({ length: 160 }, (_, i) => lo + ((hi - lo) * i) / 159).map((x) => `${X(x).toFixed(1)},${Y(pdf(x)).toFixed(1)}`);
    s.append(sv("polyline", { points: pts.join(" "), class: "hrh-fit" }));
  }
  s.append(sv("line", { x1: L, x2: w - R, y1: Y(0), y2: Y(0), class: "rs-base" }));
  if (lo < 0 && hi > 0) s.append(sv("line", { x1: X(0), x2: X(0), y1: T, y2: Y(0), class: "rs-zero" }));
  s.append(sv("line", { x1: X(st.mean), x2: X(st.mean), y1: T, y2: Y(0), class: "hrh-mean" }));
  const lt = d.latest;
  if (lt && lt.close != null) {
    const x = X(lt.value);
    s.append(sv("line", { x1: x, x2: x, y1: T - 6, y2: Y(0), class: "hrh-today-l" }), sv("circle", { cx: x, cy: Y(0), r: 3.5, class: "hrh-today-d" }),
      sv("text", { x: x + (x > w - 140 ? -6 : 6), y: T + 4, "text-anchor": x > w - 140 ? "end" : "start", class: "hrh-today-t" },
        `${lt.live ? t("Hoje", "Today") : date(lt.date)} ${spct(lt.value, 2)}`));
  }
}

function qqPlot(s: SVGSVGElement, w: number, h: number, pts: [number, number][]) {
  const L = 44, R = 14, T = 14, B = 40;
  const lim = Math.max(3, ...pts.map((q) => Math.max(Math.abs(q[0]), Math.abs(q[1])))) * 1.05;
  const X = (x: number) => L + ((x + lim) / (2 * lim)) * (w - L - R);
  const Y = (y: number) => T + (1 - (y + lim) / (2 * lim)) * (h - T - B);
  for (const k of niceTicks(-lim, lim, 6)) {
    s.append(sv("line", { x1: L, x2: w - R, y1: Y(k), y2: Y(k), class: "rs-grid" }), sv("text", { x: L - 6, y: Y(k) + 3, "text-anchor": "end", class: "rs-ax" }, num(k, 0)),
      sv("text", { x: X(k), y: h - B + 14, "text-anchor": "middle", class: "rs-ax" }, num(k, 0)));
  }
  s.append(sv("text", { x: (L + w - R) / 2, y: h - 6, "text-anchor": "middle", class: "rs-axl" }, t("Quantis da normal", "Normal quantiles")),
    sv("text", { x: 12, y: (T + h - B) / 2, "text-anchor": "middle", class: "rs-axl", transform: `rotate(-90 12 ${(T + h - B) / 2})` },
      t("Quantis da amostra (padronizados)", "Sample quantiles (standardised)")),
    sv("line", { x1: X(-lim), y1: Y(-lim), x2: X(lim), y2: Y(lim), class: "hrh-fit" }));
  for (const [z, q] of pts) s.append(sv("circle", { cx: X(z), cy: Y(q), r: 2.2, class: "hrh-qqd" }));
}

/** A line over dates (the bottom price / return series); `bars` draws signed columns instead (returns). */
export function linePlot(s: SVGSVGElement, w: number, h: number, dates: string[], ys: number[], fmt: (x: number) => string, bars: boolean) {
  const L = 56, R = 12, T = 8, B = 20;
  const vals = ys.filter((y) => y != null);
  if (!vals.length) return;
  let lo = Math.min(...vals), hi = Math.max(...vals);
  if (bars) { lo = Math.min(lo, 0); hi = Math.max(hi, 0); }
  const pad = (hi - lo) * 0.05 || 1;
  lo -= bars ? 0 : pad; hi += pad;
  const X = (i: number) => L + (i / Math.max(1, dates.length - 1)) * (w - L - R);
  const Y = (y: number) => T + (1 - (y - lo) / (hi - lo || 1)) * (h - T - B);
  for (const k of niceTicks(lo, hi, 4)) s.append(sv("line", { x1: L, x2: w - R, y1: Y(k), y2: Y(k), class: "rs-grid" }),
    sv("text", { x: L - 6, y: Y(k) + 3, "text-anchor": "end", class: "rs-ax" }, fmt(k)));
  for (const i of dateTicks(dates, Math.max(3, Math.min(8, Math.floor((w - L - R) / 110)))))
    s.append(sv("text", { x: X(i), y: h - 5, "text-anchor": i === 0 ? "start" : i === dates.length - 1 ? "end" : "middle", class: "rs-ax" }, date(dates[i])));
  if (bars) {
    const bw = Math.max(1, (w - L - R) / dates.length - 0.5);
    ys.forEach((y, i) => { if (y != null) s.append(sv("rect", { x: X(i) - bw / 2, y: Math.min(Y(y), Y(0)), width: bw, height: Math.max(0.5, Math.abs(Y(y) - Y(0))), class: y < 0 ? "hrh-bar dn" : "hrh-bar up" })); });
    s.append(sv("line", { x1: L, x2: w - R, y1: Y(0), y2: Y(0), class: "rs-base" }));
  } else {
    s.append(sv("polyline", { points: ys.map((y, i) => `${X(i).toFixed(1)},${Y(y).toFixed(1)}`).join(" "), class: "rs-line" }));
  }
}
