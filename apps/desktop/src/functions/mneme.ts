// MNEME — event analogues, an add-on of the KRNS AI family in a tab of its own (addon.css look). Worker analogues.py,
// GET /api/analogues/<ticker>: today's setup of a stock (last session's return and gap, 5- and 20-session returns,
// distance from the 52-week high, realised-vol percentile, volume against its mean; earnings / material fact / ex-date
// flags) → the K most similar past days of the same stock (and of typed peers) by a standardised distance with a
// minimum spacing → the forward returns over 1, 5, 10 and 21 sessions against the stock's unconditional ones, and the
// average path with its quartile band. Mode "event": every past event of one type → the same table. No AI.
//   MNEME <TICKER>
import "./addon.css";
import "./mneme.css";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill } from "../ui";
import { addonTop, familyNav, legend, skeleton, type Line } from "./addonkit";

type Pair = [pt: string, en: string];
type Mode = "similar" | "event";
type EvType = "RES" | "FR" | "DIV";
interface Feature { id: string; pt: string; en: string; unit: "pct" | "pctile" | "log"; value: number | null; pct: number | null; z: number | null; used: boolean }
interface SetupEvent { type: EvType; pt: string; en: string; on: boolean | null; known: boolean; subjects: (string | null)[] }
interface Analogue { ticker: string; date: string; distance: number | null; features: (number | null)[]; events: EvType[]; subjects: string[]; links: string[]; fwd: (number | null)[] }
interface Row {
  h: number; n: number; mean: number | null; median: number | null; hit: number | null; worst: number | null; best: number | null;
  q25: number | null; q75: number | null; sd: number | null; se: number | null;
  u_n: number; u_mean: number | null; u_median: number | null; u_hit: number | null; u_worst: number | null; u_best: number | null; u_q25: number | null; u_q75: number | null;
  excess: number | null; boot_p: number | null; strength: "none" | "very_weak" | "weak" | "moderate" | "fair"; realised?: number | null;
}
interface Payload {
  ticker: string; name: string | null; mode: Mode; type: EvType | null; peers: string[]; horizons: number[]; last_date: string;
  params: { k: number; spacing: number; years: number; events: string; timing: string; entry: string; asof: string | null; features: string[] };
  setup: { date: string; features: Feature[]; events: SetupEvent[] }; analogues: Analogue[]; table: Row[];
  path: { k: number[]; mean: (number | null)[]; q25: (number | null)[]; median: (number | null)[]; q75: (number | null)[]; n: number[]; u_mean: (number | null)[] };
  candidates: number; peers_without_events: string[]; feature_ids: string[]; matched_events: EvType[]; start: string; sessions: number;
  sources: Record<string, string>; errors: string[]; notes: { pt: string; en: string }[]; computed_at: string;
}

const EV: Record<EvType, Pair> = { RES: ["Resultado", "Earnings"], FR: ["Fato relevante", "Material fact"], DIV: ["Data ex", "Ex-date"] };
const SHORT: Record<string, Pair> = {
  r1: ["Ret. 1d", "Ret. 1d"], gap: ["Gap", "Gap"], r5: ["Ret. 5d", "Ret. 5d"], r20: ["Ret. 20d", "Ret. 20d"],
  dd52: ["Da máx. 52s", "From 52w high"], rvp: ["Pct. vol", "Vol pctile"], vol: ["Volume", "Volume"],
};
const STRENGTH: Record<Row["strength"], Pair> = {
  none: ["sem amostra", "no sample"], very_weak: ["muito fraca", "very weak"], weak: ["fraca", "weak"], moderate: ["moderada", "moderate"], fair: ["razoável", "fair"],
};
const tp = (p: Pair) => t(p[0], p[1]);
const sp = (v: number | null | undefined, d = 1) => (v == null ? "—" : `${v > 0 ? "+" : ""}${num(v, d)}%`);
const dir = (v: number | null | undefined) => (v == null || v === 0 ? "" : v > 0 ? "up" : "down");
const fval = (v: number | null | undefined, unit: string) =>
  v == null ? "—" : unit === "pct" ? sp(v, 2) : unit === "pctile" ? num(v, 0) : `${v > 0 ? "+" : ""}${num(v, 2)} (${num(Math.exp(v), 2)}×)`;

register({
  name: "MNEME",
  title: ["Mneme · análogos de eventos", "Mneme · event analogues"],
  ownTab: true,
  usage: "MNEME <TICKER>",
  examples: ["MNEME PETR4", "MNEME VALE3", "MNEME AAPL.US"],
  help: [
    "Mneme (KRNS AI) — análogos de eventos: o dia de hoje se parece com quais dias do passado, e o que veio depois? O setup de hoje é um vetor calculado só com dados até o dia: retorno do último pregão e gap de abertura, retornos de 5 e 20 pregões, distância da máxima de 52 semanas, percentil da volatilidade realizada, volume contra a média de 20 pregões e se o dia é de resultado, fato relevante ou data ex. Os K dias mais parecidos do mesmo ativo (e dos pares que você digitar) são escolhidos pela distância euclidiana entre características padronizadas pelo próprio histórico, com espaçamento mínimo para não sobrepor; dia de evento só casa com dia do mesmo evento (modo padrão). Depois: retorno em 1, 5, 10 e 21 pregões (média, mediana, % positivos, pior, melhor, quartis) contra a distribuição incondicional do ativo, p bootstrap e o caminho médio com a faixa interquartil. Modo Evento: todos os eventos passados de um tipo. Amostras pequenas: o erro-padrão é grande e está na tela. Sem IA.",
    "Mneme (KRNS AI) — event analogues: which past days does today look like, and what came next? Today's setup is a vector computed only from data up to the day: last session's return and opening gap, 5- and 20-session returns, distance from the 52-week high, realised-volatility percentile, volume against its 20-session mean, and whether the day is an earnings release, a material fact or an ex-date. The K most similar days of the same stock (and of the peers you type) are picked by the Euclidean distance between features standardised on the stock's own history, with a minimum spacing so they do not overlap; an event day only matches days of the same event (default). Then: the return over 1, 5, 10 and 21 sessions (mean, median, hit rate, worst, best, quartiles) against the stock's unconditional distribution, a bootstrap p and the average path with its interquartile band. Event mode: every past event of one type. Small samples: the standard error is large and shown. No AI.",
  ],
  async render(v: View) {
    v.subtitle(t("Análogos de eventos", "Event analogues"));
    v.tool.replaceChildren();
    const sig = v.signal;
    const start = (v.ctx.security ?? v.ctx.tails[0] ?? "").toUpperCase();
    const st = { mode: "similar" as Mode, type: "RES" as EvType, k: 20, years: 10, events: "hard", entry: "close" };
    const field = el("input", { class: "field mn-tk", value: start, placeholder: "PETR4 · AAPL.US", "aria-label": "Ticker", spellcheck: "false" }) as HTMLInputElement;
    const peers = el("input", { class: "field mn-peers", placeholder: t("pares: VALE3, PRIO3", "peers: VALE3, PRIO3"), "aria-label": t("Pares", "Peers"), spellcheck: "false" }) as HTMLInputElement;
    const spacing = el("input", { class: "field sm num mn-num", type: "number", min: "1", max: "126", step: "1", value: "21", "aria-label": t("Espaçamento (pregões)", "Spacing (sessions)") }) as HTMLInputElement;
    const asof = el("input", { class: "field sm mn-date", type: "date", "aria-label": t("Data do setup", "Setup date") }) as HTMLInputElement;
    const run = el("button", { type: "button", class: "btn primary", onclick: () => load() }, t("▶ Buscar", "▶ Search")) as HTMLButtonElement;
    for (const f of [field, peers, spacing, asof]) f.addEventListener("keydown", (e) => { if (e.key === "Enter") load(); });
    const controls = el("div", { class: "mn-ctl" });
    const out = el("div", { class: "adn-col" });
    let seq = 0;

    const seg = <T extends string | number>(label: string, opts: [T, string][], get: () => T, set: (x: T) => void) =>
      el("label", { class: "mn-f" }, el("span", {}, label), el("div", { class: "seg sm", role: "group", "aria-label": label },
        ...opts.map(([val, text]) => el("button", { type: "button", "aria-pressed": String(get() === val), onclick: () => { set(val); paintControls(); } }, text))));
    const paintControls = () => fill(controls,
      el("label", { class: "mn-f" }, el("span", {}, "Ticker"), field),
      seg(t("Modo", "Mode"), [["similar", t("Dias parecidos", "Similar days")], ["event", t("Tipo de evento", "Event type")]] as [Mode, string][], () => st.mode, (x) => { st.mode = x; if (x === "similar") st.entry = "close"; }),
      st.mode === "event"
        ? seg(t("Evento", "Event"), (["RES", "FR", "DIV"] as EvType[]).map((x) => [x, tp(EV[x])] as [EvType, string]), () => st.type, (x) => { st.type = x; })
        : seg("K", [10, 20, 30, 40].map((n) => [n, String(n)] as [number, string]), () => st.k, (x) => { st.k = x; }),
      st.mode === "event"
        ? seg(t("Medir desde", "Measure from"), [["close", t("fech. do dia 0", "day-0 close")], ["prev", t("fech. anterior", "prior close")]] as [string, string][], () => st.entry, (x) => { st.entry = x; })
        : seg(t("Eventos", "Events"), [["hard", t("iguais", "same")], ["soft", t("penalidade", "penalty")], ["off", t("ignorar", "ignore")]] as [string, string][], () => st.events, (x) => { st.events = x; }),
      seg(t("Anos", "Years"), [5, 10, 15, 20].map((n) => [n, String(n)] as [number, string]), () => st.years, (x) => { st.years = x; }),
      el("label", { class: "mn-f" }, el("span", {}, t("Espaç.", "Spacing")), spacing),
      el("label", { class: "mn-f" }, el("span", {}, t("Setup em", "Setup on")), asof),
      el("label", { class: "mn-f mn-grow" }, el("span", {}, t("Pares (até 5)", "Peers (up to 5)")), peers),
      run);

    const load = async () => {
      const tk = field.value.trim().toUpperCase();
      if (!tk) { fill(out, el("div", { class: "empty" }, t("Digite um ticker da B3 ou dos EUA (ex.: PETR4, AAPL.US).", "Type a B3 or US ticker (e.g. PETR4, AAPL.US)."))); return; }
      const my = ++seq;
      run.disabled = true;
      fill(out, el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, t("Procurando análogos…", "Looking for analogues…"))),
        el("div", { class: "adn-note" }, t("Preços, resultados e fatos relevantes da CVM / SEC (a 1ª vez pode levar um minuto; os eventos ficam em cache por 12 h).",
                                           "Prices, CVM / SEC results and material facts (the first time can take a minute; events are cached for 12 h).")), skeleton()));
      try {
        const q = qs({ mode: st.mode, type: st.mode === "event" ? st.type : null, k: st.mode === "similar" ? st.k : null, years: st.years,
                       events: st.mode === "similar" ? st.events : null, entry: st.mode === "event" ? st.entry : null,
                       spacing: spacing.value || null, asof: asof.value || null, peers: peers.value.trim() || null });
        const d = await api<Payload>(`/api/analogues/${encodeURIComponent(tk)}?${q}`, { signal: sig, timeoutMs: 300_000 });
        if (my !== seq) return;
        paint(d);
        v.status({ source: Object.values(d.sources).filter(Boolean).join(" · ") || "—", published: d.last_date, ingested: d.computed_at, badge: "fresh", badgeText: t("calculado", "computed") });
      } catch (e) {
        if (my !== seq || (e as any)?.name === "AbortError") return;
        fill(out, el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, "Mneme")), el("div", { class: "err" }, e instanceof Error ? e.message : String(e))));
      } finally {
        if (my === seq) run.disabled = false;
      }
    };

    const kpi = (label: string, val: string, sub = "", cls = "") => el("div", { class: "adn-kpi" }, el("span", {}, label), el("b", { class: cls }, val), sub ? el("small", {}, sub) : null);

    const paint = (d: Payload) => {
      const last = d.table[d.table.length - 1];
      const h21 = d.table.find((r) => r.h === 21) ?? last;
      const evOn = d.setup.events.filter((e) => e.on);
      const kp = el("div", { class: "adn-kpis" },
        kpi(t("Setup", "Setup"), date(d.setup.date), d.name ? `${d.ticker} · ${d.name}` : d.ticker),
        kpi(t("Evento no dia", "Event on the day"), evOn.length ? evOn.map((e) => tp(EV[e.type])).join(" + ") : t("nenhum", "none"),
          d.setup.events.some((e) => !e.known) ? t(`sem lista: ${d.setup.events.filter((e) => !e.known).map((e) => e.type).join(", ")}`, `no list: ${d.setup.events.filter((e) => !e.known).map((e) => e.type).join(", ")}`) : "", evOn.length ? "warn" : ""),
        kpi(t("Análogos", "Analogues"), String(d.analogues.length), t(`de ${d.candidates} candidatos`, `of ${d.candidates} candidates`)),
        kpi(t(`Média ${h21?.h ?? ""}d`, `Mean ${h21?.h ?? ""}d`), sp(h21?.mean), t(`incondicional ${sp(h21?.u_mean)}`, `unconditional ${sp(h21?.u_mean)}`), dir(h21?.mean)),
        kpi(t("% positivos", "Hit rate"), h21?.hit == null ? "—" : `${num(h21.hit * 100, 0)}%`, t(`incondicional ${h21?.u_hit == null ? "—" : `${num(h21.u_hit * 100, 0)}%`}`, `unconditional ${h21?.u_hit == null ? "—" : `${num(h21.u_hit * 100, 0)}%`}`)),
        kpi(t("Amostra", "Sample"), h21 ? tp(STRENGTH[h21.strength]) : "—", h21?.se == null ? "" : t(`erro-padrão ±${num(h21.se, 1)} p.p.`, `standard error ±${num(h21.se, 1)} pp`), h21 && (h21.strength === "very_weak" || h21.strength === "weak") ? "warn" : ""));
      fill(out, kp, el("div", { class: "mn-grid" }, setupCard(d), pathCard(d)), tableCard(d), analoguesCard(d), notesCard(d));
      v.setExport(() => ({
        name: `MNEME_${d.ticker}_${d.setup.date}`,
        header: ["ticker", "date", "distance", ...d.feature_ids, "events", ...d.horizons.map((h) => `fwd_${h}d_pct`)],
        rows: d.analogues.map((a) => [a.ticker, a.date, a.distance, ...a.features, a.events.join("+"), ...a.fwd]),
      }));
    };

    const setupCard = (d: Payload) => el("section", { class: "adn-card" },
      el("div", { class: "adn-h" }, el("b", {}, t("Setup de hoje", "Today's setup")), el("span", {}, date(d.setup.date)), el("span", { class: "adn-fill" }),
        el("span", {}, t("percentil no histórico do ativo", "percentile in the stock's history"))),
      el("table", { class: "grid mn-setup" },
        el("thead", {}, el("tr", {}, el("th", {}, t("Característica", "Feature")), el("th", { class: "n" }, t("Valor", "Value")), el("th", {}, t("Percentil", "Percentile")), el("th", { class: "n" }, "z"))),
        el("tbody", {}, ...d.setup.features.map((f) => el("tr", { class: f.used ? "" : "m", title: f.used ? "" : t("indisponível hoje: fora da distância", "unavailable today: left out of the distance") },
          el("td", {}, t(f.pt, f.en)), el("td", { class: `n ${f.unit === "pct" ? dir(f.value) : ""}` }, fval(f.value, f.unit)),
          el("td", {}, f.pct == null ? "—" : el("div", { class: "mn-pct" }, el("div", { class: "mn-pbar" }, el("i", { style: { left: `${Math.max(0, Math.min(100, f.pct))}%` } })), el("span", {}, num(f.pct, 0)))),
          el("td", { class: `n ${f.z != null && Math.abs(f.z) >= 2 ? "warn" : ""}` }, f.z == null ? "—" : num(f.z, 2)))),
          ...d.setup.events.map((e) => el("tr", {},
            el("td", {}, t(e.pt, e.en)),
            el("td", { class: "n" }, !e.known ? el("span", { class: "m" }, t("sem lista", "no list")) : e.on ? el("span", { class: "badge warn" }, t("hoje", "today")) : el("span", { class: "m" }, t("não", "no"))),
            el("td", { class: "mn-subj", colspan: "2" }, e.subjects.filter(Boolean).join(" · ")))))),
      el("div", { class: "adn-note" }, d.mode === "similar"
        ? t(`Distância sobre ${d.setup.features.filter((f) => f.used).length} características padronizadas` + (d.matched_events.length ? `; eventos ${d.params.events === "hard" ? "iguais" : "com penalidade"}: ${d.matched_events.join(", ")}` : "; eventos ignorados") + ".",
            `Distance over ${d.setup.features.filter((f) => f.used).length} standardised features` + (d.matched_events.length ? `; events ${d.params.events === "hard" ? "must match" : "penalised"}: ${d.matched_events.join(", ")}` : "; events ignored") + ".")
        : t(`Modo evento: todos os dias 0 de “${tp(EV[d.type ?? "RES"])}”, a ≥ ${d.params.spacing} pregões um do outro; a distância é só informativa.`,
            `Event mode: every day 0 of “${tp(EV[d.type ?? "RES"])}”, ≥ ${d.params.spacing} sessions apart; the distance is for information only.`)));

    const tableCard = (d: Payload) => {
      const hasReal = d.table.some((r) => r.realised !== undefined);
      return el("section", { class: "adn-card" },
        el("div", { class: "adn-h" }, el("b", {}, t("O que veio depois", "What followed")), el("span", {}, t("análogos × todos os dias do ativo", "analogues × every day of the stock")), el("span", { class: "adn-fill" }),
          el("span", {}, t(`retorno de ${d.params.entry === "prev" ? "o fechamento anterior ao dia 0" : "o fechamento do dia"} até h pregões`, `return from ${d.params.entry === "prev" ? "the close before day 0" : "the day's close"} to h sessions`))),
        el("div", { class: "adn-scroll" }, el("table", { class: "grid mn-fwd" },
          el("thead", {}, el("tr", {}, ...["h", "n", t("Média", "Mean"), t("Mediana", "Median"), t("% > 0", "% > 0"), t("Pior", "Worst"), "Q1", "Q3", t("Melhor", "Best"),
            t("Incond. média", "Uncond. mean"), t("Incond. mediana", "Uncond. median"), t("Incond. % > 0", "Uncond. % > 0"), t("Incond. Q1–Q3", "Uncond. Q1–Q3"),
            t("Excesso", "Excess"), t("±EP", "±SE"), t("p boot.", "boot. p"), t("Amostra", "Sample"), ...(hasReal ? [t("Realizado", "Realised")] : [])].map((x, i) => el("th", { class: i === 0 || i === 16 ? "" : "n" }, x)))),
          el("tbody", {}, ...d.table.map((r) => el("tr", {},
            el("td", {}, `${r.h}d`), el("td", { class: "n" }, String(r.n)),
            el("td", { class: `n ${dir(r.mean)}` }, sp(r.mean)), el("td", { class: `n ${dir(r.median)}` }, sp(r.median)),
            el("td", { class: "n" }, r.hit == null ? "—" : `${num(r.hit * 100, 0)}%`),
            el("td", { class: "n down" }, sp(r.worst)), el("td", { class: "n" }, sp(r.q25)), el("td", { class: "n" }, sp(r.q75)), el("td", { class: "n up" }, sp(r.best)),
            el("td", { class: "n m" }, sp(r.u_mean)), el("td", { class: "n m" }, sp(r.u_median)), el("td", { class: "n m" }, r.u_hit == null ? "—" : `${num(r.u_hit * 100, 0)}%`),
            el("td", { class: "n m" }, `${sp(r.u_q25)} … ${sp(r.u_q75)}`),
            el("td", { class: `n ${dir(r.excess)}` }, sp(r.excess)), el("td", { class: "n m" }, r.se == null ? "—" : num(r.se, 1)),
            el("td", { class: `n ${r.boot_p != null && r.boot_p < 0.05 ? "warn" : "m"}` }, r.boot_p == null ? "—" : num(r.boot_p, 2)),
            el("td", { class: r.strength === "very_weak" || r.strength === "weak" || r.strength === "none" ? "warn" : "" }, tp(STRENGTH[r.strength])),
            ...(hasReal ? [el("td", { class: `n ${dir(r.realised)}` }, sp(r.realised))] : [])))))),
        el("div", { class: "adn-note" }, t("p boot.: chance de uma média tão longe da incondicional com o mesmo número de dias sorteados ao acaso. Com poucos análogos, só diferenças grandes passam; e cada configuração testada conta como mais uma tentativa.",
          "boot. p: the chance of a mean this far from the unconditional one with the same number of randomly drawn days. With few analogues only large differences pass; and every configuration you try counts as another trial.")));
    };

    const pathCard = (d: Payload) => {
      const lines: Line[] = [
        { name: t("Média dos análogos", "Analogues' mean"), color: "var(--series-1)", values: d.path.mean, width: 1.8 },
        { name: t("Mediana", "Median"), color: "var(--series-2)", values: d.path.median, dash: "4 3" },
        { name: t("Incondicional (média)", "Unconditional (mean)"), color: "var(--text-muted)", values: d.path.u_mean, dash: "2 3" },
      ];
      return el("section", { class: "adn-card" },
        el("div", { class: "adn-h" }, el("b", {}, t("Caminho médio", "Average path")), el("span", {}, t("retorno acumulado, %", "cumulative return, %")), el("span", { class: "adn-fill" }),
          el("span", {}, t("faixa: 1º–3º quartil", "band: 1st–3rd quartile"))),
        el("div", { class: "adn-legend" }, el("span", {}, el("i", { class: "mn-band-key" }), t("Q1–Q3 dos análogos", "Analogues' Q1–Q3"))), legend(lines),
        bandChart(d.path.k, d.path.q25, d.path.q75, lines, v),
        el("div", { class: "adn-note" }, t(`n por dia: ${d.path.n[0] ?? 0} → ${d.path.n[d.path.n.length - 1] ?? 0}.`, `n per day: ${d.path.n[0] ?? 0} → ${d.path.n[d.path.n.length - 1] ?? 0}.`)));
    };

    const analoguesCard = (d: Payload) => el("section", { class: "adn-card" },
      el("div", { class: "adn-h" }, el("b", {}, d.mode === "similar" ? t("Análogos", "Analogues") : t("Eventos passados", "Past events")),
        el("span", {}, d.mode === "similar" ? t("mais parecido primeiro", "most similar first") : t("mais recente primeiro", "most recent first")), el("span", { class: "adn-fill" }),
        d.peers.length ? el("span", {}, `${t("pares", "peers")}: ${d.peers.join(", ")}`) : null),
      d.analogues.length ? el("div", { class: "adn-scroll" }, el("table", { class: "grid mn-ana" },
        el("thead", {}, el("tr", {}, el("th", {}, t("Data", "Date")), d.peers.length ? el("th", {}, "Ticker") : null, el("th", { class: "n" }, t("Dist.", "Dist.")),
          ...d.feature_ids.map((f) => el("th", { class: "n", title: t(d.setup.features.find((x) => x.id === f)?.pt ?? f, d.setup.features.find((x) => x.id === f)?.en ?? f) }, tp(SHORT[f] ?? [f, f]))),
          el("th", {}, t("Eventos", "Events")), ...d.horizons.map((h) => el("th", { class: "n mn-fh" }, `+${h}d`)))),
        el("tbody", {}, ...d.analogues.map((a) => el("tr", {},
          el("td", {}, date(a.date)), d.peers.length ? el("td", { class: a.ticker === d.ticker ? "" : "m" }, a.ticker) : null,
          el("td", { class: "n" }, a.distance == null ? "—" : num(a.distance, 2)),
          ...a.features.map((x, i) => { const u = d.setup.features.find((f) => f.id === d.feature_ids[i])?.unit ?? "pct"; return el("td", { class: "n m" }, x == null ? "—" : u === "pct" ? sp(x, 1) : num(x, u === "log" ? 2 : 0)); }),
          el("td", { class: "mn-subj", title: a.subjects.join(" · ") }, a.events.length ? a.events.map((e) => tp(EV[e])).join(" + ") : "",
            ...a.links.filter((u) => /^https?:\/\//.test(u)).map((u) => el("a", { href: u, target: "_blank", rel: "noopener noreferrer", class: "mn-doc" }, " ↗"))),
          ...a.fwd.map((x) => el("td", { class: `n mn-fh ${dir(x)}` }, sp(x)))))))) :
        el("div", { class: "empty" }, t("Nenhum dia comparável no histórico com essas opções (tente eventos “penalidade”, menos espaçamento ou mais anos).",
          "No comparable day in the history with these options (try events “penalty”, less spacing or more years).")));

    const notesCard = (d: Payload) => el("section", { class: "adn-card" }, el("div", { class: "adn-h" }, el("b", {}, t("Método e cuidados", "Method and caveats"))),
      el("ul", { class: "adn-caveats" },
        el("li", {}, t("Distância: raiz da média dos quadrados das diferenças de z (cada característica padronizada pela média e desvio do próprio histórico do ativo até o dia do setup); análogos escolhidos do mais próximo para o mais distante, pulando os que ficam a menos do espaçamento de outro já escolhido do mesmo ativo e os dias a menos do espaçamento do setup.",
                       "Distance: root mean square of the z differences (each feature standardised by the mean and sd of the stock's own history up to the setup day); analogues taken nearest first, skipping any within the spacing of one already taken from the same security and the days within the spacing of the setup.")),
        ...d.notes.map((n) => el("li", { class: /amostra pequena|small sample|sobreviv|survivorship/i.test(n.en + n.pt) ? "warn" : "" }, settings.lang === "en" ? n.en : n.pt)),
        d.peers_without_events.length ? el("li", { class: "warn" }, t(`Sem lista de eventos (deixados de fora quando o casamento de eventos está ligado): ${d.peers_without_events.join(", ")}.`,
          `No event list (left out while event matching is on): ${d.peers_without_events.join(", ")}.`)) : null,
        el("li", {}, t(`Histórico usado: ${date(d.start)} → ${date(d.setup.date)} (${d.sessions} pregões, incluindo 1 ano de aquecimento).`,
          `History used: ${date(d.start)} → ${date(d.setup.date)} (${d.sessions} sessions, including a 1-year warm-up).`))));

    v.body.replaceChildren(el("div", { class: "adn" },
      addonTop("Mneme", ["análogos de eventos: dias parecidos no passado → o que veio depois", "event analogues: similar past days → what came next"], familyNav("MNEME", v)),
      el("div", { class: "mn-main" }, controls, out)));
    paintControls();
    if (start) load();
    else fill(out, el("div", { class: "empty" }, t("Digite um ticker da B3 ou dos EUA (ex.: PETR4, AAPL.US) e clique em ▶ Buscar.", "Type a B3 or US ticker (e.g. PETR4, AAPL.US) and click ▶ Search.")));
  },
});

const SVGNS = "http://www.w3.org/2000/svg";
function s(tag: string, attrs: Record<string, string | number>, text?: string): SVGElement {
  const e = document.createElementNS(SVGNS, tag);
  for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
  if (text != null) e.textContent = text;
  return e;
}

/** Lines over session offsets 0…H with a shaded band between lo and hi; drawn at the box's width (redrawn on resize). */
function bandChart(ks: number[], lo: (number | null)[], hi: (number | null)[], lines: Line[], v: View, h = 200): HTMLElement {
  const box = el("div", { class: "adn-chartbox", style: { height: `${h}px` } });
  let last = 0;
  const paint = () => {
    const w = Math.round(box.clientWidth);
    if (!w || w === last) return;
    last = w;
    box.replaceChildren(drawBand(ks, lo, hi, lines, w, h));
  };
  const ro = new ResizeObserver(() => { if (box.isConnected) paint(); });
  ro.observe(box);
  v.onDispose(() => ro.disconnect());
  requestAnimationFrame(paint);
  return box;
}

function drawBand(ks: number[], lo: (number | null)[], hi: (number | null)[], lines: Line[], W: number, H: number): SVGElement {
  const L = 46, R = 8, T = 8, B = 18;
  const root = s("svg", { class: "adn-chart", width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img" });
  const all = [...lo, ...hi, ...lines.flatMap((l) => l.values), 0].filter((x): x is number => x != null && Number.isFinite(x));
  if (!ks.length || all.length < 2) return root;
  let a = Math.min(...all), b = Math.max(...all);
  if (a === b) { a -= 1; b += 1; }
  const pad = (b - a) * 0.06;
  a -= pad; b += pad;
  const n = ks.length;
  const X = (i: number) => L + (i / Math.max(1, n - 1)) * (W - L - R);
  const Y = (y: number) => T + (1 - (y - a) / (b - a)) * (H - T - B);
  for (let k = 0; k <= 4; k++) {
    const y = a + ((b - a) * k) / 4;
    root.append(s("line", { x1: L, x2: W - R, y1: Y(y), y2: Y(y), class: "grid" }));
    root.append(s("text", { x: L - 4, y: Y(y) + 3, "text-anchor": "end", class: "axis" }, `${num(y, 1)}%`));
  }
  root.append(s("line", { x1: L, x2: W - R, y1: Y(0), y2: Y(0), class: "mn-zero" }));
  for (const i of [0, 5, 10, 15, 20].filter((x) => x < n).concat(n - 1 > 20 ? [n - 1] : [])) {
    root.append(s("text", { x: X(i), y: H - 4, "text-anchor": i === 0 ? "start" : i === n - 1 ? "end" : "middle", class: "axis" }, `+${ks[i]}`));
  }
  const top: string[] = [], bot: string[] = [];
  for (let i = 0; i < n; i++) {
    const p = lo[i], q = hi[i];
    if (p == null || q == null) continue;
    top.push(`${X(i).toFixed(1)},${Y(q).toFixed(1)}`);
    bot.unshift(`${X(i).toFixed(1)},${Y(p).toFixed(1)}`);
  }
  if (top.length > 1) root.append(s("polygon", { points: [...top, ...bot].join(" "), class: "mn-band" }));
  for (const l of lines) {
    let d = "", pen = false;
    for (let i = 0; i < n; i++) {
      const y = l.values[i];
      if (y == null || !Number.isFinite(y)) { pen = false; continue; }
      d += `${pen ? "L" : "M"}${X(i).toFixed(1)},${Y(y).toFixed(1)}`;
      pen = true;
    }
    root.append(s("path", { d, fill: "none", stroke: l.color, "stroke-width": l.width ?? 1.4, "vector-effect": "non-scaling-stroke", ...(l.dash ? { "stroke-dasharray": l.dash } : {}) }));
  }
  return root;
}
