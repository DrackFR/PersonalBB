// FXFIX (worker: fxfix.py + fxintraday.py): central-bank FX fixings side by side, one pair across sources, a dollar
// index (BDXY), every fixing of a pair on a date (FIXI) and half-hourly fixings computed from one-minute bars (BFIX).
// FXFIX NDF opens XNDF (fxderiv.ts).
import "./altdata.css";
import "./agri.css";
import "./fxfix.css";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sparkline, table, tableExport, type Col } from "../ui";
import { card, chip, gap, kpi, lineChart, note, PALETTE, signedNum, signedPct, type Block } from "./altdata";
import { BASKETS, parseFix, pipOf, rateDigits, type Basket, type FixTab, type FixTails } from "./fxfix-core";

const TABS: [FixTab, string, string][] = [["MATRIX", "Fixings", "Fixings"], ["PAIR", "Par", "Pair"], ["FIXI", "Portal do par", "Pair portal"],
  ["BFIX", "Intradiários", "Intraday"], ["INDEX", "Índice do dólar", "Dollar index"]];
const rate = (v: number | null | undefined) => (v == null ? "—" : num(v, rateDigits(v)));

interface Screen { body: (Node | null)[]; blocks: Block[]; rows: any[]; cols: Col<any>[]; name: string; event?: string; source?: string }

const sourceLinks = (sources: any[]) => el("div", { class: "alt-src" }, `${t("Fontes", "Sources")}:`, ...sources.map((s: any) =>
  el("a", { href: s.page, target: "_blank", rel: "noopener noreferrer", title: `${s.time} · base ${s.base}` }, s.name)));
const flags = (d: any) => [d.fixture ? el("span", { class: "badge fixture" }, "FIXTURE") : null, ...(d.errors ?? []).map((e: string) => note(e, "alt-err"))];

/** Pair box and date picker shared by the FIXI and intraday tabs; empty date = latest. */
function pairAndDate(v: View, head: string, pair: string, day: string | null) {
  const input = el("input", { class: "fxx-in", value: pair, size: 8, maxLength: 7, "aria-label": t("Par", "Pair") }) as HTMLInputElement;
  const when = el("input", { class: "fxx-in", type: "date", value: day ?? "", "aria-label": t("Data", "Date") }) as HTMLInputElement;
  const go = () => {
    const p = input.value.toUpperCase().replace("/", "").trim();
    if (/^[A-Z]{6}$/.test(p)) v.run(`${head} ${p}${when.value ? ` ${when.value}` : ""}`);
    else input.classList.add("bad");
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
  when.addEventListener("change", go);
  v.tool.append(gap(), input, when, chip("↵", false, go));
}

async function matrix(v: View, quote: string): Promise<Screen> {
  const d = await api(`/api/fxfix?${qs({ quote })}`, { signal: v.signal, timeoutMs: 240_000 });
  const views: [string, string][] = [["USD", t("Padrão de mercado", "Market convention")], ["BRL", "× BRL"], ["EM", t("Emergentes", "Emerging")]];
  v.tool.append(gap(), ...views.map(([q, label]) => chip(label, q === quote, () => v.retail(q === "USD" ? [] : [q]))));
  const rows = d.rows.map((r: any) => ({ ...r, ...Object.fromEntries(Object.entries(r.cells as Record<string, any>).map(([s, c]) => [s, c.value])) }));
  const cols: Col<any>[] = [
    { key: "pair", label: t("Par", "Pair") },
    { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
    ...d.sources.map((s: any) => ({ key: s.id, label: s.name.replace("Federal Reserve ", "Fed ").replace("Narodowy Bank Polski", "NBP").replace("Sveriges ", ""),
      num: true, headTitle: `${s.name} · ${s.time}`, fmt: (x: number | null, r: any) => {
        const c = r.cells[s.id];
        if (!c) return "—";
        const old = c.date !== r.date;
        return el("span", { class: "agx-cell" }, rate(x), el("span", { class: `agx-sub ${old ? "agx-old" : ""}` },
          old ? date(c.date) : c.gap_bp == null ? "" : `${signedNum(c.gap_bp, 0)} bp`));
      } })),
    { key: "range_bp", label: t("Amplitude (bp)", "Range (bp)"), num: true, cls: () => "agx-calc", fmt: (x) => (x == null ? "—" : num(x, 0)) },
  ];
  return {
    body: [
      card(t("Fixings oficiais por banco central (clique num par para o histórico)", "Official fixings by central bank (click a pair for the history)"),
        el("div", { class: "agx-scroll" }, table(rows, cols, { onRow: (r: any) => v.retail([r.pair]) }))),
      note(t("Cada banco fixa num horário diferente: a diferença em bp contra a mediana da mesma data é em boa parte o mercado se movendo. Data em destaque = fonte ainda sem o dia de referência.",
        "Each bank fixes at a different hour: the gap in bp to the median of the same date is mostly the market moving. A highlighted date = the source has not published the reference day.")),
      sourceLinks(d.sources), ...flags(d),
    ],
    blocks: [], rows, cols, name: `fxfix_${quote}`, event: d.rows[0]?.date,
  };
}

async function pairTab(v: View, pair: string, days: number): Promise<Screen> {
  const d = await api(`/api/fxfix/pair?${qs({ pair, days })}`, { signal: v.signal, timeoutMs: 240_000 });
  v.tool.append(gap(), ...[30, 90, 180, 365].map((n) => chip(`${n}D`, n === days, () => v.retail([d.pair, `${n}D`]))));
  const name = new Map<string, string>(d.sources.map((s: any) => [s.id, s.name]));
  const dates = d.rows.map((r: any) => r.date);
  const level = lineChart(v, 220, [{ name: `${d.pair} (${t("mediana das fontes", "median of the sources")})`, color: PALETTE[0], dates,
    values: d.rows.map((r: any) => r.median) }], (x) => rate(x));
  const gaps = lineChart(v, 200, d.sources.slice(0, PALETTE.length).map((s: any, i: number) => ({ name: s.name, color: PALETTE[i], dates, width: 1,
    values: d.rows.map((r: any) => (r.values[s.id] == null || !r.median ? null : (r.values[s.id] / r.median - 1) * 1e4)) })), (x) => `${num(x, 0)} bp`);
  const summaryCols: Col<any>[] = [
    { key: "source", label: t("Fonte", "Source"), fmt: (x) => name.get(x) ?? x },
    { key: "last", label: t("Último", "Latest"), num: true, fmt: (x) => rate(x) },
    { key: "last_date", label: t("Data", "Date"), fmt: (x) => date(x) },
    { key: "n", label: "n", num: true },
    { key: "mean_bp", label: t("Desvio médio (bp)", "Mean gap (bp)"), num: true, heat: true, fmt: (x) => signedNum(x, 1) },
    { key: "mean_abs_bp", label: t("Desvio absoluto médio", "Mean absolute gap"), num: true, fmt: (x) => (x == null ? "—" : num(x, 1)) },
    { key: "max_abs_bp", label: t("Máximo (bp)", "Largest (bp)"), num: true, fmt: (x) => (x == null ? "—" : num(x, 0)) },
  ];
  const rows = d.rows.slice().reverse().map((r: any) => ({ date: r.date, median: r.median, ...r.values }));
  const cols: Col<any>[] = [{ key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
    ...d.sources.map((s: any) => ({ key: s.id, label: s.name, num: true, fmt: (x: number | null) => rate(x) }))];
  return {
    body: [
      card(`${d.pair} · ${days} ${t("dias", "days")}`, level.wrap),
      card(t("Diferença de cada fonte à mediana (bp, calculada)", "Each source's gap to the median (bp, computed)"), gaps.wrap),
      card(t("Resumo por fonte", "By source"), table(d.sources.length ? d.summary : [], summaryCols, { fit: true })),
      card(t("Por dia", "By day"), el("div", { class: "agx-scroll" }, table(rows.slice(0, 60), cols, { kit: false }))),
      ...d.notes.map((e: string) => note(e)), sourceLinks(d.sources), ...flags(d),
    ],
    blocks: [level, gaps], rows, cols, name: `fxfix_${d.pair}`, event: rows[0]?.date,
  };
}

/** FIXI: the fixings portal of one pair on one date, official publishers beside the computed times. */
async function fixiTab(v: View, pair: string, day: string | null): Promise<Screen> {
  pairAndDate(v, "FIXI", pair, day);
  const d = await api(`/api/fxfix/fixi?${qs({ pair, date: day ?? undefined })}`, { signal: v.signal, timeoutMs: 240_000 });
  const official = d.official.slice().sort((a: any, b: any) => (a.source < b.source ? -1 : 1));
  const cols: Col<any>[] = [
    { key: "name", label: t("Fonte", "Source"), fmt: (x, r) => el("a", { href: r.page, target: "_blank", rel: "noopener noreferrer" }, x) },
    { key: "time", label: t("Hora do fixing", "Fixing time") },
    { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
    { key: "value", label: d.pair, num: true, fmt: (x) => rate(x) },
    { key: "gap_bp", label: t("vs. mediana (bp)", "vs median (bp)"), num: true, heat: true, cls: () => "agx-calc", fmt: (x) => signedNum(x, 1) },
  ];
  const comp: Col<any>[] = [
    { key: "label", label: t("Horário (calculado)", "Time (computed)"), fmt: (x) => t(x[0], x[1]) },
    { key: "utc", label: "UTC" },
    { key: "value", label: d.pair, num: true, cls: () => "agx-calc", fmt: (x) => rate(x) },
    { key: "official", label: t("Oficial no mesmo horário", "Official at that time"), num: true, fmt: (x) => (x ? rate(x.value) : "—") },
    { key: "official", label: t("Diferença (bp)", "Difference (bp)"), num: true, cls: () => "agx-calc", fmt: (x) => (x?.diff_bp == null ? "—" : signedNum(x.diff_bp, 1)) },
  ];
  return {
    body: [
      card(t("Fixings oficiais", "Official fixings"), el("div", { class: "agx-scroll" }, table(official, cols, { fit: true }))),
      d.median == null ? null : note(`${t("Mediana", "Median")} ${date(d.median_date)}: ${rate(d.median)}`),
      card(t("Fixings calculados no horário dos benchmarks (barras de 1 minuto)", "Fixings computed at the benchmark times (one-minute bars)"),
        el("div", { class: "agx-scroll" }, table(d.computed, comp, { fit: true }))),
      note(t("Os calculados imitam a janela de um benchmark com preço indicativo do Yahoo; não são o WM/Refinitiv nem o BFIX.",
        "The computed values copy a benchmark's window on Yahoo's indicative price; they are not WM/Refinitiv or BFIX.")),
      sourceLinks(official.map((r: any) => ({ ...r, id: r.source }))), ...flags(d),
    ],
    blocks: [], rows: official, cols, name: `fixi_${d.pair}_${d.date}`, event: d.date, source: t("Bancos centrais", "Central banks"),
  };
}

/** BFIX: half-hourly fixings of one UTC day, with the forward fixings of the chosen half hour. */
async function bfixTab(v: View, pair: string, day: string | null, at: string | null): Promise<Screen> {
  pairAndDate(v, "BFIX", pair, day);
  const d = await api(`/api/fxfix/intraday?${qs({ pair, date: day ?? undefined })}`, { signal: v.signal, timeoutMs: 120_000 });
  const chosen = at ?? d.half_hours[d.half_hours.length - 1]?.utc.replace(":", "") ?? null;
  const fwdBox = el("div", {});
  const cols: Col<any>[] = [
    { key: "utc", label: "UTC" },
    { key: "london", label: t("Londres", "London") },
    { key: "ny", label: "Nova York" },
    { key: "value", label: d.pair, num: true, cls: () => "agx-calc", fmt: (x) => rate(x) },
    { key: "n", label: t("barras", "bars"), num: true },
  ];
  const rows = d.half_hours.slice().reverse();
  const named: Col<any>[] = [
    { key: "label", label: t("Fixing", "Fixing"), fmt: (x) => t(x[0], x[1]) },
    { key: "utc", label: "UTC" },
    { key: "value", label: d.pair, num: true, cls: () => "agx-calc", fmt: (x) => rate(x) },
    { key: "official", label: t("Oficial (bp de diferença)", "Official (bp apart)"), num: true,
      fmt: (x) => (x ? `${rate(x.value)} (${signedNum(x.diff_bp, 1)} bp)` : "—") },
  ];
  const spark = d.half_hours.length > 2 ? sparkline(d.half_hours.map((x: any) => x.value), 640, 60) : null;
  if (chosen) {
    fwdBox.append(note(t("calculando o termo…", "computing forwards…")));
    void api(`/api/fxfix/intraday/forwards?${qs({ pair, date: d.date, at: chosen })}`, { signal: v.signal, timeoutMs: 240_000 }).then((f: any) => {
      const fc: Col<any>[] = [
        { key: "tenor", label: t("Prazo", "Tenor") },
        { key: "points", label: t("Pontos (pips)", "Points (pips)"), num: true, cls: () => "agx-calc", fmt: (x) => signedNum(x / pipOf(f.spot), 2) },
        { key: "outright", label: "Outright", num: true, cls: () => "agx-calc", fmt: (x) => rate(x) },
        { key: "kind", label: t("Origem", "From") },
      ];
      fill(fwdBox, table(f.rows, fc, { fit: true }),
        note(`${t("spot", "spot")} ${rate(f.spot)} ${f.utc} UTC · ${f.sources.join(" + ") || "—"}`));
    }).catch((e: Error) => { if (!v.signal.aborted) fill(fwdBox, note(e.message, "alt-err")); });
  }
  return {
    body: [
      card(`${d.pair} · ${date(d.date)} · ${t("a cada 30 min", "every 30 min")} (${d.interval})`, spark ? el("div", { class: "fxx-spark" }, spark) : null,
        el("div", { class: "fxx-scroll" }, table(rows, cols, { fit: true, onRow: (r: any) => v.retail([d.pair, d.date, r.utc.replace(":", "")]) }))),
      card(t("Horários de referência", "Reference times"), table(d.named, named, { fit: true })),
      card(`${t("Fixing a termo", "Forward fixing")}${chosen ? ` · ${chosen.slice(0, 2)}:${chosen.slice(2)} UTC` : ""}`, fwdBox),
      note(t("Média simples das barras que fecham até 2,5 min antes ou depois do horário (calculada aqui com preço indicativo do Yahoo). Imita a janela do BFIX; não é o BFIX. Clique num horário para o termo dele.",
        "Plain average of the bars closing within 2.5 minutes of the time (computed here on Yahoo's indicative price). It copies the BFIX window; it is not BFIX. Click a time for its forwards.")),
      ...flags(d),
    ],
    blocks: [], rows, cols, name: `bfix_${d.pair}_${d.date}`, event: d.date, source: "Yahoo Finance",
  };
}

const BASKET_NAMES = (b: Basket) => ({ BBG: t("Pesos BBDXY", "BBDXY weights"), BROAD: t("Amplo (Fed)", "Broad (Fed)"), G6: "G6 (DXY)", EQUAL: t("G10 iguais", "G10 equal") }[b]);

async function indexTab(v: View, basket: Basket, years: number): Promise<Screen> {
  const d = await api(`/api/fxfix/index?${qs({ basket, years })}`, { signal: v.signal, timeoutMs: 240_000 });
  const go = (b: string, y: number) => v.retail(["INDEX", b, `${y}Y`]);
  v.tool.append(gap(), ...BASKETS.map((b) => chip(BASKET_NAMES(b), b === basket, () => go(b, years))),
    gap(), ...[1, 5, 10, 20].map((y) => chip(`${y}Y`, y === years, () => go(basket, y))));
  const fed = d.fed ? new Map<string, number>(d.fed.series) : null;
  const market = d.market ? new Map<string, number>(d.market.series) : null;
  const dates = d.series.map((p: any) => p[0]);
  const chart = lineChart(v, 260, [
    { name: t("Índice calculado (base 100)", "Computed index (base 100)"), color: PALETTE[0], dates, values: d.series.map((p: any) => p[1]) },
    ...(fed ? [{ name: "Fed DTWEXBGS (rebase)", color: PALETTE[2], dates, values: dates.map((x: string) => fed.get(x) ?? null), dashed: true }] : []),
    ...(market ? [{ name: `${d.market.name} (rebase)`, color: PALETTE[2], dates, values: dates.map((x: string) => market.get(x) ?? null), dashed: true }] : []),
  ], (x) => num(x, 1));
  const periods: [string, string][] = [["1w", t("1 semana", "1 week")], ["1m", t("1 mês", "1 month")], ["3m", t("3 meses", "3 months")], ["ytd", t("No ano", "Year to date")], ["1y", t("1 ano", "1 year")]];
  const side = d.fed ?? d.market;
  const weightCols: Col<any>[] = [{ key: "ccy", label: t("Moeda", "Currency") },
    { key: "weight", label: t("Peso", "Weight"), num: true, fmt: (x) => pct(x, 2) },
    { key: "quoted", label: t("Cotada na data", "Quoted on the date"), fmt: (x) => (x ? "✓" : t("não (fora)", "no (left out)")) }];
  const rows = d.series.slice().reverse().map((p: any) => ({ date: p[0], level: p[1] }));
  const method = basket === "BBG"
    ? t("Pesos publicados do índice BBDXY (rebalanceados em julho; antes de jul/2025 valem os de 2025), sobre fechamentos diários do Yahoo, encadeados. É uma aproximação do BBDXY, não o índice da Bloomberg (que fixa às 17h de NY). Tracejado: DXY oficial da ICE.",
      "Published BBDXY weights (rebalanced each July; before July 2025 the 2025 set is used) on Yahoo daily closes, chain linked. An approximation of BBDXY, not Bloomberg's index (which fixes at 17:00 New York). Dashed: ICE's DXY.")
    : t("Índice calculado aqui com as taxas de referência do BCE; não é o BBDXY nem o DXY oficial da ICE.", "Index computed in-house from ECB reference rates; it is neither BBDXY nor ICE's official DXY.");
  return {
    body: [
      el("div", { class: "kpis sm alt-kpis" },
        kpi(`${t("Índice do dólar", "Dollar index")} · ${date(d.date)}`, num(d.value, 2), `${BASKET_NAMES(basket)} · ${t("cobertura", "coverage")} ${pct(d.coverage, 0)}`, "agx-calc"),
        ...periods.map(([k, label]) => kpi(label, signedPct(d.changes[k], 2), side ? `${d.fed ? "Fed" : "DXY"} ${signedPct(side.changes[k], 2)}` : undefined, signClass(d.changes[k])))),
      card(t("Para cima = dólar mais forte", "Up = stronger dollar"), chart.wrap),
      card(t("Pesos atuais", "Current weights"), table(d.weights, weightCols, { fit: true })),
      note(method),
      d.weights_source ? el("div", { class: "alt-src" }, el("a", { href: d.weights_source.url, target: "_blank", rel: "noopener noreferrer" }, d.weights_source.source)) : null,
      ...flags(d),
    ],
    blocks: [chart], rows, cols: [{ key: "date", label: t("Data", "Date") }, { key: "level", label: basket, num: true }], name: `dollar_index_${basket}`, event: d.date,
    source: basket === "BBG" ? "Yahoo Finance" : t("BCE", "ECB"),
  };
}

function run(v: View, p: FixTails): Promise<Screen> {
  const pair = p.pair ?? (p.tab === "BFIX" || p.tab === "FIXI" ? "EURUSD" : "USDBRL");
  if (p.tab === "PAIR") return pairTab(v, pair, p.days);
  if (p.tab === "FIXI") return fixiTab(v, pair, p.date);
  if (p.tab === "BFIX") return bfixTab(v, pair, p.date, p.at);
  if (p.tab === "INDEX") return indexTab(v, p.basket ?? "BBG", p.years);
  return matrix(v, p.quote);
}

async function screen(v: View, forced: FixTab | null) {
  const p = parseFix(v.ctx.tails, forced);
  if (p.tab === "NDF") { v.run("XNDF"); return; }
  const pair = p.pair ?? "USDBRL";
  const go = (k: FixTab) => {
    const tails = k === "MATRIX" ? [] : k === "PAIR" ? [pair] : k === "INDEX" ? ["INDEX"] : [k, p.pair ?? "EURUSD"];
    if (forced) v.run(`FXFIX ${tails.join(" ")}`);
    else v.retail(tails);
  };
  loading(v, p.tab === "BFIX" ? "Yahoo Finance" : t("bancos centrais", "central banks"));
  v.tool.replaceChildren(...TABS.map(([k, pt, en]) => chip(t(pt, en), k === p.tab, () => go(k))));
  try {
    const got = await run(v, p);
    fill(v.body, el("div", { class: "alt-root" }, ...got.body));
    for (const b of got.blocks) b.draw();
    v.setExport(() => tableExport(got.name, got.rows, got.cols));
    v.status({ source: got.source ?? t("Bancos centrais", "Central banks"), event: got.event });
  } catch (e) {
    showError(v, e);
  }
}

register({
  name: "FXFIX",
  title: ["Fixings de câmbio", "FX fixings"],
  usage: "FXFIX [BRL|EM] | FXFIX USDBRL [90D] | FXFIX INDEX [BBG|BROAD|G6|EQUAL] [5Y]",
  tails: ["BRL", "EM", "USDBRL", "EURUSD", "USDJPY", "INDEX", "BBG", "BROAD", "G6", "EQUAL", "30D", "90D", "365D", "1Y", "5Y", "10Y", "FIXI", "BFIX"],
  examples: ["FXFIX", "FXFIX BRL", "FXFIX EM", "FXFIX USDBRL 180D"],
  help: [
    "Fixings oficiais de câmbio lado a lado: PTAX, BCE, Fed H.10, Banco da Inglaterra, Canadá, Noruega, Suécia, Polônia e, na visão de emergentes, China (CFETS), Turquia, Israel, Tchéquia, Romênia, Malásia, Argentina, Colômbia e Chile, com a diferença em bp à mediana da mesma data; histórico de um par por fonte.",
    "Official FX fixings side by side: PTAX, ECB, Fed H.10, Bank of England, Canada, Norway, Sweden, Poland and, in the emerging view, China (CFETS), Turkey, Israel, Czechia, Romania, Malaysia, Argentina, Colombia and Chile, with the gap in bp to the median of the same date; one pair's history by source.",
  ],
  render: (v) => screen(v, null),
});

register({
  name: "FIXI",
  title: ["Portal de fixings de um par", "Fixings portal of a pair"],
  usage: "FIXI [EURUSD] [AAAA-MM-DD]",
  tails: ["EURUSD", "USDBRL", "USDJPY", "GBPUSD", "USDCNY"],
  examples: ["FIXI", "FIXI USDBRL", "FIXI EURUSD 2026-12-10"],
  help: [
    "Todos os fixings de um par numa data: os oficiais de cada banco central, com hora e diferença à mediana, e os calculados nos horários dos benchmarks (Tóquio 9:55, BCE 14:15, Londres 16h, NY 10h, 12h e 17h).",
    "Every fixing of a pair on a date: each central bank's official one, with its hour and gap to the median, and those computed at the benchmark times (Tokyo 9:55, ECB 14:15, London 16:00, New York 10:00, noon and 17:00).",
  ],
  render: (v) => screen(v, "FIXI"),
});

register({
  name: "BFIX",
  title: ["Fixings intradiários (calculados)", "Intraday fixings (computed)"],
  usage: "BFIX [EURUSD] [AAAA-MM-DD] [HHMM]",
  tails: ["EURUSD", "USDJPY", "GBPUSD", "USDBRL", "USDMXN"],
  examples: ["BFIX", "BFIX USDJPY", "BFIX EURUSD 2026-12-10 1600"],
  help: [
    "Fixings a cada 30 minutos calculados com barras de 1 minuto (janela de 5 minutos, como a do BFIX), nos últimos ~28 dias (barras de 5 minutos até ~58), com o fixing a termo (spot do horário mais os pontos de paridade ou de NDF). Calculado aqui com preço indicativo, não é o BFIX da Bloomberg.",
    "Half-hourly fixings computed from one-minute bars (5-minute window, as BFIX uses), for the last ~28 days (five-minute bars up to ~58), with forward fixings (the time's spot plus parity or NDF points). Computed here on an indicative price; not Bloomberg's BFIX.",
  ],
  render: (v) => screen(v, "BFIX"),
});

register({
  name: "BDXY",
  title: ["Índice do dólar (calculado)", "Dollar index (computed)"],
  usage: "BDXY [BBG|BROAD|G6|EQUAL] [5Y]",
  tails: ["BBG", "BROAD", "G6", "EQUAL", "1Y", "5Y", "10Y", "20Y"],
  examples: ["BDXY", "BDXY G6 10Y", "BDXY BROAD"],
  help: [
    "Índice do dólar calculado aqui: por padrão com os pesos publicados do BBDXY (aproximação, ao lado do DXY oficial da ICE); também a cesta ampla com os pesos do Fed, G6 na fórmula do DXY e G10 de pesos iguais. Não é o índice da Bloomberg.",
    "Dollar index computed here: by default with the published BBDXY weights (an approximation, drawn beside ICE's DXY); also the broad basket with the Fed's weights, G6 with the DXY formula and equal-weight G10. Not Bloomberg's index.",
  ],
  render: (v) => screen(v, "INDEX"),
});
