// GOVC — government contracts and payments to a listed company (worker govcontracts.py): PNCP (every sphere, keyless)
// and the Portal da Transparência (federal contracts and payments, free key PORTAL_TRANSPARENCIA_KEY in SOURCES).
// Summary of contracts in force and signed in the last 12 months next to the last annual revenue (CVM DFP) when known.
import { api } from "../api";
import { register } from "../command";
import { big, date, num, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, type Col } from "../ui";
import { box, boxHead, kvRow, kvStrip, pageTabs } from "../screen";

const brl = (x: number | null | undefined) => (x == null ? null : `R$ ${big(x)}`);

register({
  name: "GOVC",
  title: ["Contratos com o governo", "Government contracts"],
  needsSecurity: true,
  usage: "<TICKER> GOVC",
  examples: ["PETR4 GOVC", "EMBJ3 GOVC", "TOTS3 GOVC"],
  help: [
    "Contratos públicos em que a empresa é fornecedora — exposição da receita ao setor público (uma visão parcial da cadeia do lado dos clientes). PNCP (sem chave): contratos de todas as esferas publicados pela Lei 14.133/2021, achados pelo CNPJ do fornecedor na busca do portal. Portal da Transparência (CGU, chave gratuita PORTAL_TRANSPARENCIA_KEY em SOURCES): contratos do executivo federal e pagamentos (fase pagamento) do ano e do anterior. Busca pelo CNPJ da matriz (cadastro da CVM); linhas de filiais entram quando a fonte as devolve. A exposição compara o valor contratado (prazo inteiro) com a receita de um ano da DFP: é um teto, não receita reconhecida. Guardado por um dia.",
    "Public contracts where the company is the supplier — revenue exposure to the public sector (a partial customer-side supply-chain view). PNCP (no key): contracts of every sphere published under Lei 14.133/2021, found by the supplier's CNPJ in the portal's search. Portal da Transparência (CGU, free key PORTAL_TRANSPARENCIA_KEY in SOURCES): federal executive contracts and payments (payment phase) of this year and the last. Searched by the head office CNPJ (CVM registry); branch rows show when the source returns them. Exposure compares the contracted value (whole term) with one year of DFP revenue: a ceiling, not recognised revenue. Kept for a day.",
  ],
  async render(v) {
    loading(v, "PNCP · Portal da Transparência");
    try {
      const d = await api(`/api/govc/${encodeURIComponent(v.ctx.security!)}`, { signal: v.signal, timeoutMs: 180_000 });
      v.subtitle(d.name ?? v.ctx.security ?? "");
      v.status({ source: d.source, ingested: d.ingested_at });
      renderGovc(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

function renderGovc(v: View, d: any) {
  const s = d.summary ?? {};
  const ex = d.exposure;
  const strip = kvStrip([
    [t("Contratos", "Contracts"), String(s.contracts ?? 0)],
    [t("Em vigor", "In force"), `${s.in_force ?? 0} · ${brl(s.in_force_value) ?? "—"}`],
    [t("Assinados 12m", "Signed 12m"), `${s.signed_12m ?? 0} · ${brl(s.signed_12m_value) ?? "—"}`],
    [t("Receita (DFP)", "Revenue (DFP)"), d.revenue ? brl(d.revenue.value) : null],
    [t("Em vigor ÷ receita", "In force ÷ revenue"), ex ? `${num(ex.in_force_pct_revenue, 1)}%` : null],
  ], ex?.note);
  const cols: Col<any>[] = [
    { key: "signed", label: t("Assinatura", "Signed"), fmt: (x) => (x ? date(x) : null) },
    { key: "agency", label: t("Órgão", "Agency") },
    { key: "sphere", label: t("Esfera", "Sphere") }, { key: "uf", label: "UF" },
    { key: "object", label: t("Objeto", "Object") },
    { key: "value", label: t("Valor", "Value"), num: true, fmt: (x) => brl(x), raw: (r) => r.value },
    { key: "end", label: t("Fim vigência", "Ends"), fmt: (x) => (x ? date(x) : null) },
    { key: "source", label: t("Fonte", "Source") },
  ];
  const sourcesBox = () => box(boxHead(null, t("Fontes", "Sources")),
    ...Object.entries(d.sources ?? {}).map(([k, st]: [string, any]) =>
      kvRow(k, st.ok ? t(`${st.rows} linhas${st.truncated ? " (limite)" : ""}`, `${st.rows} rows${st.truncated ? " (capped)" : ""}`) : st.error)));
  const { el: root } = pageTabs(v, [
    { label: t("Contratos", "Contracts"), build: () => el("div", { class: "scr-page" },
      d.rows?.length ? table(d.rows, cols, { fit: true, onRow: (r) => { if (r.url) window.open(r.url, "_blank", "noopener"); } })
        : el("div", { class: "empty" }, t("Nenhum contrato encontrado nas fontes", "No contract found in the sources"))) },
    { label: t("Por órgão", "By agency"), build: () => el("div", { class: "scr-page" },
      table(s.top_agencies ?? [], [{ key: "agency", label: t("Órgão", "Agency") }, { key: "value", label: t("Valor", "Value"), num: true, fmt: (x) => brl(x) }]),
      box(boxHead(null, t("Por esfera", "By sphere")), ...Object.entries(s.by_sphere ?? {}).map(([k, x]) => kvRow(k, brl(x as number)))),
      box(boxHead(null, t("Por ano de assinatura", "By signing year")), ...Object.entries(s.by_year ?? {}).map(([k, x]) => kvRow(k, brl(x as number))))) },
    { label: t("Pagamentos (CGU)", "Payments (CGU)"), build: () => el("div", { class: "scr-page" },
      box(boxHead(null, t("Pagos por ano", "Paid by year")), ...Object.entries(d.payments_by_year ?? {}).map(([k, x]) => kvRow(k, brl(x as number)))),
      d.payments?.length ? table(d.payments, [
        { key: "date", label: t("Data", "Date"), fmt: (x) => (x ? date(x) : null) }, { key: "agency", label: t("Órgão", "Agency") },
        { key: "document", label: t("Documento", "Document") }, { key: "element", label: t("Elemento", "Element") },
        { key: "value", label: t("Valor", "Value"), num: true, fmt: (x) => brl(x) }])
        : el("div", { class: "empty" }, t("Sem pagamentos (ou sem a chave do Portal da Transparência)", "No payments (or no Portal da Transparência key)"))) },
    { label: t("Fontes", "Sources"), build: () => el("div", { class: "scr-page" }, sourcesBox(),
      el("div", { class: "scr-note" }, `CNPJ ${d.cnpj} · ${d.stale ? t("cópia antiga (fonte falhou)", "stale copy (source failed)") : ""}`)) },
  ], { key: "govc", strip });
  fill(v.body, root);
  v.setExport(() => ({ name: `GOVC ${v.ctx.security}`, header: cols.map((c) => c.key),
    rows: (d.rows ?? []).map((r: any) => cols.map((c) => r[c.key] ?? null)) }));
}
