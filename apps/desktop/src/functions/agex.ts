// AGEX (worker: commexp.py): which B3 companies depend on which commodity — a hand-written map with the role
// (producer, processor, consumer, volume) and the commodity's 12-month price change (World Bank).
import "./altdata.css";
import "./agri.css";
import { api, qs } from "../api";
import { register } from "../command";
import { num, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { card, chip, note, signedPct, sourceLine } from "./altdata";

async function screen(v: View) {
  const word = v.ctx.tails[0]?.toUpperCase() ?? null;
  const ticker = v.ctx.security?.toUpperCase() ?? (word && /\d/.test(word) ? word : null);
  const commodity = word && !/\d/.test(word) ? word : null;
  loading(v, "Banco Mundial");
  try {
    const d = await api(`/api/agex?${qs({ commodity: commodity ?? undefined, ticker: ticker ?? undefined })}`, { signal: v.signal });
    const info = new Map<string, any>(d.commodities.map((c: any) => [c.key, c]));
    const name = (k: string) => t(info.get(k).pt, info.get(k).en);
    const role = (k: string) => t(d.roles[k].pt, d.roles[k].en);
    v.tool.replaceChildren(chip(t("Todas", "All"), !commodity && !ticker, () => v.retail([])),
      ...d.commodities.map((c: any) => chip(`${t(c.pt, c.en)} (${c.companies})`, c.key === commodity, () => v.retail([c.key]))));
    const rows = d.companies.flatMap((c: any) => c.exposures.filter((x: any) => !commodity || x.commodity === commodity).map((x: any) => {
      const price = d.prices[x.commodity];
      return { ticker: c.ticker, name: c.name, commodity: name(x.commodity), role: role(x.role), price: price?.price ?? null,
               unit: price?.unit ?? "", month: price?.month ?? "", change: price?.change_1y ?? null, crop: info.get(x.commodity).crop };
    }));
    const cols: Col<any>[] = [
      { key: "ticker", label: "Ticker", title: () => t("clique para a receita por segmento", "click for revenue by segment") },
      { key: "name", label: t("Empresa", "Company") },
      { key: "commodity", label: "Commodity" },
      { key: "role", label: t("Papel", "Role") },
      { key: "price", label: t("Preço internacional", "World price"), num: true, raw: (r) => r.price,
        fmt: (x, r) => (x == null ? "—" : `${num(x, x < 10 ? 2 : 0)} ${r.unit}`) },
      { key: "month", label: t("Mês", "Month"), fmt: (x) => (x ? `${x.slice(5)}/${x.slice(0, 4)}` : "—") },
      { key: "change", label: t("12 meses", "12 months"), num: true, heat: true, fmt: (x) => signedPct(x) },
    ];
    const body: (Node | null)[] = [
      card(t("Exposição a commodities (mapa manual, sem participação na receita)", "Commodity exposure (hand-made map, no revenue share)"),
        table(rows, cols, { fit: true, sec: (r: any) => r.ticker, onRow: (r: any) => v.run(`${r.ticker} SEGM`) })),
      note(t(`Mapa revisado em ${d.as_of}. Produtor: preço sobe, receita sobe. Processador: importa a margem. Consumidor: preço é custo. Volume: ganha com toneladas.`,
        `Map reviewed ${d.as_of}. Producer: price up, revenue up. Processor: the margin matters. Consumer: the price is a cost. Volume: earns on tonnes.`)),
    ];
    if (commodity && info.get(commodity)?.crop) {
      body.push(el("div", { class: "alt-src" }, el("button", { type: "button", class: "chip", onclick: () => v.run(`AGRI ${info.get(commodity).crop}`) }, `AGRI ${info.get(commodity).crop}`)));
    }
    if (d.price_source) body.push(sourceLine({ source: d.price_source.source, url: d.price_source.url, fetched_at: d.price_source.ingested_at, stale: d.price_source.stale }, d.fixture));
    for (const e of d.errors) body.push(note(e, "alt-err"));
    fill(v.body, el("div", { class: "alt-root" }, ...body));
    v.setExport(() => tableExport("agex", rows, cols));
    v.status({ source: d.fixture ? "FIXTURE" : "PersonalBB / World Bank", event: d.as_of });
  } catch (e) {
    showError(v, e);
  }
}

register({
  name: "AGEX",
  aliases: ["CRR", "IHC"],
  title: ["Exposição de empresas a commodities", "Company exposure to commodities"],
  usage: "AGEX [SOJA|MILHO|PETROLEO|MINERIO|…] | AGEX <TICKER>",
  tails: ["SOJA", "MILHO", "TRIGO", "ARROZ", "ALGODAO", "CAFE", "ACUCAR", "ETANOL", "BOI", "PETROLEO", "MINERIO", "ACO", "CELULOSE", "FERTILIZANTE"],
  examples: ["AGEX", "AGEX SOJA", "AGEX SLCE3"],
  help: [
    "Quais empresas da B3 dependem de cada commodity e como (produtor, processador, consumidor ou volume), com o preço internacional e a mudança em 12 meses (Banco Mundial). É um mapa escrito à mão a partir da descrição de cada negócio, sem participação na receita: use SEGM e FIN para os números da empresa.",
    "Which B3 companies depend on each commodity and how (producer, processor, consumer or volume), with the world price and its 12-month change (World Bank). A hand-written map from each business's description, without revenue shares: use SEGM and FIN for the company's numbers.",
  ],
  render: (v) => screen(v),
});
