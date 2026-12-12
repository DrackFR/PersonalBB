// DDM: three-stage dividend discount model for one stock (worker ddm.py, GET /api/ddm/<ticker>). The assumption
// fields recompute through the route's query parameters; an empty field means the default, shown as its placeholder.
//   <TICKER> DDM
import { api, qs } from "../api";
import { register } from "../command";
import { curSym, date, num, pct, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import "./ddm.css";

interface Text { code: string; pt: string; en: string }
interface Assumption { value: number | null; default: number | null; source: string; edited: boolean }
type Key = "d0" | "price" | "g1" | "n1" | "n2" | "gt" | "ke";
interface Step { t: number; year: number; stage: "explicit" | "transition"; growth: number; dividend: number; discount: number; pv: number }
interface Payload {
  ticker: string; name: string | null; currency: string; source: string; price_source: string | null; price_date: string | null;
  stale: boolean; errors: string[]; computed_at: string; ttm: number;
  assumptions: Record<Key, Assumption>;
  history: { year: number; total: number; payments: number }[];
  result: {
    value: number | null; upside: number | null; pv_explicit: number | null; pv_transition: number | null; pv_terminal: number | null;
    terminal_value: number | null; terminal_dividend: number | null; implied_growth: number | null; implied_ke: number | null;
  };
  path: Step[];
  sensitivity: { ke: number[]; gt: number[]; values: (number | null)[][] };
  reasons: Record<string, Text>;
  warnings: Text[];
}

const FIELDS: [Key, string, string, string][] = [
  ["d0", "Dividendo inicial (12m)", "Starting dividend (TTM)", "any"],
  ["g1", "Crescimento 1 (% a.a.)", "Growth, stage 1 (% p.a.)", "0.5"],
  ["n1", "Anos da fase 1", "Stage 1 years", "1"],
  ["n2", "Anos de transição", "Transition years", "1"],
  ["gt", "Crescimento terminal (%)", "Terminal growth (%)", "0.25"],
  ["ke", "Custo do capital próprio (%)", "Cost of equity (%)", "0.25"],
  ["price", "Preço", "Price", "any"],
];

register({
  name: "DDM",
  title: ["Modelo de desconto de dividendos", "Dividend discount model"],
  needsSecurity: true,
  usage: "<TICKER> DDM",
  examples: ["ITUB4 DDM", "TAEE11 DDM", "KO.US DDM"],
  help: [
    "Valor justo por ação pelo modelo de dividendos em três fases: fase explícita (crescimento constante), transição (o crescimento cai ou sobe em linha reta até o terminal) e perpetuidade (Gordon), tudo descontado ao custo do capital próprio. Padrões: dividendo inicial = proventos em dinheiro por ação com data-com nos últimos 12 meses (os mesmos do DIV; JCP bruto); crescimento da fase 1 = CAGR dos totais anuais de até 10 anos completos, limitado a −10%…15%; terminal = inflação implícita da curva local, limitada a 0…6% (sem ela: 4% Brasil, 2,5% EUA); Ke = rf + β × 5% com o rf e o beta do WACC (sem eles: 16% Brasil, 10% EUA); 5 + 5 anos. Todas as premissas são editáveis (campo vazio = padrão). Mostra o valor por fase, o crescimento e o Ke implícitos no preço atual, os dividendos projetados e a sensibilidade Ke × crescimento terminal. O que falta aparece como — com o motivo. Não é recomendação.",
    "Fair value per share from a three-stage dividend discount model: an explicit stage (constant growth), a transition (growth fades linearly to the terminal rate) and a perpetuity (Gordon), all discounted at the cost of equity. Defaults: starting dividend = cash proceeds per share with cum date in the last 12 months (as in DIV; JCP gross); stage 1 growth = CAGR of the annual totals over up to 10 complete years, capped to −10%…15%; terminal = implied inflation of the local curve, capped to 0…6% (without it: 4% Brazil, 2.5% US); Ke = rf + β × 5% with WACC's rf and beta (without them: 16% Brazil, 10% US); 5 + 5 years. Every assumption is editable (empty field = default). Shows the value by stage, the growth and Ke implied by the current price, the projected dividends and the cost of equity × terminal growth sensitivity. A missing number shows as — with its reason. Not a recommendation.",
  ],
  async render(v: View) {
    const ticker = (v.ctx.security ?? "").toUpperCase();
    const edits: Partial<Record<Key, string>> = {};
    let seq = 0;
    const load = async () => {
      const my = ++seq;
      try {
        const q = qs(edits);
        const d = await api<Payload>(`/api/ddm/${encodeURIComponent(ticker)}${q ? `?${q}` : ""}`, { signal: v.signal, timeoutMs: 180_000 });
        if (my !== seq) return;
        paint(v, d, edits, load);
      } catch (e) {
        if (my === seq && !v.signal.aborted) showError(v, e);
      }
    };
    v.tool.replaceChildren();
    loading(v, t("proventos, preço, juros e beta", "dividends, price, rates and beta"));
    await load();
  },
});

function paint(v: View, d: Payload, edits: Partial<Record<Key, string>>, load: () => Promise<void>) {
  const cur = curSym(d.currency);
  const money = (x: number | null | undefined, digits = 2) => (x == null ? "—" : `${cur} ${num(x, digits)}`);
  const share = (x: number | null | undefined) => (x == null || !d.result.value ? "—" : pct(x / d.result.value, 1));
  const why = (key: string) => (d.reasons[key] ? t(d.reasons[key].pt, d.reasons[key].en) : "");
  const kpi = (label: string, val: string, foot: string, cls = "") =>
    el("div", { class: "kpi" }, el("span", { class: "kpi-l" }, label), el("b", { class: `kpi-v ${cls}` }, val), el("span", { class: "kpi-f", title: foot }, foot));
  const r = d.result;
  const a = d.assumptions;
  const dir = r.upside == null ? "" : r.upside >= 0 ? "up" : "down";

  const inputs = FIELDS.map(([key, pt, en, step]) => {
    const x = a[key];
    const input = el("input", { class: `field num${x.edited ? " ddm-edited" : ""}`, type: "number", step, inputmode: "decimal",
      placeholder: x.default == null ? "—" : String(Math.round(x.default * 10000) / 10000), "aria-label": t(pt, en) }) as HTMLInputElement;
    input.value = edits[key] ?? "";
    input.addEventListener("change", () => {
      if (input.value.trim() === "") delete edits[key];
      else edits[key] = input.value.trim();
      load();
    });
    return el("label", { class: "ddm-field", title: x.source }, el("span", {}, t(pt, en)), input, el("small", {}, x.source));
  });

  const pathCols: Col<Step>[] = [
    { key: "year", label: t("Ano", "Year"), width: "60px" },
    { key: "stage", label: t("Fase", "Stage"), width: "90px", fmt: (x) => (x === "explicit" ? t("explícita", "explicit") : t("transição", "transition")) },
    { key: "growth", label: t("Crescimento", "Growth"), num: true, width: "90px", fmt: (x) => pct(x, 2) },
    { key: "dividend", label: t("Dividendo/ação", "Dividend/share"), num: true, width: "110px", fmt: (x) => num(x, 4) },
    { key: "discount", label: t("Fator de desconto", "Discount factor"), num: true, width: "110px", fmt: (x) => num(x, 4) },
    { key: "pv", label: t("Valor presente", "Present value"), num: true, width: "110px", fmt: (x) => num(x, 4) },
  ];
  const s = d.sensitivity;
  const near = (x: number, y: number | null) => y != null && Math.abs(x - y) < 1e-9;
  const sens = el("table", { class: "grid ddm-sens" },
    el("thead", {}, el("tr", {}, el("th", {}, t("Ke \\ g terminal", "Ke \\ terminal g")), ...s.gt.map((g) => el("th", { class: "n" }, `${num(g, 2)}%`)))),
    el("tbody", {}, ...s.ke.map((k, i) => el("tr", {}, el("th", { class: "n" }, `${num(k, 2)}%`),
      ...s.values[i].map((x, j) => el("td", { class: `n${near(k, a.ke.value) && near(s.gt[j], a.gt.value) ? " ddm-base" : ""}` }, x == null ? "—" : num(x, 2)))))));

  fill(v.body,
    el("div", { class: "kpis" },
      kpi(t("Valor justo por ação", "Fair value per share"), money(r.value), r.value == null ? why("value") : d.name ?? d.ticker),
      kpi(t("Potencial sobre o preço", "Upside vs price"), r.upside == null ? "—" : `${r.upside > 0 ? "+" : ""}${pct(r.upside, 1)}`,
        a.price.value == null ? why("price") : `${t("preço", "price")} ${money(a.price.value)}${d.price_date && !a.price.edited ? ` · ${date(d.price_date)}` : ""}`, dir),
      kpi(t("Crescimento implícito (fase 1)", "Implied growth (stage 1)"), r.implied_growth == null ? "—" : pct(r.implied_growth, 2), why("implied_growth") || t("iguala valor e preço", "makes value equal to price")),
      kpi(t("Ke implícito", "Implied cost of equity"), r.implied_ke == null ? "—" : pct(r.implied_ke, 2), why("implied_ke") || t("ao preço atual", "at the current price"))),
    d.warnings.length ? el("ul", { class: "ddm-warn" }, ...d.warnings.map((w) => el("li", {}, t(w.pt, w.en)))) : null,
    el("div", { class: "sect" }, t("Premissas", "Assumptions")),
    el("div", { class: "ddm-fields" }, ...inputs,
      el("button", { type: "button", class: "btn sm ddm-reset", disabled: !Object.keys(edits).length,
        onclick: () => { for (const k of Object.keys(edits)) delete edits[k as Key]; load(); } }, t("Restaurar padrões", "Reset defaults"))),
    el("div", { class: "sect" }, t("Valor por fase", "Value by stage")),
    el("table", { class: "grid fit ddm-stages" },
      el("thead", {}, el("tr", {}, el("th", {}, t("Fase", "Stage")), el("th", { class: "n" }, t("Valor presente", "Present value")), el("th", { class: "n" }, t("% do valor", "% of value")))),
      el("tbody", {}, ...([
        [t("Explícita", "Explicit"), r.pv_explicit], [t("Transição", "Transition"), r.pv_transition], [t("Terminal", "Terminal"), r.pv_terminal],
      ] as [string, number | null][]).map(([label, x]) => el("tr", {}, el("td", {}, label), el("td", { class: "n" }, money(x)), el("td", { class: "n" }, share(x)))))),
    r.terminal_value == null ? null : el("div", { class: "note" }, `${t("Valor terminal no último ano", "Terminal value at the last year")}: ${money(r.terminal_value)} = ${num(r.terminal_dividend, 4)} ÷ (Ke − g)`),
    el("div", { class: "sect" }, t("Dividendos projetados", "Projected dividends")),
    d.path.length ? table(d.path, pathCols, {}) : el("div", { class: "empty" }, why("value") || "—"),
    el("div", { class: "sect" }, t("Sensibilidade do valor", "Value sensitivity")),
    el("div", { class: "ddm-scroll" }, sens),
    el("div", { class: "sect" }, t("Histórico anual de proventos por ação", "Annual dividends per share")),
    d.history.length ? el("table", { class: "grid fit ddm-hist" },
      el("thead", {}, el("tr", {}, el("th", {}, t("Ano", "Year")), el("th", { class: "n" }, t("Total", "Total")), el("th", { class: "n" }, t("Pagamentos", "Payments")))),
      el("tbody", {}, ...d.history.map((h) => el("tr", {}, el("td", {}, String(h.year)), el("td", { class: "n" }, num(h.total, 4)), el("td", { class: "n" }, num(h.payments, 0))))))
      : el("div", { class: "empty" }, t("Sem anos completos com proventos", "No complete years with dividends")),
    d.errors.length ? el("div", { class: "note" }, d.errors.join(" · ")) : null,
    el("div", { class: "note" }, t("Proventos por ação atual; JCP bruto. Só dividendos em dinheiro: recompras não entram, e o payout/LPA não é usado. Não é recomendação.",
      "Proceeds per current share; JCP gross. Cash dividends only: buybacks are not counted, and payout/EPS is not used. Not a recommendation.")));

  v.subtitle(`${d.ticker} · DDM`);
  v.setExport(() => tableExport(`ddm_${d.ticker}`, d.path, pathCols));
  v.status({ source: d.source, ingested: d.computed_at, base: t("JCP bruto · Ke e g editáveis", "JCP gross · editable Ke and g"),
             ...sourceBadge(d.source, d.computed_at, 6 * 60, d.stale) });
}
