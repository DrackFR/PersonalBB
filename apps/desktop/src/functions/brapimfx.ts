import { api, qs } from "../api";
import { register } from "../command";
import { num, t } from "../format";
import { el } from "../ui";

interface Valuation {
  ticker: string;
  currency: string;
  value: number | null;
  value_brl: number | null;
  quote: Provenance;
  fx: Provenance;
}

interface Provenance {
  source_used: string;
  source?: string;
  brapi_error?: string;
}

const catalogues = [
  { name: "Macro", endpoint: "macro", filter: "q", key: "results" },
  { name: "C?mbio", endpoint: "currency", filter: "search", key: "currencies" },
  { name: "Cripto", endpoint: "crypto", filter: "search", key: "coins" },
];

function sourceTag(row: Provenance) {
  return el("span", { title: row.brapi_error ?? "" }, row.source ?? row.source_used);
}

register({
  name: "BRMFX",
  title: ["Macro, c?mbio e cripto da brapi", "brapi macro, FX and crypto"],
  usage: "BRMFX [FX|CRYPTO] [PORT]",
  tails: ["FX", "CRYPTO", "PORT"],
  help: ["Pesquise s?ries, pares cambiais e moedas digitais. Em c?mbio e cripto, Carteira avalia as posi??es do LEDGER.",
         "Search series, currency pairs and coins. In FX and crypto, Portfolio values LEDGER positions."],
  render(v) {
    const select = el("select", { "aria-label": t("Mercado", "Market") },
      ...catalogues.map((c, i) => el("option", { value: String(i) }, c.name))) as HTMLSelectElement;
    const search = el("input", { class: "bb-amber-input", placeholder: t("Buscar", "Search"),
      "aria-label": t("Buscar", "Search") }) as HTMLInputElement;
    const scope = el("input", { type: "checkbox" }) as HTMLInputElement;
    const tails = v.ctx.tails.map((tail) => tail.toUpperCase());
    select.value = tails.includes("FX") ? "1" : tails.includes("CRYPTO") ? "2" : "0";
    scope.checked = tails.includes("PORT");
    const toggle = el("label", { class: "bb-opt" }, scope, t("Carteira", "Portfolio"));
    const button = el("button", { type: "submit" }, t("Consultar", "Apply"));
    const form = el("form", {}, select, search, toggle, button);
    v.tool.replaceChildren(form);
    let generation = 0;

    async function load() {
      const current = ++generation;
      const catalog = catalogues[Number(select.value)];
      const portfolio = catalog.endpoint !== "macro" && scope.checked;
      toggle.hidden = catalog.endpoint === "macro";
      search.disabled = portfolio;
      const endpoint = portfolio ? catalog.endpoint : catalog.endpoint + "/available";
      const query: Record<string, string> = portfolio ? { scope: "portfolio" } : { [catalog.filter]: search.value.trim() };
      v.body.replaceChildren(el("p", {}, t("Carregando?", "Loading?")));
      try {
        const data = await api(`/api/brapi/${endpoint}?${qs(query)}`, { signal: v.signal, timeoutMs: 60_000 });
        if (current !== generation || v.signal.aborted) return;
        if (portfolio) {
          const rows: Valuation[] = data.rows;
          const exposure = Object.entries<{ value: number | null; value_brl: number | null }>(data.exposure);
          v.body.replaceChildren(el("p", {}, `BRL ${num(data.value_brl)}`),
            el("ul", {}, ...exposure.map(([currency, value]) => el("li", {},
              `${currency} ${num(value.value)} ? BRL ${num(value.value_brl)}`))),
            el("table", { class: "bb-table" },
              el("thead", {}, el("tr", {}, ...["Ativo", "Moeda", "Valor local", "Valor BRL", "Cota??o", "C?mbio"]
                .map((label) => el("th", {}, label)))),
              el("tbody", {}, ...rows.map((r) => el("tr", {}, el("td", {}, r.ticker), el("td", {}, r.currency),
                el("td", {}, num(r.value)), el("td", {}, num(r.value_brl)),
                el("td", {}, sourceTag(r.quote)), el("td", {}, sourceTag(r.fx)))))));
        } else {
          const items: Array<string | { slug?: string; name: string; currency?: string }> = data[catalog.key] ?? [];
          v.body.replaceChildren(sourceTag(data), el("ul", {}, ...items.map((item) => {
            const command = typeof item === "string" ? `DES ${item}-USD.CRYPTO`
              : item.slug ? `SERIES BRAPI:${item.slug}`
              : /^[A-Z]{3}-[A-Z]{3}$/.test(item.name) ? `FXCA ${item.name.replace("-", "")}` : "";
            const label = typeof item === "string" ? item : [item.slug, item.name, item.currency].filter(Boolean).join(" ? ");
            return el("li", {}, command ? el("button", { type: "button", class: "btn sm", onclick: () => v.run(command) }, label) : label);
          })));
        }
      } catch (error) {
        if (current === generation && !v.signal.aborted) v.body.replaceChildren(el("p", {}, String(error)));
      }
    }
    form.addEventListener("submit", (event) => { event.preventDefault(); void load(); });
    select.addEventListener("change", () => { void load(); });
    scope.addEventListener("change", () => { void load(); });
    void load();
  },
});
