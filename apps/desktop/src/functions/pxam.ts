// PXAM (worker: pxam.py). Fair-value pricing of Brazilian government bonds (ANBIMA indicative + buy/sell, Tesouro
// Direto, a Nelson-Siegel fit per family) and debentures (ANBIMA indicative and interval, Nelson-Siegel per index
// family): every source side by side, the composite (median), dispersion and a confidence grade.
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el, fill, table, tableExport, type Col } from "../ui";
import { card } from "./altdata";
import { comp, notesOf, signed } from "./bondkit";
import { errorsNote, source, tabs } from "./ratesxkit";

type Kind = "TPF" | "DEB";
const KINDS = [["TPF", "Títulos públicos", "Government bonds"], ["DEB", "Debêntures", "Debentures"]] as const;
const FAMS: [string, string, string][] = [["", "Todas", "All"], ["di_spread", "DI + spread", "DI + spread"], ["di_pct", "% do DI", "% of DI"],
  ["ipca", "IPCA +", "IPCA +"], ["pre", "Prefixadas", "Fixed rate"], ["igpm", "IGP-M +", "IGP-M +"]];
const FAM_LABEL: Record<string, [string, string]> = { pre: ["Prefixado", "Fixed"], ipca: ["IPCA +", "IPCA +"], igpm: ["IGP-M +", "IGP-M +"],
  lft: ["Selic (LFT)", "Selic (LFT)"], di_spread: ["DI + spread", "DI + spread"], di_pct: ["% do DI", "% of DI"] };

const rate = (x: number | null | undefined, d = 4) => (x == null ? "—" : num(x, d));
const pill = (c: string | null | undefined) =>
  c ? el("span", { class: `bk-pill ${c}`, title: t("confiança do valor justo", "fair-value confidence") },
    ({ alta: t("alta", "high"), media: t("média", "medium"), baixa: t("baixa", "low") } as Record<string, string>)[c] ?? c) : "—";

function fitText(models: Record<string, any> | null | undefined) {
  return Object.entries(models ?? {}).filter(([, m]) => m).map(([f, m]) => {
    const lab = FAM_LABEL[f] ? t(...FAM_LABEL[f]) : f;
    const rm = m.rmse != null ? ` · RMSE ${num(m.rmse * 100, 1)} bp` : "";
    return `${lab}: ${m.kind === "linear" ? t("reta", "linear") : "Nelson-Siegel"} (${m.n} ${t("títulos", "bonds")}${rm})`;
  }).join(" · ");
}

async function render(v: View) {
  let kind: Kind = (v.ctx.tails.map((x) => x.toUpperCase()).find((x) => x === "TPF" || x === "DEB") as Kind) ?? load<Kind>("pxam:kind", "TPF");
  let fam = load<string>("pxam:fam", "");
  let q = "";
  const out = el("div", { class: "alt-root" });
  v.body.replaceChildren(out);

  const draw = async () => {
    save("pxam:kind", kind);
    save("pxam:fam", fam);
    const search = el("input", { class: "field", type: "search", value: q, placeholder: t("código ou emissor", "code or issuer"), style: { width: "180px" } }) as HTMLInputElement;
    search.addEventListener("keydown", (e) => { if ((e as KeyboardEvent).key === "Enter") { q = search.value.trim(); draw(); } });
    const famSel = el("select", { class: "field" }, FAMS.map(([id, pt, en]) => el("option", { value: id, selected: id === fam }, t(pt, en)))) as HTMLSelectElement;
    famSel.addEventListener("change", () => { fam = famSel.value; draw(); });
    v.tool.replaceChildren(tabs(KINDS, kind, (k) => { kind = k; draw(); }), ...(kind === "DEB" ? [famSel, search] : []));
    fill(out, el("div", { class: "skeleton" }, el("div"), el("div")));
    try {
      const r: any = await api(`/api/pxam?${qs({ kind, index: kind === "DEB" ? fam || undefined : undefined, q: kind === "DEB" ? q || undefined : undefined })}`,
        { signal: v.signal, timeoutMs: 120_000 });
      kind === "TPF" ? showTpf(r) : showDeb(r);
      v.status({ source: r.source, event: r.date, ingested: r.ingested_at ?? null, badge: r.fixture ? "fixture" : r.stale ? "stale" : "fresh" });
    } catch (e) {
      fill(out, el("div", { class: "alt-note rx-err" }, String((e as Error).message ?? e)));
    }
  };

  function showTpf(r: any) {
    const cols: Col<any>[] = [
      { key: "kind", label: t("Título", "Bond") },
      { key: "maturity", label: t("Vencimento", "Maturity"), fmt: (x) => date(x) },
      { key: "years", label: t("Anos", "Years"), num: true, fmt: (x) => num(x, 2) },
      { key: "ask_rate", label: t("Venda ANBIMA", "ANBIMA sell"), num: true, fmt: (x) => rate(x) },
      { key: "bid_rate", label: t("Compra ANBIMA", "ANBIMA buy"), num: true, fmt: (x) => rate(x) },
      { key: "rate", label: t("Indicativa", "Indicative"), num: true, fmt: (x) => rate(x) },
      { key: "interval_bp", label: t("Intervalo (bp)", "Interval (bp)"), num: true, fmt: (x) => (x == null ? "—" : num(x, 1)),
        headTitle: t("Intervalo indicativo ANBIMA (máx − mín, D0)", "ANBIMA indicative interval (max − min, D0)") },
      { key: "td_sell_rate", label: t("TD venda", "TD sell"), num: true, fmt: (x) => rate(x, 2), headTitle: t("Tesouro Direto: taxa de resgate (venda)", "Tesouro Direto: sell (redemption) rate") },
      { key: "td_buy_rate", label: t("TD compra", "TD buy"), num: true, fmt: (x) => rate(x, 2), headTitle: t("Tesouro Direto: taxa de compra", "Tesouro Direto: buy rate") },
      { key: "model_rate", label: t("Modelo", "Model"), num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 4))) },
      { key: "residual_bp", label: t("Resíduo (bp)", "Residual (bp)"), num: true, fmt: (x) => signed(x, 1, t("taxa − curva (positivo = barato)", "yield − curve (positive = cheap)")) },
      { key: "composite_rate", label: t("Composto", "Composite"), num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 4), t("mediana das fontes", "median of the sources"))) },
      { key: "composite_pu", label: t("PU composto", "Composite PU"), num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 6))) },
      { key: "pu", label: t("PU ANBIMA", "ANBIMA PU"), num: true, fmt: (x) => num(x, 6) },
      { key: "dispersion_bp", label: t("Dispersão (bp)", "Dispersion (bp)"), num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 1))) },
      { key: "confidence", label: t("Confiança", "Confidence"), fmt: (x) => pill(x) },
    ];
    fill(out, 
      card(`${t("Títulos públicos — valor justo", "Government bonds — fair value")} · ${date(r.date)}`,
        el("div", { class: "bk-tbl tall" }, table(r.rows, cols, {}))),
      el("div", { class: "alt-note" }, el("b", {}, t("Curvas: ", "Curves: ")), fitText(r.models) || "—"),
      ...(r.sources ?? []).map((s: any) => source(s, s.fields)),
      ...notesOf(r.notes));
    v.setExport(() => tableExport("pxam_tpf", r.rows, cols));
  }

  function showDeb(r: any) {
    const cols: Col<any>[] = [
      { key: "code", label: t("Código", "Code") },
      { key: "name", label: t("Emissor", "Issuer") },
      { key: "family", label: t("Índice", "Index"), fmt: (x, row) => (FAM_LABEL[x] ? t(...FAM_LABEL[x]) : row.index_label ?? x ?? "—") },
      { key: "maturity", label: t("Vencimento", "Maturity"), fmt: (x) => date(x) },
      { key: "duration", label: t("Duration (DU)", "Duration (bd)"), num: true, fmt: (x) => (x == null ? "—" : num(x, 0)) },
      { key: "ask_rate", label: t("Venda", "Sell"), num: true, fmt: (x) => rate(x) },
      { key: "bid_rate", label: t("Compra", "Buy"), num: true, fmt: (x) => rate(x) },
      { key: "rate", label: t("Indicativa", "Indicative"), num: true, fmt: (x) => rate(x) },
      { key: "rate_min", label: t("Mín", "Min"), num: true, fmt: (x) => rate(x) },
      { key: "rate_max", label: t("Máx", "Max"), num: true, fmt: (x) => rate(x) },
      { key: "model_rate", label: t("Modelo", "Model"), num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 4))) },
      { key: "residual_bp", label: t("Resíduo (bp)", "Residual (bp)"), num: true, fmt: (x) => signed(x, 1, t("taxa − curva da família (positivo = barato)", "yield − family curve (positive = cheap)")) },
      { key: "composite_rate", label: t("Composto", "Composite"), num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 4), t("mediana das fontes", "median of the sources"))) },
      { key: "pu", label: "PU", num: true, fmt: (x) => num(x, 6) },
      { key: "pct_par", label: t("% PU par", "% of par"), num: true, fmt: (x) => (x == null ? "—" : num(x, 2)) },
      { key: "confidence", label: t("Confiança", "Confidence"), fmt: (x) => pill(x) },
    ];
    fill(out, 
      card(`${t("Debêntures — valor justo", "Debentures — fair value")} · ${date(r.date)} · ${r.count} ${t("papéis", "issues")}`,
        el("div", { class: "bk-tbl tall" }, table(r.rows, cols, {}))),
      errorsNote(Object.fromEntries((r.errors ?? []).map((e: string, i: number) => [String(i + 1), e]))),
      el("div", { class: "alt-note" }, el("b", {}, t("Curvas: ", "Curves: ")), fitText(r.models) || "—"),
      ...(r.sources ?? []).map((s: any) => source(s, s.fields)),
      ...notesOf(r.notes));
    v.setExport(() => tableExport("pxam_deb", r.rows, cols));
  }

  await draw();
}

register({
  name: "PXAM", title: ["Valor justo de títulos (composto)", "Bond fair value (composite)"], usage: "PXAM [TPF|DEB]", tails: ["TPF", "DEB"],
  examples: ["PXAM", "PXAM DEB"],
  help: [
    "Valor justo de títulos brasileiros comparando fontes gratuitas lado a lado: taxas indicativas e de compra/venda da ANBIMA, taxas do Tesouro Direto e uma curva Nelson-Siegel por família (prefixado, IPCA+, Selic; nas debêntures DI+, %DI, IPCA+, prefixado). O composto é a mediana das fontes disponíveis; a dispersão e o intervalo indicativo da ANBIMA dão a confiança (alta, média, baixa). Resíduo positivo = taxa acima da curva (papel barato). Não é BVAL nem cotação firme; preços por CUSIP do Treasury e de dealers não são gratuitos.",
    "Fair value of Brazilian bonds comparing free sources side by side: ANBIMA indicative and buy/sell rates, Tesouro Direto rates and a Nelson-Siegel curve per family (fixed rate, IPCA+, Selic; for debentures DI+, %DI, IPCA+, fixed). The composite is the median of the available sources; dispersion and the ANBIMA indicative interval give the confidence (high, medium, low). Positive residual = yield above the curve (cheap). Not BVAL nor a firm quote; per-CUSIP Treasury and dealer prices are not free.",
  ],
  render: (v) => render(v),
});
