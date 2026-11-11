// Shared pieces of the ownership / fund screens (reference 20 and 16): Holders | Insiders | 13F tabs, the header line
// (ticker, name, muted facts), the register bar with its legend, stat cards, a section line with a control at the
// right, and the dotted-underline name used for rows that open something. Styles: ownership.css.
import { t } from "../format";
import type { View } from "../types";
import { el } from "../ui";
import "./ownership.css";

type Kid = Node | string | number | null | undefined | false;

/** An <i> whose custom properties are set the way CSS wants them (Object.assign(style) does not take `--x`). */
const swatch = (vars: Record<string, string>, title?: string) => {
  const i = el("i", { title });
  for (const [k, x] of Object.entries(vars)) i.style.setProperty(k, x);
  return i;
};

const TABS: [fn: string, pt: string, en: string][] = [["HDS", "Acionistas", "Holders"], ["INS", "Insiders", "Insiders"], ["HDSI", "13F", "13F"]];

/** `Holders | Insiders | 13F` segmented tabs: each runs the function on the same security (13F only exists for US ids). */
export function ownTabs(v: View, active: "HDS" | "INS" | "HDSI"): HTMLElement {
  const sec = v.ctx.security ?? "";
  const us = /\.US$/i.test(sec);
  return el("div", { class: "seg", role: "tablist" }, TABS.map(([fn, pt, en]) => {
    const off = fn === "HDSI" && !us;
    return el("button", { role: "tab", class: fn === active ? "on" : "", "aria-selected": fn === active ? "true" : "false", disabled: off ? true : undefined,
      title: off ? t("O 13F cobre só ações listadas nos EUA", "13F covers US-listed stocks only") : undefined,
      onclick: () => { if (fn !== active) v.run(`${sec} ${fn}`); } }, t(pt, en));
  }));
}

/** Header line: ticker bold, name muted, then facts as a muted label and its value. */
export function ownHead(ticker: string, name: string | null | undefined, facts: ([string, Kid, string?] | null | false | undefined)[] = []): HTMLElement {
  const fs = facts.filter((f): f is [string, Kid, string?] => !!f && f[1] != null && f[1] !== "");
  return el("div", { class: "own-head" },
    el("div", { class: "own-hd" }, el("span", { class: "own-tk" }, ticker), name && name !== ticker ? el("span", { class: "own-nm" }, name) : null),
    fs.length ? el("div", { class: "own-facts" }, fs.map(([k, x, tip]) => el("span", { title: tip }, el("span", { class: "own-fl" }, k), " ", el("b", {}, x)))) : null);
}

/** Section line: caps title at the left, an optional control (a `.seg`, a button) at the right. */
export const ownSect = (title: string, right?: Kid) => el("div", { class: "own-sect" }, el("span", { class: "cap" }, title), right ?? null);

export interface RegSeg { label: string; value: number | null | undefined; color: string }

/** The register bar: one stacked horizontal bar (fractions of 1) with a legend of squares and percentages. */
export function ownBar(title: string, note: string | null, segs: RegSeg[], fmt: (x: number) => string): HTMLElement | null {
  const ok = segs.filter((s) => s.value != null && s.value > 0);
  if (!ok.length) return null;
  const total = ok.reduce((s, x) => s + (x.value as number), 0) || 1;
  return el("div", { class: "own-reg" },
    el("div", { class: "own-sect own-sect-in" }, el("span", { class: "cap" }, title), note ? el("span", { class: "own-note" }, note) : null),
    el("div", { class: "own-regbar", role: "img", "aria-label": ok.map((s) => `${s.label} ${fmt(s.value as number)}`).join(", ") },
      ok.map((s) => swatch({ "--w": `${((s.value as number) / total) * 100}%`, "--c": s.color }, `${s.label} ${fmt(s.value as number)}`))),
    el("div", { class: "own-leg" }, ok.map((s) => el("span", {}, swatch({ "--c": s.color }), el("span", { class: "own-fl" }, s.label), " ", el("b", {}, fmt(s.value as number))))));
}

export type CardRow = [label: string, value: Kid, cls?: string, title?: string] | null | false | undefined;

/** Stat card: caps title (a note at the right), then label / value rows. A missing value shows "—". */
export function ownCard(title: string, rows: CardRow[], note?: string | null): HTMLElement {
  return el("div", { class: "card own-card" },
    el("div", { class: "card-h" }, el("span", {}, title), note ? el("span", {}, note) : null),
    rows.filter((r): r is Exclude<CardRow, null | false | undefined> => !!r).map(([k, x, cls, tip]) => {
      const missing = x === null || x === undefined || x === "";
      return el("div", { class: "kvt", title: missing ? t("Não disponível na fonte", "Not available from the source") : tip },
        el("span", {}, k), el("span", { class: missing ? "muted" : cls ?? "" }, missing ? "—" : x));
    }));
}

/** The card row (three across in a wide panel, stacked in a narrow one). */
export const ownCards = (...cards: (Node | null | false)[]) => el("div", { class: "own-cards" }, cards.filter((c): c is Node => !!c));

/** KPI tile (kit `.kpi`): label, value, foot; `calc` = computed in-house (value in italics). */
export function kpiTile(label: string, value: Kid, foot?: Kid, o: { cls?: string; title?: string; calc?: boolean; missing?: boolean } = {}): HTMLElement {
  return el("div", { class: `kpi${o.calc ? " calc" : ""}`, title: o.title },
    el("div", { class: "kpi-l" }, label), el("div", { class: `kpi-v ${o.missing ? "muted" : o.cls ?? ""}` }, value ?? "—"), foot ? el("div", { class: "kpi-f" }, foot) : null);
}

/** A table inside the screen's padding (the bordered table of reference 20). */
export const ownTable = (tbl: HTMLElement) => el("div", { class: "own-tbl" }, tbl);

/** `.seg` of buttons: `on` marks the selected one. */
export const segOf = (items: { label: string; on: boolean; run: () => void; title?: string }[]) =>
  el("div", { class: "seg" }, items.map((i) => el("button", { class: i.on ? "on" : "", "aria-pressed": i.on ? "true" : "false", title: i.title, onclick: i.run }, i.label)));
