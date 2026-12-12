// FXFIX (worker: fxfix.py): central-bank FX fixings side by side, one pair across sources, a dollar index computed from
// ECB rates (BDXY opens it) and the NDF / cross-currency basis trades DTCC publishes (XNDF opens it).
import "./altdata.css";
import "./agri.css";
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { card, chip, gap, kpi, lineChart, note, PALETTE, signedNum, signedPct, type Block } from "./altdata";
import { BASKETS, parseFxfix, rateDigits, type FxTab } from "./agri-core";

const TABS: [FxTab, string, string][] = [["MATRIX", "Fixings", "Fixings"], ["PAIR", "Par", "Pair"], ["INDEX", "Índice do dólar", "Dollar index"],
  ["NDF", "NDF e base", "NDF and basis"]];
const rate = (v: number | null | undefined) => (v == null ? "—" : num(v, rateDigits(v)));

interface Screen { body: (Node | null)[]; blocks: Block[]; rows: any[]; cols: Col<any>[]; name: string; event?: string }

const sourceLinks = (sources: any[]) => el("div", { class: "alt-src" }, `${t("Fontes", "Sources")}:`, ...sources.map((s: any) =>
  el("a", { href: s.page, target: "_blank", rel: "noopener noreferrer", title: `${s.time} · base ${s.base}` }, s.name)));

async function matrix(v: View, quote: string): Promise<Screen> {
  const d = await api(`/api/fxfix?${qs({ quote })}`, { signal: v.signal, timeoutMs: 180_000 });
  v.tool.append(gap(), ...["USD", "BRL"].map((q) => chip(q === "USD" ? t("Padrão de mercado", "Market convention") : "× BRL", q === quote, () => v.retail(q === "USD" ? [] : ["BRL"]))));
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
      sourceLinks(d.sources), d.fixture ? el("span", { class: "badge fixture" }, "FIXTURE") : null, ...d.errors.map((e: string) => note(e, "alt-err")),
    ],
    blocks: [], rows, cols, name: `fxfix_${quote}`, event: d.rows[0]?.date,
  };
}

async function pairTab(v: View, pair: string, days: number): Promise<Screen> {
  const d = await api(`/api/fxfix/pair?${qs({ pair, days })}`, { signal: v.signal, timeoutMs: 180_000 });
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
      ...d.notes.map((e: string) => note(e)), sourceLinks(d.sources), d.fixture ? el("span", { class: "badge fixture" }, "FIXTURE") : null, ...d.errors.map((e: string) => note(e, "alt-err")),
    ],
    blocks: [level, gaps], rows, cols, name: `fxfix_${d.pair}`, event: rows[0]?.date,
  };
}

async function indexTab(v: View, basket: string, years: number): Promise<Screen> {
  const d = await api(`/api/fxfix/index?${qs({ basket, years })}`, { signal: v.signal, timeoutMs: 180_000 });
  const go = (b: string, y: number) => v.retail(["INDEX", b, `${y}Y`]);
  v.tool.append(gap(), ...BASKETS.map((b) => chip({ BROAD: t("Amplo (pesos do Fed)", "Broad (Fed weights)"), G6: "G6 (DXY)", EQUAL: t("G10 pesos iguais", "G10 equal") }[b], b === basket, () => go(b, years))),
    gap(), ...[1, 5, 10, 20].map((y) => chip(`${y}Y`, y === years, () => go(basket, y))));
  const fed = d.fed ? new Map<string, number>(d.fed.series) : null;
  const dates = d.series.map((p: any) => p[0]);
  const chart = lineChart(v, 260, [
    { name: t("Índice calculado (base 100)", "Computed index (base 100)"), color: PALETTE[0], dates, values: d.series.map((p: any) => p[1]) },
    ...(fed ? [{ name: "Fed DTWEXBGS (rebase)", color: PALETTE[2], dates, values: dates.map((x: string) => fed.get(x) ?? null), dashed: true }] : []),
  ], (x) => num(x, 1));
  const periods: [string, string][] = [["1w", t("1 semana", "1 week")], ["1m", t("1 mês", "1 month")], ["3m", t("3 meses", "3 months")], ["ytd", t("No ano", "Year to date")], ["1y", t("1 ano", "1 year")]];
  const weightCols: Col<any>[] = [{ key: "ccy", label: t("Moeda", "Currency") },
    { key: "weight", label: t("Peso", "Weight"), num: true, fmt: (x) => pct(x, 1) },
    { key: "quoted", label: t("No BCE", "At the ECB"), fmt: (x) => (x ? "✓" : t("não (fora)", "no (left out)")) }];
  const rows = d.series.slice().reverse().map((p: any) => ({ date: p[0], level: p[1] }));
  return {
    body: [
      el("div", { class: "kpis sm alt-kpis" },
        kpi(`${t("Índice do dólar", "Dollar index")} · ${date(d.date)}`, num(d.value, 2), `${basket} · ${t("cobertura", "coverage")} ${pct(d.coverage, 0)}`, "agx-calc"),
        ...periods.map(([k, label]) => kpi(label, signedPct(d.changes[k], 2), d.fed ? `Fed ${signedPct(d.fed.changes[k], 2)}` : undefined, signClass(d.changes[k])))),
      card(t("Para cima = dólar mais forte", "Up = stronger dollar"), chart.wrap),
      card(t("Pesos atuais", "Current weights"), table(d.weights, weightCols, { fit: true })),
      note(t("Índice calculado aqui com as taxas de referência do BCE; não é o BBDXY nem o DXY oficial da ICE.",
        "Index computed in-house from ECB reference rates; it is neither BBDXY nor ICE's official DXY.")),
      d.weights_source ? el("div", { class: "alt-src" }, el("a", { href: d.weights_source.url, target: "_blank", rel: "noopener noreferrer" }, d.weights_source.source)) : null,
      d.fixture ? el("span", { class: "badge fixture" }, "FIXTURE") : null, ...d.errors.map((e: string) => note(e, "alt-err")),
    ],
    blocks: [chart], rows, cols: [{ key: "date", label: t("Data", "Date") }, { key: "level", label: basket, num: true }], name: `dollar_index_${basket}`, event: d.date,
  };
}

async function ndfTab(v: View): Promise<Screen> {
  const d = await api("/api/fxfix/ndf", { signal: v.signal, timeoutMs: 300_000 });
  const rows = d.ndf.flatMap((x: any) => x.rows.map((r: any) => ({ pair: x.pair, session: x.date, ...r })));
  const cols: Col<any>[] = [
    { key: "pair", label: t("Par", "Pair") },
    { key: "date", label: t("Vencimento", "Expiry"), fmt: (x) => date(x) },
    { key: "mid", label: t("Outright (mediana)", "Outright (median)"), num: true, fmt: (x) => rate(x) },
    { key: "points", label: t("Pontos", "Points"), num: true, cls: () => "agx-calc", fmt: (x) => (x == null ? "—" : num(x, 4)) },
    { key: "lo", label: t("Mín.", "Low"), num: true, fmt: (x) => rate(x) },
    { key: "hi", label: t("Máx.", "High"), num: true, fmt: (x) => rate(x) },
    { key: "n", label: t("Negócios", "Trades"), num: true },
    { key: "usd", label: "US$", num: true, fmt: (x) => (x == null ? "—" : big(x, 1)) },
  ];
  const basisRows = d.basis.flatMap((x: any) => x.points.map((p: any) => ({ ccy: x.ccy, ...p })));
  const basisCols: Col<any>[] = [{ key: "ccy", label: t("Moeda", "Currency") },
    { key: "years", label: t("Prazo (anos)", "Tenor (years)"), num: true, fmt: (x) => num(x, 2) },
    { key: "bp", label: t("Base (bp sobre SOFR)", "Basis (bp over SOFR)"), num: true, heat: true, fmt: (x) => signedNum(x, 1) },
    { key: "trades", label: t("Negócios", "Trades"), num: true },
    { key: "session", label: t("Sessão", "Session"), fmt: (x) => date(x) }];
  return {
    body: [
      rows.length ? card(t("NDF negociados na última sessão (DTCC)", "NDF trades of the last session (DTCC)"), table(rows, cols, { fit: true })) : null,
      basisRows.length ? card(t("Base entre moedas negociada (DTCC)", "Traded cross-currency basis (DTCC)"), table(basisRows, basisCols, { fit: true })) : null,
      note(t("Negócios reportados à DTCC nos EUA, não cotações de fixing; EFP não tem fonte gratuita. Curva completa e termo por par: FRD.",
        "Trades reported to DTCC in the U.S., not fixing quotes; EFP has no free source. Full curve and forwards by pair: FRD.")),
      el("div", { class: "alt-src" }, el("button", { type: "button", class: "chip", onclick: () => v.run("FRD USDBRL") }, "FRD"),
        d.fixture ? el("span", { class: "badge fixture" }, "FIXTURE") : null),
      ...d.errors.map((e: string) => note(e, "alt-err")),
    ],
    blocks: [], rows: rows.length ? rows : basisRows, cols: rows.length ? cols : basisCols, name: "fx_ndf", event: d.ndf[0]?.date,
  };
}

async function screen(v: View, forced: FxTab | null) {
  const p = parseFxfix(v.ctx.tails);
  const tab: FxTab = forced && (p.tab === "MATRIX" || p.tab === forced) ? forced : p.tab;
  const pair = p.pair ?? "USDBRL";
  const go = (k: FxTab) => {
    const tails = k === "MATRIX" ? [] : k === "PAIR" ? [pair] : k === "INDEX" ? ["INDEX"] : ["NDF"];
    if (forced && k !== forced) v.run(`FXFIX ${tails.join(" ")}`);
    else v.retail(tails);
  };
  loading(v, tab === "NDF" ? "DTCC" : t("bancos centrais", "central banks"));
  v.tool.replaceChildren(...TABS.map(([k, pt, en]) => chip(t(pt, en), k === tab, () => go(k))));
  try {
    const got = await (tab === "PAIR" ? pairTab(v, pair, p.days) : tab === "INDEX" ? indexTab(v, p.basket, p.years) : tab === "NDF" ? ndfTab(v) : matrix(v, p.quote));
    fill(v.body, el("div", { class: "alt-root" }, ...got.body));
    for (const b of got.blocks) b.draw();
    v.setExport(() => tableExport(got.name, got.rows, got.cols));
    v.status({ source: tab === "NDF" ? "DTCC" : t("Bancos centrais", "Central banks"), event: got.event });
  } catch (e) {
    showError(v, e);
  }
}

register({
  name: "FXFIX",
  aliases: ["BFIX", "FIXI", "OTC"],
  title: ["Fixings de câmbio", "FX fixings"],
  usage: "FXFIX [BRL] | FXFIX USDBRL [90D] | FXFIX INDEX [BROAD|G6|EQUAL] [5Y] | FXFIX NDF",
  tails: ["BRL", "USDBRL", "EURUSD", "USDJPY", "INDEX", "BROAD", "G6", "EQUAL", "NDF", "30D", "90D", "365D", "1Y", "5Y", "10Y"],
  examples: ["FXFIX", "FXFIX BRL", "FXFIX USDBRL 180D", "FXFIX INDEX G6 10Y", "FXFIX NDF"],
  help: [
    "Fixings oficiais de câmbio lado a lado (PTAX, BCE, Fed H.10, Banco da Inglaterra, Canadá, Noruega, Suécia e Polônia), com a diferença em bp à mediana da mesma data; histórico de um par por fonte; índice do dólar calculado a partir das taxas do BCE (cesta ampla com pesos do Fed, G6 na fórmula do DXY ou G10 de pesos iguais); NDF e base entre moedas negociados na DTCC. São fixings e negócios públicos, não os fixings BFIX da Bloomberg.",
    "Official FX fixings side by side (PTAX, ECB, Fed H.10, Bank of England, Canada, Norway, Sweden and Poland), with the gap in bp to the median of the same date; one pair's history by source; a dollar index computed from ECB rates (broad basket with Fed weights, G6 with the DXY formula or equal-weight G10); NDF and cross-currency basis traded at DTCC. Public fixings and trades, not Bloomberg's BFIX.",
  ],
  render: (v) => screen(v, null),
});

register({
  name: "BDXY",
  title: ["Índice do dólar (calculado)", "Dollar index (computed)"],
  usage: "BDXY [BROAD|G6|EQUAL] [5Y]",
  tails: ["BROAD", "G6", "EQUAL", "1Y", "5Y", "10Y", "20Y"],
  examples: ["BDXY", "BDXY G6 10Y"],
  help: [
    "Índice do dólar calculado aqui com as taxas do BCE: cesta ampla com os pesos do Fed (comparada ao índice amplo do Fed), G6 pela fórmula do DXY ou G10 de pesos iguais. Não é o índice BBDXY da Bloomberg.",
    "Dollar index computed here from ECB rates: broad basket with the Fed's weights (compared with the Fed's broad index), G6 with the DXY formula or equal-weight G10. Not Bloomberg's BBDXY index.",
  ],
  render: (v) => screen(v, "INDEX"),
});

register({
  name: "XNDF",
  aliases: ["XCCY"],
  title: ["NDF e base entre moedas negociados", "Traded NDF and cross-currency basis"],
  usage: "XNDF",
  examples: ["XNDF"],
  help: [
    "Pontos de NDF por vencimento e base entre moedas da última sessão, dos negócios que a DTCC publica. São negócios, não fixings de fim de dia. Abre a aba NDF do FXFIX.",
    "NDF points by expiry and cross-currency basis of the last session, from the trades DTCC publishes. Trades, not end-of-day fixings. Opens the NDF tab of FXFIX.",
  ],
  render: (v) => screen(v, "NDF"),
});
