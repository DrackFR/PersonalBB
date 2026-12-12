// RVC / RVH: relative value of a company against its peer group. RVC plots two metrics with the peers' OLS line, RVH the
// distribution of one metric. Worker rvc.py: GET /api/rvc/<ticker> and /api/rvh/<ticker>, on COMP's peers and metrics.
//   RVC <TICKER> [Y] [X] [SECTOR] [TRIM] [peer …]     RVH <TICKER> [METRIC] [SECTOR] [TRIM] [peer …]
import "./rvc.css";
import { api, qs } from "../api";
import { register } from "../command";
import { big, num, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, toast } from "../ui";

interface Metric { key: string; pt: string; en: string; unit: "x" | "%" | "money"; size: boolean; n?: number }
interface Point { ticker: string; name: string | null; mcap: number | null; role: string; outlier: boolean; excluded: boolean; x?: number; y?: number; value?: number }
interface Fit { a: number; b: number; r2: number | null; s: number; n: number }
interface Resid { fitted: number; residual: number; z: number | null }
interface Base {
  ticker: string; name: string | null; peers_mode: "industry" | "sector" | "explicit"; selection: { sector?: string; level?: string; method?: string } | null;
  currency: string | null; metrics: Metric[]; trim: boolean; errors: string[]; notes: string[]; dropped: Record<string, number>;
  points: Point[]; company: Point; n_peers: number; source: string; ingested_at: string | null; stale: boolean; fixture: boolean;
}
interface Scatter extends Base { x: Metric; y: Metric; fit: Fit | null; residual: Resid | null; log_fit: Fit | null; log_residual: Resid | null }
interface Hist extends Base {
  metric: Metric; bins: { lo: number; hi: number; count: number }[]; bin_rule: { rule: string; count: number; width: number | null };
  mean: number | null; median: number | null; q1: number | null; q3: number | null; percentile: number | null;
}

const isPeer = (s: string) => /^[A-Z0-9]{4}[0-9]{1,2}[A-Z]?$/.test(s) || /^[A-Z0-9][A-Z0-9-]{0,9}\.[A-Z]{1,4}$/.test(s);
// Tails that name a metric (the worker validates the key and says which exist).
const METRIC_KEYS = ["market_cap", "ev", "pe", "pvp", "ev_ebitda", "ev_revenue", "dy", "roe", "roic", "gross_margin", "ebitda_margin",
  "net_margin", "net_debt_ebitda", "target_upside", "n_analysts", "beta", "debt_to_equity", "current_ratio", "peg", "revenue_growth", "earnings_growth"];

const fmt = (v: number | null | undefined, m: Metric) =>
  v == null ? "—" : m.unit === "%" ? `${num(v * 100, 1)}%` : m.unit === "money" ? big(v, 1) : `${num(v, 2)}x`;
const name = (m: Metric) => t(m.pt, m.en);

const DROPPED: [prefix: string, pt: string, en: string][] = [
  ["no_data", "sem dados na fonte", "no data from the source"], ["missing", "sem valor", "no value"],
  ["not_meaningful", "múltiplo não significativo (≤ 0)", "multiple not meaningful (≤ 0)"],
];
function droppedText(d: Record<string, number>) {
  return Object.entries(d).map(([k, n]) => {
    const hit = DROPPED.find(([p]) => k.startsWith(p));
    const axis = /_(x|y)$/.exec(k)?.[1];
    return `${n} ${hit ? t(hit[1], hit[2]) : k}${axis ? ` (${axis.toUpperCase()})` : ""}`;
  }).join(" · ");
}

// ------------------------------------------------------------------ svg

const NS = "http://www.w3.org/2000/svg";
function s(tag: string, attrs: Record<string, string | number> = {}, ...kids: (Node | string)[]) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  e.append(...kids);
  return e;
}

/** About `n` round tick values covering [lo, hi]. */
function ticks(lo: number, hi: number, n = 6): number[] {
  const raw = (hi - lo) / n;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((k) => k >= raw)!;
  const out: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(Math.abs(v) < step * 1e-9 ? 0 : v);
  return out;
}

function domain(values: number[]): [number, number] {
  let lo = Math.min(...values), hi = Math.max(...values);
  if (hi === lo) { const d = Math.abs(hi) || 1; lo -= d / 2; hi += d / 2; }
  const pad = (hi - lo) * 0.06;
  return [lo - pad, hi + pad];
}

let clipSeq = 0;
const M = { l: 64, r: 16, t: 12, b: 40 };

function scatterSvg(d: Scatter, W: number, H: number, opts: { bubbles: boolean; log: boolean }, hover: (p: Point | null) => void) {
  const shown = d.points.filter((p) => !p.excluded);
  const [x0, x1] = domain(shown.map((p) => p.x!)), [y0, y1] = domain(shown.map((p) => p.y!));
  const X = (v: number) => M.l + ((v - x0) / (x1 - x0)) * (W - M.l - M.r);
  const Y = (v: number) => H - M.b - ((v - y0) / (y1 - y0)) * (H - M.t - M.b);
  const clip = `rvc-clip-${++clipSeq}`;
  const svg = s("svg", { class: "rvc-svg", viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img",
    "aria-label": `${d.ticker}: ${name(d.y)} × ${name(d.x)}` });
  svg.append(s("defs", {}, s("clipPath", { id: clip }, s("rect", { x: M.l, y: M.t, width: W - M.l - M.r, height: H - M.t - M.b }))));
  for (const v of ticks(x0, x1, Math.max(3, Math.floor(W / 120)))) {
    svg.append(s("line", { class: "rvc-grid", x1: X(v), x2: X(v), y1: M.t, y2: H - M.b }),
      s("text", { class: "rvc-tick", x: X(v), y: H - M.b + 14, "text-anchor": "middle" }, fmt(v, d.x)));
  }
  for (const v of ticks(y0, y1)) {
    svg.append(s("line", { class: "rvc-grid", x1: M.l, x2: W - M.r, y1: Y(v), y2: Y(v) }),
      s("text", { class: "rvc-tick", x: M.l - 6, y: Y(v) + 3, "text-anchor": "end" }, fmt(v, d.y)));
  }
  svg.append(s("text", { class: "rvc-axis", x: (M.l + W - M.r) / 2, y: H - 6, "text-anchor": "middle" }, name(d.x)),
    s("text", { class: "rvc-axis", transform: `translate(12 ${(M.t + H - M.b) / 2}) rotate(-90)`, "text-anchor": "middle" }, name(d.y)));

  const plot = s("g", { "clip-path": `url(#${clip})` });
  if (d.fit) plot.append(s("line", { class: "rvc-fit", x1: X(x0), y1: Y(d.fit.a + d.fit.b * x0), x2: X(x1), y2: Y(d.fit.a + d.fit.b * x1) }));
  if (opts.log && d.log_fit) {
    const from = Math.max(x0, Math.min(...shown.map((p) => p.x!).filter((v) => v > 0)));
    const pts = Array.from({ length: 81 }, (_, i) => from + ((x1 - from) * i) / 80)
      .map((v) => `${X(v)},${Y(d.log_fit!.a + d.log_fit!.b * Math.log(v))}`);
    plot.append(s("polyline", { class: "rvc-fit log", points: pts.join(" ") }));
  }
  svg.append(plot);

  const top = Math.max(1, ...shown.map((p) => p.mcap ?? 0));
  const radius = (p: Point) => (opts.bubbles && p.mcap ? 3 + 13 * Math.sqrt(p.mcap / top) : 4.5);
  // Largest first so small bubbles stay reachable; the company last, on top.
  const order = [...shown].sort((a, b) => Number(a.role === "target") - Number(b.role === "target") || radius(b) - radius(a));
  for (const p of order) {
    const me = p.role === "target";
    const g = s("g", { class: `rvc-pt${me ? " me" : ""}${p.outlier ? " out" : ""}`, tabindex: 0 },
      s("title", {}, `${p.ticker}${p.name ? ` · ${p.name}` : ""}\n${name(d.x)}: ${fmt(p.x, d.x)}\n${name(d.y)}: ${fmt(p.y, d.y)}\n${t("Valor de mercado", "Market cap")}: ${big(p.mcap, 1)}`),
      s("circle", { cx: X(p.x!), cy: Y(p.y!), r: radius(p) }),
      s("text", { x: X(p.x!), y: Y(p.y!) - radius(p) - 3, "text-anchor": "middle" }, p.ticker));
    for (const ev of ["mouseenter", "focus"]) g.addEventListener(ev, () => hover(p));
    for (const ev of ["mouseleave", "blur"]) g.addEventListener(ev, () => hover(null));
    svg.append(g);
  }
  return svg;
}

function histSvg(d: Hist, W: number, H: number) {
  const lo = d.bins[0].lo, hi = d.bins[d.bins.length - 1].hi;
  const [x0, x1] = hi > lo ? [lo, hi] : domain([lo]);
  const X = (v: number) => M.l + ((v - x0) / (x1 - x0)) * (W - M.l - M.r);
  const top = Math.max(1, ...d.bins.map((b) => b.count));
  const Y = (n: number) => H - M.b - (n / top) * (H - M.t - M.b - 16);
  const svg = s("svg", { class: "rvc-svg", viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img",
    "aria-label": `${d.ticker}: ${t("distribuição de", "distribution of")} ${name(d.metric)}` });
  for (const n of ticks(0, top, Math.min(top, 5)).filter(Number.isInteger)) {
    svg.append(s("line", { class: "rvc-grid", x1: M.l, x2: W - M.r, y1: Y(n), y2: Y(n) }),
      s("text", { class: "rvc-tick", x: M.l - 6, y: Y(n) + 3, "text-anchor": "end" }, String(n)));
  }
  for (const b of d.bins) {
    const left = hi > lo ? X(b.lo) : X(lo) - 20, width = hi > lo ? Math.max(1, X(b.hi) - X(b.lo) - 1) : 40;
    svg.append(s("rect", { class: "rvc-col", x: left, y: Y(b.count), width, height: H - M.b - Y(b.count) },
      s("title", {}, `${fmt(b.lo, d.metric)} – ${fmt(b.hi, d.metric)}: ${b.count}`)));
  }
  for (const v of ticks(x0, x1, Math.max(3, Math.floor(W / 120))))
    svg.append(s("text", { class: "rvc-tick", x: X(v), y: H - M.b + 14, "text-anchor": "middle" }, fmt(v, d.metric)));
  svg.append(s("text", { class: "rvc-axis", x: (M.l + W - M.r) / 2, y: H - 6, "text-anchor": "middle" }, name(d.metric)));
  const mark = (v: number | null | undefined, cls: string, label: string, ty: number) => {
    if (v == null || v < x0 || v > x1) return;
    svg.append(s("line", { class: cls, x1: X(v), x2: X(v), y1: M.t, y2: H - M.b }),
      s("text", { class: "rvc-mark", x: X(v) + (X(v) > W - 140 ? -4 : 4), y: ty, "text-anchor": X(v) > W - 140 ? "end" : "start" }, `${label} ${fmt(v, d.metric)}`));
  };
  mark(d.median, "rvc-med", t("mediana", "median"), M.t + 10);
  mark(d.company.value, "rvc-me", d.ticker, M.t + 24);
  return svg;
}

// ------------------------------------------------------------------ screen

const stat = (label: string, value: string, title = "") => el("div", { class: "rvc-stat", title: title || undefined }, el("span", {}, label), el("b", {}, value));

async function screen(v: View, kind: "rvc" | "rvh") {
  const sec = v.ctx.security!;
  const tails = v.ctx.tails;
  const keys = tails.map((x) => x.toLowerCase()).filter((x) => METRIC_KEYS.includes(x));
  const peers = tails.filter(isPeer).filter((p) => p !== sec);
  const mode = peers.length ? "explicit" : tails.includes("SECTOR") || tails.includes("SETOR") ? "sector" : "industry";
  const trim = tails.includes("TRIM");
  const yKey = keys[0] ?? (kind === "rvc" ? "pvp" : "pe"), xKey = keys[1] ?? "roe";
  const opts = { bubbles: true, log: false };
  const words = ["SECTOR", "SETOR", "TRIM"];
  /** New tails: metrics first (Y, X), then the flags, then the peers. */
  const go = (c: { y?: string; x?: string; mode?: string; trim?: boolean; peers?: string[] }) => {
    const m = c.mode ?? mode;
    v.retail([
      (c.y ?? yKey).toUpperCase(), ...(kind === "rvc" ? [(c.x ?? xKey).toUpperCase()] : []),
      ...(m === "sector" ? ["SECTOR"] : []), ...(c.trim ?? trim ? ["TRIM"] : []),
      ...(m === "explicit" ? c.peers ?? peers : []),
      ...tails.filter((w) => !METRIC_KEYS.includes(w.toLowerCase()) && !isPeer(w) && !words.includes(w)),
    ]);
  };

  let data: Scatter | Hist | null = null;
  let seq = 0;
  let width = 0;
  const host = el("div", { class: "rvc-plot" });
  const readout = el("div", { class: "rvc-readout", "aria-live": "polite" });

  const picker = (label: string, value: string, metrics: Metric[], pick: (k: string) => void) => {
    const known = metrics.some((m) => m.key === value);
    const sel = el("select", { class: "field sm", "aria-label": label, onchange: (e: Event) => pick((e.target as HTMLSelectElement).value) },
      ...(known ? [] : [el("option", { value }, value)]),
      ...metrics.map((m) => el("option", { value: m.key }, `${name(m)}${m.n ? "" : ` (${t("sem dados", "no data")})`}`))) as HTMLSelectElement;
    sel.value = value;
    return el("label", { class: "rvc-pick" }, el("span", {}, label), sel);
  };
  const chip = (label: string, on: boolean, click: () => void, title = "") =>
    el("button", { type: "button", class: on ? "chip on" : "chip", "aria-pressed": String(on), title: title || undefined, onclick: click }, label);

  const bar = () => {
    const metrics = data?.metrics ?? [];
    const add = el("input", { class: "field sm rvc-add", placeholder: t("+ par (PRIO3, XOM.US)", "+ peer (PRIO3, XOM.US)"), "aria-label": t("Adicionar par", "Add a peer") }) as HTMLInputElement;
    add.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      e.preventDefault();
      let id = add.value.trim().toUpperCase().replace(/\s+/g, ".");
      if (id && !isPeer(id)) id = `${id}.US`;
      if (!isPeer(id)) return toast(t("Ticker inválido: use PRIO3, XOM.US, SAP.DE…", "Invalid ticker: use PRIO3, XOM.US, SAP.DE…"));
      const have = data ? data.points.filter((p) => p.role !== "target").map((p) => p.ticker) : peers;
      if (id === sec || have.includes(id)) return toast(t(`${id} já está no grupo`, `${id} is already in the group`));
      go({ mode: "explicit", peers: [...(mode === "explicit" ? peers : have), id] });
    });
    v.tool.replaceChildren(el("div", { class: "rvc-bar" },
      ...(kind === "rvc"
        ? [picker("Y", yKey, metrics, (k) => go({ y: k })), picker("X", xKey, metrics, (k) => go({ x: k }))]
        : [picker(t("Métrica", "Metric"), yKey, metrics, (k) => go({ y: k }))]),
      el("div", { class: "chips" },
        chip(t("Indústria", "Industry"), mode === "industry", () => go({ mode: "industry" })),
        chip(t("Setor", "Sector"), mode === "sector", () => go({ mode: "sector" })),
        ...peers.map((p) => chip(`${p} ×`, true, () => go({ mode: peers.length > 1 ? "explicit" : "industry", peers: peers.filter((q) => q !== p) }), t(`Remover ${p}`, `Remove ${p}`)))),
      add,
      el("div", { class: "chips" },
        chip(t("Sem extremos", "Trim outliers"), trim, () => go({ trim: !trim }), t("Tira dos cálculos os pares com z modificado (mediana/MAD) acima de 3,5", "Leaves peers with a modified z-score (median/MAD) above 3.5 out of the statistics")),
        kind === "rvc" ? chip(t("Bolha = valor", "Bubble = cap"), opts.bubbles, () => { opts.bubbles = !opts.bubbles; bar(); draw(); }) : null,
        kind === "rvc" && (data as Scatter | null)?.log_fit ? chip(t("Ajuste em log X", "Log-X fit"), opts.log, () => { opts.log = !opts.log; bar(); draw(); }) : null),
      el("button", { type: "button", class: "btn sm ghost", onclick: () => void load() }, t("Atualizar", "Refresh")),
      el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run(`${sec} ${kind === "rvc" ? "RVH" : "RVC"}`) }, kind === "rvc" ? "RVH ›" : "RVC ›"),
      el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run(`${sec} COMP`) }, "COMP ›")));
  };

  const draw = () => {
    if (!data) return;
    const W = Math.max(360, host.clientWidth || 900), H = Math.round(Math.min(520, Math.max(300, W * 0.52)));
    width = host.clientWidth;
    if (kind === "rvc") {
      const d = data as Scatter;
      if (!d.points.some((p) => !p.excluded)) return fill(host, el("div", { class: "empty" }, t("Nenhuma empresa com as duas métricas.", "No company has both metrics.")));
      fill(host, scatterSvg(d, W, H, opts, (p) => fill(readout, p ? el("span", {}, el("b", {}, p.ticker), ` · ${name(d.x)} ${fmt(p.x, d.x)} · ${name(d.y)} ${fmt(p.y, d.y)} · ${t("valor", "cap")} ${big(p.mcap, 1)}${p.outlier ? t(" · extremo", " · outlier") : ""}`) : null)));
    } else {
      const d = data as Hist;
      fill(host, d.bins.length ? histSvg(d, W, H) : el("div", { class: "empty" }, t("Nenhum par com essa métrica.", "No peer has this metric.")));
    }
  };

  const paint = () => {
    const d = data!;
    const group = d.peers_mode === "explicit" ? t("pares informados", "explicit peers")
      : `${d.selection?.level === "industry" ? t("indústria", "industry") : t("setor", "sector")}${d.selection?.sector ? `: ${d.selection.sector}` : ""}`;
    let stats: HTMLElement[];
    if (kind === "rvc") {
      const s2 = d as Scatter;
      const log = opts.log && !!s2.log_fit;
      const f = log ? s2.log_fit : s2.fit, r = log ? s2.log_residual : s2.residual;
      stats = [
        stat(`${d.ticker} · Y`, fmt(d.company.y, s2.y)), stat(`${d.ticker} · X`, fmt(d.company.x, s2.x)),
        stat(t("Ajustado pela reta", "Fitted by the line"), fmt(r?.fitted, s2.y)),
        stat(t("Resíduo", "Residual"), r ? `${r.residual > 0 ? "+" : ""}${fmt(r.residual, s2.y)}` : "—", t("empresa − valor ajustado", "company − fitted value")),
        stat("z", r?.z == null ? "—" : num(r.z, 2), t("resíduo ÷ erro padrão da regressão dos pares", "residual ÷ standard error of the peers' regression")),
        stat("R²", f?.r2 == null ? "—" : num(f.r2, 2)),
        stat(t("Inclinação", "Slope"), f ? num(f.b, 4) : "—", log ? "y = a + b·ln x" : `y = a + b·x (${t("frações para %", "fractions for %")})`),
        stat(t("Pares na conta", "Peers used"), String(d.n_peers)),
      ];
    } else {
      const h = d as Hist;
      stats = [
        stat(d.ticker, fmt(d.company.value, h.metric)),
        stat(t("Percentil", "Percentile"), h.percentile == null ? "—" : num(h.percentile, 0), t("abaixo + metade dos iguais, sobre os pares", "below + half of the ties, over the peers")),
        stat(t("Mediana", "Median"), fmt(h.median, h.metric)), stat(t("Média", "Mean"), fmt(h.mean, h.metric)),
        stat("Q1", fmt(h.q1, h.metric)), stat("Q3", fmt(h.q3, h.metric)),
        stat(t("Pares na conta", "Peers used"), String(d.n_peers)),
        stat(t("Faixas", "Bins"), String(h.bin_rule.count), `${h.bin_rule.rule === "sturges" ? "Sturges" : "Freedman–Diaconis: 2·IQR·n^(−1/3)"}`),
      ];
    }
    const outs = d.points.filter((p) => p.outlier).map((p) => p.ticker);
    fill(v.body,
      el("div", { class: "rvc-wrap" },
        el("div", { class: "rvc-stats" }, ...stats), host, readout,
        el("div", { class: "chips" },
          el("span", { class: "covchip" }, `${t("Grupo", "Group")} — ${group}`),
          el("span", { class: "covchip" }, t("Estatísticas só dos pares (a empresa fica fora)", "Statistics of the peers only (the company is left out)")),
          Object.keys(d.dropped).length ? el("span", { class: "covchip" }, `${t("Fora", "Dropped")}: ${droppedText(d.dropped)}`) : null,
          outs.length ? el("span", { class: "covchip" }, `${t("Extremos", "Outliers")}${d.trim ? t(" (fora da conta)", " (left out)") : ""}: ${outs.join(", ")}`) : null,
          ...d.notes.map((n) => { const [pt, en] = n.split(" / "); return el("span", { class: "covchip" }, t(pt, en ?? pt)); }),
          ...d.errors.map((e) => el("span", { class: "covchip err-chip" }, e))),
        d.fixture ? el("div", { class: "note" }, t("Dados FICTÍCIOS (modo fixtures) — apenas para testar a interface.", "FICTIONAL data (fixtures mode) — UI testing only.")) : null));
    draw();
    v.subtitle(d.name ?? d.ticker);
    v.setExport(() => kind === "rvc"
      ? { name: `${d.ticker}_rvc`, header: ["ticker", "name", "market_cap", (d as Scatter).x.key, (d as Scatter).y.key, "outlier"],
          rows: d.points.map((p) => [p.ticker, p.name, p.mcap, p.x, p.y, p.outlier ? 1 : 0]) }
      : { name: `${d.ticker}_rvh`, header: ["ticker", "name", "market_cap", (d as Hist).metric.key, "outlier"],
          rows: [d.company, ...d.points].map((p) => [p.ticker, p.name, p.mcap, p.value, p.outlier ? 1 : 0]) });
    v.status({ source: d.source, ingested: d.ingested_at, base: t("múltiplos LTM/último exercício; estatísticas só dos pares", "LTM/latest-FY multiples; statistics of the peers only"),
      ...sourceBadge(d.source, d.ingested_at, 30, d.stale) });
  };

  const load = async () => {
    const my = ++seq;
    loading(v, "COMP");
    try {
      const q = { peers: mode === "explicit" ? peers.join(",") : mode, trim: trim ? 1 : undefined,
        ...(kind === "rvc" ? { x: xKey, y: yKey } : { metric: yKey }) };
      const d = await api<Scatter | Hist>(`/api/${kind}/${encodeURIComponent(sec)}?${qs(q)}`, { signal: v.signal, timeoutMs: 60_000 });
      if (my !== seq) return;
      data = d;
      bar();
      paint();
    } catch (e) {
      if (my !== seq) return;
      data = null;
      bar();
      showError(v, e);
    }
  };

  const ro = new ResizeObserver(() => { if (host.clientWidth && Math.abs(host.clientWidth - width) > 8) draw(); });
  ro.observe(host);
  v.onDispose(() => ro.disconnect());
  bar();
  await load();
}

register({
  name: "RVC",
  title: ["Valor relativo: dispersão", "Relative value: scatter"],
  needsSecurity: true,
  tails: ["SECTOR", "SETOR", "TRIM", "PE", "PVP", "ROE", "EV_EBITDA", "EV_REVENUE", "DY", "ROIC", "MARKET_CAP", "NET_MARGIN", "EBITDA_MARGIN"],
  usage: "RVC <ticker> [Y] [X] [SECTOR] [TRIM] [par par …]",
  examples: ["PETR4 RVC", "PETR4 RVC EV_EBITDA ROE", "AAPL.US RVC PE NET_MARGIN"],
  help: [
    "Dispersão de valor relativo: a empresa e os pares do COMP em duas métricas (Y e X nos campos do topo), com a reta de mínimos quadrados dos pares, y = a + b·x, o R², o valor que a reta daria à empresa, o resíduo e o z (resíduo ÷ erro padrão da regressão, n − 2 graus de liberdade). A empresa não entra no ajuste. Quando X é uma métrica de tamanho (valor de mercado, EV) há também o ajuste em ln x. Pares: indústria do TradingView (padrão, qualquer bolsa), setor (brapi Pro na B3 quando há token, senão TradingView) ou a sua lista. Extremos (z modificado sobre mediana e MAD acima de 3,5, em log para tamanho) são marcados e só saem da conta com 'Sem extremos'. Sem valor ou múltiplo não positivo, a empresa fica fora e é contada. Não é recomendação.",
    "Relative-value scatter: the company and COMP's peers on two metrics (Y and X in the fields at the top), with the peers' least-squares line y = a + b·x, R², the value the line would give the company, the residual and z (residual ÷ regression standard error, n − 2 degrees of freedom). The company is not part of the fit. When X is a size metric (market cap, EV) there is also the fit on ln x. Peers: TradingView industry (default, any exchange), sector (brapi Pro for B3 with a token, otherwise TradingView) or your list. Outliers (modified z-score on median and MAD above 3.5, on logs for size) are flagged and only left out with 'Trim outliers'. A missing value or non-positive multiple leaves the company out, and it is counted. Not a recommendation.",
  ],
  render: (v) => screen(v, "rvc"),
});

register({
  name: "RVH",
  title: ["Valor relativo: histograma", "Relative value: histogram"],
  needsSecurity: true,
  tails: ["SECTOR", "SETOR", "TRIM", "PE", "PVP", "ROE", "EV_EBITDA", "EV_REVENUE", "DY", "ROIC", "MARKET_CAP", "NET_MARGIN", "EBITDA_MARGIN"],
  usage: "RVH <ticker> [métrica] [SECTOR] [TRIM] [par par …]",
  examples: ["PETR4 RVH", "PETR4 RVH EV_EBITDA", "AAPL.US RVH ROE SECTOR"],
  help: [
    "Histograma de valor relativo: a distribuição de uma métrica nos pares do COMP, com a empresa e a mediana marcadas, o percentil da empresa (pares abaixo + metade dos iguais), média e quartis. Faixas de Freedman–Diaconis (largura 2·IQR·n^(−1/3); Sturges quando o IQR é zero; no máximo 40). A empresa não entra nas contas. Pares: indústria do TradingView (padrão), setor (brapi Pro na B3 quando há token) ou a sua lista. Extremos (z modificado acima de 3,5) são marcados e só saem da conta com 'Sem extremos'. Não é recomendação.",
    "Relative-value histogram: the distribution of one metric across COMP's peers, with the company and the median marked, the company's percentile (peers below + half of the ties), mean and quartiles. Freedman–Diaconis bins (width 2·IQR·n^(−1/3); Sturges when the IQR is zero; at most 40). The company is not part of the statistics. Peers: TradingView industry (default), sector (brapi Pro for B3 with a token) or your list. Outliers (modified z-score above 3.5) are flagged and only left out with 'Trim outliers'. Not a recommendation.",
  ],
  render: (v) => screen(v, "rvh"),
});
