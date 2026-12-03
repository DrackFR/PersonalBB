// FEDS — Fed Sentiment Tracker: PersonalBB's hawkish/dovish reading of FOMC statements, minutes, Board speeches and
// testimony (worker: fedsent.py, docs/econ-feds.md). The crimson bar holds the three pages (1) Documents 2) Speakers
// 3) Method) and the title; the toolbar picks the kind and the range. Above the page: the headline (rolling index and
// its 3-month change), and the index chart — one bar per scored document from zero to its score, coloured by side,
// the rolling mean as a line, FOMC statements marked on top. A document row (or a bar) opens the reader: the text
// sentence by sentence with every matched cue highlighted (hawkish warm, dovish cool) and the cue list. A score is a
// lexicon model (labelled as one): an unread document is "pending", one without cues "no signal", never zero.
// State in the tails: FEDS [STATEMENTS|MINUTES|SPEECHES|TESTIMONY] [1Y|2Y|5Y|MAX] [DOCS|SPEAKERS|METHOD] [W<days>].
import { api, qs } from "../api";
import { register } from "../command";
import { bilingual, date, num, t } from "../format";
import { pickField, actBtn } from "../screen";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, type Col } from "../ui";
import { openExternal } from "../update";
import { withBar } from "./actbar";
import * as C from "./beco-core";
import { seg, svgBox } from "./macrokit";
import "./beco.css";

// ------------------------------------------------------------------ answers

interface Doc extends C.DocRow { kind_label: [string, string]; location?: string | null; topics?: Record<string, number | null> | null }
interface Speaker { speaker: string; role: string | null; n: number; mean: number; last_date: string; last_score: number; last_url: string }
interface Headline {
  value: number | null; n: number; value_3m_ago: number | null; n_3m_ago: number; date_3m_ago: string; change_3m: number | null; window_days: number;
  last: { date: string; kind: string; score: number; speaker: string | null; url: string } | null;
  last_statement: { date: string; score: number; url: string } | null;
}
export interface Fedsent {
  from: string; to: string; kinds: string[]; window_days: number; min_hits: number;
  index: C.IndexPoint[]; documents: Doc[]; by_speaker: Speaker[]; headline: Headline;
  counts: { listed: number; scored: number; in_index: number; pending: number; no_signal: number };
  status: "ready" | "loading" | "partial";
  backfill: { state: string; done: number; failed: number; queued: number; readers: number; last_error: string | null };
  method: { pt: string; en: string }; lexicon_version: string; attribution: [string, string]; source: string; source_url: string;
  ingested_at: string | null; stale: boolean; errors: Record<string, string>; error: string | null; fixture: boolean;
}
interface DocAnswer {
  url: string; kind: C.Kind; kind_label: [string, string]; date: string | null; meeting: string | null; date_text: string | null; title: string | null;
  speaker: string | null; role: string | null; location: string | null; score: number | null; hawk: number; dove: number; words: number;
  net_per_1000: number | null; hits: number; topics: Record<string, { hawk: number; dove: number; score: number | null }>;
  top_phrases: { text: string; polarity: "hawk" | "dove"; weight: number; n: number }[]; sentences: C.Sentence[];
  lexicon_version: string; attribution: [string, string]; source: string; ingested_at: string | null; stale: boolean;
}
interface Lexicon {
  version: string; phrases: { rule: string; topic: string; polarity: "hawk" | "dove"; weight: number; pattern: string }[];
  subjects: { pattern: string; topic: string; up: "hawk" | "dove" }[]; ignored: string[]; up: string; down: string;
  negators: string[]; amplifiers: string[]; softeners: string[]; windows: { after: number; before: number; negation: number };
  multipliers: { amplify: number; soften: number }; topics: Record<string, [string, string]>; method: { pt: string; en: string };
}

// ------------------------------------------------------------------ small pieces

const en = () => settings.lang === "en";
const sep = () => (en() ? "." : ",");
export const sgn = (x: number | null | undefined, d = 2) => C.signed(x, d, sep());
const SOURCE_TTL_MIN = 180;
const KIND_SEL: { k: C.KindSel; l: [string, string] }[] = [
  { k: "all", l: ["Todos", "All"] }, { k: "statement", l: ["Comunicados", "Statements"] }, { k: "minutes", l: ["Atas", "Minutes"] },
  { k: "speech", l: ["Discursos", "Speeches"] }, { k: "testimony", l: ["Depoimentos", "Testimony"] },
];
const KIND_ONE: Record<string, [string, string]> = {
  statement: ["comunicado", "statement"], minutes: ["ata", "minutes"], speech: ["discurso", "speech"], testimony: ["depoimento", "testimony"],
};
const TAB_LABEL: Record<C.Tab, [string, string]> = { DOCS: ["Documentos", "Documents"], SPEAKERS: ["Dirigentes", "Speakers"], METHOD: ["Método", "Method"] };
const TOPIC_LABEL: Record<string, [string, string]> = {
  policy: ["Juros (política)", "Policy rate"], inflation: ["Inflação", "Inflation"], labor: ["Trabalho", "Labour"], growth: ["Atividade", "Growth"],
  balance_sheet: ["Balanço", "Balance sheet"],
};
const MONTHS: [string[], string[]] = [
  ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"],
  ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
];
const sideName = (s: "hawk" | "dove") => (s === "hawk" ? t("hawkish", "hawkish") : t("dovish", "dovish"));
/** Today in the terminal's time zone (YYYY-MM-DD). */
export const todayISO = () => new Intl.DateTimeFormat("en-CA", { timeZone: settings.tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());

/** A score in a cell filled by its side and strength (beco-core tone); "…" while pending, "—" without signal. */
export function heatCell(score: number | null | undefined, why: "pending" | "nosignal" | null = null): HTMLElement {
  const tn = C.tone(score);
  const fillColour = tn.side === "hawk" || tn.side === "dove" ? `color-mix(in srgb, var(--feds-${tn.side}) ${tn.mix}%, var(--bg-panel))` : undefined;
  const text = score == null ? (why === "pending" ? "…" : "—") : sgn(score);
  return el("span", { class: `feds-heat${tn.side === "none" ? " none" : ""}`, style: fillColour ? { background: fillColour } : undefined }, text);
}

/** A −1 … +1 value as a bar from the middle of the cell. */
export function divBar(v: number | null | undefined): HTMLElement {
  const b = C.divBar(v);
  return el("span", { class: "feds-divb", "aria-hidden": "true" }, b ? el("i", { class: b.side, style: { left: `${b.left}%`, width: `${b.width}%` } }) : null);
}

const whyText = (why: "pending" | "nosignal" | null, minHits: number) =>
  why === "pending" ? t("Ainda não baixado: a nota aparece quando o texto for lido (nunca zero)", "Not downloaded yet: the score appears once the text is read (never zero)")
    : why === "nosignal" ? t(`Lido, mas com menos de ${minHits} expressões encontradas: fica fora do índice`, `Read, but fewer than ${minHits} matched cues: kept out of the index`)
      : undefined;

// ------------------------------------------------------------------ caches (module: shared by every FEDS panel)

const docCache = new Map<string, Promise<DocAnswer>>();
function getDoc(url: string, signal: AbortSignal): Promise<DocAnswer> {
  let p = docCache.get(url);
  if (!p) {
    p = api<DocAnswer>(`/api/econ/fedsent/doc?${qs({ url })}`, { signal, timeoutMs: 45_000 });
    docCache.set(url, p);
    p.catch(() => docCache.delete(url));
    while (docCache.size > 40) docCache.delete(docCache.keys().next().value as string);
  }
  return p;
}
let lexicon: Promise<Lexicon> | null = null;
const getLexicon = (signal: AbortSignal) => {
  lexicon ??= api<Lexicon>("/api/econ/fedsent/lexicon", { signal });
  lexicon.catch(() => { lexicon = null; });
  return lexicon;
};

// ------------------------------------------------------------------ the function

register({
  name: "FEDS",
  title: ["Rastreador do sentimento do Fed", "Fed Sentiment Tracker"],
  aliases: ["FEDSENT"],
  tails: ["ALL", "STATEMENTS", "STATEMENT", "MINUTES", "SPEECHES", "SPEECH", "TESTIMONY", "1Y", "2Y", "5Y", "MAX", "DOCS", "SPEAKERS", "METHOD"],
  examples: ["FEDS", "FEDS STATEMENTS 5Y", "FEDS SPEECHES 1Y SPEAKERS", "FEDS METHOD"],
  usage: "FEDS [STATEMENTS|MINUTES|SPEECHES|TESTIMONY] [1Y|2Y|5Y|MAX] [DOCS|SPEAKERS|METHOD] [W<dias>]",
  help: [
    "Rastreador do sentimento do Fed: leitura hawkish/dovish (modelo de dicionário do PersonalBB, transparente) dos comunicados e atas do FOMC e dos discursos e depoimentos da diretoria do Fed (federalreserve.gov, sem chave). Cada documento recebe nota de −1 (só expressões dovish) a +1 (só hawkish) = (hawk − dove) / (hawk + dove); o índice é a média móvel das notas (janela de 90 dias por padrão, W30…W365 muda) dos documentos com pelo menos 3 expressões. O gráfico mostra uma barra por documento (quente = hawkish, fria = dovish), a média móvel em linha e os comunicados do FOMC marcados no topo. 1) Documentos: a lista com nota, contagens hawk/dove e expressões; clique numa linha (ou numa barra) para ler o texto frase a frase com cada expressão destacada. 2) Dirigentes: média por dirigente (discursos e depoimentos). 3) Método: o léxico inteiro e os limites. Documento ainda não baixado fica pendente (…), sem expressões fica sem sinal (—): nunca vira zero. É um modelo de palavras, não de intenção nem medida oficial do Fed. Exemplos: FEDS, FEDS STATEMENTS 5Y, FEDS SPEECHES 1Y SPEAKERS.",
    "Fed Sentiment Tracker: a hawkish/dovish reading (PersonalBB's transparent dictionary model) of FOMC statements and minutes and of Board speeches and testimony (federalreserve.gov, keyless). Each document gets a score from −1 (dovish cues only) to +1 (hawkish only) = (hawk − dove) / (hawk + dove); the index is the rolling mean of the scores (90-day window by default, W30…W365 changes it) of the documents with at least 3 matched cues. The chart shows one bar per document (warm = hawkish, cool = dovish), the rolling mean as a line and the FOMC statements marked on top. 1) Documents: the list with score, hawk/dove weights and cues; click a row (or a bar) to read the text sentence by sentence with every cue highlighted. 2) Speakers: the mean per official (speeches and testimony). 3) Method: the whole lexicon and its limits. A document not downloaded yet is pending (…), one without cues has no signal (—): never zero. It is a model of wording, not of intent, and not an official Fed measure. Examples: FEDS, FEDS STATEMENTS 5Y, FEDS SPEECHES 1Y SPEAKERS.",
  ],
  async render(v) {
    await renderFeds(v);
  },
});

interface Cur { tab: C.Tab; speaker: string | null; indexOnly: boolean; n: number }
/** Session state per panel (tab, speaker filter) that a poll's repaint keeps; the tails keep kind, range and window. */
const kept = new Map<number, { speaker: string | null; indexOnly: boolean }>();

async function renderFeds(v: View) {
  const st = C.parseTails(v.ctx.tails);
  const k = kept.get(v.panelId);
  const cur: Cur = { tab: st.tab, speaker: k?.speaker ?? null, indexOnly: k?.indexOnly ?? false, n: 0 };
  const remember = () => kept.set(v.panelId, { speaker: cur.speaker, indexOnly: cur.indexOnly });
  const go = (patch: Partial<C.FedsState>) => v.retail(C.toTails({ ...st, tab: cur.tab, ...patch }));
  const { from, to } = C.periodOf(st.range, todayISO());
  const base = { from, to, kind: st.kind === "all" ? "" : st.kind, window: st.window === C.DEFAULT_STATE.window ? "" : st.window };

  // ---- header: crimson bar with the pages, toolbar with kind / range / window
  const tabBtns = C.TABS.map((tb, i) => actBtn(i + 1, t(...TAB_LABEL[tb]), () => showTab(tb)));
  const prog = el("span", { class: "feds-prog" });
  const row = el("div", { class: "toolbar feds-tool" },
    el("span", { class: "lbl feds-lbl" }, t("Tipo", "Kind")),
    seg(KIND_SEL.map((x) => ({ label: t(...x.l), on: st.kind === x.k, run: () => go({ kind: x.k }) }))),
    el("span", { class: "lbl feds-lbl" }, t("Período", "Range")),
    seg(C.RANGES.map((r) => ({ label: r, on: st.range === r, run: () => go({ range: r }),
      title: r === "MAX" ? t("6 anos: o maior período que o worker lê de uma vez", "6 years: the longest period the worker reads at once") : undefined }))),
    el("span", { class: "lbl feds-lbl" }, t("Janela", "Window")),
    pickField(`${st.window} ${t("dias", "days")}`, () => C.WINDOWS.map((w) => ({ label: `${w} ${t("dias", "days")}`, checked: w === st.window, run: () => go({ window: w }) }))),
    el("span", { class: "feds-per" }, `${date(from)} – ${date(to)}`),
    prog);
  v.tool.replaceChildren(withBar(v, {
    title: t("Rastreador do sentimento do Fed", "Fed Sentiment Tracker"), acts: tabBtns,
    cmds: [["BECO", t("PersonalBB Economics", "PersonalBB Economics")], ["CENB", t("Bancos centrais (Copom e FOMC)", "Central banks (Copom and FOMC)")],
      ["WIRP", t("Juros implícitos por reunião", "Implied rates per meeting")], ["CAL US", t("Calendário dos EUA", "US calendar")]],
  }, row));
  v.subtitle(`${t(...TAB_LABEL[cur.tab])} · ${st.range}`);

  // ---- first answer (backfill=1 starts the download of the period's documents that are not cached yet)
  loading(v, "federalreserve.gov");
  let d: Fedsent;
  try {
    d = await api<Fedsent>(`/api/econ/fedsent?${qs({ ...base, backfill: 1 })}`, { signal: v.signal, timeoutMs: 45_000 });
  } catch (e) {
    showError(v, e);
    return;
  }

  // ---- layout
  const strip = el("div", { class: "feds-strip" });
  const ctitle = el("div", { class: "feds-ch" });
  const legend = el("div", { class: "feds-legend" });
  const plot = el("div", { class: "feds-plot" });
  const tip = el("div", { class: "feds-tip", hidden: true });
  plot.append(tip);
  const chartBox = el("div", { class: "feds-chartbox" }, ctitle, legend, plot);
  const sub = el("div", { class: "feds-sub" });
  const scroll = el("div", { class: "feds-scroll" });
  const reader = el("div", { class: "feds-reader", hidden: true, tabindex: "-1", role: "dialog", "aria-label": t("Leitor do documento", "Document reader") });
  const main = el("div", { class: "feds-main" }, sub, scroll);
  const root = el("div", { class: "feds" }, strip, chartBox, main, reader);
  v.body.replaceChildren(root);

  const docByUrl = () => new Map(d.documents.map((x) => [x.url, x]));
  let byUrl = docByUrl();

  // ---- painters
  function paintProgress() {
    const c = d.counts, bf = d.backfill;
    const errs = Object.entries(d.errors ?? {});
    prog.className = `feds-prog${d.status === "loading" ? " busy" : ""}`;
    const errNote = errs.length ? el("span", { class: "feds-pend", title: errs.map(([kk, m]) => `${kk}: ${bilingual(m)}`).join("\n") },
      ` · ${t(`${errs.length} lista(s) com erro`, `${errs.length} list(s) failed`)}`) : null;
    if (d.status === "loading") {
      fill(prog, t(`Lendo documentos do Fed: ${c.scored} / ${c.listed} com nota`, `Reading Fed documents: ${c.scored} / ${c.listed} scored`),
        bf.failed ? ` · ${t(`${bf.failed} falharam`, `${bf.failed} failed`)}` : "", errNote);
    } else if (d.status === "partial") {
      fill(prog, el("span", { class: "feds-pend" }, t(`${c.pending} documento(s) ainda não baixado(s)`, `${c.pending} document(s) not downloaded yet`)),
        bf.last_error ? el("span", { class: "feds-lasterr", title: bilingual(bf.last_error) }, ` · ${t("último erro", "last error")}: ${bilingual(bf.last_error)}`) : null,
        d.fixture ? ` · ${t("modo de dados de exemplo", "fixtures mode")}` : el("button", { type: "button", class: "btn sm", onclick: () => restart() }, t("Baixar", "Download")),
        errNote);
    } else {
      fill(prog, `${t("Léxico", "Lexicon")} ${d.lexicon_version}`, errNote);
    }
  }

  function paintStrip() {
    const h = d.headline, c = d.counts;
    const si = (k2: string, val: string | HTMLElement, x?: string | null, cls = "", title?: string) =>
      el("span", { class: "feds-si", title }, el("span", { class: "k" }, k2), el("span", { class: `v ${cls}`.trim() }, val), x ? el("span", { class: "x" }, x) : null);
    const ch = h.change_3m;
    fill(strip,
      si(t("Índice", "Index"), el("span", { class: C.tone(h.value).side === "dove" ? "feds-dove-t" : C.tone(h.value).side === "hawk" ? "feds-hawk-t" : "" }, sgn(h.value)),
        t(`média ${h.window_days}d · n=${h.n}`, `${h.window_days}d mean · n=${h.n}`), "big",
        t("Média das notas dos documentos no índice nos últimos dias da janela", "Mean score of the documents in the index over the window's last days")),
      si(t("Var. 3M", "3M chg"), el("span", { class: ch == null ? "" : ch > 0 ? "feds-hawk-t" : ch < 0 ? "feds-dove-t" : "" }, sgn(ch)),
        h.value_3m_ago == null ? null : t(`de ${sgn(h.value_3m_ago)} em ${date(h.date_3m_ago)}`, `from ${sgn(h.value_3m_ago)} on ${date(h.date_3m_ago)}`)),
      si(t("Último comunicado", "Last statement"), h.last_statement ? sgn(h.last_statement.score) : "—", h.last_statement ? date(h.last_statement.date) : null),
      si(t("Último documento", "Last document"), h.last ? sgn(h.last.score) : "—",
        h.last ? `${date(h.last.date)} · ${h.last.speaker ?? ""} · ${kindName(h.last.kind)}` : null),
      si(t("Documentos", "Documents"), String(c.listed),
        t(`${c.in_index} no índice · ${c.no_signal} sem sinal · ${c.pending} pendentes`, `${c.in_index} in index · ${c.no_signal} no signal · ${c.pending} pending`)),
      el("span", { class: "feds-modeltag", title: t("Nota de um modelo de dicionário do PersonalBB, não uma medida oficial", "Score of a PersonalBB dictionary model, not an official measure") },
        t("modelo", "model")));
  }

  const kindName = (kind: string) => t(...(KIND_ONE[kind] ?? [kind, kind]));

  // ---- chart
  let pts: C.IndexPoint[] = [];
  function paintChartHead() {
    const kindText = st.kind === "all" ? t("Todos os documentos", "All documents") : t(...KIND_SEL.find((x) => x.k === st.kind)!.l);
    fill(ctitle,
      el("span", { class: "feds-ct" }, t("Índice de sentimento do Fed", "Fed Sentiment Index")),
      el("span", { class: "feds-cs" }, `${kindText} · ${t(`média móvel de ${d.window_days} dias`, `${d.window_days}-day rolling mean`)} · −1 dovish … +1 hawkish`),
      el("span", { class: "feds-cattr" }, t(...d.attribution)));
    const last = d.index.length ? d.index[d.index.length - 1] : null;
    fill(legend,
      el("span", {}, el("i", { class: "feds-sw hawk" }), t("Documento hawkish", "Hawkish document")),
      el("span", {}, el("i", { class: "feds-sw dove" }), t("Documento dovish", "Dovish document")),
      el("span", {}, el("i", { class: "feds-sw line" }), `${t(`Média ${d.window_days}d`, `${d.window_days}d mean`)} ${sgn(d.headline.value ?? last?.rolling)}`),
      d.documents.some((x) => x.kind === "statement") ? el("span", {}, el("i", { class: "feds-sw fomc" }), t("Comunicado do FOMC", "FOMC statement")) : null,
      el("span", { class: "x" }, t(`${d.index.length} documentos no índice (≥ ${d.min_hits} expressões)`, `${d.index.length} documents in the index (≥ ${d.min_hits} cues)`)));
  }

  function drawChart() {
    const w = plot.clientWidth, h = plot.clientHeight;
    plot.querySelector("svg")?.remove();
    plot.querySelector(".feds-empty")?.remove();
    if (w < 60 || h < 60) return;
    pts = d.index;
    if (!pts.length) {
      plot.append(el("div", { class: "feds-empty" }, d.status === "loading"
        ? t("Lendo os documentos… o índice aparece conforme as notas chegam", "Reading the documents… the index fills in as scores arrive")
        : t("Nenhum documento com sinal suficiente no período", "No document with enough signal in the period")));
      return;
    }
    const box = { w, h, padL: 6, padR: 54, padT: 14, padB: 30 };
    const asOf = todayISO() < d.to ? todayISO() : d.to;  // the headline is the rolling mean as of min(today, to)
    const today = d.headline.value != null ? { date: asOf, rolling: d.headline.value } : null;
    const L = C.layoutChart(pts, d.from, d.to, box, today);
    const { s, add } = svgBox(w, h);
    s.setAttribute("role", "img");
    s.setAttribute("aria-label", t("Índice de sentimento do Fed", "Fed sentiment index"));
    const P = L.plot;
    // grid and axes
    for (const tk of L.yTicks) {
      add("line", { x1: P.x0, x2: P.x1, y1: tk.y, y2: tk.y, stroke: tk.v === 0 ? "var(--border-strong)" : "var(--chart-grid)", "stroke-width": 1 });
      add("text", { x: P.x1 + 8, y: tk.y + 3.5, fill: "var(--chart-axis)", "font-size": 10 }, tk.v === 0 ? "0" : C.signed(tk.v, 1, sep()));
    }
    const ticks = C.xTicks(d.from, d.to, L.x, MONTHS[en() ? 1 : 0]);
    for (const tk of ticks) {
      add("line", { x1: tk.x, x2: tk.x, y1: P.y0, y2: P.y1, stroke: "var(--chart-grid)", "stroke-width": 1 });
      add("line", { x1: tk.x, x2: tk.x, y1: P.y1, y2: P.y1 + 4, stroke: "var(--chart-axis)", "stroke-width": 1 });
      add("text", { x: tk.x, y: P.y1 + 14, fill: "var(--chart-axis)", "font-size": 10, "text-anchor": "middle" }, tk.label);
      if (tk.year) add("text", { x: tk.x, y: P.y1 + 25, fill: "var(--chart-axis)", "font-size": 10, "text-anchor": "middle" }, tk.year);
    }
    add("line", { x1: P.x1, x2: P.x1, y1: P.y0, y2: P.y1, stroke: "var(--border-strong)", "stroke-width": 1 });
    // FOMC statements on top
    for (const m of C.statementMarks(d.documents, d.from, d.to)) {
      const x = L.x(m.date);
      add("path", { d: `M${x - 4},${P.y0 - 10}L${x + 4},${P.y0 - 10}L${x},${P.y0 - 3}Z`, fill: "var(--bb-amber)" })
        .appendChild(document.createElementNS("http://www.w3.org/2000/svg", "title")).textContent =
        `${t("Comunicado do FOMC", "FOMC statement")} ${date(m.date)}: ${sgn(m.score)}`;
    }
    // bars and the rolling line
    const g = add("g", {});
    for (const b of L.bars) {
      add("rect", { x: b.x.toFixed(1), y: b.y.toFixed(1), width: b.w.toFixed(1), height: b.h.toFixed(1),
        fill: b.side === "hawk" ? "var(--feds-hawk)" : b.side === "dove" ? "var(--feds-dove)" : "var(--feds-flat)", opacity: 0.85 }, null, g);
    }
    if (L.line) add("path", { d: L.line, fill: "none", stroke: "var(--chart-line)", "stroke-width": 1.7, "stroke-linejoin": "round" });
    // the index today on the axis (the headline: rolling mean as of today, or of the period's last day)
    const tagV = d.headline.value ?? [...pts].reverse().find((p) => p.rolling != null)?.rolling ?? null;
    if (tagV != null) {
      const y = L.y(tagV);
      add("rect", { x: P.x1 + 1, y: y - 7, width: 46, height: 14, fill: "var(--chart-line)" });
      add("text", { x: P.x1 + 24, y: y + 3.5, fill: "var(--bg-panel)", "font-size": 10, "text-anchor": "middle" }, sgn(tagV, 3));
    }
    // hover
    const cross = add("line", { x1: 0, x2: 0, y1: P.y0, y2: P.y1, stroke: "var(--text-muted)", "stroke-dasharray": "2 3", visibility: "hidden" });
    const dot = add("circle", { cx: 0, cy: 0, r: 3, fill: "var(--chart-line)", visibility: "hidden" });
    const hit = add("rect", { x: P.x0, y: 0, width: P.x1 - P.x0, height: P.y1, fill: "transparent", class: "feds-hit" });
    const pick = (e: MouseEvent) => {
      const r = s.getBoundingClientRect();
      const k2 = C.nearest(L.xs, e.clientX - r.left);
      return k2 < 0 ? null : { k: k2, p: pts[L.bars[k2].i] };
    };
    hit.addEventListener("mousemove", (e) => {
      const hv = pick(e as MouseEvent);
      if (!hv) return;
      const x = L.xs[hv.k];
      cross.setAttribute("x1", String(x));
      cross.setAttribute("x2", String(x));
      cross.setAttribute("visibility", "visible");
      if (hv.p.rolling != null) {
        dot.setAttribute("cx", String(x));
        dot.setAttribute("cy", String(L.y(hv.p.rolling)));
        dot.setAttribute("visibility", "visible");
      } else dot.setAttribute("visibility", "hidden");
      const doc = byUrl.get(hv.p.url);
      fill(tip,
        el("div", {}, el("span", { class: "k" }, date(hv.p.date)), " · ", doc ? t(...doc.kind_label) : hv.p.kind, hv.p.speaker ? ` · ${hv.p.speaker}` : ""),
        doc?.title ? el("div", { class: "t" }, doc.title) : null,
        el("div", {}, el("span", { class: "k" }, t("Nota ", "Score ")), el("span", { class: hv.p.score > 0 ? "feds-hawk-t" : hv.p.score < 0 ? "feds-dove-t" : "" }, sgn(hv.p.score)),
          doc ? ` (${t("hawk", "hawk")} ${num(doc.hawk, 1)} / ${t("dove", "dove")} ${num(doc.dove, 1)})` : ""),
        el("div", {}, el("span", { class: "k" }, t(`Média ${d.window_days}d `, `${d.window_days}d mean `)), sgn(hv.p.rolling), ` · n=${hv.p.n_window ?? "—"}`),
        el("div", { class: "t" }, t("Clique para ler", "Click to read")));
      tip.hidden = false;
      const tw = tip.offsetWidth;
      tip.style.left = `${Math.max(2, Math.min(w - tw - 2, x + 12 > w - tw ? x - tw - 12 : x + 12))}px`;
      tip.style.top = `${P.y0 + 4}px`;
    });
    hit.addEventListener("mouseleave", () => { tip.hidden = true; cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); });
    hit.addEventListener("click", (e) => {
      const hv = pick(e as MouseEvent);
      const doc = hv && byUrl.get(hv.p.url);
      if (doc) openReader(doc);
    });
    plot.insertBefore(s, tip);
  }
  const ro = new ResizeObserver(() => drawChart());
  ro.observe(plot);
  v.onDispose(() => ro.disconnect());

  // ---- pages
  function showTab(tb: C.Tab) {
    cur.tab = tb;
    tabBtns.forEach((b, i) => b.classList.toggle("feds-on", C.TABS[i] === tb));
    v.subtitle(`${t(...TAB_LABEL[tb])} · ${st.range}`);
    paintTab(false);
  }

  function paintTab(keepScroll: boolean) {
    const top = keepScroll ? scroll.scrollTop : 0;
    if (cur.tab === "DOCS") paintDocs();
    else if (cur.tab === "SPEAKERS") paintSpeakers();
    else paintMethod();
    scroll.scrollTop = top;
  }

  function paintDocs() {
    const docs = C.filterDocs(d.documents, { speaker: cur.speaker, indexOnly: cur.indexOnly });
    fill(sub,
      el("b", {}, t("Documentos", "Documents")),
      el("span", {}, t(`${docs.length} de ${d.documents.length}`, `${docs.length} of ${d.documents.length}`)),
      el("button", { type: "button", class: `chip${cur.indexOnly ? " on" : ""}`, "aria-pressed": String(cur.indexOnly),
        onclick: () => { cur.indexOnly = !cur.indexOnly; remember(); paintTab(false); } }, t("Só no índice", "Index only")),
      cur.speaker ? el("button", { type: "button", class: "chip on", title: t("Tirar o filtro", "Clear the filter"),
        onclick: () => { cur.speaker = null; remember(); paintTab(false); } }, `${cur.speaker} ×`) : null,
      el("span", { class: "feds-sx" }, t("Clique numa linha para ler · 101) … <GO>", "Click a row to read it · 101) … <GO>")));
    if (d.error && !d.documents.length) {
      fill(scroll, el("div", { class: "err", role: "alert" }, el("strong", {}, t("Sem documentos", "No documents")), el("div", {}, bilingual(d.error))));
      return;
    }
    const cols: Col<Doc>[] = [
      { key: "date", label: t("Data", "Date"), width: "86px", fmt: (x, r) => el("span", {}, date(x), r.date_estimated ? el("span", { class: "feds-est", title: t("Estimada: reunião + 21 dias", "Estimated: meeting + 21 days") }, "est.") : null),
        raw: (r) => r.date, title: (r) => (r.meeting ? `${t("Reunião", "Meeting")} ${date(r.meeting)}` : undefined) },
      { key: "kind", label: t("Tipo", "Kind"), width: "92px", fmt: (_, r) => t(...r.kind_label), cls: () => "feds-kind", raw: (r) => r.kind },
      { key: "speaker", label: t("Autor", "Speaker"), width: "150px", fmt: (x) => x ?? "—", cls: () => "feds-spk", title: (r) => r.role ?? undefined },
      { key: "title", label: t("Título", "Title"), fmt: (x) => x ?? "—", cls: () => "feds-ttl", title: (r) => [r.title, r.location].filter(Boolean).join("\n") || undefined },
      { key: "score", label: t("Nota", "Score"), num: true, width: "66px", fmt: (x, r) => heatCell(x, C.docState(r)), cls: () => "feds-sctd", raw: (r) => r.score,
        title: (r) => whyText(C.docState(r), d.min_hits) ?? `${t("Nota", "Score")} ${sgn(r.score)} = (hawk − dove) / (hawk + dove)`,
        headTitle: t("−1 só dovish … +1 só hawkish; … pendente, — sem sinal", "−1 dovish only … +1 hawkish only; … pending, — no signal") },
      { key: "hawk", label: "Hawk", num: true, width: "54px", fmt: (x, r) => (r.scored ? num(x, 1) : "—"), cls: () => "feds-hawk-t", headTitle: t("Peso das expressões hawkish", "Weight of the hawkish cues") },
      { key: "dove", label: "Dove", num: true, width: "54px", fmt: (x, r) => (r.scored ? num(x, 1) : "—"), cls: () => "feds-dove-t", headTitle: t("Peso das expressões dovish", "Weight of the dovish cues") },
      { key: "hits", label: t("Expr.", "Cues"), num: true, width: "50px", fmt: (x, r) => (r.scored ? String(x ?? 0) : "—"), headTitle: t("Expressões encontradas", "Matched cues") },
      { key: "net_per_1000", label: t("Líq./1000", "Net/1000"), num: true, width: "68px", fmt: (x, r) => (r.scored && x != null ? sgn(x, 1) : "—"),
        headTitle: t("(hawk − dove) por 1.000 palavras: o tamanho da inclinação", "(hawk − dove) per 1,000 words: the size of the tilt") },
      { key: "words", label: t("Palavras", "Words"), num: true, width: "76px", fmt: (x, r) => (r.scored && x != null ? num(x, 0) : "—") },
    ];
    const tbl = table(docs, cols, { numbered: true, start: 101, fit: true, onRow: (r) => openReader(r), rowClass: (r) => (r.in_index ? "" : "feds-out") });
    fill(scroll, tbl);
    v.setExport(() => ({
      name: `feds_documents_${st.kind}_${d.from}_${d.to}`,
      header: ["date", "kind", "speaker", "role", "title", "score", "hawk", "dove", "cues", "net_per_1000", "words", "in_index", "state", "url"],
      rows: docs.map((r) => [r.date, r.kind, r.speaker, r.role ?? null, r.title, r.score, r.hawk, r.dove, r.hits, r.net_per_1000 ?? null, r.words,
        r.in_index ? 1 : 0, C.docState(r) ?? "scored", r.url]),
    }));
  }

  function paintSpeakers() {
    const rows = d.by_speaker;
    fill(sub,
      el("b", {}, t("Dirigentes", "Speakers")),
      el("span", {}, t(`${rows.length} com discursos ou depoimentos no índice`, `${rows.length} with speeches or testimony in the index`)),
      el("span", { class: "feds-sx" }, t("Clique para ver os documentos do dirigente", "Click to see the official's documents")));
    if (!rows.length) {
      fill(scroll, el("div", { class: "empty" }, d.status === "loading" ? t("Lendo os documentos…", "Reading the documents…")
        : st.kind === "statement" || st.kind === "minutes" ? t("Comunicados e atas não têm dirigente: escolha Todos, Discursos ou Depoimentos", "Statements and minutes have no speaker: pick All, Speeches or Testimony")
          : t("Nenhum discurso ou depoimento com sinal no período", "No speech or testimony with signal in the period")));
      return;
    }
    const cols: Col<Speaker>[] = [
      { key: "speaker", label: t("Dirigente", "Official"), width: "190px" },
      { key: "role", label: t("Cargo", "Role"), fmt: (x) => x ?? "—" },
      { key: "n", label: t("Docs", "Docs"), num: true, width: "56px", headTitle: t("Discursos e depoimentos no índice", "Speeches and testimony in the index") },
      { key: "mean", label: t("Média", "Mean"), num: true, width: "70px", fmt: (x) => heatCell(x), cls: () => "feds-sctd" },
      { key: "bar", label: "−1 … +1", width: "170px", fmt: (_, r) => divBar(r.mean), raw: (r) => r.mean },
      { key: "last_date", label: t("Último", "Last"), width: "92px", fmt: (x) => date(x) },
      { key: "last_score", label: t("Nota do último", "Last score"), num: true, width: "92px", fmt: (x) => heatCell(x), cls: () => "feds-sctd" },
    ];
    fill(scroll, table(rows, cols, { numbered: true, start: 101, fit: true,
      onRow: (r) => { cur.speaker = r.speaker; remember(); showTab("DOCS"); } }));
    v.setExport(() => ({ name: `feds_speakers_${d.from}_${d.to}`, header: ["speaker", "role", "n", "mean", "last_date", "last_score", "last_url"],
      rows: rows.map((r) => [r.speaker, r.role, r.n, r.mean, r.last_date, r.last_score, r.last_url]) }));
  }

  function paintMethod() {
    fill(sub, el("b", {}, t("Método", "Method")), el("span", {}, `${t("Léxico", "Lexicon")} ${d.lexicon_version}`),
      el("span", { class: "feds-sx" }, t("Modelo de dicionário transparente do PersonalBB — não é uma medida oficial do Fed", "PersonalBB's transparent dictionary model — not an official Fed measure")));
    const box = el("div", { class: "feds-method" }, el("div", { class: "skeleton" }, el("div"), el("div", { style: { width: "70%" } })));
    fill(scroll, box);
    getLexicon(v.signal).then((lx) => {
      if (v.signal.aborted || cur.tab !== "METHOD") return;
      fill(box, ...methodPage(lx, d));
      v.setExport(() => ({ name: `feds_lexicon_${lx.version}`, header: ["rule", "topic", "side", "weight", "pattern"],
        rows: lx.phrases.map((p) => [p.rule, p.topic, p.polarity, p.weight, p.pattern]) }));
    }, (e) => {
      if ((e as Error)?.name === "AbortError") return;
      fill(box, el("div", { class: "err" }, bilingual((e as Error)?.message ?? String(e))));
    });
  }

  // ---- reader
  let readerUrl: string | null = null;
  async function openReader(doc: Doc) {
    readerUrl = doc.url;
    reader.hidden = false;
    const close = () => { reader.hidden = true; readerUrl = null; };
    const bar = el("div", { class: "fa-bar scr-bar feds-rd-bar" },
      el("span", { class: "feds-rd-t" }, `${t(...doc.kind_label)} · ${date(doc.date)} — ${doc.title ?? ""}`),
      el("span", { class: "feds-rd-sp" }),
      actBtn(null, t("Fonte ↗", "Source ↗"), () => void openExternal(doc.url), { title: doc.url }),
      el("button", { type: "button", class: "feds-rd-x", title: t("Fechar (Esc)", "Close (Esc)"), "aria-label": t("Fechar", "Close"), onclick: close }, "×"));
    reader.onkeydown = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
    fill(reader, bar, el("div", { class: "feds-rd-body" }, el("div", { class: "skeleton" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } }))));
    reader.focus();
    let a: DocAnswer;
    try {
      a = await getDoc(doc.url, v.signal);
    } catch (e) {
      if ((e as Error)?.name === "AbortError" || readerUrl !== doc.url) return;
      fill(reader, bar, el("div", { class: "feds-rd-body" }, el("div", { class: "err", role: "alert" }, el("strong", {}, t("Não foi possível ler o documento", "Could not read the document")),
        el("div", {}, bilingual((e as Error)?.message ?? String(e))))));
      return;
    }
    if (readerUrl !== doc.url || v.signal.aborted) return;
    fill(reader, bar, readerBody(a, doc, d.min_hits));
  }

  // ---- polling while the background download runs
  let polls = 0;
  let polling = d.status === "loading";
  async function poll() {
    if (!polling) return;
    polls++;
    let nd: Fedsent;
    try {
      nd = await api<Fedsent>(`/api/econ/fedsent?${qs({ ...base, poll: polls })}`, { signal: v.signal, timeoutMs: 45_000 });
    } catch (e) {
      if ((e as Error)?.name !== "AbortError") prog.textContent = bilingual((e as Error)?.message ?? String(e));
      return;
    }
    const changed = nd.counts.scored !== d.counts.scored || nd.status !== d.status;
    d = nd;
    byUrl = docByUrl();
    polling = d.status === "loading" && polls < 400;
    if (changed) paintAll(true);
    else paintProgress();
  }
  async function restart() {
    try {
      d = await api<Fedsent>(`/api/econ/fedsent?${qs({ ...base, backfill: 1, poll: ++polls })}`, { signal: v.signal, timeoutMs: 45_000 });
      byUrl = docByUrl();
      polling = d.status === "loading";
      paintAll(true);
    } catch (e) {
      if ((e as Error)?.name !== "AbortError") prog.textContent = bilingual((e as Error)?.message ?? String(e));
    }
  }
  v.every(2500, poll, { when: () => polling });

  function paintAll(keepScroll: boolean) {
    paintProgress();
    paintStrip();
    paintChartHead();
    drawChart();
    if (cur.tab !== "METHOD" || !keepScroll) paintTab(keepScroll);
    v.status({ source: d.source, ingested: d.ingested_at, ...sourceBadge(d.source, d.ingested_at, SOURCE_TTL_MIN, d.stale) });
  }
  tabBtns.forEach((b, i) => b.classList.toggle("feds-on", C.TABS[i] === cur.tab));
  paintAll(false);
}

// ------------------------------------------------------------------ reader body

function readerBody(a: DocAnswer, doc: Doc, minHits: number): HTMLElement {
  const why = C.docState(doc);
  const kv = (k: string, val: string | HTMLElement | null, wide = false) => el("div", { class: wide ? "wide" : "" }, el("span", {}, k), el("span", {}, val ?? "—"));
  const meta = el("div", { class: "feds-rd-meta" },
    kv(t("Data", "Date"), date(doc.date)),
    a.meeting ? kv(t("Reunião", "Meeting"), date(a.meeting)) : null,
    kv(t("Autor", "Speaker"), a.speaker ?? doc.speaker ?? "—"),
    a.role ? kv(t("Cargo", "Role"), a.role) : null,
    kv(t("Nota", "Score"), heatCell(a.score)),
    kv("Hawk / Dove", `${num(a.hawk, 1)} / ${num(a.dove, 1)}`),
    kv(t("Expressões", "Cues"), String(a.hits)),
    kv(t("Palavras", "Words"), num(a.words, 0)),
    kv(t("Líquido / 1000 palavras", "Net / 1,000 words"), sgn(a.net_per_1000, 1)),
    kv(t("No índice", "In the index"), why === null ? t("sim", "yes") : t(`não (< ${minHits} expressões)`, `no (< ${minHits} cues)`)),
    a.location ? kv(t("Local", "Location"), a.location, true) : null);
  const topics = el("div", { class: "feds-rd-topics" }, ...Object.entries(a.topics ?? {}).map(([k, tp]) =>
    el("span", { class: "feds-rd-topic", title: `hawk ${num(tp.hawk, 1)} / dove ${num(tp.dove, 1)}` },
      el("span", {}, t(...(TOPIC_LABEL[k] ?? [k, k]))), divBar(tp.score), el("span", { class: "feds-tv" }, sgn(tp.score)))));
  const phrases = a.top_phrases.length
    ? el("div", { class: "feds-phr" }, ...a.top_phrases.map((p) => el("span", { class: p.polarity, title: sideName(p.polarity) }, p.text, el("small", {}, `${num(p.weight, 1)}${p.n > 1 ? ` · ${p.n}×` : ""}`))))
    : el("div", { class: "feds-phr" }, el("span", { class: "beco-none" }, t("Nenhuma expressão do léxico encontrada", "No lexicon cue found")));

  // text / cues switch
  const textBox = el("div", { class: "feds-text" });
  const cuesBox = el("div", { class: "feds-cues", hidden: true });
  let only = false;
  const sentEls = new Map<number, HTMLElement>();
  for (const s of a.sentences) {
    const hit = (s.matches ?? []).length > 0;
    const body = el("span", {}, ...C.segments(s.text, s.matches).map((g) => g.m
      ? el("mark", { class: `feds-mk ${g.m.polarity}${g.m.negated ? " neg" : ""}`,
        title: [`${sideName(g.m.polarity)} · ${t(...(TOPIC_LABEL[g.m.topic] ?? [g.m.topic, g.m.topic]))} · ${g.m.rule}`,
          `${t("peso", "weight")} ${num(g.m.weight, 2)}${g.m.intensity !== 1 ? ` (×${num(g.m.intensity, 1)})` : ""}${g.m.negated ? ` · ${t("negado: lado invertido", "negated: side flipped")}` : ""}`,
          g.m.kind === "pair" && g.m.subject ? `${g.m.subject} + ${g.m.cue ?? ""}` : ""].filter(Boolean).join("\n") }, g.text)
      : g.text));
    const row = el("div", { class: `feds-sent${s.h ? " h" : ""}${hit ? " hit" : ""}`, "data-i": String(s.i) },
      el("span", { class: "feds-g" }, hit ? heatCell(s.score) : null), body);
    sentEls.set(s.i, row);
    textBox.append(row);
  }
  const all = C.allMatches(a.sentences);
  const goSentence = (i: number) => {
    show("text");
    const r = sentEls.get(i);
    if (!r) return;
    r.scrollIntoView({ block: "center" });
    r.classList.add("flash");
    setTimeout(() => r.classList.remove("flash"), 1400);
  };
  const cueCols: Col<{ s: number; m: C.Match }>[] = [
    { key: "s", label: "#", num: true, width: "40px", fmt: (x) => String(x + 1) },
    { key: "text", label: t("Expressão", "Cue"), fmt: (_, r) => r.m.text, cls: () => "feds-cue-t", raw: (r) => r.m.text },
    { key: "side", label: t("Lado", "Side"), width: "70px", fmt: (_, r) => sideName(r.m.polarity), cls: (_, r) => (r.m.polarity === "hawk" ? "feds-hawk-t" : "feds-dove-t"), raw: (r) => r.m.polarity },
    { key: "topic", label: t("Tema", "Topic"), width: "110px", fmt: (_, r) => t(...(TOPIC_LABEL[r.m.topic] ?? [r.m.topic, r.m.topic])), raw: (r) => r.m.topic },
    { key: "rule", label: t("Regra", "Rule"), width: "130px", fmt: (_, r) => r.m.rule, raw: (r) => r.m.rule },
    { key: "w", label: t("Peso", "Weight"), num: true, width: "60px", fmt: (_, r) => num(r.m.weight, 2), raw: (r) => r.m.weight },
    { key: "mod", label: t("Mod.", "Mod."), width: "92px", fmt: (_, r) => [r.m.negated ? t("negado", "negated") : "", r.m.intensity !== 1 ? `×${num(r.m.intensity, 1)}` : ""].filter(Boolean).join(" ") || "—" },
  ];
  cuesBox.append(all.length ? table(all, cueCols, { fit: true, kit: false, onRow: (r) => goSentence(r.s) })
    : el("div", { class: "beco-note" }, t("Nenhuma expressão encontrada neste documento.", "No cue found in this document.")));
  const onlyBox = el("label", { class: "bb-opt" }, el("input", { type: "checkbox", class: "bb-check",
    onchange: (e: Event) => { only = (e.target as HTMLInputElement).checked; textBox.classList.toggle("only", only); } }), t("Só frases com expressões", "Only sentences with cues"));
  const segBox = el("span");
  const show = (which: "text" | "cues") => {
    textBox.hidden = which !== "text";
    cuesBox.hidden = which !== "cues";
    onlyBox.hidden = which !== "text";
    fill(segBox, seg([{ label: t("Texto", "Text"), on: which === "text", run: () => show("text") },
      { label: `${t("Expressões", "Cues")} (${all.length})`, on: which === "cues", run: () => show("cues") }]));
  };
  show("text");
  const tabs = el("div", { class: "feds-rd-tabs" }, segBox, onlyBox,
    el("span", { class: "feds-sx" }, el("mark", { class: "feds-mk hawk" }, "hawkish"), " ", el("mark", { class: "feds-mk dove" }, "dovish"), " ",
      el("mark", { class: "feds-mk hawk neg" }, t("negado", "negated"))));
  const foot = el("div", { class: "feds-rd-foot" }, `${t(...a.attribution)} · ${t("léxico", "lexicon")} ${a.lexicon_version} · ${a.source}`,
    a.stale ? ` · ${t("cópia antiga", "stale copy")}` : "");
  return el("div", { class: "feds-rd-body" }, meta, topics, phrases, tabs, textBox, cuesBox, foot);
}

// ------------------------------------------------------------------ method page

function methodPage(lx: Lexicon, d: Fedsent): HTMLElement[] {
  const T = (k: string) => t(...(lx.topics?.[k] ?? TOPIC_LABEL[k] ?? [k, k]));
  const phraseCols: Col<Lexicon["phrases"][number]>[] = [
    { key: "rule", label: t("Regra", "Rule"), width: "150px" },
    { key: "topic", label: t("Tema", "Topic"), width: "120px", fmt: (x) => T(x) },
    { key: "polarity", label: t("Lado", "Side"), width: "74px", fmt: (x) => sideName(x), cls: (x) => (x === "hawk" ? "feds-hawk-t" : "feds-dove-t") },
    { key: "weight", label: t("Peso", "Weight"), num: true, width: "60px", fmt: (x) => num(x, 1) },
    { key: "pattern", label: t("Padrão (expressão regular)", "Pattern (regular expression)"), fmt: (x) => el("span", { class: "feds-pat" }, x), cls: () => "feds-patc" },
  ];
  const subjCols: Col<Lexicon["subjects"][number]>[] = [
    { key: "topic", label: t("Tema", "Topic"), width: "120px", fmt: (x) => T(x) },
    { key: "up", label: t("Subir é", "Up reads as"), width: "90px", fmt: (x) => sideName(x), cls: (x) => (x === "hawk" ? "feds-hawk-t" : "feds-dove-t") },
    { key: "pattern", label: t("Sujeitos (expressão regular)", "Subjects (regular expression)"), fmt: (x) => el("span", { class: "feds-pat" }, x), cls: () => "feds-patc" },
  ];
  const words = (xs: string[]) => el("div", { class: "feds-words" }, ...xs.map((w) => el("span", {}, w)));
  const li = (pt: string, enText: string) => el("li", {}, t(pt, enText));
  return [
    el("div", { class: "note info" }, t(
      "O FEDS é um modelo de dicionário transparente feito para o PersonalBB: conta expressões hawkish e dovish nos textos publicados pelo Fed. Não é uma medida oficial do Federal Reserve, nem uma previsão de decisão.",
      "FEDS is a transparent dictionary model built for PersonalBB: it counts hawkish and dovish cues in the texts the Fed publishes. It is not an official Federal Reserve measure, nor a forecast of a decision.")),
    el("h3", {}, t("Como lê", "How it reads")),
    el("p", {}, en() ? lx.method?.en ?? d.method.en : lx.method?.pt ?? d.method.pt),
    el("h3", {}, t("Notas e índice", "Scores and index")),
    el("ul", {},
      li("Nota da frase e do documento = (hawk − dove) / (hawk + dove), de −1 (só dovish) a +1 (só hawkish); vazia quando nada foi encontrado.",
        "Sentence and document score = (hawk − dove) / (hawk + dove), from −1 (dovish only) to +1 (hawkish only); empty when nothing matched."),
      li("Líquido por 1.000 palavras = (hawk − dove) × 1000 / palavras: mostra o tamanho da inclinação, que a nota (uma razão) não mostra.",
        "Net per 1,000 words = (hawk − dove) × 1000 / words: the size of the tilt, which the score (a ratio) does not show."),
      li(`Entram no índice os documentos com pelo menos ${d.min_hits} expressões; o índice é a média das notas na janela de ${d.window_days} dias, todos os tipos com o mesmo peso (filtre por Tipo para ver só comunicados).`,
        `Documents with at least ${d.min_hits} cues enter the index; the index is the mean score over the ${d.window_days}-day window, every kind weighted alike (filter by Kind to see statements only).`),
      li("Documento ainda não baixado fica pendente (…); lido sem expressões suficientes fica sem sinal (—). Nenhum dos dois vira zero.",
        "A document not downloaded yet is pending (…); one read without enough cues has no signal (—). Neither becomes zero."),
      li("Variação de 3 meses = índice hoje − índice 91 dias antes, pela mesma conta.", "3-month change = index today − index 91 days earlier, same calculation.")),
    el("h3", {}, t("Limites", "Limits")),
    el("ul", {},
      li("Lê palavras, não intenção: ironia, citações de opiniões de terceiros e hipóteses (\"se a inflação subisse…\") podem ser mal lidas.",
        "It reads wording, not intent: irony, quotes of other people's views and hypotheticals (\"if inflation were to rise…\") can be misread."),
      li("Atas descrevem participantes com opiniões opostas: a nota é o saldo dessas opiniões.", "Minutes describe participants with opposite views: the score is their balance."),
      li("Votos dissidentes contam como escritos (\"preferiu elevar a meta\" pesa hawkish num comunicado que manteve os juros).",
        "Dissents count as written (\"preferred to raise the target range\" scores hawkish in a statement that held rates)."),
      li("Discursos de supervisão bancária ou pagamentos têm poucas expressões e ficam fora do índice.", "Bank-supervision or payments speeches have few cues and stay out of the index."),
      li("Uma nova versão do léxico recalcula as notas a partir dos textos guardados.", "A new lexicon version re-scores the stored texts.")),
    el("h3", {}, t("Parâmetros", "Parameters")),
    el("div", { class: "feds-kvs" },
      el("span", {}, el("b", {}, t("Versão", "Version")), lx.version),
      el("span", {}, el("b", {}, t("Direção depois do sujeito", "Direction after the subject")), t(`até ${lx.windows.after} palavras`, `up to ${lx.windows.after} words`)),
      el("span", {}, el("b", {}, t("Antes do sujeito", "Before the subject")), t(`até ${lx.windows.before} palavras`, `up to ${lx.windows.before} words`)),
      el("span", {}, el("b", {}, t("Negação", "Negation")), t(`${lx.windows.negation} palavras antes`, `${lx.windows.negation} words before`)),
      el("span", {}, el("b", {}, t("Intensificador", "Amplifier")), `×${num(lx.multipliers.amplify, 1)}`),
      el("span", {}, el("b", {}, t("Atenuador", "Softener")), `×${num(lx.multipliers.soften, 1)}`)),
    el("h3", {}, t(`Frases (${lx.phrases.length} regras)`, `Phrases (${lx.phrases.length} rules)`)),
    table(lx.phrases, phraseCols, { fit: true, kit: false }),
    el("h3", {}, t("Sujeitos × direção", "Subjects × direction")),
    table(lx.subjects, subjCols, { fit: true, kit: false }),
    el("p", {}, t("Sujeitos ignorados (falsos amigos): ", "Ignored subjects (false friends): "), el("code", {}, lx.ignored.join(" | "))),
    el("h3", {}, t("Palavras de direção", "Direction words")),
    el("p", {}, el("b", { class: "feds-hawk-t" }, t("Sobe: ", "Up: ")), el("code", {}, lx.up)),
    el("p", {}, el("b", { class: "feds-dove-t" }, t("Desce: ", "Down: ")), el("code", {}, lx.down)),
    el("h3", {}, t("Negadores", "Negators")), words(lx.negators),
    el("h3", {}, t("Intensificadores", "Amplifiers")), words(lx.amplifiers),
    el("h3", {}, t("Atenuadores", "Softeners")), words(lx.softeners),
  ];
}
