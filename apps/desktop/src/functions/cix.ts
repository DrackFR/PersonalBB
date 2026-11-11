// CIX: custom basket indices (worker customindex.py, /api/cix/*). An index = members (any security ids, B3, .US, .YF,
// crypto) + a weighting method (equal, price, market cap, capped cap, inverse vol, risk parity, minimum variance,
// momentum / low-vol factor score, fixed weights) + rebalancing (M/Q/A) + base date and value + costs, computed with the
// BTST engine against a benchmark and the CDI; every statistic from perfstats. Screen: red bar (96 Saved indices,
// 97 Actions), two lines of amber fields, tabs 1) Chart 2) Statistics 3) Weights 4) Monthly 5) Notes.
// "CIX <NAME>" opens a saved index; saved indices are price series NAME.CIX / CIX:NAME once the worker routes them.
import { LineSeries, type Time } from "lightweight-charts";
import { api, post } from "../api";
import { register } from "../command";
import { date, num, pct, t } from "../format";
import type { MenuItem } from "../menus";
import { box, boxHead, head, kvStrip, menuAct, numberKeys, pickField, redBar, tabsRow } from "../screen";
import { load, save } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, table, toast, type Col } from "../ui";
import { cssVar, makeChart } from "./charts";
import { themedChart, tokenSeries } from "./seriespaint";
import "./cix.css";

interface Def {
  members: string; method: string; rebal: string; period: string; start: string; base: string; cost: string;
  lookback: string; max: string; top: string; basis: string; bench: string; fx: string; capsrc: string;
}
const DEFAULTS: Def = {
  members: "ITUB4 BBDC4 BBAS3 SANB11 BPAC11", method: "EQUAL", rebal: "Q", period: "5Y", start: "", base: "1000", cost: "5",
  lookback: "1Y", max: "", top: "", basis: "TR", bench: "^BVSP", fx: "BRL", capsrc: "TODAY",
};
const LAST = "pbb.cix.last";
const METHODS: [string, string, string][] = [
  ["EQUAL", "Pesos iguais", "Equal weight"], ["PRICE", "Ponderado por preço", "Price weighted"],
  ["CAP", "Valor de mercado", "Market cap"], ["CAPPED", "Valor de mercado c/ teto", "Capped market cap"],
  ["INVVOL", "Inverso da volatilidade", "Inverse volatility"], ["RP", "Paridade de risco", "Risk parity"],
  ["MINVAR", "Mínima variância", "Minimum variance"], ["MOM", "Fator momento 12-1", "Momentum 12-1 factor"],
  ["LOWVOL", "Fator baixa vol.", "Low-vol factor"], ["FIXED", "Pesos fixos (TICKER:peso)", "Fixed weights (TICKER:weight)"],
];
const REB: [string, string, string][] = [["M", "Mensal", "Monthly"], ["Q", "Trimestral", "Quarterly"], ["A", "Anual", "Annual"]];
const PERIODS = ["1Y", "3Y", "5Y", "10Y", "15Y", "MAX"];
const LOOKBACKS = ["6M", "1Y", "2Y", "3Y"];
const NAME_RX = /^[A-Z0-9][A-Z0-9_-]{0,23}$/;
const MONTHS = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"];
const MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

const sg = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const label = (list: [string, string, string][], id: string) => { const m = list.find((x) => x[0] === id); return m ? t(m[1], m[2]) : id; };

/** Stats rows: key, pt, en, format (p = percent, s = signed percent, x = ratio, d = days). */
const STATS: [string, string, string, "p" | "s" | "x" | "d"][] = [
  ["total", "Retorno total", "Total return", "s"], ["cagr", "CAGR", "CAGR", "s"], ["vol", "Volatilidade a.a.", "Volatility p.a.", "p"],
  ["sharpe", "Sharpe (vs CDI)", "Sharpe (vs CDI)", "x"], ["sortino", "Sortino", "Sortino", "x"], ["calmar", "Calmar", "Calmar", "x"],
  ["omega", "Omega", "Omega", "x"], ["max_drawdown", "Queda máxima", "Max drawdown", "s"], ["avg_drawdown", "Queda média", "Avg drawdown", "s"],
  ["longest_drawdown_days", "Maior queda (dias)", "Longest drawdown (days)", "d"], ["ulcer_index", "Ulcer index", "Ulcer index", "x"],
  ["skew", "Assimetria", "Skew", "x"], ["kurtosis", "Curtose (excesso)", "Excess kurtosis", "x"], ["var_95", "VaR 95% (diário)", "VaR 95% (daily)", "s"],
  ["cvar_95", "CVaR 95% (diário)", "CVaR 95% (daily)", "s"], ["tail_ratio", "Tail ratio", "Tail ratio", "x"],
  ["best_day", "Melhor dia", "Best day", "s"], ["worst_day", "Pior dia", "Worst day", "s"], ["best_month", "Melhor mês", "Best month", "s"],
  ["worst_month", "Pior mês", "Worst month", "s"], ["best_year", "Melhor ano", "Best year", "s"], ["worst_year", "Pior ano", "Worst year", "s"],
  ["win_rate", "Dias positivos", "Winning days", "p"], ["win_rate_month", "Meses positivos", "Winning months", "p"],
  ["payoff", "Payoff", "Payoff", "x"], ["gain_to_pain", "Gain/pain", "Gain/pain", "x"],
  ["beta", "Beta vs benchmark", "Beta vs benchmark", "x"], ["alpha", "Alfa a.a.", "Alpha p.a.", "s"], ["correlation", "Correlação", "Correlation", "x"],
  ["tracking_error", "Tracking error", "Tracking error", "p"], ["information_ratio", "Information ratio", "Information ratio", "x"],
  ["up_capture", "Captura de alta", "Up capture", "x"], ["down_capture", "Captura de baixa", "Down capture", "x"],
];
const fmtStat = (k: "p" | "s" | "x" | "d", x: number | null | undefined) =>
  x == null ? "—" : k === "p" ? pct(x, 2) : k === "s" ? sg(x) : k === "d" ? num(x, 0) : num(x, 2);

/** Members field → ids and, for FIXED, weights ("PETR4:40 VALE3:60"). */
function splitMembers(s: string) {
  const toks = s.toUpperCase().split(/[\s,;]+/).filter(Boolean);
  const ids = toks.map((x) => x.split(":")[0]);
  const weights = toks.filter((x) => x.includes(":")).join(",");
  return { ids: [...new Set(ids)], weights };
}

function heatTable(rows: { year: number; months: (number | null)[]; total: number | null }[]) {
  const cell = (x: number | null, tot = false) => el("td", {
    class: `cx-h ${x == null ? "" : x >= 0 ? "up" : "down"}${tot ? " cx-tot" : ""}`,
    style: x == null ? undefined : `--cx-h: ${Math.min(100, Math.round((Math.abs(x) / (tot ? 0.4 : 0.1)) * 100))}%`,
  }, x == null ? "" : num(x * 100, 1));
  return el("table", { class: "cx-tbl cx-heat" },
    el("thead", {}, el("tr", {}, el("th", {}, t("Ano", "Year")), ...(t("pt", "en") === "pt" ? MONTHS : MONTHS_EN).map((m) => el("th", {}, m)), el("th", {}, t("Ano %", "Year %")))),
    el("tbody", {}, ...[...rows].reverse().map((r) => el("tr", {}, el("td", {}, String(r.year)), ...r.months.map((x) => cell(x)), cell(r.total, true)))));
}

register({
  name: "CIX",
  title: ["Índices customizados (cestas)", "Custom basket indices"],
  aliases: ["BASKET", "CUSTIDX"],
  usage: "CIX [<NOME>]",
  examples: ["CIX", "CIX BANCOS"],
  help: [
    "Monte um índice com qualquer cesta de ativos (B3, .US, .YF, cripto): membros, método de ponderação — pesos iguais, por preço (estilo Dow), valor de mercado (ações de hoje × preço de cada dia, ou ações em circulação da CVM ponto-no-tempo com Fonte = PIT; só B3), valor de mercado com teto, inverso da volatilidade, paridade de risco, mínima variância, fator momento 12-1 ou baixa volatilidade (top N, pesos por posição no ranking) ou pesos fixos (PETR4:40 VALE3:60 no campo Membros) —, rebalanceamento mensal/trimestral/anual, data e valor-base (padrão 1000) e custo em bps por rebalanceamento. O índice é calculado com o motor do BTST (sinais com dados até o pregão anterior, negociação no fechamento do dia; a compra inicial não é cobrada), em retorno total (TR, proventos reinvestidos) ou só preço (PR), em reais (ativos em dólar pela PTAX). Abas: 1) gráfico contra o benchmark (padrão Ibovespa; VS qualquer ativo ou CDI) e o CDI, 2) estatísticas no padrão QuantStats (CAGR, vol, Sharpe/Sortino sobre o CDI, quedas, VaR/CVaR, beta, alfa, captura…) e volatilidade/beta móveis de 6 meses, 3) pesos: atual, médio, contribuição de cada membro (soma = retorno do índice + custos), histórico dos rebalanceamentos e giro, 4) retornos mensais, 5) notas. Salve com um nome (A–Z, 0–9, _ e -): cada gravação é uma nova versão; 'CIX NOME' abre o índice salvo. Vieses: sobrevivência e retrospectiva na escolha dos membros, sem impostos. Teclas: 1–5 abas, 96 índices salvos, 97 ações, Enter calcula.",
    "Build an index from any basket (B3, .US, .YF, crypto): members, weighting method — equal, price (Dow style), market cap (today's shares × each day's price, or CVM point-in-time outstanding shares with Source = PIT; B3 only), capped market cap, inverse volatility, risk parity, minimum variance, momentum 12-1 or low-volatility factor (top N, weights by rank) or fixed weights (PETR4:40 VALE3:60 in the Members field) —, monthly/quarterly/annual rebalancing, base date and value (default 1000) and a cost in bps per rebalance. Computed with the BTST engine (signals on data up to the previous session, trades at the day's close; the initial purchase is not charged), total return (TR, proceeds reinvested) or price only (PR), in BRL (dollar assets at PTAX). Tabs: 1) chart against the benchmark (default Ibovespa; any security or CDI) and the CDI, 2) QuantStats-style statistics (CAGR, vol, Sharpe/Sortino over CDI, drawdowns, VaR/CVaR, beta, alpha, capture…) and 6-month rolling vol/beta, 3) weights: current, average, each member's contribution (sum = index return + costs), rebalance history and turnover, 4) monthly returns, 5) notes. Save under a name (A–Z, 0–9, _ and -): each save is a new version; 'CIX NAME' opens a saved index. Biases: survivorship and hindsight in the choice of members, no taxes. Keys: 1–5 tabs, 96 saved indices, 97 actions, Enter computes.",
  ],
  async render(v: View) {
    const d: Def = { ...DEFAULTS, ...load<Partial<Def>>(LAST, {}) };
    let name = "";
    let baseVersion: number | null = null;
    let res: any = null;
    let tab = 0;
    let saved: { name: string; version: number; versions: number; summary: any; definition: any; created_at: string }[] = [];
    const pages: (HTMLElement | null)[] = [null, null, null, null, null];

    const refreshSaved = async () => {
      try { saved = (await api("/api/cix/saved", { signal: v.signal })).indices ?? []; } catch { saved = []; }
    };

    // ---- fields
    const inputs: Partial<Record<keyof Def, HTMLInputElement>> = {};
    const field = (k: keyof Def, w: number, title?: string, ph = "", cls = "") => {
      if (inputs[k]) return inputs[k]!;
      const i = el("input", { class: `field cx-in ${cls}`, value: d[k], style: { width: `${w}px` }, title, placeholder: ph, spellcheck: "false" }) as HTMLInputElement;
      i.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); compute(); } });
      i.addEventListener("change", () => { d[k] = i.value.trim(); });
      inputs[k] = i;
      return i;
    };
    const nameIn = el("input", { class: "field cx-in cx-name", placeholder: t("NOME", "NAME"), spellcheck: "false", maxlength: "24",
      title: t("Nome para salvar: A–Z, 0–9, _ e -", "Name to save: A–Z, 0–9, _ and -") }) as HTMLInputElement;
    nameIn.addEventListener("input", () => { nameIn.value = nameIn.value.toUpperCase(); name = nameIn.value.trim(); });
    nameIn.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); compute(); } });
    const lbl = (pt: string, en: string, title?: string) => el("label", { class: "fa-lbl", title }, t(pt, en));
    const set = (patch: Partial<Def>) => { Object.assign(d, patch); for (const [k, i] of Object.entries(inputs)) i!.value = d[k as keyof Def]; fields.replaceChildren(...lines()); };
    const pick = (k: keyof Def, list: [string, string, string][], cls = "cx-pick") =>
      pickField(label(list, d[k]), () => list.map(([id, pt, en]) => ({ label: t(pt, en), checked: d[k] === id, run: () => set({ [k]: id } as Partial<Def>) })), cls);
    const lines = () => [
      el("div", { class: "fa-line cx-line" },
        lbl("Nome", "Name"), nameIn,
        lbl("Membros", "Members", t("Ativos separados por espaço; FIXED: TICKER:peso", "Securities separated by spaces; FIXED: TICKER:weight")),
        field("members", 420, undefined, "PETR4 VALE3 AAPL.US BTC-USD.CRYPTO", "cx-mem"),
        lbl("Benchmark", "Benchmark", t("Qualquer ativo ou CDI", "Any security or CDI")), field("bench", 74),
        el("span", { class: "fa-gap" }),
        el("button", { class: "btn primary cx-go", onclick: () => compute(), title: t("Calcular (Enter)", "Compute (Enter)") }, t("Calcular", "Compute"), el("span", { class: "cx-key" }, " ↵"))),
      el("div", { class: "fa-line cx-line" },
        lbl("Método", "Method"), pick("method", METHODS),
        ["CAP", "CAPPED"].includes(d.method) ? [lbl("Fonte", "Source", t("TODAY: ações de hoje (brapi); PIT: ações em circulação da CVM na data", "TODAY: today's shares (brapi); PIT: CVM outstanding shares on the date")),
          pick("capsrc", [["TODAY", "Hoje (brapi)", "Today (brapi)"], ["PIT", "PIT (CVM)", "PIT (CVM)"]])] : null,
        lbl("Teto %", "Cap %", t("Peso máximo por membro (vazio = sem teto; CAPPED: 20%)", "Max weight per member (empty = none; CAPPED: 20%)")), field("max", 34, undefined, d.method === "CAPPED" ? "20" : "—"),
        ["MOM", "LOWVOL"].includes(d.method) ? [lbl("Top N", "Top N"), field("top", 30, undefined, t("todos", "all"))] : null,
        ["INVVOL", "RP", "MINVAR", "LOWVOL"].includes(d.method) ? [lbl("Janela", "Window"),
          pickField(d.lookback, () => LOOKBACKS.map((x) => ({ label: x, checked: d.lookback === x, run: () => set({ lookback: x }) })), "cx-pick")] : null,
        lbl("Rebal.", "Rebal."), pick("rebal", REB),
        lbl("Período", "Period"),
        pickField(d.start ? t("data", "date") : d.period, () => PERIODS.map((x) => ({ label: x, checked: !d.start && d.period === x, run: () => set({ period: x, start: "" }) })), "cx-pick"),
        lbl("Base em", "Base date", t("Data-base AAAA-MM-DD (vazio = período)", "Base date YYYY-MM-DD (empty = period)")), field("start", 78, undefined, "AAAA-MM-DD"),
        lbl("Valor-base", "Base value"), field("base", 50),
        lbl("Custo bps", "Cost bps"), field("cost", 30),
        lbl("Retorno", "Return"), pick("basis", [["TR", "Total (TR)", "Total (TR)"], ["PR", "Preço (PR)", "Price (PR)"]]),
        lbl("Moeda", "Currency"), pick("fx", [["BRL", "BRL", "BRL"], ["LOCAL", "Local", "Local"]])),
    ];
    const fields = el("div", { class: "cx-fields" }, ...lines());

    // ---- bar, tabs
    const savedItems = (): MenuItem[] => saved.length
      ? saved.map((s) => ({ label: `${s.name}  ·  ${label(METHODS, s.definition?.method ?? "")}  ·  v${s.version}`, checked: s.name === name, run: () => openSaved(s.name) }))
      : [{ label: t("Nenhum índice salvo", "No saved indices"), disabled: true, run: () => {} }];
    const actions = (): MenuItem[] => [
      { label: t("Calcular", "Compute"), run: () => compute() },
      { label: t("Salvar índice (campo Nome)", "Save index (Name field)"), run: () => doSave() },
      { label: t("Apagar índice salvo", "Delete saved index"), disabled: !saved.some((s) => s.name === name), run: () => doDelete() },
      { label: t("Novo índice (padrões)", "New index (defaults)"), sep: true, run: () => { name = ""; nameIn.value = ""; baseVersion = null; set({ ...DEFAULTS }); } },
      { label: t("Back-test de carteira (BTST)", "Portfolio back-test (BTST)"), sep: true, run: () => v.run("BTST") },
      { label: t("Otimização de carteira (PORTOPT)", "Portfolio optimisation (PORTOPT)"), run: () => v.run("PORTOPT") },
    ];
    const acts = [menuAct(96, t("Índices salvos", "Saved indices"), savedItems), menuAct(97, t("Ações", "Actions"), actions)];
    const TABS: [string, string][] = [["Gráfico", "Chart"], ["Estatísticas", "Statistics"], ["Pesos", "Weights"], ["Mensal", "Monthly"], ["Notas", "Notes"]];
    const tabsHost = el("div");
    const paintTabs = () => tabsHost.replaceChildren(tabsRow(TABS.map(([pt, en], i) => ({ n: i + 1, label: t(pt, en), on: tab === i, run: () => go(i) }))));
    const go = (i: number) => { tab = i; paintTabs(); show(); };
    paintTabs();
    numberKeys(v, (n) => {
      if (n >= 1 && n <= TABS.length) { go(n - 1); return true; }
      if (n === 96 || n === 97) { acts[n - 96].click(); return true; }
      return false;
    });
    const titleEl = el("span", {}, t("Índice customizado", "Custom index"));
    v.tool.replaceChildren(head(redBar({ acts, right: [titleEl] }), fields, tabsHost));

    // ---- compute / save
    const body = () => {
      for (const [k, i] of Object.entries(inputs)) d[k as keyof Def] = i!.value.trim();
      const { ids, weights } = splitMembers(d.members);
      const b: Record<string, unknown> = { ...d, members: ids };
      if (d.method === "FIXED") b.weights = weights;
      if (!d.start) delete b.start;
      if (!d.max) delete b.max;
      if (!d.top) delete b.top;
      return b;
    };
    const host = el("div", { class: "cx-host" });
    async function compute() {
      const b = body();
      save(LAST, d);
      loading(v, t("preços dos membros · CDI · benchmark", "member prices · CDI · benchmark"));
      try {
        res = await post("/api/cix/run", b, {}, { signal: v.signal, timeoutMs: 180_000 });
        done();
      } catch (e) {
        showError(v, e);
      }
    }
    function done() {
      pages.fill(null);
      host.replaceChildren();
      fill(v.body, host);
      show();
      const s = res.stats ?? {};
      titleEl.textContent = `${name || t("Índice customizado", "Custom index")} · ${label(METHODS, res.definition.method)}`;
      v.subtitle(name || "");
      v.status({ source: t("preços: quantdata (brapi/Tiingo/Yahoo…) · CDI: BCB SGS 12", "prices: quantdata (brapi/Tiingo/Yahoo…) · CDI: BCB SGS 12"),
        base: `${res.definition.members.length} ${t("membros", "members")} · ${t("base", "base")} ${date(res.base_date)} = ${num(res.definition.base, 0)} · CAGR ${sg(s.cagr)}`,
        badge: "fresh", badgeText: t("calculado", "computed") });
      v.setExport(() => ({ name: `cix_${(name || "indice").toLowerCase()}`, header: [t("Data", "Date"), name || "CIX", res.bench_label ?? "bench", "CDI"],
        rows: res.dates.map((x: string, i: number) => [x, res.levels[i], res.bench?.[i] ?? null, res.cdi?.[i] ?? null]) }));
    }
    const summary = () => res ? { cagr: res.stats?.cagr, vol: res.stats?.vol, sharpe: res.stats?.sharpe, max_drawdown: res.stats?.max_drawdown } : undefined;
    async function doSave() {
      name = nameIn.value.trim().toUpperCase();
      if (!NAME_RX.test(name)) { toast(t("Nome: A–Z, 0–9, _ e -, até 24 caracteres", "Name: A–Z, 0–9, _ and -, up to 24 characters")); nameIn.focus(); return; }
      try {
        const r = await post("/api/cix/save", { name, definition: body(), summary: summary(),
          base_version: saved.some((s) => s.name === name) ? baseVersion : undefined });
        baseVersion = r.version;
        toast(t(`Índice ${name} salvo (versão ${r.version}) — CIX ${name}`, `Index ${name} saved (version ${r.version}) — CIX ${name}`));
        await refreshSaved();
        v.subtitle(name);
      } catch (e) {
        toast(String((e as Error)?.message ?? e), 6000);
      }
    }
    async function doDelete() {
      if (!name || !confirm(t(`Apagar o índice ${name} e todas as versões?`, `Delete index ${name} and all its versions?`))) return;
      try {
        await post("/api/cix/delete", { name });
        toast(t(`Índice ${name} apagado`, `Index ${name} deleted`));
        name = ""; nameIn.value = ""; baseVersion = null;
        await refreshSaved();
      } catch (e) {
        toast(String((e as Error)?.message ?? e), 6000);
      }
    }
    async function openSaved(n: string) {
      loading(v, `CIX ${n}`);
      try {
        res = await api(`/api/cix/calc/${encodeURIComponent(n)}`, { signal: v.signal, timeoutMs: 180_000 });
        name = res.saved.name; nameIn.value = name; baseVersion = res.saved.version;
        const def = res.definition;
        const w = def.weights ?? {};
        set({ ...DEFAULTS, method: def.method, rebal: def.rebal, period: def.period, start: def.start ?? "", base: String(def.base), cost: String(def.cost),
          lookback: def.lookback, max: def.max < 1 && !(def.method === "CAPPED" && Math.abs(def.max - 0.2) < 1e-9) ? String(+(def.max * 100).toFixed(4)) : "",
          top: def.top ? String(def.top) : "", basis: def.basis, bench: def.bench, fx: def.fx, capsrc: def.capsrc,
          members: def.method === "FIXED" ? def.members.map((m: string) => `${m}:${+((w[m] ?? 0) * 100).toFixed(4)}`).join(" ") : def.members.join(" ") });
        done();
      } catch (e) {
        showError(v, e);
      }
    }

    // ---- pages
    function show() {
      if (!res) return;
      if (!pages[tab]) { pages[tab] = el("div", { class: "cx-page" }, ...build(tab)); host.append(pages[tab]!); }
      pages.forEach((p, i) => { if (p) p.hidden = i !== tab; });
    }
    function strip() {
      const s = res.stats ?? {}, b = res.bench_stats ?? {};
      return kvStrip([
        [t("Nível", "Level"), num(res.levels[res.levels.length - 1], 2)],
        [t("Total", "Total"), sg(s.total), s.total >= 0 ? "up" : "down"],
        ["CAGR", sg(s.cagr)],
        [t("Vol", "Vol"), pct(s.vol, 1)],
        ["Sharpe", num(s.sharpe, 2)],
        [t("Queda máx.", "Max DD"), sg(s.max_drawdown, 1), "down"],
        res.bench_label && [`${res.bench_label}`, sg(b.total)],
        res.cdi_stats && ["CDI", sg(res.cdi_stats.total)],
        [t("Giro a.a.", "Turnover p.a."), pct(res.turnover.annual, 0)],
        [t("Custos", "Costs"), pct(res.turnover.costs, 2)],
      ]);
    }
    function build(i: number): HTMLElement[] {
      if (i === 0) {
        const cbox = el("div", { class: "chart-box" });
        const cIdx = "var(--chart-line)", cB = "var(--series-2)", cC = "var(--series-3)";
        const legend = el("div", { class: "chart-legend" },
          el("span", { style: { color: cIdx } }, `■ ${name || "CIX"} ${sg(res.stats?.total)}`), "   ",
          res.bench ? el("span", { style: { color: cB } }, `■ ${res.bench_label} ${sg(res.bench_stats?.total)}`) : null, "   ",
          res.cdi ? el("span", { style: { color: cC } }, `■ CDI ${sg(res.cdi_stats?.total)}`) : null);
        const area = el("div", { class: "cx-chart" }, el("div", { class: "chart-wrap" }, legend, cbox));
        requestAnimationFrame(() => {
          const chart = themedChart(v, makeChart(v, cbox));
          const line = (token: string, data: (number | null)[] | null, width = 2, style = 0) => {
            if (!data) return;
            tokenSeries(v, chart.addSeries(LineSeries, { color: cssVar(token), lineWidth: width as 1 | 2, lineStyle: style, priceLineVisible: false }), token)
              .setData(res.dates.flatMap((x: string, k: number) => (data[k] == null ? [] : [{ time: x as Time, value: data[k] as number }])));
          };
          line("--chart-line", res.levels);
          line("--series-2", res.bench, 1);
          line("--series-3", res.cdi, 1, 2);
          chart.timeScale().fitContent();
        });
        const dd: Col<any>[] = [
          { key: "start", label: t("Início", "Start"), fmt: (x) => date(x) }, { key: "trough", label: t("Fundo", "Trough"), fmt: (x) => date(x) },
          { key: "end", label: t("Recuperação", "Recovery"), fmt: (x) => (x ? date(x) : t("em aberto", "open")) },
          { key: "depth", label: t("Queda", "Depth"), num: true, fmt: (x) => sg(x, 1), cls: () => "down" },
          { key: "days", label: t("Dias", "Days"), num: true },
        ];
        return [strip(), area, box(boxHead(null, t("Piores quedas", "Worst drawdowns")), table(res.drawdowns, dd))];
      }
      if (i === 1) {
        const rows = STATS.filter(([k]) => res.stats?.[k] !== undefined || res.bench_stats?.[k] !== undefined);
        const tbl = el("table", { class: "cx-tbl cx-stats" },
          el("thead", {}, el("tr", {}, el("th", {}, t("Estatística", "Statistic")), el("th", {}, name || "CIX"),
            el("th", {}, res.bench_label ?? t("Benchmark", "Benchmark")), el("th", {}, "CDI"))),
          el("tbody", {}, ...rows.map(([k, pt, en, f]) => el("tr", {}, el("td", {}, t(pt, en)),
            el("td", {}, fmtStat(f, res.stats?.[k])), el("td", {}, fmtStat(f, res.bench_stats?.[k])), el("td", {}, fmtStat(f, res.cdi_stats?.[k]))))));
        const rbox = el("div", { class: "chart-box" });
        const rarea = el("div", { class: "cx-chart cx-chart-s" }, el("div", { class: "chart-wrap" },
          el("div", { class: "chart-legend" }, el("span", { style: { color: "var(--chart-line)" } }, t("■ Vol 6m a.a.", "■ 6m vol p.a.")), "   ",
            res.rolling?.beta ? el("span", { style: { color: "var(--series-2)" } }, t("■ Beta 6m (escala direita)", "■ 6m beta (right scale)")) : null), rbox));
        requestAnimationFrame(() => {
          const ro = res.rolling;
          if (!ro?.dates?.length) return;
          const chart = themedChart(v, makeChart(v, rbox));
          tokenSeries(v, chart.addSeries(LineSeries, { color: cssVar("--chart-line"), lineWidth: 1, priceLineVisible: false, priceScaleId: "left",
            priceFormat: { type: "custom", formatter: (x: number) => `${num(x * 100, 0)}%`, minMove: 0.001 } }), "--chart-line")
            .setData(ro.dates.flatMap((x: string, k: number) => (ro.vol[k] == null ? [] : [{ time: x as Time, value: ro.vol[k] }])));
          chart.priceScale("left").applyOptions({ visible: true });
          if (ro.beta) tokenSeries(v, chart.addSeries(LineSeries, { color: cssVar("--series-2"), lineWidth: 1, priceLineVisible: false }), "--series-2")
            .setData(ro.dates.flatMap((x: string, k: number) => (ro.beta[k] == null ? [] : [{ time: x as Time, value: ro.beta[k] }])));
          chart.timeScale().fitContent();
        });
        return [strip(), el("div", { class: "cx-row" }, box(boxHead(null, t("Estatísticas (perfstats, QuantStats)", "Statistics (perfstats, QuantStats)")), tbl),
          box(boxHead(null, t("Volatilidade e beta móveis (126 pregões)", "Rolling volatility and beta (126 sessions)")), rarea))];
      }
      if (i === 2) {
        const mcols: Col<any>[] = [
          { key: "id", label: t("Membro", "Member") }, { key: "name", label: t("Nome", "Name"), fmt: (x) => x ?? "" },
          { key: "final_weight", label: t("Peso atual", "Current wt"), num: true, fmt: (x) => pct(x, 1), headTitle: t("Peso-alvo do último rebalanceamento corrigido pela variação desde então", "Last target weight drifted by the moves since") },
          { key: "last_target", label: t("Último alvo", "Last target"), num: true, fmt: (x) => pct(x, 1) },
          { key: "avg_weight", label: t("Peso médio", "Avg wt"), num: true, fmt: (x) => pct(x, 1) },
          { key: "return", label: t("Retorno", "Return"), num: true, fmt: (x) => sg(x, 1), heat: true },
          { key: "contribution", label: t("Contribuição", "Contribution"), num: true, fmt: (x) => sg(x, 2), heat: true,
            headTitle: t("Σ (nível no início do período ÷ base) × peso × retorno do membro; soma = retorno do índice + custos", "Σ (level at period start ÷ base) × weight × member return; sums to index return + costs") },
          { key: "first_date", label: t("Desde", "Since"), fmt: (x) => date(x) },
        ];
        const hist = [...res.weights_history].reverse().map((h: any) => ({ ...h,
          top: Object.entries(h.weights as Record<string, number>).sort((a, b) => b[1] - a[1]).slice(0, 8).map(([k, w]) => `${k} ${pct(w, 0)}`).join("  ") }));
        const hcols: Col<any>[] = [
          { key: "date", label: t("Rebalanceamento", "Rebalance"), fmt: (x) => date(x) }, { key: "n", label: "N", num: true },
          { key: "turnover", label: t("Giro", "Turnover"), num: true, fmt: (x) => (x == null ? t("inicial", "initial") : pct(x, 1)) },
          { key: "cost", label: t("Custo", "Cost"), num: true, fmt: (x) => pct(x, 3) },
          { key: "top", label: t("Pesos-alvo", "Target weights") },
        ];
        return [strip(),
          box(boxHead(null, t("Membros", "Members")), table(res.members, mcols, { sortable: true, sec: (r) => r.id, onRow: (r) => v.link(r.id) })),
          box(boxHead(null, t(`Rebalanceamentos (${res.turnover.rebalances}) · giro ${pct(res.turnover.annual, 0)} a.a.`,
            `Rebalances (${res.turnover.rebalances}) · turnover ${pct(res.turnover.annual, 0)} p.a.`)), table(hist, hcols))];
      }
      if (i === 3) {
        return [strip(), box(boxHead(null, `${name || "CIX"} — ${t("retornos mensais (%)", "monthly returns (%)")}`), heatTable(res.monthly)),
          res.bench_monthly ? box(boxHead(null, `${res.bench_label} — ${t("retornos mensais (%)", "monthly returns (%)")}`), heatTable(res.bench_monthly)) : null]
          .filter(Boolean) as HTMLElement[];
      }
      const def = res.definition;
      const errs = Object.entries(res.errors ?? {});
      return [strip(), box(boxHead(null, t("Definição", "Definition")),
        el("div", { class: "cx-note" }, `${label(METHODS, def.method)} · ${label(REB, def.rebal)} · ${t("base", "base")} ${date(res.base_date)} = ${num(def.base, 2)} · `
          + `${def.cost} bps · ${def.basis} · ${def.fx}${def.max < 1 ? ` · ${t("teto", "cap")} ${pct(def.max, 0)}` : ""}${def.top ? ` · top ${def.top}` : ""}`),
        el("div", { class: "cx-note" }, `${t("Membros", "Members")}: ${def.members.join(", ")}`),
        name ? el("div", { class: "cx-note" }, t(`Como série: CIX:${name} (SERIES) e ${name}.CIX (CHART/DES/CORR), quando roteados no worker.`,
          `As a series: CIX:${name} (SERIES) and ${name}.CIX (CHART/DES/CORR), once routed in the worker.`)) : null),
        box(boxHead(null, t("Avisos", "Notes")), ...[...(res.notes ?? []), ...errs.map(([k, e]) => `${k}: ${e}`)].map((x: string) => el("div", { class: "cx-note" }, `• ${x}`))),
        box(boxHead(null, t("Vieses", "Biases")), ...(res.biases ?? []).map((x: string) => el("div", { class: "cx-note" }, `• ${x}`)))];
    }

    await refreshSaved();
    const want = (v.ctx.tails[0] ?? "").trim().toUpperCase();
    if (want && saved.some((s) => s.name === want)) await openSaved(want);
    else {
      if (want) toast(t(`Índice ${want} não encontrado`, `Index ${want} not found`));
      await compute();
    }
  },
});
