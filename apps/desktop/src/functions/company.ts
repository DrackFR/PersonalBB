// Company functions: DIV, DOCS (Brazilian listed companies via CVM + brapi).
import { api, qs } from "../api";
import { register } from "../command";
import { curSym, date, num, t } from "../format";
import { el, emptyState, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { canView, openDoc } from "./docview";
import { withBar } from "./actbar";

// DESC lives in des.ts (security description in the terminal's DES layout).
// FIN lives in fin.ts (financial analysis in the terminal's FA layout).

// ------------------------------------------------------------------ DIV
register({
  name: "DIV",
  title: ["Proventos", "Dividends"],
  needsSecurity: true,
  aliases: ["DVD"],
  usage: "<TICKER> DIV",
  help: [
    "Dividendos e JCP com data-com (último dia com direito), pagamento e aprovação, e os eventos em ações: desdobramentos, grupamentos e bonificações com o fator. Valores por ação de hoje (reexpressos pelos eventos posteriores) ao lado do valor declarado na época e do fator entre eles; ≈ marca o declarado estimado quando a brapi não o enviou. Fontes: brapi (B3) e Tiingo (EUA). JCP mostrado bruto.",
    "Cash dividends and JCP with last-cum date, payment and approval dates, plus stock events: splits, reverse splits and bonus shares with their factor. Amounts per today's share (restated for later events) beside the amount declared at the time and the factor between them; ≈ marks an estimated declared amount when brapi did not send it. Sources: brapi (B3) and Tiingo (US). JCP shown gross.",
  ],
  async render(v) {
    v.tool.replaceChildren(withBar(v, { sec: v.ctx.security, title: t("Proventos", "Dividend / Split Summary"), fns: [["GD", t("Gráfico de proventos", "Dividend graph")], ["DVDCAL", t("Calendário de proventos", "Dividend calendar")], ["CACS", t("Eventos da empresa", "Company events")], ["FIN", t("Análise financeira", "Financial analysis")]] }));
    loading(v, "brapi");
    try {
      const [d, ev] = await Promise.all([
        api(`/api/div/${v.ctx.security}`, { signal: v.signal }),
        api(`/api/events/${v.ctx.security}`, { signal: v.signal }).catch(() => ({ items: [] })),
      ]);
      if (!d.items.length && !ev.items.length) return emptyState(v, "Nenhum provento retornado pela fonte", "No dividends returned by the source");
      const evLabel: Record<string, [string, string]> = { DESDOBRAMENTO: ["Desdobramento", "Split"], GRUPAMENTO: ["Grupamento", "Reverse split"],
                                                        BONIFICACAO: ["Bonificação", "Bonus shares"] };
      const evCols: Col<any>[] = [
        { key: "date", label: t("Data-com", "Last cum date"), fmt: date },
        { key: "label", label: t("Evento", "Event"), fmt: (x) => (evLabel[x] ? t(...evLabel[x]) : x) },
        { key: "text", label: t("Proporção", "Ratio") },
        { key: "factor", label: t("Fator", "Factor"), num: true, fmt: (x) => num(x, 4) },
        { key: "approved", label: t("Aprovação", "Approved"), fmt: date },
      ];
      const events = ev.items.length ? [el("div", { class: "sect" }, t("Eventos em ações (desdobramento, grupamento, bonificação)", "Stock events (splits, reverse splits, bonus shares)")),
                                        table(ev.items, evCols, { sortable: true })] : [];
      const yearAgo = new Date(Date.now() - 365 * 864e5).toISOString().slice(0, 10);
      const declared = d.items.some((x: any) => x.rate_declared != null);
      const estimated = d.items.filter((x: any) => x.rate_basis === "brapi" && x.rate_declared != null).length;
      const ttm = d.items.filter((x: any) => x.ex_date >= yearAgo).reduce((s: number, x: any) => s + (x.rate ?? 0), 0);
      const cols: Col<any>[] = [
        { key: "ex_date", label: t("Data-com", "Last cum date"), fmt: date },
        { key: "pay_date", label: t("Pagamento", "Payment"), fmt: date },
        { key: "label", label: t("Tipo", "Type") },
        { key: "rate", label: `${curSym(d.security?.currency)}/${t("ação", "share")}`, num: true, fmt: (x) => num(x, 6),
          title: () => t("Por ação atual (reexpresso por desdobramentos/grupamentos/bonificações posteriores)", "Per current share (restated for later splits, reverse splits and bonus shares)") },
        // As declared (per share at the time) beside the current-share amount, with the factor of the later share events
        // between them. rate_basis "brapi": brapi sent no declared amount (rawRate, Pro plan), so it is estimated as
        // rate × factor — marked "≈".
        ...(declared
          ? [{ key: "rate_declared", label: t("Declarado", "As declared"), num: true,
               fmt: (x: any, r: any) => `${r.rate_basis === "brapi" && x != null ? "≈ " : ""}${num(x ?? r.rate, 6)}`,
               raw: (r: any) => r.rate_declared ?? r.rate,
               title: (r: any) => (r.rate_basis === "brapi"
                 ? t("Estimado: valor por ação atual × fator dos eventos posteriores (a brapi não enviou o valor declarado)", "Estimated: current-share amount × factor of the later share events (brapi sent no declared amount)")
                 : r.share_factor ? t("Valor por ação na época, como declarado", "Amount per share at the time, as declared") : t("sem evento posterior", "no later share event")) } as Col<any>,
             { key: "share_factor", label: t("Fator", "Factor"), num: true, fmt: (x: any) => (x == null ? "—" : num(x, 4)),
               title: () => t("Produto dos fatores (ações novas por antiga) dos desdobramentos/grupamentos/bonificações com data-com igual ou posterior", "Product of the factors (new shares per old) of the splits / reverse splits / bonus issues on or after the cum date") } as Col<any>]
          : []),
        { key: "related", label: t("Referente a", "Related to") },
        { key: "approved", label: t("Aprovação", "Approved"), fmt: date },
      ];
      v.body.replaceChildren(
        el("div", { class: "toolbar co-sum" },
          el("span", { class: "pill" }, `${t("Soma 12m (data-com)", "TTM sum (cum date)")}: ${curSym(d.security?.currency)} ${num(ttm, 4)}`),
          el("span", { class: "pill" }, `${d.items.length} ${t("proventos", "dividends")}`),
          el("span", { class: "pill" }, `${ev.items.length} ${t("eventos em ações", "stock events")}`)),
        ...events,
        el("div", { class: "sect" }, t("Proventos em dinheiro", "Cash dividends")),
        d.items.length ? table(d.items, cols, { sortable: true }) : el("div", { class: "empty" }, t("Nenhum provento em dinheiro", "No cash dividends")),
        declared ? el("div", { class: "note" }, t(`"${curSym(d.security?.currency)}/ação" está em ações de hoje (somável e comparável ao preço atual); "Declarado" é o valor por ação da época, e "Fator" o que os eventos em ações posteriores multiplicaram.${estimated ? ` ${estimated} valor(es) declarado(s) marcado(s) com ≈ são estimados (a brapi não enviou o valor declarado: plano sem includeRaw).` : ""}`,
          `"${curSym(d.security?.currency)}/share" is in today's shares (adds up and compares with today's price); "As declared" is the amount per share at the time, and "Factor" what the later share events multiplied.${estimated ? ` ${estimated} declared value(s) marked ≈ are estimates (brapi sent no declared amount: plan without includeRaw).` : ""}`)) : "");
      v.setExport(() => tableExport(`${v.ctx.security}_proventos`, d.items, cols));
      v.status({ source: [d.source, ev.source].filter((x, i, a) => x && x !== "—" && a.indexOf(x) === i).join(" + "), ingested: d.ingested_at, base: t("JCP bruto", "JCP gross"), ...sourceBadge(d.source, d.ingested_at, 60 * 24, d.stale) });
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
    "Fatos relevantes, comunicados, avisos aos acionistas e demais documentos periódicos/eventuais (IPE) com data de entrega na CVM. 'ver' abre o documento dentro do terminal com o selo COMO ARQUIVADO (fonte, entrega, versão, hora da obtenção e SHA-256 dos bytes exibidos); ↗ abre no site da CVM.",
    "Material facts, notices and other periodic/event filings (IPE) with CVM delivery date. 'view' opens the document inside the terminal with the AS FILED stamp (source, filing date, version, fetch time and SHA-256 of the bytes shown); ↗ opens it on CVM's site.",
  ],
  async render(v) {
    const year = v.ctx.tails.find((x) => /^\d{4}$/.test(x));
    loading(v, "CVM IPE");
    try {
      const d = await api(`/api/docs/${v.ctx.security}?${qs({ year })}`, { signal: v.signal });
      if (!d.items.length) return emptyState(v, "Nenhum documento no período", "No filings in this period");
      const filter = el("input", { placeholder: t("filtrar assunto/categoria…", "filter subject/category…"), class: "field wide",
                                   "aria-label": t("filtrar assunto/categoria", "filter subject/category") }) as HTMLInputElement;
      const cols: Col<any>[] = [
        { key: "delivered", label: t("Entrega", "Delivered"), fmt: date },
        { key: "category", label: t("Categoria", "Category"), fmt: (x) => el("span", { class: "ellip", title: x }, x) },
        // Long subjects end in "…" (full text on hover) so the view link stays on screen.
        { key: "subject", label: t("Assunto", "Subject"), raw: (r) => r.subject || r.type,
          fmt: (s, r) => el("span", { class: "ellip", title: s || r.type }, s || r.type) },
        { key: "link", label: "", raw: () => null, fmt: (l, r) => (!l ? null : el("span", {},
            canView(l) ? el("a", { href: "#", title: t("Ver no terminal, com selo de como arquivado", "View in the terminal, with the as-filed stamp"),
                                   onclick: (e: Event) => { e.preventDefault(); openDoc(v, r, () => v.retail(v.ctx.tails)); } }, t("ver", "view")) : null, " ",
            el("a", { href: l, target: "_blank", rel: "noopener noreferrer", title: t("Abrir na fonte", "Open at source") }, "↗"))) },
      ];
      const holder = el("div");
      const paint = () => {
        const f = filter.value.toLowerCase();
        const tbl = table(d.items.filter((x: any) => !f || `${x.category} ${x.subject} ${x.type}`.toLowerCase().includes(f)), cols, { sortable: true });
        tbl.classList.add("fit-docs"); // fits the panel: the view link never scrolls out of sight
        holder.replaceChildren(tbl);
      };
      filter.addEventListener("input", paint);
      const thisYear = new Date().getFullYear();
      const yearSel = el("select", { class: "field sm", title: t("Ano dos documentos", "Year of the filings"), onchange: (e: Event) => v.retail([(e.target as HTMLSelectElement).value]) },
        ...Array.from({ length: 8 }, (_, i) => String(thisYear - i)).map((y) => el("option", { value: y, selected: y === String(d.year ?? year ?? thisYear) }, y)));
      v.tool.replaceChildren(withBar(v, { sec: v.ctx.security, title: t("Documentos arquivados", "Company Filings"), fns: [["CN", t("Notícias da empresa", "Company news")], ["CACS", t("Eventos da empresa", "Company events")], ["FIN", t("Análise financeira", "Financial analysis")], ["DESC", t("Descrição", "Description")]] },
        filter, yearSel, el("span", { class: "pill" }, `${d.items.length} docs · ${d.year ?? ""}`)));
      paint();
      v.body.replaceChildren(holder);
      v.setExport(() => tableExport(`${v.ctx.security}_docs`, d.items, cols));
      v.status({ source: String(d.meta?.source ?? "").startsWith("FIXTURE") ? "FIXTURE" : "CVM IPE", ingested: d.meta?.fetched_at,
                 ...sourceBadge(d.meta?.source, d.meta?.fetched_at, 60 * 24) });
    } catch (e) {
      showError(v, e);
    }
  },
});
