// CO2 — emitting assets and estimated emissions of a listed company (worker co2.py, Climate TRACE, CC BY 4.0, beta
// API) and a country's totals by sector. Owners link through a reviewed table or the LEI's GEM id (exact); name-search
// hits are listed for review only and never summed.
import { api } from "../api";
import { register } from "../command";
import { big, num, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, type Col } from "../ui";
import { box, boxHead, kvRow, kvStrip, pageTabs } from "../screen";
import { confBadge } from "./ids";

const tco2 = (x: number | null | undefined) => (x == null ? null : `${big(x)} t`);

register({
  name: "CO2",
  title: ["Emissões por ativo (Climate TRACE)", "Emissions by asset (Climate TRACE)"],
  needsSecurity: true,
  usage: "<TICKER> CO2",
  examples: ["PETR4 CO2", "VALE3 CO2", "CSNA3 CO2", "SUZB3 CO2"],
  help: [
    "Ativos emissores da empresa e emissões estimadas pelo Climate TRACE (t CO2e, GWP 100 anos, último ano do registro de cada ativo), por setor e país, e os totais do país por setor. A empresa liga-se ao dono no Climate TRACE só por uma tabela revisada à mão ou pelo id GEM que o GLEIF guarda no LEI (ligação exata); donos achados por nome aparecem como candidatos, sem somar. A soma é bruta por ativo: um ativo com vários donos conta inteiro (sem participação). API beta, volume baixo: até 25 ativos por empresa, guardados por 30 dias. Licença CC BY 4.0 — cite Climate TRACE.",
    "The company's emitting assets and Climate TRACE's emission estimates (t CO2e, 100-year GWP, latest year of each asset record), by sector and country, plus the country's totals by sector. The company links to its Climate TRACE owner only through a hand-reviewed table or the GEM id GLEIF stores on the LEI (exact link); owners found by name show as candidates, never summed. The sum is gross per asset: an asset with several owners counts whole (no ownership share). Beta API, low volume: up to 25 assets per company, kept for 30 days. Licence CC BY 4.0 — cite Climate TRACE.",
  ],
  async render(v) {
    loading(v, "Climate TRACE");
    try {
      const d = await api(`/api/co2/${encodeURIComponent(v.ctx.security!)}`, { signal: v.signal, timeoutMs: 180_000 });
      v.subtitle(d.name ?? v.ctx.security ?? "");
      v.status({ source: d.source });
      renderCo2(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

function renderCo2(v: View, d: any) {
  const strip = kvStrip([
    [t("Total (bruto)", "Total (gross)"), tco2(d.total_co2e_t)],
    [t("Ativos lidos", "Assets read"), d.assets_total != null ? `${d.assets_read ?? 0} / ${d.assets_total}` : null],
    [t("Ano", "Year"), d.years?.length ? d.years.join(", ") : null],
    [t("Donos ligados", "Linked owners"), String(d.owners?.length ?? 0)],
  ], d.method);
  const cols: Col<any>[] = [
    { key: "name", label: t("Ativo", "Asset") }, { key: "sector", label: t("Setor", "Sector") },
    { key: "type", label: t("Tipo", "Type") }, { key: "country", label: t("País", "Country") },
    { key: "co2e_t", label: "t CO2e", num: true, fmt: (x) => tco2(x), raw: (r) => r.co2e_t },
    { key: "year", label: t("Ano", "Year"), num: true },
    { key: "co_owners", label: t("Co-donos", "Co-owners"), fmt: (x) => (x?.length ? x.join(", ") : null) },
  ];
  const pageCountry = () => {
    const host = el("div", { class: "scr-page" });
    const input = el("input", { class: "field sm", value: "BRA", maxlength: "3", size: "4", title: t("País ISO-3", "ISO-3 country") }) as HTMLInputElement;
    const out = el("div", {});
    const go = () => {
      fill(out, el("div", { class: "scr-note" }, t("Carregando…", "Loading…")));
      api(`/api/co2/country/${encodeURIComponent(input.value.trim().toUpperCase() || "BRA")}`, { signal: v.signal, timeoutMs: 120_000 })
        .then((c) => fill(out,
          kvStrip([[t("País", "Country"), c.country], [t("Posição", "Rank"), c.rank != null ? `#${c.rank}` : null],
            ["t CO2e", tco2(c.co2e_t)], [t("% do mundo", "% of world"), c.world_co2e_t ? `${num(100 * c.co2e_t / c.world_co2e_t, 2)}%` : null],
            [t("Período", "Period"), c.since === c.to ? String(c.to) : `${c.since}–${c.to}`]]),
          table(c.sectors ?? [], [{ key: "sector", label: t("Setor", "Sector") }, { key: "co2e_t", label: "t CO2e", num: true, fmt: (x) => tco2(x) }]),
          el("div", { class: "scr-note" }, c.source)))
        .catch((e) => fill(out, el("div", { class: "err", role: "alert" }, String((e as Error).message))));
    };
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
    fill(host, el("div", { class: "chips" }, input, el("button", { class: "btn sm", onclick: go }, t("Ver", "Show"))), out);
    go();
    return host;
  };
  const sums = (o: Record<string, number> | undefined) => Object.entries(o ?? {}).map(([k, x]) => kvRow(k, tco2(x)));
  const { el: root } = pageTabs(v, [
    { label: t("Ativos", "Assets"), build: () => el("div", { class: "scr-page" },
      d.assets?.length ? table(d.assets, cols, { fit: true }) : el("div", { class: "empty" }, d.note ?? t("Sem ativos", "No assets")),
      d.truncated ? el("div", { class: "scr-note" }, t(`Lidos ${d.assets_read} de ${d.assets_total} ativos (limite da API beta).`, `Read ${d.assets_read} of ${d.assets_total} assets (beta API cap).`)) : null) },
    { label: t("Setor / país", "Sector / country"), build: () => el("div", { class: "scr-page" },
      box(boxHead(null, t("Por setor", "By sector")), ...sums(d.by_sector)), box(boxHead(null, t("Por país", "By country")), ...sums(d.by_country))) },
    { label: t("Ligações", "Links"), build: () => el("div", { class: "scr-page" },
      box(boxHead(null, t("Donos ligados", "Linked owners")),
        d.owners?.length ? table(d.owners, [{ key: "id", label: "GEM id" }, { key: "name", label: t("Dono", "Owner") },
          { key: "link", label: t("Ligação", "Link") }, { key: "confidence", label: t("Confiança", "Confidence"), fmt: (x) => confBadge(x) }])
          : el("div", { class: "empty" }, t("Nenhum", "None"))),
      d.candidates?.length ? box(boxHead(null, t("Candidatos (busca por nome — não somados)", "Candidates (name search — not summed)")),
        table(d.candidates, [{ key: "id", label: "GEM id" }, { key: "name", label: t("Nome", "Name") }])) : null,
      kvRow("LEI", d.lei), kvRow("GEM (GLEIF)", d.gem),
      ...(d.errors ?? []).map((e: string) => el("div", { class: "covchip down" }, e)),
      el("div", { class: "scr-note" }, t(`Tabela revisada em ${d.reviewed} · ${d.licence}`, `Table reviewed on ${d.reviewed} · ${d.licence}`))) },
    { label: t("País", "Country"), build: pageCountry },
  ], { key: "co2", strip });
  fill(v.body, root);
  v.setExport(() => ({ name: `CO2 ${v.ctx.security}`, header: cols.map((c) => c.key),
    rows: (d.assets ?? []).map((r: any) => cols.map((c) => (Array.isArray(r[c.key]) ? r[c.key].join("; ") : r[c.key] ?? null))) }));
}
