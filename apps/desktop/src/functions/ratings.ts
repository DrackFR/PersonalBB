// RATG and TRNS (worker: iperatings.py). A company's credit-rating agency reports and earnings-call transcripts filed
// on CVM IPE. Each row opens in the document viewer (DOCS' "as filed" stamp) and offers an opt-in AI reading — agency,
// grade, outlook and date of the rating action (RATG) or a summary of the call (TRNS) — through the AI document route,
// with page citations and the label "extraído por IA — conferir". The worker caches each reading per filing, so the
// list shows what was already read and reopening costs nothing.
import "./ratings.css";
import { api, post, qs } from "../api";
import { register } from "../command";
import { date, dateTime, num, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { md } from "./ai";
import { canView, openDoc, type DocItem } from "./docview";

type Mode = "rating" | "transcript";
type Match = "type" | "subject" | "explicit" | "call";
/** Per match: label in the list, its count chip and the tooltip explaining it. */
const MATCH: Record<Match, { label: [string, string]; chip: [string, string]; tip: [string, string] }> = {
  type: { label: ["tipo", "type"], chip: ["relatórios", "reports"], tip: ["o próprio tipo IPE do documento", "the filing's own IPE type"] },
  subject: { label: ["assunto", "subject"], chip: ["pelo assunto", "by subject"], tip: ["só o assunto cita rating ou uma agência", "only its subject names a rating or an agency"] },
  explicit: { label: ["transcrição", "transcript"], chip: ["citam transcrição", "name a transcript"], tip: ["tipo, espécie ou assunto cita transcrição", "type, kind or subject names a transcription"] },
  call: { label: ["call", "call"], chip: ["sobre a call (conferir)", "about the call (check)"],
          tip: ["apresentação a analistas sobre a teleconferência — pode ter só os slides, confira", "analyst presentation about the call — may hold only the slides, check"] },
};
const YEARS = ["1Y", "2Y", "3Y", "4Y", "5Y", "6Y"];
const ONLY = "TIPO";
/** Above this estimated cost (US$) a reading asks before spending, as the viewer's AI summary does. */
const CONFIRM_USD = 0.25;

interface Fields { agency?: string | null; agency_name?: string | null; grade?: string | null; outlook?: string | null;
  date?: string | null; date_iso?: string | null; scope?: string | null }
interface Reading { generated_at?: string; model?: string; fields?: Fields | null }
interface PdfRating { instrument?: string | null; rating: string; scale?: string; outlook?: string | null; action?: string | null; page?: number; from?: string }
/** pdfplumber layout parse of the report (worker pdfx.py, pack "pdf"): no AI, page provenance. */
interface PdfParse { ok?: boolean; agency?: string | null; ratings?: PdfRating[]; date?: string | null; outlook?: string | null;
  action?: string | null; sha256?: string; parsed_at?: string; parser?: string }
interface Item extends DocItem { protocol?: string; kind?: string; match: Match; agency?: string | null; ai: Reading | null; pdf?: PdfParse | null }
interface Listing { items: Item[]; counts: Partial<Record<Match, number>>; years: [number, number]; errors: Record<string, string>;
  meta: { source?: string; fetched_at?: string | null; stale?: boolean }; label: { pt: string; en: string }; notes: { pt: string; en: string }[];
  security: { ticker: string; name?: string | null } }

/** The tone of a rating outlook, for the filled cell of the ratings block (reference 16): positive green, negative red. */
const outlookTone = (o: string | null | undefined) => (!o ? "" : /posit/i.test(o) ? "up" : /negat|rebaix|downgrade/i.test(o) ? "down" : "flat");

const aiTag = () => el("span", { class: "rt-ia", title: t("Extraído por IA — confira no documento", "AI-extracted — check against the document") }, "IA");
const pdfTag = (page?: number) => el("span", { class: "rt-ia", title: t("Lido do layout do PDF (pdfplumber), sem IA — confira na página indicada", "Read from the PDF layout (pdfplumber), no AI — check the page shown") },
  page ? `PDF p.${page}` : "PDF");
/** The fields of a layout parse in the AI reading's shape, so the list and the cards show either. */
function pdfFields(p: PdfParse | null | undefined): Fields | null {
  if (!p?.ok || !p.ratings?.length) return null;
  const r = p.ratings[0];
  const scale = r.scale ? t(`escala ${r.scale}`, `${r.scale === "nacional" ? "national" : "global"} scale`) : null;
  return { agency_name: p.agency ?? null, grade: r.rating, outlook: r.outlook ?? p.outlook ?? null, date_iso: p.date ?? null,
           scope: [r.instrument, scale].filter(Boolean).join(" · ") || null };
}
/** The AI fields when the report was read with AI, else the PDF parse; with the tag to show next to them. */
const fieldsOf = (r: Item): [Fields | null, () => HTMLElement] =>
  r.ai?.fields ? [r.ai.fields, aiTag] : [pdfFields(r.pdf), () => pdfTag(r.pdf?.ratings?.[0]?.page)];
const title = (r: Item) => r.subject || r.type || r.category || t("documento", "document");
const agencyOf = (r: Item) => r.ai?.fields?.agency_name || pdfFields(r.pdf)?.agency_name || r.agency || null;

function labelBanner(label: Listing["label"]) {
  return el("div", { class: "rt-label", role: "note" }, "✦ ", t(label.pt, label.en));
}

/** The reading of one filing in the side pane: the label, the parsed fields (RATG), the cited answer and actions. */
function showReading(side: HTMLElement, d: any, label: Listing["label"], openIt: () => void, again: () => void) {
  const f: Fields | null = d.fields ?? null;
  const kv = (k: string, val: string | null | undefined) => [el("dt", {}, k), el("dd", {}, val || "—")];
  fill(side,
    labelBanner(label),
    f ? el("dl", { class: "rt-fields" },
      ...kv(t("Agência", "Agency"), f.agency_name || f.agency), ...kv(t("Nota", "Grade"), f.grade),
      ...kv(t("Perspectiva", "Outlook"), f.outlook), ...kv(t("Data da ação", "Action date"), f.date_iso ? date(f.date_iso) : f.date),
      ...kv(t("Escopo", "Scope"), f.scope)) : null,
    md(d.markdown || "", { cites: d.citations, onPage: openIt }),
    el("div", { class: "ai-meta" }, [d.model, d.cached ? t("do cache", "cached") : d.cost != null ? `US$ ${num(d.cost, d.cost < 0.1 ? 4 : 2)}` : null,
      d.pages ? `${d.pages} ${t("páginas", "pages")}` : null, d.generated_at ? dateTime(d.generated_at) : null, d.note].filter(Boolean).join(" · ")),
    el("div", { class: "chips rt-actions" },
      el("button", { class: "btn sm", onclick: openIt, title: t("Abrir o documento no visualizador (as citações [p. N] referem-se a ele)", "Open the document in the viewer (the [p. N] citations refer to it)") },
        t("Abrir documento", "Open document")),
      el("button", { class: "btn sm", onclick: again, title: t("Ler de novo com a IA (nova chamada, novo custo)", "Read again with AI (a new call, a new cost)") },
        t("Ler de novo", "Read again"))));
}

/** Cost check before the first reading of a filing: the worker downloads it (viewer stamp) and counts its tokens. */
async function confirmCost(item: Item): Promise<boolean> {
  const stamp = await api(`/api/doc?${qs({ url: item.link })}`);
  const est = await api(`/api/ai/doc/estimate?${qs({ sha: stamp.sha256, kind: stamp.kind, title: title(item) })}`);
  return est.est_usd <= CONFIRM_USD || confirm(t(
    `Ler este documento com IA (${num(est.tokens, 0)} tokens) custa cerca de US$ ${num(est.est_usd, 2)}. Continuar?`,
    `Reading this document with AI (${num(est.tokens, 0)} tokens) costs about US$ ${num(est.est_usd, 2)}. Continue?`));
}

/** RATG: the layout parse of one report (pdfplumber, no AI, no budget); nothing found or no pack → the AI reading. */
async function readPdf(v: View, item: Item, side: HTMLElement, label: Listing["label"], done: () => void, refresh = false) {
  side.hidden = false;
  const openIt = () => openDoc(v, item, () => v.retail(v.ctx.tails));
  const ai = () => read(v, item, "rating", side, label, done);
  fill(side, el("div", { class: "ai-progress" }, t("lendo o layout do PDF…", "reading the PDF layout…")));
  try {
    const d: PdfParse & { cached?: boolean } = await post("/api/ipe/parse", { link: item.link, protocol: item.protocol, refresh });
    item.pdf = d;
    const kv = (k: string, val: string | null | undefined) => [el("dt", {}, k), el("dd", {}, val || "—")];
    const cols: Col<PdfRating>[] = [
      { key: "instrument", label: t("Instrumento", "Instrument") }, { key: "rating", label: t("Nota", "Grade"), width: "90px" },
      { key: "scale", label: t("Escala", "Scale"), width: "80px" }, { key: "outlook", label: t("Perspectiva", "Outlook"), width: "100px" },
      { key: "page", label: t("Pág.", "Page"), num: true, width: "50px" }];
    fill(side,
      el("div", { class: "rt-label", role: "note" }, t("Lido do layout do PDF (pdfplumber), sem IA — confira na página", "Read from the PDF layout (pdfplumber), no AI — check the page")),
      d.ok ? el("dl", { class: "rt-fields" }, ...kv(t("Agência", "Agency"), d.agency), ...kv(t("Data", "Date"), d.date ? date(d.date) : null),
        ...kv(t("Ação", "Action"), d.action), ...kv(t("Perspectiva", "Outlook"), d.outlook))
        : el("div", { class: "note warn" }, t("Nenhum rating encontrado no layout do PDF: use a leitura por IA.", "No rating found in the PDF layout: use the AI reading.")),
      d.ok ? table(d.ratings ?? [], cols, { fit: true, kit: false }) : null,
      el("div", { class: "ai-meta" }, [d.parser, d.cached ? t("do cache", "cached") : null, d.sha256 ? `SHA-256 ${d.sha256.slice(0, 12)}…` : null,
        item.protocol ? `${t("protocolo", "protocol")} ${item.protocol}` : null].filter(Boolean).join(" · ")),
      el("div", { class: "chips rt-actions" },
        el("button", { class: "btn sm", onclick: openIt }, t("Abrir documento", "Open document")),
        el("button", { class: "btn sm", onclick: ai, title: t("Ler com IA (custo de uma chamada)", "Read with AI (costs a call)") }, "✦ IA")));
    done();
  } catch (e) {
    const { isPackMissing } = await import("../packs");
    if (isPackMissing(e)) return ai();  // without the pdf pack the AI reading stays the path
    fill(side, labelBanner(label), el("div", { class: "note warn" }, (e as Error).message));
  }
}

async function read(v: View, item: Item, mode: Mode, side: HTMLElement, label: Listing["label"], done: () => void, refresh = false) {
  side.hidden = false;
  const openIt = () => openDoc(v, item, () => v.retail(v.ctx.tails));
  const progress = (pt: string, en: string) => fill(side, labelBanner(label), el("div", { class: "ai-progress" }, t(pt, en)));
  try {
    if (refresh || !item.ai) {
      progress("baixando o documento e estimando o custo…", "fetching the document and estimating the cost…");
      if (!(await confirmCost(item))) return fill(side, el("div", { class: "ai-meta" }, t("cancelado", "cancelled")));
    }
    progress(mode === "rating" ? "lendo o relatório… (até 1 min)" : "lendo a transcrição… (documentos longos: 1–2 min)",
             mode === "rating" ? "reading the report… (up to 1 min)" : "reading the transcript… (long documents: 1–2 min)");
    const d = await post("/api/ipe/ai", { link: item.link, mode, title: title(item), refresh });
    item.ai = { generated_at: d.generated_at, model: d.model, fields: d.fields };
    showReading(side, d, label, openIt, () => read(v, item, mode, side, label, done, true));
    done();
  } catch (e) {
    fill(side, labelBanner(label), el("div", { class: "note warn" }, (e as Error).message));
  }
}

/** RATG header: the latest AI-read rating per agency (newest action first). */
function latestByAgency(items: Item[]): HTMLElement {
  const best = new Map<string, { f: Fields; when: string }>();
  for (const r of items) {
    const f = fieldsOf(r)[0];
    const ag = f && (f.agency_name || f.agency);
    if (!f || !ag || !f.grade) continue;
    const when = f.date_iso || r.delivered || "";
    if (!best.has(ag) || when > best.get(ag)!.when) best.set(ag, { f, when });
  }
  if (!best.size) {
    return el("div", { class: "rt-hint" }, t("Use PDF (leitura do layout, sem IA) ou ✦ IA em um relatório para extrair agência, nota, perspectiva e data; o resultado fica guardado e aparece aqui.",
                                             "Use PDF (layout reading, no AI) or ✦ AI on a report to extract agency, grade, outlook and date; the result is kept and shows here."));
  }
  return el("div", { class: "kpis sm rt-cards" }, ...[...best.entries()].sort((a, b) => (a[1].when < b[1].when ? 1 : -1)).map(([ag, { f, when }]) =>
    el("div", { class: "kpi sm" },
      el("div", { class: "kpi-l" }, ag),
      el("div", { class: `kpi-v rt-grade ${outlookTone(f.outlook)}` }, f.grade),
      el("div", { class: "kpi-f" }, [f.outlook, when ? date(when) : null].filter(Boolean).join(" · ")))));
}

function columns(v: View, mode: Mode, onRead: (r: Item) => void, onPdf: (r: Item) => void): { cols: Col<Item>[]; exportCols: Col<Item>[] } {
  const ai = (get: (f: Fields) => string | null | undefined, tone = false) => (r: Item) => {
    const [f, tag] = fieldsOf(r);
    const x = f ? get(f) : null;
    return x ? el("span", { class: tone ? `rt-fill ${outlookTone(f?.outlook)}` : "" }, x, " ", tag()) : null;
  };
  const common: Col<Item>[] = [
    { key: "delivered", label: t("Entrega", "Filed"), fmt: (x) => date(x), width: "92px" },
    ...(mode === "rating" ? [
      { key: "agency", label: t("Agência", "Agency"), raw: agencyOf, width: "130px",
        fmt: (_: any, r: Item) => (agencyOf(r) ? el("span", { class: "ellip", title: agencyOf(r)! }, agencyOf(r)!, r.ai?.fields?.agency_name ? [" ", aiTag()] : null) : null) },
      { key: "grade", label: t("Nota", "Grade"), raw: (r: Item) => fieldsOf(r)[0]?.grade ?? null, fmt: (_: any, r: Item) => ai((f) => f.grade, true)(r), width: "110px" },
      { key: "outlook", label: t("Perspectiva", "Outlook"), raw: (r: Item) => fieldsOf(r)[0]?.outlook ?? null, fmt: (_: any, r: Item) => ai((f) => f.outlook, true)(r), width: "110px" },
      { key: "action", label: t("Data da ação", "Action date"), raw: (r: Item) => fieldsOf(r)[0]?.date_iso ?? null,
        fmt: (_: any, r: Item) => ai((f) => (f.date_iso ? date(f.date_iso) : f.date))(r), width: "104px" },
    ] as Col<Item>[] : [
      { key: "reference", label: t("Referência", "Period"), fmt: (x: any) => date(x), width: "88px" },
    ] as Col<Item>[]),
    { key: "subject", label: t("Documento", "Document"), raw: title, fmt: (_, r) => el("span", { class: "ellip", title: `${r.category ?? ""} · ${r.type ?? ""}\n${title(r)}` }, title(r)) },
    { key: "match", label: t("Origem", "Match"), width: "100px",
      fmt: (x: Match) => el("span", { title: t(...MATCH[x].tip) }, t(...MATCH[x].label)),
      headTitle: (mode === "rating" ? ["type", "subject"] as Match[] : ["explicit", "call"] as Match[])
        .map((m) => `${t(...MATCH[m].label)} = ${t(...MATCH[m].tip)}`).join("; ") },
    ...(mode === "transcript" ? [{ key: "read", label: t("Resumo", "Summary"), raw: (r: Item) => (r.ai ? 1 : 0), width: "70px",
      fmt: (_: any, r: Item) => (r.ai ? el("span", {}, "✓ ", aiTag()) : null) } as Col<Item>] : []),
  ];
  const actions: Col<Item> = { key: "link", label: "", raw: () => null, width: mode === "rating" ? "172px" : "128px", fmt: (l, r) => (!l ? null : el("span", { class: "rt-act" },
    canView(l) ? el("a", { href: "#", title: t("Ver no terminal, com selo de como arquivado", "View in the terminal, with the as-filed stamp"),
                           onclick: (e: Event) => { e.preventDefault(); openDoc(v, r, () => v.retail(v.ctx.tails)); } }, t("ver", "view")) : null,
    canView(l) ? el("button", { class: "btn sm", onclick: () => onRead(r),
                                title: mode === "rating" ? t("Extrair agência, nota, perspectiva e data com IA", "Extract agency, grade, outlook and date with AI")
                                                         : t("Resumo da teleconferência por IA", "AI summary of the call") }, mode === "rating" ? "✦ IA" : t("✦ Resumo", "✦ Summary")) : null,
    canView(l) && mode === "rating" ? el("button", { class: "btn sm", onclick: () => onPdf(r),
      title: t("Ler agência, nota, escala, perspectiva e data do layout do PDF (pdfplumber, sem IA); se nada for encontrado, use ✦ IA",
               "Read agency, grade, scale, outlook and date from the PDF layout (pdfplumber, no AI); if nothing is found, use ✦ AI") }, "PDF") : null,
    el("a", { href: l, target: "_blank", rel: "noopener noreferrer", title: t("Abrir na fonte", "Open at source") }, "↗"))) };
  return { cols: [...common, actions], exportCols: common };
}

async function renderList(v: View, mode: Mode) {
  const tails = v.ctx.tails;
  const years = tails.find((x) => YEARS.includes(x)) ?? "3Y";
  const only = tails.includes(ONLY);
  const go = (y: string, o: boolean) => v.retail([...(y === "3Y" ? [] : [y]), ...(o ? [ONLY] : [])]);
  const sb = (label: string, on: boolean, run: () => void, title?: string) =>
    el("button", { type: "button", class: on ? "on" : "", "aria-pressed": String(on), title, onclick: run }, label);
  v.tool.replaceChildren(
    el("span", { class: "cap" }, t("anos do IPE", "IPE years")),
    el("div", { class: "seg" }, ...YEARS.map((y) => sb(y.replace("Y", t("A", "Y")), y === years, () => go(y, only)))),
    ...(mode === "rating" ? [el("span", { class: "tb-gap" }),
      el("div", { class: "seg" },
        sb(t("Todos", "All"), !only, () => go(years, false), t("Relatórios e documentos cujo assunto cita rating", "Reports and filings whose subject mentions a rating")),
        sb(t("Só relatórios", "Reports only"), only, () => go(years, true), t(`Só o tipo IPE "Relatório de Agência de Rating"`, `Only the IPE type "Relatório de Agência de Rating"`)))] : []),
    el("button", { class: "btn sm", onclick: () => v.run(`${v.ctx.security} DOCS`) }, "DOCS"));
  loading(v, "CVM IPE");
  let d: Listing;
  try {
    d = await api(`/api/${mode === "rating" ? "ratg" : "trns"}/${v.ctx.security}?${qs({ years: parseInt(years) })}`, { signal: v.signal });
  } catch (e) {
    return showError(v, e);
  }
  v.subtitle(d.security.name ?? "");
  const status = { source: d.meta.source?.startsWith("FIXTURE") ? "FIXTURE" : "CVM IPE", ingested: d.meta.fetched_at,
                   base: `${d.years[0]}–${d.years[1]}`, ...sourceBadge(d.meta.source, d.meta.fetched_at, 60 * 24, d.meta.stale) };
  const items = d.items.filter((r) => !only || r.match === "type");
  if (!items.length) {
    emptyState(v, mode === "rating" ? `Nenhum relatório de rating no IPE de ${d.years[0]} a ${d.years[1]}` : `Nenhuma transcrição no IPE de ${d.years[0]} a ${d.years[1]} — muitas empresas só publicam o áudio ou a apresentação`,
               mode === "rating" ? `No rating report in IPE from ${d.years[0]} to ${d.years[1]}` : `No transcript in IPE from ${d.years[0]} to ${d.years[1]} — many companies publish only the audio or the slides`,
               [`${v.ctx.security} DOCS`, ...(years !== "6Y" ? [`${v.ctx.security} ${mode === "rating" ? "RATG" : "TRNS"} 6Y`] : [])]);
    return v.status(status);
  }
  const side = el("div", { class: "rt-side", hidden: true });
  const head = el("div");
  const holder = el("div");
  const { cols, exportCols } = columns(v, mode, (r) => read(v, r, mode, side, d.label, paint), (r) => readPdf(v, r, side, d.label, paint));
  // Repainted after each AI reading, so the new fields show in the table and the header cards.
  function paint() {
    if (mode === "rating") fill(head, latestByAgency(items));
    holder.replaceChildren(table(items, cols, { sortable: true, fit: true }));
  }
  const errs = Object.entries(d.errors);
  fill(v.body, el("div", { class: "rt-root" },
    el("div", { class: "rt-main" },
      el("div", { class: "chips rt-chips" },
        ...(Object.entries(d.counts) as [Match, number][]).map(([m, n]) =>
          el("span", { class: "covchip", title: t(...MATCH[m].tip) }, `${n} ${t(...MATCH[m].chip)}`)),
        el("span", { class: "covchip" }, `IPE ${d.years[0]}–${d.years[1]}`),
        errs.length ? el("span", { class: "covchip rt-bad", title: errs.map(([y, m]) => `${y}: ${m}`).join("\n") },
          t(`sem o IPE de ${errs.map(([y]) => y).join(", ")}`, `IPE missing for ${errs.map(([y]) => y).join(", ")}`)) : null),
      head, holder,
      ...d.notes.map((n) => el("div", { class: "note" }, t(n.pt, n.en)))),
    side));
  paint();
  v.setExport(() => tableExport(`${v.ctx.security}_${mode === "rating" ? "ratings" : "transcricoes"}`, items, exportCols));
  v.status(status);
}

register({
  name: "RATG",
  title: ["Ratings de crédito (IPE/CVM)", "Credit ratings (CVM IPE)"],
  needsSecurity: true,
  tails: [...YEARS, ONLY],
  usage: "<TICKER> RATG [1Y…6Y] [TIPO]",
  examples: ["PETR4 RATG", "VALE3 RATG", "DEMO3 RATG"],
  help: [
    "Relatórios de agências de classificação de risco que a companhia arquivou no IPE da CVM (tipo \"Relatório de Agência de Rating\", categoria \"Dados Econômico-Financeiros\") e, marcados como 'assunto', documentos de outros tipos cujo assunto cita rating ou uma agência (ex.: fato relevante sobre elevação de nota). Padrão: este ano e os dois anteriores (1Y…6Y escolhe quantos anos do IPE ler; TIPO mostra só os relatórios). A agência vem do nome no assunto. 'ver' abre o relatório no visualizador com o selo COMO ARQUIVADO; ✦ IA lê o relatório com a IA (sua chave Anthropic, dentro do orçamento diário) e extrai agência, nota, escala, perspectiva, data da ação e escopo, com citação da página — sempre rotulado 'extraído por IA — conferir'. A leitura fica guardada por documento: o topo mostra a nota mais recente por agência.",
    "Credit-rating agency reports the company filed on CVM IPE (type \"Relatório de Agência de Rating\", category \"Dados Econômico-Financeiros\") plus, marked 'subject', filings of other types whose subject names a rating or an agency (e.g. a material fact on an upgrade). Default: this year and the two before (1Y…6Y picks how many IPE years to read; TIPO shows reports only). The agency comes from the name in the subject. 'view' opens the report in the viewer with the AS FILED stamp; ✦ AI reads it with AI (your Anthropic key, within the daily budget) and extracts agency, grade, scale, outlook, action date and scope, with page citations — always labelled 'AI-extracted — check'. Readings are kept per document: the top shows the latest grade per agency.",
  ],
  render: (v) => renderList(v, "rating"),
});

register({
  name: "TRNS",
  title: ["Transcrições de teleconferências (IPE/CVM)", "Earnings-call transcripts (CVM IPE)"],
  needsSecurity: true,
  tails: YEARS,
  usage: "<TICKER> TRNS [1Y…6Y]",
  examples: ["ITUB4 TRNS", "WEGE3 TRNS", "DEMO3 TRNS"],
  help: [
    "Transcrições de teleconferências de resultados arquivadas no IPE da CVM. O IPE não tem categoria nem tipo para transcrições: as empresas as arquivam por vontade própria, em geral em \"Comunicado ao Mercado › Apresentações a analistas/agentes do mercado\". A seleção é por palavras-chave no tipo, espécie e assunto: 'transcrição' quando citam transcrição/transcript; 'call' quando um documento de apresentação a analistas trata da teleconferência (teleconferência, conference call, webcast — convites e avisos de data ficam de fora), que pode conter só os slides: confira. Padrão: este ano e os dois anteriores (1Y…6Y). 'ver' abre no visualizador com o selo COMO ARQUIVADO; ✦ Resumo lê a transcrição com a IA (sua chave Anthropic, dentro do orçamento diário): destaques, guidance, perguntas dos analistas e respostas, tom da administração e riscos, com citação da página — rotulado 'extraído por IA — conferir' e guardado por documento. Muitas empresas só publicam o áudio ou a apresentação: veja DOCS.",
    "Earnings-call transcripts filed on CVM IPE. IPE has no category or type for transcripts: companies file them voluntarily, usually as \"Comunicado ao Mercado › Apresentações a analistas/agentes do mercado\". Selection is by keywords in type, kind and subject: 'transcript' when they name a transcription; 'call' when an analyst-presentation filing is about the call (teleconferência, conference call, webcast — invitations and date notices excluded), which may hold only the slides: check. Default: this year and the two before (1Y…6Y). 'view' opens it in the viewer with the AS FILED stamp; ✦ Summary reads the transcript with AI (your Anthropic key, within the daily budget): highlights, guidance, analysts' questions and answers, management's tone and risks, with page citations — labelled 'AI-extracted — check' and kept per document. Many companies publish only the audio or the slides: see DOCS.",
  ],
  render: (v) => renderList(v, "transcript"),
});
