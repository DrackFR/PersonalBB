// NEFW: the energy transition on one screen, from public sources: research and news by theme and region, and a country
// scorecard. Reads the routes BNEF already serves (worker bnef.py: GET /api/bnef/research|themes|transition); the full
// workspace (data, tools, scenarios, grid) stays in BNEF.
//   NEFW [theme] [region] [country ISO3]
import { qs } from "../api";
import { register } from "../command";
import { t } from "../format";
import type { View } from "../types";
import { el, table } from "../ui";
import { n, notes, page, scroll, section, stat, stats, status, wrap, type Prov } from "./energykit";

type Label = [string, string];
interface Item { key: string; publisher: string; title: string; url: string | null; published_at: string | null; type: string; themes: string[] }
interface Choice { id: string; label: Label }
interface Research { items: Item[]; total: number; days: number; facets: { sectors: Record<string, number>; regions: Record<string, number> };
  regions: Choice[]; sectors: Choice[]; types: Choice[]; meta: { as_of: string | null; stale: boolean } }
interface Score { id: string; label: Label; unit: Label; digits: number; year: number | null; value: number | null; y5: number | null; y10: number | null;
  world: number | null; rank: number | null; of: number | null; pending: boolean }
interface Transition { country: string; label: Label; rows: Score[]; pending: number; countries: Choice[]; source: string; ingested_at: string | null; stale: boolean }

const tr = (l: Label) => t(l[0], l[1]);
const REGION_IDS = ["GLOBAL", "NA", "BR", "LATAM", "EMEA", "APAC"];

function select(label: string, options: Choice[], value: string, all: string, pick: (id: string) => void): HTMLElement {
  const box = el("select", { class: "field", "aria-label": label, onchange: () => pick((box as HTMLSelectElement).value) },
    all ? el("option", { value: "" }, all) : null, ...options.map((o) => el("option", { value: o.id, selected: o.id === value }, tr(o.label))));
  return el("label", {}, label, box);
}

async function screen(v: View) {
  const words = v.ctx.tails.map((x) => x.toUpperCase());
  const region = words.find((x) => REGION_IDS.includes(x)) ?? "";
  const country = words.find((x) => /^C:[A-Z]{3}$/.test(x))?.slice(2) ?? "BRA";
  const sector = v.ctx.tails.map((x) => x.toLowerCase()).find((x) => x !== region.toLowerCase() && !x.startsWith("c:")) ?? "";
  const go = (s: string, r: string, c: string) => v.retail([s, r, `C:${c}`].filter(Boolean));
  await page<Research>(v, "BNEF · OWID", `/api/bnef/research?${qs({ sector, region, limit: 60 })}`, (d) => {
    const score = el("div", {}, el("div", { class: "nrg-note" }, t("Carregando o painel do país…", "Loading the country scorecard…")));
    const prov: Prov = { source: t("Pesquisa pública (BNEF no app) · Our World in Data", "Public research (in-app BNEF) · Our World in Data"),
      url: null, ingested_at: d.meta.as_of, stale: d.meta.stale, fixture: false };
    wrap(v,
      el("div", { class: "nrg-conv" },
        select(t("Tema", "Theme"), d.sectors, sector, t("Todos", "All"), (s) => go(s, region, country)),
        select(t("Região", "Region"), d.regions, region, t("Todas", "All"), (r) => go(sector, r, country))),
      stats(stat(t(`Publicações em ${d.days} dias`, `Items in ${d.days} days`), n(d.total, 0)),
        ...d.sectors.filter((s) => d.facets.sectors[s.id]).sort((a, b) => d.facets.sectors[b.id] - d.facets.sectors[a.id]).slice(0, 5)
          .map((s) => stat(tr(s.label), n(d.facets.sectors[s.id], 0)))),
      section(t("Pesquisa e notícias da transição energética", "Energy-transition research and news"),
        d.items.length ? scroll(table<Item>(d.items, [
          { key: "published_at", label: t("Data", "Date"), fmt: (x: string | null) => (x ?? "").slice(0, 10) || "—" },
          { key: "publisher", label: t("Fonte", "Publisher") },
          { key: "title", label: t("Título", "Title"), title: (r) => r.title,
            fmt: (x, r) => (r.url ? el("a", { href: r.url, target: "_blank", rel: "noreferrer noopener" }, x) : x) },
          { key: "themes", label: t("Temas", "Themes"), fmt: (x: string[]) => x.map((id) => { const s = d.sectors.find((c) => c.id === id); return s ? tr(s.label) : id; }).join(", "), raw: (r) => r.themes.join(" ") },
          { key: "type", label: t("Tipo", "Type"), fmt: (x: string) => { const c = d.types.find((y) => y.id === x); return c ? tr(c.label) : x; } },
        ], { fit: true }), "tall") : el("div", { class: "empty" }, t("Nada coletado para este filtro ainda.", "Nothing collected for this filter yet."))),
      score,
      notes(prov, t("Fontes públicas: não é o conteúdo pago da BloombergNEF. Dados, calculadoras, cenários e rede elétrica: BNEF",
        "Public sources: this is not BloombergNEF's paid content. Data, calculators, scenarios and the grid: BNEF")));
    status(v, prov, 24 * 60, t("pesquisa de transição energética", "energy-transition research"));
    v.setExport(() => ({ name: "transicao_pesquisa", header: ["date", "publisher", "title", "themes", "url"],
      rows: d.items.map((i) => [i.published_at, i.publisher, i.title, i.themes.join(" "), i.url]) }));
    void page<Transition>({ ...v, body: score } as View, "OWID", `/api/bnef/transition?${qs({ country })}`, (s) => {
      score.replaceChildren(section(`${t("Painel da transição", "Transition scorecard")} — ${tr(s.label)}`,
        el("div", { class: "nrg-conv" }, select(t("País", "Country"), s.countries, s.country, "", (c) => go(sector, region, c))),
        scroll(table<Score>(s.rows, [
          { key: "label", label: t("Indicador", "Indicator"), fmt: (_, r) => tr(r.label), raw: (r) => tr(r.label) },
          { key: "value", label: t("Atual", "Latest"), num: true, fmt: (x, r) => (r.pending ? t("baixando…", "downloading…") : `${n(x, r.digits)} ${tr(r.unit)}`) },
          { key: "year", label: t("Ano", "Year") },
          { key: "y5", label: t("5 anos antes", "5 years before"), num: true, fmt: (x, r) => n(x, r.digits) },
          { key: "y10", label: t("10 anos antes", "10 years before"), num: true, fmt: (x, r) => n(x, r.digits) },
          { key: "world", label: t("Mundo", "World"), num: true, fmt: (x, r) => n(x, r.digits) },
          { key: "rank", label: t("Posição", "Rank"), num: true, fmt: (x, r) => (x == null ? "—" : `${x}/${r.of}`) },
        ])),
        s.pending ? el("div", { class: "nrg-note" }, t("Há séries baixando em segundo plano: use Atualizar em instantes.", "Some series are still downloading: press Refresh shortly.")) : null));
    });
  });
}

register({
  name: "NEFW",
  title: ["Transição energética: pesquisa e painel", "Energy transition: research and scorecard"],
  usage: "NEFW [tema] [NA|BR|LATAM|EMEA|APAC|GLOBAL]",
  examples: ["NEFW", "NEFW BR", "NEFW solar"],
  help: [
    "Pesquisa e notícias públicas da transição energética por tema e região, e o painel de um país (matriz, renováveis, emissões) com a posição entre os países. Dados e calculadoras completos: BNEF.",
    "Public energy-transition research and news by theme and region, and one country's scorecard (mix, renewables, emissions) with its position among countries. Full data and calculators: BNEF.",
  ],
  render: (v) => screen(v),
});
