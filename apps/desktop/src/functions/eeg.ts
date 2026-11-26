// EEG — Earnings Estimates Graph (worker: eeg.py, GET /api/eeg/<ticker>): how the consensus for each fiscal period moved,
// against the share price on its own (left) axis, so a re-rating and a revision are told apart.
//   Estimate types: Fixed period (one line per fiscal period) · Rolling (Q1/Q2/FY1/FY2: the period that was next on
//   each date) · Actuals vs estimates (the last reported quarters: consensus the day before vs the actual).
//   Compare: Periods, or Sector (FY1 revision of the company vs the median revision of same-sector peers, % since start).
//   Sources: Yahoo consensus (now and 7/30/60/90 days ago + daily snapshots kept by the worker) and, on request, the
//   user's own EST records (/api/estimates/<t>/history, personal — fetched only when that source is added).
// Tails: <TICKER> EEG [REV] [ROLL|ACT] [SECT] [NOPX] [1M|3M|1Y|3Y|MAX] [AAAA-MM-DD..AAAA-MM-DD] [WEEKLY|MONTHLY]
//        [P=<period>[!]]… [EST] [NOCONS] [NOED]
import "./eeg.css";
import { LineSeries, type IChartApi, type ISeriesApi, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, tableExport, type Col } from "../ui";
import { makeChart } from "./charts";
import { cssVar, onThemeChange } from "../design/theme";
import { withBar } from "./actbar";

type N = number | null;
interface Pt { date: string; value: number; kind?: string; key?: string; label?: string }
interface MetricBlock { current: N; low: N; high: N; analysts: N; year_ago: N; growth: N; up_30d?: N; down_30d?: N; points: Pt[] }
interface Period { key: string; rel: string; kind: "q" | "y"; end: string; fy: number; q: number | null; label: string;
  eps: MetricBlock; revenue: MetricBlock; currency: string | null }
interface Actual { end: string; reported: string | null; actual: N; estimate: N; surprise: N; difference: N; label: string }
interface Sector { group?: string | null; method?: string | null; peers: string[]; used?: string[]; series: (Pt & { n?: number })[];
  company: Pt[] | null; errors?: string[]; error: string | null }
interface Data {
  ticker: string; symbol: string; market: string; name: string | null; currency: string | null; fye_month: number | null;
  periods: Period[]; rolling: Record<Metric, Record<string, Pt[]>>; actuals: Actual[];
  prices: { date: string; close: number }[]; price_source: string | null; price_error: string | null;
  snapshots: { count: number; since: string | null }; source: string; ingested_at: string; stale: boolean; notes: string[];
  sector?: Sector;
}
interface OwnRow { id: number; metric: string; period: string; value: number; source: string; as_of: string; deleted: number; chain: number }

type Metric = "eps" | "revenue";
type Mode = "fixed" | "rolling" | "actuals";
type Range = "1M" | "3M" | "1Y" | "3Y" | "MAX";
type Freq = "daily" | "weekly" | "monthly";
interface Sel { key: string; on: boolean }
interface Opts {
  metric: Metric; mode: Mode; sector: boolean; price: boolean; range: Range | null; from: string | null; to: string | null;
  freq: Freq; periods: Sel[] | null; own: boolean; cons: boolean; editor: boolean;
}

const RANGES: Range[] = ["1M", "3M", "1Y", "3Y", "MAX"];
const ROLL_KEYS = ["Q1", "Q2", "FY1", "FY2"];
const COLORS = ["--series-1", "--series-2", "--series-4", "--series-3", "--series-5", "--series-6", "--series-7", "--series-8"];
const DR = /^(\d{4}-\d{2}-\d{2})\.\.(\d{4}-\d{2}-\d{2})$/;
const METRIC_LABEL: Record<Metric, [string, string]> = { eps: ["LPA", "Headline EPS"], revenue: ["Receita", "Revenue"] };
const OWN_METRIC: Record<Metric, string> = { eps: "lpa", revenue: "receita" };

function parseTails(tails: string[]): Opts {
  const tk = tails.map((x) => x.toUpperCase());
  const dr = tk.map((x) => DR.exec(x)).find(Boolean);
  const ps = tk.filter((x) => x.startsWith("P=")).map((x) => ({ key: x.slice(2).replace(/!$/, "").toLowerCase(), on: !x.endsWith("!") }));
  return {
    metric: tk.includes("REV") ? "revenue" : "eps",
    mode: tk.includes("ROLL") ? "rolling" : tk.includes("ACT") ? "actuals" : "fixed",
    sector: tk.includes("SECT"), price: !tk.includes("NOPX"),
    range: dr ? null : ((RANGES.find((r) => tk.includes(r)) ?? "3M") as Range),
    from: dr ? dr[1] : null, to: dr ? dr[2] : null,
    freq: tk.includes("WEEKLY") ? "weekly" : tk.includes("MONTHLY") ? "monthly" : "daily",
    periods: ps.length ? ps : null, own: tk.includes("EST"), cons: !tk.includes("NOCONS"), editor: !tk.includes("NOED"),
  };
}

function toTails(o: Opts): string[] {
  return [
    ...(o.metric === "revenue" ? ["REV"] : []), ...(o.mode === "rolling" ? ["ROLL"] : o.mode === "actuals" ? ["ACT"] : []),
    ...(o.sector ? ["SECT"] : []), ...(o.price ? [] : ["NOPX"]),
    ...(o.from && o.to ? [`${o.from}..${o.to}`] : o.range && o.range !== "3M" ? [o.range] : []),
    ...(o.freq !== "daily" ? [o.freq.toUpperCase()] : []),
    ...(o.periods ?? []).map((p) => `P=${p.key.toUpperCase()}${p.on ? "" : "!"}`),
    ...(o.own ? ["EST"] : []), ...(o.cons ? [] : ["NOCONS"]), ...(o.editor ? [] : ["NOED"]),
  ];
}

// One fetch per ticker/compare for a few minutes: every editor change re-renders the panel through its tails.
const memo = new Map<string, { at: number; p: Promise<Data> }>();
function load(ticker: string, sector: boolean, refresh: boolean, signal: AbortSignal): Promise<Data> {
  const k = `${ticker}|${sector ? 1 : 0}`;
  const hit = memo.get(k);
  if (!refresh && hit && Date.now() - hit.at < 5 * 60_000) return hit.p;
  const p = api<Data>(`/api/eeg/${encodeURIComponent(ticker)}?${qs({ compare: sector ? "sector" : "periods", years: 10, refresh: refresh ? 1 : undefined })}`,
                      { timeoutMs: sector ? 120_000 : 45_000 });
  memo.set(k, { at: Date.now(), p });
  p.catch(() => memo.delete(k));
  void signal;
  return p;
}

const iso = (d: Date) => d.toISOString().slice(0, 10);
function rangeStart(r: Range, end: string, first: string | null): string {
  const d = new Date(`${end}T00:00:00Z`);
  if (r === "MAX") return first ?? iso(new Date(d.getTime() - 3 * 365.25 * 864e5));
  const months = { "1M": 1, "3M": 3, "1Y": 12, "3Y": 36 }[r];
  d.setUTCMonth(d.getUTCMonth() - months);
  return iso(d);
}

function sample(px: { date: string; close: number }[], f: Freq) {
  if (f === "daily") return px;
  const out = new Map<string, { date: string; close: number }>();
  for (const b of px) {
    const d = new Date(`${b.date}T00:00:00Z`);
    let k: string;
    if (f === "monthly") k = b.date.slice(0, 7);
    else { const m = new Date(d); m.setUTCDate(d.getUTCDate() - ((d.getUTCDay() + 6) % 7)); k = iso(m); }
    out.set(k, b);  // the last close of each week / month
  }
  return [...out.values()];
}

/** Value at or before a date (estimates are step data between their points). */
function at(pts: Pt[], d: string): N {
  let v: N = null;
  for (const p of pts) { if (p.date <= d) v = p.value; else break; }
  return v;
}

interface Line { id: string; title: string; color: string; pts: Pt[]; detail?: string; fmt: (x: N) => string; scale: "left" | "right";
  dots?: boolean; noLine?: boolean }

function ownLines(rows: OwnRow[], metric: Metric, periods: Period[]): { label: string; pts: Pt[] }[] {
  // The user's EST trail per (period, source): the live value after each revision; a tombstone ends the line.
  const want = OWN_METRIC[metric];
  const groups = new Map<string, OwnRow[]>();
  for (const r of rows) {
    if (r.metric !== want) continue;
    const k = `${r.period}|${r.source}`;
    groups.set(k, [...(groups.get(k) ?? []), r]);
  }
  const label = (p: string) => {
    const m = /^(\d{4})(?:Q([1-4]))?$/.exec(p);
    if (!m) return p;
    const hit = periods.find((x) => x.fy === Number(m[1]) && (m[2] ? x.q === Number(m[2]) : x.kind === "y"));
    return hit ? hit.label : m[2] ? `Q${m[2]} FY${m[1].slice(2)}` : `FY${m[1].slice(2)}`;
  };
  const out: { label: string; pts: Pt[] }[] = [];
  for (const [k, rs] of groups) {
    const [period, source] = k.split("|");
    const pts: Pt[] = [];
    for (const r of [...rs].sort((a, b) => a.as_of.localeCompare(b.as_of) || a.id - b.id)) {
      if (r.deleted) break;
      const last = pts[pts.length - 1];
      if (last && last.date === r.as_of.slice(0, 10)) last.value = r.value;
      else pts.push({ date: r.as_of.slice(0, 10), value: r.value });
    }
    if (pts.length) out.push({ label: `${label(period)} · ${source === "manual" ? t("minha", "mine") : source}`, pts });
  }
  return out;
}

register({
  name: "EEG",
  title: ["Gráfico de estimativas de resultado", "Earnings Estimates Graph"],
  needsSecurity: true,
  aliases: ["EEST"],
  tails: ["REV", "ROLL", "ACT", "SECT", "NOPX", "1M", "3M", "1Y", "3Y", "MAX", "WEEKLY", "MONTHLY", "EST", "NOCONS", "NOED"],
  usage: "<TICKER> EEG [REV] [ROLL|ACT] [SECT] [NOPX] [1M|3M|1Y|3Y|MAX] [AAAA-MM-DD..AAAA-MM-DD]",
  examples: ["AAPL.US EEG", "PETR4 EEG", "MSFT.US EEG ROLL 1Y", "VALE3 EEG SECT", "AAPL.US EEG ACT"],
  help: [
    "Como o consenso de cada período fiscal se moveu, contra o preço da ação. Cada período escolhido é uma linha própria (dá para ver a "
    + "estimativa do ano que vem subir enquanto a deste trimestre cai). Tipos: período fixo, móvel (Q1/Q2/FY1/FY2 = o período que era o "
    + "próximo em cada data) ou realizado × estimado (as surpresas dos últimos trimestres). O preço fica no eixo da esquerda, atrás das "
    + "estimativas, para separar uma reprecificação de uma revisão. Compare períodos de uma empresa, ou a empresa contra o setor (revisão "
    + "do FY1 contra a mediana dos pares). Fonte: consenso do Yahoo Finance (não oficial, uso pessoal: hoje e 7/30/60/90 dias atrás); o "
    + "worker guarda um instantâneo por dia, então o histórico cresce além de 90 dias para os ativos que você abre. '+ Adicionar estimativas' "
    + "traz as suas do EST.",
    "How the consensus for each fiscal period has moved, against the share price. Each fiscal period you add is its own line, so you can "
    + "watch next year's estimate rise while this quarter's falls. Types: fixed period, rolling (Q1/Q2/FY1/FY2 = the period that was next "
    + "on each date) or actuals vs estimates (the last quarters' surprises). The price sits on its own left axis behind the estimates, so a "
    + "re-rating and a revision are told apart. Compare periods of one company, or the company against its sector (FY1 revision vs the "
    + "peers' median). Source: Yahoo Finance consensus (unofficial, personal use: now and 7/30/60/90 days ago); the worker keeps one "
    + "snapshot a day, so the history grows past 90 days for the names you open. '+ Add more estimates' brings in your own from EST.",
  ],
  async render(v: View) {
    const sec = v.ctx.security!;
    const o = parseTails(v.ctx.tails);
    const go = (p: Partial<Opts>) => v.retail(toTails({ ...o, ...p }));
    loading(v, "Yahoo Finance");
    let d: Data;
    try {
      d = await load(sec, o.sector, false, v.signal);
    } catch (e) { showError(v, e); return; }
    let own: OwnRow[] = [];
    let ownErr: string | null = null;
    if (o.own) {
      try {
        own = (await api<{ items: OwnRow[] }>(`/api/estimates/${encodeURIComponent(d.ticker)}/history`, { signal: v.signal })).items ?? [];
      } catch (e) { ownErr = e instanceof Error ? e.message : String(e); }
    }
    const metric = o.metric;
    const mLabel = t(...METRIC_LABEL[metric]);
    const fmtV = (x: N) => (x == null ? "—" : metric === "revenue" ? big(x, 2) : num(x, 2));
    const short = d.ticker.replace(/\.(US|YF)$/, "");

    // ---- period choices
    const fixedOpts = d.periods.map((p) => ({ key: p.key, label: p.label }));
    const rollOpts = ROLL_KEYS.filter((k) => (d.rolling[metric]?.[k] ?? []).length).map((k) => ({ key: k.toLowerCase(), label: k }));
    const opts = o.mode === "rolling" ? rollOpts : fixedOpts;
    const defaults = (): Sel[] => (o.mode === "rolling" ? rollOpts.filter((x) => x.key !== "fy2").slice(0, 3)
      : d.periods.filter((p) => p.rel !== "+1y").slice(0, 3)).map((x) => ({ key: x.key, on: true }));
    const valid = (o.periods ?? []).filter((p) => opts.some((x) => x.key === p.key));
    const sels: Sel[] = valid.length ? valid : defaults();

    // ---- dates
    const today = iso(new Date());
    const end = o.to ?? (d.prices.length ? d.prices[d.prices.length - 1].date > today ? d.prices[d.prices.length - 1].date : today : today);
    const allDates = [...d.prices.map((b) => b.date), ...d.periods.flatMap((p) => p[metric].points.map((x) => x.date))].sort();
    let start = o.from ?? rangeStart(o.range ?? "3M", end, allDates[0] ?? null);
    if (!o.from && o.mode === "actuals" && !o.sector) {  // the four reported quarters span ~a year: show them all
      const first = d.actuals.map((a) => a.reported).filter((x): x is string => !!x).sort()[0];
      if (first) {
        const f = new Date(`${first}T00:00:00Z`);
        f.setUTCDate(f.getUTCDate() - 14);
        if (iso(f) < start) start = iso(f);
      }
    }
    const inR = (x: string) => x >= start && x <= end;

    // ---- lines
    const lines: Line[] = [];
    let ci = 0;
    const color = () => COLORS[ci++ % COLORS.length];
    if (o.sector) {
      const s = d.sector;
      if (s?.company?.length) lines.push({ id: "co", title: `${short} › ${t("Revisão do LPA FY1", "FY1 EPS revision")}`, color: color(),
        pts: s.company.filter((x) => inR(x.date)), fmt: (x) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, 2)}%`), scale: "right", dots: true });
      if (s?.series?.length) lines.push({ id: "sect", title: `${t("Setor", "Sector")} › ${s.group ?? "—"} (${t("mediana", "median")}, ${s.used?.length ?? 0} ${t("pares", "peers")})`,
        color: color(), pts: s.series.filter((x) => inR(x.date)), fmt: (x) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, 2)}%`), scale: "right", dots: true,
        detail: (s.used ?? []).join(", ") });
    } else if (o.mode === "actuals") {
      const acts = d.actuals.filter((a) => a.reported && inR(a.reported));
      lines.push({ id: "est", title: `${short} › ${t("LPA estimado (véspera)", "EPS estimate (day before)")}`, color: color(),
        pts: acts.filter((a) => a.estimate != null).map((a) => ({ date: a.reported!, value: a.estimate!, label: a.label })), fmt: fmtV, scale: "right", dots: true, noLine: true });
      lines.push({ id: "act", title: `${short} › ${t("LPA realizado", "EPS actual")}`, color: color(),
        pts: acts.filter((a) => a.actual != null).map((a) => ({ date: a.reported!, value: a.actual!, label: a.label })), fmt: fmtV, scale: "right", dots: true, noLine: true });
    } else if (o.cons) {
      sels.forEach((s, i) => {
        const c = COLORS[i % COLORS.length];
        ci = Math.max(ci, i + 1);
        if (!s.on) return;
        if (o.mode === "rolling") {
          const name = s.key.toUpperCase();
          const pts = (d.rolling[metric]?.[name] ?? []).filter((x) => inR(x.date));
          lines.push({ id: s.key, title: `${short} › ${mLabel} · ${name} ${t("Est.", "Est.")}`, color: c, pts, fmt: fmtV, scale: "right", dots: true,
            detail: [...new Set(pts.map((x) => x.label).filter(Boolean))].join(" → ") });
        } else {
          const p = d.periods.find((x) => x.key === s.key)!;
          const b = p[metric];
          const rv = b.up_30d != null || b.down_30d != null ? ` · ${t("revisões 30d", "30d revisions")} ↑${b.up_30d ?? 0} ↓${b.down_30d ?? 0}` : "";
          lines.push({ id: s.key, title: `${short} › ${mLabel} · ${p.label} ${t("Est.", "Est.")}`, color: c, pts: b.points.filter((x) => inR(x.date)), fmt: fmtV,
            scale: "right", dots: true,
            detail: `${t("fim", "ends")} ${date(p.end)} · ${b.analysts ?? "—"} ${t("analistas", "analysts")} · ${t("mín", "low")} ${fmtV(b.low)} · ${t("máx", "high")} ${fmtV(b.high)}`
              + (b.year_ago != null ? ` · ${t("ano anterior", "year ago")} ${fmtV(b.year_ago)}` : "") + (b.growth != null ? ` · ${t("cresc.", "growth")} ${pct(b.growth, 1)}` : "") + rv });
        }
      });
    }
    if (o.own && !o.sector && o.mode !== "actuals") {
      for (const ol of ownLines(own, metric, d.periods)) {
        lines.push({ id: `own:${ol.label}`, title: `${short} › ${mLabel} · ${ol.label}`, color: color(), pts: ol.pts.filter((x) => inR(x.date)), fmt: fmtV, scale: "right", dots: true });
      }
    }
    const px = o.price ? sample(d.prices.filter((b) => inR(b.date)), o.freq) : [];
    const priceLine: Line | null = o.price ? { id: "px", title: `${short} › ${t("Último preço", "Last Price")}`, color: "--chart-line",
      pts: px.map((b) => ({ date: b.date, value: b.close })), fmt: (x) => num(x, 2), scale: "left" } : null;
    const all = [...lines, ...(priceLine ? [priceLine] : [])];

    // ---- toolbar
    const mSel = el("select", { class: "field sm eeg-metric", onchange: (e: Event) => go({ metric: (e.target as HTMLSelectElement).value as Metric }) },
      (["eps", "revenue"] as Metric[]).map((k) => el("option", { value: k, selected: k === metric }, t(...METRIC_LABEL[k]))));
    const fSel = el("select", { class: "field sm eeg-freq", title: t("Periodicidade do preço", "Price periodicity"),
      onchange: (e: Event) => go({ freq: (e.target as HTMLSelectElement).value as Freq }) },
      ([["daily", "Diário", "Daily"], ["weekly", "Semanal", "Weekly"], ["monthly", "Mensal", "Monthly"]] as const)
        .map(([k, pt, en]) => el("option", { value: k, selected: o.freq === k }, t(pt, en))));
    const seg = el("div", { class: "seg sm" }, RANGES.map((r) => el("button", { class: !o.from && o.range === r ? "on" : "", "aria-pressed": String(!o.from && o.range === r),
      onclick: () => go({ range: r, from: null, to: null }) }, r === "MAX" ? "Max" : r)));
    const dIn = (val: string, which: "from" | "to") => el("input", { type: "date", class: "field sm eeg-date", value: val,
      onchange: (e: Event) => {
        const x = (e.target as HTMLInputElement).value;
        if (!x) return;
        const f = which === "from" ? x : start, to = which === "to" ? x : end;
        if (f <= to) go({ from: f, to, range: null });
      } });
    const edBtn = el("button", { class: "btn sm", onclick: () => go({ editor: !o.editor }) }, o.editor ? t("Ocultar editor »", "Hide Editor »") : t("« Mostrar editor", "« Show Editor"));
    const refBtn = el("button", { class: "btn sm ghost", title: t("Buscar de novo no Yahoo (ignora o cache de 6 h)", "Fetch again from Yahoo (skips the 6 h cache)"),
      onclick: async () => { try { await load(sec, o.sector, true, v.signal); go({}); } catch (e) { showError(v, e); } } }, "↻");
    fill(v.tool, withBar(v, { sec, title: t("Gráfico de estimativas", "Earnings Estimates Graph"), refresh: () => refBtn.click(), fns: [["EE", t("Resultados e estimativas", "Earnings & estimates")], ["EM", t("Matriz de resultados", "Earnings matrix")], ["ANR", t("Recomendações de analistas", "Analyst recommendations")], ["EST", t("Suas estimativas", "Your estimates")]] }, el("div", { class: "toolbar eeg-tool" }, mSel, fSel, seg, dIn(start, "from"), el("span", { class: "eeg-dash" }, "–"), dIn(end, "to"),
      el("span", { class: "cap" }, d.currency ?? ""), el("span", { class: "tb-spacer" }), refBtn, edBtn)));

    // ---- body
    const box = el("div", { class: "eeg-chart" });
    const legend = el("div", { class: "eeg-legend" });
    const open = new Set<string>();
    const legendVal = new Map<string, HTMLElement>();
    const paintLegend = () => {
      legendVal.clear();
      fill(legend, ...all.map((L) => {
        const val = el("span", { class: "eeg-lv" }, L.fmt(L.pts.length ? L.pts[L.pts.length - 1].value : null));
        legendVal.set(L.id, val);
        const hasDetail = !!L.detail;
        return el("div", { class: "eeg-lrow" },
          el("button", { class: "eeg-plus", disabled: !hasDetail, title: hasDetail ? t("Detalhes", "Details") : "",
            onclick: () => { if (open.has(L.id)) open.delete(L.id); else open.add(L.id); paintLegend(); } }, open.has(L.id) ? "−" : "+"),
          el("span", { class: "eeg-sw", style: { background: `var(${L.color})` } }),
          el("span", { class: "eeg-lt" }, L.title), val,
          open.has(L.id) && L.detail ? el("div", { class: "eeg-ld" }, L.detail) : null);
      }));
    };
    paintLegend();
    const notes: (string | HTMLElement)[] = [];
    if (o.sector && d.sector?.error) notes.push(d.sector.error);
    const METHOD: Record<string, [string, string]> = {
      brapi_sector: ["brapi Pro, mesmo setor, valores de mercado mais próximos", "brapi Pro, same sector, nearest market caps"],
      gics_sub: ["S&P 500, mesma subindústria GICS", "S&P 500, same GICS sub-industry"],
      gics_sector: ["S&P 500, mesmo setor GICS", "S&P 500, same GICS sector"] };
    if (o.sector && d.sector?.method) notes.push(`${t("Pares", "Peers")}: ${METHOD[d.sector.method] ? t(...METHOD[d.sector.method]) : d.sector.method}${d.sector.group ? ` — ${d.sector.group}` : ""}. ${t("Revisão = variação % da estimativa FY1 desde o ponto mais antigo (90 dias).", "Revision = % change of the FY1 estimate since the oldest point (90 days).")}`);
    if (o.mode === "actuals" && metric === "revenue") notes.push(t("O Yahoo não publica o histórico de estimativas de receita: realizado × estimado só para LPA.", "Yahoo publishes no revenue estimate history: actuals vs estimates is EPS only."));
    if (metric === "revenue" && o.mode !== "actuals" && !o.sector) notes.push(t("Receita: o Yahoo dá só a estimativa de hoje; a linha cresce com os instantâneos diários.", "Revenue: Yahoo gives only today's estimate; the line grows with the daily snapshots."));
    if (o.own && ownErr) notes.push(`EST: ${ownErr}`);
    if (o.own && !ownErr && !ownLines(own, metric, d.periods).length) notes.push(t(`Nenhuma estimativa sua de ${metric === "eps" ? "LPA" : "receita"} para ${d.ticker} no EST.`, `No ${metric === "eps" ? "EPS" : "revenue"} estimate of yours for ${d.ticker} in EST.`));
    if (d.price_error) notes.push(`${t("Preço", "Price")}: ${d.price_error}`);
    notes.push(...d.notes);
    if (!lines.some((L) => L.pts.length)) notes.push(t("Sem pontos de estimativa no intervalo — amplie as datas.", "No estimate points in the range — widen the dates."));

    // editor
    const radio = (name: string, label: string, on: boolean, run: () => void, disabled = false) =>
      el("label", { class: `eeg-opt${disabled ? " dis" : ""}` }, el("input", { type: "radio", name: `${name}-${v.panelId}`, checked: on, disabled, onchange: run }), label);
    const check = (label: string, on: boolean, run: (x: boolean) => void) =>
      el("label", { class: "eeg-opt" }, el("input", { type: "checkbox", checked: on, onchange: (e: Event) => run((e.target as HTMLInputElement).checked) }), label);
    const periodsBox = () => {
      if (o.sector || o.mode === "actuals") {
        return el("div", { class: "eeg-hint" }, o.sector ? t("Na comparação setorial a linha é o FY1.", "Sector compare uses FY1.")
          : t("Os últimos trimestres divulgados, na data da divulgação.", "The last reported quarters, on their report date."));
      }
      const set = (i: number, p: Partial<Sel> | null) => {
        const next = sels.map((s) => ({ ...s }));
        if (p === null) next.splice(i, 1); else Object.assign(next[i], p);
        go({ periods: next.length ? next : [] });
      };
      const free = opts.filter((x) => !sels.some((s) => s.key === x.key));
      return el("div", { class: "eeg-periods" },
        sels.map((s, i) => el("div", { class: "eeg-prow" },
          el("input", { type: "checkbox", checked: s.on, onchange: (e: Event) => set(i, { on: (e.target as HTMLInputElement).checked }) }),
          el("span", { class: "eeg-sw", style: { background: `var(${COLORS[i % COLORS.length]})` } }),
          el("select", { class: "field sm", onchange: (e: Event) => set(i, { key: (e.target as HTMLSelectElement).value }) },
            opts.filter((x) => x.key === s.key || free.includes(x)).map((x) => el("option", { value: x.key, selected: x.key === s.key }, x.label))),
          el("button", { class: "ibtn sm eeg-x", title: t("Remover", "Remove"), onclick: () => set(i, null) }, "✕"))),
        el("button", { class: "eeg-add", disabled: !free.length, onclick: () => go({ periods: [...sels, { key: free[0].key, on: true }] }) },
          `+ ${t("Adicionar períodos", "Add More Periods")}`));
    };
    const editor = el("div", { class: "eeg-editor" },
      el("div", { class: "sect" }, t("Tipos de estimativa", "Estimate Types")),
      el("div", { class: "eeg-grp" },
        radio("type", t("Estimativas: período fixo", "Estimates: Fixed Period"), o.mode === "fixed", () => go({ mode: "fixed", periods: null })),
        radio("type", t("Estimativas: móvel", "Estimates: Rolling"), o.mode === "rolling", () => go({ mode: "rolling", periods: null })),
        radio("type", t("Realizado × estimado", "Actuals vs Estimates"), o.mode === "actuals", () => go({ mode: "actuals" }))),
      el("div", { class: "sect" }, t("Comparar", "Compare")),
      el("div", { class: "eeg-grp eeg-row" },
        radio("cmp", t("Períodos", "Periods"), !o.sector, () => go({ sector: false })),
        radio("cmp", t("Setores", "Sectors"), o.sector, () => go({ sector: true }))),
      el("div", { class: "eeg-grp" }, check(t("Incluir preço", "Include Price"), o.price, (x) => go({ price: x }))),
      el("div", { class: "sect" }, t("Períodos da estimativa", "Estimate Periods")),
      periodsBox(),
      el("div", { class: "sect" }, t("Fontes da estimativa", "Estimate Sources")),
      el("div", { class: "eeg-grp" },
        check(t("Consenso padrão", "Standard Consensus"), o.cons, (x) => go({ cons: x })),
        el("div", { class: "eeg-src" }, "Yahoo Finance"),
        o.own ? check(t("Minhas estimativas (EST)", "My estimates (EST)"), true, () => go({ own: false })) : null,
        o.own ? el("div", { class: "eeg-src" }, t("registradas por você no EST", "recorded by you in EST")) : null,
        o.own ? null : el("button", { class: "eeg-add", title: t("Inclui as suas estimativas do EST (dados pessoais)", "Adds your own estimates from EST (personal data)"),
          onclick: () => go({ own: true }) }, `+ ${t("Adicionar estimativas", "Add More Estimates")}`)),
      el("div", { class: "eeg-foot cap" }, d.snapshots.count
        ? t(`${d.snapshots.count} instantâneo(s) diário(s) desde ${date(d.snapshots.since)}`, `${d.snapshots.count} daily snapshot(s) since ${date(d.snapshots.since)}`)
        : t("sem instantâneos ainda", "no snapshots yet")));

    let actualsTable: HTMLElement | null = null;
    if (o.mode === "actuals" && !o.sector && d.actuals.length) {
      actualsTable = el("table", { class: "grid eeg-acts" },
        el("thead", {}, el("tr", {}, ...[t("Período", "Period"), t("Fim", "End"), t("Divulgação", "Reported"), t("Estimado", "Estimate"),
          t("Realizado", "Actual"), t("Diferença", "Difference"), t("Surpresa", "Surprise")].map((h, i) => el("th", { class: i > 2 ? "n" : "" }, h)))),
        el("tbody", {}, ...[...d.actuals].reverse().map((a) => el("tr", {},
          el("td", {}, a.label), el("td", {}, date(a.end)), el("td", {}, date(a.reported)), el("td", { class: "n" }, num(a.estimate, 2)),
          el("td", { class: "n" }, num(a.actual, 2)), el("td", { class: `n ${a.difference == null ? "" : a.difference >= 0 ? "up" : "down"}` }, a.difference == null ? "—" : `${a.difference > 0 ? "+" : ""}${num(a.difference, 2)}`),
          el("td", { class: `n ${a.surprise == null ? "" : a.surprise >= 0 ? "up" : "down"}` }, a.surprise == null ? "—" : `${a.surprise > 0 ? "+" : ""}${pct(a.surprise, 1)}`)))));
    }

    const main = el("div", { class: "eeg-main" }, el("div", { class: "eeg-plot" }, box, legend),
      notes.length ? el("div", { class: "eeg-notes note info" }, notes.join(" · ")) : null, actualsTable);
    fill(v.body, el("div", { class: "eeg-wrap" }, el("div", { class: `eeg${o.editor ? "" : " noed"}` }, main, o.editor ? editor : null)));

    // ---- chart
    const chart: IChartApi = makeChart(v, box);
    // The chart-wide formatter wins over each series' own: revenue in compact units (bi / mi), the rest with 2 decimals.
    chart.applyOptions({ leftPriceScale: { visible: !!priceLine && priceLine.pts.length > 0 }, rightPriceScale: { visible: true, minimumWidth: 64 },
      localization: { locale: "pt-BR", priceFormatter: (p: number) => (Math.abs(p) >= 1e6 ? big(p, 2) : num(p, 2)) } });
    const series: { L: Line; s: ISeriesApi<"Line"> }[] = [];
    const paintSeries = () => {
      for (const { L, s } of series) {
        s.applyOptions({ color: cssVar(L.color) });  // a solid colour: lightweight-charts cannot parse color-mix()
      }
    };
    if (priceLine && priceLine.pts.length) {
      const s = chart.addSeries(LineSeries, { priceScaleId: "left", lineWidth: 1, priceLineVisible: false, lastValueVisible: true,
        crosshairMarkerVisible: false, priceFormat: { type: "custom", formatter: (x: number) => num(x, 2), minMove: 0.01 } });
      s.setData(priceLine.pts.map((p) => ({ time: p.date as Time, value: p.value })));
      series.push({ L: priceLine, s });
    }
    for (const L of lines) {
      if (!L.pts.length) continue;
      const s = chart.addSeries(LineSeries, { priceScaleId: "right", lineWidth: 2, lineVisible: !L.noLine, pointMarkersVisible: !!L.dots, pointMarkersRadius: L.noLine ? 4 : 3,
        priceLineVisible: false, lastValueVisible: true,
        priceFormat: { type: "custom", formatter: (x: number) => L.fmt(x), minMove: metric === "revenue" && !o.sector ? 1 : 0.0001 } });
      s.setData(L.pts.map((p) => ({ time: p.date as Time, value: p.value })));
      series.push({ L, s });
    }
    paintSeries();
    v.onDispose(onThemeChange(() => paintSeries()));
    chart.timeScale().fitContent();
    chart.subscribeCrosshairMove((param) => {
      const when = param.time ? String(param.time) : null;
      for (const L of all) {
        const node = legendVal.get(L.id);
        if (!node) continue;
        node.textContent = L.fmt(when ? at(L.pts, when) : L.pts.length ? L.pts[L.pts.length - 1].value : null);
      }
    });

    // ---- status / export
    v.subtitle(`${d.name ?? d.ticker} · ${d.symbol}`);
    const rows: { series: string; date: string; value: number; label: string; kind: string }[] =
      all.flatMap((L) => L.pts.map((p) => ({ series: L.title, date: p.date, value: p.value, label: p.label ?? "", kind: p.kind ?? "" })));
    const cols: Col<(typeof rows)[number]>[] = [
      { key: "series", label: t("Série", "Series") }, { key: "date", label: t("Data", "Date") }, { key: "value", label: t("Valor", "Value"), num: true },
      { key: "label", label: t("Período", "Period") }, { key: "kind", label: t("Origem", "Origin") }];
    v.setExport(() => tableExport(`eeg_${short}`, rows, cols));
    v.status({ source: d.source + (d.price_source ? ` · ${t("preço", "price")}: ${d.price_source}` : ""), ingested: d.ingested_at,
               base: `${mLabel} · ${d.currency ?? ""}`, ...sourceBadge(d.source, d.ingested_at, 6 * 60, d.stale) });
  },
});
