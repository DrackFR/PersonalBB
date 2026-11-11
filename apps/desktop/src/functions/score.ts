// SCORE — explainable fundamental scores (worker fscores.py, GET /api/fscore/<ticker>): Piotroski F, Altman Z (variant per
// sector and market) and Beneish M for a B3 (CVM DFP) or US (SEC 10-K) company, per fiscal year over up to 10 years.
// Header strip with the latest year's three scores; tab 1 breaks one year down (every test / term with its value,
// weight, result and status; a click shows its inputs — value, fiscal year, CVM account or XBRL concept — and what is
// missing), tab 2 is the evolution (one column per year, small charts of the three scores with the zone lines), tab 3
// the statement inputs per year, tab 4 the method, the variant and why, sector caveats and limitations.
//   <TICKER> SCORE [AUTO|Z|ZP|ZPP|EMS] [5Y|10Y]
import "./score.css";
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, t } from "../format";
import type { MenuItem } from "../menus";
import { actBtn, box, boxHead, head, kvStrip, menuAct, numberKeys, pageTabs, redBar, subsRow } from "../screen";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";

// ---------------------------------------------------------------- payload types

type Pair = [pt: string, en: string];
interface Input { field: string; period: string; end: string; role: string; value: number | null; account?: string | null; origin?: string | null }
interface Missing { field: string; period: string; role: string; no_statement?: boolean }
interface Comp {
  key: string; label: Pair; formula: string; value: number | null; unit: "pct" | "dpct" | "x" | "money"; status: Status;
  missing: Missing[]; inputs: Input[]; pass?: boolean | null; coef?: number; contrib?: number | null; reason?: Pair; note?: Pair | null;
  undefined?: Pair[];
}
type Status = "ok" | "missing" | "not_applicable" | "undefined";
interface Pio { score: number | null; max: number | null; available: number; missing_tests: string[]; status: string; reason?: Pair;
  info_score?: number; info_max?: number; tests: Comp[] }
interface Alt { z: number | null; zone: Zone | null; variant: string; status: string; missing: Missing[]; missing_components?: string[];
  const?: number; components: Comp[]; reason?: Pair; mve?: { value: number | null; date: string; note?: Pair } | null }
interface Ben { m: number | null; flag: boolean | null; cutoff?: number; const?: number; status: string; missing: Missing[];
  missing_components?: string[]; components: Comp[]; reason?: Pair }
type Zone = "safe" | "grey" | "distress";
interface Year { fy: number; label: string; end: string; prior_end: string | null; restated: string[];
  filing: { doc: string; dt_refer?: string; versao?: number; available_at?: string | null; comparative?: boolean; year?: number } | null;
  piotroski: Pio; altman: Alt; beneish: Ben }
interface Stmt { end: string; label: string; fy: number; values: Record<string, number | null>; src: Record<string, string>;
  origin: Record<string, string>; restated: string[]; filing: Year["filing"] }
interface Payload {
  ticker: string; name: string | null; market: "BR" | "US"; id: string; currency: string;
  sector: { kind: string; financial: boolean; label: string | null; reason: Pair | null; caveats: Pair[]; manufacturer: boolean };
  variant: { id: string; name: string; forced: boolean; auto: string; reason: Pair; const: number; coef: Record<string, number>;
    zones: { distress: number; safe: number }; x4: string; paper: string };
  beneish_cutoff: number; years: Year[]; statements: Stmt[]; fields: Record<string, Pair>;
  method: Record<"piotroski" | "altman" | "beneish", Pair>; limitations: Pair[]; caveats: Pair[]; notes: Pair[];
  errors: Record<string, string>; source: string; as_of: string | null; computed_at: string; cached_at: string | null; stale: boolean;
  years_requested: number;
}

// ---------------------------------------------------------------- tails

const VARIANTS: [tail: string, id: string, label: string][] = [
  ["AUTO", "auto", "AUTO"], ["Z", "z", "Z (1968)"], ["ZP", "zp", "Z' (1983)"], ["ZPP", "zpp", "Z'' (1995)"], ["EMS", "ems", "Z''-EMS"]];
const YEARS = ["5Y", "10Y"];

interface Parsed { variant: string; years: string }
function parseTails(tails: string[]): Parsed {
  const tk = tails.map((x) => x.toUpperCase());
  return { variant: VARIANTS.find(([v]) => tk.includes(v))?.[0] ?? "AUTO", years: YEARS.find((y) => tk.includes(y)) ?? "10Y" };
}
const toTails = (p: Parsed) => [...(p.variant !== "AUTO" ? [p.variant] : []), ...(p.years !== "10Y" ? [p.years] : [])];

// ---------------------------------------------------------------- formatting

type N = number | null | undefined;
const pp = (x: N, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : x < 0 ? "−" : ""}${num(Math.abs(x) * 100, d)} p.p.`);
const pc = (x: N, d = 1) => (x == null ? "—" : `${num(x * 100, d)}%`);
const fx = (x: N, d = 3) => (x == null ? "—" : num(x, d));
const money = (x: N) => (x == null ? "—" : big(x, 1));
function fmtVal(c: Comp): string {
  if (c.value == null) return "—";
  return c.unit === "pct" ? pc(c.value) : c.unit === "dpct" ? pp(c.value) : c.unit === "money" ? money(c.value) : fx(c.value);
}
const ZONE: Record<Zone, Pair> = { safe: ["Segura", "Safe"], grey: ["Cinzenta", "Grey"], distress: ["Risco", "Distress"] };
const zoneCls = (z: Zone | null | undefined) => (z === "safe" ? "scr-up" : z === "distress" ? "scr-down" : "");
const KIND: Record<string, Pair> = { financial: ["Financeiro", "Financial"], utility: ["Utilidade pública", "Utility"],
  real_estate: ["Imobiliário", "Real estate"], manufacturer: ["Indústria", "Manufacturer"], other: ["Outros", "Other"] };
const tp = (p: Pair | null | undefined) => (p ? t(p[0], p[1]) : "");

function fieldName(d: Payload, f: string) {
  const p = d.fields[f];
  return p ? t(p[0], p[1]) : f;
}
function missingText(d: Payload, ms: Missing[]): string {
  return ms.map((m) => `${fieldName(d, m.field)} (${m.period}${m.no_statement ? t(", sem demonstração", ", no statement") : ""})`).join("; ");
}
function statusText(d: Payload, c: Comp): string {
  if (c.status === "not_applicable") return t("n/a", "n/a");
  if (c.status === "undefined") return t("indefinido", "undefined");
  if (c.status === "missing") return t(`ausente: ${missingText(d, c.missing)}`, `missing: ${missingText(d, c.missing)}`);
  return "";
}
function shortStatus(c: Comp): string {
  if (c.status === "missing") return t(`ausente (${c.missing.length})`, `missing (${c.missing.length})`);
  return c.status === "ok" ? "ok" : c.status === "not_applicable" ? "n/a" : t("indefinido", "undefined");
}
const pioText = (p: Pio) => (p.score == null ? "—" : `${p.score}/${p.max}`);
const pioGaps = (p: Pio) => (p.missing_tests.length ? t(` (${p.missing_tests.length} ausente${p.missing_tests.length > 1 ? "s" : ""})`,
  ` (${p.missing_tests.length} missing)`) : "");
// Colour only what the computed tests already settle: k passed is a floor and k + (9 − n) a ceiling for the full 9-test
// score, so a partial 4/4 (5 missing) stays uncoloured instead of looking like a 9/9.
const pioCls = (p: Pio) => (p.score == null || p.max == null ? "" : p.score >= 7 ? "scr-up" : p.score + (9 - p.max) <= 3 ? "scr-down" : "");

// ---------------------------------------------------------------- data

const memo = new Map<string, { at: number; d: Payload }>();
async function fetchScore(v: View, p: Parsed, refresh: boolean): Promise<Payload> {
  const q = qs({ variant: VARIANTS.find(([x]) => x === p.variant)![1], years: parseInt(p.years), refresh: refresh ? 1 : undefined });
  const key = `${v.ctx.security}|${q.replace(/&?refresh=1/, "")}`;
  const hit = memo.get(key);
  if (!refresh && hit && Date.now() - hit.at < 60_000) return hit.d;
  const d = await api<Payload>(`/api/fscore/${encodeURIComponent(v.ctx.security!)}?${q}`, { signal: v.signal, timeoutMs: 300_000 });
  memo.set(key, { at: Date.now(), d });
  return d;
}

// ---------------------------------------------------------------- header strip

function strip(d: Payload) {
  const y = d.years[0];
  if (!y) return kvStrip([[t("Sem exercícios", "No fiscal years"), "—"]]);
  const p = y.piotroski, a = y.altman, b = y.beneish;
  return kvStrip([
    [t("Exercício", "Fiscal year"), `${y.label} · ${date(y.end)}`],
    ["Piotroski", p.status === "not_applicable" ? t("n/a (financeira)", "n/a (financial)") : `${pioText(p)}${pioGaps(p)}`, pioCls(p)],
    [`Altman ${d.variant.name}`, a.status === "not_applicable" ? t("n/a (financeira)", "n/a (financial)")
      : a.z == null ? t(`sem total (${a.missing_components?.length ?? 0} termo(s) ausente(s))`, `no total (${a.missing_components?.length ?? 0} term(s) missing)`)
        : `${num(a.z, 2)} · ${tp(ZONE[a.zone!])}`, zoneCls(a.zone)],
    ["Beneish M", b.status === "not_applicable" ? t("n/a (financeira)", "n/a (financial)")
      : b.m == null ? t(`sem total (${b.missing_components?.length ?? 0} índice(s) ausente(s))`, `no total (${b.missing_components?.length ?? 0} index(es) missing)`)
        : `${num(b.m, 2)} · ${b.flag ? t("sinal de manipulação", "manipulation flag") : t("sem sinal", "no flag")}`, b.flag ? "scr-down" : b.m != null ? "scr-up" : ""],
    [t("Setor", "Sector"), `${d.sector.label ?? "—"} · ${tp(KIND[d.sector.kind])}`],
  ]);
}

// ---------------------------------------------------------------- tab 1: one year broken down

function yearPage(d: Payload) {
  const host = el("div", { class: "sc-year" });
  let cur = 0;
  const detail = el("div", { class: "sc-detail" });
  const showDetail = (c: Comp, scoreName: string, yr: Year) => {
    const lines: (HTMLElement | null)[] = [
      el("div", { class: "sc-dh" }, `${scoreName} · ${tp(c.label)} · ${yr.label}`),
      el("div", { class: "sc-formula" }, c.formula),
      c.reason ? el("div", { class: "sc-dl" }, tp(c.reason)) : null,
      c.note ? el("div", { class: "sc-dl" }, tp(c.note)) : null,
      ...(c.undefined ?? []).map((u) => el("div", { class: "sc-dl scr-down" }, t(`indefinido: ${u[0]}`, `undefined: ${u[1]}`))),
      c.missing.length ? el("div", { class: "sc-dl scr-down" }, t(`Ausente: ${missingText(d, c.missing)}`, `Missing: ${missingText(d, c.missing)}`)) : null,
    ];
    const cols: Col<Input>[] = [
      { key: "field", label: t("Insumo", "Input"), fmt: (f: string) => fieldName(d, f) },
      { key: "period", label: t("Exercício", "Fiscal year") },
      { key: "value", label: t("Valor", "Value"), num: true, fmt: (x: N, r) => (r.field.startsWith("shares") ? big(x, 2) : money(x)) },
      { key: "account", label: d.market === "BR" ? t("Conta CVM", "CVM account") : t("Conceito XBRL", "XBRL concept"),
        fmt: (x: string | null, r) => `${x ?? "—"}${r.origin ? t(` (de ${r.origin})`, ` (from ${r.origin})`) : ""}` },
    ];
    fill(detail, ...lines, c.inputs.length ? table(c.inputs, cols, { sortable: false, fit: true }) : null);
  };

  const compTable = (rows: Comp[], kind: "test" | "term", scoreName: string, yr: Year) => {
    const cols: Col<Comp>[] = [
      { key: "label", label: kind === "test" ? t("Teste", "Test") : t("Termo", "Term"), fmt: (x: Pair) => tp(x) },
      { key: "value", label: t("Valor", "Value"), num: true, fmt: (_x, r) => fmtVal(r) },
      ...(kind === "test"
        ? [{ key: "pass", label: t("Resultado", "Result"), fmt: (x: boolean | null, r: Comp) =>
            (r.status !== "ok" ? "—" : el("span", { class: `badge ${x ? "ok" : "error"}` }, x ? "✓ 1" : "✗ 0")),
            cls: (x: boolean | null, r: Comp) => (r.status !== "ok" ? "muted" : x ? "scr-up" : "scr-down") } as Col<Comp>]
        : [{ key: "coef", label: t("Peso", "Weight"), num: true, fmt: (x: N) => fx(x, 3) } as Col<Comp>,
           { key: "contrib", label: t("Contrib.", "Contrib."), num: true, fmt: (x: N) => fx(x, 3) } as Col<Comp>]),
      { key: "status", label: t("Situação", "Status"), fmt: (_x, r) => shortStatus(r),
        cls: (x: Status) => (x === "ok" || x === "not_applicable" ? "muted" : "scr-down"),
        title: (r) => statusText(d, r) || t("clique para ver os insumos", "click to see the inputs") },
    ];
    return table(rows, cols, { sortable: false, onRow: (r) => showDetail(r, scoreName, yr),
                                rowClass: (r) => (r.status === "not_applicable" ? "sc-na" : "") });
  };

  const render = () => {
    const y = d.years[cur];
    const p = y.piotroski, a = y.altman, b = y.beneish;
    const chips = el("div", { class: "seg sc-chips", role: "tablist" }, ...d.years.map((x, i) =>
      el("button", { type: "button", class: i === cur ? "on" : "", role: "tab", "aria-selected": String(i === cur), onclick: () => { cur = i; render(); } }, x.label)));
    const filing = y.filing;
    const fl = filing ? el("div", { class: "sc-filing" },
      d.market === "BR"
        ? t(`Fonte: DFP ${filing.year ?? ""} v${filing.versao ?? 1}${filing.comparative ? " (comparativo reapresentado)" : ""} · recebida ${date(filing.available_at)}`,
            `Source: DFP ${filing.year ?? ""} v${filing.versao ?? 1}${filing.comparative ? " (restated comparative)" : ""} · received ${date(filing.available_at)}`)
        : t(`Fonte: 10-K · primeiro arquivamento ${date(filing.available_at)}`, `Source: 10-K · first filed ${date(filing.available_at)}`),
      y.restated.length ? el("span", { class: "sc-warn" }, t(` · reapresentado: ${y.restated.map((f) => fieldName(d, f)).join(", ")}`,
                                                              ` · restated: ${y.restated.map((f) => fieldName(d, f)).join(", ")}`)) : null) : null;

    const pHead = p.status === "not_applicable"
      ? el("div", { class: "sc-total" }, t("Não aplicável como score", "Not applicable as a score"),
          el("div", { class: "sc-dl" }, tp(p.reason)), el("div", { class: "sc-dl" },
            t(`Testes informativos: ${p.info_score}/${p.info_max}`, `Informative tests: ${p.info_score}/${p.info_max}`)))
      : el("div", { class: "sc-total" }, el("span", { class: `sc-big ${p.score == null ? "sc-miss" : pioCls(p)}` }, pioText(p)),
          p.missing_tests.length ? el("span", { class: "pill warn sc-pill" }, pioGaps(p).trim()) : null,
          el("div", { class: "sc-dl" }, t("pontos entre os testes calculáveis; teste ausente não conta como reprovado",
                                           "points among the computable tests; a missing test is not a failure")));
    const aHead = a.status === "not_applicable"
      ? el("div", { class: "sc-total" }, t("Não aplicável", "Not applicable"), el("div", { class: "sc-dl" }, tp(a.reason)))
      : el("div", { class: "sc-total" },
          el("span", { class: `sc-big ${a.z == null ? "sc-miss" : zoneCls(a.zone)}` }, a.z == null ? "—" : num(a.z, 2)),
          a.z == null ? el("span", { class: "sc-sub" }, t(" sem total: termo ausente", " no total: a term is missing"))
            : el("span", { class: `pill sc-pill ${a.zone === "safe" ? "up" : a.zone === "distress" ? "down" : "warn"}` }, tp(ZONE[a.zone!])),
          el("div", { class: "sc-dl" }, `${d.variant.name}${d.variant.const ? ` = ${num(d.variant.const, 2)} + Σ` : " = Σ"} · `
            + t(`risco < ${num(d.variant.zones.distress, 2)} ≤ cinzenta ≤ ${num(d.variant.zones.safe, 2)} < segura`,
                `distress < ${num(d.variant.zones.distress, 2)} ≤ grey ≤ ${num(d.variant.zones.safe, 2)} < safe`)),
          a.mve?.note ? el("div", { class: "sc-dl" }, tp(a.mve.note)) : null);
    const bHead = b.status === "not_applicable"
      ? el("div", { class: "sc-total" }, t("Não aplicável", "Not applicable"), el("div", { class: "sc-dl" }, tp(b.reason)))
      : el("div", { class: "sc-total" },
          el("span", { class: `sc-big ${b.m == null ? "sc-miss" : b.flag ? "scr-down" : "scr-up"}` }, b.m == null ? "—" : num(b.m, 2)),
          b.m == null ? el("span", { class: "sc-sub" }, t(" sem total: índice ausente", " no total: an index is missing"))
            : el("span", { class: `pill sc-pill ${b.flag ? "down" : "up"}` },
                b.flag ? t("acima do corte: perfil de manipulação", "above the cut-off: manipulator profile") : t("abaixo do corte", "below the cut-off")),
          el("div", { class: "sc-dl" }, t(`M = ${num(b.const ?? -4.84, 2)} + Σ · corte ${num(d.beneish_cutoff, 2)} (Beneish 1999, 8 variáveis)`,
                                           `M = ${num(b.const ?? -4.84, 2)} + Σ · cut-off ${num(d.beneish_cutoff, 2)} (Beneish 1999, 8 variables)`)));
    const grid = el("div", { class: "sc-grid" },
      box(boxHead(1, "Piotroski F-score"), pHead, compTable(p.tests, "test", "Piotroski", y)),
      box(boxHead(2, `Altman ${d.variant.name}`), aHead, a.components.length ? compTable(a.components, "term", "Altman", y) : null),
      box(boxHead(3, "Beneish M-score"), bHead, b.components.length ? compTable(b.components, "term", "Beneish", y) : null));
    fill(detail, el("div", { class: "sc-dl muted" }, t("Clique numa linha para ver seus insumos (valor, exercício e conta).",
                                                        "Click a row to see its inputs (value, fiscal year and account).")));
    fill(host, chips, fl, grid, box(boxHead(4, t("Insumos", "Inputs")), detail));
  };
  render();
  return host;
}

// ---------------------------------------------------------------- tab 2: evolution

interface EvoRow { key: string; label: string; group?: boolean; vals: Record<string, string>; cls: Record<string, string>; raw: Record<string, number | null> }

function evolution(d: Payload): EvoRow[] {
  const ys = d.years;
  const rows: EvoRow[] = [];
  const add = (key: string, label: string, get: (y: Year) => [string, string?, (number | null)?], group = false) => {
    const r: EvoRow = { key, label, group, vals: {}, cls: {}, raw: {} };
    for (const y of ys) {
      const [txt, cls, raw] = get(y);
      r.vals[y.end] = txt;
      r.cls[y.end] = cls ?? "";
      r.raw[y.end] = raw ?? null;
    }
    rows.push(r);
  };
  const comp = (c: Comp | undefined): [string, string?, (number | null)?] =>
    !c ? ["—"] : c.status === "not_applicable" ? ["n/a", "muted"] : c.status !== "ok" ? ["—", "muted"] : [fmtVal(c), "", c.value];
  add("pio", "Piotroski F", (y) => [y.piotroski.status === "not_applicable" ? "n/a" : `${pioText(y.piotroski)}${pioGaps(y.piotroski)}`,
                                    pioCls(y.piotroski), y.piotroski.score], true);
  for (const tst of ys[0]?.piotroski.tests ?? []) {
    add(tst.key, `  ${tp(tst.label)}`, (y) => {
      const c = y.piotroski.tests.find((x) => x.key === tst.key);
      if (!c || c.status === "not_applicable") return ["n/a", "muted"];
      if (c.status !== "ok") return ["—", "muted"];
      return [c.pass ? "✓" : "✗", c.pass ? "scr-up" : "scr-down", c.pass ? 1 : 0];
    });
  }
  add("alt", `Altman ${d.variant.name}`, (y) => (y.altman.status === "not_applicable" ? ["n/a", "muted"]
    : y.altman.z == null ? ["—", "muted"] : [`${num(y.altman.z, 2)} ${tp(ZONE[y.altman.zone!])}`, zoneCls(y.altman.zone), y.altman.z]), true);
  for (const c0 of ys.find((y) => y.altman.components.length)?.altman.components ?? [])
    add(c0.key, `  ${c0.key.toUpperCase()} ${tp(c0.label)}`, (y) => comp(y.altman.components.find((x) => x.key === c0.key)));
  add("ben", "Beneish M", (y) => (y.beneish.status === "not_applicable" ? ["n/a", "muted"]
    : y.beneish.m == null ? ["—", "muted"] : [`${num(y.beneish.m, 2)}${y.beneish.flag ? " ⚑" : ""}`, y.beneish.flag ? "scr-down" : "scr-up", y.beneish.m]), true);
  for (const c0 of ys.find((y) => y.beneish.components.length)?.beneish.components ?? [])
    add(c0.key, `  ${c0.key.toUpperCase()}`, (y) => comp(y.beneish.components.find((x) => x.key === c0.key)));
  return rows;
}

const NS = "http://www.w3.org/2000/svg";
interface MiniOpts { fixed?: [number, number]; hollow?: (y: Year) => boolean; tip?: (y: Year) => string }
function mini(title: string, ys: Year[], get: (y: Year) => number | null, lines: [number, string][], fmt: (x: number) => string, opts: MiniOpts = {}) {
  const fixed = opts.fixed;
  // T leaves a line for the title above the plot: the top axis label (at T + 4) no longer sits on the title.
  const W = 300, H = 132, L = 34, R = 8, T = 28, B = 18;
  const s = document.createElementNS(NS, "svg");
  s.setAttribute("viewBox", `0 0 ${W} ${H}`);
  s.setAttribute("class", "sc-svg");
  const add = (tag: string, attrs: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, x] of Object.entries(attrs)) e.setAttribute(k, String(x));
    if (text != null) e.textContent = text;
    s.append(e);
    return e;
  };
  add("text", { x: 4, y: 11, class: "sc-st" }, title);
  const pts = ys.slice().reverse().map((y) => ({ y, v: get(y) }));
  const vals = [...pts.map((p) => p.v).filter((x): x is number => x != null), ...lines.map(([x]) => x)];
  if (!pts.some((p) => p.v != null)) {
    add("text", { x: W / 2, y: H / 2, "text-anchor": "middle", class: "sc-ax" }, t("sem valores", "no values"));
    return s;
  }
  let [lo, hi] = fixed ?? [Math.min(...vals), Math.max(...vals)];
  if (hi - lo < 1e-9) { lo -= 1; hi += 1; }
  const pad = (hi - lo) * 0.08;
  if (!fixed) { lo -= pad; hi += pad; }
  const X = (i: number) => L + (pts.length === 1 ? (W - L - R) / 2 : (i / (pts.length - 1)) * (W - L - R));
  const Y = (x: number) => T + (1 - (x - lo) / (hi - lo)) * (H - T - B);
  for (const [x, lab] of lines) {
    add("line", { x1: L, x2: W - R, y1: Y(x), y2: Y(x), class: "sc-zone" });
    add("text", { x: W - R, y: Y(x) - 2, "text-anchor": "end", class: "sc-ax" }, lab);
  }
  add("text", { x: L - 4, y: T + 4, "text-anchor": "end", class: "sc-ax" }, fmt(hi));
  add("text", { x: L - 4, y: H - B, "text-anchor": "end", class: "sc-ax" }, fmt(lo));
  let path = "";
  pts.forEach((p, i) => {
    if (p.v == null) { path += " "; return; }
    path += `${path && !path.endsWith(" ") ? "L" : "M"}${X(i).toFixed(1)},${Y(p.v).toFixed(1)}`;
  });
  add("path", { d: path.trim(), class: "sc-line" });
  pts.forEach((p, i) => {
    if (i === 0 || i === pts.length - 1 || pts.length <= 6) add("text", { x: X(i), y: H - 4, "text-anchor": "middle", class: "sc-ax" }, String(p.y.fy));
    if (p.v == null) {
      add("text", { x: X(i), y: H - B - 2, "text-anchor": "middle", class: "sc-ax" }, "—");
      return;
    }
    const c = add("circle", { cx: X(i), cy: Y(p.v), r: 2.6, class: opts.hollow?.(p.y) ? "sc-dot sc-hollow" : "sc-dot" });
    c.append(Object.assign(document.createElementNS(NS, "title"), { textContent: `${p.y.label}: ${opts.tip ? opts.tip(p.y) : fmt(p.v)}` }));
  });
  return s;
}

function evoPage(d: Payload) {
  const rows = evolution(d);
  const ys = d.years;
  const cols: Col<EvoRow>[] = [
    { key: "label", label: t("Score / componente", "Score / component"), cls: (_x, r) => (r.group ? "sc-grp" : "") },
    ...ys.map((y) => ({ key: y.end, label: y.label, num: true, fmt: (_x: unknown, r: EvoRow) => r.vals[y.end],
                        cls: (_x: unknown, r: EvoRow) => `${r.cls[y.end]}${r.group ? " sc-grp" : ""}`, raw: (r: EvoRow) => r.raw[y.end] }) as Col<EvoRow>),
  ];
  const pf = ys.some((y) => y.piotroski.score != null);
  const charts = el("div", { class: "sc-charts" },
    pf ? mini(t("Piotroski (testes aprovados; ○ = parcial)", "Piotroski (tests passed; ○ = partial)"), ys,
              (y) => y.piotroski.score, [[7, "7"], [3, "3"]], (x) => num(x, 0),
              { fixed: [0, 9], hollow: (y) => y.piotroski.max !== 9,
                tip: (y) => `${pioText(y.piotroski)}${pioGaps(y.piotroski)}` }) : null,
    mini(`Altman ${d.variant.name}`, ys, (y) => y.altman.z,
         [[d.variant.zones.safe, t("segura", "safe")], [d.variant.zones.distress, t("risco", "distress")]], (x) => num(x, 2)),
    mini("Beneish M", ys, (y) => y.beneish.m, [[d.beneish_cutoff, t("corte", "cut-off")]], (x) => num(x, 2)));
  return el("div", { class: "sc-evo" }, charts,
    el("div", { class: "sc-dl muted" }, t("✓ aprovado · ✗ reprovado · — ausente (insumo faltando) · n/a não aplicável · ⚑ M acima do corte. Colunas: exercícios fiscais, mais recente à esquerda.",
                                           "✓ pass · ✗ fail · — missing (input absent) · n/a not applicable · ⚑ M above the cut-off. Columns: fiscal years, newest on the left.")),
    table(rows, cols, { sortable: false }));
}

// ---------------------------------------------------------------- tab 3: inputs

interface InRow { field: string; label: string; vals: Record<string, number | null>; src: Record<string, string>; origin: Record<string, string> }
function inputsPage(d: Payload) {
  const order = Object.keys(d.fields).filter((f) => d.statements.some((s) => s.values[f] != null)
    || (f === "mve" && d.variant.x4 === "mve") || (!["eq_issue", "shares", "shares_prior", "mve"].includes(f)));
  const rows: InRow[] = order.map((f) => ({ field: f, label: fieldName(d, f), vals: Object.fromEntries(d.statements.map((s) => [s.end, s.values[f]])),
    src: Object.fromEntries(d.statements.map((s) => [s.end, s.src[f]])), origin: Object.fromEntries(d.statements.map((s) => [s.end, s.origin?.[f]])) }));
  const cols: Col<InRow>[] = [
    { key: "label", label: t(`Insumo (${d.currency})`, `Input (${d.currency})`) },
    ...d.statements.map((s) => ({ key: s.end, label: `${s.label}${s.filing?.comparative ? "ᶜ" : ""}${s.restated.length ? "ʳ" : ""}`, num: true,
      fmt: (_x: unknown, r: InRow) => (r.field.startsWith("shares") ? big(r.vals[s.end], 2) : money(r.vals[s.end])),
      cls: (_x: unknown, r: InRow) => (r.vals[s.end] == null ? "muted" : r.origin[s.end] ? "sc-orig" : ""),
      title: (r: InRow) => (r.src[s.end] ? `${r.src[s.end]}${r.origin[s.end] ? ` — ${r.origin[s.end]}` : ""}` : t("não informado na demonstração", "not reported in the statement")),
      raw: (r: InRow) => r.vals[s.end] }) as Col<InRow>),
  ];
  return el("div", { class: "sc-inputs" },
    el("div", { class: "sc-dl muted" }, d.market === "BR"
      ? t("Passe o mouse num valor para ver a conta CVM. ᶜ = exercício tirado do comparativo (reapresentado) da DFP seguinte · ʳ = difere da DFP original · itálico = campo vindo da DFP original. — = não informado (nunca zero).",
          "Hover a value for its CVM account. ᶜ = year taken from the next DFP's (restated) comparative · ʳ = differs from the original DFP · italic = field from the original DFP. — = not reported (never zero).")
      : t("Passe o mouse num valor para ver o conceito XBRL. ʳ = reapresentado em 10-K posterior (vale o mais recente). — = não informado (nunca zero).",
          "Hover a value for its XBRL concept. ʳ = restated in a later 10-K (the latest wins). — = not reported (never zero).")),
    table(rows, cols, { sortable: false }));
}

// ---------------------------------------------------------------- tab 4: method

function methodPage(d: Payload) {
  const p = (x: string | HTMLElement | null) => (x ? el("p", {}, x) : null);
  const h = (x: string) => el("div", { class: "sc-mh" }, x);
  const errs = Object.entries(d.errors ?? {});
  return el("div", { class: "sc-method" },
    h(t("Variante do Altman", "Altman variant")),
    p(`${d.variant.name} — ${d.variant.paper}. ${tp(d.variant.reason)}`),
    p(t(`Zonas desta variante: segura > ${num(d.variant.zones.safe, 2)}; cinzenta ${num(d.variant.zones.distress, 2)}–${num(d.variant.zones.safe, 2)}; risco < ${num(d.variant.zones.distress, 2)}.`,
        `Zones of this variant: safe > ${num(d.variant.zones.safe, 2)}; grey ${num(d.variant.zones.distress, 2)}–${num(d.variant.zones.safe, 2)}; distress < ${num(d.variant.zones.distress, 2)}.`)),
    p(t(`Pesos: ${Object.entries(d.variant.coef).map(([k, x]) => `${k.toUpperCase()} ${num(x, 3)}`).join(" · ")}${d.variant.const ? ` · constante ${num(d.variant.const, 2)}` : ""}.`,
        `Weights: ${Object.entries(d.variant.coef).map(([k, x]) => `${k.toUpperCase()} ${num(x, 3)}`).join(" · ")}${d.variant.const ? ` · constant ${num(d.variant.const, 2)}` : ""}.`)),
    h(t("Setor", "Sector")),
    p(`${d.sector.label ?? "—"} · ${tp(KIND[d.sector.kind])}${d.sector.reason ? ` — ${tp(d.sector.reason)}` : ""}`),
    ...d.caveats.map((c) => p(tp(c))),
    h("Piotroski"), p(tp(d.method.piotroski)),
    h("Altman"), p(tp(d.method.altman)),
    h("Beneish"), p(tp(d.method.beneish)),
    h(t("Dados e limitações", "Data and limitations")),
    ...d.notes.map((n) => p(tp(n))),
    ...d.limitations.map((n) => p(tp(n))),
    p(t(`Fonte: ${d.source} · ${d.id} · última demonstração recebida em ${date(d.as_of)} · calculado ${date(d.computed_at)}.`,
        `Source: ${d.source} · ${d.id} · latest filing received ${date(d.as_of)} · computed ${date(d.computed_at)}.`)),
    errs.length ? h(t("Falhas de carga", "Load failures")) : null,
    ...errs.map(([k, e]) => el("p", { class: "scr-down" }, `${k}: ${e}`)));
}

// ---------------------------------------------------------------- function

register({
  name: "SCORE",
  title: ["Scores fundamentalistas (Piotroski, Altman, Beneish)", "Fundamental scores (Piotroski, Altman, Beneish)"],
  aliases: ["FSCORE"],
  needsSecurity: true,
  tails: [...VARIANTS.map(([x]) => x), ...YEARS],
  usage: "<TICKER> SCORE [AUTO|Z|ZP|ZPP|EMS] [5Y|10Y]",
  examples: ["WEGE3 SCORE", "VALE3 SCORE 5Y", "ITUB4 SCORE", "AAPL US SCORE", "WEGE3 SCORE Z"],
  help: [
    "Scores fundamentalistas explicáveis por exercício fiscal (até 10 anos), das demonstrações anuais consolidadas (CVM DFP para a B3; SEC 10-K para os EUA): "
    + "Piotroski F (2000: 9 testes de rentabilidade, alavancagem/liquidez e eficiência, ROA e giro sobre o ativo do início do ano), "
    + "Altman Z (variante por setor e mercado: Z'' -EMS de 1995 com constante 3,25 para empresas brasileiras, Z de 1968 com valor de mercado para indústrias americanas, "
    + "Z'' de 1995 para as demais; Z' de 1983 sob escolha; zonas da variante usada) e Beneish M (1999, 8 variáveis, corte −1,78). "
    + "Cada teste/termo mostra valor, peso, resultado e situação; clique para ver os insumos (valor, exercício, conta CVM ou conceito XBRL). "
    + "Dado ausente nunca vira zero: o Piotroski conta os testes aprovados entre os calculáveis (ex.: 6/8, 1 ausente) e Altman/Beneish ficam sem total se faltar um termo, "
    + "com a lista do que falta. Bancos, seguradoras e outras financeiras: Altman e Beneish não se aplicam; o Piotroski mostra só ROA, ΔROA e emissão de ações como informação. "
    + "Cada exercício usa a demonstração mais recente que o reporta (reapresentações valem). Aba 2: evolução; aba 3: insumos; aba 4: método e limitações. "
    + "AUTO/Z/ZP/ZPP/EMS escolhem a variante do Altman (96 <GO>), 5Y/10Y o histórico, 98 <GO> recalcula.",
    "Explainable fundamental scores per fiscal year (up to 10 years) from annual consolidated statements (CVM DFP for B3; SEC 10-K for the US): "
    + "Piotroski F (2000: 9 profitability, leverage/liquidity and efficiency tests, ROA and turnover on beginning-of-year assets), "
    + "Altman Z (variant by sector and market: the 1995 Z''-EMS with its 3.25 constant for Brazilian companies, the 1968 Z with market value for US manufacturers, "
    + "the 1995 Z'' for the others; the 1983 Z' on request; zones of the variant used) and Beneish M (1999, 8 variables, cut-off −1.78). "
    + "Each test/term shows value, weight, result and status; click it for its inputs (value, fiscal year, CVM account or XBRL concept). "
    + "Missing data never becomes zero: Piotroski counts the tests passed among the computable ones (e.g. 6/8, 1 missing) and Altman/Beneish have no total when a term is "
    + "missing, with the list of what is missing. Banks, insurers and other financials: Altman and Beneish do not apply; Piotroski shows only ROA, ΔROA and equity issuance "
    + "as information. Each fiscal year uses the latest filing reporting it (restatements win). Tab 2: evolution; tab 3: inputs; tab 4: method and limitations. "
    + "AUTO/Z/ZP/ZPP/EMS pick the Altman variant (96 <GO>), 5Y/10Y the history, 98 <GO> recomputes.",
  ],
  async render(v) {
    const p = parseTails(v.ctx.tails);
    const go = (q: Partial<Parsed>) => v.retail(toTails({ ...p, ...q }));
    let refreshNow = false;
    const varItems = (): MenuItem[] => VARIANTS.map(([tail, , label]) => ({
      label: tail === "AUTO" ? t("Automática (por setor/mercado)", "Automatic (by sector/market)") : label,
      checked: p.variant === tail, run: () => go({ variant: tail }) }));
    const sec = v.ctx.security!;
    const fnItems = (): MenuItem[] => [
      { label: t("Demonstrações | FIN", "Financials | FIN"), run: () => v.run(`${sec} FIN`) },
      { label: t("Descrição | DES", "Description | DES"), run: () => v.run(`${sec} DES`) },
      { label: t("Valuation | DCF", "Valuation | DCF"), run: () => v.run(`${sec} DCF`) },
    ];
    const bVar = menuAct(96, t("Variante Altman", "Altman variant"), varItems);
    const bFn = menuAct(97, t("Funções", "Functions"), fnItems);
    const bRef = actBtn(98, t("Recalcular", "Recompute"), () => { refreshNow = true; void paint(); });
    const right = el("span", {}, t("Scores fundamentalistas", "Fundamental scores"));
    const subs = subsRow(YEARS.map((y, i) => ({ label: t(y.replace("Y", " anos"), y.replace("Y", " years")), n: 11 + i, on: y === p.years,
                                                 run: () => go({ years: y }) })));
    const hdr = el("div", { class: "sc-hdr" });
    v.tool.replaceChildren(head(redBar({ sec, acts: [bVar, bFn, bRef], right: [right] }), subs, hdr));
    numberKeys(v, (n) => {
      if (n >= 11 && n < 11 + YEARS.length) { go({ years: YEARS[n - 11] }); return true; }
      if (n === 96) { bVar.click(); return true; }
      if (n === 97) { bFn.click(); return true; }
      if (n === 98) { bRef.click(); return true; }
      return false;
    });
    const paint = async () => {
      const refresh = refreshNow;
      refreshNow = false;
      loading(v, t("CVM DFP / SEC 10-K (primeira carga baixa até 11 arquivos anuais)", "CVM DFP / SEC 10-K (the first load downloads up to 11 yearly files)"));
      try {
        const d = await fetchScore(v, p, refresh);
        right.textContent = `${d.name ?? d.ticker} — ${t("scores fundamentalistas", "fundamental scores")}`;
        hdr.replaceChildren(strip(d));
        if (!d.years.length) {
          fill(v.body, el("div", { class: "empty" }, t("Sem demonstrações anuais para calcular os scores.", "No annual statements to compute the scores from.")));
        } else {
          const tabs = pageTabs(v, [
            { label: t("Exercício", "Fiscal year"), build: () => yearPage(d) },
            { label: t("Evolução", "Evolution"), build: () => evoPage(d) },
            { label: t("Insumos", "Inputs"), build: () => inputsPage(d) },
            { label: t("Método e limitações", "Method & limitations"), build: () => methodPage(d) },
          ], { key: "score" });
          fill(v.body, tabs.el);
        }
        const evo = evolution(d);
        v.setExport(() => tableExport(`${d.ticker}_SCORE`, evo, [
          { key: "label", label: "score" },
          ...d.years.map((y) => ({ key: y.end, label: y.label, raw: (r: EvoRow) => r.raw[y.end] ?? r.vals[y.end] }) as Col<EvoRow>)]));
        v.status({
          source: d.source,
          event: d.as_of,
          base: `${d.variant.name}${d.variant.forced ? t(" (escolhida)", " (chosen)") : ""} · ${d.years.length} ${t("exercícios", "fiscal years")}`,
          ingested: d.cached_at,
          ...sourceBadge(d.source, d.cached_at, 6 * 60, d.stale),
        });
      } catch (e) {
        showError(v, e);
      }
    };
    await paint();
  },
});
