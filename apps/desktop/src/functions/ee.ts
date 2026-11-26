// EE — Earnings & Estimates (worker: ee.py, GET /api/ee/<ticker>, /api/ee/<ticker>/comps): the last report, the next
// one, and what the analysts expect in between.
//   Overview: earnings history (next / prior announcement, average and implied 1-day move from ERNM), trailing and
//   forward 12M P/E and long-term growth, analyst coverage (buy / hold / sell, price, mean target); the consensus
//   overview — Current Period (the next period to report: the estimates) / Prior Period (the last reported one: actual vs
//   estimate, surprise, comps scorecard against same-sector peers, past surprises); earnings trends (estimate vs actual
//   by period, Q4s only), a written review, and the earnings estimates graph (consensus vs price, 90 days).
//   Estimates & Reported: the full tables.
// Consensus: Yahoo Finance (unofficial, personal use). Actuals on their stated basis: adjusted EPS from Yahoo; revenue,
// net income, operating profit, EBITDA and GAAP EPS from the filings (SEC / CVM, through EM).
// Tails: <TICKER> EE [Y]   (Y = fiscal years instead of quarters)
import "./ee.css";
import { LineSeries, type IChartApi, type Time } from "lightweight-charts";
import { api } from "../api";
import { register } from "../command";
import { big, date, num, pct, t } from "../format";
import { boxHead, box, kvRow, pageTabs } from "../screen";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, tableExport, type Col } from "../ui";
import { makeChart } from "./charts";
import { cssVar, onThemeChange } from "../design/theme";
import { withBar } from "./actbar";

type N = number | null;
interface Pt { date: string; value: number; kind?: string }
interface MetricBlock { current: N; low: N; high: N; analysts: N; year_ago: N; growth: N; up_30d?: N; down_30d?: N; points: Pt[] }
interface Period { key: string; rel: string; kind: "q" | "y"; end: string; fy: number; q: number | null; label: string; eps: MetricBlock; revenue: MetricBlock }
type FiledKey = "revenue" | "net_income" | "operating_profit" | "ebitda" | "eps_gaap";
interface Actual {
  end: string; reported: string | null; actual: N; estimate: N; estimate_source: string | null; surprise: N; label: string; q: number | null;
  revenue_estimate: N; revenue_estimate_as_of: string | null; filed: Record<FiledKey, N>; filed_source: Record<FiledKey, string | null>;
}
interface Annual { fy: number; label: string; end: string | null; actual: N; estimate: N; eps_gaap: N; revenue: N; revenue_estimate: N; analysts: N; rel?: string }
interface Data {
  ticker: string; symbol: string; market: string; name: string | null; currency: string | null; today: string;
  next: { date: string; end_window: string | null; estimated: boolean | null } | null; prior: string | null;
  valuation: { price: N; trailing_eps: N; trailing_pe: N; forward_eps: N; forward_pe: N; ltg: N; provider: { trailing_pe: N; forward_pe: N } };
  coverage: { buy: N; hold: N; sell: N; price: N; target_mean: N; target_low: N; target_high: N; analysts: N };
  periods: Period[]; actuals: Actual[]; annual: Annual[]; past_surprise: { beat: number; n: number };
  prices: { date: string; close: number }[]; price_source: string | null;
  sources: { consensus: string; actuals: string; prices: string | null }; source: string; ingested_at: string; stale: boolean;
  fixture: boolean; errors: string[]; filed: "done" | "pending" | "none";
}
interface Comps { group?: string | null; method?: string | null; n?: number; rank?: number; beat?: number; median?: number; error: string | null }

// Two passes: the consensus first (Yahoo, fast), then the same answer with the filings (?filed=1: the first CVM
// download of a company takes a minute or more); the panel re-renders when the second one lands.
const memo = new Map<string, { at: number; p: Promise<Data> }>();
const withFiled = new Map<string, { at: number; d: Data }>();
function load(ticker: string, refresh: boolean, filed = false): Promise<Data> {
  const k = `${ticker}|${filed ? 1 : 0}`;
  const hit = memo.get(k);
  if (!refresh && hit && Date.now() - hit.at < 5 * 60_000) return hit.p;
  const q = [refresh ? "refresh=1" : "", filed ? "filed=1" : ""].filter(Boolean).join("&");
  const p = api<Data>(`/api/ee/${encodeURIComponent(ticker)}${q ? `?${q}` : ""}`, { timeoutMs: filed ? 240_000 : 90_000 });
  memo.set(k, { at: Date.now(), p });
  p.catch(() => memo.delete(k));
  return p;
}

const eps = (x: N) => (x == null ? "—" : num(x, 3));
const money = (x: N) => (x == null ? "—" : big(x, 3));
const signedPct = (x: N, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const cls = (x: N) => (x == null ? "" : x > 0 ? "up" : x < 0 ? "down" : "");
const surprise = (a: N, e: N): N => (a == null || e == null || e <= 0 ? null : a / e - 1);
const MOVES = /^(Y|YEARS|ANUAL|FY)$/;

register({
  name: "EE",
  title: ["Resultados e estimativas", "Earnings & Estimates"],
  needsSecurity: true,
  tails: ["Y", "YEARS", "Q", "QUARTERS"],
  aliases: ["EEO"],
  usage: "<TICKER> EE [Y]",
  examples: ["AAPL.US EE", "PETR4 EE", "MSFT.US EE Y"],
  help: [
    "O último resultado, o próximo e o que os analistas esperam entre um e outro. As datas do próximo e do último anúncio, o "
    + "movimento médio e o implícito no dia (ERNM), o P/L dos últimos e dos próximos 12 meses. O consenso contra o realizado em LPA, "
    + "receita, lucro operacional e EBITDA, com a surpresa e como a empresa se saiu contra os pares do setor. A tendência dos "
    + "resultados (estimado × realizado por trimestre) e um resumo escrito do último resultado e do consenso atual. Alterne entre "
    + "trimestres e anos (Y), e vá a Estimativas e realizados para a tabela completa. Consenso: Yahoo Finance (não oficial, uso "
    + "pessoal); realizados na base declarada: LPA ajustado do Yahoo, o resto das demonstrações (SEC / CVM, via EM).",
    "The last report, the next one, and what the analysts expect in between. The next and prior announcement dates, the average "
    + "and implied move on the day (ERNM), and trailing and forward 12M P/E. The consensus overview sets actuals against estimates "
    + "for EPS, revenue, operating profit and EBITDA, with the surprise and how the company scored against its peers. Earnings "
    + "trends chart estimate against actual quarter by quarter, and a short written review says what the last report and the "
    + "current consensus amount to. Switch between quarters and years (Y), and to Estimates & Reported for the full table. "
    + "Consensus: Yahoo Finance (unofficial, personal use); actuals on their stated basis: adjusted EPS from Yahoo, the rest from "
    + "the filings (SEC / CVM, through EM).",
  ],
  async render(v: View) {
    const sec = v.ctx.security!;
    const years = v.ctx.tails.some((x) => MOVES.test(x.toUpperCase()));
    loading(v, "Yahoo Finance");
    let d: Data;
    const done = withFiled.get(sec);
    try { d = done && Date.now() - done.at < 5 * 60_000 ? done.d : await load(sec, false); } catch (e) { showError(v, e); return; }
    if (d.filed === "pending") {
      const tails = v.ctx.tails;
      load(sec, false, true).then((x) => {
        withFiled.set(sec, { at: Date.now(), d: x });
        if (!v.signal.aborted && v.body.isConnected) v.retail(tails);
      }).catch(() => { /* the consensus stays; the filed cells keep their dashes */ });
    }
    const short = d.ticker.replace(/\.(US|YF)$/, "");
    const cur = d.currency ?? "";

    // ---- periods of the two consensus tabs
    const curPeriod = d.periods.find((p) => p.rel === (years ? "0y" : "0q")) ?? null;
    const lastAct = d.actuals.length ? d.actuals[d.actuals.length - 1] : null;
    const lastYear = [...d.annual].reverse().find((r) => r.actual != null || r.eps_gaap != null) ?? null;
    const priorLabel = years ? lastYear?.label ?? "—" : lastAct?.label ?? "—";

    // ---- header
    const perSel = el("select", { class: "field sm ee-per", title: t("Periodicidade", "Periodicity"),
      onchange: (e: Event) => v.retail((e.target as HTMLSelectElement).value === "y" ? ["Y"] : []) },
      el("option", { value: "q", selected: !years }, t("Trimestres", "Quarters")),
      el("option", { value: "y", selected: years }, t("Anos", "Years")));
    const refBtn = el("button", { class: "ibtn sm", title: t("Buscar de novo no Yahoo (ignora o cache)", "Fetch again from Yahoo (skips the cache)"),
      onclick: async () => { withFiled.delete(sec); try { await load(sec, true); v.retail(v.ctx.tails); } catch (e) { showError(v, e); } } }, "↻");
    fill(v.tool, withBar(v, { sec, title: t("Resultados e estimativas", "Earnings & Estimates"), refresh: () => refBtn.click(), fns: [["EEG", t("Gráfico de estimativas", "Estimates graph")], ["EM", t("Matriz de resultados", "Earnings matrix")], ["ANR", t("Recomendações de analistas", "Analyst recommendations")], ["ERN", t("Calendário de resultados", "Earnings calendar")], ["EST", t("Suas estimativas", "Your estimates")], ["COMP", t("Empresas comparáveis", "Comparable companies")]] }, el("div", { class: "toolbar ee-tool" },
      el("span", { class: "ee-name" }, d.name ?? short),
      el("span", { class: "cap" }, t("Periodicidade", "Periodicity")), perSel,
      el("span", { class: "cap" }, t("Fonte", "Source")),
      el("span", { class: "ee-src" }, `${t("consenso Yahoo", "Yahoo consensus")} / ${d.market === "B3" ? "CVM" : d.market === "US" ? "SEC" : ""}${d.market === "B3" || d.market === "US" ? " + " : ""}${t("realizados Yahoo", "Yahoo actuals")}`),
      el("span", { class: "tb-spacer" }), el("span", { class: "cap" }, "Cur"), el("span", { class: "ee-cur" }, cur), refBtn)));

    // ---- lazy extras: ERNM moves, comps scorecard
    const avgMove = el("span", {}, "…");
    const compsCell = el("span", { class: "ee-muted" }, "…");
    api<any>(`/api/ernm/${encodeURIComponent(d.ticker)}`, { timeoutMs: 60_000 }).then((m) => {
      const a = m?.stats?.close?.mean_abs as N, i = m?.compare?.implied as N;
      avgMove.textContent = `${a == null ? "—" : pct(a, 2)} / ${i == null ? "—" : pct(i, 2)}`;
      avgMove.title = t(`${m?.stats?.close?.n ?? 0} resultados; implícito = straddle ATM ÷ spot (ERNM)`, `${m?.stats?.close?.n ?? 0} reports; implied = ATM straddle ÷ spot (ERNM)`);
    }).catch(() => { avgMove.textContent = "— / —"; });
    if (!years) {
      api<Comps>(`/api/ee/${encodeURIComponent(d.ticker)}/comps`, { timeoutMs: 120_000 }).then((c) => {
        if (c.rank == null || c.n == null) { compsCell.textContent = "—"; compsCell.title = c.error ?? ""; return; }
        compsCell.textContent = t(`${c.rank}º de ${c.n} · mediana ${signedPct(c.median ?? null, 1)}`, `#${c.rank} of ${c.n} · median ${signedPct(c.median ?? null, 1)}`);
        compsCell.title = t(`Surpresa de LPA contra os pares (${c.group ?? ""}); superou ${c.beat} deles`, `EPS surprise vs peers (${c.group ?? ""}); beat ${c.beat} of them`);
        compsCell.classList.remove("ee-muted");
      }).catch((e) => { compsCell.textContent = "—"; compsCell.title = e instanceof Error ? e.message : String(e); });
    } else compsCell.textContent = "—";

    const run = (fn: string) => () => v.run(`${sec} ${fn}`);

    // ---- top row
    const nextTxt = d.next ? el("span", {}, date(d.next.date), d.next.estimated ? el("span", { class: "ee-e", title: t("estimada, não confirmada pela empresa", "estimated, not confirmed by the company") }, " (E)") : null) : null;
    const hist = box(boxHead(null, t("Histórico de resultados", "Earnings History")),
      kvRow(t("Próximo anúncio", "Next Announcement"), nextTxt),
      kvRow(t("Anúncio anterior", "Prior Announcement"), d.prior ? date(d.prior) : null),
      kvRow(t("Mov. médio / implícito no dia", "Avg / Implied 1 Day Move"), avgMove));
    const val = d.valuation;
    const pe = (x: N, prov: N) => (x != null ? `${num(x, 2)}x` : prov != null ? `${num(prov, 2)}x*` : null);
    const cons = box(boxHead(null, t("Visão do consenso", "Consensus Overview")),
      kvRow(t("P/L 12M passados", "Trailing 12M P/E"), pe(val.trailing_pe, val.provider.trailing_pe), undefined,
        val.trailing_eps != null ? t(`preço ÷ LPA ajustado dos 4 últimos trimestres (${eps(val.trailing_eps)})`, `price ÷ last four quarters' adjusted EPS (${eps(val.trailing_eps)})`) : t("* do Yahoo", "* Yahoo's figure")),
      kvRow(t("P/L 12M à frente", "Forward 12M P/E"), pe(val.forward_pe, val.provider.forward_pe), undefined,
        val.forward_eps != null ? t(`preço ÷ LPA dos próximos 12 meses (${eps(val.forward_eps)}: ano corrente e próximo, pesados pelo tempo)`, `price ÷ next twelve months' EPS (${eps(val.forward_eps)}: this and next fiscal year, time-weighted)`) : t("* do Yahoo", "* Yahoo's figure")),
      kvRow(t("Cresc. LP est. (LPA)", "Est. LTG (EPS)"), val.ltg == null ? null : pct(val.ltg, 1)));
    const c = d.coverage;
    const covTitle = boxHead(null, t("Cobertura de analistas", "Analyst Coverage"), { label: "ANR", run: run("ANR") });
    const coverage = box(covTitle,
      kvRow(t("Compra / Neutro / Venda", "Buy / Hold / Sell"), c.buy == null ? null : `${c.buy}/${c.hold}/${c.sell}`),
      kvRow(t("Preço atual", "Current Price"), c.price == null ? null : num(c.price, 2)),
      kvRow(t("Preço-alvo", "Target Price"), c.target_mean == null ? null : num(c.target_mean, 2), undefined,
        c.target_low != null ? `${t("mín.", "low")} ${num(c.target_low, 2)} · ${t("máx.", "high")} ${num(c.target_high, 2)} · ${c.analysts ?? "?"} ${t("analistas", "analysts")}` : undefined));

    // ---- consensus overview (current / prior)
    const curLabel = curPeriod?.label ?? "—";
    let tab: "cur" | "prior" = "prior";
    const tblHost = el("div", { class: "ee-tbl" });
    const tabBtn = (k: "cur" | "prior", label: string) => el("button", { type: "button", class: `ee-ptab${tab === k ? " on" : ""}`, onclick: () => { tab = k; paintCons(); } }, label);
    const tabs = el("span", { class: "ee-ptabs" });
    const th = (s: string, n = false) => el("th", { class: n ? "n" : "" }, s);
    const td = (s: string | HTMLElement, c2 = "") => el("td", { class: `n ${c2}`.trim() }, s);
    const priorRows = (): HTMLElement[] => {
      if (years) {
        const r = lastYear;
        const rows: [string, N, N, (x: N) => string][] = [
          [t("LPA ajustado", "EPS, Adj."), r?.actual ?? null, null, eps], [t("LPA contábil", "EPS, GAAP"), r?.eps_gaap ?? null, null, eps],
          [t("Receita", "Revenue"), r?.revenue ?? null, null, money]];
        return rows.map(([m, a, e, f]) => el("tr", {}, el("td", {}, m), td(f(a), a != null ? "ee-act" : ""), td(f(e)), td(signedPct(surprise(a, e)), cls(surprise(a, e))), td("—"), td("—")));
      }
      const a = lastAct;
      const f = a?.filed;
      const revPast = d.actuals.filter((x) => x.revenue_estimate != null && x.filed.revenue != null);
      const revBeat = revPast.filter((x) => (x.filed.revenue as number) > (x.revenue_estimate as number)).length;
      const rows: [string, N, N, (x: N) => string, string | HTMLElement, string, string?][] = [
        [t("LPA ajustado", "EPS, Adj."), a?.actual ?? null, a?.estimate ?? null, eps, compsCell,
          d.past_surprise.n ? t(`Superou ${d.past_surprise.beat} de ${d.past_surprise.n}`, `Beat ${d.past_surprise.beat} of ${d.past_surprise.n}`) : "—",
          a?.estimate_source === "snapshot" ? t("estimativa do instantâneo local anterior ao anúncio", "estimate from the local snapshot before the report") : undefined],
        [t("LPA contábil", "EPS, GAAP"), f?.eps_gaap ?? null, null, eps, "—", "—"],
        [t("Receita", "Revenue"), f?.revenue ?? null, a?.revenue_estimate ?? null, money, "—",
          revPast.length ? t(`Superou ${revBeat} de ${revPast.length}`, `Beat ${revBeat} of ${revPast.length}`) : "—",
          a?.revenue_estimate_as_of ? t(`estimativa de ${date(a.revenue_estimate_as_of)} (instantâneo local)`, `estimate as of ${date(a.revenue_estimate_as_of)} (local snapshot)`) : undefined],
        [t("Lucro líquido", "Net Income, Reported"), f?.net_income ?? null, null, money, "—", "—"],
        [t("Lucro operacional", "Operating Profit"), f?.operating_profit ?? null, null, money, "—", "—"],
        ["EBITDA", f?.ebitda ?? null, null, money, "—", "—"]];
      const yf: (FiledKey | null)[] = [null, "eps_gaap", "revenue", "net_income", "operating_profit", "ebitda"];
      return rows.map(([m, av, ev, fm, comp, past, tip], i) => {
        const s = surprise(av, ev);
        const k = yf[i];
        const fromYahoo = !!(k && a?.filed_source[k] === "yahoo");
        return el("tr", {}, el("td", {}, m), el("td", { class: `n${av != null ? " ee-act" : ""}${fromYahoo ? " ee-yf" : ""}`,
          title: fromYahoo ? t("número do Yahoo (sem demonstração para o período)", "Yahoo's figure (no filing for the period)") : undefined }, fm(av)), el("td", { class: "n", title: tip }, fm(ev)),
          td(signedPct(s), cls(s)), el("td", { class: "ee-sc" }, comp), el("td", { class: "ee-past" }, past));
      });
    };
    const priorTable = () => el("table", { class: "grid ee-grid" },
      el("thead", {}, el("tr", {}, th(t("Medida", "Measure")), th(t("Realizado", "Actual"), true), th(t("Estimativa", "Estimate"), true),
        th(t("Surpresa", "Surprise"), true), th(t("Placar vs pares", "Comps Scorecard")), th(t("Surpresas passadas", "Past Surprise")))),
      el("tbody", {}, ...priorRows()));
    const curTable = () => {
      const p = curPeriod;
      const row = (m: string, b: MetricBlock | undefined, f: (x: N) => string) => el("tr", {}, el("td", {}, m), td(f(b?.current ?? null)),
        td(f(b?.low ?? null)), td(f(b?.high ?? null)), td(b?.analysts == null ? "—" : String(b.analysts)), td(f(b?.year_ago ?? null)),
        td(signedPct(b?.growth ?? null, 1), cls(b?.growth ?? null)),
        td(b?.up_30d == null && b?.down_30d == null ? "—" : `${b?.up_30d ?? 0} ↑ / ${b?.down_30d ?? 0} ↓`));
      return el("table", { class: "grid ee-grid" },
        el("thead", {}, el("tr", {}, th(t("Medida", "Measure")), th(t("Média", "Mean"), true), th(t("Mín.", "Low"), true), th(t("Máx.", "High"), true),
          th(t("Analistas", "# Analysts"), true), th(t("Ano anterior", "Year Ago"), true), th(t("Crescimento", "Growth"), true), th(t("Revisões 30d", "Revisions 30D"), true))),
        el("tbody", {}, row(t("LPA ajustado", "EPS, Adj."), p?.eps, eps), row(t("Receita", "Revenue"), p?.revenue, money)));
    };
    const paintCons = () => {
      fill(tabs, tabBtn("cur", t(`Período atual (${curLabel})`, `Current Period Overview (${curLabel})`)),
        tabBtn("prior", t(`Período anterior (${priorLabel})`, `Prior Period Analysis (${priorLabel})`)));
      fill(tblHost, tab === "cur" ? curTable() : priorTable());
    };
    paintCons();
    const consHead = el("div", { class: "sect scr-bh ee-chead" }, el("span", { class: "scr-bt" }, t("Visão do consenso", "Consensus Overview")), tabs);
    const consBig = box(consHead, tblHost, d.filed === "pending" ? el("div", { class: "ee-foot ee-wait" }, t(
      "Carregando as demonstrações (SEC / CVM)… a primeira vez de uma empresa pode levar um minuto.",
      "Loading the filings (SEC / CVM)… the first time for a company can take a minute.")) : null, el("div", { class: "ee-foot" }, t(
      "Realizados na base declarada. Consenso ausente e placares sem pares aparecem como —. Estimativas de receita só existem a partir dos instantâneos diários (EEG) tirados antes do anúncio.",
      "Actuals on their stated basis. Missing consensus and firm-level scorecards are shown as —. Revenue estimates exist only from the daily snapshots (EEG) taken before the report.")));

    // ---- earnings trends (bars)
    let q4only = false;
    const trendHost = el("div", { class: "ee-bars" });
    const trendBars = (): { label: string; est: N; act: N; q: number | null }[] => years
      ? d.annual.map((r) => ({ label: r.label, est: r.estimate, act: r.actual ?? r.eps_gaap, q: null }))
      : [...d.actuals.map((a) => ({ label: a.label, est: a.estimate, act: a.actual, q: a.q })),
         ...d.periods.filter((p) => p.kind === "q").map((p) => ({ label: p.label, est: p.eps.current, act: null, q: p.q }))];
    const paintTrend = () => {
      const bars = trendBars().filter((b) => !q4only || b.q === 4);
      fill(trendHost, barChart(bars, trendHost.clientWidth || 420, Math.max(180, trendHost.clientHeight || 200)));
    };
    let lastW = 0, lastH = 0;
    const ro = new ResizeObserver(() => {
      const w = trendHost.clientWidth, h = trendHost.clientHeight;
      if (w && (Math.abs(w - lastW) > 2 || Math.abs(h - lastH) > 2)) { lastW = w; lastH = h; paintTrend(); }
    });
    ro.observe(trendHost);
    v.onDispose(() => ro.disconnect());
    const q4 = years ? null : el("label", { class: "ee-chk" }, el("input", { type: "checkbox", onchange: (e: Event) => { q4only = (e.target as HTMLInputElement).checked; paintTrend(); } }), t("Só Q4", "Q4s Only"));
    paintTrend();
    const trends = box(boxHead(null, t("Tendência dos resultados", "Earnings Trends"), { label: "EM", run: run("EM") }),
      el("div", { class: "ee-tctl" }, q4,
        el("span", { class: "ee-lg" }, el("i", { class: "ee-sw est" }), t("LPA ajustado estimado", "Estimate EPS, Adj."), el("i", { class: "ee-sw act" }), t("Realizado", "Actual"))),
      trendHost,
      el("div", { class: "ee-foot" }, years ? t("LPA na base do provedor (ou contábil quando falta) · anos fiscais", "EPS on provider basis (GAAP where missing) · fiscal years")
        : t("LPA na base do provedor · trimestres divulgados e consenso à frente", "EPS on provider basis · Published quarters and forward consensus")));

    // ---- written review
    const y0 = d.periods.find((p) => p.rel === "0y");
    const strong = (s: string) => el("b", {}, s);
    const para = (...k: (string | HTMLElement)[]) => el("p", {}, ...k);
    const review: HTMLElement[] = [];
    if (lastAct && lastAct.actual != null) {
      const s = lastAct.surprise;
      review.push(lastAct.estimate != null
        ? para(t(`O último LPA divulgado (${lastAct.label}) foi `, `Latest reported EPS (${lastAct.label}) of `), strong(eps(lastAct.actual)),
          t(" contra consenso de ", " versus consensus of "), strong(eps(lastAct.estimate)),
          ` (${s == null ? "—" : `${pct(Math.abs(s), 2)} ${s >= 0 ? t("acima", "surprise") : t("abaixo", "shortfall")}`}).`)
        : para(t(`O último LPA divulgado (${lastAct.label}) foi `, `Latest reported EPS (${lastAct.label}) of `), strong(eps(lastAct.actual)), t(", sem consenso registrado.", ", with no consensus on record.")));
    }
    if (y0 && y0.eps.current != null) {
      const g = y0.eps.year_ago ? y0.eps.current / y0.eps.year_ago - 1 : null;
      review.push(para(t(`O consenso de LPA do ano fiscal corrente (${y0.label}) é `, `Current fiscal-year (${y0.label}) EPS consensus is `), strong(eps(y0.eps.current)),
        g == null ? "." : t(`, ${signedPct(g, 1)} sobre a base do ano anterior do provedor.`, `, ${signedPct(g, 1)} versus the provider's prior-year basis.`),
        y0.eps.analysts ? (y0.eps.analysts === 1 ? t(" Um analista contribui para a estimativa.", " One analyst contributes to this estimate.")
          : t(` ${y0.eps.analysts} analistas contribuem para a estimativa.`, ` ${y0.eps.analysts} analysts contribute to this estimate.`)) : ""));
    }
    if (c.target_mean != null && c.price) {
      const up = c.target_mean / c.price - 1;
      review.push(para(t("Preço-alvo médio dos analistas: ", "Mean analyst target: "), strong(num(c.target_mean, 2)),
        t(` (${signedPct(up, 1)} sobre o preço atual).`, ` (${signedPct(up, 1)} versus the current price).`)));
    }
    if (d.next) review.push(para(t("Próximo resultado: ", "Next report: "), strong(date(d.next.date)), d.next.estimated ? t(" (data estimada).", " (estimated date).") : "."));
    const reviewBox = box(boxHead(null, t("Revisão dos resultados", "Earnings Review")),
      el("div", { class: "ee-review" }, el("div", { class: "ee-rh" }, `${d.name ?? short} · ${t("Perspectiva de resultados", "Earnings Outlook")}`),
        ...(review.length ? review : [para(t("Sem dados publicados suficientes para um resumo.", "Not enough published data for a summary."))]),
        el("div", { class: "ee-foot" }, t("Resumo dos resultados publicados e dos dados de analistas (gerado sem IA).", "Summary of published earnings and analyst data (no AI)."))));

    // ---- earnings estimates graph (mini EEG)
    const gPeriods = d.periods.filter((p) => (years ? p.kind === "y" : true));
    let gKey = (gPeriods.find((p) => p.rel === (years ? "0y" : "0q")) ?? gPeriods[0])?.key ?? "";
    const gSel = el("select", { class: "field sm ee-gsel", onchange: (e: Event) => { gKey = (e.target as HTMLSelectElement).value; paintGraph(); } },
      ...gPeriods.map((p) => el("option", { value: p.key, selected: p.key === gKey }, p.label)));
    const gLegend = el("div", { class: "ee-glg" });
    const gBox = el("div", { class: "ee-gchart" });
    const graph = box(boxHead(null, t("Gráfico de estimativas", "Earnings Estimates Graph"), { label: "EEG", run: run("EEG") }),
      el("div", { class: "ee-gctl" }, el("span", { class: "cap" }, t("LPA / Preço · 90 dias", "EPS / Price · 90 days")), gSel), gLegend,
      el("div", { class: "ee-gplot" }, gBox),
      el("div", { class: "ee-foot" }, t("Instantâneos publicados do LPA · preço à esquerda / LPA à direita", "Published EPS snapshots · Price left / EPS right")));
    let chart: IChartApi | null = null;
    const paintGraph = () => {
      chart?.remove();
      chart = null;
      const p = gPeriods.find((x) => x.key === gKey);
      const start = new Date(Date.parse(`${d.today}T00:00:00Z`) - 90 * 864e5).toISOString().slice(0, 10);
      const ePts = (p?.eps.points ?? []).filter((x) => x.date >= start);
      const pPts = d.prices.filter((x) => x.date >= start);
      fill(gLegend,
        el("span", { class: "ee-li" }, el("i", { class: "ee-sw", style: { background: "var(--series-1)" } }), `${p?.label ?? ""} ${t("est.", "Est.")}`,
          el("b", {}, eps(ePts.length ? ePts[ePts.length - 1].value : null))),
        el("span", { class: "ee-li" }, el("i", { class: "ee-sw", style: { background: "var(--chart-line)" } }), t("Último preço", "Last Price"),
          el("b", {}, pPts.length ? num(pPts[pPts.length - 1].close, 2) : "—")));
      if (!ePts.length && !pPts.length) { fill(gBox, el("div", { class: "ee-empty" }, t("Sem pontos no período.", "No points in the period."))); return; }
      gBox.replaceChildren();
      const ch = chart = makeChart(v, gBox);
      ch.applyOptions({ leftPriceScale: { visible: pPts.length > 0 }, rightPriceScale: { visible: true, minimumWidth: 52 },
        timeScale: { fixLeftEdge: true, fixRightEdge: true } });
      const px = pPts.length ? ch.addSeries(LineSeries, { priceScaleId: "left", lineWidth: 1, priceLineVisible: false, crosshairMarkerVisible: false,
        priceFormat: { type: "custom", formatter: (x: number) => num(x, 2), minMove: 0.01 } }) : null;
      px?.setData(pPts.map((b) => ({ time: b.date as Time, value: b.close })));
      const es = ePts.length ? ch.addSeries(LineSeries, { priceScaleId: "right", lineWidth: 2, pointMarkersVisible: true, pointMarkersRadius: 3,
        priceLineVisible: false, priceFormat: { type: "custom", formatter: (x: number) => num(x, 2), minMove: 0.001 } }) : null;
      es?.setData(ePts.map((x) => ({ time: x.date as Time, value: x.value })));
      const paint = () => { px?.applyOptions({ color: cssVar("--chart-line") }); es?.applyOptions({ color: cssVar("--series-1") }); };
      paint();
      v.onDispose(onThemeChange(paint));
      ch.timeScale().fitContent();
    };
    v.onDispose(() => chart?.remove());

    // ---- pages
    const overview = () => {
      const page = el("div", { class: "ee" },
        el("div", { class: "ee-row3" }, hist, cons, coverage),
        consBig,
        el("div", { class: "ee-row3 ee-bottom" }, trends, reviewBox, graph),
        d.errors.length ? el("div", { class: "note info ee-notes" }, d.errors.join(" · ")) : null);
      requestAnimationFrame(() => paintGraph());
      return page;
    };
    const full = () => el("div", { class: "ee ee-full" }, reportedTable(d, years), estimatesTable(d, years));
    const pages = pageTabs(v, [
      { label: t("Visão geral", "Overview"), build: overview },
      { label: t("Estimativas e realizados", "Estimates & Reported"), build: full },
    ], { key: "ee" });
    fill(v.body, pages.el);

    // ---- status / export
    v.subtitle(`${d.name ?? d.ticker} · ${d.symbol}`);
    const exp = d.periods.map((p) => ({ period: p.label, end: p.end, eps: p.eps.current, eps_low: p.eps.low, eps_high: p.eps.high,
      eps_n: p.eps.analysts, revenue: p.revenue.current, actual: null as N, surprise: null as N, reported: null as string | null }));
    const rows = [...d.actuals.map((a) => ({ period: a.label, end: a.end, eps: a.estimate, eps_low: null, eps_high: null, eps_n: null,
      revenue: a.revenue_estimate, actual: a.actual, surprise: a.surprise, reported: a.reported })), ...exp];
    const cols: Col<(typeof rows)[number]>[] = [
      { key: "period", label: t("Período", "Period") }, { key: "end", label: t("Fim", "End") }, { key: "reported", label: t("Divulgação", "Reported") },
      { key: "eps", label: t("LPA estimado", "EPS estimate"), num: true }, { key: "actual", label: t("LPA realizado", "EPS actual"), num: true },
      { key: "surprise", label: t("Surpresa", "Surprise"), num: true }, { key: "eps_low", label: t("Mín.", "Low"), num: true },
      { key: "eps_high", label: t("Máx.", "High"), num: true }, { key: "eps_n", label: t("Analistas", "Analysts"), num: true },
      { key: "revenue", label: t("Receita estimada", "Revenue estimate"), num: true }];
    v.setExport(() => tableExport(`ee_${short}`, rows, cols));
    v.status({ source: `${d.sources.consensus} · ${t("realizados", "actuals")}: ${d.sources.actuals}${d.price_source ? ` · ${t("preço", "price")}: ${d.price_source}` : ""}`,
               ingested: d.ingested_at, base: cur, ...sourceBadge(d.source, d.ingested_at, 6 * 60, d.stale) });
  },
});

// ------------------------------------------------------------------ pieces

const SVG = "http://www.w3.org/2000/svg";
function svg<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number>, text?: string): SVGElementTagNameMap[K] {
  const n = document.createElementNS(SVG, tag);
  for (const [k, x] of Object.entries(attrs)) n.setAttribute(k, String(x));
  if (text != null) n.textContent = text;
  return n;
}

/** Estimate (muted) and actual (primary) bars per period, zero line, three value ticks. */
function barChart(bars: { label: string; est: N; act: N }[], W: number, H: number): HTMLElement | SVGElement {
  if (!bars.length) return el("div", { class: "ee-empty" }, t("Sem períodos.", "No periods."));
  const x0 = 44, x1 = W - 8, y0 = 10, y1 = H - 26;
  const vals = bars.flatMap((b) => [b.est, b.act]).filter((x): x is number => x != null);
  let lo = Math.min(0, ...vals), hi = Math.max(0, ...vals);
  if (hi === lo) hi = lo + 1;
  const pad = (hi - lo) * 0.08;
  lo = lo < 0 ? lo - pad : lo; hi += pad;
  const y = (x: number) => y1 - ((x - lo) / (hi - lo)) * (y1 - y0);
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: "ee-svg" });
  for (const v of [hi, (hi + lo) / 2, lo]) {
    root.append(svg("line", { x1: x0, x2: x1, y1: y(v), y2: y(v), class: "ee-grid" }));
    root.append(svg("text", { x: x0 - 6, y: y(v) + 4, "text-anchor": "end", class: "ee-axis" }, num(v, 2)));
  }
  root.append(svg("line", { x1: x0, x2: x1, y1: y(0), y2: y(0), class: "ee-zero" }));
  const slot = (x1 - x0) / bars.length;
  const bw = Math.min(16, slot * 0.32);
  bars.forEach((b, i) => {
    const cx = x0 + slot * (i + 0.5);
    const bar = (v: N, dx: number, c: string, what: string) => {
      if (v == null) return;
      const top = Math.min(y(v), y(0)), h = Math.max(1, Math.abs(y(v) - y(0)));
      const r = svg("rect", { x: cx + dx, y: top, width: bw, height: h, class: c });
      r.append(svg("title", {}, `${b.label} · ${what}: ${num(v, 3)}`));
      root.append(r);
    };
    bar(b.est, -bw - 1, "ee-bar est", t("estimado", "estimate"));
    bar(b.act, 1, "ee-bar act", t("realizado", "actual"));
    root.append(svg("text", { x: cx, y: H - 8, "text-anchor": "middle", class: "ee-axis" }, b.label.replace(/^Q(\d) FY(\d\d)$/, "Q$1 '$2")));
  });
  return root;
}

function reportedTable(d: Data, years: boolean): HTMLElement {
  const th = (s: string, n = true) => el("th", { class: n ? "n" : "" }, s);
  const td = (s: string, c = "") => el("td", { class: `n ${c}`.trim() }, s);
  if (years) {
    return el("div", {}, el("div", { class: "sect" }, t("Realizados (anos fiscais)", "Reported (fiscal years)")),
      el("table", { class: "grid ee-grid" },
        el("thead", {}, el("tr", {}, th(t("Ano", "Year"), false), th(t("Fim", "End"), false), th(t("LPA aj. realizado", "EPS Adj. actual")),
          th(t("LPA aj. estimado", "EPS Adj. estimate")), th(t("LPA contábil", "EPS GAAP")), th(t("Receita", "Revenue")), th(t("Receita estimada", "Revenue est.")))),
        el("tbody", {}, ...[...d.annual].reverse().map((r) => el("tr", {}, el("td", {}, r.label), el("td", {}, date(r.end)),
          td(eps(r.actual)), td(eps(r.estimate)), td(eps(r.eps_gaap)), td(money(r.revenue)), td(money(r.revenue_estimate)))))));
  }
  return el("div", {}, el("div", { class: "sect" }, t("Realizados (trimestres)", "Reported (quarters)")),
    el("table", { class: "grid ee-grid" },
      el("thead", {}, el("tr", {}, th(t("Período", "Period"), false), th(t("Fim", "End"), false), th(t("Divulgação", "Reported"), false),
        th(t("LPA aj. est.", "EPS Adj. est.")), th(t("LPA aj.", "EPS Adj.")), th(t("Surpresa", "Surprise")), th(t("LPA contábil", "EPS GAAP")),
        th(t("Receita est.", "Revenue est.")), th(t("Receita", "Revenue")), th(t("Surpresa", "Surprise")), th(t("Lucro líquido", "Net income")),
        th(t("Lucro oper.", "Op. profit")), th("EBITDA"))),
      el("tbody", {}, ...[...d.actuals].reverse().map((a) => {
        const rs = surprise(a.filed.revenue, a.revenue_estimate);
        const src = (k: FiledKey) => (a.filed_source[k] === "yahoo" ? "ee-yf" : "");
        return el("tr", {}, el("td", {}, a.label), el("td", {}, date(a.end)), el("td", {}, date(a.reported)),
          td(eps(a.estimate)), td(eps(a.actual), "ee-act"), td(signedPct(a.surprise), cls(a.surprise)), td(eps(a.filed.eps_gaap)),
          td(money(a.revenue_estimate)), td(money(a.filed.revenue), src("revenue")), td(signedPct(rs), cls(rs)),
          td(money(a.filed.net_income), src("net_income")), td(money(a.filed.operating_profit)), td(money(a.filed.ebitda)));
      }))),
    el("div", { class: "ee-foot" }, t("Itálico = número do Yahoo (sem demonstração para o período). Surpresa de receita só com instantâneo anterior ao anúncio.",
      "Italic = Yahoo's figure (no filing for the period). Revenue surprise only with a snapshot taken before the report.")));
}

function estimatesTable(d: Data, years: boolean): HTMLElement {
  const th = (s: string, n = true) => el("th", { class: n ? "n" : "" }, s);
  const td = (s: string, c = "") => el("td", { class: `n ${c}`.trim() }, s);
  const ps = d.periods.filter((p) => (years ? p.kind === "y" : true));
  return el("div", {}, el("div", { class: "sect" }, t("Estimativas (consenso Yahoo)", "Estimates (Yahoo consensus)")),
    el("table", { class: "grid ee-grid" },
      el("thead", {}, el("tr", {}, th(t("Período", "Period"), false), th(t("Fim", "End"), false), th(t("LPA médio", "EPS mean")), th(t("Mín.", "Low")),
        th(t("Máx.", "High")), th("#"), th(t("Ano ant.", "Year ago")), th(t("Cresc.", "Growth")), th("↑ 30d"), th("↓ 30d"),
        th(t("Receita média", "Revenue mean")), th(t("Mín.", "Low")), th(t("Máx.", "High")), th("#"), th(t("Cresc.", "Growth")))),
      el("tbody", {}, ...ps.map((p) => el("tr", {}, el("td", {}, p.label), el("td", {}, date(p.end)),
        td(eps(p.eps.current)), td(eps(p.eps.low)), td(eps(p.eps.high)), td(p.eps.analysts == null ? "—" : String(p.eps.analysts)),
        td(eps(p.eps.year_ago)), td(signedPct(p.eps.growth, 1), cls(p.eps.growth)),
        td(p.eps.up_30d == null ? "—" : String(p.eps.up_30d)), td(p.eps.down_30d == null ? "—" : String(p.eps.down_30d)),
        td(money(p.revenue.current)), td(money(p.revenue.low)), td(money(p.revenue.high)),
        td(p.revenue.analysts == null ? "—" : String(p.revenue.analysts)), td(signedPct(p.revenue.growth, 1), cls(p.revenue.growth)))))));
}
