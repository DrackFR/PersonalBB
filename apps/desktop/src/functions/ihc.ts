// IHC: one page of commodity exposure plus the reading material about it, for a company (IHC VALE3) or a commodity
// (IHC COBRE). Exposure and revenue shares come from AGEX (commexp.py); analysis from the BI research library and
// company headlines from the news feeds. Nothing new is computed here.
import "./altdata.css";
import "./commresearch.css";
import { api, qs } from "../api";
import { register } from "../command";
import { date, pct, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { card, note, signedPct, sourceLine } from "./altdata";
import { revenueCard } from "./agex";
import { shareOf, type ShareResult } from "./commexp-core";
import { COMMODITY_NODES } from "./commresearch-core";

const link = (title: string, url: string | null | undefined) =>
  (url ? el("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, title) : title);
const button = (v: View, cmd: string, label = cmd) => el("button", { type: "button", class: "chip", onclick: () => v.run(cmd) }, label);

function reading(title: string, rows: { when: string | null; who: string; title: string; url: string | null }[], empty: string): HTMLElement {
  return card(title, rows.length
    ? table(rows, [{ key: "when", label: t("Data", "Date"), fmt: (x: string | null) => (x ? date(x) : "—") }, { key: "who", label: t("Quem publicou", "Publisher") },
        { key: "title", label: t("Título", "Title"), fmt: (x: string, r: any) => link(x, r.url) }], { fit: true, kit: false })
    : note(empty));
}

async function research(v: View, params: Record<string, string | number>) {
  try {
    const d = await api<any>(`/api/bi/research?${qs({ ...params, limit: 15, days: 365, lang: settings.lang })}`, { signal: v.signal, timeoutMs: 90_000 });
    return (d.items as any[]).map((r) => ({ when: r.published_at ?? null, who: r.publisher ?? "", title: r.title, url: r.url ?? null }));
  } catch {
    return [];
  }
}

async function headlines(v: View, ticker: string) {
  try {
    const d = await api<any>(`/api/news?${qs({ ticker, hours: 720, limit: 15 })}`, { signal: v.signal, timeoutMs: 90_000 });
    return ((d.groups ?? []) as any[]).map((r) => ({ when: r.when ?? r.published_at ?? null, who: r.publisher ?? "", title: r.title, url: r.url ?? null }));
  } catch {
    return [];
  }
}

async function ihc(v: View) {
  const word = v.ctx.tails[0]?.toUpperCase() ?? null;
  const security = v.ctx.security?.toUpperCase().replace(/\.(US|SA)$/, "") ?? null;
  const commodity = !security && word && word in COMMODITY_NODES ? word : null;
  const ticker = security ?? (word && !commodity ? word.replace(/\.(US|SA)$/, "") : null);
  loading(v, t("exposição e análises", "exposure and analysis"));
  try {
    let d: any;
    try {
      d = await api(`/api/agex?${qs({ commodity: commodity ?? undefined, ticker: ticker ?? undefined })}`, { signal: v.signal });
    } catch {
      d = await api(`/api/agex`, { signal: v.signal });
      if (ticker || commodity) d.companies = [];
    }
    const info = new Map<string, any>(d.commodities.map((c: any) => [c.key, c]));
    const name = (k: string) => (info.has(k) ? t(info.get(k).pt, info.get(k).en) : k);
    const priceRows = (keys: string[]) => keys.map((k) => ({ key: k, name: name(k), price: d.prices[k]?.price ?? null, unit: d.prices[k]?.unit ?? "",
      change: d.prices[k]?.change_1y ?? null, month: d.prices[k]?.month ?? "", companies: info.get(k)?.companies ?? 0 }));
    const commodityCols: Col<any>[] = [
      { key: "name", label: "Commodity" },
      { key: "price", label: t("Preço", "Price"), num: true, fmt: (x: number | null) => (x === null ? "—" : String(x)) },
      { key: "unit", label: t("Unidade", "Unit") },
      { key: "change", label: t("12 meses", "12 months"), num: true, heat: true, fmt: (x: number | null) => el("i", {}, signedPct(x)) },
      { key: "companies", label: t("Empresas no mapa", "Companies in the map"), num: true },
    ];
    const bank = d.price_source ? sourceLine({ source: d.price_source.source, url: d.price_source.url, fetched_at: d.price_source.ingested_at, stale: d.price_source.stale }, d.fixture) : null;

    if (!ticker && !commodity) {
      const rows = priceRows(d.commodities.map((c: any) => c.key));
      fill(v.body, el("div", { class: "alt-root" },
        card(t("Commodities: escolha uma linha", "Commodities: pick a row"),
          table(rows, commodityCols, { fit: true, onRow: (r: any) => v.run(`IHC ${r.key}`) })),
        note(t("Ou digite o ticker: IHC VALE3, IHC PETR4, IHC XOM.", "Or type a ticker: IHC VALE3, IHC PETR4, IHC XOM.")),
        bank ?? el("span", {})));
      v.setExport(() => tableExport("ihc_commodities", rows, commodityCols));
      v.status({ source: d.price_source?.source ?? "PersonalBB", ingested: d.price_source?.ingested_at });
      return;
    }

    const shares = el("div", {}), material = el("div", { class: "alt-root" });
    const tickers: string[] = ticker ? [ticker] : d.companies.map((c: any) => c.ticker);
    const keys: string[] = commodity ? [commodity] : (d.companies[0]?.exposures ?? []).map((e: any) => e.commodity);
    const exposure = d.companies.flatMap((c: any) => c.exposures.filter((e: any) => !commodity || e.commodity === commodity)
      .map((e: any) => ({ ticker: c.ticker, name: c.name, commodity: name(e.commodity), key: e.commodity, role: t(d.roles[e.role].pt, d.roles[e.role].en), share: null as number | null })));
    const exposureCols: Col<any>[] = [
      { key: "ticker", label: "Ticker" }, { key: "name", label: t("Empresa", "Company") }, { key: "commodity", label: "Commodity" },
      { key: "role", label: t("Papel", "Role") },
      { key: "share", label: t("Parte da receita", "Share of revenue"), num: true, fmt: (x: number | null) => el("i", {}, x === null ? "—" : pct(x, 1)) },
    ];
    const exposureBox = el("div", {});
    const drawExposure = () => fill(exposureBox, exposure.length
      ? card(t("Exposição", "Exposure"), table(exposure, exposureCols, { fit: true, kit: false, sec: (r: any) => r.ticker, onRow: (r: any) => v.run(`IHC ${r.ticker}`) }))
      : note(t(`${ticker ?? name(commodity!)} está fora do mapa de exposição; abaixo, a receita por atividade, se houver.`,
          `${ticker ?? name(commodity!)} is outside the exposure map; revenue by activity follows, when available.`)));
    drawExposure();
    fill(v.body, el("div", { class: "alt-root" },
      exposureBox,
      keys.length ? card(t("Preço internacional", "International price"), table(priceRows(keys), commodityCols.slice(0, 4), { fit: true, kit: false }), bank ?? el("span", {})) : el("span", {}),
      shares, material,
      el("div", { class: "alt-hrow" },
        ...(ticker ? [button(v, `${ticker} SEGM`), button(v, `${ticker} PGEO`), button(v, `AGEX ${ticker}`), button(v, `${ticker} CN`)] : []),
        ...keys.flatMap((k) => [button(v, `CPLY ${k}`), button(v, `BBAR ${k}`)]))));
    v.setExport(() => tableExport(`IHC_${ticker ?? commodity}`, exposure, exposureCols));
    v.status({ source: [d.price_source?.source, t("biblioteca de pesquisa do BI", "BI research library")].filter(Boolean).join(" · "), ingested: d.price_source?.ingested_at });

    const loadShares = async () => {
      if (!tickers.length) return;
      fill(shares, note(t("lendo a receita por atividade…", "reading revenue by activity…")));
      try {
        const x = await api<any>(`/api/agex/shares?${qs({ tickers: tickers.slice(0, 20).join(",") })}`, { signal: v.signal, timeoutMs: 180_000 });
        const results = x.results as Record<string, ShareResult>;
        for (const r of exposure) r.share = shareOf(results[r.ticker], r.key).share;
        drawExposure();
        fill(shares, ...(ticker && results[ticker] ? [revenueCard(ticker, results[ticker]!, name)] : []), ...(x.errors as string[]).map((e) => note(e, "alt-err")));
      } catch (e) {
        if (!v.signal.aborted) fill(shares, note(String((e as Error).message), "alt-err"));
      }
    };
    const loadMaterial = async () => {
      const nodes = [...new Set(keys.flatMap((k) => (COMMODITY_NODES[k] ?? "").split(",")).filter(Boolean))].join(",");
      const [own, subject, news] = await Promise.all([
        ticker ? research(v, { ticker }) : Promise.resolve([]),
        nodes ? research(v, { nodes, kind: "analysis,data,paper" }) : Promise.resolve([]),
        ticker ? headlines(v, ticker) : Promise.resolve([]),
      ]);
      if (v.signal.aborted) return;
      fill(material,
        ...(ticker ? [reading(t(`Análises sobre ${ticker}`, `Analysis on ${ticker}`), own, t("Nenhuma análise com o ticker no último ano.", "No analysis naming the ticker in the last year.")),
          reading(t("Notícias da empresa (30 dias)", "Company headlines (30 days)"), news, t("Sem manchetes nas fontes BR; veja CN.", "No headlines in the BR feeds; see CN."))] : []),
        ...(nodes ? [reading(t("Análises sobre as commodities", "Analysis on the commodities"), subject, t("Sem análises na biblioteca para este tema.", "No analysis in the library for this subject."))] : []));
    };
    await Promise.all([loadShares(), loadMaterial()]);
  } catch (e) {
    showError(v, e);
  }
}

register({
  name: "IHC",
  title: ["Exposição a commodities e material de análise", "Commodity exposure and analysis material"],
  usage: "IHC [<TICKER>|SOJA|PETROLEO|MINERIO|…]",
  tails: Object.keys(COMMODITY_NODES),
  examples: ["IHC VALE3", "IHC COBRE", "IHC"],
  help: [
    "Uma página por empresa ou por commodity: o papel de cada empresa (produtor, processador, consumidor ou volume), a parte da receita ligada à commodity (atividades da brapi na B3, linhas de produto da SEC nos EUA), o preço internacional em 12 meses (Banco Mundial), análises da biblioteca de pesquisa e notícias da empresa. O mapa de exposição é escrito à mão; a parte da receita é calculada aqui (itálico).",
    "One page per company or commodity: each company's role (producer, processor, consumer or volume), the share of revenue tied to the commodity (brapi activities on B3, SEC product lines in the US), the international price over 12 months (World Bank), analysis from the research library and company headlines. The exposure map is hand-written; revenue shares are computed here (italic).",
  ],
  render: (v) => ihc(v),
});
