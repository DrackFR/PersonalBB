// Company functions: DESC, FIN, DIV, DOCS (Brazilian listed companies via CVM + brapi).
import { api, qs } from "../api";
import { register } from "../command";
import { arrow, big, date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";

const jump = (v: View, fns: string[]) =>
  el("div", { class: "chips" }, fns.map((f) => el("button", { class: "chip", onclick: () => v.run(`${v.ctx.security} ${f}`) }, f)));

// ------------------------------------------------------------------ DESC
register({
  name: "DESC",
  title: ["Descrição", "Description"],
  needsSecurity: true,
  aliases: ["DES"],
  usage: "<TICKER> DESC",
  help: [
    "Ficha do ativo: cadastro CVM (CNPJ, código CVM, setor, situação), código ISIN quando importado do COTAHIST e última cotação (brapi ou importação manual).",
    "Security description: CVM registry (CNPJ, CVM code, sector, status), ISIN when imported from COTAHIST, and the last quote (brapi or manual import).",
  ],
  async render(v) {
    loading(v, "CVM");
    try {
      const d = await api(`/api/security/${v.ctx.security}`, { signal: v.signal });
      const s = d.security, c = d.company, q = d.quote;
      v.subtitle(s.name ?? "");
      const chg = q?.change_pct ?? null;
      fill(v.body,
        el("div", { class: "hero" },
          el("span", { class: "name" }, s.name ?? s.ticker),
          q ? el("span", { class: "px" }, `R$ ${num(q.price)}`) : null,
          chg !== null ? el("span", { class: `num ${signClass(chg)}` }, arrow(chg) + pct(chg, 2, false)) : null,
          q?.time ? el("span", { class: "muted" }, typeof q.time === "string" ? date(q.time) : "") : null),
        s.unresolved ? el("div", { class: "note" }, t("Ticker não encontrado no cadastro FCA da CVM; exibindo apenas a cotação, se houver.", "Ticker not found in CVM FCA; showing quote only, if any.")) : null,
        d.quote_error ? el("div", { class: "note" }, t("Cotação: ", "Quote: ") + d.quote_error) : null,
        el("div", { class: "cols" },
          el("dl", { class: "kv" },
            ...kv(t("Ticker", "Ticker"), `${s.ticker} · ${s.mic} · ${s.currency}`),
            ...kv("ISIN", s.isin),
            ...kv("CNPJ", s.cnpj ?? c?.cnpj),
            ...kv(t("Código CVM", "CVM code"), s.cd_cvm),
            ...kv(t("Classe", "Class"), s.class),
            ...kv(t("Valor de mercado", "Market cap"), q?.market_cap ? `R$ ${big(q.market_cap)}` : null),
            ...kv(t("Mín–Máx 52s", "52w low–high"), q?.low52 ? `${num(q.low52)} – ${num(q.high52)}` : null),
            ...kv(t("Volume", "Volume"), q?.volume ? big(q.volume) : null)),
          el("dl", { class: "kv" },
            ...kv(t("Razão social", "Legal name"), c?.name),
            ...kv(t("Setor", "Sector"), c?.sector),
            ...kv(t("Situação", "Status"), c?.situation),
            ...kv(t("Registro CVM", "CVM registration"), c?.registered ? date(c.registered) : null),
            ...kv(t("Categoria", "Category"), c?.category),
            ...kv(t("Controle", "Control"), c?.control),
            ...kv(t("Sede", "HQ"), c?.city ? `${c.city}/${c.uf}` : null))),
        el("div", { style: { padding: "0 12px 12px" } }, jump(v, ["FIN", "FIN Q", "CHART", "DIV", "DOCS"])),
      );
      v.status({ source: [s.source, q?.source].filter(Boolean).join(" + "), ingested: q?.ingested_at ?? s.ingested_at,
                 ...sourceBadge(q?.source ?? s.source, q?.ingested_at, 30, q?.stale) });
    } catch (e) {
      showError(v, e);
    }
  },
});

function kv(k: string, val: unknown): HTMLElement[] {
  const missing = val === null || val === undefined || val === "";
  return [el("dt", {}, k), el("dd", { class: missing ? "muted" : "", title: missing ? t("Não disponível na fonte", "Not available from the source") : undefined }, missing ? "—" : String(val))];
}

// ------------------------------------------------------------------ FIN
const STMTS: Record<string, [string, string, string]> = {
  DRE: ["DRE", "Demonstração do Resultado", "Income statement"],
  BPA: ["BPA", "Balanço — Ativo", "Balance sheet — assets"],
  BPP: ["BPP", "Balanço — Passivo e PL", "Balance sheet — liabilities & equity"],
  DFC: ["DFC_MI", "Fluxo de Caixa (indireto)", "Cash flow (indirect)"],
};

function colLabel(key: string) {
  const [ordem, ini, fim] = key.split("|");
  const o = ordem === "ÚLTIMO" ? t("ÚLTIMO", "CURRENT") : t("PENÚLT.", "PRIOR");
  return ini ? `${o} ${date(ini)}–${date(fim)}` : `${o} ${date(fim)}`;
}

register({
  name: "FIN",
  title: ["Demonstrações financeiras", "Financial statements"],
  needsSecurity: true,
  tails: ["A", "Q", "DRE", "BPA", "BPP", "DFC", "D1", "D2", "D3", "D4"],
  aliases: ["FA"],
  usage: "<TICKER> FIN [A|Q] [DRE|BPA|BPP|DFC] [ano] [D1–D4]",
  help: [
    "Demonstrações consolidadas como arquivadas na CVM (DFP anual = A, ITR trimestral = Q). A escala vem no cabeçalho (R$ mil). O chip PIT mostra a data de recebimento pela CVM (DT_RECEB), usada como data de disponibilidade; 'Reapresentado' aparece quando a versão é > 1. D1–D4 controla a profundidade das contas.",
    "Consolidated statements as filed with CVM (DFP annual = A, ITR quarterly = Q). Scale is in the header (R$ thousands). The PIT chip shows CVM's receipt date (DT_RECEB) used as availability date; 'Restated' appears when version > 1. D1–D4 sets account depth.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const doc = tails.includes("Q") ? "ITR" : "DFP";
    const stmtKey = (Object.keys(STMTS).find((k) => tails.includes(k)) ?? "DRE") as keyof typeof STMTS;
    const year = tails.find((x) => /^\d{4}$/.test(x));
    const depth = Number(tails.find((x) => /^D[1-4]$/.test(x))?.slice(1) ?? 3);
    const setTail = (drop: (x: string) => boolean, add: string) => v.retail([...tails.filter((x) => !drop(x)), add]);
    v.tool.replaceChildren(
      ...[["A", "DFP"], ["Q", "ITR"]].map(([k, l]) =>
        el("button", { class: `chip ${(k === "Q") === (doc === "ITR") ? "on" : ""}`, onclick: () => setTail((x) => x === "A" || x === "Q", k) }, l)),
      el("span", { style: { width: "8px" } }),
      ...Object.keys(STMTS).map((k) =>
        el("button", { class: `chip ${k === stmtKey ? "on" : ""}`, title: t(STMTS[k][1], STMTS[k][2]), onclick: () => setTail((x) => x in STMTS, k) }, k)),
      el("span", { style: { width: "8px" } }),
      ...[1, 2, 3, 4].map((dd) =>
        el("button", { class: `chip ${dd === depth ? "on" : ""}`, title: t("Profundidade", "Depth"), onclick: () => setTail((x) => /^D[1-4]$/.test(x), `D${dd}`) }, `D${dd}`)),
    );
    loading(v, t("CVM (arquivo anual pode ter dezenas de MB na 1ª vez)", "CVM (yearly file can be tens of MB the first time)"));
    try {
      const d = await api(`/api/fin/${v.ctx.security}?${qs({ doc, stmt: STMTS[stmtKey][0], year, depth })}`, { signal: v.signal });
      if (!d.rows.length) {
        return emptyState(v, `Sem dados para ${v.ctx.security} neste período (${doc} ${d.year ?? ""})`,
          `No data for ${v.ctx.security} in this period (${doc} ${d.year ?? ""})`, [`${v.ctx.security} FIN ${doc === "DFP" ? "Q" : "A"}`]);
      }
      const scale = d.escala === "MIL" ? t("R$ mil", "R$ thousands") : d.escala === "UNIDADE" ? "R$" : d.escala;
      const cols: Col<any>[] = [
        { key: "label", label: `${t(STMTS[stmtKey][1], STMTS[stmtKey][2])} (${scale})`, fmt: (l, r) => `${r.code}  ${l}`, raw: (r) => `${r.code} ${r.label}` },
        ...d.columns.map((c: string) => ({
          key: c, label: colLabel(c), num: true,
          fmt: (_: unknown, r: any) => num(r.values[c], 0),
          cls: (_: unknown, r: any) => signClass(r.values[c] < 0 ? -1 : 0),
          raw: (r: any) => r.values[c],
        })),
      ];
      if (d.columns.length >= 2) {
        const [a, b] = d.columns;
        cols.push({ key: "delta", label: "Δ%", num: true, raw: (r: any) => (r.values[b] ? (r.values[a] - r.values[b]) / Math.abs(r.values[b]) : null),
                    fmt: (_: unknown, r: any) => (r.values[b] ? pct((r.values[a] - r.values[b]) / Math.abs(r.values[b]), 1) : "—"),
                    cls: (_: unknown, r: any) => signClass(r.values[b] ? r.values[a] - r.values[b] : null) });
      }
      const chips = el("div", { class: "chips", style: { padding: "6px 8px" } },
        el("span", { class: "covchip", title: t("Data de recebimento pela CVM — disponibilidade point-in-time", "CVM receipt date — point-in-time availability") },
          `PIT ✓ ${t("disponível desde", "available since")} ${date(d.available_at)}`),
        el("span", { class: "covchip" }, `${doc} ${date(d.dt_refer)} · v${d.versao}`),
        d.restated ? el("span", { class: "covchip", style: { color: "var(--editable)" } }, t("Reapresentado", "Restated")) : null,
        d.fixture ? el("span", { class: "badge fixture" }, "FIXTURE") : null);
      const ratios = stmtKey === "DRE" ? dreRatios(d) : null;
      fill(v.body, chips, table(d.rows, cols, { rowClass: (r) => `d${r.depth}` }), ratios);
      v.setExport(() => tableExport(`${v.ctx.security}_${doc}_${stmtKey}_${d.dt_refer}`, d.rows, cols));
      v.status({ source: d.fixture ? "FIXTURE" : `CVM ${doc} v${d.versao}`, event: d.dt_refer, published: d.available_at,
                 ingested: d.meta?.fetched_at, base: scale, ...sourceBadge(d.fixture ? "FIXTURE" : "CVM", d.meta?.fetched_at, 60 * 24 * 7) });
    } catch (e) {
      showError(v, e);
    }
  },
});

function dreRatios(d: any): HTMLElement | null {
  const cur: string = d.columns[0]; // worker sorts ÚLTIMO columns first
  const val = (code: string) => d.rows.find((r: any) => r.code === code)?.values[cur] ?? null;
  const rev = val("3.01");
  if (!rev) return null;
  const m = (code: string) => (val(code) !== null ? val(code) / rev : null);
  return el("dl", { class: "kv" },
    el("dt", {}, t("Margem bruta", "Gross margin")), el("dd", {}, pct(m("3.03"))),
    el("dt", {}, t("Margem EBIT", "EBIT margin")), el("dd", {}, pct(m("3.05"))),
    el("dt", {}, t("Margem líquida", "Net margin")), el("dd", {}, pct(m("3.11"))),
    el("dt", { class: "muted" }, t("Calculado", "Computed")), el("dd", { class: "muted" }, t("internamente sobre a coluna ", "in-house on column ") + colLabel(cur)));
}

// ------------------------------------------------------------------ DIV
register({
  name: "DIV",
  title: ["Proventos", "Dividends"],
  needsSecurity: true,
  aliases: ["DVD"],
  usage: "<TICKER> DIV",
  help: [
    "Dividendos e JCP com data-com (último dia com direito), pagamento e aprovação. Fonte: brapi (campo dividendsData). JCP mostrado bruto.",
    "Cash dividends and JCP with last-cum date, payment and approval dates. Source: brapi (dividendsData). JCP shown gross.",
  ],
  async render(v) {
    loading(v, "brapi");
    try {
      const d = await api(`/api/div/${v.ctx.security}`, { signal: v.signal });
      if (!d.items.length) return emptyState(v, "Nenhum provento retornado pela fonte", "No dividends returned by the source");
      const yearAgo = new Date(Date.now() - 365 * 864e5).toISOString().slice(0, 10);
      const ttm = d.items.filter((x: any) => x.ex_date >= yearAgo).reduce((s: number, x: any) => s + (x.rate ?? 0), 0);
      const cols: Col<any>[] = [
        { key: "ex_date", label: t("Data-com", "Last cum date"), fmt: date },
        { key: "pay_date", label: t("Pagamento", "Payment"), fmt: date },
        { key: "label", label: t("Tipo", "Type") },
        { key: "rate", label: t("R$/ação", "R$/share"), num: true, fmt: (x) => num(x, 6) },
        { key: "related", label: t("Referente a", "Related to") },
        { key: "approved", label: t("Aprovação", "Approved"), fmt: date },
      ];
      v.body.replaceChildren(
        el("div", { class: "chips", style: { padding: "6px 8px" } },
          el("span", { class: "covchip" }, `${t("Soma 12m (data-com)", "TTM sum (cum date)")}: R$ ${num(ttm, 4)}`),
          el("span", { class: "covchip" }, `${d.items.length} ${t("eventos", "events")}`)),
        table(d.items, cols, { sortable: true }));
      v.setExport(() => tableExport(`${v.ctx.security}_proventos`, d.items, cols));
      v.status({ source: d.source, ingested: d.ingested_at, base: t("JCP bruto", "JCP gross"), ...sourceBadge(d.source, d.ingested_at, 60 * 24, d.stale) });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ DOCS
register({
  name: "DOCS",
  title: ["Documentos (IPE/CVM)", "Filings (CVM IPE)"],
  needsSecurity: true,
  tails: [],
  aliases: ["CF"],
  usage: "<TICKER> DOCS [ano]",
  help: [
    "Fatos relevantes, comunicados, avisos aos acionistas e demais documentos periódicos/eventuais (IPE) com data de entrega na CVM. Clique para abrir o documento no site da CVM.",
    "Material facts, notices and other periodic/event filings (IPE) with CVM delivery date. Click to open the document on CVM's site.",
  ],
  async render(v) {
    const year = v.ctx.tails.find((x) => /^\d{4}$/.test(x));
    loading(v, "CVM IPE");
    try {
      const d = await api(`/api/docs/${v.ctx.security}?${qs({ year })}`, { signal: v.signal });
      if (!d.items.length) return emptyState(v, "Nenhum documento no período", "No filings in this period");
      const filter = el("input", { placeholder: t("filtrar assunto/categoria…", "filter subject/category…"), class: "wide" }) as HTMLInputElement;
      const cols: Col<any>[] = [
        { key: "delivered", label: t("Entrega", "Delivered"), fmt: date },
        { key: "category", label: t("Categoria", "Category") },
        { key: "subject", label: t("Assunto", "Subject"), fmt: (s, r) => s || r.type },
        { key: "link", label: "", fmt: (l) => (l ? el("a", { href: l, target: "_blank", rel: "noopener noreferrer" }, t("abrir", "open")) : null) },
      ];
      const holder = el("div");
      const paint = () => {
        const f = filter.value.toLowerCase();
        holder.replaceChildren(table(d.items.filter((x: any) => !f || `${x.category} ${x.subject} ${x.type}`.toLowerCase().includes(f)), cols, { sortable: true }));
      };
      filter.addEventListener("input", paint);
      v.tool.replaceChildren(filter, el("span", { class: "covchip" }, `${d.items.length} docs · ${d.year ?? ""}`));
      paint();
      v.body.replaceChildren(holder);
      v.setExport(() => tableExport(`${v.ctx.security}_docs`, d.items, cols));
      v.status({ source: d.meta?.source === "FIXTURE (sintético)" ? "FIXTURE" : "CVM IPE", ingested: d.meta?.fetched_at,
                 ...sourceBadge(d.meta?.source, d.meta?.fetched_at, 60 * 24) });
    } catch (e) {
      showError(v, e);
    }
  },
});
