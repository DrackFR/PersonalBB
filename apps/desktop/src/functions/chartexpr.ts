// Expression / ratio engine of CHART: a derived series computed from two fields (of the chart's security "." or of another
// one) — a relative price ratio, a relative P/E, a spread in percentage points or basis points — drawn in a pane of its
// own, optionally with its range average and distribution profile (tails DEV:EXPR:<id> and DIST).
// Tail: EXPR:<id>;<op>;<lhsId>|<lhsField>;<rhsId>|<rhsField>, e.g. EXPR:REL1;DIV;.|PE_RATIO;SPY.US|PE_RATIO.
// The parser and the maths are pure (tested in Node); only openExprDialog touches the DOM, and only when called.
import { t } from "../format";
import type { View } from "../types";
import type { FieldDef } from "./chartdata";

export type ExprOp = "DIV" | "SUB" | "SUBBP" | "ADD" | "MUL" | "PCTDIFF";
export interface ExprSpec {
  id: string;
  op: ExprOp;
  lhsId: string; lhsField: string;
  rhsId: string; rhsField: string;
  /** The tail as written on the chart (normalised to upper case). */
  tail: string;
}

export const EXPR_OPS: readonly ExprOp[] = ["DIV", "SUB", "SUBBP", "ADD", "MUL", "PCTDIFF"];
const DEFAULT_FIELD = "PR005";
const isOp = (x: string): x is ExprOp => (EXPR_OPS as readonly string[]).includes(x);

/** The EXPR: tails of a chart, in order. Case-tolerant (command.ts upper-cases tails); a malformed tail, an unknown
 *  operator or a repeated id is skipped. A missing field means the last price. */
export function parseExprTails(tails: string[]): ExprSpec[] {
  const out: ExprSpec[] = [];
  for (const raw of tails) {
    if (typeof raw !== "string" || !/^expr:/i.test(raw)) continue;
    const parts = raw.slice(5).split(";");
    if (parts.length < 4) continue;
    const id = parts[0].trim().toUpperCase(), op = parts[1].trim().toUpperCase();
    if (!id || !isOp(op) || out.some((s) => s.id === id)) continue;
    const side = (x: string): [string, string] | null => {
      const [sid, fld] = x.split("|");
      const i = (sid ?? "").trim().toUpperCase();
      return i ? [i, (fld ?? "").trim().toUpperCase() || DEFAULT_FIELD] : null;
    };
    const l = side(parts[2]), r = side(parts[3]);
    if (!l || !r) continue;
    out.push({ id, op, lhsId: l[0], lhsField: l[1], rhsId: r[0], rhsField: r[1], tail: formatExprTail({ id, op, lhsId: l[0], lhsField: l[1], rhsId: r[0], rhsField: r[1] }) });
  }
  return out;
}

/** The tail of a spec: EXPR:<id>;<op>;<lhsId>|<lhsField>;<rhsId>|<rhsField>. */
export function formatExprTail(spec: Omit<ExprSpec, "tail">): string {
  return `EXPR:${spec.id};${spec.op};${spec.lhsId}|${spec.lhsField};${spec.rhsId}|${spec.rhsField}`;
}

const OP_SYMBOL: Record<ExprOp, string> = { DIV: "/", SUB: "−", SUBBP: "−", ADD: "+", MUL: "×", PCTDIFF: "/" };
/** Legend / pane title of an expression: "PETR4 PE_RATIO / SPY.US PE_RATIO"; "." is the chart's own security. */
export function exprLabel(spec: Pick<ExprSpec, "op" | "lhsId" | "lhsField" | "rhsId" | "rhsField">, subjectId: string): string {
  const side = (id: string, field: string) => `${id === "." ? subjectId : id}${field && field !== DEFAULT_FIELD ? ` ${field}` : ""}`;
  const a = side(spec.lhsId, spec.lhsField), b = side(spec.rhsId, spec.rhsField);
  if (spec.op === "SUBBP") return `(${a} ${OP_SYMBOL.SUBBP} ${b}) × 100 (bp)`;
  if (spec.op === "PCTDIFF") return `${a} / ${b} − 1 (%)`;
  return `${a} ${OP_SYMBOL[spec.op]} ${b}`;
}

const fin = (x: number | null | undefined): x is number => typeof x === "number" && Number.isFinite(x);
/** The derived series, point by point (arrays of the same length, already aligned on the same dates). A missing leg, a
 *  zero divisor or a non-finite result is null. DIV: a / b; SUB: a − b; SUBBP: (a − b) × 100 (rates in % → basis points);
 *  ADD: a + b; MUL: a × b; PCTDIFF: (a / b − 1) × 100 (in %). */
export function evalExprSeries(op: ExprOp, lhs: (number | null)[], rhs: (number | null)[]): (number | null)[] {
  const n = Math.max(lhs.length, rhs.length);
  const out: (number | null)[] = [];
  for (let i = 0; i < n; i++) {
    const a = lhs[i], b = rhs[i];
    let r: number | null = null;
    if (fin(a) && fin(b)) {
      switch (op) {
        case "DIV": r = b === 0 ? null : a / b; break;
        case "SUB": r = a - b; break;
        case "SUBBP": r = (a - b) * 100; break;
        case "ADD": r = a + b; break;
        case "MUL": r = a * b; break;
        case "PCTDIFF": r = b === 0 ? null : (a / b - 1) * 100; break;
      }
    }
    out.push(r !== null && Number.isFinite(r) ? r : null);
  }
  return out;
}

/** The next free expression id on a chart: REL1, REL2… */
export function nextExprId(tails: string[]): string {
  const used = new Set(parseExprTails(tails).map((s) => s.id));
  let n = 1;
  while (used.has(`REL${n}`)) n++;
  return `REL${n}`;
}

interface Preset { key: string; pt: string; en: string; op: ExprOp; field: (f: string) => string; rhs?: string }
const PRESETS: Preset[] = [
  { key: "price", pt: "Razão de preço relativa (A / B)", en: "Relative Price Ratio (A / B)", op: "DIV", field: () => DEFAULT_FIELD },
  { key: "pe", pt: "P/L relativo (P/L de A ÷ P/L de B)", en: "Relative P/E Ratio (A P/E ÷ B P/E)", op: "DIV", field: () => "PE_RATIO" },
  { key: "spread", pt: "Spread (A − B)", en: "Spread (A − B)", op: "SUB", field: (f) => f },
  { key: "bps", pt: "Spread em bps ((A − B) × 100)", en: "Spread in bps ((A − B) × 100)", op: "SUBBP", field: (f) => f },
  { key: "pct", pt: "Diferença de desempenho % (A/B − 1)", en: "Performance Diff % (A/B − 1)", op: "PCTDIFF", field: () => DEFAULT_FIELD },
];
const OP_NAMES: Record<ExprOp, [string, string]> = {
  DIV: ["A ÷ B", "A ÷ B"], SUB: ["A − B", "A − B"], SUBBP: ["(A − B) × 100 (bps)", "(A − B) × 100 (bps)"], ADD: ["A + B", "A + B"],
  MUL: ["A × B", "A × B"], PCTDIFF: ["A / B − 1 (%)", "A / B − 1 (%)"],
};

/** The "Add expression" window: presets, both legs (ticker + field), the operator and the option that attaches the range
 *  average and the distribution profile. Apply calls onApply(newTail, withDist); without it the chart is re-tailed with the
 *  expression (plus DEV:EXPR:<id> and DIST when checked). */
export function openExprDialog(
  v: View,
  subjectId: string,
  fields: FieldDef[],
  benchmarks: string[],
  onApply?: (newTail: string, withDist: boolean) => void,
): void {
  void buildExprDialog(v, subjectId, fields, benchmarks, onApply);
}

// The DOM kit and the dialog frame load when the window opens, so the parser and the maths above import in Node.
async function buildExprDialog(
  v: View,
  subjectId: string,
  fields: FieldDef[],
  benchmarks: string[],
  onApply?: (newTail: string, withDist: boolean) => void,
): Promise<void> {
  const [{ el }, { chartDialog }] = await Promise.all([import("../ui"), import("./charttools")]);
  const id = nextExprId(v.ctx.tails);
  const bench = benchmarks.find((b) => b && b !== subjectId) ?? "SPY.US";
  const tickers = [...new Set([".", subjectId, ...benchmarks, "SPY.US", "IBOV.IDX", "VALE3"].filter(Boolean))];
  const list = el("datalist", { id: `expr-tickers-${id}` }, ...tickers.map((x) => el("option", { value: x })));
  const fieldSel = (value: string, label: string) => {
    const s = el("select", { class: "gp-field", "aria-label": label },
      ...fields.map((f) => el("option", { value: f.code }, `${t(f.short[0], f.short[1])} (${f.code})`)));
    if (!fields.some((f) => f.code === value)) s.prepend(el("option", { value }, value));
    s.value = value;
    return s;
  };
  const tick = (value: string, label: string) => el("input", { class: "gp-field", type: "text", list: list.id, value, "aria-label": label, spellcheck: "false", autocapitalize: "characters" });

  const preset = el("select", { class: "gp-field", "aria-label": t("Predefinição", "Preset") },
    ...PRESETS.map((p) => el("option", { value: p.key }, t(p.pt, p.en))));
  const lhsT = tick(".", t("Ativo A", "Security A")), lhsF = fieldSel("PE_RATIO", t("Campo A", "Field A"));
  const rhsT = tick(bench, t("Ativo B", "Security B")), rhsF = fieldSel("PE_RATIO", t("Campo B", "Field B"));
  const op = el("select", { class: "gp-field", "aria-label": t("Operador", "Operator") },
    ...EXPR_OPS.map((o) => el("option", { value: o }, `${o} — ${t(OP_NAMES[o][0], OP_NAMES[o][1])}`)));
  const dist = el("input", { type: "checkbox", checked: true, "aria-label": t("Média do período e perfil de distribuição", "Range average and distribution profile") });
  const preview = el("div", { class: "gp-hint", style: { opacity: "0.8", marginTop: "6px" } });

  const spec = (): Omit<ExprSpec, "tail"> => ({
    id, op: op.value as ExprOp,
    lhsId: lhsT.value.trim().toUpperCase() || ".", lhsField: lhsF.value || DEFAULT_FIELD,
    rhsId: rhsT.value.trim().toUpperCase() || bench, rhsField: rhsF.value || DEFAULT_FIELD,
  });
  const refresh = () => { preview.textContent = exprLabel(spec(), subjectId); };
  const applyPreset = () => {
    const p = PRESETS.find((x) => x.key === preset.value) ?? PRESETS[0];
    const f = p.field(lhsF.value);
    op.value = p.op; lhsF.value = f; rhsF.value = f;
    if (![...lhsF.options].some((o) => o.value === f)) { lhsF.prepend(el("option", { value: f }, f)); lhsF.value = f; }
    if (![...rhsF.options].some((o) => o.value === f)) { rhsF.prepend(el("option", { value: f }, f)); rhsF.value = f; }
    refresh();
  };
  preset.addEventListener("change", applyPreset);
  for (const c of [lhsT, lhsF, rhsT, rhsF, op]) c.addEventListener("input", refresh);
  applyPreset();

  const row = (label: string, ...controls: HTMLElement[]) => el("div", { class: "gp-property" }, el("span", {}, label), el("span", { style: { display: "flex", gap: "6px" } }, ...controls));
  const content = el("div", { class: "gp-properties" },
    row(t("Predefinição", "Preset"), preset),
    row(t("Ativo A · campo", "Security A · field"), lhsT, lhsF),
    row(t("Operador", "Operator"), op),
    row(t("Ativo B · campo", "Security B · field"), rhsT, rhsF),
    el("label", { class: "gp-property" }, dist, el("span", {}, t("Anexar média do período + perfil de distribuição", "Attach Range Average + Distribution Profile"))),
    preview, list);

  let closeIt: () => void = () => {};
  const apply = el("button", { type: "button", "data-n": "1", onclick: () => {
    const tail = formatExprTail(spec());
    const withDist = dist.checked;
    closeIt();
    if (onApply) onApply(tail, withDist);
    else {
      const keep = v.ctx.tails.filter((x) => x !== `DEV:EXPR:${id}` && x !== tail);
      v.retail([...keep, tail, ...(withDist ? [`DEV:EXPR:${id}`, ...(keep.includes("DIST") ? [] : ["DIST"])] : [])]);
    }
  } }, `1) ${t("Aplicar", "Apply")}`);
  closeIt = chartDialog(v, t("Adicionar expressão / razão", "Add Expression / Ratio"), content, [apply]);
}
