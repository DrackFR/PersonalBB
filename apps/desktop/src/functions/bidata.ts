// BI's data pages: the Data Browser / Data Library (tables of series with a chart of the picked ones), the full Key Data list, the
// surveys page and the search results. Figures come from the worker's library (bi_keydata.py), which says the source and the date of each.
import { api, qs } from "../api";
import { bilingual, date, dateTime, num, t } from "../format";
import type { MenuItem } from "../menus";
import { openMenu } from "../menus";
import { el, fill, sparkline, table, tableExport, toast, type Col } from "../ui";
import { figure, linesChart, type LineIn } from "./bichart";
import {
  calcCmd, change, changeCorr, digitsOf, figure as fig, hasPin, moveClass, obsDate, overlay, seriesCmd, since, type Item, type KD, type LibRow, type OverlayMode, type Pt,
} from "./bi-core";
import {
  companyMenu, drop, emptyLine, errLine, errText, itemRow, itemsExport, L, lang, load, menuAt, myNow, nodeName, note, onMy, pinToggle, rowKey, secHead, seg, seriesMenu, srcLine, waitLine, type Screen,
} from "./bikit";
import { kdName, kdText, researchLang } from "./bihome";

export const libName = (r: { pt: string; en: string }) => t(r.pt, r.en);
const FREQS: [string, string, string][] = [["", "Todas", "All"], ["D", "Dia", "Day"], ["W", "Sem", "Wk"], ["M", "Mês", "Mth"], ["Q", "Tri", "Qtr"], ["A", "Ano", "Year"]];
const PERIODS = ["1Y", "2Y", "5Y", "10Y", "MAX"];
const asOf = (rows: { ingested_at: string | null }[]) => rows.map((r) => r.ingested_at).filter(Boolean).sort().pop() ?? null;
const sources = (rows: { src: string | null }[], n = 5) => {
  const s = [...new Set(rows.map((r) => r.src).filter(Boolean))];
  return s.length ? `${s.slice(0, n).join(", ")}${s.length > n ? ` +${s.length - n}` : ""}` : "BI";
};

/** Columns of a table of library series; `pick` adds the overlay check box. */
export function libCols(o: { picked?: () => string[]; toggle?: (r: LibRow) => void; node?: (r: LibRow) => string | null }): Col<LibRow>[] {
  const g = lang();
  return [
    ...(o.toggle ? [{ key: "_on", label: "", width: "24px", raw: () => "", headTitle: t("No gráfico", "On the chart"), fmt: (_: any, r: LibRow) => {
      const c = el("input", { type: "checkbox", "aria-label": `${t("No gráfico", "On the chart")}: ${libName(r)}`, title: t("Adicionar ao gráfico", "Add to the chart"), onclick: (e: Event) => { e.stopPropagation(); o.toggle!(r); } }) as HTMLInputElement;
      c.checked = o.picked!().includes(r.id);
      return c;
    } } as Col<LibRow>] : []),
    { key: "pt", label: t("Série", "Series"), raw: libName, title: (r) => `${libName(r)}\n${r.id}${r.note ? `\n${typeof r.note === "string" ? r.note : L(r.note)}` : ""}`, fmt: (_, r) => el("span", { "data-id": r.id }, libName(r)) },
    { key: "last", label: t("Último", "Last"), num: true, width: "78px", fmt: (x, r) => (r.pending ? t("lendo…", "reading…") : r.error && x === null ? el("span", { class: "down", title: bilingual(r.error) }, t("erro", "error")) : fig(x, g)), title: (r) => (r.error ? bilingual(r.error) : undefined) },
    { key: "unit", label: t("Unidade", "Unit"), width: "74px", fmt: (_, r) => t(r.unit, r.unit_en), raw: (r) => t(r.unit, r.unit_en) },
    { key: "date", label: t("Data", "Date"), num: true, width: "58px", fmt: (x, r) => obsDate(x, r.freq, g), title: (r) => `${date(r.date)}${r.partial ? t(" · pregão em andamento", " · session still open") : ""}` },
    { key: "prev", label: t("Anterior", "Prior"), num: true, width: "72px", fmt: (x) => fig(x, g) },
    { key: "chg", label: t("Var.", "Chg"), num: true, width: "66px", fmt: (x, r) => change(x, r.chg_kind, g), cls: (x, r) => moveClass(x, r.good) },
    { key: "yoy", label: t("12 m", "YoY"), num: true, width: "66px", fmt: (x, r) => change(x, r.yoy_kind, g), cls: (x, r) => moveClass(x, r.good) },
    { key: "z", label: "z", num: true, width: "40px", fmt: (x) => (x === null ? "—" : num(x, 1)), headTitle: t("Variação ÷ desvio-padrão das 60 anteriores", "Change ÷ standard deviation of the previous 60"), cls: (x) => (Math.abs(x ?? 0) >= 2 ? "bi-hot" : "") },
    { key: "spark", label: t("Histórico", "History"), width: "72px", raw: () => "", fmt: (x) => (x?.length > 1 ? sparkline(x, 60, 14) : "") },
    { key: "src", label: t("Fonte", "Source"), width: "92px", title: (r) => `${r.src ?? "—"}${r.ingested_at ? `\n${t("lido", "read")} ${dateTime(r.ingested_at)}` : ""}${r.stale ? `\n${t("cópia antiga", "stale copy")}` : ""}` },
  ];
}
/** Right-click on a row of a library table. */
export function libContext(s: Screen, host: HTMLElement, find: (id: string) => LibRow | undefined, nodeOf: (id: string) => string | null, extra?: (r: LibRow) => MenuItem[]) {
  host.oncontextmenu = (e: MouseEvent) => {
    const id = (e.target as HTMLElement).closest("tr")?.querySelector<HTMLElement>("[data-id]")?.dataset.id;
    const r = id ? find(id) : undefined;
    if (!r) return;
    s.select({ kind: "series", id: r.id, name: libName(r), freq: r.freq });
    menuAt(e, seriesMenu(s, { id: r.id, name: libName(r), freq: r.freq, node: nodeOf(r.id) }, extra?.(r)));
  };
}

// ------------------------------------------------------------------ Data Browser / Data Library

export function dataPage(s: Screen, host: HTMLElement) {
  const { node } = s.where;
  const st = { q: "", freq: "", prefix: "", mode: "level" as OverlayMode, period: "5Y", picked: s.where.arg.filter((x) => x.includes(":")) };
  let groups: any[] = [];
  let prefixes: string[] = [];
  const rowsNow = () => groups.flatMap((g) => g.series as LibRow[]);
  const find = (id: string) => rowsNow().find((r) => r.id.toUpperCase() === id.toUpperCase());
  const nodeOf = (id: string): string | null => groups.find((g) => g.series.some((r: LibRow) => r.id === id))?.node ?? (node || null);

  const bar = el("div", { class: "bi-tools" }), chartHost = el("div", { class: "bi-chartbox", hidden: true }), body = el("div", {}), outside = el("div", {});
  fill(host, el("div", { class: "bi-page" }, bar, chartHost, body, outside));

  // ---------------------------------------------------------------- chart of the picked series
  const cache = new Map<string, { points: Pt[]; note: string; src: string }>();
  const errs = new Map<string, string>();
  let chart: ReturnType<typeof linesChart> | null = null;
  let chartEls: { head: HTMLElement; box: HTMLElement; foot: HTMLElement } | null = null;
  async function points(id: string): Promise<void> {
    if (cache.has(id)) return;
    errs.delete(id);
    try {
      const d = await api<any>(`/api/series/${encodeURIComponent(id)}?${qs({ years: 25 })}`, { signal: s.v.signal, timeoutMs: 60_000 });
      const pts: Pt[] = (d.obs ?? []).filter((o: any) => o.value !== null).map((o: any) => [o.date, o.value]);
      if (!pts.length) throw new Error(d.error || t("sem observações", "no observations"));
      cache.set(id, { points: pts, note: "", src: d.source ?? "" });
    } catch (e: any) {
      if (e?.name === "AbortError") return;
      // the library's own history (up to 160 points) still draws it: FRED without a key, derived series
      try {
        const d = await api<any>(`/api/bi/library?${qs({ q: id, view: "charts" })}`, { signal: s.v.signal });
        const r: LibRow | undefined = d.groups.flatMap((g: any) => g.series).find((x: any) => x.id.toUpperCase() === id.toUpperCase());
        if (!r?.hist?.length) throw e;
        cache.set(id, { points: r.hist, note: t("histórico reduzido da biblioteca (até 160 pontos)", "the library's reduced history (up to 160 points)"), src: r.src ?? "" });
      } catch { errs.set(id, errText(e)); }
    }
  }
  const nameOf = (id: string) => { const r = find(id); return r ? libName(r) : id; };
  async function paintChart() {
    chartHost.hidden = !st.picked.length;
    if (!st.picked.length) return;
    if (!chartEls) {
      chartEls = { head: el("div", { class: "bi-tools" }), box: el("div", { class: "bi-chart" }), foot: el("div", {}) };
      fill(chartHost, chartEls.head, chartEls.box, chartEls.foot);
      chart = linesChart(s.v, chartEls.box);
    }
    const ids = st.picked.slice();
    drawHead(t("lendo…", "reading…"));
    await Promise.all(ids.map(points));
    if (!s.alive() || ids.join() !== st.picked.join()) return;
    const ok = ids.filter((id) => cache.has(id));
    const from = since(st.period);
    const lines: LineIn[] = ids.map((id) => ({ id, points: cache.has(id) ? overlay(cache.get(id)!.points, st.mode, from) : [] }));
    const last = lines.flatMap((l) => (l.points.length ? [l.points[l.points.length - 1][1]] : []));
    chart!.set(lines, st.mode === "level" ? Math.max(0, ...last.map(digitsOf)) : 2);
    const corr = ok.length === 2 ? changeCorr(overlay(cache.get(ok[0])!.points, "level", from), overlay(cache.get(ok[1])!.points, "level", from)) : null;
    drawHead(corr ? t(`correlação das variações ${num(corr.r, 2)} (n ${corr.n})`, `correlation of changes ${num(corr.r, 2)} (n ${corr.n})`) : "");
    const empty = lines.filter((l) => cache.has(l.id) && !l.points.length);
    fill(chartEls.foot,
      ...[...errs].filter(([id]) => ids.includes(id)).map(([id, m]) => el("div", { class: "bi-err" }, `${nameOf(id)}: ${m} `, el("button", { type: "button", class: "btn sm", onclick: () => { errs.delete(id); void paintChart(); } }, t("Tentar de novo", "Retry")))),
      empty.length ? el("div", { class: "bi-note" }, t(`Sem dados no período ou sem base para normalizar: ${empty.map((l) => nameOf(l.id)).join(", ")}`, `No data in the period, or no base to rebase on: ${empty.map((l) => nameOf(l.id)).join(", ")}`)) : null,
      srcLine({ source: [...new Set(ok.map((id) => cache.get(id)!.src).filter(Boolean))].join(" · ") || "—", date: ok.map((id) => cache.get(id)!.points.at(-1)![0]).sort().pop(), extra: [...new Set(ok.map((id) => cache.get(id)!.note).filter(Boolean))].join(" · ") }));
  }
  function drawHead(msg: string) {
    const two = st.picked.length === 2 ? st.picked : null;
    const b = (label: string, title: string, run: () => void, disabled = false) => el("button", { type: "button", class: "btn sm", title, disabled, onclick: run }, label);
    const minus = two ? calcCmd(two[0], two[1], "-") : null, over = two ? calcCmd(two[0], two[1], "/") : null;
    fill(chartEls!.head,
      el("span", { class: "bi-chips" }, ...st.picked.map((id, i) => el("span", { class: "bi-key" }, el("i", { style: { background: `var(--series-${(i % 8) + 1})` } }),
        el("button", { type: "button", class: "bi-lnk", title: `${id} · SERIES`, onclick: () => s.v.run(seriesCmd(id, find(id)?.freq)) }, nameOf(id)),
        el("button", { type: "button", class: "bi-x", "aria-label": t("Tirar do gráfico", "Remove from the chart"), onclick: () => toggle(id) }, "×")))),
      seg([["level", t("Nível", "Level")], ["100", t("Base 100", "Base 100")], ["z", "z"]].map(([k, l]) => ({ label: l, on: st.mode === k, run: () => { st.mode = k as OverlayMode; void paintChart(); } })), t("Escala", "Scale")),
      seg(PERIODS.map((p) => ({ label: p, on: st.period === p, run: () => { st.period = p; void paintChart(); } })), t("Período", "Period")),
      two ? b("a − b", t("Diferença das duas séries no CALC", "Difference of the two series in CALC"), () => s.v.run(`${minus} 10Y`), !minus) : null,
      two ? b("a ÷ b", t("Razão das duas séries no CALC", "Ratio of the two series in CALC"), () => s.v.run(`${over} 10Y`), !over) : null,
      el("button", { type: "button", class: "btn sm", onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, st.picked.map((id): MenuItem => ({ label: nameOf(id), checked: !!myNow() && hasPin(myNow()!.pins, { kind: "series", id }), run: () => void pinToggle({ kind: "series", id }).catch(() => { /* shown */ }) })), { plain: true }) }, t("Fixar ▾", "Pin ▾")),
      b(t("Limpar", "Clear"), t("Tirar todas do gráfico", "Remove all from the chart"), () => { st.picked = []; chart?.set([], 2); paintTable(); void paintChart(); }),
      el("span", { class: "bi-mut" }, msg));
  }
  function toggle(id: string, only = false) {
    st.picked = only ? (st.picked.length === 1 && st.picked[0] === id ? [] : [id]) : st.picked.includes(id) ? st.picked.filter((x) => x !== id) : [...st.picked, id].slice(-8);
    paintTable();
    void paintChart();
  }

  // ---------------------------------------------------------------- table
  let multi = false; // Ctrl / Shift held on the click that picked the row
  body.addEventListener("click", (e) => { multi = e.ctrlKey || e.metaKey || e.shiftKey; }, true);
  const cols = libCols({ picked: () => st.picked, toggle: (r) => toggle(r.id) });
  function paintTable() {
    const scroller = host.querySelector(".bi-page"), top = scroller?.scrollTop ?? 0;
    const shown = groups.filter((g) => g.series.length);
    let n = 1;
    const start = (g: any) => { const at = n; n += g.series.length; return at; };
    fill(body, ...(shown.length ? shown.map((g) => el("section", {}, secHead(`${L(g)} (${g.series.length})`, g.node === node ? null : () => s.go({ node: g.node, page: "home" }), t("Painel »", "Dashboard »")),
      el("div", { class: "bi-scroll" }, table<LibRow>(g.series, cols, { fit: true, kit: false, numbered: true, start: start(g), rowClass: (r) => (st.picked.includes(r.id) ? "sel" : ""),
        onRow: (r) => { s.select({ kind: "series", id: r.id, name: libName(r), freq: r.freq }); const add = multi; multi = false; toggle(r.id, !add); } }))))
      : [emptyLine(t("Nenhuma série da biblioteca com estes filtros.", "No library series matches these filters."))]));
    if (scroller) scroller.scrollTop = top;
  }
  libContext(s, body, find, nodeOf, (r) => [{ label: st.picked.includes(r.id) ? t("Tirar do gráfico", "Remove from the chart") : t("Adicionar ao gráfico", "Add to the chart"), run: () => toggle(r.id) }]);

  const path = () => `/api/bi/library?${qs({ node, q: st.q, freq: st.freq, prefix: st.prefix })}`;
  let firstChart = st.picked.length > 0;
  if (firstChart) void paintChart();
  const quiet = load<any>(s, body, path, t("a biblioteca", "the library"), (d) => {
    groups = d.groups;
    prefixes = d.prefixes ?? prefixes;
    // a series asked for on the command line comes in upper case: keep the library's own spelling
    st.picked = st.picked.map((id) => find(id)?.id ?? id);
    paintTable();
    if (firstChart) { firstChart = false; void paintChart(); }
    const rows = rowsNow(), bad = rows.filter((r) => r.error).length;
    s.status({ source: sources(rows), ingested: asOf(rows), base: t(`${d.total} séries${bad ? ` · ${bad} com erro` : ""}`, `${d.total} series${bad ? ` · ${bad} failing` : ""}`),
      badge: d.pending?.length ? "stale" : "fresh", badgeText: d.pending?.length ? t(`lendo ${d.pending.length}`, `reading ${d.pending.length}`) : t("atual", "fresh") });
  }, { again: (d) => d.pending?.length > 0 });
  s.setRefresh(quiet);
  s.setExport(() => tableExport(`BI_data_${node || "all"}`, groups.flatMap((g) => g.series.map((r: LibRow) => ({ ...r, industry: L(g) }))), [
    { key: "industry", label: t("Indústria", "Industry") }, { key: "id", label: "id" }, ...cols.filter((c) => !["_on", "spark"].includes(c.key)), { key: "prev_date", label: t("Data anterior", "Prior date") }, { key: "error", label: t("Erro", "Error") }] as Col<any>[]));
  s.setNumbers(null);

  // ---------------------------------------------------------------- tools line
  const input = el("input", { class: "field sm bi-in", placeholder: t("<filtrar séries>", "<filter series>"), spellcheck: "false", "aria-label": t("Filtrar séries", "Filter series") }) as HTMLInputElement;
  let timer: ReturnType<typeof setTimeout> | null = null;
  s.v.onDispose(() => { if (timer) clearTimeout(timer); });
  input.addEventListener("input", () => { if (timer) clearTimeout(timer); timer = setTimeout(() => { st.q = input.value.trim(); quiet(); }, 250); });
  input.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "Enter") void econ();
    if (e.key === "Escape") { input.value = ""; st.q = ""; quiet(); input.blur(); }
  });
  const paintBar = () => fill(bar, input,
    seg(FREQS.map(([k, pt, en]) => ({ label: t(pt, en), on: st.freq === k, run: () => { st.freq = k; paintBar(); quiet(); } })), t("Frequência", "Frequency")),
    drop(st.prefix || t("Todas as fontes", "All sources"), () => [{ label: t("Todas as fontes", "All sources"), checked: !st.prefix, run: () => { st.prefix = ""; paintBar(); quiet(); } },
      ...prefixes.map((p): MenuItem => ({ label: p, checked: st.prefix === p, run: () => { st.prefix = p; paintBar(); quiet(); } }))], t("Fonte", "Source")),
    el("button", { type: "button", class: "btn sm", title: t("Busca também no Ipeadata, SGS, FRED, Banco Mundial, DBnomics, Eurostat, OCDE…", "Also searches Ipeadata, SGS, FRED, World Bank, DBnomics, Eurostat, OECD…"), onclick: () => void econ() }, t("Buscar em outras fontes", "Search other sources")),
    el("button", { type: "button", class: "btn sm", onclick: () => s.go({ node, page: "charts" }) }, t("Galeria", "Gallery")),
    el("button", { type: "button", class: "btn sm", onclick: () => s.v.exportCsv?.() }, t("Exportar", "Export")));
  paintBar();

  async function econ() {
    const q = input.value.trim();
    if (q.length < 2) { toast(t("Digite o que buscar", "Type what to search for")); input.focus(); return; }
    fill(outside, secHead(t(`Outras fontes: "${q}"`, `Other sources: "${q}"`)), waitLine(t("as outras fontes", "the other sources")));
    try {
      const d = await api<any>(`/api/econ?${qs({ q })}`, { signal: s.v.signal, timeoutMs: 60_000 });
      if (!s.alive()) return;
      if (d.kind === "country") { fill(outside, secHead(t(`Outras fontes: "${q}"`, `Other sources: "${q}"`)), el("button", { type: "button", class: "btn sm", onclick: () => s.v.run(`ECON ${q.toUpperCase()}`) }, t(`Painel do país: ECON ${q}`, `Country panel: ECON ${q}`))); return; }
      const rows: any[] = (d.results ?? []).slice(0, 60);
      const bad = Object.entries(d.errors ?? {});
      const ecols: Col<any>[] = [{ key: "name", label: t("Série", "Series"), fmt: (x, r) => el("span", { "data-id": r.id, title: r.id }, x ?? r.id) }, { key: "source", label: t("Fonte", "Source"), width: "110px" }, { key: "freq", label: t("Freq.", "Freq."), width: "60px" },
        { key: "unit", label: t("Unidade", "Unit"), width: "110px" }, { key: "updated", label: t("Atualizada", "Updated"), width: "80px", fmt: (x) => date(x) },
        { key: "id", label: "", width: "118px", fmt: (_, r) => el("span", { class: "bi-chips" }, el("button", { type: "button", class: "btn sm", onclick: (e: Event) => { e.stopPropagation(); toggle(r.id); } }, t("Gráfico", "Chart")),
          el("button", { type: "button", class: "btn sm", onclick: (e: Event) => { e.stopPropagation(); void pinToggle({ kind: "series", id: r.id }).catch(() => { /* shown */ }); } }, t("Fixar", "Pin"))) }];
      fill(outside, secHead(t(`Outras fontes: "${q}" (${rows.length})`, `Other sources: "${q}" (${rows.length})`)),
        rows.length ? el("div", { class: "bi-scroll" }, table(rows, ecols, { fit: true, kit: false, onRow: (r) => s.v.run(seriesCmd(r.id, r.freq ?? "")) })) : emptyLine(t("Nenhuma série encontrada.", "No series found.")),
        ...bad.map(([k, m]) => el("div", { class: "bi-err" }, `${k}: ${bilingual(String(m))}`)));
    } catch (e: any) {
      if (e?.name !== "AbortError" && s.alive()) fill(outside, secHead(t("Outras fontes", "Other sources")), errLine(e, () => void econ()));
    }
  }
}

// ------------------------------------------------------------------ Key Data (full list)

export function keydataPage(s: Screen, host: HTMLElement) {
  const { node } = s.where;
  const st = { sort: "date", freq: "" };
  const bar = el("div", { class: "bi-tools" }), body = el("div", {});
  fill(host, el("div", { class: "bi-page" }, secHead(`Key Data: ${nodeName(s, node) || t("todas as indústrias", "all industries")}`), bar, body));
  let rows: KD[] = [];
  const g = lang();
  const cols: Col<KD>[] = [
    { key: "date", label: t("Data", "Date"), num: true, width: "60px", fmt: (x, r) => obsDate(x, r.freq, g), title: (r) => date(r.date) },
    { key: "name", label: t("Manchete", "Headline"), raw: kdText, fmt: (_, r) => el("span", { "data-id": r.id }, kdText(r)), title: (r) => `${kdText(r)}\n${r.id} · ${r.src ?? ""}` },
    { key: "prev", label: t("Anterior", "Prior"), num: true, width: "74px", fmt: (x) => fig(x, g) },
    { key: "chg", label: t("Var.", "Chg"), num: true, width: "68px", fmt: (x, r) => change(x, r.chg_kind, g), cls: (x, r) => moveClass(x, r.good) },
    { key: "yoy", label: t("12 m", "YoY"), num: true, width: "68px", fmt: (x, r) => change(x, r.yoy_kind, g), cls: (x, r) => moveClass(x, r.good) },
    { key: "z", label: "z", num: true, width: "42px", fmt: (x) => (x === null ? "—" : num(x, 1)), cls: (x) => (Math.abs(x ?? 0) >= 2 ? "bi-hot" : ""), headTitle: t("Variação ÷ desvio-padrão das 60 anteriores", "Change ÷ standard deviation of the previous 60") },
    { key: "node", label: t("Indústria", "Industry"), width: "124px", raw: (r) => nodeName(s, r.node), fmt: (x) => nodeName(s, x) },
    { key: "src", label: t("Fonte", "Source"), width: "92px" },
  ];
  const quiet = load<any>(s, body, () => `/api/bi/keydata?${qs({ node, limit: 200, sort: st.sort, freq: st.freq })}`, "Key Data", (d) => {
    rows = d.rows;
    const errs = Object.entries(d.errors ?? {});
    fill(body, d.pending?.length ? el("div", { class: "bi-wait" }, t(`Lendo ${d.pending.length} séries em segundo plano…`, `Reading ${d.pending.length} series in the background…`)) : null,
      rows.length ? el("div", { class: "bi-scroll" }, table(rows, cols, { fit: true, numbered: true, onRow: (r) => { s.select({ kind: "series", id: r.id, name: kdName(r), freq: r.freq }); s.v.run(seriesCmd(r.id, r.freq)); } })) : emptyLine(t("Nenhuma série com dados.", "No series with data.")),
      errs.length ? el("details", { class: "bi-det" }, el("summary", {}, t(`${errs.length} séries sem dados`, `${errs.length} series without data`)), ...errs.map(([id, m]) => el("div", { class: "bi-err" }, `${id}: ${bilingual(String(m))}`))) : null,
      d.meta?.rules ? note(L(d.meta.rules)) : null);
    s.status({ source: sources(rows), ingested: d.meta?.as_of ?? null, base: t(`${d.total} séries`, `${d.total} series`), badge: d.meta?.stale || d.pending?.length ? "stale" : "fresh",
      badgeText: d.pending?.length ? t(`lendo ${d.pending.length}`, `reading ${d.pending.length}`) : d.meta?.stale ? t("desatualizado", "stale") : t("atual", "fresh") });
  }, { again: (d) => d.pending?.length > 0 });
  body.oncontextmenu = (e: MouseEvent) => {
    const id = (e.target as HTMLElement).closest("tr")?.querySelector<HTMLElement>("[data-id]")?.dataset.id;
    const r = rows.find((x) => x.id === id);
    if (r) menuAt(e, seriesMenu(s, { id: r.id, name: kdName(r), freq: r.freq, node: r.node }));
  };
  const paintBar = () => fill(bar,
    seg([["date", t("Mais recentes", "Newest")], ["z", t("Maior |z|", "Largest |z|")], ["node", t("Por indústria", "By industry")]].map(([k, l]) => ({ label: l, on: st.sort === k, run: () => { st.sort = k; paintBar(); quiet(); } })), t("Ordem", "Order")),
    seg(FREQS.map(([k, pt, en]) => ({ label: t(pt, en), on: st.freq === k, run: () => { st.freq = k; paintBar(); quiet(); } })), t("Frequência", "Frequency")),
    el("button", { type: "button", class: "btn sm", onclick: () => s.go({ node, page: "data" }) }, t("Biblioteca de dados", "Data Library")));
  paintBar();
  s.setRefresh(quiet);
  s.setExport(() => tableExport(`BI_keydata_${node || "all"}`, rows, [{ key: "id", label: "id" }, { key: "value", label: t("Valor", "Value") }, { key: "unit", label: t("Unidade", "Unit"), raw: (r) => t(r.unit, r.unit_en) }, ...cols, { key: "prev_date", label: t("Data anterior", "Prior date") }]));
}

// ------------------------------------------------------------------ BI Surveys

export function surveysPage(s: Screen, host: HTMLElement) {
  const body = el("div", {});
  fill(host, el("div", { class: "bi-page" }, body));
  const quiet = load<any>(s, body, "/api/bi/surveys", t("as pesquisas de expectativas", "the surveys"), (d) => {
    const all: LibRow[] = d.groups.flatMap((g: any) => g.series);
    let n = 0;
    const order: (() => void)[] = [];
    fill(body, ...d.groups.map((g: any) => el("section", {},
      secHead(L(g), g.cmd ? () => s.v.run(g.cmd) : null, g.cmd ? `${g.cmd} »` : undefined),
      g.error ? el("div", { class: "bi-err" }, bilingual(g.error)) : null,
      g.focus ? focusTable(s, g.focus) : null,
      g.series.length ? el("div", { class: "bi-gal" }, ...g.series.map((x: LibRow) => {
        const run = () => s.v.run(seriesCmd(x.id, x.freq));
        const menu = () => seriesMenu(s, { id: x.id, name: libName(x), freq: x.freq });
        const no = ++n;
        order.push(run);
        return el("div", { class: "bi-card", role: "button", tabindex: "0", onclick: run, onkeydown: (e: KeyboardEvent) => rowKey(e, run, menu), oncontextmenu: (e: MouseEvent) => menuAt(e, menu()), title: `${x.id}\n${x.src ?? ""}` },
          el("div", { class: "bi-cardt" }, el("span", { class: "bi-rn" }, `${no})`), ` ${libName(x)}`),
          el("div", { class: "bi-cardv" }, el("b", {}, x.pending ? t("lendo…", "reading…") : fig(x.last, lang())), ` ${t(x.unit, x.unit_en)} `, el("span", { class: moveClass(x.chg, x.good) }, change(x.chg, x.chg_kind, lang())), ` · ${obsDate(x.date, x.freq, lang())}`),
          x.hist && x.hist.length > 1 ? figure(s.v, { kind: "line", x: x.hist.map((p) => p[0]), series: [{ name: libName(x), values: x.hist.map((p) => p[1]) }], unit: t(x.unit, x.unit_en), freq: x.freq, height: 86, foot: x.src ?? "—" })
            : x.error ? el("div", { class: "bi-err" }, bilingual(x.error)) : null);
      })) : null)),
      secHead(t("Não cobertas", "Not covered")), ...d.missing.map((m: any) => note(L(m))));
    s.setNumbers((k) => (order[k - 1] ? (order[k - 1](), true) : false));
    s.setExport(() => ({ name: "BI_surveys", header: ["id", t("série", "series"), t("último", "last"), t("unidade", "unit"), t("data", "date"), t("variação", "change"), t("fonte", "source")], rows: all.map((x) => [x.id, libName(x), x.last, t(x.unit, x.unit_en), x.date, x.chg, x.src]) }));
    s.status({ source: sources([...all, { src: d.groups.find((g: any) => g.focus)?.focus.source ?? null }]), ingested: asOf(all), base: t(`${all.length} séries`, `${all.length} series`),
      badge: d.pending?.length ? "stale" : "fresh", badgeText: d.pending?.length ? t(`lendo ${d.pending.length}`, `reading ${d.pending.length}`) : t("atual", "fresh") });
  }, { again: (d) => d.pending?.length > 0, timeoutMs: 90_000 });
  s.setRefresh(quiet);
}

function focusTable(s: Screen, f: any): HTMLElement {
  const g = lang();
  const rows = f.rows.filter((r: any) => r.main).slice(0, 8);
  const years: string[] = f.years.slice(0, 3);
  return el("div", { class: "bi-scroll" },
    table(rows, [{ key: "label", label: t("Mediana (Focus)", "Median (Focus)"), fmt: (x) => t(x[0], x[1]), raw: (r: any) => t(r.label[0], r.label[1]) },
      ...years.flatMap((y): Col<any>[] => [
        { key: `n${y}`, label: y, num: true, width: "66px", raw: (r) => r.cells[y]?.now, fmt: (_, r) => fig(r.cells[y]?.now, g, 2), title: (r) => (r.cells[y] ? t(`${r.cells[y].resp} respostas`, `${r.cells[y].resp} answers`) : undefined) },
        { key: `w${y}`, label: t("4 sem", "4 wk"), num: true, width: "60px", headTitle: t("há 4 semanas", "4 weeks ago"), raw: (r) => r.cells[y]?.w4, fmt: (_, r) => fig(r.cells[y]?.w4, g, 2) }])] as Col<any>[],
      { fit: true, kit: false, onRow: (r: any) => s.v.run(`FOCUS ${r.key}`) }),
    srcLine({ source: f.source, date: date(f.date), at: f.ingested_at, stale: f.stale }));
}

// ------------------------------------------------------------------ search results

export function searchPage(s: Screen, host: HTMLElement) {
  const q = s.where.arg.join(" ").toLowerCase();
  const top = el("div", {}), list = el("div", {});
  fill(host, el("div", { class: "bi-page" }, secHead(t(`Busca: "${q}"`, `Search: "${q}"`)), top, list));
  if (!q) { fill(top, emptyLine(t("Digite no campo de busca à esquerda.", "Type in the search field at the left."))); return; }
  let jumps: (() => void)[] = [];
  let rows: Item[] = [];
  const open = (n: number) => { if (jumps[n - 1]) { jumps[n - 1](); return true; } const i = n - 1 - jumps.length; if (rows[i]) { s.open(rows, i); return true; } return false; };
  const draw = () => fill(list, secHead(t(`Pesquisa (${total})`, `Research (${total})`)), ...(rows.length ? rows.map((_, i) => itemRow(s, rows, i, jumps.length + i + 1, { full: true })) : [emptyLine(t("Nenhum item com estas palavras nos últimos 400 dias.", "No item with these words in the last 400 days."))]),
    rows.length < total ? el("button", { type: "button", class: "bi-more bi-rest", onclick: () => void more() }, t(`mais ${total - rows.length} »`, `${total - rows.length} more »`)) : null);
  let total = 0;
  const row = (n: number, label: string, extra: string, run: () => void, menu?: () => MenuItem[], sec?: string) => el("div", { class: "bi-row", role: "button", tabindex: "0", "data-sec": sec, onclick: run, onkeydown: (e: KeyboardEvent) => rowKey(e, run, menu),
    oncontextmenu: menu ? (e: MouseEvent) => menuAt(e, menu()) : undefined }, el("span", { class: "bi-rn" }, `${n})`), el("span", { class: "bi-rt" }, label), el("span", { class: "bi-rtime" }, extra));
  load<any>(s, top, `/api/bi/search?${qs({ q, limit: 12 })}`, t("indústrias, séries e empresas", "industries, series and companies"), (d) => {
    jumps = [];
    const add = (f: () => void) => { jumps.push(f); return jumps.length; };
    fill(top,
      d.nodes.length ? secHead(t("Indústrias", "Industries")) : null,
      ...d.nodes.map((n: any) => { const f = () => s.go({ node: n.id, page: "home" }); return row(add(f), L(n), "", f); }),
      d.series.length ? secHead(t("Dados", "Data")) : null,
      ...d.series.map((x: any) => { const f = () => s.v.run(seriesCmd(x.id)); return row(add(f), t(x.label, x.label_en), x.id, f, () => seriesMenu(s, { id: x.id, name: t(x.label, x.label_en), freq: "", node: x.node })); }),
      d.companies.length ? secHead(t("Empresas", "Companies")) : null,
      ...d.companies.map((c: any) => { const f = () => s.v.run(`${c.id} DESC`); return row(add(f), `${c.id} ${c.name ?? ""}`, nodeName(s, c.node), f, () => companyMenu(s, c.id, c.name ?? ""), c.id); }),
      !d.nodes.length && !d.series.length && !d.companies.length ? emptyLine(t("Nenhuma indústria, série ou empresa com estas palavras.", "No industry, series or company matches these words.")) : null);
    if (rows.length) draw();
  }, { side: true });
  async function more() {
    try {
      const d = await api<any>(`/api/bi/research?${qs({ view: "all", q: q.replace(/\s+/g, ";"), days: 400, limit: 60, offset: rows.length, lang: researchLang() })}`, { signal: s.v.signal });
      if (!s.alive()) return;
      rows = [...rows, ...d.items];
      total = d.total;
      draw();
      s.status({ source: t(`${d.meta?.feeds?.enabled ?? "—"} feeds públicos`, `${d.meta?.feeds?.enabled ?? "—"} public feeds`), ingested: d.meta?.as_of ?? null, base: t(`${total} itens para "${q}"`, `${total} items for "${q}"`), badge: d.meta?.stale ? "stale" : "fresh", badgeText: d.meta?.stale ? t("desatualizado", "stale") : t("atual", "fresh") });
    } catch (e: any) {
      if (e?.name === "AbortError" || !s.alive()) return;
      fill(list, errLine(e, () => void more()));
      s.status({ source: t("feeds públicos", "public feeds"), base: errText(e), badge: "error", badgeText: t("erro", "error") });
    }
  }
  fill(list, waitLine(t("a pesquisa", "the research")));
  void more();
  s.setNumbers(open);
  s.setExport(() => itemsExport(s, "BI_search", rows));
  s.setRefresh(() => { rows = []; return more(); });
  onMy(s.v, () => { if (s.alive() && rows.length) draw(); });
}
