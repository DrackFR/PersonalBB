// DCFMC — Monte Carlo on the DCF (worker: dcfmc.py, GET /api/dcfmc/<ticker>). The distribution of the per-share value
// when growth, EBIT margin, investment (capex % of revenue), the discount rate and the terminal growth are uncertain,
// and a tornado of which driver moves the value most. The base case is the DCF's own result (same assumptions); every
// draw re-runs the DCF engine on perturbed drivers. Not a forecast: the dispersion of the DCF value under stated
// uncertainties. Missing inputs → no distribution, with the DCF's reasons; banks (residual income) → refused for now.
//   DCFMC <TICKER>
import "./dcfmc.css";
import { api, qs } from "../api";
import { register } from "../command";
import { curSym, num, t } from "../format";
import { box, boxHead, kvStrip, pageTabs } from "../screen";
import type { View } from "../types";
import { el, fill, loading, showError } from "../ui";

type Pair = [string, string];
type N = number | null | undefined;

interface Driver { key: string; label: Pair; kind: string; unit: string; sd: number; source: "history" | "history_clamped" | "default" | "user"; n_hist: number; why_default?: Pair | null; raw_sd?: N; active: boolean }
interface TornadoEnd { input: number; per_share: N; rejected: Pair | null }
interface TornadoRow { key: string; label: Pair; sd: number; source: string; p10: TornadoEnd; p90: TornadoEnd; swing: N; one_end_rejected?: boolean; swing_partial?: N }
interface MC {
  available: boolean; ticker: string; name?: string | null; model?: string; currency?: string | null;
  reasons?: Pair[]; unsupported?: boolean; incomplete?: boolean; rejection_warning?: Pair | null;
  n?: number; seed?: number; n_valid?: number; n_rejected?: number; reliable?: boolean;
  rejections?: Record<string, { count: number; reason: Pair }>;
  base?: { per_share: number; price: N; upside: N; wacc: number; g: number; tv: string; years: number; scenario: string | null; valuation_date: string | null; pit: { asof?: string | null; mode?: string | null; coverage?: string | null } };
  drivers?: Driver[]; independent?: boolean; method?: Pair[]; warnings?: Pair[];
  stats?: { mean: number; sd: number; min: number; max: number; share_nonpositive: number } | null;
  percentiles?: Record<string, number> | null;
  histogram?: { edges: number[]; counts: number[]; under: number; over: number; range: string } | null;
  prob_above_price?: N; upside_percentiles?: Record<string, number> | null;
  tornado?: TornadoRow[];
}

const tr = (p: Pair | null | undefined) => (p ? t(p[0], p[1]) : "");
const f2 = (x: N) => (x == null ? "—" : num(x, 2));
const PCTS = ["p5", "p10", "p25", "p50", "p75", "p90", "p95"];
const SVGNS = "http://www.w3.org/2000/svg";
function s(tag: string, attrs: Record<string, string | number>, text?: string): SVGElement {
  const e = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  if (text != null) e.textContent = text;
  return e;
}

const SD_FIELDS: [string, string, Pair][] = [
  ["growth", "sd_growth", ["σ crescimento (pp)", "growth σ (pp)"]],
  ["margin", "sd_margin", ["σ margem (pp)", "margin σ (pp)"]],
  ["capex", "sd_capex", ["σ capex (log)", "capex σ (log)"]],
  ["wacc", "sd_wacc", ["σ WACC (pp)", "WACC σ (pp)"]],
  ["g", "sd_g", ["σ g (pp)", "g σ (pp)"]],
];

const memo = new Map<string, { at: number; d: MC }>();

/** The DCF screen's assumptions (the `a=` JSON it sends to /api/dcf/<t>/calc), handed over by its DCFMC button right
 *  before it opens this function, so the base case here is the DCF the user was looking at. */
let dcfCtx: { ticker: string; a: string } | null = null;
export function setDcfContext(ticker: string, a: string) { dcfCtx = { ticker: ticker.toUpperCase(), a }; memo.clear(); }

register({
  name: "DCFMC",
  title: ["DCF Monte Carlo", "DCF Monte Carlo"],
  needsSecurity: true,
  aliases: ["MCDCF"],
  usage: "DCFMC <TICKER>",
  examples: ["WEGE3 DCFMC", "AAPL.US DCFMC"],
  help: [
    "Monte Carlo do DCF: distribuição do valor por ação quando crescimento da receita, margem EBIT, investimento (capex % da receita), WACC e crescimento terminal g são incertos, e um tornado com o efeito de cada premissa (no seu P10 e P90, as outras no caso base). O caso base é o do DCF (mesmas premissas); cada sorteio recalcula o valor com o mesmo motor. Sorteios independentes; σ do histórico anual quando há 4 ou mais pontos, senão um padrão declarado (marcado \"padrão\"); todos os σ podem ser editados. Sorteios com WACC ≤ g + 0,5 pp ou sem valor são rejeitados e contados, nunca ajustados; menos de 50% válidos = distribuição não confiável. Sem valor determinístico (preço, ações ou premissas ausentes) não há distribuição. Bancos e seguradoras (lucro residual): ainda não suportado. Não é previsão: é a dispersão do valor DCF sob as incertezas descritas na aba Método.",
    "DCF Monte Carlo: the distribution of the per-share value when revenue growth, EBIT margin, investment (capex % of revenue), WACC and terminal growth g are uncertain, plus a tornado with the effect of each assumption (at its own P10 and P90, the others at base). The base case is the DCF's (same assumptions); every draw recomputes the value with the same engine. Draws are independent; σ comes from the annual history when it has 4 or more points, else a stated default (flagged \"default\"); every σ can be edited. Draws with WACC ≤ g + 0.5 pp or no value are rejected and counted, never adjusted; under 50% valid = unreliable distribution. With no deterministic value (price, shares or assumptions missing) there is no distribution. Banks and insurers (residual income): not supported yet. Not a forecast: the dispersion of the DCF value under the uncertainties described in the Method tab.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    let useCtx = !!dcfCtx && dcfCtx.ticker === String(sec).toUpperCase();
    const inputs: Record<string, HTMLInputElement> = {};
    const mk = (ph: string, w: number, val = "") => el("input", { class: "field num dmc-in", placeholder: ph, value: val, inputmode: "decimal", style: { width: `${w}px` },
      onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") void load(true); } }) as HTMLInputElement;
    inputs.n = mk("2000", 58, "2000");
    inputs.seed = mk("7", 44, "7");
    for (const [k] of SD_FIELDS) inputs[k] = mk(t("auto", "auto"), 52);
    const tool = () => [
      el("label", { class: "dmc-lb" }, "n", inputs.n),
      el("label", { class: "dmc-lb" }, "seed", inputs.seed),
      el("span", { class: "tb-sep" }),
      ...SD_FIELDS.map(([k, , lab]) => el("label", { class: "dmc-lb", title: t("Vazio = histórico / padrão", "Empty = history / default") }, tr(lab), inputs[k])),
      el("span", { class: "tb-sep" }),
      el("button", { class: "btn primary", onclick: () => void load(true) }, t("Calcular", "Run")),
      el("button", { class: "btn ghost", title: t("Voltar ao DCF", "Back to the DCF"), onclick: () => v.run(`${sec} DCF`) }, el("span", { class: "mn" }, "DCF")),
      useCtx
        ? el("button", { class: "chip on", title: t("Usa as premissas da tela DCF (cenário, data-base, WACC, g, trajetórias…). Clique para voltar às padrão.",
          "Uses the DCF screen's assumptions (scenario, as-of, WACC, g, paths…). Click to go back to the defaults."),
          onclick: () => { useCtx = false; v.tool.replaceChildren(...tool()); void load(true); } }, t("premissas do DCF ✕", "DCF assumptions ✕"))
        : el("span", { class: "dmc-ctx", title: t("Abra pelo botão DCFMC da tela DCF para usar as premissas dela", "Open it from the DCF screen's DCFMC button to use its assumptions") },
          t("premissas padrão do DCF", "default DCF assumptions")),
    ];
    v.tool.replaceChildren(...tool());
    const load = async (force = false) => {
      const sd: Record<string, string> = {};
      for (const [k, qk] of SD_FIELDS) if (inputs[k].value.trim()) sd[qk] = inputs[k].value.trim();
      const q = qs({ a: useCtx ? dcfCtx!.a : undefined, n: inputs.n.value.trim() || undefined, seed: inputs.seed.value.trim() || undefined, ...sd });
      const key = `${sec}?${q}`;
      const hit = memo.get(key);
      if (!force && hit && Date.now() - hit.at < 60_000) return paint(v, hit.d, inputs, useCtx);
      loading(v, "DCF · Monte Carlo");
      try {
        const d = await api<MC>(`/api/dcfmc/${encodeURIComponent(sec)}?${q}`, { signal: v.signal, timeoutMs: 240_000 });
        memo.set(key, { at: Date.now(), d });
        paint(v, d, inputs, useCtx);
      } catch (e) {
        showError(v, e);
      }
    };
    await load();
  },
});

// ---------------------------------------------------------------- charts

function histogram(d: MC): HTMLElement {
  const h = d.histogram!, b = d.base!, W = 720, H = 220, L = 44, R = 12, T = 18, B = 26;
  const edges = h.edges, counts = h.counts, max = Math.max(1, ...counts);
  const lo = edges[0], hi = edges[edges.length - 1];
  const price = b.price ?? null;
  const vals = [lo, hi, b.per_share, ...(price != null ? [price] : [])];
  const xmin = Math.min(...vals), xmax = Math.max(...vals), pad = (xmax - xmin) * 0.04 || 1;
  const x = (v: number) => L + ((v - (xmin - pad)) / (xmax - xmin + 2 * pad)) * (W - L - R);
  const y = (c: number) => T + (1 - c / max) * (H - T - B);
  const svg = s("svg", { class: "dmc-svg", viewBox: `0 0 ${W} ${H}`, role: "img", preserveAspectRatio: "xMidYMid meet" });
  for (let k = 0; k <= 4; k++) {
    const yy = y((max * k) / 4);
    svg.append(s("line", { x1: L, x2: W - R, y1: yy, y2: yy, class: "grid" }), s("text", { x: L - 4, y: yy + 3, "text-anchor": "end", class: "axis" }, `${num((100 * max * k) / 4 / (d.n_valid || 1), 1)}%`));
  }
  if (counts.length === 1) {
    svg.append(s("rect", { x: x(lo) - 2, y: y(counts[0]), width: 4, height: H - B - y(counts[0]), class: "bar" }));
  } else {
    counts.forEach((c, i) => {
      const x1 = x(edges[i]), x2 = x(edges[i + 1]);
      const r = s("rect", { x: x1 + 0.5, y: y(c), width: Math.max(1, x2 - x1 - 1), height: Math.max(0, H - B - y(c)), class: "bar" });
      r.append(s("title", {}, `${f2(edges[i])} – ${f2(edges[i + 1])}: ${c} (${num((100 * c) / (d.n_valid || 1), 1)}%)`));
      svg.append(r);
    });
  }
  const ticks = 6;
  for (let k = 0; k <= ticks; k++) {
    const v = xmin - pad + ((xmax - xmin + 2 * pad) * k) / ticks;
    svg.append(s("text", { x: x(v), y: H - 8, "text-anchor": "middle", class: "axis" }, num(v, Math.abs(v) >= 100 ? 0 : 2)));
  }
  const mark = (v: number, cls: string, label: string, row: number) => {
    svg.append(s("line", { x1: x(v), x2: x(v), y1: T - 4, y2: H - B, class: cls }));
    const right = x(v) > W - 150;
    svg.append(s("text", { x: x(v) + (right ? -4 : 4), y: T + 4 + row * 11, "text-anchor": right ? "end" : "start", class: `${cls}-t` }, label));
  };
  const p50 = d.percentiles?.p50;
  if (p50 != null) mark(p50, "mk-med", `${t("mediana", "median")} ${f2(p50)}`, 2);
  mark(b.per_share, "mk-base", `${t("caso base", "base case")} ${f2(b.per_share)}`, 1);
  if (price != null) mark(price, "mk-price", `${t("preço", "price")} ${f2(price)}`, 0);
  return el("div", { class: "dmc-hist" }, svg as unknown as HTMLElement,
    el("div", { class: "dmc-leg" },
      el("span", {}, t(`faixa P1–P99; fora: ${h.under} abaixo · ${h.over} acima`, `range P1–P99; outside: ${h.under} below · ${h.over} above`))));
}

function tornadoChart(d: MC): HTMLElement {
  const rows = d.tornado ?? [], b = d.base!.per_share, W = 720, rh = 26, L = 230, R = 70, T = 20;
  const H = T + rows.length * rh + 6;
  const vals = rows.flatMap((r) => [r.p10.per_share, r.p90.per_share]).filter((x): x is number => x != null);
  if (!vals.length) return el("div", { class: "scr-note" }, t("Sem dados.", "No data."));
  const lo = Math.min(b, ...vals), hi = Math.max(b, ...vals), pad = (hi - lo) * 0.05 || 1;
  const x = (v: number) => L + 44 + ((v - (lo - pad)) / (hi - lo + 2 * pad)) * (W - L - R - 44);
  const svg = s("svg", { class: "dmc-svg", viewBox: `0 0 ${W} ${H}`, role: "img", preserveAspectRatio: "xMidYMid meet" });
  rows.forEach((r, i) => {
    const yy = T + i * rh, a = r.p10.per_share, c = r.p90.per_share;
    svg.append(s("text", { x: L - 8, y: yy + rh / 2 + 4, "text-anchor": "end", class: "lab" }, `${tr(r.label)}${r.source === "default" ? " *" : ""}${r.one_end_rejected ? " †" : ""}`));
    const seg = (v: number | null | undefined, e: TornadoEnd, cls: string) => {
      if (v == null) {
        svg.append(s("text", { x: x(b) + (cls === "t-lo" ? -6 : 6), y: yy + rh / 2 + 4, "text-anchor": cls === "t-lo" ? "end" : "start", class: "axis" }, t("rejeitado", "rejected")));
        return;
      }
      const x1 = Math.min(x(b), x(v)), w = Math.abs(x(v) - x(b));
      const rect = s("rect", { x: x1, y: yy + 4, width: Math.max(1, w), height: rh - 8, class: cls });
      rect.append(s("title", {}, `${tr(r.label)} ${e === r.p10 ? "P10" : "P90"}: ${f2(v)}`));
      svg.append(rect, s("text", { x: v < b ? x1 - 4 : x1 + w + 4, y: yy + rh / 2 + 4, "text-anchor": v < b ? "end" : "start", class: "axis" }, f2(v)));
    };
    seg(a, r.p10, a != null && a < b ? "t-lo" : "t-hi");
    seg(c, r.p90, c != null && c < b ? "t-lo" : "t-hi");
  });
  svg.append(s("line", { x1: x(b), x2: x(b), y1: T - 6, y2: H - 4, class: "mk-base" }),
    s("text", { x: x(b), y: 11, "text-anchor": "middle", class: "mk-base-t" }, `${t("base", "base")} ${f2(b)}`));
  return el("div", { class: "dmc-hist" }, svg as unknown as HTMLElement,
    el("div", { class: "dmc-leg" },
      el("span", { class: "dmc-lo" }, t("■ abaixo do base", "■ below base")), el("span", { class: "dmc-hi" }, t("■ acima do base", "■ above base")),
      el("span", {}, t("* σ padrão (sem histórico suficiente)", "* default σ (not enough history)")),
      rows.some((r) => r.one_end_rejected) ? el("span", {}, t("† um extremo rejeitado (WACC ≤ g + 0,5 pp ou sem valor): barra de um lado só", "† one end rejected (WACC ≤ g + 0.5 pp or no value): one-sided bar")) : null));
}

// ---------------------------------------------------------------- page

function paint(v: View, d: MC, inputs: Record<string, HTMLInputElement>, fromDcf = false) {
  const sym = curSym(d.currency);
  v.status({ source: "DCF · CVM / SEC", event: d.base?.valuation_date ?? undefined, base: d.available ? t(`${d.n} sorteios, seed ${d.seed}`, `${d.n} draws, seed ${d.seed}`) : "" });
  if (!d.available) {
    fill(v.body, el("div", { class: "scr-page dmc-pg" },
      box(boxHead(null, t("Sem distribuição", "No distribution")),
        el("div", { class: "dmc-warn" }, d.unsupported
          ? tr(d.reasons?.[0])
          : d.incomplete ? t("O DCF marca os insumos como incompletos: sem distribuição (nada vira zero). Motivos:", "The DCF flags its inputs as incomplete: no distribution (nothing becomes zero). Reasons:")
          : t("O DCF determinístico não tem valor por ação; sem número aqui também (nada vira zero). Motivos:", "The deterministic DCF has no per-share value; no number here either (nothing becomes zero). Reasons:")),
        el("ul", { class: "dmc-notes" }, ...(d.unsupported ? [] : (d.reasons ?? []).map((r) => el("li", {}, tr(r))))),
        el("div", { class: "dmc-lk" }, el("button", { class: "btn", onclick: () => v.run(`${d.ticker} DCF`) }, "DCF")))));
    return;
  }
  const b = d.base!, st = d.stats, pc = d.percentiles;
  // show the σ in use as placeholders of the empty fields
  for (const dr of d.drivers ?? []) {
    const inp = inputs[dr.key];
    if (inp && !inp.value.trim()) inp.placeholder = num(dr.sd, dr.key === "capex" ? 2 : 1);
  }
  const strip = kvStrip([
    [`DCFMC ${d.ticker}`, d.name ?? ""],
    [t("Premissas", "Assumptions"), fromDcf ? t("da tela DCF", "from the DCF screen") : t("padrão do DCF", "DCF defaults")],
    [t("Caso base", "Base case"), `${sym} ${f2(b.per_share)}`],
    [t("Preço", "Price"), b.price != null ? `${sym} ${f2(b.price)}` : "—"],
    pc ? ["P5 · P50 · P95", `${f2(pc.p5)} · ${f2(pc.p50)} · ${f2(pc.p95)}`] : null,
    d.prob_above_price != null ? [t("P(valor > preço)", "P(value > price)"), `${num(d.prob_above_price * 100, 1)}%`, d.prob_above_price >= 0.5 ? "scr-up" : "scr-down"] : null,
    [t("Válidos", "Valid"), `${d.n_valid} / ${d.n}`, d.reliable ? "" : "scr-down"],
  ]);
  const rej = Object.values(d.rejections ?? {});
  const page1 = () => el("div", { class: "scr-page dmc-pg" },
    !d.reliable ? el("div", { class: "dmc-warn" }, t(`Distribuição não confiável: só ${d.n_valid} de ${d.n} sorteios válidos (< 50%).`,
      `Unreliable distribution: only ${d.n_valid} of ${d.n} draws valid (< 50%).`)) : null,
    d.rejection_warning ? el("div", { class: "dmc-warn" }, tr(d.rejection_warning)) : null,
    ...(d.warnings ?? []).filter((w) => !String(w[0]).startsWith("Distribuição não confiável")).slice(0, 6).map((w) => el("div", { class: "dmc-warn dmc-warn-soft" }, tr(w))),
    box(boxHead(1, t(`Distribuição do valor por ação (${sym})`, `Per-share value distribution (${sym})`), { label: "DCF", run: () => v.run(`${d.ticker} DCF`) }),
      d.histogram ? histogram(d) : el("div", { class: "scr-note" }, t("Poucos sorteios válidos para o histograma.", "Too few valid draws for a histogram."))),
    box(boxHead(2, t("Percentis", "Percentiles")),
      pc ? el("table", { class: "grid dmc-tbl" },
        el("thead", {}, el("tr", {}, el("th", {}, ""), ...PCTS.map((k) => el("th", { class: "n" }, k.toUpperCase())),
          el("th", { class: "n" }, t("Média", "Mean")), el("th", { class: "n" }, "σ"))),
        el("tbody", {},
          el("tr", {}, el("td", {}, `${t("Valor", "Value")} (${sym})`), ...PCTS.map((k) => el("td", { class: "n" }, f2(pc[k]))),
            el("td", { class: "n" }, f2(st?.mean)), el("td", { class: "n" }, f2(st?.sd))),
          d.upside_percentiles ? el("tr", {}, el("td", {}, t("vs preço", "vs price")),
            ...PCTS.map((k) => { const x = d.upside_percentiles![k]; return el("td", { class: `n ${x > 0 ? "scr-up" : "scr-down"}` }, `${x > 0 ? "+" : ""}${num(x, 1)}%`); }),
            el("td", {}), el("td", {})) : null)) : null,
      el("div", { class: "dmc-leg" },
        d.prob_above_price != null ? el("span", {}, `${t("P(valor > preço)", "P(value > price)")} = ${num(d.prob_above_price * 100, 1)}%`) : el("span", {}, t("Sem preço: sem probabilidade.", "No price: no probability.")),
        st && st.share_nonpositive > 0 ? el("span", { class: "scr-down" }, t(`${num(st.share_nonpositive * 100, 1)}% dos sorteios com valor ≤ 0`, `${num(st.share_nonpositive * 100, 1)}% of draws with value ≤ 0`)) : null)),
    box(boxHead(3, t("Tornado — efeito de cada premissa no valor por ação (P10 / P90)", "Tornado — each assumption's effect on the per-share value (P10 / P90)")),
      tornadoChart(d)),
    el("div", { class: "dmc-rej" },
      t(`Sorteios: ${d.n} pedidos · ${d.n_valid} válidos · ${d.n_rejected} rejeitados`, `Draws: ${d.n} requested · ${d.n_valid} valid · ${d.n_rejected} rejected`),
      rej.length ? ` — ${rej.map((r) => `${tr(r.reason)}: ${r.count}`).join(" · ")}` : ""));

  const page2 = () => el("div", { class: "scr-page dmc-pg" },
    box(boxHead(null, t("Premissas sorteadas e incertezas (σ)", "Drawn assumptions and uncertainties (σ)")),
      el("table", { class: "grid dmc-tbl" },
        el("thead", {}, el("tr", {}, el("th", {}, t("Premissa", "Assumption")), el("th", {}, t("Distribuição", "Distribution")), el("th", { class: "n" }, "σ"),
          el("th", {}, t("Origem do σ", "σ source")), el("th", {}, t("Obs.", "Note")))),
        el("tbody", {}, ...(d.drivers ?? []).map((x) => el("tr", { class: x.active ? "" : "dmc-off" },
          el("td", {}, tr(x.label)),
          el("td", {}, x.kind === "lognormal" ? t("lognormal (fator, mediana 1)", "lognormal (factor, median 1)") : t("normal aditivo", "normal additive")),
          el("td", { class: "n" }, `${num(x.sd, x.key === "capex" ? 3 : 2)} ${x.unit === "×" ? "log" : "pp"}`),
          el("td", { class: x.source === "default" ? "dmc-def" : "" },
            x.source === "history" ? t(`histórico ${x.n_hist} anos`, `${x.n_hist}-year history`)
            : x.source === "history_clamped" ? t(`histórico ${x.n_hist} anos (limitado)`, `${x.n_hist}-year history (capped)`) : x.source === "user" ? t("usuário", "user") : t("padrão", "default")),
          el("td", {}, !x.active ? t("não sorteado (valor terminal por múltiplo)", "not drawn (terminal value by multiple)")
            : x.source === "default" ? tr(x.why_default) : x.source === "history_clamped" ? t(`σ bruto ${num(x.raw_sd, 1)} limitado`, `raw σ ${num(x.raw_sd, 1)} capped`) : ""))))),
      el("div", { class: "dmc-leg" },
        el("span", {}, t(`Base: WACC ${num(b.wacc, 2)}% · g ${num(b.g, 2)}% · ${b.years} anos · valor terminal ${b.tv === "exit" ? "por múltiplo de saída" : "Gordon"}`, `Base: WACC ${num(b.wacc, 2)}% · g ${num(b.g, 2)}% · ${b.years} years · ${b.tv === "exit" ? "exit-multiple" : "Gordon"} terminal value`)),
        el("span", {}, t("Sorteios independentes entre premissas.", "Draws are independent across assumptions.")))));

  const page3 = () => el("div", { class: "scr-page dmc-pg" },
    box(boxHead(null, t("Método e limitações", "Method and limitations")),
      el("ul", { class: "dmc-notes" }, ...(d.method ?? []).map((n) => el("li", {}, tr(n))))));

  const tabs = pageTabs(v, [
    { label: t("Distribuição", "Distribution"), build: page1 },
    { label: t("Premissas", "Assumptions"), build: page2 },
    { label: t("Método", "Method"), build: page3 },
  ], { strip, start: 0 });
  fill(v.body, tabs.el);
  v.setExport(() => ({
    name: `${d.ticker}_DCFMC`,
    header: ["metric", "value"],
    rows: [["base_per_share", b.per_share], ["price", b.price ?? null], ...(pc ? PCTS.map((k) => [k, pc[k]]) : []),
      ["mean", st?.mean ?? null], ["sd", st?.sd ?? null], ["prob_above_price", d.prob_above_price ?? null],
      ["n", d.n ?? null], ["n_valid", d.n_valid ?? null], ["n_rejected", d.n_rejected ?? null], ["seed", d.seed ?? null],
      ...(d.tornado ?? []).flatMap((r) => [[`tornado_${r.key}_p10`, r.p10.per_share ?? null], [`tornado_${r.key}_p90`, r.p90.per_share ?? null]])],
  }));
}
