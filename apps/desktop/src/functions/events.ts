// ERN: results calendar — official B3 dates from the CVM "Calendário de Eventos Corporativos", estimated dates from
// last year's deliveries, US dates from Finnhub — and per-ticker history of releases with the price reaction.
// EVTS: event study (market model) over Fatos Relevantes, Comunicados, results releases, ex-dates or typed dates.
import { HistogramSeries, LineSeries, type IChartApi, type Time, type UTCTimestamp } from "lightweight-charts";
import { api, post, qs } from "../api";
import { MARKETS, register, withMarket } from "../command";
import { date, num, pct, signClass, t } from "../format";
import { load } from "../state";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, table, tableExport, toast, type Col } from "../ui";
import { watchSet } from "./alerts";
import { cssVar, makeChart } from "./charts";
import { onThemeChange, withAlpha } from "../design/theme";
import { logo, withMark } from "../design/marks";
import { canView, openDoc } from "./docview";
import { mainListName, resolveListId, watchListTickers } from "./launchpad";

// Panel-local styles (tokens only; the kit supplies the toolbar, table, .sect and .note looks).
function ensureStyle() {
  if (document.getElementById("events-style")) return;
  document.head.append(el("style", { id: "events-style" },
    ".ern-st { display: inline-block; padding: 0 5px; border-radius: var(--r-xs); font-size: var(--fs-xs); font-weight: 500; letter-spacing: var(--ls-caps); line-height: 16px; white-space: nowrap; }" +
    ".ern-st.oficial { color: var(--up); background: var(--up-soft); }" +
    ".ern-st.estimado { color: var(--warn); background: var(--warn-soft); }" +
    ".ern-st.finnhub { color: var(--accent); background: var(--accent-soft); }" +
    ".ern-st.atrasado { color: var(--down); background: var(--down-soft); }" +
    ".ern-st.ia { color: var(--series-4); background: color-mix(in srgb, var(--series-4) 16%, transparent); }" +
    ".ern-num { width: 64px; text-align: right; }" +
    ".ern-hint { display: flex; align-items: center; gap: 8px; }" +
    ".ern-chips { padding: 6px var(--pad); }" +
    ".ern-calbar { display: flex; align-items: center; gap: 10px; padding: 6px var(--pad); }" +
    ".ern-pager { display: flex; align-items: center; gap: 4px; }" +
    ".ern-range { min-width: 120px; text-align: center; color: var(--text-primary); }" +
    ".ern-search { width: 220px; }" +
    ".ern-calbar .tb-spacer { flex: 1; }" +
    "table.grid td.ern-tk { font-weight: 600; color: var(--text-primary); }" +
    "table.grid td.ern-co { color: var(--text-secondary); }" +
    ".ern-chart { position: relative; height: 170px; margin: 0 var(--pad); }" +
    ".evts-chart { position: relative; height: 260px; margin: 0 var(--pad); }" +
    ".ern-chart-in { position: absolute; inset: 0; display: flex; flex-direction: column; border: 1px solid var(--border); border-radius: var(--r-md); overflow: hidden; }" +
    ".ern-legend { position: absolute; left: 8px; top: 4px; z-index: 3; color: var(--text-secondary); font-size: var(--fs-sm); pointer-events: none; }" +
    ".ern-cbox { flex: 1; min-height: 0; }" +
    "table.grid tr.ern-soon td { background: var(--accent-soft); }" +
    "table.grid tr.evts-drop td { color: var(--text-muted); }" +
    ".evts-legend { display: flex; flex-wrap: wrap; gap: 12px; padding: 0 8px; font-size: var(--fs-sm); color: var(--text-muted); }"));
}

/** Frame colours of a chart in the current theme (makeChart paints them at creation; this repaints on a theme change). */
function themeChart(v: View, chart: IChartApi, paint: () => void) {
  v.onDispose(onThemeChange(() => {
    chart.applyOptions({ layout: { background: { color: cssVar("--bg-panel") }, textColor: cssVar("--text-secondary") },
      grid: { vertLines: { color: cssVar("--chart-grid") }, horzLines: { color: cssVar("--chart-grid") } },
      rightPriceScale: { borderColor: cssVar("--border") }, timeScale: { borderColor: cssVar("--border") } });
    paint();
  }));
}

/** A segmented group of buttons (the kit's .seg). */
const seg = (...btns: HTMLElement[]) => el("div", { class: "seg" }, ...btns);
const segBtn = (label: string, on: boolean, run: () => void, title?: string) =>
  el("button", { type: "button", class: on ? "on" : "", "aria-pressed": String(on), title, onclick: run }, label);

const signed = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const chip = (label: string, val: string, cls = "", title?: string) => el("span", { class: `covchip ${cls}`, title }, `${label} `, el("b", {}, val));
const gap = () => el("span", { class: "tb-gap" });
const weekday = (iso: string) => new Date(`${iso}T12:00:00`).toLocaleDateString(t("pt-BR", "en-US"), { weekday: "short" }).replace(".", "");
const when = (days: number) => (days === 0 ? t("hoje", "today") : days === 1 ? t("amanhã", "tomorrow") : days < 0 ? t(`há ${-days} d`, `${-days} d ago`) : `${days} d`);
const KIND_EN: Record<string, string> = { ITR: "Quarterly (ITR)", DFP: "Annual (DFP)", CALL: "Results presentation", AGO: "AGM", AGE: "EGM",
  FRE: "Reference form", CBGC: "Governance report", REUNIAO: "Analyst meeting", EN: "English version", OUTRO: "Other", EARN: "Earnings (US)" };
const kindName = (k: string, names: Record<string, string>) => t(names?.[k] ?? k, KIND_EN[k] ?? k);
const TYPES = ["FR", "CM", "RES", "DIV", "USER"];
const TYPE_PT: Record<string, [string, string]> = { FR: ["Fato Relevante", "Material fact"], CM: ["Comunicado ao Mercado", "Market notice"],
  RES: ["Resultados", "Results"], DIV: ["Data ex", "Ex-date"], USER: ["Datas informadas", "Typed dates"] };

function statusBadge(r: any) {
  if (r.overdue) return el("span", { class: "ern-st atrasado", title: t("Data já passou e a entrega ainda não aparece nos dados da CVM", "Date passed and the filing is not in the CVM data yet") }, t("ATRASADO?", "LATE?"));
  const st = r.status as string;
  const label = ({ oficial: t("OFICIAL", "OFFICIAL"), estimado: t("ESTIMADO", "ESTIMATED"), finnhub: "FINNHUB" } as Record<string, string>)[st] ?? st.toUpperCase();
  return el("span", { class: `ern-st ${st}`, title: r.basis ?? r.source ?? "" }, label);
}

/** Security ids among tails (market tokens folded in: "AAPL US" → AAPL.US), skipping the function's own tokens. */
function tickersIn(tails: string[], isOpt: (x: string) => boolean): string[] {
  const out: string[] = [];
  for (let i = 0; i < tails.length; i++) {
    const x = tails[i];
    if (isOpt(x) || MARKETS[x] || x.startsWith("@") || !/^[A-Z0-9][A-Z0-9.\-]*$/.test(x)) continue;
    const [id, used] = withMarket(x, tails[i + 1]);
    i += used;
    if (!out.includes(id)) out.push(id);
  }
  return out;
}

function listTickers(name: string | null): string[] {
  if (!name) return watchSet();
  // W list by any of its names: PRINCIPAL or the main list's display name, a named list, or a renamed list's old name.
  return watchListTickers(name);
}

const docButton = (v: View, link: string | null | undefined, item: { delivered?: string; category?: string; subject?: string }) =>
  canView(link) ? el("button", { class: "ibtn", title: t("Abrir o documento no visualizador", "Open the document in the viewer"),
    onclick: (e: Event) => { e.stopPropagation(); openDoc(v, { link: link!, ...item }, () => v.retail(v.ctx.tails)); } }, "📄") : null;

// ------------------------------------------------------------------ ERN

const ERN_DAYS = ["30D", "60D", "90D", "180D", "365D"];
const ERN_YEARS = ["3Y", "5Y", "10Y"];

register({
  name: "ERN",
  aliases: ["EA"],
  title: ["Calendário de resultados", "Earnings calendar"],
  tails: [...ERN_DAYS, ...ERN_YEARS, "ALL", "AMC", "BMO"],
  examples: ["ERN", "ERN PETR4", "ERN AAPL US"],
  usage: "ERN [TICKER …|@LISTA] [30D|60D|90D|180D|365D] [ALL]   ·   ERN TICKER [AMC|BMO] [3Y|5Y|10Y]",
  help: [
    "Calendário de resultados. Sem tickers, usa todas as listas do W (ou 'ERN @LISTA'); com vários tickers, a lista deles; com um só, o detalhe do ativo. B3: datas OFICIAIS do Calendário de Eventos Corporativos que cada companhia entrega à CVM (IPE) — o PDF do formulário é baixado uma vez, guardado pelo SHA-256 e lido sem IA; ITR, DFP e apresentação de resultados (ALL mostra também AGO, Formulário de Referência, reuniões com analistas…). Períodos ainda sem data oficial recebem uma data ESTIMADA: a entrega do mesmo período no ano anterior (DT_RECEB) + 52 semanas, no dia útil seguinte se cair em feriado. Data oficial vencida sem entrega aparece como ATRASADO?. EUA: datas e estimativas de LPA do Finnhub. No detalhe: próximos eventos, os calendários entregues (com o botão '✦ IA', opcional e pago, para documentos sem texto legível — o custo estimado aparece antes), e o histórico de divulgações com a reação do preço no dia 0, +1, +3 e +5 contra o Ibovespa (SPY nos EUA). Regra de horário: divulgação após o fechamento conta no pregão seguinte. Os arquivos da CVM não têm hora: o padrão AMC supõe após o fechamento; BMO põe o dia 0 no próprio dia da entrega. A coluna 'dia da entrega' mostra o movimento no próprio dia — se ela for maior na maioria das vezes, a empresa provavelmente divulga antes da abertura. EUA: o horário do 8-K item 2.02 decide.",
    "Earnings calendar. Without tickers it uses every W list (or 'ERN @LIST'); with several tickers, those; with one, the security detail. B3: OFFICIAL dates from the 'Calendário de Eventos Corporativos' each company files with the CVM (IPE) — the form's PDF is downloaded once, stored by SHA-256 and read without AI; ITR, DFP and results presentations (ALL adds AGM, reference form, analyst meetings…). Periods with no official date yet get an ESTIMATED date: the same period's delivery a year earlier (DT_RECEB) + 52 weeks, moved to the next business day on holidays. A past official date with no filing shows as LATE?. US: dates and EPS estimates from Finnhub. In the detail: upcoming events, the filed calendars (with the optional, paid '✦ AI' button for documents without readable text — the estimated cost is shown first), and past releases with the price reaction on day 0, +1, +3 and +5 against the Ibovespa (SPY in the US). Timing rule: a release after the close counts on the next session. CVM files carry no time of day: the AMC default assumes after the close; BMO puts day 0 on the filing day itself. The 'filing day' column shows the move on the filing day itself — if it is larger most of the time, the company probably releases before the open. US: the 8-K item 2.02 acceptance time decides.",
  ],
  async render(v) {
    ensureStyle();
    const tails = v.ctx.tails;
    const isOpt = (x: string) => ERN_DAYS.includes(x) || ERN_YEARS.includes(x) || ["ALL", "AMC", "BMO"].includes(x);
    const listName = tails.find((x) => x.startsWith("@"))?.slice(1) || null;
    const tickers = tickersIn(tails, (x) => isOpt(x) || x === "PORT");
    if (tails.includes("PORT")) return ernList(v, [], null);
    if (tickers.length === 1 && !listName) return ernTicker(v, tickers[0]);
    return ernList(v, listName ? listTickers(listName.toUpperCase()) : tickers.length ? tickers : listTickers(null), listName);
  },
});

async function ernList(v: View, tickers: string[], listName: string | null) {
  const tails = v.ctx.tails;
  const daysTok = tails.find((x) => ERN_DAYS.includes(x)) ?? "90D";
  const all = tails.includes("ALL");
  const portfolio = tails.includes("PORT");
  const keep = tails.filter((x) => !ERN_DAYS.includes(x) && x !== "ALL");
  const lists = [mainListName(), ...Object.keys(load<Record<string, string[]>>("pbb.lists", {}))];
  const input = el("input", { class: "field wide", value: listName ? "" : tickers.join(" "), placeholder: t("tickers (vazio = todas as listas do W)", "tickers (empty = every W list)") }) as HTMLInputElement;
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") v.retail([...input.value.trim().toUpperCase().split(/[\s,;]+/).filter(Boolean), daysTok, ...(all ? ["ALL"] : [])]);
  });
  v.tool.replaceChildren(
    seg(...ERN_DAYS.map((d) => segBtn(d.replace("D", t(" dias", " days")), d === daysTok, () => v.retail([...keep, d, ...(all ? ["ALL"] : [])]), t("Horizonte", "Horizon")))),
    seg(segBtn(t("Resultados", "Results"), !all, () => v.retail([...keep, daysTok])),
        segBtn(t("Todos os eventos", "All events"), all, () => v.retail([...keep, daysTok, "ALL"]))),
    gap(),
    ...lists.map((n) => el("button", { class: `chip ${listName && resolveListId(listName) === resolveListId(n) ? "on" : ""}`, title: t("Lista do W", "W list"),
                                       onclick: () => v.retail([`@${n}`, daysTok, ...(all ? ["ALL"] : [])]) }, `@${n}`)),
    el("button", { class: "chip", "aria-pressed": String(portfolio),
      onclick: () => v.retail(portfolio ? [daysTok] : ["PORT", daysTok]) }, t("Carteira", "Portfolio")),
    input);
  if (!portfolio && !tickers.length) return emptyState(v, "Nenhum ticker — adicione ativos ao W ou digite tickers", "No tickers — add securities to W or type tickers", ["ERN PETR4 VALE3 ITUB4 WEGE3", "W"]);
  loading(v, t("calendários da CVM (IPE), entregas ITR/DFP e Finnhub", "CVM calendars (IPE), ITR/DFP deliveries and Finnhub"));
  try {
    const d = await api(`/api/ern?${qs({ tickers: tickers.join(","), days: daysTok.replace("D", ""), scope: portfolio ? "portfolio" : undefined, all: all ? 1 : undefined })}`, { signal: v.signal });
    const rows = d.rows.map((r: any) => ({ ...r, last: d.last[r.ticker] }));
    const cols: Col<any>[] = [
      { key: "ticker", label: "Ticker", title: (r) => r.name ?? undefined, cls: () => "ern-tk", width: "108px", fmt: (x) => withMark(logo(x), x) },
      { key: "name", label: t("Empresa", "Company"), fmt: (x) => x ?? "—", cls: () => "ern-co" },
      { key: "hour", label: t("Horário", "Timing"), fmt: (x) => (x ? String(x).toUpperCase() : "—"), headTitle: t("EUA: bmo = antes da abertura, amc = após o fechamento", "US: bmo = before open, amc = after close"), width: "76px" },
      { key: "eps_est", label: t("LPA est.", "EPS est."), num: true, fmt: (x) => (x == null ? "—" : num(x, 2)), width: "84px" },
      { key: "date", label: t("Data", "Date"), fmt: (x) => `${date(x)} ${weekday(x)}`, width: "118px" },
      { key: "days", label: t("Em", "In"), num: true, fmt: (x) => when(x), width: "62px" },
      { key: "kind", label: t("Evento", "Event"), fmt: (x) => kindName(x, d.kind_names), width: "150px" },
      { key: "period", label: t("Período", "Period"), fmt: (x) => x ?? "—", width: "70px" },
      { key: "status", label: t("Status", "Status"), fmt: (_, r) => statusBadge(r), raw: (r) => (r.overdue ? "atrasado" : r.status), width: "86px" },
      { key: "source", label: t("Fonte / base", "Source / basis"), raw: (r) => r.basis ?? r.source, fmt: (_, r) => r.basis ?? r.source ?? "—" },
      { key: "last", label: t("Última divulgação", "Last release"), raw: (r) => r.last?.date,
        fmt: (x) => (x ? `${date(x.date)}${x.period ? ` · ${x.period}` : ""}${x.time ? ` ${x.time} NY` : ""}` : "—"), width: "150px" },
      { key: "link", label: "", fmt: (x, r) => docButton(v, x, { category: t("Calendário de Eventos Corporativos", "Corporate events calendar"), subject: `${r.ticker} — ${r.source ?? ""}` }) ?? "", width: "40px" },
    ];
    const errs = Object.entries(d.errors ?? {}), warns = Object.entries(d.warnings ?? {});
    const nOff = rows.filter((r: any) => r.status === "oficial").length, nEst = rows.filter((r: any) => r.status === "estimado").length;
    // ---- week pager, weekday buttons, search and Calendar | List (client side over the fetched horizon) ----
    const iso = (dt: Date) => dt.toISOString().slice(0, 10);
    const addDays = (x: string, n: number) => iso(new Date(Date.parse(`${x}T12:00:00Z`) + n * 864e5));
    const monday = (x: string) => { const wd = new Date(`${x}T12:00:00Z`).getUTCDay(); return addDays(x, wd === 0 ? -6 : 1 - wd); };
    const wdOf = (x: string) => new Date(`${x}T12:00:00Z`).getUTCDay();
    let week = monday(d.today);
    let day = wdOf(d.today) === 0 || wdOf(d.today) === 6 ? addDays(week, 7) : d.today;
    if (day !== d.today) week = monday(day);
    let mode: "cal" | "list" = "cal";
    let q = "";
    const fmtDay = (x: string, o: Intl.DateTimeFormatOptions) => new Date(`${x}T12:00:00Z`).toLocaleDateString(t("pt-BR", "en-US"), { timeZone: "UTC", ...o });
    const rangeLabel = () => { const e = addDays(week, 4); return `${fmtDay(week, { month: "short", day: "numeric" })}–${fmtDay(e, { day: "numeric" })}, ${week.slice(0, 4)}`; };
    const area = el("div", { class: "ern-area" });
    const calBar = el("div", { class: "ern-calbar" });
    const shown = () => {
      const k = q.trim().toLowerCase();
      return k ? rows.filter((r: any) => `${r.ticker} ${r.name ?? ""}`.toLowerCase().includes(k)) : rows;
    };
    const tbl = (rs: any[], cs: Col<any>[]) => {
      const tb = table(rs, cs, { sortable: true, fit: true, rowClass: (r) => (r.days <= 7 && r.days >= 0 ? "ern-soon" : ""), onRow: (r) => v.run(`ERN ${r.ticker}`) });
      tb.classList.add("lined");
      return tb;
    };
    const paintArea = () => {
      const rs = shown();
      if (mode === "cal") {
        const dayRows = rs.filter((r: any) => r.date === day);
        area.replaceChildren(dayRows.length ? tbl(dayRows, cols.filter((c) => c.key !== "date" && c.key !== "days"))
          : el("div", { class: "empty" }, t("Nenhum evento neste dia.", "No events on this day.")));
        return;
      }
      if (!rs.length) { area.replaceChildren(el("div", { class: "empty" }, t("Nenhum evento no horizonte.", "No events in the horizon."))); return; }
      const days = ([...new Set(rs.map((r: any) => r.date as string))] as string[]).sort();
      area.replaceChildren(...days.flatMap((dd) => [
        el("div", { class: "sect" }, `${date(dd)} ${weekday(dd)} · ${when(Math.round((Date.parse(dd) - Date.parse(d.today)) / 864e5))}`),
        tbl(rs.filter((r: any) => r.date === dd), cols.filter((c) => c.key !== "date" && c.key !== "days"))]));
    };
    const paintBar = () => {
      const pg = (n: number) => () => { week = addDays(week, n * 7); day = addDays(day, n * 7); mode = "cal"; paintBar(); paintArea(); };
      const search = el("input", { class: "field ern-search", value: q, placeholder: t("Ticker ou empresa…", "Ticker or company…") }) as HTMLInputElement;
      search.addEventListener("input", () => { q = search.value; paintArea(); });
      calBar.replaceChildren(
        el("div", { class: "ern-pager" },
          el("button", { type: "button", class: "ibtn", title: t("Semana anterior", "Previous week"), onclick: pg(-1) }, "«"),
          el("span", { class: "ern-range" }, rangeLabel()),
          el("button", { type: "button", class: "ibtn", title: t("Próxima semana", "Next week"), onclick: pg(1) }, "»")),
        el("div", { class: "seg" }, ...[0, 1, 2, 3, 4].map((i) => {
          const dd = addDays(week, i), on = mode === "cal" && dd === day;
          return segBtn(`${fmtDay(dd, { weekday: "short" }).replace(".", "")} ${Number(dd.slice(8))}`, on, () => { day = dd; mode = "cal"; paintBar(); paintArea(); }, date(dd));
        })),
        search,
        el("span", { class: "tb-spacer" }),
        el("div", { class: "seg" },
          segBtn(t("Calendário", "Calendar"), mode === "cal", () => { mode = "cal"; paintBar(); paintArea(); }, t("Um dia", "One day")),
          segBtn(t("Lista", "List"), mode === "list", () => { mode = "list"; paintBar(); paintArea(); }, t("Todo o horizonte, por dia", "The whole horizon, by day"))));
    };
    paintBar();
    paintArea();
    fill(v.body,
      el("div", { class: "chips ern-chips" },
        chip(t("Ativos", "Securities"), String(tickers.length), "", tickers.join(" ")),
        chip(t("Eventos", "Events"), String(rows.length)),
        chip(t("Oficiais", "Official"), String(nOff), "up"), chip(t("Estimados", "Estimated"), String(nEst)),
        chip(t("Até", "Until"), date(new Date(Date.parse(d.today) + Number(d.days) * 864e5).toISOString().slice(0, 10)))),
      calBar, area,
      warns.length ? el("div", { class: "note" }, warns.map(([k, e]) => `${k}: ${e}`).join(" · ")) : null,
      errs.length ? el("div", { class: "note warn" }, t("Sem dados: ", "No data: "), errs.map(([k, e]) => `${k} (${e})`).join("; ")) : null,
      el("div", { class: "note" }, [...d.notes, t("Clique numa linha para o histórico de divulgações e a reação do preço.", "Click a row for the release history and price reaction.")].join(" ")));
    v.setExport(() => tableExport(`ern_${daysTok}`, rows, cols.filter((c) => c.key !== "link")));
    v.subtitle(portfolio ? t("Carteira", "Portfolio") : listName ? `@${listName}` : tickers.length > 6 ? `${tickers.length} ${t("ativos", "securities")}` : tickers.join(" "));
    v.status({ source: d.source_used === "brapi" ? "brapi" : t("CVM IPE (calendário) · CVM ITR/DFP (DT_RECEB) · Finnhub", "CVM IPE (calendar) · CVM ITR/DFP (DT_RECEB) · Finnhub"),
               base: d.brapi_error || `${d.today} → +${d.days} d`, ingested: d.generated_at, badge: "fresh", badgeText: t(`${nOff} oficiais`, `${nOff} official`) });
  } catch (e) {
    showError(v, e);
  }
}

async function ernTicker(v: View, ticker: string) {
  const tails = v.ctx.tails;
  const years = tails.find((x) => ERN_YEARS.includes(x)) ?? "5Y";
  const timing = tails.includes("BMO") ? "bmo" : tails.includes("AMC") ? "amc" : undefined;
  const go = (o: { years?: string; timing?: string | null }) => {
    const tm = o.timing === undefined ? timing : o.timing;
    v.retail([ticker, o.years ?? years, ...(tm ? [tm.toUpperCase()] : [])]);
  };
  const us = /\.US$/.test(ticker);
  v.tool.replaceChildren(
    el("button", { class: "btn sm", onclick: () => v.run("ERN"), title: t("Calendário das listas do W", "Calendar of the W lists") }, t("◂ Listas W", "◂ W lists")),
    gap(),
    seg(...ERN_YEARS.map((y) => segBtn(y, y === years, () => go({ years: y }), t("Histórico", "History")))),
    seg(...(us ? [segBtn("SEC", !timing, () => go({ timing: null }), t("Horário de aceitação do 8-K", "8-K acceptance time"))] : []),
        segBtn("AMC", timing === "amc" || (!timing && !us), () => go({ timing: "amc" }), t("Após o fechamento: dia 0 = pregão seguinte", "After the close: day 0 = next session")),
        segBtn("BMO", timing === "bmo", () => go({ timing: "bmo" }), t("Antes da abertura: dia 0 = o próprio dia", "Before the open: day 0 = the same day"))),
    gap(),
    el("button", { class: "btn sm", onclick: () => v.run(`EVTS ${ticker} RES`) }, t("Estudo de evento (EVTS)", "Event study (EVTS)")),
    el("button", { class: "btn sm", onclick: () => v.run(`DOCS ${ticker}`) }, "DOCS"),
    el("button", { class: "btn sm", onclick: () => v.run(`${ticker} ERNM`), title: t("Movimento implícito no próximo resultado (ERNM)", "Implied move for the next results (ERNM)") }, "ERNM"));
  loading(v, t("calendários da CVM, entregas ITR/DFP e preços", "CVM calendars, ITR/DFP deliveries and prices"));
  try {
    const d = await api(`/api/ern/${encodeURIComponent(ticker)}?${qs({ years: years.replace("Y", ""), timing })}`, { signal: v.signal });
    const st = d.stats ?? {};
    const benchName = d.bench ?? (us ? "SPY" : "Ibovespa");
    const next = (d.upcoming ?? []).find((u: any) => ["ITR", "DFP", "EARN"].includes(u.kind) && u.days >= 0);
    const upCols: Col<any>[] = [
      { key: "date", label: t("Data", "Date"), fmt: (x) => `${date(x)} ${weekday(x)}` },
      { key: "days", label: t("Em", "In"), num: true, fmt: (x) => when(x) },
      { key: "kind", label: t("Evento", "Event"), fmt: (x) => kindName(x, d.kind_names) },
      { key: "period", label: t("Período", "Period"), fmt: (x) => x ?? "—" },
      { key: "status", label: t("Status", "Status"), fmt: (_, r) => statusBadge(r) },
      { key: "label", label: t("Descrição / base", "Description / basis"), raw: (r) => r.label ?? r.basis, fmt: (_, r) => r.label ?? r.basis ?? r.source ?? "—" },
      { key: "hour", label: t("Horário", "Time"), fmt: (x) => (x ? String(x).toUpperCase() : "—") },
      { key: "eps_est", label: t("LPA est.", "EPS est."), num: true, fmt: (x) => (x == null ? "—" : num(x, 2)) },
    ];
    const calCols: Col<any>[] = [
      { key: "ref_year", label: t("Ano de referência", "Reference year") },
      { key: "version", label: t("Versão", "Version"), num: true },
      { key: "delivered", label: t("Entregue", "Filed"), fmt: (x) => date(x) },
      { key: "status", label: t("Leitura", "Reading"), fmt: (x, r) => el("span", { class: `ern-st ${x === "ok" ? "oficial" : x === "ia" ? "ia" : "atrasado"}`, title: r.error ?? r.parser ?? "" },
        x === "ok" ? t("texto do PDF", "PDF text") : x === "ia" ? t("IA", "AI") : x === "erro" ? t("erro", "error") : t("sem texto", "no text")) },
      { key: "events", label: t("Datas", "Dates"), num: true },
      { key: "link", label: "", fmt: (x, r) => el("span", {},
        docButton(v, x, { delivered: r.delivered, category: t("Calendário de Eventos Corporativos", "Corporate events calendar"), subject: `${d.ticker} ${r.ref_year} v${r.version}` }) ?? "",
        el("button", { class: "btn sm", title: t("Ler as datas com IA (pago; custo estimado antes)", "Read the dates with AI (paid; cost estimated first)"),
                       onclick: (e: Event) => { e.stopPropagation(); aiExtract(d.ticker, x, aiBox); } },
          r.status === "ok" ? t("✦ Conferir com IA", "✦ Check with AI") : t("✦ Extrair com IA", "✦ Extract with AI"))) },
      { key: "changes", label: t("Alterações", "Changes"), fmt: (x) => (x?.length ? x.join(" · ") : "—") },
    ];
    const aiBox = el("div");
    const pctCol = (key: string, label: string, title: string, heat = false): Col<any> => ({ key, label, num: true, heat, headTitle: title,
      fmt: (x) => signed(x, 1), cls: (x) => (heat ? "" : signClass(x)) });
    const histCols: Col<any>[] = [
      { key: "period", label: t("Período", "Period"), fmt: (x) => x ?? "—" },
      { key: "kind", label: t("Tipo", "Type"), fmt: (x) => (x === "EARN" ? "8-K" : x) },
      { key: "release", label: t("Divulgação", "Release"), fmt: (x, r) => `${date(x)}${r.time ? ` ${r.time} NY` : ""}${r.early_press ? " *" : ""}`,
        title: (r) => (r.early_press ? t(`Press-release na véspera da entrega do ${r.kind} (${r.filed})`, `Press release the day before the ${r.kind} filing (${r.filed})`) : r.filed ? t(`Entrega CVM ${r.filed}${r.versions > 1 ? ` · ${r.versions} versões` : ""}`, `CVM filing ${r.filed}`) : undefined) },
      { key: "timing", label: t("Regra", "Rule"), fmt: (x) => (x ?? "—").toUpperCase(), headTitle: t("AMC: dia 0 = pregão seguinte; BMO/DMH: o próprio dia", "AMC: day 0 = next session; BMO/DMH: same day") },
      { key: "d0", label: t("Dia 0", "Day 0"), fmt: (x) => date(x) },
      pctCol("r0", t("Ret. d0", "Ret. d0"), t("Retorno do ativo no dia 0 (fechamento ajustado)", "Security return on day 0 (adjusted close)")),
      pctCol("x0", `vs ${benchName} d0`, t("Retorno em excesso ao benchmark no dia 0", "Excess return over the benchmark on day 0"), true),
      pctCol("x1", "d+1", t("Excesso acumulado do fechamento antes do dia 0 até o dia +1", "Cumulative excess from the close before day 0 to day +1"), true),
      pctCol("x3", "d+3", t("Excesso acumulado até o dia +3", "Cumulative excess to day +3"), true),
      pctCol("x5", "d+5", t("Excesso acumulado até o dia +5", "Cumulative excess to day +5"), true),
      ...(us ? [{ key: "surprise_pct", label: t("Surpresa LPA", "EPS surprise"), num: true, fmt: (x: any, r: any) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, 1)}% (${num(r.eps_actual, 2)} vs ${num(r.eps_est, 2)})`), cls: (x: any) => signClass(x) } as Col<any>]
        : [pctCol("x_filing", t("Dia da entrega", "Filing day"), t("Excesso no próprio dia da entrega (antes do dia 0 pela regra AMC): se costuma ser maior que o do dia 0, a empresa divulga antes da abertura", "Excess on the filing day itself (before day 0 under AMC): if it is usually larger than day 0's, the company releases before the open"))]),
      { key: "link", label: "", fmt: (x, r) => docButton(v, x, { delivered: r.release, category: r.doc_title ?? r.kind, subject: `${d.ticker} ${r.period ?? ""}` }) ?? "" },
    ];
    const pre = st.pre_share;
    const hint = !us && !timing && pre != null && st.pre_n >= 4 && pre >= 0.6
      ? el("div", { class: "note ern-hint" }, t(`Em ${Math.round(pre * st.pre_n)} de ${st.pre_n} divulgações o movimento no dia da entrega foi maior que no dia 0 — a empresa parece divulgar antes da abertura. `,
                                            `In ${Math.round(pre * st.pre_n)} of ${st.pre_n} releases the move on the filing day was larger than on day 0 — the company seems to release before the open. `),
          el("button", { class: "btn sm", onclick: () => go({ timing: "bmo" }) }, t("Usar BMO", "Use BMO"))) : null;
    const chartBox = el("div", { class: "ern-cbox" });
    const chartArea = (d.history ?? []).some((h: any) => h.x1 != null)
      ? el("div", { class: "ern-chart" }, el("div", { class: "ern-chart-in" },
          el("div", { class: "ern-legend" }, t(`Excesso d+1 vs ${benchName} por divulgação`, `Excess d+1 vs ${benchName} per release`)), chartBox)) : null;
    const s1 = st.x1 ?? {};
    fill(v.body,
      el("div", { class: "chips ern-chips" },
        chip(d.ticker, d.name ?? ""),
        next ? chip(t("Próximo resultado", "Next results"), `${date(next.date)} · ${next.period ?? ""} · ${next.status}`, next.status === "oficial" ? "up" : "") : chip(t("Próximo resultado", "Next results"), "—"),
        st.lag_median != null ? chip(t("Prazo típico", "Typical lag"), `${num(st.lag_median, 0)} d`, "", t("Mediana de dias entre o fim do período e a divulgação", "Median days from period end to release")) : null,
        chip(`|d+1| ${t("médio", "avg")}`, pct(s1.mean_abs, 1), "", t("Movimento absoluto médio em excesso até d+1", "Average absolute excess move to d+1")),
        chip(t("d+1 médio", "avg d+1"), signed(s1.mean, 1), signClass(s1.mean)),
        chip(t("d+1 > 0", "d+1 > 0"), s1.pos == null ? "—" : `${pct(s1.pos, 0)} (${s1.n})`),
        chip(t("Regra", "Rule"), String(d.timing).toUpperCase(), "", d.timing_names?.[d.timing] ?? t("horário do 8-K", "8-K acceptance time"))),
      hint,
      el("div", { class: "sect" }, t("Próximos eventos", "Upcoming events")),
      d.upcoming?.length ? table(d.upcoming, upCols) : el("div", { class: "empty" }, t("Nenhum evento programado no horizonte.", "No scheduled events in the horizon.")),
      d.market === "BR" ? el("div", { class: "sect" }, t("Calendários entregues à CVM (IPE)", "Calendars filed with the CVM (IPE)")) : null,
      d.market === "BR" ? (d.calendars?.length ? table(d.calendars, calCols) : el("div", { class: "empty" }, t("Nenhum Calendário de Eventos Corporativos no IPE recente.", "No corporate events calendar in recent IPE filings."))) : null,
      aiBox,
      el("div", { class: "sect" }, t(`Divulgações passadas e reação (excesso sobre ${benchName})`, `Past releases and reaction (excess over ${benchName})`)),
      chartArea,
      d.history?.length ? table(d.history, histCols, { sortable: true }) : el("div", { class: "empty" }, t("Sem divulgações no período.", "No releases in the period.")),
      d.errors?.length ? el("div", { class: "note warn" }, d.errors.join(" · ")) : null,
      el("div", { class: "note" }, [...(d.notes ?? []), t(`Retornos do fechamento anterior ao dia 0 até o fechamento do dia indicado; excesso = ativo − ${benchName}. Preços: ${d.price_source ?? "—"}.`,
                                                        `Returns from the close before day 0 to the close of the given day; excess = security − ${benchName}. Prices: ${d.price_source ?? "—"}.`)].join(" ")));
    if (chartArea) {
      const chart = makeChart(v, chartBox);
      const pts = [...d.history].filter((h: any) => h.x1 != null && h.d0).sort((a: any, b: any) => (a.d0 < b.d0 ? -1 : 1));
      const hist = chart.addSeries(HistogramSeries, { priceFormat: { type: "custom", formatter: (x: number) => `${num(x, 1)}%`, minMove: 0.01 }, priceLineVisible: false });
      const paint = () => {
        const up = cssVar("--up"), down = cssVar("--down");
        hist.setData(pts.map((h: any) => ({ time: h.d0 as Time, value: h.x1 * 100, color: h.x1 >= 0 ? up : down })));
      };
      paint();
      themeChart(v, chart, paint);
      chart.timeScale().fitContent();
    }
    v.setExport(() => tableExport(`ern_${d.ticker}`, d.history ?? [], histCols.filter((c) => c.key !== "link")));
    v.subtitle(`${d.ticker}${d.name ? ` — ${d.name}` : ""}`);
    v.status({ source: us ? "Finnhub · SEC EDGAR 8-K 2.02" : t("CVM IPE · CVM ITR/DFP (DT_RECEB)", "CVM IPE · CVM ITR/DFP (DT_RECEB)"),
               base: `${years} · ${String(d.timing).toUpperCase()} · vs ${benchName}`, badge: "fresh", badgeText: t(`${d.history?.length ?? 0} divulgações`, `${d.history?.length ?? 0} releases`) });
  } catch (e) {
    showError(v, e);
  }
}

/** Opt-in AI reading of a calendar document: cost estimate first, then one call (cached per document and model). */
async function aiExtract(ticker: string, link: string, box: HTMLElement) {
  box.replaceChildren(el("div", { class: "note" }, t("estimando custo…", "estimating cost…")));
  try {
    const path = `/api/ern/${encodeURIComponent(ticker)}/extract`;
    const est = await post(path, { link });
    let d = est;
    if (est.estimate) {
      const ok = confirm(t(`Ler este calendário com IA (${est.model}, ${num(est.tokens, 0)} tokens de entrada) custa cerca de US$ ${num(est.est_usd, 3)}. Gasto hoje: US$ ${num(est.spent_today, 2)} de US$ ${num(est.budget_usd, 2)}. Continuar?`,
                           `Reading this calendar with AI (${est.model}, ${num(est.tokens, 0)} input tokens) costs about US$ ${num(est.est_usd, 3)}. Spent today: US$ ${num(est.spent_today, 2)} of US$ ${num(est.budget_usd, 2)}. Continue?`));
      if (!ok) return box.replaceChildren(el("div", { class: "note" }, t("cancelado — nada foi gasto", "cancelled — nothing spent")));
      box.replaceChildren(el("div", { class: "note" }, t("lendo o documento com IA…", "reading the document with AI…")));
      d = await post(path, { link, confirm: true });
    }
    const cols: Col<any>[] = [
      { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
      { key: "kind", label: t("Evento", "Event") },
      { key: "period", label: t("Período", "Period"), fmt: (x) => x ?? "—" },
      { key: "label", label: t("Descrição", "Description") },
    ];
    box.replaceChildren(
      el("div", { class: "sect" }, t(`Extração por IA — calendário ${d.ref_year} v${d.version}`, `AI extraction — calendar ${d.ref_year} v${d.version}`)),
      table(d.events ?? [], cols),
      el("div", { class: "note" }, `${d.model}${d.model_used && d.model_used !== d.model ? ` (${d.model_used})` : ""} · ${d.cached ? t("do cache, sem custo", "cached, no cost") : `US$ ${num(d.cost, 4)}`} · SHA-256 ${String(d.sha).slice(0, 12)} · ${d.note ?? ""} ${t("Quando o PDF não tem texto legível, o ERN passa a usar estas datas.", "When the PDF has no readable text, ERN uses these dates.")}`));
    if (!d.cached) toast(t(`IA: US$ ${num(d.cost, 4)}`, `AI: US$ ${num(d.cost, 4)}`));
  } catch (e) {
    box.replaceChildren(el("div", { class: "note warn" }, String((e as Error).message)));
  }
}

// ------------------------------------------------------------------ EVTS

const EV_PERIODS = ["1Y", "3Y", "5Y", "10Y"];
const T0 = Date.UTC(2001, 0, 1) / 1000;
const kTime = (k: number) => (T0 + (k + 1000) * 86400) as UTCTimestamp;
const timeK = (x: Time) => Math.round(((x as number) - T0) / 86400) - 1000;
const fmtK = (k: number) => (k === 0 ? "0" : k > 0 ? `+${k}` : String(k));

register({
  name: "EVTS",
  title: ["Estudo de evento", "Event study"],
  tails: [...TYPES, ...EV_PERIODS, "AMC", "BMO"],
  examples: ["EVTS PETR4 VALE3 ITUB4 WEGE3 FR", "EVTS PETR4 RES", "EVTS AAPL US MSFT US RES"],
  usage: "EVTS [TICKER …] [FR|CM|RES|DIV|USER …] [1Y|3Y|5Y|10Y] [W-2:10] [GAP<n>] [AMC|BMO] [AAAA-MM-DD | TICKER:AAAA-MM-DD …]",
  help: [
    "Estudo de evento com o modelo de mercado: para cada evento, α e β estimados contra o Ibovespa (SPY nos EUA) nos pregões [−250, −30] antes do dia 0; retorno anormal = retorno − (α + β·retorno do mercado); CAR = soma dos anormais nas janelas [−1,+1], [0,+5], [−5,+20] e numa janela própria (W-2:10). Eventos: FR = Fato Relevante e CM = Comunicado ao Mercado (CVM IPE; reapresentações não contam), RES = divulgações de resultados (ITR/DFP; EUA: 8-K item 2.02), DIV = datas ex de proventos, USER = datas digitadas (aplicadas a todos os tickers, ou TICKER:AAAA-MM-DD). Sem tickers, usa as listas do W. Agregado: CAR médio, mediana, t transversal, Patell Z e BMP t (CARs padronizados pela variância de previsão), % positivos com teste do sinal, e o caminho do CAR médio com faixa de ±1,96 erro-padrão. Dia 0: os arquivos da CVM não têm hora, então AMC (padrão) supõe divulgação após o fechamento — dia 0 = pregão seguinte; BMO = o próprio dia. Eventos do mesmo ticker a até GAP pregões (padrão 5) de um anterior são agrupados nele; dias sem negócio repetem o preço anterior; eventos sem negócio no dia 0 ou com menos de 100 pregões de estimação são descartados (motivo na tabela). Viés de sobrevivência: só tickers listados hoje. Clique num evento para abrir o documento.",
    "Market-model event study: for each event, α and β estimated against the Ibovespa (SPY in the US) over sessions [−250, −30] before day 0; abnormal return = return − (α + β·market return); CAR = sum of abnormal returns over [−1,+1], [0,+5], [−5,+20] and a custom window (W-2:10). Events: FR = material facts and CM = market notices (CVM IPE; re-filings excluded), RES = results releases (ITR/DFP; US: 8-K item 2.02), DIV = dividend ex-dates, USER = typed dates (applied to every ticker, or TICKER:YYYY-MM-DD). Without tickers it uses the W lists. Aggregate: mean CAR, median, cross-sectional t, Patell Z and BMP t (CARs standardised by the forecast variance), % positive with a sign test, and the mean CAR path with a ±1.96 standard-error band. Day 0: CVM files have no time of day, so AMC (default) assumes after the close — day 0 = next session; BMO = the same day. Events of the same ticker within GAP sessions (default 5) of an earlier one are merged into it; sessions without trades repeat the last price; events with no trade on day 0 or fewer than 100 estimation sessions are dropped (reason in the table). Survivorship bias: only tickers listed today. Click an event to open its document.",
  ],
  async render(v) {
    ensureStyle();
    const tails = v.ctx.tails;
    const winRe = /^W([+-]?\d+):([+-]?\d+)$/;
    const isDate = (x: string) => /^(?:[A-Z0-9.\-]+:)?\d{4}-\d{2}-\d{2}$/.test(x);
    const isOpt = (x: string) => TYPES.includes(x) || EV_PERIODS.includes(x) || ["AMC", "BMO"].includes(x) || winRe.test(x) || /^GAP\d+$/.test(x) || isDate(x);
    const typed = tickersIn(tails, isOpt);
    const tickers = typed.length ? typed : watchSet().filter((x) => x !== "DEMO3");
    const types = tails.filter((x) => TYPES.includes(x));
    const typesEff = types.length ? types : tails.some(isDate) ? ["USER"] : ["FR"];
    const period = tails.find((x) => EV_PERIODS.includes(x)) ?? "3Y";
    const timing = tails.includes("BMO") ? "bmo" : "amc";
    const wm = tails.map((x) => x.match(winRe)).find(Boolean);
    const win = wm ? `${wm[1]},${wm[2]}` : undefined;
    const gapTok = tails.find((x) => /^GAP\d+$/.test(x));
    const dates = tails.filter(isDate);
    const others = tails.filter((x) => !TYPES.includes(x) && !EV_PERIODS.includes(x) && !["AMC", "BMO"].includes(x));
    const go = (o: { types?: string[]; period?: string; timing?: string; win?: string | null }) => {
      const w = o.win === undefined ? (wm ? wm[0] : null) : o.win;
      v.retail([...others.filter((x) => !winRe.test(x)), ...(o.types ?? types), o.period ?? period, ...((o.timing ?? timing) === "bmo" ? ["BMO"] : []), ...(w ? [w] : [])]);
    };
    const toggle = (ty: string) => {
      const cur = types.length ? types : typesEff;
      const nextTypes = cur.includes(ty) ? cur.filter((x) => x !== ty) : [...cur, ty];
      go({ types: nextTypes.length ? nextTypes : [ty] });
    };
    const winInput = el("input", { class: "field sm ern-num", value: win ?? "", placeholder: "-2,10", title: t("Janela própria em pregões: início,fim (Enter)", "Custom window in sessions: start,end (Enter)") }) as HTMLInputElement;
    winInput.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const m = winInput.value.trim().match(/^\[?\s*([+-]?\d+)\s*[,:;]\s*([+-]?\d+)\s*\]?$/);
      go({ win: m ? `W${m[1]}:${m[2].replace("+", "")}` : null });
    });
    const input = el("input", { class: "field wide", value: typed.join(" "), placeholder: t("tickers (vazio = listas do W)", "tickers (empty = W lists)") }) as HTMLInputElement;
    input.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const keep = tails.filter((x) => isOpt(x));
      v.retail([...input.value.trim().toUpperCase().split(/[\s,;]+/).filter(Boolean), ...keep]);
    });
    v.tool.replaceChildren(
      ...TYPES.map((ty) => el("button", { class: `chip ${typesEff.includes(ty) ? "on" : ""}`, onclick: () => toggle(ty), title: t(TYPE_PT[ty][0], TYPE_PT[ty][1]) }, ty)),
      gap(),
      seg(...EV_PERIODS.map((p) => segBtn(p, p === period, () => go({ period: p })))),
      seg(segBtn("AMC", timing === "amc", () => go({ timing: "amc" }), t("Após o fechamento: dia 0 = pregão seguinte", "After the close: day 0 = next session")),
          segBtn("BMO", timing === "bmo", () => go({ timing: "bmo" }), t("Antes da abertura: dia 0 = o próprio dia", "Before the open: day 0 = the same day"))),
      gap(), el("span", { class: "cap" }, t("janela", "window")), winInput, input);
    if (!tickers.length) return emptyState(v, "Nenhum ticker — informe tickers ou adicione ativos ao W", "No tickers — type tickers or add securities to W", ["EVTS PETR4 VALE3 ITUB4 WEGE3 FR"]);
    const years = Number(period.replace("Y", ""));
    const to = new Date().toISOString().slice(0, 10);
    const from = new Date(Date.now() - years * 365.25 * 864e5).toISOString().slice(0, 10);
    loading(v, t("documentos da CVM (IPE), preços e Ibovespa", "CVM filings (IPE), prices and Ibovespa"));
    try {
      const d = await api(`/api/evts?${qs({ tickers: tickers.join(","), type: typesEff.join(","), from, to, win, timing,
                                             gap: gapTok ? gapTok.slice(3) : undefined, dates: dates.join(",") || undefined })}`, { signal: v.signal });
      const main = d.aggregate[0] ?? {};
      const statCols: Col<any>[] = [
        { key: "window", label: t("Janela", "Window"), fmt: (x) => (x === d.custom ? `${x} *` : x) },
        { key: "n", label: "N", num: true },
        { key: "mean", label: t("CAR médio", "Mean CAR"), num: true, heat: true, fmt: (x) => signed(x, 2) },
        { key: "median", label: t("Mediana", "Median"), num: true, fmt: (x) => signed(x, 2), cls: (x) => signClass(x) },
        { key: "sd", label: t("Desvio", "Std dev"), num: true, fmt: (x) => (x == null ? "—" : pct(x, 2)) },
        { key: "t", label: "t", num: true, fmt: (x) => (x == null ? "—" : num(x, 2)), cls: (x) => (x != null && Math.abs(x) >= 1.96 ? "up" : ""), headTitle: t("Média ÷ (desvio/√N): CARs independentes", "Mean ÷ (sd/√N): independent CARs") },
        { key: "p", label: "p", num: true, fmt: (x) => (x == null ? "—" : num(x, 3)) },
        { key: "patell_z", label: "Patell Z", num: true, fmt: (x) => (x == null ? "—" : num(x, 2)), cls: (x) => (x != null && Math.abs(x) >= 1.96 ? "up" : ""), headTitle: t("Soma dos CARs padronizados ÷ √Σ(T−2)/(T−4)", "Sum of standardised CARs ÷ √Σ(T−2)/(T−4)") },
        { key: "bmp_t", label: "BMP t", num: true, fmt: (x) => (x == null ? "—" : num(x, 2)), cls: (x) => (x != null && Math.abs(x) >= 1.96 ? "up" : ""), headTitle: t("Boehmer–Musumeci–Poulsen: t transversal dos CARs padronizados (robusto a aumento de variância no evento)", "Boehmer–Musumeci–Poulsen: cross-sectional t of standardised CARs (robust to event-induced variance)") },
        { key: "bmp_p", label: "p BMP", num: true, fmt: (x) => (x == null ? "—" : num(x, 3)) },
        { key: "pos", label: t("% > 0", "% > 0"), num: true, fmt: (x) => (x == null ? "—" : pct(x, 0)) },
        { key: "sign_z", label: t("Sinal z", "Sign z"), num: true, fmt: (x) => (x == null ? "—" : num(x, 2)), headTitle: t("Teste do sinal contra 50% positivos", "Sign test against 50% positive") },
      ];
      const tickCols: Col<any>[] = [
        { key: "ticker", label: "Ticker" },
        { key: "n", label: t("Eventos", "Events"), num: true },
        { key: "mean", label: `${t("CAR médio", "Mean CAR")} ${d.windows[0]}`, num: true, heat: true, fmt: (x) => signed(x, 2) },
        { key: "pos", label: t("% > 0", "% > 0"), num: true, fmt: (x) => (x == null ? "—" : pct(x, 0)) },
      ];
      const evRows = d.events.map((e: any) => ({ ...e, ...Object.fromEntries(d.windows.map((w: string) => [`car_${w}`, e.cars?.[w]?.car ?? null])) }));
      evRows.sort((a: any, b: any) => (a.date < b.date ? 1 : -1));
      const evCols: Col<any>[] = [
        { key: "ticker", label: "Ticker", width: "80px" },
        { key: "type", label: t("Tipo", "Type"), width: "50px", title: (r) => t(TYPE_PT[r.type]?.[0] ?? r.type, TYPE_PT[r.type]?.[1] ?? r.type) },
        { key: "date", label: t("Data", "Date"), fmt: (x) => date(x), width: "92px" },
        { key: "d0", label: t("Dia 0", "Day 0"), fmt: (x) => date(x), width: "92px" },
        { key: "subject", label: t("Assunto", "Subject"), fmt: (x, r) => `${x ?? ""}${r.n_docs > 1 ? ` (${r.n_docs})` : ""}`, title: (r) => (r.merged?.length ? t(`Agrupa: ${r.merged.join(", ")}`, `Merges: ${r.merged.join(", ")}`) : r.subject) },
        ...d.windows.map((w: string): Col<any> => ({ key: `car_${w}`, label: `CAR ${w}`, num: true, heat: true, fmt: (x) => signed(x, 1), width: "86px" })),
        { key: "beta", label: "β", num: true, fmt: (x) => (x == null ? "—" : num(x, 2)), width: "50px", headTitle: t("Beta da janela de estimação", "Estimation-window beta") },
        { key: "n_est", label: t("Est.", "Est."), num: true, width: "48px", headTitle: t("Pregões usados na estimação", "Sessions used in the estimation") },
        { key: "overlap", label: t("Sobrep.", "Overlap"), num: true, width: "56px", headTitle: t("Outros eventos do ticker dentro da janela mais longa", "Other events of the ticker inside the longest window") },
        { key: "reason", label: t("Status", "Status"), fmt: (x, r) => (r.status === "ok" ? "ok" : x), width: "120px" },
        { key: "link", label: "", fmt: (x, r) => docButton(v, x, { delivered: r.date, category: TYPE_PT[r.type]?.[0] ?? r.type, subject: `${r.ticker} — ${r.subject ?? ""}` }) ?? "", width: "40px" },
      ];
      // CAAR path (event time on the x axis) with a ±1.96 s.e. band and the daily AAR as bars.
      const box = el("div", { class: "ern-cbox" });
      const area = el("div", { class: "evts-chart" }, el("div", { class: "ern-chart-in" },
        el("div", { class: "ern-legend" }, t(`CAR médio (dia ${fmtK(d.path_range[0])} → dia k) · faixa ±1,96 e.p. · barras = AR médio do dia`,
                                                 `Mean CAR (day ${fmtK(d.path_range[0])} → day k) · ±1.96 s.e. band · bars = mean daily AR`)), box));
      const errs = Object.entries(d.errors ?? {});
      const drop = d.events.filter((e: any) => e.status !== "ok").length;
      fill(v.body,
        el("div", { class: "chips ern-chips" },
          chip(t("Eventos", "Events"), `${d.n_kept}`, "", t(`${d.n_merged} agrupados · ${drop} descartados`, `${d.n_merged} merged · ${drop} dropped`)),
          chip(`CAR ${main.window ?? ""}`, signed(main.mean, 2), signClass(main.mean)),
          chip("t", main.t == null ? "—" : `${num(main.t, 2)} (p ${num(main.p, 3)})`, main.t != null && Math.abs(main.t) >= 1.96 ? "up" : ""),
          chip("BMP", main.bmp_t == null ? "—" : num(main.bmp_t, 2)),
          chip(t("% > 0", "% > 0"), main.pos == null ? "—" : pct(main.pos, 0)),
          chip(t("Período", "Period"), `${date(d.from)} → ${date(d.to)}`),
          chip(t("Estimação", "Estimation"), `[${d.est[0]}, ${d.est[1]}]`),
          chip(t("Dia 0", "Day 0"), d.timing.toUpperCase())),
        el("div", { class: "sect" }, t("CAR por janela (todos os eventos)", "CAR by window (all events)")),
        table(d.aggregate, statCols),
        area,
        d.by_ticker.length > 1 ? el("div", { class: "sect" }, t("Por ticker", "By ticker")) : null,
        d.by_ticker.length > 1 ? table(d.by_ticker, tickCols, { sortable: true }) : null,
        el("div", { class: "sect" }, t(`Eventos (${d.events.length}) — clique para abrir o documento`, `Events (${d.events.length}) — click to open the document`)),
        evRows.length ? table(evRows, evCols, { sortable: true, fit: true, rowClass: (r) => (r.status === "ok" ? "" : "evts-drop"),
          onRow: (r) => { if (canView(r.link)) openDoc(v, { link: r.link, delivered: r.date, category: TYPE_PT[r.type]?.[0], subject: r.subject }, () => v.retail(v.ctx.tails)); } })
          : el("div", { class: "empty" }, t("Nenhum evento no período.", "No events in the period.")),
        errs.length ? el("div", { class: "note warn" }, errs.map(([k, e]) => `${k}: ${e}`).join(" · ")) : null,
        el("div", { class: "note" }, d.notes.join(" ")));
      if (d.path?.some((p: any) => p.caar != null)) {
        const chart = makeChart(v, box);
        chart.applyOptions({
          timeScale: { tickMarkFormatter: (x: Time) => fmtK(timeK(x)) },
          localization: { locale: "pt-BR", priceFormatter: (p: number) => `${num(p, 2)}%`, timeFormatter: (x: Time) => t(`dia ${fmtK(timeK(x))}`, `day ${fmtK(timeK(x))}`) },
        });
        const fmtP = { type: "custom" as const, formatter: (x: number) => `${num(x, 2)}%`, minMove: 0.01 };
        const pts = d.path.filter((p: any) => p.caar != null);
        const bars = chart.addSeries(HistogramSeries, { priceFormat: fmtP, priceLineVisible: false, lastValueVisible: false });
        const bands = [1, -1].map(() => chart.addSeries(LineSeries, { color: cssVar("--text-muted"), lineWidth: 1, lineStyle: 2, priceFormat: fmtP, priceLineVisible: false, lastValueVisible: false }));
        const caar = chart.addSeries(LineSeries, { color: cssVar("--accent"), lineWidth: 2, priceFormat: fmtP, priceLineVisible: false });
        const paint = () => {
          const up = cssVar("--up"), down = cssVar("--down");
          bars.setData(d.path.filter((p: any) => p.aar != null).map((p: any) => ({ time: kTime(p.k), value: p.aar * 100, color: p.aar >= 0 ? withAlpha(up, 0.55) : withAlpha(down, 0.55) })));
          [1, -1].forEach((sgn, i) => {
            bands[i].applyOptions({ color: cssVar("--text-muted") });
            bands[i].setData(pts.filter((p: any) => p.se != null).map((p: any) => ({ time: kTime(p.k), value: (p.caar + sgn * 1.96 * p.se) * 100 })));
          });
          caar.applyOptions({ color: cssVar("--accent") });
          caar.setData(pts.map((p: any) => ({ time: kTime(p.k), value: p.caar * 100 })));
        };
        paint();
        themeChart(v, chart, paint);
        chart.timeScale().fitContent();
      } else {
        area.replaceChildren(el("div", { class: "empty" }, t("Sem eventos com dados suficientes para o gráfico.", "No events with enough data for the chart.")));
      }
      v.setExport(() => tableExport(`evts_${typesEff.join("-")}_${period}`, evRows, evCols.filter((c) => c.key !== "link")));
      v.subtitle(`${typesEff.map((x) => t(TYPE_PT[x][0], TYPE_PT[x][1])).join(" + ")} · ${tickers.length > 5 ? `${tickers.length} ${t("ativos", "securities")}` : tickers.join(" ")}`);
      v.status({ source: t("CVM IPE / ITR / DFP · SEC 8-K · preços ajustados (brapi/Tiingo)", "CVM IPE / ITR / DFP · SEC 8-K · adjusted prices (brapi/Tiingo)"),
                 base: `${t("modelo de mercado", "market model")} [${d.est[0]}, ${d.est[1]}] · ${d.timing.toUpperCase()}`, ingested: d.generated_at,
                 badge: "fresh", badgeText: t(`${d.n_kept} eventos`, `${d.n_kept} events`) });
    } catch (e) {
      showError(v, e);
    }
  },
});
