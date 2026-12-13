// US municipal credit and supply (worker: muni.py).
//   STGO        state general-obligation ratings from S&P, Moody's and Fitch with a composite, splits and the S&P spread
//   CDRA        dated rating actions (agency headlines, Fitch's last action by state, California reserve draws / defaults)
//   SPLY        municipal debt outstanding, net issuance and who holds it (Fed Z.1, table L.212)
//   MNPL        new-issue calendar: California (CDIAC, proposed and sold) plus advisors' and Philadelphia's calendars
//   SMUN        bond search: California, Texas, New York authorities and muni ETF holdings (with CUSIP where published)
//   PICK        bonds offered now by one dealer (FMSbonds' public list), filtered by state, text, yield and maturity
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import type { View } from "../types";
import { el, fill, table, tableExport, type Col } from "../ui";
import { card, kpi, lineChart, PALETTE } from "./altdata";
import { comp, notesOf, pair, signed } from "./bondkit";
import { catChart } from "./catchart";
import { source } from "./ratesxkit";

type Row = Record<string, any>;

/** Loading line, fetch, paint and footer state of one muni route. */
async function load(v: View, out: HTMLElement, path: string, paint: (r: any) => void, timeoutMs = 90_000) {
  fill(out, el("div", { class: "skeleton" }, el("div"), el("div")));
  try {
    const r: any = await api(path, { signal: v.signal, timeoutMs });
    if (v.signal.aborted) return;
    paint(r);
    v.status({ source: r.source, ingested: r.ingested_at ?? null, badge: r.fixture ? "fixture" : r.stale ? "stale" : "fresh" });
  } catch (e) {
    if (!v.signal.aborted) fill(out, el("div", { class: "alt-note rx-err" }, String((e as Error).message ?? e)));
  }
}

const searchBox = (value: string, placeholder: string, run: (q: string) => void) => {
  const box = el("input", { class: "field", type: "search", value, placeholder, style: { width: "220px" } }) as HTMLInputElement;
  box.addEventListener("keydown", (e) => { if ((e as KeyboardEvent).key === "Enter") run(box.value.trim()); });
  return box;
};
const link = (label: string, href: string | null | undefined) =>
  (href ? el("a", { href, target: "_blank", rel: "noreferrer noopener" }, label) : label);
const money = (x: number | null | undefined) => (x == null ? "—" : num(x / 1e6, 1));
const moneyCol = (key: string, label: [string, string]): Col<Row> => ({ key, label: `${t(...label)} (US$ ${t("mi", "M")})`, num: true, fmt: money });
const errorsOf = (r: any) => (r.errors ?? []).map((e: string) => el("div", { class: "alt-note rx-err" }, e));
const block = (title: string, rows: Row[], cols: Col<Row>[], empty: string) =>
  card(`${title} (${rows.length})`, rows.length ? el("div", { class: "bk-tbl tall" }, table(rows, cols, {})) : el("div", { class: "alt-note" }, empty));

// ------------------------------------------------------------------ STGO

async function renderRatings(v: View) {
  let q = "";
  const out = el("div", { class: "alt-root" });
  v.body.replaceChildren(out);
  const draw = () => {
    v.tool.replaceChildren(searchBox(q, t("estado", "state"), (x) => { q = x; void draw(); }));
    return load(v, out, `/api/muni/ratings?${qs({ q: q || undefined })}`, (r) => {
      const cols: Col<any>[] = [
        { key: "rank", label: "#", num: true },
        { key: "state", label: t("Estado", "State") },
        { key: "sp", label: "S&P" },
        { key: "moodys", label: "Moody's" },
        { key: "fitch", label: "Fitch" },
        { key: "fitch_date", label: t("Data Fitch", "Fitch date"), fmt: (x) => date(x) },
        { key: "composite", label: t("Composto (degraus)", "Composite (notches)"), num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 2), t("média de degraus abaixo de AAA", "mean notches below AAA"))) },
        { key: "composite_label", label: t("Equivalente", "Equivalent"), fmt: (x) => (x ? comp(x) : "—") },
        { key: "split", label: "Split", fmt: (x) => (x ? el("span", { class: "rx-down", title: t("agências divergem em 2+ degraus", "agencies differ by 2+ notches") }, "≥2") : "") },
      ];
      const aaa = r.aaa_all ?? [];
      const dist = r.sp_distribution ?? [];
      const rated = r.rows.filter((x: any) => x.composite != null);
      const kp = el("div", { class: "alt-kpis" },
        kpi(t("Estados", "States"), num(r.count, 0)),
        kpi(t("AAA em todas", "AAA at all"), num(aaa.length, 0), aaa.slice(0, 6).join(", ") + (aaa.length > 6 ? "…" : "")),
        kpi(t("Ratings divergentes", "Split ratings"), num(r.rows.filter((x: any) => x.split).length, 0), t("2+ degraus", "2+ notches")),
        kpi(t("Pior composto", "Lowest composite"), rated.slice(-1)[0]?.state ?? "—", rated.slice(-1)[0]?.composite_label ?? ""));
      const chart = dist.length ? catChart(dist.map((d: any) => d.rating), [{ name: t("Estados por rating S&P", "States by S&P rating"), color: PALETTE[0],
        kind: "bar", values: dist.map((d: any) => d.states) }], (x) => num(x, 0), { height: 180 }) : null;
      fill(out, kp, card(t("Ratings de obrigação geral", "General-obligation ratings"), el("div", { class: "bk-tbl tall" }, table(r.rows, cols, {}))),
        chart ? card(t("Distribuição S&P", "S&P distribution"), chart) : null, source(r), ...notesOf(r.notes));
      v.setExport(() => tableExport("muni_ratings", r.rows, cols));
    }, 60_000);
  };
  await draw();
}

// ------------------------------------------------------------------ CDRA

const ACTION_NAMES: Record<string, [string, string]> = { upgrade: ["elevação", "upgrade"], downgrade: ["rebaixamento", "downgrade"],
  outlook: ["perspectiva", "outlook"], watch: ["observação", "watch"], affirm: ["afirmação", "affirmation"], assign: ["atribuição", "new rating"] };

async function renderActions(v: View) {
  let q = v.ctx.tails.join(" ").trim();
  const out = el("div", { class: "alt-root" });
  const changes = el("div", { class: "alt-root" });
  v.body.replaceChildren(out, changes);
  const draw = () => {
    v.tool.replaceChildren(searchBox(q, t("emissor, cidade ou estado", "issuer, city or state"), (x) => { q = x; void draw(); }));
    void drawChanges(v, changes, q);
    return load(v, out, `/api/muni/actions?${qs({ q: q || undefined })}`, (r) => {
      const heads: Col<Row>[] = [
        { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
        { key: "agencies", label: t("Agência", "Agency"), fmt: (x: string[]) => comp(x.join(", "), t("lido do título", "read from the title")), raw: (x) => x.agencies.join(", ") },
        { key: "action", label: t("Ação", "Action"), fmt: (x) => el("span", { class: x === "downgrade" ? "rx-down" : x === "upgrade" ? "rx-up" : "" }, ACTION_NAMES[x] ? t(...ACTION_NAMES[x]) : x) },
        { key: "rating", label: "Rating", fmt: (x) => x ?? "—" },
        { key: "title", label: t("Manchete", "Headline"), fmt: (x, row) => link(x, row.url) },
        { key: "domain", label: t("Fonte", "Source") },
      ];
      const fitch: Col<Row>[] = [
        { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
        { key: "state", label: t("Estado", "State") },
        { key: "agency", label: t("Agência", "Agency") },
        { key: "rating", label: "Rating" },
      ];
      const events: Col<Row>[] = [
        { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
        { key: "issuer", label: t("Emissor", "Issuer") },
        { key: "issue", label: t("Emissão", "Issue") },
        { key: "event", label: t("Evento", "Event") },
        moneyCol("amount", ["Valor", "Amount"]),
      ];
      fill(out, ...errorsOf(r),
        block(t("Ações nas manchetes (3 meses)", "Actions in the headlines (3 months)"), r.headlines, heads, t("Nenhuma manchete lida.", "No headline read.")),
        block(t("Última ação da Fitch por estado", "Fitch's last action by state"), r.fitch, fitch, t("Sem ação datada.", "No dated action.")),
        block(t("Califórnia: saques de reserva e inadimplências (CDIAC)", "California: reserve draws and defaults (CDIAC)"), r.events, events, t("Nenhum evento.", "No event.")),
        source(r), ...notesOf(r.notes));
      v.setExport(() => tableExport("muni_actions", r.headlines, heads));
    }, 120_000);
  };
  await draw();
}

/** California's rating changes by agency (its own request: the first one reads years of sales). */
async function drawChanges(v: View, out: HTMLElement, q: string) {
  const cols: Col<Row>[] = [
    { key: "to_date", label: t("Venda com o novo rating", "Sale at the new rating"), fmt: (x) => date(x) },
    { key: "from_date", label: t("Venda anterior", "Previous sale"), fmt: (x) => date(x) },
    { key: "agency", label: t("Agência", "Agency") },
    { key: "action", label: t("Ação", "Action"), fmt: (x) => el("span", { class: x === "downgrade" ? "rx-down" : "rx-up" }, ACTION_NAMES[x] ? t(...ACTION_NAMES[x]) : x) },
    { key: "from", label: t("De", "From") },
    { key: "to", label: t("Para", "To") },
    { key: "notches", label: t("Degraus", "Notches"), num: true, fmt: (x) => comp(num(x, 0)) },
    { key: "issuer", label: t("Emissor", "Issuer") },
    { key: "debt_type", label: t("Tipo de dívida", "Debt type") },
    { key: "county", label: t("Condado", "County"), fmt: (x) => x ?? "—" },
  ];
  fill(out, el("div", { class: "alt-note" }, t("Lendo as vendas da Califórnia…", "Reading California's sales…")));
  try {
    const r: any = await api(`/api/muni/actions?${qs({ view: "changes", q: q || undefined })}`, { signal: v.signal, timeoutMs: 180_000 });
    if (v.signal.aborted) return;
    const year = (r.year ?? []).map((a: any) => `${a.agency}: ${a.upgrades} ↑ ${a.downgrades} ↓`).join(" · ");
    fill(out,
      block(t(`Califórnia: mudanças de rating por agência entre vendas (desde ${r.since.slice(0, 4)})`,
        `California: rating changes by agency between sales (since ${r.since.slice(0, 4)})`), r.rows, cols, t("Nenhuma mudança observada.", "No change observed.")),
      year ? el("div", { class: "alt-note" }, `${t("Últimos 12 meses", "Last 12 months")} · ${year}`) : null,
      source(r), ...notesOf(r.notes));
  } catch (e) {
    if (!v.signal.aborted) fill(out, el("div", { class: "alt-note rx-err" }, String((e as Error).message ?? e)));
  }
}

// ------------------------------------------------------------------ MNPL

async function renderCalendar(v: View) {
  const out = el("div", { class: "alt-root" });
  v.tool.replaceChildren();
  v.body.replaceChildren(out);
  await load(v, out, "/api/muni/calendar", (r) => {
    const cols: Col<Row>[] = [
      { key: "sale_date", label: t("Venda", "Sale date"), fmt: (x) => date(x) },
      { key: "state", label: t("UF", "State"), fmt: (x) => x ?? "—" },
      { key: "issuer", label: t("Emissor", "Issuer") },
      { key: "issue", label: t("Emissão", "Issue") },
      moneyCol("principal", ["Principal", "Principal"]),
      { key: "debt_type", label: t("Tipo", "Type"), fmt: (x) => x ?? "—" },
      { key: "sale_type", label: t("Forma de venda", "Sale method"), fmt: (x) => x ?? "—" },
      { key: "tax_status", label: t("Tributação", "Tax status"), fmt: (x) => x ?? "—" },
      { key: "underwriter", label: t("Coordenador", "Underwriter"), fmt: (x) => x ?? "—" },
      { key: "county", label: t("Condado", "County"), fmt: (x) => x ?? "—" },
      { key: "source", label: t("Fonte", "Source"), fmt: (x, row) => link(x ?? "—", row.url) },
    ];
    const undated: Col<Row>[] = [{ key: "sale_month", label: t("Mês previsto", "Planned month"), fmt: (x) => x ?? t("a definir", "TBD") },
      ...cols.slice(1, 5), { key: "source", label: t("Fonte", "Source"), fmt: (x, row) => link(x ?? "—", row.url) }];
    const coverage: Col<Row>[] = [
      { key: "source", label: t("Fonte", "Source"), fmt: (x, row) => link(x, row.url) },
      { key: "state", label: t("UF", "State") },
      { key: "area_pt", label: t("O que cobre", "What it covers"), fmt: (x, row) => t(x, row.area_en), raw: (row) => t(row.area_pt, row.area_en) },
      { key: "sales", label: t("Vendas", "Sales"), num: true, fmt: (x, row) => (row.ok ? num(x, 0) : "—") },
      moneyCol("principal", ["Principal", "Principal"]),
    ];
    const sold: Col<Row>[] = [...cols.slice(0, 1), ...cols.slice(2, 5),
      { key: "tic", label: "TIC %", num: true, fmt: (x) => (x == null || x === 0 ? "—" : num(x, 2)) },
      { key: "maturity", label: t("Vencimento", "Maturity"), fmt: (x) => date(x) },
      { key: "sp", label: "S&P", fmt: (x) => x ?? "—" }, { key: "moodys", label: "Moody's", fmt: (x) => x ?? "—" }, { key: "fitch", label: "Fitch", fmt: (x) => x ?? "—" }];
    const bn = (x: number) => `US$ ${num(x / 1e9, 2)} ${t("bi", "bn")}`;
    fill(out, ...errorsOf(r),
      el("div", { class: "alt-kpis" },
        kpi(t("Oferta em 30 dias (fontes cobertas)", "30-day supply (covered sources)"), bn(r.total_30d), t("soma das vendas propostas (calculado)", "sum of proposed sales (computed)")),
        kpi(t("Emissões em 30 dias", "Deals in 30 days"), num(r.deals_30d, 0)),
        kpi(t("Aguardando relatório final", "Final report pending"), num(r.pending.length, 0), t("data de venda já passou", "sale date already past"))),
      r.weeks.length ? card(t("Por semana", "By week"), catChart(r.weeks.map((w: any) => date(w.week)), [{ name: `US$ ${t("mi", "M")}`, color: PALETTE[0], kind: "bar",
        values: r.weeks.map((w: any) => w.principal / 1e6) }], (x) => num(x, 0), { height: 180 })) : null,
      block(t("Próximas vendas propostas", "Upcoming proposed sales"), r.upcoming, cols, t("Nenhuma venda proposta.", "No proposed sale.")),
      block(t("Propostas com data passada", "Proposed, date past"), r.pending, cols, "—"),
      r.undated.length ? block(t("Planejadas sem dia marcado", "Planned, no day yet"), r.undated, undated, "—") : null,
      block(t("Vendidas nos últimos 45 dias (Califórnia)", "Sold in the last 45 days (California)"), r.sold, sold, "—"),
      card(t("Cobertura", "Coverage"), el("div", { class: "bk-tbl" }, table(r.coverage as Row[], coverage, {}))),
      source(r), ...notesOf(r.notes));
    v.setExport(() => tableExport("muni_calendar", [...r.upcoming, ...r.pending], cols));
  }, 120_000);
}

// ------------------------------------------------------------------ SMUN

async function renderSearch(v: View) {
  let q = v.ctx.tails.join(" ").trim();
  const out = el("div", { class: "alt-root" });
  v.body.replaceChildren(out);
  const hint = () => fill(out, el("div", { class: "alt-note" }, t("Digite ao menos 3 letras do emissor, da emissão ou de um CUSIP e tecle Enter (ex.: Austin, Dormitory, 64990J).",
    "Type at least 3 characters of an issuer, issue or CUSIP and press Enter (e.g. Austin, Dormitory, 64990J).")));
  const draw = () => {
    v.tool.replaceChildren(searchBox(q, t("emissor, emissão ou CUSIP", "issuer, issue or CUSIP"), (x) => { q = x; void draw(); }));
    if (q.length < 3) return hint();
    return load(v, out, `/api/muni/search?${qs({ q })}`, (r) => {
      const funds: Col<Row>[] = [
        { key: "cusip", label: "CUSIP" },
        { key: "issuer", label: t("Emissor", "Issuer") },
        { key: "title", label: t("Título", "Security"), fmt: (x) => x ?? "—" },
        { key: "coupon", label: t("Cupom %", "Coupon %"), num: true, fmt: (x) => (x == null ? "—" : num(x, 3)) },
        { key: "maturity", label: t("Vencimento", "Maturity"), fmt: (x) => date(x) },
        { key: "price", label: t("Preço", "Price"), num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 2), t("valor ÷ principal", "value ÷ par"))) },
        { key: "ytm", label: "YTM %", num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 2), t("até o vencimento, sem resgate antecipado", "to maturity, calls ignored"))) },
        moneyCol("held_par", ["Principal nos fundos", "Par held"]),
        { key: "funds", label: t("Fundos", "Funds"), fmt: (x: string[]) => x.join(" "), raw: (x) => x.funds.join(" ") },
        { key: "as_of", label: t("Data", "As of"), fmt: (x) => date(x) },
      ];
      const ca: Col<Row>[] = [
        { key: "sale_date", label: t("Venda", "Sale date"), fmt: (x) => date(x) },
        { key: "issuer", label: t("Emissor", "Issuer") },
        { key: "issue", label: t("Emissão", "Issue") },
        moneyCol("principal", ["Principal", "Principal"]),
        { key: "status", label: t("Situação", "Status"), fmt: (x) => x ?? "—" },
        { key: "tic", label: "TIC %", num: true, fmt: (x) => (x == null || x === 0 ? "—" : num(x, 2)) },
        { key: "maturity", label: t("Vencimento", "Maturity"), fmt: (x) => date(x) },
        { key: "call_date", label: t("Resgate", "First call"), fmt: (x) => date(x) },
        { key: "sp", label: "S&P", fmt: (x) => x ?? "—" }, { key: "moodys", label: "Moody's", fmt: (x) => x ?? "—" }, { key: "fitch", label: "Fitch", fmt: (x) => x ?? "—" },
      ];
      const tx: Col<Row>[] = [
        { key: "issuer", label: t("Emissor", "Issuer") },
        { key: "issue", label: t("Emissão", "Issue") },
        { key: "pledge", label: t("Garantia", "Pledge"), fmt: (x) => x ?? "—" },
        moneyCol("outstanding", ["Saldo devedor", "Outstanding"]),
        { key: "closing_date", label: t("Liquidação", "Closing"), fmt: (x) => date(x) },
        { key: "maturity", label: t("Vencimento", "Maturity"), fmt: (x) => date(x) },
      ];
      const ny: Col<Row>[] = [
        { key: "cusip", label: "CUSIP", fmt: (x) => x ?? "—" },
        { key: "issuer", label: t("Autarquia", "Authority") },
        { key: "issue", label: t("Projeto", "Project"), fmt: (x, row) => link(x ?? "—", row.statement) },
        moneyCol("principal", ["Principal", "Principal"]),
        { key: "closing_date", label: t("Liquidação", "Closing"), fmt: (x) => date(x) },
        { key: "tic", label: "TIC %", num: true, fmt: (x) => (x == null || x === 0 ? "—" : num(x, 2)) },
        { key: "term_years", label: t("Prazo (anos)", "Term (years)"), num: true, fmt: (x) => (x == null ? "—" : num(x, 0)) },
        { key: "tax_status", label: t("Tributação", "Tax status"), fmt: (x) => x ?? "—" },
      ];
      const none = t("Nada encontrado.", "Nothing found.");
      const held = r.funds.available ? block(t("Títulos na carteira de ETFs de munis (SEC N-PORT)", "Bonds held by muni ETFs (SEC N-PORT)"), r.funds.rows, funds, none)
        : card(t("Títulos na carteira de ETFs de munis (SEC N-PORT)", "Bonds held by muni ETFs (SEC N-PORT)"), el("div", { class: "alt-note" }, r.funds.reason ?? "—"));
      fill(out, ...errorsOf(r), held,
        block(t("Emissões da Califórnia (CDIAC)", "California issues (CDIAC)"), r.ca.rows, ca, none),
        block(`${t("Dívida local do Texas em aberto", "Texas local debt outstanding")}${r.tx.fiscal_year ? ` · ${r.tx.fiscal_year}` : ""}`, r.tx.rows, tx, none),
        block(t("Autarquias de Nova York (com CUSIP, até o ano fiscal 2024)", "New York authorities (with CUSIP, to fiscal year 2024)"), r.ny.rows, ny, none),
        source(r), ...notesOf(r.notes));
      v.setExport(() => tableExport("muni_search", r.funds.rows.length ? r.funds.rows : r.ny.rows.length ? r.ny.rows : r.ca.rows,
        r.funds.rows.length ? funds : r.ny.rows.length ? ny : ca));
    }, 240_000);
  };
  await draw();
}

// ------------------------------------------------------------------ PICK

async function renderOffers(v: View) {
  const words = v.ctx.tails.map((x) => x.toUpperCase());
  const out = el("div", { class: "alt-root" });
  v.body.replaceChildren(out);
  await load(v, out, "/api/muni/offers", (r) => {
    const all = r.rows as Row[];
    let state = words.find((w) => w.length === 2 && r.states.includes(w)) ?? "";
    let text = words.filter((w) => w !== state).join(" ");
    let minYield = "";
    let lastYear = "";
    let ratedOnly = false;
    const list = el("div", {});
    const cols: Col<Row>[] = [
      { key: "state", label: t("UF", "State") },
      { key: "description", label: t("Emissor", "Issuer") },
      { key: "coupon", label: t("Cupom %", "Coupon %"), num: true, fmt: (x) => (x == null ? "—" : num(x, 3)) },
      { key: "maturity", label: t("Vencimento", "Maturity"), fmt: (x) => date(x) },
      { key: "price", label: t("Preço", "Price"), num: true, fmt: (x) => (x == null ? "—" : num(x, 3)) },
      { key: "ytm", label: "YTM %", num: true, fmt: (x) => (x == null ? "—" : num(x, 3)) },
      { key: "wcy", label: t("Pior %", "Worst %"), num: true, headTitle: t("pior rendimento (C = até o resgate, P = até a venda)", "worst-case yield (C = to call, P = to put)"),
        fmt: (x, row) => (x == null ? "—" : `${num(x, 3)}${row.to ? ` ${row.to}` : ""}`) },
      { key: "tey", label: t("Equiv. tributável %", "Taxable equiv. %"), num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 2), t("pior rendimento ÷ (1 − 37%)", "worst-case yield ÷ (1 − 37%)"))) },
      { key: "moodys", label: "Moody's", fmt: (x) => x ?? "—" },
      { key: "sp", label: "S&P", fmt: (x) => x ?? "—" },
      { key: "qty", label: t("Qtde", "Qty"), num: true, headTitle: t("como a corretora publica", "as the dealer publishes it"), fmt: (x) => (x == null ? "—" : num(x, 0)) },
      { key: "mark", label: t("Marca", "Mark"), headTitle: "PRE, ETM, AMT", fmt: (x) => x ?? "" },
    ];
    let shown = all;
    const draw = () => {
      shown = all.filter((x) => (!state || x.state === state) && (!text || x.description.toUpperCase().includes(text.toUpperCase()))
        && (!minYield || (x.wcy ?? -Infinity) >= Number(minYield)) && (!lastYear || (x.maturity ?? "9999").slice(0, 4) <= lastYear)
        && (!ratedOnly || x.rated));
      fill(list, block(t("Ofertas", "Offerings"), shown, cols, t("Nenhuma oferta com esses filtros.", "No offering matches these filters.")));
    };
    const input = (value: string, placeholder: string, width: string, set: (x: string) => void) => {
      const box = el("input", { class: "field", type: "search", value, placeholder, "aria-label": placeholder, style: { width } }) as HTMLInputElement;
      box.addEventListener("input", () => { set(box.value.trim()); draw(); });
      return box;
    };
    const stateBox = el("select", { class: "field", "aria-label": t("Estado", "State") },
      el("option", { value: "" }, t("Todos os estados", "All states")), ...r.states.map((s: string) => el("option", { value: s }, s))) as HTMLSelectElement;
    stateBox.value = state;
    stateBox.addEventListener("change", () => { state = stateBox.value; draw(); });
    const rated = el("input", { type: "checkbox" }) as HTMLInputElement;
    rated.addEventListener("change", () => { ratedOnly = rated.checked; draw(); });
    v.tool.replaceChildren(stateBox, input(text, t("emissor", "issuer"), "180px", (x) => { text = x; }),
      input("", t("rendimento mín. %", "min. yield %"), "130px", (x) => { minYield = x.replace(",", "."); }),
      input("", t("vence até (ano)", "matures by (year)"), "130px", (x) => { lastYear = x.length === 4 ? x : ""; }),
      el("label", { class: "rx-field" }, rated, t("só com rating", "rated only")));
    const bands: Col<Row>[] = [
      { key: "band", label: t("Prazo (anos)", "Term (years)") },
      { key: "bonds", label: t("Ofertas", "Offers"), num: true },
      { key: "median_wcy", label: t("Mediana do pior %", "Median worst %"), num: true, fmt: (x) => comp(num(x, 3), t("mediana da lista", "median of the list")) },
      { key: "low", label: t("Mínimo", "Low"), num: true, fmt: (x) => num(x, 3) },
      { key: "high", label: t("Máximo", "High"), num: true, fmt: (x) => num(x, 3) },
    ];
    fill(out, list,
      card(t("Rendimento por prazo (toda a lista)", "Yield by term (whole list)"), el("div", { class: "bk-tbl" }, table(r.bands as Row[], bands, { sortable: false, kit: false }))),
      el("div", { class: "alt-note" }, link(t("Lista da corretora", "The dealer's list"), r.url)),
      source(r), ...notesOf(r.notes));
    draw();
    v.setExport(() => tableExport("muni_offers", shown, cols));
  });
}

// ------------------------------------------------------------------ SPLY

async function renderSupply(v: View) {
  const out = el("div", { class: "alt-root" });
  v.tool.replaceChildren();
  v.body.replaceChildren(out);
  fill(out, el("div", { class: "skeleton" }, el("div"), el("div")));
  try {
    const r: any = await api("/api/muni/supply", { signal: v.signal, timeoutMs: 90_000 });
    const cols: Col<any>[] = [
      { key: "name", label: t("Detentor", "Holder"), fmt: (x) => pair(x) },
      { key: "value_bn", label: t("US$ bi", "US$ bn"), num: true, fmt: (x, row) => (row.computed ? comp(num(x, 0), t("resto do total", "remainder of the total")) : num(x, 0)) },
      { key: "share", label: t("Participação %", "Share %"), num: true, fmt: (x) => (x == null ? "—" : comp(num(x, 1))) },
      { key: "share_chg_1y", label: t("Δ 1A (p.p.)", "Δ 1Y (pp)"), num: true, fmt: (x) => signed(x, 1) },
      { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
    ];
    const h = r.history ?? {};
    const outChart = (h.outstanding_bn ?? []).length ? lineChart(v, 200, [{ name: t("Estoque (US$ bi)", "Outstanding (US$ bn)"), color: PALETTE[0],
      dates: h.outstanding_bn.map((p: any) => p[0]), values: h.outstanding_bn.map((p: any) => p[1]) }], (x) => num(x, 0)) : null;
    const issChart = (h.net_issuance_bn ?? []).length ? lineChart(v, 180, [{ name: t("Emissão líquida anualizada (US$ bi)", "Net issuance, annualized (US$ bn)"),
      color: PALETTE[2], bars: true, dates: h.net_issuance_bn.map((p: any) => p[0]), values: h.net_issuance_bn.map((p: any) => p[1]) }], (x) => num(x, 0)) : null;
    fill(out, 
      el("div", { class: "alt-kpis" },
        kpi(t("Estoque de munis", "Munis outstanding"), r.outstanding_bn == null ? "—" : `US$ ${num(r.outstanding_bn / 1e3, 2)} ${t("tri", "tn")}`, date(r.date)),
        kpi(t("Variação em 1 ano", "1-year change"), r.outstanding_chg_1y_bn == null ? "—" : `${r.outstanding_chg_1y_bn > 0 ? "+" : ""}${num(r.outstanding_chg_1y_bn, 0)} ${t("bi", "bn")}`),
        kpi(t("Emissão líquida (anualizada)", "Net issuance (annualized)"), r.net_issuance_bn == null ? "—" : `${num(r.net_issuance_bn, 0)} ${t("bi", "bn")}`, date(r.net_issuance_date))),
      card(t("Quem detém os munis", "Who holds munis"), table(r.holders, cols, { kit: false })),
      outChart ? card(t("Estoque", "Outstanding"), outChart.wrap) : null,
      issChart ? card(t("Emissão líquida", "Net issuance"), issChart.wrap) : null,
      source(r), ...notesOf(r.notes));
    outChart?.draw(); issChart?.draw();
    v.status({ source: r.source, event: r.date, ingested: r.ingested_at ?? null, badge: r.fixture ? "fixture" : r.stale ? "stale" : "fresh" });
    v.setExport(() => tableExport("muni_holders", r.holders.map((x: any) => ({ ...x, name: pair(x.name) })), cols));
  } catch (e) {
    fill(out, el("div", { class: "alt-note rx-err" }, String((e as Error).message ?? e)));
  }
}

const RATINGS_HELP: [string, string] = [
  "Ratings de obrigação geral dos estados americanos pela S&P, Moody's e Fitch, com um composto (média de degraus abaixo de AAA), o equivalente na escala S&P, ratings divergentes (2+ degraus), estados AAA em todas as agências e a distribuição S&P. Fonte: compilação da Wikipedia com referência às agências (as listas oficiais pedem login). Ações datadas: CDRA; busca de títulos: SMUN.",
  "US state general-obligation ratings from S&P, Moody's and Fitch, with a composite (mean notches below AAA), its S&P-scale equivalent, split ratings (2+ notches), states AAA at every agency and the S&P distribution. Source: Wikipedia compilation citing the agencies (the official lists need a sign-in). Dated actions: CDRA; bond search: SMUN.",
];

register({ name: "STGO", title: ["Ratings dos estados americanos", "US state ratings"], usage: "STGO", examples: ["STGO"], help: RATINGS_HELP,
  render: (v) => renderRatings(v) });
register({
  name: "CDRA", title: ["Ações de rating (munis)", "Rating actions (munis)"], usage: "CDRA [emissor]", examples: ["CDRA", "CDRA Chicago"],
  help: [
    "Ações de rating de municípios e estados americanos: manchetes datadas dos últimos 3 meses que citam a agência (Moody's, S&P, Fitch, KBRA) e a ação, a última ação da Fitch por estado, os saques de reserva e inadimplências da Califórnia (CDIAC) e, para emissores da Califórnia, cada mudança de rating por agência observada entre duas vendas de títulos (desde 6 anos atrás). Agência, ação e rating das manchetes são lidos do título; as listas oficiais das agências pedem login.",
    "Rating actions on US states and local governments: dated headlines of the last 3 months naming the agency (Moody's, S&P, Fitch, KBRA) and the action, Fitch's last action by state, California's reserve draws and defaults (CDIAC) and, for California issuers, every rating change by agency seen between two bond sales (last 6 years). Agency, action and rating of a headline are read from the title; the agencies' own lists need a sign-in.",
  ],
  render: (v) => renderActions(v),
});
register({
  name: "SPLY", title: ["Oferta de títulos municipais", "Municipal bond supply"], usage: "SPLY", examples: ["SPLY"],
  help: [
    "Oferta de títulos municipais americanos pelas contas financeiras do Fed (Z.1, tabela L.212): estoque total, variação em 1 ano, emissão líquida anualizada dos governos estaduais e locais e quem detém os munis (famílias, fundos mútuos, fundos de money market, ETFs, bancos, exterior e o resto), com a variação de participação. Trimestral. Calendário de novas emissões: MNPL.",
    "US municipal bond supply from the Fed's Financial Accounts (Z.1, table L.212): total outstanding, 1-year change, state and local governments' annualized net issuance and who holds munis (households, mutual funds, money market funds, ETFs, banks, rest of world and the remainder), with share changes. Quarterly. New-issue calendar: MNPL.",
  ],
  render: (v) => renderSupply(v),
});
register({
  name: "MNPL", title: ["Calendário de novas emissões (munis)", "Municipal new-issue calendar"], usage: "MNPL", examples: ["MNPL"],
  help: [
    "Calendário de novas emissões de títulos municipais: toda a Califórnia (vendas propostas informadas ao CDIAC) e o que publicam a Fiscal Advisors (NY), a Ehlers (Meio-Oeste) e a cidade de Filadélfia, com a oferta somada em 30 dias e por semana, a cobertura de cada fonte e as vendas da Califórnia dos últimos 45 dias com taxa (TIC) e ratings. O calendário nacional completo (Bond Buyer / Ipreo) é pago.",
    "Municipal new-issue calendar: all of California (proposed sales reported to CDIAC) plus what Fiscal Advisors (NY), Ehlers (Midwest) and the City of Philadelphia publish, with the 30-day supply and weekly totals, each source's coverage and California's sales of the last 45 days with TIC and ratings. The complete national calendar (Bond Buyer / Ipreo) is paid.",
  ],
  render: (v) => renderCalendar(v),
});
register({
  name: "SMUN", title: ["Busca de títulos municipais", "Municipal bond search"], usage: "SMUN <emissor | CUSIP>", examples: ["SMUN Austin", "SMUN Dormitory"],
  help: [
    "Busca por emissor, emissão ou CUSIP em fontes públicas: títulos na carteira de 4 ETFs de munis (CUSIP, cupom, vencimento, preço e rendimento; pede seu contato da SEC em SOURCES), emissões da Califórnia (CDIAC), dívida local do Texas em aberto e emissões de autarquias de Nova York com CUSIP. Não há lista nacional gratuita (EMMA recusa robôs; CUSIP Global é pago).",
    "Search by issuer, issue or CUSIP in public sources: bonds held by 4 muni ETFs (CUSIP, coupon, maturity, price and yield; needs your SEC contact in SOURCES), California issues (CDIAC), Texas local debt outstanding and New York authority issues with CUSIP. No free national list exists (EMMA refuses robots; CUSIP Global is paid).",
  ],
  render: (v) => renderSearch(v),
});
register({
  name: "PICK", title: ["Ofertas de títulos municipais", "Municipal bond offerings"], usage: "PICK [UF] [emissor]", examples: ["PICK", "PICK FL", "PICK TX SCH"],
  help: [
    "Títulos municipais oferecidos agora por uma corretora (lista pública da FMSbonds): estado, emissor, cupom, vencimento, preço, rendimento até o vencimento e pior rendimento, ratings, quantidade e marca de AMT ou pré-refinanciado, com filtros por estado, emissor, rendimento, vencimento e rating e a mediana por prazo. Uma corretora só, sem CUSIP; o estoque agregado de várias corretoras exige conta ou terminal.",
    "Municipal bonds offered now by one dealer (FMSbonds' public list): state, issuer, coupon, maturity, price, yield to maturity and worst-case yield, ratings, quantity and AMT or pre-refunded mark, filtered by state, issuer, yield, maturity and rating, with the median by term. One dealer only, no CUSIP; aggregated inventory of many dealers needs an account or a terminal.",
  ],
  render: (v) => renderOffers(v),
});
