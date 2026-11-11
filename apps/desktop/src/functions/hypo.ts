// HYPO — hypothesis tester (worker: hypo.py). A structured condition (AND of: n-day return, gap, price vs moving
// average, RSI, GARCH vol state, HMM regime, weekday, month — on the subject or another security, e.g. IBOV) becomes an
// event study of the subject's forward returns over 1/5/10/21 sessions: events vs the unconditional sample (t, Welch,
// bootstrap p, Cohen's d), histogram, "trade the signal" equity vs buy & hold, in-sample × out-of-sample, the events
// table and the caveats (multiple testing, overlap, in-sample fits). The natural-language box asks the worker to
// translate the text into the spec (POST /api/hypo/parse: cheapest model, low effort, daily AI budget); the parsed spec
// fills the builder for confirmation or editing — nothing runs until "Rodar teste". Look: kit cards (.card), KPI tiles
// (.kpi) and grids (reference 3); hypo.css holds the screen-specific rules. Chart colours are tokens (themeChart).
import "./hypo.css";
import { LineSeries, type Time } from "lightweight-charts";
import { api, post, qs } from "../api";
import { register } from "../command";
import { date, num, pct, signClass, t } from "../format";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { el, fill, sourceBadge, table, tableExport, type Col } from "../ui";
import { makeChart } from "./charts";
import { themeChart } from "./portfolio";

type Cond = { type: string; ticker?: string; op?: string; value?: number | string; n?: number | string; states?: string[];
  days?: number[]; months?: number[]; k?: number };
type Spec = { subject: string; conditions: Cond[]; horizons: number[] | string; non_overlapping: boolean; years: number;
  entry: string; split: number | string; side: string; cost_bps: number | string };

const KEY = "pbb.hypo.spec";
const TYPES: [string, string, string][] = [
  ["ret", "Retorno em n pregões", "n-session return"], ["gap", "Gap de abertura", "Opening gap"],
  ["ma", "Preço × média móvel", "Price vs moving average"], ["rsi", "IFR (RSI)", "RSI"],
  ["vol", "Estado de vol (GARCH)", "Vol state (GARCH)"], ["regime", "Regime (HMM)", "Regime (HMM)"],
  ["dow", "Dia da semana", "Day of week"], ["month", "Mês", "Month"],
];
const VOL: [string, string, string][] = [["calm", "Calmo", "Calm"], ["transition", "Transição", "Transition"], ["stress", "Estresse", "Stress"]];
const REG: [string, string, string][] = [["alta", "Alta", "Bull"], ["lateral", "Lateral", "Sideways"], ["baixa", "Baixa", "Bear"], ["crash", "Crash", "Crash"]];
const DOW: [number, string, string][] = [[1, "seg", "Mon"], [2, "ter", "Tue"], [3, "qua", "Wed"], [4, "qui", "Thu"], [5, "sex", "Fri"]];
const MONTHS: [number, string, string][] = ["jan|Jan", "fev|Feb", "mar|Mar", "abr|Apr", "mai|May", "jun|Jun", "jul|Jul", "ago|Aug",
  "set|Sep", "out|Oct", "nov|Nov", "dez|Dec"].map((s, i) => [i + 1, ...(s.split("|") as [string, string])]);
const NUM_OPS = [">=", "<=", ">", "<"];

const blankCond = (type = "ret"): Cond => {
  switch (type) {
    case "ret": return { type, ticker: "", n: 1, op: "<=", value: -2 };
    case "gap": return { type, ticker: "", op: "<=", value: -1 };
    case "ma": return { type, ticker: "", n: 200, op: "above" };
    case "rsi": return { type, ticker: "", n: 14, op: "<=", value: 30 };
    case "vol": return { type, ticker: "", states: ["stress"] };
    case "regime": return { type, ticker: "", states: ["baixa"] };
    case "dow": return { type, days: [1] };
    default: return { type: "month", months: [1] };
  }
};
const defaultSpec = (subject = ""): Spec => ({ subject, conditions: [{ ...blankCond("ret"), ticker: "IBOV" }], horizons: [1, 5, 10, 21],
  non_overlapping: true, years: 10, entry: "close", split: 0.7, side: "long", cost_bps: 0 });
const PRESETS: [string, string, (s: string) => Spec][] = [
  ["Ibovespa cai ≥ 2% no dia", "Ibovespa falls ≥ 2% on the day", (s) => defaultSpec(s)],
  ["IFR14 ≤ 30 acima da MM200", "RSI14 ≤ 30 above the 200-day MA", (s) => ({ ...defaultSpec(s), conditions: [blankCond("rsi"), blankCond("ma")] })],
  ["Gap de baixa ≥ 1%", "Down gap ≥ 1%", (s) => ({ ...defaultSpec(s), conditions: [blankCond("gap")], horizons: [1, 5] })],
  ["Vol do IBOV em estresse", "IBOV vol in stress", (s) => ({ ...defaultSpec(s), conditions: [{ ...blankCond("vol"), ticker: "IBOV" }], horizons: [5, 21] })],
  ["Janeiro", "January", (s) => ({ ...defaultSpec(s), conditions: [blankCond("month")], horizons: [21] })],
];

/** The spec as sent to the worker: numbers parsed, horizons from "1, 5, 10". The worker validates (normalize_spec). */
function wire(s: Spec): any {
  const nums = (x: any) => (x === "" || x == null ? undefined : Number(x));
  const hs = Array.isArray(s.horizons) ? s.horizons : String(s.horizons).split(/[\s,;]+/).filter(Boolean).map(Number);
  return { ...s, subject: s.subject.trim().toUpperCase(), horizons: hs, cost_bps: nums(s.cost_bps) ?? 0,
    split: typeof s.split === "string" && /^\d{4}-\d{2}-\d{2}$/.test(s.split.trim()) ? s.split.trim() : nums(s.split),
    conditions: s.conditions.map((c) => ({ ...c, ticker: c.ticker?.trim().toUpperCase(), n: nums(c.n), value: nums(c.value) })) };
}

register({
  name: "HYPO",
  title: ["Teste de hipótese", "Hypothesis tester"],
  usage: "HYPO [TICKER]",
  examples: ["HYPO PETR4", "HYPO VALE3", "HYPO BOVA11"],
  help: [
    "Teste de hipótese por estudo de eventos: escreva a hipótese em português (a IA traduz para a especificação, que você confere e edita antes de rodar) ou monte as condições. Condições (combinadas com E) sobre o próprio ativo ou outro (ex.: IBOV): retorno em n pregões, gap de abertura, preço acima/abaixo da média móvel, IFR, estado de vol GARCH, regime HMM, dia da semana, mês. Mede o retorno futuro do ativo em 1, 5, 10, 21 pregões a partir do fechamento do dia do sinal (ou do fechamento seguinte): média, mediana, acerto, t contra zero, Welch contra os dias sem sinal, p-valor bootstrap (semente fixa), d de Cohen, histograma, curva de 'operar o sinal' × comprar e segurar, dentro × fora da amostra, tabela de eventos e alertas de testes múltiplos. Eventos sem sobreposição por padrão. A tradução por IA usa o modelo mais barato com esforço baixo e conta no orçamento diário do ASK.",
    "Event-study hypothesis test: type the hypothesis in plain language (the AI translates it into the spec, which you check and edit before running) or build the conditions. Conditions (ANDed) on the subject or another security (e.g. IBOV): n-session return, opening gap, price above/below its moving average, RSI, GARCH vol state, HMM regime, weekday, month. Measures the subject's forward return over 1, 5, 10, 21 sessions from the signal day's close (or the next close): mean, median, hit rate, t against zero, Welch against the days without the signal, bootstrap p-value (fixed seed), Cohen's d, histogram, 'trade the signal' curve vs buy & hold, in- vs out-of-sample, events table and multiple-testing caveats. Non-overlapping events by default. The AI translation uses the cheapest model at low effort and counts toward ASK's daily budget.",
  ],
  render(v) {
    let spec: Spec = { ...defaultSpec(), ...load<Partial<Spec>>(KEY, {}) };
    if (!Array.isArray(spec.conditions) || !spec.conditions.length) spec.conditions = defaultSpec().conditions;
    // HYPO takes no security in the parser ("HYPO PETR4" and "PETR4 HYPO" both leave the ticker in the tails).
    const subj = v.ctx.security ?? v.ctx.tails.find((x) => /^[A-Z0-9][A-Z0-9.]{2,15}$/.test(x) && !/^\d+$/.test(x));
    if (subj) spec.subject = subj;
    const keep = () => save(KEY, spec);
    const results = el("div", { class: "hy-results" });
    const builder = el("div", { class: "hy-builder" });
    const nlOut = el("div", { class: "hy-nl-out" });
    let last: any = null;

    // ---- natural language
    const ta = el("textarea", { class: "field hy-ta", rows: "2", spellcheck: "false", "aria-label": t("Hipótese", "Hypothesis"),
      placeholder: t("Ex.: PETR4 sobe nos 5 pregões seguintes a uma queda de 2% do Ibovespa?", "E.g. does PETR4 rise over the 5 sessions after a 2% Ibovespa drop?") }) as HTMLTextAreaElement;
    const parseBtn = el("button", { class: "btn primary", title: t("Traduzir a hipótese em condições (IA: modelo mais barato, esforço baixo; conta no orçamento diário)",
      "Translate the hypothesis into conditions (AI: cheapest model, low effort; counts toward the daily budget)") }, t("Traduzir com IA", "Translate with AI")) as HTMLButtonElement;
    const doParse = async () => {
      const text = ta.value.trim();
      if (!text) return;
      parseBtn.disabled = true;
      fill(nlOut, el("div", { class: "hy-muted" }, t("traduzindo…", "translating…")));
      try {
        const d = await post("/api/hypo/parse", { text, subject: spec.subject || subj || undefined });
        spec = { ...defaultSpec(spec.subject), ...d.spec };
        keep();
        drawBuilder();
        fill(nlOut,
          d.explanation ? el("div", { class: "hy-expl" }, d.explanation) : null,
          d.unsupported ? el("div", { class: "hy-warn" }, t("Não expresso na gramática: ", "Not expressible in the grammar: "), d.unsupported) : null,
          d.invalid ? el("div", { class: "hy-bad" }, t("Especificação incompleta — corrija abaixo: ", "Incomplete spec — fix it below: "), d.invalid) : null,
          el("div", { class: "hy-muted" }, t("Confira as condições abaixo e clique em Rodar teste. ", "Check the conditions below and press Run test. "),
            `${d.model} · US$ ${num(d.cost, 4)} · ${t("hoje", "today")} US$ ${num(d.spent_today, 2)} / ${num(d.budget_usd, 2)} · ${d.note}`));
      } catch (e) {
        fill(nlOut, el("div", { class: "hy-bad" }, (e as Error).message));
      } finally {
        parseBtn.disabled = false;
      }
    };
    parseBtn.onclick = doParse;
    ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); doParse(); } });

    // ---- builder
    const field = (label: string, input: HTMLElement, title?: string) => el("label", { title }, label, input);
    const inp = (value: any, onInput: (x: string) => void, attrs: Record<string, any> = {}) => {
      const i = el("input", { value: value ?? "", ...attrs }) as HTMLInputElement;
      i.addEventListener("input", () => { onInput(i.value); keep(); });
      i.addEventListener("keydown", (e) => { if (e.key === "Enter") runTest(); });
      return i;
    };
    const sel = (value: string, opts: [string, string][], onChange: (x: string) => void, attrs: Record<string, any> = {}) => {
      const s = el("select", attrs, ...opts.map(([val, lab]) => el("option", { value: val, selected: val === value }, lab))) as HTMLSelectElement;
      s.addEventListener("change", () => { onChange(s.value); keep(); });
      return s;
    };
    const toggles = <T extends string | number>(cur: T[], opts: [T, string, string][], onChange: (x: T[]) => void) =>
      el("span", { class: "hy-toggles" }, ...opts.map(([val, pt, en]) => {
        const b = el("button", { class: `chip ${cur.includes(val) ? "on" : ""}`, type: "button" }, t(pt, en));
        b.onclick = () => {
          const next = cur.includes(val) ? cur.filter((x) => x !== val) : [...cur, val];
          cur.splice(0, cur.length, ...next);
          b.classList.toggle("on", cur.includes(val));
          onChange(cur);
          keep();
        };
        return b;
      }));

    function condRow(c: Cond, i: number): HTMLElement {
      const typeSel = sel(c.type, TYPES.map(([k, pt, en]) => [k, t(pt, en)]), (x) => { spec.conditions[i] = { ...blankCond(x), ticker: c.ticker ?? "" }; drawBuilder(); },
        { class: "hy-type", "aria-label": t("Tipo de condição", "Condition type") });
      const parts: HTMLElement[] = [typeSel];
      if (c.type !== "dow" && c.type !== "month")
        parts.push(field(t("ativo", "security"), inp(c.ticker, (x) => (c.ticker = x), { class: "hy-tk", placeholder: t("= ativo", "= subject") }),
          t("Vazio = o próprio ativo testado. Ex.: IBOV, BOVA11, SPY US", "Empty = the subject itself. E.g. IBOV, BOVA11, SPY US")));
      if (c.type === "ret" || c.type === "rsi" || c.type === "ma")
        parts.push(field(c.type === "ma" ? t("pregões da média", "MA sessions") : "n", inp(c.n, (x) => (c.n = x), { class: "hy-n", inputmode: "numeric" }),
          c.type === "ret" ? t("n = 1: retorno diário", "n = 1: daily return") : undefined));
      if (c.type === "ret" || c.type === "gap" || c.type === "rsi") {
        parts.push(field(t("operador", "operator"), sel(c.op ?? "<=", NUM_OPS.map((o) => [o, o.replace(">=", "≥").replace("<=", "≤")]), (x) => (c.op = x), { class: "hy-op" })));
        parts.push(field(c.type === "rsi" ? t("valor", "value") : t("valor (%)", "value (%)"), inp(c.value, (x) => (c.value = x), { class: "hy-v", inputmode: "decimal" })));
      }
      if (c.type === "ma") parts.push(field(t("posição", "position"), sel(c.op ?? "above", [["above", t("acima", "above")], ["below", t("abaixo", "below")]], (x) => (c.op = x), { class: "hy-op" })));
      if (c.type === "vol") parts.push(toggles((c.states ??= []), VOL, (x) => (c.states = x)));
      if (c.type === "regime") parts.push(toggles((c.states ??= []), REG, (x) => (c.states = x)));
      if (c.type === "dow") parts.push(toggles((c.days ??= []), DOW, (x) => (c.days = x)));
      if (c.type === "month") parts.push(toggles((c.months ??= []), MONTHS, (x) => (c.months = x)));
      const rm = el("button", { class: "chip hy-x", type: "button", title: t("Remover condição", "Remove condition"), disabled: spec.conditions.length < 2 }, "×");
      rm.onclick = () => { spec.conditions.splice(i, 1); keep(); drawBuilder(); };
      return el("div", { class: "hy-cond form" }, el("span", { class: "hy-and" }, i ? t("E", "AND") : t("SE", "IF")), ...parts, rm);
    }

    const jsonBox = el("textarea", { class: "field hy-json", rows: "8", spellcheck: "false", "aria-label": "JSON" }) as HTMLTextAreaElement;
    const jsonWrap = el("div", { class: "hy-json-wrap", hidden: true });
    function drawBuilder() {
      const top = el("div", { class: "form hy-top" },
        field(t("Ativo testado", "Subject"), inp(spec.subject, (x) => (spec.subject = x), { class: "hy-tk hy-subj", placeholder: "PETR4" }),
          t("Ativo cujo retorno futuro é medido", "Security whose forward return is measured")),
        field(t("Horizontes (pregões)", "Horizons (sessions)"), inp(Array.isArray(spec.horizons) ? spec.horizons.join(", ") : spec.horizons,
          (x) => (spec.horizons = x), { class: "hy-hz" }), t("Até 6, de 1 a 126", "Up to 6, from 1 to 126")),
        field(t("Janela", "Window"), sel(String(spec.years), [3, 5, 10, 15, 20, 25].map((y) => [String(y), t(`${y} anos`, `${y} years`)]), (x) => (spec.years = Number(x)))),
        field(t("Entrada", "Entry"), sel(spec.entry, [["close", t("fechamento do sinal", "signal close")], ["next", t("fechamento seguinte", "next close")]], (x) => (spec.entry = x)),
          t("Use 'seguinte' quando a condição é sobre um ativo que fecha depois do testado", "Use 'next' when the condition security closes after the subject")),
        field(t("Divisão dentro/fora", "In/out split"), inp(spec.split, (x) => (spec.split = x), { class: "hy-split", placeholder: "0.7" }),
          t("Fração da amostra (0,3–0,9) ou data AAAA-MM-DD", "Share of the sample (0.3–0.9) or a YYYY-MM-DD date")),
        field(t("Lado (curva)", "Side (curve)"), sel(spec.side, [["long", t("comprado", "long")], ["short", t("vendido", "short")]], (x) => (spec.side = x))),
        field(t("Custo (bps/op.)", "Cost (bps/trade)"), inp(spec.cost_bps, (x) => (spec.cost_bps = x), { class: "hy-n", inputmode: "decimal" })),
        el("label", { class: "hy-check", title: t("Mantém um evento só a partir de h pregões após o anterior (por horizonte)", "Keeps an event only h sessions after the previous one (per horizon)") },
          (() => { const c = el("input", { type: "checkbox", checked: spec.non_overlapping }) as HTMLInputElement;
            c.onchange = () => { spec.non_overlapping = c.checked; keep(); }; return c; })(), t("sem sobreposição", "non-overlapping")));
      const add = el("button", { class: "chip", type: "button", disabled: spec.conditions.length >= 6 }, t("+ condição", "+ condition"));
      add.onclick = () => { spec.conditions.push(blankCond("ret")); keep(); drawBuilder(); };
      const run = el("button", { class: "btn primary hy-run" }, t("Rodar teste", "Run test"));
      run.onclick = runTest;
      const jsonBtn = el("button", { class: "chip", type: "button", title: t("Ver / editar a especificação JSON", "View / edit the JSON spec") }, "JSON");
      jsonBtn.onclick = () => { jsonWrap.hidden = !jsonWrap.hidden; jsonBox.value = JSON.stringify(wire(spec), null, 1); };
      const apply = el("button", { class: "chip", type: "button" }, t("Aplicar JSON", "Apply JSON"));
      apply.onclick = () => {
        try { spec = { ...defaultSpec(), ...JSON.parse(jsonBox.value) }; keep(); drawBuilder(); jsonWrap.hidden = false; jsonBox.value = JSON.stringify(wire(spec), null, 1); }
        catch (e) { fill(nlOut, el("div", { class: "hy-bad" }, `JSON: ${(e as Error).message}`)); }
      };
      fill(jsonWrap, jsonBox, el("div", { class: "hy-row" }, apply));
      const presets = el("span", { class: "hy-presets" }, el("span", { class: "hy-muted" }, t("modelos:", "templates:")),
        ...PRESETS.map(([pt, en, mk]) => {
          const b = el("button", { class: "chip", type: "button" }, t(pt, en));
          b.onclick = () => { spec = mk(spec.subject); keep(); drawBuilder(); };
          return b;
        }));
      fill(builder, top, ...spec.conditions.map(condRow), el("div", { class: "hy-row" }, add, jsonBtn, presets, el("span", { class: "hy-sp" }), run), jsonWrap);
    }

    async function runTest() {
      const w = wire(spec);
      if (!w.subject) { fill(results, el("div", { class: "hy-bad" }, t("Informe o ativo testado.", "Type the subject security."))); return; }
      fill(results, el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "70%" } })),
        el("div", { class: "hy-muted" }, t("preços, indicadores e testes (GARCH/HMM na primeira vez podem levar alguns segundos)…",
          "prices, indicators and tests (GARCH/HMM may take a few seconds the first time)…")));
      try {
        const d = await api(`/api/hypo?${qs({ spec: JSON.stringify(w) })}`, { signal: v.signal });
        last = d;
        drawResults(v, results, d);
      } catch (e) {
        if ((e as any)?.name === "AbortError") return;
        fill(results, el("div", { class: "err", role: "alert" }, el("strong", {}, t("Erro", "Error")), el("div", {}, (e as Error).message)));
      }
    }

    v.tool.replaceChildren(el("span", { class: "hy-tool-lbl" }, t("Hipótese → estudo de eventos", "Hypothesis → event study")));
    drawBuilder();
    fill(v.body, el("div", { class: "hy-root" },
      el("section", { class: "card hy-card hy-nl" }, el("div", { class: "card-h hy-h" }, t("Hipótese em linguagem natural", "Hypothesis in plain language"),
        el("span", { class: "hy-hint" }, t(" · Ctrl+Enter traduz; nada roda sem a sua confirmação", " · Ctrl+Enter translates; nothing runs without your confirmation"))),
        el("div", { class: "hy-row" }, ta, parseBtn), nlOut),
      el("section", { class: "card hy-card" }, el("div", { class: "card-h hy-h" }, t("Condições", "Conditions")), builder),
      results));
    fill(results, el("div", { class: "hy-muted hy-pad" }, t("Monte as condições (ou traduza a hipótese) e clique em Rodar teste.", "Build the conditions (or translate the hypothesis) and press Run test.")));
    v.setExport(() => last ? eventsExport(last) : { name: "HYPO", header: [], rows: [] });
  },
});

// ================================================================== results

const sp = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, d)}%`);
const pv = (p: number | null | undefined) => (p == null ? "—" : p < 0.001 ? "<0,001" : num(p, 3));
const pcls = (p: number | null | undefined, alpha = 0.05) => (p != null && p < alpha ? "hy-sig" : "");

function drawResults(v: View, box: HTMLElement, d: any) {
  const hs: any[] = d.horizons;
  let focus = hs.find((h) => h.h === 5) ?? hs[0];
  const spec = d.spec;
  const condText: string[] = settings.lang === "en" ? d.conditions_text_en : d.conditions_text;
  const cur = d.current;
  const head = el("div", { class: "hy-head" },
    el("div", { class: "hy-title" }, el("b", {}, spec.subject), d.name ? el("span", { class: "hy-muted" }, ` ${d.name}`) : null,
      el("span", { class: "hy-muted" }, t(" · retorno futuro quando ", " · forward return when ")), el("b", {}, condText.join(t(" E ", " AND ")))),
    el("div", { class: "hy-sub" },
      `${date(d.start)} – ${date(d.end)} · ${d.sessions} ${t("pregões avaliáveis", "evaluable sessions")} · ${d.signal_days} ${t("dias com sinal", "signal days")} · `,
      t(`entrada: ${spec.entry === "next" ? "fechamento seguinte" : "fechamento do sinal"}`, `entry: ${spec.entry === "next" ? "next close" : "signal close"}`),
      ` · ${spec.non_overlapping ? t("sem sobreposição", "non-overlapping") : t("com sobreposição", "overlapping")}`,
      el("span", { class: `hy-now ${cur.active ? "on" : ""}`, title: t("Condição no último pregão", "Condition at the last session") },
        `${t("sinal em", "signal on")} ${date(cur.date)}: ${!cur.evaluable ? t("n/d", "n/a") : cur.active ? t("ATIVO", "ACTIVE") : t("inativo", "inactive")}`),
      d.cached ? el("span", { class: "hy-muted" }, ` · ${t("cache", "cached")}`) : null));
  const tabs = el("div", { class: "hy-row hy-tabs" }, el("span", { class: "hy-muted" }, t("horizonte:", "horizon:")));
  const focusBox = el("div", { class: "hy-focus" });
  const drawTabs = () => fill(tabs, el("span", { class: "hy-muted" }, t("horizonte:", "horizon:")), ...hs.map((h) => {
    const b = el("button", { class: `chip ${h === focus ? "on" : ""}` }, `${h.h}${t("p", "s")}`);
    b.onclick = () => { focus = h; drawTabs(); drawFocus(); };
    return b;
  }));
  const drawFocus = () => drawHorizon(v, focusBox, d, focus);
  fill(box, head, horizonsTable(d), tabs, focusBox, splitTable(d), eventsCard(d), caveats(d));
  drawTabs();
  drawFocus();
  const srcs = Object.entries(d.sources as Record<string, string>).map(([k, s]) => `${k}: ${s}`).join(" · ");
  v.status({ source: `${srcs} · HYPO`, event: d.end, base: t(`${spec.years} anos · split ${date(d.split_date)}`, `${spec.years} years · split ${date(d.split_date)}`),
    ...sourceBadge(srcs, d.computed_at, 60 * 24) });
  v.subtitle(`${spec.subject} · ${condText.join(t(" E ", " AND "))}`);
}

function kpi(label: string, value: string, sub?: string | Node, cls = "", title?: string) {
  return el("div", { class: "kpi hy-kpi", title }, el("div", { class: "kpi-l" }, label), el("div", { class: `kpi-v ${cls}`.trim() }, value), sub ? el("div", { class: "kpi-f" }, sub) : null);
}

function drawHorizon(v: View, box: HTMLElement, d: any, h: any) {
  const alpha = d.bonferroni_alpha as number;
  const kpis = el("div", { class: "kpis sm hy-kpis" },
    kpi(t("Eventos", "Events"), `${h.n}`, t(`${h.signals} dias de sinal`, `${h.signals} signal days`)),
    kpi(t("Retorno médio", "Mean return"), sp(h.mean), t(`incond. ${sp(h.u_mean)}`, `uncond. ${sp(h.u_mean)}`), signClass(h.mean)),
    kpi(t("Mediana", "Median"), sp(h.median), t(`incond. ${sp(h.u_median)}`, `uncond. ${sp(h.u_median)}`), signClass(h.median)),
    kpi(t("Acerto", "Hit rate"), pct(h.hit, 0), t(`incond. ${pct(h.u_hit, 0)}`, `uncond. ${pct(h.u_hit, 0)}`), "", t("Parcela dos eventos com retorno > 0", "Share of events with a return > 0")),
    kpi(t("Excesso", "Excess"), sp(h.excess), t("média − incondicional", "mean − unconditional"), signClass(h.excess)),
    kpi("t (vs 0)", h.t == null ? "—" : num(h.t, 2), `p ${pv(h.p)}`, pcls(h.p)),
    kpi("Welch", h.welch_t == null ? "—" : num(h.welch_t, 2), `p ${pv(h.welch_p)}`, pcls(h.welch_p),
      t("Eventos × dias sem sinal (variâncias desiguais)", "Events vs days without the signal (unequal variances)")),
    kpi("Bootstrap", `p ${pv(h.boot_p)}`, `B = ${h.boot_b}`, pcls(h.boot_p),
      t("Médias de n dias sorteados (com reposição) da amostra incondicional, semente fixa. Hipótese nula: os dias de sinal são dias quaisquer (mesma distribuição, inclusive a volatilidade).",
        "Means of n days drawn (with replacement) from the unconditional sample, fixed seed. Null: signal days are ordinary days (same distribution, volatility included).")),
    kpi("d (Cohen)", h.d == null ? "—" : num(h.d, 2), Math.abs(h.d ?? 0) >= 0.5 ? t("efeito médio+", "medium+ effect") : Math.abs(h.d ?? 0) >= 0.2 ? t("efeito pequeno", "small effect") : t("desprezível", "negligible")),
    kpi("Bonferroni", h.bonferroni ? t("significativo", "significant") : t("não", "no"), `α = ${num(alpha * 100, 2)}%`, h.bonferroni ? "hy-sig" : "",
      t("Welch p abaixo de 5% ÷ número de horizontes", "Welch p below 5% ÷ number of horizons")));
  const histCard = el("section", { class: "card hy-card" }, el("div", { class: "card-h hy-h" }, t(`Distribuição do retorno em ${h.h} pregões`, `${h.h}-session return distribution`)),
    histogram(h), el("div", { class: "hy-legend" }, el("i", { class: "hy-sw ev" }), t("eventos", "events"), el("i", { class: "hy-sw un" }), t("incondicional", "unconditional"),
      el("span", { class: "hy-muted" }, t(" · eixo cortado em 1–99%", " · axis clipped at 1–99%"))));
  const chartBox = el("div", { class: "hy-chart" });
  const e = h.equity;
  const eqStats = el("div", { class: "hy-eqstats" },
    stat(t("Sinal", "Signal"), `${sp(e.total * 100, 1)} · CAGR ${sp(e.cagr == null ? null : e.cagr * 100, 1)} · DD ${sp(e.max_dd * 100, 1)}`),
    stat(t("Operações", "Trades"), `${e.trades} · ${t("acerto", "win")} ${pct(e.win_rate, 0)} · ${t("média", "avg")} ${sp(e.avg_trade == null ? null : e.avg_trade * 100)} · ${t("exposição", "exposure")} ${pct(e.exposure, 0)}`),
    stat(t("Comprar e segurar", "Buy & hold"), `${sp(e.bh_total * 100, 1)} · CAGR ${sp(e.bh_cagr == null ? null : e.bh_cagr * 100, 1)} · DD ${sp(e.bh_max_dd * 100, 1)}`));
  const eqCard = el("section", { class: "card hy-card" }, el("div", { class: "card-h hy-h" },
    t(`Operar o sinal (${d.spec.side === "short" ? "vendido" : "comprado"} por ${h.h} pregões, sem sobreposição)`, `Trade the signal (${d.spec.side} for ${h.h} sessions, non-overlapping)`)),
    chartBox, el("div", { class: "hy-legend" }, el("i", { class: "hy-sw ev" }), t("sinal", "signal"), el("i", { class: "hy-sw bh" }), t("comprar e segurar", "buy & hold")), eqStats);
  fill(box, kpis, el("div", { class: "hy-grid2" }, histCard, eqCard));
  const chart = makeChart(v, chartBox);
  chart.applyOptions({ localization: { locale: "pt-BR", priceFormatter: (x: number) => num(x, 0) } });
  const bh = chart.addSeries(LineSeries, { lineWidth: 1, priceLineVisible: false, title: "B&H" });
  bh.setData(d.dates.map((x: string, i: number) => ({ time: x as Time, value: e.bh[i] * 100 })));
  const sg = chart.addSeries(LineSeries, { lineWidth: 2, priceLineVisible: false, title: t("sinal", "signal") });
  themeChart(v, chart, [[bh, "--text-muted"], [sg, "--chart-accent"]]);
  sg.setData(d.dates.map((x: string, i: number) => ({ time: x as Time, value: e.equity[i] * 100 })));
  chart.timeScale().fitContent();
}

const stat = (k: string, val: string) => el("div", { class: "hy-stat" }, el("span", {}, k), el("b", {}, val));

const NS = "http://www.w3.org/2000/svg";
function svgEl(tag: string, attrs: Record<string, string | number> = {}, text?: string) {
  const e = document.createElementNS(NS, tag);
  for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
  if (text != null) e.textContent = text;
  return e;
}

function histogram(h: any): SVGSVGElement {
  const { edges, events, uncond } = h.hist as { edges: number[]; events: number[]; uncond: number[] };
  const W = 520, H = 200, L = 34, R = 8, T = 8, B = 22;
  const s = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "hy-svg", role: "img" }) as SVGSVGElement;
  if (!edges.length) return s;
  const lo = edges[0], hi = edges[edges.length - 1];
  const max = Math.max(...events, ...uncond, 1e-9);
  const X = (x: number) => L + ((x - lo) / (hi - lo)) * (W - L - R);
  const Y = (y: number) => T + (1 - y / max) * (H - T - B);
  for (const f of [0, 0.5, 1]) {
    s.append(svgEl("line", { x1: L, x2: W - R, y1: Y(max * f), y2: Y(max * f), class: "hy-grid" }));
    s.append(svgEl("text", { x: L - 4, y: Y(max * f) + 3, "text-anchor": "end", class: "hy-ax" }, `${num(max * f * 100, 0)}%`));
  }
  const bw = (W - L - R) / events.length;
  events.forEach((val, i) => {
    s.append(svgEl("rect", { x: X(edges[i]) + 1, y: Y(val), width: Math.max(1, bw - 2), height: Math.max(0, Y(0) - Y(val)), class: "hy-bar-ev" }));
  });
  const pts = uncond.map((val, i) => `${X((edges[i] + edges[i + 1]) / 2)},${Y(val)}`).join(" ");
  s.append(svgEl("polyline", { points: pts, class: "hy-line-un" }));
  if (lo < 0 && hi > 0) s.append(svgEl("line", { x1: X(0), x2: X(0), y1: T, y2: H - B, class: "hy-zero" }));
  const mark = (x: number | null, cls: string) => {
    if (x == null || x < lo || x > hi) return;
    s.append(svgEl("line", { x1: X(x), x2: X(x), y1: T, y2: H - B, class: cls }));
  };
  mark(h.u_mean, "hy-mean-un");
  mark(h.mean, "hy-mean-ev");
  const ticks = 6;
  for (let k = 0; k <= ticks; k++) {
    const x = lo + ((hi - lo) * k) / ticks;
    s.append(svgEl("text", { x: X(x), y: H - 6, "text-anchor": "middle", class: "hy-ax" }, `${num(x, 1)}%`));
  }
  return s;
}

function horizonsTable(d: any): HTMLElement {
  type R = any;
  const alpha = d.bonferroni_alpha;
  const cols: Col<R>[] = [
    { key: "h", label: t("Pregões", "Sessions"), num: true },
    { key: "n", label: t("Eventos", "Events"), num: true },
    { key: "mean", label: t("Média", "Mean"), num: true, fmt: (x) => sp(x), cls: (x) => signClass(x) },
    { key: "median", label: t("Mediana", "Median"), num: true, fmt: (x) => sp(x), cls: (x) => signClass(x) },
    { key: "hit", label: t("Acerto", "Hit"), num: true, fmt: (x) => pct(x, 0) },
    { key: "u_mean", label: t("Incond.", "Uncond."), num: true, fmt: (x) => sp(x), headTitle: t("Média de todos os dias avaliáveis", "Mean of every evaluable day") },
    { key: "u_hit", label: t("Acerto inc.", "Unc. hit"), num: true, fmt: (x) => pct(x, 0) },
    { key: "excess", label: t("Excesso", "Excess"), num: true, fmt: (x) => sp(x), cls: (x) => signClass(x) },
    { key: "t", label: "t", num: true, fmt: (x) => (x == null ? "—" : num(x, 2)) },
    { key: "p", label: "p", num: true, fmt: (x) => pv(x), cls: (x) => pcls(x) },
    { key: "welch_p", label: "Welch p", num: true, fmt: (x) => pv(x), cls: (x) => pcls(x) },
    { key: "boot_p", label: t("Boot. p", "Boot. p"), num: true, fmt: (x) => pv(x), cls: (x) => pcls(x) },
    { key: "d", label: "d", num: true, fmt: (x) => (x == null ? "—" : num(x, 2)), headTitle: "Cohen's d" },
    { key: "bonferroni", label: "Bonf.", fmt: (x) => (x ? "✓" : ""), cls: (x) => (x ? "hy-sig" : ""), headTitle: t(`Welch p < ${num(alpha * 100, 2)}%`, `Welch p < ${num(alpha * 100, 2)}%`) },
  ];
  return el("section", { class: "card hy-card" }, el("div", { class: "card-h hy-h" }, t("Por horizonte", "By horizon")), table(d.horizons, cols));
}

function splitTable(d: any): HTMLElement {
  const rows = d.horizons.flatMap((h: any) => [
    { h: h.h, part: t("dentro", "in"), ...h.split.is },
    { h: h.h, part: t("fora", "out"), ...h.split.oos }]);
  const cols: Col<any>[] = [
    { key: "h", label: t("Pregões", "Sessions"), num: true },
    { key: "part", label: t("Amostra", "Sample") },
    { key: "n", label: t("Eventos", "Events"), num: true },
    { key: "mean", label: t("Média", "Mean"), num: true, fmt: (x) => sp(x), cls: (x) => signClass(x) },
    { key: "median", label: t("Mediana", "Median"), num: true, fmt: (x) => sp(x), cls: (x) => signClass(x) },
    { key: "hit", label: t("Acerto", "Hit"), num: true, fmt: (x) => pct(x, 0) },
    { key: "u_mean", label: t("Incond.", "Uncond."), num: true, fmt: (x) => sp(x) },
    { key: "excess", label: t("Excesso", "Excess"), num: true, fmt: (x) => sp(x), cls: (x) => signClass(x) },
    { key: "p", label: "p", num: true, fmt: (x) => pv(x), cls: (x) => pcls(x) },
    { key: "welch_p", label: "Welch p", num: true, fmt: (x) => pv(x), cls: (x) => pcls(x) },
  ];
  return el("section", { class: "card hy-card" }, el("div", { class: "card-h hy-h" }, t(`Dentro × fora da amostra (corte em ${date(d.split_date)})`, `In- vs out-of-sample (split at ${date(d.split_date)})`)),
    table(rows, cols, { rowClass: (r) => (r.part === t("fora", "out") ? "hy-oos" : "") }));
}

function condCell(c: any, x: any): string {
  if (x == null) return "—";
  if (c.type === "vol") return t(...((VOL.find((s) => s[0] === x) ?? [x, x, x]).slice(1) as [string, string]));
  if (c.type === "regime") return t(...((REG.find((s) => s[0] === x) ?? [x, x, x]).slice(1) as [string, string]));
  if (c.type === "dow") return t(...((DOW.find((s) => s[0] === x) ?? [x, String(x), String(x)]).slice(1) as [string, string]));
  if (c.type === "month") return t(...((MONTHS.find((s) => s[0] === x) ?? [x, String(x), String(x)]).slice(1) as [string, string]));
  if (c.type === "rsi") return num(x, 1);
  if (c.type === "ma") return `${x > 0 ? "+" : ""}${num(x, 1)}%`;
  return `${x > 0 ? "+" : ""}${num(x, 2)}%`;
}

function eventsCard(d: any): HTMLElement {
  const conds: any[] = d.spec.conditions;
  const short: string[] = conds.map((c: any) => `${(c.ticker || "")}${c.ticker ? " " : ""}${c.type.toUpperCase()}${c.n ? c.n : ""}`);
  const rows = d.events.slice().reverse().map((e: any) => {
    const r: any = { date: e.date, close: e.close };
    conds.forEach((_, k) => (r[`c${k}`] = e.values[k]));
    d.horizons.forEach((h: any, k: number) => { r[`f${h.h}`] = e.fwd[k]; r[`u${h.h}`] = e.used[k]; });
    return r;
  });
  const cols: Col<any>[] = [
    { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
    { key: "close", label: t("Fech. aj.", "Adj. close"), num: true, fmt: (x) => num(x, 2) },
    ...conds.map((c, k) => ({ key: `c${k}`, label: short[k], num: !["vol", "regime", "dow", "month"].includes(c.type), fmt: (x: any) => condCell(c, x) })),
    ...d.horizons.map((h: any) => ({ key: `f${h.h}`, label: `+${h.h}${t("p", "s")}`, num: true, fmt: (x: any, r: any) => el("span", { class: r[`u${h.h}`] ? "" : "hy-unused" }, sp(x)),
      cls: (x: any) => signClass(x), headTitle: t("Retorno futuro; esmaecido = fora da amostra sem sobreposição", "Forward return; dimmed = left out by the non-overlap rule") })),
  ];
  return el("section", { class: "card hy-card" }, el("div", { class: "card-h hy-h" }, t(`Eventos (${d.events_total} dias de sinal)`, `Events (${d.events_total} signal days)`),
    d.events_truncated ? el("span", { class: "hy-hint" }, t(` · últimos ${d.events.length}`, ` · last ${d.events.length}`)) : null),
    el("div", { class: "hy-events" }, table(rows, cols, { sortable: true })));
}

function eventsExport(d: any) {
  const conds: any[] = d.spec.conditions;
  const rows = d.events.map((e: any) => {
    const r: any = { date: e.date, close: e.close };
    conds.forEach((_, k) => (r[`c${k}`] = e.values[k]));
    d.horizons.forEach((h: any, k: number) => { r[`f${h.h}`] = e.fwd[k]; r[`u${h.h}`] = e.used[k] ? 1 : 0; });
    return r;
  });
  const cols: Col<any>[] = [{ key: "date", label: "date" }, { key: "close", label: "adj_close" },
    ...conds.map((c, k) => ({ key: `c${k}`, label: `cond${k + 1}_${c.type}` })),
    ...d.horizons.flatMap((h: any) => [{ key: `f${h.h}`, label: `fwd_${h.h}_pct` }, { key: `u${h.h}`, label: `used_${h.h}` }])];
  return tableExport(`${d.spec.subject}_HYPO`, rows, cols);
}

function caveats(d: any): HTMLElement {
  return el("section", { class: "card hy-card hy-cav" }, el("div", { class: "card-h hy-h" }, t("Cuidados", "Caveats")),
    el("ul", {}, ...d.caveats.map((c: any) => el("li", {}, t(c.pt, c.en)))));
}
