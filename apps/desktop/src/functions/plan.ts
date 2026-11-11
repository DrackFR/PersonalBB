// PLAN: goals and retirement planning — Monte Carlo of a plan (worker plan.py, /api/plan/*): initial wealth (typed or
// the LEDGER portfolio), monthly contributions growing in real terms, a real income from retirement, a real wealth
// target; returns from the LEDGER portfolio's own months, an asset mix (CDI / IBOV / IMA-B / USD / any id) or typed
// mean/vol; inflation from Focus, IPCA history or a typed rate. Screen: toolbar (96 Saved plans, 97 Actions), two lines
// of fields, tabs 1) Projection (fan chart + success gauge + percentiles), 2) Sensitivity (contribution × return,
// sequence risk), 3) Assumptions; sub-tabs 11) Real / 12) Nominal. "PLAN <name>" opens a saved plan. Results in the
// layout of reference 3: KPI cards, then chart / table cards (plan.css, portfolio.ts helpers).
import { api, post } from "../api";
import { register } from "../command";
import { big, num, pct, t } from "../format";
import type { MenuItem } from "../menus";
import { head, kvRow, menuAct, numberKeys, pickField, redBar, subsRow, tabsRow } from "../screen";
import { load, save } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, toast } from "../ui";
import { card, kpiCard } from "./portfolio";
import "./plan.css";

/** A results card (was a .scr-box section): caps title, then its rows. */
const box = (title: string, ...rows: (HTMLElement | SVGElement | null | false)[]) => card(title, null, ...rows);
/** The summary line as KPI cards: [label, value, class]. */
const kvStrip = (pairs: ([string, string, string?] | null | false | undefined | 0)[]) =>
  el("div", { class: "kpis sm pl-kpis" }, ...pairs.filter(Boolean).map((p) => { const [k, val, c] = p as [string, string, string?]; return kpiCard(k, val, null, c ?? ""); }));

const SVG = "http://www.w3.org/2000/svg";
type Model = "LEDGER" | "MIX" | "PARAM";
type Infl = "FOCUS" | "IPCA" | "FIXED";
interface Params {
  model: Model; mix: string; mu: string; vol: string; infl: Infl; infl_rate: string; wealth_src: "TYPED" | "LEDGER";
  wealth: string; contrib: string; cgrowth: string; age: string; retire_age: string; end_age: string; income: string;
  target: string; since: string; block: string; paths: string; seed: string;
}
const DEFAULTS: Params = {
  model: "MIX", mix: "CDI:50 IBOV:35 USD:15", mu: "4", vol: "10", infl: "FOCUS", infl_rate: "4", wealth_src: "TYPED",
  wealth: "100000", contrib: "2000", cgrowth: "0", age: "35", retire_age: "65", end_age: "95", income: "10000", target: "",
  since: "2003", block: "12", paths: "2000", seed: "1",
};
const LAST = "pbb.plan.last";
const MODELS: [Model, string, string][] = [
  ["MIX", "Mix de ativos (histórico)", "Asset mix (history)"],
  ["LEDGER", "Carteira do LEDGER (histórico)", "LEDGER portfolio (history)"],
  ["PARAM", "Retorno e vol. informados", "Typed return and vol"],
];
const INFLS: [Infl, string, string][] = [
  ["FOCUS", "Focus (mediana IPCA por ano)", "Focus (median IPCA by year)"],
  ["IPCA", "IPCA histórico (mesmos meses)", "Historical IPCA (same months)"],
  ["FIXED", "Taxa fixa", "Fixed rate"],
];
const PATHS = ["500", "1000", "2000", "5000", "10000"];
const MIX_PRESETS: [string, string, string][] = [
  ["CDI:100", "100% CDI", "100% CDI"],
  ["CDI:75 IBOV:20 USD:5", "Conservador", "Conservative"],
  ["CDI:50 IBOV:35 USD:15", "Moderado", "Balanced"],
  ["CDI:40 IBOV:40 IMAB:20", "Moderado c/ IMA-B (amostra curta)", "Balanced with IMA-B (short sample)"],
  ["CDI:25 IBOV:55 USD:20", "Arrojado", "Aggressive"],
  ["IBOV:100", "100% Ibovespa", "100% Ibovespa"],
];

/** "1.234.567,89", "250k", "1,5M", "2 000" → "1234567.89" (the worker takes plain numbers). */
export function moneyText(s: string): string {
  let x = s.trim().toLowerCase().replace(/\s|r\$/g, "");
  let mult = 1;
  const suf = /(mi|mm|m|k|mil)$/.exec(x);
  if (suf) { mult = suf[1] === "k" || suf[1] === "mil" ? 1e3 : 1e6; x = x.slice(0, -suf[1].length); }
  if (x.includes(",") && x.includes(".")) x = x.replace(/\./g, "").replace(",", ".");
  else if (/^\d{1,3}(\.\d{3})+$/.test(x)) x = x.replace(/\./g, "");
  else x = x.replace(",", ".");
  const n = Number(x);
  return x === "" ? "" : Number.isFinite(n) ? String(n * mult) : s;
}
const money = (x: number | null | undefined) => (x == null ? "—" : `R$ ${big(x)}`);
const pc = (x: number | null | undefined, d = 1) => (x == null ? "—" : pct(x, d));
const cls = (p: number | null | undefined) => (p == null ? "" : p >= 0.8 ? "up" : p >= 0.5 ? "pl-mid" : "down");

function svg(tag: string, attrs: Record<string, string | number>, text?: string) {
  const e = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  if (text != null) e.textContent = text;
  return e;
}

function niceStep(span: number, n = 5) {
  const raw = span / n, p = 10 ** Math.floor(Math.log10(raw || 1)), f = raw / p;
  return (f < 1.5 ? 1 : f < 3 ? 2 : f < 7 ? 5 : 10) * p;
}

/** Percentile fan: p5–p95 and p25–p75 bands, the median, retirement and (real view) the target line. */
function fanChart(r: any, nominal: boolean, target: number): SVGSVGElement {
  const fan = nominal ? r.fan_nominal : r.fan_real;
  const n = r.years.length, W = 760, H = 290, L = 64, R = 12, T = 10, B = 24;
  const top = Math.max(1, ...fan.p95.filter((x: number | null) => x != null), !nominal && target > 0 ? target : 0) * 1.04;
  const X = (i: number) => L + (i / Math.max(1, n - 1)) * (W - L - R);
  const Y = (v: number) => T + (1 - Math.max(0, v) / top) * (H - T - B);
  const s = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "pl-fan", role: "img",
    "aria-label": t("Distribuição do patrimônio por ano", "Wealth distribution by year") }) as SVGSVGElement;
  const step = niceStep(top);
  for (let v = 0; v <= top; v += step) {
    s.append(svg("line", { x1: L, x2: W - R, y1: Y(v), y2: Y(v), class: "pl-grid" }));
    s.append(svg("text", { x: L - 5, y: Y(v) + 4, class: "pl-tick", "text-anchor": "end" }, big(v, v && v < 1e6 ? 0 : 1)));
  }
  const every = n > 40 ? 10 : n > 16 ? 5 : n > 8 ? 2 : 1;
  for (let i = 0; i < n; i += every) {
    s.append(svg("text", { x: X(i), y: H - 7, class: "pl-tick", "text-anchor": "middle" },
      r.ages ? String(Math.round(r.ages[i])) : `${i}${t("a", "y")}`));
  }
  const band = (lo: (number | null)[], hi: (number | null)[], c: string) => {
    const up = hi.map((v, i) => `${X(i)},${Y(v ?? 0)}`), dn = lo.map((v, i) => `${X(i)},${Y(v ?? 0)}`).reverse();
    s.append(svg("polygon", { points: [...up, ...dn].join(" "), class: c }));
  };
  band(fan.p5, fan.p95, "pl-b1");
  band(fan.p25, fan.p75, "pl-b2");
  const ry = r.retire_month / 12;
  if (ry > 0 && ry < n - 1) {
    s.append(svg("line", { x1: X(ry), x2: X(ry), y1: T, y2: H - B, class: "pl-ret" }));
    s.append(svg("text", { x: X(ry) + 4, y: T + 11, class: "pl-tag" }, t("aposentadoria", "retirement")));
  }
  if (!nominal && target > 0) {
    s.append(svg("line", { x1: L, x2: W - R, y1: Y(target), y2: Y(target), class: "pl-tgt" }));
    s.append(svg("text", { x: W - R - 4, y: Y(target) - 4, class: "pl-tag pl-tgt-t", "text-anchor": "end" }, t("meta", "target")));
  }
  s.append(svg("polyline", { points: fan.p50.map((v: number, i: number) => `${X(i)},${Y(v ?? 0)}`).join(" "), class: "pl-med" }));
  // hover: one invisible column per year with the five percentiles
  const cw = (W - L - R) / Math.max(1, n - 1);
  for (let i = 0; i < n; i++) {
    const g = svg("rect", { x: X(i) - cw / 2, y: T, width: cw, height: H - T - B, class: "pl-hit" });
    const lab = r.ages ? `${t("idade", "age")} ${Math.round(r.ages[i])}` : `${t("ano", "year")} ${i}`;
    g.append(svg("title", {}, `${lab}\np95 ${money(fan.p95[i])}\np75 ${money(fan.p75[i])}\np50 ${money(fan.p50[i])}\n` +
      `p25 ${money(fan.p25[i])}\np5 ${money(fan.p5[i])}`));
    s.append(g);
  }
  return s;
}

/** Semicircle gauge of the probability of success. */
function gauge(p: number | null): SVGSVGElement {
  const s = svg("svg", { viewBox: "0 0 160 96", class: "pl-gauge", role: "img",
    "aria-label": `${t("Probabilidade de sucesso", "Probability of success")} ${p == null ? "—" : pct(p, 0)}` }) as SVGSVGElement;
  const cx = 80, cy = 84, r = 66;
  const pt = (a: number) => `${cx + r * Math.cos(a)} ${cy - r * Math.sin(a)}`;
  s.append(svg("path", { d: `M ${pt(Math.PI)} A ${r} ${r} 0 0 1 ${pt(0)}`, class: "pl-g-bg" }));
  if (p != null && p > 0) {
    const a = Math.PI * (1 - Math.min(1, p));
    s.append(svg("path", { d: `M ${pt(Math.PI)} A ${r} ${r} 0 0 1 ${pt(a)}`, class: `pl-g-v ${cls(p)}` }));
  }
  for (const m of [0.5, 0.8]) {
    const a = Math.PI * (1 - m);
    s.append(svg("line", { x1: cx + (r - 9) * Math.cos(a), y1: cy - (r - 9) * Math.sin(a), x2: cx + (r + 9) * Math.cos(a),
      y2: cy - (r + 9) * Math.sin(a), class: "pl-g-mk" }));
  }
  s.append(svg("text", { x: cx, y: cy - 14, class: `pl-g-n ${cls(p)}`, "text-anchor": "middle" }, p == null ? "—" : pct(p, 0)));
  s.append(svg("text", { x: cx, y: cy + 4, class: "pl-g-l", "text-anchor": "middle" }, t("sucesso", "success")));
  return s;
}

register({
  name: "PLAN",
  title: ["Planejamento financeiro e aposentadoria", "Financial goals and retirement planning"],
  aliases: ["RETIRE", "GOAL"],
  usage: "PLAN [<nome do plano salvo>]",
  examples: ["PLAN"],
  help: [
    "Simulação de Monte Carlo de um plano, em reais de hoje (real) e nominais: patrimônio inicial (digitado ou o valor da carteira no LEDGER), aporte mensal até a aposentadoria (com crescimento real opcional), renda mensal real a partir da aposentadoria até a idade final, e uma meta de patrimônio real. Retornos: 1) Mix de ativos — CDI (SGS 12), Ibovespa (retorno total), IMA-B (proxy: ETF IMAB11 — histórico curto, encurta a amostra inteira), dólar (PTAX) ou qualquer ativo (ex.: CDI:40 IBOV:40 IVVB11:20), rebalanceado todo mês; 2) a própria carteira do LEDGER (TWR mensal do PERF); 3) retorno real e volatilidade informados (lognormal). Os modelos históricos sorteiam blocos de 12 meses consecutivos (retorno e IPCA do mesmo mês juntos). Inflação (só para a visão nominal): Focus (mediana do IPCA de cada ano, o último ano repetido), IPCA histórico ou taxa fixa. Resultados: leque de percentis 5/25/50/75/95, probabilidade de sucesso (meta atingida e renda sem esgotar o patrimônio), taxa de retirada segura (retirada real constante, em % a.a. do patrimônio na aposentadoria, que dura até o fim em 50/90/95% das trajetórias), renda sustentável, aporte necessário para 80% e 90% de sucesso, anos até a meta, risco de sequência de retornos (quartis dos 5 primeiros anos de aposentadoria) e sensibilidade aporte × retorno. Mesma semente, mesmo resultado. NÃO modela impostos (IR sobre ganhos e retiradas, come-cotas, PGBL/VGBL), INSS, longevidade além da idade final nem mudanças de plano. O passado não garante o futuro. Campos aceitam 250k, 1,5M, 1.000.000. Teclas: 1–3 abas, 11/12 real/nominal, 96 planos salvos, 97 ações, Enter calcula.",
    "Monte Carlo simulation of a plan, in today's money (real) and nominal terms: initial wealth (typed or the LEDGER portfolio's value), a monthly contribution until retirement (optional real growth), a real monthly income from retirement to the end age, and a real wealth target. Returns: 1) Asset mix — CDI (SGS 12), Ibovespa (total return), IMA-B (proxy: the IMAB11 ETF — short history, shortens the whole sample), US dollar (PTAX) or any security (e.g. CDI:40 IBOV:40 IVVB11:20), rebalanced monthly; 2) the LEDGER portfolio itself (PERF's monthly TWR); 3) a typed real return and volatility (lognormal). Historical models draw blocks of 12 consecutive months (return and IPCA of the same month together). Inflation (nominal view only): Focus (median IPCA per year, last year carried forward), historical IPCA or a fixed rate. Results: 5/25/50/75/95 percentile fan, probability of success (target reached and income never exhausting wealth), safe withdrawal rate (the constant real withdrawal, as % a year of wealth at retirement, that lasts to the end in 50/90/95% of paths), sustainable income, the contribution needed for 80% and 90% success, years to target, sequence-of-returns risk (quartiles of the first 5 years of retirement) and a contribution × return sensitivity. Same seed, same result. Does NOT model taxes (income tax on gains and withdrawals, come-cotas, PGBL/VGBL), social security, longevity beyond the end age or changes of plan. The past is no guarantee. Fields accept 250k, 1.5M, 1,000,000. Keys: 1–3 tabs, 11/12 real/nominal, 96 saved plans, 97 actions, Enter computes.",
  ],
  async render(v: View) {
    const p: Params = { ...DEFAULTS, ...load<Partial<Params>>(LAST, {}) };
    let name = "";
    let baseVersion: number | null = null;
    let res: any = null;
    let tab = 0;
    let nominal = false;
    let saved: { name: string; version: number; versions: number; summary: any; params: Params; created_at: string }[] = [];

    const refreshSaved = async () => {
      try { saved = (await api(`/api/plan/saved`, { signal: v.signal })).plans ?? []; } catch { saved = []; }
    };

    // ---- fields
    const inputs: Partial<Record<keyof Params, HTMLInputElement>> = {};
    const isMoney = new Set<keyof Params>(["wealth", "contrib", "income", "target"]);
    const field = (k: keyof Params, w: number, title?: string, ph = "") => {
      if (inputs[k]) return inputs[k]!;
      const i = el("input", { class: "field sm pl-in", value: p[k], style: { width: `${w}px` }, title, placeholder: ph, spellcheck: "false" }) as HTMLInputElement;
      i.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); compute(); } });
      i.addEventListener("change", () => { (p as any)[k] = isMoney.has(k) ? moneyText(i.value) : i.value.trim(); if (isMoney.has(k)) i.value = p[k]; });
      inputs[k] = i;
      return i;
    };
    const nameIn = el("input", { class: "field sm pl-in pl-name", value: name, placeholder: t("nome do plano", "plan name"), spellcheck: "false" }) as HTMLInputElement;
    nameIn.addEventListener("change", () => { name = nameIn.value.trim(); });
    const lbl = (pt: string, en: string, title?: string) => el("label", { class: "fa-lbl", title }, t(pt, en));
    const repaintFields = () => {
      for (const [k, i] of Object.entries(inputs)) i!.value = p[k as keyof Params];
      nameIn.value = name;
      fields.replaceChildren(...lines());
    };
    const setP = (patch: Partial<Params>) => { Object.assign(p, patch); repaintFields(); };
    const lines = () => [
      el("div", { class: "fa-line pl-line" },
        lbl("Patrimônio", "Wealth", t("Patrimônio inicial em R$ (ou o valor da carteira no LEDGER)", "Initial wealth in BRL (or the LEDGER portfolio value)")),
        pickField(p.wealth_src === "LEDGER" ? "LEDGER" : t("Digitado", "Typed"), () => [
          { label: t("Digitado", "Typed"), checked: p.wealth_src === "TYPED", run: () => setP({ wealth_src: "TYPED" }) },
          { label: t("Valor da carteira no LEDGER", "LEDGER portfolio value"), checked: p.wealth_src === "LEDGER", run: () => setP({ wealth_src: "LEDGER" }) },
        ], "pl-pick"),
        p.wealth_src === "TYPED" ? inputs.wealth ?? field("wealth", 92) : null,
        lbl("Aporte/mês", "Contrib./mo", t("Aporte mensal em R$ de hoje até a aposentadoria", "Monthly contribution in today's BRL until retirement")), inputs.contrib ?? field("contrib", 72),
        lbl("Cresc. real", "Real growth", t("Crescimento real do aporte, % a.a.", "Real growth of the contribution, % a year")), inputs.cgrowth ?? field("cgrowth", 34),
        lbl("Idade", "Age"), inputs.age ?? field("age", 30),
        lbl("Aposenta", "Retire at"), inputs.retire_age ?? field("retire_age", 30),
        lbl("Até", "Until", t("Idade final do horizonte", "End age of the horizon")), inputs.end_age ?? field("end_age", 30),
        lbl("Renda/mês", "Income/mo", t("Renda mensal real (R$ de hoje) a partir da aposentadoria; 0 = sem retiradas", "Real monthly income (today's BRL) from retirement; 0 = no withdrawals")), inputs.income ?? field("income", 72),
        lbl("Meta", "Target", t("Patrimônio real (R$ de hoje) desejado na aposentadoria; vazio = sem meta", "Real wealth (today's BRL) wanted at retirement; empty = none")), inputs.target ?? field("target", 92, undefined, t("opcional", "optional"))),
      el("div", { class: "fa-line pl-line" },
        lbl("Retorno", "Returns"),
        pickField(t(...(MODELS.find((m) => m[0] === p.model)!.slice(1) as [string, string])), () => MODELS.map(([id, pt, en]) =>
          ({ label: t(pt, en), checked: p.model === id, run: () => setP({ model: id }) })), "pl-pick"),
        p.model === "MIX" ? [
          inputs.mix ?? field("mix", 210, t("Pesos em %: CDI, IBOV, IMAB, USD ou qualquer ativo (IVVB11:20)", "Weights in %: CDI, IBOV, IMAB, USD or any security (IVVB11:20)")),
          pickField("", () => MIX_PRESETS.map(([m, pt, en]) => ({ label: `${t(pt, en)} — ${m}`, checked: p.mix === m, run: () => setP({ mix: m }) })), "pl-preset"),
        ] : null,
        p.model === "PARAM" ? [lbl("Real a.a.", "Real p.a."), inputs.mu ?? field("mu", 34), lbl("Vol a.a.", "Vol p.a."), inputs.vol ?? field("vol", 34)] : null,
        p.model !== "PARAM" ? [lbl("Desde", "Since", t("Primeiro ano da amostra histórica", "First year of the historical sample")), inputs.since ?? field("since", 40),
          lbl("Bloco", "Block", t("Meses consecutivos por sorteio", "Consecutive months per draw")), inputs.block ?? field("block", 26)] : null,
        lbl("Inflação", "Inflation"),
        pickField(t(...(INFLS.find((m) => m[0] === p.infl)!.slice(1) as [string, string])), () => INFLS.map(([id, pt, en]) =>
          ({ label: t(pt, en), checked: p.infl === id, run: () => setP({ infl: id }) })), "pl-pick"),
        p.infl === "FIXED" ? inputs.infl_rate ?? field("infl_rate", 34, t("% a.a.", "% a year")) : null,
        lbl("Trajetórias", "Paths"),
        pickField(p.paths, () => PATHS.map((n) => ({ label: n, checked: p.paths === n, run: () => setP({ paths: n }) })), "pl-pick"),
        lbl("Semente", "Seed"), inputs.seed ?? field("seed", 34),
        el("span", { class: "fa-gap" }),
        nameIn,
        el("button", { class: "btn sm primary pl-go", onclick: () => compute(), title: t("Calcular (Enter)", "Compute (Enter)") }, t("Calcular", "Compute"))),
    ];
    const fields = el("div", { class: "pl-fields" }, ...lines());

    // ---- bar, tabs
    const savedItems = (): MenuItem[] => saved.length
      ? saved.map((s) => ({ label: `${s.name}  ·  v${s.version}${s.summary?.success != null ? `  ·  ${pct(s.summary.success, 0)}` : ""}`,
          checked: s.name === name, run: () => openSaved(s.name) }))
      : [{ label: t("Nenhum plano salvo", "No saved plans"), disabled: true, run: () => {} }];
    const actions = (): MenuItem[] => [
      { label: t("Calcular", "Compute"), run: () => compute() },
      { label: t("Salvar plano (campo Nome)", "Save plan (Name field)"), run: () => doSave() },
      { label: t("Apagar plano salvo", "Delete saved plan"), disabled: !saved.some((s) => s.name === name), run: () => doDelete() },
      { label: t("Restaurar padrões", "Reset to defaults"), sep: true, run: () => { name = ""; baseVersion = null; setP({ ...DEFAULTS }); } },
      { label: t("Carteira (LEDGER)", "Portfolio (LEDGER)"), sep: true, run: () => v.run("LEDGER") },
      { label: t("Desempenho (PERF)", "Performance (PERF)"), run: () => v.run("PERF") },
      { label: t("Expectativas Focus (FOCUS)", "Focus expectations (FOCUS)"), run: () => v.run("FOCUS") },
    ];
    const acts = [menuAct(96, t("Planos salvos", "Saved plans"), savedItems), menuAct(97, t("Ações", "Actions"), actions)];
    const TABS: [string, string][] = [["Projeção", "Projection"], ["Sensibilidade", "Sensitivity"], ["Premissas", "Assumptions"]];
    const tabsHost = el("div");
    const subsHost = el("div");
    const paintTabs = () => {
      tabsHost.replaceChildren(tabsRow(TABS.map(([pt, en], i) => ({ n: i + 1, label: t(pt, en), on: tab === i, run: () => { tab = i; paintTabs(); paint(); } }))));
      subsHost.replaceChildren(subsRow([
        { n: 11, label: t("Real (R$ de hoje)", "Real (today's BRL)"), on: !nominal, run: () => { nominal = false; paintTabs(); paint(); } },
        { n: 12, label: t("Nominal", "Nominal"), on: nominal, run: () => { nominal = true; paintTabs(); paint(); } },
      ]));
    };
    paintTabs();
    numberKeys(v, (n) => {
      if (n >= 1 && n <= 3) { tab = n - 1; paintTabs(); paint(); return true; }
      if (n === 11 || n === 12) { nominal = n === 12; paintTabs(); paint(); return true; }
      if (n === 96 || n === 97) { acts[n - 96].click(); return true; }
      return false;
    });
    v.tool.replaceChildren(head(redBar({ acts, right: [t("Planejamento · Monte Carlo", "Planning · Monte Carlo")] }), fields, tabsHost, subsHost));

    // ---- results
    const params = () => {
      for (const [k, i] of Object.entries(inputs)) (p as any)[k] = isMoney.has(k as keyof Params) ? moneyText(i!.value) : i!.value.trim();
      const body: Record<string, unknown> = { ...p, mix: p.mix.replace(/\s+/g, ",") };
      if (p.wealth_src === "LEDGER") delete body.wealth;
      return body;
    };
    async function compute() {
      const body = params();
      save(LAST, p);
      loading(v, t("Monte Carlo · BCB · Focus", "Monte Carlo · BCB · Focus"));
      try {
        res = await post("/api/plan/run", body, {}, { signal: v.signal, timeoutMs: 180_000 });
        paint();
        v.subtitle(name || "");
        v.status({ source: t("Monte Carlo local · BCB SGS 433/12 · Focus · LEDGER", "Local Monte Carlo · BCB SGS 433/12 · Focus · LEDGER"),
          base: `${res.paths} ${t("trajetórias", "paths")} · ${t("semente", "seed")} ${p.seed} · ${res.model.label}`, badge: "fresh", badgeText: t("calculado", "computed") });
        v.setExport(() => ({ name: `plan_${(name || "plano").replace(/\W+/g, "_")}`,
          header: [t("Ano", "Year"), t("Idade", "Age"), ...[5, 25, 50, 75, 95].map((q) => `real p${q}`), ...[5, 25, 50, 75, 95].map((q) => `nominal p${q}`)],
          rows: res.years.map((y: number, i: number) => [y, res.ages?.[i] ?? null, ...[5, 25, 50, 75, 95].map((q) => res.fan_real[`p${q}`][i]),
            ...[5, 25, 50, 75, 95].map((q) => res.fan_nominal[`p${q}`][i])]) }));
      } catch (e) {
        showError(v, e);
      }
    }
    const summary = () => res ? { success: res.success, p50_retire: res.at_retirement?.p50, swr90: res.swr?.p90, req90: res.required_contribution?.p90 } : undefined;
    async function doSave() {
      name = nameIn.value.trim();
      if (!name) { toast(t("Preencha o nome do plano (campo à direita)", "Fill in the plan name (field on the right)")); nameIn.focus(); return; }
      try {
        const body = params();
        const r = await post("/api/plan/save", { name, params: body, summary: summary(), base_version: saved.some((s) => s.name === name) ? baseVersion : undefined });
        baseVersion = r.version;
        toast(t(`Plano "${name}" salvo (versão ${r.version})`, `Plan "${name}" saved (version ${r.version})`));
        await refreshSaved();
        v.subtitle(name);
      } catch (e) {
        toast(String((e as Error)?.message ?? e), 6000);
      }
    }
    async function doDelete() {
      if (!name || !confirm(t(`Apagar o plano "${name}" e todas as versões?`, `Delete plan "${name}" and all its versions?`))) return;
      try {
        await post("/api/plan/delete", { name });
        toast(t(`Plano "${name}" apagado`, `Plan "${name}" deleted`));
        name = ""; baseVersion = null; nameIn.value = "";
        await refreshSaved();
      } catch (e) {
        toast(String((e as Error)?.message ?? e), 6000);
      }
    }
    async function openSaved(n: string) {
      try {
        const d = (await api(`/api/plan/saved?name=${encodeURIComponent(n)}`, { signal: v.signal })).plan;
        name = d.name; baseVersion = d.version;
        const pp = d.payload as Partial<Params>;
        setP({ ...DEFAULTS, ...Object.fromEntries(Object.entries(pp).map(([k, x]) => [k, x == null ? "" : typeof x === "string" ? x : String(x)])) } as Params);
        if (typeof pp.mix !== "string") p.mix = DEFAULTS.mix;
        await compute();
      } catch (e) {
        showError(v, e);
      }
    }

    function paint() {
      if (!res) return;
      const r = res;
      const target = Number(p.target) || 0;
      const income = Number(p.income) || 0;
      const atR = r.at_retirement;
      const retireAge = r.ages ? r.ages[0] + r.retire_month / 12 : null;
      const strip = kvStrip([
        [t("Sucesso", "Success"), pc(r.success, 0), cls(r.success)],
        target > 0 && [t("P(meta)", "P(target)"), pc(r.success_wealth, 0), cls(r.success_wealth)],
        r.success_income != null && [t("P(renda)", "P(income)"), pc(r.success_income, 0), cls(r.success_income)],
        [t("Mediana na aposent.", "Median at retirement"), money(nominal ? r.at_retirement_nominal_p50 : atR.p50)],
        r.swr && [t("Retirada segura 90%", "Safe withdrawal 90%"), `${pc(r.swr.p90, 2)} a.a.`],
        r.income_sustainable && [t("Renda sustentável 90%", "Sustainable income 90%"), `${money(r.income_sustainable.p90)}/${t("mês", "mo")}`],
        r.required_contribution.p90 != null && [t("Aporte p/ 90%", "Contrib. for 90%"), money(r.required_contribution.p90)],
      ]);
      if (tab === 0) {
        const res2 = box(t("Resultados", "Results"),
          el("div", { class: "pl-gwrap" }, gauge(r.success)),
          kvRow(t("P(meta de patrimônio)", "P(wealth target)"), pc(r.success_wealth, 0)),
          kvRow(t("P(renda até o fim)", "P(income to the end)"), pc(r.success_income, 0)),
          kvRow(t("Esgotamento (prob.)", "Depletion (prob.)"), pc(r.ruin_prob, 0), r.ruin_month_p50 && r.ages
            ? `${t("mediana aos", "median at")} ${num(r.ages[0] + r.ruin_month_p50 / 12, 0)}` : null),
          kvRow(t("Aposentadoria p5 / p50 / p95", "Retirement p5 / p50 / p95"), `${big(atR.p5)} / ${big(atR.p50)} / ${big(atR.p95)}`, retireAge != null ? `${t("aos", "at")} ${num(retireAge, 0)}` : null),
          kvRow(t("Retirada segura 50/90/95%", "Safe withdrawal 50/90/95%"), r.swr ? `${pc(r.swr.p50, 2)} / ${pc(r.swr.p90, 2)} / ${pc(r.swr.p95, 2)}` : null,
            null, t("Retirada real constante (% a.a. do patrimônio na aposentadoria) que dura até o fim em 50/90/95% das trajetórias",
              "Constant real withdrawal (% a year of wealth at retirement) that lasts to the end in 50/90/95% of paths")),
          kvRow(t("Renda sustentável p50 / p90", "Sustainable income p50 / p90"), r.income_sustainable ? `${big(r.income_sustainable.p50)} / ${big(r.income_sustainable.p90)}` : null, t("R$/mês", "BRL/mo")),
          kvRow(t("Aporte p/ 80% / 90%", "Contrib. for 80% / 90%"), r.required_contribution.p80 != null ? `${big(r.required_contribution.p80)} / ${big(r.required_contribution.p90)}` : null, t("R$/mês", "BRL/mo")),
          kvRow(t("Anos até a meta p25/p50/p75", "Years to target p25/p50/p75"), r.years_to_target
            ? [r.years_to_target.p25, r.years_to_target.p50, r.years_to_target.p75].map((x: number | null) => (x == null ? "—" : num(x, 1))).join(" / ") : null,
            r.years_to_target ? `P ${pct(r.years_to_target.prob, 0)}` : null),
          kvRow(t("Fim do horizonte p50 (real)", "Horizon end p50 (real)"), money(r.end_real.p50)));
        const every = r.years.length > 40 ? 10 : 5;
        const idx = r.years.map((_: number, i: number) => i).filter((i: number) => i % every === 0 || i === r.years.length - 1);
        const fan = nominal ? r.fan_nominal : r.fan_real;
        const pt = el("table", { class: "grid pl-tbl" },
          el("thead", {}, el("tr", {}, el("th", {}, r.ages ? t("Idade", "Age") : t("Ano", "Year")), ...[5, 25, 50, 75, 95].map((q) => el("th", {}, `p${q}`)))),
          el("tbody", {}, ...idx.map((i: number) => el("tr", { class: i * 12 === r.retire_month ? "pl-rrow" : "" },
            el("td", {}, r.ages ? num(r.ages[i], 0) : String(i)), ...[5, 25, 50, 75, 95].map((q) => el("td", {}, big(fan[`p${q}`][i])))))));
        fill(v.body, el("div", { class: "pl-page" }, strip,
          el("div", { class: "pl-row" },
            box(nominal ? t("Patrimônio nominal — percentis 5/25/50/75/95", "Nominal wealth — percentiles 5/25/50/75/95")
              : t("Patrimônio real (R$ de hoje) — percentis 5/25/50/75/95", "Real wealth (today's BRL) — percentiles 5/25/50/75/95"), el("div", { class: "pl-fanwrap" }, fanChart(r, nominal, target))),
            res2),
          box(t("Percentis por ano", "Percentiles by year") + (nominal ? " · nominal" : ` · ${t("real", "real")}`), pt),
          r.notes?.length ? el("div", { class: "pl-note" }, r.notes.join(" · ")) : null));
      } else if (tab === 1) {
        const sv = r.sensitivity;
        const isP = sv.metric === "success";
        const tbl = el("table", { class: "grid pl-tbl pl-sens" },
          el("thead", {}, el("tr", {}, el("th", {}, t("Aporte/mês ↓  Retorno real →", "Contrib./mo ↓  Real return →")),
            ...sv.shifts.map((s: number) => el("th", {}, s === 0 ? t("base", "base") : `${s > 0 ? "+" : ""}${num(s * 100, 0)} p.p.`)))),
          el("tbody", {}, ...sv.grid.map((row: number[], i: number) => el("tr", { class: i === 2 && Number(p.contrib) > 0 ? "pl-rrow" : "" },
            el("td", {}, money(sv.contribs[i])),
            ...row.map((x) => el("td", { class: isP ? `pl-heat ${cls(x)}` : "", style: isP ? `--pl-h: ${Math.round(x * 100)}%` : undefined },
              isP ? pct(x, 0) : big(x)))))));
        const sq = r.sequence;
        fill(v.body, el("div", { class: "pl-page" }, strip,
          box(isP ? t("Probabilidade de sucesso: aporte × deslocamento do retorno real (a.a.)", "Probability of success: contribution × real-return shift (a year)")
            : t("Patrimônio real mediano na aposentadoria: aporte × retorno", "Median real wealth at retirement: contribution × return"), tbl,
            el("div", { class: "pl-note" }, t(`Mesmas ${sv.paths} trajetórias para todas as células; o deslocamento soma-se ao retorno real de todos os meses.`,
              `The same ${sv.paths} paths for every cell; the shift is added to every month's real return.`))),
          sq ? box(t("Risco de sequência de retornos", "Sequence-of-returns risk"),
            kvRow(t(`Pior quartil dos ${sq.months} primeiros meses`, `Worst quartile of the first ${sq.months} months`), pc(sq.bottom.real_return, 1), t("retorno real", "real return")),
            kvRow(t("  retirada segura mediana", "  median safe withdrawal"), pc(sq.bottom.swr_p50, 2)),
            sq.bottom.success != null ? kvRow(t("  sucesso", "  success"), pc(sq.bottom.success, 0)) : null,
            kvRow(t(`Melhor quartil dos ${sq.months} primeiros meses`, `Best quartile of the first ${sq.months} months`), pc(sq.top.real_return, 1), t("retorno real", "real return")),
            kvRow(t("  retirada segura mediana", "  median safe withdrawal"), pc(sq.top.swr_p50, 2)),
            sq.top.success != null ? kvRow(t("  sucesso", "  success"), pc(sq.top.success, 0)) : null,
            el("div", { class: "pl-note" }, t(
              "Retornos ruins logo no início das retiradas pesam mais que os mesmos retornos mais tarde: o patrimônio é vendido na baixa e não se recupera. Colchão de 1–3 anos de renda em renda fixa curta, renda flexível ou adiar a aposentadoria reduzem esse risco.",
              "Bad returns early in retirement hurt more than the same returns later: assets are sold low and do not recover. A 1–3 year income buffer in short-term fixed income, a flexible income or a later retirement reduce this risk.")))
            : el("div", { class: "pl-note" }, t("Sem fase de retiradas no horizonte: sem risco de sequência a medir.", "No withdrawal phase within the horizon: no sequence risk to measure."))));
      } else {
        const m = r.model, inf = r.inflation;
        const focus = inf.focus ? Object.entries(inf.focus).map(([y, x]) => `${y}: ${pct(x as number, 2)}`).join(" · ") : null;
        fill(v.body, el("div", { class: "pl-page" }, strip,
          el("div", { class: "pl-row" },
            box(t("Retornos", "Returns"),
              kvRow(t("Modelo", "Model"), m.label),
              m.sample ? kvRow(t("Amostra", "Sample"), `${m.sample.start} → ${m.sample.end}`, `${m.sample.months} ${t("meses", "months")}`) : null,
              kvRow(t("Retorno real a.a. (geom.)", "Real return p.a. (geom.)"), pc(m.real_return, 2)),
              kvRow(t("Volatilidade real a.a.", "Real volatility p.a."), pc(m.real_vol, 1)),
              m.nominal_return != null ? kvRow(t("Retorno nominal a.a.", "Nominal return p.a."), pc(m.nominal_return, 2)) : null,
              m.ipca != null ? kvRow(t("IPCA a.a. na amostra", "IPCA p.a. in sample"), pc(m.ipca, 2)) : null,
              m.worst_12m_real != null ? kvRow(t("Pior 12 meses (real)", "Worst 12 months (real)"), pc(m.worst_12m_real, 1)) : null,
              m.block ? kvRow(t("Bloco do sorteio", "Bootstrap block"), `${m.block} ${t("meses", "months")}`) : null),
            box(t("Inflação e plano", "Inflation and plan"),
              kvRow(t("Inflação", "Inflation"), t(...(INFLS.find((x) => x[0] === inf.kind)?.slice(1) as [string, string] ?? [inf.kind, inf.kind]))),
              focus ? kvRow("Focus", focus) : null,
              inf.rate != null ? kvRow(t("Taxa", "Rate"), pc(inf.rate, 2)) : null,
              inf.hist_mean != null ? kvRow(t("IPCA médio histórico", "Historical mean IPCA"), pc(inf.hist_mean, 2)) : null,
              kvRow(t("Patrimônio inicial", "Initial wealth"), money(r.inputs.W0), r.inputs.wealth_src === "LEDGER" ? "LEDGER" : null),
              kvRow(t("Aporte / renda", "Contribution / income"), `${money(r.inputs.contrib)} / ${money(income)}`),
              kvRow(t("Horizonte", "Horizon"), `${r.inputs.years} ${t("anos", "years")}`, `${t("aposentadoria em", "retirement in")} ${num(r.retire_month / 12, 1)} ${t("anos", "years")}`),
              kvRow(t("Índice de preços p50 na aposent. / fim", "Price index p50 at retirement / end"),
                `${num(r.price_index_p50.retire, 2)} / ${num(r.price_index_p50.end, 2)}`))),
          box(t("Avisos e limitações", "Caveats and limitations"),
            ...[...(r.notes ?? []), ...(r.caveats ?? [])].map((x: string) => el("div", { class: "pl-cav" }, `• ${x}`)))));
      }
    }

    await refreshSaved();
    const want = v.ctx.tails.join(" ").trim();
    const hit = want ? saved.find((s) => s.name.toUpperCase() === want.toUpperCase()) : undefined;
    if (want && !hit) toast(t(`Plano "${want}" não encontrado`, `Plan "${want}" not found`));
    if (hit) await openSaved(hit.name);
    else await compute();
  },
});
