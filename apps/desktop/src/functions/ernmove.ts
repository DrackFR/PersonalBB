// ERNM — earnings implied move (worker: earnmove.py, GET /api/ernm/<ticker>): the next results date from ERN (source and
// whether it is confirmed), the ATM straddle of the first expiry after the reaction session, implied move = straddle ÷
// spot, the event-vol decomposition when two expiries frame the date, and the moves after the last N results (close
// before → close after, and the opening gap) with their stats, the implied-vs-realised comparison and hit ratio. The
// reaction-session rule (after the close vs before the open) is stated on screen. Tails:
//   <TICKER> ERNM [AMC|BMO|DMH] [N<n>] [AAAA-MM-DD]
import "./ostrat.css";
import "./ernmove.css";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, pct, t } from "../format";
import type { MenuItem } from "../menus";
import { actBtn, box, boxHead, head, kvRow, kvStrip, menuAct, numberKeys, pageTabs, redBar } from "../screen";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";

type N = number | null;
type Txt = { pt: string; en: string };
/** worker texts arrive as {pt, en} pairs */
const tx = (x: Txt | string | null | undefined) => (x == null ? "" : typeof x === "string" ? x : t(x.pt, x.en));
type Timing = "amc" | "bmo" | "dmh";
interface Leg {
  symbol: string | null; side: string; strike: number; expiry: string; price_used: N; price_basis: string | null; bid: N; ask: N;
  quote_date: string | null; iv: N; iv_source: string | null; oi: N; vol_session: N; age_du: N; spread_pct: N;
}
interface Straddle {
  expiry: string; atm_strike: N; call: Leg | null; put: Leg | null; straddle: N; implied_move: N; straddle_interp: N;
  implied_move_interp: N; interp_strikes: number[] | null; iv_atm: N; reason: Txt | null; flags?: { call: string[]; put: string[] };
  du?: number; sessions_after_event?: number;
}
interface Next {
  date: string; kind: string | null; period: string | null; status: string | null; source: string | null; basis?: string | null;
  confirmed: boolean | null; overdue?: boolean; timing: Timing; timing_source: Txt; timing_rule: { pt: string; en: string };
  base_day: string; reaction_day: string; days: number; link?: string | null;
}
interface EventVol {
  method: "pre_post" | "two_post" | null; sigma_event: N; expected_abs_move: N; base_vol: N; reason: Txt | null;
  expiries?: string[]; iv?: Record<string, N>;
}
interface Hist {
  release: string; kind: string | null; period: string | null; time: string | null; timing: Timing; base_date: string | null; day0: string | null;
  close_before: N; close_after: N; open_after: N; move: N; gap: N; note: Txt | null; move_alt?: N; day0_alt?: string | null;
  timing_alt?: Timing; exceeded: boolean | null;
}
interface Stats { n: number; mean_abs: N; median_abs: N; p25_abs: N; p75_abs: N; p90_abs: N; max_abs: N; mean: N; up: N; sd: N }
interface Ernm {
  underlying: string; market: "BR" | "US"; name: string | null; today: string; next: Next | null;
  chain: { spot: number; spot_source: string | null; trade_date: string | null; expiries_used: string[]; straddle: Straddle; post_event?: boolean;
           contract: { multiplier: number; check: string }; source: string; ingested_at: string | null; stale: boolean; fixture: boolean } | null;
  event_vol: EventVol | null; history: Hist[]; stats: { close: Stats; gap: Stats };
  compare: { n: number; implied: N; mean_abs: N; median_abs: N; ratio: N; hit_ratio: N; event_move: N; ratio_event: N; hit_ratio_event: N };
  n: number; timing: Timing | null; timing_rules: Record<Timing, { pt: string; en: string }>; price_source: string | null; price_asof: string | null;
  sources: { calendar: string; prices: string | null; options: string | null }; notes: { pt: string[]; en: string[] };
  errors: string[]; source: string; ingested_at: string | null; stale: boolean;
}

interface Opts { timing: Timing | null; n: number; date: string | null }
const DATE = /^\d{4}-\d{2}-\d{2}$/;
function parseTails(tails: string[]): Opts {
  const tk = tails.map((x) => x.toUpperCase());
  const m = tk.map((x) => /^N(\d{1,2})$/.exec(x)).find(Boolean);
  const tm = tk.find((x) => ["AMC", "BMO", "DMH"].includes(x));
  return { timing: tm ? (tm.toLowerCase() as Timing) : null, n: m ? Math.min(40, Math.max(1, Number(m[1]))) : 8,
           date: tk.find((x) => DATE.test(x)) ?? null };
}
const toTails = (o: Opts) => [...(o.timing ? [o.timing.toUpperCase()] : []), ...(o.n !== 8 ? [`N${o.n}`] : []), ...(o.date ? [o.date] : [])];

const mv = (x: N | undefined, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const ab = (x: N | undefined) => (x == null ? "—" : pct(x, 1));
const cls = (x: N | undefined) => (x == null ? "" : x > 0 ? "scr-up" : x < 0 ? "scr-down" : "");
const STATUS: Record<string, [string, string]> = {
  oficial: ["oficial (calendário da companhia)", "official (company calendar)"], estimado: ["estimada (não confirmada)", "estimated (not confirmed)"],
  finnhub: ["calendário Finnhub", "Finnhub calendar"], informada: ["informada por você", "typed by you"],
};
const FLAG: Record<string, [string, string]> = {
  stale_close: ["fechamento antigo", "older close"], idle: ["sem negócio recente", "no recent trade"], wide_spread: ["spread largo", "wide spread"],
  no_oi: ["sem OI", "no OI"], zero_oi: ["OI zero", "zero OI"], no_iv: ["sem IV", "no IV"],
};

// ---------------------------------------------------------------- chart: past moves vs implied

const SVGNS = "http://www.w3.org/2000/svg";
function s<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number> = {}, ...kids: (Node | string)[]) {
  const e = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  e.append(...kids);
  return e;
}

function movesChart(d: Ernm): HTMLElement {
  const W = 900, H = 240, PADL = 56, PADR = 12, PADT = 14, PADB = 34;
  const rows = d.history.slice().reverse();
  const svg = s("svg", { class: "ostr-svg", viewBox: `0 0 ${W} ${H}`, role: "img" });
  const wrap = el("div", { class: "ostr-chart" }, svg);
  if (!rows.length) { wrap.append(el("div", { class: "ostr-empty" }, t("sem resultados passados com preços", "no past results with prices"))); return wrap; }
  const im = d.compare.implied, ev = d.compare.event_move;
  const vals = rows.map((r) => r.move).filter((x): x is number => x != null);
  const lim = Math.max(0.01, ...vals.map(Math.abs), im ?? 0, ev ?? 0) * 1.1;
  const Y = (y: number) => PADT + ((lim - y) / (2 * lim)) * (H - PADT - PADB);
  const bw = (W - PADL - PADR) / rows.length;
  svg.append(s("line", { class: "ostr-zero", x1: PADL, x2: W - PADR, y1: Y(0), y2: Y(0) }));
  // axis labels at ± the largest |value| (the 10% headroom above it stays unlabelled), each drawn at its own level
  const top = lim / 1.1;
  for (const y of [top, -top]) svg.append(s("text", { class: "ostr-ax", x: PADL - 4, y: Y(y) + 4, "text-anchor": "end" }, mv(y, 1)));
  rows.forEach((r, i) => {
    const x = PADL + i * bw + bw * 0.15;
    if (r.move == null) {
      const g = s("rect", { class: "b-na", x, width: bw * 0.7, y: Y(0) - 1, height: 2 });
      g.append(s("title", {}, `${date(r.release)}: ${r.note ? tx(r.note) : t("sem dado", "no data")}`));
      svg.append(g);
    } else {
      const b = s("rect", { class: r.move >= 0 ? "b-up" : "b-dn", x, width: bw * 0.7, y: Math.min(Y(r.move), Y(0)), height: Math.max(0.5, Math.abs(Y(r.move) - Y(0))) });
      b.append(s("title", {}, `${date(r.release)} ${r.period ?? ""} · ${t("dia 0", "day 0")} ${date(r.day0)}: ${mv(r.move)} (gap ${mv(r.gap)})`));
      svg.append(b);
    }
    if (rows.length <= 24 || i % 2 === 0) svg.append(s("text", { class: "ostr-ax", x: x + bw * 0.35, y: H - 20, "text-anchor": "middle" }, r.release.slice(2, 7)));
  });
  for (const [v, c] of [[im, "l-implied"], [ev, "l-event"]] as [N, string][]) {
    if (v == null) continue;
    for (const y of [v, -v]) svg.append(s("path", { class: c, d: `M${PADL},${Y(y).toFixed(1)}L${W - PADR},${Y(y).toFixed(1)}` }));
  }
  return el("div", {}, wrap, el("div", { class: "ostr-legend" },
    el("span", {}, el("i", { class: "b-up" }), el("i", { class: "b-dn" }), t("movimento fechamento → fechamento (dia 0)", "close → close move (day 0)")),
    im != null ? el("span", {}, el("i", { class: "l-implied" }), `${t("± movimento implícito hoje", "± implied move today")} ${ab(im)}`) : null,
    ev != null ? el("span", {}, el("i", { class: "l-event" }), `${t("± movimento só do evento", "± event-only move")} ${ab(ev)}`) : null));
}

function statsBox(title: string, st: Stats) {
  return box(boxHead(null, title),
    kvRow("n", String(st.n)), kvRow(t("|mov.| médio", "mean |move|"), ab(st.mean_abs)), kvRow(t("|mov.| mediano", "median |move|"), ab(st.median_abs)),
    kvRow("p25 / p75 / p90", `${ab(st.p25_abs)} / ${ab(st.p75_abs)} / ${ab(st.p90_abs)}`), kvRow(t("|mov.| máximo", "max |move|"), ab(st.max_abs)),
    kvRow(t("média com sinal", "signed mean"), mv(st.mean)), kvRow(t("desvio-padrão", "std dev"), ab(st.sd)), kvRow(t("% de alta", "% up"), st.up == null ? null : pct(st.up, 0)));
}

function mainPage(d: Ernm): HTMLElement {
  const c = d.compare;
  const cmp = box(boxHead(null, t("Implícito × realizado", "Implied × realised")),
    kvRow(t("Movimento implícito (straddle ÷ spot)", "Implied move (straddle ÷ spot)"), ab(c.implied), d.chain ? `${t("venc.", "exp.")} ${date(d.chain.straddle.expiry)}` : undefined),
    kvRow(t("Implícito / |mov.| médio", "Implied / mean |move|"), c.ratio == null ? null : `${num(c.ratio, 2)}×`),
    kvRow(t("Acerto: |mov.| > implícito", "Hit: |move| > implied"), c.hit_ratio == null ? null : `${pct(c.hit_ratio, 0)} (${c.n})`),
    kvRow(t("Movimento só do evento (σₑ√(2/π))", "Event-only move (σₑ√(2/π))"), ab(c.event_move)),
    kvRow(t("Evento / |mov.| médio", "Event / mean |move|"), c.ratio_event == null ? null : `${num(c.ratio_event, 2)}×`),
    kvRow(t("Acerto: |mov.| > evento", "Hit: |move| > event"), c.hit_ratio_event == null ? null : `${pct(c.hit_ratio_event, 0)} (${c.n})`),
    el("div", { class: "ostr-asof" }, t("O implícito vai até o vencimento (inclui pregões comuns); o realizado é de um pregão.",
                                        "The implied move runs to expiry (ordinary sessions included); the realised one is one session.")));
  return el("div", { class: "ostr-page" }, movesChart(d),
    el("div", { class: "ostr-cols" }, cmp, statsBox(t("Fechamento → fechamento", "Close → close"), d.stats.close), statsBox(t("Gap de abertura", "Opening gap"), d.stats.gap)),
    el("div", { class: "ostr-asof" }, `${t("Preços", "Prices")}: ${d.price_source ?? "—"} (${t("ajustados, até", "adjusted, to")} ${date(d.price_asof)}) · ${t("Datas", "Dates")}: ${d.sources.calendar}`));
}

function histPage(d: Ernm): HTMLElement {
  const cols: Col<Hist>[] = [
    { key: "release", label: t("Divulgação", "Release"), fmt: (v, r) => `${date(v)}${r.time ? ` ${r.time}` : ""}` },
    { key: "kind", label: t("Doc.", "Doc."), fmt: (v, r) => [v, r.period].filter(Boolean).join(" ") || "—" },
    { key: "timing", label: t("Hora", "Timing"), fmt: (v: Timing) => v.toUpperCase(), title: (r) => t(d.timing_rules[r.timing].pt, d.timing_rules[r.timing].en) },
    { key: "base_date", label: t("Base", "Base"), fmt: (v) => date(v) },
    { key: "day0", label: t("Dia 0", "Day 0"), fmt: (v) => date(v) },
    { key: "move", label: t("Fech.→fech.", "Close→close"), num: true, fmt: (v) => mv(v), cls: (v) => cls(v) },
    { key: "gap", label: "Gap", num: true, fmt: (v) => mv(v), cls: (v) => cls(v) },
    ...(d.market === "BR" ? [{ key: "move_alt", label: t("Outra convenção", "Other convention"), num: true, fmt: (v: N, r: Hist) => (v == null ? "—" : `${mv(v)} (${(r.timing_alt ?? "").toUpperCase()})`),
                               headTitle: t("Movimento se a divulgação tivesse sido na outra janela (antes da abertura ↔ após o fechamento)", "Move if the release had been in the other window (before the open ↔ after the close)") } as Col<Hist>] : []),
    { key: "exceeded", label: t("> implícito", "> implied"), fmt: (v) => (v == null ? "—" : v ? t("sim", "yes") : t("não", "no")) },
    { key: "note", label: t("Nota", "Note"), fmt: (v: Txt | null) => tx(v) },
  ];
  return el("div", { class: "ostr-page" }, table(d.history, cols, { sortable: true }),
    el("div", { class: "ostr-asof" }, d.market === "BR"
      ? t("CVM só informa a data: convenção após o fechamento (AMC) salvo BMO; a coluna 'Outra convenção' mostra o movimento na outra janela.",
          "CVM gives the date only: after-the-close convention (AMC) unless BMO; the 'Other convention' column shows the move in the other window.")
      : t("Horário de aceitação do 8-K na SEC (Nova York) define AMC/BMO/DMH por divulgação.", "The SEC 8-K acceptance time (New York) sets AMC/BMO/DMH per release.")));
}

function legLine(l: Leg | null, flags: string[] | undefined) {
  if (!l) return kvRow("—", null);
  return kvRow(`${l.side} ${num(l.strike, 2)} ${l.symbol ?? ""}`,
    `${num(l.price_used, 2)} · IV ${l.iv == null ? "—" : pct(l.iv, 1)} · OI ${l.oi == null ? "—" : num(l.oi, 0)} · vol ${l.vol_session == null ? "—" : num(l.vol_session, 0)} · ${t("idade", "age")} ${l.age_du ?? "—"} · spread ${l.spread_pct == null ? "—" : pct(l.spread_pct, 1)}`,
    `${l.price_basis ?? ""}${l.quote_date ? ` ${date(l.quote_date)}` : ""}${flags?.length ? ` ⚠ ${flags.map((f) => t(...(FLAG[f] ?? [f, f]))).join(", ")}` : ""}`);
}

function chainPage(d: Ernm): HTMLElement {
  const ch = d.chain, ev = d.event_vol;
  if (!ch) return el("div", { class: "ostr-empty" }, t("Sem cadeia de opções para a data: ", "No option chain for the date: "), d.errors.filter((e) => e.startsWith("op")).join(" · ") || "—");
  const st = ch.straddle;
  return el("div", { class: "ostr-page" }, el("div", { class: "ostr-cols" },
    box(boxHead(null, t("Straddle ATM", "ATM straddle")),
      kvRow(t("Vencimento usado", "Expiry used"), date(st.expiry), st.sessions_after_event != null ? `${st.sessions_after_event} ${t("pregões após o dia 0", "sessions after day 0")}` : undefined),
      kvRow(t("Strike ATM (mais próximo do spot)", "ATM strike (nearest the spot)"), st.atm_strike == null ? null : num(st.atm_strike, 2), `spot ${num(ch.spot, 2)}`),
      legLine(st.call, st.flags?.call), legLine(st.put, st.flags?.put),
      kvRow("Straddle", st.straddle == null ? null : num(st.straddle, 2)),
      kvRow(t("Movimento implícito", "Implied move"), ab(st.implied_move)),
      kvRow(t("Interpolado no spot", "Interpolated at spot"), st.straddle_interp == null ? null : `${num(st.straddle_interp, 2)} · ${ab(st.implied_move_interp)}`,
        st.interp_strikes ? `K ${st.interp_strikes.map((k) => num(k, 2)).join(" – ")}` : undefined),
      kvRow(t("IV ATM", "ATM IV"), st.iv_atm == null ? null : pct(st.iv_atm, 1)),
      st.reason ? el("div", { class: "ostr-warn" }, tx(st.reason)) : null),
    box(boxHead(null, t("Vol do evento", "Event vol")),
      kvRow(t("Método", "Method"), ev?.method === "pre_post" ? t("vencimento antes × depois do evento", "expiry before × after the event") : ev?.method === "two_post" ? t("dois vencimentos depois do evento", "two expiries after the event") : null),
      ...(ev?.expiries ?? []).map((e) => kvRow(`IV ATM ${date(e)}`, ev?.iv?.[e] == null ? null : pct(ev!.iv![e]!, 1))),
      kvRow(t("Vol de base", "Base vol"), ev?.base_vol == null ? null : pct(ev.base_vol, 1)),
      kvRow(t("σ do dia do evento", "Event-day σ"), ev?.sigma_event == null ? null : pct(ev.sigma_event, 2)),
      kvRow(t("|movimento| esperado", "Expected |move|"), ab(ev?.expected_abs_move)),
      el("div", { class: "ostr-asof" }, ev?.method === "two_post" ? "σ_b² = (σ₂²T₂ − σ₁²T₁)/(T₂ − T₁); σₑ² = σ₁²T₁ − σ_b²(T₁ − 1/252)" : "σₑ² = σ₁²T₁ − σ₀²(T₁ − 1/252)"),
      ev?.reason ? el("div", { class: "ostr-warn" }, tx(ev.reason)) : null)),
    el("div", { class: "ostr-asof" }, `${ch.source} · ${t("pregão", "session")} ${date(ch.trade_date)} · spot ${ch.spot_source ?? "—"}`));
}

function notesPage(d: Ernm): HTMLElement {
  const en = t("pt", "en") === "en";
  return el("div", { class: "ostr-notes" },
    el("div", { class: "ostr-dh" }, t("Regra do dia de reação", "Reaction-session rule")),
    ...(["amc", "bmo", "dmh"] as Timing[]).map((k) => el("p", {}, `${k.toUpperCase()}: ${t(d.timing_rules[k].pt, d.timing_rules[k].en)}`)),
    el("div", { class: "ostr-dh" }, t("Definições", "Definitions")),
    ...(en ? d.notes.en : d.notes.pt).map((x) => el("p", {}, x)),
    d.errors.length ? el("p", { class: "ostr-err" }, d.errors.join(" · ")) : null);
}

function strip(d: Ernm) {
  const nx = d.next, st = d.chain?.straddle;
  return kvStrip([
    [t("Próximo resultado", "Next results"), nx ? `${date(nx.date)}${nx.kind ? ` ${nx.kind}` : ""}${nx.period ? ` ${nx.period}` : ""}` : null],
    [t("Status", "Status"), nx?.status ? t(...(STATUS[nx.status] ?? [nx.status, nx.status])) : null, nx?.confirmed ? "scr-up" : ""],
    [t("Dia 0", "Day 0"), nx ? `${date(nx.reaction_day)} (${nx.timing.toUpperCase()})` : null],
    ["Straddle", st?.straddle == null ? null : num(st.straddle, 2)],
    [t("Implícito", "Implied"), ab(st?.implied_move)],
    [t("Evento", "Event"), ab(d.event_vol?.expected_abs_move)],
    [t("|mov.| médio", "mean |move|"), ab(d.stats.close.mean_abs)],
    [t("Acerto", "Hit"), d.compare.hit_ratio == null ? null : pct(d.compare.hit_ratio, 0)],
  ]);
}

register({
  name: "ERNM",
  title: ["Movimento implícito em resultados", "Earnings implied move"],
  needsSecurity: true,
  aliases: ["EMOVE"],
  tails: ["AMC", "BMO", "DMH"],
  usage: "<TICKER> ERNM [AMC|BMO|DMH] [N<n>] [AAAA-MM-DD]",
  examples: ["PETR4 ERNM", "VALE3 ERNM N12", "AAPL.US ERNM", "ITUB4 ERNM BMO"],
  help: [
    "Movimento implícito em resultados: a próxima data de divulgação vem do ERN (calendário oficial da companhia na CVM — 'oficial', ainda "
    + "sujeito a mudança — ou estimativa pelo ano anterior, não confirmada; nos EUA, Finnhub ou SEC), com a regra do dia de reação: após o "
    + "fechamento (AMC, padrão na B3, pois a CVM não informa a hora) o dia 0 é o pregão seguinte; antes da abertura (BMO) é o próprio pregão. O "
    + "straddle ATM do primeiro vencimento depois do dia 0 (strike listado mais próximo do spot; também interpolado no spot) dá o movimento "
    + "implícito = straddle ÷ spot; com dois vencimentos em torno da data, a vol do evento separa um pregão de variância extra (fórmula na tela). "
    + "Os movimentos depois dos últimos N resultados (N8 por padrão; fechamento-base → fechamento do dia 0, e o gap de abertura) entram nas "
    + "estatísticas (|movimento| médio, mediano, percentis) e na comparação implícito × realizado com a taxa de acerto. Liquidez e idade das "
    + "cotações das duas pernas ficam marcadas. Uma data informada (AAAA-MM-DD) substitui a do ERN.",
    "Earnings implied move: the next results date comes from ERN (the company's official CVM calendar — 'official', still subject to change — "
    + "or an estimate from last year, not confirmed; in the US, Finnhub or the SEC), with the reaction-session rule: after the close (AMC, the B3 "
    + "default since CVM gives no time) day 0 is the next session; before the open (BMO) it is the same session. The ATM straddle of the first "
    + "expiry after day 0 (listed strike nearest the spot; also interpolated at the spot) gives the implied move = straddle ÷ spot; with two "
    + "expiries around the date, the event vol isolates one session of extra variance (formula on screen). The moves after the last N results "
    + "(N8 by default; base close → day-0 close, and the opening gap) feed the stats (mean, median |move|, percentiles) and the implied vs realised "
    + "comparison with the hit ratio. Liquidity and quote age of both legs are flagged. A typed date (YYYY-MM-DD) replaces ERN's.",
  ],
  async render(v: View) {
    const sec = v.ctx.security!;
    const o = parseTails(v.ctx.tails);
    const go = (q: Partial<Opts>) => v.retail(toTails({ ...o, ...q }));
    let refreshNow = false;
    const tItems = (): MenuItem[] => [
      { label: t("Padrão (B3: após o fechamento; EUA: hora da SEC)", "Default (B3: after the close; US: SEC time)"), checked: !o.timing, run: () => go({ timing: null }) },
      ...(["amc", "bmo", "dmh"] as Timing[]).map((k) => ({ label: k.toUpperCase(), checked: o.timing === k, run: () => go({ timing: k }) })),
    ];
    const nItems = (): MenuItem[] => [4, 8, 12, 20, 40].map((k) => ({ label: t(`Últimos ${k} resultados`, `Last ${k} results`), checked: o.n === k, run: () => go({ n: k }) }));
    const bT = menuAct(96, t("Horário", "Timing"), tItems);
    const bN = menuAct(97, t("Histórico", "History"), nItems);
    const bRef = actBtn(99, t("Atualizar", "Refresh"), () => { refreshNow = true; void paint(); });
    const dIn = el("input", { type: "date", class: "ostr-in w ernm-date", value: o.date ?? "",
                              title: t("Data do resultado (vazio = a do ERN)", "Results date (empty = ERN's)") }) as HTMLInputElement;
    const dLine = el("div", { class: "ostr-flt" }, el("span", { class: "ostr-k" }, t("Data do resultado", "Results date")), dIn,
      el("button", { class: "ostr-chip", onclick: () => go({ date: dIn.value || null }) }, t("Aplicar", "Apply")),
      o.date ? el("button", { class: "ostr-chip", onclick: () => go({ date: null }) }, t("Usar a do ERN", "Use ERN's")) : null);
    const hdr = el("div", { class: "ostr-hdr" });
    const right = el("span", {}, t("Movimento implícito em resultados", "Earnings implied move"));
    v.tool.replaceChildren(head(redBar({ sec, acts: [bT, bN, bRef], right: [right] }), dLine, hdr));
    numberKeys(v, (k) => {
      const b = ({ 96: bT, 97: bN, 99: bRef } as Record<number, HTMLElement>)[k];
      if (b) { b.click(); return true; }
      return false;
    });
    const paint = async () => {
      const refresh = refreshNow;
      refreshNow = false;
      loading(v, t("ERN + cadeia de opções + preços", "ERN + option chain + prices"));
      try {
        const q = qs({ n: o.n, timing: o.timing ?? undefined, date: o.date ?? undefined, refresh: refresh ? 1 : undefined });
        const d = await api<Ernm>(`/api/ernm/${encodeURIComponent(sec)}?${q}`, { signal: v.signal, timeoutMs: 180_000 });
        const nx = d.next;
        fill(hdr, strip(d),
          nx ? el("div", { class: "ostr-hyp" }, el("b", {}, t("Regra: ", "Rule: ")), t(nx.timing_rule.pt, nx.timing_rule.en),
            ` · ${t("horário", "timing")}: ${tx(nx.timing_source)} · ${t("fonte da data", "date source")}: ${nx.source ?? "—"}${nx.overdue ? t(" · atrasada", " · overdue") : ""}`)
            : el("div", { class: "ostr-warn" }, t("Sem próxima data de resultado no ERN — informe a data acima.", "No next results date in ERN — type the date above.")),
          d.chain?.straddle && ((d.chain.straddle.flags?.call.length ?? 0) + (d.chain.straddle.flags?.put.length ?? 0)) > 0
            ? el("div", { class: "ostr-warn" }, t("Pernas do straddle com alerta de liquidez/cotação — veja a aba Straddle", "Straddle legs flagged for liquidity/quote age — see the Straddle tab")) : null,
          d.errors.length ? el("div", { class: "ostr-err" }, d.errors.join(" · ")) : null);
        const tabs = pageTabs(v, [
          { label: t("Implícito × realizado", "Implied × realised"), build: () => mainPage(d) },
          { label: t("Histórico", "History"), build: () => histPage(d) },
          { label: t("Straddle e vol do evento", "Straddle and event vol"), build: () => chainPage(d) },
          { label: t("Regras e notas", "Rules and notes"), build: () => notesPage(d) },
        ], { key: "ernm", keys: true });
        fill(v.body, tabs.el);
        v.setExport(() => tableExport(`ernm_${d.underlying.toLowerCase()}`, d.history, ["release", "kind", "period", "timing", "base_date", "day0",
          "close_before", "close_after", "open_after", "move", "gap", "move_alt", "exceeded"].map((k) => ({ key: k, label: k,
          raw: (r: Hist) => { const x = (r as any)[k]; return typeof x === "boolean" ? String(x) : x; } }))));
        v.status({
          source: d.source,
          base: `${nx ? `${t("resultado", "results")} ${date(nx.date)}` : t("sem data", "no date")} · ${d.history.length} ${t("resultados passados", "past results")}`,
          ingested: d.ingested_at,
          ...sourceBadge(d.source, d.ingested_at, 60, d.stale),
        });
      } catch (e) {
        showError(v, e);
      }
    };
    await paint();
  },
});
