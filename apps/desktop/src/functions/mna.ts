// MNA — M&A deal scanner: SEC EDGAR deal filings (S-4, merger proxies, tender offers, 13E-3, 425, 8-K items 1.01/2.01,
// activist 13D) and CVM IPE material facts (incorporação, fusão, cisão, OPA, alienação de controle, aquisição…), grouped
// into deals by target. Tabs: 1 all, 2 US, 3 Brazil; blue sub-tabs: window and minimum confidence. "MNA PETR4" /
// "MNA AAPL US" = one company over a year. A row opens the deal (all its filings); a filing opens in the document viewer.
// Every choice is a tail token (US|BR, D7…D365, ALTA|MEDIA, ticker), so the panel keeps it.
import { api, qs } from "../api";
import { refreshAfter } from "../refresh";
import { register } from "../command";
import { big, date, num, t } from "../format";
import { head, kvStrip, numberKeys, redBar, subsRow, tabsRow } from "../screen";
import { el, fill, loading, showError, table, tableExport, toast, type Col } from "../ui";
import { canView, openDoc } from "./docview";
import "./mna.css";

const MARKETS: [tail: string, pt: string, en: string][] = [["", "Recentes", "Recent deals"], ["US", "EUA", "US"], ["BR", "Brasil", "Brazil"]];
const WINDOWS = [7, 30, 90, 180, 365];
const CONFS: [tail: string, api: string, pt: string, en: string][] = [["", "", "Toda confiança", "Any confidence"],
  ["MEDIA", "medium", "Média ou alta", "Medium or high"], ["ALTA", "high", "Só alta", "High only"]];
const KNOWN = new Set(["US", "BR", "ALL", "ALTA", "MEDIA", ...WINDOWS.map((d) => `D${d}`)]);

const TYPES: Record<string, [string, string]> = {
  tender_offer: ["Oferta (tender offer)", "Tender offer"], going_private: ["Fechamento de capital (13E-3)", "Going private (13E-3)"],
  merger_agreement: ["Acordo de fusão", "Merger agreement"], acquisition_agreement: ["Acordo de compra", "Purchase agreement"],
  merger_proxy: ["Proxy da fusão", "Merger proxy"], registration: ["Registro S-4", "S-4 registration"],
  target_response: ["Resposta do alvo (14D-9)", "Target response (14D-9)"], communication: ["Comunicação (425)", "Communication (425)"],
  issuer_tender: ["Oferta da emissora", "Issuer tender offer"], activist_13d: ["13D ativista", "Activist 13D"],
  completion: ["8-K conclusão", "8-K completion"], termination: ["8-K rescisão", "8-K termination"],
  shareholder_vote: ["Votação de acionistas", "Shareholder vote"], delisting: ["Deslistagem (25-NSE)", "Delisting (25-NSE)"],
  update: ["Atualização", "Update"],
  opa: ["OPA", "Tender offer (OPA)"], incorporacao_acoes: ["Incorporação de ações", "Share merger"], fusao: ["Fusão", "Merger"],
  alienacao_controle: ["Alienação de controle", "Sale of control"], incorporacao: ["Incorporação", "Merger by absorption"],
  combinacao: ["Combinação de negócios", "Business combination"], cisao: ["Cisão", "Spin-off / split"],
  aquisicao: ["Aquisição", "Acquisition"], joint_venture: ["Joint venture", "Joint venture"], alienacao: ["Alienação / venda", "Divestiture"],
  mou: ["Memorando de entendimentos", "MoU"],
};
const STATUS: Record<string, [string, string]> = { announced: ["Anunciado", "Announced"], pending: ["Em andamento", "Pending"],
  completed: ["Concluído", "Completed"], terminated: ["Encerrado", "Terminated"] };
const CONF: Record<string, [string, string]> = { high: ["Alta", "High"], medium: ["Média", "Medium"], low: ["Baixa", "Low"] };
const tr = (m: Record<string, [string, string]>, k?: string | null) => (k && m[k] ? t(...m[k]) : k ?? "—");

type Party = { name?: string; cik?: number; cd?: string; ticker?: string } | null;
const pname = (p: Party) => (p ? `${p.name ?? "—"}${p.ticker ? ` (${p.ticker})` : ""}` : "—");
const secOf = (p: Party, market: string) => (p?.ticker ? (market === "US" ? `${p.ticker}.US` : p.ticker) : null);

function money(v: any): string {
  if (!v) return "";
  const cur = v.currency === "BRL" ? "R$" : "US$";
  if (v.kind === "per_share") return `${cur} ${num(v.amount, 2)}${t("/ação", "/sh")}`;
  return `${cur} ${big(v.amount)}`;
}

function valueCell(d: any) {
  if (d.value) {
    const how = d.value.kind === "fee" ? t("tabela de taxas da SEC (transaction valuation)", "SEC fee table (transaction valuation)")
      : d.value.kind === "per_share" ? t("preço por ação", "price per share") : t("valor declarado no texto", "value stated in the text");
    return el("span", { class: `mna-val mna-v-${d.value.kind}`, title: `${how}\n${d.value.text ?? ""}` }, money(d.value));
  }
  return el("span", { class: "mna-nov", title: d.value_status === "pending"
    ? t("Documentos ainda sendo lidos em segundo plano", "Documents still being read in the background")
    : t("Valor não declarado (ou não reconhecido) no resumo / comunicado", "Value not stated (or not recognised) in the summary / release") },
  d.value_status === "pending" ? t("lendo…", "reading…") : t("não extraído", "unparsed"));
}

const statusChip = (s: string) => el("span", { class: `mna-st mna-st-${s}` }, tr(STATUS, s));
const confCell = (c: string) => el("span", { class: `mna-cf mna-cf-${c}` }, tr(CONF, c));

register({
  name: "MNA",
  title: ["Fusões e aquisições (SEC / CVM)", "M&A deal scanner (SEC / CVM)"],
  aliases: ["DEALS", "MERGERS"],
  tails: [...KNOWN],
  usage: "MNA [US|BR] [D7|D30|D90|D180|D365] [ALTA|MEDIA] [TICKER]",
  examples: ["MNA", "MNA BR", "MNA PETR4", "MNA AAPL US", "MNA US D90 ALTA"],
  help: [
    "Varredura de fusões e aquisições a partir dos documentos dos reguladores, agrupados em negócios (um por empresa-alvo). " +
    "EUA — busca textual do SEC EDGAR: confiança ALTA para S-4, DEFM14A/PREM14A (proxy da fusão), SC TO-T (oferta), SC 14D-9 (resposta do alvo) e SC 13E-3 (fechamento de capital); MÉDIA para 425, SC TO-C, 8-K com itens 1.01 (acordo), 2.01/5.01 (conclusão) ou 1.02 (rescisão) que citam acordo de fusão ou de compra, 13D com linguagem ativista e SC TO-I só quando cita acordo de fusão; BAIXA para 8-K 1.01 com 2.03 (provável financiamento) e rescisões. 25-NSE (deslistagem) só marca como concluído um negócio já encontrado. Alvo = empresa 'subject' do documento (a SEC lista o alvo primeiro); proxy/14D-9 = alvo, S-4 = adquirente; em 8-K/425 o papel vem do texto do comunicado quando possível. Valor: tabela de taxas (transaction valuation), ou valor declarado no comunicado (enterprise/equity/transaction value, consideração agregada), ou preço por ação — senão 'não extraído'. " +
    "Brasil — arquivo IPE da CVM: Fato Relevante (ALTA/MÉDIA), Comunicado ao Mercado (MÉDIA/BAIXA; declarações de participação relevante do art. 12 ficam fora), OPA e Protocolo e Justificação criam negócios; atas de assembleia e de conselho só se juntam a um negócio da mesma empresa. Palavras-chave no assunto (sem acento): incorporação de ações, incorporação, fusão, cisão, alienação de controle, OPA / oferta pública de aquisição, combinação de negócios, joint venture, memorando de entendimentos, aquisição, alienação / venda; recompras, ações em tesouraria, vagões, blocos exploratórios e similares ficam fora. Incorporação de subsidiária integral é marcada como reorganização interna. Status: concluído (conclusão, consumação, fechamento), encerrado (rescisão, encerramento das negociações), em andamento (aprovação, CADE, assembleia, cronograma, laudo, edital). " +
    "Ressalvas: tudo é por formulário e palavras-chave — há falsos positivos (um contrato de crédito encerrado no fechamento, uma venda de ativos) e omissões; o papel das partes e a contraparte no Brasil são extraídos do texto e podem errar; o IPE só tem a data de entrega e fica dias atrás do RAD. Teclas: 1/2/3 abas; / busca por nome; clique abre o negócio e cada documento no visualizador. 'MNA PETR4' ou 'MNA AAPL US' mostram uma empresa em 365 dias.",
    "M&A scan built from regulator filings, grouped into deals (one per target company). " +
    "US — SEC EDGAR full-text search: HIGH confidence for S-4, DEFM14A/PREM14A (merger proxy), SC TO-T (tender offer), SC 14D-9 (target response) and SC 13E-3 (going private); MEDIUM for 425, SC TO-C, 8-Ks with items 1.01 (agreement), 2.01/5.01 (completion) or 1.02 (termination) that mention a merger or purchase agreement, 13Ds with activist wording and SC TO-I only when it mentions a merger agreement; LOW for 8-K 1.01 with 2.03 (likely financing) and terminations. 25-NSE (delisting) only marks an already found deal as completed. Target = the filing's subject company (the SEC lists the target first); proxy/14D-9 = target, S-4 = acquirer; on 8-K/425 the role comes from the release wording when possible. Value: the fee table (transaction valuation), else a value stated in the release (enterprise/equity/transaction value, aggregate consideration), else a per-share price — otherwise 'unparsed'. " +
    "Brazil — CVM IPE file: Fato Relevante (HIGH/MEDIUM), Comunicado ao Mercado (MEDIUM/LOW; art. 12 relevant-holding declarations are left out), OPA documents and the Protocolo e Justificação create deals; shareholder and board meeting documents only join a deal of the same company. Subject keywords (accent-folded): incorporação de ações, incorporação, fusão, cisão, alienação de controle, OPA / oferta pública de aquisição, combinação de negócios, joint venture, memorando de entendimentos, aquisição, alienação / venda; buybacks, treasury shares, railcars, exploration blocks and the like are left out. Merging a wholly owned subsidiary is flagged as an internal reorganisation. Status: completed (conclusão, consumação, fechamento), terminated (rescisão, end of negotiations), pending (approval, CADE, meeting, timetable, appraisal, tender notice). " +
    "Caveats: everything is form- and keyword-based — expect false positives (a credit agreement ended at closing, an asset sale) and misses; party roles and the Brazilian counterpart are read from text and can be wrong; IPE carries the delivery date only and runs days behind RAD. Keys: 1/2/3 tabs; / name search; a click opens the deal and each filing in the document viewer. 'MNA PETR4' or 'MNA AAPL US' show one company over 365 days.",
  ],
  async render(v) {
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const tk = tails.find((x) => !KNOWN.has(x)) ?? v.ctx.security ?? "";
    const company = tk ? (tails.includes("US") && !/\.US$/.test(tk) ? `${tk} US` : tk) : "";
    const market = company ? "" : (MARKETS.find((m) => m[0] && tails.includes(m[0])) ?? MARKETS[0])[0];
    const winTail = tails.find((x) => /^D\d+$/.test(x));
    const days = winTail ? Number(winTail.slice(1)) : company ? 365 : 30;
    const conf = CONFS.find((c) => c[0] && tails.includes(c[0])) ?? CONFS[0];
    const go = (o: { m?: string; d?: number; c?: string; q?: string | null }) => {
      const q = o.q === undefined ? company : o.q ?? "";
      const d = o.d ?? days;
      v.retail([...(q ? q.split(" ") : [(o.m ?? market)].filter(Boolean)), ...(d !== (q ? 365 : 30) ? [`D${d}`] : []),
                ...((o.c ?? conf[0]) ? [o.c ?? conf[0]] : [])]);
    };
    let filter = "";
    let deals: any[] = [];
    let last: any = null;
    let detail: any = null;
    const input = el("input", { class: "field mna-q", placeholder: t("filtrar por nome  ( / ) · Enter num ticker = empresa", "filter by name  ( / ) · Enter on a ticker = company"), spellcheck: false }) as HTMLInputElement;
    input.addEventListener("input", () => { filter = input.value.trim().toLowerCase(); if (!detail) paintList(); });
    input.addEventListener("keydown", (e) => {
      // Enter on a ticker ("PETR4", "AAPL US", "AAPL.US") opens that company's deals over a year; names just filter
      const tkv = input.value.trim().toUpperCase();
      if (e.key === "Enter" && /^([A-Z]{4}\d{1,2}[A-Z]?|[A-Z][A-Z.\-]{0,5}(\.US| US))$/.test(tkv)) go({ q: tkv.replace(/\.US$/, " US") });
      if (e.key === "Escape") { input.value = ""; filter = ""; paintList(); input.blur(); }
    });
    const onSlash = (e: KeyboardEvent) => {
      if (e.key === "/" && v.body.closest(".panel.active") && document.activeElement?.tagName !== "INPUT") { e.preventDefault(); input.focus(); }
    };
    window.addEventListener("keydown", onSlash);
    v.onDispose(() => window.removeEventListener("keydown", onSlash));

    const refresh = async () => {
      toast(t("Consultando SEC e CVM…", "Checking SEC and CVM…"));
      try { await api(`/api/mna?${qs({ refresh: 1, days })}`, { signal: v.signal }); } catch { /* shown on the next paint */ }
      void load(false);
    };
    v.tool.replaceChildren(head(
      redBar({ acts: [el("button", { class: "fa-act", onclick: refresh, title: t("Reler agora os dias mais recentes da SEC", "Re-read the newest SEC days now") },
        t("Atualizar", "Refresh")), input],
        right: [company ? `${t("Negócios de", "Deals of")} ${company}` : t("Fusões e aquisições — SEC EDGAR · CVM IPE", "Mergers & acquisitions — SEC EDGAR · CVM IPE")] }),
      tabsRow(MARKETS.map((m, i) => ({ label: t(m[1], m[2]), n: i + 1, on: !company && m[0] === market, run: () => go({ m: m[0], q: null }) }))),
      subsRow([...WINDOWS.map((d) => ({ label: d === 365 ? t("1 ano", "1 year") : `${d} ${t("dias", "days")}`, on: d === days, run: () => go({ d }) })),
               ...CONFS.map((c) => ({ label: t(c[2], c[3]), on: c === conf, run: () => go({ c: c[0] }) })),
               ...(company ? [{ label: t("✕ limpar empresa", "✕ clear company"), on: false, run: () => go({ q: null, d: 30 }) }] : [])])));
    numberKeys(v, (n) => (n >= 1 && n <= 3 ? (go({ m: MARKETS[n - 1][0], q: null }), true) : false));

    const cols: Col<any>[] = [
      { key: "last", label: t("Data", "Date"), width: "74px", num: true, fmt: (x) => date(x), title: (d) => `${t("Primeiro documento", "First filing")} ${date(d.first)}` },
      { key: "target", label: t("Alvo", "Target"), fmt: (x, d) => (x ? pname(x) : el("span", { class: "mna-party", title: t("Papel não identificado: empresa que entregou o documento", "Role not identified: the filing company") },
          `${pname(d.party)} ${d.seller ? t("(vendedora)", "(seller)") : "?"}`)), raw: (d) => pname(d.target ?? d.party),
        title: (d) => [pname(d.target ?? d.party), d.counterpart ? `${t("Contraparte (do assunto)", "Counterpart (from subject)")}: ${d.counterpart}` : ""].filter(Boolean).join("\n") },
      { key: "acquirer", label: t("Adquirente / proponente", "Acquirer / bidder"), fmt: (x) => pname(x), raw: (d) => pname(d.acquirer) },
      { key: "type", label: t("Tipo", "Type"), width: "150px", fmt: (x, d) => `${tr(TYPES, x)}${d.internal ? t(" · interna", " · internal") : ""}` },
      { key: "value", label: t("Valor", "Value"), width: "104px", num: true, fmt: (_, d) => valueCell(d), raw: (d) => d.value?.amount ?? null },
      { key: "market", label: t("Mercado", "Mkt"), width: "46px" },
      { key: "status", label: "Status", width: "92px", fmt: (x) => statusChip(x), raw: (d) => tr(STATUS, d.status) },
      { key: "confidence", label: t("Conf.", "Conf."), width: "52px", fmt: (x) => confCell(x), raw: (d) => tr(CONF, d.confidence) },
      { key: "filings", label: t("Docs", "Docs"), width: "40px", num: true, fmt: (x) => String(x.length), raw: (d) => d.filings.length },
    ];

    const visible = () => (filter ? deals.filter((d) => [d.target, d.acquirer, d.party].some((p) => p && `${p.name ?? ""} ${p.ticker ?? ""}`.toLowerCase().includes(filter))
      || (d.counterpart ?? "").toLowerCase().includes(filter)) : deals);

    function notes(): HTMLElement {
      const us = last?.us, br = last?.br;
      const bits: (string | HTMLElement)[] = [];
      if (us?.refreshing) bits.push(el("span", { class: "mna-busy" }, `${t("SEC: lendo em segundo plano", "SEC: reading in the background")}${us.phase ? ` (${us.phase})` : ""}…`));
      if (us?.error) bits.push(el("span", { class: "mna-err" }, `SEC: ${String(us.error).replace(/^SEC EDGAR: /, "")}`));
      if (br?.error) bits.push(el("span", { class: "mna-err" }, `CVM: ${br.error}`));
      if (br?.latest_delivery) bits.push(`${t("CVM IPE: entrega mais recente", "CVM IPE: latest delivery")} ${date(br.latest_delivery)}`);
      if (last?.error) bits.push(el("span", { class: "mna-err" }, last.error));
      bits.push(el("span", { class: "muted", title: last?.note ?? "" }, t("Classificação por palavras-chave: há falsos positivos (ver HELP).", "Keyword-based classification: expect false positives (see HELP).")));
      return el("div", { class: "mna-note" }, ...bits.flatMap((b, i) => (i ? [" · ", b] : [b])));
    }

    function paintList() {
      detail = null;
      const tab = MARKETS.find((m) => m[0] === market) ?? MARKETS[0];
      v.subtitle(company || t(tab[1], tab[2]));
      const rows = visible();
      const scroll = v.body.scrollTop;
      fill(v.body, notes(), rows.length
        ? table(rows, cols, { fit: true, numbered: true, sortable: true, onRow: (d) => paintDeal(d), sec: (d) => secOf(d.target ?? d.party, d.market),
                              rowClass: (d) => `mna-r-${d.status} mna-c-${d.confidence}` })
        : el("div", { class: "empty" }, last?.us?.refreshing
          ? t("Primeira leitura da SEC em andamento (~30 s); a lista atualiza sozinha.", "First SEC read in progress (~30 s); the list refreshes by itself.")
          : t("Nenhum negócio com esses filtros.", "No deals with these filters.")));
      v.body.scrollTop = scroll;
      v.setExport(() => tableExport(`mna${company ? `_${company.replace(/\W+/g, "_")}` : market ? `_${market}` : ""}`, rows, cols));
    }

    function paintDeal(d: any) {
      detail = d;
      const fcols: Col<any>[] = [
        { key: "date", label: t("Entrega", "Filed"), width: "78px", num: true, fmt: (x) => date(x) },
        { key: "form", label: t("Documento", "Form"), width: "150px", title: (f) => f.form },
        { key: "type", label: t("Classificação", "Classified as"), width: "170px", fmt: (x, f) => `${tr(TYPES, x)}${f.internal ? t(" · interna", " · internal") : ""}` },
        { key: "status", label: "Status", width: "92px", fmt: (x) => (x ? statusChip(x) : "—") },
        { key: "confidence", label: t("Conf.", "Conf."), width: "52px", fmt: (x) => confCell(x) },
        { key: "title", label: t("Assunto / entidades", "Subject / entities"), fmt: (x, f) => (f.entities?.length > 1 || d.market === "US" ? `${x} — ${f.entities.join(" · ")}` : x),
          title: (f) => `${f.title}\n${(f.entities ?? []).join("\n")}` },
      ];
      const back = () => paintDeal(d);
      const open = (f: any) => {
        if (canView(f.link)) void openDoc(v, { link: f.link, delivered: f.date, category: f.form, subject: f.title, version: f.version }, back);
        else if (f.link) window.open(f.link, "_blank", "noopener");
      };
      fill(v.body,
        el("div", { class: "chips mna-dhead" },
          el("button", { class: "chip", onclick: () => paintList() }, t("◂ Negócios", "◂ Deals")),
          el("b", { class: "mna-dtitle" }, `${pname(d.target ?? d.party)}${d.acquirer ? ` ← ${pname(d.acquirer)}` : ""}`)),
        kvStrip([
          [t("Tipo", "Type"), tr(TYPES, d.type)], ["Status", tr(STATUS, d.status), `mna-st-${d.status}`],
          [t("Confiança", "Confidence"), tr(CONF, d.confidence)],
          [t("Valor", "Value"), d.value ? money(d.value) : (d.value_status === "pending" ? t("lendo…", "reading…") : t("não extraído", "unparsed"))],
          [t("Mercado", "Market"), d.market], [t("Período", "Period"), `${date(d.first)} → ${date(d.last)}`],
          d.counterpart ? [t("Contraparte (assunto)", "Counterpart (subject)"), d.counterpart] : null,
        ]),
        d.value?.text ? el("div", { class: "mna-quote", title: d.value.url ?? "" }, `“…${d.value.text}…”`) : null,
        table(d.filings, fcols, { fit: true, numbered: true, onRow: open, rowClass: (f) => (canView(f.link) ? "" : "muted") }),
        el("div", { class: "mna-note muted" }, t("Clique abre o documento no visualizador (como arquivado). Classificação automática — confira no documento.",
          "Click opens the filing in the viewer (as filed). Automatic classification — check it in the filing.")));
      v.subtitle(pname(d.target ?? d.party));
      v.setExport(() => tableExport(`mna_deal_${String(d.id).replace(/\W+/g, "_")}`, d.filings, fcols));
    }

    let stopRefresh: (() => void) | undefined;
    let refreshSeq = 0;
    const load = async (first: boolean) => {
      stopRefresh?.();
      const seq = ++refreshSeq;
      if (first) loading(v, "SEC EDGAR · CVM IPE");
      try {
        const data = await api(`/api/mna?${qs({ market: market || undefined, days, q: company || undefined, confidence: conf[1] || undefined })}`,
          { signal: v.signal, timeoutMs: 60_000 });
        if (v.signal.aborted || seq !== refreshSeq) return;
        last = data;
        deals = last.deals ?? [];
        if (detail) {
          const again = deals.find((d) => d.id === detail.id);
          if (again && v.body.querySelector(".mna-dhead")) paintDeal(again);
        } else if (!v.body.querySelector("iframe")) paintList();
        const c = last.counts ?? {};
        v.status({ source: "SEC EDGAR full-text search · CVM IPE", ingested: last.us?.coverage?.fetched_at ?? last.br?.fetched_at,
                   base: `${c.deals ?? 0} ${t("negócios", "deals")} (US ${c.us ?? 0} · BR ${c.br ?? 0}) · ${date(last.window?.from)} → ${date(last.window?.to)}`,
                   badge: last.us?.error || last.br?.error ? "stale" : "fresh",
                   badgeText: last.us?.refreshing ? t("lendo SEC…", "reading SEC…") : t("palavras-chave", "keyword-based") });
        // while the worker reads the SEC (or documents) in the background, poll quickly; otherwise every 5 min
        stopRefresh = refreshAfter(v.every, last.us?.refreshing ? 6_000 : deals.some((d) => d.value_status === "pending") ? 45_000 : 300_000, () => load(false));
      } catch (e) {
        if (v.signal.aborted || seq !== refreshSeq) return;
        if (first) showError(v, e);
        else stopRefresh = refreshAfter(v.every, 60_000, () => load(false));
      }
    };
    await load(true);
  },
});
