// EE — Earnings & Estimates (worker: ee.py, GET /api/ee/<ticker>, /api/ee/<ticker>/comps), laid out as the terminal
// draws it (reference: the user's "VOLKSWAGEN AG EE" capture, 2026-12-13): the title line and quote rows (bbterm.ts,
// sechead.ts), the crimson bar, the company / Periodicity / Source / Cur line, three summaries (1 earnings history,
// 2 consensus, 3 analysts), 4 company financials (21 current period: estimate, 4-week change, growth against peers;
// 22 prior period: actual against estimate), and 5 earnings trends, 6 the written outlook, 7 the estimates graph.
// A row of the table (11 to 16) picks the measure the two charts show. "2) … | EEO" opens the full tables.
// Consensus: Yahoo Finance (unofficial, personal use); it covers EPS and revenue only. Actuals on their stated basis:
// adjusted EPS from Yahoo; revenue, net income, operating profit, EBITDA and GAAP EPS from the filings (SEC / CVM).
// Tails: <TICKER> EE [Q] [FULL]   (fiscal years by default; Q = quarters)
import "./ee.css";
import { api } from "../api";
import { register, secLabel } from "../command";
import { big, num, pct, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { actBtn, head, menuAct, numberKeys, pickField, redBar } from "../screen";
import { terminalChrome } from "../shell/bbterm";
import { securityHeader } from "../shell/sechead";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, tableExport, type Col } from "../ui";
import { estimateChart, shortDate, trendChart, type Bar, type N } from "./eeterm";

interface Pt { date: string; value: number; kind?: string }
interface MetricBlock { current: N; low: N; high: N; analysts: N; year_ago: N; growth: N; up_30d?: N; down_30d?: N; points: Pt[] }
interface Period { key: string; rel: string; kind: "q" | "y"; end: string; fy: number; q: number | null; label: string; eps: MetricBlock; revenue: MetricBlock }
type FiledKey = "revenue" | "net_income" | "operating_profit" | "ebitda" | "eps_gaap";
interface Actual {
  end: string; reported: string | null; actual: N; estimate: N; estimate_source: string | null; surprise: N; label: string; q: number | null;
  revenue_estimate: N; revenue_estimate_as_of: string | null; filed: Record<FiledKey, N>; filed_source: Record<FiledKey, string | null>;
}
interface Annual {
  fy: number; label: string; end: string | null; actual: N; estimate: N; eps_gaap: N; revenue: N; revenue_estimate: N; analysts: N; rel?: string;
  net_income?: N; operating_profit?: N; ebitda?: N;
}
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
type Growth = { eps: N; revenue: N };
interface Comps { group?: string | null; n?: number; rank?: number; beat?: number; median?: number; error: string | null; peers?: { symbol: string; growth?: Record<string, Growth> }[] }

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

const NA = "--";
const eps = (x: N) => (x == null ? NA : num(x, 3));
const money = (x: N) => (x == null ? NA : big(x, 3));
const signedPct = (x: N, d = 2) => (x == null ? NA : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const chgPct = (x: N, d = 2) => (x == null ? NA : pct(x, d));
const cls = (x: N) => (x == null || x === 0 ? "" : x > 0 ? "up" : "down");
const surprise = (a: N, e: N): N => (a == null || e == null || e <= 0 ? null : a / e - 1);
const QUARTERS = /^(Q|QUARTERS|TRI)$/;
const FULL = /^(FULL|EEO)$/;

/** The change of an estimate over four weeks: today's value against the last point at least 28 days old. */
function fourWeek(b: MetricBlock | undefined, today: string): N {
  if (!b || b.current == null) return null;
  const limit = new Date(Date.parse(`${today}T00:00:00Z`) - 28 * 864e5).toISOString().slice(0, 10);
  const old = [...(b.points ?? [])].reverse().find((p) => p.date <= limit);
  return old && old.value ? (b.current - old.value) / Math.abs(old.value) : null;
}

/** The peers' range of growth with their median (grey) and the company (amber). */
function peerBar(me: N, peers: number[]): HTMLElement | string {
  if (me == null || peers.length < 2) return NA;
  const xs = [...peers].sort((a, b) => a - b), mid = Math.floor(xs.length / 2);
  const median = xs.length % 2 ? xs[mid] : (xs[mid - 1] + xs[mid]) / 2;
  const lo = Math.min(xs[0], me), hi = Math.max(xs[xs.length - 1], me), span = hi - lo || 1;
  const at = (v: number) => `${(((v - lo) / span) * 100).toFixed(1)}%`;
  const rank = 1 + xs.filter((x) => x > me).length;
  return el("span", { class: "ee-peer", title: t(`${signedPct(me, 1)} · mediana dos pares ${signedPct(median, 1)} · ${rank}º de ${xs.length + 1}`,
    `${signedPct(me, 1)} · peer median ${signedPct(median, 1)} · #${rank} of ${xs.length + 1}`) },
    el("i", { class: "ee-pm", style: { left: at(median) } }), el("i", { class: "ee-pc", style: { left: at(me) } }));
}

register({
  name: "EE",
  title: ["Resultados e estimativas", "Earnings & Estimates"],
  needsSecurity: true,
  tails: ["Y", "YEARS", "Q", "QUARTERS", "FULL"],
  aliases: ["EEO"],
  usage: "<TICKER> EE [Q] [FULL]",
  examples: ["AAPL.US EE", "PETR4 EE", "MSFT.US EE Q"],
  help: [
    "O último resultado, o próximo e o que os analistas esperam entre um e outro, no leiaute do terminal: (1) histórico de "
    + "resultados (próximo e último anúncio, movimento médio e implícito no dia), (2) P/L dos últimos e dos próximos 12 meses e "
    + "crescimento de longo prazo, (3) cobertura de analistas; (4) as contas da empresa no período a divulgar (21: estimativa, "
    + "variação em 4 semanas, crescimento anual e contra os pares) e no último divulgado (22: realizado, estimativa, surpresa e "
    + "placar contra os pares). Um clique numa linha (ou 11 a 16) mostra a medida nos gráficos (5) de tendência e (7) de "
    + "estimativas; (6) é um resumo escrito sem IA. Anos fiscais por padrão; Q troca para trimestres, FULL (número 2) abre as "
    + "tabelas completas. O consenso é do Yahoo Finance (não oficial, uso pessoal) e só cobre LPA e receita; o resto aparece "
    + "como --. Realizados: LPA ajustado do Yahoo, o resto das demonstrações (SEC / CVM).",
    "The last report, the next one, and what the analysts expect in between, in the terminal's layout: (1) earnings history "
    + "(next and prior announcement, average and implied move on the day), (2) trailing and forward 12M P/E and long-term "
    + "growth, (3) analyst coverage; (4) company financials for the period still to report (21: estimate, 4-week change, growth "
    + "year on year and against peers) and the last reported one (22: actual, estimate, surprise and peer scorecard). Click a "
    + "row (or type 11 to 16) to show that measure in (5) the trends and (7) the estimates graph; (6) is a written outlook made "
    + "without AI. Fiscal years by default; Q switches to quarters, FULL (number 2) opens the full tables. Consensus is Yahoo "
    + "Finance (unofficial, personal use) and covers EPS and revenue only; the rest reads --. Actuals: adjusted EPS from Yahoo, "
    + "the rest from the filings (SEC / CVM).",
  ],
  async render(v: View) {
    const sec = v.ctx.security!;
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const years = !tails.some((x) => QUARTERS.test(x));
    const full = tails.some((x) => FULL.test(x));
    const go = (y: boolean, f: boolean) => v.retail([...(y ? [] : ["Q"]), ...(f ? ["FULL"] : [])]);
    const run = (fn: string) => () => v.run(`${sec} ${fn}`);
    // The frame is DESC's (shell/bbterm.css styles "des-term" panels); "ee-term" marks what ee.css draws over it.
    const chrome = terminalChrome(v, { cls: "des-term", key: /(Equity|Index|Comdty|Curncy|Crypto)$/.exec(secLabel(sec))?.[1] });
    const panel = v.header?.closest(".panel");
    panel?.classList.add("ee-term");
    v.onDispose(() => panel?.classList.remove("ee-term"));

    // ---- the crimson bar
    let site: string | null = null;
    const ir = (): MenuItem[] => [
      { label: t("Site da empresa", "Company website"), disabled: !site, run: () => site && window.open(site.startsWith("http") ? site : `https://${site}`, "_blank") },
      { label: t("Documentos arquivados (DOCS)", "Filed documents (DOCS)"), run: run("DOCS") },
      { label: t("Administração (MGMT)", "Management (MGMT)"), run: run("MGMT"), sep: true },
      { label: t("Eventos da empresa (CACS)", "Company events (CACS)"), run: run("CACS") },
      { label: t("Datas de resultado (ERN)", "Earnings dates (ERN)"), run: run("ERN") },
    ];
    const bar = () => redBar({ sec, acts: [actBtn(null, t("Alerta", "Alert"), () => v.run(`ALRT ${sec.replace(/\.(US|YF)$/, "")}`)),
      menuAct(98, t("Contato RI", "Contact IR"), ir, false)], right: [t("Resultados e Estimativas", "Earnings & Estimates")] });
    v.tool.replaceChildren(head(bar()));
    securityHeader(v, { sec, terminal: true });

    loading(v, "Yahoo Finance");
    let d: Data;
    const done = withFiled.get(sec);
    try { d = done && Date.now() - done.at < 5 * 60_000 ? done.d : await load(sec, false); } catch (e) { showError(v, e); return; }
    if (d.filed === "pending") {
      const now = v.ctx.tails;
      load(sec, false, true).then((x) => {
        withFiled.set(sec, { at: Date.now(), d: x });
        if (!v.signal.aborted && v.body.isConnected) v.retail(now);
      }).catch(() => { /* the consensus stays; the filed cells keep their dashes */ });
    }
    void api<{ company?: { weburl?: string; name?: string } }>(`/api/security/${sec}`, { signal: v.signal })
      .then((s) => { site = s.company?.weburl ?? null; }).catch(() => { /* the menu's site entry stays off */ });
    const short = d.ticker.replace(/\.(US|YF)$/, "");
    const name = d.name ?? short;
    const cur = d.currency ?? "";
    if (d.name) chrome.name(d.name);

    // ---- company · Periodicity · Source · Cur
    const periodicity = pickField(years ? t("Anuais", "Annuals") : t("Trimestrais", "Quarterly"), () => [
      { label: t("Anuais", "Annuals"), checked: years, run: () => go(true, full) },
      { label: t("Trimestrais", "Quarterly"), checked: !years, run: () => go(false, full) },
    ], "ee-per");
    const source = el("button", { type: "button", class: "ee-src", title: t(`Consenso: ${d.sources.consensus} · realizados: ${d.sources.actuals}`, `Consensus: ${d.sources.consensus} · actuals: ${d.sources.actuals}`),
      onclick: () => openMenu(source, [
        { label: t("Buscar de novo no Yahoo (ignora o cache)", "Fetch again from Yahoo (skips the cache)"),
          run: async () => { withFiled.delete(sec); try { await load(sec, true); go(years, full); } catch (e) { showError(v, e); } } },
        { label: full ? t("Visão geral", "Overview") : t("Estimativas e realizados (tabelas completas)", "Estimates & Reported (full tables)"), run: () => go(years, !full) },
      ], { plain: true, cls: "fa-menu" }) }, t("Consenso médio do Yahoo (não oficial)", "Yahoo Mean Consensus (unofficial)"));
    v.tool.replaceChildren(head(bar(), el("div", { class: "ee-line" },
      el("span", { class: "ee-co" }, name),
      el("span", { class: "ee-k" }, t("Periodicidade", "Periodicity")), periodicity,
      el("span", { class: "ee-k" }, t("Fonte", "Source")), source,
      el("span", { class: "ee-k" }, "Cur"), el("span", {}, cur || NA))));

    // ---- the period still to report and the last one reported
    const curPeriod = d.periods.find((p) => p.rel === (years ? "0y" : "0q")) ?? null;
    const lastAct = d.actuals.length ? d.actuals[d.actuals.length - 1] : null;
    const lastYear = [...d.annual].reverse().find((r) => r.actual != null || r.eps_gaap != null) ?? null;
    const yy = (n: number) => String(n % 100).padStart(2, "0");
    const perName = (q: number | null | undefined, fy: number | null | undefined) => (fy == null ? NA : years || !q ? `Yr/${yy(fy)}` : `Q${q}/${yy(fy)}`);
    const curName = perName(curPeriod?.q, curPeriod?.fy);
    const lastFy = lastAct ? /FY(\d\d)/.exec(lastAct.label)?.[1] : null;
    const priorName = years ? perName(null, lastYear?.fy) : lastAct && lastFy ? `Q${lastAct.q}/${lastFy}` : lastAct?.label ?? NA;

    // ---- section header: "1) Earnings History | ERN »"
    const nMark = (n: number) => el("span", { class: "ee-n" }, `${n})`);
    const hdr = (n: number, title: string, mnemonic: string, open: () => void) =>
      el("button", { type: "button", class: "ee-h", onclick: open }, nMark(n), el("span", { class: "ee-ht" }, title), el("i", {}, "|"), mnemonic, el("i", {}, "»"));
    const row = (k: string, val: string | HTMLElement | null, tip?: string) => el("div", { class: "ee-r", title: tip },
      el("span", { class: "ee-k" }, k), el("span", { class: `ee-v${val == null ? " missing" : ""}` }, val ?? NA));
    const avgMove = el("span", {}, "…");
    api<any>(`/api/ernm/${encodeURIComponent(d.ticker)}`, { timeoutMs: 60_000 }).then((m) => {
      const a = m?.stats?.close?.mean_abs as N, i = m?.compare?.implied as N;
      avgMove.textContent = `${a == null ? NA : pct(a, 2)} / ${i == null ? NA : pct(i, 2)}`;
      avgMove.title = t(`${m?.stats?.close?.n ?? 0} resultados; implícito = straddle ATM ÷ spot (ERNM)`, `${m?.stats?.close?.n ?? 0} reports; implied = ATM straddle ÷ spot (ERNM)`);
    }).catch(() => { avgMove.textContent = `${NA} / ${NA}`; });

    const nextMark = d.next?.estimated == null ? "" : d.next.estimated ? "(E)" : "(C)";
    const val = d.valuation;
    const pe = (x: N, prov: N) => (x != null ? num(x, 2) : prov != null ? `${num(prov, 2)}*` : null);
    const c = d.coverage;
    const top = el("div", { class: "ee-top" },
      el("section", {}, hdr(1, t("Histórico de Resultados", "Earnings History"), "ERN", run("ERN")),
        row(t("Próximo Anúncio", "Next Announcement"), d.next ? el("span", {}, el("span", { class: "ee-conf", title: d.next.estimated ? t("data estimada", "estimated date") : t("data confirmada", "confirmed date") }, nextMark), shortDate(d.next.date) ?? NA) : null),
        row(t("Anúncio Anterior", "Prior Announcement"), shortDate(d.prior)),
        row(t("Mov. Médio/Implícito 1 Dia", "Avg/Implied 1 Day Move"), avgMove)),
      el("section", {}, hdr(2, t("Visão do Consenso", "Consensus Overview"), "EEO", () => go(years, true)),
        row(t("P/L 12M Passados", "Trailing 12M P/E"), pe(val.trailing_pe, val.provider.trailing_pe),
          val.trailing_eps != null ? t(`preço ÷ LPA ajustado dos 4 últimos trimestres (${eps(val.trailing_eps)})`, `price ÷ last four quarters' adjusted EPS (${eps(val.trailing_eps)})`) : t("* do Yahoo", "* Yahoo's figure")),
        row(t("P/L 12M à Frente", "Forward 12M P/E"), pe(val.forward_pe, val.provider.forward_pe),
          val.forward_eps != null ? t(`preço ÷ LPA dos próximos 12 meses (${eps(val.forward_eps)}: ano corrente e próximo, pesados pelo tempo)`, `price ÷ next twelve months' EPS (${eps(val.forward_eps)}: this and next fiscal year, time-weighted)`) : t("* do Yahoo", "* Yahoo's figure")),
        row(t("Cresc. LP Est. (LPA)", "Est. LTG (EPS)"), val.ltg == null ? null : pct(val.ltg, 2))),
      el("section", {}, hdr(3, t("Cobertura de Analistas", "Analyst Coverage"), "ANR", run("ANR")),
        row(t("Compra/Neutro/Venda", "Buy/Hold/Sell"), c.buy == null ? null : `${c.buy}/${c.hold}/${c.sell}`),
        row(t("Preço Atual", "Current Price"), c.price == null ? null : num(c.price, 2)),
        row(t("Preço-Alvo", "Target Price"), c.target_mean == null ? null : num(c.target_mean, 2),
          c.target_low != null ? `${t("mín.", "low")} ${num(c.target_low, 2)} · ${t("máx.", "high")} ${num(c.target_high, 2)} · ${c.analysts ?? "?"} ${t("analistas", "analysts")}` : undefined)));

    // ---- 4) company financials
    type Key = "eps" | FiledKey;
    const measures: { key: Key; label: string; em: string; fmt: (x: N) => string; block?: "eps" | "revenue" }[] = [
      { key: "eps", label: t("LPA, Aj+", "EPS, Adj+"), em: "EPS", fmt: eps, block: "eps" },
      { key: "eps_gaap", label: t("LPA, Contábil", "EPS, GAAP"), em: "EPS", fmt: eps },
      { key: "revenue", label: t("Receita", "Revenue"), em: "SALES", fmt: money, block: "revenue" },
      { key: "net_income", label: t("Lucro Líquido, Contábil", "Net Income, GAAP"), em: "NI", fmt: money },
      { key: "operating_profit", label: t("Lucro Operacional", "Operating Profit"), em: "EBIT", fmt: money },
      { key: "ebitda", label: "EBITDA", em: "EBITDA", fmt: money },
    ];
    let sel = 0;
    let tab: "cur" | "prior" = "cur";
    let comps: Comps | null = null;
    const relKey = years ? "0y" : "0q";
    const revPast = d.actuals.filter((x) => x.revenue_estimate != null && x.filed.revenue != null);
    const past = (k: Key): string => {
      if (k === "eps") return d.past_surprise.n ? t(`Superou ${d.past_surprise.beat} de ${d.past_surprise.n}`, `Beat ${d.past_surprise.beat} of ${d.past_surprise.n}`) : NA;
      if (k !== "revenue" || !revPast.length) return NA;
      const beat = revPast.filter((x) => (x.filed.revenue as number) > (x.revenue_estimate as number)).length;
      return t(`Superou ${beat} de ${revPast.length}`, `Beat ${beat} of ${revPast.length}`);
    };
    const cell = (s: string | HTMLElement, c2 = "", tip?: string) => el("td", { class: s === NA ? `${c2} ee-na`.trim() : c2, title: tip }, s);
    const curCells = (m: (typeof measures)[number]): HTMLElement[] => {
      const b = m.block ? curPeriod?.[m.block] : undefined;
      const chg = fourWeek(b, d.today);
      const growth = b?.growth ?? (b?.current != null && b.year_ago ? b.current / b.year_ago - 1 : null);
      const peers = m.block ? (comps?.peers ?? []).map((p) => p.growth?.[relKey]?.[m.block!]).filter((x): x is number => x != null) : [];
      const tip = b && b.current != null ? [b.low != null ? `${t("mín.", "low")} ${m.fmt(b.low)} · ${t("máx.", "high")} ${m.fmt(b.high)}` : "",
        b.analysts != null ? `${b.analysts} ${t("analistas", "analysts")}` : "", b.year_ago != null ? `${t("ano anterior", "year ago")} ${m.fmt(b.year_ago)}` : "",
        b.up_30d != null || b.down_30d != null ? `${t("revisões 30d", "revisions 30D")} ${b.up_30d ?? 0}↑ ${b.down_30d ?? 0}↓` : ""].filter(Boolean).join(" · ")
        : m.block ? undefined : t("sem consenso nas fontes gratuitas", "no consensus in the free sources");
      return [cell(m.fmt(b?.current ?? null), "n", tip), cell(chgPct(chg), `n ${cls(chg)}`), cell(chgPct(growth), `n ${cls(growth)}`),
        cell(peerBar(growth, peers), "ee-gvp"), cell(past(m.key), "ee-past")];
    };
    const priorCells = (m: (typeof measures)[number]): HTMLElement[] => {
      let act: N = null, est: N = null, tip: string | undefined, yahoo = false;
      if (years) {
        const r = lastYear;
        act = m.key === "eps" ? r?.actual ?? null : r?.[m.key] ?? null;
        est = m.key === "eps" ? r?.estimate ?? null : m.key === "revenue" ? r?.revenue_estimate ?? null : null;
      } else {
        const a = lastAct;
        act = m.key === "eps" ? a?.actual ?? null : a?.filed[m.key] ?? null;
        est = m.key === "eps" ? a?.estimate ?? null : m.key === "revenue" ? a?.revenue_estimate ?? null : null;
        yahoo = m.key !== "eps" && a?.filed_source[m.key] === "yahoo";
        if (m.key === "eps" && a?.estimate_source === "snapshot") tip = t("estimativa do instantâneo local anterior ao anúncio", "estimate from the local snapshot before the report");
        if (m.key === "revenue" && a?.revenue_estimate_as_of) tip = t(`estimativa de ${shortDate(a.revenue_estimate_as_of)} (instantâneo local)`, `estimate as of ${shortDate(a.revenue_estimate_as_of)} (local snapshot)`);
      }
      const s = surprise(act, est);
      let score: string | HTMLElement = NA, scoreTip: string | undefined;
      if (m.key === "eps" && !years) {
        if (comps?.rank != null && comps.n != null) {
          score = t(`${comps.rank}º de ${comps.n} · mediana ${signedPct(comps.median ?? null, 1)}`, `#${comps.rank} of ${comps.n} · median ${signedPct(comps.median ?? null, 1)}`);
          scoreTip = t(`Surpresa de LPA contra os pares (${comps.group ?? ""}); superou ${comps.beat} deles`, `EPS surprise vs peers (${comps.group ?? ""}); beat ${comps.beat} of them`);
        } else { score = comps ? NA : "…"; scoreTip = comps?.error ?? undefined; }
      }
      return [cell(m.fmt(act), `n${yahoo ? " ee-yf" : ""}`, yahoo ? t("número do Yahoo (sem demonstração para o período)", "Yahoo's figure (no filing for the period)") : undefined),
        cell(m.fmt(est), "n", tip), cell(signedPct(s), `n ${cls(s)}`), cell(score, "ee-gvp", scoreTip), cell(past(m.key), "ee-past")];
    };
    const thead = el("thead");
    const tbody = el("tbody");
    const tabsHost = el("span", { class: "ee-tabs", role: "tablist" });
    const paintTable = () => {
      const tabBtn = (k: "cur" | "prior", n: number, label: string) => el("button", { type: "button", class: `ee-tab${tab === k ? " on" : ""}`, role: "tab",
        "aria-selected": String(tab === k), onclick: () => { tab = k; paintTable(); } }, nMark(n), label);
      fill(tabsHost, tabBtn("cur", 21, t(`Período Atual (${curName})`, `Current Period Overview (${curName})`)),
        tabBtn("prior", 22, t(`Período Anterior (${priorName})`, `Prior Period Analysis (${priorName})`)));
      const heads: [string, string][] = tab === "cur"
        ? [[`${curName} Est`, "n"], [t("Var. 4 Sem", "4Wk Chg"), "n"], [t("Cresc. Anual", "YoY Gr"), "n"], [t("Cresc. vs Pares", "Growth vs Peers"), ""], [t("Surpresas Passadas", "Past Surprise"), ""]]
        : [[`${priorName} ${t("Real.", "Act")}`, "n"], [t("Estimativa", "Estimate"), "n"], [t("Surpresa", "Surprise"), "n"], [t("Placar vs Pares", "Comps Scorecard"), ""], [t("Surpresas Passadas", "Past Surprise"), ""]];
      fill(thead, el("tr", {}, el("th", {}), el("th", {}, t("Medida", "Measure")), ...heads.map(([s, k]) => el("th", { class: k }, s))));
      fill(tbody, ...measures.map((m, i) => el("tr", { class: i === sel ? "on" : "", tabindex: "0", "aria-selected": String(i === sel),
        onclick: () => pick(i), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") { e.preventDefault(); pick(i); } } },
        el("td", { class: "ee-num" }, `${11 + i})`), el("td", { class: "ee-m" }, m.label), ...(tab === "cur" ? curCells(m) : priorCells(m)))));
    };
    const pick = (i: number) => { sel = i; paintTable(); paintTrend(); paintGraph(); };
    api<Comps>(`/api/ee/${encodeURIComponent(d.ticker)}/comps`, { timeoutMs: 120_000 }).then((x) => { comps = x; paintTable(); })
      .catch((e) => { comps = { error: e instanceof Error ? e.message : String(e) }; paintTable(); });
    const note = d.filed === "pending" ? t("Carregando as demonstrações (SEC / CVM)… a primeira vez de uma empresa pode levar um minuto.",
      "Loading the filings (SEC / CVM)… the first time for a company can take a minute.") : d.errors.join(" · ");
    const financials = el("section", { class: "ee-fin" },
      el("div", { class: "ee-finh" }, hdr(4, t("Contas da Empresa", "Company Financials"), "MODL", run("MODL")), tabsHost),
      el("div", { class: "ee-tblw" }, el("table", { class: "ee-tbl" },
        el("colgroup", {}, ...["num", "meas", "est", "chg", "yoy", "gvp", "past"].map((k) => el("col", { class: `ee-c-${k}` }))), thead, tbody)),
      note ? el("div", { class: "ee-note" }, note) : null);

    // ---- 5) earnings trends
    const trendHost = el("div", { class: "ee-plot" });
    const trendLegend = el("div", { class: "ee-lg" });
    let q4only = false;
    const trendBars = (): Bar[] => {
      const k = measures[sel].key;
      if (years) return d.annual.map((r) => ({
        label: String(r.fy),
        est: k === "eps" ? r.estimate : k === "revenue" ? r.revenue_estimate : null,
        act: k === "eps" ? r.actual ?? r.eps_gaap : r[k] ?? null,
        gaap: k === "eps" && r.actual == null && r.eps_gaap != null,
      }));
      const lab = (s: string) => s.replace(/^Q(\d) FY(\d\d)$/, "Q$1/$2");
      return [...d.actuals.map((a) => ({ label: lab(a.label), q: a.q, est: k === "eps" ? a.estimate : k === "revenue" ? a.revenue_estimate : null,
        act: k === "eps" ? a.actual : a.filed[k] })),
        ...d.periods.filter((p) => p.kind === "q").map((p) => ({ label: lab(p.label), q: p.q, est: k === "eps" ? p.eps.current : k === "revenue" ? p.revenue.current : null, act: null as N }))]
        .filter((b) => !q4only || b.q === 4);
    };
    const fontPx = (n: HTMLElement) => parseFloat(getComputedStyle(n).fontSize) || 10;
    const paintTrend = () => {
      const bars = trendBars();
      const label = measures[sel].label.replace("+", "");
      const gaap = bars.some((b) => b.gaap);
      fill(trendLegend, el("span", {}, el("i", { class: "ee-sw est" }), `${t("Estimado", "Estimate")} ${label}`),
        el("span", {}, el("i", { class: "ee-sw act" }), `${t("Realizado", "Actual")} ${label}`),
        gaap ? el("span", {}, el("i", { class: "ee-sw gaap" }), t("Realizado contábil", "Actual, GAAP")) : null,
        years ? null : el("label", {}, el("input", { type: "checkbox", checked: q4only, onchange: (e: Event) => { q4only = (e.target as HTMLInputElement).checked; paintTrend(); } }), t("Só Q4", "Q4s Only")));
      if (trendHost.clientWidth) trendHost.replaceChildren(trendChart(bars, trendHost.clientWidth, trendHost.clientHeight, fontPx(trendHost)));
    };
    const trends = el("section", { class: "ee-sec" }, hdr(5, t("Tendência dos Resultados", "Earnings Trends"), "EM", () => v.run(`${sec} EM ${measures[sel].em}`)),
      el("div", { class: "ee-chart" }, trendHost, trendLegend));

    // ---- 6) the written outlook (from the numbers on this screen; no AI)
    const review: string[] = [];
    const lastS = lastAct?.surprise ?? null;
    const y0 = d.periods.find((p) => p.rel === "0y");
    if (lastAct && lastAct.actual != null) {
      review.push(lastAct.estimate != null
        ? t(`O LPA de ${lastAct.label} foi ${eps(lastAct.actual)} contra consenso de ${eps(lastAct.estimate)}, ${lastS == null ? NA : `${pct(Math.abs(lastS), 1)} ${lastS >= 0 ? "acima" : "abaixo"}`}.`,
            `${lastAct.label} EPS was ${eps(lastAct.actual)} against a consensus of ${eps(lastAct.estimate)}, ${lastS == null ? NA : `${pct(Math.abs(lastS), 1)} ${lastS >= 0 ? "above" : "below"}`}.`)
        : t(`O LPA de ${lastAct.label} foi ${eps(lastAct.actual)}, sem consenso registrado.`, `${lastAct.label} EPS was ${eps(lastAct.actual)}, with no consensus on record.`));
    }
    if (d.past_surprise.n) review.push(t(`A empresa superou o consenso de LPA em ${d.past_surprise.beat} dos últimos ${d.past_surprise.n} resultados.`,
      `The company beat EPS consensus in ${d.past_surprise.beat} of the last ${d.past_surprise.n} reports.`));
    if (y0 && y0.eps.current != null) {
      const g = y0.eps.year_ago ? y0.eps.current / y0.eps.year_ago - 1 : null;
      review.push(t(`O consenso de LPA para ${y0.label} é ${eps(y0.eps.current)}${g == null ? "" : `, ${signedPct(g, 1)} sobre o ano anterior`}${y0.eps.analysts ? `, com ${y0.eps.analysts} analistas` : ""}.`,
        `Consensus puts ${y0.label} EPS at ${eps(y0.eps.current)}${g == null ? "" : `, ${signedPct(g, 1)} on the year before`}${y0.eps.analysts ? `, from ${y0.eps.analysts} analysts` : ""}.`));
      if (y0.eps.up_30d != null || y0.eps.down_30d != null) review.push(t(`Em 30 dias, ${y0.eps.up_30d ?? 0} revisões para cima e ${y0.eps.down_30d ?? 0} para baixo.`,
        `Over 30 days there were ${y0.eps.up_30d ?? 0} upward revisions and ${y0.eps.down_30d ?? 0} downward.`));
    }
    if (y0 && y0.revenue.current != null) review.push(t(`A receita esperada é ${money(y0.revenue.current)} ${cur}${y0.revenue.growth == null ? "" : ` (${signedPct(y0.revenue.growth, 1)})`}.`,
      `Revenue is expected at ${cur} ${money(y0.revenue.current)}${y0.revenue.growth == null ? "" : ` (${signedPct(y0.revenue.growth, 1)})`}.`));
    if (c.target_mean != null && c.price) review.push(t(`O preço-alvo médio, ${num(c.target_mean, 2)}, está ${signedPct(c.target_mean / c.price - 1, 1)} em relação ao preço atual.`,
      `The mean target price, ${num(c.target_mean, 2)}, is ${signedPct(c.target_mean / c.price - 1, 1)} from the current price.`));
    if (d.next) review.push(t(`Próximo resultado em ${shortDate(d.next.date)}${d.next.estimated ? " (data estimada)" : ""}.`, `The next report is due ${shortDate(d.next.date)}${d.next.estimated ? " (estimated date)" : ""}.`));
    const headline = [
      lastAct && lastS != null ? t(`${name}: ${lastAct.label} ${lastS >= 0 ? "supera" : "fica abaixo do"} consenso`, `${name}'s ${lastAct.label} ${lastS >= 0 ? "Beat" : "Miss"}`) : name,
      y0?.eps.current != null ? t(`LPA de ${y0.label} esperado em ${eps(y0.eps.current)}`, `${y0.label} EPS Seen at ${eps(y0.eps.current)}`) : null,
    ].filter(Boolean).join(", ");
    const bi = el("section", { class: "ee-sec" }, hdr(6, t("Inteligência de Resultados", "Earnings Intelligence"), "BI", run("BI")),
      el("div", { class: "ee-bi", title: t("Resumo dos dados publicados desta tela, gerado sem IA", "Summary of the published data on this screen, written without AI") },
        el("p", { class: "ee-bih" }, `${headline}: ${t("Perspectiva de Resultados", "Earnings Outlook")}`),
        el("p", { class: "ee-bit" }, review.length
          ? `${lastAct ? t(`Perspectiva após ${lastAct.label}: `, `Post-${lastAct.label} Earnings Outlook: `) : ""}${review.join(" ")}`
          : t("Sem dados publicados suficientes para um resumo.", "Not enough published data for a summary."))));

    // ---- 7) earnings estimates graph
    const gPeriods = d.periods.filter((p) => (years ? p.kind === "y" : p.kind === "q"));
    let gKey = (gPeriods.find((p) => p.rel === relKey) ?? gPeriods[0])?.key ?? "";
    const gHost = el("div", { class: "ee-plot" });
    const gLegend = el("div", { class: "ee-lg" });
    const paintGraph = () => {
      const metric = measures[sel].block ?? "eps";
      const what = metric === "eps" ? t("LPA, Aj", "EPS, Adj") : t("Receita", "Revenue");
      const fmt = metric === "eps" ? (x: N) => (x == null ? NA : num(x, 2)) : money;
      const p = gPeriods.find((x) => x.key === gKey);
      const start = new Date(Date.parse(`${d.today}T00:00:00Z`) - 400 * 864e5).toISOString().slice(0, 10);
      const est = (p?.[metric].points ?? []).filter((x) => x.date >= start);
      const price = d.prices.filter((x) => x.date >= start).map((x) => ({ date: x.date, value: x.close }));
      const which = el("button", { type: "button", class: "ee-which", "aria-haspopup": "menu", title: t("Escolher o período", "Pick the period"),
        onclick: () => openMenu(which, gPeriods.map((x): MenuItem => ({ label: perName(x.q, x.fy), checked: x.key === gKey, run: () => { gKey = x.key; paintGraph(); } })), { plain: true, cls: "fa-menu" }) },
        `${perName(p?.q, p?.fy).replace("/", " ")} ${what} ${t("Estimado", "Estimate")}`);
      fill(gLegend,
        el("span", {}, el("i", { class: "ee-sw red" }), which, el("b", {}, fmt(est.length ? est[est.length - 1].value : p?.[metric].current ?? null))),
        el("span", {}, el("i", { class: "ee-sw white" }), t("Preço", "Price"), el("b", {}, price.length ? num(price[price.length - 1].value, 2) : NA)));
      if (!gHost.clientWidth) return;
      const flags = d.actuals.filter((a) => a.reported).map((a) => ({ date: a.reported!, good: a.surprise == null ? null : a.surprise >= 0,
        tip: `${shortDate(a.reported)} · ${a.label} · ${t("LPA", "EPS")} ${eps(a.actual)} · ${t("surpresa", "surprise")} ${signedPct(a.surprise)}` }));
      gHost.replaceChildren(estimateChart(price, est, flags, gHost.clientWidth, gHost.clientHeight, fontPx(gHost)));
    };
    const graph = el("section", { class: "ee-sec" }, hdr(7, t("Gráfico de Estimativas", "Earnings Estimates Graph"), "EEG", run("EEG")),
      el("div", { class: "ee-chart" }, gHost, gLegend));

    // ---- the page: the overview, or the full tables (2 / EEO / FULL)
    paintTable();
    const overview = () => el("div", { class: "ee-page" }, top, financials, el("div", { class: "ee-bottom" }, trends, bi, graph));
    const fullPage = () => el("div", { class: "ee-page ee-full" },
      el("button", { type: "button", class: "ee-h ee-back", onclick: () => go(years, false) }, el("i", {}, "«"), t("Visão geral", "Overview")),
      reportedTable(d, years), estimatesTable(d, years),
      note ? el("div", { class: "ee-note" }, note) : null);
    fill(v.body, el("div", { class: "ee" }, full ? fullPage() : overview()));
    if (!full) {
      let size = "";
      const ro = new ResizeObserver(() => requestAnimationFrame(() => {
        const next = `${trendHost.clientWidth}x${trendHost.clientHeight}|${gHost.clientWidth}x${gHost.clientHeight}`;
        if (next !== size && trendHost.clientWidth) { size = next; paintTrend(); paintGraph(); }
      }));
      ro.observe(trendHost);
      ro.observe(gHost);
      v.onDispose(() => ro.disconnect());
      paintTrend();
      paintGraph();
    }

    // ---- "<n> <GO>"
    const keys: Record<number, () => void> = {
      1: run("ERN"), 2: () => go(years, true), 3: run("ANR"), 4: run("MODL"), 5: () => v.run(`${sec} EM ${measures[sel].em}`), 6: run("BI"), 7: run("EEG"),
      ...Object.fromEntries(measures.map((_, i) => [11 + i, () => pick(i)])),
      21: () => { tab = "cur"; paintTable(); }, 22: () => { tab = "prior"; paintTable(); },
    };
    numberKeys(v, (n) => {
      // 98 opens a menu: after numberKeys has closed the menus of the number just typed.
      if (n === 98) { setTimeout(() => (v.tool.querySelector('[data-n="98"]') as HTMLElement | null)?.click()); return true; }
      if (full || !keys[n]) return false;
      keys[n]();
      return true;
    });

    // ---- status / export
    v.subtitle(`${name} · ${d.symbol}`);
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

// ------------------------------------------------------------------ the full tables (EEO)

/** A full table under its title strip, with the dashboard's ink. */
function wide(title: string, heads: string[], texts: number, rows: HTMLElement[], note?: string): HTMLElement {
  return el("section", {}, el("div", { class: "ee-band" }, title),
    el("div", { class: "ee-tblw" }, el("table", { class: "ee-tbl ee-wide" },
      el("thead", {}, el("tr", {}, ...heads.map((s, i) => el("th", { class: i < texts ? "" : "n" }, s)))), el("tbody", {}, ...rows))),
    note ? el("div", { class: "ee-note" }, note) : null);
}
const tdText = (s: string) => el("td", { class: "ee-m" }, s);
const tdNum = (s: string, c = "") => el("td", { class: `n ${c}`.trim() }, s);

function reportedTable(d: Data, years: boolean): HTMLElement {
  if (years) {
    return wide(t("Realizados (anos fiscais)", "Reported (fiscal years)"), [t("Ano", "Year"), t("Fim", "End"), t("LPA aj. realizado", "EPS Adj. actual"),
      t("LPA aj. estimado", "EPS Adj. estimate"), t("LPA contábil", "EPS GAAP"), t("Receita", "Revenue"), t("Receita estimada", "Revenue est."),
      t("Lucro líquido", "Net income"), t("Lucro oper.", "Op. profit"), "EBITDA"], 2,
      [...d.annual].reverse().map((r) => el("tr", {}, tdText(r.label), tdText(shortDate(r.end) ?? NA), tdNum(eps(r.actual)), tdNum(eps(r.estimate)),
        tdNum(eps(r.eps_gaap)), tdNum(money(r.revenue)), tdNum(money(r.revenue_estimate)), tdNum(money(r.net_income ?? null)),
        tdNum(money(r.operating_profit ?? null)), tdNum(money(r.ebitda ?? null)))));
  }
  return wide(t("Realizados (trimestres)", "Reported (quarters)"), [t("Período", "Period"), t("Fim", "End"), t("Divulgação", "Reported"),
    t("LPA aj. est.", "EPS Adj. est."), t("LPA aj.", "EPS Adj."), t("Surpresa", "Surprise"), t("LPA contábil", "EPS GAAP"), t("Receita est.", "Revenue est."),
    t("Receita", "Revenue"), t("Surpresa", "Surprise"), t("Lucro líquido", "Net income"), t("Lucro oper.", "Op. profit"), "EBITDA"], 3,
    [...d.actuals].reverse().map((a) => {
      const rs = surprise(a.filed.revenue, a.revenue_estimate);
      const src = (k: FiledKey) => (a.filed_source[k] === "yahoo" ? "ee-yf" : "");
      return el("tr", {}, tdText(a.label), tdText(shortDate(a.end) ?? NA), tdText(shortDate(a.reported) ?? NA),
        tdNum(eps(a.estimate)), tdNum(eps(a.actual)), tdNum(signedPct(a.surprise), cls(a.surprise)), tdNum(eps(a.filed.eps_gaap)),
        tdNum(money(a.revenue_estimate)), tdNum(money(a.filed.revenue), src("revenue")), tdNum(signedPct(rs), cls(rs)),
        tdNum(money(a.filed.net_income), src("net_income")), tdNum(money(a.filed.operating_profit)), tdNum(money(a.filed.ebitda)));
    }),
    t("Itálico = número do Yahoo (sem demonstração para o período). Surpresa de receita só com instantâneo anterior ao anúncio.",
      "Italic = Yahoo's figure (no filing for the period). Revenue surprise only with a snapshot taken before the report."));
}

function estimatesTable(d: Data, years: boolean): HTMLElement {
  const ps = d.periods.filter((p) => (years ? p.kind === "y" : true));
  return wide(t("Estimativas (consenso Yahoo)", "Estimates (Yahoo consensus)"), [t("Período", "Period"), t("Fim", "End"), t("LPA médio", "EPS mean"),
    t("Mín.", "Low"), t("Máx.", "High"), "#", t("Ano ant.", "Year ago"), t("Cresc.", "Growth"), "↑ 30d", "↓ 30d", t("Receita média", "Revenue mean"),
    t("Mín.", "Low"), t("Máx.", "High"), "#", t("Cresc.", "Growth")], 2,
    ps.map((p) => el("tr", {}, tdText(p.label), tdText(shortDate(p.end) ?? NA),
      tdNum(eps(p.eps.current)), tdNum(eps(p.eps.low)), tdNum(eps(p.eps.high)), tdNum(p.eps.analysts == null ? NA : String(p.eps.analysts)),
      tdNum(eps(p.eps.year_ago)), tdNum(signedPct(p.eps.growth, 1), cls(p.eps.growth)),
      tdNum(p.eps.up_30d == null ? NA : String(p.eps.up_30d)), tdNum(p.eps.down_30d == null ? NA : String(p.eps.down_30d)),
      tdNum(money(p.revenue.current)), tdNum(money(p.revenue.low)), tdNum(money(p.revenue.high)),
      tdNum(p.revenue.analysts == null ? NA : String(p.revenue.analysts)), tdNum(signedPct(p.revenue.growth, 1), cls(p.revenue.growth)))));
}
