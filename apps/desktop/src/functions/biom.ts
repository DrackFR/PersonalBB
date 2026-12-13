// BIOM: biofuels — US ethanol (weekly), biodiesel and renewable diesel (monthly), Brazilian ethanol and biodiesel and
// pump parity, and the compliance credits (B3 CBIO, ICE RIN). Worker biofuels.py: GET /api/biom, /api/biom/credits.
//   BIOM
import { api } from "../api";
import { register } from "../command";
import { t } from "../format";
import type { View } from "../types";
import { el, fill, table } from "../ui";
import { align, chart, COLORS, n, notes, page, scroll, section, signed, stat, stats, status, wrap, type Prov } from "./energykit";

type Point = [string, number];
interface Change { last: number | null; date: string | null; d_pct: number | null; w_pct: number | null; m_pct: number | null; ytd_pct: number | null; y_pct: number | null }
interface Rin extends Change { id: string; name_pt: string; name_en: string; unit: string; contract: string; points: Point[] }
interface Credits extends Prov {
  cbio: { unit: string; price: Change; last_session: { date: string; trades?: number; low?: number; avg?: number; high?: number; volume?: number; value?: number } | null;
    points: Point[]; volume_points: Point[]; months: { month: string; volume: number; vwap: number | null; sessions: number }[];
    retired_ytd: number | null; retired_year: number; stock: number | null; stock_date: string | null } | null;
  rins: Rin[];
}

interface Weekly { id: string; unit: string; name_pt: string; name_en: string; date: string | null; last: number | null; chg_w: number | null;
  chg_y: number | null; vs_avg_pct: number | null; points: [string, number][] }
interface Month { month: string; last: number; y_pct: number | null; sum12: number | null; sum12_pct: number | null; points: [string, number][] }
interface UsMonth extends Month { id: string; name_pt: string; name_en: string; unit: string }
interface Data {
  weekly: Weekly[]; us_monthly: UsMonth[];
  br: { ethanol: { total: Month | null; anhydrous: Month | null; hydrous: Month | null; regions: { name: string; m3_12m: number }[] }; biodiesel: Month | null } | null;
  parity: { uf: string; ethanol: number; gasoline: number; ratio: number }[]; parity_week: string | null;
}

const name = (r: { name_pt: string; name_en: string }) => t(r.name_pt, r.name_en);

function monthLines(items: [string, Month | null | undefined][], scale: number, digits: number) {
  const got = items.filter((x): x is [string, Month] => !!x[1]);
  const a = align(got.map((x) => x[1].points));
  return chart({ labels: a.labels, digits, lines: got.map(([label], i) => ({ name: label, color: COLORS[i], values: a.values[i].map((x) => (x == null ? null : x / scale)) })) });
}

/** CBIO (RenovaBio) and RIN (US RFS) prices; loads itself so a slow exchange never holds the production figures. */
function creditsPanel(v: View): HTMLElement {
  const box = el("div", { class: "nrg-sec" }, el("div", { class: "nrg-note" }, t("carregando CBIO e RIN…", "loading CBIO and RIN…")));
  void api<Credits>("/api/biom/credits", { signal: v.signal, timeoutMs: 180_000 }).then((d) => {
    const c = d.cbio;
    const rins = align(d.rins.map((r) => r.points));
    fill(box,
      stats(
        c ? stat(`CBIO (B3) · ${c.price.date ?? "—"}`, `R$ ${n(c.price.last, 2)}`, signed(c.price.y_pct, 1, "% 12M"), t("Preço médio do pregão", "Session average price")) : null,
        c?.retired_ytd != null ? stat(`${t("CBIOs aposentados", "CBIOs retired")} ${c.retired_year}`, `${n(c.retired_ytd / 1e6, 2)} ${t("mi", "M")}`) : null,
        c?.stock != null ? stat(`${t("CBIOs em estoque", "CBIOs outstanding")} · ${c.stock_date ?? "—"}`, `${n(c.stock / 1e6, 2)} ${t("mi", "M")}`) : null,
        ...d.rins.map((r) => stat(`${name(r)} · ${r.contract}`, `${n(r.last, 4)} ${r.unit}`, signed(r.y_pct, 1, "% 12M")))),
      c ? section(t("CBIO: preço médio por pregão (R$)", "CBIO: average price per session (R$)"),
        el("div", { class: "nrg-two" },
          chart({ labels: c.points.map((p) => p[0]), lines: [{ name: "CBIO R$", color: COLORS[0], values: c.points.map((p) => p[1]) }] }),
          chart({ labels: c.volume_points.map((p) => p[0]), digits: 0, lines: [{ name: t("CBIOs negociados", "CBIOs traded"), color: COLORS[1], values: c.volume_points.map((p) => p[1]) }] })),
        scroll(table([...c.months].reverse(), [
          { key: "month", label: t("Mês", "Month") },
          { key: "vwap", label: t("Preço médio ponderado R$", "Volume-weighted price R$"), num: true, fmt: (x) => el("span", { class: "nrg-calc" }, n(x, 2)) },
          { key: "volume", label: t("CBIOs negociados", "CBIOs traded"), num: true, fmt: (x) => el("span", { class: "nrg-calc" }, n(x, 0)) },
          { key: "sessions", label: t("Pregões", "Sessions"), num: true },
        ], { kit: false }), "tall")) : null,
      d.rins.length ? section(t("RIN: futuros ICE do primeiro vencimento (US$ por RIN)", "RIN: ICE front-month futures (US$ per RIN)"),
        chart({ labels: rins.labels, digits: 3, lines: d.rins.map((r, i) => ({ name: name(r), color: COLORS[i], values: rins.values[i] })) })) : null,
      notes(d, t("CBIO: dados da B3, uso informativo. RIN: ajuste dos futuros ICE, não o preço à vista de agências (pago)", "CBIO: B3 data, for information. RIN: ICE futures settlements, not the paid agency spot price")));
  }).catch((e) => { if (!v.signal.aborted) fill(box, el("div", { class: "empty" }, String((e as Error).message ?? e))); });
  return box;
}

async function screen(v: View) {
  await page<Data & Prov>(v, "EIA · ANP", "/api/biom", (d) => {
    const eth = d.br?.ethanol, bio = d.br?.biodiesel;
    const us = (id: string) => d.us_monthly.find((x) => x.id === id);
    const weekly = align(d.weekly.map((w) => w.points));
    const pays = d.parity.filter((p) => p.ratio < 70).length;
    wrap(v,
      stats(
        eth?.total ? stat(`${t("Etanol Brasil", "Brazil ethanol")} · ${eth.total.month}`, `${n(eth.total.last / 1e6, 2)} ${t("mi m³", "M m³")}`, signed(eth.total.y_pct, 1, "% 12M")) : null,
        bio ? stat(`${t("Biodiesel Brasil", "Brazil biodiesel")} · ${bio.month}`, `${n(bio.last / 1e3, 0)} ${t("mil m³", "k m³")}`, signed(bio.y_pct, 1, "% 12M")) : null,
        ...d.us_monthly.filter((x) => x.id === "biodiesel" || x.id === "renewable").map((x) => stat(`${name(x)} · ${x.month}`, `${n(x.last, 0)} ${t("mi gal", "M gal")}`, signed(x.y_pct, 1, "% 12M"))),
        d.parity.length ? stat(t("Etanol compensa", "Ethanol pays"), `${pays} / ${d.parity.length} UF`, d.parity_week) : null),
      section(t("Créditos de carbono dos combustíveis: CBIO e RIN", "Fuel compliance credits: CBIO and RIN"), creditsPanel(v)),
      section(t("Etanol nos EUA (semanal)", "US ethanol (weekly)"),
        scroll(table<Weekly>(d.weekly, [
          { key: "name", label: t("Série", "Series"), fmt: (_, r) => name(r), raw: (r) => name(r) },
          { key: "last", label: t("Última", "Last"), num: true, fmt: (x) => n(x, 0) },
          { key: "unit", label: t("Unidade", "Unit") },
          { key: "chg_w", label: t("Δ semana", "Δ week"), num: true, fmt: (x) => signed(x, 0) },
          { key: "chg_y", label: "Δ 12M", num: true, fmt: (x) => signed(x, 0) },
          { key: "vs_avg_pct", label: t("vs média 5a", "vs 5y avg"), num: true, fmt: (x) => signed(x, 1, "%") },
          { key: "date", label: t("Data", "Date") },
        ])),
        chart({ labels: weekly.labels, digits: 0, lines: d.weekly.map((w, i) => ({ name: name(w), color: COLORS[i], values: weekly.values[i] })) })),
      d.us_monthly.length ? section(t("Biodiesel e diesel renovável nos EUA (milhões de galões por mês)", "US biodiesel and renewable diesel (million gallons a month)"),
        monthLines([[t("biodiesel: produção", "biodiesel: production"), us("biodiesel")], [t("renovável: produção", "renewable: production"), us("renewable")],
          [t("biodiesel: consumo", "biodiesel: consumption"), us("biodiesel_use")], [t("renovável: consumo", "renewable: consumption"), us("renewable_use")]], 1, 0)) : null,
      d.br ? section(t("Produção no Brasil (mil m³ por mês, ANP)", "Production in Brazil (thousand m³ a month, ANP)"),
        el("div", { class: "nrg-two" },
          monthLines([[t("etanol total", "total ethanol"), eth?.total], [t("anidro", "anhydrous"), eth?.anhydrous], [t("hidratado", "hydrous"), eth?.hydrous]], 1000, 0),
          monthLines([["biodiesel", bio]], 1000, 0)),
        scroll(table(eth?.regions ?? [], [
          { key: "name", label: t("Região (etanol, 12 meses)", "Region (ethanol, 12 months)") },
          { key: "m3_12m", label: t("mi m³", "M m³"), num: true, fmt: (x) => n(x / 1e6, 2) },
        ], { kit: false }))) : null,
      notes(d, t("Preço nas bombas por estado: NRGP BRASIL", "Pump prices by state: NRGP BRASIL")));
    status(v, d, 24 * 60, t("produção e estoques de biocombustíveis", "biofuel production and stocks"));
    v.setExport(() => {
      const a = align([eth?.anhydrous?.points ?? [], eth?.hydrous?.points ?? [], bio?.points ?? []]);
      return { name: "biocombustiveis_br", header: ["month", "anhydrous_m3", "hydrous_m3", "biodiesel_m3"], rows: a.labels.map((m, i) => [m, ...a.values.map((s) => s[i])]) };
    });
  });
}

register({
  name: "BIOM",
  title: ["Biocombustíveis", "Biofuels"],
  usage: "BIOM",
  examples: ["BIOM"],
  help: [
    "Biocombustíveis: preços do CBIO (B3, com aposentadorias e estoque) e dos RINs D4, D5 e D6 (ICE), etanol semanal dos EUA (produção, estoques, mistura e exportação) contra a média de 5 anos, biodiesel e diesel renovável mensais dos EUA, produção de etanol e biodiesel no Brasil (ANP) e quantos estados têm o etanol abaixo de 70% do preço da gasolina.",
    "Biofuels: CBIO prices (B3, with retirements and stock) and D4, D5 and D6 RINs (ICE), weekly US ethanol (production, stocks, blending and exports) against the five-year average, monthly US biodiesel and renewable diesel, Brazilian ethanol and biodiesel production (ANP) and how many states have ethanol below 70% of the gasoline price.",
  ],
  render: (v) => screen(v),
});
