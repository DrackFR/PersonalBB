// Shared pieces of the brapi v2 fund screens (LOOK, FCOMP, CROWD, ICOMP, FSCR; worker funds2.py): money / percent
// formats, the source tag (which source answered and, after a fallback, why brapi did not), the "Carteira" chip,
// KPI tiles, cards and weight bars. Layout classes from fundsdata.css (fd-*) plus fundkit.css; tokens only.
import { big, num, pct, t } from "../format";
import type { View } from "../types";
import { el, sourceBadge } from "../ui";
import "./fundsdata.css";
import "./fundkit.css";

export const money = (x: number | null | undefined) => (x == null ? "—" : `R$ ${big(x)}`);
export const signedMoney = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : x < 0 ? "−" : ""}R$ ${big(Math.abs(x))}`);
export const pc = (x: number | null | undefined, d = 1) => (x == null ? "—" : pct(x, d));
export const spc = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
export const count = (x: number | null | undefined) => (x == null ? "—" : num(x, 0));
export const digits = (s: string | null | undefined) => (s ?? "").replace(/\D/g, "");
export const isCnpj = (s: string | null | undefined) => !!s && !/[A-Za-z]/.test(s) && digits(s).length === 14;
export const fmtCnpj = (s: string | null | undefined) => {
  const d = digits(s);
  return d.length === 14 ? `${d.slice(0, 2)}.${d.slice(2, 5)}.${d.slice(5, 8)}/${d.slice(8, 12)}-${d.slice(12)}` : s ?? "—";
};
export const PORT_TAILS = ["CARTEIRA", "PORT"];
export const inPortfolio = (v: View) => v.ctx.tails.some((x) => PORT_TAILS.includes(x));

export const kpi = (label: string, value: string, sub?: string | null, cls = "", title?: string) =>
  el("div", { class: "kpi sm", title }, el("div", { class: "kpi-l" }, label), el("div", { class: `kpi-v ${cls}` }, value),
    sub ? el("div", { class: "kpi-f" }, sub) : null);
export const card = (title: string | Node, ...body: (Node | null | false | undefined)[]) =>
  el("div", { class: "card fd-card" }, el("div", { class: "card-h" }, typeof title === "string" ? el("span", {}, title) : title),
    ...body.filter(Boolean) as Node[]);
export const note = (pt: string, en: string, warn = false) => el("div", { class: `fd-note${warn ? " fd-warn" : ""}` }, t(pt, en));
export const chip = (label: string, on: boolean, onclick: () => void, title?: string) =>
  el("button", { class: `chip ${on ? "on" : ""}`, onclick, title, "aria-pressed": on ? "true" : "false" }, label);

/** "Carteira" toggle: adds / removes the CARTEIRA tail (the worker's scope=portfolio, personal data). */
export function carteiraChip(v: View, extraDrop: string[] = []): HTMLElement {
  const on = inPortfolio(v);
  return chip(t("Carteira", "Portfolio"), on, () => v.retail(on ? v.ctx.tails.filter((x) => !PORT_TAILS.includes(x))
    : [...v.ctx.tails.filter((x) => !extraDrop.includes(x)), "CARTEIRA"]),
  t("Usar as posições abertas do LEDGER (dados pessoais)", "Use the open LEDGER positions (personal data)"));
}

/** Which source answered: "brapi" or the original source after a fallback (reason in the tooltip). */
export function srcTag(d: any): HTMLElement | null {
  const used = d?.source_used;
  if (d?.fixture || String(d?.source ?? "").startsWith("FIXTURE")) {
    return el("span", { class: "badge fixture fk-src", title: t("Dados FICTÍCIOS (modo fixtures)", "FICTIONAL data (fixtures mode)") }, "FIXTURE");
  }
  if (used === "fallback" || used === "b3") {
    const why = d.brapi_error ?? d.b3_error;
    const label = used === "b3" ? "B3" : String(d.source ?? t("fonte original", "original source")).split(" — ")[0];
    return el("span", { class: "badge warn fk-src", title: `${t("brapi não respondeu; fonte alternativa", "brapi did not answer; alternative source")}${why ? `: ${why}` : ""}` },
      `${label} · ${t("alternativa", "fallback")}`);
  }
  return el("span", { class: "badge info fk-src", title: String(d?.source ?? "brapi") }, "brapi");
}

export function status(v: View, d: any, base: string, event?: string | null, ttlMin = 60 * 24) {
  v.status({ source: d?.source, ingested: d?.ingested_at, event: event ?? null, base, ...sourceBadge(d?.source, d?.ingested_at, ttlMin, d?.stale) });
}

export interface MixRow { label: string; value: number | null | undefined; title?: string; color?: string }

/** Horizontal weight bars (fractions); negative values (payables, shorts) drawn from zero in the "down" colour. */
export function mix(rows: MixRow[], fmt: (x: number) => string = (x) => pct(x, 1)): HTMLElement {
  const mx = Math.max(1e-9, ...rows.map((r) => Math.abs(r.value ?? 0)));
  return el("div", { class: "fd-mix" }, rows.map((r) => el("div", { class: "fd-mixrow", title: r.title ?? `${r.label}: ${r.value == null ? "—" : fmt(r.value)}` },
    el("span", {}, r.label),
    el("span", { class: "fd-bar" }, el("i", { style: { width: `${(Math.abs(r.value ?? 0) / mx) * 100}%`,
      background: (r.value ?? 0) < 0 ? "var(--down)" : r.color ?? "var(--accent)" } })),
    el("span", { class: "fd-num" }, r.value == null ? "—" : fmt(r.value)))));
}

const CLASS_NAMES: Record<string, [string, string]> = {
  equity: ["Ações", "Equities"], bdr: ["BDRs", "BDRs"], fund: ["Cotas de fundos", "Fund units"], government_bond: ["Títulos públicos", "Government bonds"],
  governmentBond: ["Títulos públicos", "Government bonds"], repo: ["Compromissadas", "Repos"], private_credit: ["Crédito privado", "Private credit"],
  privateCredit: ["Crédito privado", "Private credit"], bank_security: ["Títulos de bancos", "Bank securities"], bankSecurity: ["Títulos de bancos", "Bank securities"],
  foreign: ["Exterior", "Foreign"], derivative: ["Derivativos", "Derivatives"], cash: ["Caixa", "Cash"], receivable: ["Valores a receber", "Receivables"],
  payable: ["Valores a pagar", "Payables"], commodity: ["Commodities", "Commodities"], crypto: ["Cripto", "Crypto"], other: ["Outros", "Other"],
  fixedIncome: ["Renda fixa", "Fixed income"], fixed_income: ["Renda fixa", "Fixed income"],
};
export const className = (k: string | null | undefined) => (k ? t(...(CLASS_NAMES[k] ?? [k, k])) : "—");
export const ASSET_CLASSES = ["equity", "bdr", "fund", "governmentBond", "repo", "privateCredit", "bankSecurity", "foreign", "derivative",
  "cash", "receivable", "payable", "commodity", "crypto", "other"];

const REASONS: Record<string, [string, string]> = {
  confidential: ["posição confidencial", "confidential position"], noReport: ["sem carteira", "no portfolio"],
  staleReport: ["carteira longe do mês", "stale portfolio"], belowThreshold: ["peso pequeno demais", "weight too small"],
  depthLimit: ["muitos níveis", "too many levels"], cycle: ["ciclo (fundo já acima)", "cycle (fund already above)"],
  noComposition: ["sem carteira pública", "no public portfolio"], inconsistentReport: ["carteira não bate com o PL", "portfolio does not match net assets"],
  notFound: ["não reconhecido", "not recognised"], partial: ["só ações da CDA", "CDA equities only"],
};
export const reasonText = (r: string | null | undefined) => (r ? t(...(REASONS[r] ?? [r, r])) : "");
