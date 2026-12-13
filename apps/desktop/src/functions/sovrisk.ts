// RATC / RATT (worker: sovratings.py) and SRSK / WCDM (worker: sovrisk.py): rating actions and year-end transitions from
// ESMA's European Rating Platform; sovereign risk and sovereign CDS from the DTCC public trade tape, with the rating,
// the debt ratios and the bond spread where no CDS traded. docs/sovratings.md, docs/sovrisk.md.
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { card, lineChart, note } from "./altdata";
import { actionCols } from "./esmaview";
import { bp, calc, errorsNote, n, pc, pick, signCls, source, tabs, tr } from "./ratesxkit";
import { seg } from "./macrokit";

const root = (v: View) => { const r = el("div", { class: "alt-root" }); v.body.replaceChildren(r); return r; };
const get = async (v: View, path: string, what: string) => { loading(v, what); return api(path, { signal: v.signal, timeoutMs: 180_000 }); };
const status = (v: View, label: string, code: string, d: any, ttl: number) => v.status({ source: label, ...sourceBadge(code, d.ingested_at ?? d.fetched_at, ttl, !!d.stale) });
const spreadCls = (x: number | null | undefined) => el("span", { class: signCls(x == null ? x : -x) }, bp(x, 0));

/** Where a country's spread comes from: traded CDS, Damodaran's CDS snapshot, or the bond spread to the US. */
const basisName = (x: string | null) => (x === "DTCC" ? t("CDS negociado (DTCC)", "traded CDS (DTCC)") : x === "Damodaran CDS" ? t("CDS (Damodaran, anual)", "CDS (Damodaran, yearly)") : x === "bond" ? t("título vs EUA", "bond vs US") : "—");

const DAYS = ["30", "90", "180", "365"] as const;

register({
  name: "RATC",
  title: ["Mudanças de rating", "Rating changes"],
  usage: "RATC [30|90|180|365] [ALL]",
  tails: [...DAYS, "ALL"],
  examples: ["RATC", "RATC 365", "RATC ALL"],
  help: [
    "Ações de rating (elevações, rebaixamentos, defaults e, para soberanos, novos e perspectivas) da plataforma de ratings da ESMA. Por padrão, só soberanos (90 dias); ALL inclui empresas e bancos. Clique num soberano para o histórico (CRPR).",
    "Rating actions (upgrades, downgrades, defaults and, for sovereigns, new ratings and outlooks) from ESMA's European Rating Platform. Sovereigns only by default (90 days); ALL adds companies and banks. Click a sovereign for its history (CRPR).",
  ],
  async render(v) {
    const days = pick(v.ctx.tails, DAYS, "90");
    const set = v.ctx.tails.some((x) => x.toUpperCase() === "ALL") ? "all" : "sovereign";
    const tail = (d: string, s: string) => (s === "all" ? [d, "ALL"] : [d]);
    v.tool.replaceChildren(seg(DAYS.map((d) => ({ label: `${d}d`, on: d === days, run: () => v.retail(tail(d, set)) }))),
      seg([{ label: t("Soberanos", "Sovereigns"), on: set === "sovereign", run: () => v.retail([days]) },
        { label: t("Todos", "All"), on: set === "all", run: () => v.retail([days, "ALL"]) }]));
    let d: any;
    try { d = await get(v, `/api/ratingchanges?${qs({ days, set })}`, "ESMA"); } catch (e) { return showError(v, e); }
    const cols: Col<any>[] = [{ key: "country", label: t("País", "Country"), fmt: (x) => x ?? "—" }, ...actionCols(true),
      { key: "detail", label: t("Detalhe", "Detail"), fmt: (x) => x || "" }];
    const box = root(v);
    box.replaceChildren(card(t(`Ações de rating nos últimos ${days} dias`, `Rating actions in the last ${days} days`),
      table(d.rows, cols, { onRow: (r) => { if (r.kind === "sovereign" && r.country) v.run(`CRPR ${r.country}`); } }),
      d.truncated ? note(t("A lista foi cortada: há mais ações no período.", "The list is cut: there are more actions in the window."), "rx-err") : null,
      source(d)));
    v.setExport(() => tableExport("rating_changes", d.rows, cols));
    status(v, "ESMA", "RATC", d, 1440);
  },
});

const AGENCIES = [["SP", "S&P", "S&P"], ["MOODYS", "Moody's", "Moody's"], ["FITCH", "Fitch", "Fitch"]] as const;

register({
  name: "RATT",
  title: ["Transições de rating soberano", "Sovereign rating transitions"],
  usage: "RATT [SP|MOODYS|FITCH]",
  tails: AGENCIES.map((a) => a[0]),
  examples: ["RATT", "RATT MOODYS"],
  help: [
    "Tendência dos ratings soberanos por agência: elevações e rebaixamentos por ano e a matriz de transição (posição no fim de um ano contra o fim do seguinte), calculada dos ratings de longo prazo em moeda estrangeira da plataforma da ESMA desde 2015. Não é o estudo de inadimplência da agência.",
    "Sovereign rating trends by agency: upgrades and downgrades per year and the transition matrix (position at one year end against the next), computed from the long-term foreign-currency ratings on ESMA's platform since 2015. Not the agency's own default study.",
  ],
  async render(v) {
    const agency = pick(v.ctx.tails, ["SP", "MOODYS", "FITCH"] as const, "SP");
    v.tool.replaceChildren(tabs(AGENCIES, agency, (x) => v.retail([x])));
    let d: any;
    try { d = await get(v, `/api/ratingtrends?agency=${agency}`, "ESMA"); } catch (e) { return showError(v, e); }
    const years = [...d.years].reverse();
    const ycols: Col<any>[] = [
      { key: "year", label: t("Ano", "Year") },
      { key: "up", label: t("Elevações", "Upgrades"), num: true, fmt: (x) => el("span", { class: x ? "rx-up" : "" }, String(x)) },
      { key: "down", label: t("Rebaixamentos", "Downgrades"), num: true, fmt: (x) => el("span", { class: x ? "rx-down" : "" }, String(x)) },
      { key: "ratio", label: t("Elev./rebaix.", "Up/down"), num: true, fmt: (_x, r) => (r.down ? calc(n(r.up / r.down, 2)) : "—"), raw: (r) => (r.down ? r.up / r.down : null) },
    ];
    const buckets = d.buckets as string[];
    const mrows = (d.matrix as any[]).map((m) => ({ from: m.from, n: m.n, ...Object.fromEntries(buckets.map((b) => [b, m.to[b] ?? null])) }));
    const mcols: Col<any>[] = [{ key: "from", label: t("De \\ para", "From \\ to") }, { key: "n", label: t("Obs.", "Obs."), num: true },
      ...buckets.map((b): Col<any> => ({ key: b, label: b, num: true, fmt: (x, r) => (x == null ? "" : el("span", { class: b === r.from ? "rx-calc" : "" }, pc(x, 1))) }))];
    const box = root(v);
    box.replaceChildren(
      card(t("Ações por ano", "Actions per year"), table(years, ycols), source(d)),
      card(t("Matriz de transição de um ano (%, calculada)", "One-year transition matrix (%, computed)"), table(mrows, mcols, { sortable: false }),
        note(tr([d.note_pt, d.note_en]))));
    v.setExport(() => tableExport(`ratt_${agency}`, mrows, mcols));
    status(v, "ESMA", "RATT", d, 1440);
  },
});

register({
  name: "SRSK",
  title: ["Risco soberano", "Sovereign risk"],
  usage: "SRSK [ALL|EM|DM]",
  tails: ["ALL", "EM", "DM", "E"],
  aliases: ["CSDR"],
  examples: ["SRSK", "SRSK EM"],
  help: [
    "Risco soberano por país: spread (CDS negociado, do registro público de negócios da DTCC; sem negócios, o CDS do Damodaran ou o spread do título contra os EUA, com a base indicada), rating, spread de default do rating, probabilidade de default implícita em 5 anos, dívida, resultado fiscal, conta corrente e inflação (FMI WEO) e uma nota composta calculada. Clique num país para o CDS dele (WCDM).",
    "Sovereign risk by country: spread (traded CDS from DTCC's public trade tape; with no trade, Damodaran's CDS or the bond spread to the US, with the basis shown), rating, the rating's default spread, 5-year implied default probability, debt, fiscal balance, current account and inflation (IMF WEO) and a computed composite score. Click a country for its CDS (WCDM).",
  ],
  async render(v) {
    const word = pick(v.ctx.tails, ["ALL", "EM", "DM", "E"] as const, "ALL");
    const which = word === "E" ? "EM" : word;
    v.tool.replaceChildren(tabs([["ALL", "Todos", "All"], ["EM", "Emergentes", "Emerging"], ["DM", "Desenvolvidos", "Developed"]] as const satisfies readonly (readonly ["ALL" | "EM" | "DM", string, string])[], which, (x) => v.retail([x])));
    let d: any;
    try { d = await get(v, `/api/sovrisk?set=${which.toLowerCase()}`, "DTCC · FMI · Damodaran"); } catch (e) { return showError(v, e); }
    const cols: Col<any>[] = [
      { key: "name", label: t("País", "Country"), fmt: (x) => tr(x), raw: (r) => tr(r.name) },
      { key: "spread_bp", label: "Spread (bp)", num: true, fmt: (x) => n(x, 0) },
      { key: "basis", label: t("Base", "Basis"), fmt: basisName },
      { key: "bond_vs_us_bp", label: t("Título vs EUA (bp)", "Bond vs US (bp)"), num: true, fmt: (x) => calc(bp(x, 0)) },
      { key: "rating", label: "Rating", fmt: (x) => x ?? "—" },
      { key: "default_spread_bp", label: t("Spread do rating (bp)", "Rating spread (bp)"), num: true, fmt: (x) => n(x, 0) },
      { key: "pd5", label: t("PD 5a (spread)", "5y PD (spread)"), num: true, fmt: (x) => calc(pc(x, 1)) },
      { key: "pd5_rating", label: t("PD 5a (rating)", "5y PD (rating)"), num: true, fmt: (x) => calc(pc(x, 1)) },
      { key: "debt_gdp", label: t("Dívida/PIB", "Debt/GDP"), num: true, fmt: (x) => (x == null ? "—" : `${n(x, 1)}%`) },
      { key: "fiscal_balance", label: t("Resultado fiscal", "Fiscal balance"), num: true, fmt: (x) => pc(x, 1) },
      { key: "current_account", label: t("Conta corrente", "Current account"), num: true, fmt: (x) => pc(x, 1) },
      { key: "inflation", label: t("Inflação", "Inflation"), num: true, fmt: (x) => pc(x, 1) },
      { key: "score", label: t("Risco", "Risk"), num: true, fmt: (x) => calc(n(x, 0)), headTitle: t("0 a 100: posição do país nas medidas acima (maior = mais risco)", "0 to 100: the country's rank on the measures above (higher = riskier)") },
    ];
    const box = root(v);
    box.replaceChildren(card(t(`Risco soberano (${d.year})`, `Sovereign risk (${d.year})`),
      table(d.rows, cols, { onRow: (r) => v.run(`WCDM ${r.code}`) }),
      note(t("PD = probabilidade de default em 5 anos implícita no spread (perda de 60% em desenvolvidos, 75% em emergentes). Itálico = calculado.",
        "PD = 5-year default probability implied by the spread (60% loss in developed, 75% in emerging markets). Italics = computed.")),
      errorsNote(d.errors), source(d)));
    v.setExport(() => tableExport("sovereign_risk", d.rows, cols));
    status(v, "DTCC · IMF · Damodaran", "SRSK", d, 1440);
  },
});

async function cdsHistory(v: View, iso: string) {
  let d: any;
  try { d = await get(v, `/api/sovcds/history?${qs({ country: iso })}`, "DTCC"); } catch (e) { return showError(v, e); }
  v.subtitle(tr(d.name));
  const s = d.series as { day: string; spread_bp: number | null; trades: number; notional: number }[];
  const chart = lineChart(v, 240, [{ name: `${tr(d.name)} CDS 5a (bp)`, color: "var(--series-2)", dates: s.map((p) => p.day), values: s.map((p) => p.spread_bp) }], (x) => n(x, 0));
  const cols: Col<any>[] = [
    { key: "day", label: t("Data", "Date"), fmt: (x) => date(x) },
    { key: "years", label: t("Prazo (anos)", "Tenor (years)"), num: true, fmt: (x) => n(x, 1) },
    { key: "notional", label: t("Nocional", "Notional"), num: true, fmt: (x, r) => `${big(x)}${r.capped ? "+" : ""}` },
    { key: "ccy", label: t("Moeda", "Currency") },
    { key: "coupon_bp", label: t("Cupom (bp)", "Coupon (bp)"), num: true, fmt: (x) => n(x, 0) },
    { key: "upfront_pct", label: "Upfront %", num: true, fmt: (x) => n(x, 3) },
    { key: "spread_bp", label: t("Spread implícito (bp)", "Implied spread (bp)"), num: true, fmt: (x) => calc(n(x, 0)) },
  ];
  const box = root(v);
  box.replaceChildren(card(t(`CDS de ${tr(d.name)}: spread diário (calculado)`, `${tr(d.name)} CDS: daily spread (computed)`), chart.wrap,
    note(t(`Spread calculado de cada negócio (cupom mais upfront, recuperação ${Math.round(d.recovery * 100)}%); "+" = nocional limitado pelo regulador.`,
      `Spread computed from each trade (coupon plus upfront, ${Math.round(d.recovery * 100)}% recovery); "+" = notional capped by the regulator.`)),
    errorsNote(d.errors), source(d)), card(t("Negócios", "Trades"), table(d.trades, cols)));
  requestAnimationFrame(() => chart.draw());
  v.setExport(() => tableExport(`cds_${iso}`, d.trades, cols));
  status(v, "DTCC", "WCDM", d, 1440);
}

register({
  name: "WCDM",
  title: ["CDS soberanos no mundo", "World sovereign CDS"],
  usage: "WCDM [E] | WCDM <BR|TR|…>",
  tails: ["E", "EM"],
  examples: ["WCDM", "WCDM E", "WCDM BR"],
  help: [
    "CDS soberanos negociados nos últimos 10 dias úteis, do registro público de operações de swap da DTCC (dados dos EUA): spread calculado de cada país, variação, negócios, nocional e probabilidade de default implícita. WCDM E mostra só emergentes; WCDM BR, o histórico de um país. Sem negócio não há número: veja SRSK para rating e spread do título.",
    "Sovereign CDS traded in the last 10 business days, from DTCC's public swap trade repository (US reporting): each country's computed spread, change, trades, notional and implied default probability. WCDM E shows emerging markets only; WCDM BR one country's history. With no trade there is no figure: see SRSK for rating and bond spread.",
  ],
  async render(v) {
    const words = v.ctx.tails.map((x) => x.toUpperCase());
    const em = words.includes("E") || words.includes("EM");
    const iso = words.find((x) => /^[A-Z]{2}$/.test(x) && x !== "EM");
    v.tool.replaceChildren(seg([{ label: t("Todos", "All"), on: !em && !iso, run: () => v.retail([]) }, { label: t("Emergentes", "Emerging"), on: em, run: () => v.retail(["E"]) }]),
      el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run("SRSK") }, "SRSK"));
    if (iso) return cdsHistory(v, iso);
    let d: any;
    try { d = await get(v, "/api/sovcds", "DTCC"); } catch (e) { return showError(v, e); }
    const rows = (d.rows as any[]).filter((r) => !em || r.em);
    const cols: Col<any>[] = [
      { key: "name", label: t("País", "Country"), fmt: (x) => tr(x), raw: (r) => tr(r.name) },
      { key: "spread_bp", label: "Spread (bp)", num: true, fmt: (x) => calc(n(x, 0)) },
      { key: "chg_bp", label: t("Δ no período (bp)", "Δ in window (bp)"), num: true, fmt: spreadCls },
      { key: "date", label: t("Último negócio", "Last trade"), fmt: (x) => (x ? date(x) : "—") },
      { key: "trades", label: t("Negócios", "Trades"), num: true },
      { key: "notional", label: t("Nocional", "Notional"), num: true, fmt: (x, r) => `${big(x)}${r.capped ? "+" : ""}` },
      { key: "pd5", label: t("PD 5a", "5y PD"), num: true, fmt: (x) => calc(pc(x, 1)) },
      { key: "rating", label: "Rating", fmt: (x) => x ?? "—" },
      { key: "cds_damodaran_bp", label: t("CDS Damodaran (bp)", "Damodaran CDS (bp)"), num: true, fmt: (x) => n(x, 0) },
    ];
    const box = root(v);
    fill(box, card(t(`CDS soberanos · ${date(d.from)} a ${date(d.to)}`, `Sovereign CDS · ${date(d.from)} to ${date(d.to)}`),
      table(rows, cols, { onRow: (r) => v.retail([r.code]) }),
      d.unmatched ? note(t(`${d.unmatched} negócios sem país reconhecido ficaram de fora.`, `${d.unmatched} trades with no recognised country were left out.`)) : null,
      errorsNote(d.errors), source(d)));
    v.setExport(() => tableExport("sovereign_cds", rows, cols));
    status(v, "DTCC", "WCDM", d, 1440);
  },
});
