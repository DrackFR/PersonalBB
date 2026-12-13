// Shared helpers of the bond analytics screens (oas.ts, pxam.ts, bondrv.ts, strnotes.ts, nim.ts, muni.ts): a persisted
// input form, key/value lists, provenance (curve, inputs, assumptions) and small formatters. No register() here.
import { date, num, t } from "../format";
import { load, save } from "../state";
import { el } from "../ui";
import "./bonds.css";

export type Txt = { pt: string; en: string };
export interface Field { key: string; label: [string, string]; kind?: "num" | "date" | "text" | "select"; options?: [string, string][];
  def?: string; width?: string; title?: [string, string]; show?: (v: Record<string, string>) => boolean }

export const tx = (x: Txt | null | undefined) => (x ? t(x.pt, x.en) : "");
export const pair = (x: string[] | null | undefined) => (x ? t(x[0], x[1] ?? x[0]) : "");

/** Input form whose values persist per screen key; `run(values)` on Enter, on the button or when a select changes. */
export function form(key: string, fields: Field[], run: (vals: Record<string, string>) => void, button?: [string, string]) {
  const saved = load<Record<string, string>>(key, {});
  const vals: Record<string, string> = Object.fromEntries(fields.map((f) => [f.key, saved[f.key] ?? f.def ?? ""]));
  const labels: [Field, HTMLElement][] = [];
  const refresh = () => labels.forEach(([f, lab]) => { lab.style.display = !f.show || f.show(vals) ? "" : "none"; });
  const go = () => { save(key, vals); run({ ...vals }); };
  const box = el("div", { class: "form bk-form" });
  for (const f of fields) {
    let input: HTMLInputElement | HTMLSelectElement;
    if (f.kind === "select") {
      input = el("select", { class: "field" }, (f.options ?? []).map(([val, lab]) => el("option", { value: val, selected: vals[f.key] === val }, lab))) as HTMLSelectElement;
    } else {
      input = el("input", { class: `field${f.kind === "num" ? " num" : ""}`, type: f.kind === "date" ? "date" : f.kind === "num" ? "number" : "text",
        step: "any", value: vals[f.key], style: { width: f.width ?? (f.kind === "date" ? "140px" : f.kind === "text" ? "190px" : "90px") } }) as HTMLInputElement;
    }
    input.addEventListener("change", () => { vals[f.key] = input.value; refresh(); if (f.kind === "select") go(); });
    input.addEventListener("input", () => { vals[f.key] = input.value; });
    const lab = el("label", { title: f.title ? t(...f.title) : undefined }, t(...f.label), input);
    labels.push([f, lab]);
    box.append(lab);
  }
  box.append(el("button", { class: "btn primary", onclick: go }, button ? t(...button) : t("Calcular", "Price")));
  box.addEventListener("keydown", (e) => (e as KeyboardEvent).key === "Enter" && go());
  refresh();
  return { box, go, vals };
}

export const query = (vals: Record<string, string>) => Object.fromEntries(Object.entries(vals).filter(([, x]) => x !== "" && x != null));

export const kv = (pairs: [string, string | Node | null | undefined][]) =>
  el("dl", { class: "kv" }, ...pairs.flatMap(([k, x]) => [el("dt", {}, k), el("dd", {}, x == null || x === "" ? "—" : x)]));

/** Curve, inputs, assumptions and the "theoretical value" label under a calculator result. */
export function provenance(r: { curve?: any; assumptions?: Txt[]; inputs?: Record<string, unknown>; label?: Txt; notes?: Txt[] }) {
  const c = r.curve;
  return el("div", { class: "bk-prov" },
    r.label ? el("div", { class: "rt-label", role: "note" }, tx(r.label)) : null,
    c ? el("div", { class: "alt-note" }, el("b", {}, t("Curva: ", "Curve: ")),
      [c.name, c.date ? date(c.date) : null, c.source, c.day_count, c.points ? `${c.points} ${t("vértices", "points")}` : null,
       c.fixture ? "FIXTURE" : null].filter(Boolean).join(" · ")) : null,
    r.inputs ? el("div", { class: "alt-note" }, el("b", {}, t("Entradas: ", "Inputs: ")),
      Object.entries(r.inputs).filter(([, x]) => x != null && x !== "").map(([k, x]) => `${k}=${typeof x === "number" ? num(x, 4) : String(x)}`).join(" · ")) : null,
    ...[...(r.assumptions ?? []), ...(r.notes ?? [])].map((a) => el("div", { class: "alt-note" }, "• " + tx(a))));
}

export const notesOf = (ns: Txt[] | null | undefined) => (ns ?? []).map((a) => el("div", { class: "alt-note" }, "• " + tx(a)));

/** Italic computed value (as fii.ts): title says "computed" unless given. */
export const comp = (text: string, title?: string) => el("span", { class: "rx-calc", title: title ?? t("calculado", "computed") }, text);
export const bpS = (x: number | null | undefined, d = 1) => (x == null || !Number.isFinite(x) ? "—" : `${x > 0 ? "+" : ""}${num(x, d)}`);
export const cls = (x: number | null | undefined) => (x == null ? "" : x > 0 ? "rx-up" : x < 0 ? "rx-down" : "");
export const signed = (x: number | null | undefined, d = 1, title?: string) => el("span", { class: `rx-calc ${cls(x)}`, title: title ?? t("calculado", "computed") }, bpS(x, d));
export const money = (x: number | null | undefined) =>
  x == null ? "—" : Math.abs(x) >= 1e9 ? `${num(x / 1e9, 2)} ${t("bi", "bn")}` : Math.abs(x) >= 1e6 ? `${num(x / 1e6, 1)} ${t("mi", "mn")}` : num(x, 0);
