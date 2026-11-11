// ALGO (LEAN): run QuantConnect LEAN Python algorithms on PersonalBB data (worker algo.py + the lean/ engine).
// Catalogue page: the built-in strategies (FinceptTerminal's LEAN set, classified runnable / intraday-on-daily / not
// runnable with the reason) and the user's own files (STATE_DIR/algos/*.py), with search and a category filter.
// Strategy page ("ALGO <name>"): amber parameter fields (start, end, cash, symbol substitution such as SPY → BOVA11,
// fill rule, fees, benchmark), a Run button with progress (a worker job polled until done), and the results in
// numbered tabs — Summary (QuantStats-style metrics vs the benchmark, drawdowns, monthly table), Chart (equity vs
// benchmark, drawdown, holdings, rolling, the strategy's own self.plot charts), Trades (round trips, fills, final
// holdings), Logs and the read-only Code. Parameters live in the tails, so a configured run is a command line:
//   ALGO MOVINGAVERAGECROSSALGORITHM SUB=SPY:PETR4 START=2018-01-01 CASH=100000 FILL=CLOSE FEES=ZERO RUN
import { LineSeries, type IChartApi, type Time } from "lightweight-charts";
import { api, post, qs } from "../api";
import { register } from "../command";
import { date, num, pct, signClass, t } from "../format";
import { closeMenu } from "../menus";
import { actBtn, head, pageTabs, pickField, redBar, subsRow, tabsRow } from "../screen";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, table, tableExport, toast, type Col } from "../ui";
import { cssVar, makeChart } from "./charts";
import { themedChart, tokenSeries } from "./seriespaint";
import "./algo.css";

type Any = any;  // worker payloads (algo.py / lean/engine.py result) are plain JSON

const KV = /^(START|END|CASH|SUB|FILL|FEES|BENCH|UNIV|OPTREQ|Q|CAT)=(.*)$/;
const POOLS: [id: string, pt: string, en: string][] = [
  ["", "Universo auto (US100 em USD, IBOV em BRL)", "Auto universe (US100 in USD, IBOV in BRL)"],
  ["US100", "US100 — grandes empresas dos EUA (lista fixa de hoje)", "US100 — large US companies (today's fixed list)"],
  ["IBOV", "IBOV — membros de hoje (MEMB)", "IBOV — today's members (MEMB)"], ["IBXX", "IBrX 100 — membros de hoje", "IBrX 100 — today's members"],
  ["SMLL", "Small Cap — membros de hoje", "Small Cap — today's members"], ["IDIV", "IDIV — membros de hoje", "IDIV — today's members"],
  ["B3PIT", "B3 ponto no tempo (CVM, preços locais)", "B3 point in time (CVM, local prices)"],
];
const FILTERS: [tail: string, pt: string, en: string][] = [
  ["ALL", "Todos", "All"], ["RUNNABLE", "Executáveis", "Runnable"], ["MINE", "Meus", "Mine"], ["BLOCKED", "Não executáveis", "Not runnable"],
];

interface Opts {
  name?: string; start?: string; end?: string; cash?: string; subs: Record<string, string>; fill?: string; fees?: string;
  bench?: string; univ?: string; optreq?: string; run: boolean; filter: string; q?: string; cat?: string;
}

function parseTails(tails: string[]): Opts {
  const o: Opts = { subs: {}, run: false, filter: "ALL" };
  for (const raw of tails) {
    const x = raw.trim();
    const m = x.toUpperCase().match(KV);
    if (m) {
      const val = x.slice(m[1].length + 1);
      if (m[1] === "SUB") {
        for (const pair of val.split(",")) {
          const [a, b] = pair.split(/[:>]/);
          if (a && b) o.subs[a.toUpperCase()] = b.toUpperCase();
        }
      } else (o as Any)[m[1].toLowerCase()] = val;
    } else if (x.toUpperCase() === "RUN") o.run = true;
    else if (FILTERS.some((f) => f[0] === x.toUpperCase())) o.filter = x.toUpperCase();
    else if (!o.name) o.name = x;
  }
  return o;
}

function toTails(o: Opts): string[] {
  const out: string[] = [];
  if (o.name) out.push(o.name);
  const kv: [keyof Opts, string][] = [["start", "START"], ["end", "END"], ["cash", "CASH"], ["fill", "FILL"], ["fees", "FEES"], ["bench", "BENCH"],
    ["univ", "UNIV"], ["optreq", "OPTREQ"]];
  for (const [k, tok] of kv) if (o[k]) out.push(`${tok}=${o[k]}`);
  const subs = Object.entries(o.subs).filter(([, b]) => b);
  if (subs.length) out.push(`SUB=${subs.map(([a, b]) => `${a}:${b}`).join(",")}`);
  if (!o.name) {
    if (o.filter !== "ALL") out.push(o.filter);
    if (o.q) out.push(`Q=${o.q}`);
    if (o.cat) out.push(`CAT=${o.cat}`);
  }
  return out;
}

const signed = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const n2 = (x: number | null | undefined) => (x == null || !isFinite(x) ? "—" : num(x, 2));
const money = (x: number | null | undefined) => (x == null ? "—" : num(x, 2));
const statusText = (s: string | undefined) =>
  s === "runnable" ? t("executável", "runnable") : s === "intraday" ? t("diário (intradiário)", "daily (intraday)")
    : s === "unknown" ? t("não testado", "untested") : t("não executável", "not runnable");

register({
  name: "ALGO",
  aliases: ["LEAN", "QC"],
  title: ["Algoritmos LEAN (QuantConnect)", "LEAN algorithms (QuantConnect)"],
  tails: ["RUN", ...FILTERS.map((f) => f[0])],
  usage: "ALGO [<strategy>] [START=AAAA-MM-DD] [END=…] [CASH=100000] [SUB=SPY:BOVA11,QQQ:IVVB11] [FILL=OPEN|CLOSE] [FEES=AUTO|ZERO] [BENCH=<id>] [UNIV=US100|IBOV|IBXX|SMLL|B3PIT] [OPTREQ=120] [RUN]",
  examples: ["ALGO", "ALGO MOVINGAVERAGECROSSALGORITHM", "ALGO MACDTRENDALGORITHM SUB=SPY:BOVA11 RUN"],
  help: [
    "Roda algoritmos Python no formato do QuantConnect LEAN (from AlgorithmImports import *, class X(QCAlgorithm)) sobre os dados do PersonalBB, em barras diárias. O catálogo traz os algoritmos do FinceptTerminal classificados: executáveis (ações/ETFs/câmbio/cripto/índices em diário), 'diário (intradiário)' (pedem minuto/hora — rodam em barras diárias, com aviso) e não executáveis (opções dos EUA, futuros, universos de dados próprios, bibliotecas como scipy/sklearn — com o motivo). Universos dinâmicos (add_universe coarse/fine, universe.etf) rodam sobre US100 (lista fixa de grandes empresas dos EUA), membros de índices B3 do MEMB (composição de hoje) ou o universo ponto no tempo da CVM (UNIV=); fundamentos (P/L, P/VPA, ROE, margens, receita…) vêm da CVM (DFP/ITR, pela data de recebimento) e da SEC (companyfacts, pela data de arquivamento); opções B3 (add_option) usam as cadeias da brapi Pro e Black-Scholes, com exercício na data de vencimento. Seus algoritmos ficam na pasta algos do estado (botão 'Copiar para minha pasta' para editar um do catálogo; edite no seu editor ou num notebook NB). Parâmetros sem editar o código: início/fim, caixa, substituição de símbolo (rodar uma estratégia de SPY em PETR4 ou BOVA11: SUB=SPY:BOVA11), execução (abertura do pregão seguinte, padrão, sem olhar o futuro; ou fechamento do mesmo pregão, otimista), custos (Interactive Brokers p/ EUA, emolumentos B3 0,03%, cripto 0,1%, câmbio 0,2 bp; ou zero) e benchmark (padrão SPY em USD, Ibovespa em BRL; CDI como taxa livre de risco em BRL). Preços ajustados por proventos e desdobramentos (sem eventos de dividendo). Resultados: métricas no estilo QuantStats contra o benchmark, quedas, tabela mensal, janelas móveis, operações, ordens, posições ao longo do tempo, gráficos do próprio algoritmo (self.plot) e logs; guardados por (código, parâmetros, motor, dia); reaproveitados só se os hashes dos dados de entrada ainda conferirem.",
    "Runs QuantConnect LEAN-style Python algorithms (from AlgorithmImports import *, class X(QCAlgorithm)) on PersonalBB data, on daily bars. The catalogue lists FinceptTerminal's algorithms, classified: runnable (equities/ETFs/forex/crypto/indices on daily data), 'daily (intraday)' (they ask for minute/hour data — run on daily bars, with a warning) and not runnable (US options, futures, custom-data universes, libraries such as scipy/sklearn — with the reason). Dynamic universes (add_universe coarse/fine, universe.etf) run on US100 (a fixed list of large US companies), B3 index members from MEMB (today's composition) or CVM's point-in-time universe (UNIV=); fundamentals (PE, PB, ROE, margins, revenue…) come from CVM (DFP/ITR, by receipt date) and the SEC (companyfacts, by filing date); B3 options (add_option) use brapi Pro chains and Black-Scholes, exercised at expiry. Your own algorithms live in the state's algos folder ('Copy to my folder' to edit a catalogue one; edit in your editor or an NB notebook). Parameters without editing code: start/end, cash, symbol substitution (run a SPY strategy on PETR4 or BOVA11: SUB=SPY:BOVA11), fills (next session's open, default, no look-ahead; or the same session's close, optimistic), fees (Interactive Brokers for the US, B3 fees 0.03%, crypto 0.1%, FX 0.2 bp; or zero) and benchmark (default SPY in USD, Ibovespa in BRL; CDI as the risk-free rate in BRL). Prices are adjusted for dividends and splits (no dividend events). Results: QuantStats-style metrics vs the benchmark, drawdowns, monthly table, rolling windows, trades, orders, holdings over time, the algorithm's own charts (self.plot) and logs; cached by (code, parameters, engine, day); reused only if the input data's hashes still match.",
  ],
  async render(v) {
    const o = parseTails(v.ctx.tails);
    if (!o.name && v.ctx.security) o.q = v.ctx.security;
    if (o.name) return strategyPage(v, o);
    return cataloguePage(v, o);
  },
});

// ------------------------------------------------------------------ catalogue

async function cataloguePage(v: View, o: Opts) {
  const go = (p: Partial<Opts>) => v.retail(toTails({ ...o, ...p, name: undefined }));
  const search = el("input", { class: "field al-q", value: o.q ?? "", placeholder: t("buscar nome, descrição, símbolo…", "search name, description, symbol…"),
    spellcheck: "false" }) as HTMLInputElement;
  search.addEventListener("keydown", (e) => { if (e.key === "Enter") go({ q: search.value.trim() || undefined }); });
  loading(v, t("catálogo de algoritmos", "algorithm catalogue"));
  let d: Any;
  try {
    d = await api(`/api/algo/catalogue?${qs({ q: o.q, category: o.cat })}`, { signal: v.signal });
  } catch (e) {
    return showError(v, e);
  }
  const cats: [string, number][] = d.categories ?? [];
  const catField = pickField(o.cat ?? t("Todas as categorias", "All categories"), () => [
    { label: t("Todas as categorias", "All categories"), run: () => go({ cat: undefined }) },
    ...cats.map(([c, n]) => ({ label: `${c} (${n})`, run: () => go({ cat: c }) })),
  ], "al-cat");
  v.tool.replaceChildren(head(
    redBar({ acts: [actBtn(1, t("Atualizar", "Refresh"), () => v.retail(v.ctx.tails))],
      right: [t("ALGO — algoritmos LEAN sobre dados PersonalBB", "ALGO — LEAN algorithms on PersonalBB data")] }),
    el("div", { class: "fa-line" }, el("span", { class: "fa-lbl" }, t("Buscar", "Search")), search,
      el("span", { class: "fa-lbl" }, t("Categoria", "Category")), catField,
      el("span", { class: "fa-gap" }),
      el("span", { class: "fa-note" }, d.counts ? t(`${d.counts.runnable} de ${d.counts.total} executáveis · verificado ${date(d.built)}`,
        `${d.counts.runnable} of ${d.counts.total} runnable · checked ${date(d.built)}`) : "")),
    tabsRow(FILTERS.map((f, i) => ({ label: t(f[1], f[2]), n: i + 1, on: o.filter === f[0], run: () => go({ filter: f[0] }) })))));
  let rows: Any[] = d.strategies ?? [];
  if (o.filter === "RUNNABLE") rows = rows.filter((r) => r.runnable !== false);
  else if (o.filter === "BLOCKED") rows = rows.filter((r) => r.runnable === false);
  else if (o.filter === "MINE") rows = rows.filter((r) => r.source === "user");
  const cols: Col<Any>[] = [
    { key: "name", label: t("Algoritmo", "Algorithm"), fmt: (x, r) => el("span", { class: r.source === "user" ? "al-mine" : "" }, x),
      title: (r) => r.origin ?? r.id },
    { key: "category", label: t("Categoria", "Category") },
    { key: "status", label: t("Situação", "Status"), fmt: (x) => statusText(x),
      cls: (x) => (x === "runnable" ? "al-ok" : x === "intraday" ? "al-warn" : x === "unknown" ? "" : "al-no"),
      title: (r) => r.reason ?? (r.status === "intraday" ? t(`pede ${String(r.resolution).toLowerCase()} — roda em barras diárias`, `asks for ${String(r.resolution).toLowerCase()} — runs on daily bars`) : undefined) },
    { key: "symbols", label: t("Símbolos", "Symbols"), fmt: (x) => (x?.length ? x.slice(0, 6).join(" ") + (x.length > 6 ? " …" : "") : "—"),
      raw: (r) => (r.symbols ?? []).join(" ") },
    { key: "lc_total", label: t("Teste ao vivo", "Live check"), num: true, raw: (r) => r.live_check?.total ?? null,
      fmt: (_x, r) => (r.live_check ? signed(r.live_check.total) : "—"), cls: (_x, r) => signClass(r.live_check?.total),
      headTitle: t("Retorno total no teste curto de verificação do catálogo (não é recomendação)", "Total return in the catalogue's short verification run (not a recommendation)") },
    { key: "description", label: t("Descrição / motivo", "Description / reason"), fmt: (x, r) => (r.runnable === false && r.reason ? `⚠ ${r.reason}` : x ?? ""),
      raw: (r) => r.description ?? r.reason ?? "" },
  ];
  if (!rows.length) return emptyState(v, "Nenhum algoritmo encontrado", "No algorithm found", ["ALGO", "ALGO RUNNABLE"]);
  fill(v.body,
    table(rows, cols, { sortable: true, numbered: true, fit: true, onRow: (r) => v.retail([r.source === "user" ? `U:${r.name}` : r.name]) }),
    el("div", { class: "note al-note" },
      t(`Seus algoritmos: ${d.user_dir} (arquivos .py; aparecem aqui com “Meus”). Fonte do catálogo: ${d.source ?? "—"}.`,
        `Your algorithms: ${d.user_dir} (.py files; listed under “Mine”). Catalogue source: ${d.source ?? "—"}.`)));
  v.setExport(() => tableExport("algo_catalogue", rows, cols));
  v.status({ source: t("catálogo local (strategies/catalogue.json) + pasta do usuário", "local catalogue (strategies/catalogue.json) + user folder"),
             base: `${rows.length} ${t("algoritmos", "algorithms")}`, badge: "fresh", badgeText: t("local", "local") });
}

// ------------------------------------------------------------------ strategy page

function sid(name: string) {
  return /^U:/i.test(name) ? `u:${name.slice(2)}` : `b:${name}`;
}

async function strategyPage(v: View, o: Opts) {
  loading(v, t("algoritmo", "algorithm"));
  let info: Any;
  try {
    info = await resolveStrategy(v, o.name!);
  } catch (e) {
    return showError(v, e);
  }
  const s = info.strategy;
  const id: string = s.id;
  const go = (p: Partial<Opts>) => v.retail(toTails({ ...o, ...p }));
  const inp = (val: string | undefined, ph: string, title: string, on: (x: string | undefined) => void, cls = "") => {
    const e = el("input", { class: `field al-in ${cls}`, value: val ?? "", placeholder: ph, title, spellcheck: "false" }) as HTMLInputElement;
    const fire = () => { const x = e.value.trim(); if (x !== (val ?? "")) on(x || undefined); };
    e.addEventListener("keydown", (ev) => { if (ev.key === "Enter") fire(); });
    e.addEventListener("change", fire);
    return e;
  };
  const lbl = (x: string) => el("span", { class: "fa-lbl" }, x);
  const symbols: string[] = (s.symbols ?? []).slice(0, 8);
  const subFields = symbols.map((sym) => el("span", { class: "al-pair" }, lbl(`${sym} →`),
    inp(o.subs[sym], sym, t(`Rodar ${sym} com os dados de outro ativo (PETR4, BOVA11, AAPL.US, BTC-USD.CRYPTO…)`,
      `Run ${sym} on another security's data (PETR4, BOVA11, AAPL.US, BTC-USD.CRYPTO…)`), (x) => go({ subs: { ...o.subs, [sym]: x ?? "" } }), "al-sym")));
  const fillField = pickField(o.fill?.toUpperCase() === "CLOSE" ? t("fechamento do pregão", "same-bar close") : t("abertura seguinte", "next open"), () => [
    { label: t("Abertura do pregão seguinte (sem olhar o futuro)", "Next session's open (no look-ahead)"), run: () => go({ fill: undefined }) },
    { label: t("Fechamento do mesmo pregão (otimista)", "Same session's close (optimistic)"), run: () => go({ fill: "CLOSE" }) },
  ], "al-pick");
  const feesField = pickField(o.fees?.toUpperCase() === "ZERO" ? t("sem custos", "no fees") : t("custos auto", "auto fees"), () => [
    { label: t("Automático por mercado (IB EUA, B3 0,03%, cripto 0,1%, câmbio)", "Automatic per market (IB US, B3 0.03%, crypto 0.1%, FX)"), run: () => go({ fees: undefined }) },
    { label: t("Sem custos", "No fees"), run: () => go({ fees: "ZERO" }) },
  ], "al-pick");
  const runBtn = el("button", { class: "btn primary al-run", disabled: !info.code, title: info.code ? "" : (s.reason ?? "") }, t("▶ Executar", "▶ Run")) as HTMLButtonElement;
  const bar = el("span", { class: "al-bar" }, el("span", { class: "al-bar-in" }));
  const barIn = bar.firstChild as HTMLElement;
  const runState = el("span", { class: "fa-note al-state" }, "");
  const copyBtn = actBtn(2, t("Copiar para minha pasta", "Copy to my folder"), async () => {
    try {
      const r = await post("/api/algo/copy", { id });
      toast(t(`Copiado: ${r.file}`, `Copied: ${r.file}`), 6000);
      v.retail([`U:${r.id.slice(2)}`]);
    } catch (e) { toast(String((e as Error).message ?? e)); }
  }, { disabled: !info.code || id.startsWith("u:") });
  v.tool.replaceChildren(head(
    redBar({ acts: [actBtn(1, t("Catálogo", "Catalogue"), () => v.retail([])), copyBtn],
      right: [`${s.name}${id.startsWith("u:") ? t(" (meu)", " (mine)") : ""} · ${s.category ?? ""}`] }),
    el("div", { class: "fa-line al-line" },
      lbl(t("Início", "Start")), inp(o.start, s.start ?? "AAAA-MM-DD", t("Data inicial (vazio = a do algoritmo)", "Start date (empty = the algorithm's own)"), (x) => go({ start: x }), "al-date"),
      lbl(t("Fim", "End")), inp(o.end, t("hoje", "today"), t("Data final (vazio = a do algoritmo, ou hoje)", "End date (empty = the algorithm's, or today)"), (x) => go({ end: x }), "al-date"),
      lbl(t("Caixa", "Cash")), inp(o.cash, "100000", t("Caixa inicial (vazio = o do algoritmo)", "Starting cash (empty = the algorithm's)"), (x) => go({ cash: x }), "al-cash"),
      lbl(t("Execução", "Fill")), fillField, lbl(t("Custos", "Fees")), feesField,
      lbl(t("Universo", "Universe")), pickField(POOLS.find((p) => p[0] === (o.univ ?? "").toUpperCase())?.[0] || "auto",
        () => POOLS.map(([id, pt, en]) => ({ label: t(pt, en), run: () => go({ univ: id || undefined }) })), "al-pick"),
      lbl("Bench"), inp(o.bench, t("auto", "auto"), t("Benchmark (id PersonalBB: SPY.US, IBOV.IDX, BOVA11…; vazio = SPY em USD, Ibovespa em BRL)", "Benchmark (PersonalBB id: SPY.US, IBOV.IDX, BOVA11…; empty = SPY in USD, Ibovespa in BRL)"), (x) => go({ bench: x }), "al-sym"),
      el("span", { class: "fa-gap" }), runState, bar, runBtn),
    subFields.length ? el("div", { class: "fa-line al-line" }, lbl(t("Substituir símbolos", "Substitute symbols")), ...subFields) : null));

  const host = el("div", { class: "al-root" });
  fill(v.body, host);
  const intro = () => el("div", { class: "al-intro" },
    el("div", { class: "al-desc" }, s.description || t("(sem descrição)", "(no description)")),
    s.runnable === false ? el("div", { class: "al-reason" }, `⚠ ${s.reason ?? t("não executável", "not runnable")}`) : null,
    s.status === "intraday" ? el("div", { class: "al-reason al-warn" }, t(`O algoritmo pede resolução ${String(s.resolution).toLowerCase()}: roda em barras diárias (lógica intradiária vê uma barra por pregão).`,
      `The algorithm asks for ${String(s.resolution).toLowerCase()} resolution: it runs on daily bars (intraday logic sees one bar per session).`)) : null,
    s.live_check ? el("div", { class: "fa-note" }, t(`Teste do catálogo (${date(s.live_check.start)} → ${date(s.live_check.end)}): retorno ${signed(s.live_check.total)}, ${s.live_check.orders} ordens, dados ${(s.live_check.data ?? []).join(", ")}.`,
      `Catalogue check (${date(s.live_check.start)} → ${date(s.live_check.end)}): return ${signed(s.live_check.total)}, ${s.live_check.orders} orders, data ${(s.live_check.data ?? []).join(", ")}.`)) : null,
    el("div", { class: "fa-note" }, t("Ajuste os campos âmbar e clique Executar. Execução padrão: ordem decidida no fechamento é executada na abertura do pregão seguinte.",
      "Set the amber fields and click Run. Default fills: an order decided at the close is filled at the next session's open.")));
  const showPages = (res: Any | null) => {
    const pages = [
      { label: t("Resumo", "Summary"), build: () => (res ? summaryPage(res) : intro()) },
      { label: t("Gráfico", "Chart"), disabled: !res?.dates?.length, build: () => chartPage(v, res) },
      { label: t(`Operações${res ? ` (${res.trades?.length ?? 0})` : ""}`, `Trades${res ? ` (${res.trades?.length ?? 0})` : ""}`), disabled: !res, build: () => tradesPage(res) },
      { label: t(`Logs${res ? ` (${res.logs?.length ?? 0})` : ""}`, `Logs${res ? ` (${res.logs?.length ?? 0})` : ""}`), disabled: !res, build: () => logsPage(res) },
      { label: t("Código", "Code"), build: () => codePage(info, id) },
    ];
    const tabs = pageTabs(v, pages, { start: res ? 0 : 0, key: undefined });
    host.replaceChildren(tabs.el);
  };
  showPages(null);

  let busy = false;
  const run = async (force = false) => {
    if (busy || !info.code) return;
    busy = true;
    runBtn.disabled = true;
    barIn.style.width = "2%";
    bar.classList.add("on");
    runState.textContent = t("na fila…", "queued…");
    const body: Any = { id, start: o.start, end: o.end, cash: o.cash, symbols: o.subs, fill: o.fill?.toLowerCase(), fees: o.fees?.toLowerCase(),
                        benchmark: o.bench, universe: o.univ, option_requests: o.optreq, force };
    try {
      let job = await post("/api/algo/run", body, {}, { signal: v.signal });
      while (job.status === "queued" || job.status === "running") {
        await new Promise((r) => setTimeout(r, 700));
        if (v.signal.aborted) return;
        job = await api(`/api/algo/job/${job.id}?result=0`, { signal: v.signal });
        barIn.style.width = `${Math.max(2, Math.round((job.progress ?? 0) * 100))}%`;
        const pct = Math.round((job.progress ?? 0) * 100);
        // data downloads (first run of the day: SEC/CVM fundamentals, universes, options) don't count against the time limit
        const dl = job.data_seconds >= 1 ? ` · ${t("dados", "data")} ${num(job.data_seconds, 0)} s` : "";
        runState.textContent = job.status !== "running" ? t("na fila…", "queued…")
          : job.loading ? t(`carregando ${job.loading}${dl}`, `loading ${job.loading}${dl}`)
          : t(`executando ${pct}%${dl}`, `running ${pct}%${dl}`);
        runState.title = job.loading ? t("Primeira execução do dia: os dados baixados ficam em cache, e o tempo de download não conta no limite do backtest.",
          "First run of the day: downloaded data is cached, and download time does not count against the backtest limit.") : "";
      }
      const full = await api(`/api/algo/job/${job.id}?result=1`, { signal: v.signal, timeoutMs: 60_000 });
      const res = full.result;
      if (!res) throw new Error(full.error ?? "sem resultado / no result");
      runState.textContent = res.status === "error" ? t("erro", "error") : full.cached ? t(`em cache · ${res.computed_at?.slice(11, 16) ?? ""}`, `cached · ${res.computed_at?.slice(11, 16) ?? ""}`)
        : t(`ok · ${num(res.seconds ?? 0, 1)} s${res.data_seconds >= 1 ? ` (dados ${num(res.data_seconds, 0)} s)` : ""}`,
            `ok · ${num(res.seconds ?? 0, 1)} s${res.data_seconds >= 1 ? ` (data ${num(res.data_seconds, 0)} s)` : ""}`);
      runState.title = "";
      showPages(res);
      v.subtitle(`${s.name} · ${res.start ?? ""} → ${res.end ?? ""}`);
      if (res.dates?.length) {
        v.setExport(() => tableExport(`algo_${s.name}_equity`, res.dates.map((d: string, i: number) => ({ date: d, equity: res.equity[i], benchmark: res.benchmark?.values?.[i] ?? null, drawdown: res.drawdown[i] })),
          [{ key: "date", label: "date" }, { key: "equity", label: "equity" }, { key: "benchmark", label: "benchmark" }, { key: "drawdown", label: "drawdown" }]));
      }
      v.status({ source: (res.securities ?? []).map((x: Any) => `${x.data_id}${x.source ? ` (${x.source})` : ""}`).join(" · ") || "—",
                 base: `ALGO · ${res.fill === "close" ? t("fechamento", "close") : t("abertura t+1", "open t+1")} · ${res.fees === "zero" ? t("sem custos", "no fees") : t("custos auto", "auto fees")} · ${res.currency ?? ""}`,
                 ingested: res.computed_at, badge: "fresh", badgeText: full.cached ? t("cache", "cached") : t("calculado", "computed") });
    } catch (e) {
      if (!v.signal.aborted) {
        runState.textContent = t("erro", "error");
        runState.title = "";
        host.replaceChildren(el("div", { class: "al-err" }, String((e as Error).message ?? e)));
      }
    } finally {
      busy = false;
      runBtn.disabled = false;
      bar.classList.remove("on");
      closeMenu();
    }
  };
  runBtn.addEventListener("click", (ev) => run((ev as MouseEvent).shiftKey));
  runBtn.title = t("Executar (Shift+clique: ignorar o cache)", "Run (Shift+click: ignore the cache)");
  if (o.run) run();
}

async function resolveStrategy(v: View, name: string): Promise<Any> {
  // tails arrive upper-cased: find the strategy by a case-insensitive name (user files first)
  const want = name.replace(/^U:/i, "").toLowerCase();
  const user = /^U:/i.test(name);
  const cat = await api(`/api/algo/catalogue?${qs({ q: want })}`, { signal: v.signal });
  const all: Any[] = cat.strategies ?? [];
  const hit = all.find((x) => x.name.toLowerCase() === want && (user ? x.source === "user" : true) && (!user ? true : true))
    ?? all.find((x) => x.name.toLowerCase() === want);
  const id = hit?.id ?? sid(name);
  return api(`/api/algo/strategy?${qs({ id })}`, { signal: v.signal });
}

// ------------------------------------------------------------------ result pages

const METRICS: [key: string, pt: string, en: string, kind: "pct" | "num" | "days"][] = [
  ["total", "Retorno total", "Total return", "pct"], ["cagr", "CAGR", "CAGR", "pct"], ["vol", "Vol. anual", "Ann. vol", "pct"],
  ["sharpe", "Sharpe", "Sharpe", "num"], ["sortino", "Sortino", "Sortino", "num"], ["calmar", "Calmar", "Calmar", "num"],
  ["max_drawdown", "Queda máxima", "Max drawdown", "pct"], ["longest_drawdown_days", "Maior queda (dias)", "Longest DD (days)", "days"],
  ["avg_drawdown", "Queda média", "Avg drawdown", "pct"], ["omega", "Omega", "Omega", "num"], ["ulcer_index", "Ulcer", "Ulcer index", "num"],
  ["skew", "Assimetria", "Skew", "num"], ["kurtosis", "Curtose", "Kurtosis", "num"], ["var_95", "VaR 95% (dia)", "VaR 95% (day)", "pct"],
  ["cvar_95", "CVaR 95% (dia)", "CVaR 95% (day)", "pct"], ["best_day", "Melhor dia", "Best day", "pct"], ["worst_day", "Pior dia", "Worst day", "pct"],
  ["best_month", "Melhor mês", "Best month", "pct"], ["worst_month", "Pior mês", "Worst month", "pct"], ["win_rate", "Dias positivos", "Win days", "pct"],
  ["win_rate_month", "Meses positivos", "Win months", "pct"], ["profit_factor", "Fator de lucro", "Profit factor", "num"],
  ["tail_ratio", "Razão de caudas", "Tail ratio", "num"], ["beta", "Beta", "Beta", "num"], ["alpha", "Alfa (a.a.)", "Alpha (ann.)", "pct"],
  ["correlation", "Correlação", "Correlation", "num"], ["information_ratio", "Information ratio", "Information ratio", "num"],
  ["up_capture", "Captura alta", "Up capture", "num"], ["down_capture", "Captura baixa", "Down capture", "num"],
];
const fmtMetric = (x: number | null | undefined, kind: string) => (x == null || !isFinite(x) ? "—" : kind === "pct" ? pct(x, 2) : kind === "days" ? num(x, 0) : num(x, 2));

function summaryPage(res: Any): HTMLElement {
  if (res.status === "error" && !res.dates?.length) {
    return el("div", { class: "al-root" },
      el("div", { class: "al-err" }, `${t("Erro", "Error")}: ${res.error}`),
      res.traceback ? el("pre", { class: "al-tb" }, res.traceback) : null,
      notesBox(res));
  }
  const st = res.stats ?? {};
  const bs = res.bench_stats ?? {};
  const strip = el("div", { class: "kpis sm al-strip" },
    ...([[t("Retorno", "Return"), signed(st.total), signClass(st.total)], ["CAGR", signed(st.cagr), signClass(st.cagr)], ["Sharpe", n2(st.sharpe), ""],
      ["Sortino", n2(st.sortino), ""], [t("Queda máx.", "Max DD"), pct(st.max_drawdown, 1), "down"], [t("Vol.", "Vol"), pct(st.vol, 1), ""],
      [`${t("Bench", "Bench")} ${res.benchmark?.id ?? ""}`, signed(st.bench_total ?? bs.total), signClass(st.bench_total ?? bs.total)],
      [t("Final", "Final"), `${money(res.final)} ${res.currency ?? ""}`, ""], [t("Ordens", "Orders"), num(res.trade_stats?.orders ?? 0, 0), ""],
      [t("Custos", "Fees"), money(res.trade_stats?.fees), ""]] as [string, string, string][])
      .map(([k, val, c]) => el("div", { class: "kpi al-si" }, el("span", { class: "kpi-l al-k" }, k), el("span", { class: `kpi-v al-v ${c}` }, val))));
  const mrows = METRICS.map(([k, p, e, kind]) => ({ label: t(p, e), s: st[k], b: bs[k], kind }));
  const mcols: Col<Any>[] = [
    { key: "label", label: "" },
    { key: "s", label: t("Estratégia", "Strategy"), num: true, fmt: (x, r) => fmtMetric(x, r.kind) },
    { key: "b", label: `${t("Benchmark", "Benchmark")} ${res.benchmark?.id ?? ""}`, num: true, fmt: (x, r) => fmtMetric(x, r.kind) },
  ];
  const ts = res.trade_stats ?? {};
  const trows = [
    [t("Operações fechadas", "Closed trades"), num(ts.total ?? 0, 0)], [t("Abertas", "Open"), num(ts.open ?? 0, 0)],
    [t("Acerto", "Win rate"), ts.win_rate == null ? "—" : pct(ts.win_rate, 1)], [t("Ganho médio", "Avg win"), money(ts.avg_win)],
    [t("Perda média", "Avg loss"), money(ts.avg_loss)], [t("Fator de lucro", "Profit factor"), n2(ts.profit_factor)],
    [t("Duração média (dias)", "Avg length (days)"), ts.avg_days == null ? "—" : num(ts.avg_days, 1)],
    [t("Lucro líquido", "Net profit"), `${money(ts.net_profit)} ${res.currency ?? ""}`], [t("Insights", "Insights"), num(res.insights ?? 0, 0)],
  ];
  const dd: Any[] = res.drawdowns ?? [];
  const ddCols: Col<Any>[] = [
    { key: "start", label: t("Pico", "Peak"), fmt: (x) => date(x) }, { key: "trough", label: t("Vale", "Trough"), fmt: (x) => date(x) },
    { key: "end", label: t("Recuperação", "Recovery"), fmt: (x) => (x ? date(x) : t("em aberto", "open")) },
    { key: "depth", label: t("Queda", "Depth"), num: true, fmt: (x) => pct(x, 2), cls: () => "down" },
    { key: "days", label: t("Dias", "Days"), num: true, fmt: (x) => num(x, 0) },
  ];
  const custom = Object.keys(res.runtime_statistics ?? {}).length
    ? el("div", { class: "al-box" }, el("div", { class: "al-bh" }, t("Estatísticas do algoritmo", "Algorithm statistics")),
      ...Object.entries({ ...(res.runtime_statistics ?? {}), ...(res.summary_statistics ?? {}) }).map(([k, val]) => kv(k, String(val)))) : null;
  return el("div", { class: "al-root" },
    res.status === "error" ? el("div", { class: "al-err" }, `${t("Parou com erro", "Stopped with an error")}: ${res.error}`) : null,
    strip,
    el("div", { class: "al-grid" },
      el("div", { class: "al-col" },
        el("div", { class: "al-box" }, el("div", { class: "al-bh" }, t(`Métricas (taxa livre de risco: ${res.risk_free === "CDI" ? "CDI" : "zero"})`, `Metrics (risk-free: ${res.risk_free === "CDI" ? "CDI" : "zero"})`)),
          table(mrows, mcols))),
      el("div", { class: "al-col" },
        el("div", { class: "al-box" }, el("div", { class: "al-bh" }, t("Operações", "Trades")), ...trows.map(([k, val]) => kv(k, val))),
        custom,
        el("div", { class: "al-box" }, el("div", { class: "al-bh" }, t("Piores quedas", "Worst drawdowns")), dd.length ? table(dd, ddCols) : el("div", { class: "fa-note" }, "—")))),
    monthlyBox(res),
    notesBox(res));
}

const kv = (k: string, val: string) => el("div", { class: "al-kv" }, el("span", { class: "al-k" }, k), el("span", { class: "al-v" }, val));

function monthlyBox(res: Any): HTMLElement | null {
  const rows: Any[] = res.monthly ?? [];
  if (!rows.length) return null;
  const months = t("Jan Fev Mar Abr Mai Jun Jul Ago Set Out Nov Dez", "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec").split(" ");
  const bm = new Map<number, Any>((res.bench_monthly ?? []).map((r: Any) => [r.year, r]));
  const tbl = el("table", { class: "al-month" },
    el("thead", {}, el("tr", {}, el("th", {}, t("Ano", "Year")), ...months.map((m) => el("th", {}, m)), el("th", {}, t("Ano", "Year")), el("th", {}, "Bench"))),
    el("tbody", {}, ...[...rows].reverse().map((r) => el("tr", {}, el("td", {}, String(r.year)),
      ...r.months.map((x: number | null) => el("td", { class: `num ${x == null ? "" : x > 0 ? "al-pos" : x < 0 ? "al-neg" : ""}` }, x == null ? "" : pct(x, 1))),
      el("td", { class: `num al-yr ${signClass(r.total)}` }, pct(r.total, 1)),
      el("td", { class: "num al-dim" }, bm.get(r.year) ? pct(bm.get(r.year).total, 1) : "—")))));
  return el("div", { class: "al-box" }, el("div", { class: "al-bh" }, t("Retornos mensais", "Monthly returns")), el("div", { class: "al-x" }, tbl));
}

function notesBox(res: Any): HTMLElement {
  const notes: string[] = res.notes ?? [];
  return el("div", { class: "al-box al-notes" },
    el("div", { class: "al-bh" }, t("Premissas e avisos", "Assumptions and warnings")),
    el("ul", {},
      el("li", {}, res.fill === "close"
        ? t("Execução no fechamento do mesmo pregão em que o sinal foi calculado (otimista: usa o preço que gerou o sinal).", "Fills at the close of the session whose data produced the signal (optimistic: trades at the price that made the signal).")
        : t("Ordens decididas no fechamento são executadas na abertura do pregão seguinte (sem olhar o futuro); ordens de eventos agendados de manhã saem na abertura do dia, à tarde no fechamento.", "Orders decided at the close fill at the next session's open (no look-ahead); scheduled-event orders in the morning fill at that day's open, in the afternoon at its close.")),
      el("li", {}, t("Preços ajustados por proventos e desdobramentos: manter a posição rende o retorno total; não há eventos de dividendo nem caixa de dividendos.", "Prices adjusted for dividends and splits: holding earns the total return; there are no dividend events or dividend cash.")),
      el("li", {}, t("Universo fixo (os símbolos do algoritmo, hoje listados): viés de sobrevivência se o algoritmo escolhe ativos que existem hoje.", "Fixed universe (the algorithm's symbols, listed today): survivorship bias when the algorithm picks securities that exist today.")),
      res.universe_pool ? el("li", {}, t(`Universo dinâmico: ${res.universe_pool.join(", ")} (fundamentos ponto no tempo: CVM pela data de recebimento DT_RECEB, SEC pela data de arquivamento).`,
        `Dynamic universe: ${res.universe_pool.join(", ")} (point-in-time fundamentals: CVM by receipt date DT_RECEB, SEC by filing date).`)) : null,
      res.options ? el("li", {}, t(`Opções B3: ${res.options.chains} cadeias, ${res.options.histories} históricos de série, marcações ${res.options.market_marks} de mercado / ${res.options.model_marks} pelo modelo (Black-Scholes); requisições brapi ${res.options.requests?.requests ?? "—"} de ${res.options.requests?.limit ?? "—"}.`,
        `B3 options: ${res.options.chains} chains, ${res.options.histories} series histories, marks ${res.options.market_marks} from the market / ${res.options.model_marks} from the model (Black-Scholes); brapi requests ${res.options.requests?.requests ?? "—"} of ${res.options.requests?.limit ?? "—"}.`)) : null,
      el("li", {}, t("Sem impostos, sem chamada de margem, sem limite de liquidez; alavancagem padrão do LEAN (ações 2× em conta margem).", "No taxes, no margin calls, no liquidity limit; LEAN's default leverage (equities 2× in a margin account).")),
      ...notes.map((n) => el("li", { class: "al-warn" }, n))));
}

// ---- charts

interface Line { name: string; /** a design token ("--accent"), re-read when the theme changes */ color: string; values: (number | null)[]; width?: number; style?: number }

function lineChart(v: View, height: number, dates: string[], series: Line[], fmt: "pct" | "num" = "num") {
  const box = el("div", { class: "chart-box" });
  const legend = el("div", { class: "chart-legend" }, ...series.flatMap((s) => [el("span", { style: { color: `var(${s.color})` } }, `■ ${s.name}`), "   "]));
  const area = el("div", { class: "al-chart", style: { height: `${height}px` } }, el("div", { class: "chart-wrap" }, legend, box));
  const draw = (): IChartApi => {
    const chart = themedChart(v, makeChart(v, box));
    for (const s of series) {
      const ser = tokenSeries(v, chart.addSeries(LineSeries, { color: cssVar(s.color), lineWidth: (s.width ?? 2) as Any, lineStyle: s.style ?? 0, priceLineVisible: false,
        priceFormat: fmt === "pct" ? { type: "custom", formatter: (x: number) => `${num(x, 1)}%`, minMove: 0.01 }   : { type: "price", precision: 2, minMove: 0.01 } }), s.color);
      ser.setData(dates.flatMap((d, i) => (s.values[i] == null ? [] : [{ time: d as Time, value: s.values[i]! * (fmt === "pct" ? 100 : 1) }])));
    }
    chart.timeScale().fitContent();
    return chart;
  };
  return { area, draw };
}

const PALETTE = ["--series-1", "--series-2", "--series-3", "--series-4", "--series-5", "--series-6", "--series-7", "--series-8", "--up", "--down"];

function chartPage(v: View, res: Any): HTMLElement {
  const dates: string[] = res.dates ?? [];
  const colS = "--accent", colB = "--series-3", colD = "--down";
  const eq0 = res.equity?.[0] || 1;
  const charts: { area: HTMLElement; draw: () => IChartApi }[] = [];
  charts.push(lineChart(v, 280, dates, [
    { name: `${t("Estratégia", "Strategy")} ${signed(res.stats?.total)}`, color: colS, values: res.equity.map((x: number) => x / eq0 - 1) },
    ...(res.benchmark?.values ? [{ name: `${res.benchmark.id} ${signed(res.stats?.bench_total)}`, color: colB, values: res.benchmark.values.map((x: number | null) => (x == null ? null : x / eq0 - 1)), width: 1 }] : []),
  ], "pct"));
  charts.push(lineChart(v, 120, dates, [{ name: t("Queda (drawdown)", "Drawdown"), color: colD, values: res.drawdown, width: 1 }], "pct"));
  const hold = Object.entries(res.holdings ?? {}).filter(([k]) => k !== "cash") as [string, number[]][];
  if (hold.length) {
    charts.push(lineChart(v, 140, dates, hold.slice(0, 10).map(([k, vals], i) => ({ name: k, color: PALETTE[i % PALETTE.length], values: vals, width: 1 })), "pct"));
  }
  const roll = res.rolling;
  if (roll?.dates?.length) {
    charts.push(lineChart(v, 120, roll.dates, [
      { name: t("Sharpe móvel 6m", "Rolling Sharpe 6m"), color: colS, values: roll.sharpe, width: 1 },
      ...(roll.beta ? [{ name: t("Beta móvel 6m", "Rolling beta 6m"), color: colB, values: roll.beta, width: 1 }] : []),
    ]));
  }
  const custom: HTMLElement[] = [];
  for (const [chart, ser] of Object.entries(res.charts ?? {}) as [string, Record<string, [string, number][]>][]) {
    const names = Object.keys(ser).slice(0, 8);
    const ds = [...new Set(names.flatMap((n) => ser[n].map((p) => p[0])))].sort();
    const idx = new Map(ds.map((d, i) => [d, i]));
    const lines = names.map((n, i) => {
      const vals: (number | null)[] = ds.map(() => null);
      for (const [d, val] of ser[n]) vals[idx.get(d)!] = val;
      return { name: n, color: PALETTE[i % PALETTE.length], values: vals, width: 1 };
    });
    const c = lineChart(v, 150, ds, lines);
    charts.push(c);
    custom.push(el("div", { class: "al-sect" }, `${t("Gráfico do algoritmo", "Algorithm chart")}: ${chart}`), c.area);
  }
  const root = el("div", { class: "al-root" },
    el("div", { class: "al-sect" }, t(`Patrimônio vs benchmark (${res.currency ?? ""})`, `Equity vs benchmark (${res.currency ?? ""})`)), charts[0].area,
    charts[1].area,
    hold.length ? el("div", { class: "al-sect" }, t("Posições (fração do patrimônio)", "Holdings (fraction of equity)")) : null, hold.length ? charts[2].area : null,
    roll?.dates?.length ? el("div", { class: "al-sect" }, t("Janelas móveis", "Rolling windows")) : null, roll?.dates?.length ? charts[hold.length ? 3 : 2].area : null,
    ...custom);
  requestAnimationFrame(() => charts.forEach((c) => c.draw()));
  return root;
}

function tradesPage(res: Any): HTMLElement {
  const trades: Any[] = [...(res.trades ?? [])].reverse();
  const tcols: Col<Any>[] = [
    { key: "symbol", label: t("Ativo", "Symbol") }, { key: "direction", label: t("Lado", "Side"), cls: (x) => (x === "Long" ? "up" : "down"),
      fmt: (x) => (x === "Long" ? t("Comprado", "Long") : t("Vendido", "Short")) },
    { key: "entry_time", label: t("Entrada", "Entry"), fmt: (x) => date(x) }, { key: "exit_time", label: t("Saída", "Exit"), fmt: (x, r) => `${date(x)}${r.open ? " ●" : ""}`,
      title: (r) => (r.open ? t("em aberto (marcada no último preço)", "open (marked at the last price)") : undefined) },
    { key: "quantity", label: t("Qtd.", "Qty"), num: true, fmt: (x) => num(x, x % 1 ? 4 : 0) },
    { key: "entry_price", label: t("Preço entrada", "Entry px"), num: true, fmt: (x) => num(x, 2) },
    { key: "exit_price", label: t("Preço saída", "Exit px"), num: true, fmt: (x) => num(x, 2) },
    { key: "net", label: t("Resultado líq.", "Net P&L"), num: true, fmt: (x) => money(x), cls: (x) => signClass(x) },
    { key: "return", label: "%", num: true, fmt: (x) => signed(x), cls: (x) => signClass(x) },
    { key: "fees", label: t("Custos", "Fees"), num: true, fmt: (x) => money(x) }, { key: "days", label: t("Dias", "Days"), num: true, fmt: (x) => num(x, 0) },
  ];
  const orders: Any[] = [...(res.orders ?? [])].reverse();
  const ocols: Col<Any>[] = [
    { key: "id", label: "#", num: true }, { key: "time", label: t("Enviada", "Placed") }, { key: "fill_time", label: t("Executada", "Filled") },
    { key: "symbol", label: t("Ativo", "Symbol") }, { key: "type", label: t("Tipo", "Type") },
    { key: "quantity", label: t("Qtd.", "Qty"), num: true, fmt: (x) => num(x, x % 1 ? 4 : 0), cls: (x) => (x > 0 ? "up" : "down") },
    { key: "price", label: t("Preço", "Price"), num: true, fmt: (x) => num(x, 4) }, { key: "value", label: t("Valor", "Value"), num: true, fmt: (x) => money(x) },
    { key: "fee", label: t("Custo", "Fee"), num: true, fmt: (x) => money(x) }, { key: "tag", label: "Tag" },
  ];
  const holds: Any[] = res.final_holdings ?? [];
  const hcols: Col<Any>[] = [
    { key: "symbol", label: t("Ativo", "Symbol") }, { key: "quantity", label: t("Qtd.", "Qty"), num: true, fmt: (x) => num(x, x % 1 ? 4 : 0) },
    { key: "average_price", label: t("Preço médio", "Avg price"), num: true, fmt: (x) => num(x, 2) }, { key: "price", label: t("Último", "Last"), num: true, fmt: (x) => num(x, 2) },
    { key: "value", label: t("Valor", "Value"), num: true, fmt: (x) => money(x) }, { key: "unrealized", label: t("Não realizado", "Unrealized"), num: true, fmt: (x) => money(x), cls: (x) => signClass(x) },
  ];
  const rejected = (res.orders_all ?? []).filter((o: Any) => /Invalid|Canceled/i.test(o.status ?? ""));
  return el("div", { class: "al-root" },
    el("div", { class: "al-sect" }, t("Operações (ida e volta, mais recentes primeiro)", "Trades (round trips, most recent first)")),
    trades.length ? el("div", { class: "al-x" }, table(trades, tcols, { sortable: true })) : el("div", { class: "fa-note" }, t("Nenhuma operação.", "No trades.")),
    holds.length ? el("div", { class: "al-sect" }, t("Posições no fim", "Holdings at the end")) : null, holds.length ? table(holds, hcols) : null,
    el("div", { class: "al-sect" }, t(`Ordens executadas (${orders.length}${res.orders_total > orders.length ? ` de ${res.orders_total}` : ""})`, `Filled orders (${orders.length}${res.orders_total > orders.length ? ` of ${res.orders_total}` : ""})`)),
    orders.length ? el("div", { class: "al-x" }, table(orders, ocols, { sortable: true })) : el("div", { class: "fa-note" }, "—"),
    rejected.length ? el("div", { class: "fa-note" }, t(`${rejected.length} ordem(ns) rejeitada(s) ou cancelada(s) — veja os logs.`, `${rejected.length} order(s) rejected or cancelled — see the logs.`)) : null);
}

function logsPage(res: Any): HTMLElement {
  const logs: Any[] = res.logs ?? [];
  const levels = ["ALL", "log", "debug", "warn", "error", "print"];
  let cur = "ALL";
  const host = el("div", {});
  const cols: Col<Any>[] = [
    { key: "time", label: t("Hora", "Time"), width: "130px" },
    { key: "level", label: t("Nível", "Level"), width: "60px", cls: (x) => (x === "error" ? "down" : x === "warn" ? "al-warn" : "") },
    { key: "msg", label: t("Mensagem", "Message") },
  ];
  const paint = () => host.replaceChildren(table(cur === "ALL" ? logs : logs.filter((l) => l.level === cur), cols, { fit: true }));
  const subs = () => subsRow(levels.map((l) => ({ label: l === "ALL" ? t("Todos", "All") : l, on: cur === l, run: () => { cur = l; bar.replaceWith(bar = subs()); paint(); } })));
  let bar = subs();
  paint();
  return el("div", { class: "al-root" }, bar, host,
    res.logs_dropped ? el("div", { class: "fa-note" }, t(`${res.logs_dropped} mensagens além do limite descartadas.`, `${res.logs_dropped} messages beyond the limit dropped.`)) : null,
    res.traceback ? el("pre", { class: "al-tb" }, res.traceback) : null);
}

function codePage(info: Any, id: string): HTMLElement {
  if (!info.code) return el("div", { class: "al-root" }, el("div", { class: "al-err" }, info.strategy?.reason ?? t("Código não incluído (não executável).", "Code not included (not runnable).")));
  const lines = String(info.code).split("\n");
  const pre = el("pre", { class: "al-code" }, ...lines.map((l, i) => el("div", { class: "al-ln" }, el("span", { class: "al-lno" }, String(i + 1)), l || " ")));
  return el("div", { class: "al-root" },
    el("div", { class: "fa-note al-codehint" }, id.startsWith("u:")
      ? t(`Arquivo: ${info.path} — edite no seu editor (ou num notebook NB) e execute de novo.`, `File: ${info.path} — edit it in your editor (or an NB notebook) and run again.`)
      : t("Somente leitura. Use “Copiar para minha pasta” para editar uma cópia.", "Read-only. Use “Copy to my folder” to edit a copy.")),
    pre);
}
