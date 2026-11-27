// DDIS and TBLX (worker: pdfx.py, pack "pdf" — pdfplumber). DDIS: a company's debt maturity schedule read from the
// borrowings notes of the financial-statement PDFs it filed on CVM IPE (per-year maturities, the page it came from,
// the unit). TBLX: the tables of any filing PDF the viewer allows (opened from the viewer's "Tables" button or a URL),
// shown page by page with CSV export. Both read the viewer's copy of the document (SHA-256 stamp) and say so.
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { canView, openDoc, TBLX_KEY, type DocItem } from "./docview";

interface Mat { year: number; label: string; open_end: boolean; current?: boolean; value: number; value_brl: number }
interface Section { page: number; label?: string | null; header?: string; checked?: boolean; rows: Mat[] }
interface Ddis { ok: boolean; page?: number; pages?: number[]; sections?: Section[]; from?: string; unit?: string; scale?: number; rows: Mat[]; total?: number;
  table?: string[][] | null; pages_checked?: number[]; sha256?: string; parser?: string; cached?: boolean; parsed_at?: string;
  reason?: { pt: string; en: string } }
interface Filing extends DocItem { protocol?: string; ddis: Ddis | null }

const yearLabel = (r: Mat) => (r.current ? t("12 meses", "12 months") : r.open_end ? `${r.year}+` : String(r.year));

/** Horizontal bars of the per-year maturities (tokens only: --accent for the bars, --muted for labels). */
function bars(rows: Mat[], unit: string): HTMLElement {
  const max = Math.max(...rows.map((r) => Math.abs(r.value)), 1);
  return el("div", { class: "ddis-bars", style: { display: "grid", gridTemplateColumns: "90px 1fr 110px", gap: "4px 8px", alignItems: "center" } },
    ...rows.flatMap((r) => [
      el("span", { class: "muted" }, yearLabel(r)),
      el("div", { style: { height: "12px", width: `${(Math.abs(r.value) / max) * 100}%`, background: "var(--accent)", borderRadius: "2px" },
                  title: `${r.label}: ${num(r.value, 0)} ${unit}` }),
      el("span", { class: "num" }, num(r.value, 0))]));
}

function showSchedule(v: View, out: HTMLElement, d: Ddis, item: DocItem | null, name: string) {
  if (!d.ok) {
    return fill(out, el("div", { class: "note warn" }, d.reason ? t(d.reason.pt, d.reason.en) : t("Nada encontrado.", "Nothing found."),
      d.pages_checked?.length ? ` ${t("Páginas verificadas", "Pages checked")}: ${d.pages_checked.join(", ")}` : ""));
  }
  const cols: Col<Mat>[] = [
    { key: "label", label: t("Vencimento", "Maturity") },
    { key: "year", label: t("Ano", "Year"), num: true, fmt: (_, r) => yearLabel(r) },
    { key: "value", label: `${t("Valor", "Amount")} (${d.unit ?? "—"})`, num: true, fmt: (x) => num(x, 0) },
    { key: "value_brl", label: "R$", num: true, fmt: (x) => big(x) },
  ];
  fill(out,
    el("div", { class: "rt-label", role: "note" }, t(`Lido do layout do PDF (pdfplumber), página ${(d.pages ?? [d.page]).join(", ")} — confira no documento`,
                                                     `Read from the PDF layout (pdfplumber), page ${(d.pages ?? [d.page]).join(", ")} — check against the document`)),
    d.sections?.length ? el("div", { class: "note" }, t("Soma das seções (anos nas colunas, cada uma conferida com o subtotal): ", "Sum of the sections (years across the columns, each checked against its subtotal): "),
      d.sections.map((x) => `p. ${x.page}${x.checked ? " ✓" : ""}`).join(" · ")) : null,
    bars(d.rows, d.unit ?? ""),
    table(d.rows, cols, { fit: true, kit: false }),
    el("div", { class: "ai-meta" }, [`${t("Total", "Total")} ${num(d.total ?? null, 0)} ${d.unit ?? ""}`, d.from, d.parser,
      d.cached ? t("do cache", "cached") : null, d.sha256 ? `SHA-256 ${d.sha256.slice(0, 12)}…` : null].filter(Boolean).join(" · ")),
    item ? el("div", { class: "chips" }, el("button", { class: "btn sm", onclick: () => openDoc(v, item, () => v.retail(v.ctx.tails)) },
                                             t(`Abrir documento (p. ${d.page})`, `Open document (p. ${d.page})`))) : null,
    d.table ? el("details", {}, el("summary", {}, t("Tabela bruta", "Raw table")),
                 table(d.table.slice(1).map((r) => Object.fromEntries(r.map((c, i) => [`c${i}`, c]))),
                       (d.table[0] ?? []).map((h, i) => ({ key: `c${i}`, label: h || `#${i + 1}` })), { kit: false })) : null);
  v.setExport(() => tableExport(`${name}_vencimentos_divida`, d.rows, cols));
}

register({
  name: "DDIS",
  title: ["Cronograma da dívida (notas ITR/DFP)", "Debt maturity schedule (statement notes)"],
  needsSecurity: true,
  needs: ["pdf"],
  usage: "<TICKER> DDIS",
  examples: ["PETR4 DDIS", "VALE3 DDIS"],
  help: [
    "Vencimentos de empréstimos, financiamentos e debêntures por ano, lidos da nota explicativa de endividamento nos PDFs de demonstrações financeiras / ITR / release que a companhia arquivou no IPE da CVM (categoria 'Dados Econômico-Financeiros'). Escolha um documento: o worker abre a cópia do visualizador (selo SHA-256), procura as páginas que citam empréstimos e cronograma/vencimento e lê a tabela com pdfplumber (tabela com linhas; senão alinhamento do texto). Mostra ano, valor na unidade do documento (R$ mil / milhões, quando indicada), a página e a tabela bruta para conferir. Linhas 'Após 20XX' ficam marcadas como em aberto (+). Precisa do pacote 'pdf'. Não é dado estruturado da CVM: confira no documento.",
    "Per-year maturities of loans, financing and debentures, read from the borrowings note in the financial-statement / ITR / results PDFs the company filed on CVM IPE (category 'Dados Econômico-Financeiros'). Pick a document: the worker opens the viewer's copy (SHA-256 stamp), finds the pages naming borrowings and a schedule/maturity and reads the table with pdfplumber (ruled table; otherwise text alignment). Shows year, amount in the document's unit (R$ thousand / million, when stated), the page and the raw table to check. 'After 20XX' rows are flagged open-ended (+). Needs the 'pdf' pack. Not CVM structured data: check against the document.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    loading(v, "CVM IPE");
    let d: { items: Filing[]; security: { name?: string }; meta: { source?: string; fetched_at?: string | null }; notes: { pt: string; en: string }[] };
    try {
      d = await api(`/api/ddis/${sec}?${qs({ years: 2 })}`, { signal: v.signal });
    } catch (e) {
      return showError(v, e);
    }
    v.subtitle(d.security.name ?? "");
    const side = el("div", { class: "rt-side" });
    const urlIn = el("input", { class: "field", placeholder: t("ou cole o link CVM de um PDF", "or paste a CVM PDF link"), style: { width: "320px" } }) as HTMLInputElement;
    const readDoc = async (item: DocItem, refresh = false) => {
      fill(side, el("div", { class: "ai-progress" }, t("lendo as notas do PDF… (documentos longos: até 1 min)", "reading the PDF notes… (long documents: up to 1 min)")));
      try {
        const r: Ddis = await api(`/api/ddis/doc?${qs({ url: item.link, refresh: refresh ? 1 : undefined })}`, { signal: v.signal });
        showSchedule(v, side, r, item, sec);
      } catch (e) {
        fill(side, el("div", { class: "note warn" }, (e as Error).message));
      }
    };
    v.tool.replaceChildren(urlIn, el("button", { class: "btn sm", onclick: () => canView(urlIn.value.trim()) && readDoc({ link: urlIn.value.trim() }) }, t("Ler", "Read")),
      el("span", { class: "tb-gap" }), el("button", { class: "btn sm", onclick: () => v.run(`${sec} DOCS`) }, "DOCS"), el("button", { class: "btn sm", onclick: () => v.run(`${sec} DEB`) }, "DEB"));
    if (!d.items.length) {
      emptyState(v, "Nenhuma demonstração financeira ou release em PDF no IPE dos últimos 2 anos — cole um link CVM acima",
                 "No financial statement or results PDF in IPE over the last 2 years — paste a CVM link above", [`${sec} DOCS`]);
      return;
    }
    const cols: Col<Filing>[] = [
      { key: "delivered", label: t("Entrega", "Filed"), fmt: (x) => date(x), width: "92px" },
      { key: "subject", label: t("Documento", "Document"), raw: (r) => r.subject || r.type || "", fmt: (_, r) => el("span", { class: "ellip", title: `${r.type ?? ""}\n${r.subject ?? ""}` }, r.subject || r.type || "—") },
      { key: "ddis", label: t("Lido", "Read"), raw: (r) => (r.ddis?.ok ? r.ddis.rows.length : null), width: "70px",
        fmt: (_, r) => (r.ddis ? (r.ddis.ok ? `${r.ddis.rows.length} ${t("anos", "yrs")}` : "—") : "") },
      { key: "link", label: "", raw: () => null, width: "90px",
        fmt: (l, r) => (canView(l) ? el("button", { class: "btn sm", onclick: () => readDoc(r) }, t("Vencimentos", "Maturities")) : null) },
    ];
    fill(v.body, el("div", { class: "rt-root" },
      el("div", { class: "rt-main" }, table(d.items, cols, { fit: true }), ...d.notes.map((n) => el("div", { class: "note" }, t(n.pt, n.en)))),
      side));
    const first = d.items.find((r) => r.ddis?.ok);
    if (first?.ddis) showSchedule(v, side, first.ddis, first, sec);
    else fill(side, el("div", { class: "rt-hint" }, t("Escolha um documento: 'Vencimentos' lê a tabela de vencimentos da dívida nas notas.", "Pick a document: 'Maturities' reads the debt maturity table in the notes.")));
    v.status({ source: "CVM IPE + pdfplumber", ingested: d.meta.fetched_at, base: t("valor como no documento", "amount as in the document") });
  },
});

interface Tab { page: number; index: number; strategy: string; n_rows: number; n_cols: number; rows: string[][] }

register({
  name: "TBLX",
  title: ["Tabelas de um PDF", "Tables of a PDF"],
  needs: ["pdf"],
  usage: "TBLX",
  help: [
    "Extrai as tabelas de um PDF arquivado (CVM, SEC, bancos centrais — os mesmos hosts do visualizador), página a página, com pdfplumber: primeiro tabelas com linhas; numa página sem nenhuma, tabelas alinhadas pelo texto que parecem dados (≥ 25 % de células numéricas). Abra pelo botão 'Tabelas' do visualizador de documentos (DOCS) ou cole o link. Cada tabela exporta CSV. Útil para KPIs de releases de resultados. Precisa do pacote 'pdf'.",
    "Extracts the tables of a filed PDF (CVM, SEC, central banks — the viewer's hosts), page by page, with pdfplumber: ruled tables first; on a page with none, text-aligned tables that look like data (≥ 25% numeric cells). Open it from the document viewer's 'Tables' button (DOCS) or paste the link. Each table exports to CSV. Useful for KPIs in results releases. Needs the 'pdf' pack.",
  ],
  async render(v) {
    const doc = load<{ url?: string; title?: string }>(TBLX_KEY, {});
    const urlIn = el("input", { class: "field", value: doc.url ?? "", placeholder: t("link do PDF (CVM, SEC…)", "PDF link (CVM, SEC…)"), style: { width: "420px" } }) as HTMLInputElement;
    const out = el("div");
    const go = async (refresh = false) => {
      const url = urlIn.value.trim();
      if (!canView(url)) return fill(out, el("div", { class: "note" }, t("Cole o link de um documento da CVM, SEC ou de um banco central.", "Paste the link of a CVM, SEC or central-bank document.")));
      if (url !== doc.url) save(TBLX_KEY, { url });
      fill(out, el("div", { class: "ai-progress" }, t("extraindo tabelas…", "extracting tables…")));
      try {
        const r: { tables: Tab[]; sha256: string; parser?: string; cached?: boolean; source?: string } =
          await api(`/api/doc/tables?${qs({ url, refresh: refresh ? 1 : undefined })}`, { signal: v.signal });
        if (!r.tables.length) return fill(out, el("div", { class: "note" }, t("Nenhuma tabela encontrada neste PDF.", "No table found in this PDF.")));
        const blocks = r.tables.map((tb) => {
          const width = Math.max(...tb.rows.map((x) => x.length));
          const head = tb.rows[0];
          const cols: Col<Record<string, string>>[] = Array.from({ length: width }, (_, i) => ({ key: `c${i}`, label: head[i] || `#${i + 1}` }));
          const rows = tb.rows.slice(1).map((x) => Object.fromEntries(Array.from({ length: width }, (_, i) => [`c${i}`, x[i] ?? ""])));
          const name = `tabela_p${tb.page}_${tb.index + 1}`;
          return el("div", { class: "box" },
            el("div", { class: "chips" }, el("b", {}, t(`Página ${tb.page} · tabela ${tb.index + 1}`, `Page ${tb.page} · table ${tb.index + 1}`)),
              el("span", { class: "covchip" }, `${tb.n_rows}×${tb.n_cols}`),
              el("span", { class: "covchip", title: t("lines = tabela com linhas; text = alinhamento do texto (conferir)", "lines = ruled table; text = text alignment (check)") }, tb.strategy),
              el("button", { class: "btn sm", onclick: () => { v.setExport(() => tableExport(name, rows, cols)); v.exportCsv?.(); } }, "CSV")),
            table(rows, cols, { kit: false }));
        });
        fill(out, el("div", { class: "rt-label", role: "note" }, t("Extraído do layout do PDF (pdfplumber) — confira no documento", "Extracted from the PDF layout (pdfplumber) — check against the document")),
          el("div", { class: "ai-meta" }, [`${r.tables.length} ${t("tabelas", "tables")}`, r.parser, r.cached ? t("do cache", "cached") : null, `SHA-256 ${r.sha256.slice(0, 12)}…`].filter(Boolean).join(" · ")),
          ...blocks);
        const all = r.tables.flatMap((tb) => tb.rows.map((x) => ({ page: String(tb.page), table: String(tb.index + 1), ...Object.fromEntries(x.map((c, i) => [`c${i}`, c])) })));
        const w = Math.max(...r.tables.map((tb) => Math.max(...tb.rows.map((x) => x.length))));
        v.setExport(() => tableExport("tabelas_pdf", all, [{ key: "page", label: "page" }, { key: "table", label: "table" },
          ...Array.from({ length: w }, (_, i) => ({ key: `c${i}`, label: `c${i + 1}` }))]));
        v.status({ source: `${r.source ?? "PDF"} + pdfplumber`, base: `SHA-256 ${r.sha256.slice(0, 12)}` });
      } catch (e) {
        fill(out, el("div", { class: "note warn" }, (e as Error).message));
      }
    };
    urlIn.addEventListener("keydown", (e) => e.key === "Enter" && go());
    v.tool.replaceChildren(urlIn, el("button", { class: "btn sm primary", onclick: () => go() }, t("Extrair", "Extract")),
      el("button", { class: "btn sm", onclick: () => go(true) }, t("Reler", "Re-read")));
    if (doc.title) v.subtitle(doc.title);
    fill(v.body, el("div", { class: "scr-page" }, out));
    if (doc.url) void go();
    else fill(out, el("div", { class: "note" }, t("Abra um PDF em DOCS e use 'Tabelas', ou cole o link acima.", "Open a PDF in DOCS and use 'Tables', or paste the link above.")));
  },
});
