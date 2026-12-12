// MRGC — merger simulation: accretion / dilution of a hypothetical acquisition. Worker mrgc.py:
// GET /api/mrgc/<acquirer>/<target>?premium=&stock=&cash=&debt=&kd=&tax=&synergies=&phase=&fees=&cash_rate=
// &target_kd=&refinance=&fx=&a_<field>=&t_<field>= (empty = the worker's stated default / the terminal's figure).
//   MRGC <ACQUIRER> <TARGET>
import "./mrgc.css";
import { api } from "../api";
import { register } from "../command";
import { big, date, num, t } from "../format";
import type { View } from "../types";
import { el, fill } from "../ui";

type Msg = [string, string];
type N = number | null;
interface Co {
  ticker: string; name: string | null; currency: string; period: string | null; period_end: string | null; price_date: string | null;
  price_source: string | null; source: string | null; price: N; shares: N; revenue: N; ebitda: N; net_income: N; net_debt: N; cash: N;
  reasons: Record<string, Msg>; overridden: string[];
}
interface Mult { ev_ebitda: N; pe: N; ev_sales: N }
interface Row { code: string; acquirer: N; target: N; adjustment: N; combined: N }
interface Grid { row: string; col: string; rows: number[]; cols: number[]; cells: N[][] }
interface Line { code: string; value: N }
interface Result {
  offer_price: N; offer_price_acquirer: N; equity_value: N; enterprise_value: N; multiples_paid: Mult; multiples_acquirer: Mult;
  exchange_ratio: N; exchange_ratio_all_stock: N; new_shares: N; ownership_target: N; uses: Line[]; sources: Line[];
  uses_total: N; sources_total: N; pro_forma: Row[]; eps_before: N; eps_after: N; accretion_ps: N; accretion_pct: N;
  breakeven_synergies: N; breakeven_synergies_year1: N; leverage_pf: N; leverage_acquirer: N; cash_short: boolean;
  reasons: Record<string, Msg>; sensitivity_premium_stock: Grid; sensitivity_synergies_kd: Grid; notes: Msg[];
}
interface Payload {
  acquirer: Co; target: Co; assumptions: Record<string, number | boolean | null>;
  fx: { rate: N; from: string; to: string; source: string; reason: Msg | null }; result: Result; computed_at: string;
}

const M = 1e6;
/** Company fields the user may type over; money and share counts are shown and typed in millions. */
const FIELDS: [keyof Co & string, Msg, number][] = [
  ["price", ["Preço por ação", "Price per share"], 1], ["shares", ["Ações (mi)", "Shares (m)"], M],
  ["revenue", ["Receita 12m (mi)", "Revenue TTM (m)"], M], ["ebitda", ["EBITDA 12m (mi)", "EBITDA TTM (m)"], M],
  ["net_income", ["Lucro líquido 12m (mi)", "Net income TTM (m)"], M], ["net_debt", ["Dívida líquida (mi)", "Net debt (m)"], M],
  ["cash", ["Caixa (mi)", "Cash (m)"], M],
];
const ASSUME: [string, Msg, number][] = [
  ["premium", ["Prêmio %", "Premium %"], 1], ["stock", ["Em ações %", "Stock %"], 1], ["cash", ["Do caixa %", "Cash on hand %"], 1],
  ["debt", ["Dívida nova %", "New debt %"], 1], ["kd", ["Custo da dívida nova %", "Cost of new debt %"], 1], ["tax", ["Imposto %", "Tax rate %"], 1],
  ["synergies", ["Sinergias antes de IR (mi)", "Pre-tax synergies (m)"], M], ["phase", ["Faseado no ano 1 %", "Phased in year 1 %"], 1],
  ["fees", ["Taxas % do valor", "Fees % of deal value"], 1], ["cash_rate", ["Juro perdido no caixa %", "Foregone interest on cash %"], 1],
  ["target_kd", ["Kd antigo da alvo %", "Target's old kd %"], 1], ["fx", ["Câmbio (compradora por 1 da alvo)", "FX (acquirer per 1 target)"], 1],
];
const ROWS: Record<string, Msg> = {
  revenue: ["Receita", "Revenue"], ebitda: ["EBITDA", "EBITDA"], net_income: ["Lucro líquido", "Net income"], shares: ["Ações", "Shares"],
  net_debt: ["Dívida líquida", "Net debt"], eps: ["LPA", "EPS"], equity: ["Compra das ações da alvo", "Purchase of target equity"],
  refinance: ["Refinanciar dívida da alvo", "Refinance target net debt"], fees: ["Taxas da transação", "Transaction fees"],
  stock: ["Ações novas", "New shares issued"], debt: ["Dívida nova", "New debt"], cash: ["Caixa", "Cash on hand"],
};
const AXIS: Record<string, Msg> = {
  premium: ["Prêmio %", "Premium %"], stock: ["% em ações", "% stock"], synergies: ["Sinergias (mi)", "Synergies (m)"], kd: ["Kd %", "Kd %"],
};

const name = (k: Record<string, Msg>, code: string) => (k[code] ? t(...k[code]) : code);
const money = (v: N) => (v == null ? "—" : big(v, 2));
const pct = (v: N, d = 1) => (v == null ? "—" : `${v > 0 ? "+" : ""}${num(v, d)}%`);
const times = (v: N) => (v == null ? "—" : `${num(v, 1)}x`);
const dir = (v: N) => (v == null || Math.abs(v) < 1e-9 ? "" : v > 0 ? "up" : "down");

/** Heat fill from the theme's up/down tokens, stronger with the size of the change (full at ±20%). */
function heat(v: N): string {
  if (v == null || Math.abs(v) < 1e-9) return "";
  const k = Math.round(8 + Math.min(Math.abs(v) / 20, 1) * 37);
  return `background: color-mix(in srgb, var(--${v > 0 ? "up" : "down"}) ${k}%, transparent)`;
}

register({
  name: "MRGC",
  title: ["Simulação de fusão: acreção e diluição", "Merger simulation: accretion and dilution"],
  usage: "MRGC <COMPRADORA> <ALVO>",
  examples: ["MRGC ITUB4 BBAS3", "MRGC RADL3 PNVL3", "MRGC MSFT.US CRM.US"],
  help: [
    "Simula a compra hipotética de uma empresa listada (B3 ou EUA) por outra e mostra se o lucro por ação da compradora sobe (acreção) ou cai (diluição). Preço, ações, receita, EBITDA e lucro de 12 meses e dívida líquida vêm dos dados do terminal (CVM / SEC e cotações); o que faltar aparece como — com o motivo, e qualquer número pode ser digitado por cima. Premissas: prêmio (30%), mistura de ações (50%), caixa e dívida nova, custo da dívida, imposto, sinergias antes de IR e a fração no 1º ano, taxas, juro perdido no caixa e refinanciamento da dívida da alvo. Saída: preço e valor ofertados, múltiplos pagos contra os da compradora, relação de troca, participação dos acionistas da alvo, fontes e usos, pró-forma, LPA antes e depois, sinergias de equilíbrio e duas tabelas de sensibilidade. Ágio e amortização da alocação do preço de compra não são modelados. Não é recomendação.",
    "Simulates a hypothetical acquisition of one listed company (B3 or US) by another and shows whether the acquirer's earnings per share rise (accretion) or fall (dilution). Price, shares, trailing-12-month revenue, EBITDA and net income and net debt come from the terminal's data (CVM / SEC and quotes); a missing figure shows as — with the reason, and any number can be typed over. Assumptions: premium (30%), mix of stock (50%), cash and new debt, cost of debt, tax rate, pre-tax synergies and the share in year 1, fees, foregone interest on cash and refinancing of the target's debt. Output: offer price and value, multiples paid against the acquirer's own, exchange ratio, target holders' ownership, sources and uses, pro forma, EPS before and after, break-even synergies and two sensitivity tables. Goodwill and purchase-price-allocation amortisation are not modelled. Not a recommendation.",
  ],
  async render(v: View) {
    v.subtitle(t("Acreção e diluição", "Accretion and dilution"));
    v.tool.replaceChildren();
    const sig = v.signal;
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const startA = v.ctx.security?.toUpperCase() ?? tails[0] ?? "";
    const startT = v.ctx.security ? tails[0] ?? "" : tails[1] ?? "";
    const ticker = (value: string, label: string) =>
      el("input", { class: "field mrgc-tk", value, placeholder: label, "aria-label": label, spellcheck: "false" }) as HTMLInputElement;
    const fa = ticker(startA, t("Compradora", "Acquirer"));
    const ft = ticker(startT, t("Alvo", "Target"));
    const typed: Record<string, string> = {}; // query param → what the user typed, as shown
    const scale: Record<string, number> = {};
    let refinance = false;
    let seq = 0;
    let data: Payload | null = null;
    const out = el("div", { class: "mrgc-out" });
    const form = el("div", { class: "mrgc-form" });
    const hint = () => t("Digite a compradora e a alvo (ex.: ITUB4 e BBAS3, ou MSFT.US e CRM.US).", "Type the acquirer and the target (e.g. ITUB4 and BBAS3, or MSFT.US and CRM.US).");

    const load = async (refresh = false) => {
      const a = fa.value.trim().toUpperCase(), tg = ft.value.trim().toUpperCase();
      if (!a || !tg) { fill(out, el("div", { class: "empty" }, hint())); return; }
      const my = ++seq;
      const q = new URLSearchParams();
      for (const [k, s] of Object.entries(typed)) {
        const n = Number(s.replace(",", "."));
        q.set(k, Number.isFinite(n) ? String(n * (scale[k] ?? 1)) : s);
      }
      if (refinance) q.set("refinance", "1");
      if (refresh) q.set("refresh", "1");
      out.setAttribute("aria-busy", "true");
      if (!data) fill(out, el("div", { class: "empty" }, t("Montando a simulação (a 1ª vez pode levar um minuto)…", "Building the simulation (the first time can take a minute)…")));
      try {
        const d = await api<Payload>(`/api/mrgc/${encodeURIComponent(a)}/${encodeURIComponent(tg)}?${q}`, { signal: sig, timeoutMs: 300_000 });
        if (my !== seq) return;
        data = d;
        paint(d);
        v.status({ source: [d.acquirer.source, d.target.source].filter((x, i, xs) => x && xs.indexOf(x) === i).join(" · "),
                   published: d.target.period_end, ingested: d.computed_at, badge: "fresh", badgeText: t("calculado", "computed") });
      } catch (e) {
        if (my !== seq || (e as any)?.name === "AbortError") return;
        fill(out, el("div", { class: "err" }, e instanceof Error ? e.message : String(e)));
      } finally {
        if (my === seq) out.removeAttribute("aria-busy");
      }
    };

    /** A number field that keeps the user's text; empty = back to the default, shown as the placeholder. */
    const input = (param: string, mult: number, shown: N, label: string) => {
      scale[param] = mult;
      const box = el("input", { class: "field num mrgc-in", value: typed[param] ?? "", "aria-label": label, inputmode: "decimal", spellcheck: "false",
        placeholder: shown == null ? "—" : String(Number((shown / mult).toFixed(mult === 1 ? 4 : 2))), "data-p": param }) as HTMLInputElement;
      box.addEventListener("change", () => {
        const s = box.value.trim();
        if (s) typed[param] = s; else delete typed[param];
        load();
      });
      return box;
    };

    const companyCard = (d: Payload) =>
      el("section", { class: "card" },
        el("div", { class: "card-h" }, el("b", {}, t("Empresas", "Companies")), el("span", {}, t("digite por cima; vazio = dado do terminal", "type over; empty = terminal figure"))),
        el("table", { class: "grid fit mrgc-co" },
          el("thead", {}, el("tr", {}, el("th", {}, ""), ...[d.acquirer, d.target].map((c) => el("th", { class: "n", title: c.name ?? "" }, `${c.ticker} · ${c.currency}`)))),
          el("tbody", {}, ...FIELDS.map(([k, lbl, mult]) => el("tr", {}, el("td", {}, t(...lbl)),
            ...([["a", d.acquirer], ["t", d.target]] as [string, Co][]).map(([p, c]) => {
              const why = c.reasons[k];
              return el("td", { class: "n", title: why ? t(...why) : c.overridden.includes(k) ? t("digitado", "typed") : "" },
                input(`${p}_${k}`, mult, c[k] as N, `${t(...lbl)} ${c.ticker}`), why && !typed[`${p}_${k}`] ? el("sup", { class: "mrgc-why" }, "?") : null);
            }))),
            el("tr", {}, el("td", { class: "m" }, t("Período · preço em", "Period · price on")),
              ...[d.acquirer, d.target].map((c) => el("td", { class: "n m" }, `${c.period ?? "—"} · ${date(c.price_date)}`))))),
        ...[d.acquirer, d.target].flatMap((c) => Object.entries(c.reasons).map(([k, why]) =>
          el("div", { class: "mrgc-note" }, `${c.ticker} · ${name(Object.fromEntries(FIELDS.map(([f, l]) => [f, l])), k)}: ${t(...why)}`))));

    const assumeCard = (d: Payload) => {
      const box = el("input", { type: "checkbox", checked: refinance }) as HTMLInputElement;
      box.addEventListener("change", () => { refinance = box.checked; load(); });
      return el("section", { class: "card" },
        el("div", { class: "card-h" }, el("b", {}, t("Premissas", "Assumptions")),
          el("button", { type: "button", class: "btn sm ghost", onclick: () => { for (const k of Object.keys(typed)) delete typed[k]; refinance = false; load(); } }, t("Padrões", "Defaults"))),
        el("div", { class: "mrgc-as" },
          ...ASSUME.filter(([k]) => k !== "fx" || d.fx.from !== d.fx.to).map(([k, lbl, mult]) =>
            el("label", {}, el("span", {}, t(...lbl)),
              input(k, mult, k === "fx" ? d.fx.rate : (d.assumptions[k] as N), t(...lbl)))),
          el("label", { class: "mrgc-chk" }, box, el("span", {}, t("Refinanciar a dívida da alvo", "Refinance the target's debt")))),
        d.fx.from !== d.fx.to ? el("div", { class: "mrgc-note" }, d.fx.rate == null ? (d.fx.reason ? t(...d.fx.reason) : "—")
          : `1 ${d.fx.from} = ${num(d.fx.rate, 4)} ${d.fx.to} · ${d.fx.source}`) : null);
    };

    const gridCard = (title: string, g: Grid) => {
      const show = (key: string, x: number) => (key === "synergies" ? num(x / M, 1) : num(x, x % 1 ? 1 : 0));
      return el("section", { class: "card" },
        el("div", { class: "card-h" }, el("b", {}, title), el("span", {}, `${name(AXIS, g.row)} × ${name(AXIS, g.col)}`)),
        el("div", { class: "mrgc-scroll" }, el("table", { class: "grid fit mrgc-heat" },
          el("thead", {}, el("tr", {}, el("th", {}, `${name(AXIS, g.row)} \\ ${name(AXIS, g.col)}`), ...g.cols.map((c) => el("th", { class: "n" }, show(g.col, c))))),
          el("tbody", {}, ...g.rows.map((r, i) => el("tr", {}, el("th", { class: "n", scope: "row" }, show(g.row, r)),
            ...g.cells[i].map((x) => el("td", { class: "n", style: heat(x) }, pct(x)))))))));
    };

    const lines = (title: string, items: Line[], total: N) =>
      el("table", { class: "grid fit" },
        el("thead", {}, el("tr", {}, el("th", {}, title), el("th", { class: "n" }, t("Valor", "Value")))),
        el("tbody", {}, ...items.map((x) => el("tr", {}, el("td", {}, name(ROWS, x.code)), el("td", { class: "n" }, money(x.value)))),
          el("tr", { class: "mrgc-total" }, el("td", {}, "Total"), el("td", { class: "n" }, money(total)))));

    const paint = (d: Payload) => {
      const r = d.result;
      const cur = d.acquirer.currency;
      const why = (k: string) => (r.reasons[k] ? t(...r.reasons[k]) : "");
      const tile = (label: string, value: string, foot: string, cls = "", title = "") =>
        el("div", { class: "kpi", title }, el("span", { class: "kpi-l" }, label), el("b", { class: `kpi-v ${cls}` }, value), el("span", { class: "kpi-f" }, foot));
      const be = r.breakeven_synergies;
      const tiles = el("div", { class: "kpis mrgc-kpis" },
        tile(t("Acreção / diluição", "Accretion / dilution"), pct(r.accretion_pct, 2),
          r.accretion_pct == null ? why("accretion_pct") : `${r.accretion_ps! > 0 ? "+" : ""}${num(r.accretion_ps, 3)} ${t("por ação", "per share")}`, dir(r.accretion_pct), why("accretion_pct")),
        tile(t("LPA antes → depois", "EPS before → after"), `${num(r.eps_before, 2)} → ${num(r.eps_after, 2)}`, cur, "", why("eps_after")),
        tile(t("Participação da alvo", "Target holders own"), r.ownership_target == null ? "—" : `${num(r.ownership_target, 1)}%`,
          `${t("troca", "exchange")} ${r.exchange_ratio == null ? "—" : num(r.exchange_ratio, 4)} · ${t("só ações", "all stock")} ${r.exchange_ratio_all_stock == null ? "—" : num(r.exchange_ratio_all_stock, 4)}`, "", why("new_shares")),
        tile(t("EV/EBITDA pago", "EV/EBITDA paid"), times(r.multiples_paid.ev_ebitda), `${d.acquirer.ticker} ${times(r.multiples_acquirer.ev_ebitda)}`, "", why("paid.ev_ebitda")),
        tile(t("P/L pago", "P/E paid"), times(r.multiples_paid.pe), `${d.acquirer.ticker} ${times(r.multiples_acquirer.pe)}`, "", why("paid.pe")),
        tile(t("EV/Receita pago", "EV/Sales paid"), times(r.multiples_paid.ev_sales), `${d.acquirer.ticker} ${times(r.multiples_acquirer.ev_sales)}`, "", why("paid.ev_sales")),
        tile(t("Sinergias de equilíbrio", "Break-even synergies"), be == null ? "—" : be <= 0 ? t("nenhuma", "none") : money(be),
          be == null ? why("breakeven_synergies") : be <= 0 ? t("já acretiva sem sinergias", "accretive without synergies")
            : `${t("antes de IR, ao ano; no ano 1", "pre-tax, run-rate; year 1")} ${money(r.breakeven_synergies_year1)}`, "", why("breakeven_synergies")),
        tile(t("Dív. líq. / EBITDA pró-forma", "PF net debt / EBITDA"), times(r.leverage_pf), `${d.acquirer.ticker} ${times(r.leverage_acquirer)}`, "", why("leverage_pf")));

      const deal = el("section", { class: "card" },
        el("div", { class: "card-h" }, el("b", {}, t("Oferta, fontes e usos", "Offer, sources and uses")), el("span", {}, cur)),
        el("div", { class: "mrgc-note" }, `${t("Preço ofertado", "Offer price")}: ${r.offer_price == null ? "—" : num(r.offer_price, 2)} ${d.target.currency}`,
          d.fx.from !== d.fx.to ? ` (${r.offer_price_acquirer == null ? "—" : num(r.offer_price_acquirer, 2)} ${cur})` : "",
          ` · ${t("valor das ações", "equity value")} ${money(r.equity_value)} · ${t("valor da firma", "enterprise value")} ${money(r.enterprise_value)} · ${t("ações novas", "new shares")} ${money(r.new_shares)}`),
        el("div", { class: "mrgc-su" }, lines(t("Fontes", "Sources"), r.sources, r.sources_total), lines(t("Usos", "Uses"), r.uses, r.uses_total)),
        r.cash_short ? el("div", { class: "mrgc-note warn" }, t("O caixa usado é maior que o caixa da compradora no último balanço.", "The cash used is more than the acquirer's cash on the latest balance sheet.")) : null);

      const cell = (code: string, x: N) => (code === "eps" ? num(x, 3) : money(x));
      const proForma = el("section", { class: "card" },
        el("div", { class: "card-h" }, el("b", {}, t("Pró-forma (ano 1)", "Pro forma (year 1)")), el("span", {}, cur)),
        el("div", { class: "mrgc-scroll" }, el("table", { class: "grid fit" },
          el("thead", {}, el("tr", {}, el("th", {}, t("Linha", "Line")), el("th", { class: "n" }, d.acquirer.ticker), el("th", { class: "n" }, d.target.ticker),
            el("th", { class: "n" }, t("Ajustes", "Adjustments")), el("th", { class: "n" }, t("Combinada", "Combined")))),
          el("tbody", {}, ...r.pro_forma.map((x) => el("tr", {}, el("td", {}, name(ROWS, x.code)), ...[x.acquirer, x.target, x.adjustment, x.combined]
            .map((n) => el("td", { class: "n" }, cell(x.code, n)))))))));

      const notes = el("section", { class: "card" },
        el("div", { class: "card-h" }, el("b", {}, t("Simplificações", "Simplifications"))),
        el("ul", { class: "mrgc-notes" }, ...r.notes.map((n) => el("li", {}, t(...n)))));

      // a recompute rebuilds the form: keep the field the user tabbed into
      const focused = (document.activeElement as HTMLElement | null)?.closest(".mrgc-form") ? (document.activeElement as HTMLElement).dataset.p : undefined;
      fill(form, companyCard(d), assumeCard(d));
      if (focused) form.querySelector<HTMLInputElement>(`[data-p="${focused}"]`)?.focus();
      fill(out, tiles, el("div", { class: "mrgc-main" }, deal, proForma),
        el("div", { class: "mrgc-main" }, gridCard(t("Acreção: prêmio × ações", "Accretion: premium × stock"), r.sensitivity_premium_stock),
          gridCard(t("Acreção: sinergias × custo da dívida", "Accretion: synergies × cost of debt"), r.sensitivity_synergies_kd)),
        notes);
      v.setExport(() => ({
        name: `mrgc_${d.acquirer.ticker}_${d.target.ticker}`,
        header: ["section", "line", "acquirer", "target", "adjustment", "combined"],
        rows: [
          ...r.pro_forma.map((x) => ["pro_forma", x.code, x.acquirer, x.target, x.adjustment, x.combined]),
          ...r.sources.map((x) => ["sources", x.code, null, null, null, x.value]),
          ...r.uses.map((x) => ["uses", x.code, null, null, null, x.value]),
          ["result", "accretion_pct", null, null, null, r.accretion_pct],
          ["result", "breakeven_synergies", null, null, null, r.breakeven_synergies],
        ],
      }));
    };

    const start = () => { data = null; fill(form); for (const k of Object.keys(typed)) if (/^[at]_/.test(k)) delete typed[k]; delete typed.fx; load(); };
    for (const f of [fa, ft]) f.addEventListener("keydown", (e) => { if (e.key === "Enter") start(); });

    v.body.replaceChildren(el("div", { class: "mrgc" },
      el("div", { class: "mrgc-bar" }, el("label", {}, el("span", {}, t("Compradora", "Acquirer")), fa), el("label", {}, el("span", {}, t("Alvo", "Target")), ft),
        el("button", { type: "button", class: "btn primary", onclick: start }, t("▶ Simular", "▶ Simulate")),
        el("button", { type: "button", class: "btn sm ghost", onclick: () => load(true) }, t("Atualizar", "Refresh"))),
      form, out));
    load();
  },
});
