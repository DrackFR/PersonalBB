// FHLD, FFLOW and FIIM: CVM open data on funds. Worker: cvmfunds.py (/api/fhld, /api/fflow, /api/fiim).
//   FHLD <TICKER|ISIN>   which CVM funds hold a listed share/unit/BDR at month end (CDA inverted), change vs the
//                        month before, managers, concentration, shorts, history
//   FFLOW [CLASSE|GESTORA] [ACOES|RF|MULTI|CAMBIAL|OUTROS] [1M|3M|12M] [FIC] [texto] · FFLOW <CNPJ>
//                        net flows of the informe diário by class or manager, top funds; one fund month by month
//   FIIM [TICKER|CNPJ]   FII monthly report: every FII, or one FII's history
// The worker loads the big CVM files a few per call and lists the rest in `missing`: each view asks again until
// nothing is missing, drawing what is already loaded in between.
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { barChart, lineChart } from "./fii";
import "./fundsdata.css";
import { srcTag } from "./fundkit";

const LOAD_TIMEOUT = 300_000;   // one call may download and parse a CVM zip of up to ~60 MB
const MAX_ROUNDS = 20;
const ISIN = /^[A-Z]{2}[A-Z0-9]{9}\d$/;
const PERIOD = /^\d{4}-?\d{2}$/;
const GROUPS = ["CLASSE", "GESTORA"];
const CLASS_NAMES: Record<string, [string, string]> = {
  ACOES: ["Ações", "Equity"], RF: ["Renda fixa", "Fixed income"], MULTI: ["Multimercado", "Multi-asset"], CAMBIAL: ["Cambial", "FX"],
  OUTROS: ["Outros / sem cadastro", "Other / unregistered"],
};
const CLASSES = Object.keys(CLASS_NAMES);
const WINDOWS = ["1M", "3M", "12M"];

type Note = { pt: string; en: string };
const money = (x: number | null | undefined) => (x == null ? "—" : `R$ ${big(x)}`);
const signed = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : ""}${big(x)}`);
const signedPct = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const count = (x: number | null | undefined) => (x == null ? "—" : num(x, 0));
const ym = (s: string | null | undefined) => s ?? "—";
const cnpjDigits = (s: string) => s.replace(/\D/g, "");
const className = (k: string | null | undefined) => (k ? t(...(CLASS_NAMES[k] ?? [k, k])) : "—");

const kpi = (label: string, value: string, sub?: string | null, cls = "") =>
  el("div", { class: "kpi sm" }, el("div", { class: "kpi-l" }, label), el("div", { class: `kpi-v ${cls}` }, value),
    sub ? el("div", { class: "kpi-f" }, sub) : null);
const card = (title: string, ...body: (Node | null)[]) => el("div", { class: "card fd-card" }, el("div", { class: "card-h" }, el("span", {}, title)), ...body);
const notes = (ns: Note[] | undefined) => (ns ?? []).map((n) => el("div", { class: "fd-note" }, t(n.pt, n.en)));
const chip = (label: string, on: boolean, onclick: () => void, title?: string) =>
  el("button", { class: `chip ${on ? "on" : ""}`, onclick, title }, label);

/** Banner for files still loading and partial failures; null when everything is in. */
function progress(d: any): HTMLElement | null {
  const parts: (Node | string)[] = [];
  if (d.missing?.length) {
    parts.push(el("span", { class: "fd-spin", "aria-hidden": "true" }),
      t(`Carregando arquivos da CVM: faltam ${d.missing.join(", ")}`, `Loading CVM files: ${d.missing.join(", ")} to go`));
  }
  if (d.errors?.length) parts.push(el("span", { class: "fd-err" }, `${t("Falhas", "Failures")}: ${d.errors.join(" · ")}`));
  return parts.length ? el("div", { class: "fd-progress", role: "status" }, ...parts) : null;
}

/** Ask `path` until nothing is missing, drawing each answer; a later round that fails keeps the last drawing. */
async function progressive(v: View, path: string, draw: (d: any) => void, what: string) {
  loading(v, what);
  for (let round = 0; round < MAX_ROUNDS; round++) {
    let d: any;
    try {
      d = await api(path, { signal: v.signal, timeoutMs: LOAD_TIMEOUT });
      if (d?.source_used === "fallback" && !path.includes("source=cvm")) path += `${path.includes("?") ? "&" : "?"}source=cvm`;
    } catch (e) {
      if (round === 0) showError(v, e);
      else v.body.querySelector(".fd-progress")?.replaceChildren(el("span", { class: "fd-err" }, e instanceof Error ? e.message : String(e)));
      return;
    }
    if (v.signal.aborted) return;
    draw(d);
    if (!d.missing?.length) return;
  }
}

/** Which source answered (brapi first since 2026-11-29; CVM after a fallback, reason in the tooltip). */
const srcLine = (d: any) => el("div", { class: "fd-note" }, t("Fonte", "Source"), srcTag(d),
  d.source_used === "brapi" && d.scope && d.scope !== "direct" ? ` · ${d.scope === "all" ? t("diretos e por outros fundos", "direct and through other funds") : t("só por outros fundos", "through other funds only")}` : "");

function status(v: View, d: any, base: string, event?: string | null) {
  v.status({ source: d.source, ingested: d.ingested_at, event: event ?? null, base, ...sourceBadge(d.source, d.ingested_at, 60 * 24, d.stale) });
}

// ================================================================== FHLD

register({
  name: "FHLD",
  aliases: ["HOLDF", "FUNDHOLD"],
  title: ["Fundos que detêm a ação (CVM CDA)", "Funds holding the stock (CVM CDA)"],
  needsSecurity: true,
  tails: ["HIST", "INDIR", "TODOS", "CARTEIRA"],
  usage: "FHLD <TICKER|ISIN> [AAAA-MM] [HIST] [INDIR|TODOS] · FHLD CARTEIRA   ex.: FHLD PETR4 · PETR4 FHLD 2026-08",
  examples: ["FHLD PETR4", "FHLD VALE3", "FHLD TAEE11", "FHLD DEMO3"],
  help: [
    "Fonte: brapi primeiro (/api/v2/funds/holders, a mesma carteira mensal da CVM já consolidada, variação ajustada por desdobramentos), a CVM direta como alternativa quando a brapi falha e sempre para ISIN e para o histórico HIST (a etiqueta de fonte mostra qual respondeu). INDIR / TODOS (só brapi): fundos que têm a ação por meio de outros fundos (FoFs, ETFs, BDRs de ETF), com a parte indireta e os caminhos. FHLD CARTEIRA: os detentores de cada ação da sua carteira. Quem detém a ação entre os fundos registrados na CVM: a carteira mensal (CDA, bloco 4 — ações, units, BDRs, ações emprestadas e vendidas com aluguel) invertida por ativo. Por fundo: quantidade, valor de mercado, % do patrimônio do fundo, variação de quantidade contra o mês anterior (novo, aumentou, reduziu, saiu), ações emprestadas, compras e vendas no mês e marcação de posição que esteve em sigilo; gestora e classe vêm do cadastro de fundos. Resumo: nº de fundos, valor total, top-5/top-10 e HHI do valor detido por fundos, totais por gestora, fundos vendidos (ações tomadas e vendidas) e o histórico de detentores e valor (HIST = 13 meses). Aceita ticker ou ISIN (linhas informadas só com ISIN entram no ticker do mesmo ISIN). O arquivo sai cerca de 40 dias após o mês; o mês mais novo fica de lado enquanto lista menos de 90% dos fundos do anterior. Desde 15/11/2025 a CVM publica os arquivos como cda_fie_* (inclui FIDC e FIAGRO): os dois nomes são lidos. AAAA-MM escolhe um mês carregado. Clique num fundo para o fluxo dele (FFLOW).",
    "Source: brapi first (/api/v2/funds/holders, the same CVM monthly portfolio already consolidated, change adjusted for splits), CVM directly as the fallback when brapi fails and always for an ISIN and for the HIST history (the source tag shows which answered). INDIR / TODOS (brapi only): funds holding the stock through other funds (FoFs, ETFs, ETF BDRs), with the indirect part and the paths. FHLD CARTEIRA: the holders of each stock of your portfolio. Who holds the stock among CVM-registered funds: the monthly portfolio filing (CDA, block 4 — shares, units, BDRs, lent shares and borrowed-and-sold shares) inverted by asset. Per fund: shares, market value, % of the fund's net assets, change in shares against the month before (new, up, down, exited), lent shares, buys and sells in the month and a flag for positions that were confidential; manager and class come from the fund registry. Summary: number of funds, total value, top-5/top-10 share and HHI of the fund-held value, totals by manager, short funds (borrowed and sold shares) and the history of holders and value (HIST = 13 months). Takes a ticker or an ISIN (rows filed by ISIN only join the ticker with the same ISIN). The file comes out about 40 days after the month; the newest month is set aside while it lists under 90% of the funds of the one before. Since 15/11/2025 CVM publishes the files as cda_fie_* (FIDC and FIAGRO included): both names are read. YYYY-MM picks a loaded month. Click a fund for its flows (FFLOW).",
  ],
  render(v) {
    const tails = v.ctx.tails;
    if (tails.includes("CARTEIRA")) return portfolioHolders(v, tails.includes("TODOS") ? "all" : tails.includes("INDIR") ? "indirect" : "direct");
    const query = tails.find((x) => ISIN.test(x)) ?? v.ctx.security ?? "";
    if (!query || query.includes(".")) {
      return emptyState(v, "FHLD vale para ativos da B3: informe um ticker ou ISIN", "FHLD covers B3 securities: give a ticker or ISIN", ["FHLD PETR4", "FHLD VALE3"]);
    }
    const period = tails.find((x) => PERIOD.test(x));
    const hist = tails.includes("HIST");
    const scope = tails.includes("TODOS") ? "all" : tails.includes("INDIR") ? "indirect" : undefined;
    const path = `/api/fhld/${encodeURIComponent(query)}?${qs({ period, months: hist ? 13 : undefined, budget: 1, scope })}`;
    return progressive(v, path, (d) => drawHolders(v, d, hist), t("CVM — carteiras dos fundos (CDA)", "CVM — fund portfolios (CDA)"));
  },
});

const STATUS: Record<string, [string, string, string]> = {
  new: ["novo", "new", "up"], up: ["aumentou", "up", "up"], down: ["reduziu", "down", "down"], exited: ["saiu", "exited", "down"],
  same: ["igual", "same", ""],
};

function holderCols(withPrev: boolean, indirect = false): Col<any>[] {
  return [
    { key: "name", label: t("Fundo", "Fund"), title: (r) => `${r.name ?? ""}${r.symbol ? ` (${r.symbol})` : ""}\n${r.cnpj}${r.tp ? ` · ${r.tp}` : ""}${r.admin ? `\n${t("Adm.", "Admin")}: ${r.admin}` : ""}` },
    { key: "gestor", label: t("Gestora", "Manager"), fmt: (x) => x ?? "—" },
    { key: "classe", label: t("Classe", "Class"), fmt: (x) => className(x) },
    { key: "qty", label: t("Qtd.", "Shares"), num: true, fmt: (x) => count(x) },
    { key: "value", label: t("Valor", "Value"), num: true, fmt: (x) => money(x) },
    { key: "pct_pl", label: t("% PL", "% NAV"), num: true, fmt: (x) => pct(x, 2), headTitle: t("Valor da posição ÷ patrimônio do fundo", "Position value ÷ fund net assets") },
    ...(indirect ? [{ key: "indirect_value", label: t("Por outros fundos", "Through funds"), num: true, fmt: (x: any) => (x ? money(x) : "—"),
      title: (r: any) => (r.paths ?? []).map((p: string[]) => p.join(" → ") || t("direto", "direct")).join("\n"),
      headTitle: t("Parte da posição que vem de fundos de fundos, ETFs e BDRs de ETF (brapi)", "Part of the position that comes through funds of funds, ETFs and ETF BDRs (brapi)") } as Col<any>] : []),
    ...(withPrev ? [
      { key: "chg_qty", label: t("Δ qtd.", "Δ shares"), num: true, fmt: (x: any) => signed(x), cls: (x: any) => signClass(x) } as Col<any>,
      { key: "chg_pct", label: "Δ %", num: true, fmt: (x: any) => signedPct(x), cls: (x: any) => signClass(x) } as Col<any>,
      { key: "status", label: t("Mov.", "Move"), fmt: (x: any) => (x ? el("span", { class: `fd-st ${STATUS[x]?.[2] ?? ""}` }, t(STATUS[x]?.[0] ?? x, STATUS[x]?.[1] ?? x)) : "—") } as Col<any>,
    ] : []),
    { key: "lent_qty", label: t("Emprest.", "Lent"), num: true, fmt: (x) => (x ? count(x) : "—"), headTitle: t("Ações cedidas em empréstimo (incluídas na quantidade)", "Shares lent out (included in shares)") },
    { key: "confid", label: t("Sigilo", "Conf."), fmt: (x) => (x ? "●" : ""), headTitle: t("Posição que esteve em sigilo (DT_CONFID_APLIC)", "Position that was confidential (DT_CONFID_APLIC)") },
  ];
}

function holdersKpis(d: any): HTMLElement {
  const s = d.summary;
  const dh = s.holders_prev == null ? null : s.holders - s.holders_prev;
  const dv = s.value_prev ? s.value / s.value_prev - 1 : null;
  return el("div", { class: "kpis sm fd-kpis" },
    kpi(t("Fundos", "Funds"), count(s.holders), dh == null ? null : t(`${signed(dh)} vs ${d.prev_period}`, `${signed(dh)} vs ${d.prev_period}`), signClass(dh)),
    kpi(t("Valor detido", "Value held"), money(s.value), dv == null ? null : `${signedPct(dv)} vs ${d.prev_period}`, signClass(dv)),
    kpi(t("Ações", "Shares"), count(s.qty)),
    s.new == null ? null : kpi(t("Movimentos", "Moves"), `${s.new}↑ ${s.exited}↓`, t(`novos / saíram · ${s.up} aum. · ${s.down} red.`, `new / exited · ${s.up} up · ${s.down} down`)),
    kpi(t("Top 5 / top 10", "Top 5 / top 10"), `${pct(s.top5, 0)} / ${pct(s.top10, 0)}`, `HHI ${count(s.hhi)}`),
    kpi(t("Gestoras", "Managers"), count(s.managers)),
    s.lent_value ? kpi(t("Emprestado", "Lent"), money(s.lent_value)) : null,
    s.short_holders ? kpi(t("Vendidos", "Short"), money(s.short_value), t(`${s.short_holders} fundo(s)`, `${s.short_holders} fund(s)`), "down") : null);
}

function drawHolders(v: View, d: any, hist: boolean) {
  const keep = (extra: string[]) => v.retail([...v.ctx.tails.filter((x) => !PERIOD.test(x) && x !== "HIST"), ...extra]);
  v.tool.replaceChildren(
    ...(d.periods ?? []).map((p: string) => chip(p, p === d.period, () => keep([p, ...(hist ? ["HIST"] : [])]))),
    el("span", { class: "fd-gap" }),
    chip(t("Histórico 13M", "13M history"), hist, () => keep([...(d.period && d.period !== d.periods?.[0] ? [d.period] : []), ...(hist ? [] : ["HIST"])]),
      t("13 meses: só pela CVM", "13 months: CVM only")),
    el("span", { class: "fd-gap" }),
    ...([["", t("Diretos", "Direct")], ["INDIR", t("Por outros fundos", "Through funds")], ["TODOS", t("Todos", "All")]] as [string, string][]).map(([k, l]) =>
      chip(l, (v.ctx.tails.find((x) => x === "INDIR" || x === "TODOS") ?? "") === k,
        () => v.retail([...v.ctx.tails.filter((x) => x !== "INDIR" && x !== "TODOS" && x !== "HIST"), ...(k ? [k] : [])]),
        t("brapi: fundos que têm o ativo diretamente, por outros fundos (FoF, ETFs, BDRs de ETF) ou os dois", "brapi: funds holding it directly, through other funds (FoFs, ETFs, ETF BDRs) or both"))),
    el("span", { class: "fd-gap" }),
    chip(t("Carteira", "Portfolio"), false, () => v.run("FHLD CARTEIRA"), t("Detentores de cada ação da sua carteira (dados pessoais)", "Holders of each stock of your portfolio (personal data)")),
    el("button", { class: "btn sm", onclick: () => v.run("FHLDU AAPL") }, "FHLDU US"));
  const label = [d.code, d.label, d.isin].filter(Boolean).join(" · ");
  v.subtitle(label || d.query);
  if (d.loading || !d.summary) {
    fill(v.body, el("div", { class: "fd-root" }, progress(d) ?? el("div", { class: "fd-note" }, t("Nada carregado ainda.", "Nothing loaded yet."))));
    return status(v, d, t("carteiras CDA", "CDA portfolios"));
  }
  const withPrev = d.prev_period != null;
  const rows = d.holders as any[];
  if (!rows.length && !d.shorts?.length) {
    fill(v.body, el("div", { class: "fd-root" }, progress(d),
      el("div", { class: "empty" }, t(`Nenhum fundo com ${d.query} em ${d.period}.`, `No fund holding ${d.query} in ${d.period}.`)), ...notes(d.notes)));
    return status(v, d, `CDA ${d.period}`, d.date);
  }
  const cols = holderCols(withPrev, d.scope === "indirect" || d.scope === "all");
  const mgrCols: Col<any>[] = [
    { key: "gestor", label: t("Gestora", "Manager"), fmt: (x, r) => x ?? (r.gestor_doc ?? t("sem cadastro", "unregistered")) },
    { key: "funds", label: t("Fundos", "Funds"), num: true, fmt: (x) => count(x) },
    { key: "value", label: t("Valor", "Value"), num: true, fmt: (x) => money(x) },
    { key: "share", label: t("Parcela", "Share"), num: true, fmt: (x) => pct(x, 1) },
    ...(withPrev ? [{ key: "chg_qty", label: t("Δ qtd.", "Δ shares"), num: true, fmt: (x: any) => signed(x), cls: (x: any) => signClass(x) } as Col<any>] : []),
  ];
  const shortCols: Col<any>[] = [
    { key: "name", label: t("Fundo", "Fund"), title: (r) => r.cnpj },
    { key: "gestor", label: t("Gestora", "Manager"), fmt: (x) => x ?? "—" },
    { key: "short_qty", label: t("Qtd. vendida", "Shares short"), num: true, fmt: (x) => count(x) },
    { key: "short_value", label: t("Valor", "Value"), num: true, fmt: (x) => money(x) },
    ...(withPrev ? [{ key: "prev_short_qty", label: t(`Qtd. ${d.prev_period}`, `Shares ${d.prev_period}`), num: true, fmt: (x: any) => count(x) } as Col<any>] : []),
  ];
  const history = (d.history ?? []) as any[];
  const histChart = history.length > 1 ? barChart(history.map((h) => ({ label: h.period.slice(2), value: h.value,
    title: `${h.period}: ${money(h.value)} · ${count(h.holders)} ${t("fundos", "funds")}` })), (x) => big(x), { height: 130 }) : null;
  fill(v.body, el("div", { class: "fd-root" },
    progress(d),
    srcLine(d),
    holdersKpis(d),
    card(t(`Fundos detentores — ${d.period}${withPrev ? ` vs ${d.prev_period}` : ""} · clique para o fluxo do fundo`,
           `Holding funds — ${d.period}${withPrev ? ` vs ${d.prev_period}` : ""} · click for the fund's flows`),
      table(rows, cols, { sortable: true, numbered: true, rowClass: (r) => (r.status === "exited" ? "fd-exited" : ""),
        onRow: (r) => v.run(`FFLOW ${cnpjDigits(r.cnpj)}`) })),
    el("div", { class: "fd-cols" },
      card(t("Por gestora", "By manager"), table(d.by_manager ?? [], mgrCols, { sortable: true })),
      histChart ? card(t("Valor detido por fundos, por mês", "Value held by funds, by month"), el("div", { class: "fd-chart" }, histChart)) : null),
    d.shorts?.length ? card(t("Fundos vendidos (ações tomadas em empréstimo e vendidas)", "Short funds (borrowed and sold shares)"),
      table(d.shorts, shortCols, { sortable: true })) : null,
    d.partial_period ? el("div", { class: "fd-note fd-warn" }, t(`${d.partial_period} ainda incompleto na CVM: mostrando ${d.period}.`, `${d.partial_period} is still incomplete at CVM: showing ${d.period}.`)) : null,
    d.registry ? null : el("div", { class: "fd-note fd-warn" }, t("Cadastro de fundos ainda não carregado: gestora e classe em branco.", "Fund registry not loaded yet: manager and class blank.")),
    d.bad_rows ? el("div", { class: "fd-note" }, t(`${d.bad_rows} linha(s) desalinhada(s) no arquivo foram ignoradas.`, `${d.bad_rows} misaligned row(s) in the file were skipped.`)) : null,
    ...notes(d.notes)));
  v.setExport(() => tableExport(`fhld_${d.code}_${d.period}`, rows, cols));
  status(v, d, `CDA ${d.period}`, d.date);
}

async function portfolioHolders(v: View, reach: string) {
  v.tool.replaceChildren(
    ...([["direct", t("Diretos", "Direct"), ""], ["indirect", t("Por outros fundos", "Through funds"), "INDIR"], ["all", t("Todos", "All"), "TODOS"]] as [string, string, string][])
      .map(([k, l, tl]) => chip(l, k === reach, () => v.retail(["CARTEIRA", ...(tl ? [tl] : [])]))));
  v.subtitle(t("Carteira (LEDGER)", "Portfolio (LEDGER)"));
  loading(v, "brapi — /api/v2/funds/holders");
  try {
    const d = await api(`/api/fundsv2/holders?${qs({ scope: "portfolio", reach })}`, { signal: v.signal, timeoutMs: 180_000 });
    const cols: Col<any>[] = [
      { key: "symbol", label: "Ticker" },
      { key: "name", label: t("Empresa", "Company") },
      { key: "funds_count", label: t("Fundos", "Funds"), num: true, fmt: (x) => count(x) },
      { key: "total_market_value", label: t("Valor detido", "Value held"), num: true, fmt: (x, r) => money(r.total_value ?? x) },
      { key: "change_value", label: t("Saldo do mês", "Month's net buying"), num: true, fmt: (x) => signed(x), cls: (x) => signClass(x) },
      { key: "buyers", label: t("Compr.", "Buyers"), num: true, fmt: (x) => count(x) },
      { key: "sellers", label: t("Vend.", "Sellers"), num: true, fmt: (x) => count(x) },
      { key: "top", label: t("Maiores detentores", "Largest holders"), fmt: (x) => (x ?? []).slice(0, 3).map((f: any) => f.symbol ?? f.name).join(" · "),
        title: (r) => (r.top ?? []).map((f: any) => `${f.symbol ?? f.cnpj} ${f.name ?? ""}: ${money(f.market_value)} (${pct(f.weight, 2)} ${t("do fundo", "of the fund")})`).join("\n") },
      { key: "reference_date", label: t("Mês", "Month"), fmt: (x) => (x ?? "").slice(0, 7) },
    ];
    fill(v.body, el("div", { class: "fd-root" }, srcLine(d),
      card(t("Fundos detentores de cada ação da carteira · clique para o FHLD", "Funds holding each portfolio stock · click for FHLD"),
        table(d.rows ?? [], cols, { sortable: true, onRow: (r) => v.run(`FHLD ${r.symbol}${reach === "all" ? " TODOS" : reach === "indirect" ? " INDIR" : ""}`) })),
      Object.keys(d.errors ?? {}).length ? el("div", { class: "fd-note fd-warn" }, Object.entries(d.errors).map(([k, e]) => `${k}: ${e}`).join(" · ")) : null,
      el("div", { class: "fd-note" }, t("Até 15 ações da carteira (as maiores posições). Fonte brapi /api/v2/funds/holders (carteiras mensais da CVM).",
        "Up to 15 portfolio stocks (the largest positions). Source brapi /api/v2/funds/holders (CVM monthly portfolios)."))));
    status(v, d, t("detentores da carteira", "portfolio holders"));
  } catch (e) {
    showError(v, e);
  }
}

// ================================================================== FFLOW

register({
  name: "FFLOW",
  aliases: ["FUNDFLOW", "CAPT"],
  title: ["Captação líquida de fundos (CVM)", "Fund net flows (CVM)"],
  tails: [...GROUPS, ...CLASSES, ...WINDOWS, "FIC"],
  usage: "FFLOW [CLASSE|GESTORA] [ACOES|RF|MULTI|CAMBIAL|OUTROS] [1M|3M|12M] [FIC] [nome da gestora] · FFLOW <CNPJ>",
  examples: ["FFLOW", "FFLOW GESTORA", "FFLOW ACOES 12M", "FFLOW 00000000000101"],
  help: [
    "Captação líquida dos fundos pelo informe diário da CVM (aplicações − resgates, CAPTC_DIA − RESG_DIA), somada por fundo e mês e agrupada pela classificação CVM (Ações, Renda fixa, Multimercado, Cambial, Outros) ou por gestora (cadastro de fundos), nos últimos 1, 3 e 12 meses completos, com o mês em curso à parte, patrimônio no fim, crescimento = captação ÷ patrimônio no início da janela e a série mensal. Os maiores fundos em captação e resgate na janela escolhida (1M/3M/12M; padrão 3M) trazem a rentabilidade da cota no período. Fundos de cotas (FIC) ficam de fora por padrão para não contar o dinheiro duas vezes (FIC inclui). Um texto filtra gestoras pelo nome. FFLOW <CNPJ>: um fundo mês a mês (patrimônio, aplicações, resgates, rentabilidade da cota, cotistas) — pela brapi primeiro (/api/v2/funds/nav/history, o mesmo informe diário por CNPJ), a CVM direta como alternativa; os agrupamentos por classe e por gestora são só da CVM (a brapi não tem esse agregado). O informe diário cobre só fundos FIF (ex-ICVM 555); FII, FIDC e FIP ficam de fora. Clique num fundo para abri-lo.",
    "Fund net flows from CVM's daily report (subscriptions − redemptions, CAPTC_DIA − RESG_DIA), summed per fund and month and grouped by CVM classification (Equity, Fixed income, Multi-asset, FX, Other) or by manager (fund registry), over the last 1, 3 and 12 complete months, with the month in progress apart, net assets at the end, growth = flow ÷ net assets at the start of the window and the monthly series. The top funds by inflow and outflow over the chosen window (1M/3M/12M; default 3M) carry their quota return over the period. Funds of funds (FIC) are left out by default so money is not counted twice (FIC includes them). Free text filters managers by name. FFLOW <CNPJ>: one fund month by month (net assets, subscriptions, redemptions, quota return, holders) — from brapi first (/api/v2/funds/nav/history, the same daily report by CNPJ), CVM directly as the fallback; the groupings by class and by manager are CVM only (brapi has no such aggregate). The daily report covers FIF funds only (ex-ICVM 555); FII, FIDC and FIP are not included. Click a fund to open it.",
  ],
  render(v) {
    const tails = v.ctx.tails;
    const cnpj = tails.map(cnpjDigits).find((x) => x.length === 14);
    if (cnpj) {
      v.tool.replaceChildren(chip(t("← Todos os fundos", "← All funds"), false, () => v.retail([])));
      return progressive(v, `/api/fflow/fund/${cnpj}`, (d) => drawFund(v, d), t("CVM — informe diário de fundos", "CVM — fund daily report"));
    }
    const group = tails.includes("GESTORA") ? "gestora" : "classe";
    const classe = tails.find((x) => CLASSES.includes(x));
    const win = tails.find((x) => WINDOWS.includes(x)) ?? "3M";
    const fic = tails.includes("FIC");
    const gestor = tails.filter((x) => ![...GROUPS, ...CLASSES, ...WINDOWS, "FIC"].includes(x)).join(" ") || undefined;
    const keep = (drop: string[], add: string[]) => v.retail([...tails.filter((x) => !drop.includes(x)), ...add]);
    v.tool.replaceChildren(
      chip(t("Por classe", "By class"), group === "classe", () => keep(GROUPS, [])),
      chip(t("Por gestora", "By manager"), group === "gestora", () => keep(GROUPS, ["GESTORA"])),
      el("span", { class: "fd-gap" }),
      ...WINDOWS.map((w) => chip(w, w === win, () => keep(WINDOWS, w === "3M" ? [] : [w]), t("Janela dos rankings", "Ranking window"))),
      el("span", { class: "fd-gap" }),
      chip(t("Todas as classes", "All classes"), !classe, () => keep(CLASSES, [])),
      ...CLASSES.slice(0, 4).map((c) => chip(className(c), c === classe, () => keep(CLASSES, [c]))),
      el("span", { class: "fd-gap" }),
      chip("FIC", fic, () => keep(["FIC"], fic ? [] : ["FIC"]), t("Incluir fundos de cotas (contagem dupla)", "Include funds of funds (double counting)")));
    const path = `/api/fflow?${qs({ group, classe, gestor, window: parseInt(win), fic: fic ? 1 : undefined, budget: 2 })}`;
    return progressive(v, path, (d) => drawFlows(v, d, win), t("CVM — informe diário de fundos", "CVM — fund daily report"));
  },
});

function drawFlows(v: View, d: any, win: string) {
  const w = parseInt(win);
  v.subtitle([d.group === "gestora" ? t("por gestora", "by manager") : t("por classe", "by class"), d.classe ? className(d.classe) : null,
    d.gestor, d.fic ? "FIC" : null, d.last_month ? t(`até ${d.last_month}`, `through ${d.last_month}`) : null].filter(Boolean).join(" · "));
  if (!d.groups?.length) {
    fill(v.body, el("div", { class: "fd-root" }, progress(d) ?? el("div", { class: "empty" }, t("Nenhum fundo no filtro.", "No fund in the filter.")), ...notes(d.notes)));
    return status(v, d, t("informe diário", "daily report"));
  }
  const tot = d.total ?? {};
  const groupCols: Col<any>[] = [
    { key: "label", label: d.group === "gestora" ? t("Gestora", "Manager") : t("Classe", "Class"),
      fmt: (x, r) => (d.group === "gestora" ? x ?? r.key ?? t("sem cadastro", "unregistered") : className(r.key)) },
    { key: "funds", label: t("Fundos", "Funds"), num: true, fmt: (x) => count(x) },
    { key: "pl", label: t("PL", "Net assets"), num: true, fmt: (x) => money(x) },
    ...[1, 3, 12].map((n) => ({ key: `net${n}`, label: `${n}M`, num: true, fmt: (x: any) => signed(x), cls: (x: any) => signClass(x) }) as Col<any>),
    { key: `growth${w}`, label: t(`Cresc. ${w}M`, `Growth ${w}M`), num: true, fmt: (x) => signedPct(x), cls: (x) => signClass(x),
      headTitle: t("Captação líquida ÷ PL no início da janela", "Net flow ÷ net assets at the start of the window") },
    { key: "mtd", label: t("No mês", "MTD"), num: true, fmt: (x) => signed(x), cls: (x) => signClass(x) },
  ];
  const fundCols: Col<any>[] = [
    { key: "name", label: t("Fundo", "Fund"), fmt: (x, r) => x ?? r.cnpj, title: (r) => `${r.cnpj}${r.gestor ? `\n${r.gestor}` : ""}` },
    { key: "classe", label: t("Classe", "Class"), fmt: (x) => className(x) },
    { key: "net", label: t(`Captação ${w}M`, `Net flow ${w}M`), num: true, fmt: (x) => signed(x), cls: (x) => signClass(x) },
    { key: "growth", label: "% PL", num: true, fmt: (x) => signedPct(x), cls: (x) => signClass(x) },
    { key: "ret", label: t(`Rent. ${w}M`, `Return ${w}M`), num: true, fmt: (x) => signedPct(x, 2), cls: (x) => signClass(x) },
    { key: "pl", label: t("PL", "Net assets"), num: true, fmt: (x) => money(x) },
  ];
  const open = (r: any) => v.run(`FFLOW ${cnpjDigits(r.cnpj)}`);
  const series = (d.series ?? []) as any[];
  const chart = barChart(series.map((s) => ({ label: s.period.slice(2), value: s.net,
    title: `${s.period}${s.partial ? t(" (no mês)", " (MTD)") : ""}: ${signed(s.net)} · ${t("aplic.", "subs.")} ${big(s.captc)} · ${t("resg.", "red.")} ${big(s.resg)}` })),
    (x) => big(x), { height: 140, color: "var(--up)", neg: "var(--down)" });
  const cov = d.coverage?.[String(w)];
  fill(v.body, el("div", { class: "fd-root" },
    progress(d),
    el("div", { class: "kpis sm fd-kpis" },
      ...[1, 3, 12].map((n) => kpi(t(`Captação ${n}M`, `Net flow ${n}M`), signed(tot[`net${n}`]), signedPct(tot[`growth${n}`]), signClass(tot[`net${n}`]))),
      d.partial ? kpi(t(`No mês (${d.partial.month})`, `MTD (${d.partial.month})`), signed(tot.mtd), d.partial.through ? t(`até ${date(d.partial.through)}`, `through ${date(d.partial.through)}`) : null, signClass(tot.mtd)) : null,
      kpi(t("Patrimônio", "Net assets"), money(tot.pl), d.last_month),
      kpi(t("Fundos", "Funds"), count(tot.funds), tot.cotistas ? t(`${big(tot.cotistas)} cotistas`, `${big(tot.cotistas)} holders`) : null)),
    card(d.group === "gestora" ? t("Por gestora (maiores PL)", "By manager (largest net assets)") : t("Por classe", "By class"),
      table(d.groups, groupCols, { sortable: true })),
    card(t("Captação líquida mensal", "Monthly net flow"), el("div", { class: "fd-chart" }, chart)),
    el("div", { class: "fd-cols" },
      card(t(`Maiores captações ${w}M`, `Largest inflows ${w}M`), table(d.top_in ?? [], fundCols, { onRow: open })),
      card(t(`Maiores resgates ${w}M`, `Largest outflows ${w}M`), table(d.top_out ?? [], fundCols, { onRow: open }))),
    cov && (cov.loaded < cov.months || !cov.base) ? el("div", { class: "fd-note fd-warn" },
      t(`Janela ${w}M com ${cov.loaded} de ${cov.months} meses carregados${cov.base ? "" : " e sem o mês-base do crescimento"}.`,
        `${w}M window with ${cov.loaded} of ${cov.months} months loaded${cov.base ? "" : " and without the growth base month"}.`)) : null,
    d.registry ? null : el("div", { class: "fd-note fd-warn" }, t("Cadastro de fundos ainda não carregado: tudo em Outros.", "Fund registry not loaded yet: everything under Other.")),
    ...notes(d.notes)));
  v.setExport(() => tableExport(`fflow_${d.group}_${w}m`, d.groups, groupCols));
  status(v, d, t(`informe diário · até ${d.last_month ?? "—"}`, `daily report · through ${d.last_month ?? "—"}`));
}

function drawFund(v: View, d: any) {
  const reg = d.registry;
  v.subtitle(`${d.name ?? d.cnpj}${d.name ? ` · ${d.cnpj}` : ""}`);
  const months = (d.months ?? []) as any[];
  if (!months.length) {
    fill(v.body, el("div", { class: "fd-root" }, progress(d)));
    return status(v, d, t("informe diário", "daily report"));
  }
  const cols: Col<any>[] = [
    { key: "period", label: t("Mês", "Month"), fmt: (x, r) => (r.partial ? `${x} *` : x), title: (r) => (r.partial ? t(`em curso, até ${r.through}`, `in progress, through ${r.through}`) : undefined) },
    { key: "pl", label: t("PL", "Net assets"), num: true, fmt: (x) => money(x) },
    { key: "captc", label: t("Aplicações", "Subscriptions"), num: true, fmt: (x) => big(x) },
    { key: "resg", label: t("Resgates", "Redemptions"), num: true, fmt: (x) => big(x) },
    { key: "net", label: t("Líquida", "Net"), num: true, fmt: (x) => signed(x), cls: (x) => signClass(x) },
    { key: "ret", label: t("Rent. cota", "Quota return"), num: true, fmt: (x) => signedPct(x, 2), cls: (x) => signClass(x) },
    { key: "cotistas", label: t("Cotistas", "Holders"), num: true, fmt: (x) => count(x) },
    { key: "days", label: t("Dias", "Days"), num: true, fmt: (x) => count(x) },
    { key: "label", label: t("Rótulo", "Label"), headTitle: t("TP_FUNDO_CLASSE do informe (antes/depois da Res. 175)", "TP_FUNDO_CLASSE in the report (before/after Res. 175)") },
  ];
  const chart = barChart(months.map((m) => ({ label: m.period.slice(2), value: m.net, title: `${m.period}: ${signed(m.net)}` })), (x) => big(x),
    { height: 130, color: "var(--up)", neg: "var(--down)" });
  fill(v.body, el("div", { class: "fd-root" },
    progress(d),
    srcLine(d),
    el("div", { class: "kpis sm fd-kpis" },
      kpi(t("Patrimônio", "Net assets"), money(d.pl), ym(d.last_month)),
      kpi(t("Cotistas", "Holders"), count(d.cotistas)),
      ...["1", "3", "12"].map((k) => {
        const wv = d.windows?.[k] ?? {};
        return kpi(t(`Captação ${k}M`, `Net flow ${k}M`), signed(wv.net), `${t("rent.", "ret.")} ${signedPct(wv.ret, 2)}${wv.months < wv.of ? ` · ${wv.months}/${wv.of}` : ""}`, signClass(wv.net));
      })),
    reg ? el("div", { class: "fd-reg" },
      [[t("Classe CVM", "CVM class"), reg.classe_raw], ["ANBIMA", reg.anbima], [t("Gestora", "Manager"), reg.gestor && `${reg.gestor}${reg.gestor_doc ? ` (${reg.gestor_doc})` : ""}`],
       [t("Administrador", "Administrator"), reg.admin], [t("Situação", "Status"), reg.situacao], ["FIC", reg.fic ? t("sim", "yes") : t("não", "no")]]
        .map(([k, x]) => el("span", {}, el("b", {}, `${k}: `), x || "—"))) : el("div", { class: "fd-note" }, t("Fundo fora do cadastro carregado.", "Fund not in the loaded registry.")),
    card(t("Captação líquida mensal", "Monthly net flow"), el("div", { class: "fd-chart" }, chart)),
    card(t("Mês a mês", "Month by month"), table([...months].reverse(), cols, { sortable: true })),
    ...notes(d.notes)));
  v.setExport(() => tableExport(`fflow_${cnpjDigits(d.cnpj)}`, months, cols));
  status(v, d, t(`informe diário · ${d.cnpj}`, `daily report · ${d.cnpj}`));
}

// ================================================================== FIIM

register({
  name: "FIIM",
  aliases: ["FIIMENSAL"],
  title: ["FII — informe mensal CVM", "FII — CVM monthly report"],
  usage: "FIIM [TICKER|CNPJ]   ex.: FIIM · FIIM HGLG11 · FIIM 11000000000111",
  examples: ["FIIM", "FIIM DMOL11", "FIIM HGLG11"],
  help: [
    "Informe mensal dos FIIs entregue à CVM (inf_mensal_fii): sem argumento, todos os FIIs que informaram nos últimos meses com patrimônio, cotistas (e % pessoa física), valor patrimonial da cota, DY do mês e de 12 meses (soma), rentabilidade efetiva e patrimonial de 12 meses (compostas), taxa de administração anualizada, alavancagem (1 − PL ÷ ativo) e composição do ativo (imóveis, papéis, cotas de FII, liquidez); filtre por segmento. FIIM <ticker|CNPJ>: o histórico mês a mês do fundo, com a versão e a data de entrega de cada informe (quando o dado ficou público). O DY do informe é sobre o valor patrimonial, não sobre o preço em bolsa; o ticker é derivado do ISIN (código + 11). Clique numa linha para abrir o fundo.",
    "FII monthly reports filed with CVM (inf_mensal_fii): with no argument, every FII that filed in recent months with net assets, holders (and % individuals), NAV per unit, the month's and 12-month yield (sum), 12-month effective and NAV returns (compounded), annualised administration fee, leverage (1 − net assets ÷ assets) and asset mix (real estate, securities, FII units, liquidity); filter by segment. FIIM <ticker|CNPJ>: the fund's month-by-month history, with each report's version and delivery date (when the figure became public). The report's yield is on NAV, not on the market price; the ticker is derived from the ISIN (code + 11). Click a row to open the fund.",
  ],
  render(v) {
    const q = v.ctx.tails.find((x) => cnpjDigits(x).length === 14 || /^[A-Z]{4}\d{2}[A-Z]?$/.test(x));
    if (q) {
      v.tool.replaceChildren(chip(t("← Todos os FIIs", "← All FIIs"), false, () => v.retail([])));
      return progressive(v, `/api/fiim/${encodeURIComponent(cnpjDigits(q).length === 14 ? cnpjDigits(q) : q)}`, (d) => drawFii(v, d), t("CVM — informe mensal de FII", "CVM — FII monthly report"));
    }
    return progressive(v, "/api/fiim", (d) => drawFiiList(v, d), t("CVM — informe mensal de FII", "CVM — FII monthly report"));
  },
});

function drawFiiList(v: View, d: any) {
  const all = (d.funds ?? []) as any[];
  const cols: Col<any>[] = [
    { key: "ticker", label: "Ticker", fmt: (x) => x ?? "—" },
    { key: "name", label: t("Fundo", "Fund"), title: (r) => `${r.name}\n${r.cnpj}${r.admin ? `\n${r.admin}` : ""}` },
    { key: "segment", label: t("Segmento", "Segment"), fmt: (x) => x ?? "—" },
    { key: "pl", label: t("PL", "Net assets"), num: true, fmt: (x) => money(x) },
    { key: "cotistas", label: t("Cotistas", "Holders"), num: true, fmt: (x) => count(x) },
    { key: "nav", label: t("VP/cota", "NAV/unit"), num: true, fmt: (x) => num(x, 2) },
    { key: "dy", label: t("DY mês", "Yield m"), num: true, fmt: (x) => pct(x, 2) },
    { key: "dy_12m", label: "DY 12m", num: true, fmt: (x) => pct(x, 2), headTitle: t("Soma dos DY mensais dos últimos 12 informes (sobre o VP)", "Sum of the last 12 monthly yields (on NAV)") },
    { key: "ret_eff_12m", label: t("Rent. 12m", "Return 12m"), num: true, fmt: (x) => signedPct(x), cls: (x) => signClass(x) },
    { key: "fee_aa", label: t("Taxa adm. a.a.", "Admin fee p.a."), num: true, fmt: (x) => pct(x, 2) },
    { key: "leverage", label: t("Alavanc.", "Leverage"), num: true, fmt: (x) => pct(x, 1) },
    { key: "mix_real_estate", label: t("Imóveis", "Property"), num: true, fmt: (x) => pct(x, 0) },
    { key: "mix_securities", label: t("Papéis", "Securities"), num: true, fmt: (x) => pct(x, 0) },
    { key: "ref", label: t("Ref.", "Ref."), fmt: (x) => ym(x) },
  ];
  const body = el("div", {});
  const sel = el("select", { class: "field sm", "aria-label": t("Segmento", "Segment") },
    el("option", { value: "" }, t("Todos os segmentos", "All segments")),
    ...(d.segments ?? []).map((s: string) => el("option", { value: s }, s))) as HTMLSelectElement;
  let rows = all;
  const draw = () => {
    rows = sel.value ? all.filter((r) => r.segment === sel.value) : all;
    body.replaceChildren(table(rows, cols, { sortable: true, numbered: true, fit: true, onRow: (r) => v.run(`FIIM ${r.ticker ?? cnpjDigits(r.cnpj)}`) }));
  };
  sel.onchange = draw;
  v.tool.replaceChildren(el("span", { class: "fd-lbl" }, t("Segmento", "Segment")), sel);
  draw();
  v.subtitle(t(`${all.length} FIIs · informe até ${ym(d.newest)}`, `${all.length} FIIs · reports through ${ym(d.newest)}`));
  fill(v.body, el("div", { class: "fd-root" }, progress(d), body, ...notes(d.notes)));
  v.setExport(() => tableExport("fiim", rows, cols));
  status(v, d, t("informe mensal de FII", "FII monthly report"), d.newest);
}

function drawFii(v: View, d: any) {
  const series = (d.series ?? []) as any[];
  v.subtitle([d.ticker, d.name, d.cnpj].filter(Boolean).join(" · "));
  const comp = d.composition ?? {};
  const mix: [string, number | null][] = [[t("Imóveis", "Real estate"), comp.real_estate], [t("Papéis (CRI/LCI)", "Securities (CRI/LCI)"), comp.securities],
    [t("Cotas de FII", "FII units"), comp.fii_units], [t("Liquidez", "Liquidity"), comp.liquidity]];
  const cols: Col<any>[] = [
    { key: "ref", label: t("Mês", "Month") },
    { key: "pl", label: t("PL", "Net assets"), num: true, fmt: (x) => money(x) },
    { key: "nav", label: t("VP/cota", "NAV/unit"), num: true, fmt: (x) => num(x, 2) },
    { key: "dy", label: "DY", num: true, fmt: (x) => pct(x, 2) },
    { key: "ret_eff", label: t("Rent. efetiva", "Effective ret."), num: true, fmt: (x) => signedPct(x, 2), cls: (x) => signClass(x) },
    { key: "ret_nav", label: t("Rent. patrim.", "NAV ret."), num: true, fmt: (x) => signedPct(x, 2), cls: (x) => signClass(x) },
    { key: "amort", label: t("Amortiz.", "Amort."), num: true, fmt: (x) => (x ? pct(x, 2) : "—") },
    { key: "cotistas", label: t("Cotistas", "Holders"), num: true, fmt: (x) => count(x) },
    { key: "versao", label: t("Versão", "Version"), num: true },
    { key: "delivered", label: t("Entrega", "Delivered"), fmt: (x) => date(x) },
  ];
  const last24 = series.slice(-24);
  fill(v.body, el("div", { class: "fd-root" },
    progress(d),
    el("div", { class: "kpis sm fd-kpis" },
      kpi(t("Patrimônio", "Net assets"), money(d.pl), d.ref),
      kpi(t("VP/cota", "NAV/unit"), num(d.nav, 2)),
      kpi(t("DY mês", "Yield (month)"), pct(d.dy, 2)),
      kpi("DY 12m", pct(d.dy_12m, 2), d.dy_months < 12 ? t(`${d.dy_months} meses`, `${d.dy_months} months`) : null),
      kpi(t("Rent. efetiva 12m", "Effective ret. 12m"), signedPct(d.ret_eff_12m), null, signClass(d.ret_eff_12m)),
      kpi(t("Cotistas", "Holders"), count(d.cotistas), d.pf_share == null ? null : t(`${pct(d.pf_share, 0)} pessoa física`, `${pct(d.pf_share, 0)} individuals`)),
      kpi(t("Taxa adm. a.a.", "Admin fee p.a."), pct(d.fee_aa, 2)),
      kpi(t("Alavancagem", "Leverage"), pct(d.leverage, 1), t("1 − PL ÷ ativo", "1 − NA ÷ assets"))),
    el("div", { class: "fd-reg" },
      [[t("Segmento", "Segment"), d.segment], [t("Mandato", "Mandate"), d.mandate], [t("Gestão", "Management"), d.gestao],
       [t("Administrador", "Administrator"), d.admin && `${d.admin}${d.admin_cnpj ? ` (${d.admin_cnpj})` : ""}`], ["ISIN", d.isin],
       [t("Público", "Investors"), d.publico], [t("Último informe", "Latest report"), d.delivered && `${t("v", "v")}${d.versao} · ${date(d.delivered)}`]]
        .map(([k, x]) => el("span", {}, el("b", {}, `${k}: `), x || "—"))),
    el("div", { class: "fd-cols" },
      card(t("DY mensal (sobre o VP)", "Monthly yield (on NAV)"),
        el("div", { class: "fd-chart" }, barChart(last24.map((r) => ({ label: r.ref.slice(2), value: r.dy })), (x) => pct(x, 2), { height: 130 }))),
      card(t("Valor patrimonial da cota", "NAV per unit"),
        el("div", { class: "fd-chart" }, lineChart(last24.map((r) => ({ label: r.ref, value: r.nav })), (x) => num(x, 2), { height: 130 }))),
      card(t("Composição do ativo", "Asset mix"),
        el("div", { class: "fd-mix" }, ...mix.map(([k, x]) => {
          const share = x != null && d.ativo ? x / d.ativo : null;
          return el("div", { class: "fd-mixrow" }, el("span", {}, k), el("span", { class: "fd-bar" }, el("i", { style: { width: `${Math.max(0, Math.min(1, share ?? 0)) * 100}%` } })),
            el("span", { class: "fd-num" }, share == null ? "—" : pct(share, 0)));
        })))),
    card(t("Histórico mensal", "Monthly history"), table([...series].reverse(), cols, { sortable: true })),
    ...notes(d.notes)));
  v.setExport(() => tableExport(`fiim_${d.ticker ?? cnpjDigits(d.cnpj)}`, series, cols));
  status(v, d, t(`informe mensal · ${d.ref}`, `monthly report · ${d.ref}`), d.delivered);
}
