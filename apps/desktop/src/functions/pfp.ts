// PFP: point and figure chart (worker pfp.py, GET /api/pfp/<ticker>). The controls are the command's own words, so a
// saved screen or the history keeps them.
//   <TICKER> PFP [box | n% | ATR | TRAD] [reversal] [HL | CLOSE] [1Y | 2Y | 5Y]
import { api, qs } from "../api";
import { register } from "../command";
import { cssVar, onThemeChange, withAlpha } from "../design/theme";
import { date, num, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import "./pfp.css";

interface Column { kind: "X" | "O"; top: number; bottom: number; boxes: number; start: string; end: string; top_level: number; bottom_level: number }
interface Signal { type: "double_top" | "double_bottom" | "triple_top" | "triple_bottom"; direction: "up" | "down"; column: number; level: number; price: number; date: string }
interface Line { type: "bullish_support" | "bearish_resistance"; column: number; level: number; slope: 1 | -1; broken: number | null; price: number }
interface Objective { direction: "up" | "down"; column: number; boxes: number; reversal: number; from: number; level: number; price: number | null; final: boolean; formula_pt: string; formula_en: string }
interface Payload {
  ticker: string; name: string | null; currency: string | null; period: string; method: "close" | "hl"; reversal: number;
  box: { mode: "atr" | "traditional" | "fixed" | "percent"; size: number | null; pct: number | null; atr: number | null };
  bars: number; first_date: string; last_date: string; last: number;
  columns: Column[]; levels: { level: number; price: number }[]; signals: Signal[]; lines: Line[]; objective: Objective | null;
  current: (Column & { column: number }) | null;
  warnings: { pt: string; en: string }[]; errors: string[]; sources: string[]; stale: boolean; ingested_at: string | null; computed_at: string;
}

const PERIODS = ["1Y", "2Y", "5Y"];
const METHODS = ["CLOSE", "HL"];
const NS = "http://www.w3.org/2000/svg";

interface Opts { mode: "atr" | "traditional" | "fixed" | "percent"; box: string; reversal: string; method: string; period: string }

/** The command words: the first plain number is the box, the next the reversal (after ATR/TRAD/n% only the reversal). */
function parse(tails: string[]): Opts {
  const o: Opts = { mode: "atr", box: "", reversal: "3", method: "CLOSE", period: "1Y" };
  let boxed = false;
  for (const w of tails) {
    if (PERIODS.includes(w)) o.period = w;
    else if (METHODS.includes(w)) o.method = w;
    else if (w === "ATR" || w === "TRAD") { o.mode = w === "ATR" ? "atr" : "traditional"; boxed = true; }
    else if (/^\d+([.,]\d+)?%$/.test(w)) { o.mode = "percent"; o.box = w.slice(0, -1).replace(",", "."); boxed = true; }
    else if (!boxed) { o.mode = "fixed"; o.box = w.replace(",", "."); boxed = true; }
    else o.reversal = w;
  }
  return o;
}

function words(o: Opts): string[] {
  const box = o.mode === "atr" ? "ATR" : o.mode === "traditional" ? "TRAD" : o.mode === "percent" ? `${o.box}%` : o.box;
  return [box, o.reversal, o.method, o.period];
}

const price = (x: number | null | undefined) => (x == null ? "—" : num(x, Math.abs(x) < 1 ? 4 : 2));
const SIGNAL_NAMES: Record<Signal["type"], [string, string]> = {
  double_top: ["Rompimento de topo duplo", "Double top breakout"], double_bottom: ["Perda de fundo duplo", "Double bottom breakdown"],
  triple_top: ["Rompimento de topo triplo", "Triple top breakout"], triple_bottom: ["Perda de fundo triplo", "Triple bottom breakdown"],
};
const signalName = (s: Signal) => t(...SIGNAL_NAMES[s.type]);

function toolbar(v: View, o: Opts) {
  const go = (patch: Partial<Opts>) => v.retail(words({ ...o, ...patch }));
  const chip = (label: string, on: boolean, patch: Partial<Opts>) =>
    el("button", { type: "button", class: `chip ${on ? "on" : ""}`, "aria-pressed": String(on), onclick: () => go(patch) }, label);
  const field = (label: string, value: string, placeholder: string, apply: (x: string) => Partial<Opts>) => {
    const input = el("input", { class: "field num pfp-in", type: "number", min: "0", step: "any", placeholder, "aria-label": label }) as HTMLInputElement;
    input.value = value;
    input.addEventListener("change", () => go(apply(input.value.trim())));
    return el("label", { class: "pfp-lbl" }, label, input);
  };
  v.tool.replaceChildren(
    chip("ATR", o.mode === "atr", { mode: "atr", box: "" }),
    chip(t("Tradicional", "Traditional"), o.mode === "traditional", { mode: "traditional", box: "" }),
    field(t("Caixa", "Box"), o.mode === "fixed" ? o.box : "", "—", (x) => (x ? { mode: "fixed", box: x } : { mode: "atr", box: "" })),
    field("%", o.mode === "percent" ? o.box : "", "—", (x) => (x ? { mode: "percent", box: x } : { mode: "atr", box: "" })),
    field(t("Reversão", "Reversal"), o.reversal, "3", (x) => ({ reversal: x || "3" })),
    el("span", { class: "pfp-gap" }),
    chip(t("Fechamento", "Close"), o.method === "CLOSE", { method: "CLOSE" }),
    chip(t("Máx/Mín", "High/Low"), o.method === "HL", { method: "HL" }),
    el("span", { class: "pfp-gap" }),
    ...PERIODS.map((p) => chip(p, o.period === p, { period: p })));
}

/** The grid as two SVGs side by side: the price axis (fixed) and the columns (scroll sideways). */
function drawGrid(box: HTMLElement, d: Payload) {
  const n = d.levels.length;
  const lo = d.levels[0].level, hi = d.levels[n - 1].level;
  const cell = Math.max(7, Math.min(16, Math.floor((box.clientHeight - 46) / n) || 7));
  const cw = Math.max(9, cell), axisW = 64;
  const gridW = Math.max((d.columns.length + 2) * cw, box.clientWidth - axisW - 4), h = n * cell;
  const X = (i: number) => i * cw + cw / 2;
  const Y = (level: number) => (hi - level) * cell + cell / 2;
  const svg = (w: number, height: number) => {
    const s = document.createElementNS(NS, "svg");
    s.setAttribute("width", String(w)); s.setAttribute("height", String(height));
    return s;
  };
  const add = (to: SVGElement, tag: string, attrs: Record<string, string | number>, text?: string, title?: string) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
    if (text != null) e.textContent = text;
    if (title) { const tt = document.createElementNS(NS, "title"); tt.textContent = title; e.append(tt); }
    to.append(e);
    return e;
  };
  const c = { up: cssVar("--up"), down: cssVar("--down"), grid: cssVar("--chart-grid"), axis: cssVar("--chart-axis"),
              bg: cssVar("--chart-bg"), warn: cssVar("--warn"), accent: cssVar("--chart-accent"), font: cssVar("--mono", "monospace") };

  const axis = svg(axisW, h + 40);
  const g = svg(gridW, h + 40);
  g.setAttribute("role", "img");
  g.setAttribute("aria-label", t(`Ponto e figura de ${d.ticker}: ${d.columns.length} colunas`, `Point and figure of ${d.ticker}: ${d.columns.length} columns`));
  add(axis, "rect", { x: 0, y: 0, width: axisW, height: h + 40, fill: c.bg });
  add(g, "rect", { x: 0, y: 0, width: gridW, height: h + 40, fill: c.bg });
  const every = Math.ceil(14 / cell);
  d.levels.forEach((l, i) => {
    add(g, "line", { x1: 0, y1: Y(l.level) + cell / 2, x2: gridW, y2: Y(l.level) + cell / 2, stroke: c.grid, "stroke-width": 0.5 });
    if (i % every === 0)
      add(axis, "text", { x: axisW - 6, y: Y(l.level) + 3.5, fill: c.axis, "font-size": 10, "font-family": c.font, "text-anchor": "end" }, price(l.price));
  });

  // month / year marks: under the first column that starts in a new month, rotated; a year change also draws a rule
  let prev = "", lastX = -Infinity;
  d.columns.forEach((col, i) => {
    const month = col.start.slice(0, 7);
    if (month === prev) return;
    const newYear = month.slice(0, 4) !== prev.slice(0, 4);
    prev = month;
    if (newYear && i) add(g, "line", { x1: i * cw, y1: 0, x2: i * cw, y2: h, stroke: c.axis, "stroke-width": 0.5, "stroke-dasharray": "2 3" });
    if (X(i) - lastX < 11) return;
    lastX = X(i);
    add(g, "text", { x: X(i), y: h + 6, fill: c.axis, "font-size": 9, "font-family": c.font, "text-anchor": "end",
                     transform: `rotate(-90 ${X(i)} ${h + 6})`, dx: 0, dy: 3 }, `${month.slice(5)}/${month.slice(2, 4)}`);
  });

  const half = Math.max(2.5, Math.min(cell, cw) / 2 - 1.5);
  d.columns.forEach((col, i) => {
    const group = add(g, "g", {}, undefined, `${col.kind} · ${price(col.bottom)} – ${price(col.top)} · ${col.boxes} ${t("caixas", "boxes")} · ${date(col.start)} – ${date(col.end)}`) as SVGElement;
    for (let k = col.bottom_level; k <= col.top_level; k++) {
      const x = X(i), y = Y(k);
      if (col.kind === "X")
        add(group, "path", { d: `M${x - half} ${y - half}L${x + half} ${y + half}M${x + half} ${y - half}L${x - half} ${y + half}`, stroke: c.up, "stroke-width": 1.5, fill: "none" });
      else add(group, "circle", { cx: x, cy: y, r: half, stroke: c.down, "stroke-width": 1.5, fill: "none" });
    }
  });

  for (const ln of d.lines) {
    // one box per column, up to where it is first crossed (or the last column), inside the grid
    let end = ln.broken ?? d.columns.length;
    end = Math.min(end, ln.column + (ln.slope > 0 ? hi - ln.level : ln.level - lo));
    if (end <= ln.column) continue;
    const name = ln.slope > 0 ? t("Suporte de alta (45°)", "Bullish support (45°)") : t("Resistência de baixa (45°)", "Bearish resistance (45°)");
    add(g, "line", { x1: X(ln.column), y1: Y(ln.level), x2: X(end), y2: Y(ln.level + ln.slope * (end - ln.column)),
                     stroke: ln.slope > 0 ? c.up : c.down, "stroke-width": 1.2, "stroke-dasharray": "5 3" }, undefined, name);
  }
  for (const s of d.signals)
    add(g, "rect", { x: X(s.column) - cw / 2, y: Y(s.level) - cell / 2, width: cw, height: cell, fill: withAlpha(c.warn, 0.22),
                     stroke: c.warn, "stroke-width": 1 }, undefined, `${signalName(s)} · ${price(s.price)} · ${date(s.date)}`);
  const goal = d.objective;
  if (goal?.price != null && goal.level >= lo && goal.level <= hi)
    add(g, "line", { x1: X(goal.column), y1: Y(goal.level), x2: gridW, y2: Y(goal.level), stroke: c.accent, "stroke-width": 1.2,
                     "stroke-dasharray": "2 2" }, undefined, `${t("Objetivo de preço", "Price objective")} ${price(goal.price)}`);

  const scroll = el("div", { class: "pfp-scroll" }, g);
  box.replaceChildren(el("div", { class: "pfp-axis" }, axis), scroll);
  scroll.scrollLeft = scroll.scrollWidth;
  box.scrollTop = Math.max(0, Y(d.columns[d.columns.length - 1].top_level) - box.clientHeight / 2);
}

register({
  name: "PFP",
  title: ["Gráfico de ponto e figura", "Point and figure chart"],
  needsSecurity: true,
  tails: [...PERIODS, ...METHODS, "ATR", "TRAD"],
  usage: "PFP <TICKER> [caixa] [reversão] [1Y|2Y|5Y]",
  examples: ["PFP PETR4", "PFP AAPL US 2% 3 2Y", "PFP VALE3 TRAD HL"],
  help: [
    "Gráfico de ponto e figura: colunas de X (alta) e O (queda) que ignoram o tempo e os movimentos menores que uma caixa. Caixa: um valor fixo (0.5), percentual (2%, caixas em escala logarítmica), ATR (padrão: ATR(14) da janela arredondado para 1/2/2,5/5 × 10ⁿ) ou TRAD (tabela tradicional por faixa de preço). Reversão: caixas contra a coluna para abrir a próxima (padrão 3). CLOSE usa o fechamento; HL usa máxima e mínima (primeiro continua a coluna; só sem continuação há reversão). Marca topos e fundos duplos e triplos, linhas de 45° desde a última mínima e máxima principais e o objetivo de preço por contagem vertical. Preços em ações atuais, sem ajuste por proventos. Não é recomendação.",
    "Point and figure chart: columns of X (rising) and O (falling) that ignore time and moves smaller than one box. Box: a fixed amount (0.5), a percentage (2%, logarithmic boxes), ATR (default: the window's ATR(14) rounded to 1/2/2.5/5 × 10ⁿ) or TRAD (the traditional price-range table). Reversal: boxes against the column needed to start the next one (default 3). CLOSE uses closing prices; HL uses high and low (the column continues first; only without a continuation can it reverse). Marks double and triple tops and bottoms, 45° lines from the last major low and high, and the vertical-count price objective. Prices in today's shares, not adjusted for dividends. Not a recommendation.",
  ],
  async render(v: View) {
    const o = parse(v.ctx.tails);
    toolbar(v, o);
    loading(v, t("preços", "prices"));
    let seq = 0;
    let observer: ResizeObserver | undefined;
    let stop: (() => void) | undefined;
    v.onDispose(() => { seq++; observer?.disconnect(); stop?.(); });
    const my = ++seq;
    let d: Payload;
    try {
      const q = qs({ [o.mode === "percent" ? "pct" : "box"]: o.mode === "percent" || o.mode === "fixed" ? o.box : o.mode,
                     reversal: o.reversal, method: o.method.toLowerCase(), period: o.period });
      d = await api<Payload>(`/api/pfp/${encodeURIComponent(v.ctx.security ?? "")}?${q}`, { signal: v.signal, timeoutMs: 180_000 });
    } catch (e) {
      if (my === seq && !v.signal.aborted) showError(v, e);
      return;
    }
    if (my !== seq || v.signal.aborted) return;
    const status = () => v.status({
      source: d.sources.join(" + ") || "—", event: d.last_date, ingested: d.ingested_at,
      base: `${d.currency ?? "—"} · ${o.method === "HL" ? t("máx/mín", "high/low") : t("fechamento", "close")} · ${d.period}`,
      ...sourceBadge(d.sources.join(" + "), d.ingested_at, 24 * 60, d.stale),
    });
    v.subtitle(`${d.ticker} · PFP`);
    if (!d.columns.length) {
      emptyState(v, "O preço não andou uma caixa no período: use uma caixa menor", "The price did not move one box in the period: use a smaller box",
        [`PFP ${d.ticker} 1% 3 ${d.period}`]);
      status();
      return;
    }

    const boxLabel = d.box.mode === "percent" ? `${num(d.box.pct!, 2)}%`
      : d.box.mode === "traditional" ? t("tradicional", "traditional")
      : `${price(d.box.size)}${d.box.mode === "atr" ? ` (ATR ${price(d.box.atr)})` : ""}`;
    const cur = d.current!;
    const last = d.signals[d.signals.length - 1];
    const goal = d.objective;
    const chipText = (text: string, cls = "") => el("span", { class: `covchip ${cls}` }, text);
    const rows = [...d.signals].reverse().map((s) => ({ ...s, name: signalName(s), col: s.column + 1 }));
    const cols: Col<(typeof rows)[number]>[] = [
      { key: "date", label: t("Data", "Date"), fmt: date },
      { key: "name", label: t("Sinal", "Signal"), cls: (_: unknown, r: Signal) => (r.direction === "up" ? "up" : "down") },
      { key: "col", label: t("Coluna", "Column"), num: true },
      { key: "price", label: t("Preço", "Price"), num: true, fmt: (x) => price(x) },
    ];
    const grid = el("div", { class: "pfp-grid" });
    fill(v.body,
      el("div", { class: "pfp" },
        el("div", { class: "chips pfp-head" },
          chipText(`${t("Caixa", "Box")} ${boxLabel} × ${d.reversal}`),
          chipText(`${t("Coluna atual", "Current column")} ${cur.kind} · ${cur.boxes} · ${price(cur.bottom)}–${price(cur.top)}`, cur.kind === "X" ? "up" : "down"),
          chipText(`${t("Último sinal", "Last signal")}: ${last ? `${signalName(last)} ${price(last.price)}` : "—"}`, last ? (last.direction === "up" ? "up" : "down") : ""),
          chipText(`${t("Objetivo", "Objective")}: ${price(goal?.price)}${goal && !goal.final ? ` (${t("provisório", "provisional")})` : ""}`),
          ...d.lines.map((ln) => chipText(`${ln.slope > 0 ? t("Suporte 45°", "45° support") : t("Resistência 45°", "45° resistance")}: ${ln.broken == null ? t("intacta", "holding") : t(`rompida na col. ${ln.broken + 1}`, `broken at col. ${ln.broken + 1}`)}`))),
        grid,
        el("div", { class: "pfp-foot" },
          el("div", { class: "sect" }, t("Sinais", "Signals")),
          rows.length ? table(rows, cols, {}) : el("div", { class: "empty" }, t("Nenhum rompimento no período", "No breakouts in the period")),
          el("div", { class: "note" }, goal
            ? `${t("Objetivo", "Objective")} ${price(goal.price)} = ${price(goal.from)} → ${t(goal.formula_pt, goal.formula_en)}`
            : t("Sem rompimento, sem objetivo de preço.", "No breakout, no price objective.")),
          ...d.warnings.map((w) => el("div", { class: "note" }, t(w.pt, w.en))),
          d.errors.length ? el("div", { class: "note" }, d.errors.join(" · ")) : null)));

    let size = "";
    const paint = () => { if (grid.clientHeight) drawGrid(grid, d); };
    observer = new ResizeObserver(() => {
      const next = `${grid.clientWidth}x${grid.clientHeight}`;
      if (next !== size) { size = next; paint(); }
    });
    observer.observe(grid);
    stop = onThemeChange(paint);
    paint();

    const out = d.columns.map((c, i) => ({ column: i + 1, ...c }));
    const outCols: Col<(typeof out)[number]>[] = [
      { key: "column", label: t("Coluna", "Column"), num: true },
      { key: "kind", label: t("Tipo", "Kind") },
      { key: "top", label: t("Topo", "Top"), num: true, fmt: (x) => price(x) },
      { key: "bottom", label: t("Fundo", "Bottom"), num: true, fmt: (x) => price(x) },
      { key: "boxes", label: t("Caixas", "Boxes"), num: true },
      { key: "start", label: t("Início", "Start"), fmt: date },
      { key: "end", label: t("Fim", "End"), fmt: date },
    ];
    v.setExport(() => tableExport(`${d.ticker}_PFP_${d.period}`, out, outCols));
    status();
  },
});
