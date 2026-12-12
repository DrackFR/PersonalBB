// DLIB (worker: dlib.py). Conventions library of the main interest-rate swaps, rate futures and government bonds: day
// counts, frequencies, index and fixing, spot and payment lags, calendar, business-day rule, contract terms and quotation,
// each with the public document it comes from. Static data; search by text and filter by family.
import { api, qs } from "../api";
import { register } from "../command";
import { t } from "../format";
import type { View } from "../types";
import { el, loading, showError } from "../ui";
import { tabs, tr } from "./ratesxkit";

const FAMS = [["ALL", "Todos", "All"], ["OIS", "OIS", "OIS"], ["IRS", "Swaps", "Swaps"], ["FUT", "Futuros", "Futures"], ["BOND", "Títulos", "Bonds"]] as const;
type Fam = (typeof FAMS)[number][0];

function entry(e: any, fields: Record<string, [string, string]>) {
  const items = Object.entries(e.fields as Record<string, string>).flatMap(([k, val]) => [el("dt", {}, tr(fields[k] ?? [k, k])), el("dd", {}, val)]);
  return el("div", { class: "rx-entry" },
    el("h4", {}, `${e.id} · ${tr(e.name)}`, el("span", { class: "rx-tag" }, e.currency)),
    el("dl", { class: "rx-dl" }, ...items),
    el("div", { class: "alt-src" }, `${t("Fonte", "Source")}: `, el("a", { href: e.source, target: "_blank", rel: "noopener noreferrer" }, new URL(e.source).hostname),
      ` · ${t("conferido em", "checked on")} ${e.checked}`));
}

register({
  name: "DLIB",
  title: ["Convenções de swaps, futuros e títulos", "Swap, futures and bond conventions"],
  usage: "DLIB [OIS|IRS|FUT|BOND] [texto]",
  tails: ["OIS", "IRS", "FUT", "BOND"],
  examples: ["DLIB", "DLIB OIS", "DLIB BRL", "DLIB FUT DI1"],
  aliases: ["SWDF", "IRDD", "IRDL"],
  help: [
    "Biblioteca de convenções: swaps OIS (SOFR, €STR, SONIA, TONA, SARON), swap EURIBOR, swaps B3 DI × pré e DI × IPCA, futuros de juros (DI1, SOFR 3M, Fed funds, T-Note 10A, Bund) e títulos públicos (Treasuries, LTN, NTN-F, NTN-B, Bund, Gilt, JGB): base de dias, frequência, índice e fixing, liquidação, calendário, ajuste de dia útil, contrato, tick e cotação, com o documento oficial de cada um. Filtre pela família ou escreva um texto (moeda, índice, código).",
    "Conventions library: OIS swaps (SOFR, €STR, SONIA, TONA, SARON), EURIBOR swap, B3 DI × fixed and DI × IPCA swaps, rate futures (DI1, 3M SOFR, Fed funds, 10Y T-Note, Bund) and government bonds (Treasuries, LTN, NTN-F, NTN-B, Bund, Gilt, JGB): day count, frequency, index and fixing, settlement, calendar, business-day rule, contract, tick and quotation, with each one's official document. Filter by family or type a text (currency, index, code).",
  ],
  async render(v: View) {
    const up = v.ctx.tails.map((x) => x.toUpperCase());
    const fam: Fam = (FAMS.map((x) => x[0]) as readonly string[]).find((f) => f !== "ALL" && up.includes(f)) as Fam ?? "ALL";
    const q = v.ctx.tails.filter((x) => !FAMS.some((f) => f[0] === x.toUpperCase())).join(" ");
    const input = el("input", { class: "field sm", type: "search", value: q, placeholder: t("buscar (moeda, índice, código)", "search (currency, index, code)") }) as HTMLInputElement;
    input.addEventListener("change", () => v.retail([...(fam !== "ALL" ? [fam] : []), ...input.value.split(/\s+/).filter(Boolean)]));
    v.tool.replaceChildren(tabs(FAMS, fam, (f) => v.retail([...(f !== "ALL" ? [f] : []), ...(q ? q.split(/\s+/) : [])])), input);
    loading(v, "DLIB");
    let d: any;
    try { d = await api(`/api/dlib?${qs({ family: fam === "ALL" ? "" : fam, q })}`, { signal: v.signal }); } catch (e) { return showError(v, e); }
    v.body.replaceChildren(el("div", { class: "alt-root" },
      el("div", { class: "alt-note" }, `${d.rows.length} ${t("produtos", "products")} · ${tr([d.note.pt, d.note.en])}`),
      d.rows.length ? el("div", { class: "rx-entries" }, ...d.rows.map((e: any) => entry(e, d.fields))) : el("div", { class: "alt-note" }, t("Nada encontrado.", "Nothing found."))));
    v.status({ source: t("documentos oficiais", "official documents"), event: d.checked });
  },
});
