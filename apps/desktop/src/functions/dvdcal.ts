// DVDCAL: dividend/JCP calendar for the W lists, a typed set of tickers or an index's members (worker dvdcal.py,
// the same proceeds DIV shows). Upcoming first (data-com ahead, then payments ahead), recent payments after; yield
// on the last close and, for positions in the ledger, yield on average cost and the amount receivable. Amounts are per
// current share with the declared amount beside them when later share events changed it; Carteira (PORT) uses the open
// LEDGER positions and adds their results dates (portview events part: brapi earnings calendar, CVM/SEC fallback).
import { api, qs } from "../api";
import { register } from "../command";
import { curSym, date, num, pct, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { watchSet } from "./alerts";
import { watchListTickers } from "./launchpad";
import { portPart, srcChip } from "./portview";
import "./dvdcal.css";

const HORIZONS = ["30D", "90D", "180D", "365D"];
// Index universes small enough for one request per member (IBrA and its ~190 names are left out on purpose).
const INDEXES = ["IBOV", "IBXX", "IBXL", "IDIV", "SMLL", "MLCX", "IFIX", "IFNC", "UTIL", "IEEX"];
// status -> [label pt, label en, tooltip pt, tooltip en]
const STATUS: Record<string, [string, string, string, string]> = {
  com_futura: ["DATA-COM À FRENTE", "CUM DATE AHEAD", "Último dia com direito ainda não chegou", "The last day with rights is still ahead"],
  a_pagar: ["A PAGAR", "TO BE PAID", "Data-com passou; pagamento à frente", "Cum date passed; payment ahead"],
  pago: ["PAGO", "PAID", "Pagamento já ocorreu", "Already paid"],
};

function statusBadge(s: string) {
  const [pt, en, tipPt, tipEn] = STATUS[s] ?? [s, s, "", ""];
  return el("span", { class: `dvc-st ${s}`, title: t(tipPt, tipEn) }, t(pt, en));
}
const ratio = (x: number | null | undefined) => (x == null ? "—" : pct(x, 2));
const money = (x: number | null | undefined, cur = "BRL") => (x == null ? "—" : `${curSym(cur)} ${num(x, 2)}`);

type Universe = { tickers?: string[]; index?: string; label: string; all?: boolean; portfolio?: boolean };
const PORT_TAILS = ["PORT", "CARTEIRA"];

/** 'PORT' (the LEDGER positions), '@LIST' (a W list), an index code, typed tickers, or every W list. */
function universe(tails: string[]): Universe {
  if (tails.some((x) => PORT_TAILS.includes(x))) return { portfolio: true, label: t("Carteira", "Portfolio") };
  const list = tails.find((x) => x.startsWith("@"));
  if (list) return { tickers: watchListTickers(list.slice(1)), label: list };
  const index = tails.find((x) => INDEXES.includes(x));
  if (index) return { index, label: index };
  const typed = tails.filter((x) => !HORIZONS.includes(x) && !PORT_TAILS.includes(x) && /^[A-Z0-9][A-Z0-9.\-]*$/.test(x));
  return typed.length ? { tickers: typed, label: typed.join(" ") } : { tickers: watchSet(), label: t("listas do W", "W lists"), all: true };
}

function toolbar(v: View, horizon: string, u: Universe) {
  const keep = v.ctx.tails.filter((x) => !HORIZONS.includes(x));
  const input = el("input", { class: "field wide", placeholder: t("tickers, @LISTA ou índice (IBOV, IDIV…) — Enter", "tickers, @LIST or index (IBOV, IDIV…) — Enter") }) as HTMLInputElement;
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") v.retail([...input.value.trim().toUpperCase().split(/[\s,;]+/).filter(Boolean), horizon]);
  });
  const sb = (label: string, on: boolean, run: () => void, title?: string) =>
    el("button", { type: "button", class: on ? "on" : "", "aria-pressed": String(on), title, onclick: run }, label);
  v.tool.replaceChildren(
    el("div", { class: "seg" }, ...HORIZONS.map((h) => sb(h.replace("D", t(" dias", " days")), h === horizon, () => v.retail([...keep, h]), t("Horizonte à frente", "Horizon ahead")))),
    el("span", { class: "tb-gap" }),
    el("div", { class: "seg" }, sb("W", !!u.all, () => v.retail([horizon])),
      sb(t("Carteira", "Portfolio"), !!u.portfolio, () => v.retail(["PORT", horizon]), t("Posições abertas do LEDGER, com as datas de resultado", "Open LEDGER positions, with their results dates")),
      ...["IBOV", "IDIV"].map((i) => sb(i, u.index === i, () => v.retail([i, horizon])))),
    input);
}

function eventCols(): Col<any>[] {
  return [
    { key: "status", label: t("Situação", "Status"), fmt: (x) => statusBadge(x), raw: (r) => r.status, width: "128px" },
    { key: "ex_date", label: t("Data-com", "Cum date"), fmt: date, width: "86px",
      headTitle: t("Último dia com direito ao provento", "Last day with rights to the payment") },
    { key: "pay_date", label: t("Pagamento", "Payment"), fmt: date, width: "86px" },
    { key: "ticker", label: "Ticker", title: (r) => r.name ?? undefined, width: "74px" },
    { key: "label", label: t("Tipo", "Type"), width: "86px" },
    { key: "rate", label: t("Valor/ação", "Per share"), num: true, fmt: (x) => num(x, 6), width: "92px",
      title: () => t("Por ação atual (reexpresso por eventos posteriores); JCP bruto", "Per current share (restated for later events); JCP gross") },
    { key: "rate_declared", label: t("Declarado", "Declared"), num: true, width: "92px", raw: (r) => (declaredDiffers(r) ? r.rate_declared : null),
      fmt: (_x, r) => (declaredDiffers(r) ? `${num(r.rate_declared, 6)}${r.rate_basis === "brapi" ? " *" : ""}` : "—"),
      headTitle: t("Valor como anunciado, por ação da época, quando desdobramentos/grupamentos/bonificações posteriores mudaram o número de ações (* = estimado pelos fatores da brapi)",
        "Amount as announced, per share at the time, when later splits/reverse splits/bonus shares changed the share count (* = estimated from brapi's factors)"),
      title: (r) => (declaredDiffers(r) ? t(`Fator de ações posterior ${num(r.share_factor, 4)}${r.rate_basis === "brapi" ? " — fatores da brapi, sem o valor bruto declarado" : ""}`,
        `Later share factor ${num(r.share_factor, 4)}${r.rate_basis === "brapi" ? " — brapi's factors, no raw declared amount" : ""}`) : undefined) },
    { key: "yield", label: "Yield", num: true, fmt: ratio, width: "64px", headTitle: t("Valor / último fechamento", "Amount / last close") },
    { key: "yoc", label: "YoC", num: true, fmt: ratio, width: "64px", headTitle: t("Valor / preço médio da carteira (ledger)", "Amount / ledger average cost") },
    { key: "receivable", label: t("A receber", "Receivable"), num: true, fmt: (x, r) => money(x, r.currency), width: "104px",
      headTitle: t("Valor/ação × quantidade na carteira (ainda não pago)", "Per share × quantity held (not yet paid)") },
    { key: "related", label: t("Referente a", "Related to") },
  ];
}

const declaredDiffers = (r: any) => r.rate_declared != null && r.rate != null && Math.abs(r.rate_declared - r.rate) > 1e-9;

function summaryCols(): Col<any>[] {
  return [
    { key: "ticker", label: "Ticker", title: (r) => r.name ?? undefined, width: "74px" },
    { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => (x == null ? "—" : num(x, 2)), title: (r) => (r.last_date ? date(r.last_date) : undefined), width: "72px" },
    { key: "next_com", label: t("Próx. data-com", "Next cum date"), fmt: date, width: "104px" },
    { key: "next_pay", label: t("Próx. pagamento", "Next payment"), fmt: date, width: "108px" },
    { key: "ttm", label: t("Soma 12m", "TTM sum"), num: true, fmt: (x) => num(x, 4), width: "80px" },
    { key: "ttm_yield", label: t("DY 12m", "TTM yield"), num: true, fmt: ratio, width: "70px" },
    { key: "qty", label: t("Qtd.", "Qty"), num: true, fmt: (x) => (x == null ? "—" : num(x, 0)), width: "70px" },
    { key: "avg_cost", label: t("Preço médio", "Avg cost"), num: true, fmt: (x) => (x == null ? "—" : num(x, 2)), width: "84px" },
    { key: "ttm_yoc", label: t("YoC 12m", "TTM YoC"), num: true, fmt: ratio, width: "70px" },
    { key: "count", label: t("No período", "In window"), num: true, width: "76px" },
  ];
}

register({
  name: "DVDCAL",
  aliases: ["DVDC"],
  title: ["Agenda de proventos", "Dividend calendar"],
  tails: [...HORIZONS, ...INDEXES, "PORT", "CARTEIRA"],
  examples: ["DVDCAL", "DVDCAL PORT", "DVDCAL IBOV", "DVDCAL ITUB4 BBAS3 TAEE11 180D"],
  usage: "DVDCAL [PORT|@LISTA|IBOV|IDIV|TICKER …] [30D|90D|180D|365D]",
  help: [
    "Agenda de dividendos e JCP. Sem argumentos, usa todas as listas do W; também aceita '@LISTA', tickers digitados ou os membros de um índice B3 (IBOV, IBXX, IBXL, IDIV, SMLL, MLCX, IFIX, IFNC, UTIL, IEEX). Mostra os proventos com data-com ou pagamento entre 60 dias atrás e o horizonte escolhido (padrão 180 dias): primeiro os que ainda têm data-com à frente, depois os que estão a pagar e, por fim, os pagos recentes. Yield = valor por ação ÷ último fechamento; YoC = valor ÷ preço médio da carteira (ledger, todas as contas) e 'A receber' = valor × quantidade em carteira para o que ainda não foi pago. Mesmos dados do DIV (brapi para a B3, Tiingo para os EUA): valor por ação atual, reexpresso por desdobramentos/grupamentos/bonificações posteriores; JCP bruto. Cada ticker é uma consulta à fonte (em cache por 6 h); um ticker com erro não impede os demais. A coluna Declarado mostra o valor como anunciado quando eventos de ações posteriores mudaram o valor por ação (* = estimado pelos fatores da brapi). FIIs sem proventos no DIV usam os rendimentos da brapi v2 (/fii/dividends). DVDCAL PORT (Carteira): as posições abertas do LEDGER, com as datas de resultado das posições (até 120 dias; brapi, senão CVM/SEC) abaixo dos proventos.",
    "Dividend and JCP calendar. With no arguments it uses every W list; it also takes '@LIST', typed tickers or the members of a B3 index (IBOV, IBXX, IBXL, IDIV, SMLL, MLCX, IFIX, IFNC, UTIL, IEEX). Shows proceeds whose cum date or payment falls between 60 days ago and the chosen horizon (default 180 days): first those whose cum date is still ahead, then those to be paid, then recent payments. Yield = amount per share ÷ last close; YoC = amount ÷ ledger average cost (all accounts) and 'Receivable' = amount × quantity held for what is not yet paid. Same data as DIV (brapi for B3, Tiingo for US): per current share, restated for later splits/reverse splits/bonus shares; JCP gross. Each ticker is one request to the source (cached 6 h); a failing ticker does not stop the others. The Declared column shows the amount as announced when later share events changed the per-share amount (* = estimated from brapi's factors). REITs without proceeds in DIV use brapi v2 distributions (/fii/dividends). DVDCAL PORT (Portfolio): the open LEDGER positions, with the holdings' results dates (up to 120 days; brapi, else CVM/SEC) below the proceeds.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const horizon = tails.find((x) => HORIZONS.includes(x)) ?? "180D";
    const u = universe(tails);
    toolbar(v, horizon, u);
    if (!u.portfolio && u.tickers && !u.tickers.length)
      return emptyState(v, "Nenhum ticker — adicione ativos ao W, digite tickers ou escolha um índice",
                        "No tickers — add securities to W, type tickers or pick an index", ["DVDCAL IBOV", "DVDCAL ITUB4 BBAS3 TAEE11"]);
    loading(v, t("proventos por ticker (brapi/Tiingo)", "dividends per ticker (brapi/Tiingo)"));
    try {
      const d = await api(`/api/dvdcal?${qs({ tickers: u.tickers?.join(","), index: u.index, scope: u.portfolio ? "portfolio" : undefined, ahead: horizon.replace("D", "") })}`,
                          { signal: v.signal, timeoutMs: 120_000 });
      if (d.empty) return emptyState(v, "Sem posições — registre operações em LEDGER", "No holdings — record trades in LEDGER", ["LEDGER"]);
      render(v, d, u, Number(horizon.replace("D", "")));
    } catch (e) {
      showError(v, e);
    }
  },
});

function render(v: View, d: any, u: Universe, ahead: number) {
  const upcoming = d.rows.filter((r: any) => r.status !== "pago");
  const cur = d.tickers[0]?.currency ?? "BRL";
  const cols = eventCols();
  v.subtitle(u.label);
  fill(v.body,
    el("div", { class: "dvc-chips" },
      el("span", { class: "covchip" }, `${t("Janela", "Window")}: ${date(d.window.from)} – ${date(d.window.to)}`),
      el("span", { class: "covchip" }, `${upcoming.length} ${t("à frente", "ahead")} · ${d.rows.length - upcoming.length} ${t("pagos", "paid")}`),
      d.receivable ? el("span", { class: "covchip dvc-recv" }, `${t("A receber (carteira)", "Receivable (portfolio)")}: ${money(d.receivable, cur)}`) : null,
      el("span", { class: "covchip" }, `${d.tickers.length} ${t("ativos", "securities")}`),
      d.note ? el("span", { class: "covchip dvc-warn" }, d.note) : null),
    d.errors.length ? el("div", { class: "note dvc-errors", title: d.errors.map((e: any) => `${e.ticker}: ${e.error}`).join("\n") },
      `${t("Sem dados", "No data")}: ${d.errors.map((e: any) => e.ticker).join(", ")}`) : null,
    el("div", { class: "sect" }, t("Proventos", "Dividends")),
    d.rows.length
      ? table(d.rows, cols, { sortable: true, onRow: (r) => v.link(r.ticker), rowClass: (r) => (r.status === "pago" ? "dvc-paid" : "") })
      : el("div", { class: "empty" }, t("Nenhum provento no período", "No dividends in the window")),
    u.portfolio ? earningsSection(v, ahead) : null,
    el("div", { class: "sect" }, t("Resumo por ticker", "Summary per ticker")),
    table(d.tickers, summaryCols(), { sortable: true, onRow: (r) => v.link(r.ticker) }),
    d.rows.some(declaredDiffers) ? el("div", { class: "note" }, t("Valor/ação: por ação atual (reexpresso uma vez por eventos de ações posteriores). Declarado: o valor como anunciado; * = estimado pelos fatores da brapi quando ela não traz o valor bruto.",
      "Per share: per current share (restated once for later share events). Declared: the amount as announced; * = estimated from brapi's factors when it does not give the raw amount.")) : null);
  v.setExport(() => tableExport("agenda_proventos", d.rows, cols));
  if (u.portfolio) v.subtitle(t("Carteira (LEDGER)", "Portfolio (LEDGER)"));
  v.status({ source: d.source ?? "—", ingested: d.ingested_at, base: t("JCP bruto · yield s/ último fechamento", "JCP gross · yield on last close"),
             ...sourceBadge(d.source, d.ingested_at, 6 * 60, d.stale) });
}

const ERN_KIND: Record<string, [string, string]> = { ITR: ["ITR", "Quarterly"], DFP: ["DFP", "Annual"], CALL: ["Teleconferência", "Call"], EARN: ["Resultado", "Earnings"] };

/** Carteira mode: the holdings' results dates in the same window (up to 120 days), as calendar entries under the
 *  proceeds — the portview events part (brapi earnings calendar first, CVM IPE / SEC as fallback; cached 3 h). */
function earningsSection(v: View, ahead: number): HTMLElement {
  const days = Math.min(120, ahead);
  const body = el("div", { class: "note" }, t("Carregando datas de resultado…", "Loading results dates…"));
  const box = el("div", {}, el("div", { class: "sect" }, t(`Resultados das posições (próximos ${days} dias)`, `Holdings' results (next ${days} days)`)), body);
  portPart("events", { days: String(days) }).then((d) => {
    if (v.signal.aborted) return;
    const e = d.earnings ?? {};
    if (e.error) { body.textContent = `${t("Datas de resultado indisponíveis", "Results dates unavailable")}: ${e.error}`; return; }
    const rows: any[] = e.rows ?? [];
    const cols: Col<any>[] = [
      { key: "date", label: t("Data", "Date"), fmt: date, width: "86px" },
      { key: "ticker", label: "Ticker", title: (r) => r.name ?? undefined, width: "74px" },
      { key: "kind", label: t("Evento", "Event"), fmt: (x) => t(...(ERN_KIND[x] ?? [x, x])), width: "110px" },
      { key: "period", label: t("Período", "Period"), fmt: (x) => x ?? "—", width: "86px" },
      { key: "status", label: t("Situação", "Status"), fmt: (x) => x ?? "—", width: "80px" },
      { key: "source", label: t("Fonte", "Source"), fmt: (x) => x ?? "—" },
    ];
    body.replaceWith(rows.length ? table(rows, cols, { sortable: true, onRow: (r) => v.run(`ERN ${r.ticker}`) })
      : el("div", { class: "empty" }, t("Nenhuma data de resultado no período", "No results date in the window")),
      el("div", { class: "note" }, srcChip(e, t("CVM IPE / SEC", "CVM IPE / SEC")), " ",
        t("Datas oficiais quando a companhia publicou o calendário; senão estimadas. ", "Official dates when the company filed its calendar; otherwise estimated. "),
        ...(e.errors ?? []).slice(0, 3).map((x: string) => el("div", {}, x))));
  }).catch((err) => { if (!v.signal.aborted) body.textContent = `${t("Datas de resultado indisponíveis", "Results dates unavailable")}: ${err instanceof Error ? err.message : String(err)}`; });
  return box;
}
