// Document viewer: a CVM/SEC filing shown inside the panel, with an "as filed" stamp
// (source, delivery date, version, fetch time and the SHA-256 of the exact bytes shown).
import { API_BASE, api, qs } from "../api";
import { date, t } from "../format";
import type { View } from "../types";
import { el, loading, showError, toast } from "../ui";
import { save } from "../state";
import { openInDocv } from "./docstore";

/** State key TBLX reads the document to extract from (set by the viewer's Tables button). */
export const TBLX_KEY = "pbb.tblx.doc";

export interface DocItem { link: string; delivered?: string; reference?: string; category?: string; subject?: string; type?: string; version?: string }

const VIEWABLE = /^https:\/\/((www\.)?(rad\.cvm\.gov\.br|sec\.gov)|www\.bcb\.gov\.br|www\.federalreserve\.gov|www\.ecb\.europa\.eu|www\.bankofengland\.co\.uk|www\.boj\.or\.jp|conteudo\.cvm\.gov\.br|www\.govinfo\.gov|www2\.susep\.gov\.br|previc\.bnweb\.org|www\.(esma|eba|eiopa|bankingsupervision)\.europa\.eu|finance\.ec\.europa\.eu|www\.fca\.org\.uk|www\.(bis|fsb|iosco|ifrs)\.org|www\.(cftc|occ|fdic|fincen)\.gov|brdr\.hkma\.gov\.hk|(www\.|download\.)?asic\.gov\.au|www\.apra\.gov\.au|www\.fsa\.go\.jp)\//; // + REGS regulators (docviewer.HOSTS)
export const canView = (url?: string | null) => !!url && VIEWABLE.test(url);

const when = (iso?: string) => (iso ? new Date(iso).toLocaleString() : "—");

export async function openDoc(v: View, item: DocItem, back: () => void, refresh = false) {
  loading(v, t("documento na fonte", "document from the source"));
  try {
    const s = await api(`/api/doc?${qs({ url: item.link, refresh: refresh ? 1 : undefined })}`, { signal: v.signal });
    const src = `${API_BASE}/api/doc/raw/${s.sha256}.${s.kind}${s.kind === "html" ? `?${qs({ base: item.link })}` : ""}`;
    const kv = (k: string, val: string | Node, title?: string) => el("span", { class: "covchip", title }, `${k} `, el("b", {}, val));
    const stamp = el("div", { class: "toolbar" },
      el("button", { class: "btn", onclick: back }, t("◂ Voltar", "◂ Back")),
      el("span", { class: "badge fresh", title: t("Bytes exatamente como baixados da fonte, guardados pelo hash", "Bytes exactly as downloaded from the source, stored by hash") },
        t("COMO ARQUIVADO", "AS FILED")),
      kv(t("Fonte", "Source"), s.source),
      item.category || item.type ? kv(t("Tipo", "Type"), item.category || item.type || "") : null,
      item.delivered ? kv(t("Entregue", "Filed"), date(item.delivered)) : null,
      item.reference ? kv(t("Referência", "Period"), date(item.reference)) : null,
      item.version ? kv("v", item.version) : null,
      kv(t("Obtido", "Fetched"), when(s.fetched_at), `${t("Conferido", "Checked")} ${when(s.checked_at)}`),
      kv("SHA-256", s.sha256.slice(0, 12), s.sha256),
      kv(t("Tamanho", "Size"), `${(s.size / 1024).toFixed(0)} KB`),
      s.changed ? el("span", { class: "covchip down", title: `${t("1ª obtenção", "First fetch")}: ${s.first_sha256}` },
        t("a fonte mudou o arquivo desde a 1ª obtenção", "the source changed the file since the first fetch")) : null,
      el("button", { class: "btn", title: t("Copiar o hash completo", "Copy the full hash"),
                     onclick: () => navigator.clipboard?.writeText(s.sha256).then(() => toast(t("Hash copiado", "Hash copied"))) }, t("Copiar hash", "Copy hash")),
      el("button", { class: "btn", title: t("Baixar de novo e comparar o hash", "Download again and compare the hash"),
                     onclick: () => openDoc(v, item, back, true) }, t("Reconferir", "Re-check")),
      el("a", { href: item.link, target: "_blank", rel: "noopener noreferrer", class: "btn" }, t("Abrir na fonte ↗", "Open at source ↗")),
      el("button", { class: "btn", title: t("Texto, busca, anotações, tradução e leitura em voz alta (DOCV)", "Text, search, annotations, translation and reading aloud (DOCV)"),
                     onclick: () => openInDocv(v, { url: item.link, title: item.subject || item.category || item.type || s.source, source: s.source, date: item.delivered, form: item.category || item.type }) }, "DOCV"),
      // DG-7: tables of the PDF (pdfplumber, pack "pdf") → TBLX, with CSV export
      s.kind === "pdf" ? el("button", { class: "btn", title: t("Extrair as tabelas do PDF (TBLX, exporta CSV)", "Extract the PDF's tables (TBLX, CSV export)"),
                                        onclick: () => { save(TBLX_KEY, { url: item.link, title: item.subject || item.category || item.type || "" }); v.run("TBLX"); } },
                                    t("Tabelas", "Tables")) : null);
    // AI summary / questions open in a side pane; their [p. N] links move the PDF viewer to that page.
    const side = el("div", { class: "ai-side", hidden: true });
    let frameEl: HTMLIFrameElement | null = null;
    // The ASK module is large and this viewer is part of the boot bundle (alerts open documents): load it on demand.
    void import("./ai").then(({ docAiButtons }) =>
      stamp.append(...docAiButtons(s, item.subject || item.category || item.type || "documento", side,
                                   (p) => { if (frameEl && s.kind === "pdf") frameEl.src = `${src}#page=${p}`; })));
    const frame = s.kind === "pdf" || s.kind === "html" || s.kind === "txt" || s.kind === "xml"
      // HTML gets an empty sandbox (no script, no forms, no same-origin) on top of the worker's CSP.
      ? el("iframe", { src, title: item.subject || item.category || "documento", ...(s.kind === "pdf" ? {} : { sandbox: "" }),
                       style: { flex: "1", width: "100%", minHeight: "160px", border: "0", background: "transparent" } })
      : el("div", { class: "empty" }, t(`Arquivo ${s.kind.toUpperCase()} — não exibível aqui.`, `${s.kind.toUpperCase()} file — cannot be shown here.`), " ",
          el("a", { href: src, download: `${s.sha256.slice(0, 12)}.${s.kind}` }, t("Baixar", "Download")));
    if (frame instanceof HTMLIFrameElement) frameEl = frame;
    v.body.replaceChildren(el("div", { style: { display: "flex", flexDirection: "column", height: "100%" } }, stamp,
      el("div", { style: { display: "flex", flex: "1", minHeight: "0" } }, frame, side)));
    v.subtitle(item.subject || item.category || t("Documento", "Document"));
    v.status({ source: s.source, event: item.reference, published: item.delivered, ingested: s.fetched_at, base: `SHA-256 ${s.sha256.slice(0, 12)}`,
               badge: "fresh", badgeText: t("como arquivado", "as filed") });
  } catch (e) {
    showError(v, e);
  }
}
