// UNTC: energy unit converter (quantities, flows and prices per unit), computed in the window (untc-core.ts).
//   UNTC [valor] [de]        e.g. UNTC 1000 BBL, UNTC 2.5 MMBTU
import "./energy.css";
import { register } from "../command";
import { num, t } from "../format";
import type { View } from "../types";
import { el, fill, table } from "../ui";
import { convert, convertPrice, densityFromApi, digitsFor, PRODUCTS, UNITS, type Unit } from "./untc-core";

async function screen(v: View) {
  const words = v.ctx.tails;
  const number = words.map((w) => Number(w.replace(",", "."))).find((x) => Number.isFinite(x));
  const unit = words.map((w) => UNITS.find((u) => u.id.toUpperCase() === w.toUpperCase())).find(Boolean);
  const value = el("input", { class: "field sm", type: "number", step: "any", value: String(number ?? 1000), "aria-label": t("Valor", "Value") }) as HTMLInputElement;
  const from = el("select", { class: "field sm", "aria-label": t("De", "From") },
    ...UNITS.map((u) => el("option", { value: u.id }, t(u.pt, u.en)))) as HTMLSelectElement;
  const product = el("select", { class: "field sm", "aria-label": t("Produto", "Product") },
    ...PRODUCTS.map((p) => el("option", { value: p.id }, t(p.pt, p.en)))) as HTMLSelectElement;
  const api = el("input", { class: "field sm", type: "number", step: "0.1", value: "33", "aria-label": t("Grau API", "API gravity") }) as HTMLInputElement;
  const price = el("input", { type: "checkbox" }) as HTMLInputElement;
  from.value = unit?.id ?? "bbl";
  if (unit && ["MMBtu", "therm", "GJ", "MWh", "Mcf", "MMcf", "Bcf", "bcm", "ft3"].includes(unit.id)) product.value = "gas";
  const apiLabel = el("label", {}, t("Grau API", "API gravity"), api);
  const out = el("div", {});

  const paint = () => {
    const chosen = PRODUCTS.find((p) => p.id === product.value)!;
    const u = UNITS.find((x) => x.id === from.value)!;
    apiLabel.hidden = chosen.id !== "crude";
    const density = chosen.id === "crude" ? densityFromApi(Number(api.value)) : chosen.density;
    const x = value.value.trim() === "" ? NaN : Number(value.value);
    const asPrice = price.checked;
    const rows = UNITS.filter((to) => to.id !== u.id).flatMap((to: Unit) => {
      const y = (asPrice ? convertPrice : convert)(x, u, to, { density, ncv: chosen.ncv });
      return y == null ? [] : [{ id: to.id, unit: t(to.pt, to.en), value: y, kind: to.kind }];
    });
    fill(out,
      rows.length ? table(rows, [
        { key: "unit", label: asPrice ? t("Preço por", "Price per") : t("Unidade", "Unit") },
        { key: "value", label: t("Valor", "Value"), num: true, fmt: (y: number) => el("span", { class: "nrg-calc" }, num(y, digitsFor(y))) },
      ], { kit: false }) : el("div", { class: "empty" }, t("Digite um valor.", "Type a value.")),
      el("div", { class: "nrg-note" }, `${t("Densidade", "Density")}: ${density == null ? t("não se aplica", "not applicable") : `${num(density, density < 0.01 ? 5 : 3)} t/m³`} · ${t("poder calorífico inferior", "net heating value")}: ${num(chosen.ncv, 1)} GJ/t. ${t("Valores típicos (IPCC 2006); um carregamento real tem a sua própria especificação.", "Typical values (IPCC 2006); a real cargo has its own specification.")}`));
    v.setExport(() => ({ name: "conversao", header: [asPrice ? "price_per" : "unit", "value"], rows: rows.map((r) => [r.id, r.value]) }));
  };
  for (const c of [value, from, product, api, price]) c.addEventListener("input", paint);

  fill(v.body, el("div", { class: "nrg-wrap" },
    el("div", { class: "nrg-conv" },
      el("label", {}, t("Valor", "Value"), value), el("label", {}, t("De", "From"), from), el("label", {}, t("Produto", "Product"), product), apiLabel,
      el("label", {}, t("É um preço por unidade", "It is a price per unit"), price)),
    out));
  paint();
  v.status({ source: t("fatores fixos, calculado na janela", "fixed factors, computed in the window"), base: t("conversão de unidades", "unit conversion") });
}

register({
  name: "UNTC",
  title: ["Conversor de unidades de energia", "Energy unit converter"],
  usage: "UNTC [valor] [unidade]",
  examples: ["UNTC", "UNTC 1000 BBL", "UNTC 3 MMBTU"],
  help: [
    "Converte volume (barril, m³, galão, pés cúbicos, bcm), massa (t, libra) e energia (MMBtu, MWh, GJ, therm, boe, tep) entre si pela densidade e pelo poder calorífico do produto (o petróleo pelo grau API), fluxos (b/d, MMcf/d, Mtpa) e preços por unidade (US$/MMBtu em US$/MWh). Fatores típicos, calculados na janela.",
    "Converts volume (barrel, m³, gallon, cubic feet, bcm), mass (t, pound) and energy (MMBtu, MWh, GJ, therm, boe, toe) into one another through the product's density and heating value (crude by API gravity), flows (b/d, MMcf/d, Mtpa) and prices per unit (US$/MMBtu into US$/MWh). Typical factors, computed in the window.",
  ],
  render: screen,
});
