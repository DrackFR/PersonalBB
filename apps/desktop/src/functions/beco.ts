// BECO — PersonalBB Economics: the economics hub (worker: GET /api/econ/beco in fedsent.py, docs/econ-feds.md). The
// crimson bar, an amber field that filters the functions (Enter opens the first), the clock; then the proprietary
// indicators and models (FEDS Fed sentiment, the ECFC US recession probability, the IBC-Br nowcast, Atlanta Fed GDPNow
// labelled third-party), the numbered function tiles (1) WMA … 14) VINT, each with its one-line description and a live
// figure where it is cheap), the high-relevance releases of the next 7 days (21) … → CAL) and the recent surprises
// (51) … → SURP). Every block has its own status: a slow one says "loading" and the screen asks again; a failed one
// says why; missing values read "—", never zero.
import { api, qs } from "../api";
import { register, registry } from "../command";
import { flagged } from "../design/marks";
import { bilingual, date, num, t } from "../format";
import { numberKeys } from "../screen";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, sparkline, table, toast, type Col } from "../ui";
import { openExternal } from "../update";
import { withBar } from "./actbar";
import * as C from "./beco-core";
import { svgBox } from "./macrokit";
import "./beco.css";

// ------------------------------------------------------------------ the answer

type Pair = [string, string];
interface Block { status: "ok" | "empty" | "loading" | "error"; error?: string | null; label?: Pair; source?: string; ingested_at?: string | null; stale?: boolean; note?: Pair | null }
interface FedBlock extends Block { value: number | null; n: number; change_3m: number | null; value_3m_ago: number | null; date_3m_ago: string; window_days: number;
  last: { date: string; kind: string; score: number; speaker: string | null } | null; last_statement: { date: string; score: number } | null; pending: number; scored: number; unit: Pair;
  /** the background download is still reading the window's documents (the value may rest on a few of them) */ building?: boolean }
interface NowBlock extends Block { month: string | null; mom: number | null; lo: number | null; hi: number | null; coverage: number | null; quarter: string | null; qoq: number | null;
  gdp_qoq: number | null; last_print: string | null; low_coverage_months: string[]; unit: Pair }
interface UsBlock extends Block { quarter: string | null; value: number | null; prev_quarter: { quarter: string; value: number } | null; url?: string; unit: Pair }
interface RecBlock extends Block { value: number | null; kind: "model" | "survey" | "market"; horizon: string | null; url?: string; as_of?: string | null; definition?: Pair;
  alternatives?: { value: number | null; kind: string; source: string; horizon: string | null }[] }
interface CalBlock extends Block { days: number; events: C.CalEvent[]; n: number }
interface SurpRow { indicator: string; country: string; title_pt: string; title_en: string; date: string; release_at: string | null; ref: string | null; importance: number;
  actual: number | null; actual_unit: string | null; prior: number | null; consensus: number | null; consensus_source: string | null; s: number | null; z: number | null }
interface SurpBlock extends Block { rows: SurpRow[] }
interface Hub {
  title: Pair; today: string; generated_at: string;
  fedsent: FedBlock; nowcast_br: NowBlock; nowcast_us: UsBlock; recession?: RecBlock; calendar: CalBlock; surprises: SurpBlock;
  directory: C.DirEntry[]; attribution: Pair; loading: string[]; fixture: boolean;
}

// ------------------------------------------------------------------ small pieces

const en = () => settings.lang === "en";
const sgn = (x: number | null | undefined, d = 2) => C.signed(x, d, en() ? "." : ",");
const pctTxt = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${sgn(x, d)}%`);
const todayISO = () => new Intl.DateTimeFormat("en-CA", { timeZone: settings.tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
const L = (p: Pair | null | undefined, dflt = "—") => (p ? t(p[0], p[1]) : dflt);
const available = (name: string) => registry.has(name) || [...registry.values()].some((d) => d.aliases?.includes(name));
const KIND_TXT: Record<string, Pair> = { model: ["modelo", "model"], survey: ["pesquisa", "survey"], market: ["mercado", "market"] };

/** "03/12 12:00" (pt) or "12/03 12:00" (en) in the terminal's time zone; the date alone when the time is not known. */
function when(e: C.CalEvent): string {
  const tz = settings.tz;
  if (e.at && e.time_known !== false) {
    const d = new Date(e.at);
    if (!Number.isNaN(d.getTime())) {
      const p = Object.fromEntries(new Intl.DateTimeFormat("en-GB", { timeZone: tz, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false })
        .formatToParts(d).map((x) => [x.type, x.value]));
      return `${en() ? `${p.month}/${p.day}` : `${p.day}/${p.month}`} ${p.hour}:${p.minute}`;
    }
  }
  const [, m, dd] = e.date.split("-");
  return `${en() ? `${m}/${dd}` : `${dd}/${m}`} ${t("s/ hora", "no time")}`;
}

/** A score chip filled by its side (the FEDS scale: beco-core tone). */
function scoreChip(score: number | null | undefined): HTMLElement {
  const tn = C.tone(score);
  const bg = tn.side === "hawk" || tn.side === "dove" ? `color-mix(in srgb, var(--feds-${tn.side}) ${tn.mix}%, var(--bg-panel))` : undefined;
  return el("span", { class: `feds-heat${tn.side === "none" ? " none" : ""}`, style: bg ? { background: bg } : undefined }, sgn(score));
}
const MONTHS: [string[], string[]] = [
  ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"],
  ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
];
interface FedDoc { date: string; kind: string; kind_label: Pair; title: string | null; speaker: string | null; score: number | null; in_index: boolean; url: string }
interface FedIndex { from: string; to: string; window_days: number; index: C.IndexPoint[]; documents: FedDoc[]; headline: { value: number | null } }

/** Importance as rising bars (3 of them, lit up to the event's level). */
const impBars = (n: number) => el("span", { class: "beco-imp", title: t(`Relevância ${n}`, `Relevance ${n}`) },
  ...[1, 2, 3].map((k) => el("i", { class: k <= Math.min(3, n) ? "on" : "", style: { height: `${4 + k * 2}px` } })));

/** A worker figure with a unit that may be "%": 4.1% / 90 / —. */
const figure = (x: number | null | undefined, unit?: string | null) =>
  x == null ? "—" : `${num(x, Math.abs(x) >= 100 ? 0 : Math.abs(x) >= 10 ? 1 : 2)}${unit === "%" ? "%" : ""}`;

// ------------------------------------------------------------------ the function

register({
  name: "BECO",
  title: ["PersonalBB Economics", "PersonalBB Economics"],
  aliases: ["ECOH"],
  usage: "BECO",
  examples: ["BECO"],
  help: [
    "PersonalBB Economics: a central de economia. No topo, os indicadores proprietários e modelos — sentimento do Fed (FEDS, modelo de dicionário do PersonalBB, média de 90 dias e variação em 3 meses), probabilidade de recessão nos EUA (ECFC: modelo da curva do NY Fed, ou pesquisa / mercado quando o modelo falta), nowcast do IBC-Br (NOWC, modelo do PersonalBB; o mês exibido tem ao menos 50% dos indicadores) e o GDPNow do Fed de Atlanta (modelo de terceiros). Depois, as funções de economia numeradas (1) Analisador de contribuições WMA, 2) Projeções ECFC, 3) Comércio ECTR, 4) Calendários ECO, 5) Estatísticas mundiais ECST, 6) Sentimento do Fed FEDS, 7) Surpresas SURP, 8) Probabilidades de juros WIRP, 9) Nowcasts NOWC…), cada uma com uma linha do que faz e um número ao vivo quando é barato; à direita, as divulgações de alta relevância dos próximos 7 dias (21) … abre o CAL do país) e as surpresas recentes (51) … abre o histórico no SURP). O campo âmbar filtra as funções; Enter abre a primeira. Cada bloco tem o seu estado: um lento aparece como carregando e a tela pergunta de novo.",
    "PersonalBB Economics: the economics hub. At the top, the proprietary indicators and models — Fed sentiment (FEDS, PersonalBB's dictionary model, 90-day mean and 3-month change), US recession probability (ECFC: the NY Fed yield-curve model, or a survey / market when the model is missing), the IBC-Br nowcast (NOWC, PersonalBB model; the month shown rests on at least 50% of the indicators) and the Atlanta Fed GDPNow (third-party model). Then the numbered economics functions (1) Contributions Analyzer WMA, 2) Economic Forecasts ECFC, 3) Trade ECTR, 4) Economic Calendars ECO, 5) World Economic Statistics ECST, 6) Fed Sentiment FEDS, 7) Surprises SURP, 8) Rate Probabilities WIRP, 9) Nowcasts NOWC…), each with a line on what it does and a live figure where it is cheap; at the right, the high-relevance releases of the next 7 days (21) … opens the country's CAL) and the recent surprises (51) … opens the history in SURP). The amber field filters the functions; Enter opens the first. Every block has its own status: a slow one shows as loading and the screen asks again.",
  ],
  async render(v) {
    await renderHub(v);
  },
});

async function renderHub(v: View) {
  // ---- header
  const find = el("input", { class: "beco-find", type: "text", spellcheck: "false", placeholder: t("Digite uma função ou assunto", "Enter a function or topic"),
    "aria-label": t("Filtrar as funções", "Filter the functions") }) as HTMLInputElement;
  const clock = el("span", { class: "beco-clock", "aria-label": t("Hora", "Time") });
  const today = el("span", { class: "beco-today" });
  const attr = el("span", { class: "beco-attr" });
  const row = el("div", { class: "toolbar beco-tool" }, find, clock, today, attr);
  v.tool.replaceChildren(withBar(v, {
    title: "PersonalBB Economics",
    cmds: [["FEDS", t("Sentimento do Fed", "Fed sentiment")], ["CAL GLOBAL", t("Calendário global", "Global calendar")], ["SURP", t("Surpresas", "Surprises")],
      ["NOWC", t("Nowcast do IBC-Br", "IBC-Br nowcast")], ["WIRP", t("Juros implícitos", "Implied rates")]],
  }, row));
  const tick = () => {
    const now = new Date();
    clock.textContent = new Intl.DateTimeFormat("en-GB", { timeZone: settings.tz, hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }).format(now);
    today.textContent = date(todayISO());
  };
  tick();
  v.every(1000, tick);

  loading(v, "PersonalBB Economics");
  let d: Hub;
  try {
    // backfill=1: the FEDS block also starts reading the Fed documents of its window that are not cached yet
    d = await api<Hub>(`/api/econ/beco?${qs({ backfill: 1 })}`, { signal: v.signal, timeoutMs: 30_000 });
  } catch (e) {
    showError(v, e);
    return;
  }
  let spark: number[] = [];

  // ---- layout
  const inds = el("div", { class: "beco-inds" });
  const tilesBox = el("div", { class: "beco-tiles" });
  const upBox = el("div", { class: "beco-list" });
  const surBox = el("div", { class: "beco-list" });
  const sect = (title: string, extra: (string | HTMLElement | null)[], right?: string | HTMLElement | null) =>
    el("div", { class: "beco-sect" }, el("b", {}, title), ...extra, right ? el("span", { class: "beco-sx" }, right) : null);
  const link = (fn: string, run: () => void) => el("span", { class: "mn", role: "link", tabindex: "0", onclick: run,
    onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") run(); } }, `${fn} »`);
  const upHead = el("div");
  const surHead = el("div");
  const fedHead = el("div");
  const fedPlot = el("div", { class: "beco-fplot" });
  const fedList = el("div", { class: "beco-flist" });
  const root = el("div", { class: "beco" },
    sect(t("Indicadores proprietários e modelos", "Proprietary indicators and models"), [],
      t("Clique num cartão para abrir a função · cada cartão cita a fonte", "Click a card to open its function · every card names its source")),
    inds,
    el("div", { class: "beco-cols" },
      el("div", { class: "beco-left" }, sect(t("Funções de economia", "Economics functions"), [], t("1) … <GO> abre · o campo âmbar filtra", "1) … <GO> opens · the amber field filters")), tilesBox,
        fedHead, el("div", { class: "beco-fed" }, fedPlot, fedList)),
      el("div", { class: "beco-right" }, upHead, upBox, surHead, surBox)));
  v.body.replaceChildren(root);

  // ---- opening a function
  const runFn = (fn: string, args = "") => {
    if (available(fn)) return v.run(`${fn} ${args}`.trim());
    toast(t(`${fn} não está nesta versão`, `${fn} is not in this build`));
  };
  const tiles = () => C.tiles(d.directory);
  const openTile = (tl: C.Tile) => runFn(tl.code === "ECO" && available("ECO") ? "ECO" : tl.fn);

  // ---- indicators
  function card(o: { fn: string | null; label: string; tag: [string, "own" | "third"]; status: Block["status"]; value: string; unit?: string; chg?: HTMLElement | null;
                     sub: (string | HTMLElement | null)[]; spark?: number[]; title?: string; run: () => void }) {
    const st = o.status === "ok" ? "" : o.status;
    return el("div", { class: `beco-ind ${st}`.trim(), role: "button", tabindex: "0", title: o.title, onclick: o.run,
      onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") o.run(); } },
      el("div", { class: "beco-ind-h" }, el("span", { class: "beco-ind-l" }, o.label),
        el("span", { class: `beco-modeltag${o.tag[1] === "third" ? " third" : ""}` }, o.tag[0]), o.fn ? el("span", { class: "mn" }, o.fn) : null),
      el("div", { class: "beco-ind-v" }, o.status === "loading" ? "…" : o.value, o.unit && o.status === "ok" ? el("small", {}, o.unit) : null),
      o.spark && o.spark.length > 2 ? el("div", { class: "beco-ind-sp" }, sparkline(o.spark, 110, 26)) : el("div", { class: "beco-ind-c" }, o.chg ?? ""),
      el("div", { class: "beco-ind-s" }, ...o.sub));
  }
  const blockNote = (b: Block | undefined, loadingText: string) =>
    !b ? t("bloco ausente na resposta", "block missing from the answer")
      : b.status === "loading" ? loadingText
        : b.status === "error" ? bilingual(b.error ?? t("erro", "error"))
          : b.note ? L(b.note) : t("sem dados", "no data");

  function paintIndicators() {
    const f = d.fedsent, nb = d.nowcast_br, us = d.nowcast_us, r = d.recession;
    const fOk = f?.status === "ok";
    const chg3 = fOk && f.change_3m != null ? el("span", { class: f.change_3m > 0 ? "feds-hawk-t" : f.change_3m < 0 ? "feds-dove-t" : "" }, `${sgn(f.change_3m)} 3M`) : null;
    const nOk = nb?.status === "ok", uOk = us?.status === "ok", rOk = r?.status === "ok";
    fill(inds,
      card({ fn: "FEDS", label: L(f?.label, t("Sentimento do Fed", "Fed sentiment")), tag: [t("modelo PersonalBB", "PersonalBB model"), "own"], status: f?.status ?? "error",
        value: fOk ? sgn(f.value) : "—", unit: "−1…+1",
        chg: chg3, spark: fOk && spark.length > 2 ? spark : undefined,
        // the change goes to the sub line only when the sparkline takes its slot (one node is never in two places)
        sub: fOk ? [...(spark.length > 2 && chg3 ? [chg3, " · "] : []), el("b", {}, t(`média ${f.window_days}d`, `${f.window_days}d mean`)), ` · n=${f.n}`,
          f.last ? ` · ${t("último", "last")} ${date(f.last.date)} ${f.last.speaker ?? ""} ${sgn(f.last.score)}` : "",
          f.building ? el("span", { class: "feds-pend" }, ` · ${t(`lendo documentos do Fed… (${f.pending} pendentes)`, `reading Fed documents… (${f.pending} pending)`)}`) : ""]
          : [blockNote(f, t("lendo documentos do Fed…", "reading Fed documents…"))],
        title: fOk ? t(`Índice hawkish (+) / dovish (−) dos textos do Fed: média das notas em ${f.window_days} dias (${f.n} documentos); há 3 meses ${sgn(f.value_3m_ago)} em ${date(f.date_3m_ago)}`,
          `Hawkish (+) / dovish (−) index of Fed texts: mean score over ${f.window_days} days (${f.n} documents); 3 months ago ${sgn(f.value_3m_ago)} on ${date(f.date_3m_ago)}`) : undefined,
        run: () => runFn("FEDS") }),
      card({ fn: "ECFC", label: L(r?.label, t("Probabilidade de recessão — EUA", "Recession probability — US")),
        tag: [rOk ? `${t(...(KIND_TXT[r!.kind] ?? [r!.kind, r!.kind]))}` : t("modelo", "model"), "third"], status: r?.status ?? "empty",
        value: rOk && r!.value != null ? `${num(r!.value, 1)}%` : "—",
        chg: rOk && r!.horizon ? el("span", { class: "beco-today" }, `${t("até", "by")} ${r!.horizon}`) : null,
        sub: rOk ? [el("b", {}, r!.source ?? ""), r!.as_of ? ` · ${t("dados de", "as of")} ${r!.as_of}` : "",
          ...(r!.alternatives ?? []).slice(0, 2).map((a) => ` · ${t(...(KIND_TXT[a.kind] ?? [a.kind, a.kind]))} ${a.value == null ? "—" : `${num(a.value, 1)}%`}`)]
          : [r ? blockNote(r, t("calculando…", "computing…")) : t("o ECFC não expõe a probabilidade nesta versão", "ECFC does not expose the probability in this build")],
        title: rOk ? [L(r!.definition, ""), ...(r!.alternatives ?? []).map((a) => `${a.source}: ${a.value == null ? "—" : `${num(a.value, 1)}%`} (${a.horizon ?? "—"})`)].filter(Boolean).join("\n") : undefined,
        run: () => runFn("ECFC", "US") }),
      card({ fn: "NOWC", label: L(nb?.label, t("Nowcast do IBC-Br", "IBC-Br nowcast")), tag: [t("modelo PersonalBB", "PersonalBB model"), "own"], status: nb?.status ?? "error",
        value: nOk ? pctTxt(nb.mom) : "—", unit: nOk ? `${L(nb.unit)} · ${nb.month ?? ""}` : undefined,
        chg: nOk && nb.coverage != null ? el("span", { class: nb.coverage < 0.5 ? "feds-pend" : "beco-today", title: t("Peso dos indicadores já divulgados no fator", "Weight of the indicators already out in the factor") },
          `${t("cobertura", "coverage")} ${num(nb.coverage * 100, 0)}%`) : null,
        sub: nOk ? [el("b", {}, nb.quarter ?? ""), ` ${pctTxt(nb.qoq)} ${t("t/t", "q/q")} · ${t("PIB", "GDP")} ${pctTxt(nb.gdp_qoq)}`,
          nb.low_coverage_months?.length ? ` · ${t("frágil", "fragile")}: ${nb.low_coverage_months.join(", ")}` : ""]
          : [blockNote(nb, t("calculando o nowcast…", "computing the nowcast…"))],
        title: nOk && nb.note ? L(nb.note) : undefined,
        run: () => runFn("NOWC") }),
      card({ fn: null, label: L(us?.label, t("GDPNow do Fed de Atlanta", "Atlanta Fed GDPNow")), tag: [t("modelo de terceiros", "third-party model"), "third"], status: us?.status ?? "error",
        value: uOk && us.value != null ? `${num(us.value, 2)}%` : "—", unit: uOk ? `${L(us.unit)} · ${us.quarter ?? ""}` : undefined,
        chg: uOk && us.prev_quarter ? el("span", { class: "beco-today" }, `${us.prev_quarter.quarter} ${num(us.prev_quarter.value, 2)}%`) : null,
        sub: uOk ? [el("b", {}, us.source ?? ""), ` · ${t("não é modelo do PersonalBB", "not a PersonalBB model")}`] : [blockNote(us, t("lendo o FRED…", "reading FRED…"))],
        title: uOk ? t("Abre a página da série no FRED", "Opens the series page on FRED") : undefined,
        run: () => (uOk && us.url ? void openExternal(us.url) : toast(t("Sem link para esta série", "No link for this series"))) }));
  }

  // ---- tiles
  function tileFig(fn: string): (string | HTMLElement | null)[] {
    const f = d.fedsent, cal = d.calendar, sp = d.surprises, nb = d.nowcast_br, r = d.recession;
    if (fn === "FEDS") {
      if (f?.status !== "ok") return [el("span", { class: "beco-none" }, blockNote(f, t("lendo documentos…", "reading documents…")))];
      return [spark.length > 2 ? el("span", {}, sparkline(spark, 70, 16)) : null, el("b", {}, sgn(f.value)),
        el("span", { class: "beco-tfx" }, `${t("índice", "index")} · ${sgn(f.change_3m)} 3M`)];
    }
    if (fn === "CAL") {
      if (cal?.status === "loading") return [el("span", { class: "beco-none" }, t("lendo o calendário…", "reading the calendar…"))];
      const evs = C.upcoming(cal?.events, Date.now(), 100);
      const per = C.perDay(cal?.events ?? [], todayISO(), 7);
      const max = Math.max(1, ...per);
      return [el("span", { class: "beco-days", title: t("Divulgações por dia, hoje à esquerda", "Releases per day, today at the left") },
        ...per.map((n) => el("i", { class: n ? "" : "z", style: { height: `${Math.max(1, Math.round((n / max) * 14))}px` } }))),
        el("b", {}, String(evs.length)), el("span", { class: "beco-tfx" }, t("de alta relevância em 7 dias", "high-relevance in 7 days"))];
    }
    if (fn === "SURP") {
      const x = sp?.rows?.[0];
      if (!x) return [el("span", { class: "beco-none" }, sp?.status === "loading" ? t("carregando…", "loading…") : t("nenhuma surpresa registrada ainda", "no surprise recorded yet"))];
      return [el("span", { class: "beco-tfx" }, `${x.country} ${t(x.title_pt, x.title_en)}`), el("b", { class: x.s == null ? "" : x.s > 0 ? "feds-hawk-t" : "feds-dove-t" }, `s ${sgn(x.s)}`),
        x.z != null ? el("span", {}, `z ${sgn(x.z, 1)}`) : null];
    }
    if (fn === "NOWC") {
      if (nb?.status !== "ok") return [el("span", { class: "beco-none" }, blockNote(nb, t("calculando…", "computing…")))];
      return [el("span", { class: "beco-tfx" }, `IBC-Br ${nb.month ?? ""}`), el("b", {}, pctTxt(nb.mom)), el("span", {}, t("m/m", "m/m"))];
    }
    if (fn === "ECFC") {
      if (r?.status !== "ok") return [];
      return [el("span", { class: "beco-tfx" }, t("Recessão nos EUA", "US recession")), el("b", {}, r.value == null ? "—" : `${num(r.value, 1)}%`),
        el("span", {}, `${t("até", "by")} ${r.horizon ?? "—"}`)];
    }
    return [];
  }
  function paintTiles() {
    const q = norm(find.value);
    fill(tilesBox, ...tiles().map((tl) => {
      const fig = tileFig(tl.fn);
      const hay = norm([tl.code, tl.fn, ...tl.title, ...tl.what].join(" "));
      return el("div", { class: "beco-tile", role: "button", tabindex: "0", "data-fn": tl.fn, hidden: q && !hay.includes(q) ? true : undefined,
        title: `${tl.n}) <GO> · ${tl.code}`, onclick: () => openTile(tl), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") openTile(tl); } },
        el("div", { class: "beco-th" }, el("span", { class: "beco-tn" }, `${tl.n})`), el("span", { class: "beco-tt" }, t(...tl.title)), el("span", { class: "mn" }, tl.code)),
        el("div", { class: "beco-tw" }, t(...tl.what)),
        el("div", { class: "beco-tf" }, ...fig));
    }));
  }
  const norm = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().trim();
  find.addEventListener("input", () => {
    const q = norm(find.value);
    tilesBox.querySelectorAll<HTMLElement>(".beco-tile").forEach((n) => {
      const tl = tiles().find((x) => x.fn === n.dataset.fn);
      n.hidden = !!q && !!tl && !norm([tl.code, tl.fn, ...tl.title, ...tl.what].join(" ")).includes(q);
    });
  });
  find.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { find.value = ""; find.dispatchEvent(new Event("input")); return; }
    if (e.key !== "Enter") return;
    e.preventDefault();
    const word = find.value.trim().toUpperCase();
    if (word && /^[A-Z][A-Z0-9]{1,9}$/.test(word) && available(word)) return v.run(word);
    const first = [...tilesBox.querySelectorAll<HTMLElement>(".beco-tile")].find((n) => !n.hidden);
    const tl = first && tiles().find((x) => x.fn === first.dataset.fn);
    if (tl) openTile(tl);
  });

  // ---- lists
  let upRows: C.CalEvent[] = [];
  function paintUpcoming() {
    const cal = d.calendar;
    fill(upHead, sect(t("Próximas divulgações de alta relevância", "Upcoming high-relevance releases"), [link("CAL", () => runFn("CAL", "GLOBAL ALTA"))],
      cal?.status === "ok" ? t(`próximos ${cal.days ?? 7} dias · 21) … <GO>`, `next ${cal.days ?? 7} days · 21) … <GO>`) : null));
    if (!cal || cal.status === "loading") {
      fill(upBox, el("div", { class: "beco-note" }, t("Lendo o calendário…", "Reading the calendar…")));
      upRows = [];
      return;
    }
    upRows = C.upcoming(cal.events, Date.now(), 25);
    const dayOf = (e: C.CalEvent) => e.date;
    const days = [...new Set(upRows.map(dayOf))];
    const cols: Col<C.CalEvent>[] = [
      { key: "at", label: t("Data hora", "Date time"), fmt: (_, e) => when(e), cls: () => "beco-when" },
      { key: "country", label: "C", fmt: (x) => flagged(x, x) },
      { key: "importance", label: "R", fmt: (x) => impBars(x), headTitle: t("Relevância", "Relevance") },
      { key: "title", label: t("Evento", "Event"), fmt: (x: Pair) => t(...x), cls: () => "beco-ev", title: (e) => `${t(...e.title)}${e.source ? ` · ${e.source}` : ""}` },
      { key: "ref", label: t("Ref.", "Period"), fmt: (x) => x ?? "—", cls: () => "beco-per" },
      { key: "consensus", label: t("Cons.", "Surv(M)"), num: true, fmt: (x) => C.figText(x), headTitle: t("Consenso (mediana)", "Consensus (median)") },
      { key: "prior", label: t("Anterior", "Prior"), num: true, fmt: (x) => C.figText(x) },
    ];
    const kids: HTMLElement[] = [];
    if (upRows.length) {
      kids.push(table(upRows, cols, { numbered: true, start: 21, kit: false, onRow: (e) => runFn("CAL", e.country),
        rowClass: (e) => (days.indexOf(dayOf(e)) % 2 ? "beco-alt" : "") }));
    } else kids.push(el("div", { class: "beco-note" }, t("Nenhuma divulgação de alta relevância nos próximos dias", "No high-relevance release in the next days")));
    if (cal.status === "error" || cal.error) kids.push(el("div", { class: "beco-note beco-warn", title: cal.error ?? "" }, `${t("Fontes com erro", "Sources with errors")}: ${bilingual(cal.error ?? "")}`));
    if (cal.source) kids.push(el("div", { class: "beco-more" }, `${t("Fonte", "Source")}: ${cal.source}`));
    fill(upBox, ...kids);
  }

  function paintSurprises() {
    const sp = d.surprises;
    fill(surHead, sect(t("Surpresas recentes", "Recent surprises"), [link("SURP", () => runFn("SURP"))],
      sp?.rows?.length ? t("atual − consenso · 51) … <GO>", "actual − consensus · 51) … <GO>") : null));
    if (!sp || sp.status === "loading") return fill(surBox, el("div", { class: "beco-note" }, t("Carregando…", "Loading…")));
    if (sp.status === "error") return fill(surBox, el("div", { class: "beco-note beco-warn" }, bilingual(sp.error ?? "")));
    if (!sp.rows?.length) return fill(surBox, el("div", { class: "beco-note" }, L(sp.note, t("Nenhuma surpresa registrada nos últimos 30 dias", "No surprise recorded in the last 30 days"))));
    const cols: Col<SurpRow>[] = [
      { key: "date", label: t("Data", "Date"), fmt: (x) => date(x), cls: () => "beco-when" },
      { key: "country", label: "C", fmt: (x) => flagged(x, x) },
      { key: "title_en", label: t("Indicador", "Indicator"), fmt: (_, r) => t(r.title_pt, r.title_en), cls: () => "beco-ev" },
      { key: "ref", label: t("Ref.", "Period"), fmt: (x) => x ?? "—", cls: () => "beco-per" },
      { key: "actual", label: t("Atual", "Actual"), num: true, fmt: (x, r) => figure(x, r.actual_unit) },
      { key: "consensus", label: t("Cons.", "Surv(M)"), num: true, fmt: (x, r) => figure(x, r.actual_unit), title: (r) => r.consensus_source ?? undefined },
      { key: "s", label: "s", num: true, fmt: (x) => (x == null ? "—" : sgn(x, Math.abs(x) >= 10 ? 0 : 2)), cls: (x) => (x == null ? "" : x > 0 ? "up" : x < 0 ? "down" : ""),
        headTitle: t("Surpresa = atual − consenso", "Surprise = actual − consensus") },
      { key: "z", label: "z", num: true, fmt: (x) => (x == null ? "—" : sgn(x, 1)), cls: (x) => (x == null ? "" : x > 0 ? "up" : x < 0 ? "down" : ""),
        headTitle: t("Surpresa padronizada pelas surpresas anteriores do indicador", "Surprise standardised by the indicator's earlier surprises") },
    ];
    fill(surBox, table(sp.rows, cols, { numbered: true, start: 51, kit: false, onRow: (r) => runFn("SURP", r.indicator) }));
  }

  function paintAll() {
    attr.textContent = `${L(d.attribution)}${d.fixture ? ` · ${t("dados de exemplo", "fixture data")}` : ""}`;
    paintIndicators();
    paintTiles();
    paintUpcoming();
    paintSurprises();
    paintFed();
    const stale = [d.fedsent, d.nowcast_br, d.nowcast_us, d.calendar].some((b) => b?.stale);
    const src = d.fixture ? "FIXTURE" : t("PersonalBB (FEDS, NOWC, ECFC, CAL, SURP) e FRED", "PersonalBB (FEDS, NOWC, ECFC, CAL, SURP) and FRED");
    v.status({ source: src, ingested: d.generated_at, ...sourceBadge(src, d.generated_at, 20, stale) });
    v.setExport(() => ({
      name: `beco_upcoming_${todayISO()}`,
      header: ["date", "time_utc", "country", "event", "period", "consensus", "prior", "importance", "source"],
      rows: upRows.map((e) => [e.date, e.at, e.country, t(...e.title), e.ref ?? null, C.figText(e.consensus), C.figText(e.prior), e.importance, e.source ?? null]),
    }));
  }

  numberKeys(v, (n) => {
    const tl = tiles().find((x) => x.n === n);
    if (!tl) return false;
    openTile(tl);
    return true;
  });

  // ---- Fed sentiment over the last 12 months: the sparkline, the mini chart and the latest documents (the cached index:
  // this call downloads nothing)
  let fed: FedIndex | null = null;
  // read again on each poll while the hub's download is still building the index, then once more when it is done
  let fedFinal = false, fedBusy = false, fedAgain = false;
  async function loadSpark() {
    if (fedBusy) { fedAgain = true; return; }
    if (!C.fedReload(d.fedsent, fedFinal)) return;
    fedFinal = !d.fedsent.building;
    fedBusy = true;
    const to = todayISO();
    const from = C.isoOf(C.dayNum(to) - 365);
    try {
      fed = await api<FedIndex>(`/api/econ/fedsent?${qs({ from, to })}`, { signal: v.signal });
      spark = C.sparkData(fed.index ?? [], 90);
      if (spark.length > 2) { paintIndicators(); paintTiles(); }
      paintFed();
    } catch { /* the card keeps its number */ } finally { fedBusy = false; }
    if (fedAgain) { fedAgain = false; void loadSpark(); }
  }
  function drawFed() {
    fedPlot.replaceChildren();
    if (!fed?.index?.length) {
      fedPlot.append(el("div", { class: "beco-note" }, d.fedsent?.status === "ok" ? t("Lendo o índice…", "Reading the index…") : blockNote(d.fedsent, t("lendo documentos do Fed…", "reading Fed documents…"))));
      return;
    }
    const w = fedPlot.clientWidth, h = fedPlot.clientHeight;
    if (w < 80 || h < 50) return;
    const asOf = todayISO() < fed.to ? todayISO() : fed.to;
    const L = C.layoutChart(fed.index, fed.from, fed.to, { w, h, padL: 4, padR: 44, padT: 6, padB: 16 },
      fed.headline?.value != null ? { date: asOf, rolling: fed.headline.value } : null);
    const { s, add } = svgBox(w, h);
    s.setAttribute("role", "img");
    s.setAttribute("aria-label", t("Sentimento do Fed nos últimos 12 meses", "Fed sentiment over the last 12 months"));
    const P = L.plot;
    for (const tk of L.yTicks.filter((x) => x.v !== 0.5 && x.v !== -0.5)) {
      add("line", { x1: P.x0, x2: P.x1, y1: tk.y, y2: tk.y, stroke: tk.v === 0 ? "var(--border-strong)" : "var(--chart-grid)", "stroke-width": 1 });
      add("text", { x: P.x1 + 5, y: tk.y + 3.5, fill: "var(--chart-axis)", "font-size": 9 }, tk.v === 0 ? "0" : C.signed(tk.v, 0, en() ? "." : ","));
    }
    for (const tk of C.xTicks(fed.from, fed.to, L.x, MONTHS[en() ? 1 : 0]).filter((_, i) => i % 2 === 0)) {
      add("text", { x: tk.x, y: P.y1 + 12, fill: "var(--chart-axis)", "font-size": 9, "text-anchor": "middle" }, `${tk.label}${tk.year ? ` ${tk.year.slice(2)}` : ""}`);
    }
    for (const b of L.bars) {
      add("rect", { x: b.x.toFixed(1), y: b.y.toFixed(1), width: b.w.toFixed(1), height: b.h.toFixed(1),
        fill: b.side === "hawk" ? "var(--feds-hawk)" : b.side === "dove" ? "var(--feds-dove)" : "var(--feds-flat)", opacity: 0.85 });
    }
    if (L.line) add("path", { d: L.line, fill: "none", stroke: "var(--chart-line)", "stroke-width": 1.5 });
    fedPlot.append(s);
  }
  function paintFed() {
    fill(fedHead, sect(t("Sentimento do Fed — 12 meses", "Fed sentiment — 12 months"), [link("FEDS", () => runFn("FEDS", "1Y"))],
      fed ? t(`barras: documentos (quente hawkish, fria dovish) · linha: média ${fed.window_days}d`, `bars: documents (warm hawkish, cool dovish) · line: ${fed.window_days}d mean`) : null));
    drawFed();
    const docs = (fed?.documents ?? []).filter((x) => x.in_index).slice(0, 8);
    fill(fedList, ...docs.map((x) => el("div", { class: "beco-fdoc", role: "button", tabindex: "0", title: `${x.title ?? ""}\n${x.url}`,
      onclick: () => runFn("FEDS", "1Y"), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") runFn("FEDS", "1Y"); } },
      el("span", { class: "beco-when" }, date(x.date)), el("span", { class: "beco-fk" }, t(...x.kind_label)),
      el("span", { class: "beco-fs" }, x.speaker ?? "—"), scoreChip(x.score))));
    if (!docs.length) fill(fedList, el("div", { class: "beco-note" }, t("Os documentos aparecem quando o FEDS terminar de lê-los", "Documents show once FEDS has read them")));
  }
  const fro = new ResizeObserver(() => drawFed());
  fro.observe(fedPlot);
  v.onDispose(() => fro.disconnect());
  let polls = 0;
  const waiting = () => C.hubWaiting(d);
  v.every(2500, async () => {
    if (!waiting() || polls >= C.pollCap(d.fedsent)) return;
    polls++;
    try {
      d = await api<Hub>(`/api/econ/beco?${qs({ poll: polls })}`, { signal: v.signal, timeoutMs: 30_000 });
    } catch { return; }
    paintAll();
    void loadSpark();
  }, { when: () => waiting() && polls < C.pollCap(d.fedsent) });

  paintAll();
  void loadSpark();
}
