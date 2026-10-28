// COMP: comparable-companies table on brapi Pro fundamentals (multiples, margins, peer median/mean).
import { api, qs } from "../api";
import { register } from "../command";
import { big, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";

interface Metric { key: string; pt: string; en: string; kind: "multiple" | "pct" | "money" | "price" | "count" | "text"; third_party: boolean }

// Row highlight classes are local to this panel (styles.css is shared; keep it untouched).
function ensureStyle() {
  if (document.getElementById("comp-style")) return;
  document.head.append(el("style", { id: "comp-style" },
    "table.grid tr.comp-target td { background: var(--select, var(--bg-raised)); font-weight: 600; }" +
    "table.grid tr.comp-agg td { background: var(--bg-raised); color: var(--text-secondary); }" +
    "table.grid tr.comp-agg td:first-child { font-weight: 600; }" +
    "table.grid td.comp-calc { font-style: italic; }" +
    "table.grid th.comp-3p, table.grid td.comp-3p { color: var(--text-muted); }"));
}

const fmtBy = (kind: Metric["kind"]) => (x: any) => {
  if (x === null || x === undefined) return null;
  switch (kind) {
    case "multiple": return `${num(x, 2)}x`;
    case "pct": return pct(x);
    case "money": return big(x);
    case "price": return num(x, 2);
    case "count": return num(x, 0);
    default: return String(x);
  }
};

const isTicker = (s: string) => /^[A-Z0-9]{4,6}[0-9]{1,2}[A-Z]?$/.test(s);

register({
  name: "COMP",
  title: ["Comparáveis (múltiplos)", "Comparable companies"],
  needsSecurity: true,
  aliases: ["RV"],
  usage: "COMP <ticker> [par par …] [n]",
  help: [
    "Tabela de comparáveis com dados da brapi Pro (requer BRAPI_TOKEN): preço, valor de mercado, EV, P/L, P/VP, EV/EBITDA, EV/Receita, dividend yield, ROE, ROIC, margens bruta/EBITDA/líquida e dívida líquida/EBITDA. Sem pares informados, usa empresas do mesmo setor da lista brapi, ordenadas pela proximidade do valor de mercado (uma classe de ação por empresa; um número na linha define quantos pares). Valores fornecidos pela brapi são usados como estão; quando a brapi traz os insumos mas não o índice, ele é calculado aqui e aparece em itálico (passe o mouse para ver). ROIC (NOPAT anual ÷ PL + dívida líquida) e dívida líquida/EBITDA são sempre calculados. Múltiplos negativos (ex.: P/L com prejuízo) ficam em branco, assim como dados ausentes — nunca zero. Mediana e média consideram só os pares; prêmio/desconto = alvo ÷ mediana − 1. Preço-alvo, recomendação e nº de analistas são consenso de terceiros repassado pela brapi, não estimativas próprias.",
    "Comparable-companies table on brapi Pro data (needs BRAPI_TOKEN): price, market cap, EV, P/E, P/B, EV/EBITDA, EV/Revenue, dividend yield, ROE, ROIC, gross/EBITDA/net margins and net debt/EBITDA. Without explicit peers it takes same-sector companies from brapi's asset list ranked by market-cap closeness (one share class per company; a number on the line sets how many peers). Values brapi provides are used as-is; when brapi has the inputs but not the ratio it is computed here and shown in italics (hover for details). ROIC (annual NOPAT ÷ equity + net debt) and net debt/EBITDA are always computed. Negative multiples (e.g. P/E with a loss) are blank, like missing data — never zero. Median and mean cover peers only; premium/discount = target ÷ median − 1. Target price, recommendation and analyst count are third-party consensus passed through by brapi, not in-house estimates.",
  ],
  async render(v) {
    ensureStyle();
    const peers = v.ctx.tails.filter(isTicker).filter((p) => p !== v.ctx.security);
    const nTail = v.ctx.tails.find((x) => /^\d{1,2}$/.test(x));
    const load = async (refresh = false) => {
      loading(v, "brapi Pro");
      try {
        const d = await api(`/api/comps/${v.ctx.security}?${qs({ peers: peers.join(","), n: nTail, refresh: refresh ? 1 : undefined })}`, { signal: v.signal });
        renderComps(v, d);
      } catch (e) {
        showError(v, e);
      }
    };
    v.tool.replaceChildren(el("button", { class: "btn", onclick: () => load(true), title: t("Ignorar cache e consultar a brapi", "Bypass cache and query brapi") },
      t("Atualizar", "Refresh")));
    await load();
  },
});

function renderComps(v: View, d: any) {
  if (!d.rows?.length) return emptyState(v, "Sem dados para comparar", "No data to compare");
  const metrics: Metric[] = d.metrics;
  const label = (m: Metric) => t(m.pt, m.en);
  const basisTitle = (r: any, k: string) =>
    r.basis?.[k] === "computed" ? t("Calculado internamente a partir de campos da brapi", "Computed in-house from brapi fields")
      : r.basis?.[k] === "provided" ? t("Fornecido pela brapi", "Provided by brapi") : undefined;
  const cols: Col<any>[] = [
    { key: "ticker", label: "Ticker", title: (r) => r.name ?? undefined },
    { key: "name", label: t("Empresa", "Company") },
    ...metrics.map((m): Col<any> => ({
      key: m.key, label: m.third_party ? `${label(m)} ³` : label(m), num: m.kind !== "text", fmt: fmtBy(m.kind),
      cls: (_, r) => [r.basis?.[m.key] === "computed" ? "comp-calc" : "", m.third_party ? "comp-3p" : ""].join(" "),
      title: (r) => [basisTitle(r, m.key), m.third_party ? t("Dado de terceiros (consenso via brapi)", "Third-party data (consensus via brapi)") : ""]
        .filter(Boolean).join(" · ") || undefined,
    })),
  ];
  const rows = d.rows;


  // Peer aggregates and the target's premium/discount, under the same columns (not sortable).
  const aggCols: Col<any>[] = cols.map((c) => ({ ...c, cls: undefined, title: undefined }));
  const premCols: Col<any>[] = aggCols.map((c) => c.key === "ticker" || c.key === "name" ? c
    : { ...c, fmt: (x: any) => (x == null ? null : (x > 0 ? "+" : "") + pct(x)), cls: (x: any) => signClass(x) });
  const med = { ticker: t("Mediana", "Median"), name: t(`pares (n=${d.peers.length})`, `peers (n=${d.peers.length})`), ...d.median };
  const mean = { ticker: t("Média", "Mean"), name: t("pares", "peers"), ...d.mean };
  const prem = { ticker: t("Prêmio", "Premium"), name: t(`${d.ticker} vs mediana`, `${d.ticker} vs median`), ...d.premium_vs_median };
  // Peer aggregates sit in the same table (footer rows): same columns and width, never sorted with the peers.
  const grid = table(rows, cols, { sortable: true, rowClass: (r) => (r.role === "target" ? "comp-target" : ""),
                                   footer: [{ rows: [med, mean], cols: aggCols, rowClass: () => "comp-agg" },
                                            { rows: [prem], cols: premCols, rowClass: () => "comp-agg" }] });

  const sel = d.selection ?? {};
  const notes = d.rows.flatMap((r: any) => (r.notes ?? []).map((n: string) => `${r.ticker}: ${n}`));
  fill(v.body,
    el("div", { class: "chips", style: { padding: "6px 8px" } },
      el("span", { class: "covchip" }, sel.method === "sector"
        ? t(`Pares por setor: ${sel.sector} · ${d.peers.length}/${sel.candidates} por proximidade de valor de mercado`,
            `Sector peers: ${sel.sector} · ${d.peers.length}/${sel.candidates} by market-cap closeness`)
        : t(`Pares informados: ${d.peers.length}`, `Explicit peers: ${d.peers.length}`)),
      d.missing?.length ? el("span", { class: "covchip", title: t("Sem dados na fonte", "No data from the source") },
        `${t("Sem dados", "No data")}: ${d.missing.join(", ")}`) : null,
      el("span", { class: "covchip", style: { fontStyle: "italic" } }, t("itálico = calculado", "italic = computed")),
      el("span", { class: "covchip" }, t("³ = terceiros (consenso via brapi)", "³ = third-party (consensus via brapi)")),
      notes.length ? el("span", { class: "covchip", title: notes.join("\n") }, `${notes.length} ${t("avisos", "warnings")}`) : null,
      ...(d.errors ?? []).map((e: string) => el("span", { class: "covchip down" }, e))),
    d.fixture ? el("div", { class: "note" }, t("Dados FICTÍCIOS (modo fixtures) — apenas para testar a interface.", "FICTIONAL data (fixtures mode) — UI testing only.")) : null,
    grid);

  v.subtitle(d.target?.name ?? d.ticker);
  v.setExport(() => {
    const main = tableExport(`${d.ticker}_comps`, rows, cols);
    const extra = tableExport("", [med, mean, prem], aggCols);
    return { ...main, rows: [...main.rows, ...extra.rows] };
  });
  v.status({ source: d.source, ingested: d.ingested_at,
             base: t("múltiplos LTM/último exercício; mediana só dos pares", "LTM/latest-FY multiples; median of peers only"),
             ...sourceBadge(d.source, d.ingested_at, 60 * 12, d.stale) });
}
