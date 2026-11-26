// LINE: Global Commodity Flows. A page (Browse > Select Page) is a diagram of nodes and arrows with the published figure on each
// arrow (worker gasflows.py); a click on a hub or flow opens its Related Functions (DES, HP, GIP3, GP, SEAG). Flows that are
// securities (EGT*.IDX) open the security's own functions; the others open the same views inside this panel.
import { AreaSeries, HistogramSeries, LineSeries, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { cssVar, onThemeChange } from "../design/theme";
import { date as fmtDate, dateTime, num, signClass, t } from "../format";
import type { MenuItem } from "../menus";
import { actBtn, head, menuAct, numberKeys, pickField, redBar, tabsRow } from "../screen";
import type { View } from "../types";
import { el, fill, sourceBadge, table, tableExport, type Col } from "../ui";
import { makeChart } from "./charts";
import { band, dateKind, flowText, graphBoxes, gridBoxes, hubRows, lanes, pairBoxes, seasonal, segment, strokeOf, type Box, type FlowEdge, type FlowNode, type Label } from "./line-core";
import { seg, svgBox } from "./macrokit";
import "./line.css";

interface Page {
  id: string; title: Label; where: Label[]; nodes: FlowNode[]; edges: FlowEdge[]; unit: string | Label; freq: string; date: string; layout: "graph" | "pairs" | "grid"; dated: boolean; small?: boolean;
  source: string; url: string; ingested_at: string | null; stale: boolean; published?: string | null; notes: Label[]; products?: [string, string, string][]; product?: string; dset?: string;
  coverage?: { reported: number; active: number; confirmed: number };
}
interface Tree { tree: { label: Label; groups: { label: Label; pages: { id: string; label: Label }[] }[] }[]; pages: string[] }
interface Hist { edge: string; dates: string[]; values: number[]; unit: string | Label; freq: string; source: string; url: string; ingested_at: string | null; stale: boolean; errors: string[]; pending: number[]; dropped: number; partial?: number; legs: string[]; note: Label | null }

const L = (x: Label | string | null | undefined) => (Array.isArray(x) ? t(x[0], x[1]) : x ?? "");
const REFRESH_MS = 30 * 60_000;
const PAGE_IDS = ["EUGAS", "EUHUBS", "EUSTOR", "EULNG", "EUPOWER", "GBPOWER", "USGAS", "USLNG", "PADD", "USCRUDE", "BRAG", "APACLNG", "SOY", "CORN", "WHEAT", "CRUDE", "LNG", "REFINED", "COAL", "IRON", "COPPER", "CHOKE"];
const DSET_OF: Record<string, string> = { EUGAS: "DSET EUGAS", EUHUBS: "DSET EUGAS", EUSTOR: "DSET EUSTO", EULNG: "DSET EULNG", EUPOWER: "DSET EUPOW", USGAS: "DSET NGTR", USLNG: "DSET LNGJ", PADD: "DSET PADD", USCRUDE: "DSET CRDF", BRAG: "DSET COMEX",
  CHOKE: "DSET CHOKE", SOY: "DSET OILSEEDS", CORN: "DSET GRAINS", WHEAT: "DSET GRAINS" };
const PRICE_OF: Record<string, [string, string][]> = { EUGAS: [["CCRV TTF", "TTF"]], EUHUBS: [["CCRV TTF", "TTF"]], EUSTOR: [["CCRV TTF", "TTF"]], EULNG: [["CCRV TTF", "TTF"]], USGAS: [["CCRV NG", "Henry Hub"]], USLNG: [["CCRV NG", "Henry Hub"]],
  PADD: [["WTI.CMD GP", "WTI"]], USCRUDE: [["WTI.CMD GP", "WTI"]], CRUDE: [["BRENT.CMD GP", "Brent"]], SOY: [["CCRV SOYBEANS", "CBOT"]], CORN: [["CCRV CORN", "CBOT"]], WHEAT: [["CCRV WHEAT", "CBOT"]] };

register({
  name: "LINE",
  title: ["Fluxos globais de commodities", "Global Commodity Flows"],
  usage: "LINE [EUGAS|EUHUBS|EUSTOR|EULNG|EUPOWER|GBPOWER|USGAS|USLNG|PADD|USCRUDE|BRAG|APACLNG|SOY|CORN|WHEAT|CRUDE|LNG|REFINED|COAL|IRON|COPPER|CHOKE]",
  tails: ["EUGAS", "EUHUBS", "EUSTOR", "EULNG", "EUPOWER", "GBPOWER", "USGAS", "USLNG", "PADD", "USCRUDE", "BRAG", "APACLNG", "SOY", "CORN", "WHEAT", "CRUDE", "LNG", "REFINED", "COAL", "IRON", "COPPER", "CHOKE"],
  help: ["Fluxos físicos de commodities em diagrama, com a fonte e a data de cada número. Browse abre a árvore de páginas: gás europeu (ENTSOG: regiões, hubs, estoques, GNL), energia elétrica europeia (energy-charts, Elexon), gás, GNL e petróleo dos EUA (EIA), exportações agrícolas do Brasil (Comex Stat), comércio mundial por produto (UN Comtrade) e estreitos (PortWatch). Clique num hub ou fluxo para ver os pontos que o formam e abrir DES, HP, GIP3, GP e SEAG (teclas 1 a 6). Setas brancas: mudança relevante contra o período anterior; * = algum ponto ainda sem dado; n/a = sem dado.",
    "Physical commodity flows as a diagram, each figure with its source and date. Browse opens the page tree: European gas (ENTSOG: regions, hubs, storage, LNG), European power (energy-charts, Elexon), US gas, LNG and petroleum (EIA), Brazilian farm exports (Comex Stat), world trade by product (UN Comtrade) and chokepoints (PortWatch). Click a hub or a flow to see the points behind it and to open DES, HP, GIP3, GP and SEAG (keys 1 to 6). White arrows: a relevant change from the previous period; * = a point has no figure yet; n/a = no data."],
  render(v) {
    renderFlows(v);
  },
});

function renderFlows(v: View) {
  const first = v.ctx.tails.map((x) => x.toUpperCase()).find((x) => PAGE_IDS.includes(x)) ?? "EUGAS";
  let pid = first, page: Page | null = null, tree: Tree | null = null, mode: "diagram" | "table" = "diagram", zoom = 1;
  let asked = "", product = "", hist: { edge: string; title: string; sub: string; view: "chart" | "table" | "season" | "hourly"; years: number; data?: Hist; hourly?: any } | null = null;
  let dialogKeys: ((n: number) => boolean) | null = null, seq = 0;

  const boxBtn = el("button", { type: "button", class: "line-box", onclick: () => void openBrowse() });
  const where = el("div", { class: "line-where" });
  const tool = el("div"), strip = el("div", { class: "line-strip" });
  const stage = el("div", { class: "line-stage" });
  const layer = el("div", { class: "line-layer", hidden: true });
  const notes = el("div", { class: "line-notes" });
  const root = el("div", { class: "line-workspace" }, stage, notes, layer);
  v.tool.replaceChildren(head(tool, strip));
  v.body.replaceChildren(root);

  numberKeys(v, (n) => {
    if (dialogKeys) return dialogKeys(n);
    if (hist) {
      const views = ["chart", "table", "season"] as const;
      if (n >= 1 && n <= 3) { hist.view = views[n - 1]; drawHist(); return true; }
      return false;
    }
    if (n === 1 || n === 2) { mode = n === 1 ? "diagram" : "table"; draw(); return true; }
    if (n === 96) { setTimeout(() => v.tool.querySelector<HTMLElement>('.fa-bar [data-n="96"]')?.click()); return true; }
    return false;
  });
  v.onDispose(onThemeChange(() => { if (hist) drawHist(); else draw(); }));
  const timer = setInterval(() => { if (!document.hidden && !asked && !hist && layer.hidden && page && "DH".includes(page.freq)) void load(true); }, REFRESH_MS);
  v.onDispose(() => clearInterval(timer));
  v.setExport(() => (hist?.data ? { name: `line_${hist.edge.replace(/[^A-Za-z0-9]+/g, "_")}_${hist.data.dates[hist.data.dates.length - 1] ?? ""}`, header: [t("Data", "Date"), L(hist.data.unit)], rows: hist.data.dates.map((d, i) => [d, hist!.data!.values[i]]) }
    : page ? tableExport(`line_${page.id}_${page.source.split(" ")[0]}_${page.date}`.replace(/[^A-Za-z0-9_-]+/g, "_"), rowsOf(page), colsOf(page)) : { name: "line", header: [], rows: [] }));
  // charts are rebuilt on every redraw: each one is released before the next, and all of them with the panel
  const charts: (() => void)[] = [];
  const clearCharts = () => { for (const f of charts.splice(0)) f(); };
  v.onDispose(clearCharts);
  const chartView: View = Object.assign(Object.create(v) as View, { onDispose: (f: () => void) => { charts.push(f); } });
  void load();

  // ------------------------------------------------------------------ loading

  async function load(quiet = false) {
    const my = ++seq;
    hist = null;
    v.ctx.tails = [pid];
    closeDialog();
    if (!quiet) { page = null; chrome(); fill(stage, el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } }))); fill(notes); }
    try {
      const got = await api<Page>(`/api/line/page/${pid}?${qs({ date: asked, product })}`, { signal: v.signal, timeoutMs: 120_000 });
      if (my !== seq) return;
      page = got;
      product = got.product ?? "";
      chrome();
      draw();
      v.status({ source: got.source, event: got.date, published: got.published, ingested: got.ingested_at, base: L(got.unit), ...sourceBadge(got.source, got.ingested_at, got.freq === "D" || got.freq === "H" ? 90 : 60 * 24 * 8, got.stale) });
    } catch (e) {
      if ((e as any)?.name === "AbortError" || my !== seq) return;
      if (quiet && page) { v.status({ badge: "stale", badgeText: t("atualização falhou", "refresh failed") }); return; }
      fill(stage, el("div", { class: "err", role: "alert" }, el("strong", {}, t("A página não carregou", "The page did not load")), el("div", {}, e instanceof Error ? e.message : String(e)),
        el("div", {}, el("button", { type: "button", class: "btn sm primary", onclick: () => void load() }, t("Tentar de novo", "Retry")),
          asked ? el("button", { type: "button", class: "btn sm", onclick: () => { asked = ""; void load(); } }, t("Data mais recente", "Latest date")) : null)));
      v.status({ badge: "error", badgeText: t("erro", "error") });
    }
  }

  function go(id: string) {
    pid = id; asked = ""; product = ""; zoom = 1; mode = "diagram";
    void load();
  }

  // ------------------------------------------------------------------ chrome

  function chrome() {
    const title = page ? L(page.title) : pid;
    boxBtn.textContent = title;
    boxBtn.title = t("Escolher página", "Select page");
    fill(where, page ? page.where.map(L).join(" - ") : "");
    fill(tool, redBar({
      box: boxBtn,
      acts: [actBtn(null, t("Navegar", "Browse"), () => void openBrowse()),
        menuAct(96, t("Ações", "Actions"), actions)],
      right: [t("Fluxos globais de commodities", "Global Commodity Flows")],
    }));
    v.subtitle(title);
    if (hist) {
      const tabs = tabsRow([{ label: t("Gráfico", "Chart"), n: 1, on: hist.view === "chart", run: () => { hist!.view = "chart"; drawHist(); } }, { label: t("Tabela", "Table"), n: 2, on: hist.view === "table", run: () => { hist!.view = "table"; drawHist(); } },
        { label: t("Sazonalidade", "Seasonality"), n: 3, on: hist.view === "season", run: () => { hist!.view = "season"; drawHist(); } }]);
      fill(strip, el("div", { class: "line-ctl" }, el("button", { type: "button", class: "btn sm", onclick: () => { hist = null; chrome(); draw(); } }, t("< Voltar", "< Back")), el("strong", { class: "line-ht" }, hist.title), el("span", { class: "muted" }, hist.sub), el("span", { class: "line-gap" }),
        hist.view === "hourly" ? null : seg([1, 3, 6, 10].map((y) => ({ label: `${y}${t("A", "Y")}`, on: hist!.years === y, run: () => { hist!.years = y; void loadHist(); } })))), hist.view === "hourly" ? null : tabs);
      return;
    }
    const kind = dateKind(page?.freq ?? "D");
    const value = asked || (page ? (kind === "date" ? page.date.slice(0, 10) : kind === "month" ? page.date.slice(0, 7) : page.date.slice(0, 4)) : "");
    const dateIn = el("input", { type: kind, class: "bb-amber-input line-date", value, "aria-label": t("Data", "Date"), max: kind === "number" ? new Date().getFullYear() : new Date().toISOString().slice(0, kind === "month" ? 7 : 10), min: kind === "number" ? 2000 : undefined,
      onkeydown: (e: KeyboardEvent) => e.stopPropagation(), onchange: () => { if (dateIn.value && dateIn.checkValidity()) { asked = dateIn.value; void load(); } } }) as HTMLInputElement;
    const prod = page?.products ? pickField((() => { const p = page!.products!.find((x) => x[0] === product); return p ? t(p[1], p[2]) : product; })(), () => page!.products!.map((p) => ({ label: t(p[1], p[2]), checked: p[0] === product, run: () => { product = p[0]; void load(); } }))) : null;
    fill(strip,
      el("div", { class: "line-ctl" }, page?.dated === false ? null : el("label", {}, t("Data", "Date"), dateIn),
        asked ? el("button", { type: "button", class: "btn sm ghost", onclick: () => { asked = ""; void load(); } }, t("Mais recente", "Latest")) : null, prod,
        el("span", { class: "line-gap" }), where,
        mode === "diagram" ? el("span", { class: "line-zoom" }, el("button", { type: "button", class: "btn sm", "aria-label": t("Aumentar", "Zoom in"), onclick: () => { zoom = Math.min(2.5, zoom * 1.2); draw(); } }, "+"), el("button", { type: "button", class: "btn sm", "aria-label": t("Diminuir", "Zoom out"), onclick: () => { zoom = Math.max(0.5, zoom / 1.2); draw(); } }, "−")) : null),
      tabsRow([{ label: t("Diagrama", "Diagram"), n: 1, on: mode === "diagram", run: () => { mode = "diagram"; draw(); } }, { label: t("Tabela", "Table"), n: 2, on: mode === "table", run: () => { mode = "table"; draw(); } }]));
  }

  function actions(): MenuItem[] {
    return [{ label: t("Exportar CSV", "Export CSV"), run: () => v.exportCsv?.() }, { label: t("Atualizar agora", "Refresh now"), run: () => void load() },
      { label: t("Abrir a fonte", "Open the source"), disabled: !page, run: () => { if (page) window.open(page.url, "_blank", "noopener"); } },
      ...more().map((m, i) => ({ label: m.label, sep: i === 0, run: () => v.run(m.cmd) }))];
  }

  /** Functions related to the page itself. */
  function more(): { label: string; cmd: string }[] {
    const out: { label: string; cmd: string }[] = [];
    const ds = page?.dset ?? DSET_OF[pid];
    if (ds) out.push({ label: `${ds} · ${t("Dataset com pivô e auditoria", "Dataset with pivot and audit")}`, cmd: ds });
    for (const [cmd, name] of PRICE_OF[pid] ?? []) out.push({ label: `${cmd} · ${t("Preço", "Price")} ${name}`, cmd });
    if (pid === "CHOKE") out.push({ label: `KRNS · ${t("Logística", "Logistics")}`, cmd: "KRNS" });
    out.push({ label: `GLCO · ${t("Cotações de commodities", "Commodity quotes")}`, cmd: "GLCO" }, { label: `DSET · ${t("Biblioteca de datasets", "Dataset library")}`, cmd: "DSET" });
    return out;
  }

  // ------------------------------------------------------------------ page

  const nodeName = (id: string) => { const n = page?.nodes.find((x) => x.id === id); return n ? L(n.label) : id; };
  const edgeName = (e: FlowEdge) => (e.value != null && e.value < 0 ? `${nodeName(e.to)} > ${nodeName(e.from)}` : `${nodeName(e.from)} > ${nodeName(e.to)}`);

  type Row = Record<string, any>;
  function rowsOf(p: Page): Row[] {
    if (p.layout === "grid") return p.nodes.map((n) => ({ raw: n, name: L(n.label), value: n.value, withdrawal: n.withdrawal, injection: n.injection, stock: n.stock, month: n.stock_month, yoy: n.stock_yoy, chg: n.chg_pct }));
    return [...p.edges].sort((a, b) => Math.abs(b.value ?? 0) - Math.abs(a.value ?? 0)).map((e) => ({ raw: e, id: e.sec ?? e.id, from: nodeName(e.from), to: nodeName(e.to), value: e.value, prev: e.prev, chg: e.chg, avg: e.avg, usd: e.usd, date: e.date ?? p.date,
      state: e.value == null ? t("sem dado", "no data") : e.partial ? t(`parcial: ${e.missing.length} ponto(s) sem dado`, `partial: ${e.missing.length} point(s) missing`) : "" }));
  }
  function colsOf(p: Page): Col<Row>[] {
    const f = (x: number | null) => (x == null ? "—" : num(x, Math.abs(x) >= 1000 ? 0 : Math.abs(x) >= 10 ? 1 : 3));
    const u = L(p.unit);
    if (p.layout === "grid") return [{ key: "name", label: t("Nó", "Hub") }, { key: "value", label: u, num: true, fmt: f, cls: signClass },
      ...(p.id === "EUSTOR" ? [{ key: "withdrawal", label: t("Retirada", "Withdrawal"), num: true, fmt: f }, { key: "injection", label: t("Injeção", "Injection"), num: true, fmt: f }, { key: "stock", label: t("Estoque (TWh)", "Stock (TWh)"), num: true, fmt: f }, { key: "month", label: t("Mês", "Month") },
        { key: "yoy", label: t("12 meses", "12 months"), num: true, fmt: (x: number | null) => (x == null ? "—" : `${num(x * 100, 1)}%`), cls: signClass }] as Col<Row>[] : [{ key: "chg", label: t("vs 28 dias (%)", "vs 28 days (%)"), num: true, fmt: f, cls: signClass }])];
    return [{ key: "from", label: t("Origem", "From") }, { key: "to", label: t("Destino", "To") }, { key: "value", label: u, num: true, fmt: f }, ...(p.freq === "A" ? [{ key: "usd", label: "US$ bn", num: true, fmt: (x: number | null) => (x == null ? "—" : num(x / 1e9, 2)) }] as Col<Row>[] : [
      { key: "prev", label: p.id === "GBPOWER" ? t("Média ontem", "Mean yesterday") : t("Anterior", "Previous"), num: true, fmt: f }, { key: "chg", label: t("Var.", "Chg"), num: true, fmt: f, cls: signClass }, { key: "avg", label: p.freq === "M" ? t("Média 12 m", "12-month mean") : t("Média da janela", "Window mean"), num: true, fmt: f }] as Col<Row>[]),
    { key: "date", label: t("Data", "Date"), fmt: (x: string) => (x.length > 10 ? dateTime(x) : x.length === 10 ? fmtDate(x) : x) }, { key: "state", label: t("Situação", "State") }, { key: "id", label: "ID" }];
  }

  function draw() {
    if (!page) return;
    clearCharts();
    chrome();
    const p = page;
    if (mode === "table") {
      fill(stage, el("div", { class: "line-tbl" }, table(rowsOf(p), colsOf(p), { sortable: true, rowClass: (r) => (r.raw.changed ? "line-chg" : ""), onRow: (r) => (p.layout === "grid" ? openNode(r.raw) : openEdge(r.raw)) })));
    } else if (!p.nodes.length) fill(stage, el("div", { class: "empty" }, t("Nenhum fluxo publicado para esta data.", "No flow published for this date.")));
    else fill(stage, el("div", { class: "line-scroll" }, diagram(p)));
    fill(notes, el("span", { class: "line-hint" }, t("Clique num hub ou fluxo para detalhes.", "Click on a hub or flow for more details.")),
      el("span", {}, `${t("Data", "Date")}: ${p.date.length > 10 ? dateTime(p.date) : p.date} · ${p.source}`, p.coverage ? t(` · ${p.coverage.reported} de ${p.coverage.active} pontos`, ` · ${p.coverage.reported} of ${p.coverage.active} points`) : ""), ...p.notes.map((n) => el("span", {}, L(n))));
  }

  function diagram(p: Page) {
    const geo = p.layout === "pairs" ? pairBoxes(p.nodes) : p.layout === "grid" ? gridBoxes(p.nodes) : graphBoxes(p.nodes, p.small ? { w: 74, h: 34, dx: 168, dy: 96, pad: 14 } : undefined);
    const { s, add } = svgBox(geo.width, geo.height, { cls: `line-svg line-${p.layout}` });
    s.style.width = `${Math.round(zoom * 100)}%`;
    s.style.maxWidth = `${Math.round(geo.width * 1.15 * zoom)}px`;
    s.setAttribute("role", "group");
    s.setAttribute("aria-label", L(p.title));
    const defs = add("defs", {});
    for (const [id, cls] of [["line-a", "line-ah"], ["line-w", "line-ah on"]]) {
      const m = add("marker", { id: `${id}-${v.panelId}`, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 9, markerHeight: 9, orient: "auto-start-reverse", markerUnits: "userSpaceOnUse" }, null, defs);
      add("path", { d: "M0 0 L10 5 L0 10 z", class: cls }, null, m);
    }
    const unit = L(p.unit), ln = lanes(p.edges), max = Math.max(0, ...p.edges.map((e) => Math.abs(e.value ?? 0)));
    const act = (g: Element, run: () => void, label: string) => {
      g.setAttribute("tabindex", "0"); g.setAttribute("role", "button"); g.setAttribute("aria-label", label);
      g.addEventListener("click", run);
      g.addEventListener("keydown", (ev) => { const k = (ev as KeyboardEvent).key; if (k === "Enter" || k === " ") { ev.preventDefault(); run(); } });
    };
    // Flow labels are placed after every edge and node (below): boxes no longer cover them and two labels never overlap.
    const labs: { x: number; y: number; dx: number; dy: number; text: string; cls: string; run: () => void; name: string }[] = [];
    for (const e of p.edges) {
      const a = geo.boxes.get(e.from), b = geo.boxes.get(e.to);
      if (!a || !b) continue;
      const g0 = segment(a, b, e.value, ln.get(e.id) ?? 0);
      const g = add("g", { class: `line-edge${e.changed ? " chg" : ""}${e.value == null ? " na" : e.value === 0 ? " zero" : ""}` });
      const path = p.layout === "pairs" ? ribbon(g0.reversed ? b : a, g0.reversed ? a : b) : `M${g0.x1} ${g0.y1} L${g0.x2} ${g0.y2}`;
      add("path", { d: path, class: "line-path", "stroke-width": p.layout === "pairs" ? strokeOf(e.value, max) : 1, "marker-end": p.layout === "pairs" ? null : `url(#${e.changed ? "line-w" : "line-a"}-${v.panelId})` }, null, g);
      add("path", { d: path, class: "line-hit" }, null, g);
      const text = flowText(e.value, unit, (x, d) => num(x, d), e.partial);
      const name = edgeName(e);
      add("title", {}, `${name}\n${text}${e.prev != null ? `\n${t("anterior", "previous")} ${num(e.prev, 2)}` : ""}${e.avg != null ? `\n${t("média", "mean")} ${num(e.avg, 2)}` : ""}`, g);
      if (p.layout === "graph") {
        const len = Math.hypot(g0.x2 - g0.x1, g0.y2 - g0.y1) || 1;
        labs.push({ x: (g0.x1 + g0.x2) / 2, y: (g0.y1 + g0.y2) / 2, dx: (g0.x2 - g0.x1) / len, dy: (g0.y2 - g0.y1) / len,
                    text: p.small ? flowText(e.value, "", (x, d) => num(x, Math.min(d, 2)), e.partial) : text,
                    cls: `line-lab${e.changed ? " chg" : ""}`, run: () => openEdge(e), name: `${name}: ${text}` });
      }
      act(g, () => openEdge(e), `${name}: ${text}`);
    }
    for (const n of p.nodes) {
      const b = geo.boxes.get(n.id)!;
      const g = add("g", { class: "line-node" });
      add("rect", { x: b.x, y: b.y, width: b.w, height: b.h }, null, g);
      const label = L(n.label);
      if (p.layout === "pairs") {
        add("text", { x: b.x + 6, y: b.y + b.h / 2 + 4, class: "line-nt" }, label.length > 24 ? `${label.slice(0, 23)}…` : label, g);
        const total = n.value ?? sumOf(p, n.id);
        if (total != null) add("text", { x: b.x + b.w - 6, y: b.y + b.h / 2 + 4, "text-anchor": "end", class: "line-nv" }, flowText(total, "", (x, d) => num(x, Math.min(d, 2))), g);
      } else {
        const words = label.split(" "), lines: string[] = [];
        for (const w of words) { const cur = lines[lines.length - 1]; if (cur != null && `${cur} ${w}`.length <= (p.layout === "grid" ? 22 : 13)) lines[lines.length - 1] = `${cur} ${w}`; else lines.push(w); }
        lines.slice(0, 2).forEach((tx, i) => add("text", { x: b.x + b.w / 2, y: b.y + 14 + i * 11, "text-anchor": "middle", class: "line-nt" }, tx, g));
        if (p.layout === "grid") {
          add("text", { x: b.x + b.w / 2, y: b.y + 34, "text-anchor": "middle", class: `line-nb ${p.id === "EUSTOR" ? signClass(n.value) : ""}` }, n.value == null ? "—" : `${p.id === "EUSTOR" && n.value > 0 ? "+" : ""}${num(n.value, 1)} ${p.id === "EUSTOR" ? unit : ""}`.trim(), g);
          (n.sub ?? []).slice(0, 1).forEach((x) => add("text", { x: b.x + b.w / 2, y: b.y + 51, "text-anchor": "middle", class: "line-lab" }, x, g));
        }
      }
      add("title", {}, label, g);
      act(g, () => openNode(n), label);
    }
    { // Flow labels on top of everything: each starts at its edge's midpoint and slides along the edge, then across it, until
      // it clears the hub boxes and the labels already placed; a backing rect keeps the lines from running through the text.
      const boxes = [...geo.boxes.values()];
      const CH = 5.4, H = 11, PAD = 2;                       // 9px text: ~5.4 px a character
      const hit = (r: Box, o: Box) => r.x < o.x + o.w && o.x < r.x + r.w && r.y < o.y + o.h && o.y < r.y + r.h;
      const placed: Box[] = [];
      const steps = [0, 10, -10, 20, -20, 30, -30];
      for (const l of labs) {
        const w = l.text.length * CH + PAD * 2;
        let best: Box | null = null;
        outer: for (const along of steps) for (const across of [0, 13, -13, 26, -26]) {
          const cx = l.x + l.dx * along - l.dy * across, cy = l.y + l.dy * along + l.dx * across;
          const r = { x: cx - w / 2, y: cy - H / 2, w, h: H } as Box;
          if (!boxes.some((b) => hit(r, b)) && !placed.some((b) => hit(r, b))) { best = r; break outer; }
        }
        const r = best ?? ({ x: l.x - w / 2, y: l.y - H / 2, w, h: H } as Box);
        placed.push(r);
        const g = add("g", { class: "line-labg" });
        add("rect", { x: r.x, y: r.y, width: r.w, height: r.h, rx: 1.5, class: "line-labbg" }, null, g);
        add("text", { x: r.x + r.w / 2, y: r.y + H - 2.5, "text-anchor": "middle", class: l.cls }, l.text, g);
        act(g, l.run, l.name);
      }
    }
    return s;
  }


  /** A curve from the facing border of one column to the other's. */
  function ribbon(from: Box, to: Box): string {
    const right = from.x < to.x;
    const x1 = right ? from.x + from.w : from.x, x2 = right ? to.x : to.x + to.w, y1 = from.y + from.h / 2, y2 = to.y + to.h / 2, mid = (x1 + x2) / 2;
    return `M${x1} ${y1} C${mid} ${y1},${mid} ${y2},${x2} ${y2}`;
  }

  function sumOf(p: Page, id: string): number | null {
    const es = p.edges.filter((e) => e.from === id || e.to === id);
    return !es.length || es.some((e) => e.value == null) ? null : es.reduce((s, e) => s + Math.abs(e.value!), 0);
  }

  // ------------------------------------------------------------------ dialogs

  function closeDialog() {
    layer.hidden = true;
    layer.replaceChildren();
    dialogKeys = null;
  }

  function dialog(title: string, body: HTMLElement[], keys?: (n: number) => boolean, cls = "") {
    const close = el("button", { type: "button", class: "btn", onclick: closeDialog }, t("Fechar", "Close"));
    const box = el("section", { class: `line-dialog ${cls}`.trim(), role: "dialog", "aria-label": title, tabindex: "-1" }, el("header", {}, title), el("div", { class: "line-dbody" }, body), el("footer", {}, close));
    box.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeDialog(); } else if (keys && /^[1-9]$/.test(e.key) && !(e.target instanceof HTMLInputElement) && keys(Number(e.key))) { e.preventDefault(); e.stopPropagation(); }
    });
    layer.replaceChildren(box);
    layer.hidden = false;
    layer.onclick = (e) => { if (e.target === layer) closeDialog(); };
    dialogKeys = keys ?? null;
    box.focus({ preventScroll: true });
  }

  async function openBrowse() {
    if (!tree) {
      try { tree = await api<Tree>("/api/line/pages", { signal: v.signal }); } catch (e) { if ((e as any)?.name !== "AbortError") dialog(t("Selecionar página", "Select Page"), [el("div", { class: "err" }, e instanceof Error ? e.message : String(e))]); return; }
    }
    const open = new Set<string>();
    tree.tree.forEach((r, i) => { open.add(`r${i}`); r.groups.forEach((g, j) => { if (g.pages.some((x) => x.id === pid)) open.add(`r${i}g${j}`); }); });
    const list = el("div", { class: "line-tree", role: "tree" });
    const sel = el("div", { class: "line-sel" });
    const paint = () => {
      const rows: HTMLElement[] = [];
      const row = (depth: number, label: string, key: string | null, run: () => void, cls = "", on = false) => el("div", { class: `line-tr ${cls}${on ? " on" : ""}`, role: "treeitem", tabindex: "0", "aria-expanded": key ? String(open.has(key)) : undefined, "aria-selected": on ? "true" : undefined, style: { paddingLeft: `${6 + depth * 20}px` }, onclick: run,
        onkeydown: (e: KeyboardEvent) => {
          const i = rows.indexOf(e.currentTarget as HTMLElement);
          if (e.key === "Enter" || e.key === " ") { e.preventDefault(); run(); } else if (e.key === "ArrowDown") { e.preventDefault(); rows[i + 1]?.focus(); } else if (e.key === "ArrowUp") { e.preventDefault(); rows[i - 1]?.focus(); }
          else if (key && ((e.key === "ArrowRight") !== open.has(key)) && (e.key === "ArrowRight" || e.key === "ArrowLeft")) { e.preventDefault(); run(); (list.children[i] as HTMLElement)?.focus(); }
        } }, key ? el("i", { class: "line-caret" }, open.has(key) ? "▾" : "▸") : null, label);
      const flip = (k: string) => () => { if (open.has(k)) open.delete(k); else open.add(k); paint(); };
      tree!.tree.forEach((r, i) => {
        rows.push(row(0, L(r.label), `r${i}`, flip(`r${i}`), "reg"));
        if (!open.has(`r${i}`)) return;
        r.groups.forEach((g, j) => {
          rows.push(row(1, L(g.label), `r${i}g${j}`, flip(`r${i}g${j}`), "grp"));
          if (open.has(`r${i}g${j}`)) for (const pg of g.pages) rows.push(row(2, L(pg.label), null, () => { closeDialog(); go(pg.id); }, "pg", pg.id === pid));
        });
      });
      list.replaceChildren(...rows);
      fill(sel, el("span", { class: "k" }, t("Selecionada", "Selected")), " ", page ? L(page.title) : pid);
    };
    paint();
    dialog(t("Selecionar página", "Select Page"), [el("div", { class: "line-th" }, t("Página", "Page")), list, sel], undefined, "browse");
  }

  const whyHourly = () => (pid === "EUGAS" || pid === "EUHUBS" || pid === "EULNG" ? "" : t("a fonte desta página não publica dado horário", "this page's source publishes no hourly data"));

  function openEdge(e: FlowEdge) {
    const name = edgeName(e);
    const id = e.sec ? `${e.sec.replace(/\.IDX$/, "")} Index` : e.id;
    const inPanel = (view: "chart" | "table" | "season" | "hourly") => { closeDialog(); hist = { edge: e.id, title: name, sub: id, view, years: 6 }; void loadHist(); };
    const no = whyHourly();
    const items: { code: string; label: string; run: () => void; off?: string }[] = [
      { code: "DES", label: t("Descrição", "Description"), run: () => (e.sec ? v.run(`${e.sec} DESC`) : describe(e, name, id)) },
      { code: "HP", label: t("Histórico de preços", "Historical Prices"), run: () => (e.sec ? v.run(`${e.sec} HP`) : inPanel("table")) },
      { code: "GIP3", label: t("Gráfico intradiário (horário)", "Intraday Price Chart"), run: () => inPanel("hourly"), off: no },
      { code: "GP", label: t("Gráfico de linha", "Line Chart"), run: () => (e.sec ? v.run(`${e.sec} CHART`) : inPanel("chart")) },
      { code: "SEAG", label: t("Gráfico de sazonalidade", "Seasonality Chart"), run: () => (e.sec ? v.run(`${e.sec} SEAS`) : inPanel("season")), off: page?.freq === "A" ? t("série anual", "yearly series") : "" },
      { code: "", label: t("Mais funções relacionadas...", "More Related Functions..."), run: () => moreDialog(e, name, id, inPanel) },
    ];
    const pick = (n: number) => { const it = items[n - 1]; if (!it || it.off) return false; closeDialog(); it.run(); return true; };
    dialog(t("Funções relacionadas", "Related Functions"), [
      el("div", { class: "line-rid" }, id), el("div", { class: "line-rname" }, name),
      el("div", { class: "line-rval" }, flowText(e.value, L(page!.unit), (x, d) => num(x, d), e.partial), el("span", { class: "muted" }, ` · ${e.date ?? page!.date}${e.chg != null ? ` · ${t("var.", "chg")} ${e.chg > 0 ? "+" : ""}${num(e.chg, 2)}` : ""}`)),
      el("div", { class: "line-rlist" }, items.map((it, i) => el("button", { type: "button", disabled: !!it.off, title: it.off || undefined, class: it.code ? "" : "more", onclick: () => pick(i + 1) }, el("span", { class: "n" }, `${i + 1})`), it.code ? el("b", {}, it.code) : null, el("span", {}, it.label, it.off ? el("i", { class: "muted" }, ` (${it.off})`) : null)))),
    ], pick, "rel");
  }

  function describe(e: FlowEdge, name: string, id: string) {
    const p = page!;
    const legs: Row[] = e.legs.map((l: any) => ({ ...l, state: l.state === "ok" ? (l.confirmed ? t("confirmado", "confirmed") : t("provisório", "provisional")) : l.state === "missing" ? t("sem dado no dia", "no figure that day") : t("não publica na janela", "silent in the window") }));
    dialog(t("Descrição", "Description"), [el("div", { class: "line-rid" }, id), el("div", { class: "line-rname" }, name),
      el("p", {}, `${L(p.title)} · ${p.source} · ${t("unidade", "unit")} ${L(p.unit)} · ${t("data", "date")} ${e.date ?? p.date}`), e.series ? el("p", {}, `${t("Série", "Series")}: ${e.series}`) : null, e.note ? el("p", {}, L(e.note)) : null, ...p.notes.slice(0, 1).map((n) => el("p", { class: "muted" }, L(n))),
      legs.length ? el("div", { class: "line-legs" }, table(legs, [{ key: "sign", label: "±", fmt: (x: number) => (x < 0 ? "−" : "+") }, { key: "name", label: t("Ponto", "Point") }, { key: "dir", label: t("Lado", "Side") }, { key: "value", label: L(p.unit), num: true, fmt: (x: number | null) => (x == null ? "—" : num(x, 2)) }, { key: "state", label: t("Situação", "State") }, { key: "id", label: "ID" }], { kit: false })) : null].filter(Boolean) as HTMLElement[], undefined, "wide");
  }

  function moreDialog(e: FlowEdge | null, name: string, id: string, inPanel: ((view: "chart" | "table" | "season") => void) | null) {
    const items: { label: string; run: () => void }[] = [];
    if (e) items.push({ label: t("Pontos que formam o fluxo", "Points behind the flow"), run: () => describe(e, name, id) });
    if (inPanel) items.push({ label: t("Histórico neste painel", "History in this panel"), run: () => inPanel("chart") }, { label: t("Tabela histórica neste painel", "History table in this panel"), run: () => inPanel("table") }, { label: t("Sazonalidade neste painel", "Seasonality in this panel"), run: () => inPanel("season") });
    for (const m of more()) items.push({ label: m.label, run: () => v.run(m.cmd) });
    items.push({ label: t("Abrir a fonte", "Open the source"), run: () => window.open(page!.url, "_blank", "noopener") });
    const pick = (n: number) => { const it = items[n - 1]; if (!it) return false; closeDialog(); it.run(); return true; };
    dialog(t("Mais funções relacionadas", "More Related Functions"), [el("div", { class: "line-rid" }, id), el("div", { class: "line-rname" }, name), el("div", { class: "line-rlist" }, items.map((it, i) => el("button", { type: "button", class: "more", onclick: () => pick(i + 1) }, el("span", { class: "n" }, `${i + 1})`), el("span", {}, it.label))))], pick, "rel");
  }

  function openNode(n: FlowNode) {
    const p = page!, name = L(n.label);
    if (n.edge) {
      const e: FlowEdge = { id: n.edge, from: n.id, to: n.id, value: n.value ?? null, prev: null, chg: null, avg: null, changed: false, partial: false, missing: [], legs: (n.legs ?? []).map((l: any) => ({ id: l.leg ?? "", name: l.name, sign: l.dir === "exit" ? -1 : 1, dir: l.dir ?? "", value: l.value, confirmed: false, state: "ok" })), note: null, spark: [], sec: null };
      const inPanel = (view: "chart" | "table" | "season") => { closeDialog(); hist = { edge: e.id, title: name, sub: L(p.title), view, years: p.id === "CHOKE" ? 1 : 3 }; void loadHist(); };
      const items = [{ code: "DES", label: t("Descrição", "Description"), run: () => describe(e, name, L(p.title)) }, { code: "HP", label: t("Tabela histórica", "Historical Table"), run: () => inPanel("table") }, { code: "GP", label: t("Gráfico de linha", "Line Chart"), run: () => inPanel("chart") }, { code: "SEAG", label: t("Gráfico de sazonalidade", "Seasonality Chart"), run: () => inPanel("season") },
        { code: "", label: t("Mais funções relacionadas...", "More Related Functions..."), run: () => moreDialog(e, name, L(p.title), inPanel) }];
      const pick = (k: number) => { const it = items[k - 1]; if (!it) return false; closeDialog(); it.run(); return true; };
      dialog(t("Funções relacionadas", "Related Functions"), [el("div", { class: "line-rid" }, name), el("div", { class: "line-rname" }, `${L(p.title)} · ${n.value == null ? "—" : num(n.value, 2)} ${L(p.unit)} · ${p.date}`), el("div", { class: "line-rlist" }, items.map((it, i) => el("button", { type: "button", class: it.code ? "" : "more", onclick: () => pick(i + 1) }, el("span", { class: "n" }, `${i + 1})`), it.code ? el("b", {}, it.code) : null, el("span", {}, it.label))))], pick, "rel");
      return;
    }
    const h = hubRows(n.id, p.edges);
    const rows: Row[] = h.rows.map((r, i) => ({ n: i + 1, dir: r.inflow == null ? "—" : r.inflow >= 0 ? t("entra", "in") : t("sai", "out"), other: nodeName(r.other), value: r.inflow, chg: r.edge.chg, raw: r.edge }));
    dialog(t("Fluxos do hub", "Hub Flows"), [el("div", { class: "line-rid" }, name),
      el("div", { class: "line-rname" }, `${t("Entradas", "Inflow")} ${num(h.inflow, 1)} · ${t("Saídas", "Outflow")} ${num(h.outflow, 1)} · ${t("Saldo", "Net")} ${h.net == null ? "—" : num(h.net, 1)} ${L(p.unit)} · ${p.date}`),
      h.missing ? el("p", { class: "muted" }, t(`${h.missing} fluxo(s) sem dado: saldo não calculado.`, `${h.missing} flow(s) without data: net not computed.`)) : null,
      rows.length ? el("div", { class: "line-legs" }, table(rows, [{ key: "n", label: "#", num: true }, { key: "dir", label: t("Sentido", "Direction") }, { key: "other", label: t("Contraparte", "Counterpart") }, { key: "value", label: L(p.unit), num: true, fmt: (x: number | null) => (x == null ? "n/a" : num(x, 2)), cls: signClass }, { key: "chg", label: t("Var.", "Chg"), num: true, fmt: (x: number | null) => (x == null ? "—" : num(x, 2)), cls: signClass }], { kit: false, onRow: (r) => openEdge(r.raw) })) : el("p", {}, t("Sem fluxos nesta página.", "No flows on this page."))].filter(Boolean) as HTMLElement[],
      (k) => { const r = rows[k - 1]; if (!r) return false; openEdge(r.raw); return true; }, "wide");
  }

  // ------------------------------------------------------------------ history

  async function loadHist(retry = 0): Promise<void> {
    const h = hist;
    if (!h) return;
    const my = ++seq;
    if (!retry) { h.data = undefined; chrome(); fill(stage, el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "70%" } }))); fill(notes, el("span", {}, t("Lendo o histórico da fonte…", "Reading the history from the source…"))); }
    try {
      if (h.view === "hourly") {
        h.hourly = await api<any>(`/api/line/hourly?${qs({ edge: h.edge })}`, { signal: v.signal, timeoutMs: 90_000 });
        if (my === seq && hist === h) drawHist();
        return;
      }
      const d = await api<Hist>(`/api/line/history?${qs({ edge: h.edge, years: h.years })}`, { signal: v.signal, timeoutMs: 120_000 });
      if (my !== seq || hist !== h) return;
      h.data = d;
      drawHist();
      v.status({ source: d.source, event: d.dates[d.dates.length - 1], ingested: d.ingested_at, base: L(d.unit), ...sourceBadge(d.source, d.ingested_at, 60 * 24, d.stale) });
      if (d.pending.length && retry < 6) setTimeout(() => { if (hist === h && !v.signal.aborted) void loadHist(retry + 1); }, 6000);
    } catch (e) {
      if ((e as any)?.name === "AbortError" || my !== seq || hist !== h) return;
      fill(stage, el("div", { class: "err", role: "alert" }, el("strong", {}, t("O histórico não carregou", "The history did not load")), el("div", {}, e instanceof Error ? e.message : String(e)), el("button", { type: "button", class: "btn sm primary", onclick: () => void loadHist() }, t("Tentar de novo", "Retry"))));
      fill(notes);
    }
  }

  function drawHist() {
    const h = hist;
    if (!h) return;
    clearCharts();
    chrome();
    if (h.view === "hourly") return drawHourly(h);
    const d = h.data;
    if (!d) return;
    const unit = L(d.unit);
    fill(notes, el("span", {}, `${d.source} · ${unit} · ${d.dates.length} ${t("pontos", "points")}${d.dates.length ? ` · ${d.dates[0]} – ${d.dates[d.dates.length - 1]}` : ""}`),
      d.pending.length ? el("span", { class: "line-hint" }, t(`Baixando ${Math.min(...d.pending)}–${Math.max(...d.pending)}…`, `Downloading ${Math.min(...d.pending)}–${Math.max(...d.pending)}…`)) : null,
      d.dropped ? el("span", {}, t(`${d.dropped} dias sem todos os pontos ficam de fora.`, `${d.dropped} days without every point are left out.`)) : null,
      d.partial ? el("span", {}, t(`${d.partial} dias com até 10% dos pontos sem dado.`, `${d.partial} days with up to 10% of the points missing.`)) : null,
      d.note ? el("span", {}, L(d.note)) : null, ...d.errors.map((x) => el("span", { class: "down" }, x)));
    if (!d.dates.length) return fill(stage, el("div", { class: "empty" }, t("A fonte não tem histórico deste fluxo.", "The source has no history of this flow.")));
    if (h.view === "table") {
      const rows: Row[] = d.dates.map((x, i) => ({ date: x, value: d.values[i], chg: i ? d.values[i] - d.values[i - 1] : null })).reverse();
      return fill(stage, el("div", { class: "line-tbl" }, table(rows, [{ key: "date", label: t("Data", "Date") }, { key: "value", label: unit, num: true, fmt: (x: number) => num(x, 3) }, { key: "chg", label: t("Var.", "Chg"), num: true, fmt: (x: number | null) => (x == null ? "—" : num(x, 3)), cls: signClass }])));
    }
    const box = el("div", { class: "line-chartbox" });
    if (h.view === "season") {
      const lines = seasonal(d.dates, d.values, h.years + 1);
      if (lines.length < 2 || d.freq === "A") return fill(stage, el("div", { class: "empty" }, t("Menos de dois anos de dados: sem comparação sazonal.", "Less than two years of data: no seasonal comparison.")));
      fill(stage, el("div", { class: "line-legend" }, lines.map((l, i) => el("span", {}, el("i", { style: { background: i === lines.length - 1 ? "var(--bb-amber)" : `var(--series-${(i % 8) + 1})` } }), String(l.year))), el("span", {}, el("i", { class: "band" }), t("Máx./mín. dos anos anteriores", "High/low of the previous years"))), box);
      const chart = makeChart(chartView, box);
      const day = (x: number) => new Date(Date.UTC(2023, 0, x)).toISOString().slice(0, 10) as Time;
      const b = band(lines);
      const faint = cssVar("--text-muted");
      chart.addSeries(LineSeries, { color: faint, lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false }).setData(b.map((x) => ({ time: day(x.x), value: x.hi })));
      chart.addSeries(LineSeries, { color: faint, lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false }).setData(b.map((x) => ({ time: day(x.x), value: x.lo })));
      lines.forEach((l, i) => chart.addSeries(LineSeries, { color: i === lines.length - 1 ? cssVar("--bb-amber") : cssVar(`--series-${(i % 8) + 1}`), lineWidth: i === lines.length - 1 ? 2 : 1, priceLineVisible: false, lastValueVisible: i === lines.length - 1, title: String(l.year) }).setData(l.points.map(([x, y]) => ({ time: day(x), value: y }))));
      chart.applyOptions({ timeScale: { tickMarkFormatter: (x: Time) => String(x).slice(5) }, localization: { timeFormatter: (x: Time) => String(x).slice(5) } });
      chart.timeScale().fitContent();
      return;
    }
    fill(stage, box);
    const chart = makeChart(chartView, box);
    const data = d.dates.map((x, i) => ({ time: x as Time, value: d.values[i] }));
    if (d.freq === "A" || d.dates.length < 40) chart.addSeries(HistogramSeries, { color: cssVar("--bb-amber"), priceLineVisible: false }).setData(data);
    else chart.addSeries(AreaSeries, { lineColor: cssVar("--chart-line"), topColor: cssVar("--chart-area-top"), bottomColor: cssVar("--chart-area-bottom"), lineWidth: 1, priceLineVisible: false }).setData(data);
    chart.timeScale().fitContent();
  }

  function drawHourly(h: NonNullable<typeof hist>) {
    const d = h.hourly;
    if (!d) { void loadHist(); return; }
    fill(notes, el("span", {}, `${d.source} · ${t("taxa diária equivalente, hora a hora", "daily-equivalent rate, hour by hour")} · ${L(d.unit)}`));
    if (!d.times.length) return fill(stage, el("div", { class: "empty" }, d.missing.length ? t(`Sem dado horário completo: ${d.missing.length} ponto(s) deste fluxo não publicam por hora (${d.missing.join(", ")}).`, `No complete hourly data: ${d.missing.length} point(s) of this flow are not published hourly (${d.missing.join(", ")}).`) : t("A fonte ainda não publicou as horas recentes.", "The source has not published the recent hours yet.")));
    const box = el("div", { class: "line-chartbox" });
    fill(stage, box);
    const chart = makeChart(chartView, box);
    chart.applyOptions({ timeScale: { timeVisible: true } });
    chart.addSeries(LineSeries, { color: cssVar("--bb-amber"), lineWidth: 1, priceLineVisible: false }).setData(d.times.map((x: string, i: number) => ({ time: (Date.parse(`${x}:00Z`) / 1000) as Time, value: d.values[i] })));
    chart.timeScale().fitContent();
  }
}
