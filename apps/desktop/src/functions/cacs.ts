// CACS — company events (Bloomberg's EVTS/CACS): result dates (official or estimated), meetings, past releases, dividends
// and stock events of one security, merged from the routes ERN and DIV already read (cacs-core.ts). EVTS stays the event
// study. A source that fails is named; the others still show.
import { api, qs } from "../api";
import { register } from "../command";
import { date, t } from "../format";
import { numberKeys, tabsRow } from "../screen";
import type { View } from "../types";
import { el, emptyState, fill, loading, sourceBadge, table, tableExport, type Col } from "../ui";
import { withBar } from "./actbar";
import { mergeEvents, splitAt, type Event, type Kind } from "./cacs-core";

const FILTERS: [Kind | "all", string, string][] = [["all", "Todos", "All"], ["earn", "Resultados", "Earnings"], ["meet", "Assembleias e calls", "Meetings & calls"], ["div", "Proventos", "Dividends"], ["split", "Desdobramentos", "Splits"], ["other", "Outros", "Other"]];
const TAIL: Record<string, Kind> = { EARN: "earn", MEET: "meet", DIV: "div", SPLIT: "split", OTHER: "other" };
const KIND_NAME: Record<Kind, [string, string]> = { earn: ["Resultado", "Earnings"], meet: ["Assembleia/call", "Meeting/call"], div: ["Provento", "Dividend"], split: ["Ações", "Stock"], other: ["Outro", "Other"] };

register({
  name: "CACS",
  title: ["Eventos da empresa", "Company events"],
  needsSecurity: true,
  tails: ["EARN", "MEET", "DIV", "SPLIT", "OTHER"],
  usage: "<TICKER> CACS [EARN|MEET|DIV|SPLIT|OTHER]",
  examples: ["PETR4 CACS", "WEGE3 CACS DIV", "AAPL.US CACS"],
  help: [
    "Calendário de eventos de uma empresa numa lista só: à frente, as datas de resultado (oficiais do calendário de eventos corporativos da CVM, ou estimadas), assembleias, calls e pagamentos já anunciados; abaixo, os resultados já divulgados (com a reação em D+1), proventos (data-com e pagamento) e desdobramentos, grupamentos e bonificações. Fontes: as mesmas do ERN (CVM; EUA: Finnhub/SEC) e do DIV (brapi/Tiingo). O estudo de evento estatístico continua no EVTS.",
    "One list of a company's events: ahead, the result dates (official, from CVM's corporate events calendar, or estimated), meetings, calls and payments already announced; below, the results already released (with the D+1 reaction), dividends (cum date and payment) and splits, reverse splits and bonus shares. Sources: the ones of ERN (CVM; US: Finnhub/SEC) and DIV (brapi/Tiingo). The statistical event study is still EVTS.",
  ],
  async render(v: View) {
    const sec = v.ctx.security!;
    const want = (TAIL[v.ctx.tails.find((x) => x in TAIL) ?? ""] ?? "all") as Kind | "all";
    const pick = (k: Kind | "all") => v.retail(k === "all" ? [] : [Object.keys(TAIL).find((x) => TAIL[x] === k)!]);
    const tabs = FILTERS.map(([k, pt, en], i) => ({ label: t(pt, en), n: i + 1, on: k === want, run: () => pick(k) }));
    numberKeys(v, (n) => (n >= 1 && n <= tabs.length ? (tabs[n - 1].run(), true) : false));
    v.tool.replaceChildren(withBar(v, { sec, title: t("Eventos da empresa", "Company Events"), fns: [["ERN", t("Calendário de resultados", "Earnings calendar")], ["DIV", t("Proventos", "Dividends")],
      ["DOCS", t("Documentos", "Filings")], ["CN", t("Notícias", "News")], ["EVTS", t("Estudo de evento", "Event study")]] }, tabsRow(tabs)));
    loading(v, "CVM / brapi");
    const errors: string[] = [];
    const get = async (label: string, path: string) => {
      try { return await api<any>(path, { signal: v.signal, timeoutMs: 90_000 }); } catch (e) {
        if ((e as any)?.name === "AbortError") throw e;
        errors.push(`${label}: ${(e as Error).message}`);
        return null;
      }
    };
    const s = encodeURIComponent(sec);
    let ern: any, div: any, ev: any;
    try {
      [ern, div, ev] = await Promise.all([get("ERN", `/api/ern/${s}?${qs({ years: 5 })}`), get("DIV", `/api/div/${s}`), get(t("Eventos em ações", "Stock events"), `/api/events/${s}`)]);
    } catch { return; }
    const all = mergeEvents(ern, div, ev, t);
    if (!all.length) {
      emptyState(v, `Nenhum evento encontrado para ${sec}`, `No event found for ${sec}`, [`${sec} DOCS`]);
      v.body.append(...errors.map((e) => el("div", { class: "note" }, e)));
      return;
    }
    const today = ern?.today ?? new Date().toISOString().slice(0, 10);
    const { ahead, past } = splitAt(all, today);
    const keep = (xs: Event[]) => xs.filter((e) => want === "all" || e.kind === want);
    const cols: Col<any>[] = [
      { key: "date", label: t("Data", "Date"), fmt: date, width: "92px" },
      { key: "kind", label: t("Tipo", "Type"), fmt: (x: Kind) => t(...KIND_NAME[x]), width: "116px" },
      { key: "what", label: t("Evento", "Event") },
      { key: "detail", label: t("Detalhe", "Detail"), cls: () => "wrap" },
      { key: "status", label: t("Situação", "Status"), fmt: (x) => (x === "estimated" ? el("span", { class: "badge stale" }, t("estimada", "estimated")) : x === "official" ? t("anunciada", "announced") : t("ocorrido", "done")), width: "100px" },
      { key: "source", label: t("Fonte", "Source"), width: "110px" },
      { key: "link", label: "", raw: () => null, fmt: (x) => (x ? el("a", { href: x, target: "_blank", rel: "noopener noreferrer", title: t("Abrir na fonte", "Open at source") }, "↗") : ""), width: "28px" },
    ];
    const part = (title: string, rows: Event[], none: string) => [el("div", { class: "sect" }, `${title} (${rows.length})`), rows.length ? table(rows as any[], cols, { sortable: true }) : el("div", { class: "empty" }, none)];
    const a = keep(ahead), p = keep(past);
    fill(v.body, ...part(t("À frente", "Ahead"), a, t("Nada anunciado ou estimado", "Nothing announced or estimated")), ...part(t("Passados", "Past"), p, t("Nenhum nesse filtro", "None under this filter")),
      ...errors.map((e) => el("div", { class: "note" }, e)), ...(ern?.errors ?? []).map((e: string) => el("div", { class: "note" }, e)));
    v.setExport(() => tableExport(`${sec}_events`, [...a, ...p] as any[], cols.slice(0, 6)));
    const ing = [div?.ingested_at, ev?.ingested_at, ern?.ingested_at].filter(Boolean).sort().pop() ?? null;
    v.status({ source: [ern ? (ern.market === "US" ? "Finnhub / SEC" : "CVM") : null, div ? div.source ?? "brapi" : null].filter(Boolean).join(" + "), event: a[0]?.date, ingested: ing,
               base: t(`${all.length} eventos${errors.length ? `, ${errors.length} fonte(s) falharam` : ""}`, `${all.length} events${errors.length ? `, ${errors.length} source(s) failed` : ""}`), ...sourceBadge(undefined, ing, 60 * 12) });
  },
});
