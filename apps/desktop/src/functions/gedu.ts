// GEDU (charts education) and TDEF (study definitions and default parameters): every study of studyregistry.ts in a
// list; GEDU explains what it measures and how to read it over a small live chart of the security (or of a fixed
// synthetic series), TDEF shows its definition, parameters and outputs and saves the user's own defaults
// (studydefaults.ts). "Abrir no gráfico" runs <security> CHART <study>. Text and series: gedu-core.ts. No model calls.
import { HistogramSeries, LineSeries, type Time } from "lightweight-charts";
import { register } from "../command";
import { cssVar, onThemeChange } from "../design/theme";
import { num, t } from "../format";
import type { View } from "../types";
import { el, fill, showError } from "../ui";
import { makeChart } from "./charts";
import { loadSubject } from "./chartdata";
import { tokenSeries } from "./seriespaint";
import { GUIDES, demoBars, miniLines, type Bar } from "./gedu-core";
import { volumeProfile } from "./indicators";
import { paramTail, saveDefaults, savedDefaults } from "./studydefaults";
import { STUDIES, studyById, studyCatalogue, studyParams, type StudyColor, type StudyEntry } from "./studyregistry";
import "./gedu.css";

type Screen = "GEDU" | "TDEF";
const SHOWN = 130;
/** The study colour roles on the theme's tokens (the palette of studies.ts). */
const TOKENS: Record<StudyColor, string> = {
  accent: "--series-2", blue: "--chart-ma50", up: "--up", down: "--down", grey: "--chart-axis", violet: "--series-4", magenta: "--series-8",
  teal: "--series-6", orange: "--series-1", yellow: "--series-7", pink: "--series-8", cyan: "--series-3", white: "--chart-line",
};

/** The words after the function: a study id and/or a security. */
export function geduArgs(words: string[], security?: string): { id: string; sec: string } {
  let id = "", sec = "";
  for (const raw of words) {
    const x = raw.toUpperCase();
    if (!id && studyById(x)) id = x;
    else if (!sec && /^[A-Z0-9^][A-Z0-9._^=\-:]*$/.test(x)) sec = x;
  }
  return { id: id || STUDIES[0].id, sec: sec || (security ?? "").toUpperCase() };
}

const label = (s: StudyEntry) => t(s.label, s.labelEn ?? s.label);

function toolbar(v: View, screen: Screen, id: string, sec: string) {
  const other: Screen = screen === "GEDU" ? "TDEF" : "GEDU";
  v.tool.replaceChildren(
    el("label", {}, t("Ativo ", "Security "), el("input", { class: "field sm gedu-sec", type: "text", value: sec, spellcheck: "false",
      placeholder: t("série demo", "demo series"), "aria-label": t("Ativo do mini gráfico", "Mini-chart security"),
      onchange: (e: Event) => { const x = (e.target as HTMLInputElement).value.trim().toUpperCase(); v.run(`${x} ${screen} ${id}`.trim()); } })),
    el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run(`${sec} ${other} ${id}`.trim()) },
      other === "TDEF" ? t("Definições (TDEF)", "Definitions (TDEF)") : t("Explicações (GEDU)", "Explanations (GEDU)")),
  );
}

function listOf(v: View, id: string, sec: string) {
  const items = STUDIES.map((s) => ({
    s, node: el("button", { type: "button", class: s.id === id ? "gedu-item on" : "gedu-item", "aria-current": String(s.id === id),
      onclick: () => v.retail(sec ? [s.id, sec] : [s.id]) }, el("b", {}, s.id), el("span", {}, label(s))),
  }));
  const groups = (["overlay", "osc"] as const).map((g) => ({
    head: el("h3", {}, g === "overlay" ? t("Sobre o preço", "Over the price") : t("Osciladores", "Oscillators")), rows: items.filter((x) => x.s.group === g),
  }));
  const filter = el("input", { class: "field sm", type: "search", placeholder: t("Filtrar estudos", "Filter studies"), "aria-label": t("Filtrar estudos", "Filter studies"),
    oninput: () => {
      const q = filter.value.trim().toLowerCase();
      for (const g of groups) {
        let any = false;
        for (const x of g.rows) {
          const hit = !q || `${x.s.id} ${label(x.s)} ${t(x.s.pt, x.s.en)}`.toLowerCase().includes(q);
          x.node.hidden = !hit;
          any ||= hit;
        }
        g.head.hidden = !any;
      }
    } });
  return el("nav", { class: "gedu-list", "aria-label": t("Estudos", "Studies") }, filter,
    ...groups.flatMap((g) => [g.head, ...g.rows.map((x) => x.node)]));
}

function openButton(v: View, sec: string, id: string) {
  return el("button", { type: "button", class: "btn primary", disabled: !sec,
    title: sec ? "" : t("Digite um ativo no alto para abrir o gráfico", "Type a security at the top to open the chart"),
    onclick: () => v.run([sec, "CHART", id, ...paramTail(id)].join(" ")) }, t("Abrir no gráfico", "Open in chart"));
}

/** Price and the study's lines on the last SHOWN daily bars; the study is computed over all of them. */
function miniChart(v: View, box: HTMLElement, legend: HTMLElement, s: StudyEntry, bars: Bar[]) {
  const params = studyParams(s, savedDefaults(s.id));
  const lines = miniLines(s, bars, params) ?? [];
  const from = Math.max(0, bars.length - SHOWN);
  const chart = makeChart(v, box);
  const time = (i: number) => bars[i].date.slice(0, 10) as Time;
  const idx = Array.from({ length: bars.length - from }, (_, i) => from + i);
  const price = tokenSeries(v, chart.addSeries(LineSeries, { color: cssVar("--chart-line"), lineWidth: 2, priceLineVisible: false }), "--chart-line");
  price.setData(idx.map((i) => ({ time: time(i), value: bars[i].close })));
  const keys: [string, string][] = [[t("Fechamento", "Close"), "--chart-line"]];
  const pane = s.pane === "own" ? 1 : 0;
  let first: ReturnType<typeof chart.addSeries> | null = null;
  for (const l of lines) {
    const o = l.output!;
    const token = TOKENS[o.color];
    const value = (i: number) => (l.values[i] == null ? null : (l.values[i] as number));
    const data = (color?: (i: number) => string | undefined) => idx.map((i) =>
      (value(i) == null ? { time: time(i) } : { time: time(i), value: value(i)!, ...(color ? { color: color(i) } : {}) }));
    const sign = o.colorBy ? miniSide(s, bars, params, o.colorBy) : null;
    const series = o.style === "histogram"
      ? chart.addSeries(HistogramSeries, { priceLineVisible: false, lastValueVisible: false }, pane)
      : chart.addSeries(LineSeries, { color: cssVar(token), lineWidth: o.width ?? 1, lineStyle: o.dashed ? 2 : 0,
        ...(o.style === "dots" ? { lineVisible: false, pointMarkersVisible: true, pointMarkersRadius: 2 } : {}),
        ...(o.style === "step" ? { lineType: 1 } : {}), priceLineVisible: false, lastValueVisible: false }, pane);
    // Histograms and trend-coloured lines carry a colour per point: repainted on a theme change.
    const byValue = o.style === "histogram" ? value : sign ? (i: number) => sign[i] : null;
    const paint = () => series.setData(data(byValue ? (i) => cssVar((byValue(i) ?? 0) >= 0 ? "--up" : "--down") : undefined) as never);
    paint();
    if (byValue) v.onDispose(onThemeChange(paint));
    else tokenSeries(v, series, token);
    first ??= series;
    keys.push([t(l.label[0], l.label[1]), token]);
  }
  for (const level of s.levels ?? []) first?.createPriceLine({ price: level, color: cssVar("--chart-axis"), lineStyle: 2, lineWidth: 1, axisLabelVisible: true, title: "" });
  if (pane === 1 && chart.panes().length > 1) chart.panes().forEach((p, i) => p.setStretchFactor(i === 0 ? 3 : 2));
  chart.timeScale().fitContent();
  legend.replaceChildren(...keys.map(([name, token]) => {
    const k = el("span", {}, name);
    k.style.setProperty("--gedu-key", `var(${token})`);
    return k;
  }));
}

/** The side series a line is coloured by when it is data only (Supertrend's trend, style "none"). */
function miniSide(s: StudyEntry, bars: Bar[], params: Record<string, number>, key: string): (number | null)[] | null {
  const out = s.compute?.({ high: bars.map((b) => b.high), low: bars.map((b) => b.low), close: bars.map((b) => b.close) }, params);
  return out?.[key] ?? null;
}

function profileTable(bars: Bar[], rows: number) {
  const p = volumeProfile(bars.slice(-SHOWN), rows);
  if (!p) return el("div", { class: "gedu-note" }, t("Sem volume nesta série.", "No volume in this series."));
  const max = Math.max(...p.bins.map((b) => b.vol));
  return el("div", { class: "gedu-profile" }, ...p.bins.map((b, i) => {
    const bar = el("i", { class: i === p.poc ? "poc" : b.hi > p.vaLo && b.lo < p.vaHi ? "va" : "" });
    bar.style.width = `${max ? (b.vol / max) * 100 : 0}%`;
    return el("div", {}, el("span", {}, num((b.lo + b.hi) / 2)), el("span", { class: "gedu-track" }, bar));
  }).reverse());
}

async function gedu(v: View, s: StudyEntry, sec: string, detail: HTMLElement, seqOk: () => boolean) {
  const guide = GUIDES[s.id];
  const legend = el("div", { class: "gedu-legend" });
  const box = el("div", { class: "gedu-chart" });
  const source = el("div", { class: "gedu-note" });
  fill(detail,
    el("h2", {}, `${label(s)} · ${s.id}`), el("p", { class: "gedu-lead" }, t(s.pt, s.en)),
    el("h3", {}, t("O que mede", "What it measures")), el("p", {}, guide ? t(...guide.what) : t(s.pt, s.en)),
    ...(guide ? [el("h3", {}, t("Como ler", "How to read it")), el("p", {}, t(...guide.read))] : []),
    legend, box, source,
    el("div", { class: "gedu-actions" }, openButton(v, sec, s.id)),
  );
  let bars: Bar[] = demoBars(), name = "";
  if (sec) {
    source.textContent = t(`Carregando ${sec}…`, `Loading ${sec}…`);
    try {
      const d = await loadSubject(sec, v.signal, 3);
      const got = d.bars.flatMap((b: any) => (b.close == null ? [] : [{ date: b.date, open: b.open ?? b.close, high: b.high ?? b.close,
        low: b.low ?? b.close, close: b.close, volume: b.volume }]));
      if (got.length < 2) throw new Error(t(`${sec}: sem barras suficientes`, `${sec}: not enough bars`));
      bars = got.slice(-750);
      name = `${sec} · ${d.sources.join(" + ")}`;
    } catch (e) {
      if ((e as Error)?.name === "AbortError") return;
      name = "";
      if (seqOk()) source.textContent = `${(e as Error)?.message ?? e} `;
    }
  }
  if (!seqOk() || v.signal.aborted) return;
  const demo = t("série de demonstração (sintética, não é dado de mercado)", "demo series (synthetic, not market data)");
  source.textContent = `${source.textContent && !name && sec ? source.textContent : ""}${t("Barras diárias: ", "Daily bars: ")}${name || demo}.`;
  if (s.id === "GARCH") source.textContent += t(" As bandas dependem do ajuste GARCH do worker: aparecem no gráfico.", " The bands need the worker's GARCH fit: they show on the chart.");
  if (s.id === "VAP") box.before(profileTable(bars, studyParams(s, savedDefaults(s.id)).bins));
  miniChart(v, box, legend, s, bars);
}

function tdef(v: View, s: StudyEntry, sec: string, detail: HTMLElement) {
  const c = studyCatalogue().find((x) => x.id === s.id)!;
  const now = studyParams(s, savedDefaults(s.id));
  const inputs = s.params.map((p) => ({ p, input: el("input", { class: "field sm num", type: "number", min: p.min, max: p.max, step: p.int ? 1 : "any",
    value: now[p.key], "aria-label": `${s.id} ${t(p.pt, p.en)}` }) }));
  const table = (head: string[], rows: (string | HTMLElement)[][]) => el("table", { class: "grid lined" },
    el("thead", {}, el("tr", {}, ...head.map((h) => el("th", {}, h)))),
    el("tbody", {}, ...rows.map((r) => el("tr", {}, ...r.map((x) => el("td", {}, x))))));
  const changed = Object.keys(savedDefaults(s.id)).length > 0;
  fill(detail,
    el("h2", {}, `${label(s)} · ${s.id}`), el("p", { class: "gedu-lead" }, t(s.pt, s.en)),
    el("h3", {}, t("Definição seguida", "Definition followed")), el("p", { lang: "en" }, c.ref),
    el("h3", {}, t("Diferença para o ALGO (LEAN)", "How ALGO (LEAN) differs")),
    el("p", { lang: "en" }, c.algo ?? t("O ALGO não tem indicador de mesmo nome.", "ALGO has no indicator of that name.")),
    el("p", { class: "gedu-note" }, [
      c.py ? t(`No worker: techind.${c.py}.`, `In the worker: techind.${c.py}.`) : "",
      c.warmup == null ? "" : t(`Aquecimento: ${c.warmup} barras com os parâmetros de fábrica.`, `Warm-up: ${c.warmup} bars at the factory parameters.`),
      c.needs_volume ? t("Precisa de volume.", "Needs volume.") : "",
    ].filter(Boolean).join(" ")),
    el("h3", {}, t("Parâmetros", "Parameters")),
    s.params.length ? table([t("Parâmetro", "Parameter"), t("Seu padrão", "Your default"), t("Fábrica", "Factory"), t("Limites", "Bounds")],
      inputs.map(({ p, input }) => [t(p.pt, p.en), input, num(p.def, p.int ? 0 : 3), `${num(p.min, p.int ? 0 : 3)} – ${num(p.max, p.int ? 0 : 3)}`]))
      : el("p", {}, t("Sem parâmetros.", "No parameters.")),
    ...(s.params.length ? [el("div", { class: "gedu-actions" },
      el("button", { type: "button", class: "btn sm", onclick: () => {
        saveDefaults(s.id, Object.fromEntries(inputs.map(({ p, input }) => [p.key, input.value === "" ? p.def : Number(input.value)])));
        v.retail(sec ? [s.id, sec] : [s.id]);
      } }, t("Salvar como meu padrão", "Save as my default")),
      el("button", { type: "button", class: "btn sm ghost", disabled: !changed, onclick: () => { saveDefaults(s.id, null); v.retail(sec ? [s.id, sec] : [s.id]); } },
        t("Restaurar fábrica", "Restore factory")),
      el("span", { class: "gedu-note" }, t("Vale para os gráficos abertos por GEDU, TDEF e pelos atalhos intradiários (IPTS, ITAS…), neste computador.",
        "Applies to the charts opened by GEDU, TDEF and the intraday shortcuts (IPTS, ITAS…), on this computer.")))] : []),
    el("h3", {}, t("Saídas", "Outputs")),
    s.outputs.length ? table([t("Linha", "Line"), t("Desenho", "Drawing")], s.outputs.map((o) => [t(o.pt, o.en), o.style === "none" ? t("só dados", "data only") : o.style]))
      : el("p", {}, t("Desenho próprio sobre o preço.", "Drawn its own way over the price.")),
    ...(s.levels?.length ? [el("p", { class: "gedu-note" }, t(`Níveis de referência: ${s.levels.join(", ")}.`, `Reference levels: ${s.levels.join(", ")}.`))] : []),
    el("div", { class: "gedu-actions" }, openButton(v, sec, s.id)),
  );
}

function screen(name: Screen) {
  const seqs = new WeakMap<View, number>();
  return async (v: View) => {
    const { id, sec } = geduArgs(v.ctx.tails, v.ctx.security);
    const s = studyById(id)!;
    const seq = (seqs.get(v) ?? 0) + 1;
    seqs.set(v, seq);
    toolbar(v, name, id, sec);
    v.subtitle(`${label(s)}${sec ? ` · ${sec}` : ""}`);
    const detail = el("article", { class: "gedu-detail" });
    const list = listOf(v, id, sec);
    fill(v.body, el("div", { class: "gedu" }, list, detail));
    list.querySelector<HTMLElement>(".gedu-item.on")?.scrollIntoView?.({ block: "nearest" });
    v.setExport(() => ({
      name: `studies`,
      header: ["ID", t("Nome", "Name"), t("Descrição", "Description"), t("Definição", "Definition"), t("Parâmetros", "Parameters")],
      rows: studyCatalogue().map((c) => [c.id, t(c.label, c.label_en), t(c.pt, c.en), c.ref, c.params.map((p) => `${p.key}=${p.default}`).join("; ")]),
    }));
    try {
      if (name === "GEDU") await gedu(v, s, sec, detail, () => seqs.get(v) === seq);
      else tdef(v, s, sec, detail);
      v.status({ source: t("registro de estudos do app", "the app's study registry") });
    } catch (e) {
      if (seqs.get(v) === seq) showError(v, e);
    }
  };
}

register({
  name: "GEDU",
  title: ["Educação em gráficos", "Charts education"],
  needsSecurity: false,
  tails: ["RSI", "MACD", "STOCH", "BB", "ICHI", "PSAR", "WILLR", "ADX", "ATR", "OBV", "VWAP", "PETR4", "SPY.US"],
  usage: "[<TICKER>] GEDU [ESTUDO]",
  examples: ["GEDU", "GEDU RSI", "PETR4 GEDU ICHI"],
  help: [
    "Formação em análise gráfica: cada estudo do CHART com o que mede, como ler, um mini gráfico do seu ativo (ou de uma série de demonstração sintética, identificada) e o botão Abrir no gráfico. TDEF mostra a definição e os parâmetros do mesmo estudo.",
    "Charts education: every CHART study with what it measures, how to read it, a mini chart of your security (or of a labelled synthetic demo series) and an Open in chart button. TDEF shows the same study's definition and parameters.",
  ],
  render: screen("GEDU"),
});

register({
  name: "TDEF",
  title: ["Definições dos estudos", "Study definitions and defaults"],
  needsSecurity: false,
  tails: ["RSI", "MACD", "STOCH", "BB", "ICHI", "PSAR", "WILLR", "ADX", "ATR", "OBV", "KC"],
  usage: "[<TICKER>] TDEF [ESTUDO]",
  examples: ["TDEF", "TDEF MACD", "PETR4 TDEF RSI"],
  help: [
    "Definição de cada estudo do CHART (a fórmula e convenções seguidas, a diferença para o indicador do ALGO, parâmetros, saídas e níveis) e os seus parâmetros padrão: salve os seus e eles entram nos gráficos abertos por GEDU, TDEF e pelos atalhos intradiários.",
    "The definition of every CHART study (the formula and conventions followed, how ALGO's indicator differs, parameters, outputs and levels) and your default parameters: save yours and they are applied to the charts opened by GEDU, TDEF and the intraday shortcuts.",
  ],
  render: screen("TDEF"),
});
