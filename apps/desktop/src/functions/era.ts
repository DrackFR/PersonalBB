// ERA — "cria portfólios otimizados baseados no ciclo econômico": an AI of the KRNS family, in a panel (tab) of its own,
// with the kit's controls and tables (layout in addon.css). Worker era.py (/api/era): monthly total returns split by the OECD CLI phase
// known at the time (CYCL's rule), per-phase behaviour of each asset, max-Sharpe / min-variance / risk-parity portfolios
// per phase (PORTOPT's solvers), the portfolio for the phase in force and a walk-forward back-test against a static
// max-Sharpe portfolio, equal weight and the CDI.
import "./addon.css";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, pct, t } from "../format";
import type { View } from "../types";
import { el, fill } from "../ui";
import { addonTop, familyNav, legend, lineChart, skeleton, type Line } from "./addonkit";

type Phase = "recovery" | "expansion" | "slowdown" | "recession";
const PHASES: Phase[] = ["recovery", "expansion", "slowdown", "recession"];
const PHASE_NAME: Record<Phase, [string, string]> = {
  recovery: ["Recuperação", "Recovery"], expansion: ["Expansão", "Expansion"], slowdown: ["Desaceleração", "Slowdown"], recession: ["Recessão", "Recession"],
};
// Phase colours as in CYCL (cycles.ts): tokens, so the chips and headers follow the theme.
const PHASE_COLOR: Record<Phase, string> = { recovery: "var(--series-1)", expansion: "var(--up)", slowdown: "var(--warn)", recession: "var(--down)" };
const COUNTRIES: [string, [string, string]][] = [["BRA", ["Brasil", "Brazil"]], ["USA", ["EUA", "USA"]], ["CHN", ["China", "China"]], ["G7", ["G7", "G7"]]];
const DEFAULT = "BOVA11, DIVO11, IVVB11, GOLD.CMD, USDBRL.FX";
const mmyy = (m: string | null | undefined) => (m ? `${m.slice(5, 7)}/${m.slice(2, 4)}` : "");
const chip = (p: Phase | null | undefined) => (p ? el("span", { class: "adn-chip", style: { background: PHASE_COLOR[p], color: "var(--on-heat)" } }, t(...PHASE_NAME[p])) : el("span", {}, "—"));
const sg = (v: number | null | undefined, d = 1) => (v == null ? "" : `${v > 0 ? "+" : ""}${num(v === 0 ? 0 : v * 100, d)}%`);

register({
  name: "ERA",
  title: ["Era · portfólios pelo ciclo econômico", "Era · portfolios by the economic cycle"],
  ownTab: true,
  tails: ["BRA", "USA", "CHN", "G7"],
  usage: "ERA [BRA|USA|CHN|G7]",
  examples: ["ERA", "ERA USA"],
  help: [
    "Era (KRNS AI) — cria portfólios otimizados baseados no ciclo econômico. Cada mês da história recebe a fase do ciclo (OECD CLI do país, a mesma regra do CYCL: expansão, desaceleração, recessão, recuperação) que já estava publicada (CLI de 2 meses antes). Por fase: retorno, volatilidade e Sharpe (sobre o CDI) de cada ativo e as carteiras de máximo Sharpe, mínima variância, paridade de risco e pesos iguais (solvers do PORTOPT, μ e Σ anualizados, Ledoit–Wolf, teto por ativo). Mostra a carteira para a fase em vigor e um backtest walk-forward: a cada mês, pesos calculados só com meses anteriores da mesma fase (todos os anteriores enquanto a fase é rara) × máximo Sharpe estático × pesos iguais × CDI, com custo de giro. Universo padrão com 10 anos de histórico: BOVA11, DIVO11, IVVB11, ouro e dólar em reais (ETFs de renda fixa da B3 têm só meses de histórico na fonte). Retornos totais (proventos reinvestidos; USD pela PTAX). Poucos meses por fase: estimativas instáveis; não é recomendação.",
    "Era (KRNS AI) — builds portfolios optimised for the economic cycle. Every month of history gets the cycle phase (the country's OECD CLI, CYCL's rule: expansion, slowdown, recession, recovery) that was already published (the CLI of 2 months before). Per phase: each asset's return, volatility and Sharpe (over the CDI) and the maximum-Sharpe, minimum-variance, risk-parity and equal-weight portfolios (PORTOPT's solvers, annualised μ and Σ, Ledoit–Wolf, a cap per asset). Shows the portfolio for the phase in force and a walk-forward back-test: each month, weights from earlier months of the same phase only (all earlier months while the phase is rare) × static maximum Sharpe × equal weight × CDI, with turnover costs. Default universe with 10 years of history: BOVA11, DIVO11, IVVB11, gold and the dollar in BRL (B3 fixed-income ETFs only have months of history in the source). Total returns (proceeds reinvested; USD at PTAX). Few months per phase: unstable estimates; not a recommendation.",
  ],
  async render(v: View) {
    v.subtitle(t("Portfólios pelo ciclo", "Portfolios by the cycle"));
    v.tool.replaceChildren();
    const sig = v.signal;
    const country0 = COUNTRIES.find(([c]) => v.ctx.tails.includes(c))?.[0] ?? "BRA";
    const tickers = el("input", { class: "field adn-wide", value: DEFAULT, "aria-label": t("Ativos", "Assets"), spellcheck: "false" }) as HTMLInputElement;
    const country = el("select", { class: "field adn-wide", "aria-label": t("País do ciclo", "Cycle country") },
      ...COUNTRIES.map(([c, n]) => el("option", { value: c, selected: c === country0 }, t(...n)))) as HTMLSelectElement;
    const maxw = el("input", { class: "field adn-wide", value: "40", type: "number", min: "5", max: "100", "aria-label": t("Teto por ativo (%)", "Cap per asset (%)") }) as HTMLInputElement;
    const cov = el("select", { class: "field adn-wide", "aria-label": "Σ" }, el("option", { value: "LW" }, "Ledoit–Wolf"), el("option", { value: "SAMPLE" }, t("Amostral", "Sample"))) as HTMLSelectElement;
    const cost = el("input", { class: "field adn-wide", value: "10", type: "number", min: "0", max: "200", "aria-label": t("Custo (bps)", "Cost (bps)") }) as HTMLInputElement;
    const btn = el("button", { type: "button", class: "btn primary", onclick: () => load() }, t("▶ Calcular", "▶ Compute")) as HTMLButtonElement;
    const phaseBox = el("div");
    const out = el("div", { class: "adn-col" });
    let seq = 0;

    const load = async () => {
      const my = ++seq; // a slower answer for older inputs never overwrites a newer one
      btn.disabled = true;
      fill(out, el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, t("Calculando…", "Computing…"))),
        el("div", { class: "adn-note" }, t("Séries mensais, fases do ciclo, otimizações e o backtest walk-forward (a 1ª vez leva alguns segundos).",
                                           "Monthly series, cycle phases, optimisations and the walk-forward back-test (the first time takes a few seconds).")), skeleton()));
      try {
        const d = await api(`/api/era?${qs({ tickers: tickers.value, country: country.value, max: maxw.value, cov: cov.value, cost: cost.value })}`,
                            { signal: sig, timeoutMs: 180_000 });
        if (my !== seq) return;
        paint(d);
        v.status({ source: `${d.cycle?.source ?? "OECD CLI"} · brapi · BCB (CDI, PTAX)`, ingested: d.computed_at, badge: d.stale ? "stale" : "fresh",
                   badgeText: d.stale ? t("cache", "cached") : t("calculado", "computed") });
      } catch (e) {
        if (my !== seq || (e as any)?.name === "AbortError") return;
        fill(phaseBox);
        fill(out, el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, "Era")), el("div", { class: "adn-err" }, e instanceof Error ? e.message : String(e))));
      } finally {
        if (my === seq) btn.disabled = false;
      }
    };

    const paint = (d: any) => {
      const names: string[] = d.assets.map((a: any) => a.ticker);
      const label = (tk: string) => d.assets.find((a: any) => a.ticker === tk)?.name ?? tk;
      const now: Phase = d.phase_now.phase;
      fill(phaseBox, el("div", { class: "adn-kpis" },
        el("div", { class: "adn-kpi" }, el("span", {}, t("Fase em vigor", "Phase in force")), el("b", {}, chip(now)),
          el("small", {}, t(`CLI de ${mmyy(d.phase_now.cli_month)} · ${d.phase_now.months} meses na fase · vale para ${mmyy(d.phase_now.for_month)}`,
                            `CLI of ${mmyy(d.phase_now.cli_month)} · ${d.phase_now.months} months in phase · for ${mmyy(d.phase_now.for_month)}`)))),
        el("div", { class: "adn-note" }, `${d.cycle?.series ?? ""} · ${t("amostra", "sample")} ${mmyy(d.since)}–${mmyy(d.until)} (${d.n_months} ${t("meses", "months")}) · CDI ${pct(d.rf, 1)} a.a.`));
      const rec = d.recommended;
      const ph = (p: Phase) => d.by_phase[p];
      const curves = d.backtest.curves;
      const lines: Line[] = [
        { name: t("Era (pela fase)", "Era (by phase)"), color: "var(--series-2)", values: curves.era, width: 1.8 },
        { name: t("Máx. Sharpe estático", "Static max Sharpe"), color: "var(--series-1)", values: curves.static },
        { name: t("Pesos iguais", "Equal weight"), color: "var(--chart-line)", values: curves.ew, dash: "4 3" },
        { name: "CDI", color: "var(--text-muted)", values: curves.cdi },
      ];
      const stats = d.backtest.stats;
      const SNAMES: [string, [string, string]][] = [["era", ["Era (pela fase)", "Era (by phase)"]], ["static", ["Máx. Sharpe estático", "Static max Sharpe"]],
                                                    ["ew", ["Pesos iguais", "Equal weight"]], ["cdi", ["CDI", "CDI"]]];
      fill(out,
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, t("Carteira para a fase em vigor", "Portfolio for the phase in force")), chip(now), el("span", { class: "adn-fill" }),
            el("span", {}, rec.basis === "phase" ? t(`máx. Sharpe nos ${ph(now).n} meses da fase`, `max Sharpe on the phase's ${ph(now).n} months`)
                                                  : t("fase rara: máx. Sharpe em todos os meses", "rare phase: max Sharpe on every month"))),
          el("div", { class: "adn-bars" }, ...names.map((tk) => {
            const w = rec.weights[tk] ?? 0;
            return el("div", { class: "adn-bar" }, el("span", { title: tk }, `${tk} · ${label(tk)}`),
              el("div", {}, el("i", { style: { width: `${Math.max(0, Math.min(100, w * 100))}%` } })), el("b", {}, pct(w, 0)));
          })),
          el("div", { class: "adn-kpis" },
            kpi(t("Retorno (histórico na fase)", "Return (history in phase)"), pct(rec.ret, 1)),
            kpi(t("Volatilidade", "Volatility"), pct(rec.vol, 1)),
            kpi("Sharpe", rec.sharpe == null ? "" : num(rec.sharpe, 2)),
            kpi(t("Teto por ativo", "Cap per asset"), pct(d.max_weight, 0), d.cov === "LW" ? "Σ Ledoit–Wolf" : t("Σ amostral", "sample Σ"))),
          el("div", { class: "adn-note" }, t("Médias de meses passados da mesma fase — não é previsão nem recomendação.", "Means of past months of the same phase — not a forecast or a recommendation."))),
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, t("Como cada ativo se comportou em cada fase", "How each asset behaved in each phase")), el("span", { class: "adn-fill" }),
            el("span", {}, t("retorno a.a. · Sharpe", "annual return · Sharpe"))),
          el("div", { class: "adn-scroll" }, el("table", { class: "grid" },
            el("thead", {}, el("tr", {}, el("th", {}, t("Ativo", "Asset")),
              ...PHASES.map((p) => el("th", { class: "n", style: p === now ? { color: PHASE_COLOR[p] } : {} }, `${t(...PHASE_NAME[p])} (${ph(p).n}m)`)))),
            el("tbody", {}, ...names.map((tk) => el("tr", {}, el("td", { title: label(tk) }, tk),
              ...PHASES.map((p) => {
                const a = ph(p).assets?.[tk];
                return el("td", { class: `n ${p === now ? "cur" : ""}` },
                  a?.ret == null ? "" : el("span", { class: a.ret > 0 ? "up" : a.ret < 0 ? "down" : "" }, sg(a.ret)),
                  a?.sharpe == null ? "" : el("span", { class: "m" }, ` · ${num(a.sharpe, 2)}`));
              }))),
              el("tr", {}, el("td", {}, "CDI"), ...PHASES.map((p) => el("td", { class: "n m" }, ph(p).cdi == null ? "" : pct(ph(p).cdi, 1)))))))),
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, t("Carteiras de máximo Sharpe por fase", "Maximum-Sharpe portfolios by phase"))),
          el("div", { class: "adn-scroll" }, el("table", { class: "grid" },
            el("thead", {}, el("tr", {}, el("th", {}, t("Fase", "Phase")), ...names.map((tk) => el("th", { class: "n", title: label(tk) }, tk)),
              el("th", { class: "n" }, t("Ret.", "Ret.")), el("th", { class: "n" }, "Vol"), el("th", { class: "n" }, "Sharpe"))),
            el("tbody", {}, ...PHASES.map((p) => {
              const ms = ph(p).portfolios?.MAXSHARPE;
              return el("tr", { class: p === now ? "sel" : "" }, el("td", {}, chip(p)),
                ...names.map((tk) => el("td", { class: "n" }, ms ? pct(ms.weights[tk] ?? 0, 0) : "")),
                el("td", { class: "n" }, ms ? pct(ms.ret, 1) : ""), el("td", { class: "n" }, ms ? pct(ms.vol, 1) : ""),
                el("td", { class: "n" }, ms?.sharpe == null ? (ms ? "" : t(`${ph(p).n} meses: poucos`, `${ph(p).n} months: too few`)) : num(ms.sharpe, 2)));
            }))))),
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, t("Backtest walk-forward", "Walk-forward back-test")), el("span", { class: "adn-fill" }),
            el("span", {}, `${mmyy(d.backtest.months[0])}–${mmyy(d.backtest.months[d.backtest.months.length - 1])} · ${t("custo", "cost")} ${num(d.backtest.cost_bps, 0)} bps`)),
          legend(lines), lineChart(d.backtest.months.map(mmyy), lines, (x) => num(x, 2)),
          el("div", { class: "adn-scroll" }, el("table", { class: "grid" },
            el("thead", {}, el("tr", {}, ...[t("Estratégia", "Strategy"), "CAGR", t("Vol", "Vol"), "Sharpe", t("Queda máx.", "Max DD"), "Total"].map((x, i) => el("th", { class: i ? "n" : "" }, x)))),
            el("tbody", {}, ...SNAMES.map(([k, n]) => {
              const s = stats[k];
              return el("tr", {}, el("td", {}, t(...n)), el("td", { class: "n" }, pct(s.cagr, 1)), el("td", { class: "n" }, pct(s.vol, 1)),
                el("td", { class: "n" }, k === "cdi" || s.sharpe == null ? "" : num(s.sharpe, 2)), el("td", { class: "n" }, pct(s.max_dd, 1)), el("td", { class: "n" }, pct(s.total, 0)));
            })))),
          el("div", { class: "adn-note" }, t(`Pesos de cada mês calculados só com meses anteriores: ${d.backtest.phase_months} meses com a amostra da própria fase, ${d.backtest.fallback_months} com todos os meses (fase ainda rara).`,
                                             `Each month's weights from earlier months only: ${d.backtest.phase_months} months with the phase's own sample, ${d.backtest.fallback_months} with every month (phase still rare).`))),
        el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, t("Método e cuidados", "Method and caveats"))),
          el("div", { class: "adn-note" }, t(d.method[0], d.method[1])),
          el("ul", { class: "adn-caveats" }, ...[...d.caveats, ...d.notes].map((c: string) => el("li", {}, c))),
          el("div", { class: "adn-note" }, `${t("calculado", "computed")} ${date(d.computed_at)}`)));
    };
    const kpi = (label: string, val: string, sub = "") => el("div", { class: "adn-kpi" }, el("span", {}, label), el("b", {}, val), sub ? el("small", {}, sub) : null);

    v.body.replaceChildren(el("div", { class: "adn" },
      addonTop("Era", ["cria portfólios otimizados baseados no ciclo econômico", "builds portfolios optimised for the economic cycle"], familyNav("ERA", v)),
      el("div", { class: "adn-body" },
        el("div", { class: "adn-col" },
          el("section", { class: "adn-card" },
            el("div", { class: "adn-h" }, el("b", {}, t("Universo e restrições", "Universe and constraints"))),
            el("span", { class: "adn-lbl" }, t("Ativos (vírgulas; até 12)", "Assets (commas; up to 12)")), tickers,
            el("div", { class: "adn-row" },
              el("label", {}, el("span", { class: "adn-lbl" }, t("Ciclo de", "Cycle of")), country),
              el("label", {}, el("span", { class: "adn-lbl" }, t("Teto (%)", "Cap (%)")), maxw)),
            el("div", { class: "adn-row" },
              el("label", {}, el("span", { class: "adn-lbl" }, "Σ"), cov),
              el("label", {}, el("span", { class: "adn-lbl" }, t("Custo (bps)", "Cost (bps)")), cost)),
            el("div", { class: "adn-row" }, btn,
              el("button", { type: "button", class: "btn", onclick: () => v.newTab?.({ fn: "CYCL", tails: [] }) }, "CYCL ›"),
              el("button", { type: "button", class: "btn", onclick: () => v.newTab?.({ fn: "PORTOPT", tails: tickers.value.toUpperCase().split(/[,;\s]+/).filter(Boolean) }) }, "PORTOPT ›"))),
          el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, t("Ciclo", "Cycle"))), phaseBox)),
        out)));
    load();
  },
});
