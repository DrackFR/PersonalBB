// IFS AIR / AUTO / RETAIL (worker: indstats.py): public industry statistics — BTS and ANAC (air), BTS/BEA, ANFAVEA,
// Fenabrave and ACEA (autos), Census MRTS and IBGE PMC (retail). Changes computed here are shown in italics.
import "./altdata.css";
import "./indstats.css";
import { api } from "../api";
import { date, num, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, sparkline, table, type Col } from "../ui";
import { card, note, sourceLine } from "./altdata";
import { figure } from "./bichart";
import { changeText, decimals, type IndustryPage } from "./indstats-core";

const monthText = (d: string, daily: boolean) => (daily ? date(d) : `${d.slice(5, 7)}/${d.slice(0, 4)}`);

export async function renderIndustry(v: View, page: IndustryPage) {
  loading(v, t("fontes públicas", "public sources"));
  let d: any;
  try {
    d = await api(`/api/indstats/${page}`, { signal: v.signal, timeoutMs: 180_000 });
  } catch (e) {
    showError(v, e);
    return;
  }
  v.subtitle(t(d.pt, d.en));
  v.tool.replaceChildren(...(["air", "auto", "retail"] as const).map((p) => el("button", { type: "button", class: `chip${p === page ? " on" : ""}`,
    onclick: () => v.retail([p.toUpperCase()]) }, p === "air" ? t("Aviação", "Airlines") : p === "auto" ? t("Veículos", "Autos") : t("Varejo", "Retail"))));
  const comma = settings.lang !== "en";
  const level = (s: any, x: number | null) => (x === null || x === undefined ? "—" : s.share ? `${num(x * 100, 1)}%` : num(x, decimals(x)));
  const change = (x: number | null, share: boolean) => el("i", { class: x === null ? "" : x > 0 ? "up" : x < 0 ? "down" : "", title: t("Calculado aqui", "Computed here") }, changeText(x, share, comma));
  const exportRows: any[][] = [];

  const block = (b: any) => {
    const chartHost = el("div", { class: "ind-chart" });
    const draw = (s: any) => {
      const pts = (s.points as [string, number | null][]).slice(s.daily ? -365 : -60);
      fill(chartHost, figure(v, { kind: "line", x: pts.map((p) => p[0]), freq: s.daily ? "D" : "M", height: 150,
        series: [{ name: t(s.pt, s.en), values: pts.map((p) => (p[1] === null ? null : s.share ? p[1] * 100 : p[1])) }],
        unit: s.share ? "%" : t(s.unit_pt, s.unit_en), foot: `${t("Fonte", "Source")}: ${b.source}` }));
    };
    const rows = b.series as any[];
    const cols: Col<any>[] = [
      { key: "name", label: t("Indicador", "Indicator"), raw: (s) => t(s.pt, s.en), fmt: (_x, s) => (s.computed ? el("i", { title: t("Calculado aqui", "Computed here") }, t(s.pt, s.en)) : t(s.pt, s.en)) },
      { key: "last", label: t("Último", "Latest"), num: true, raw: (s) => s.last?.[1] ?? null, fmt: (x, s) => (s.computed ? el("i", {}, level(s, x)) : level(s, x)) },
      { key: "unit", label: t("Unidade", "Unit"), raw: (s) => (s.share ? "%" : t(s.unit_pt, s.unit_en)) },
      { key: "ref", label: t("Referência", "As of"), raw: (s) => s.last?.[0] ?? "", fmt: (x, s) => (x ? monthText(x, s.daily) : "—") },
      { key: "pop", label: t("Ante anterior", "Vs previous"), num: true, raw: (s) => s.pop, fmt: (x, s) => change(x, s.share) },
      { key: "yoy", label: t("Em 12 meses", "Year on year"), num: true, raw: (s) => s.yoy, fmt: (x, s) => change(x, s.share) },
      { key: "spark", label: t("2 anos", "2 years"), raw: () => "", fmt: (_x, s) => sparkline((s.points as [string, number | null][]).slice(-24).map((p) => p[1]), 90, 18) },
    ];
    for (const s of rows) exportRows.push([t(b.pt, b.en), t(s.pt, s.en), s.last?.[0] ?? "", s.last?.[1] ?? "", s.share ? "share" : t(s.unit_pt, s.unit_en), s.pop ?? "", s.yoy ?? "", b.source]);
    const body: (Node | null)[] = [];
    if (rows.length) {
      body.push(table(rows, cols, { fit: true, onRow: draw, kit: false }), chartHost);
      draw(rows[0]);
    }
    if (b.table) body.push(el("div", { class: "sect" }, `${t("Emplacamentos por país", "Registrations by country")} · ${b.table.month ? monthText(b.table.month, false) : "—"}`),
      table(b.table.rows as any[], [
        { key: "name", label: t("País / bloco", "Country / bloc") },
        { key: "total", label: t("Total", "Total"), num: true, fmt: (x: number | null) => (x === null ? "—" : num(x, 0)) },
        { key: "yoy", label: t("Em 12 meses", "Year on year"), num: true, fmt: (x: number | null) => change(x, false) },
        { key: "bev", label: t("Elétricos a bateria", "Battery electric"), num: true, fmt: (x: number | null) => (x === null ? "—" : num(x, 0)) },
        { key: "bev_share", label: t("Part. elétricos", "BEV share"), num: true, fmt: (x: number | null) => el("i", {}, x === null ? "—" : `${num(x * 100, 1)}%`) },
        { key: "phev", label: t("Híbridos plug-in", "Plug-in hybrids"), num: true, fmt: (x: number | null) => (x === null ? "—" : num(x, 0)) },
      ], { fit: true, rowClass: (r: any) => (r.is_total ? "tot" : "") }));
    if (b.error) body.push(note(b.error, "alt-err"));
    body.push(sourceLine({ source: b.source, url: b.url, fetched_at: b.fetched_at, stale: b.stale }, d.fixture));
    return card(t(b.pt, b.en), ...body);
  };
  fill(v.body, el("div", { class: "alt-root" }, ...d.blocks.map(block),
    note(t("Itálico = calculado aqui a partir dos números publicados. Clique numa linha para o gráfico. Dado ausente aparece como —, nunca como zero.",
      "Italic = computed here from the published figures. Click a row for its chart. Missing data shows as —, never zero."))));
  v.setExport(() => ({ name: `IFS_${page.toUpperCase()}`, header: ["bloco", "indicador", "referencia", "valor", "unidade", "vs_anterior", "vs_12m", "fonte"], rows: exportRows }));
  v.status({ source: d.fixture ? "FIXTURE" : d.blocks.map((b: any) => b.source).join(" · "), ingested: d.as_of });
}
