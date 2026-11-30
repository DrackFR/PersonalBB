// LOOK: look-through exposure. Carteira (default): the LEDGER holdings valued as EXPO does, every fund / ETF / FII
// opened to its final assets by brapi /api/v2/funds/exposure (weights only are sent), combined with the direct
// stocks — exposure by issuer (direct + via funds, with the paths), overlap between funds and direct positions,
// concentration (top-N, HHI), asset class, sector and country. Worker: funds2.py (/api/fundsv2/lookthrough; CVM CDA
// fallback). LOOK <positions> (e.g. LOOK BOVA11:50% PETR4:30% IVVB11:20%): the same for a typed set (public).
import { api, qs } from "../api";
import { register } from "../command";
import { date, sectorName, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { card, chip, className, count, kpi, mix, money, note, pc, reasonText, srcTag, status } from "./fundkit";

const POS = /^[A-Z0-9./-]+:[0-9.,]+%?$/;

register({
  name: "LOOK",
  aliases: ["LKTH", "XRAY"],
  title: ["Look-through da carteira (fundos abertos)", "Portfolio look-through (funds opened)"],
  tails: ["CARTEIRA"],
  usage: "LOOK [CARTEIRA]   ·   LOOK BOVA11:50% PETR4:30% IVVB11:20%   (ou valores: PETR4:3000)",
  examples: ["LOOK", "LOOK BOVA11:60% PETR4:40%", "EXPO"],
  help: [
    "Exposição final da carteira com os fundos abertos. Carteira (padrão): as posições abertas do LEDGER, avaliadas como no EXPO (último fechamento; USD pela PTAX; fundos guardados por CNPJ a quantidade × cota mais recente), e cada fundo, ETF, FII ou BDR de ETF aberto até os ativos finais pela brapi (/api/v2/funds/exposure, carteiras mensais da CVM e relatórios dos fundos do exterior, até 5 níveis). Só os PESOS vão à brapi, nunca os valores. Junta as classes de ações e os BDRs de cada empresa e soma a posição direta com a que vem pelos fundos: por emissor (direto + via fundos, com os caminhos: “via BOVA11 + fundos você tem X% em PETR”), sobreposição entre fundos e posições diretas, concentração (maior, top-5, top-10, HHI e número efetivo de emissores), classe de ativo, setor (nomes da brapi) e país. Cobertura: quanto chegou aos ativos finais, as partes que não abrem (confidenciais, sem carteira, pequenas demais) e a carteira mais antiga usada — as carteiras da CVM saem com meses de atraso. Ações dos EUA, cripto e macro ficam como linhas próprias. Sem a brapi, mostra as posições diretas e abre só os fundos cuja carteira (ações) já está carregada pelo FHLD; os demais ficam como uma linha. LOOK <posições>: o mesmo para uma lista digitada (TICKER:peso% ou TICKER:valor, CNPJ de fundo também).",
    "Final exposure of the portfolio with its funds opened. Portfolio (default): the open LEDGER positions, valued as in EXPO (last close; USD at PTAX; funds held by CNPJ at quantity × latest quota), and every fund, ETF, REIT or ETF BDR opened to its final assets by brapi (/api/v2/funds/exposure, CVM monthly portfolios and the reports of foreign funds, up to 5 levels). Only WEIGHTS go to brapi, never the values. Joins each company's share classes and BDRs and adds the direct position to what comes through funds: by issuer (direct + via funds, with the paths: “through BOVA11 + funds you hold X% in PETR”), overlap between funds and direct positions, concentration (largest, top-5, top-10, HHI and effective number of issuers), asset class, sector (brapi's names) and country. Coverage: how much reached final assets, the parts that do not open (confidential, no portfolio, too small) and the oldest portfolio used — CVM portfolios come out months late. US stocks, crypto and macro stay as their own lines. Without brapi it shows the direct positions and opens only the funds whose (equity) portfolio FHLD has already loaded; the others stay one line. LOOK <positions>: the same for a typed list (TICKER:weight% or TICKER:value, fund CNPJ too).",
  ],
  async render(v) {
    const typed = v.ctx.tails.filter((x) => POS.test(x));
    const input = el("input", { class: "field wide", placeholder: "BOVA11:50% PETR4:30% IVVB11:20%", value: typed.join(" "),
      "aria-label": t("Posições (TICKER:peso% ou TICKER:valor)", "Positions (TICKER:weight% or TICKER:value)") }) as HTMLInputElement;
    const go = () => { const xs = input.value.trim().toUpperCase().split(/[\s,;]+/).filter((x) => POS.test(x)); if (xs.length) v.retail(xs); };
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); go(); } });
    v.tool.replaceChildren(chip(t("Carteira", "Portfolio"), !typed.length, () => v.retail([]),
      t("As posições abertas do LEDGER (dados pessoais)", "The open LEDGER positions (personal data)")), input, el("button", { class: "btn", onclick: go }, t("Abrir lista", "Open list")),
      el("span", { class: "fd-gap" }), el("button", { class: "btn sm", onclick: () => v.run("EXPO") }, "EXPO"),
      el("button", { class: "btn sm", onclick: () => v.run("FCOMP CARTEIRA") }, t("Composição dos fundos", "Fund holdings")));
    loading(v, "brapi — /api/v2/funds/exposure");
    try {
      if (typed.length) {
        const d = await api(`/api/fundsv2/exposure?${qs({ positions: typed.join(","), limit: 300 })}`, { signal: v.signal, timeoutMs: 120_000 });
        return draw(v, fromExplicit(d), false);
      }
      const d = await api(`/api/fundsv2/lookthrough?${qs({})}`, { signal: v.signal, timeoutMs: 180_000 });
      if (d.empty) return emptyState(v, "Sem posições — registre operações em LEDGER", "No holdings — record trades in LEDGER", ["LEDGER"]);
      draw(v, d, true);
    } catch (e) {
      showError(v, e);
    }
  },
});

/** The public /exposure answer (brapi's own shape, normalised) in the look-through shape. */
function fromExplicit(r: any): any {
  const d = r.data ?? {};
  const companies = (d.companies ?? []).map((c: any) => {
    const own = new Set([...(c.b3_symbols ?? []), c.symbol]);
    const direct = (c.paths ?? []).filter((p: any) => own.has(p.input) && !(p.via ?? []).length).reduce((s: number, p: any) => s + (p.weight ?? 0), 0);
    const vias = [...new Set((c.paths ?? []).filter((p: any) => !own.has(p.input) || (p.via ?? []).length).map((p: any) => p.input))];
    return { ...c, direct_weight: direct, indirect_weight: Math.max(0, (c.weight ?? 0) - direct), via_inputs: vias };
  });
  return {
    ...r, companies, value: d.total_value, n: (d.inputs ?? []).length,
    overlap: companies.filter((c: any) => (c.direct_weight > 1e-12 && c.indirect_weight > 1e-12) || c.via_inputs.length >= 2),
    by_class: (d.asset_classes ?? []).map((x: any) => ({ ...x, id: x.asset_class })),
    by_sector: (d.sectors ?? []).map((x: any) => ({ ...x, id: x.sector })), by_country: (d.countries ?? []).map((x: any) => ({ ...x, id: x.country })),
    inputs: (d.inputs ?? []).map((i: any) => ({ ticker: i.symbol ?? i.cnpj ?? i.id, name: i.name, kind: i.kind, weight: i.weight, value: i.value,
      resolved: i.resolved, reference_date: i.reference_date, reason: i.reason, sent: true })),
    coverage: d.coverage ?? {}, totals: d.totals ?? {}, concentration: conc(companies.map((c: any) => c.weight ?? 0)), source_used: "brapi",
  };
}

function conc(ws: number[]) {
  const s = ws.filter((w) => w > 0).sort((a, b) => b - a);
  const hhi = s.reduce((a, w) => a + w * w, 0);
  return { hhi, effective_n: hhi ? 1 / hhi : null, top1: s[0] ?? null, top5: s.slice(0, 5).reduce((a, w) => a + w, 0), top10: s.slice(0, 10).reduce((a, w) => a + w, 0) };
}

const KIND: Record<string, [string, string]> = {
  localFund: ["fundo", "fund"], etfBdr: ["BDR de ETF", "ETF BDR"], singleAsset: ["ativo único", "single asset"], stock: ["ação", "stock"],
  bdr: ["BDR", "BDR"], fund: ["fundo", "fund"], unknown: ["?", "?"], local: ["local (sem abertura)", "local (not opened)"], direct: ["direta", "direct"],
};

function sentence(c: any): HTMLElement {
  const name = c.symbol ? `${c.name} (${(c.b3_symbols ?? [c.symbol]).join("/")})` : c.name;
  const vias = (c.via_inputs ?? []) as string[];
  const parts = [c.direct_weight > 1e-12 ? t("direto", "direct") : null, ...vias].filter(Boolean).join(" + ");
  return el("div", {}, t("Via ", "Through "), el("span", { class: "fk-via" }, parts), t(" você tem ", " you hold "), el("b", {}, pc(c.weight, 2)),
    t(" em ", " in "), el("b", {}, name), c.direct_weight > 1e-12 ? el("span", { class: "fk-via" },
      t(` (direto ${pc(c.direct_weight, 2)}, pelos fundos ${pc(c.indirect_weight, 2)})`, ` (direct ${pc(c.direct_weight, 2)}, via funds ${pc(c.indirect_weight, 2)})`)) : null);
}

function draw(v: View, d: any, portfolio: boolean) {
  v.subtitle(portfolio ? t("Carteira (LEDGER)", "Portfolio (LEDGER)") : t("Lista digitada", "Typed list"));
  const comps: any[] = d.companies ?? [];
  const c = d.concentration ?? {};
  const cov = d.coverage ?? {};
  const tot = d.totals ?? {};
  const pathText = (r: any) => (r.paths ?? []).map((p: any) => `${p.input}${(p.via ?? []).length ? ` → ${(p.via ?? []).map((x: any) => x.symbol ?? x.name).join(" → ")}` : ""}: ${pc(p.weight, 3)}`).join("\n");
  const cols: Col<any>[] = [
    { key: "name", label: t("Emissor", "Issuer"), title: (r) => `${r.name}\n${(r.b3_symbols ?? []).join(", ")}${r.isin ? ` · ${r.isin}` : ""}\n${pathText(r)}` },
    { key: "symbol", label: "Ticker", fmt: (x, r) => (r.b3_symbols?.length ? r.b3_symbols.join("/") : x ?? "—") },
    { key: "sector", label: t("Setor", "Sector"), fmt: (x) => (x ? sectorName(x) : "—") },
    { key: "country", label: t("País", "Country"), fmt: (x) => x ?? "—" },
    { key: "weight", label: t("Peso", "Weight"), num: true, fmt: (x) => pc(x, 2) },
    ...(d.value != null ? [{ key: "value", label: t("Valor", "Value"), num: true, fmt: (x: any) => money(x) } as Col<any>] : []),
    { key: "direct_weight", label: t("Direto", "Direct"), num: true, fmt: (x) => (x ? pc(x, 2) : "—") },
    { key: "indirect_weight", label: t("Via fundos", "Via funds"), num: true, fmt: (x) => (x ? pc(x, 2) : "—") },
    { key: "via_inputs", label: t("Caminhos", "Paths"), fmt: (x, r) => [(r.direct_weight ?? 0) > 1e-12 ? t("direto", "direct") : null, ...(x ?? [])].filter(Boolean).join(" + ") || "—",
      title: (r) => pathText(r) },
  ];
  const inCols: Col<any>[] = [
    { key: "ticker", label: t("Posição", "Holding"), title: (r) => r.name ?? r.ticker },
    { key: "kind", label: t("Tipo", "Kind"), fmt: (x) => (x ? t(...(KIND[x] ?? [x, x])) : "—") },
    { key: "weight", label: t("Peso", "Weight"), num: true, fmt: (x) => pc(x, 2) },
    ...(d.value != null ? [{ key: "value", label: t("Valor", "Value"), num: true, fmt: (x: any) => money(x) } as Col<any>] : []),
    { key: "resolved", label: t("Aberto", "Opened"), num: true, fmt: (x) => pc(x, 1), headTitle: t("Parte da posição que chegou aos ativos finais", "Share of the holding that reached final assets") },
    { key: "reference_date", label: t("Carteira de", "Portfolio as of"), fmt: (x) => (x ? date(x) : "—") },
    { key: "reason", label: t("Motivo", "Reason"), fmt: (x) => reasonText(x) || "" },
    ...(portfolio ? [{ key: "valuation", label: t("Avaliação", "Valuation"), fmt: (x: any) => x ?? "—" } as Col<any>] : []),
  ];
  const unres: any[] = cov.unresolved ?? [];
  const overlap: any[] = d.overlap ?? [];
  fill(v.body, el("div", { class: "fd-root" },
    el("div", { class: "fk-head" }, el("span", {}, t("Fonte", "Source"), srcTag(d)),
      cov.oldest_reference_date ? el("span", {}, t("carteira mais antiga usada: ", "oldest portfolio used: "), el("b", {}, date(cov.oldest_reference_date))) : null,
      d.as_of ? el("span", {}, t("posições em ", "holdings as of "), el("b", {}, date(d.as_of))) : null),
    d.source_used === "fallback" ? note(`Sem a brapi (${d.brapi_error ?? ""}): posições diretas e só os fundos cuja carteira (ações) o FHLD já carregou da CVM.`,
      `Without brapi (${d.brapi_error ?? ""}): direct positions and only the funds whose (equity) portfolio FHLD has already loaded from CVM.`, true) : null,
    el("div", { class: "kpis sm fd-kpis" },
      d.value != null ? kpi(t("Valor", "Value"), money(d.value), `${count(d.n)} ${t("posições", "holdings")}`) : null,
      d.funds_weight != null ? kpi(t("Em fundos", "In funds"), pc(d.funds_weight, 1), t("ETFs, FIIs e fundos", "ETFs, REITs and funds")) : null,
      kpi(t("Aberto", "Resolved"), pc(cov.resolved, 1), t("chegou aos ativos finais", "reached final assets")),
      kpi(t("Emissores", "Issuers"), count(tot.companies_count ?? comps.length), tot.companies_weight != null ? t(`${pc(tot.companies_weight, 0)} em empresas`, `${pc(tot.companies_weight, 0)} in companies`) : null),
      kpi(t("Maior emissor", "Largest issuer"), pc(c.top1, 1), comps[0]?.name ?? null),
      kpi(t("Top 5 / top 10", "Top 5 / top 10"), `${pc(c.top5, 0)} / ${pc(c.top10, 0)}`),
      kpi("HHI", c.hhi == null ? "—" : String(Math.round(c.hhi * 10000)), c.effective_n ? t(`nº efetivo ${c.effective_n.toFixed(1)}`, `effective N ${c.effective_n.toFixed(1)}`) : null, "",
        t("Herfindahl por emissor, Σ peso² × 10 000", "Herfindahl by issuer, Σ weight² × 10,000"))),
    overlap.length ? card(t("Sobreposição: o mesmo emissor por mais de um caminho", "Overlap: the same issuer through more than one path"),
      el("div", { class: "fk-say" }, overlap.slice(0, 12).map(sentence))) : null,
    card(t("Exposição por emissor (direto + via fundos) · passe o mouse para os caminhos", "Exposure by issuer (direct + via funds) · hover for the paths"),
      table(comps, cols, { sortable: true, numbered: true, sec: (r) => r.symbol ?? null }),
      tot.other_companies_weight > 1e-6 ? note(`Outras empresas fora da lista: ${pc(tot.other_companies_weight, 2)}.`, `Other companies not listed: ${pc(tot.other_companies_weight, 2)}.`) : null),
    el("div", { class: "fd-cols" },
      card(t("Classe de ativo", "Asset class"), mix((d.by_class ?? []).map((b: any) => ({ label: b.pt ? t(b.pt, b.en) : className(b.id), value: b.weight })))),
      card(t("Setor", "Sector"), mix((d.by_sector ?? []).slice(0, 14).map((b: any) => ({ label: sectorName(b.sector ?? b.id), value: b.weight }))),
        d.sector_basis ? note(`Setores: ${d.sector_basis}.`, `Sectors: ${d.sector_basis}.`) : null),
      (d.by_country ?? []).length ? card(t("País", "Country"), mix((d.by_country ?? []).slice(0, 10).map((b: any) => ({ label: b.country_name ?? b.country ?? b.id, value: b.weight })))) : null),
    card(t("Posições e quanto de cada uma foi aberto", "Holdings and how much of each was opened"), table(d.inputs ?? [], inCols, { sortable: true })),
    unres.length ? card(t("Partes que não abrem", "Parts that do not open"), table(unres, [
      { key: "name", label: t("Parte", "Part"), fmt: (x, r) => x ?? r.symbol ?? r.id },
      { key: "via", label: t("Por", "Through"), fmt: (x) => (x ?? []).join(" → ") || "—" },
      { key: "weight", label: t("Peso", "Weight"), num: true, fmt: (x) => pc(x, 3) },
      { key: "reason", label: t("Motivo", "Reason"), fmt: (x) => reasonText(x) },
    ], { sortable: true })) : null,
    (d.local ?? []).length && d.source_used !== "fallback" ? note(`Sem abertura (linhas próprias): ${(d.local ?? []).join(", ")}.`, `Not opened (own lines): ${(d.local ?? []).join(", ")}.`) : null,
    (d.unpriced ?? []).length ? note(`Sem preço, fora do cálculo: ${d.unpriced.join(", ")}.`, `No price, left out: ${d.unpriced.join(", ")}.`, true) : null,
    (d.excluded ?? []).length ? note(`Moedas fora de BRL/USD, fora do cálculo: ${d.excluded.join(", ")}.`, `Currencies other than BRL/USD, left out: ${d.excluded.join(", ")}.`, true) : null,
    portfolio ? note("Pesos sobre o valor investido (caixa fora), avaliado como no EXPO. Só os pesos foram enviados à brapi. As carteiras da CVM têm meses de atraso: veja a data de cada uma.",
      "Weights of the invested value (cash left out), valued as in EXPO. Only the weights were sent to brapi. CVM portfolios are months late: see each one's date.") : null));
  v.setExport(() => tableExport("lookthrough_emissores", comps, cols));
  status(v, d, portfolio ? t("look-through da carteira", "portfolio look-through") : t("look-through de uma lista", "look-through of a list"), cov.oldest_reference_date, 60 * 12);
}
