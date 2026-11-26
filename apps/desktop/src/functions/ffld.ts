// FFLD — valuation football field (worker: football.py, GET /api/ffld/<ticker>). Horizontal value-per-share ranges
// from several methods against the current price: DCF base case ± its sensitivity (or the user's saved DCF cases with
// CASES), peer multiples from COMP (P/E, P/B, EV/EBITDA, EV/Revenue: peers' p25–p75 × the company's own metric), the
// company's own 5-year P/E range × today's earnings, third-party analyst targets, and the 52-week / 5-year trading
// ranges. The current price is the vertical line; a hover shows the components of a bar (value, date, source); the
// table beneath repeats every number with its unit and as-of date, and methods without data are listed with the
// reason ("não disponível: …") — never drawn as a bar at zero. Bars built from incomplete inputs are hatched.
//   FFLD <TICKER> [CASES]
import "./ffld.css";
import { api, qs } from "../api";
import { register } from "../command";
import { big, curSym, date, dateTime, num, recoText, t } from "../format";
import { box, boxHead, kvStrip, pageTabs } from "../screen";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, type Col } from "../ui";
import { cssVar, onThemeChange } from "../design/theme";

type Pair = [string, string];
type N = number | null | undefined;

interface Component { label: Pair; value: number | string | null; date: string | null; source: string | null; unit: string | null }
interface Bar {
  key: string; label: Pair; low: number; mid: number | null; high: number; currency: string; source: string; as_of: string | null;
  method: Pair; components: Component[]; notes: Pair[]; missing: string[]; partial: boolean; personal: boolean;
  vs_price: { low: N; mid: N; high: N }; fixture?: boolean; model?: string;
}
interface Unavailable { key: string; label: Pair; reason: Pair; source: string | null }
interface Field {
  ticker: string; name: string | null; kind: string; currency: string; unit: Pair; mode: "public" | "cases"; personal: boolean;
  price: { value: number; date: string; source: string | null; basis: Pair; ingested_at?: string | null; age_sessions?: number; stale?: boolean };
  bars: Bar[]; unavailable: Unavailable[]; axis: { min: number; max: number } | null; method: Pair[]; notes?: Pair[];
  foreign_issuer?: string | null; price_sources: string[]; errors: Record<string, string>; computed_at: string;
}

const tr = (p: Pair | null | undefined) => (p ? t(p[0], p[1]) : "");
const CASES = ["CASES", "CASOS"];
const f2 = (x: N) => (x == null ? "—" : num(x, 2));
const sg = (x: N) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, 1)}%`);
const updn = (x: N) => (x == null ? "" : x > 0 ? "scr-up" : x < 0 ? "scr-down" : "");

/** A component value with its unit: money in mi/bi, multiples in x, rates in %, prices with 2 decimals. */
function compValue(c: Component): string {
  const v = c.value;
  if (v == null) return "—";
  if (typeof v === "string") return recoText(v);
  switch (c.unit) {
    case "money": case "count": return big(v, 2);
    case "x": return `${num(v, 2)}x`;
    case "%": return `${num(v, 2)}%`;
    case "text": return String(v);
    default: return num(v, 2);
  }
}

/** Bar colour by method family: the categorical series palette (--series-N); the trading ranges, which are market
 *  facts rather than valuations, in the neutral ink. --series-1 is the accent blue, kept for the price line. */
function barColor(key: string): string {
  if (key.startsWith("dcf")) return cssVar("--series-2", cssVar("--accent"));
  if (key.startsWith("comps")) return cssVar("--series-6", cssVar("--accent"));
  if (key === "own_pe") return cssVar("--series-4", cssVar("--text-secondary"));
  if (key === "analyst") return cssVar("--series-3", cssVar("--accent"));
  return cssVar("--text-muted", cssVar("--text-secondary"));
}

// The UI keeps the last answer per query for a minute: switching tabs or the language re-renders without a request.
const memo = new Map<string, { at: number; d: Field }>();

register({
  name: "FFLD",
  title: ["Football field de valuation", "Valuation football field"],
  needsSecurity: true,
  aliases: ["FOOT"],
  tails: CASES,
  usage: "FFLD <TICKER> [CASES]",
  examples: ["WEGE3 FFLD", "PETR4 FFLD", "AAPL.US FFLD", "WEGE3 FFLD CASES"],
  help: [
    "Football field: faixas de valor por ação de vários métodos comparadas com o preço atual (linha vertical), na moeda do preço (R$ ou US$ por ação). Barras: DCF (caso base com as premissas padrão; faixa = WACC ± 1 pp × g ± 0,5 pp da sensibilidade do DCF; Ke × g para bancos), com CASES os seus casos DCF salvos (dados pessoais; valores gravados ao salvar), múltiplos de pares do COMP (P/L, P/VP, EV/EBITDA, EV/Receita: percentis 25–75 dos pares × a métrica da própria empresa; múltiplos de EV convertidos para o acionista com dívida líquida = EV − valor de mercado e ações = valor de mercado ÷ preço; múltiplos ≤ 0 excluídos), P/L histórico próprio de 5 anos × lucro atual (p10–p90), preço-alvo de analistas (terceiros, via brapi Pro; sem dados → \"sem estimativas disponíveis\") e as faixas de negociação de 52 semanas e 5 anos (preços ajustados por desdobramentos). Passe o mouse numa barra para ver os componentes com data e fonte; a tabela abaixo repete os números com a data-base de cada insumo. Métodos sem dados aparecem como \"não disponível: motivo\", nunca como barra em zero; barras com dados incompletos ficam hachuradas (parciais). Casos salvos são convertidos para as ações de hoje pelos desdobramentos/grupamentos depois da data de avaliação. Bancos e seguradoras: sem EV/EBITDA e EV/Receita (EV não significativo). BDRs e emissores estrangeiros nos EUA (ADRs: último relatório anual 20-F/40-F na SEC): os métodos de fundamentos são recusados (moedas e unidades diferentes). Preço com mais de 3 pregões é marcado como desatualizado. Ações da B3 e dos EUA (TICKER.US).",
    "Football field: value-per-share ranges from several methods against the current price (vertical line), in the price's currency (R$ or US$ per share). Bars: DCF (base case on the default assumptions; range = WACC ± 1 pp × g ± 0.5 pp from DCF's sensitivity; Ke × g for banks), with CASES your saved DCF cases (personal data; values recorded when saved), COMP peer multiples (P/E, P/B, EV/EBITDA, EV/Revenue: the peers' 25th–75th percentile × the company's own metric; EV multiples converted to equity with net debt = EV − market cap and shares = market cap ÷ price; multiples ≤ 0 excluded), own 5-year P/E × current earnings (p10–p90), analyst target prices (third-party, via brapi Pro; no data → \"no estimates available\") and the 52-week and 5-year trading ranges (split-adjusted prices). Hover a bar for its components with date and source; the table beneath repeats the numbers with the as-of date of each input. Methods without data show as \"not available: reason\", never as a bar at zero; bars with incomplete data are hatched (partial). Saved cases are converted to today's shares with the splits/reverse splits after their valuation date. Banks and insurers: no EV/EBITDA or EV/Revenue (EV not meaningful). BDRs and foreign issuers in the US (ADRs: latest annual report a 20-F/40-F at the SEC): the fundamentals-based methods are refused (different currencies and units). A price more than 3 sessions old is flagged stale. B3 and US stocks (TICKER.US).",
  ],
  async render(v) {
    const cases = v.ctx.tails.some((x) => CASES.includes(x.toUpperCase()));
    const sec = v.ctx.security!;
    const others = v.ctx.tails.filter((x) => !CASES.includes(x.toUpperCase()));
    const chips = () => [
      el("button", { class: `chip ${cases ? "" : "on"}`, title: t("Só dados públicos (DCF com premissas padrão)", "Public data only (DCF on default assumptions)"),
        onclick: () => v.retail(others) }, t("Padrão", "Default")),
      el("button", { class: `chip ${cases ? "on" : ""}`, title: t("Inclui seus casos DCF salvos (dados pessoais)", "Includes your saved DCF cases (personal data)"),
        onclick: () => v.retail([...others, "CASES"]) }, t("Com casos salvos", "With saved cases")),
      el("button", { class: "btn", title: t("Ignorar caches e recalcular", "Bypass caches and recompute"), onclick: () => load(true) }, t("Atualizar", "Refresh")),
    ];
    const load = async (refresh = false) => {
      v.tool.replaceChildren(...chips());
      const q = qs({ cases: cases ? 1 : undefined, refresh: refresh ? 1 : undefined });
      const key = `${sec}?${q.replace(/&?refresh=1/, "")}`;
      const hit = memo.get(key);
      if (!refresh && hit && Date.now() - hit.at < 60_000) return renderField(v, hit.d);
      loading(v, "DCF · COMP · brapi · CVM / SEC");
      try {
        const d = await api<Field>(`/api/ffld/${encodeURIComponent(sec)}?${q}`, { signal: v.signal, timeoutMs: 240_000 });
        memo.set(key, { at: Date.now(), d });
        renderField(v, d);
      } catch (e) {
        showError(v, e);
      }
    };
    await load();
  },
});

// ---------------------------------------------------------------- chart

interface Layout { left: number; right: number; top: number; row: number; x: (p: number) => number; rows: { bar: Bar; y: number }[] }

/** Nice axis ticks between lo and hi (about n of them). */
function ticks(lo: number, hi: number, n = 6): number[] {
  const span = hi - lo || Math.abs(hi) || 1;
  const raw = span / n;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((s) => s >= raw) ?? 10 * mag;
  const out: number[] = [];
  for (let x = Math.ceil(lo / step) * step; x <= hi + step * 1e-9; x += step) out.push(Math.round(x / step) * step);
  return out;
}

function drawField(ctx: CanvasRenderingContext2D, w: number, h: number, d: Field): Layout {
  const font = cssVar("--sans", "monospace");
  const text = cssVar("--text-primary"), muted = cssVar("--chart-axis", cssVar("--text-muted")), accent = cssVar("--accent");
  const line = cssVar("--chart-grid", cssVar("--border"));
  ctx.font = `12px ${font}`;
  const labels = d.bars.map((b) => tr(b.label) + (b.partial ? "*" : ""));
  const left = Math.min(Math.max(120, ...labels.map((s) => ctx.measureText(s).width + 14)), Math.max(140, w * 0.34));
  const right = 16, top = 22, bottom = 22;
  const n = Math.max(1, d.bars.length);
  const row = Math.max(18, Math.min(34, (h - top - bottom) / n));
  const lo = d.axis?.min ?? 0, hi = d.axis?.max ?? 1;
  const x = (p: number) => left + ((p - lo) / (hi - lo || 1)) * (w - left - right);
  const layout: Layout = { left, right, top, row, x, rows: [] };
  // grid and axis labels
  ctx.textAlign = "center";
  ctx.textBaseline = "alphabetic";
  for (const tk of ticks(lo, hi)) {
    const xx = Math.round(x(tk)) + 0.5;
    ctx.strokeStyle = line;
    ctx.beginPath(); ctx.moveTo(xx, top - 4); ctx.lineTo(xx, top + n * row); ctx.stroke();
    ctx.fillStyle = muted;
    ctx.font = `10.5px ${font}`;
    ctx.fillText(num(tk, tk >= 100 ? 0 : 2), xx, top + n * row + 14);
  }
  // bars
  d.bars.forEach((b, i) => {
    const y = top + i * row;
    layout.rows.push({ bar: b, y });
    const bh = Math.max(8, row * 0.56), by = y + (row - bh) / 2;
    ctx.font = `12px ${font}`;
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    ctx.fillStyle = text;
    ctx.fillText(labels[i], left - 8, y + row / 2);
    const x1 = x(b.low), x2 = x(b.high);
    const bw = Math.max(3, x2 - x1);   // a one-point bar (low = high) still shows as a thin marker at its value
    const col = barColor(b.key);
    ctx.fillStyle = col;
    ctx.globalAlpha = b.partial ? 0.45 : 0.85;
    ctx.fillRect(x1 - (x2 - x1 < 3 ? 1.5 : 0), by, bw, bh);
    ctx.globalAlpha = 1;
    if (b.partial) {   // hatching: built from incomplete inputs
      ctx.save();
      ctx.beginPath(); ctx.rect(x1, by, bw, bh); ctx.clip();
      ctx.strokeStyle = col;
      ctx.lineWidth = 1;
      for (let k = x1 - bh; k < x1 + bw; k += 5) { ctx.beginPath(); ctx.moveTo(k, by + bh); ctx.lineTo(k + bh, by); ctx.stroke(); }
      ctx.restore();
      ctx.strokeStyle = col;
      ctx.strokeRect(x1 + 0.5, by + 0.5, bw - 1, bh - 1);
    }
    if (b.mid != null) {
      const xm = Math.round(x(b.mid)) + 0.5;
      ctx.strokeStyle = text;
      ctx.lineWidth = 2;
      ctx.beginPath(); ctx.moveTo(xm, by - 2); ctx.lineTo(xm, by + bh + 2); ctx.stroke();
      ctx.lineWidth = 1;
    }
    ctx.font = `10.5px ${font}`;
    ctx.fillStyle = muted;
    ctx.textAlign = "right";
    if (x1 - 4 > left + 24) ctx.fillText(num(b.low, 2), x1 - 4, y + row / 2);
    ctx.textAlign = "left";
    if (x2 + 4 < w - 30) ctx.fillText(num(b.high, 2), x2 + 4, y + row / 2);
  });
  // current price
  const xp = Math.round(x(d.price.value)) + 0.5;
  ctx.strokeStyle = accent;
  ctx.lineWidth = 1.5;
  ctx.setLineDash([5, 3]);
  ctx.beginPath(); ctx.moveTo(xp, top - 6); ctx.lineTo(xp, top + n * row); ctx.stroke();
  ctx.setLineDash([]);
  ctx.lineWidth = 1;
  ctx.fillStyle = accent;
  ctx.font = `600 11px ${font}`;
  ctx.textAlign = xp > w - 120 ? "right" : xp < left + 120 ? "left" : "center";
  ctx.textBaseline = "alphabetic";
  ctx.fillText(`${t("Preço", "Price")} ${curSym(d.currency)} ${num(d.price.value, 2)}`, xp, top - 9);
  return layout;
}

function chart(v: View, d: Field): HTMLElement {
  const cv = el("canvas", { class: "ffld-cv" }) as HTMLCanvasElement;
  const tip = el("div", { class: "ffld-tip", hidden: true });
  const wrap = el("div", { class: "ffld-chart", style: { height: `${Math.max(140, d.bars.length * 30 + 52)}px` } }, cv, tip);
  let layout: Layout | null = null;
  let frame = 0;
  const paint = () => {
    frame = 0;
    const r = cv.getBoundingClientRect();
    if (!r.width || !r.height) return;
    const dpr = window.devicePixelRatio || 1;
    cv.width = Math.round(r.width * dpr);
    cv.height = Math.round(r.height * dpr);
    const ctx = cv.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, r.width, r.height);
    layout = drawField(ctx, r.width, r.height, d);
  };
  const redraw = () => { if (!frame) frame = requestAnimationFrame(paint); };
  const ro = new ResizeObserver(redraw);
  ro.observe(cv);
  // Theme (or colour-blind palette) switches change the tokens the canvas read: repaint.
  const offTheme = onThemeChange(redraw);
  v.onDispose(() => { cancelAnimationFrame(frame); ro.disconnect(); offTheme(); });

  cv.addEventListener("mousemove", (e) => {
    const r = cv.getBoundingClientRect();
    const my = e.clientY - r.top;
    const hit = layout?.rows.find((x) => my >= x.y && my < x.y + layout!.row);
    if (!hit) { tip.hidden = true; return; }
    fill(tip, tipBody(hit.bar, d));
    tip.hidden = false;
    const tw = tip.offsetWidth, th = tip.offsetHeight;
    const mx = e.clientX - r.left;
    tip.style.left = `${Math.max(2, Math.min(r.width - tw - 2, mx + 14))}px`;
    tip.style.top = `${Math.max(2, Math.min(wrap.clientHeight - th - 2, my + 12))}px`;
  });
  cv.addEventListener("mouseleave", () => { tip.hidden = true; });
  return wrap;
}

function tipBody(b: Bar, d: Field): HTMLElement {
  const comps = b.components.slice(0, 14);
  return el("div", {},
    el("div", { class: "ffld-tt" }, tr(b.label), b.personal ? el("span", { class: "ffld-pers" }, t(" pessoal", " personal")) : null),
    el("div", { class: "ffld-tl" }, `${t("Baixo", "Low")} ${f2(b.low)} · ${t("Meio", "Mid")} ${f2(b.mid)} · ${t("Alto", "High")} ${f2(b.high)} ${curSym(d.currency)}`),
    el("table", { class: "ffld-ttbl" }, el("tbody", {}, ...comps.map((c) =>
      el("tr", {}, el("td", {}, tr(c.label)), el("td", { class: "n" }, compValue(c)), el("td", { class: "ffld-d" }, c.date ? date(c.date) : ""))))),
    b.components.length > comps.length ? el("div", { class: "ffld-tl" }, t(`+${b.components.length - comps.length} na tabela abaixo`, `+${b.components.length - comps.length} in the table below`)) : null,
    b.partial ? el("div", { class: "ffld-warn" }, `${t("Parcial — falta", "Partial — missing")}: ${b.missing.join(", ")}`) : null,
    el("div", { class: "ffld-tl" }, `${t("Fonte", "Source")}: ${b.source} · ${t("data-base", "as of")} ${date(b.as_of)}`));
}

// ---------------------------------------------------------------- page

function renderField(v: View, d: Field) {
  const sym = curSym(d.currency);
  const unit = tr(d.unit);
  const strip = kvStrip([
    [`FFLD ${d.ticker}`, d.name ?? ""],
    [t("Preço", "Price"), `${sym} ${num(d.price.value, 2)}`],
    d.price.stale
      ? [t("em", "on"), `${date(d.price.date)} · ${t(`${d.price.age_sessions} pregões atrás`, `${d.price.age_sessions} sessions ago`)}`, "scr-down"]
      : [t("em", "on"), date(d.price.date)],
    [t("Unidade", "Unit"), unit],
    [t("Métodos", "Methods"), `${d.bars.length} / ${d.bars.length + d.unavailable.length}`],
    d.personal ? [t("Modo", "Mode"), t("com casos salvos (pessoal)", "with saved cases (personal)")] : null,
  ], tr(d.price.basis));

  const cols: Col<Bar>[] = [
    { key: "label", label: t("Método", "Method"), fmt: (_x, b) => el("span", { class: b.partial ? "ffld-part" : "" }, tr(b.label) + (b.partial ? " *" : "")),
      raw: (b) => tr(b.label), title: (b) => tr(b.method) },
    { key: "low", label: t(`Baixo (${sym})`, `Low (${sym})`), num: true, fmt: f2 },
    { key: "mid", label: t(`Meio (${sym})`, `Mid (${sym})`), num: true, fmt: f2 },
    { key: "high", label: t(`Alto (${sym})`, `High (${sym})`), num: true, fmt: f2 },
    { key: "vs_low", label: t("Baixo vs preço", "Low vs price"), num: true, raw: (b) => b.vs_price.low, fmt: (_x, b) => el("span", { class: updn(b.vs_price.low) }, sg(b.vs_price.low)) },
    { key: "vs_mid", label: t("Meio vs preço", "Mid vs price"), num: true, raw: (b) => b.vs_price.mid, fmt: (_x, b) => el("span", { class: updn(b.vs_price.mid) }, sg(b.vs_price.mid)) },
    { key: "vs_high", label: t("Alto vs preço", "High vs price"), num: true, raw: (b) => b.vs_price.high, fmt: (_x, b) => el("span", { class: updn(b.vs_price.high) }, sg(b.vs_price.high)) },
    { key: "as_of", label: t("Data-base", "As of"), fmt: (x) => date(x) },
    { key: "source", label: t("Fonte", "Source"), title: (b) => b.source },
  ];

  const page1 = () => el("div", { class: "scr-page ffld-pg" },
    d.notes?.length ? el("div", { class: "ffld-warn" }, ...d.notes.map((n) => el("div", {}, tr(n)))) : null,
    box(boxHead(1, t(`Faixas de valor por ação (${unit})`, `Value-per-share ranges (${unit})`), { label: "DCF", run: () => v.run(`${d.ticker} DCF`) }),
      d.bars.length ? chart(v, d) : el("div", { class: "scr-note" }, t("Nenhum método com dados.", "No method with data.")),
      el("div", { class: "ffld-legend" },
        el("span", { class: "ffld-lg ffld-lg-price" }, t("╎ preço atual", "╎ current price")),
        el("span", { class: "ffld-lg" }, t("│ caso base / mediana", "│ base case / median")),
        el("span", { class: "ffld-lg" }, t("▨ * parcial (dados incompletos)", "▨ * partial (incomplete data)")))),
    box(boxHead(2, t("Tabela", "Table"), { label: "COMP", run: () => v.run(`${d.ticker} COMP`) }),
      table(d.bars, cols, { rowClass: (b) => (b.partial ? "ffld-row-part" : "") })),
    d.unavailable.length ? box(boxHead(3, t("Não disponível", "Not available")),
      el("ul", { class: "ffld-na" }, ...d.unavailable.map((u) =>
        el("li", {}, el("span", { class: "ffld-nak" }, tr(u.label)), `${t("não disponível", "not available")}: ${tr(u.reason)}`)))) : null);

  const page2 = () => el("div", { class: "scr-page ffld-pg" },
    ...d.bars.map((b, i) => box(boxHead(i + 1, `${tr(b.label)}${b.personal ? t(" · pessoal", " · personal") : ""}`),
      el("div", { class: "ffld-how" }, tr(b.method)),
      el("table", { class: "grid ffld-ctbl" },
        el("thead", {}, el("tr", {}, el("th", {}, t("Componente", "Component")), el("th", { class: "n" }, t("Valor", "Value")),
          el("th", {}, t("Data", "Date")), el("th", {}, t("Fonte", "Source")))),
        el("tbody", {}, ...b.components.map((c) => el("tr", {}, el("td", {}, tr(c.label)),
          el("td", { class: `n${c.value == null ? " missing" : ""}` }, compValue(c)),
          el("td", { class: c.date ? "" : "missing" }, c.date ? date(c.date) : "—"), el("td", { class: "ffld-src" }, c.source ?? "—"))))),
      b.partial ? el("div", { class: "ffld-warn" }, `${t("Parcial — falta", "Partial — missing")}: ${b.missing.join(", ")}`) : null,
      b.notes.length ? el("ul", { class: "ffld-notes" }, ...b.notes.map((n) => el("li", {}, tr(n)))) : null)));

  const page3 = () => el("div", { class: "scr-page ffld-pg" },
    box(boxHead(null, t("Método e limitações", "Method and limitations")),
      el("ul", { class: "ffld-notes" }, ...d.method.map((n) => el("li", {}, tr(n))),
        el("li", {}, `${t("Preço", "Price")}: ${tr(d.price.basis)} — ${d.price.source ?? "—"}, ${date(d.price.date)}.`))),
    Object.keys(d.errors).length ? box(boxHead(null, t("Erros das fontes", "Source errors")),
      el("ul", { class: "ffld-notes" }, ...Object.entries(d.errors).map(([k, e]) => el("li", {}, `${k}: ${e}`)))) : null);

  const tabs = pageTabs(v, [
    { label: t("Football field", "Football field"), build: page1 },
    { label: t("Componentes", "Components"), build: page2, disabled: !d.bars.length },
    { label: t("Método", "Method"), build: page3 },
  ], { strip, start: 0 });
  fill(v.body, tabs.el);

  v.setExport(() => ({
    name: `${d.ticker}_FFLD`,
    header: ["method", "low", "mid", "high", "currency", "low_vs_price_pct", "mid_vs_price_pct", "high_vs_price_pct", "as_of", "source", "partial", "missing"],
    rows: [
      ...d.bars.map((b) => [tr(b.label), b.low, b.mid, b.high, b.currency, b.vs_price.low, b.vs_price.mid, b.vs_price.high, b.as_of, b.source,
        b.partial ? "yes" : "no", b.missing.join("; ")]),
      ...d.unavailable.map((u) => [tr(u.label), null, null, null, d.currency, null, null, null, null, u.source, "n/a", tr(u.reason)]),
      [t("Preço atual", "Current price"), d.price.value, d.price.value, d.price.value, d.currency, 0, 0, 0, d.price.date, d.price.source, "no", ""],
    ],
  }));
  const fixture = d.bars.some((b) => b.fixture);
  v.status({
    source: `${d.price_sources.join(" + ") || d.price.source || "—"} · DCF · COMP`,
    event: d.price.date,
    base: t(`${unit}; calculado ${dateTime(d.computed_at)}`, `${unit}; computed ${dateTime(d.computed_at)}`),
    // freshness of the price itself (when its series was ingested, else its date), not of this computation
    ...sourceBadge(fixture ? "FIXTURE" : d.price.source ?? undefined, d.price.ingested_at ?? d.price.date, 60 * 24 * 4, !!d.price.stale),
  });
}
