// The start state of FII and FUND / FUNDO when the panel's security is not a fund of that kind (PETR4 FII): a field for the
// fund's ticker, a few examples and the list screen — instead of the worker's "does not look like a fund" error.
import { t } from "../format";
import type { View } from "../types";
import { el } from "../ui";

/** B3 fund units end in 11 (12…15 for rights and receipts); DEMO3/DEMO11 fixtures included. */
export const looksLikeFund = (sec: string | undefined) => !!sec && /^[A-Z0-9]{4}1[1-9][A-Z]?$/.test(sec);

export function fundStart(v: View, o: { fn: string; what: [string, string]; list: string; listLabel: [string, string]; examples: string[] }) {
  const sec = v.ctx.security ?? "";
  const input = el("input", { class: "field", placeholder: o.examples[0], style: { width: "120px" }, "aria-label": t("Ticker do fundo", "Fund ticker") }) as HTMLInputElement;
  const go = () => { const x = input.value.trim().toUpperCase(); if (x) v.run(`${x} ${o.fn}`); };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); go(); } });
  v.body.replaceChildren(el("div", { class: "empty" },
    el("div", {}, t(`${sec} não é ${o.what[0]}. Informe o ticker de um:`, `${sec} is not ${o.what[1]}. Enter the ticker of one:`)),
    el("div", { class: "ex" }, input, el("button", { class: "btn", onclick: go }, t("Abrir", "Open")), el("button", { class: "btn", onclick: () => v.run(o.list) }, t(...o.listLabel))),
    el("div", { class: "ex" }, ...o.examples.map((x) => el("button", { class: "chip", onclick: () => v.run(`${x} ${o.fn}`) }, `${x} ${o.fn}`)))));
  v.status({ source: "brapi Pro", base: t("sem fundo carregado", "no fund loaded") });
}
