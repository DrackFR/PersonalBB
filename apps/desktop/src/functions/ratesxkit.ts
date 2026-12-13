// Shared pieces of the free rates functions (RFR, BTMM, ILBE, FWCM, GC3D, ICVS, COC, HZ1, ASW, PDH1, GY, SOVM, WIR, DLIB;
// no register: a helper module). Formatting of % and bp, the tab strip, the source footer, a heat-map grid for matrices
// and surfaces; the pure helpers live in ratesx-core.ts (tests/ratesx-core.test.ts).
import { date, num, t } from "../format";
import { el } from "../ui";
import { seg } from "./macrokit";
import { heatLevel, range } from "./ratesx-core";
import "./altdata.css";
import "./ratesx.css";

export { dcLabel, heatLevel, pick, range, tailValue, tenorLabel, tradeQuery } from "./ratesx-core";

export type Pair = [string, string] | string[];
export const tr = (p: Pair | null | undefined) => (p ? t(p[0], p[1] ?? p[0]) : "");

/** "4.25%" with `d` decimals; "—" for blank. */
export const pc = (x: number | null | undefined, d = 2) => (x == null || !Number.isFinite(x) ? "—" : `${num(x, d)}%`);
/** Signed basis points: "+12.5". */
export const bp = (x: number | null | undefined, d = 1) =>
  x == null || !Number.isFinite(x) ? "—" : `${x > 0 ? "+" : ""}${num(x, d)}`;
export const n = (x: number | null | undefined, d = 2) => (x == null || !Number.isFinite(x) ? "—" : num(x, d));
/** Computed values are shown in italics (as FII does). */
export const calc = (text: string, title?: string) => el("span", { class: "rx-calc", title: title ?? t("calculado", "computed") }, text);
export const signCls = (x: number | null | undefined) => (x == null ? "" : x > 0 ? "rx-up" : x < 0 ? "rx-down" : "");

export function tabs<T extends string>(items: readonly (readonly [T, string, string])[], cur: T, go: (x: T) => void) {
  return seg(items.map(([id, pt, en]) => ({ label: t(pt, en), on: id === cur, run: () => go(id) })));
}

export function source(d: { source?: string | null; url?: string | null; ingested_at?: string | null; stale?: boolean | null; fixture?: boolean },
  extra?: string) {
  return el("div", { class: "alt-src" }, d.fixture ? el("span", { class: "badge fixture" }, "FIXTURE") : null,
    `${t("Fonte", "Source")}: ${d.source ?? "—"}`,
    d.ingested_at ? ` · ${t("ingerido", "ingested")} ${date(d.ingested_at)} ${String(d.ingested_at).slice(11, 16)}` : "",
    d.stale ? ` · ${t("cópia antiga (falha na atualização)", "old copy (refresh failed)")}` : "",
    extra ? ` · ${extra}` : "",
    d.url ? [" · ", el("a", { href: d.url, target: "_blank", rel: "noopener noreferrer" }, "↗")] : "");
}

export const errorsNote = (errors: Record<string, string> | null | undefined) => {
  const e = Object.entries(errors ?? {});
  return e.length ? el("div", { class: "alt-note rx-err" }, `${t("Indisponível", "Unavailable")}: ${e.map(([k, v]) => `${k} — ${v}`).join(" · ")}`) : null;
};

/** Heat-map grid: row labels × column labels, cells coloured from low (series-2) to high (series-6) on the shared range. */
export function heatGrid(rowLabels: string[], colLabels: string[], values: (number | null)[][], fmt: (x: number | null) => string,
  opts: { corner?: string; compact?: boolean; title?: (r: number, c: number) => string } = {}) {
  const rg = range(values);
  const head = el("tr", {}, el("th", {}, opts.corner ?? ""), ...colLabels.map((c) => el("th", {}, c)));
  const body = rowLabels.map((rl, i) => el("tr", {}, el("th", {}, rl), ...colLabels.map((_, j) => {
    const x = values[i]?.[j] ?? null;
    const lvl = x == null || !rg ? null : heatLevel(x, rg[0], rg[1]);
    const style = lvl == null ? {} : { background: `color-mix(in srgb, var(--series-6) ${Math.round(lvl * 55)}%, color-mix(in srgb, var(--series-2) ${Math.round((1 - lvl) * 35)}%, transparent))` };
    return el("td", { class: x == null ? "rx-blank" : "", style, title: opts.title?.(i, j) ?? "" }, fmt(x));
  })));
  return el("div", { class: `rx-heatwrap${opts.compact ? " rx-compact" : ""}` }, el("table", { class: "rx-heat" }, el("thead", {}, head), el("tbody", {}, ...body)));
}
