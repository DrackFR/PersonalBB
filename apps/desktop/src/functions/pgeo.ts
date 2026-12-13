// PGEO (worker: secsegments.py): revenue by geography, product and segment, and non-current assets by country, from the
// XBRL of the company's latest SEC annual report (10-K / 20-F / 40-F; B3 companies through their ADR).
import "./altdata.css";
import "./pgeo.css";
import { api } from "../api";
import { register } from "../command";
import { date, num, pct, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, type Col } from "../ui";
import { card, note, sourceLine } from "./altdata";

const VIEWS: [key: "geography" | "products" | "segments" | "assets", pt: string, en: string][] = [
  ["geography", "Receita por região", "Revenue by geography"], ["products", "Receita por produto ou serviço", "Revenue by product or service"],
  ["segments", "Receita por segmento operacional", "Revenue by operating segment"], ["assets", "Ativos de longo prazo por região", "Long-lived assets by geography"]];

async function screen(v: View) {
  const ticker = (v.ctx.security ?? v.ctx.tails[0] ?? "").toUpperCase();
  loading(v, "SEC EDGAR");
  try {
    const d = await api<any>(`/api/pgeo/${encodeURIComponent(ticker)}`, { signal: v.signal, timeoutMs: 180_000 });
    v.tool.replaceChildren();
    if (!d.available) {
      fill(v.body, el("div", { class: "alt-root" }, note(d.reason ?? "—", "alt-err"),
        el("div", {}, el("button", { type: "button", class: "chip", onclick: () => v.run(`${ticker} SEGM`) }, `${ticker} SEGM`))));
      return;
    }
    const money = (x: number | null) => (x === null || x === undefined ? "—" : num(x / 1e6, 0));
    const exportRows: any[][] = [];
    const block = ([key, pt, en]: (typeof VIEWS)[number]) => {
      const view = d[key];
      if (!view?.rows?.length) return null;
      const withOp = key === "segments" && view.rows.some((r: any) => r.operating_income != null);
      const cols: Col<any>[] = [
        { key: "label", label: key === "geography" || key === "assets" ? t("Região", "Region") : t("Linha", "Line") },
        { key: "value", label: `${d.currency ?? ""} mi`, num: true, fmt: money },
        { key: "share", label: t("Parte do total", "Share of total"), num: true, raw: (r) => r.share,
          fmt: (x: number | null) => el("span", { class: "pgeo-share" }, el("span", { class: "pgeo-bar", "aria-hidden": "true", style: { width: `${Math.max(0, Math.min(1, x ?? 0)) * 60}px` } }), el("i", {}, x === null ? "—" : pct(x, 1))) },
        { key: "prior", label: t("Ano anterior", "Prior year"), num: true, fmt: money },
        { key: "growth", label: t("Variação", "Change"), num: true, fmt: (x: number | null) => el("i", { class: x === null ? "" : x >= 0 ? "up" : "down" }, x === null ? "—" : pct(x, 1)) },
      ];
      if (withOp) cols.push({ key: "operating_income", label: t("Lucro operacional", "Operating income"), num: true, fmt: money });
      for (const r of view.rows) exportRows.push([key, r.label, r.value, r.share ?? "", r.prior ?? "", r.growth ?? "", r.operating_income ?? ""]);
      return card(t(pt, en), table(view.rows as any[], cols, { fit: true, kit: false }),
        view.overlapping ? note(t("As linhas se sobrepõem (somam mais que o total) e não deu para separar os agregados.", "The lines overlap (they add up to more than the total) and the aggregates could not be told apart."), "alt-err") : null,
        view.dropped?.length ? note(t(`Agregados omitidos: ${view.dropped.join(", ")}.`, `Aggregates left out: ${view.dropped.join(", ")}.`)) : null);
    };
    const blocks = VIEWS.map(block).filter(Boolean) as HTMLElement[];
    fill(v.body, el("div", { class: "alt-root" },
      el("div", { class: "pgeo-head" }, el("b", {}, d.name ?? ticker), ` · ${d.sec_ticker ?? ticker} · ${d.form} · ${t("exercício até", "fiscal year to")} ${date(d.period_end)}`,
        d.revenue != null ? ` · ${t("receita", "revenue")} ${d.currency} ${money(d.revenue)} mi` : "",
        el("button", { type: "button", class: "chip", onclick: () => v.run(`${ticker} SEGM`) }, "SEGM"),
        el("button", { type: "button", class: "chip", onclick: () => v.run(`AGEX ${ticker}`) }, "AGEX")),
      ...(blocks.length ? blocks : [note(t("O relatório não marca nenhuma quebra de receita no XBRL.", "The report tags no revenue breakdown in its XBRL."))]),
      note(t("Valores como marcados pela empresa no XBRL; participação e variação (itálico) calculadas aqui. Cada visão é uma quebra independente.",
        "Figures as the company tagged them in XBRL; shares and changes (italic) computed here. Each view is an independent breakdown.")),
      sourceLine({ source: d.source, url: d.url, fetched_at: d.ingested_at, stale: d.stale }, d.fixture)));
    v.setExport(() => ({ name: `PGEO_${ticker}`, header: ["visao", "linha", "valor", "parte", "ano_anterior", "variacao", "lucro_operacional"], rows: exportRows }));
    v.status({ source: d.source, ingested: d.ingested_at });
  } catch (e) {
    showError(v, e);
  }
}

register({
  name: "PGEO",
  title: ["Composição geográfica e operacional", "Geographic and operating mix"],
  usage: "<TICKER> PGEO",
  needsSecurity: true,
  examples: ["VALE3 PGEO", "AAPL.US PGEO", "XOM.US PGEO"],
  help: [
    "De onde vem a receita: por região, por produto ou serviço e por segmento operacional, além dos ativos de longo prazo por país, lidos do XBRL do último relatório anual na SEC (10-K, 20-F ou 40-F). Empresas da B3 com ADR (Vale, Petrobras, Ambev, Itaú…) são lidas pelo ADR; as demais não têm essa marcação (use SEGM). Agregados que somam outras linhas são omitidos e listados. Requer o seu contato em SOURCES (exigência da SEC).",
    "Where revenue comes from: by geography, by product or service and by operating segment, plus long-lived assets by country, read from the XBRL of the latest SEC annual report (10-K, 20-F or 40-F). B3 companies with an ADR (Vale, Petrobras, Ambev, Itaú…) are read through it; the others have no such tagging (use SEGM). Aggregates that add up other lines are left out and listed. Needs your contact in SOURCES (an SEC requirement).",
  ],
  render: (v) => screen(v),
});
