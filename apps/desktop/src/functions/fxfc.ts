// FXFC — FX forecasts (references #49-#51): 1) Overview (pair x period: forecast and forward), the page of a pair (quote
// rows, last quarter's actual and forecast, Median / Mean / High / Low / Forward, numbered contributors) and 2) Ranking
// (by currency, by region, history) with the forecast history chart.
//
// Contributors are published sources only (/api/fxfc: ECB SPF answers, BCB Focus and Top 5, BCRA REM, ECB staff, OECD,
// IMF) and models computed by the worker and marked as such; the forward is a benchmark. Ranking scores are measured
// on real history (worker fxfc.py says how; Legend shows it).
import "./fxfc.css";
import { LineSeries, LineStyle, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { flag } from "../design/marks";
import { onThemeChange } from "../design/theme";
import { bilingual, date, num, pct, srcText, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { actBtn, boxHead, menuAct, numberKeys, pickField, redBar } from "../screen";
import { secBox } from "../shell/secbox";
import { load, save } from "../state";
import type { ExportData, View } from "../types";
import { refreshAfter } from "../refresh";
import { el, fill, toast } from "../ui";
import { cssVar, makeChart } from "./charts";
import { ccy, CCYS, fxQuoteHead, isCcy, iso, loadPair, pairFromTails, pairOf, pairScale, regionOf, suggestedBar, type PairData } from "./frd";
import { svgBox } from "./macrokit";

type Kind = "survey" | "official" | "bank" | "model" | "benchmark";
interface Horizon { key: string; label: string; end: string }
interface Contributor { id: string; name: string; kind: Kind; date: string | null; values: (number | null)[]; stale: boolean; source: string; url: string | null; basis: "avg" | "month" | "eop"; group?: string; technical?: boolean; respondents?: number; release?: string; lo?: (number | null)[]; hi?: (number | null)[]; interpolated?: boolean }
interface Detail {
  pair: string; asof: string; spot: number; spot_date: string; spot_source: string; first_date: string; horizons: Horizon[]; forward: (number | null)[]; forward_info: { family: string | null; sources: string[]; asof: string | null };
  composite: { values: (number | null)[]; n: number[]; kind: "published" | "all" }; summary: { median: (number | null)[]; mean: (number | null)[]; high: (number | null)[]; low: (number | null)[]; n: number[] };
  contributors: Contributor[]; last_quarter: { key: string; actual: number | null; forecast: number | null; n: number; asof: string } | null; errors: Record<string, string>; fetched_at: string;
}
interface OverRow { pair: string; error?: string; pending?: boolean; spot: number; spot_date: string; spot_source: string; forward: (number | null)[]; forward_info: Detail["forward_info"]; composite: Detail["composite"]; summary: Detail["summary"]; by: Record<string, { name: string; kind: Kind; date: string | null; values: (number | null)[] }>; count: number; errors: Record<string, string> }
interface RankRow { id: string; name: string; kind: Kind; basis?: string; technical?: boolean; score: number | null; rank?: number; mape: number | null; hit: number | null; n: number; pairs?: number; points?: [string, number][]; actual?: number | null }
interface Rank { pair: string; period: string; end: string; rows: RankRow[]; actual: number | null; eligible: number; source: string; errors: Record<string, string>; periods: string[]; spot: [string, number][]; from: string; to: string; history: { period: string; actual?: number | null; eligible?: number; rows: RankRow[]; error?: string }[]; fetched_at: string }
interface RegionRank { region: string; period: string; periods: string[]; pairs: string[]; pending: string[]; rows: RankRow[]; errors: Record<string, string> }

const REGIONS: [id: string, pt: string, en: string][] = [["G10", "G10", "G10"], ["ASIA", "Ásia", "Asia"], ["EMEA", "Europa/África", "EMEA"], ["LATAM", "América Latina", "LatAm"], ["MIDEAST", "Oriente Médio", "Middle East"]];
const KIND: Record<Kind, [string, string]> = { survey: ["Pesquisa", "Survey"], official: ["Oficial", "Official"], bank: ["Banco", "Bank"], model: ["Modelo", "Model"], benchmark: ["Referência", "Benchmark"] };
const BASIS: Record<string, [string, string]> = { avg: ["média do período", "period average"], month: ["média do último mês", "average of the last month"], eop: ["fim do período", "end of period"] };
const KEY = "pbb.fxfc";
const PAGE = 18;
const LINES = ["--series-3", "--series-5", "--series-8", "--series-1", "--series-6", "--series-4"];
/** "Média de 12 meses / 12-month mean" in the interface language. */
const nm = (x: string) => {
  const i = x.lastIndexOf(" / ");
  if (i < 0) return x;
  const dash = x.lastIndexOf(" — ", i), pre = dash < 0 ? "" : x.slice(0, dash + 3);
  return t(x.slice(0, i), pre + x.slice(i + 3));
};
const dpOf = (pair: string, x: number) => pairScale(pair.slice(3), x).dp;
const px = (pair: string, x: number | null | undefined) => (x == null ? "--" : num(x, dpOf(pair, x)));
const qLabel = (k: string) => `${k.slice(4)}${k.slice(2, 4)}`;           // 2026Q3 → Q326
const pairName = (p: string) => t(...ccy(p.startsWith("USD") ? p.slice(3) : p.slice(3) === "USD" ? p.slice(0, 3) : p.slice(3)).name);

register({
  name: "FXFC",
  title: ["Previsões de câmbio", "FX Forecasts"],
  usage: "FXFC [EURUSD] [RANKING|REGION|HISTORY] [G10|ASIA|EMEA|LATAM|MIDEAST] [AAAA-MM-DD]",
  tails: ["RANKING", "REGION", "HISTORY", "G10", "ASIA", "EMEA", "LATAM", "MIDEAST"],
  help: [
    "Previsões de câmbio de fontes publicadas, com a data de cada uma: respostas individuais da pesquisa do BCE (SPF, EURUSD), Focus e Top 5 do Banco Central (USDBRL), REM do BCRA (USDARS), os bancos que publicam abertamente (ING THINK e Scotiabank), projeções da equipe do BCE, OCDE e FMI (premissas técnicas, marcadas) e modelos calculados aqui (passeio aleatório, média de 12 meses, momento e reversão à PPC, marcados). O termo é de paridade coberta nas curvas negociadas (ou NDF/B3) e é só referência. 1) Visão geral por par e período; a página do par traz mediana, média, máximo, mínimo, o termo e cada contribuidor; previsões com mais de 100 dias ficam cinza. 2) Ranking: acerto medido no histórico real por trimestre-alvo, por moeda, por região e ao longo dos trimestres, com o gráfico das previsões publicadas até o alvo.",
    "FX forecasts from published sources, each with its date: the individual answers of the ECB survey (SPF, EURUSD), the Central Bank of Brazil's Focus and Top 5 (USDBRL), BCRA's REM (USDARS), the banks that publish openly (ING THINK and Scotiabank), ECB staff, OECD and IMF projections (technical assumptions, marked) and models computed here (random walk, 12-month mean, momentum and PPP reversion, marked). The forward is covered parity on traded curves (or NDF/B3) and only a benchmark. 1) Overview by pair and period; a pair's page shows median, mean, high, low, the forward and every contributor; forecasts older than 100 days are grey. 2) Ranking: accuracy measured on real history by target quarter, by currency, by region and over the quarters, with the chart of what was published up to the target.",
  ],
  render(v) { renderForecasts(v); },
});

interface Saved { contributor?: string; range?: string; picked?: string[] }

function renderForecasts(v: View) {
  const tails = v.ctx.tails.map((x) => x.toUpperCase());
  const today = iso(new Date());
  const ranking = tails.includes("RANKING") || tails.includes("REGION") || tails.includes("HISTORY");
  const rankMode: "currency" | "region" | "history" = tails.includes("REGION") ? "region" : tails.includes("HISTORY") ? "history" : "currency";
  const raw = pairFromTails([...tails, ...(v.ctx.security ? [v.ctx.security] : [])]);
  const pair = raw ? pairOf(...raw).join("") : null;
  const region = REGIONS.find(([id]) => tails.includes(id))?.[0] ?? (pair ? regionOf(pair.startsWith("USD") || pair.startsWith("EUR") ? (pair === "EURUSD" ? "EUR" : pair.slice(3)) : pair.slice(0, 3)) : "G10");
  let asof = tails.find((x) => /^\d{4}-\d{2}-\d{2}$/.test(x) && x < today) ?? today;
  const st: Saved = load<Saved>(KEY, {});
  let contributor = st.contributor ?? "COMPOSITE";
  const picked = new Set<string>(st.picked ?? []);                     // pairs ticked in the overview
  const keep = () => save(KEY, { contributor, range: rangeKey, picked: [...picked] } satisfies Saved);
  let rangeKey = st.range ?? "TARGET";
  let activeExport: ExportData = { name: "fxfc", header: [], rows: [] };
  const go = (o: { pair?: string | null; region?: string; ranking?: boolean; mode?: string; asof?: string }) => {
    const p = o.pair === undefined ? pair : o.pair, r = o.region ?? region, rk = o.ranking ?? ranking, m = o.mode ?? (rankMode === "region" ? "REGION" : rankMode === "history" ? "HISTORY" : "RANKING"), d = o.asof ?? asof;
    v.retail([...(p ? [p] : []), ...(rk ? [m] : []), ...(r !== "G10" ? [r] : []), ...(d !== today ? [d] : [])]);
  };

  const quoteBox = el("div", {});
  const barBox = el("div", {});
  const tabs = el("div", { class: "bb-folder-tabs" },
    ...([["Visão geral", "Overview", !ranking, () => go({ ranking: false, pair: null })], ["Ranking", "Ranking", ranking, () => go({ ranking: true, mode: "RANKING" })]] as [string, string, boolean, () => void][]).map(([p, e, on, run], i) =>
      el("button", { type: "button", class: on ? "on" : "", "aria-current": on ? "page" : undefined, title: `${i + 1} <GO>`, onclick: run }, el("span", { class: "n" }, `${i + 1})`), t(p, e))));
  const filters = el("div", { class: "fxfc-filters" });
  const target = el("div", { class: "fxfc-content" });
  const dialog = el("dialog", { class: "fxfc-dialog" }) as HTMLDialogElement;
  const single = !!pair && !ranking;
  v.tool.replaceChildren(el("div", { class: "fxfc-controls" }, quoteBox, barBox, single ? null : tabs, filters));
  const cur = () => pair ?? (region === "LATAM" ? "USDBRL" : region === "ASIA" ? "USDCNY" : region === "EMEA" ? "EURPLN" : region === "MIDEAST" ? "USDILS" : "EURUSD");
  v.body.replaceChildren(el("div", { class: "fxfc-workspace" }, target,
    suggestedBar(single
      ? [{ fn: "XDSH", text: ["Monitorar o câmbio ao vivo", "Monitor FX market moves in real time"], run: () => v.run(`WCR ${cur().slice(3)}`) }, { fn: "FXFM", text: ["Distribuição de probabilidade do par", "Probability distribution of the pair"], run: () => v.run(`FXFM ${cur()}`) }, { fn: "FRD", text: ["Câmbio a termo do par", "The pair's forwards"], run: () => v.run(`FRD ${cur()}`) }]
      : [{ fn: "FRD", text: ["Calcular o câmbio a termo", "Price FX forwards"], run: () => v.run(`FRD ${cur()}`) }, { fn: "CRVF", text: ["Ver curvas de juros", "Browse & chart fixed income curves"], run: () => v.run("CURVE") }, { fn: "FXIP", text: ["Portal de câmbio", "FX information portal"], run: () => v.run(`FXIP ${cur().startsWith("USD") ? cur().slice(3) : cur().slice(0, 3)}`) }]),
    dialog));
  v.setExport(() => activeExport);
  v.onDispose(() => { if (dialog.open) dialog.close(); });

  function show(title: string, content: HTMLElement) {
    dialog.setAttribute("aria-label", title);
    fill(dialog, el("header", {}, el("strong", {}, title), el("button", { type: "button", class: "btn sm ghost", onclick: () => dialog.close() }, t("Fechar", "Close"))), content);
    if (!dialog.open) dialog.showModal();
  }
  const openLegend = () => show(t("Legenda e método", "Legend and method"), el("div", { class: "fxfc-legend" },
    ...([["Contribuidores", "Contributors", "Só fontes publicadas, cada uma com sua data e página: pesquisa do BCE com previsores profissionais (uma linha por previsor anônimo, EURUSD), Focus e Top 5 do BCB (USDBRL), REM do BCRA (USDARS). Oficiais: equipe do BCE, OCDE e FMI são premissas técnicas de projeção (câmbio constante), não opiniões. Modelos calculados aqui: passeio aleatório, média de 12 meses, momento de 12 meses a meio ritmo e reversão à PPC do FMI (meia-vida de 3 anos). Bancos: só os que publicam abertamente - ING THINK (FX Talking, mensal, 1 a 12 meses; valores nas datas-fim interpolados) e Scotiabank (FX Outlook, fim de trimestre e de ano).",
      "Published sources only, each with its date and page: the ECB survey of professional forecasters (one row per anonymous forecaster, EURUSD), BCB's Focus and Top 5 (USDBRL), BCRA's REM (USDARS). Official: ECB staff, OECD and IMF are projection assumptions (constant rates), not views. Models computed here: random walk, 12-month mean, 12-month momentum at half pace and reversion to the IMF's PPP (three-year half-life). Banks: only those that publish openly - ING THINK (FX Talking, monthly, 1 to 12 months; values at the period ends interpolated) and Scotiabank (FX Outlook, quarter and year ends)."],
      ["Composto", "Composite", "Mediana das pesquisas, bancos e fontes oficiais quando há pelo menos três; senão, de todas (com modelos). O termo nunca entra.", "Median of surveys, banks and official sources when there are at least three; else of all of them (models included). The forward never enters."],
      ["Base de cada valor", "Basis of each value", "Trimestre e ano: média do período nas pesquisas do BCE, OCDE e FMI; média do último mês no Focus e no REM; fim do período nos modelos e no termo. O ranking compara cada um com a sua própria base.", "Quarter and year: period average for the ECB surveys, OECD and IMF; average of the last month for Focus and REM; end of period for models and the forward. The ranking compares each with its own basis."],
      ["Nota do ranking", "Ranking score", "Para um trimestre-alvo entram as previsões dele publicadas nos 12 meses anteriores ao fim (até 20 dias antes). Nota = 100 × (0,6 A + 0,4 D): A = média de máx(0; 1 − |erro| / 10%); D = fração no lado certo do spot do dia da publicação (igual ao spot vale meio). Mínimo de duas previsões. Modelos são refeitos a cada fim de mês com os dados da data (juros mensais da OCDE; a PPC é a de hoje). OCDE e FMI não arquivam edições: guardam-se daqui em diante.",
        "For a target quarter, the forecasts of it published in the 12 months before its end (up to 20 days before). Score = 100 × (0.6 A + 0.4 D): A = mean of max(0, 1 − |error| / 10%); D = share on the right side of the spot of the publication day (equal to spot counts half). At least two forecasts. Models are re-run at each month end with that date's data (OECD monthly rates; the PPP series is today's). OECD and IMF do not archive editions: they are kept from now on."],
      ["Cinza", "Grey", "Publicada há mais de 100 dias.", "Published more than 100 days ago."]] as [string, string, string, string][]).map(([pt, en, a, b]) => el("div", {}, el("strong", {}, t(pt, en)), el("p", {}, t(a, b))))));

  const bar = (o: { page?: string; acts?: HTMLElement[] }) => fill(barBox, redBar({
    box: single ? secBox({ label: pair!, cls: "fxfc-sec", choices: (typed) => pairsAll().filter((p) => !typed || p.includes(typed.toUpperCase().replace(/[^A-Z]/g, ""))).map((p) => ({ id: p, label: `${p} Curncy`, name: pairName(p) })), pick: (p) => go({ pair: p }) }) : undefined,
    acts: o.acts ?? [actBtn(97, t("Legenda", "Legend"), openLegend), actBtn(98, t("Exportar para Excel", "Export to Excel"), () => v.exportCsv?.(), { title: t("Baixar CSV", "Download CSV") })],
    right: [o.page ? el("span", { class: "des-pg" }, o.page) : null, t("Previsões de câmbio", "FX Forecasts")],
  }));
  const keys = new Map<number, () => void>();
  numberKeys(v, (n) => {
    if (!single && (n === 1 || n === 2)) { go(n === 1 ? { ranking: false, pair: null } : { ranking: true, mode: "RANKING" }); return true; }
    if (ranking && n >= 3 && n <= 5) { go({ mode: ["RANKING", "REGION", "HISTORY"][n - 3] }); return true; }
    const k = keys.get(n);
    if (k) { k(); return true; }
    const btn = v.tool.querySelector<HTMLButtonElement>(`.fa-bar [data-n="${n}"]`);
    if (btn && !btn.disabled) { setTimeout(() => btn.click()); return true; }
    return false;
  });
  const regionPick = () => pickField(t(...(REGIONS.find((r) => r[0] === region)!.slice(1) as [string, string])), () => REGIONS.map(([id, p, e]) => ({ label: t(p, e), checked: id === region, run: () => go({ region: id, pair: ranking ? null : null }) })), "fxfc-reg");
  const asofIn = (min?: string) => {
    const i = el("input", { type: "date", class: "bb-amber-input fxfc-date", min, max: today, value: asof, "aria-label": t("Data-base", "As of") }) as HTMLInputElement;
    i.addEventListener("keydown", (e) => e.stopPropagation());
    i.addEventListener("change", () => { if (!i.value || !i.checkValidity()) return; go({ asof: i.value > today ? today : i.value }); });
    return i;
  };
  const lab = (x: string, ...k: HTMLElement[]) => el("span", { class: "fxfc-f" }, el("span", { class: "fxfc-l" }, x), ...k);
  const skeleton = () => fill(target, el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "85%" } }), el("div", { style: { width: "70%" } })));
  const fail = (e: unknown, again: () => void) => {
    if ((e as Error)?.name === "AbortError" || v.signal.aborted) return;
    fill(target, el("div", { class: "err", role: "alert" }, el("strong", {}, t("Não foi possível carregar as previsões", "Could not load the forecasts")), el("div", {}, (e as Error).message), el("button", { type: "button", class: "btn sm", onclick: again }, t("Tentar de novo", "Retry"))));
    v.status({ badge: "error", badgeText: t("erro", "error") });
  };
  const errorLine = (errors: Record<string, string>) => (Object.keys(errors).length ? el("div", { class: "fxfc-err" }, Object.entries(errors).map(([k, x]) => `${k}: ${bilingual(x)}`).join(" · ")) : null);
  const histIcon = () => { const { s, add } = svgBox(16, 12, { fixed: true }); [[1, 5], [5, 9], [9, 11], [13, 4]].forEach(([x, h]) => add("rect", { x, y: 12 - h, width: 2.6, height: h, fill: "currentColor" })); s.setAttribute("aria-hidden", "true"); return s as unknown as HTMLElement; };
  const curveIcon = () => { const { s, add } = svgBox(16, 12, { fixed: true }); add("polyline", { points: "1,10 5,6 9,8 15,1", fill: "none", stroke: "currentColor", "stroke-width": 1.6 }); s.setAttribute("aria-hidden", "true"); return s as unknown as HTMLElement; };

  // ------------------------------------------------------------------ dialogs: curve and histogram of a pair

  /** Spot history, then the forecast paths, on one time axis (SVG; values in the pair's decimals). */
  function pathPlot(p: string, hist: { date: string; close: number }[], hz: Horizon[], spot: number, start: string, series: { label: string; values: (number | null)[]; color: string; dash?: boolean }[]): HTMLElement {
    const W = 700, H = 260, L = 8, R = 62, T = 12, B = 22;
    const { s, add } = svgBox(W, H, { cls: "fxfc-chart" });
    const t0 = Date.parse(hist[0]?.date ?? start), t1 = Math.max(...hz.map((h) => Date.parse(h.end)));
    const all = [...hist.map((x) => x.close), spot, ...series.flatMap((x) => x.values.filter((y): y is number => y != null))];
    let lo = Math.min(...all), hi = Math.max(...all);
    const pad = (hi - lo || hi * 0.02) * 0.08; lo -= pad; hi += pad;
    const x = (d: string) => L + ((Date.parse(d) - t0) / Math.max(1, t1 - t0)) * (W - L - R), y = (k: number) => T + ((hi - k) / (hi - lo)) * (H - T - B);
    for (let k = 0; k <= 4; k++) { const val = lo + ((hi - lo) * k) / 4; add("line", { x1: L, x2: W - R, y1: y(val), y2: y(val), stroke: "var(--chart-grid)" }); add("text", { x: W - R + 5, y: y(val) + 3, fill: "var(--chart-axis)" }, px(p, val)); }
    hz.forEach((h, i) => { if (i % 2 === 0) add("text", { x: Math.min(W - R - 14, x(h.end)), y: H - 6, "text-anchor": "middle", fill: "var(--chart-axis)" }, h.label); });
    if (hist.length > 1) add("polyline", { points: hist.map((b) => `${x(b.date).toFixed(1)},${y(b.close).toFixed(1)}`).join(" "), fill: "none", stroke: "var(--chart-line)", "stroke-width": 1.3 });
    add("line", { x1: x(start), x2: x(start), y1: T, y2: H - B, stroke: "var(--chart-axis)", "stroke-dasharray": "2 3" });
    for (const z of series) {
      const pts = [[start, spot] as [string, number], ...hz.flatMap((h, i) => (z.values[i] == null ? [] : [[h.end, z.values[i]!] as [string, number]]))].sort((a, b) => (a[0] < b[0] ? -1 : 1));
      if (pts.length < 2) continue;
      add("polyline", { points: pts.map(([d, k]) => `${x(d).toFixed(1)},${y(k).toFixed(1)}`).join(" "), fill: "none", stroke: z.color, "stroke-width": 1.8, "stroke-dasharray": z.dash ? "5 4" : null });
      pts.slice(1).forEach(([d, k]) => { const c = add("circle", { cx: x(d), cy: y(k), r: 3, fill: z.color }); add("title", {}, `${z.label} · ${date(d)} · ${px(p, k)}`, c); });
    }
    return el("div", {}, s as unknown as HTMLElement, el("div", { class: "fxfc-key" }, el("span", { style: { color: "var(--chart-line)" } }, "Spot"), ...series.map((z) => el("span", { style: { color: z.color } }, z.label))));
  }
  function histogram(p: string, values: { name: string; v: number; kind: Kind }[], marks: { label: string; v: number | null; color: string }[]): HTMLElement {
    if (!values.length) return el("div", { class: "empty" }, t("Nenhum contribuidor publica este período.", "No contributor publishes this period."));
    const W = 680, H = 250, L = 36, R = 14, T = 16, B = 26;
    const { s, add } = svgBox(W, H, { cls: "fxfc-chart" });
    const xs = values.map((z) => z.v), ms = marks.flatMap((m) => (m.v == null ? [] : [m.v]));
    let lo = Math.min(...xs, ...ms), hi = Math.max(...xs, ...ms);
    const pad = (hi - lo || hi * 0.02) * 0.06; lo -= pad; hi += pad;
    const n = Math.min(16, Math.max(5, Math.ceil(Math.sqrt(values.length) * 2))), w = (hi - lo) / n;
    const bins = Array.from({ length: n }, (_, i) => values.filter((z) => z.v >= lo + i * w && (z.v < lo + (i + 1) * w || i === n - 1)));
    const top = Math.max(...bins.map((b) => b.length));
    const x = (k: number) => L + ((k - lo) / (hi - lo)) * (W - L - R), y = (k: number) => H - B - (k / top) * (H - T - B);
    for (let k = 0; k <= top; k += Math.max(1, Math.ceil(top / 5))) { add("line", { x1: L, x2: W - R, y1: y(k), y2: y(k), stroke: "var(--chart-grid)" }); add("text", { x: L - 6, y: y(k) + 3, "text-anchor": "end", fill: "var(--chart-axis)" }, String(k)); }
    bins.forEach((b, i) => {
      if (b.length) { const r = add("rect", { x: x(lo + i * w) + 1, y: y(b.length), width: Math.max(2, x(lo + w) - x(lo) - 2), height: H - B - y(b.length), fill: "var(--up)" }); add("title", {}, `${px(p, lo + i * w)}–${px(p, lo + (i + 1) * w)}: ${b.map((z) => nm(z.name)).join(", ")}`, r); }
      if (i % 3 === 0) add("text", { x: x(lo + i * w), y: H - 8, "text-anchor": "middle", fill: "var(--chart-axis)" }, px(p, lo + i * w));
    });
    for (const m of marks) if (m.v != null) add("line", { x1: x(m.v), x2: x(m.v), y1: T, y2: H - B, stroke: m.color, "stroke-width": 1.6, "stroke-dasharray": "4 3" });
    return el("div", {}, s as unknown as HTMLElement, el("div", { class: "fxfc-key" }, ...marks.filter((m) => m.v != null).map((m) => el("span", { style: { color: m.color } }, `${m.label} ${px(p, m.v)}`)), el("span", {}, t(`${values.length} contribuidores`, `${values.length} contributors`))));
  }
  const getDetail = (p: string): Promise<Detail> => api(`/api/fxfc/${p}${asof !== today ? `?${qs({ asof })}` : ""}`, { signal: v.signal, timeoutMs: 90_000 });
  async function curveDialog(pairs: string[]) {
    show(t("Curva de previsão", "Forecast curve"), el("div", { class: "skeleton" }, el("div"), el("div")));
    try {
      const ds = await Promise.all(pairs.slice(0, 6).map(getDetail));
      if (v.signal.aborted) return;
      if (ds.length === 1) {
        const d = ds[0], h = await loadPair(d.pair.slice(0, 3), d.pair.slice(3)).catch(() => null);
        show(`${d.pair} · ${t("curva de previsão", "forecast curve")}`, pathPlot(d.pair, (h?.bars ?? []).filter((b) => b.date <= d.asof).slice(-260), d.horizons, d.spot, d.asof, [
          { label: t("Composto", "Composite"), values: d.composite.values, color: "var(--chart-accent)" }, { label: t("Máximo", "High"), values: d.summary.high, color: "var(--series-5)", dash: true },
          { label: t("Mínimo", "Low"), values: d.summary.low, color: "var(--series-8)", dash: true }, { label: t("A termo", "Forward"), values: d.forward, color: "var(--bb-cyan)" }]));
        return;
      }
      // several pairs: the composite's move against spot, in %, on one axis
      const hz = ds[0].horizons;
      show(t("Composto contra o spot, %", "Composite against spot, %"), pathPlot("EURUSD", [], hz, 0, asof, ds.map((d, i) => ({ label: d.pair, color: `var(${LINES[i % LINES.length]})`, values: d.composite.values.map((x) => (x == null ? null : (x / d.spot - 1) * 100)) }))));
    } catch (e) { if ((e as Error)?.name !== "AbortError") show(t("Erro", "Error"), el("p", {}, (e as Error).message)); }
  }
  async function histDialog(p: string, at = 0, known?: Detail) {
    if (!known) show(t("Histograma", "Histogram"), el("div", { class: "skeleton" }, el("div"), el("div")));
    try {
      const d = known ?? await getDetail(p);
      if (v.signal.aborted) return;
      const sel = el("select", { class: "field sm", "aria-label": t("Período", "Period") }, d.horizons.map((h, i) => el("option", { value: String(i), selected: i === at }, h.label))) as HTMLSelectElement;
      const box = el("div", {});
      const draw = () => { const i = Number(sel.value); fill(box, histogram(d.pair, d.contributors.flatMap((c) => (c.values[i] == null ? [] : [{ name: c.name, v: c.values[i]!, kind: c.kind }])),
        [{ label: "Spot", v: d.spot, color: "var(--chart-line)" }, { label: t("A termo", "Forward"), v: d.forward[i], color: "var(--series-7)" }, { label: t("Composto", "Composite"), v: d.composite.values[i], color: "var(--bb-cyan)" }])); };
      sel.addEventListener("change", draw);
      draw();
      show(`${d.pair} · ${t("distribuição dos contribuidores", "distribution of contributors")}`, el("div", {}, el("div", { class: "fxfc-key" }, sel), box));
    } catch (e) { if ((e as Error)?.name !== "AbortError") show(t("Erro", "Error"), el("p", {}, (e as Error).message)); }
  }

  // ------------------------------------------------------------------ 1) overview
  async function overview() {
    bar({ acts: [actBtn(97, t("Legenda", "Legend"), openLegend), actBtn(98, t("Exportar para Excel", "Export to Excel"), () => v.exportCsv?.(), { title: t("Baixar CSV", "Download CSV") }),
      menuAct(99, t("Pares marcados", "Ticked pairs"), () => [
        { label: t(`Comparar curvas (${picked.size})`, `Compare curves (${picked.size})`), disabled: !picked.size, run: () => void curveDialog([...picked]) },
        { label: t("Marcar todos da região", "Tick the whole region"), run: () => { data?.rows.forEach((r) => picked.add(r.pair)); keep(); draw(); } },
        { label: t("Desmarcar todos", "Untick all"), run: () => { picked.clear(); keep(); draw(); } }])] });
    v.subtitle(t(...(REGIONS.find((r) => r[0] === region)!.slice(1) as [string, string])));
    skeleton();
    let data: { region: string; asof: string; horizons: Horizon[]; rows: OverRow[]; pending: string[] } | null = null;
    const url = `/api/fxfc?${qs({ region, asof: asof !== today ? asof : undefined })}`;
    const names = () => {
      const m = new Map<string, string>();
      for (const r of data?.rows ?? []) for (const [k, x] of Object.entries(r.by ?? {})) if (!m.has(k)) m.set(k, `${nm(x.name)}${x.kind === "model" ? ` (${t("modelo", "model")})` : ""}`);
      return m;
    };
    const contribItems = (): MenuItem[] => [{ label: t("Composto (mediana)", "Composite (median)"), checked: contributor === "COMPOSITE", run: () => { contributor = "COMPOSITE"; keep(); draw(); } },
      { label: t("Média de todos", "Mean of all"), checked: contributor === "MEAN", run: () => { contributor = "MEAN"; keep(); draw(); } },
      ...[...names()].map(([k, label], i) => ({ label, checked: contributor === k, sep: !i, run: () => { contributor = k; keep(); draw(); } }))];
    const drawFilters = () => fill(filters, lab(t("Contribuidor", "Contributor"), pickField(contributor === "COMPOSITE" ? t("Composto (mediana)", "Composite (median)") : contributor === "MEAN" ? t("Média de todos", "Mean of all") : names().get(contributor) ?? contributor, contribItems, "fxfc-con")),
      lab(t("Região", "Region"), regionPick()), lab(t("Data-base", "As of"), asofIn("2010-01-01")));
    function draw() {
      if (!data) return;
      drawFilters();
      keys.clear();
      const hz = data.horizons;
      const exportRows: ExportData["rows"] = [];
      const rows = data.rows.flatMap((r, i) => {
        const open = () => go({ pair: r.pair });
        keys.set(11 + i, open);
        const label = [el("span", { class: "fxfc-n" }, `${11 + i})`), pairName(r.pair)];
        if (r.error || r.pending) return [el("tr", { class: "fxfc-pair" }, el("th", { scope: "row" }, el("button", { type: "button", class: "fxfc-open", onclick: open }, ...label)), el("td", { class: "fxfc-code" }, r.pair), el("td", { colspan: String(hz.length), class: r.error ? "fxfc-err" : "missing" }, r.error ? bilingual(r.error) : t("carregando…", "loading…")))];
        const src = contributor === "COMPOSITE" || contributor === "MEAN" ? null : r.by[contributor] ?? null;
        const values = contributor === "COMPOSITE" ? r.composite.values : contributor === "MEAN" ? r.summary.mean : src?.values ?? hz.map(() => null);
        exportRows.push([r.pair, "forecast", r.spot, ...values, src?.date ?? asof, src?.name ?? contributor, r.composite.kind], [r.pair, "forward", r.spot, ...r.forward, r.forward_info.asof, r.forward_info.sources.join(" + "), r.forward_info.family]);
        const tick = el("input", { type: "checkbox", checked: picked.has(r.pair), "aria-label": t(`Marcar ${r.pair}`, `Tick ${r.pair}`) }) as HTMLInputElement;
        tick.addEventListener("change", () => { if (tick.checked) picked.add(r.pair); else picked.delete(r.pair); keep(); });
        const icon = (title: string, run: () => void, ic: HTMLElement, cls: string) => el("button", { type: "button", class: `fxfc-ic ${cls}`, title: `${title} · ${r.pair}`, "aria-label": `${title} ${r.pair}`, onclick: run }, ic);
        const tipN = (k: number) => (contributor === "COMPOSITE" ? t(`${r.composite.n[k]} valores (${r.composite.kind === "published" ? "pesquisas e oficiais" : "com modelos"})`, `${r.composite.n[k]} values (${r.composite.kind === "published" ? "surveys and official" : "with models"})`) : src ? `${nm(src.name)} · ${date(src.date)}` : `${r.summary.n[k]}`);
        const cell = (x: number | null, cls: string, title?: string) => el("td", { class: `n ${cls}${x == null ? " missing" : ""}`, title }, x == null ? "" : px(r.pair, x));
        return [
          el("tr", { class: "fxfc-pair" }, el("th", { scope: "row" }, el("button", { type: "button", class: "fxfc-open", title: `${11 + i} <GO>`, onclick: open }, ...label)), el("td", { class: "fxfc-code" }, r.pair), ...hz.map(() => el("td", {}))),
          el("tr", {}, el("th", { scope: "row", class: "fxfc-sub" }, t("Previsão", "Forecast")), el("td", { class: "fxfc-ics" }, tick, icon(t("Curva", "Curve"), () => void curveDialog([r.pair]), curveIcon(), "am"), icon(t("Histograma", "Histogram"), () => void histDialog(r.pair), histIcon(), "bl")),
            ...values.map((x, k) => cell(x, "fxfc-v", tipN(k)))),
          el("tr", {}, el("th", { scope: "row", class: "fxfc-sub" }, t("A termo", "Forward")), el("td", { class: "n fxfc-v", title: `${srcText(r.spot_source)} · ${date(r.spot_date)}` }, px(r.pair, r.spot)), ...r.forward.map((x) => cell(x, "fxfc-v", `${r.forward_info.sources.map((y) => srcText(y)).join(" + ")}${r.forward_info.asof ? ` · ${date(r.forward_info.asof)}` : ""}`)))];
      });
      activeExport = { name: `fxfc_${region}_${asof}`, header: ["pair", "row", "spot", ...hz.map((h) => h.label), "as_of", "source", "basis"], rows: picked.size ? exportRows.filter((r) => picked.has(String(r[0]))) : exportRows };
      fill(target, el("div", { class: "fxfc-grid" }, el("table", { class: "grid fxfc-overview" },
        el("thead", {}, el("tr", {}, el("th", {}), el("th", { class: "n" }, "Spot"), ...hz.map((h) => el("th", { class: "n", title: date(h.end) }, h.label)))), el("tbody", {}, rows))),
        errorLine(Object.assign({}, ...data.rows.map((r) => r.errors ?? {}))));
      const spots = data.rows.filter((r) => !r.error && !r.pending);
      v.status({ source: t("BCE SPF/MPD · BCB Focus · BCRA REM · OCDE · FMI · modelos", "ECB SPF/MPD · BCB Focus · BCRA REM · OECD · IMF · models"), event: asof, base: t(`spot ${srcText(spots[0]?.spot_source ?? "")}`, `spot ${srcText(spots[0]?.spot_source ?? "")}`), badge: "fresh", badgeText: asof === today ? t("atual", "fresh") : t("histórico", "historic") });
    }
    const fetchIt = async () => {
      try {
        data = await api(url, { signal: v.signal, timeoutMs: 90_000 });
        if (v.signal.aborted) return;
        draw();
        if (data!.pending.length) refreshAfter(v.every, 4_000, fetchIt);
      } catch (e) { fail(e, () => { skeleton(); void fetchIt(); }); }
    };
    drawFilters();
    await fetchIt();
  }

  // ------------------------------------------------------------------ the page of a pair
  async function detail(p: string) {
    v.subtitle(`${p} · ${pairName(p)}`);
    let d: Detail | null = null, pd: PairData | null = null, page = 0, sortBy: "date" | "name" = "date", kindPick: "all" | Kind = "all";
    skeleton();
    const list = () => (d?.contributors ?? []).filter((c) => kindPick === "all" || c.kind === kindPick).slice().sort((x, y) => (sortBy === "date" ? (y.date ?? "").localeCompare(x.date ?? "") || x.name.localeCompare(y.name, undefined, { numeric: true }) : x.name.localeCompare(y.name, undefined, { numeric: true })));
    const pages = () => Math.max(1, Math.ceil(list().length / PAGE));
    const drawBar = () => bar({ page: t(`Página ${page + 1}/${pages()}`, `Page ${page + 1}/${pages()}`), acts: [
      actBtn(96, t("Legenda", "Legend"), openLegend), actBtn(97, t("Gráfico", "Chart"), () => void curveDialog([p])), actBtn(98, t("Histograma", "Histogram"), () => void histDialog(p, 0, d ?? undefined)),
      menuAct(99, t("Exportar", "Export"), () => [{ label: t("Contribuidores (CSV)", "Contributors (CSV)"), run: () => { setExp(); v.exportCsv?.(); } }, { label: t("Resumo (CSV)", "Summary (CSV)"), run: () => { const was = activeExport; if (!d) return; activeExport = { name: `fxfc_${p}_${asof}_summary`, header: ["statistic", ...d.horizons.map((h) => h.label)], rows: [...(["median", "mean", "high", "low"] as const).map((k): ExportData["rows"][number] => [k, ...d!.summary[k]]), ["forward", ...d.forward]] }; v.exportCsv?.(); activeExport = was; } }])] });
    const setExp = () => { if (d) activeExport = { name: `fxfc_${p}_${asof}`, header: ["id", "contributor", "kind", "basis", "as_of", "source", "url", ...d.horizons.map((h) => h.label)], rows: list().map((c) => [c.id, c.name, c.kind, c.basis, c.date, c.source, c.url, ...c.values]) }; };
    const openSource = (c: Contributor) => { if (c.id.startsWith("FOCUS") || c.id.startsWith("TOP5")) v.run("FOCUS"); else if (c.kind === "model") v.run(c.id === "RW" ? `FRD ${p}` : `${p}=X CHART`); else if (c.url) window.open(c.url, "_blank", "noopener"); };
    const pairsHere = () => { const r = REGION_PAIRS[region] ?? []; return r.includes(p) ? r : [p, ...r]; };
    function draw() {
      if (!d) return;
      const x = d;
      page = Math.min(page, pages() - 1);
      drawBar();
      keys.clear();
      fill(quoteBox, pd ? fxQuoteHead(pd) : el("div", {}));
      fill(filters, el("button", { type: "button", class: "btn sm ghost", onclick: () => go({ pair: null }) }, t("← Visão geral", "← Overview")), lab(t("Região", "Region"), regionPick()),
        lab(t("Moeda", "Currency"), pickField(`${pairName(p)} (${p})`, () => pairsHere().map((k) => ({ label: `${k}  ${pairName(k)}`, checked: k === p, run: () => go({ pair: k }) })), "fxfc-con")), lab(t("Data-base", "As of"), asofIn(x.first_date)));
      const hz = x.horizons, lq = x.last_quarter;
      const stat = (label: string, vals: (number | null)[], cls = "", ns?: number[]) => [el("td", { class: "fxfc-l" }, label), ...vals.map((k, i) => el("td", { class: `n ${cls}${k == null ? " missing" : ""}`, title: ns ? t(`${ns[i]} valores`, `${ns[i]} values`) : undefined }, k == null ? "" : px(p, k)))];
      const fl = (c: string) => { const f = flag(ccy(c).flag); f.classList.add("fxfc-flag"); return f; };
      const fwdTip = `${x.forward_info.sources.map((y) => srcText(y)).join(" + ")}${x.forward_info.asof ? ` · ${date(x.forward_info.asof)}` : ""}`;
      const top = el("table", { class: "grid fxfc-sum" },
        el("thead", {}, el("tr", {}, el("th", { class: "fxfc-fl" }, fl(p.slice(0, 3)), el("span", {}, p), fl(p.slice(3))), el("th", {}), el("th", {}), ...hz.map((h) => el("th", { class: "n", title: date(h.end) }, h.label)))),
        el("tbody", {},
          el("tr", {}, el("td", { class: "fxfc-l" }, "Spot"), el("td", { class: "n", title: `${srcText(x.spot_source)} · ${date(x.spot_date)}` }, px(p, x.spot)), ...stat(t("Mediana", "Median"), x.summary.median, "fxfc-v", x.summary.n)),
          el("tr", {}, el("td", { class: "fxfc-box" }, lq ? qLabel(lq.key) : ""), el("td", { class: "fxfc-box n" }, t("Realizado", "Actual")), ...stat(t("Média", "Mean"), x.summary.mean, "fxfc-v", x.summary.n)),
          el("tr", {}, el("td", {}), el("td", { class: "n fxfc-v" }, px(p, lq?.actual)), ...stat(t("Máximo", "High"), x.summary.high, "fxfc-v")),
          el("tr", {}, el("td", { class: "fxfc-box" }, lq ? qLabel(lq.key) : ""), el("td", { class: "fxfc-box n", title: lq ? t(`Composto publicado até ${date(lq.asof)}, 60 dias antes do fim do trimestre`, `Composite published by ${date(lq.asof)}, 60 days before the quarter's end`) : undefined }, t("Previsão", "Forecast")), ...stat(t("Mínimo", "Low"), x.summary.low, "fxfc-v")),
          el("tr", { title: fwdTip }, el("td", {}), el("td", { class: "n" }, px(p, lq?.forecast)), ...stat(t("A termo", "Forward"), x.forward, "fxfc-v"))));
      const rows = list().slice(page * PAGE, (page + 1) * PAGE);
      rows.forEach((c, i) => keys.set(page * PAGE + i + 1, () => openSource(c)));
      const th = (label: string, on: boolean, run: () => void, cls = "") => el("th", { class: `sortable ${cls}`, "aria-sort": on ? "descending" : "none", onclick: run }, `${label}${on ? " ▾" : ""}`);
      const tbl = el("table", { class: "grid fxfc-det" },
        el("thead", {}, el("tr", {}, th(t(`Contribuidores (${list().length})`, `Contributors (${list().length})`), sortBy === "name", () => { sortBy = "name"; draw(); }), el("th", {}, t("Tipo", "Type")), th(t("Em", "As of"), sortBy === "date", () => { sortBy = "date"; draw(); }, "n"), ...hz.map((h) => el("th", { class: "n" }, h.label)))),
        el("tbody", {}, ...rows.map((c, i) => el("tr", { class: "fxfc-go", title: [srcText(c.source), t(...BASIS[c.basis]), c.technical ? t("premissa técnica, não é opinião", "technical assumption, not a view") : null, c.respondents ? t(`${c.respondents} respondentes`, `${c.respondents} respondents`) : null, c.release].filter(Boolean).join(" · "), onclick: () => openSource(c) },
          el("td", {}, el("span", { class: "fxfc-n" }, `${page * PAGE + i + 1})`), el("span", { class: "fxfc-name" }, nm(c.name)), c.url ? el("span", { class: "fxfc-doc", "aria-hidden": "true" }, "▤") : null), el("td", { class: `fxfc-k ${c.kind}` }, t(...KIND[c.kind])), el("td", { class: `n fxfc-v${c.stale ? " stale" : ""}` }, c.date ? date(c.date) : "—"),
          ...c.values.map((k) => el("td", { class: `n fxfc-v${k == null ? " missing" : ""}${c.stale ? " stale" : ""}` }, k == null ? "" : px(p, k)))))));
      const nav = el("div", { class: "fxfc-key" },
        ...(["all", "survey", "official", "bank", "model"] as const).map((k) => el("button", { type: "button", class: `btn sm${kindPick === k ? " primary" : ""}`, "aria-pressed": String(kindPick === k), onclick: () => { kindPick = k; page = 0; draw(); } }, k === "all" ? t("Todos", "All") : t(...KIND[k]))),
        el("span", { class: "fa-gap" }), el("button", { type: "button", class: "btn sm", disabled: page === 0, onclick: () => { page--; draw(); } }, t("◂ Anterior", "◂ Prev")), el("button", { type: "button", class: "btn sm", disabled: page >= pages() - 1, onclick: () => { page++; draw(); } }, t("Próxima ▸", "Next ▸")));
      fill(target, el("div", { class: "fxfc-grid fxfc-top" }, top), el("div", { class: "fxfc-grid fxfc-fill" }, tbl, list().length ? null : el("div", { class: "empty" }, t("Nenhum contribuidor deste tipo para o par.", "No contributor of this type for the pair."))), nav, errorLine(x.errors));
      setExp();
      v.status({ source: [...new Set(x.contributors.map((c) => srcText(c.source)))].slice(0, 6).join(" · "), event: x.asof, published: x.contributors.map((c) => c.date ?? "").sort().pop() || null, ingested: x.fetched_at, base: t(`composto: ${x.composite.kind === "published" ? "pesquisas e oficiais" : "todos, com modelos"}`, `composite: ${x.composite.kind === "published" ? "surveys and official" : "all, with models"}`), badge: "fresh", badgeText: asof === today ? t("atual", "fresh") : t("histórico", "historic") });
    }
    drawBar();
    fill(filters, lab(t("Região", "Region"), regionPick()), lab(t("Data-base", "As of"), asofIn()));
    void loadPair(p.slice(0, 3), p.slice(3)).then((x) => { pd = x; if (!v.signal.aborted && d) fill(quoteBox, fxQuoteHead(x)); }).catch(() => undefined);
    const fetchIt = async () => { try { d = await getDetail(p); if (!v.signal.aborted) draw(); } catch (e) { fail(e, () => { skeleton(); void fetchIt(); }); } };
    await fetchIt();
  }

  // ------------------------------------------------------------------ 2) ranking
  async function rankPage() {
    bar({});
    const p = cur();
    v.subtitle(rankMode === "region" ? t(...(REGIONS.find((r) => r[0] === region)!.slice(1) as [string, string])) : p);
    const subs = el("div", { class: "fxfc-rank-nav" }, el("div", { class: "fxfc-subtabs" }, ...([["RANKING", "currency", "Por moeda", "By Currency"], ["REGION", "region", "Por região", "By Region"], ["HISTORY", "history", "Histórico", "History"]] as [string, string, string, string][]).map(([tail, k, pt, en], i) =>
      el("button", { type: "button", class: `fxfc-subtab${rankMode === k ? " on" : ""}`, "aria-current": rankMode === k ? "page" : undefined, title: `${3 + i} <GO>`, onclick: () => go({ mode: tail }) }, el("span", { class: "n" }, `${3 + i}) `), t(pt, en)))));
    const line = el("div", { class: "fxfc-filters" });
    const body = el("div", { class: "fxfc-ranking" });
    fill(filters);
    fill(target, subs, line, body);
    let period = "", r: Rank | null = null, reg: RegionRank | null = null;
    const shown = new Set<string>(["CONS", "FWD"]);
    let from = "", to = "";
    const periodPick = (list: string[], run: (k: string) => void) => lab(t("Período", "Period"), pickField(period ? qLabel(period) : "—", () => list.map((k) => ({ label: `${qLabel(k)}`, checked: k === period, run: () => run(k) })), "fxfc-per"));
    const busy = () => fill(body, el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } })));
    const bad = (e: unknown, again: () => void) => { if ((e as Error)?.name === "AbortError" || v.signal.aborted) return; fill(body, el("div", { class: "err", role: "alert" }, el("div", {}, (e as Error).message), el("button", { type: "button", class: "btn sm", onclick: again }, t("Tentar de novo", "Retry")))); v.status({ badge: "error", badgeText: t("erro", "error") }); };
    const kindTag = (k: Kind) => el("span", { class: `fxfc-k ${k}`, title: t(...KIND[k]) }, k === "model" ? "M" : k === "official" ? "O" : k === "survey" ? "S" : k === "bank" ? "B" : "");
    const scoreTip = (x: RankRow) => t(`MAPE ${x.mape == null ? "—" : pct(x.mape, 2)} · direção certa ${x.hit == null ? "—" : pct(x.hit, 0)} · ${x.n} previsões${x.basis ? ` · ${BASIS[x.basis]?.[0]}` : ""}`, `MAPE ${x.mape == null ? "—" : pct(x.mape, 2)} · right direction ${x.hit == null ? "—" : pct(x.hit, 0)} · ${x.n} forecasts${x.basis ? ` · ${BASIS[x.basis]?.[1]}` : ""}`);
    const status = (errors: Record<string, string>) => v.status({ source: t("previsões publicadas × cotação realizada (Yahoo Finance)", "published forecasts × realised rate (Yahoo Finance)"), event: r?.end ?? null, ingested: r?.fetched_at, base: t("nota medida em back-test", "score measured by back-test"), badge: Object.keys(errors).length ? "stale" : "fresh", badgeText: Object.keys(errors).length ? t("parcial", "partial") : t("medido", "measured") });

    /** Forecast history of the target quarter: the spot, the consensus, the forward and each ticked forecaster. */
    function historyChart(x: Rank): HTMLElement {
      const box = el("div", { class: "fxfc-tv" }), legend = el("div", { class: "fxfc-key fxfc-tvk" }), tb = el("div", { class: "fxfc-tvb" }), wrap = el("div", { class: "fxfc-tvw" }, box, tb, legend);
      const dp = dpOf(x.pair, x.actual ?? x.spot[0]?.[1] ?? 1);
      requestAnimationFrame(() => {
        if (v.signal.aborted || !box.isConnected) return;
        const chart = makeChart(v, box);
        chart.applyOptions({ handleScroll: false, handleScale: false, layout: { fontSize: 10 } });
        const fmt = { type: "custom" as const, minMove: 10 ** -dp, formatter: (k: number) => num(k, dp) };
        const parts: [ReturnType<typeof chart.addSeries>, string][] = [];
        const put = (pts: [string, number][], token: string, o: { width?: 1 | 2; dash?: boolean; steps?: boolean } = {}) => {
          const data = pts.filter(([d]) => d >= from && d <= to).map(([d, k]) => ({ time: d as Time, value: k }));
          if (!data.length) return;
          const s = chart.addSeries(LineSeries, { color: cssVar(token), lineWidth: o.width ?? 1, lineStyle: o.dash ? LineStyle.Dashed : LineStyle.Solid, lineType: o.steps ? 1 : 0, priceLineVisible: false, lastValueVisible: false, pointMarkersVisible: data.length < 14, priceFormat: fmt });
          s.setData(data);
          parts.push([s, token]);
        };
        put(x.spot, "--chart-line");
        const key: [string, string][] = [["Spot", "--chart-line"]];
        let i = 0;
        for (const row of x.rows) {
          if (!shown.has(row.id) || !row.points?.length) continue;
          const token = row.id === "CONS" ? "--series-7" : row.id === "FWD" ? "--bb-cyan" : LINES[i++ % LINES.length];
          put(row.points, token, { width: row.id === "CONS" || row.id === "FWD" ? 2 : 1, steps: row.kind === "survey", dash: row.kind === "model" });
          key.push([`${nm(row.name)} ${px(x.pair, row.points[row.points.length - 1][1])}`, token]);
        }
        if (x.actual != null && parts[0]) parts[0][0].createPriceLine({ price: x.actual, color: cssVar("--up"), lineWidth: 1, lineStyle: LineStyle.Dotted, axisLabelVisible: true, title: t("realizado", "actual") });
        chart.timeScale().fitContent();
        v.onDispose(onThemeChange(() => { try { for (const [s, token] of parts) s.applyOptions({ color: cssVar(token) }); } catch { /* chart removed */ } }));
        fill(legend, ...key.map(([l, token]) => el("span", { style: { color: `var(${token})` } }, l)));
        let track = false, zoom = false;
        const tool = (text: string, run: () => boolean) => { const b = el("button", { type: "button", class: "fxfc-cb", "aria-pressed": "false", onclick: () => b.setAttribute("aria-pressed", String(run())) }, text); return b; };
        fill(tb, tool(t("＋ Rastrear", "＋ Track"), () => { track = !track; chart.applyOptions({ crosshair: { vertLine: { visible: track, labelVisible: track }, horzLine: { visible: track, labelVisible: track } } }); return track; }),
          tool("⌕ Zoom", () => { zoom = !zoom; chart.applyOptions({ handleScroll: zoom, handleScale: zoom }); if (!zoom) chart.timeScale().fitContent(); return zoom; }));
        chart.applyOptions({ crosshair: { vertLine: { visible: false, labelVisible: false }, horzLine: { visible: false, labelVisible: false } } });
      });
      return wrap;
    }
    const RANGES: [string, string, string, () => [string, string]][] = [
      ["TARGET", "Até o alvo", "Up to the target", () => { const e = r!.end, d = new Date(Date.parse(e) - 430 * 864e5); return [iso(d), e]; }],
      ["1Y", "12 meses", "12 months", () => { const e = r!.end, d = new Date(Date.parse(e) - 365 * 864e5); return [iso(d), e]; }],
      ["6M", "6 meses", "6 months", () => { const e = r!.end, d = new Date(Date.parse(e) - 183 * 864e5); return [iso(d), e]; }],
      ["CUSTOM", "Personalizado", "Custom", () => [from, to]]];
    const pairPick = () => lab(t("Moeda", "Currency"), pickField(p, () => [...new Set([...(REGION_PAIRS[region] ?? []), "EURUSD", "USDJPY", "GBPUSD", "USDBRL"])].map((k) => ({ label: `${k}  ${pairName(k)}`, checked: k === p, run: () => go({ pair: k }) })), "fxfc-per"),
      el("button", { type: "button", class: "btn sm", title: t("Outro par", "Another pair"), onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, CCYS.filter((c) => c.c !== "USD").map((c) => ({ label: pairOf(c.c, "USD").join(""), run: () => go({ pair: pairOf(c.c, "USD").join("") }) })), { plain: true }) }, "…"));

    async function byCurrency() {
      const draw = () => {
        if (!r) return;
        const x = r;
        const dateIn = (val: string, set: (k: string) => void, label: string) => { const i = el("input", { type: "date", class: "bb-amber-input fxfc-date", value: val, max: today, "aria-label": label }) as HTMLInputElement; i.addEventListener("keydown", (e) => e.stopPropagation()); i.addEventListener("change", () => { if (i.value) { set(i.value); rangeKey = "CUSTOM"; keep(); void load0(); } }); return i; };
        const rg = RANGES.find((k) => k[0] === rangeKey) ?? RANGES[0];
        fill(line, pairPick(), periodPick(x.periods, (k) => { period = k; void load0(); }), pickField(t(rg[1], rg[2]), () => RANGES.map(([k, a, b, f]) => ({ label: t(a, b), checked: k === rangeKey, run: () => { rangeKey = k; keep(); [from, to] = f(); void load0(); } })), "fxfc-per"),
          dateIn(from, (k) => { from = k; }, t("De", "From")), el("span", { class: "fxfc-l" }, "–"), dateIn(to, (k) => { to = k; }, t("Até", "To")));
        const ranked = x.rows.filter((k) => k.rank != null), bench = x.rows.filter((k) => k.kind === "benchmark"), rest = x.rows.filter((k) => k.rank == null && k.kind !== "benchmark");
        const tick = (k: RankRow) => { const i = el("input", { type: "checkbox", checked: shown.has(k.id), disabled: !k.points?.length, "aria-label": t(`Mostrar ${nm(k.name)} no gráfico`, `Show ${nm(k.name)} on the chart`) }) as HTMLInputElement; i.addEventListener("click", (e) => e.stopPropagation()); i.addEventListener("change", () => { if (i.checked) shown.add(k.id); else shown.delete(k.id); fill(plotBox, boxHead(6, t(`Histórico de previsões · ${x.pair} ${qLabel(x.period)}`, `Forecast History · ${x.pair} ${qLabel(x.period)}`)), historyChart(x)); }); return i; };
        const row = (k: RankRow) => el("tr", { title: scoreTip(k) }, el("td", { class: "fxfc-tk" }, tick(k)), el("td", {}, el("span", { class: "fxfc-name" }, nm(k.name)), kindTag(k.kind)), el("td", { class: "n" }, k.rank == null ? "" : String(k.rank)), el("td", { class: `n fxfc-v${k.score == null ? " missing" : ""}` }, k.score == null ? t("sem hist.", "no history") : num(k.score, 2)));
        const sum = (label: string, val: string, title?: string) => el("tr", { title }, el("td", {}), el("td", { class: "fxfc-l" }, label), el("td", {}), el("td", { class: "n" }, val));
        const errs = x.rows.filter((k) => k.mape != null && k.kind !== "benchmark").map((k) => k.mape!);
        const plotBox = el("section", {}, boxHead(6, t(`Histórico de previsões · ${x.pair} ${qLabel(x.period)}`, `Forecast History · ${x.pair} ${qLabel(x.period)}`)), historyChart(x));
        fill(body, el("section", {}, el("div", { class: "fxfc-grid fxfc-rk" }, el("table", { class: "grid fxfc-top10" },
          el("thead", {}, el("tr", {}, el("th", {}), el("th", {}, t("Melhores previsores", "Top Forecasters")), el("th", { class: "n" }, t("Pos.", "Rank")), el("th", { class: "n" }, t("Nota", "Score")))),
          el("tbody", {}, ...ranked.map(row), ranked.length ? el("tr", { class: "fxfc-gap" }, el("td", { colspan: "4" })) : el("tr", {}, el("td", { colspan: "4", class: "missing" }, t("Nenhum previsor com duas previsões deste trimestre.", "No forecaster with two forecasts of this quarter."))),
            ...bench.map(row), ...rest.map(row), el("tr", { class: "fxfc-gap" }, el("td", { colspan: "4" })),
            el("tr", { class: "fxfc-hd" }, el("td", { colspan: "4" }, t("Resumo", "Summary"))), sum(t("Spot realizado (fim do período)", "Actual Spot (end of period)"), px(x.pair, x.actual), `${srcText(x.source)} · ${date(x.end)}`), sum(t("Previsores elegíveis", "Eligible Forecasters"), String(x.eligible)),
            sum(t("Erro absoluto mediano", "Median absolute error"), errs.length ? pct(errs.sort((m, n) => m - n)[Math.floor(errs.length / 2)], 2) : "—"), sum(t("Melhor que o termo", "Better than the forward"), (() => { const f = bench.find((k) => k.id === "FWD")?.score; return f == null ? "—" : `${ranked.filter((k) => k.score! > f).length}/${ranked.length}`; })())))),
          errorLine(x.errors)), plotBox);
        activeExport = { name: `fxfc_ranking_${x.pair}_${x.period}`, header: ["rank", "id", "forecaster", "kind", "basis", "score", "mape", "hit_rate", "forecasts", "actual"], rows: x.rows.map((k) => [k.rank ?? null, k.id, k.name, k.kind, k.basis, k.score, k.mape, k.hit, k.n, k.actual ?? null]) };
        status(x.errors);
      };
      const load0 = async () => {
        busy();
        try {
          const own = rangeKey === "CUSTOM", q = { period: period || undefined, from: own ? from || undefined : undefined, to: own ? to || undefined : undefined };
          r = await api(`/api/fxfc/${p}/ranking?${qs(q)}`, { signal: v.signal, timeoutMs: 90_000 });
          if (v.signal.aborted) return;
          period = r!.period;
          if (!from || rangeKey !== "CUSTOM") [from, to] = (RANGES.find((k) => k[0] === rangeKey && k[0] !== "CUSTOM") ?? RANGES[0])[3]();
          if (shown.size === 2) r!.rows.filter((k) => k.rank != null).slice(0, 2).forEach((k) => shown.add(k.id));
          draw();
        } catch (e) { bad(e, () => void load0()); }
      };
      await load0();
    }

    async function byRegion() {
      const draw = () => {
        if (!reg) return;
        const x = reg;
        fill(line, lab(t("Região", "Region"), regionPick()), periodPick(x.periods, (k) => { period = k; void load0(); }), el("span", { class: "fxfc-l" }, t(`média de ${x.pairs.length} pares`, `average of ${x.pairs.length} pairs`)));
        fill(body, el("section", {}, el("div", { class: "fxfc-grid" }, el("table", { class: "grid fxfc-top10" },
          el("thead", {}, el("tr", {}, ...[t("Previsor", "Forecaster"), t("Tipo", "Type")].map((k) => el("th", {}, k)), ...[t("Pos.", "Rank"), t("Nota", "Score"), "MAPE", t("Direção", "Hit rate"), t("Pares", "Pairs"), t("Previsões", "Forecasts")].map((k) => el("th", { class: "n" }, k)))),
          el("tbody", {}, ...x.rows.map((k) => el("tr", { title: scoreTip(k) }, el("td", { class: "fxfc-name" }, nm(k.name)), el("td", { class: `fxfc-k ${k.kind}` }, t(...KIND[k.kind])), el("td", { class: "n" }, k.rank == null ? "" : String(k.rank)), el("td", { class: "n fxfc-v" }, num(k.score, 2)), el("td", { class: "n" }, k.mape == null ? "—" : pct(k.mape, 2)), el("td", { class: "n" }, k.hit == null ? "—" : pct(k.hit, 0)), el("td", { class: "n" }, String(k.pairs ?? "")), el("td", { class: "n" }, String(k.n))))))),
          el("div", { class: "fxfc-note" }, t(`Pares: ${x.pairs.join(", ")}. Fontes de um só par (SPF, Focus, REM) entram só onde há pelo menos dois pares.`, `Pairs: ${x.pairs.join(", ")}. Single-pair sources (SPF, Focus, REM) rank only where there are at least two pairs.`)), errorLine(x.errors)));
        activeExport = { name: `fxfc_ranking_${x.region}_${x.period}`, header: ["rank", "id", "forecaster", "kind", "score", "mape", "hit_rate", "pairs", "forecasts"], rows: x.rows.map((k) => [k.rank ?? null, k.id, k.name, k.kind, k.score, k.mape, k.hit, k.pairs, k.n]) };
        status(x.errors);
      };
      const load0 = async () => {
        if (!reg) busy();
        try {
          reg = await api(`/api/fxfc/ranking?${qs({ region, period: period || undefined })}`, { signal: v.signal, timeoutMs: 90_000 });
          if (v.signal.aborted) return;
          period = reg!.period;
          draw();
          if (reg!.pending.length) refreshAfter(v.every, 4_000, load0);
        } catch (e) { bad(e, () => void load0()); }
      };
      await load0();
    }

    async function history() {
      let what: "score" | "rank" = "score";
      const draw = () => {
        if (!r) return;
        const x = r, hs = x.history;
        fill(line, pairPick(), pickField(what === "score" ? t("Nota", "Score") : t("Posição", "Rank"), () => [{ label: t("Nota", "Score"), checked: what === "score", run: () => { what = "score"; draw(); } }, { label: t("Posição", "Rank"), checked: what === "rank", run: () => { what = "rank"; draw(); } }], "fxfc-per"));
        const ids = new Map<string, RankRow>();
        hs.forEach((h) => h.rows.forEach((k) => { if (k.score != null && !ids.has(k.id)) ids.set(k.id, k); }));
        const at = (h: Rank["history"][number], id: string) => h.rows.find((k) => k.id === id);
        const avg = (id: string) => { const z = hs.map((h) => at(h, id)?.score).filter((k): k is number => k != null); return z.length ? z.reduce((m, n) => m + n, 0) / z.length : null; };
        const order = [...ids.keys()].sort((m, n) => (avg(n) ?? 0) - (avg(m) ?? 0));
        const cell = (k?: RankRow) => { const z = what === "score" ? k?.score : k?.rank; return el("td", { class: `n fxfc-v${z == null ? " missing" : ""}`, title: k ? scoreTip(k) : undefined }, z == null ? "" : what === "score" ? num(z, 1) : String(z)); };
        fill(body, el("section", {}, el("div", { class: "fxfc-grid" }, el("table", { class: "grid fxfc-top10" },
          el("thead", {}, el("tr", {}, el("th", {}, t("Previsor", "Forecaster")), el("th", {}, t("Tipo", "Type")), el("th", { class: "n" }, t("Média", "Average")), ...hs.map((h) => el("th", { class: "n fxfc-go", title: t("Abrir este trimestre", "Open this quarter"), onclick: () => go({ mode: "RANKING" }) }, qLabel(h.period))))),
          el("tbody", {}, el("tr", { class: "fxfc-hd" }, el("td", {}, t("Spot realizado", "Actual spot")), el("td", {}), el("td", {}), ...hs.map((h) => el("td", { class: "n", title: h.error }, px(x.pair, h.actual)))), el("tr", { class: "fxfc-hd" }, el("td", {}, t("Elegíveis", "Eligible")), el("td", {}), el("td", {}), ...hs.map((h) => el("td", { class: "n" }, String(h.eligible ?? "")))),
            ...order.map((id) => { const k = ids.get(id)!; return el("tr", {}, el("td", { class: "fxfc-name" }, nm(k.name)), el("td", { class: `fxfc-k ${k.kind}` }, t(...KIND[k.kind])), el("td", { class: "n" }, num(avg(id), 1)), ...hs.map((h) => cell(at(h, id)))); })))), errorLine(x.errors)));
        activeExport = { name: `fxfc_history_${x.pair}`, header: ["id", "forecaster", "kind", "average", ...hs.map((h) => h.period)], rows: order.map((id) => { const k = ids.get(id)!; return [id, k.name, k.kind, avg(id), ...hs.map((h) => { const z = at(h, id); return what === "score" ? z?.score ?? null : z?.rank ?? null; })]; }) };
        status(x.errors);
      };
      const load0 = async () => { busy(); try { r = await api(`/api/fxfc/${p}/ranking?${qs({ history: "1" })}`, { signal: v.signal, timeoutMs: 120_000 }); if (!v.signal.aborted) draw(); } catch (e) { bad(e, () => void load0()); } };
      await load0();
    }
    await (rankMode === "region" ? byRegion() : rankMode === "history" ? history() : byCurrency());
  }

  if (pair && !isCcy(pair.slice(0, 3))) toast(t("Par desconhecido", "Unknown pair"));
  void (ranking ? rankPage() : pair ? detail(pair) : overview());
}

/** Pairs of each region (same list as the worker's REGIONS). */
const REGION_PAIRS: Record<string, string[]> = {
  G10: ["EURUSD", "USDJPY", "EURJPY", "GBPUSD", "EURGBP", "USDCHF", "EURCHF", "USDCAD", "AUDUSD", "NZDUSD", "USDNOK", "USDSEK", "USDDKK", "EURNOK", "EURSEK"],
  ASIA: ["USDCNY", "USDHKD", "USDINR", "USDKRW", "USDSGD", "USDTWD", "USDTHB", "USDIDR", "USDMYR", "USDPHP"],
  EMEA: ["EURPLN", "USDPLN", "EURHUF", "EURCZK", "EURRON", "USDTRY", "USDZAR"],
  LATAM: ["USDBRL", "EURBRL", "USDMXN", "USDCLP", "USDCOP", "USDARS"],
  MIDEAST: ["USDILS", "USDSAR", "USDAED"],
};
const pairsAll = () => [...new Set([...Object.values(REGION_PAIRS).flat(), ...CCYS.flatMap((a) => CCYS.filter((b) => b.c !== a.c).map((b) => pairOf(a.c, b.c).join("")))])];
