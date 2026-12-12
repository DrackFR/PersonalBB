// WFII: foreign money in and out of US securities, by country (Treasury TIC; worker wfii.py, docs/wfii.md).
import { api, qs } from "../api";
import { register } from "../command";
import { big, num, signClass, t, bilingual } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { signed } from "./macrosurv-core";
import { chart, seg, sect, sourceList, statusOf, tile } from "./macrosurv";

const TABS: [string, string, string][] = [["HOLD", "Treasuries por país", "Treasury holders"], ["IN", "Estrangeiros nos EUA", "Foreigners in the US"], ["OUT", "EUA no exterior", "US abroad"]];
const ASSETS: Record<string, [string, string]> = {
  treas: ["Treasuries", "Treasuries"], agcy: ["Agências", "Agencies"], corp: ["Crédito", "Corporate bonds"], eqty: ["Ações", "Equities"],
  govt_bond: ["Títulos públicos", "Government bonds"], corp_bond: ["Crédito", "Corporate bonds"],
};
const usdM = (x: number | null | undefined) => (x === null || x === undefined ? null : big(x * 1e6));
const usdBn = (x: number | null | undefined) => (x === null || x === undefined ? null : num(x, 1));

function toolbar(v: View, tab: string, country?: string) {
  v.tool.replaceChildren(
    seg(TABS.map(([k, pt, en]) => ({ label: t(pt, en), on: k === tab && !country, run: () => v.retail([k]) }))),
    el("span", { class: "tb-spacer" }),
    el("button", { type: "button", class: "btn", onclick: () => v.run("FLOW"), title: t("Fluxo estrangeiro na B3", "Foreign flow on B3") }, t("B3: FLOW", "B3: FLOW")));
}

const openCountry = (v: View, name: string) => v.retail([`C=${name.toUpperCase().replace(/\s+/g, "_")}`]);
const countryOf = (tails: string[]) => tails.find((x) => x.startsWith("C="))?.slice(2).replace(/_/g, " ");

function holders(v: View, d: any) {
  const h = d.holders;
  const cols: Col<any>[] = [
    { key: "country", label: t("País", "Country") },
    { key: "value", label: t("US$ bi", "US$ bn"), num: true, fmt: usdBn },
    { key: "chg_1m", label: t("1m", "1m"), num: true, fmt: (x) => signed(x, 1), cls: (x) => signClass(x) },
    { key: "chg_12m", label: t("12m", "12m"), num: true, fmt: (x) => signed(x, 1), cls: (x) => signClass(x) },
  ];
  fill(v.body, el("div", { class: "ms" },
    el("div", { class: "kpis sm" },
      tile(t("Total estrangeiro", "Foreign total"), usdBn(h.total?.value), `${h.month} · 12m ${signed(h.total?.chg_12m, 1) ?? "—"}`),
      tile(t("Oficial (governos)", "Official (governments)"), usdBn(h.official?.value), `12m ${signed(h.official?.chg_12m, 1) ?? "—"}`)),
    el("div", { class: "ms-scroll" }, table(h.rows, cols, { onRow: (r) => openCountry(v, r.country) })),
    el("div", { class: "note" }, bilingual(d.note)), sourceList(d.sources)));
  v.setExport(() => tableExport("tic_treasury_holders", h.rows, cols));
}

function flows(v: View, d: any, key: "inflows" | "outflows") {
  const f = d[key];
  if (!f) {
    fill(v.body, el("div", { class: "ms" }, sourceList(d.sources)));
    return;
  }
  const net = (name: string, label: string): Col<any> => ({ key: name, label, num: true, fmt: (x) => usdM(x), cls: (x) => signClass(x) });
  const cols: Col<any>[] = [
    { key: "country", label: t("País", "Country") },
    { key: "pos", label: t("Posição (US$)", "Position (US$)"), num: true, fmt: (x) => usdM(x) },
    net("net_1m", t("Líquido 1m", "Net 1m")),
    net("net_12m", t("Líquido 12m", "Net 12m")),
    net("valchg_12m", t("Valorização 12m", "Valuation 12m")),
    ...f.assets.map((a: string) => net(`${a}_net_12m`, `${t(...(ASSETS[a] ?? [a, a]))} 12m`)),
  ];
  const tot = f.total;
  fill(v.body, el("div", { class: "ms" },
    el("div", { class: "kpis sm" },
      tile(t("Posição total", "Total position"), usdM(tot?.pos), f.month),
      tile(t("Fluxo líquido 12m", "Net flow 12m"), usdM(tot?.net_12m), `1m ${usdM(tot?.net_1m) ?? "—"}`, { cls: signClass(tot?.net_12m) }),
      tile(t("Valorização 12m", "Valuation change 12m"), usdM(tot?.valchg_12m), null, { cls: signClass(tot?.valchg_12m) })),
    el("div", { class: "ms-scroll" }, table(f.rows, cols, { onRow: (r) => openCountry(v, r.country) })),
    el("div", { class: "note" }, t("Fluxo líquido = compras menos vendas; valorização é a mudança de preço, à parte. ", "Net flow = purchases less sales; the valuation change is price, apart. "), bilingual(d.note)),
    sourceList(d.sources)));
  v.setExport(() => tableExport(`tic_${key}`, f.rows, cols));
}

async function countryView(v: View, name: string) {
  const d = await api(`/api/wfii/country?${qs({ name })}`, { signal: v.signal, timeoutMs: 120_000 });
  v.subtitle(d.country);
  const points = (block: any, field: string): [string, number | null][] => {
    const i = block?.fields.indexOf(field) ?? -1;
    return i < 0 ? [] : block.rows.map((r: any[]) => [`${r[0]}-01`, r[i + 1]]);
  };
  const money = (x: number) => big(x * 1e6);
  const charts: HTMLElement[] = [];
  if (d.treasury_holdings) charts.push(chart(t("Treasuries detidos (US$ bi)", "Treasuries held (US$ bn)"), d.treasury_holdings.map(([m, x]: [string, number]) => [`${m}-01`, x]), (x) => num(x, 1)));
  if (d.inflows) charts.push(chart(t("Posição nos EUA", "Position in the US"), points(d.inflows, "total_pos"), money),
    chart(t("Fluxo mensal para os EUA", "Monthly flow into the US"), points(d.inflows, "total_net"), money));
  if (d.outflows) charts.push(chart(t("Posição dos EUA no país", "US position in the country"), points(d.outflows, "total_pos"), money),
    chart(t("Fluxo mensal dos EUA para o país", "Monthly US flow to the country"), points(d.outflows, "total_net"), money));
  fill(v.body, el("div", { class: "ms" }, sect(d.country), el("div", { class: "ms-charts" }, charts), el("div", { class: "note" }, bilingual(d.note)), sourceList(d.sources)));
  const rows = (d.inflows?.rows ?? []).map((r: any[]) => Object.fromEntries([["month", r[0]], ...d.inflows.fields.map((f: string, i: number) => [f, r[i + 1]])]));
  const cols: Col<any>[] = ["month", ...(d.inflows?.fields ?? [])].map((f) => ({ key: f, label: f }));
  v.setExport(() => tableExport(`tic_${d.country}`, rows, cols));
  statusOf(v, "Treasury TIC", d.sources, d.fixture, 7 * 24 * 60);
}

register({
  name: "WFII",
  title: ["Fluxo estrangeiro (Tesouro dos EUA)", "Foreign portfolio flows (US Treasury TIC)"],
  examples: ["WFII", "WFII IN", "WFII OUT"],
  usage: "WFII [HOLD|IN|OUT]",
  help: [
    "Relatórios TIC do Tesouro dos EUA, mensais e sem chave: quem detém Treasuries (por país, com o total oficial), fluxos líquidos de estrangeiros para títulos e ações dos EUA e de americanos para fora, com a valorização separada. Clique num país para o histórico. O país é o do custodiante, não necessariamente o do dono final. O fluxo estrangeiro na B3 fica em FLOW.",
    "US Treasury TIC data, monthly and keyless: who holds Treasuries (by country, with the official total), net flows of foreigners into US securities and of US investors abroad, with the valuation change apart. Click a country for its history. Countries are those of the custodian, not necessarily the final owner. Foreign flow on B3 is in FLOW.",
  ],
  tails: ["HOLD", "IN", "OUT"],
  async render(v) {
    const tab = TABS.find(([k]) => v.ctx.tails.includes(k))?.[0] ?? "HOLD";
    const country = countryOf(v.ctx.tails);
    toolbar(v, tab, country);
    loading(v, "Treasury TIC");
    try {
      if (country) return await countryView(v, country);
      const d = await api("/api/wfii", { signal: v.signal, timeoutMs: 150_000 });
      v.subtitle(t("Fluxo estrangeiro de carteira — EUA", "Foreign portfolio flows — US"));
      if (tab === "HOLD" && d.holders) holders(v, d);
      else flows(v, d, tab === "OUT" ? "outflows" : "inflows");
      statusOf(v, "Treasury TIC", d.sources, d.fixture, 7 * 24 * 60);
    } catch (e) {
      showError(v, e);
    }
  },
});
