// AGEX (worker: commexp.py): which B3 and US companies depend on which commodity — a hand-written map with the role
// (producer, processor, consumer, volume) and the commodity's 12-month price change (World Bank), plus the share of
// each company's revenue tied to the commodity (brapi activities for B3, SEC product lines for the US).
import "./altdata.css";
import "./agri.css";
import { api, qs } from "../api";
import { register } from "../command";
import { num, pct, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { card, chip, note, signedPct, sourceLine } from "./altdata";
import { shareOf, shareRows, type ShareResult } from "./commexp-core";

async function fetchShares(v: View, tickers: string[]): Promise<{ results: Record<string, ShareResult>; errors: string[] }> {
  const results: Record<string, ShareResult> = {}, errors: string[] = [];
  for (let i = 0; i < tickers.length; i += 20) {
    const d = await api<any>(`/api/agex/shares?${qs({ tickers: tickers.slice(i, i + 20).join(",") })}`, { signal: v.signal, timeoutMs: 180_000 });
    Object.assign(results, d.results);
    errors.push(...d.errors);
  }
  return { results, errors };
}

/** The revenue lines of one company, with the commodities each line names. */
export function revenueCard(ticker: string, r: ShareResult, name: (k: string) => string): HTMLElement {
  return card(`${ticker} · ${t("receita por atividade", "revenue by activity")} ${r.fiscal_year ?? ""}`,
    table(shareRows(r), [
      { key: "label", label: t("Linha", "Line") },
      { key: "commodities", label: "Commodity", fmt: (x: string[]) => (x.length ? x.map(name).join(", ") : "—") },
      { key: "share", label: t("Parte da receita", "Share of revenue"), num: true, fmt: (x: number | null) => el("i", {}, x === null ? "—" : pct(x, 1)) },
      { key: "value", label: r.currency ? `${r.currency} mi` : t("Valor", "Value"), num: true, fmt: (x: number | null) => (x === null ? "—" : num(x / 1e6, 0)) },
    ], { fit: true, kit: false }),
    el("div", { class: "alt-src" }, `${t("Fonte", "Source")}: ${r.source} · ${r.basis}`,
      r.url ? [" · ", el("a", { href: r.url, target: "_blank", rel: "noopener noreferrer" }, t("documento", "document"))] : ""));
}

async function screen(v: View) {
  const word = v.ctx.tails[0]?.toUpperCase() ?? null;
  const ticker = v.ctx.security?.toUpperCase().replace(/\.(US|SA)$/, "") ?? (word && /\d/.test(word) ? word : null);
  const commodity = word && !/\d/.test(word) ? word : null;
  loading(v, "Banco Mundial");
  try {
    let d: any;
    try {
      d = await api(`/api/agex?${qs({ commodity: commodity ?? undefined, ticker: ticker ?? undefined })}`, { signal: v.signal });
    } catch (e) {
      if (!ticker) throw e;
      // a company outside the map still has its revenue lines
      d = await api(`/api/agex`, { signal: v.signal });
      d.companies = [];
    }
    const info = new Map<string, any>(d.commodities.map((c: any) => [c.key, c]));
    const name = (k: string) => (info.has(k) ? t(info.get(k).pt, info.get(k).en) : k);
    const role = (k: string) => t(d.roles[k].pt, d.roles[k].en);
    let shares: Record<string, ShareResult> = {};
    let shareErrors: string[] = [], pending = false, rows: any[] = [];
    v.tool.replaceChildren(chip(t("Todas", "All"), !commodity && !ticker, () => v.retail([])),
      ...d.commodities.map((c: any) => chip(`${t(c.pt, c.en)} (${c.companies})`, c.key === commodity, () => v.retail([c.key]))));
    const listed: string[] = ticker ? [ticker] : d.companies.map((c: any) => c.ticker);
    const load = async () => {
      pending = true;
      draw();
      try {
        const got = await fetchShares(v, listed);
        shares = got.results;
        shareErrors = got.errors;
      } catch (e) {
        shareErrors = [String((e as Error).message ?? e)];
      }
      pending = false;
      if (!v.signal.aborted) draw();
    };
    const draw = () => {
      rows = d.companies.flatMap((c: any) => c.exposures.filter((x: any) => !commodity || x.commodity === commodity).map((x: any) => {
        const price = d.prices[x.commodity];
        const s = shareOf(shares[c.ticker], x.commodity);
        return { ticker: c.ticker, market: c.market, name: c.name, commodity: name(x.commodity), role: role(x.role), price: price?.price ?? null,
                 unit: price?.unit ?? "", month: price?.month ?? "", change: price?.change_1y ?? null, share: s.share, shared: s.shared,
                 year: shares[c.ticker]?.fiscal_year ?? null };
      }));
      const cols: Col<any>[] = [
        { key: "ticker", label: "Ticker", title: () => t("clique para a composição da receita", "click for the revenue mix") },
        { key: "name", label: t("Empresa", "Company") },
        { key: "market", label: t("Mercado", "Market") },
        { key: "commodity", label: "Commodity" },
        { key: "role", label: t("Papel", "Role") },
        { key: "share", label: t("Parte da receita", "Share of revenue"), num: true, raw: (r) => r.share,
          fmt: (x, r) => el("i", { title: r.year ? `${r.year}${r.shared ? t(" · linha dividida com outra commodity", " · line shared with another commodity") : ""}` : "" },
            x === null ? "—" : `${r.shared ? "≤ " : ""}${pct(x, 0)}`) },
        { key: "price", label: t("Preço internacional", "World price"), num: true, raw: (r) => r.price,
          fmt: (x, r) => (x == null ? "—" : `${num(x, x < 10 ? 2 : 0)} ${r.unit}`) },
        { key: "month", label: t("Mês", "Month"), fmt: (x) => (x ? `${x.slice(5)}/${x.slice(0, 4)}` : "—") },
        { key: "change", label: t("12 meses", "12 months"), num: true, heat: true, fmt: (x) => signedPct(x) },
      ];
      const body: (Node | null)[] = [];
      if (rows.length) body.push(card(t("Exposição a commodities", "Commodity exposure"),
        el("div", { class: "alt-hrow" }, el("button", { type: "button", class: "chip", disabled: pending, onclick: () => void load() },
          pending ? t("Carregando receitas…", "Loading revenue…") : t("Carregar participação na receita", "Load revenue shares"))),
        table(rows, cols, { fit: true, sec: (r: any) => r.ticker, onRow: (r: any) => v.run(`AGEX ${r.ticker}`) })));
      else if (ticker) body.push(note(t(`${ticker} não está no mapa de exposição; abaixo, a receita por atividade.`, `${ticker} is not in the exposure map; below, its revenue by activity.`)));
      if (ticker && shares[ticker]) body.push(revenueCard(ticker, shares[ticker], name));
      if (ticker && pending) body.push(note(t("Carregando a receita…", "Loading revenue…")));
      body.push(note(t(`Mapa revisado em ${d.as_of}. Produtor: preço sobe, receita sobe. Processador: importa a margem. Consumidor: preço é custo. Volume: ganha com toneladas. A participação (itálico) é a parte da receita nas atividades ligadas à commodity; ≤ quando a linha junta mais de uma.`,
        `Map reviewed ${d.as_of}. Producer: price up, revenue up. Processor: the margin matters. Consumer: the price is a cost. Volume: earns on tonnes. The share (italic) is the revenue of the activities tied to the commodity; ≤ when a line holds more than one.`)));
      for (const k of ["CPLY", "CRR"]) if (commodity) body.push(el("button", { type: "button", class: "chip", onclick: () => v.run(`${k} ${commodity}`) }, `${k} ${commodity}`));
      if (commodity && info.get(commodity)?.crop) {
        body.push(el("button", { type: "button", class: "chip", onclick: () => v.run(`AGRI ${info.get(commodity).crop}`) }, `AGRI ${info.get(commodity).crop}`));
      }
      if (d.price_source) body.push(sourceLine({ source: d.price_source.source, url: d.price_source.url, fetched_at: d.price_source.ingested_at, stale: d.price_source.stale }, d.fixture));
      for (const e of [...d.errors, ...shareErrors]) body.push(note(e, "alt-err"));
      fill(v.body, el("div", { class: "alt-root" }, ...body));
    };
    draw();
    v.setExport(() => tableExport("agex", rows, [
      { key: "ticker", label: "Ticker" }, { key: "name", label: "name" }, { key: "commodity", label: "commodity" }, { key: "role", label: "role" },
      { key: "share", label: "revenue_share" }, { key: "price", label: "price" }, { key: "change", label: "change_12m" }] as Col<any>[]));
    v.status({ source: d.fixture ? "FIXTURE" : "PersonalBB / World Bank", event: d.as_of });
    if (ticker) void load();
  } catch (e) {
    showError(v, e);
  }
}

register({
  name: "AGEX",
  title: ["Exposição de empresas a commodities", "Company exposure to commodities"],
  usage: "AGEX [SOJA|MILHO|PETROLEO|MINERIO|…] | AGEX <TICKER>",
  tails: ["SOJA", "MILHO", "TRIGO", "ARROZ", "ALGODAO", "CAFE", "ACUCAR", "ETANOL", "BOI", "PETROLEO", "GAS", "MINERIO", "COBRE", "OURO", "ALUMINIO", "ACO", "CELULOSE", "FERTILIZANTE"],
  examples: ["AGEX", "AGEX SOJA", "AGEX SLCE3", "AGEX XOM"],
  help: [
    "Quais empresas da B3 e dos EUA dependem de cada commodity e como (produtor, processador, consumidor ou volume), com o preço internacional e a mudança em 12 meses (Banco Mundial), e quanto da receita está ligada a ela: nas brasileiras, pelas atividades das demonstrações financeiras (brapi, requer BRAPI_TOKEN); nas americanas, pelas linhas de produto marcadas no 10-K (SEC, requer seu contato em SOURCES). O mapa de quem depende do quê é escrito à mão.",
    "Which B3 and US companies depend on each commodity and how (producer, processor, consumer or volume), with the world price and its 12-month change (World Bank), and how much revenue is tied to it: for Brazilian companies from the activities in their financial statements (brapi, needs BRAPI_TOKEN); for US ones from the product lines tagged in the 10-K (SEC, needs your contact in SOURCES). The map of who depends on what is hand-written.",
  ],
  render: (v) => screen(v),
});
