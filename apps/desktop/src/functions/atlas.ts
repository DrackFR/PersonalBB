// ATLAS — macro → equity map: an AI of the KRNS family, in a panel (tab) of its own (addon.css + the kit). Worker
// atlas.py (/api/atlas): for each stock of a universe (a B3 index preset or a ticker list) the joint OLS betas to SCEN's
// factors (Ibovespa, rates as a change in pp, the dollar, Brent, the S&P 500) with HAC t-statistics, the implied move for
// a 1-σ move of each factor, the sector summary, and the mean excess return in each cycle phase known at the time.
import "./addon.css";
import "./atlas.css";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, pct, t } from "../format";
import type { View } from "../types";
import { el, fill } from "../ui";
import { addonTop, familyNav, skeleton } from "./addonkit";

type Phase = "recovery" | "expansion" | "slowdown" | "recession";
type Fid = "IBOV" | "USD" | "DI" | "BRENT" | "SPX";
type Lens = Fid | "CYCLE";
const PHASES: Phase[] = ["recovery", "expansion", "slowdown", "recession"];
const PHASE_NAME: Record<Phase, [string, string]> = {
  recovery: ["Recuperação", "Recovery"], expansion: ["Expansão", "Expansion"], slowdown: ["Desaceleração", "Slowdown"], recession: ["Recessão", "Recession"],
};
const PHASE_COLOR: Record<Phase, string> = { recovery: "var(--series-1)", expansion: "var(--up)", slowdown: "var(--warn)", recession: "var(--down)" };
const FIDS: Fid[] = ["IBOV", "DI", "USD", "BRENT", "SPX"];
const SHORT: Record<Fid, [string, string]> = { IBOV: ["Ibov", "Ibov"], DI: ["Juros", "Rates"], USD: ["Dólar", "Dollar"], BRENT: ["Brent", "Brent"], SPX: ["S&P 500", "S&P 500"] };
const LENSES: [Lens, [string, string]][] = [["DI", ["Juros", "Rates"]], ["USD", ["Dólar", "Dollar"]], ["BRENT", ["Petróleo", "Oil"]],
  ["SPX", ["Mercado EUA", "US market"]], ["CYCLE", ["Fase do ciclo", "Cycle phase"]]];
const PRESETS: [string, [string, string]][] = [
  ["IBXL", ["IBrX 50", "IBrX 50"]], ["IBOV", ["Ibovespa (40 maiores)", "Ibovespa (top 40)"]], ["IDIV", ["Dividendos (IDIV)", "Dividends (IDIV)"]],
  ["SMLL", ["Small Cap (40 maiores)", "Small Cap (top 40)"]], ["IFNC", ["Financeiro (IFNC)", "Financials (IFNC)"]],
  ["IMAT", ["Materiais Básicos (IMAT)", "Basic Materials (IMAT)"]], ["ICON", ["Consumo (ICON)", "Consumer (ICON)"]],
  ["IEEX", ["Energia Elétrica (IEE)", "Electric Utilities (IEE)"]], ["UTIL", ["Utilidade Pública (UTIL)", "Utilities (UTIL)"]],
  ["INDX", ["Industrial (INDX)", "Industrials (INDX)"]], ["IMOB", ["Imobiliário (IMOB)", "Real Estate (IMOB)"]],
];
const LIST = "LIST";
const COUNTRIES: [string, [string, string]][] = [["BRA", ["Brasil", "Brazil"]], ["USA", ["EUA", "USA"]], ["CHN", ["China", "China"]], ["G7", ["G7", "G7"]]];
const mmyy = (m: string | null | undefined) => (m ? `${m.slice(5, 7)}/${m.slice(2, 4)}` : "");
const sg = (v: number | null | undefined, d = 1) => (v == null ? "—" : `${v > 0 ? "+" : ""}${num(v === 0 ? 0 : v * 100, d)}%`);
const chip = (p: Phase | null | undefined) => (p ? el("span", { class: "adn-chip", style: { background: PHASE_COLOR[p] } }, t(...PHASE_NAME[p])) : el("span", {}, "—"));
/** A factor move in its own unit: returns in %, the rate in pp. */
const fmove = (f: Fid, v: number | null | undefined, d = 1) => (v == null ? "—" : f === "DI" ? `${v > 0 ? "+" : ""}${num(v, 2)} pp` : sg(v, d));
/** Heat class of a beta cell from its t-statistic: filled when |t| > 2, tinted when |t| > 1, muted otherwise. */
const heat = (b: number | null | undefined, tv: number | null | undefined) => {
  if (b == null || tv == null) return "atl-ns";
  const a = Math.abs(tv);
  if (a > 2) return b > 0 ? "heat-up" : "heat-down";
  if (a > 1) return b > 0 ? "atl-w-up" : "atl-w-down";
  return "atl-ns";
};

register({
  name: "ATLAS",
  title: ["Atlas · mapa macro → ações", "Atlas · macro → equity map"],
  ownTab: true,
  tails: PRESETS.map(([c]) => c),
  usage: "ATLAS [universe|tickers]",
  examples: ["ATLAS", "ATLAS IDIV", "ATLAS PETR4,VALE3,ITUB4,WEGE3"],
  help: [
    "Atlas (KRNS AI) — mapa macro → ações: quais ações e setores, fora da sua carteira, andam com juros, dólar, petróleo e a bolsa americana, e como se comportaram em cada fase do ciclo. Para cada ação de um universo (índice da B3 — membros de hoje, 40 maiores — ou uma lista de até 40), MQO conjunto dos retornos totais sobre os fatores do SCEN: Ibovespa, juros (variação em p.p.: DI1 1 ano, ou CDI ≈ Selic quando o histórico DI1 local não cobre a janela), dólar, Brent e S&P 500; t de Newey–West (HAC). Num modelo conjunto o beta de cada fator é a sensibilidade parcial depois do mercado. Mostra o movimento implícito por 1 σ de cada fator (β × σ), o resumo por setor (beta mediano, % de nomes com |t| > 2), o movimento do último mês de cada fator em σ e a fase do ciclo em vigor; na lente de ciclo, o retorno médio mensal acima do CDI em cada fase do OECD CLI já publicado (2 meses antes), 10 anos. Clique numa linha para abrir a ação. Betas são instáveis; correlação não é causalidade; não é recomendação.",
    "Atlas (KRNS AI) — macro → equity map: which stocks and sectors outside your portfolio move with rates, the dollar, oil and the US market, and how they behaved in each phase of the cycle. For each stock of a universe (a B3 index — today's members, top 40 — or a list of up to 40), joint OLS of total returns on SCEN's factors: Ibovespa, rates (change in pp: DI1 1-year, or CDI ≈ Selic when the local DI1 history does not cover the window), the dollar, Brent and the S&P 500; Newey–West (HAC) t. In a joint model each factor's beta is the partial sensitivity after the market. Shows the implied move for 1 σ of each factor (β × σ), the sector summary (median beta, % of names with |t| > 2), each factor's last-month move in σ and the cycle phase in force; in the cycle lens, the mean monthly return above the CDI in each phase of the OECD CLI already published (2 months before), 10 years. Click a row to open the stock. Betas are unstable; correlation is not causation; not a recommendation.",
  ],
  async render(v: View) {
    v.subtitle(t("Mapa macro → ações", "Macro → equity map"));
    v.tool.replaceChildren();
    const sig = v.signal;
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const preset0 = tails.length === 1 && PRESETS.some(([c]) => c === tails[0]) ? tails[0] : tails.length ? LIST : "IBXL";
    const universe = el("select", { class: "field", "aria-label": t("Universo", "Universe") },
      ...PRESETS.map(([c, n]) => el("option", { value: c, selected: c === preset0 }, t(...n))),
      el("option", { value: LIST, selected: preset0 === LIST }, t("Lista de tickers…", "Ticker list…"))) as HTMLSelectElement;
    const tickers = el("input", { class: "field", value: preset0 === LIST ? tails.join(", ") : "", placeholder: "PETR4, VALE3, ITUB4…",
                                  "aria-label": t("Tickers (até 40)", "Tickers (up to 40)"), spellcheck: "false" }) as HTMLInputElement;
    const country = el("select", { class: "field", "aria-label": t("Ciclo de", "Cycle of") },
      ...COUNTRIES.map(([c, n]) => el("option", { value: c }, t(...n)))) as HTMLSelectElement;
    const years = el("select", { class: "field", "aria-label": t("Janela", "Window") },
      ...[1, 2, 3, 4, 5].map((y) => el("option", { value: String(y), selected: y === 3 }, t(`${y} ano${y > 1 ? "s" : ""}`, `${y} year${y > 1 ? "s" : ""}`)))) as HTMLSelectElement;
    let freq = "W";
    const freqSeg = el("div", { class: "seg sm", role: "group", "aria-label": t("Frequência", "Frequency") });
    const paintFreq = () => fill(freqSeg, ...[["W", t("Semanal", "Weekly")], ["D", t("Diária", "Daily")]].map(([k, n]) =>
      el("button", { type: "button", "aria-pressed": String(freq === k), onclick: () => { freq = k; paintFreq(); } }, n)));
    paintFreq();
    const syncList = () => { tickers.disabled = universe.value !== LIST; };
    universe.addEventListener("change", syncList);
    syncList();
    const btn = el("button", { type: "button", class: "btn primary", onclick: () => load() }, t("▶ Calcular", "▶ Compute")) as HTMLButtonElement;
    const nowBox = el("div");
    const out = el("div", { class: "adn-col" });
    let seq = 0;
    let lens: Lens = "DI";
    let data: any = null;
    let sortKey = "";
    let sortDir = -1;

    const load = async () => {
      const my = ++seq;
      btn.disabled = true;
      fill(out, el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, t("Calculando…", "Computing…"))),
        el("div", { class: "adn-note" }, t("Séries de retorno total de até 40 ações, cinco fatores, CDI e o ciclo — a 1ª vez pode levar até um minuto; depois fica em cache.",
                                           "Total-return series of up to 40 stocks, five factors, the CDI and the cycle — the first run can take up to a minute; then it is cached.")), skeleton()));
      try {
        const q = universe.value === LIST ? { tickers: tickers.value } : { universe: universe.value };
        const d = await api(`/api/atlas?${qs({ ...q, country: country.value, years: years.value, freq })}`, { signal: sig, timeoutMs: 240_000 });
        if (my !== seq) return;
        data = d;
        paintNow(d);
        paint();
        v.status({ source: "brapi · BCB (PTAX, CDI) · OECD CLI (FRED)", ingested: d.computed_at, badge: d.stale ? "stale" : "fresh",
                   badgeText: d.stale ? t("cache", "cached") : t("calculado", "computed") });
      } catch (e) {
        if (my !== seq || (e as any)?.name === "AbortError") return;
        fill(nowBox);
        fill(out, el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, "Atlas")), el("div", { class: "err" }, e instanceof Error ? e.message : String(e))));
      } finally {
        if (my === seq) btn.disabled = false;
      }
    };

    const fac = (d: any, f: Fid) => d.factors.find((x: any) => x.id === f);
    const fname = (d: any, f: Fid) => { const x = fac(d, f); return x ? t(x.pt, x.en) : f; };
    const open = (tk: string) => v.newTab?.({ fn: "DESC", tails: [tk] });

    const paintNow = (d: any) => {
      const ph = d.cycle?.phase_now;
      const zmax = Math.max(2, ...d.used.map((f: Fid) => Math.abs(fac(d, f)?.z_1m ?? 0)));
      fill(nowBox,
        el("div", { class: "adn-kpis" }, el("div", { class: "adn-kpi" }, el("span", {}, t("Fase em vigor", "Phase in force")), el("b", {}, chip(ph?.phase)),
          ph?.cli_month ? el("small", {}, t(`CLI de ${mmyy(ph.cli_month)} · ${ph.months} meses · vale p/ ${mmyy(ph.for_month)}`,
                                            `CLI of ${mmyy(ph.cli_month)} · ${ph.months} months · for ${mmyy(ph.for_month)}`)) : null)),
        el("div", { class: "adn-sub" }, t("Último mês, em σ", "Last month, in σ")),
        el("div", { class: "atl-now" }, ...FIDS.filter((f) => d.used.includes(f)).map((f) => {
          const x = fac(d, f);
          const z = x?.z_1m;
          const w = z == null ? 0 : Math.min(50, (Math.abs(z) / zmax) * 50);
          return el("div", { class: "atl-nrow", title: `${fname(d, f)} · σ ${t("mensal", "monthly")} ${fmove(f, x?.sigma_m)} · ${x?.last_date ?? ""}` },
            el("span", {}, t(...SHORT[f])),
            el("span", { class: "n" }, fmove(f, x?.move_1m)),
            el("div", { class: "atl-track" }, el("i", { class: z != null && z < 0 ? "neg" : "pos", style: z != null && z < 0 ? { right: "50%", width: `${w}%` } : { left: "50%", width: `${w}%` } })),
            el("b", { class: z == null ? "" : Math.abs(z) > 2 ? (z > 0 ? "up" : "down") : "" }, z == null ? "—" : `${z > 0 ? "+" : ""}${num(z, 1)}σ`));
        })),
        el("div", { class: "adn-note" }, t(`Movimento dos últimos 30 dias ÷ σ dos movimentos mensais na janela. ${d.cycle?.series ?? ""}`,
                                           `Move over the last 30 days ÷ σ of monthly moves in the window. ${d.cycle?.series ?? ""}`)));
    };

    const paint = () => {
      const d = data;
      if (!d) return;
      const lensSeg = el("div", { class: "seg", role: "tablist", "aria-label": t("Lente", "Lens") },
        ...LENSES.map(([k, n]) => el("button", { type: "button", role: "tab", "aria-selected": String(lens === k), disabled: k !== "CYCLE" && !d.used.includes(k),
                                                 onclick: () => { lens = k; sortKey = ""; paint(); } }, t(...n))));
      const head = el("section", { class: "adn-card atl-headcard" },
        el("div", { class: "adn-h" }, el("b", {}, t(d.universe.pt, d.universe.en)),
          el("span", {}, `${d.stocks.length} ${t("ações", "stocks")}${d.dropped.length ? ` · ${d.dropped.length} ${t("fora", "dropped")}` : ""}`),
          el("span", { class: "adn-fill" }),
          el("span", {}, `${date(d.since)} → ${date(d.today)} · ${d.freq === "W" ? t("semanal", "weekly") : t("diária", "daily")} · ${t(d.t_kind.pt, d.t_kind.en)}`)),
        el("div", { class: "atl-lensrow" }, lensSeg, el("span", { class: "adn-fill" }),
          el("button", { type: "button", class: "btn sm", onclick: () => v.newTab?.({ fn: "SCEN", tails: [] }) }, "SCEN ›"),
          el("button", { type: "button", class: "btn sm", onclick: () => v.newTab?.({ fn: "ERA", tails: [d.country] }) }, "ERA ›"),
          el("button", { type: "button", class: "btn sm", onclick: () => v.newTab?.({ fn: "CYCL", tails: [] }) }, "CYCL ›")));
      fill(out, head, ...(lens === "CYCLE" ? cycleLens(d) : factorLens(d, lens)), dropped(d), method(d));
    };

    const factorLens = (d: any, f: Fid): HTMLElement[] => {
      const x = fac(d, f);
      const rows = d.stocks.filter((s: any) => s.beta?.[f] != null);
      const by = [...rows].sort((a: any, b: any) => b.beta[f] - a.beta[f]);
      const unit = f === "DI" ? t("β = retorno por +1 p.p.", "β = return per +1 pp") : t("β = retorno por +1% do fator", "β = return per +1% of the factor");
      const top = (list: any[], title: string) => el("div", { class: "atl-half" }, el("div", { class: "adn-sub" }, title),
        el("table", { class: "grid" },
          el("thead", {}, el("tr", {}, el("th", {}, t("Ação", "Stock")), el("th", { class: "n atl-nocase" }, "β"), el("th", { class: "n atl-nocase" }, "t"),
            el("th", { class: "n atl-nocase", title: t("β × σ do fator", "β × the factor's σ") }, t("1 σ →", "1 σ →")))),
          el("tbody", {}, ...list.map((s: any) => el("tr", { class: "atl-click", onclick: () => open(s.ticker), title: `${s.name ?? s.ticker} · ${t(s.sector.pt, s.sector.en)}` },
            el("td", {}, s.ticker),
            el("td", { class: `n ${heat(s.beta[f], s.t[f])}` }, num(s.beta[f], 2)),
            el("td", { class: "n" }, num(s.t[f], 1)),
            el("td", { class: `n ${s.implied[f] > 0 ? "up" : s.implied[f] < 0 ? "down" : ""}` }, sg(s.implied[f])))))));
      const k = Math.min(8, Math.ceil(by.length / 2));
      const secs = d.sectors.filter((g: any) => g.factors[f]?.median_beta != null);
      const smax = Math.max(1e-9, ...secs.map((g: any) => Math.abs(g.factors[f].median_beta)));
      return [
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, fname(d, f)), el("span", { class: "adn-fill" }),
            el("span", { class: "atl-nocase" }, `σ ${d.freq === "W" ? t("semanal", "weekly") : t("diário", "daily")} ${fmove(f, x?.sigma, 2)} · ${unit}`)),
          el("div", { class: "atl-pair" }, top(by.slice(0, k), t("Mais sensíveis para cima", "Most positive sensitivity")),
            top(by.slice(-k).reverse(), t("Mais sensíveis para baixo", "Most negative sensitivity"))),
          el("div", { class: "adn-note" }, f === "IBOV" ? t("Beta ao Ibovespa no modelo conjunto.", "Beta to the Ibovespa in the joint model.")
            : t("Sensibilidade parcial depois do mercado (Ibovespa fixo) — é o que a regressão conjunta dá. 1 σ → = movimento médio associado a um movimento de 1 σ do fator, não previsão.",
                "Partial sensitivity after the market (Ibovespa held fixed) — what the joint regression gives. 1 σ → = the average move associated with a 1-σ move of the factor, not a forecast."))),
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, t("Por setor", "By sector")), el("span", { class: "adn-fill" }),
            el("span", { class: "atl-nocase" }, t("β mediano · % com |t| > 2", "median β · % with |t| > 2"))),
          el("div", { class: "atl-sbars" }, ...secs.map((g: any) => {
            const b = g.factors[f].median_beta;
            const w = (Math.abs(b) / smax) * 50;
            return el("div", { class: "atl-sbar", title: g.tickers.join(", ") },
              el("span", {}, `${t(g.pt, g.en)} (${g.n})`),
              el("div", { class: "atl-track" }, el("i", { class: b < 0 ? "neg" : "pos", style: b < 0 ? { right: "50%", width: `${w}%` } : { left: "50%", width: `${w}%` } })),
              el("b", {}, num(b, 2)), el("small", {}, pct(g.factors[f].share_sig, 0)));
          }))),
        heatTable(d, f),
      ];
    };

    const sortable = (key: string, label: string, title = "") => el("th", {
      class: `sortable ${key === "ticker" || key === "sector" ? "" : "n"}`, title: title || undefined,
      "aria-sort": sortKey === key ? (sortDir < 0 ? "descending" : "ascending") : undefined,
      onclick: () => { if (sortKey === key) sortDir = -sortDir; else { sortKey = key; sortDir = key === "ticker" || key === "sector" ? 1 : -1; } paint(); },
    }, label);

    const sorted = (rows: any[], val: (s: any, k: string) => any) => {
      const k = sortKey;
      return [...rows].sort((a, b) => {
        const x = val(a, k), y = val(b, k);
        if (x == null && y == null) return 0;
        if (x == null) return 1;
        if (y == null) return -1;
        return (typeof x === "string" ? x.localeCompare(y) : x - y) * sortDir;
      });
    };

    const heatTable = (d: any, f: Fid) => {
      if (!sortKey) { sortKey = f; sortDir = -1; }
      const used: Fid[] = FIDS.filter((x) => d.used.includes(x));
      const val = (s: any, k: string) => (k === "ticker" ? s.ticker : k === "sector" ? t(s.sector.pt, s.sector.en) : k === "r2" ? s.r2 : k === "n" ? s.n : s.beta?.[k]);
      return el("section", { class: "adn-card" },
        el("div", { class: "adn-h" }, el("b", {}, t("Mapa de betas", "Beta map")), el("span", { class: "adn-fill" }),
          el("span", { class: "atl-nocase" }, t("célula = β; cor pelo t (cheia |t| > 2, clara |t| > 1, apagada se não significativo)", "cell = β; colour by t (filled |t| > 2, light |t| > 1, muted if insignificant)"))),
        el("div", { class: "adn-scroll" }, el("table", { class: "grid atl-heat" },
          el("thead", {}, el("tr", {}, sortable("ticker", t("Ação", "Stock")), sortable("sector", t("Setor", "Sector")),
            ...used.map((x) => { const th = sortable(x, t(...SHORT[x]), `${fname(d, x)} · ${x === "DI" ? t("β por p.p.", "β per pp") : "β"}`); if (x === f) th.classList.add("atl-curcol"); return th; }),
            sortable("r2", "R²"), sortable("n", t("Obs.", "Obs."), t("observações e amostra", "observations and sample")))),
          el("tbody", {}, ...sorted(d.stocks, val).map((s: any) => el("tr", { class: "atl-click", onclick: () => open(s.ticker), title: `${s.name ?? s.ticker} · ${date(s.start)} → ${date(s.end)}` },
            el("td", {}, s.ticker), el("td", { class: "lbl" }, t(s.sector.pt, s.sector.en)),
            ...used.map((x) => el("td", { class: `n ${heat(s.beta[x], s.t[x])} ${x === f ? "atl-cur" : ""}`,
                                         title: `t ${num(s.t[x], 2)} (HAC) · t ${t("clássico", "classical")} ${num(s.t_ols[x], 2)} · 1 σ → ${sg(s.implied[x])} · ${t("último mês", "last month")} → ${sg(s.now[x])}` },
              num(s.beta[x], 2))),
            el("td", { class: "n" }, num(s.r2, 2)), el("td", { class: "n muted" }, String(s.n))))))));
    };

    const cycleLens = (d: any): HTMLElement[] => {
      const cur: Phase | null = d.cycle?.phase_now?.phase ?? null;
      const mo = d.cycle?.months ?? {};
      if (!d.stocks.some((s: any) => s.phases)) {
        return [el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, t("Fase do ciclo", "Cycle phase"))),
          el("div", { class: "empty" }, t("Sem fases do ciclo (CLI ou CDI indisponível).", "No cycle phases (CLI or CDI unavailable).")))];
      }
      if (!sortKey || !(PHASES as string[]).concat(["ticker", "sector"]).includes(sortKey)) { sortKey = cur ?? "expansion"; sortDir = -1; }
      const val = (s: any, k: string) => (k === "ticker" ? s.ticker : k === "sector" ? t(s.sector.pt, s.sector.en) : s.phases?.[k]?.mean);
      const cell = (p: any, ph: Phase) => {
        if (!p || p.mean == null) return el("td", { class: `n atl-ns ${ph === cur ? "atl-cur" : ""}` }, "—");
        const cls = p.few ? "atl-ns" : Math.abs(p.mean) > 0.01 ? (p.mean > 0 ? "heat-up" : "heat-down") : p.mean > 0 ? "atl-w-up" : "atl-w-down";
        return el("td", { class: `n ${cls} ${ph === cur ? "atl-cur" : ""}`, title: t(`${p.n} meses · acerto ${pct(p.hit, 0)} · ${sg(p.mean_ann)} a.a.${p.few ? " · poucos meses" : ""}`,
                                                                                         `${p.n} months · hit rate ${pct(p.hit, 0)} · ${sg(p.mean_ann)} p.a.${p.few ? " · too few months" : ""}`) },
          sg(p.mean, 1));
      };
      const phHead = (ph: Phase) => {
        const th = sortable(ph, `${t(...PHASE_NAME[ph])} (${mo[ph] ?? 0}m)`, mo[ph] < d.cycle.min_months ? t("poucos meses", "too few months") : "");
        if (ph === cur) th.classList.add("atl-curcol");
        return th;
      };
      return [
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, t("Retorno mensal acima do CDI por fase", "Monthly return above the CDI by phase")), chip(cur), el("span", { class: "adn-fill" }),
            el("span", {}, `${mmyy(d.cycle.since)}–${mmyy(d.cycle.until)} · ${d.cycle.series ?? ""}`)),
          el("div", { class: "adn-scroll" }, el("table", { class: "grid atl-heat" },
            el("thead", {}, el("tr", {}, sortable("ticker", t("Ação", "Stock")), sortable("sector", t("Setor", "Sector")), ...PHASES.map(phHead))),
            el("tbody", {}, ...sorted(d.stocks, val).map((s: any) => el("tr", { class: "atl-click", onclick: () => open(s.ticker), title: s.name ?? s.ticker },
              el("td", {}, s.ticker), el("td", { class: "lbl" }, t(s.sector.pt, s.sector.en)), ...PHASES.map((ph) => cell(s.phases?.[ph], ph))))))),
          el("div", { class: "adn-note" }, t(`Média mensal do retorno total menos o CDI; cada mês com a fase do CLI de ${d.cycle.lag} meses antes (a já publicada). Apagado = menos de ${d.cycle.min_months} meses na fase. Passe o mouse para o acerto (meses acima do CDI).`,
                                             `Mean monthly total return minus the CDI; each month with the CLI phase of ${d.cycle.lag} months before (the one already published). Muted = fewer than ${d.cycle.min_months} months in the phase. Hover for the hit rate (months above the CDI).`))),
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, t("Por setor (mediana)", "By sector (median)"))),
          el("div", { class: "adn-scroll" }, el("table", { class: "grid atl-heat" },
            el("thead", {}, el("tr", {}, el("th", {}, t("Setor", "Sector")), el("th", { class: "n" }, "N"),
              ...PHASES.map((ph) => el("th", { class: `n ${ph === cur ? "atl-curcol" : ""}` }, t(...PHASE_NAME[ph]))))),
            el("tbody", {}, ...d.sectors.map((g: any) => el("tr", { title: g.tickers.join(", ") }, el("td", {}, t(g.pt, g.en)), el("td", { class: "n muted" }, String(g.n)),
              ...PHASES.map((ph) => {
                const m = g.phases[ph]?.median_mean;
                const cls = m == null ? "atl-ns" : Math.abs(m) > 0.01 ? (m > 0 ? "heat-up" : "heat-down") : m > 0 ? "atl-w-up" : "atl-w-down";
                return el("td", { class: `n ${cls} ${ph === cur ? "atl-cur" : ""}` }, m == null ? "—" : sg(m, 1));
              }))))))),
      ];
    };

    const dropped = (d: any) => (d.dropped.length ? el("section", { class: "adn-card" },
      el("div", { class: "adn-h" }, el("b", {}, t("Fora da análise", "Dropped")), el("span", {}, String(d.dropped.length))),
      el("table", { class: "grid" }, el("tbody", {}, ...d.dropped.map((x: any) => el("tr", {}, el("td", {}, x.ticker), el("td", { class: "lbl" }, t(x.reason.pt, x.reason.en))))))) : null);

    const method = (d: any) => el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, t("Método e cuidados", "Method and caveats"))),
      el("div", { class: "adn-note" }, t(d.method.pt, d.method.en)),
      el("ul", { class: "adn-caveats" }, ...[...d.caveats, ...d.notes].map((c: any) => el("li", {}, t(c.pt, c.en)))),
      el("div", { class: "adn-note" }, `${t("fatores até", "factors up to")} ${Object.entries(d.vintage.factors).map(([k, x]) => `${k} ${date(x as string)}`).join(" · ")} · `
        + `${t("preços até", "prices up to")} ${date(d.vintage.prices_last)} · CLI ${mmyy(d.vintage.cli_month)} · ${t("calculado", "computed")} ${date(d.computed_at)}`
        + (d.universe.truncated ? ` · ${t(`${d.universe.truncated} membros menores fora (limite ${d.max_names})`, `${d.universe.truncated} smaller members left out (cap ${d.max_names})`)}` : "")));

    v.body.replaceChildren(el("div", { class: "adn" },
      addonTop("Atlas", ["mapa macro → ações: juros, dólar, petróleo, EUA e o ciclo", "macro → equity map: rates, the dollar, oil, the US and the cycle"], familyNav("ATLAS", v)),
      el("div", { class: "adn-body" },
        el("div", { class: "adn-col" },
          el("section", { class: "adn-card" },
            el("div", { class: "adn-h" }, el("b", {}, t("Universo", "Universe"))),
            el("span", { class: "adn-lbl" }, t("Índice (membros de hoje)", "Index (today's members)")), universe,
            el("span", { class: "adn-lbl" }, t("ou tickers (vírgulas; até 40)", "or tickers (commas; up to 40)")), tickers,
            el("div", { class: "adn-row" },
              el("label", {}, el("span", { class: "adn-lbl" }, t("Ciclo de", "Cycle of")), country),
              el("label", {}, el("span", { class: "adn-lbl" }, t("Janela", "Window")), years)),
            el("div", { class: "adn-row" }, freqSeg, el("span", { class: "adn-fill" }), btn)),
          el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, t("Agora", "Now"))), nowBox)),
        out)));
    load();
  },
});
