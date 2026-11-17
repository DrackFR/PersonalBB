// GAIA — "raio-x do setor": the industry primer of the KRNS AI family, in a panel (tab) of its own. Worker primer.py:
// GET /api/primer lists the B3 sectors of an index preset (portfolio of the day, cheap); GET /api/primer/<sector>
// builds the deterministic primer from the layers PLUTO already loads (CVM DFP, brapi market cap, total-return series):
// companies with market cap and index weight, per-metric quartiles / median / aggregate against the universe, each
// company's percentile and rank, leaders and laggards, concentration (top-3 share, HHI), the sector's move against the
// Ibovespa, data gaps per company. ✦ Primer (POST /api/primer/ai, on a click) turns those tables into numbered facts and
// asks the model for a structured primer whose every sentence cites them, plus what this data cannot cover.
import "./addon.css";
import "./gaia.css";
import { api, post, qs } from "../api";
import { register } from "../command";
import { big, date, dateTime, num, pct, t } from "../format";
import { settings } from "../state";
import type { ExportData, View } from "../types";
import { el, fill } from "../ui";
import { addonTop, familyNav, skeleton } from "./addonkit";

const PRESETS = ["IBOV", "IBXL", "IBXX", "IDIV", "SMLL"];
const SECTOR_IDS = ["oil", "mat", "fin", "utl", "ind", "ncy", "cyc", "hea", "tec", "com", "oth"];

interface Tx { pt: string; en: string }
interface SecItem { id: string; pt: string; en: string; companies: number; weight: number; top: string[] }
interface ListPayload { universe: string; index: { name: string; date: string | null }; sectors: SecItem[]; warm: boolean; stale: boolean }
interface Cell { v: number | null; date?: string | null; src?: string | null; why?: string | null; status: "ok" | "missing" | "na"; pct: number | null; rank: number | null }
interface Metric {
  key: string; group: string; better: number; financials: boolean; unit: "pct" | "x" | "n"; pt: string; en: string;
  n: number; of: number; min: number | null; p25: number | null; median: number | null; p75: number | null; max: number | null;
  aggregate: number | null; aggregate_n: number; aggregate_basis: "pooled" | "cap_weighted" | null; universe_median: number | null;
  leader: { ticker: string; v: number } | null; laggard: { ticker: string; v: number } | null;
}
interface Company {
  ticker: string; name: string | null; classes: string[]; financial: boolean; index_weight: number | null; mcap: number | null;
  mcap_share: number | null; revenue: number | null; net_income: number | null; fy: string | null; metrics: Record<string, Cell>;
  gaps: { key: string; why: string | null }[]; n_ok: number; n_app: number;
}
interface Move { sector: number | null; n: number; median: number | null; ibov: number | null; universe: number | null; vs_ibov: number | null; vs_universe: number | null }
interface Payload {
  universe: string; index: { name: string; date: string | null } | null; sector: { id: string; pt: string; en: string }; sectors: SecItem[];
  groups: { id: string; pt: string; en: string }[]; metrics: Metric[]; companies: Company[]; moves: Record<string, Move>;
  kpis: { companies: number; with_dfp: number; financials: number; with_mcap: number; mcap: number | null; mcap_share_universe: number | null;
          index_weight: number; top3_share: number | null; top3: string[]; hhi: number | null; n_eff: number | null; universe_companies: number };
  gap_count: Record<string, number>; not_covered: Tx[]; method: [string, string]; caveats: [string, string][]; notes: string[];
  vintage: { fundamentals?: { year: number | null; received_max?: string | null }; prices?: string; market_cap?: string | null; members?: string | null; ibov?: string | null };
  partial: boolean; stale: boolean; computed_at: string | null;
}
interface Point { text: string; cites: string[]; unsupported: boolean }
interface Fact { id: string; text: string }
interface Primer {
  summary: Point | null; economics: Point[]; leaders_vs_laggards: Point[]; leverage_valuation: Point[]; questions: Point[];
  cannot_answer: string[]; not_covered: Tx[]; facts: Fact[]; model: string; cost: number | null; at: string; cached: boolean; note: string;
}

const fmtV = (m: { unit: string }, v: number | null | undefined) =>
  v == null ? "—" : m.unit === "pct" ? pct(v, 1) : m.unit === "x" ? `${num(v, 1)}×` : num(v, 2);
const sp = (v: number | null | undefined) => (v == null ? "—" : `${v > 0 ? "+" : ""}${pct(v, 1)}`);
const dir = (v: number | null | undefined) => (v == null || v === 0 ? "" : v > 0 ? "up" : "down");
const tp = (x: Tx) => (settings.lang === "en" ? x.en : x.pt);
// The company table's columns: a short header per metric.
const COLS: [string, [string, string]][] = [
  ["rev_growth", ["Receita a/a", "Rev y/y"]], ["ebit_margin", ["Mg EBIT", "EBIT mgn"]], ["roe", ["ROE", "ROE"]],
  ["nd_ebitda", ["DL/EBITDA", "ND/EBITDA"]], ["pe", ["P/L", "P/E"]], ["dy", ["DY", "DY"]], ["ret_12m", ["12m", "12m"]],
];

register({
  name: "GAIA",
  title: ["Gaia · raio-x do setor", "Gaia · industry primer"],
  ownTab: true,
  tails: [...PRESETS, ...SECTOR_IDS],
  usage: "GAIA [IBOV|IBXL|IBXX|IDIV|SMLL] [setor]",
  examples: ["GAIA", "GAIA IBOV fin", "GAIA SMLL cyc"],
  help: [
    "Gaia (KRNS AI) — raio-x de um setor da bolsa brasileira com os dados do próprio terminal. Escolha um índice (IBOV, IBXL, IBXX, IDIV, SMLL) e um setor B3 da carteira do dia: as empresas com valor de mercado e peso no índice; por métrica — crescimento de receita e lucro, margens bruta, EBIT e líquida, ROE e ROIC, dívida líquida/EBITDA e /PL, P/L, P/VPA, EV/EBITDA, dividend yield, retorno total de 1, 3 e 12 meses, volatilidade e beta — os quartis, a mediana e o agregado do setor contra a mediana do universo, o percentil e a posição de cada empresa, quem lidera e quem fica para trás; concentração (participação das 3 maiores, HHI); como o setor andou contra o Ibovespa; e as lacunas de dados de cada empresa, com o motivo. Fontes: último DFP anual da CVM, lista de ativos da brapi, retorno total com proventos (as camadas que o PLUTO carrega; a 1ª vez leva 1–3 minutos, depois fica em cache). ✦ Primer envia as tabelas como fatos numerados ao modelo, que escreve como o setor ganha dinheiro pelo que os números mostram, o que separa líderes de retardatários, onde estão alavancagem e valuation e que perguntas fazer — cada frase cita os fatos — e lista o que estes dados não cobrem (regulação, cadeia de suprimentos, participação de mercado por produto…). Usa a sua chave Anthropic dentro do teto diário; só dados públicos. Não é recomendação.",
    "Gaia (KRNS AI) — an x-ray of a sector of the Brazilian market from the terminal's own data. Pick an index (IBOV, IBXL, IBXX, IDIV, SMLL) and a B3 sector of its portfolio of the day: the companies with market cap and index weight; per metric — revenue and net income growth, gross, EBIT and net margins, ROE and ROIC, net debt/EBITDA and /equity, P/E, P/B, EV/EBITDA, dividend yield, 1, 3 and 12-month total return, volatility and beta — the sector's quartiles, median and aggregate against the universe's median, each company's percentile and rank, who leads and who lags; concentration (top-3 share, HHI); how the sector moved against the Ibovespa; and each company's data gaps with the reason. Sources: the latest annual CVM DFP, the brapi asset list, total return with proceeds (the layers PLUTO loads; the first time takes 1–3 minutes, cached afterwards). ✦ Primer sends the tables as numbered facts to the model, which writes how the sector makes money as far as the numbers show it, what separates leaders from laggards, where leverage and valuation sit and what to ask next — every sentence citing the facts — and lists what this data cannot cover (regulation, supply chain, market shares by product…). Uses your Anthropic key within the daily ceiling; public data only. Not a recommendation.",
  ],
  async render(v: View) {
    v.subtitle(t("Raio-x do setor", "Industry primer"));
    v.tool.replaceChildren();
    const sig = v.signal;
    const tails = v.ctx.tails.map((x) => x.toLowerCase());
    const uni0 = PRESETS.find((p) => tails.includes(p.toLowerCase())) ?? "IBOV";
    const sec0 = tails.find((x) => !PRESETS.includes(x.toUpperCase())) ?? "";
    const st = {
      list: null as ListPayload | null, d: null as Payload | null, sector: "", sel: null as string | null, sort: "mcap", dir: -1 as 1 | -1,
      ai: {} as Record<string, Primer | { error: string }>, busy: false,
    };

    const universe = el("select", { class: "field", "aria-label": t("Índice", "Index"), onchange: () => { st.sector = ""; loadList(); } },
      ...PRESETS.map((p) => el("option", { value: p, selected: p === uni0 }, p))) as HTMLSelectElement;
    const refresh = el("button", { type: "button", class: "btn sm", title: t("Reconstrói preços, DFP e consenso (1–3 min)", "Rebuilds prices, DFP and consensus (1–3 min)"),
      onclick: () => loadSector(true) }, t("Atualizar", "Refresh")) as HTMLButtonElement;
    const csv = el("button", { type: "button", class: "btn sm", disabled: true, onclick: () => v.exportCsv?.() }, "CSV") as HTMLButtonElement;
    const secList = el("div", { class: "ga-secs" });
    const coldNote = el("div", { class: "adn-note" });
    const main = el("div", { class: "adn-col" });
    let seqL = 0, seqS = 0;

    const loadList = async () => {
      const my = ++seqL;
      fill(secList, skeleton());
      try {
        const d = await api<ListPayload>(`/api/primer?${qs({ universe: universe.value })}`, { signal: sig, timeoutMs: 120_000 });
        if (my !== seqL) return;
        st.list = d;
        const want = st.sector || sec0;
        const hit = d.sectors.find((s) => s.id === want || s.pt.toLowerCase() === want || s.en.toLowerCase() === want);
        st.sector = (hit ?? d.sectors[0])?.id ?? "";
        paintList();
        if (st.sector) loadSector(false);
        else fill(main, el("div", { class: "empty" }, t("A carteira do dia não tem setores.", "The portfolio of the day has no sectors.")));
      } catch (e) {
        if (my !== seqL || (e as any)?.name === "AbortError") return;
        fill(secList, el("div", { class: "err" }, e instanceof Error ? e.message : String(e)));
      }
    };

    const paintList = () => {
      const d = st.list;
      if (!d) return;
      fill(coldNote, d.warm ? t(`Carteira de ${date(d.index.date)}. Dados em cache.`, `Portfolio of ${date(d.index.date)}. Data cached.`)
        : t("A 1ª abertura de um índice monta o universo (preços, DFP da CVM, consenso): 1–3 minutos. Depois fica em cache.",
            "The first opening of an index assembles the universe (prices, CVM DFP, consensus): 1–3 minutes. Cached afterwards."));
      fill(secList, ...d.sectors.map((s) => el("button", {
        type: "button", class: `ga-sec${s.id === st.sector ? " on" : ""}`, "aria-pressed": String(s.id === st.sector),
        onclick: () => { if (s.id !== st.sector) { st.sector = s.id; st.sel = null; paintList(); loadSector(false); } } },
        el("span", { class: "ga-sec-n" }, tp(s)), el("span", { class: "ga-sec-w" }, pct(s.weight, 1)),
        el("small", { class: "m" }, `${s.companies} ${t("empresas", "companies")} · ${s.top.join(", ")}`))));
    };

    const loadSector = async (force: boolean) => {
      const my = ++seqS;
      const sid = st.sector;
      refresh.disabled = true;
      csv.disabled = true;
      fill(main, el("section", { class: "adn-card" }, el("div", { class: "adn-note" },
        st.list?.warm && !force ? t("Calculando o setor…", "Computing the sector…")
          : t("Montando o universo do índice: carteira do dia, preços, DFP da CVM, valor de mercado e consenso. A 1ª vez leva 1–3 minutos; depois fica em cache.",
              "Assembling the index universe: portfolio of the day, prices, CVM DFP, market cap and consensus. The first time takes 1–3 minutes; cached afterwards.")), skeleton()));
      try {
        const d = await api<Payload>(`/api/primer/${encodeURIComponent(sid)}?${qs({ universe: universe.value, refresh: force ? 1 : undefined })}`, { signal: sig, timeoutMs: 600_000 });
        if (my !== seqS) return;
        st.d = d;
        if (st.list) st.list.warm = true;
        if (st.sel && !d.companies.some((c) => c.ticker === st.sel)) st.sel = null;
        paintList();
        paint();
        v.status({ source: `${t("B3 carteira do dia", "B3 portfolio of the day")} · CVM DFP · brapi`, ingested: d.computed_at,
                   badge: d.stale ? "stale" : "fresh", badgeText: d.stale ? t("cache", "cached") : d.partial ? t("parcial", "partial") : t("calculado", "computed") });
      } catch (e) {
        if (my !== seqS || (e as any)?.name === "AbortError") return;
        fill(main, el("section", { class: "adn-card" }, el("div", { class: "err" }, e instanceof Error ? e.message : String(e))));
      } finally {
        if (my === seqS) refresh.disabled = false;
      }
    };

    const kpi = (label: string, val: string, sub = "", cls = "") => el("div", { class: "adn-kpi" }, el("span", {}, label), el("b", { class: cls }, val), sub ? el("small", {}, sub) : null);
    const mOf = (k: string) => st.d!.metrics.find((m) => m.key === k)!;

    const paint = () => {
      const d = st.d!;
      const k = d.kpis;
      const y = d.moves["12m"];
      csv.disabled = false;
      v.setExport(exportData);
      fill(main,
        el("div", { class: "adn-kpis ga-kpis" },
          kpi(t("Empresas", "Companies"), String(k.companies), `${k.with_dfp} ${t("com DFP", "with DFP")}${k.financials ? ` · ${k.financials} ${t("financeiras", "financials")}` : ""}`),
          kpi(t("Valor de mercado", "Market cap"), k.mcap == null ? "—" : `R$ ${big(k.mcap)}`, `${pct(k.mcap_share_universe, 1)} ${t("do universo", "of the universe")}`),
          kpi(t("Peso no índice", "Index weight"), pct(k.index_weight, 1), d.index?.name ?? d.universe),
          kpi(t("Top 3", "Top 3"), pct(k.top3_share, 0), k.top3.join(", ")),
          kpi("HHI", k.hhi == null ? "—" : num(k.hhi, 2), `${t("efetivas", "effective")} ${num(k.n_eff, 1)}`),
          kpi(t("12m vs Ibovespa", "12m vs Ibovespa"), sp(y?.vs_ibov), `${t("setor", "sector")} ${sp(y?.sector)} · Ibov ${sp(y?.ibov)}`, dir(y?.vs_ibov))),
        el("div", { class: "ga-2" }, movesCard(d), aiCard(d)),
        companiesCard(d),
        st.sel ? companyCard(d, d.companies.find((c) => c.ticker === st.sel)!) : null,
        metricsCard(d),
        gapsCard(d),
        methodCard(d));
    };

    const movesCard = (d: Payload) => el("section", { class: "adn-card" },
      el("div", { class: "adn-h" }, el("b", {}, t("Como o setor andou", "How the sector moved")), el("span", {}, t("retorno total", "total return"))),
      el("table", { class: "grid ga-moves" },
        el("thead", {}, el("tr", {}, el("th", {}, ""), ...["1m", "3m", "12m"].map((w) => el("th", { class: "n" }, w)))),
        el("tbody", {},
          ...([[t("Setor (pond. valor)", "Sector (cap-wtd)"), "sector"], [t("Setor (mediana)", "Sector (median)"), "median"], ["Ibovespa", "ibov"],
               [t("Universo (pond.)", "Universe (cap-wtd)"), "universe"], [t("Setor − Ibovespa", "Sector − Ibovespa"), "vs_ibov"],
               [t("Setor − universo", "Sector − universe"), "vs_universe"]] as [string, keyof Move][]).map(([lbl, key]) =>
            el("tr", {}, el("td", { class: "lbl" }, lbl), ...["1m", "3m", "12m"].map((w) => {
              const x = d.moves[w]?.[key] as number | null;
              return el("td", { class: `n ${key.startsWith("vs") ? dir(x) : ""}` }, sp(x));
            }))))),
      el("div", { class: "adn-note" }, t(`Pesos = valor de mercado de hoje. Ibovespa até ${date(d.vintage.ibov)}; preços até ${date(d.vintage.prices)}.`,
                                         `Weights = today's market cap. Ibovespa to ${date(d.vintage.ibov)}; prices to ${date(d.vintage.prices)}.`)));

    const th = (key: string, label: string, n = false, title?: string) => el("th", {
      class: `sortable${n ? " n" : ""}`, title, "aria-sort": st.sort === key ? (st.dir === 1 ? "ascending" : "descending") : null,
      onclick: () => { if (st.sort === key) st.dir = st.dir === 1 ? -1 : 1; else { st.sort = key; st.dir = key === "ticker" ? 1 : -1; } paint(); },
    }, label);
    const sortVal = (c: Company, k: string): number | string | null =>
      k === "ticker" ? c.ticker : k === "mcap" ? c.mcap : k === "index_weight" ? c.index_weight : k === "cov" ? (c.n_app ? c.n_ok / c.n_app : null) : c.metrics[k]?.v ?? null;
    const sorted = (d: Payload) => [...d.companies].sort((a, b) => {
      const x = sortVal(a, st.sort), y = sortVal(b, st.sort);
      if (x == null && y == null) return 0;
      if (x == null) return 1;
      if (y == null) return -1;
      return (typeof x === "string" ? x.localeCompare(y as string) : (x as number) - (y as number)) * st.dir;
    });
    const pick = (tk: string) => { st.sel = st.sel === tk ? null : tk; paint(); };

    const companiesCard = (d: Payload) => el("section", { class: "adn-card" },
      el("div", { class: "adn-h" }, el("b", {}, t("Empresas", "Companies")), el("span", {}, t("clique para o detalhe", "click for the detail")),
        el("span", { class: "adn-fill" }), csv, refresh),
      el("div", { class: "adn-scroll" }, el("table", { class: "grid ga-co" },
        el("thead", {}, el("tr", {}, th("ticker", t("Ativo", "Ticker")), el("th", {}, t("Nome", "Name")),
          th("mcap", t("Valor merc.", "Mkt cap"), true), el("th", { class: "n" }, t("Part.", "Share")), th("index_weight", t("Peso índ.", "Idx wt"), true),
          ...COLS.map(([k, lbl]) => th(k, t(...lbl), true, tp(mOf(k)))), th("cov", t("Dados", "Data"), true, t("métricas disponíveis / aplicáveis", "available / applicable metrics")))),
        el("tbody", {}, ...sorted(d).map((c) => el("tr", {
          class: `pick${c.ticker === st.sel ? " sel" : ""}`, tabindex: "0", "aria-expanded": String(c.ticker === st.sel), onclick: () => pick(c.ticker),
          onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(c.ticker); } } },
          el("td", {}, c.ticker, c.financial ? el("small", { class: "m", title: t("instituição financeira", "financial institution") }, " fin") : null),
          el("td", { class: "lbl ga-name", title: c.name ?? "" }, c.name ?? ""),
          el("td", { class: "n" }, c.mcap == null ? "—" : big(c.mcap)),
          el("td", { class: "n bar-fill l", style: `--fill: ${Math.round((c.mcap_share ?? 0) * 100)}%` }, pct(c.mcap_share, 0)),
          el("td", { class: "n" }, pct(c.index_weight, 2)),
          ...COLS.map(([k]) => cell(mOf(k), c.metrics[k])),
          el("td", { class: `n${c.n_ok < c.n_app ? " m" : ""}`, title: c.gaps.map((g) => tp(mOf(g.key))).join(", ") }, `${c.n_ok}/${c.n_app}`))))))
    );

    /** A metric cell: the value, tinted by the company's position in the sector where a direction exists. */
    const cell = (m: Metric, x: Cell | undefined) => {
      if (!x || x.status === "na") return el("td", { class: "n m", title: t("não se aplica", "not applicable") }, "n/a");
      if (x.v == null) return el("td", { class: "n m", title: x.why ?? "" }, "—");
      const good = m.better && x.pct != null ? (m.better > 0 ? x.pct : 1 - x.pct) : null;
      const cls = good == null ? "" : good >= 0.75 ? "up" : good <= 0.25 ? "down" : "";
      return el("td", { class: `n ${cls}`, title: `${t("posição", "rank")} ${x.rank ?? "—"}/${m.n} · ${t("percentil", "percentile")} ${pct(x.pct, 0)}` }, fmtV(m, x.v));
    };

    /** Dispersion strip: min–max line, p25–p75 box, sector median tick, universe median ring, the company's dot. */
    const strip = (m: Metric, mark?: number | null) => {
      const xs = [m.min, m.max, m.universe_median, mark].filter((x): x is number => x != null && Number.isFinite(x));
      if (m.min == null || m.max == null || !xs.length) return el("div", { class: "ga-strip empty" });
      const lo = Math.min(...xs), hi = Math.max(...xs);
      const X = (x: number) => (hi === lo ? 50 : ((x - lo) / (hi - lo)) * 100);
      return el("div", { class: "ga-strip", title: `min ${fmtV(m, m.min)} · p25 ${fmtV(m, m.p25)} · ${t("mediana", "median")} ${fmtV(m, m.median)} · p75 ${fmtV(m, m.p75)} · max ${fmtV(m, m.max)} · ${t("universo", "universe")} ${fmtV(m, m.universe_median)}` },
        el("i", { class: "ga-range", style: `left: ${X(m.min)}%; width: ${X(m.max) - X(m.min)}%` }),
        m.p25 != null && m.p75 != null ? el("i", { class: "ga-iqr", style: `left: ${X(m.p25)}%; width: ${Math.max(1, X(m.p75) - X(m.p25))}%` }) : null,
        m.median != null ? el("i", { class: "ga-med", style: `left: ${X(m.median)}%` }) : null,
        m.universe_median != null ? el("i", { class: "ga-uni", style: `left: ${X(m.universe_median)}%` }) : null,
        mark != null ? el("i", { class: "ga-dot", style: `left: ${X(mark)}%` }) : null);
    };

    const companyCard = (d: Payload, c: Company) => el("section", { class: "adn-card" },
      el("div", { class: "adn-h" }, el("b", {}, `${c.ticker} · ${c.name ?? ""}`), el("span", {}, c.classes.length > 1 ? c.classes.join(" · ") : ""),
        el("span", { class: "adn-fill" }),
        ...["COMP", "SCORE", "THEMIS"].map((fn) => el("button", { type: "button", class: "btn sm ghost", onclick: () => v.newTab?.({ fn, security: c.ticker, tails: [] }) }, `${fn} ›`)),
        el("button", { type: "button", class: "btn sm ghost", "aria-label": t("Fechar", "Close"), onclick: () => pick(c.ticker) }, "×")),
      el("div", { class: "adn-note" }, `${t("Valor de mercado", "Market cap")} ${c.mcap == null ? "—" : `R$ ${big(c.mcap)}`} · ${t("receita", "revenue")} ${c.revenue == null ? "—" : `R$ ${big(c.revenue)}`} · ${t("lucro", "net income")} ${c.net_income == null ? "—" : `R$ ${big(c.net_income)}`} · ${t("exercício", "fiscal year")} ${date(c.fy)}`),
      el("div", { class: "adn-scroll" }, el("table", { class: "grid ga-met" },
        el("thead", {}, el("tr", {}, el("th", {}, t("Métrica", "Metric")), el("th", { class: "n" }, t("Valor", "Value")), el("th", { class: "n" }, t("Posição", "Rank")),
          el("th", { class: "ga-stripcol" }, t("No setor (● empresa)", "In the sector (● company)")), el("th", {}, t("Data", "Date")), el("th", {}, t("Fonte / motivo", "Source / reason")))),
        el("tbody", {}, ...d.groups.flatMap((g) => [
          el("tr", { class: "ga-grp" }, el("td", { colspan: "6" }, tp(g))),
          ...d.metrics.filter((m) => m.group === g.id).map((m) => {
            const x = c.metrics[m.key];
            const na = x.status === "na";
            return el("tr", {},
              el("td", { class: "lbl" }, tp(m), m.better < 0 ? el("small", { class: "m", title: t("menor é melhor", "lower is better") }, " ↓") : null),
              el("td", { class: `n${x.v == null ? " m" : ""}` }, na ? "n/a" : fmtV(m, x.v)),
              el("td", { class: "n" }, x.rank == null ? "—" : `${x.rank}/${m.n}`),
              el("td", { class: "ga-stripcol" }, na ? null : strip(m, x.v)),
              el("td", { class: "lbl" }, x.v == null ? "" : date(x.date)),
              el("td", { class: `lbl ga-src${x.v == null ? " m" : ""}`, title: x.src ?? x.why ?? "" }, na ? t("não se aplica", "not applicable") : x.v == null ? (x.why ?? "—") : (x.src ?? "")));
          })])))));

    const metricsCard = (d: Payload) => el("section", { class: "adn-card" },
      el("div", { class: "adn-h" }, el("b", {}, t("Métricas do setor", "Sector metrics")), el("span", {}, t("quartis, agregado, universo, líder e lanterna", "quartiles, aggregate, universe, leader and laggard"))),
      el("div", { class: "adn-scroll" }, el("table", { class: "grid ga-met" },
        el("thead", {}, el("tr", {}, el("th", {}, t("Métrica", "Metric")), el("th", { class: "n" }, "n"), el("th", { class: "n" }, "p25"), el("th", { class: "n" }, t("Mediana", "Median")),
          el("th", { class: "n" }, "p75"), el("th", { class: "n", title: t("razão das somas ou média pond. por valor de mercado", "ratio of sums or cap-weighted mean") }, t("Agregado", "Aggregate")),
          el("th", { class: "n" }, t("Universo", "Universe")), el("th", { class: "ga-stripcol" }, t("Dispersão", "Dispersion")),
          el("th", {}, t("Líder / maior", "Leader / highest")), el("th", {}, t("Lanterna / menor", "Laggard / lowest")))),
        el("tbody", {}, ...d.groups.flatMap((g) => [
          el("tr", { class: "ga-grp" }, el("td", { colspan: "10" }, tp(g))),
          ...d.metrics.filter((m) => m.group === g.id).map((m) => el("tr", {},
            el("td", { class: "lbl" }, tp(m), m.better < 0 ? el("small", { class: "m" }, " ↓") : null),
            el("td", { class: `n${m.n < m.of ? " m" : ""}`, title: t(`${m.n} de ${m.of} aplicáveis`, `${m.n} of ${m.of} applicable`) }, m.of ? `${m.n}/${m.of}` : "n/a"),
            el("td", { class: "n" }, fmtV(m, m.p25)), el("td", { class: "n ga-b" }, fmtV(m, m.median)), el("td", { class: "n" }, fmtV(m, m.p75)),
            el("td", { class: "n", title: m.aggregate_basis ? `${m.aggregate_basis === "pooled" ? t("razão das somas", "ratio of sums") : t("pond. valor de mercado", "cap-weighted")} · n=${m.aggregate_n}` : "" }, fmtV(m, m.aggregate)),
            el("td", { class: `n ${m.median != null && m.universe_median != null && m.better ? dir((m.median - m.universe_median) * m.better) : ""}` }, fmtV(m, m.universe_median)),
            el("td", { class: "ga-stripcol" }, strip(m)),
            el("td", {}, m.leader ? `${m.leader.ticker} ${fmtV(m, m.leader.v)}` : "—"),
            el("td", {}, m.laggard ? `${m.laggard.ticker} ${fmtV(m, m.laggard.v)}` : "—")))])))),
      el("div", { class: "adn-note" }, t("Na faixa: linha = mínimo a máximo, caixa = p25 a p75, traço = mediana do setor, anel = mediana do universo. Sem direção (P/L, P/VPA, EV/EBITDA, beta): líder = maior valor.",
                                         "In the strip: line = minimum to maximum, box = p25 to p75, tick = sector median, ring = universe median. No direction (P/E, P/B, EV/EBITDA, beta): leader = highest value.")));

    const gapsCard = (d: Payload) => {
      const withGaps = d.companies.filter((c) => c.gaps.length);
      return el("section", { class: "adn-card" },
        el("div", { class: "adn-h" }, el("b", {}, t("Lacunas de dados", "Data gaps")), el("span", { class: "adn-fill" }), el("span", {}, `${withGaps.length}/${d.companies.length}`)),
        withGaps.length ? el("ul", { class: "ga-gaps" }, ...withGaps.map((c) => el("li", {}, el("b", {}, c.ticker), " ",
          ...c.gaps.map((g, i) => el("span", { title: g.why ?? "" }, `${i ? ", " : ""}${tp(mOf(g.key))}`)))))
          : el("div", { class: "adn-note" }, t("Nenhuma lacuna: toda métrica aplicável tem valor.", "No gap: every applicable metric has a value.")));
    };

    const methodCard = (d: Payload) => el("section", { class: "adn-card" },
      el("div", { class: "adn-h" }, el("b", {}, t("Método e cuidados", "Method and caveats"))),
      el("div", { class: "adn-note" }, t(d.method[0], d.method[1])),
      el("ul", { class: "adn-caveats" }, ...d.caveats.map((c) => el("li", {}, t(c[0], c[1]))), ...d.notes.map((n) => el("li", {}, n))),
      el("div", { class: "adn-note" }, `${t("calculado", "computed")} ${dateTime(d.computed_at)} · DFP ${d.vintage.fundamentals?.year ?? "—"} · ${t("valor de mercado", "market cap")} ${date(d.vintage.market_cap)} · ${t("carteira de", "portfolio of")} ${date(d.vintage.members)}`));

    // ---------------------------------------------------------------- AI primer
    const aiKey = () => `${st.d?.universe}:${st.d?.sector.id}:${st.d?.computed_at}:${settings.lang}`;
    const runAi = async () => {
      if (st.busy || !st.d) return;
      const key = aiKey(), d0 = st.d;
      st.busy = true;
      delete st.ai[key];
      paint();
      try {
        const r = await post<any>("/api/primer/ai", { universe: d0.universe, sector: d0.sector.id, lang: settings.lang === "en" ? "en" : "pt" }, {}, { signal: sig, timeoutMs: 240_000 });
        st.ai[key] = r.disabled ? { error: r.disabled } : r;
      } catch (e) {
        if ((e as any)?.name === "AbortError") return;
        st.ai[key] = { error: e instanceof Error ? e.message : String(e) };
      } finally {
        st.busy = false;
      }
      if (!sig.aborted && st.d === d0) paint();
    };
    const cite = (id: string, facts: Fact[]) => el("span", { class: "ga-cite", title: facts.find((f) => f.id === id)?.text ?? "" }, id);
    const pt = (p: Point, facts: Fact[]) => el("li", {}, el("span", {}, p.text), " ",
      ...(p.unsupported ? [el("span", { class: "badge stale", title: t("o modelo não citou um fato válido", "the model cited no valid fact") }, t("sem fonte", "unsupported"))]
        : p.cites.map((c) => cite(c, facts))));
    const section = (title: string, pts: Point[], facts: Fact[]) => pts.length
      ? el("div", {}, el("div", { class: "adn-sub" }, title), el("ul", { class: "ga-pts" }, ...pts.map((p) => pt(p, facts)))) : null;

    const aiCard = (d: Payload) => {
      const r = st.ai[aiKey()];
      const btn = el("button", { type: "button", class: "btn sm ai", disabled: st.busy, onclick: () => runAi() },
        st.busy ? t("✦ escrevendo…", "✦ writing…") : r && !("error" in r) ? t("✦ De novo", "✦ Again") : t("✦ Primer", "✦ Primer"));
      const head = el("div", { class: "adn-h" }, el("b", {}, t("Primer por IA", "AI primer")), el("span", {}, tp(d.sector)), el("span", { class: "adn-fill" }), btn);
      const notCovered = el("div", {}, el("div", { class: "adn-sub" }, t("O que estes dados não cobrem", "What this data cannot cover")),
        el("ul", { class: "adn-caveats" }, ...d.not_covered.map((x) => el("li", {}, tp(x))),
          ...(r && !("error" in r) ? r.cannot_answer.map((x) => el("li", {}, x)) : [])));
      if (st.busy) return el("section", { class: "adn-card" }, head, skeleton(), notCovered);
      if (!r) return el("section", { class: "adn-card" }, head,
        el("div", { class: "adn-note" }, t("Envia as tabelas desta página, como fatos numerados, ao modelo (sua chave, dentro do teto diário; só dados públicos). Cada frase do primer cita os fatos. Nada é enviado antes do clique.",
                                           "Sends this page's tables, as numbered facts, to the model (your key, within the daily ceiling; public data only). Every sentence of the primer cites the facts. Nothing is sent before the click.")),
        notCovered);
      if ("error" in r) return el("section", { class: "adn-card" }, head, el("div", { class: "adn-err" }, r.error), notCovered);
      return el("section", { class: "adn-card" }, head,
        r.summary ? el("p", { class: "ga-sum" }, r.summary.text, " ", ...r.summary.cites.map((c) => cite(c, r.facts))) : null,
        section(t("Como o setor ganha dinheiro (pelos números)", "How the sector makes money (by the numbers)"), r.economics, r.facts),
        section(t("Líderes × lanternas", "Leaders vs laggards"), r.leaders_vs_laggards, r.facts),
        section(t("Alavancagem e valuation", "Leverage and valuation"), r.leverage_valuation, r.facts),
        section(t("Perguntas para fazer", "Questions to ask"), r.questions, r.facts),
        notCovered,
        el("details", { class: "ga-facts" }, el("summary", {}, t(`Fatos enviados (${r.facts.length})`, `Facts sent (${r.facts.length})`)),
          el("ul", {}, ...r.facts.map((f) => el("li", {}, el("span", { class: "ga-cite" }, f.id), " ", f.text)))),
        el("div", { class: "adn-note" }, `${dateTime(r.at)} · ${r.model}${r.cost != null ? ` · US$ ${num(r.cost, 3)}` : ""}${r.cached ? t(" · cache", " · cached") : ""} · ${r.note}`));
    };

    const exportData = (): ExportData => {
      const d = st.d!;
      return {
        name: `GAIA_${d.universe}_${d.sector.id}`,
        header: ["ticker", "name", "mcap", "mcap_share", "index_weight", ...d.metrics.map((m) => m.key), ...d.metrics.map((m) => `${m.key}_pct`)],
        rows: sorted(d).map((c) => [c.ticker, c.name, c.mcap, c.mcap_share, c.index_weight, ...d.metrics.map((m) => c.metrics[m.key]?.v ?? null),
          ...d.metrics.map((m) => c.metrics[m.key]?.pct ?? null)]),
      };
    };

    v.body.replaceChildren(el("div", { class: "adn" },
      addonTop("Gaia", ["raio-x de um setor com os dados do terminal", "an x-ray of a sector from the terminal's own data"], familyNav("GAIA", v)),
      el("div", { class: "adn-body ga-body" },
        el("div", { class: "adn-col" },
          el("section", { class: "adn-card" },
            el("div", { class: "adn-h" }, el("b", {}, t("Setor", "Sector"))),
            el("label", {}, el("span", { class: "adn-lbl" }, t("Índice B3 (carteira do dia)", "B3 index (portfolio of the day)")), universe),
            coldNote, secList)),
        main)));
    loadList();
  },
});
