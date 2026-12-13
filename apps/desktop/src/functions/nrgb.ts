// NRGB: energy price menu by contributor and venue, plus the public OTC swap tape. Worker energyboard.py:
// GET /api/nrgb and /api/nrgb/otc.
//   NRGB · NRGB OTC · NRGB OTC GAS
import { register } from "../command";
import { num, t } from "../format";
import type { View } from "../types";
import { el, table, type Col } from "../ui";
import { n, notes, page, scroll, section, signed, status, tabBar, tabFromTails, wrap, type Prov, type Tab } from "./energykit";

interface Quote { pt: string; en: string; price: number; unit: string; date: string | null; chg_pct: number | null; cmd: string }
interface Contributor { id: string; name: string; pt: string; en: string; url: string; rows: Quote[] }
interface Menu extends Prov { contributors: Contributor[] }
interface Swap { family: string; product: string; unit: string; currency: string; month: string; trades: number; median: number; low: number;
  high: number; last: number; last_time: string; volume: number | null; capped: boolean; venues: string[]; chg_pct: number | null }
interface Tape extends Prov { date: string; previous_date: string | null; rows: Swap[]; kept: number; left_out: number }

const TABS: Tab[] = [
  { id: "menu", tails: ["PRECOS", "MENU"], pt: "POR FONTE", en: "BY CONTRIBUTOR" },
  { id: "otc", tails: ["OTC", "SWAPS"], pt: "SWAPS OTC", en: "OTC SWAPS" },
];
const FAMILIES: [string, string[], string, string][] = [
  ["Oil", ["OIL", "PETROLEO"], "Petróleo e derivados", "Oil and products"],
  ["NatGas", ["GAS", "NATGAS"], "Gás natural", "Natural gas"],
  ["Elec", ["POWER", "ELEC", "ELETRICIDADE"], "Eletricidade", "Power"],
  ["Coal", ["COAL", "CARVAO"], "Carvão", "Coal"],
];
const link = (text: string, url: string) => el("a", { href: url, target: "_blank", rel: "noreferrer noopener" }, text);
const price = (v: number) => n(v, v >= 100 ? 2 : v >= 10 ? 3 : 4);

async function menu(v: View) {
  await page<Menu>(v, "EIA · NYMEX · ICE · National Gas · B3 · CCEE · ANP", "/api/nrgb", (d) => {
    const cols: Col<Quote>[] = [
      { key: "name", label: t("Produto", "Product"), fmt: (_, r) => t(r.pt, r.en), raw: (r) => t(r.pt, r.en) },
      { key: "price", label: t("Preço", "Price"), num: true, fmt: (x: number) => price(x) },
      { key: "unit", label: t("Unidade", "Unit") },
      { key: "chg_pct", label: t("Variação %", "Change %"), num: true, fmt: (x) => signed(x, 2) },
      { key: "date", label: t("Data", "Date") },
      { key: "cmd", label: t("Abrir", "Open") },
    ];
    wrap(v,
      ...d.contributors.map((c) => section(`${c.name} — ${t(c.pt, c.en)}`,
        c.rows.length
          ? scroll(table<Quote>(c.rows, cols, { onRow: (r) => v.run(r.cmd), kit: false }))
          : el("div", { class: "empty" }, t("Sem resposta desta fonte agora.", "No answer from this source right now.")),
        el("div", { class: "nrg-note" }, link(c.name, c.url)))),
      el("div", { class: "nrg-note" }, t("Variação contra a observação anterior (ANP: semana anterior). Telas de corretoras e avaliações de agências de preço (ICAP, PVM, Marex, Platts, Argus, OPIS) são pagas.",
        "Change against the previous observation (ANP: previous week). Broker screens and price-reporting agency assessments (ICAP, PVM, Marex, Platts, Argus, OPIS) are paid.")),
      notes(d));
    status(v, d, 24 * 60, t("menu de preços de energia", "energy price menu"));
    v.setExport(() => ({ name: "nrgb", header: ["contributor", "product", "price", "unit", "change_pct", "date"],
      rows: d.contributors.flatMap((c) => c.rows.map((r) => [c.name, t(r.pt, r.en), r.price, r.unit, r.chg_pct, r.date])) }));
  });
}

async function tape(v: View) {
  const words = v.ctx.tails.map((x) => x.toUpperCase());
  const only = FAMILIES.find((f) => f[1].some((w) => words.includes(w)));
  await page<Tape>(v, "DTCC SDR", "/api/nrgb/otc", (d) => {
    const cols: Col<Swap>[] = [
      { key: "product", label: t("Referência (como informada)", "Underlier (as reported)") },
      { key: "month", label: t("Vencimento", "Maturity") },
      { key: "median", label: t("Mediana", "Median"), num: true, fmt: (x: number) => el("span", { class: "nrg-calc" }, price(x)), raw: (r) => r.median },
      { key: "chg_pct", label: t("Var. %", "Chg %"), num: true, fmt: (x) => signed(x, 2) },
      { key: "low", label: t("Mínimo", "Low"), num: true, fmt: (x: number) => price(x) },
      { key: "high", label: t("Máximo", "High"), num: true, fmt: (x: number) => price(x) },
      { key: "last", label: t("Último", "Last"), num: true, fmt: (x: number) => price(x) },
      { key: "unit", label: t("Unidade", "Unit"), fmt: (_, r) => `${r.currency}/${r.unit}`, raw: (r) => `${r.currency}/${r.unit}` },
      { key: "trades", label: t("Negócios", "Trades"), num: true },
      { key: "volume", label: t("Volume", "Volume"), num: true, fmt: (x: number | null, r) => (x == null ? "—" : `${r.capped ? "≥ " : ""}${num(x, 0)}`) },
      { key: "venues", label: t("Praça", "Venue"), fmt: (_, r) => r.venues.join(", "), raw: (r) => r.venues.join(", ") },
    ];
    const shown = FAMILIES.filter((f) => !only || f === only);
    wrap(v,
      el("div", { class: "seg", role: "group", "aria-label": t("Grupo", "Group") },
        ...[["", t("Todos", "All")], ...FAMILIES.map((f) => [f[1][0], t(f[2], f[3])])].map(([word, label]) =>
          el("button", { type: "button", class: (only?.[1][0] ?? "") === word ? "on" : "", "aria-pressed": String((only?.[1][0] ?? "") === word),
            onclick: () => v.retail(word ? ["OTC", word] : ["OTC"]) }, label))),
      ...shown.map((f) => {
        const rows = d.rows.filter((r) => r.family === f[0]);
        return section(`${t(f[2], f[3])} · ${d.date}`, rows.length
          ? scroll(table<Swap>(rows, cols), "tall")
          : el("div", { class: "empty" }, t("Sem negócios comparáveis no dia.", "No comparable trades that day.")));
      }),
      el("div", { class: "nrg-note" },
        t(`Swaps de energia negociados fora de bolsa e divulgados pelo repositório da DTCC (regra da CFTC): ${d.kept} negócios novos comparáveis em ${d.date}; ${d.left_out} ficaram de fora (pernas de pacote, preço sem unidade ou moeda, spreads). A mediana é calculada aqui; a variação é contra ${d.previous_date ?? "—"}. Não é o mercado todo: há outros repositórios, e tamanhos grandes vêm truncados (≥).`,
          `OTC energy swaps published by DTCC's data repository (a CFTC rule): ${d.kept} comparable new trades on ${d.date}; ${d.left_out} left out (package legs, prices without unit or currency, spreads). The median is computed here; the change is against ${d.previous_date ?? "—"}. Not the whole market: other repositories exist and large sizes are capped (≥).`),
        " ", link("DTCC", d.url ?? "https://pddata.dtcc.com/ppd/")),
      notes(d));
    status(v, d, 5 * 24 * 60, t("swaps de energia OTC", "OTC energy swaps"));
    v.setExport(() => ({ name: `nrgb_otc_${d.date}`, header: ["family", "underlier", "maturity", "median", "low", "high", "last", "currency", "unit", "trades", "volume", "change_pct"],
      rows: d.rows.map((r) => [r.family, r.product, r.month, r.median, r.low, r.high, r.last, r.currency, r.unit, r.trades, r.volume, r.chg_pct]) }));
  });
}

async function screen(v: View) {
  const tab = tabFromTails(TABS, v.ctx.tails, "menu");
  tabBar(v, TABS, tab);
  await (tab === "otc" ? tape(v) : menu(v));
}

register({
  name: "NRGB",
  title: ["Energia: preços por fonte e swaps OTC", "Energy: prices by contributor and OTC swaps"],
  tails: ["PRECOS", "MENU", "OTC", "SWAPS", "OIL", "PETROLEO", "GAS", "NATGAS", "POWER", "ELEC", "ELETRICIDADE", "COAL", "CARVAO"],
  usage: "NRGB [PRECOS | OTC [OIL | GAS | POWER | COAL]]",
  examples: ["NRGB", "NRGB OTC", "NRGB OTC GAS"],
  help: [
    "Menu de preços de energia por quem publica: EIA (físico à vista e dia seguinte), futuros NYMEX e ICE com atraso, National Gas, CBIO na B3, PLD da CCEE e bombas da ANP, cada linha abrindo a função com o histórico. A aba de swaps OTC mostra os negócios de petróleo, gás, eletricidade e carvão divulgados pelo repositório da DTCC, com mediana, faixa e volume por referência e vencimento. Cotações de corretoras e avaliações de agências de preço são pagas.",
    "Energy price menu by publisher: EIA (physical spot and next-day), delayed NYMEX and ICE futures, National Gas, B3's CBIO, CCEE's power price and ANP pumps, each line opening the function with its history. The OTC swaps tab shows the oil, gas, power and coal trades published by DTCC's data repository, with median, range and volume by underlier and maturity. Broker quotes and price-reporting agency assessments are paid.",
  ],
  render: (v) => screen(v),
});
