// MGF — graph financials: a company's fundamentals over time (quarter, year, trailing twelve months), one small chart
// per field, the company highlighted and up to five peers muted. Worker: mgf.py, GET /api/mgf/<sec> (the same CVM and
// SEC filings as FIN and EM, each figure with the date it became public).
// Tails: [field …] [Q|A|TTM] [FX] [<n>Y] [peer …]. No "GF" alias: GF is the CME feeder-cattle root people type.
import "./mgf.css";
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, t } from "../format";
import type { MenuItem } from "../menus";
import { pickField } from "../screen";
import { el, loading, showError, sourceBadge } from "../ui";
import { withBar } from "./actbar";

interface Point { period_end: string; slot: string; value: number | null; available_at: string | null; derived: boolean }
interface Field { key: string; pt: string; en: string; unit: "money" | "per_share" | "pct" | "x"; formula?: string }
interface Company {
  ticker: string; name?: string | null; currency: string; reported_currency: string; main: boolean; converted: boolean;
  financial: boolean; series: Record<string, Point[]>;
}
interface Data {
  ticker: string; freq: "Q" | "A" | "TTM"; selected: string[]; fields: Field[]; companies: Company[];
  errors: { ticker: string; error: string }[]; fx: { applied: boolean; currency: string; source: string | null };
  meta: { source: string; fetched_at: string | null };
}

const KEYS = ["revenue", "gross_profit", "ebit", "ebitda", "net_income", "eps", "cfo", "capex", "fcf", "dividends_paid",
  "assets", "equity", "cash", "debt", "net_debt", "gross_margin", "ebitda_margin", "ebit_margin", "net_margin",
  "fcf_margin", "revenue_growth", "ebitda_growth", "ni_growth", "eps_growth", "roe", "roic", "net_debt_ebitda", "payout"];
const DEFAULT = ["revenue", "ebitda_margin", "net_income", "roe", "net_debt_ebitda", "fcf"];
const FREQS = ["Q", "A", "TTM"] as const;
const MAX_PEERS = 5;
const PEER = /^[A-Z][A-Z0-9.^=\-]{1,11}$/;
const SEQ = new Map<number, number>();

const SVG = "http://www.w3.org/2000/svg";
function svg<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number>, text?: string): SVGElementTagNameMap[K] {
  const e = document.createElementNS(SVG, tag);
  for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
  if (text != null) e.textContent = text;
  return e;
}
/** Round tick step (1, 2, 2.5, 5 × 10^k), about n ticks. */
function step(span: number, n = 3): number {
  const raw = span / n;
  const p = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 2.5, 5, 10].map((m) => m * p).find((s) => s >= raw) ?? 10 * p;
}

function text(x: number | null, unit: Field["unit"]): string {
  if (x == null || !Number.isFinite(x)) return "—";
  return unit === "money" ? big(x, 2) : unit === "pct" ? pct(x, 1) : unit === "x" ? `${num(x, 2)}x` : num(x, 2);
}
const slotLabel = (slot: string) => {
  const q = /^(\d{4})Q(\d)$/.exec(slot);
  return q ? t(`T${q[2]}`, `Q${q[2]}`) + `/${q[1].slice(2)}` : slot;
};

function parse(tails: string[]) {
  const up = tails.map((x) => x.toUpperCase());
  const fields = up.flatMap((x) => x.split(",")).map((x) => x.toLowerCase()).filter((x) => KEYS.includes(x));
  const years = Number(up.find((x) => /^\d{1,2}Y$/.test(x))?.slice(0, -1) ?? 10);
  const peers = up.flatMap((x) => x.split(",")).filter((x) => PEER.test(x) && !KEYS.includes(x.toLowerCase())
    && !["Q", "A", "TTM", "FX", "VS"].includes(x));
  return {
    fields: fields.length ? [...new Set(fields)] : DEFAULT,
    freq: FREQS.find((f) => up.includes(f)) ?? "Q", fx: up.includes("FX"), years,
    peers: [...new Set(peers)].slice(0, MAX_PEERS),
  };
}

function panel(d: Data, f: Field, slots: string[]): { node: HTMLElement; draw: () => void } {
  const cos = d.companies;
  const by = cos.map((c) => new Map((c.series[f.key] ?? []).map((p) => [p.slot, p])));
  const read = el("div", { class: "mgf-read", "aria-live": "polite" });
  const box = el("div", { class: "mgf-plot" });
  const node = el("section", { class: "mgf-panel" },
    el("header", { class: "mgf-head", title: f.formula ? `${t("Calculado", "Computed")}: ${f.formula}` : "" },
      el("b", {}, t(f.pt, f.en)), f.formula ? el("span", { class: "mgf-fx", "aria-label": t("calculado", "computed") }, "ƒ") : null),
    read, box);

  const shown = slots.filter((s) => by.some((m) => m.get(s)?.value != null));
  function readout(slot: string | undefined) {
    read.replaceChildren(...cos.map((c, i) => {
      const p = slot ? by[i].get(slot) : undefined;
      return el("span", { class: `mgf-item s${i}` }, el("i", {}), `${c.ticker} ${text(p?.value ?? null, f.unit)}`,
        p?.value != null ? el("small", {}, ` ${date(p.period_end)}${p.available_at ? ` · ${t("publ.", "filed")} ${date(p.available_at)}` : ""}${p.derived ? " · ◇" : ""}`) : null);
    }));
  }

  function draw() {
    box.replaceChildren();
    readout(shown[shown.length - 1]);
    if (!shown.length) { box.append(el("div", { class: "mgf-empty" }, "—")); return; }
    const W = Math.max(box.clientWidth, 220), H = Math.max(box.clientHeight, 140);
    const padL = 52, padR = 6, padT = 6, padB = 18;
    const bars = (f.unit === "money" || f.unit === "per_share") && cos.length <= 2;
    const vals = by.flatMap((m) => shown.map((s) => m.get(s)?.value)).filter((x): x is number => x != null);
    let lo = Math.min(...vals), hi = Math.max(...vals);
    if (bars) { lo = Math.min(0, lo); hi = Math.max(0, hi); }
    if (lo === hi) { lo -= Math.abs(lo) * 0.1 || 1; hi += Math.abs(hi) * 0.1 || 1; }
    const y = (x: number) => padT + ((hi - x) / (hi - lo)) * (H - padT - padB);
    const slotW = (W - padL - padR) / shown.length;
    const x = (i: number) => padL + (i + 0.5) * slotW;
    const root = svg("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "mgf-svg", role: "img", "aria-label": t(f.pt, f.en) });
    const st = step(hi - lo);
    for (let g = Math.ceil(lo / st) * st; g <= hi + st / 2; g += st) {
      const zero = Math.abs(g) < st / 1e6;
      root.append(svg("line", { x1: padL, x2: W - padR, y1: y(g), y2: y(g), class: zero ? "mgf-zero" : "mgf-grid" }));
      root.append(svg("text", { x: padL - 4, y: y(g) + 3, "text-anchor": "end", class: "mgf-axis" }, zero ? "0" : text(g, f.unit)));
    }
    const every = Math.max(1, Math.ceil(46 / slotW));
    shown.forEach((s, i) => {
      if ((shown.length - 1 - i) % every === 0) root.append(svg("text", { x: x(i), y: H - 5, "text-anchor": "middle", class: "mgf-axis" }, slotLabel(s)));
    });
    cos.forEach((_, k) => {
      const m = by[k];
      if (bars) {
        const bw = Math.max(1, (slotW * 0.8) / cos.length);
        shown.forEach((s, i) => {
          const p = m.get(s);
          if (p?.value == null) return;
          root.append(svg("rect", { x: x(i) - slotW * 0.4 + k * bw, width: Math.max(1, bw - 0.5), y: Math.min(y(p.value), y(0)),
            height: Math.max(1, Math.abs(y(p.value) - y(0))), class: `mgf-bar s${k}${p.derived ? " der" : ""}` }));
        });
        return;
      }
      let path = "", pen = false;
      shown.forEach((s, i) => {
        const val = m.get(s)?.value;
        if (val == null) { pen = false; return; }
        path += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(val).toFixed(1)}`;
        pen = true;
      });
      root.append(svg("path", { d: path, class: `mgf-ln s${k}` }));
      if (slotW >= 7) shown.forEach((s, i) => {
        const p = m.get(s);
        if (p?.value != null) root.append(svg("circle", { cx: x(i), cy: y(p.value), r: 2.5, class: `mgf-dot s${k}${p.derived ? " der" : ""}` }));
      });
    });
    // The company is drawn last so it stays on top of its peers.
    root.querySelectorAll(".s0").forEach((e) => root.append(e));
    const cursor = svg("line", { y1: padT, y2: H - padB, x1: -10, x2: -10, class: "mgf-cursor" });
    root.append(cursor);
    shown.forEach((s, i) => {
      const hit = svg("rect", { x: padL + i * slotW, y: 0, width: slotW, height: H, class: "mgf-hit" });
      hit.addEventListener("pointerenter", () => { cursor.setAttribute("x1", String(x(i))); cursor.setAttribute("x2", String(x(i))); readout(s); });
      root.append(hit);
    });
    root.addEventListener("pointerleave", () => { cursor.setAttribute("x1", "-10"); cursor.setAttribute("x2", "-10"); readout(shown[shown.length - 1]); });
    box.append(root);
  }
  return { node, draw };
}

register({
  name: "MGF",
  title: ["Gráficos de fundamentos", "Graph financials"],
  needsSecurity: true,
  tails: ["Q", "A", "TTM", "FX", "REVENUE", "EBITDA_MARGIN", "NET_INCOME", "ROE", "NET_DEBT_EBITDA", "FCF"],
  usage: "MGF <TICKER> [campos] [Q|A|TTM]",
  help: [
    "Os fundamentos de uma empresa ao longo do tempo, um gráfico por campo: receita, lucros, caixa, balanço, margens, crescimento a/a, ROE, ROIC, dívida líquida/EBITDA, payout e fluxo de caixa livre. Trimestre, ano ou últimos 12 meses (Q, A, TTM), com até cinco pares (escreva os tickers; FX converte para a moeda da empresa pela PTAX). Mesmas DFP/ITR da CVM e 10-K/10-Q da SEC do FIN e do EM; passe o mouse para ver valor, período e data de publicação; ◇ marca número refeito do acumulado no ano. Exemplo: PETR4 MGF REVENUE ROE TTM PRIO3.",
    "A company's fundamentals over time, one chart per field: revenue, profits, cash, balance sheet, margins, growth y/y, ROE, ROIC, net debt/EBITDA, payout and free cash flow. Quarter, year or trailing twelve months (Q, A, TTM), with up to five peers (type their tickers; FX converts to the company's currency at PTAX). The same CVM DFP/ITR and SEC 10-K/10-Q filings as FIN and EM; hover for value, period and publication date; ◇ marks a figure rebuilt from year to date. Example: PETR4 MGF REVENUE ROE TTM PRIO3.",
  ],
  async render(v) {
    const sec = v.ctx.security ?? "";
    const seq = (SEQ.get(v.panelId) ?? 0) + 1;
    SEQ.set(v.panelId, seq);
    const s = parse(v.ctx.tails ?? []);
    const set = (next: Partial<typeof s>) => {
      const n = { ...s, ...next };
      v.retail([...n.fields.map((x) => x.toUpperCase()), n.freq, ...(n.fx ? ["FX"] : []), ...(n.years !== 10 ? [`${n.years}Y`] : []), ...n.peers]);
    };

    loading(v, "CVM / SEC");
    let d: Data;
    try {
      d = await api<Data>(`/api/mgf/${encodeURIComponent(sec)}?${qs({ fields: s.fields.join(","), freq: s.freq, peers: s.peers.join(","), years: s.years, fx: s.fx ? 1 : 0 })}`,
        { signal: v.signal, timeoutMs: 300_000 });
    } catch (e) {
      if (SEQ.get(v.panelId) === seq) showError(v, e);
      return;
    }
    if (SEQ.get(v.panelId) !== seq) return;

    const freqSeg = el("div", { class: "seg sm", role: "group", "aria-label": t("Período", "Period") },
      ...FREQS.map((f) => el("button", { type: "button", "aria-pressed": String(f === d.freq), onclick: () => set({ freq: f }) },
        f === "Q" ? t("Trimestre", "Quarter") : f === "A" ? t("Ano", "Year") : t("12M", "TTM"))));
    const fieldPick = pickField(`${t("Campos", "Fields")} (${s.fields.length})`, () => d.fields.map((f): MenuItem => ({
      label: t(f.pt, f.en), checked: s.fields.includes(f.key),
      sep: ["assets", "gross_margin", "revenue_growth", "roe"].includes(f.key),
      run: () => {
        const next = s.fields.includes(f.key) ? s.fields.filter((k) => k !== f.key) : [...s.fields, f.key];
        set({ fields: next.length ? next : DEFAULT });
      },
    })));
    const peerIn = el("input", { class: "field sm mgf-peers", value: s.peers.join(" "), spellcheck: "false",
      placeholder: t("Pares: PRIO3 XOM.US", "Peers: PRIO3 XOM.US"), "aria-label": t("Pares", "Peers"),
      onkeydown: (e: KeyboardEvent) => {
        if (e.key !== "Enter") return;
        set({ peers: (e.target as HTMLInputElement).value.toUpperCase().split(/[\s,;]+/).filter((x) => PEER.test(x)).slice(0, MAX_PEERS) });
      } });
    const fxBtn = el("button", { type: "button", class: "chip", "aria-pressed": String(s.fx),
      title: t("Converter os pares para a moeda da empresa pela PTAX (fluxos: média do período; saldos: fim do período)", "Convert peers into the company's currency at PTAX (flows: period average; balances: period end)"),
      onclick: () => set({ fx: !s.fx }) }, "FX");
    v.tool.replaceChildren(withBar(v, { sec: v.ctx.security, title: t("Gráficos de fundamentos", "Graph financials"), fns: [["FIN", t("Análise financeira", "Financial analysis")], ["EM", t("Matriz de resultados", "Earnings Matrix")]] },
      el("div", { class: "toolbar" }, freqSeg, fieldPick, peerIn, fxBtn)));

    const slots = [...new Set(d.companies.flatMap((c) => Object.values(c.series).flatMap((ps) => ps.map((p) => p.slot))))].sort();
    const panels = d.selected.map((k) => panel(d, d.fields.find((f) => f.key === k)!, slots));
    const notes = [
      ...d.errors.map((e) => `${e.ticker}: ${e.error}`),
      !d.fx.applied && new Set(d.companies.map((c) => c.currency)).size > 1
        ? t(`Cada empresa na sua moeda (${d.companies.map((c) => `${c.ticker} ${c.currency}`).join(", ")}).`, `Each company in its own currency (${d.companies.map((c) => `${c.ticker} ${c.currency}`).join(", ")}).`) : "",
      d.companies.some((c) => c.financial) ? t("Bancos e seguradoras: EBIT, EBITDA, dívida, caixa e capex ficam vazios (outro plano de contas).", "Banks and insurers: EBIT, EBITDA, debt, cash and capex stay empty (another chart of accounts).") : "",
    ].filter(Boolean);
    const grid = el("div", { class: "mgf-grid-wrap" }, ...panels.map((p) => p.node));
    v.body.replaceChildren(el("div", { class: "mgf" }, ...notes.map((n) => el("div", { class: "note" }, n)), grid));

    let width = -1;
    const redraw = () => panels.forEach((p) => p.draw());
    redraw();
    const ro = new ResizeObserver(() => {
      if (grid.clientWidth !== width) { width = grid.clientWidth; redraw(); }
    });
    ro.observe(grid);
    v.onDispose(() => ro.disconnect());

    v.subtitle(`${d.companies.map((c) => c.ticker).join(" · ")} · ${d.freq}`);
    v.status({ ...sourceBadge(d.meta.source, d.meta.fetched_at, 1440), source: d.fx.source ? `${d.meta.source} + ${d.fx.source}` : d.meta.source });
    v.setExport(() => ({
      name: `MGF_${d.ticker}_${d.freq}`,
      header: ["ticker", "currency", "field", "period_end", "slot", "value", "available_at", "derived"],
      rows: d.companies.flatMap((c) => d.selected.flatMap((k) => (c.series[k] ?? []).map((p) =>
        [c.ticker, c.currency, k, p.period_end, p.slot, p.value, p.available_at, p.derived ? 1 : 0]))),
    }));
  },
});
