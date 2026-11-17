// REIA — "faz backtest das suas hipóteses em minutos": an AI of the KRNS family, in a panel (tab) of its own, with the
// kit's controls and tables (layout in addon.css). Type the hypothesis in plain language: the AI (the user's Anthropic key, on a
// click) translates it into HYPO's spec (hypo.py: /api/hypo/parse), which you check or edit; ▶ runs the event study
// (/api/hypo/run, no AI): forward returns after the signal days with t / Welch / bootstrap p-values, effect size,
// in/out-of-sample split, the "trade the signal" curve vs buy & hold and the multiple-testing caveats.
// Ready-made hypotheses run without AI.
import "./addon.css";
import { post } from "../api";
import { register } from "../command";
import { date, num, pct, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill } from "../ui";
import { addonTop, familyNav, legend, lineChart, skeleton } from "./addonkit";

type Spec = Record<string, any>;
const base = { horizons: [1, 5, 10, 21], non_overlapping: true, years: 10, entry: "close", split: 0.7 };
const EXAMPLES: [[string, string], Spec][] = [
  [["PETR4 depois de o Ibovespa cair 2% ou mais no dia", "PETR4 after the Ibovespa falls 2% or more in a day"],
    { subject: "PETR4", conditions: [{ type: "ret", ticker: "IBOV", n: 1, op: "<=", value: -2 }], ...base }],
  [["VALE3 com RSI(14) abaixo de 30", "VALE3 with RSI(14) below 30"],
    { subject: "VALE3", conditions: [{ type: "rsi", n: 14, op: "<", value: 30 }], ...base }],
  [["BOVA11 acima da média móvel de 200 pregões", "BOVA11 above its 200-session moving average"],
    { subject: "BOVA11", conditions: [{ type: "ma", n: 200, op: "above" }], ...base }],
  [["ITUB4 às segundas-feiras", "ITUB4 on Mondays"], { subject: "ITUB4", conditions: [{ type: "dow", days: [1] }], ...base }],
  [["BOVA11 em dezembro", "BOVA11 in December"], { subject: "BOVA11", conditions: [{ type: "month", months: [12] }], ...base }],
];
const sg = (v: number | null | undefined, d = 2) => (v == null ? "" : `${v > 0 ? "+" : ""}${num(v === 0 ? 0 : v, d)}`);
const pv = (p: number | null | undefined) => (p == null ? "" : p < 0.001 ? "<0,001" : num(p, 3));

register({
  name: "REIA",
  title: ["Reia · backtest de hipóteses", "Reia · hypothesis back-tests"],
  ownTab: true,
  usage: "REIA [TICKER]",
  examples: ["REIA", "REIA PETR4"],
  help: [
    "Reia (KRNS AI) — faz backtest das suas hipóteses em minutos. Escreva a hipótese em português (ex.: “PETR4 sobe na semana seguinte quando o Ibovespa cai mais de 2% num dia”): ✦ Traduzir com IA transforma o texto na especificação do HYPO (condições sobre o ativo ou outro: retorno de n pregões, gap, média móvel, RSI, estado de vol GARCH, regime HMM, dia da semana, mês), que você confere ou edita; ▶ Rodar faz o estudo de eventos — retorno futuro em 1, 5, 10 e 21 pregões depois dos dias de sinal, comparado com os demais dias (t, Welch, p-valor bootstrap, d de Cohen, Bonferroni), dentro × fora da amostra e a curva “operar o sinal” × comprar e segurar. A tradução usa sua chave Anthropic (modelo mais barato, sob demanda, dentro do teto diário do ASK); rodar não usa IA. Exemplos prontos rodam sem IA. Testar muitas variações aumenta a chance de achados por acaso: confira fora da amostra.",
    "Reia (KRNS AI) — back-tests your hypotheses in minutes. Write the hypothesis in plain language (e.g. “PETR4 rises over the next week when the Ibovespa falls more than 2% in a day”): ✦ Translate with AI turns the text into HYPO's spec (conditions on the security or another one: n-session return, gap, moving average, RSI, GARCH vol state, HMM regime, weekday, month), which you check or edit; ▶ Run does the event study — forward returns 1, 5, 10 and 21 sessions after the signal days against the other days (t, Welch, bootstrap p-value, Cohen's d, Bonferroni), in × out of sample and the “trade the signal” curve × buy & hold. The translation uses your Anthropic key (cheapest model, on demand, within ASK's daily ceiling); running uses no AI. Ready-made examples run without AI. Trying many variants raises the odds of chance findings: check out of sample.",
  ],
  async render(v: View) {
    v.subtitle(t("Backtest de hipóteses", "Hypothesis back-tests"));
    v.tool.replaceChildren();
    const sig = v.signal;
    const subj0 = (v.ctx.tails.find((x) => /^[A-Z0-9.^\-]{3,12}$/.test(x)) ?? "").toUpperCase();
    const st = { spec: null as Spec | null, parsed: null as any, parseErr: "", parsing: false, running: false, result: null as any,
                 runErr: "", h: 0 };

    const text = el("textarea", { class: "field adn-wide", spellcheck: "false", "aria-label": t("Sua hipótese", "Your hypothesis"),
      placeholder: t("Ex.: PETR4 sobe na semana seguinte quando o Ibovespa cai mais de 2% num dia",
                     "E.g. PETR4 rises over the next week when the Ibovespa falls more than 2% in a day") }) as HTMLTextAreaElement;
    const subject = el("input", { class: "field adn-wide", value: subj0, placeholder: t("ativo (opcional)", "security (optional)"), "aria-label": t("Ativo", "Security") }) as HTMLInputElement;
    const specBox = el("textarea", { class: "field adn-wide adn-code", spellcheck: "false",
                                     "aria-label": t("Especificação (JSON)", "Specification (JSON)") }) as HTMLTextAreaElement;
    const parseOut = el("div");
    const specOut = el("div");
    const resultBox = el("div", { class: "adn-col" });
    const btnAi = el("button", { type: "button", class: "btn ai", onclick: () => translate() }, t("✦ Traduzir com IA", "✦ Translate with AI")) as HTMLButtonElement;
    const btnRun = el("button", { type: "button", class: "btn primary", onclick: () => run() }, t("▶ Rodar backtest", "▶ Run back-test")) as HTMLButtonElement;

    const setSpec = (sp: Spec | null) => {
      st.spec = sp;
      specBox.value = sp ? JSON.stringify(sp, null, 2) : "";
      paintSpec();
    };
    const readSpec = (): Spec | null => {
      try { return specBox.value.trim() ? JSON.parse(specBox.value) : null; } catch { return null; }
    };
    const paintSpec = () => {
      const sp = readSpec();
      btnRun.disabled = st.running || !sp;
      fill(specOut, !specBox.value.trim() ? el("div", { class: "adn-note" }, t("Escolha um exemplo ou traduza sua hipótese.", "Pick an example or translate your hypothesis."))
        : !sp ? el("div", { class: "adn-err" }, t("JSON inválido", "Invalid JSON"))
        : el("div", { class: "adn-note" }, `${t("Ativo", "Security")}: ${sp.subject ?? "—"} · ${(sp.conditions ?? []).length} ${t("condição(ões)", "condition(s)")} · `
            + `${t("horizontes", "horizons")} ${(sp.horizons ?? []).join(", ")} ${t("pregões", "sessions")} · ${sp.years ?? ""} ${t("anos", "years")}`));
    };
    specBox.addEventListener("input", paintSpec);

    const translate = async () => {
      if (st.parsing || !text.value.trim()) return;
      st.parsing = true; st.parseErr = ""; btnAi.disabled = true;
      fill(parseOut, el("div", { class: "adn-note" }, t("Traduzindo com IA…", "Translating with AI…")));
      try {
        const r = await post("/api/hypo/parse", { text: text.value, subject: subject.value.trim().toUpperCase() || undefined }, {}, { signal: sig, timeoutMs: 120_000 });
        st.parsed = r;
        setSpec(r.spec);
        fill(parseOut, el("div", { class: "adn-ai" },
          r.explanation ? el("div", {}, el("b", {}, t("Leitura: ", "Reading: ")), r.explanation) : null,
          r.unsupported ? el("div", { class: "warn" }, t("Não suportado: ", "Not supported: "), r.unsupported) : null,
          !r.valid && r.invalid ? el("div", { class: "adn-err" }, r.invalid) : null,
          el("div", { class: "m" }, `${r.model} · US$ ${num(r.cost, 4)} · ${r.note ?? ""}`)));
      } catch (e) {
        if ((e as any)?.name !== "AbortError") fill(parseOut, el("div", { class: "adn-err" }, e instanceof Error ? e.message : String(e)));
      } finally {
        st.parsing = false; btnAi.disabled = false;
      }
    };

    const run = async () => {
      const sp = readSpec();
      if (!sp || st.running) return;
      st.running = true; st.runErr = ""; btnRun.disabled = true;
      fill(resultBox, el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, t("Resultado", "Result"))),
        el("div", { class: "adn-note" }, t("Rodando o estudo de eventos…", "Running the event study…")), skeleton()));
      try {
        st.result = await post("/api/hypo/run", { spec: sp }, {}, { signal: sig, timeoutMs: 180_000 });
        st.h = 0;
        paintResult();
        v.status({ source: Object.values(st.result.sources ?? {}).join(" · ") || "HYPO", ingested: st.result.computed_at, badge: "fresh", badgeText: t("calculado", "computed") });
      } catch (e) {
        if ((e as any)?.name === "AbortError") return;
        fill(resultBox, el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, t("Resultado", "Result"))),
          el("div", { class: "adn-err" }, e instanceof Error ? e.message : String(e))));
      } finally {
        st.running = false; paintSpec();
      }
    };

    const paintResult = () => {
      const r = st.result;
      if (!r) return fill(resultBox, el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, t("Resultado", "Result"))),
        el("div", { class: "adn-note" }, t("O resultado aparece aqui depois de ▶ Rodar.", "The result shows here after ▶ Run."))));
      const hs: any[] = r.horizons ?? [];
      const cur = r.current ?? {};
      const conds: string[] = (settings.lang === "en" ? r.conditions_text_en : r.conditions_text) ?? [];
      const H = hs[st.h];
      const eq = H?.equity;
      const dates: string[] = r.dates ?? [];
      const lines = eq ? [{ name: t(`Operar o sinal (${H.h} pregões)`, `Trade the signal (${H.h} sessions)`), color: "var(--accent)", values: eq.equity, width: 1.6 },
                          { name: t("Comprar e segurar", "Buy & hold"), color: "var(--text-muted)", values: eq.bh }] : [];
      fill(resultBox,
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, `${r.spec?.subject ?? ""}${r.name ? ` · ${r.name}` : ""}`), el("span", { class: "adn-fill" }),
            el("span", {}, `${date(r.start)} – ${date(r.end)}`)),
          el("div", { class: "adn-kpis" },
            kpi(t("Pregões avaliáveis", "Evaluable sessions"), num(r.sessions, 0)),
            kpi(t("Dias de sinal", "Signal days"), num(r.signal_days, 0)),
            kpi(t("Sinal hoje", "Signal today"), cur.evaluable === false ? "—" : cur.active ? t("ATIVO", "ON") : t("não", "no"), date(cur.date), cur.active ? "warn" : ""),
            kpi(t("Corte dentro/fora", "In/out split"), date(r.split_date))),
          el("div", { class: "adn-sub" }, t("Condições (todas ao mesmo tempo)", "Conditions (all at once)")),
          el("ul", { class: "adn-conds" }, ...conds.map((c) => el("li", {}, c)))),
        el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, t("Retorno futuro depois do sinal", "Forward return after the signal")), el("span", { class: "adn-fill" }),
            el("span", {}, t(`Bonferroni: p < ${num(r.bonferroni_alpha, 4)}`, `Bonferroni: p < ${num(r.bonferroni_alpha, 4)}`))),
          el("div", { class: "adn-scroll" }, el("table", { class: "grid" },
            el("thead", {}, el("tr", {}, ...[t("Horizonte", "Horizon"), t("Eventos", "Events"), t("Média", "Mean"), t("Mediana", "Median"), t("Acerto", "Hit"),
              t("Média incond.", "Uncond. mean"), t("Excesso", "Excess"), "p Welch", "p bootstrap", "d", t("Fora amostra", "Out of sample")]
              .map((x, i) => el("th", { class: i ? "n" : "" }, x)))),
            el("tbody", {}, ...hs.map((h, i) => el("tr", { class: i === st.h ? "sel pick" : "pick", onclick: () => { st.h = i; paintResult(); } },
              el("td", {}, `${h.h} ${h.h === 1 ? t("pregão", "session") : t("pregões", "sessions")}`), el("td", { class: "n" }, num(h.n, 0)),
              el("td", { class: `n ${h.mean > 0 ? "up" : h.mean < 0 ? "down" : ""}` }, h.mean == null ? "" : `${sg(h.mean)}%`),
              el("td", { class: "n" }, h.median == null ? "" : `${sg(h.median)}%`), el("td", { class: "n" }, h.hit == null ? "" : pct(h.hit, 0)),
              el("td", { class: "n" }, h.u_mean == null ? "" : `${sg(h.u_mean)}%`),
              el("td", { class: `n ${h.excess > 0 ? "up" : h.excess < 0 ? "down" : ""}` }, h.excess == null ? "" : `${sg(h.excess)} p.p.`),
              el("td", { class: `n ${h.bonferroni ? "warn" : ""}` }, pv(h.welch_p)), el("td", { class: "n" }, pv(h.boot_p)),
              el("td", { class: "n" }, h.d == null ? "" : num(h.d, 2)),
              el("td", { class: "n" }, h.split?.oos?.mean == null ? "" : `${sg(h.split.oos.mean)}% (${h.split.oos.n})`))))))),
        eq ? el("section", { class: "adn-card" },
          el("div", { class: "adn-h" }, el("b", {}, t("Operar o sinal × comprar e segurar", "Trade the signal × buy & hold")), el("span", { class: "adn-fill" }),
            el("div", { class: "seg sm", role: "group", "aria-label": t("Horizonte", "Horizon") },
              ...hs.map((h, i) => el("button", { type: "button", "aria-pressed": String(i === st.h), onclick: () => { st.h = i; paintResult(); } }, `${h.h}d`)))),
          legend(lines), lineChart(dates.map((d) => date(d)), lines, (x) => num(x, 2)),
          el("div", { class: "adn-kpis" },
            kpi(t("Operações", "Trades"), num(eq.trades, 0), eq.win_rate == null ? "" : `${t("acerto", "hit")} ${pct(eq.win_rate, 0)}`),
            kpi("CAGR", eq.cagr == null ? "" : pct(eq.cagr, 1), `B&H ${eq.bh_cagr == null ? "" : pct(eq.bh_cagr, 1)}`),
            kpi(t("Queda máx.", "Max drawdown"), eq.max_dd == null ? "" : pct(eq.max_dd, 1), `B&H ${eq.bh_max_dd == null ? "" : pct(eq.bh_max_dd, 1)}`),
            kpi(t("Exposição", "Exposure"), eq.exposure == null ? "" : pct(eq.exposure, 0)))) : null,
        el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, t("Cuidados", "Caveats"))),
          el("ul", { class: "adn-caveats" }, ...(r.caveats ?? []).map((c: any) => el("li", {}, t(c.pt, c.en))))));
    };
    const kpi = (label: string, val: string, sub = "", cls = "") => el("div", { class: "adn-kpi" }, el("span", {}, label), el("b", { class: cls }, val), sub ? el("small", {}, sub) : null);

    v.body.replaceChildren(el("div", { class: "adn" },
      addonTop("Reia", ["faz backtest das suas hipóteses em minutos", "back-tests your hypotheses in minutes"], familyNav("REIA", v)),
      el("div", { class: "adn-body" },
        el("div", { class: "adn-col" },
          el("section", { class: "adn-card" },
            el("div", { class: "adn-h" }, el("b", {}, t("Sua hipótese", "Your hypothesis"))),
            text,
            el("div", { class: "adn-row" }, el("label", {}, subject), btnAi),
            el("div", { class: "adn-note" }, t("A tradução usa sua chave Anthropic (modelo mais barato, dentro do teto diário). Você confere antes de rodar.",
                                               "The translation uses your Anthropic key (cheapest model, within the daily ceiling). You check it before running.")),
            parseOut),
          el("section", { class: "adn-card" },
            el("div", { class: "adn-h" }, el("b", {}, t("Exemplos (sem IA)", "Examples (no AI)"))),
            el("div", { class: "adn-ex" }, ...EXAMPLES.map(([label, sp]) => el("button", { type: "button", class: "btn ghost",
              onclick: () => { text.value = t(...label); subject.value = sp.subject; fill(parseOut); setSpec(sp); run(); } }, t(...label))))),
          el("section", { class: "adn-card" },
            el("div", { class: "adn-h" }, el("b", {}, t("Especificação", "Specification")), el("span", { class: "adn-fill" }),
              el("button", { type: "button", class: "btn sm ghost", onclick: () => v.newTab?.({ fn: "HYPO", security: st.spec?.subject, tails: [] }) }, t("HYPO ›", "HYPO ›"))),
            specOut, specBox, el("div", { class: "adn-row" }, btnRun))),
        resultBox)));
    setSpec(null);
    paintResult();
  },
});
