// BENCH — the factor-test bench (worker factorbench.py, GET /api/bench). For each signal on B3 stocks (momentum 12-1 and
// 6-1, 1-month reversal, low volatility, size, value, earnings yield, quality): the rank IC and its t, how fast it
// decays over 1, 3, 6 and 12 months, quantile returns and whether they line up, how much of the top and bottom
// buckets changes each month, the long–short curve before and after costs, and what is left of the best signal once
// the fact that several were tried is counted (probabilistic and deflated Sharpe, probability of backtest overfitting).
// No AI. TODAY = today's liquid list (survivorship, said on screen); PIT = the point-in-time universe FACT builds.
import "./addon.css";
import "./bench.css";
import { api, qs } from "../api";
import { register } from "../command";
import { num, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill } from "../ui";
import { legend, lineChart, skeleton, type Line } from "./addonkit";

interface Perf { n: number; ann: number | null; vol: number | null; sharpe: number | null; max_dd: number | null; total: number | null }
interface Sig {
  id: string; pt: string; en: string; fundamentals: boolean; months: number; names: number | null;
  ic: { n: number; mean: number | null; sd: number | null; ir: number | null; hit: number | null; t: number | null };
  decay: { h: number; mean: number | null; n: number }[]; gross: Perf; net: Perf; qmeans: (number | null)[]; monotonic: number | null;
  turn_top: number | null; turn_bot: number | null; rank_ac: number | null;
  overfit: { psr: number | null; dsr: number | null; sr0: number | null } | null;
  series: { months: string[]; ic: (number | null)[]; ls: (number | null)[]; net: (number | null)[]; curve: (number | null)[]; curve_net: (number | null)[] };
}
interface Payload {
  signals: Sig[]; overfit: { trials: number; pbo: { pbo: number; blocks: number; rows: number; combinations: number; sampled: boolean; prob_oos_loss: number; signals: string[] } | null; note: string | null };
  mode: string; n: number; window: string; quantiles: number; cost_bps: number; horizons: number[]; min_names: number; months: number; tickers: number;
  first: string | null; last: string | null; universe: number | null; notes: string[]; errors: unknown; seconds: number; cached: boolean; computed_at: string;
}

const WINDOWS = ["5Y", "10Y", "15Y", "MAX"];
const SIZES = [50, 100, 150];
const QS = [3, 5, 10];
const pp = (v: number | null | undefined, d = 1) => (v == null ? "—" : `${v > 0 ? "+" : ""}${num(v * 100, d)}%`);
const f2 = (v: number | null | undefined, d = 2) => (v == null ? "—" : num(v, d));
const dir = (v: number | null | undefined) => (v == null || v === 0 ? "" : v > 0 ? "up" : "down");
const mmyy = (m: string) => `${m.slice(5, 7)}/${m.slice(2, 4)}`;
const tClass = (x: number | null) => (x == null ? "m" : Math.abs(x) >= 3 ? (x > 0 ? "up" : "down") : Math.abs(x) >= 2 ? "warn" : "m");

register({
  name: "BENCH",
  title: ["Bancada de fatores", "Factor bench"],
  ownTab: true,
  tails: ["PIT", ...WINDOWS, "N50", "N100", "N150", "Q3", "Q5", "Q10"],
  usage: "BENCH [PIT] [5Y|10Y|15Y|MAX] [N50|N100|N150] [Q3|Q5|Q10]",
  examples: ["BENCH", "BENCH PIT 15Y", "BENCH N150 Q10"],
  help: [
    "Bancada de teste de fatores em ações da B3: o sinal realmente ordena o retorno do mês seguinte, por quanto tempo, com que giro — e o melhor dos sinais testados sobrevive ao fato de vários terem sido testados? Sinais (maior = melhor): momento 12-1 e 6-1, reversão de 1 mês, baixa volatilidade, tamanho (pequenas), valor (B/P), lucro/preço e qualidade (ROE). Para cada um, a cada mês com pelo menos 20 ações: IC de postos (Spearman entre o sinal e o retorno total seguinte), média, t, IR e % de meses positivos; decaimento do IC em 1, 3, 6 e 12 meses; retorno anualizado de cada quantil (pesos iguais) e monotonicidade; giro mensal do quantil de cima e de baixo e autocorrelação dos postos; carteira comprada no topo e vendida no fundo, bruta e líquida de custos (bps por unidade negociada). Sobreajuste (Bailey & López de Prado): Sharpe probabilístico, Sharpe deflacionado pelo número de sinais testados com a variância medida entre eles, e a probabilidade de sobreajuste (PBO, CSCV) sobre a matriz meses × sinais. TODAY usa a lista líquida de hoje (viés de sobrevivência); PIT usa o universo ponto-no-tempo do FACT, com empresas que saíram da bolsa. Pesos iguais; sem custo de aluguel, impostos ou impacto de mercado. Sem IA.",
    "Factor-test bench on B3 stocks: does the signal actually rank next month's return, for how long, at what turnover — and does the best of the signals tried survive the fact that several were tried? Signals (higher = better): momentum 12-1 and 6-1, 1-month reversal, low volatility, size (small), value (B/P), earnings yield and quality (ROE). For each, every month with at least 20 stocks: rank IC (Spearman between the signal and the next total return), mean, t, IR and share of positive months; IC decay over 1, 3, 6 and 12 months; annualised return of each quantile (equal weights) and monotonicity; monthly turnover of the top and bottom quantile and rank autocorrelation; a portfolio long the top and short the bottom, gross and net of costs (bps per unit traded). Overfitting (Bailey & López de Prado): probabilistic Sharpe, Sharpe deflated for the number of signals tried with the variance measured across them, and the probability of backtest overfitting (PBO, CSCV) over the months × signals matrix. TODAY uses today's liquid list (survivorship bias); PIT uses FACT's point-in-time universe, with companies that left the exchange. Equal weights; no borrow cost, taxes or market impact. No AI.",
  ],
  async render(v: View) {
    v.subtitle(t("Bancada de fatores", "Factor bench"));
    v.tool.replaceChildren();
    const sig = v.signal;
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const st = {
      mode: tails.includes("PIT") ? "PIT" : "TODAY", window: tails.find((x) => WINDOWS.includes(x)) ?? "10Y",
      n: Number(tails.find((x) => /^N(50|100|150)$/.test(x))?.slice(1) ?? 100), q: Number(tails.find((x) => /^Q(3|5|10)$/.test(x))?.slice(1) ?? 5),
      d: null as Payload | null, sel: null as string | null,
    };
    const cost = el("input", { class: "field sm num bn-cost", type: "number", min: "0", max: "200", step: "5", value: "20", "aria-label": t("Custo em bps", "Cost in bps") }) as HTMLInputElement;
    const run = el("button", { type: "button", class: "btn primary", onclick: () => load() }, t("▶ Testar", "▶ Test")) as HTMLButtonElement;
    const controls = el("div", { class: "bn-ctl" });
    const out = el("div", { class: "adn-col" });
    let seq = 0;
    const name = (s: Sig) => (settings.lang === "en" ? s.en : s.pt);

    const seg = <T extends string | number>(label: string, opts: [T, string][], get: () => T, set: (x: T) => void) =>
      el("label", { class: "bn-f" }, el("span", {}, label), el("div", { class: "seg sm", role: "group", "aria-label": label },
        ...opts.map(([val, text]) => el("button", { type: "button", "aria-pressed": String(get() === val), onclick: () => { set(val); paintControls(); } }, text))));
    const paintControls = () => fill(controls,
      seg(t("Universo", "Universe"), [["TODAY", t("Lista de hoje", "Today's list")], ["PIT", t("Ponto no tempo", "Point in time")]], () => st.mode, (x) => { st.mode = x; }),
      seg(t("Janela", "Window"), WINDOWS.map((w) => [w, w] as [string, string]), () => st.window, (x) => { st.window = x; }),
      seg(t("Ações", "Stocks"), SIZES.map((n) => [n, String(n)] as [number, string]), () => st.n, (x) => { st.n = x; }),
      seg(t("Quantis", "Quantiles"), QS.map((n) => [n, String(n)] as [number, string]), () => st.q, (x) => { st.q = x; }),
      el("label", { class: "bn-f" }, el("span", {}, t("Custo (bps)", "Cost (bps)")), cost),
      run);

    const load = async () => {
      const my = ++seq;
      run.disabled = true;
      fill(out, el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, t("Testando os sinais…", "Testing the signals…"))),
        el("div", { class: "adn-note" }, st.mode === "PIT"
          ? t("Universo ponto-no-tempo: históricos, eventos e arquivos da CVM (vários minutos na 1ª vez; depois fica em cache por 6 h).",
              "Point-in-time universe: histories, events and CVM files (several minutes the first time; cached for 6 h afterwards).")
          : t("Lista líquida de hoje: históricos de preços e fundamentos (cerca de um minuto na 1ª vez; depois fica em cache por 6 h).",
              "Today's liquid list: price histories and fundamentals (about a minute the first time; cached for 6 h afterwards).")), skeleton()));
      try {
        const d = await api<Payload>(`/api/bench?${qs({ mode: st.mode, window: st.window, n: st.n, quantiles: st.q, cost: cost.value || "0" })}`, { signal: sig, timeoutMs: 1_800_000 });
        if (my !== seq) return;
        st.d = d;
        if (!d.signals.some((s) => s.id === st.sel)) st.sel = d.signals[0]?.id ?? null;
        paint();
        v.status({ source: "brapi · COTAHIST · CVM (FACT)", ingested: d.computed_at, badge: d.cached ? "stale" : "fresh", badgeText: d.cached ? t("cache", "cached") : t("calculado", "computed") });
      } catch (e) {
        if (my !== seq || (e as any)?.name === "AbortError") return;
        fill(out, el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, "BENCH")), el("div", { class: "err" }, e instanceof Error ? e.message : String(e))));
      } finally {
        if (my === seq) run.disabled = false;
      }
    };

    const kpi = (label: string, val: string, sub = "", cls = "") => el("div", { class: "adn-kpi" }, el("span", {}, label), el("b", { class: cls }, val), sub ? el("small", {}, sub) : null);
    const bars = (rows: [string, number | null, string][]) => {
      const max = Math.max(1e-12, ...rows.map(([, x]) => Math.abs(x ?? 0)));
      return el("div", { class: "adn-bars bn-bars" }, ...rows.map(([label, x, text]) => el("div", { class: "adn-bar" }, el("span", {}, label),
        el("div", {}, el("i", { class: x != null && x < 0 ? "neg" : "", style: { width: `${x == null ? 0 : Math.max(1, (Math.abs(x) / max) * 100)}%` } })), el("b", { class: dir(x) }, text))));
    };
    const rolling = (xs: (number | null)[], w: number) => xs.map((_, i) => {
      const win = xs.slice(Math.max(0, i - w + 1), i + 1).filter((x): x is number => x != null);
      return win.length >= Math.min(w, 6) ? win.reduce((a, b) => a + b, 0) / win.length : null;
    });

    const paint = () => {
      const d = st.d!;
      const pbo = d.overfit.pbo;
      const best = [...d.signals].filter((s) => s.net.sharpe != null).sort((a, b) => (b.net.sharpe ?? 0) - (a.net.sharpe ?? 0))[0];
      const s = d.signals.find((x) => x.id === st.sel) ?? d.signals[0];
      const head = el("section", { class: "adn-card" },
        el("div", { class: "adn-h" }, el("b", {}, t("Sinais testados", "Signals tested")), el("span", {}, t("evidência mais forte primeiro (|t| do IC)", "strongest evidence first (|t| of the IC)")),
          el("span", { class: "adn-fill" }), el("span", {}, `${d.first ? mmyy(d.first) : ""}–${d.last ? mmyy(d.last) : ""} · ${num(d.seconds, 1)} s`)),
        el("div", { class: "adn-scroll" }, el("table", { class: "grid bn-tbl" },
          el("thead", {}, el("tr", {}, ...[[t("Sinal", "Signal"), ""], [t("Meses", "Months"), "n"], [t("Ações", "Names"), "n"], ["IC", "n"], ["t", "n"], ["IR", "n"], [t("% > 0", "% > 0"), "n"],
            ["IC 12m", "n"], [t("Monot.", "Monot."), "n"], [t("Giro", "Turn."), "n"], [t("L−S a.a.", "L−S p.a."), "n"], ["Sharpe", "n"], [t("Líq. a.a.", "Net p.a."), "n"], [t("Sharpe líq.", "Net Sharpe"), "n"],
            [t("Queda", "Max DD"), "n"], ["PSR", "n"], ["DSR", "n"]].map(([x, cls]) => el("th", { class: cls }, x)))),
          el("tbody", {}, ...d.signals.map((r) => el("tr", { class: `pick${r.id === s?.id ? " sel" : ""}`, tabindex: "0", onclick: () => { st.sel = r.id; paint(); },
            onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); st.sel = r.id; paint(); } } },
            el("td", { title: r.fundamentals ? t("usa balanços da CVM recebidos antes de cada mês", "uses CVM filings received before each month") : "" }, el("b", {}, r.id), el("small", { class: "m" }, ` ${name(r)}`)),
            el("td", { class: "n" }, String(r.months)), el("td", { class: "n" }, r.names == null ? "—" : num(r.names, 0)),
            el("td", { class: `n ${dir(r.ic.mean)}` }, f2(r.ic.mean, 3)), el("td", { class: `n ${tClass(r.ic.t)}` }, f2(r.ic.t, 1)), el("td", { class: "n" }, f2(r.ic.ir)),
            el("td", { class: "n" }, r.ic.hit == null ? "—" : `${num(r.ic.hit * 100, 0)}%`),
            el("td", { class: `n ${dir(r.decay[r.decay.length - 1]?.mean)}` }, f2(r.decay[r.decay.length - 1]?.mean, 3)),
            el("td", { class: "n" }, f2(r.monotonic)), el("td", { class: "n" }, r.turn_top == null ? "—" : `${num(((r.turn_top + (r.turn_bot ?? r.turn_top)) / 2) * 100, 0)}%`),
            el("td", { class: `n ${dir(r.gross.ann)}` }, pp(r.gross.ann)), el("td", { class: "n" }, f2(r.gross.sharpe)),
            el("td", { class: `n ${dir(r.net.ann)}` }, pp(r.net.ann)), el("td", { class: "n" }, f2(r.net.sharpe)), el("td", { class: "n down" }, pp(r.gross.max_dd, 0)),
            el("td", { class: "n" }, r.overfit?.psr == null ? "—" : `${num(r.overfit.psr * 100, 0)}%`),
            el("td", { class: `n ${r.overfit?.dsr == null ? "" : r.overfit.dsr >= 0.95 ? "up" : r.overfit.dsr < 0.5 ? "down" : "warn"}` }, r.overfit?.dsr == null ? "—" : `${num(r.overfit.dsr * 100, 0)}%`)))))),
        el("div", { class: "adn-note" }, t("t do IC: |t| ≥ 3 em verde/vermelho, ≥ 2 em âmbar. DSR = probabilidade de o Sharpe verdadeiro superar o máximo esperado de sinais sem habilidade, dado quantos foram testados aqui.",
                                           "IC t: |t| ≥ 3 in green/red, ≥ 2 in amber. DSR = the probability that the true Sharpe beats the expected maximum of no-skill signals, given how many were tried here.")));
      const kp = el("div", { class: "adn-kpis bn-kpis" },
        kpi(t("Universo", "Universe"), d.mode === "PIT" ? t("Ponto no tempo", "Point in time") : t("Lista de hoje", "Today's list"), `${d.universe ?? d.tickers} ${t("ações", "stocks")} · ${d.window}`, d.mode === "PIT" ? "" : "warn"),
        kpi(t("Meses testados", "Months tested"), String(d.months), `${t("mín.", "min")} ${d.min_names} ${t("ações/mês", "names/month")}`),
        kpi(t("Sinais testados", "Signals tried"), String(d.overfit.trials), t("cada um conta como tentativa", "each one counts as a trial")),
        kpi("PBO", pbo ? `${num(pbo.pbo * 100, 0)}%` : "—", pbo ? t(`${pbo.blocks} blocos · ${pbo.combinations} divisões`, `${pbo.blocks} blocks · ${pbo.combinations} splits`) : (d.overfit.note ?? ""), pbo ? (pbo.pbo >= 0.5 ? "down" : pbo.pbo >= 0.25 ? "warn" : "up") : "m"),
        kpi(t("Melhor líquido", "Best net"), best ? best.id : "—", best ? `Sharpe ${f2(best.net.sharpe)} · DSR ${best.overfit?.dsr == null ? "—" : `${num(best.overfit.dsr * 100, 0)}%`}` : ""));
      fill(out, kp, head, s ? detail(s, d) : null, notes(d));
    };

    const detail = (s: Sig, d: Payload) => {
      const lines: Line[] = [
        { name: t("Long−short bruto", "Long−short gross"), color: "var(--series-1)", values: s.series.curve, width: 1.7 },
        { name: t(`Líquido de ${num(d.cost_bps, 0)} bps`, `Net of ${num(d.cost_bps, 0)} bps`), color: "var(--series-2)", values: s.series.curve_net },
      ];
      const icLines: Line[] = [
        { name: t("IC do mês", "Monthly IC"), color: "var(--text-muted)", values: s.series.ic, width: 1 },
        { name: t("Média de 12 meses", "12-month mean"), color: "var(--accent)", values: rolling(s.series.ic, 12), width: 1.8 },
      ];
      const labels = s.series.months.map(mmyy);
      return el("div", { class: "bn-detail" },
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, s.id), el("span", {}, name(s)), el("span", { class: "adn-fill" }), el("span", {}, t("carteira: topo − fundo, pesos iguais", "portfolio: top − bottom, equal weights"))),
          legend(lines), lineChart(labels, lines, (x) => num(x, 2), 200),
          el("div", { class: "adn-kpis" },
            kpi(t("Bruto a.a.", "Gross p.a."), pp(s.gross.ann), `Sharpe ${f2(s.gross.sharpe)} · vol ${pp(s.gross.vol).replace("+", "")}`, dir(s.gross.ann)),
            kpi(t("Líquido a.a.", "Net p.a."), pp(s.net.ann), `Sharpe ${f2(s.net.sharpe)}`, dir(s.net.ann)),
            kpi(t("Giro mensal", "Monthly turnover"), s.turn_top == null ? "—" : `${num(s.turn_top * 100, 0)}% / ${num((s.turn_bot ?? 0) * 100, 0)}%`, t("topo / fundo", "top / bottom")),
            kpi(t("Autocorr. dos postos", "Rank autocorr."), f2(s.rank_ac), t("1 = sinal lento", "1 = slow signal")),
            kpi("PSR / DSR", `${s.overfit?.psr == null ? "—" : `${num(s.overfit.psr * 100, 0)}%`} / ${s.overfit?.dsr == null ? "—" : `${num(s.overfit.dsr * 100, 0)}%`}`,
              s.overfit?.sr0 == null ? "" : t(`Sharpe a bater: ${f2(s.overfit.sr0)}`, `Sharpe to beat: ${f2(s.overfit.sr0)}`)))),
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, t("IC ao longo do tempo", "IC over time")), el("span", { class: "adn-fill" }),
            el("span", {}, `${t("média", "mean")} ${f2(s.ic.mean, 3)} · t ${f2(s.ic.t, 1)} · ${s.ic.n} ${t("meses", "months")}`)),
          legend(icLines), lineChart(labels, icLines, (x) => num(x, 2), 150),
          el("div", { class: "bn-2" },
            el("div", {}, el("div", { class: "adn-sub" }, t("Decaimento do IC (meses à frente)", "IC decay (months ahead)")),
              bars(s.decay.map((x) => [`${x.h}m`, x.mean, f2(x.mean, 3)] as [string, number | null, string]))),
            el("div", {}, el("div", { class: "adn-sub" }, t(`Retorno a.a. por quantil (1 = sinal mais baixo) · monot. ${f2(s.monotonic)}`, `Return p.a. by quantile (1 = lowest signal) · monot. ${f2(s.monotonic)}`)),
              bars(s.qmeans.map((x, i) => [`Q${i + 1}`, x, pp(x)] as [string, number | null, string]))))));
    };

    const notes = (d: Payload) => el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, t("Método e cuidados", "Method and caveats"))),
      el("ul", { class: "adn-caveats" },
        ...d.notes.map((n) => el("li", { class: /survivorship|sobreviv/i.test(n) ? "warn" : "" }, n.includes(" / ") ? n.split(" / ")[settings.lang === "en" ? 1 : 0] : n)),
        el("li", {}, t("O t só é mostrado para 1 mês: os ICs de 3, 6 e 12 meses se sobrepõem e não são independentes.", "The t is shown for 1 month only: the 3-, 6- and 12-month ICs overlap and are not independent.")),
        el("li", {}, t("Pesos iguais dentro de cada quantil; sem custo de aluguel na ponta vendida, impostos ou impacto de mercado.", "Equal weights inside each quantile; no borrow cost on the short leg, taxes or market impact.")),
        el("li", {}, t("PBO: fração das divisões em que o melhor sinal dentro da amostra ficou abaixo da mediana fora dela. Com poucos sinais é só um indício.",
                       "PBO: the share of splits where the best signal in sample ranked below the median out of sample. With few signals it is only a hint."))));

    v.body.replaceChildren(el("div", { class: "adn" },
      el("header", { class: "adn-top" }, el("span", { class: "adn-title" }, "BENCH"), el("span", { class: "adn-tag" }, t("o sinal ordena o retorno seguinte? por quanto tempo? sobrevive aos custos e às tentativas?",
        "does the signal rank the next return? for how long? does it survive costs and the trials?")), el("span", { class: "adn-fill" }),
        el("button", { type: "button", class: "btn sm ghost", onclick: () => v.newTab?.({ fn: "FCTR", tails: [] }) }, "FCTR ›"),
        el("button", { type: "button", class: "btn sm ghost", onclick: () => v.newTab?.({ fn: "PLUTO", tails: [] }) }, "PLUTO ›"),
        el("button", { type: "button", class: "btn sm ghost", onclick: () => v.newTab?.({ fn: "RBT", tails: [] }) }, "RBT ›")),
      el("div", { class: "bn-body" }, controls, out)));
    paintControls();
    fill(out, el("div", { class: "empty" }, t("Escolha o universo e clique em ▶ Testar. A 1ª execução baixa os históricos (cerca de um minuto na lista de hoje).",
                                              "Pick the universe and click ▶ Test. The first run downloads the histories (about a minute on today's list).")));
  },
});
