// SURP (alias ECSU): macro surprise monitor — the consensus captured BEFORE each release (CAL feeds, Focus), actual vs
// consensus history per indicator, standardised surprises and the reaction of chosen assets around the release.
// Worker: sidecar/src/personalbb_worker/surprise.py (/api/surprise/*).
import { api, post, qs } from "../api";
import { register } from "../command";
import { date, dateTime, num, signClass, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, toast, type Col } from "../ui";

const WINDOWS: [key: string, pt: string, en: string][] = [
  ["d0", "1º fechamento", "1st close"], ["d1", "2º fechamento", "2nd close"], ["i30", "+30 min", "+30 min"], ["i60", "+60 min", "+60 min"]];
const XS: [key: string, pt: string, en: string][] = [["z", "Surpresa padronizada (z)", "Standardised surprise (z)"], ["s", "Surpresa (atual − consenso)", "Surprise (actual − consensus)"]];
const ASSET_TAILS = ["IBOV", "USDBRL", "DI1", "SPX", "UST10"];

const signed = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, d)}`);
/** One button of a segmented group (the kit's .seg), `on` = the open one. */
const chip = (label: string, on: boolean, onclick: () => void, title?: string) =>
  el("button", { type: "button", class: on ? "on" : "", "aria-pressed": String(on), onclick, title }, label);
const seg = (...btns: HTMLElement[]) => el("div", { class: "seg" }, ...btns);
const act = (label: string, onclick: () => void, title?: string) => el("button", { type: "button", class: "btn sm", onclick, title }, label);
const gap = () => el("span", { class: "tb-gap" });
const when = (r: any) => (r.release_at ? dateTime(r.release_at) : `${date(r.date)} (${t("hora não divulgada", "time n/a")})`);
const title = (r: any) => t(r.title_pt || r.indicator, r.title_en || r.title_pt || r.indicator);
const val = (x: number | null | undefined, unit?: string | null) => (x == null ? "—" : `${num(x, Math.abs(x) >= 1000 ? 0 : 2)}${unit?.startsWith("%") ? "%" : unit ? ` ${unit}` : ""}`);
const ORIGIN: Record<string, [string, string]> = {
  capture: ["capturado antes da divulgação", "captured before the release"],
  "backfill:focus": ["Focus histórico (pesquisa já publicada antes da divulgação)", "Focus history (survey already published before the release)"],
  "backfill:tradingview": ["arquivo do TradingView (valor exibido pela fonte; não visto aqui antes da divulgação)",
                           "TradingView archive (figure shown by the source; not seen here before the release)"],
};
const originLabel = (o?: string) => (o ? t(...(ORIGIN[o] ?? [o, o])) : "");
const originTag = (o?: string) => (o === "capture" ? "" : o === "backfill:focus" ? " ᴴ" : o ? " ᴬ" : "");
const consTip = (c: any) => (c ? [`${c.source} · ${originLabel(c.origin)}`, c.origin === "capture" ? `${t("capturado", "captured")} ${dateTime(c.captured_at)} (${c.n_captures}×)` : null,
  c.asof ? `${t("data da fonte", "source date")} ${date(c.asof)}` : null].filter(Boolean).join(" · ") : undefined);

function coverage(cap: any): HTMLElement {
  const bf = Object.entries(cap.backfill ?? {}) as [string, any][];
  const start = cap.start ? dateTime(cap.start) : t("ainda não iniciada", "not started yet");
  return el("div", { class: "note" },
    t(`Cobertura: o histórico começa na data de início da captura (${start}), exceto onde houve backfill de fonte datada`,
      `Coverage: history starts on the capture start date (${start}), except where backfilled from a dated source`),
    bf.length ? ` — ${bf.map(([o, x]) => `${originLabel(o)}: ${x.n} ${t("desde", "since")} ${date(x.first)}`).join("; ")}` : ` — ${t("nenhum backfill feito", "no backfill yet")}`,
    `. ${t("O consenso atual nunca é usado como consenso passado. ᴴ = Focus histórico, ᴬ = arquivo do TradingView.",
           "The current consensus is never used as a past one. ᴴ = Focus history, ᴬ = TradingView archive.")}`,
    cap.last_run ? ` ${t("Última captura", "Last capture")}: ${dateTime(cap.last_run)}${cap.last_error ? ` — ${t("erro", "error")}: ${cap.last_error}` : ""}.` : "");
}

/** Surprises over time as bars (positive up, negative down), one per release. */
function surpriseBars(rows: any[], key: "s" | "z", w = 760, h = 150): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("width", String(w));
  svg.setAttribute("height", String(h));
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  const add = (tag: string, a: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(ns, tag);
    for (const [k, v] of Object.entries(a)) e.setAttribute(k, String(v));
    if (text) e.textContent = text;
    svg.append(e);
    return e;
  };
  const pts = rows.filter((r) => r[key] != null);
  add("rect", { x: 0, y: 0, width: w, height: h, fill: "var(--bg-panel)" });
  if (!pts.length) return svg;
  const lim = Math.max(...pts.map((r) => Math.abs(r[key])), 1e-9) * 1.1;
  const L = 44, R = 8, T = 8, B = 18;
  const bw = Math.max(2, Math.min(18, (w - L - R) / pts.length - 2));
  const X = (i: number) => L + (i + 0.5) * ((w - L - R) / pts.length);
  const Y = (y: number) => T + ((lim - y) / (2 * lim)) * (h - T - B);
  add("line", { x1: L, x2: w - R, y1: Y(0), y2: Y(0), stroke: "var(--chart-grid)" });
  for (const y of [-lim / 1.1, lim / 1.1]) add("text", { x: L - 4, y: Y(y) + 3, fill: "var(--text-muted)", "font-size": 10, "text-anchor": "end" }, signed(y, key === "z" ? 1 : 2));
  pts.forEach((r, i) => {
    const v = r[key];
    const bar = add("rect", { x: X(i) - bw / 2, y: Math.min(Y(v), Y(0)), width: bw, height: Math.max(1, Math.abs(Y(v) - Y(0))),
                              fill: v >= 0 ? "var(--up)" : "var(--down)", "fill-opacity": r.consensus?.origin === "capture" ? 0.95 : 0.5 });
    const tip = document.createElementNS(ns, "title");
    tip.textContent = `${date(r.date)} · ${key} = ${signed(v, 2)} · ${r.consensus?.source ?? ""} ${originLabel(r.consensus?.origin)}`;
    bar.append(tip);
  });
  add("text", { x: L, y: h - 4, fill: "var(--text-muted)", "font-size": 10 }, date(pts[0].date));
  add("text", { x: w - R, y: h - 4, fill: "var(--text-muted)", "font-size": 10, "text-anchor": "end" }, date(pts[pts.length - 1].date));
  return svg;
}

/** Surprise (x) × reaction (y) scatter with both axes centred on zero. */
function scatter(points: { x: number; y: number; tip: string }[], labels: [string, string], w = 300, h = 220): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("width", String(w));
  svg.setAttribute("height", String(h));
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  const add = (tag: string, a: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(ns, tag);
    for (const [k, v] of Object.entries(a)) e.setAttribute(k, String(v));
    if (text) e.textContent = text;
    svg.append(e);
    return e;
  };
  add("rect", { x: 0, y: 0, width: w, height: h, fill: "var(--bg-panel)" });
  if (!points.length) return svg;
  const lim = (a: number[]) => Math.max(...a.map(Math.abs), 1e-9) * 1.1;
  const lx = lim(points.map((p) => p.x)), ly = lim(points.map((p) => p.y));
  const pad = 26;
  const X = (x: number) => pad + ((x + lx) / (2 * lx)) * (w - pad - 8);
  const Y = (y: number) => 8 + ((ly - y) / (2 * ly)) * (h - pad - 8);
  add("line", { x1: X(-lx), y1: Y(0), x2: X(lx), y2: Y(0), stroke: "var(--chart-grid)" });
  add("line", { x1: X(0), y1: Y(-ly), x2: X(0), y2: Y(ly), stroke: "var(--chart-grid)" });
  for (const p of points) {
    const c = add("circle", { cx: X(p.x), cy: Y(p.y), r: 3, fill: "var(--accent)", "fill-opacity": 0.75 });
    const tip = document.createElementNS(ns, "title");
    tip.textContent = p.tip;
    c.append(tip);
  }
  add("text", { x: w - 8, y: Y(0) - 4, fill: "var(--text-muted)", "font-size": 10, "text-anchor": "end" }, labels[0]);
  add("text", { x: X(0) + 4, y: 16, fill: "var(--text-muted)", "font-size": 10 }, labels[1]);
  add("text", { x: pad, y: h - 6, fill: "var(--text-muted)", "font-size": 10 }, signed(-lx / 1.1, 2));
  add("text", { x: w - 8, y: h - 6, fill: "var(--text-muted)", "font-size": 10, "text-anchor": "end" }, signed(lx / 1.1, 2));
  return svg;
}

async function action(v: View, path: string, body: unknown, label: string) {
  toast(`${label}…`);
  try {
    const r = await post(path, body, {}, { timeoutMs: 300_000 });
    const errs = (r.errors ?? []).length ? ` · ${t("avisos", "warnings")}: ${r.errors.join("; ")}` : "";
    toast(`${label}: ${JSON.stringify(Object.fromEntries(Object.entries(r).filter(([k, x]) => typeof x === "number" && k !== "errors")))}${errs}`, 8000);
    v.retail(v.ctx.tails);
  } catch (e) {
    toast(`${label}: ${(e as Error).message}`, 8000);
  }
}

function toolbar(v: View, _ind: string | null) {
  v.tool.replaceChildren(
    act(t("Visão geral", "Overview"), () => v.retail([])),
    gap(),
    act(t("Capturar agora", "Capture now"), () => action(v, "/api/surprise/capture", {}, t("Captura", "Capture")),
        t("lê o CAL agora e guarda o consenso das divulgações que ainda não saíram", "reads CAL now and stores the consensus of releases not out yet")),
    act(t("Backfill Focus", "Backfill Focus"), () => action(v, "/api/surprise/backfill", { source: "focus", years: 3 }, "Focus"),
        t("IPCA e Copom dos últimos 3 anos: mediana Focus da pesquisa já publicada antes de cada divulgação", "IPCA and Copom, last 3 years: Focus median of the survey already published before each release")),
    act(t("Backfill TradingView", "Backfill TradingView"), () => action(v, "/api/surprise/backfill", { source: "tradingview", weeks: 26 }, "TradingView"),
        t("26 semanas do arquivo do calendário (Brasil + EUA), rotulado como arquivo", "26 weeks of the calendar archive (Brazil + US), labelled as archive")),
    gap(),
    act("CAL", () => v.run("CAL"), t("calendário econômico", "economic calendar")));
}

function overview(v: View, d: any) {
  const cap = d.capture;
  const up: Col<any>[] = [
    { key: "release_at", label: t("Divulgação", "Release"), fmt: (_x, r) => when(r), raw: (r) => r.release_at ?? r.cutoff_at },
    { key: "country", label: t("País", "Ctry") },
    { key: "title_pt", label: t("Indicador", "Indicator"), fmt: (_x, r) => title(r), raw: (r) => title(r) },
    { key: "ref", label: "Ref." },
    { key: "cons", label: t("Consenso", "Consensus"), num: true, fmt: (_x, r) => val(r.consensus?.value, r.consensus?.unit), raw: (r) => r.consensus?.value, title: (r) => consTip(r.consensus) },
    { key: "src", label: t("Fonte", "Source"), fmt: (_x, r) => r.consensus?.source ?? "—", raw: (r) => r.consensus?.source },
    { key: "cap", label: t("Capturado", "Captured"), fmt: (_x, r) => (r.consensus?.captured_at ? dateTime(r.consensus.captured_at) : "—"), raw: (r) => r.consensus?.captured_at },
    { key: "others", label: t("Outras fontes", "Other sources"), fmt: (_x, r) => r.consensus_all.filter((c: any) => c.source !== r.consensus?.source)
        .map((c: any) => `${c.source} ${val(c.value, c.unit)}`).join(" · ") || "—", raw: () => null },
  ];
  const rec: Col<any>[] = [
    { key: "release_at", label: t("Divulgação", "Release"), fmt: (_x, r) => when(r), raw: (r) => r.release_at ?? r.cutoff_at },
    { key: "country", label: t("País", "Ctry") },
    { key: "title_pt", label: t("Indicador", "Indicator"), fmt: (_x, r) => title(r), raw: (r) => title(r) },
    { key: "actual", label: t("Atual", "Actual"), num: true, fmt: (x, r) => val(x, r.actual_unit), title: (r) => r.actual_source ? `${r.actual_source} · ${t("visto", "seen")} ${dateTime(r.actual_seen_at)}` : undefined },
    { key: "cons", label: t("Consenso", "Consensus"), num: true, fmt: (_x, r) => `${val(r.consensus?.value, r.consensus?.unit)}${originTag(r.consensus?.origin)}`, raw: (r) => r.consensus?.value, title: (r) => consTip(r.consensus) },
    { key: "s", label: t("Surpresa", "Surprise"), num: true, fmt: (x) => signed(x, 2), cls: (x) => signClass(x), title: (r) => r.reason ? t(`sem surpresa: ${r.reason}`, `no surprise: ${r.reason}`) : undefined },
    { key: "z", label: "z", num: true, fmt: (x, r) => (x == null ? (r.s != null ? `— (n=${r.n_prev})` : "—") : signed(x, 2)), cls: (x) => signClass(x),
      headTitle: t(`z = s / desvio-padrão das surpresas anteriores (mín. ${d.min_n})`, `z = s / sd of earlier surprises (min. ${d.min_n})`) },
  ];
  const inds: Col<any>[] = [
    { key: "indicator", label: t("Código", "Code") },
    { key: "title_pt", label: t("Indicador", "Indicator"), fmt: (_x, r) => title(r), raw: (r) => title(r) },
    { key: "importance", label: "Imp.", fmt: (x) => "●".repeat(x ?? 0) },
    { key: "n", label: t("Divulgações", "Releases"), num: true },
    { key: "n_consensus", label: t("c/ consenso", "w/ consensus"), num: true },
    { key: "n_actual", label: t("c/ atual", "w/ actual"), num: true },
    { key: "first", label: t("Desde", "Since"), fmt: (x) => date(x) },
    { key: "last", label: t("Até", "To"), fmt: (x) => date(x) },
  ];
  const open = (r: any) => v.retail([r.indicator]);
  fill(v.body,
    el("div", { class: "sect" }, `${t("Próximas divulgações — consenso capturado", "Upcoming releases — captured consensus")} (${d.upcoming.length})`),
    d.upcoming.length ? table(d.upcoming, up, { sortable: true, onRow: open, numbered: true })
      : el("div", { class: "empty" }, t("Nenhum consenso capturado para divulgações futuras ainda — a captura roda a cada 15 min (ou clique em Capturar agora).",
                                        "No consensus captured for upcoming releases yet — capture runs every 15 min (or click Capture now).")),
    d.upcoming_without_consensus ? el("div", { class: "note" }, t(`${d.upcoming_without_consensus} divulgações futuras ainda sem consenso nas fontes (aparecem aqui quando a fonte publicar um).`,
      `${d.upcoming_without_consensus} upcoming releases have no consensus in the sources yet (they appear here once a source publishes one).`)) : null,
    el("div", { class: "sect" }, `${t("Surpresas recentes", "Recent surprises")} (${d.recent.length})`),
    d.recent.length ? table(d.recent, rec, { sortable: true, onRow: open }) : el("div", { class: "empty" }, t("Nenhuma divulgação recente registrada.", "No recent release recorded.")),
    el("div", { class: "sect" }, `${t("Indicadores", "Indicators")} (${d.indicators.length})`),
    d.indicators.length ? table(d.indicators, inds, { sortable: true, onRow: open }) : null,
    coverage(cap),
    el("div", { class: "note" }, t(`${d.formula}. Consenso por preferência de fonte: ${d.source_order.join(" → ")}. Um instantâneo só vale se tirado antes do horário da divulgação (margem ${d.guard_s} s); sem horário publicado, antes do início do dia no fuso do país.`,
      `${d.formula_en}. Consensus by source preference: ${d.source_order.join(" → ")}. A snapshot counts only if taken before the release time (margin ${d.guard_s} s); without a published time, before the start of the day in the country's time zone.`)));
  v.setExport(() => ({ name: "surpresas_recentes", header: ["indicador", "data", "divulgacao_utc", "atual", "consenso", "fonte", "origem", "capturado_utc", "s", "z"],
    rows: d.recent.map((r: any) => [r.indicator, r.date, r.release_at, r.actual, r.consensus?.value, r.consensus?.source, r.consensus?.origin, r.consensus?.captured_at, r.s, r.z]) }));
  v.status({ source: "CAL (IBGE · BCB · FRED · Fed · Focus · TradingView · ForexFactory)", ingested: cap.last_run,
             base: `${cap.snapshots} ${t("instantâneos", "snapshots")} · ${settings.tz}`, ...sourceBadge("", cap.last_run, 60, !!cap.last_error) });
}

async function indicatorView(v: View, ind: string, tails: string[]) {
  const win = WINDOWS.find((w) => tails.includes(w[0].toUpperCase())) ?? WINDOWS[0];
  const xk = XS.find((x) => tails.includes(x[0].toUpperCase())) ?? XS[0];
  const assets = tails.filter((x) => ASSET_TAILS.includes(x));
  const keep = (group: string[], next: string[]) => v.retail([ind, ...tails.filter((x) => x !== ind.toUpperCase() && !group.includes(x)), ...next]);
  v.tool.append(gap(),
    seg(...WINDOWS.map((w) => chip(t(w[1], w[2]), w === win, () => keep(WINDOWS.map((x) => x[0].toUpperCase()), [w[0].toUpperCase()])))),
    seg(...XS.map((x) => chip(x[0], x === xk, () => keep(XS.map((y) => y[0].toUpperCase()), [x[0].toUpperCase()]), t(x[1], x[2])))));
  const h = await api(`/api/surprise/history?${qs({ ind })}`, { signal: v.signal });
  const first = h.rows[0];
  v.subtitle(`${ind} · ${title(first)}`);
  const cols: Col<any>[] = [
    { key: "release_at", label: t("Divulgação", "Release"), fmt: (_x, r) => when(r), raw: (r) => r.release_at ?? r.cutoff_at },
    { key: "ref", label: "Ref." },
    { key: "actual", label: t("Atual", "Actual"), num: true, fmt: (x, r) => val(x, r.actual_unit),
      title: (r) => r.actual_source ? `${r.actual_source} · ${originLabel(r.actual_origin)} · ${dateTime(r.actual_seen_at)}` : undefined },
    { key: "cons", label: t("Consenso", "Consensus"), num: true, fmt: (_x, r) => `${val(r.consensus?.value, r.consensus?.unit)}${originTag(r.consensus?.origin)}`, raw: (r) => r.consensus?.value, title: (r) => consTip(r.consensus) },
    { key: "src", label: t("Fonte · origem", "Source · origin"), fmt: (_x, r) => (r.consensus ? `${r.consensus.source} · ${originLabel(r.consensus.origin)}` : "—"), raw: (r) => r.consensus?.origin },
    { key: "s", label: "s", num: true, fmt: (x) => signed(x, 2), cls: (x) => signClass(x), title: (r) => (r.reason ? `${r.reason}` : undefined) },
    { key: "z", label: "z", num: true, fmt: (x, r) => (x == null ? (r.s != null ? `— (n=${r.n_prev})` : "—") : signed(x, 2)), cls: (x) => signClass(x) },
    { key: "sd", label: t("dp anterior", "prior sd"), num: true, fmt: (x) => (x == null ? "—" : num(x, 3)) },
  ];
  const rows = h.rows.slice().reverse();
  const body: (HTMLElement | SVGSVGElement | null)[] = [
    el("div", { class: "sect" }, `${t("Surpresas ao longo do tempo", "Surprises over time")} (${xk[0]}) · n = ${h.rows.filter((r: any) => r[xk[0]] != null).length}`),
    surpriseBars(h.rows, xk[0] as "s" | "z"),
    el("div", { class: "note" }, `${t(h.formula, h.formula_en)}. ${t("Barras claras = consenso de backfill (não capturado aqui).", "Faded bars = backfilled consensus (not captured here).")}${h.sd_all != null ? ` ${t("dp de todas as surpresas", "sd of all surprises")}: ${num(h.sd_all, 3)}.` : ""}`),
    el("div", { class: "sect" }, t("Histórico", "History")),
    table(rows, cols, { sortable: true }),
  ];
  const holder = el("div", {}, el("div", { class: "sect" }, t("Reação dos ativos", "Asset reaction")), el("div", { class: "note" }, t("carregando preços…", "loading prices…")));
  body.push(holder, coverage(h.capture));
  fill(v.body, ...body);
  v.setExport(() => ({ name: `surpresas_${ind.replace(/[^A-Za-z0-9]+/g, "_")}`, header: ["data", "divulgacao_utc", "ref", "atual", "unidade", "consenso", "fonte", "origem", "capturado_utc", "data_fonte", "s", "z", "n_anteriores"],
    rows: h.rows.map((r: any) => [r.date, r.release_at, r.ref, r.actual, r.actual_unit, r.consensus?.value, r.consensus?.source, r.consensus?.origin, r.consensus?.captured_at, r.consensus?.asof, r.s, r.z, r.n_prev]) }));
  v.status({ source: [...new Set(h.rows.map((r: any) => r.consensus?.source).filter(Boolean))].join(" · ") || "SURP", ingested: h.capture.last_run,
             base: `${h.n} ${t("divulgações", "releases")} · ${h.n_surprise} ${t("com surpresa", "with surprise")}` });
  try {
    const r = await api(`/api/surprise/reaction?${qs({ ind, assets: assets.length ? assets.join(",") : undefined })}`, { signal: v.signal, timeoutMs: 120_000 });
    const grid = el("div", { style: { display: "flex", flexWrap: "wrap", gap: "8px", padding: "4px" } });
    for (const a of r.assets) {
      const pts = a.points.filter((p: any) => p[xk[0]] != null && p[win[0]] != null)
        .map((p: any) => ({ x: p[xk[0]], y: p[win[0]], tip: `${date(p.date)} · ${xk[0]} ${signed(p[xk[0]], 2)} · ${signed(p[win[0]], 2)} ${a.unit}${p.contract ? ` · ${p.contract}` : ""}${p.time_known ? "" : ` · ${t("hora não divulgada", "time n/a")}`}` }));
      const st = a.stats?.[`${xk[0]}:${win[0]}`] ?? { n: pts.length, corr: null };
      grid.append(el("div", { style: { width: "300px" } },
        el("div", { class: "sect", title: `${a.price_id ?? ""} · ${t("fechamento assumido", "assumed close")} ${a.close}` }, `${t(a.label[0], a.label[1])} (${a.unit})`),
        scatter(pts, [`${xk[0]} →`, `↑ ${a.unit}`]),
        el("div", { class: "note" }, `n = ${st.n}${st.corr != null ? ` · ρ = ${num(st.corr, 2)}` : ""}${st.n < 10 ? ` · ${t("amostra pequena", "small sample")}` : ""}`
          + (a.errors?.length ? ` · ${a.errors.join("; ")}` : ""))));
    }
    holder.replaceChildren(
      el("div", { class: "sect" }, `${t("Reação dos ativos", "Asset reaction")} · ${t(win[1], win[2])} × ${xk[0]} · ${r.n_releases} ${t("divulgações com surpresa", "releases with a surprise")}`),
      r.assets.length ? grid : el("div", { class: "empty" }, r.note ?? "—"),
      el("div", { class: "note" }, t(
        "Do último fechamento antes da divulgação ao 1º/2º fechamento depois (Ibovespa, PTAX, S&P 500 em %; taxa do DI1 de janeiro seguinte e Treasury 10 anos em bp; horários de fechamento assumidos no título de cada gráfico). +30/+60 min: barras de 5 min, só divulgações do último mês. Associação estatística com o tamanho da amostra — não é afirmação de causalidade.",
        "From the last close before the release to the 1st/2nd close after it (Ibovespa, PTAX, S&P 500 in %; next-January DI1 rate and US 10-year yield in bp; assumed closing times in each chart's title). +30/+60 min: 5-minute bars, last month's releases only. Statistical association with the sample size — not a causal claim.")));
  } catch (e) {
    holder.replaceChildren(el("div", { class: "sect" }, t("Reação dos ativos", "Asset reaction")), el("div", { class: "note" }, (e as Error).message));
  }
}

register({
  name: "SURP",
  title: ["Surpresas macro", "Macro surprises"],
  aliases: ["ECSU"],
  usage: "SURP [<indicador, ex. BR:IPCA | US:CPI>] [D0|D1|I30|I60] [Z|S] [IBOV USDBRL DI1 SPX UST10]",
  examples: ["SURP", "SURP BR:IPCA", "SURP US:PAYROLL D1", "SURP BR:COPOM S DI1"],
  help: [
    "Monitor de surpresas macro: realizado versus consenso, histórico das surpresas e reação dos ativos ao anúncio. A cada 15 minutos o terminal lê o CAL (Brasil + EUA: IBGE, BCB/Copom, FRED, Fed, mediana Focus, projeção do TradingView, ForexFactory como conferência) e guarda, para cada divulgação que ainda não saiu, o consenso com fonte e hora da captura — mantendo o ÚLTIMO instantâneo tirado ANTES do horário da divulgação; nada é sobrescrito depois. O atual é o primeiro valor visto após a divulgação. Surpresa s = atual − consenso; padronizada z = s / desvio-padrão amostral das surpresas anteriores do mesmo indicador (vazio com menos de 8). Reação: do último fechamento antes da divulgação ao 1º e 2º fechamentos depois (Ibovespa, dólar PTAX, DI1 de janeiro seguinte, S&P 500, Treasury 10 anos; outros tickers podem ser digitados) e, para divulgações recentes, +30/+60 min em barras de 5 min; dispersão com tamanho da amostra, sem afirmação causal. Cobertura: o histórico começa na data de início da captura, exceto onde houve backfill de fonte datada — Focus (IPCA do mês e Selic por reunião, pela pesquisa já publicada antes da divulgação) e o arquivo do TradingView (rotulado: valor exibido pela fonte, não visto aqui antes da divulgação). O consenso atual nunca é usado como consenso passado.",
    "Macro surprise monitor: actual versus consensus, surprise history and the asset reaction to the release. Every 15 minutes the terminal reads CAL (Brazil + US: IBGE, BCB/Copom, FRED, Fed, Focus median, TradingView forecast, ForexFactory as cross-check) and stores, for every release not out yet, the consensus with its source and capture time — keeping the LAST snapshot taken BEFORE the release time; nothing is overwritten afterwards. The actual is the first value seen after the release. Surprise s = actual − consensus; standardised z = s / sample standard deviation of the same indicator's earlier surprises (empty with fewer than 8). Reaction: from the last close before the release to the 1st and 2nd closes after it (Ibovespa, PTAX dollar, next-January DI1, S&P 500, US 10-year; other tickers can be typed) and, for recent releases, +30/+60 min on 5-minute bars; scatter with the sample size, no causal claim. Coverage: history starts on the capture start date, except where backfilled from a dated source — Focus (IPCA of the month and Selic per meeting, from the survey already published before the release) and TradingView's archive (labelled: figure shown by the source, not seen here before the release). The current consensus is never used as a past one.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const known = new Set([...ASSET_TAILS, ...WINDOWS.map((w) => w[0].toUpperCase()), ...XS.map((x) => x[0].toUpperCase())]);
    const typed = tails.find((x) => !known.has(x.toUpperCase()));
    loading(v, "SURP");
    try {
      const d = await api("/api/surprise/overview", { signal: v.signal });
      let ind: string | null = null;
      if (typed) {
        const u = typed.toUpperCase();
        const hit = d.indicators.find((i: any) => i.indicator.toUpperCase() === u)
          ?? d.indicators.find((i: any) => i.indicator.toUpperCase().endsWith(`:${u}`));
        ind = hit?.indicator ?? typed;
      }
      toolbar(v, ind);
      if (!ind) return overview(v, d);
      await indicatorView(v, ind, tails.map((x) => x.toUpperCase()));
    } catch (e) {
      showError(v, e);
    }
  },
});
