// AGRI (worker: agri.py): agriculture fundamentals per crop — world and U.S. balance sheets (WASDE with the revision
// against the previous release, USDA PSD, CONAB), Brazil crop estimates by state (CONAB surveys, IBGE LSPA), markets
// (CONAB prices, futures, World Bank, Comex Stat) and the planting / harvest calendar. CCAL opens the calendar.
import "./altdata.css";
import "./agri.css";
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { card, chip, gap, kpi, lineChart, note, PALETTE, signedNum, signedPct, sourceLine, type Block } from "./altdata";
import { agriTails, CROPS, monthsOld, myLabel, parseAgri, phaseOf, regionTail, type AgriTab } from "./agri-core";

const TABS: [AgriTab, string, string][] = [["BAL", "Balanço", "Balance"], ["BR", "Brasil", "Brazil"], ["MKT", "Mercado", "Market"],
  ["CAL", "Calendário", "Calendar"]];
const nameOf = (key: string) => { const c = CROPS.find((x) => x[0] === key); return c ? t(c[1], c[2]) : key; };
const mon = (ym: string) => `${ym.slice(5, 7)}/${ym.slice(0, 4)}`;
const src = (d: any, extra?: string) => sourceLine({ source: d.source, url: d.url, fetched_at: d.ingested_at, stale: d.stale },
  String(d.source ?? "").startsWith("FIXTURE"), extra);
const big1 = (x: number) => big(x, 1);
const dec = (x: number | null | undefined) => (x == null ? "—" : num(x, Math.abs(x) >= 1000 ? 0 : 2));
const label = (key: string) => { const c = BAL_COLS.find((x) => x[0] === key)!; return t(c[1], c[2]); };

interface Screen { body: (Node | null)[]; blocks: Block[]; rows: any[]; cols: Col<any>[]; name: string; source: string; ingested?: string | null; stale?: boolean; fixture?: boolean }

const BAL_COLS: [string, string, string][] = [["area_planted", "Área plantada", "Planted area"], ["area_harvested", "Área colhida", "Harvested area"],
  ["yield", "Rendimento", "Yield"], ["beginning", "Estoque inicial", "Beginning stocks"], ["production", "Produção", "Production"],
  ["imports", "Importação", "Imports"], ["crush", "Esmagamento", "Crush"], ["feed", "Ração", "Feed"], ["ethanol", "Etanol", "Ethanol"],
  ["food", "Alimentação", "Food use"], ["domestic", "Consumo interno", "Domestic use"], ["exports", "Exportação", "Exports"],
  ["use", "Uso total", "Total use"], ["ending", "Estoque final", "Ending stocks"]];

/** Balance table of several marketing years: value with the change since the previous release under it. */
function yearsTable(years: any[], label: (row: any) => string) {
  const keys = BAL_COLS.filter(([k]) => years.some((y) => y[k] != null));
  const cols: Col<any>[] = [{ key: "my", label: t("Safra", "Marketing year"), fmt: (_x, r) => label(r) }];
  for (const [k, pt, en] of keys) {
    cols.push({ key: k, label: t(pt, en), num: true, raw: (r) => r[k], fmt: (x, r) => {
      const rev = r.rev?.[k];
      return rev ? el("span", { class: "agx-cell" }, dec(x), el("span", { class: `agx-sub ${signClass(rev)}` }, signedNum(rev, 2))) : dec(x);
    } });
  }
  cols.push({ key: "stu", label: t("Estoque/uso", "Stocks/use"), num: true, raw: (r) => r.stu, cls: () => "agx-calc", fmt: (x) => (x == null ? "—" : pct(x, 1)),
    headTitle: t("Calculado: estoque final ÷ uso", "Computed: ending stocks ÷ use") });
  return { cols, node: el("div", { class: "agx-scroll" }, table(years, cols, { kit: false, sortable: false })) };
}

async function balance(v: View, crop: string, region: string | null): Promise<Screen> {
  const d = await api(`/api/agri/${crop}/balance?${qs({ region: region ?? undefined })}`, { signal: v.signal, timeoutMs: 180_000 });
  const w = d.wasde, blocks: Block[] = [], body: (Node | null)[] = [];
  let rows: any[] = [], cols: Col<any>[] = [];
  if (w) {
    const unit = w.world?.units?.production ?? w.us?.units?.production ?? "";
    const main = w.world ?? w.us;
    const last = main?.years[main.years.length - 1];
    const head = last ? `${main.region} · ${myLabel(last.my, last.flag)}` : "";
    const [now, before] = w.releases;
    if (last) {
      body.push(el("div", { class: "kpis sm alt-kpis" },
        kpi(t("Produção", "Production"), dec(last.production), `${t("revisão", "revision")} ${signedNum(last.rev?.production)}`, signClass(last.rev?.production), head),
        kpi(t("Exportação", "Exports"), dec(last.exports), `${t("revisão", "revision")} ${signedNum(last.rev?.exports)}`, signClass(last.rev?.exports), head),
        kpi(t("Estoque final", "Ending stocks"), dec(last.ending), `${t("revisão", "revision")} ${signedNum(last.rev?.ending)}`, signClass(last.rev?.ending), head),
        kpi(t("Estoque/uso", "Stocks to use"), last.stu == null ? "—" : pct(last.stu, 1),
            last.rev_stu == null ? undefined : `${signedNum(last.rev_stu * 100)} p.p.`, "", t("Calculado aqui", "Computed here")),
        kpi("WASDE", now ? mon(now.ym) : "—", before ? `${t("revisão contra", "revised against")} ${mon(before.ym)}` : "", "")));
    }
    if (w.summary.length) {
      rows = w.summary;
      cols = [
        { key: "region", label: t("Região", "Region"), cls: (x) => (x === w.region ? "up" : "") },
        { key: "production", label: t("Produção", "Production"), num: true, fmt: dec },
        { key: "domestic", label: t("Consumo interno", "Domestic use"), num: true, fmt: dec },
        { key: "exports", label: t("Exportação", "Exports"), num: true, fmt: dec },
        { key: "ending", label: t("Estoque final", "Ending stocks"), num: true, fmt: dec },
        { key: "stu", label: t("Estoque/uso", "Stocks/use"), num: true, fmt: (x) => (x == null ? "—" : pct(x, 1)), cls: () => "agx-calc" },
        { key: "d_end", label: t("Δ estoque final", "Δ ending stocks"), num: true, heat: true, raw: (r) => r.rev?.ending, fmt: (_x, r) => signedNum(r.rev?.ending) },
        { key: "d_prod", label: t("Δ produção", "Δ production"), num: true, heat: true, raw: (r) => r.rev?.production, fmt: (_x, r) => signedNum(r.rev?.production) },
      ];
      body.push(card(`${t("Por região", "By region")} · ${w.summary[0].my} (${unit}) · ${t("clique para abrir", "click to open")}`,
        table(rows, cols, { fit: true, onRow: (r: any) => v.retail(agriTails(crop, "BAL", regionTail(r.region))) })));
    }
    if (w.world) {
      const y = yearsTable(w.world.years, (r) => myLabel(r.my, r.flag));
      body.push(card(`${w.world.region} (${unit})`, y.node));
      if (!rows.length) { rows = w.world.years; cols = y.cols; }
      const latest = w.world.years[w.world.years.length - 1]?.my;
      const path = w.world.history?.[latest] ?? [];
      if (path.length > 1) {
        const c = lineChart(v, 170, [
          { name: t("Estoque final", "Ending stocks"), color: PALETTE[0], dates: path.map((p: any) => p.ym), values: path.map((p: any) => p.ending ?? null) },
          { name: t("Exportação", "Exports"), color: PALETTE[2], dates: path.map((p: any) => p.ym), values: path.map((p: any) => p.exports ?? null), dashed: true }],
          (x) => num(x, 1));
        blocks.push(c);
        body.push(card(`${t("Como a estimativa de", "How the estimate of")} ${latest} ${t("mudou a cada WASDE", "moved with each WASDE")} · ${w.world.region}`, c.wrap));
      }
    }
    if (w.us) {
      const y = yearsTable(w.us.years, (r) => myLabel(r.my, r.flag));
      body.push(card(`${t("Estados Unidos", "United States")} (${w.us.units.production ?? ""})`, y.node));
      if (!rows.length) { rows = w.us.years; cols = y.cols; }
    }
    body.push(src(w, `WASDE ${w.releases.map((r: any) => mon(r.ym)).slice(0, 2).join(" / ")}`));
  }
  if (d.psd) {
    const p = d.psd;
    const y = yearsTable(p.world, (r) => r.my);
    body.push(card(`${t("Mundo (soma dos países)", "World (sum of countries)")} · USDA PSD (${p.unit})`, y.node));
    const last = p.years[p.years.length - 1];
    const byCountry = p.countries.map((c: any) => ({ name: c.name, ...(c.years.find((r: any) => r.my === last) ?? {}) }));
    const countryCols: Col<any>[] = [{ key: "name", label: t("País", "Country") },
      ...(["production", "domestic", "exports", "ending"] as const).map((k) => ({ key: k, label: label(k), num: true, fmt: dec })),
      { key: "stu", label: t("Estoque/uso", "Stocks/use"), num: true, fmt: (x: number | null) => (x == null ? "—" : pct(x, 1)), cls: () => "agx-calc" }];
    body.push(card(`${t("Principais países", "Main countries")} · ${last}`, table(byCountry, countryCols, { fit: true })));
    body.push(src(p, t("atualizado pelo USDA sem histórico de versões", "updated by USDA, no vintages")));
    if (!rows.length) { rows = byCountry; cols = countryCols; }
  }
  if (d.conab) {
    const c = d.conab;
    const y = yearsTable(c.rows.map((r: any) => ({ ...r, my: r.safra })), (r) => r.my);
    body.push(card(`${t("Brasil: balanço da CONAB", "Brazil: CONAB balance")} (${c.unit})`, y.node), src(c));
    if (!rows.length) { rows = c.rows; cols = y.cols; }
  }
  if (!body.length) body.push(note(t("Sem balanço para esta cultura nas fontes gratuitas.", "No balance sheet for this crop in the free sources."), "alt-err"));
  for (const e of d.errors) body.push(note(e, "alt-err"));
  return { body, blocks, rows, cols, name: `agri_${crop}_balance`, source: w?.source ?? d.psd?.source ?? d.conab?.source ?? "USDA",
           ingested: w?.ingested_at ?? d.psd?.ingested_at, stale: w?.releases?.[0]?.stale, fixture: d.fixture };
}

async function brazil(v: View, crop: string): Promise<Screen> {
  const d = await api(`/api/agri/${crop}/brazil`, { signal: v.signal, timeoutMs: 180_000 });
  const body: (Node | null)[] = [], blocks: Block[] = [];
  let rows: any[] = [], cols: Col<any>[] = [];
  const c = d.conab, cane = d.cane, l = d.lspa;
  if (c) {
    const br = c.brazil, u = c.units;
    const survey = `${c.year} · ${t("levantamento", "survey")} ${c.survey}`;
    body.push(el("div", { class: "kpis sm alt-kpis" },
      kpi(`${t("Produção", "Production")} · ${c.year}`, `${big1(br.production)}`, `${u.production} · ${t("levantamento", "survey")} ${c.survey}`),
      kpi(t("Contra o levantamento anterior", "Against the previous survey"), signedPct(br.vs_survey_pct, 2), signedNum(br.vs_survey, 1), signClass(br.vs_survey)),
      kpi(t("Contra a safra anterior", "Against the previous crop"), signedPct(br.vs_year_pct), c.previous_year ?? "", signClass(br.vs_year)),
      kpi(t("Área", "Area"), big1(br.area), u.area),
      kpi(t("Rendimento", "Yield"), br.yield == null ? "—" : num(br.yield, 2), u.yield, "", t("Calculado: produção ÷ área", "Computed: production ÷ area"))));
    if (d.species) {
      body.push(el("div", { class: "kpis sm alt-kpis" }, ...Object.entries(d.species as Record<string, any>).map(([k, r]) =>
        kpi(k === "ARABICA" ? t("Arábica", "Arabica") : "Conilon", big1(r.production), `${signedPct(r.vs_survey_pct)} · ${t("vs. levantamento", "vs survey")}`, signClass(r.vs_survey)))));
    }
    rows = [br, ...c.states];
    cols = [
      { key: "uf", label: t("UF", "State") },
      { key: "area", label: `${t("Área", "Area")} (${u.area})`, num: true, fmt: dec },
      { key: "production", label: `${t("Produção", "Production")} (${u.production})`, num: true, fmt: dec },
      { key: "yield", label: `${t("Rendimento", "Yield")} (${u.yield})`, num: true, fmt: (x) => (x == null ? "—" : num(x, 2)), cls: () => "agx-calc" },
      { key: "vs_survey", label: t("Δ vs. levantamento", "Δ vs survey"), num: true, heat: true, fmt: (x) => signedNum(x, 1) },
      { key: "vs_year_pct", label: t("vs. safra anterior", "vs previous crop"), num: true, heat: true, fmt: (x) => signedPct(x) },
    ];
    body.push(card(`CONAB · ${survey}`, table(rows, cols, { fit: true, sortable: false, rowClass: (r: any) => (r.uf === "BR" ? "tot" : "") })));
    const paths = Object.entries(c.paths as Record<string, any[]>);
    const nums = [...new Set(paths.flatMap(([, p]) => p.map((x) => x.survey)))].sort((a, b) => a - b);
    const pathRows = paths.map(([year, p]) => ({ year, ...Object.fromEntries(p.map((x) => [`s${x.survey}`, x.production])) }));
    body.push(card(t("Produção do Brasil a cada levantamento", "Brazil production at each survey"),
      el("div", { class: "agx-scroll" }, table(pathRows, [{ key: "year", label: t("Safra", "Crop year") },
        ...nums.map((n) => ({ key: `s${n}`, label: `${n}º`, num: true, fmt: (x: number) => (x == null ? "—" : big1(x)) }))], { kit: false }))));
    body.push(src(c));
  }
  if (cane) {
    const br = cane.brazil;
    const chg = cane.vs_survey ?? {};
    const tile = (label: string, k: string, unit: string, scale = 1) => kpi(label, big1(br[k] / scale), `${unit} · ${signedNum(chg[k] == null ? null : chg[k] / scale, 1)}`, signClass(chg[k]));
    body.push(el("div", { class: "kpis sm alt-kpis" },
      tile(t("Cana", "Cane"), "cane", "mil t"), tile(t("Açúcar", "Sugar"), "sugar", "mil t"),
      tile(t("Etanol de cana", "Cane ethanol"), "ethanol", t("mi litros", "M litres"), 1000),
      tile(t("Anidro", "Anhydrous"), "ethanol_anhydrous", t("mi litros", "M litres"), 1000),
      tile(t("Hidratado", "Hydrous"), "ethanol_hydrous", t("mi litros", "M litres"), 1000)));
    rows = cane.states;
    cols = [{ key: "uf", label: t("UF", "State") },
      { key: "area", label: t("Área (mil ha)", "Area (1000 ha)"), num: true, fmt: dec },
      { key: "cane", label: t("Cana (mil t)", "Cane (1000 t)"), num: true, fmt: dec },
      { key: "sugar", label: t("Açúcar (mil t)", "Sugar (1000 t)"), num: true, fmt: dec },
      { key: "ethanol", label: t("Etanol (mil l)", "Ethanol (1000 l)"), num: true, fmt: big1 }];
    body.push(card(`CONAB ${t("cana", "cane")} · ${cane.year} · ${t("levantamento", "survey")} ${cane.survey}`, table(rows, cols, { fit: true })), src(cane,
      t("etanol de milho fora deste levantamento", "corn ethanol is not in this survey")));
  }
  if (l) {
    const ms = l.months;
    const chart = lineChart(v, 180, [{ name: t("Produção estimada (t)", "Estimated production (t)"), color: PALETTE[0], dates: ms.map((m: any) => m.month), values: ms.map((m: any) => m.production_t ?? null) }], big1);
    blocks.push(chart);
    const last = ms[ms.length - 1];
    body.push(card(`IBGE LSPA · ${l.covers} · ${mon(last.month)}: ${big1(last.production_t)} t`, chart.wrap), src(l, t("ano civil da colheita", "calendar year of the harvest")));
    if (!rows.length) { rows = ms; cols = [{ key: "month", label: t("Mês", "Month") }, { key: "production_t", label: "t", num: true }]; }
  }
  for (const e of d.errors) body.push(note(e, "alt-err"));
  return { body, blocks, rows, cols, name: `agri_${crop}_brazil`, source: c?.source ?? cane?.source ?? l?.source ?? "CONAB",
           ingested: c?.ingested_at ?? cane?.ingested_at ?? l?.ingested_at, stale: c?.stale ?? cane?.stale, fixture: d.fixture };
}

async function market(v: View, crop: string): Promise<Screen> {
  const d = await api(`/api/agri/${crop}/market`, { signal: v.signal, timeoutMs: 180_000 });
  const body: (Node | null)[] = [], blocks: Block[] = [];
  const today = new Date().toISOString().slice(0, 10);
  let rows: any[] = [], cols: Col<any>[] = [];
  const e = d.exports;
  const tiles: HTMLElement[] = [];
  for (const p of d.prices) {
    if (!p.last) continue;
    const old = monthsOld(p.last.month, today) > 3;
    tiles.push(kpi(`${p.product.replace("_ATACADO", t(" atacado", " wholesale"))} · ${mon(p.last.month)}`, `${num(p.last.price, 2)}`,
      `${p.unit} · ${old ? t("série parada", "series stopped") : signedPct(p.mom)}`, old ? "agx-old" : signClass(p.mom),
      t(`Média simples de ${p.last.states} UF (calculada); ${p.level}`, `Simple average of ${p.last.states} states (computed); ${p.level}`)));
  }
  for (const f of d.futures) tiles.push(kpi(`${f.symbol} · ${f.contract ?? t("contínuo", "continuous")}`, num(f.last, 2), `${f.unit} · ${signedPct(f.pct, 2)}`, signClass(f.pct), `${f.source} · ${f.date}`));
  if (tiles.length) body.push(el("div", { class: "kpis sm alt-kpis" }, ...tiles));
  for (const p of d.prices) {
    const chart = lineChart(v, 150, [{ name: `${p.product.replace("_ATACADO", t(" atacado", " wholesale"))} (${p.unit})`, color: PALETTE[0],
      dates: p.average.map((x: any) => x.month), values: p.average.map((x: any) => x.price) }], (x) => num(x, 2));
    if (p.average.length > 1) {
      blocks.push(chart);
      body.push(card(`${t("Preço no Brasil (CONAB)", "Price in Brazil (CONAB)")} · ${p.level}`, chart.wrap));
    }
    const stateCols: Col<any>[] = [{ key: "uf", label: t("UF", "State") }, { key: "month", label: t("Mês", "Month"), fmt: (x) => mon(x) },
      { key: "price", label: p.unit, num: true, fmt: (x) => num(x, 2) }, { key: "mom", label: t("m/m", "m/m"), num: true, heat: true, fmt: (x) => signedPct(x) }];
    body.push(card(`${p.product.replace("_ATACADO", t(" atacado", " wholesale"))} · ${t("por UF", "by state")}`, table(p.states, stateCols, { fit: true })), src(p));
    if (!rows.length) { rows = p.states; cols = stateCols; }
  }
  for (const s of d.pink) {
    const chart = lineChart(v, 150, [{ name: `${s.name} (${s.unit})`, color: PALETTE[2], dates: s.obs.map((o: any) => o[0]), values: s.obs.map((o: any) => o[1]) }], (x) => num(x, 2));
    blocks.push(chart);
    body.push(card(`${t("Preço internacional (Banco Mundial, mensal)", "International price (World Bank, monthly)")}`, chart.wrap));
  }
  if (e) {
    body.push(el("div", { class: "kpis sm alt-kpis" },
      kpi(`${t("Exportação do Brasil", "Brazil exports")} · ${mon(e.last_month)}`, e.month.kg == null ? "—" : `${big1(e.month.kg / 1000)} t`, `${t("a/a", "y/y")} ${signedPct(e.month.kg_pct)}`, signClass(e.month.kg_pct)),
      kpi(t("No ano", "Year to date"), e.ytd.kg == null ? "—" : `${big1(e.ytd.kg / 1000)} t`, `${t("vs. mesmo período", "vs same period")} ${signedPct(e.ytd.kg_pct)}`, signClass(e.ytd.kg_pct)),
      kpi(t("12 meses", "12 months"), e.r12.kg == null ? "—" : `${big1(e.r12.kg / 1000)} t`, signedPct(e.r12.kg_pct), signClass(e.r12.kg_pct)),
      kpi(t("No ano (US$)", "Year to date (US$)"), e.ytd.usd == null ? "—" : `US$ ${big1(e.ytd.usd)}`, signedPct(e.ytd.usd_pct), signClass(e.ytd.usd_pct))));
    const chart = lineChart(v, 170, [{ name: t("Toneladas por mês", "Tonnes per month"), color: PALETTE[1], dates: e.series.map((x: any) => x.month),
      values: e.series.map((x: any) => x.kg / 1000), bars: true }], big1);
    blocks.push(chart);
    body.push(card(`${t("Ritmo de exportação", "Export pace")} · SH4 ${e.heading}`, chart.wrap),
      sourceLine(e, e.fixture, t("só meses completos", "complete months only")));
  }
  if (d.parity) {
    const parityCols: Col<any>[] = [{ key: "uf", label: t("UF", "State") }, { key: "ethanol", label: t("Etanol (R$/l)", "Ethanol (R$/l)"), num: true, fmt: (x) => num(x, 2) },
      { key: "gasoline", label: t("Gasolina (R$/l)", "Gasoline (R$/l)"), num: true, fmt: (x) => num(x, 2) },
      { key: "ratio", label: t("Paridade", "Parity"), num: true, fmt: (x) => pct(x, 1), cls: (x) => `agx-calc ${x <= 0.7 ? "up" : ""}` }];
    body.push(card(`${t("Etanol ÷ gasolina na bomba (≤ 70% favorece o etanol)", "Ethanol ÷ gasoline at the pump (≤ 70% favours ethanol)")} · ${date(d.parity.states[0]?.week)}`,
      table(d.parity.states, parityCols, { fit: true })), sourceLine(d.parity, d.parity.fixture));
    if (!rows.length) { rows = d.parity.states; cols = parityCols; }
  }
  if (!body.length) body.push(note(t("Sem dados de mercado.", "No market data.")));
  for (const x of d.errors) body.push(note(x, "alt-err"));
  return { body, blocks, rows, cols, name: `agri_${crop}_market`, source: d.prices[0]?.source ?? "CONAB", ingested: d.prices[0]?.ingested_at, stale: d.prices[0]?.stale, fixture: d.fixture };
}

async function calendar(v: View, crop: string | null): Promise<Screen> {
  const d = await api(`/api/agri/calendar?${qs({ crop: crop ?? undefined })}`, { signal: v.signal });
  const months = Array.from({ length: 12 }, (_, i) => i + 1);
  const letters = "JFMAMJJASOND";
  const names = { plant: t("plantio", "planting"), harvest: t("colheita", "harvest"), both: t("plantio e colheita", "planting and harvest"), "": "" };
  const grid = el("table", { class: "agx-cal" },
    el("thead", {}, el("tr", {}, el("th", {}, t("Cultura", "Crop")), el("th", {}, t("Região", "Region")),
      ...months.map((m) => el("th", { class: `agx-m${m === d.month ? " agx-now" : ""}` }, letters[m - 1])), el("th", {}, t("Fonte", "Source")))),
    el("tbody", {}, ...d.windows.map((w: any) => el("tr", {},
      el("td", {}, nameOf(w.crop), w.season ? el("span", { class: "agx-sub" }, w.season) : null),
      el("td", {}, `${w.country === "US" ? "EUA" : "BR"} · ${w.region}`),
      ...months.map((m) => {
        const p = phaseOf(w, m);
        return el("td", { class: `agx-m ${p ? `agx-${p}` : ""}${m === d.month ? " agx-now" : ""}`, title: p ? `${m}: ${names[p]}` : "" }, "");
      }),
      el("td", { class: w.approx ? "agx-calc" : "" }, w.source)))));
  const legend = el("div", { class: "agx-legend" }, el("span", {}, el("i", { class: "agx-plant" }), names.plant),
    el("span", {}, el("i", { class: "agx-harvest" }), names.harvest), el("span", {}, el("i", { class: "agx-both" }), names.both));
  const links = el("div", { class: "alt-src" }, `${t("Fontes", "Sources")}:`, ...d.sources.map((s: any) =>
    el("a", { href: s.url, target: "_blank", rel: "noopener noreferrer" }, s.name)),
    t(" · janelas usuais publicadas, não a safra em curso; café e cana aproximados", " · published usual windows, not this season; coffee and cane approximate"));
  const rows = d.windows.map((w: any) => ({ crop: w.crop, country: w.country, region: w.region, plant: w.plant.join(" "), harvest: w.harvest.join(" "), source: w.source }));
  const cols: Col<any>[] = ["crop", "country", "region", "plant", "harvest", "source"].map((k) => ({ key: k, label: k }));
  return { body: [legend, el("div", { class: "agx-scroll" }, grid), links], blocks: [], rows, cols, name: "crop_calendar", source: "CONAB / USDA" };
}

async function screen(v: View, forced: AgriTab | null) {
  const p = parseAgri(v.ctx.tails);
  const tab: AgriTab = forced ?? p.tab ?? "BAL";
  const crop = p.crop ?? (tab === "CAL" ? null : "SOJA");
  const go = (c: string | null, tb: AgriTab) => {
    if (forced === "CAL" && tb === "CAL") return v.retail(c ? [c] : []);
    if (forced === "CAL") return v.run(`AGRI ${agriTails(c ?? "SOJA", tb).join(" ")}`);
    v.retail(agriTails(c ?? "SOJA", tb));
  };
  loading(v, "USDA / CONAB");
  const select = el("select", { class: "alt-sel", onchange: (e: Event) => go((e.target as HTMLSelectElement).value || null, tab) },
    ...(tab === "CAL" ? [el("option", { value: "", selected: !crop }, t("Todas as culturas", "All crops"))] : []),
    ...CROPS.map(([k, pt, en]) => el("option", { value: k, selected: k === crop }, t(pt, en))));
  v.tool.replaceChildren(select, gap(), ...TABS.map(([k, pt, en]) => chip(t(pt, en), k === tab, () => go(crop, k))));
  v.subtitle(crop ? nameOf(crop) : t("Calendário de safras", "Crop calendar"));
  try {
    const got = await (tab === "CAL" ? calendar(v, crop) : tab === "BR" ? brazil(v, crop!) : tab === "MKT" ? market(v, crop!) : balance(v, crop!, p.region));
    fill(v.body, el("div", { class: "alt-root" }, got.fixture ? el("span", { class: "badge fixture" }, "FIXTURE") : null, ...got.body));
    for (const b of got.blocks) b.draw();
    v.setExport(() => tableExport(got.name, got.rows, got.cols));
    v.status({ source: got.source, ingested: got.ingested ?? undefined, ...sourceBadge(got.source, got.ingested, 60 * 24 * 7, got.stale) });
  } catch (e) {
    showError(v, e);
  }
}

register({
  name: "AGRI",
  aliases: ["AGSD", "AGGP"],
  title: ["Fundamentos agrícolas", "Agriculture fundamentals"],
  usage: "AGRI [SOJA|MILHO|TRIGO|CAFE|ACUCAR|BOI|…] [BR|MKT|CAL]",
  tails: ["SOJA", "MILHO", "TRIGO", "ARROZ", "ALGODAO", "CAFE", "ACUCAR", "ETANOL", "BOI", "SUINO", "FRANGO", "FARELO", "OLEO", "BR", "MKT", "CAL"],
  examples: ["AGRI", "AGRI MILHO", "AGRI SOJA BR", "AGRI CAFE MKT", "AGRI SOJA BRAZIL"],
  help: [
    "Fundamentos agrícolas por cultura, só com fontes gratuitas. Balanço: oferta e demanda do mundo e dos EUA no WASDE do USDA, com a revisão contra o relatório anterior e o estoque/uso calculado; café, açúcar e carnes no PSD do USDA; balanço do Brasil da CONAB. Brasil: levantamentos de safra da CONAB por UF (área, produção, rendimento, mudança contra o levantamento e a safra anteriores) e a LSPA do IBGE. Mercado: preços da CONAB, futuros, Banco Mundial e ritmo de exportação (Comex Stat). Calendário de plantio e colheita (CONAB e USDA).",
    "Agriculture fundamentals by crop, from free sources only. Balance: world and U.S. supply and demand from USDA's WASDE, with the revision against the previous report and a computed stocks-to-use; coffee, sugar and meats from USDA PSD; Brazil's balance from CONAB. Brazil: CONAB crop surveys by state (area, production, yield, change against the previous survey and crop) and IBGE's LSPA. Market: CONAB prices, futures, World Bank and export pace (Comex Stat). Planting and harvest calendar (CONAB and USDA).",
  ],
  render: (v) => screen(v, null),
});

register({
  name: "CCAL",
  title: ["Calendário de safras", "Crop calendar"],
  usage: "CCAL [SOJA|MILHO|TRIGO|ALGODAO|ARROZ|CAFE|ACUCAR]",
  tails: ["SOJA", "MILHO", "TRIGO", "ALGODAO", "ARROZ", "CAFE", "ACUCAR"],
  examples: ["CCAL", "CCAL MILHO"],
  help: [
    "Meses usuais de plantio e colheita por cultura e estado, das publicações da CONAB (2022) e do USDA NASS (2010). São janelas típicas, não o andamento da safra atual; café e cana são aproximados.",
    "Usual planting and harvest months by crop and state, from CONAB (2022) and USDA NASS (2010) publications. Typical windows, not this season's progress; coffee and cane are approximate.",
  ],
  render: (v) => screen(v, "CAL"),
});
