// SETOR: a B3 sector at a glance (worker sectorpanel.py) — IBrA members of the sector (one class per company),
// P/L, EV/EBITDA, P/VP, DY and ROE from the COMP pipeline, a box per multiple with the quartiles, a ranking by
// the average oriented percentile, and the ROE × P/VP scatter with the sector's fitted line.
import { api, qs } from "../api";
import { register } from "../command";
import { big, num, pct, t } from "../format";
import type { View } from "../types";
import { el, emptyState, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import "./sector.css";

const SVG = "http://www.w3.org/2000/svg";
type Multiple = { key: string; pt: string; en: string; kind: string; higher_is_better: boolean };

const fmtM = (m: Multiple, x: number | null | undefined) => (x == null ? "—" : m.kind === "pct" ? pct(x, 1) : `${num(x, 1)}x`);
const label = (m: Multiple) => t(m.pt, m.en);

function svg(w: number, h: number, cls: string): SVGSVGElement {
  const s = document.createElementNS(SVG, "svg");
  s.setAttribute("viewBox", `0 0 ${w} ${h}`);
  s.setAttribute("class", cls);
  return s;
}

function add(parent: SVGElement, tag: string, attrs: Record<string, string | number>, text?: string): SVGElement {
  const e = document.createElementNS(SVG, tag);
  for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
  if (text != null) e.textContent = text;
  parent.append(e);
  return e;
}

/** One horizontal box (min, q1, median, q3, max) with every company as a tick and the highlighted one as a dot. */
function boxPlot(m: Multiple, b: any, rows: any[], highlight: string | null): HTMLElement {
  const w = 300, h = 34, pad = 8;
  const s = svg(w, h, "sec-box");
  if (!b.n) return el("div", { class: "sec-boxrow" }, el("span", { class: "sec-boxl" }, label(m)), el("span", { class: "muted" }, t("sem dados", "no data")));
  const span = b.max - b.min || Math.abs(b.max) || 1;
  const X = (x: number) => pad + ((x - b.min) / span) * (w - 2 * pad);
  add(s, "line", { x1: X(b.min), x2: X(b.max), y1: 17, y2: 17, class: "whisker" });
  add(s, "rect", { x: X(b.q1), y: 8, width: Math.max(1, X(b.q3) - X(b.q1)), height: 18, class: "iqr" });
  add(s, "line", { x1: X(b.median), x2: X(b.median), y1: 6, y2: 28, class: "median" });
  for (const r of rows) {
    if (r[m.key] == null) continue;
    const dot = add(s, "circle", { cx: X(r[m.key]), cy: 17, r: r.ticker === highlight ? 4.5 : 2.2, class: r.ticker === highlight ? "hl" : "pt" });
    add(dot, "title", {}, `${r.ticker}: ${fmtM(m, r[m.key])}`);
  }
  return el("div", { class: "sec-boxrow" },
    el("span", { class: "sec-boxl", title: m.higher_is_better ? t("maior é melhor", "higher is better") : t("menor é melhor", "lower is better") },
       `${label(m)} ${m.higher_is_better ? "↑" : "↓"}`),
    s,
    el("span", { class: "sec-boxv" }, `${t("mediana", "median")} ${fmtM(m, b.median)} · ${t("Q1–Q3", "Q1–Q3")} ${fmtM(m, b.q1)}–${fmtM(m, b.q3)} · n=${b.n}`));
}

/** ROE (x) × P/VP (y), the OLS line and ticker labels. */
function scatter(rows: any[], fit: any, highlight: string | null): SVGSVGElement {
  const w = 460, h = 300, padL = 40, padB = 28, padT = 10, padR = 12;
  const s = svg(w, h, "sec-scatter");
  const pts = rows.filter((r) => r.roe != null && r.pvp != null);
  const xs = pts.map((r) => r.roe), ys = pts.map((r) => r.pvp);
  const x0 = Math.min(0, ...xs), x1 = Math.max(...xs, 0.01), y0 = 0, y1 = Math.max(...ys, 0.5) * 1.1;
  const X = (x: number) => padL + ((x - x0) / (x1 - x0 || 1)) * (w - padL - padR);
  const Y = (y: number) => padT + ((y1 - y) / (y1 - y0 || 1)) * (h - padT - padB);
  add(s, "line", { x1: padL, x2: w - padR, y1: Y(0), y2: Y(0), class: "axis" });
  add(s, "line", { x1: X(Math.max(x0, 0)), x2: X(Math.max(x0, 0)), y1: padT, y2: h - padB, class: "axis" });
  for (const f of [0.25, 0.5, 0.75, 1]) {
    const yv = y1 * f, xv = x0 + (x1 - x0) * f;
    add(s, "text", { x: padL - 4, y: Y(yv) + 3, class: "tick", "text-anchor": "end" }, num(yv, 1));
    add(s, "text", { x: X(xv), y: h - padB + 12, class: "tick", "text-anchor": "middle" }, pct(xv, 0));
  }
  add(s, "text", { x: w - padR, y: h - 4, class: "axlabel", "text-anchor": "end" }, "ROE →");
  add(s, "text", { x: padL + 4, y: padT + 8, class: "axlabel" }, "↑ P/VP");
  if (fit) {
    const ya = fit.intercept + fit.slope * x0, yb = fit.intercept + fit.slope * x1;
    add(s, "line", { x1: X(x0), y1: Y(ya), x2: X(x1), y2: Y(yb), class: "fit" });
  }
  for (const r of pts) {
    const hl = r.ticker === highlight;
    const c = add(s, "circle", { cx: X(r.roe), cy: Y(r.pvp), r: hl ? 5 : 3.2, class: hl ? "hl" : "pt" });
    add(c, "title", {}, `${r.ticker} — ROE ${pct(r.roe, 1)} · P/VP ${num(r.pvp, 2)}`);
    const right = X(r.roe) > w * 0.85;  // labels near the right edge go on the left of the dot
    add(s, "text", { x: X(r.roe) + (right ? -5 : 5), y: Y(r.pvp) - 4, class: hl ? "lbl hl" : "lbl", "text-anchor": right ? "end" : "start" }, r.ticker);
  }
  return s;
}

function rankCols(ms: Multiple[]): Col<any>[] {
  return [
    { key: "rank", label: "#", num: true, fmt: (x) => (x == null ? "—" : x), width: "40px" },
    { key: "ticker", label: "Ticker", width: "70px" },
    { key: "name", label: t("Nome", "Name") },
    { key: "subsector", label: t("Subsetor", "Subsector"), fmt: (x) => x ?? "—" },
    ...ms.map((m) => ({ key: m.key, label: label(m), num: true, width: "78px", fmt: (x: any) => fmtM(m, x),
                        title: (r: any) => (r[`pct_${m.key}`] == null ? undefined : `${t("percentil no setor", "sector percentile")} ${pct(r[`pct_${m.key}`], 0)}`) }) as Col<any>),
    { key: "score", label: t("Nota", "Score"), num: true, width: "64px", fmt: (x) => (x == null ? "—" : num(x * 100, 0)),
      headTitle: t("Média dos percentis orientados (100 = melhor do setor em todos os múltiplos); exige 3 múltiplos", "Mean oriented percentile (100 = best in the sector on every multiple); needs 3 multiples") },
    { key: "pvp_residual", label: t("Resíduo P/VP", "P/B residual"), num: true, width: "92px", fmt: (x) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, 2)}`),
      headTitle: t("P/VP − P/VP da reta do setor para o mesmo ROE (negativo = barato para o ROE)", "P/B − sector line's P/B at the same ROE (negative = cheap for its ROE)") },
    { key: "market_cap", label: t("Valor de mercado", "Market cap"), num: true, width: "110px", fmt: (x) => big(x) },
    { key: "weight", label: t("Peso IBrA", "IBrA weight"), num: true, width: "78px", fmt: (x) => (x == null ? "—" : pct(x, 2)) },
  ];
}

function sectorChips(v: View, sectors: any[], current?: string) {
  v.tool.replaceChildren(el("div", { class: "chips" }, ...sectors.map((s) => el("button", { class: `chip ${s.id === current ? "on" : ""}`, title: `${s.count} ${t("empresas", "companies")}`,
                                                                                  onclick: () => v.retail([s.id.toUpperCase()]) }, t(s.pt, s.en)))));
}

register({
  name: "SETOR",
  aliases: ["SECT"],
  title: ["Painel setorial", "Sector panel"],
  examples: ["SETOR", "SETOR PETR4", "SETOR FINANCEIRO", "SETOR UTILIDADE PUBLICA"],
  usage: "SETOR [<setor>|<TICKER>]",
  help: [
    "Painel do setor B3. Sem argumento, lista os setores; com um ticker, abre o setor dele (destacado); com um nome (ex.: FINANCEIRO, UTILIDADE PUBLICA, ou parte do nome), o setor. Membros: carteira do dia do IBrA com a classificação setorial da própria B3 (mesmos nomes do MMAP e do agrupamento 'Setor' do W), uma classe por empresa (a de maior peso). Múltiplos P/L, EV/EBITDA, P/VP, DY e ROE do mesmo cálculo do COMP (brapi Pro; calculados internamente quando a brapi só traz os insumos; múltiplos não positivos ficam nulos). Para cada múltiplo: caixa com mínimo, quartis, mediana e máximo, e o percentil de cada empresa no setor. Nota = média dos percentis orientados (P/L, EV/EBITDA e P/VP baixos e DY e ROE altos são melhores), com pelo menos 3 múltiplos. Dispersão ROE × P/VP com a reta do setor (MQO): abaixo da reta = barato para o ROE que entrega. Requer token brapi Pro.",
    "B3 sector panel. With no argument it lists the sectors; with a ticker it opens that ticker's sector (highlighted); with a name (e.g. FINANCEIRO, UTILIDADE PUBLICA, or part of a name) that sector. Members: the IBrA portfolio of the day with B3's own sector classification (the same names as MMAP and W's 'Sector' grouping), one class per company (the larger weight). P/E, EV/EBITDA, P/B, DY and ROE from the same computation as COMP (brapi Pro; computed in-house when brapi has only the inputs; non-positive multiples are null). Per multiple: a box with minimum, quartiles, median and maximum, and each company's percentile in the sector. Score = mean oriented percentile (low P/E, EV/EBITDA and P/B and high DY and ROE are better), with at least 3 multiples. ROE × P/B scatter with the sector's OLS line: below the line = cheap for the ROE it delivers. Needs a brapi Pro token.",
  ],
  async render(v) {
    const q = v.ctx.tails.join(" ").trim();
    loading(v, t("carteira IBrA (B3) e fundamentos (brapi Pro)", "IBrA portfolio (B3) and fundamentals (brapi Pro)"));
    try {
      const d = await api(`/api/sectorpanel?${qs({ q })}`, { signal: v.signal, timeoutMs: 90_000 });
      sectorChips(v, d.sectors, d.sector?.id);
      if (!q) return sectorList(v, d);
      render(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

function sectorList(v: View, d: any) {
  if (!d.sectors.length) return emptyState(v, "Nenhum setor na carteira do IBrA", "No sector in the IBrA portfolio");
  const cols: Col<any>[] = [
    { key: "pt", label: t("Setor", "Sector"), fmt: (_, r) => t(r.pt, r.en) },
    { key: "count", label: t("Empresas", "Companies"), num: true, width: "90px" },
  ];
  v.subtitle(t("setores B3", "B3 sectors"));
  v.body.replaceChildren(el("div", { class: "sect" }, t("Setores B3 (IBrA, uma classe por empresa) — clique para abrir", "B3 sectors (IBrA, one class per company) — click to open")),
                         table(d.sectors, cols, { sortable: true, onRow: (r) => v.retail([r.id.toUpperCase()]) }));
  v.status({ source: d.source, ingested: d.ingested_at, ...sourceBadge(d.source, d.ingested_at, 6 * 60, d.stale) });
}

function render(v: View, d: any) {
  const ms: Multiple[] = d.multiples;
  const cols = rankCols(ms);
  const rows = [...d.rows].sort((a, b) => (a.rank ?? 1e9) - (b.rank ?? 1e9) || a.ticker.localeCompare(b.ticker));
  const withData = rows.filter((r) => r.has_data).length;
  v.subtitle(t(d.sector.pt, d.sector.en));
  v.body.replaceChildren(
    el("div", { class: "sec-chips" },
      el("span", { class: "covchip" }, `${t(d.sector.pt, d.sector.en)}`),
      el("span", { class: "covchip" }, `${rows.length} ${t("empresas", "companies")} · ${withData} ${t("com fundamentos", "with fundamentals")}`),
      d.fit ? el("span", { class: "covchip", title: t("P/VP = a + b·ROE (MQO no setor)", "P/B = a + b·ROE (OLS in the sector)") },
                 `P/VP = ${num(d.fit.intercept, 2)} ${d.fit.slope >= 0 ? "+" : "−"} ${num(Math.abs(d.fit.slope), 2)}·ROE · R² ${num(d.fit.r2, 2)}`) : null,
      d.missing.length ? el("span", { class: "covchip sec-warn", title: d.missing.join(", ") }, `${d.missing.length} ${t("sem dados na brapi", "without brapi data")}`) : null,
      d.errors.length ? el("span", { class: "covchip sec-warn", title: d.errors.join("\n") }, t("erros na fonte", "source errors")) : null),
    el("div", { class: "sec-top" },
      el("div", { class: "sec-card" }, el("div", { class: "sect" }, t("Distribuição dos múltiplos", "Multiples distribution")),
         ...ms.map((m) => boxPlot(m, d.boxes[m.key], rows, d.highlight))),
      el("div", { class: "sec-card" }, el("div", { class: "sect" }, "ROE × P/VP"), scatter(rows, d.fit, d.highlight))),
    sectorBrapi(v, d, rows),
    el("div", { class: "sect" }, t("Ranking (nota = média dos percentis orientados)", "Ranking (score = mean oriented percentile)")),
    table(rows, cols, { sortable: true, onRow: (r) => v.link(r.ticker), rowClass: (r) => (r.ticker === d.highlight ? "sec-hlrow" : r.has_data ? "" : "sec-nodata") }));
  v.setExport(() => tableExport(`setor_${d.sector.id}`, rows, cols));
  v.status({ source: d.members_source === d.source ? d.source : `${d.members_source} + ${d.source}`, ingested: d.ingested_at, base: t("múltiplos como no COMP", "multiples as in COMP"),
             ...sourceBadge(d.source, d.ingested_at, 24 * 60, d.stale) });
}

function sectorBrapi(v: View, d: any, members: { ticker: string }[]) {
  const medianHost = el("div", { class: "note", "aria-live": "polite" });
  const crowdHost = el("div", { class: "note", "aria-live": "polite" });
  const revenueHost = el("div", { class: "note", "aria-live": "polite" });
  const unavailable = t("Dados brapi indisponíveis.", "brapi data unavailable.");
  const activity = el("select", { class: "field sm", "aria-label": t("Atividade de receita", "Revenue activity") },
    el("option", { value: "" }, t("Comparar receita por atividade", "Compare revenue by activity")));
  const cmd = (label: string, command: string) => el("button", { type: "button", class: "btn sm", onclick: () => v.run(command) }, label);
  const panel = el("details", {}, el("summary", { class: "sect" }, t("Dados setoriais (brapi)", "Sector data (brapi)")),
    medianHost, crowdHost, el("div", { class: "chips" }, activity, cmd("SEGM", "SEGM LIST"), cmd("CROWD", "CROWD BRASIL")), revenueHost);
  async function medians() {
    const pending = new Set(members.map((r) => r.ticker));
    const metrics: Record<string, number>[] = [];
    for (let page = 1; page <= 20 && pending.size; page++) {
      const response = await api("/api/stocks/screener?" + qs({ page, limit: 100 }), { signal: v.signal });
      for (const row of response.results) if (pending.delete(row.symbol)) metrics.push(row.metrics ?? {});
      if (!response.pagination?.hasMore) break;
    }
    const formatted = ([key, label]: [string, string]) => {
      const xs = metrics.map((r) => r[key]).filter(Number.isFinite).sort((a, b) => a - b);
      const n = xs.length;
      const value = n ? (xs[Math.floor((n - 1) / 2)] + xs[Math.floor(n / 2)]) / 2 : null;
      return label + " " + (key === "trailingPE" ? num(value, 2) : pct(value, 2)) + " (" + n + ")";
    };
    medianHost.textContent = t("Medianas da amostra IBrA (n por indicador)", "IBrA sample medians (n per metric)") + " | " +
      ([["trailingPE", "P/L"], ["dividendYield", "DY"], ["returnOnEquity", "ROE"]] as [string, string][]).map(formatted).join(" | ");
  }
  async function crowding() {
    const response = await api("/api/fundsv2/crowding?region=brazil", { signal: v.signal });
    const normalize = (s: string) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z]/g, "");
    const row = (response.data?.sectors ?? []).find((r: { sector: string }) => [d.sector.id, d.sector.pt, d.sector.en]
      .some((key) => normalize(key) === normalize(r.sector ?? "")));
    crowdHost.textContent = row ? t("Fundos CVM", "CVM funds") + " | R$ " + big(row.value) + " | " +
      t("Saldo", "Net flow") + " R$ " + big(row.flow_value) : t("Setor sem correspondência em CROWD.", "No matching sector in CROWD.");
  }
  async function activities() {
    const response = await api("/api/revenue-sources/activities", { signal: v.signal });
    for (const r of response.activities ?? []) if (r.comparable) activity.append(el("option", { value: r.code }, r.label));
  }
  let opened = false;
  panel.addEventListener("toggle", () => {
    if (opened || !panel.open) return;
    opened = true;
    for (const [load, host] of [[medians, medianHost], [crowding, crowdHost], [activities, revenueHost]] as const) {
      void load().catch(() => { if (!v.signal.aborted) host.textContent = unavailable; });
    }
  });
  activity.addEventListener("change", async () => {
    const code = activity.value;
    revenueHost.replaceChildren();
    if (!code) return;
    try {
      const response = await api("/api/revenue-sources/compare?" + qs({ activity: code }), { signal: v.signal });
      if (v.signal.aborted || activity.value !== code) return;
      const rows = (response.issuers ?? []).slice(0, 3).map((r: any) => r.name + " " + pct(r.latestGrowth, 1));
      revenueHost.replaceChildren(rows.join(" | ") || t("Sem emissores.", "No issuers."),
        cmd("SEGM", "SEGM ATV " + code));
    } catch {
      if (!v.signal.aborted && activity.value === code) revenueHost.textContent = unavailable;
    }
  });
  return panel;
}
