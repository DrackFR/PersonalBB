// DEFI — DeFi monitor (worker: defi.py + sources/defillama.py, sources/altme.py; keyless). Screen-kit layout: toolbar,
// summary line, pages 1) Overview (total TVL mountain, chains, crypto Fear & Greed gauge, stablecoins, DEX and
// fees totals) 2) Protocols 3) Stablecoins 4) DEX & fees (blue sub-tabs 11–13) 5) Yields 6) Chains; "DEFI <term>" opens
// the detail of a chain, protocol (child or parent slug, token symbol) or stablecoin with its history.
// Page filters live in the page (no re-render of the panel); the page tails (CHAINS, PROTOCOLS, STABLE, DEX, FEES,
// YIELDS, STBL) only choose where the screen opens.
import "./defi.css";
import { AreaSeries, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, signClass, t } from "../format";
import type { MenuItem } from "../menus";
import { actBtn, box, boxHead, head, kvRow, kvStrip, menuAct, numberKeys, pageTabs, pickField, redBar, subsRow } from "../screen";
import type { ExportData, View } from "../types";
import { el, fill, loading, showError, sourceBadge, sparkline, table, tableExport, type Col } from "../ui";
import { onThemeChange } from "../design/theme";
import { cssVar, makeChart } from "./charts";

type Row = Record<string, any>;
type Pt = [string, number];

const SRC = "DefiLlama · alternative.me";
const PAGE_ALIASES: Record<string, number> = { OVERVIEW: 0, PROTOCOLS: 1, PROT: 1, PROTOCOLOS: 1, STABLE: 2, STABLES: 2, STABLECOINS: 2,
  DEX: 3, DEXS: 3, FEES: 3, TAXAS: 3, YIELDS: 4, YIELD: 4, POOLS: 4, CHAINS: 5, REDES: 5 };
const FLAGS = new Set(["STBL"]);

// ------------------------------------------------------------------ formatting

const usd = (x: number | null | undefined) => (x == null ? "—" : `US$ ${big(x)}`);
const sg = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, d)}%`);
const sgc = (x: number | null | undefined) => (x == null ? "" : x > 0 ? "scr-up" : x < 0 ? "scr-down" : "");
const share = (x: number | null | undefined) => (x == null ? "—" : `${num(x, x < 1 ? 2 : 1)}%`);
const chgCol = (key: string, label: string, headTitle?: string): Col<Row> =>
  ({ key, label, num: true, fmt: (x) => sg(x), cls: (x) => signClass(x), headTitle });
const nameCol = (label = t("Nome", "Name")): Col<Row> => ({ key: "name", label, fmt: (x) => el("span", { class: "defi-name" }, x ?? "—") });
const chainsTxt = (r: Row) => {
  const c: string[] = r.chains ?? [];
  return c.length ? (c.length > 3 ? `${c.slice(0, 2).join(", ")} +${c.length - 2}` : c.join(", ")) : "—";
};

const wait = () => el("div", { class: "defi-wait" }, t("Carregando…", "Loading…"));
const pageErr = (e: unknown) => ((e as any)?.name === "AbortError" ? null
  : el("div", { class: "err", role: "alert" }, el("strong", {}, t("Falha ao consultar o DefiLlama", "DefiLlama request failed")),
      el("div", {}, e instanceof Error ? e.message : String(e))));
const note = (...lines: (string | null | undefined)[]) =>
  el("div", { class: "scr-note defi-note" }, ...lines.filter(Boolean).map((x) => el("div", {}, x!)));
const errNote = (d: any) => {
  const e = Object.entries(d?.errors ?? {});
  return e.length ? el("div", { class: "scr-note defi-errs" }, `${t("Indisponível", "Unavailable")}: ${e.map(([k, m]) => `${k} (${m})`).join(" · ")}`) : null;
};
const toggle = (label: string, on: boolean, run: () => void, title?: string) =>
  el("button", { class: `chip${on ? " on" : ""}`, "aria-pressed": String(on), title, onclick: run }, label);

// ------------------------------------------------------------------ chart & gauge

/** A token's colour (#rgb, #rrggbb or rgb()) as rgba() at `a`: lightweight-charts cannot read color-mix(). */
function rgba(color: string, a: number): string {
  const h = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(color.trim());
  if (h) {
    const x = h[1].length === 3 ? h[1].replace(/./g, "$&$&") : h[1];
    return `rgba(${parseInt(x.slice(0, 2), 16)}, ${parseInt(x.slice(2, 4), 16)}, ${parseInt(x.slice(4, 6), 16)}, ${a})`;
  }
  const m = /^rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)/.exec(color.trim());
  return m ? `rgba(${m[1]}, ${m[2]}, ${m[3]}, ${a})` : color;
}

/** History as a mountain (accent line over a fading fill); drawn once the box is in the panel, repainted on theme change. */
function mountain(v: View, hist: Pt[], title: string, fmt: (x: number) => string = (x) => big(x)) {
  const boxEl = el("div", { class: "chart-box" });
  const wrap = el("div", { class: "defi-chart" }, el("div", { class: "chart-wrap" }, el("div", { class: "chart-legend" }, title), boxEl));
  requestAnimationFrame(() => {
    if (!boxEl.isConnected || !hist.length) return;
    const chart = makeChart(v, boxEl);
    chart.applyOptions({ localization: { priceFormatter: fmt } });
    const look = () => ({ lineColor: cssVar("--chart-accent"), topColor: rgba(cssVar("--chart-accent"), 0.32), bottomColor: rgba(cssVar("--chart-accent"), 0.02) });
    const s = chart.addSeries(AreaSeries, { ...look(), lineWidth: 1, priceLineVisible: false, priceFormat: { type: "custom", formatter: fmt, minMove: 0.01 } });
    s.setData(hist.map(([d, x]) => ({ time: d as Time, value: x })));
    chart.timeScale().fitContent();
    v.onDispose(onThemeChange(() => {
      chart.applyOptions({ layout: { background: { color: cssVar("--bg-panel") }, textColor: cssVar("--text-secondary") },
        grid: { vertLines: { color: cssVar("--chart-grid") }, horzLines: { color: cssVar("--chart-grid") } },
        rightPriceScale: { borderColor: cssVar("--border") }, timeScale: { borderColor: cssVar("--border") } });
      s.applyOptions(look());
    }));
  });
  return wrap;
}

const NS = "http://www.w3.org/2000/svg";
function svgEl(tag: string, attrs: Record<string, string | number>, text?: string) {
  const e = document.createElementNS(NS, tag);
  for (const [k, x] of Object.entries(attrs)) e.setAttribute(k, String(x));
  if (text != null) e.textContent = text;
  return e;
}

/** Fear & Greed half-dial: five bands (alternative.me's cut-offs), needle at today's value. */
function gauge(value: number, label: string) {
  const W = 220, H = 124, cx = 110, cy = 112, r = 92, w = 16;
  const s = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "defi-gauge", role: "img", "aria-label": `${value} ${label}` }) as SVGSVGElement;
  const pt = (v: number, rr: number) => {
    const a = Math.PI * (1 - v / 100);
    return [cx + rr * Math.cos(a), cy - rr * Math.sin(a)];
  };
  const bands: [number, number][] = [[0, 25], [25, 46], [46, 55], [55, 76], [76, 100]];
  bands.forEach(([a, b], i) => {
    const [x1, y1] = pt(a, r), [x2, y2] = pt(b, r);
    s.append(svgEl("path", { d: `M${x1},${y1} A${r},${r} 0 0 1 ${x2},${y2}`, class: `defi-g${i}`, "stroke-width": w, fill: "none" }));
  });
  for (const v of [0, 25, 50, 75, 100]) {
    const [x, y] = pt(v, r - w / 2 - 9);
    s.append(svgEl("text", { x, y: y + 3, class: "defi-gt", "text-anchor": "middle" }, String(v)));
  }
  const [nx, ny] = pt(Math.max(0, Math.min(100, value)), r + w / 2);
  s.append(svgEl("line", { x1: cx, y1: cy, x2: nx, y2: ny, class: "defi-needle" }));
  s.append(svgEl("circle", { cx, cy, r: 4, class: "defi-hub" }));
  s.append(svgEl("text", { x: cx, y: cy - 22, class: "defi-gv", "text-anchor": "middle" }, String(value)));
  return s;
}
const fngBand = (v: number | null | undefined) => (v == null ? "" : v < 25 ? "defi-c0" : v < 46 ? "defi-c1" : v < 55 ? "defi-c2" : v < 76 ? "defi-c3" : "defi-c4");

// ------------------------------------------------------------------ shared tables

function chainCols(): Col<Row>[] {
  return [
    { key: "name", label: t("Rede", "Chain"), fmt: (x) => el("span", { class: "defi-name" }, x) },
    { key: "token", label: "Token", fmt: (x) => x ?? "" },
    { key: "tvl", label: "TVL US$", num: true, fmt: (x) => big(x) },
    { key: "share", label: t("Part.", "Share"), num: true, fmt: (x) => share(x), headTitle: t("Parcela do TVL somado das redes", "Share of the chains' summed TVL") },
    chgCol("chg_1d", "1D"), chgCol("chg_7d", "7D"), chgCol("chg_30d", "30D"), chgCol("chg_1y", "1A"),
    { key: "spark", label: "90D", fmt: (x) => (x?.length ? sparkline(x, 70, 14, "var(--chart-accent)") : ""), raw: () => null },
  ];
}

// ------------------------------------------------------------------ pages

interface Ctx { v: View; ov: Promise<any>; detail: (tail: string) => void; exporters: (() => ExportData | null)[]; stable: boolean; fees: boolean }

function pageOverview(c: Ctx, tabs: () => { show: (i: number) => void }) {
  const root = el("div", { class: "defi-pg" }, wait());
  c.ov.then((d) => {
    const tvl = d.tvl ?? {}, st = d.stablecoins, f = d.fng, dx = d.dexs, fe = d.fees, rv = d.revenue;
    const cols = chainCols();
    const chains: Row[] = d.chains ?? [];
    c.exporters[0] = () => ({ name: "defi_tvl_total", header: ["date", "tvl_usd"], rows: (tvl.history ?? []).map((p: Pt) => [p[0], p[1]]) });
    const fbox = f?.current ? box(boxHead(null, t("Medo & Ganância (cripto)", "Fear & Greed (crypto)")),
      el("div", { class: `defi-gwrap ${fngBand(f.current.value)}` }, gauge(f.current.value, t(f.current.label, f.current.label_en)),
        el("div", { class: "defi-glabel" }, t(f.current.label, f.current.label_en))),
      kvRow(t("Ontem", "Yesterday"), String(f.d1 ?? "—")), kvRow(t("Semana passada", "Last week"), String(f.w1 ?? "—")),
      kvRow(t("Mês passado", "Last month"), String(f.m1 ?? "—")), kvRow(t("Ano passado", "Last year"), String(f.y1 ?? "—")),
      f.stats_1y ? kvRow(t("Faixa 1A", "1Y range"), `${f.stats_1y.min}–${f.stats_1y.max}`, t(`média ${num(f.stats_1y.mean, 0)}`, `mean ${num(f.stats_1y.mean, 0)}`)) : null,
      el("div", { class: "defi-spark" }, sparkline((f.history ?? []).map((p: Pt) => p[1]), 300, 34, "var(--chart-accent)")),
      el("div", { class: "scr-note" }, `alternative.me · ${date(f.current.date)} · ${t("BTC e cripto em geral, não só DeFi", "BTC and crypto at large, not DeFi only")}`))
      : box(boxHead(null, t("Medo & Ganância (cripto)", "Fear & Greed (crypto)")), el("div", { class: "scr-note" }, t("Indisponível", "Unavailable")));
    const sbox = st ? box(boxHead(null, t("Stablecoins", "Stablecoins"), { label: "STABLE", run: () => tabs().show(2) }),
      kvRow(t("Oferta total", "Total supply"), usd(st.total_usd)),
      el("div", { class: "scr-kv" }, el("span", { class: "scr-k" }, "1D / 7D / 30D"),
        el("span", { class: "scr-v" }, el("span", { class: sgc(st.chg_1d) }, sg(st.chg_1d, 2)), " ", el("span", { class: sgc(st.chg_7d) }, sg(st.chg_7d)), " ",
          el("span", { class: sgc(st.chg_30d) }, sg(st.chg_30d)))),
      ...(st.pegs ?? []).slice(0, 4).map((p: Row) => kvRow(`${t("Lastro", "Peg")} ${p.peg}`, usd(p.supply_usd), share(p.share))),
      el("div", { class: "defi-spark" }, sparkline(st.spark ?? [], 300, 28, "var(--chart-accent)"))) : null;
    const flows = box(boxHead(null, t("DEX & taxas (24h)", "DEX & fees (24h)"), { label: "DEX", run: () => tabs().show(3) }),
      dx ? kvRow(t("Volume DEX", "DEX volume"), usd(dx.total24h), el("span", { class: sgc(dx.chg_1d) }, sg(dx.chg_1d))) : null,
      dx ? kvRow(t("Volume DEX 7d", "DEX volume 7d"), usd(dx.total7d), el("span", { class: sgc(dx.chg_7dover7d) }, sg(dx.chg_7dover7d))) : null,
      fe ? kvRow(t("Taxas", "Fees"), usd(fe.total24h), el("span", { class: sgc(fe.chg_1d) }, sg(fe.chg_1d))) : null,
      rv ? kvRow(t("Receita", "Revenue"), usd(rv.total24h), el("span", { class: sgc(rv.chg_1d) }, sg(rv.chg_1d))) : null);
    fill(root, el("div", { class: "scr-split" },
      el("div", { class: "scr-main defi-main" },
        box(boxHead(null, t("TVL DeFi total (US$)", "Total DeFi TVL (US$)")), mountain(c.v, tvl.history ?? [], `TVL ${usd(tvl.tvl)}`)),
        box(boxHead(null, t("Redes por TVL", "Chains by TVL"), { label: "CHAINS", run: () => tabs().show(5) }),
          el("div", { class: "defi-tbl" }, table(chains, cols, { numbered: true, onRow: (r) => c.detail(`CH:${r.name}`) }))),
        errNote(d), note(...(d.caveats ?? []))),
      el("div", { class: "scr-side" }, fbox, sbox, flows)));
  }, (e) => fill(root, pageErr(e)));
  return root;
}

function pageProtocols(c: Ctx) {
  const st = { category: "", chain: "", cex: false };
  const line = el("div", { class: "fa-line defi-line" });
  const host = el("div", { class: "defi-host" }, wait());
  let cats: Row[] = [];
  const chainNames = () => c.ov.then((d) => (d.chains ?? []).map((r: Row) => r.name as string), () => [] as string[]);
  const drawLine = async () => {
    const names = await chainNames();
    const catItems = (): MenuItem[] => [{ label: t("Todas", "All"), checked: !st.category, run: () => set({ category: "" }) },
      ...cats.slice(0, 40).map((x, i) => ({ label: `${x.category} · ${big(x.tvl)}`, checked: x.category === st.category, sep: i === 0, run: () => set({ category: x.category }) }))];
    const chainItems = (): MenuItem[] => [{ label: t("Todas", "All"), checked: !st.chain, run: () => set({ chain: "" }) },
      ...names.map((n: string, i: number) => ({ label: n, checked: n === st.chain, sep: i === 0, run: () => set({ chain: n }) }))];
    fill(line, el("label", { class: "fa-lbl" }, t("Categoria", "Category")), pickField(st.category || t("Todas", "All"), catItems, "defi-pick"),
      el("label", { class: "fa-lbl" }, t("Rede", "Chain")), pickField(st.chain || t("Todas", "All"), chainItems, "defi-pick"),
      el("span", { class: "fa-gap" }),
      toggle(t("Incluir CEX", "Include CEX"), st.cex, () => set({ cex: !st.cex }), t("Corretoras centralizadas e redes (fora do DeFi no DefiLlama)", "Centralised exchanges and chains (outside DeFi on DefiLlama)")));
  };
  const set = (p: Partial<typeof st>) => { Object.assign(st, p); load(); };
  const load = async () => {
    fill(host, wait());
    try {
      const d = await api(`/api/defi/protocols?${qs({ category: st.category || undefined, chain: st.chain || undefined, cex: st.cex ? 1 : undefined, n: 300 })}`, { signal: c.v.signal });
      cats = d.categories ?? [];
      void drawLine();
      const cols: Col<Row>[] = [
        nameCol(t("Protocolo", "Protocol")),
        { key: "category", label: t("Categoria", "Category") },
        { key: "chains", label: t("Redes", "Chains"), fmt: (_x, r) => chainsTxt(r), raw: (r) => (r.chains ?? []).join(" "), title: (r) => (r.chains ?? []).join(", ") },
        ...(d.chain ? [{ key: "chain_tvl", label: t(`TVL em ${d.chain}`, `TVL on ${d.chain}`), num: true, fmt: (x: number) => big(x) } as Col<Row>] : []),
        { key: "tvl", label: t("TVL total US$", "Total TVL US$"), num: true, fmt: (x) => big(x) },
        chgCol("chg_1d", "1D"), chgCol("chg_7d", "7D"),
        { key: "mcap", label: "Mcap", num: true, fmt: (x) => big(x) },
        { key: "mcap_tvl", label: "Mcap/TVL", num: true, fmt: (x) => (x == null ? "—" : num(x, 2)), headTitle: t("Valor de mercado do token ÷ TVL", "Token market cap ÷ TVL") },
      ];
      const rows: Row[] = d.rows;
      c.exporters[1] = () => tableExport("defi_protocols", rows, cols);
      const catCols: Col<Row>[] = [{ key: "category", label: t("Categoria", "Category") }, { key: "tvl", label: "TVL US$", num: true, fmt: (x) => big(x) },
        { key: "n", label: "N", num: true }];
      fill(host, el("div", { class: "scr-split" },
        el("div", { class: "scr-main defi-scroll" }, table(rows, cols, { sortable: true, numbered: true, onRow: (r) => c.detail(`P:${r.slug}`) }),
          note(t(`${d.count} protocolos; mostrando ${rows.length}.`, `${d.count} protocols; showing ${rows.length}.`), ...(d.caveats ?? []).slice(1))),
        el("div", { class: "scr-side" }, box(boxHead(null, t("TVL por categoria", "TVL by category")),
          table(cats.slice(0, 30), catCols, { onRow: (r) => set({ category: r.category === st.category ? "" : r.category }) }),
          el("div", { class: "scr-note" }, t("Somas por categoria contam em dobro o que um protocolo deposita em outro.", "Category sums double-count what one protocol deposits in another."))))));
      c.v.status({ source: SRC, ingested: d.ingested_at, base: t(`${d.count} protocolos`, `${d.count} protocols`), ...sourceBadge(SRC, d.ingested_at, 30, d.stale) });
    } catch (e) {
      fill(host, pageErr(e));
    }
  };
  void drawLine();
  void load();
  return el("div", { class: "defi-pg defi-col" }, line, host);
}

function pageStable(c: Ctx) {
  const root = el("div", { class: "defi-pg" }, wait());
  api(`/api/defi/stablecoins?${qs({ n: 150 })}`, { signal: c.v.signal }).then((d) => {
    const cols: Col<Row>[] = [
      { key: "symbol", label: t("Símbolo", "Symbol"), fmt: (x, r) => el("span", { class: `defi-name${r.brl ? " defi-brl" : ""}` }, x) },
      { key: "name", label: t("Nome", "Name") },
      { key: "peg", label: t("Lastro", "Peg") },
      { key: "mechanism", label: t("Mecanismo", "Mechanism"), fmt: (x) => x ?? "—" },
      { key: "price", label: t("Preço US$", "Price US$"), num: true, fmt: (x) => (x == null ? "—" : num(x, 4)) },
      { key: "peg_dev_pct", label: t("Desvio", "Depeg"), num: true, fmt: (x) => sg(x, 2), cls: (x) => (x != null && Math.abs(x) >= 0.5 ? "down" : ""),
        headTitle: t("Preço − 1 (só moedas em US$); vermelho ≥ 0,5%", "Price − 1 (USD pegs only); red at ≥ 0.5%") },
      { key: "supply_usd", label: t("Oferta US$", "Supply US$"), num: true, fmt: (x) => big(x) },
      chgCol("chg_1d", "1D"), chgCol("chg_7d", "7D"), chgCol("chg_30d", "30D"),
      { key: "n_chains", label: t("Redes", "Chains"), num: true },
    ];
    const rows: Row[] = d.rows;
    c.exporters[2] = () => tableExport("defi_stablecoins", rows, cols);
    const brl = box(boxHead(null, t("Real brasileiro (BRL)", "Brazilian real (BRL)")),
      ...(d.brl ?? []).map((r: Row) => el("div", { class: "scr-kv defi-click", role: "button", tabindex: "0", onclick: () => c.detail(`ST:${r.id}`) },
        el("span", { class: "scr-k" }, r.symbol, el("span", { class: "scr-kx defi-dim" }, r.name)),
        el("span", { class: "scr-v" }, `R$ ${big(r.supply_units)}`, " ", el("span", { class: "defi-dim" }, `(${usd(r.supply_usd)})`), " ",
          el("span", { class: sgc(r.chg_7d) }, sg(r.chg_7d))))),
      (d.brl ?? []).length ? null : el("div", { class: "scr-note" }, t("Nenhuma stablecoin em BRL listada.", "No BRL stablecoin listed.")));
    const pegs = box(boxHead(null, t("Por lastro", "By peg")), ...(d.pegs ?? []).slice(0, 10).map((p: Row) => kvRow(p.peg, usd(p.supply_usd), `${share(p.share)} · ${p.n}`)));
    const chains = box(boxHead(null, t("Por rede", "By chain")), ...(d.chains ?? []).slice(0, 12).map((p: [string, number]) => kvRow(p[0], usd(p[1]))));
    fill(root, el("div", { class: "scr-split" },
      el("div", { class: "scr-main defi-main" },
        el("div", {}, kvStrip([[t("Oferta total", "Total supply"), usd(d.total_usd)], ["1D", sg(d.chg_1d, 2), sgc(d.chg_1d)], ["7D", sg(d.chg_7d), sgc(d.chg_7d)],
          ["30D", sg(d.chg_30d), sgc(d.chg_30d)], ["1A", sg(d.chg_1y), sgc(d.chg_1y)], [t("Moedas", "Coins"), String(d.count)]])),
        box(boxHead(null, t("Oferta de stablecoins (US$)", "Stablecoin supply (US$)")), mountain(c.v, (d.history ?? []).map((p: Pt) => [p[0], p[1]]), usd(d.total_usd))),
        el("div", { class: "defi-tbl" }, table(rows, cols, { sortable: true, numbered: true, onRow: (r) => c.detail(`ST:${r.id}`) })),
        errNote(d), note(...(d.notes ?? []))),
      el("div", { class: "scr-side" }, brl, pegs, chains)));
    c.v.status({ source: SRC, ingested: d.ingested_at, base: t(`${d.count} stablecoins`, `${d.count} stablecoins`), ...sourceBadge(SRC, d.ingested_at, 30, d.stale) });
  }, (e) => fill(root, pageErr(e)));
  return root;
}

const FLOWS: [n: number, path: string, type: string | undefined, pt: string, en: string][] = [
  [11, "dexs", undefined, "Volume DEX", "DEX volume"], [12, "fees", "fees", "Taxas", "Fees"], [13, "fees", "revenue", "Receita", "Revenue"]];

function pageFlows(c: Ctx, isCurrent: () => boolean) {
  let k = c.fees ? 1 : 0, chain = "";
  const subs = el("div");
  const line = el("div", { class: "fa-line defi-line" });
  const host = el("div", { class: "defi-host" }, wait());
  const go = (i: number) => { k = i; load(); };
  numberKeys(c.v, (n) => (isCurrent() && n >= 11 && n <= 13 ? (go(n - 11), true) : false));
  const load = async () => {
    const [, path, type, pt, en] = FLOWS[k];
    fill(subs, subsRow(FLOWS.map((f, i) => ({ n: f[0], label: t(f[3], f[4]), on: i === k, run: () => go(i) }))));
    const names: string[] = await c.ov.then((d) => (d.chains ?? []).map((r: Row) => r.name), () => []);
    fill(line, el("label", { class: "fa-lbl" }, t("Rede", "Chain")),
      pickField(chain || t("Todas", "All"), () => [{ label: t("Todas", "All"), checked: !chain, run: () => { chain = ""; load(); } },
        ...names.map((n, i) => ({ label: n, checked: n === chain, sep: i === 0, run: () => { chain = n; load(); } }))], "defi-pick"));
    fill(host, wait());
    try {
      const d = await api(`/api/defi/${path}?${qs({ type, chain: chain || undefined, n: 300 })}`, { signal: c.v.signal, timeoutMs: 60_000 });
      const cols: Col<Row>[] = [
        nameCol(t("Protocolo", "Protocol")), { key: "category", label: t("Categoria", "Category"), fmt: (x) => x ?? "—" },
        { key: "chains", label: t("Redes", "Chains"), fmt: (_x, r) => chainsTxt(r), raw: (r) => (r.chains ?? []).join(" "), title: (r) => (r.chains ?? []).join(", ") },
        { key: "v24h", label: "24h US$", num: true, fmt: (x) => big(x) }, { key: "v7d", label: "7d US$", num: true, fmt: (x) => big(x) },
        { key: "v30d", label: "30d US$", num: true, fmt: (x) => big(x) },
        { key: "share", label: t("Part. 24h", "Share 24h"), num: true, fmt: (x) => share(x) },
        chgCol("chg_1d", "Δ1D", t("24h vs as 24h anteriores", "24h vs the previous 24h")),
        chgCol("chg_7dover7d", "Δ7D", t("7 dias vs os 7 anteriores", "7 days vs the previous 7")),
        chgCol("chg_1m", "Δ30D", t("Vs 30 dias atrás", "Vs 30 days ago")),
      ];
      const rows: Row[] = d.rows;
      c.exporters[3] = () => tableExport(`defi_${type ?? "dex"}${chain ? `_${chain}` : ""}`, rows, cols);
      fill(host, el("div", { class: "defi-pg defi-col" },
        kvStrip([[`${t(pt, en)} 24h`, usd(d.total24h)], ["Δ1D", sg(d.chg_1d), sgc(d.chg_1d)], ["7d", usd(d.total7d)],
          ["Δ7D/7D", sg(d.chg_7dover7d), sgc(d.chg_7dover7d)], ["30d", usd(d.total30d)], ["Δ30D/30D", sg(d.chg_30dover30d), sgc(d.chg_30dover30d)]]),
        el("div", { class: "defi-scroll" }, table(rows, cols, { sortable: true, numbered: true, onRow: (r) => r.slug && c.detail(`P:${r.slug}`) }),
          note(type === "revenue" ? t("Receita: parte das taxas que fica com o protocolo e/ou detentores do token (definição de cada adaptador do DefiLlama).",
            "Revenue: the part of fees kept by the protocol and/or token holders (as each DefiLlama adapter defines it).")
            : type === "fees" ? t("Taxas: o que os usuários pagam (swap, juros, liquidação…); emissores de stablecoin contam o rendimento das reservas.",
              "Fees: what users pay (swaps, interest, liquidations…); stablecoin issuers count reserve yield.")
              : t("Volume à vista de DEX (sem perpétuos nem agregadores, que contam o mesmo volume de novo).",
                "DEX spot volume (no perps nor aggregators, which would count the same volume again)."),
          t(`${d.count} protocolos; janelas de 24h do DefiLlama (UTC).`, `${d.count} protocols; DefiLlama 24h windows (UTC).`)))));
      c.v.status({ source: SRC, ingested: d.ingested_at, base: t(pt, en) + (chain ? ` · ${chain}` : ""), ...sourceBadge(SRC, d.ingested_at, 30, d.stale) });
    } catch (e) {
      fill(host, pageErr(e));
    }
  };
  void load();
  return el("div", { class: "defi-pg defi-col" }, subs, line, host);
}

const FLOORS: [number, string][] = [[250_000, "250 mil"], [1e6, "1 mi"], [10e6, "10 mi"], [100e6, "100 mi"]];
const SORTS: [string, string, string][] = [["apy", "APY", "APY"], ["tvl", "TVL", "TVL"], ["chg_7d", "Δ APY 7D", "Δ APY 7D"], ["mean_30d", "Média 30D", "Mean 30D"]];

function pageYields(c: Ctx) {
  const st = { stable: c.stable, no_il: false, single: false, outliers: false, chain: "", min: 1e6, sort: "apy" };
  let chains: string[] = [];
  const line = el("div", { class: "fa-line defi-line" });
  const host = el("div", { class: "defi-host" }, wait());
  const set = (p: Partial<typeof st>) => { Object.assign(st, p); load(); };
  const drawLine = () => fill(line,
    el("label", { class: "fa-lbl" }, t("Rede", "Chain")),
    pickField(st.chain || t("Todas", "All"), () => [{ label: t("Todas", "All"), checked: !st.chain, run: () => set({ chain: "" }) },
      ...chains.map((n, i) => ({ label: n, checked: n === st.chain, sep: i === 0, run: () => set({ chain: n }) }))], "defi-pick"),
    el("label", { class: "fa-lbl" }, t("TVL mín.", "Min TVL")),
    pickField(`US$ ${FLOORS.find((f) => f[0] === st.min)?.[1] ?? big(st.min)}`, () => FLOORS.map(([x, lb]) => ({ label: `US$ ${lb}`, checked: x === st.min, run: () => set({ min: x }) })), "defi-pick"),
    el("label", { class: "fa-lbl" }, t("Ordem", "Sort")),
    pickField(t(...(SORTS.find((s) => s[0] === st.sort) ?? SORTS[0]).slice(1) as [string, string]),
      () => SORTS.map(([k, pt, en]) => ({ label: t(pt, en), checked: k === st.sort, run: () => set({ sort: k }) })), "defi-pick"),
    el("span", { class: "fa-gap" }),
    toggle(t("Só stablecoins", "Stablecoins only"), st.stable, () => set({ stable: !st.stable })),
    toggle(t("Sem IL", "No IL"), st.no_il, () => set({ no_il: !st.no_il }), t("Sem risco de perda impermanente", "No impermanent-loss risk")),
    toggle(t("Ativo único", "Single asset"), st.single, () => set({ single: !st.single })),
    toggle("Outliers", st.outliers, () => set({ outliers: !st.outliers }), t("Incluir pools que o DefiLlama marca como APY atípico", "Include pools DefiLlama flags as APY outliers")));
  const load = async () => {
    drawLine();
    fill(host, wait());
    try {
      const d = await api(`/api/defi/yields?${qs({ stable: st.stable ? 1 : undefined, no_il: st.no_il ? 1 : undefined, single: st.single ? 1 : undefined,
        outliers: st.outliers ? 1 : undefined, chain: st.chain || undefined, min_tvl: st.min, sort: st.sort, n: 300 })}`, { signal: c.v.signal, timeoutMs: 60_000 });
      chains = d.chains ?? [];
      drawLine();
      const cols: Col<Row>[] = [
        { key: "project", label: t("Projeto", "Project"), fmt: (x) => el("span", { class: "defi-name" }, x) },
        { key: "symbol", label: "Pool", title: (r) => r.meta ?? undefined, fmt: (x, r) => (r.meta ? `${x} · ${r.meta}` : x) },
        { key: "chain", label: t("Rede", "Chain") },
        { key: "tvl", label: "TVL US$", num: true, fmt: (x) => big(x) },
        { key: "apy", label: "APY", num: true, fmt: (x) => (x == null ? "—" : `${num(x, 2)}%`), cls: () => "defi-apy" },
        { key: "apy_base", label: t("Base", "Base"), num: true, fmt: (x) => (x == null ? "—" : `${num(x, 2)}%`) },
        { key: "apy_reward", label: t("Recomp.", "Reward"), num: true, fmt: (x) => (x == null ? "—" : `${num(x, 2)}%`), headTitle: t("Incentivos em tokens", "Token incentives") },
        { key: "chg_1d", label: "Δ1D", num: true, fmt: (x) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, 2)}pp`), cls: (x) => signClass(x) },
        { key: "chg_7d", label: "Δ7D", num: true, fmt: (x) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, 2)}pp`), cls: (x) => signClass(x) },
        { key: "mean_30d", label: t("Média 30D", "Mean 30D"), num: true, fmt: (x) => (x == null ? "—" : `${num(x, 2)}%`) },
        { key: "il_risk", label: "IL", fmt: (x) => (x ? t("sim", "yes") : t("não", "no")) },
        { key: "exposure", label: t("Exposição", "Exposure"), fmt: (x) => (x === "single" ? t("única", "single") : x === "multi" ? t("múltipla", "multi") : "—") },
        { key: "prediction", label: t("Previsão DL", "DL forecast"), fmt: (x, r) => (x ? `${x}${r.pred_prob ? ` ${num(r.pred_prob, 0)}%` : ""}` : "—"),
          headTitle: t("Modelo do DefiLlama para o APY dos próximos 4 semanas — não é recomendação", "DefiLlama's model for the next 4 weeks' APY — not advice") },
      ];
      const rows: Row[] = d.rows;
      c.exporters[4] = () => tableExport("defi_yields", rows, cols);
      fill(host, el("div", { class: "defi-pg defi-col" },
        kvStrip([[t("Pools", "Pools"), String(d.count)], [t("TVL somado", "Summed TVL"), usd(d.tvl)], [t("APY mediano", "Median APY"), d.median_apy == null ? "—" : `${num(d.median_apy, 2)}%`]]),
        el("div", { class: "defi-scroll" }, table(rows, cols, { sortable: true, numbered: true, onRow: (r) => r.project && c.detail(`P:${r.project}`) }), note(...(d.notes ?? [])))));
      c.v.status({ source: SRC, ingested: d.ingested_at, base: t(`${d.count} pools`, `${d.count} pools`), ...sourceBadge(SRC, d.ingested_at, 60, d.stale) });
    } catch (e) {
      fill(host, pageErr(e));
    }
  };
  void load();
  return el("div", { class: "defi-pg defi-col" }, line, host);
}

function pageChains(c: Ctx) {
  const root = el("div", { class: "defi-pg" }, wait());
  api(`/api/defi/chains?${qs({ n: 30, limit: 200 })}`, { signal: c.v.signal, timeoutMs: 60_000 }).then((d) => {
    const cols = chainCols();
    c.exporters[5] = () => tableExport("defi_chains", d.rows, cols);
    fill(root, el("div", { class: "defi-scroll defi-pad" },
      kvStrip([[t("Redes com TVL", "Chains with TVL"), String(d.count)], [t("TVL somado", "Summed TVL"), usd(d.total)]]),
      table(d.rows, cols, { sortable: true, numbered: true, onRow: (r) => c.detail(`CH:${r.name}`) }),
      errNote(d),
      note(t("Variações e minigráfico para as 30 maiores redes (histórico de cada uma).", "Changes and sparkline for the 30 largest chains (each one's history)."), ...(d.caveats ?? []))));
    c.v.status({ source: SRC, ingested: d.ingested_at, base: t(`${d.count} redes`, `${d.count} chains`), ...sourceBadge(SRC, d.ingested_at, 60, d.stale) });
  }, (e) => fill(root, pageErr(e)));
  return root;
}

// ------------------------------------------------------------------ detail

function detailUrl(term: string) {
  const m = /^(P|ST|CH):(.+)$/i.exec(term);
  if (!m) return `/api/defi/detail/${encodeURIComponent(term)}`;
  const k = m[1].toUpperCase(), x = m[2];
  return k === "P" ? `/api/defi/protocol/${encodeURIComponent(x.toLowerCase())}` : k === "ST" ? `/api/defi/stablecoin/${encodeURIComponent(x)}`
    : `/api/defi/chain/${encodeURIComponent(x.replace(/_/g, " "))}`;
}

async function renderDetail(v: View, term: string) {
  const back = () => v.retail([]);
  const titleEl = el("span", {}, term);
  v.tool.replaceChildren(head(redBar({ acts: [actBtn(1, t("DEFI", "DEFI"), back, { title: t("Voltar ao monitor", "Back to the monitor") }),
    menuAct(96, t("Ações", "Actions"), () => [
      { label: t("Monitor DeFi (DEFI)", "DeFi monitor (DEFI)"), run: back },
      { label: t("Protocolos (DEFI PROTOCOLS)", "Protocols (DEFI PROTOCOLS)"), run: () => v.retail(["PROTOCOLS"]) },
      { label: t("Stablecoins (DEFI STABLE)", "Stablecoins (DEFI STABLE)"), run: () => v.retail(["STABLE"]) },
      { label: t("Monitor cripto (CRYPTO)", "Crypto monitor (CRYPTO)"), run: () => v.run("CRYPTO") },
    ])], right: [titleEl] })));
  numberKeys(v, (n) => (n === 1 ? (back(), true) : false));
  loading(v, "DefiLlama");
  try {
    const d = await api(detailUrl(term), { signal: v.signal, timeoutMs: 120_000 });
    const name = d.kind === "stablecoin" ? `${d.symbol} · ${d.name}` : d.name;
    titleEl.textContent = `${name} · ${d.kind === "chain" ? t("Rede", "Chain") : d.kind === "protocol" ? t("Protocolo", "Protocol") : "Stablecoin"}`;
    v.subtitle(name);
    const hist: Pt[] = d.history ?? [];
    let strip: HTMLElement, side: (HTMLElement | null)[], extra: HTMLElement | null = null, chartTitle: string;
    if (d.kind === "stablecoin") {
      chartTitle = t(`Oferta ${d.symbol} (US$)`, `${d.symbol} supply (US$)`);
      strip = kvStrip([[t("Oferta", "Supply"), usd(d.supply_usd)], ["1D", sg(d.chg_1d, 2), sgc(d.chg_1d)], ["7D", sg(d.chg_7d), sgc(d.chg_7d)],
        ["30D", sg(d.chg_30d), sgc(d.chg_30d)], ["1A", sg(d.hist_chg_1y), sgc(d.hist_chg_1y)], [t("Preço", "Price"), d.price == null ? "—" : `US$ ${num(d.price, 4)}`]]);
      side = [box(boxHead(null, t("Moeda", "Coin")), kvRow(t("Lastro", "Peg"), d.peg), kvRow(t("Mecanismo", "Mechanism"), d.mechanism),
        kvRow(t("Em unidades", "In units"), `${d.brl ? "R$ " : ""}${big(d.supply_units)}`), d.peg_dev_pct != null ? kvRow(t("Desvio da paridade", "Peg deviation"), sg(d.peg_dev_pct, 2)) : null,
        kvRow(t("Redes", "Chains"), String(d.n_chains)), d.brl ? el("div", { class: "scr-note defi-brl" }, t("Atrelada ao real (BRL)", "Pegged to the real (BRL)")) : null),
        box(boxHead(null, t("Maiores redes", "Top chains")), ...(d.top_chains ?? []).map((x: [string, number]) => kvRow(x[0], usd(x[1]))))];
      v.setExport(() => ({ name: `defi_${d.symbol}_supply`, header: ["date", "supply_usd"], rows: hist.map((p) => [p[0], p[1]]) }));
    } else {
      chartTitle = `TVL ${usd(d.tvl)}`;
      strip = kvStrip([["TVL", usd(d.tvl)], ["1D", sg(d.chg_1d), sgc(d.chg_1d)], ["7D", sg(d.chg_7d), sgc(d.chg_7d)], ["30D", sg(d.chg_30d), sgc(d.chg_30d)],
        ["1A", sg(d.chg_1y), sgc(d.chg_1y)],
        d.kind === "protocol" ? [t("Categoria", "Category"), d.category ?? "—"] : [t("Part. DeFi", "DeFi share"), share(d.share)],
        d.kind === "protocol" && d.mcap ? ["Mcap/TVL", num(d.mcap_tvl, 2)] : null,
        d.kind === "protocol" && d.share_of_defi != null ? [t("% do TVL DeFi", "% of DeFi TVL"), share(d.share_of_defi), ""] : null]);
      if (d.kind === "chain") {
        const cols: Col<Row>[] = [nameCol(t("Protocolo", "Protocol")), { key: "category", label: t("Categoria", "Category") },
          { key: "chain_tvl", label: t(`TVL em ${d.name}`, `TVL on ${d.name}`), num: true, fmt: (x) => big(x) },
          { key: "share_of_chain", label: t("% da rede", "% of chain"), num: true, fmt: (x) => share(x) },
          { key: "share_of_protocol", label: t("% do protocolo", "% of protocol"), num: true, fmt: (x) => share(x) }, chgCol("chg_1d", "1D"), chgCol("chg_7d", "7D")];
        extra = box(boxHead(null, t(`Protocolos em ${d.name} (${d.n_protocols})`, `Protocols on ${d.name} (${d.n_protocols})`)),
          table(d.protocols ?? [], cols, { sortable: true, numbered: true, onRow: (r) => v.retail([`P:${r.slug.toUpperCase()}`]) }));
        side = [box(boxHead(null, t("Rede", "Chain")), kvRow("Token", d.token ?? "—"), kvRow(t("Part. do DeFi", "Share of DeFi"), share(d.share)),
          kvRow(t("Stablecoins na rede", "Stablecoins on chain"), usd(d.stablecoins_usd)), kvRow(t("Desde", "Since"), date(hist[0]?.[0])))];
        v.setExport(() => tableExport(`defi_chain_${d.name}`, d.protocols ?? [], cols));
      } else {
        const ex = Object.entries(d.extras ?? {}) as [string, number][];
        const EXTRA: Record<string, [string, string]> = { borrowed: ["Emprestado (tomado)", "Borrowed"], staking: ["Staking do token", "Token staking"],
          pool2: ["Pool2", "Pool2"], vesting: ["Vesting", "Vesting"], treasury: ["Tesouraria", "Treasury"] };
        side = [
          box(boxHead(null, t("TVL por rede", "TVL by chain")), ...(d.by_chain ?? []).slice(0, 12).map((x: [string, number]) =>
            el("div", { class: "scr-kv defi-click", role: "button", tabindex: "0", onclick: () => v.retail([`CH:${x[0].replace(/ /g, "_").toUpperCase()}`]) },
              el("span", { class: "scr-k" }, x[0]), el("span", { class: "scr-v" }, usd(x[1]), " ", el("span", { class: "defi-dim" }, share(d.tvl ? (x[1] / d.tvl) * 100 : null)))))),
          ex.length ? box(boxHead(null, t("Fora do TVL", "Outside TVL")), ...ex.map(([k, x]) => kvRow(t(...(EXTRA[k] ?? [k, k])), usd(x)))) : null,
          box(boxHead(null, t("Protocolo", "Protocol")), d.symbol ? kvRow("Token", d.symbol) : null, d.mcap ? kvRow("Mcap", usd(d.mcap)) : null,
            kvRow(t("Redes", "Chains"), String((d.chains ?? []).length || (d.by_chain ?? []).length)),
            d.url ? el("div", { class: "scr-kv" }, el("span", { class: "scr-k" }, "Site"), el("a", { class: "scr-v", href: d.url, target: "_blank", rel: "noopener noreferrer" }, d.url.replace(/^https?:\/\//, ""))) : null,
            d.parent && (d.other_protocols ?? []).length ? el("div", { class: "scr-note" }, `${t("Produtos", "Products")}: ${(d.other_protocols ?? []).join(", ")}`) : null),
          (d.hacks ?? []).length ? box(boxHead(null, t("Incidentes (hacks)", "Incidents (hacks)")), ...d.hacks.slice(-6).map((h: Row) =>
            kvRow(date(h.date), h.amount_musd == null ? "—" : `US$ ${num(h.amount_musd, 1)} mi`, h.classification ?? h.name))) : null,
        ];
        extra = d.description ? el("div", { class: "scr-note defi-desc" }, d.description) : null;
        v.setExport(() => ({ name: `defi_${d.slug}_tvl`, header: ["date", "tvl_usd"], rows: hist.map((p) => [p[0], p[1]]) }));
      }
    }
    fill(v.body, el("div", { class: "scr-pages" }, strip, el("div", { class: "scr-pages-host" }, el("div", { class: "scr-pg" },
      el("div", { class: "scr-split" },
        el("div", { class: "scr-main defi-main" }, box(boxHead(null, chartTitle), mountain(v, hist, chartTitle)), extra,
          (d.hallmarks ?? []).length ? note(`${t("Marcos", "Hallmarks")}: ${d.hallmarks.slice(-5).map((h: [string, string]) => `${date(h[0])} ${h[1]}`).join(" · ")}`) : null,
          note(...(d.caveats ?? []).slice(0, 2))),
        el("div", { class: "scr-side" }, ...side))))));
    v.status({ source: SRC, ingested: d.ingested_at, base: name, ...sourceBadge(SRC, d.ingested_at, 60, d.stale) });
  } catch (e) {
    showError(v, e);
  }
}

// ------------------------------------------------------------------ register

register({
  name: "DEFI",
  title: ["Monitor DeFi (DefiLlama)", "DeFi monitor (DefiLlama)"],
  aliases: ["DEFILLAMA", "TVL"],
  tails: ["CHAINS", "PROTOCOLS", "STABLE", "STABLES", "DEX", "FEES", "YIELDS", "STBL"],
  usage: "DEFI [PROTOCOLS|STABLE|DEX|YIELDS [STBL]|CHAINS|<rede|protocolo|stablecoin>]",
  examples: ["DEFI", "DEFI YIELDS STBL", "DEFI STABLE", "DEFI ETHEREUM", "DEFI AAVE", "DEFI BRLA"],
  help: [
    "Monitor de DeFi sem chave (DefiLlama e alternative.me). Páginas: 1) Visão geral — TVL DeFi total (montanha, 1D/7D/30D/1A), redes por TVL, índice Medo & Ganância cripto (mostrador e histórico de 1 ano), oferta de stablecoins, volume de DEX, taxas e receita; 2) Protocolos — ranking por TVL com filtros de categoria e rede, Mcap/TVL e TVL por categoria; 3) Stablecoins — oferta por moeda, por lastro (USD, EUR, BRL…) e por rede, desvio de paridade, histórico, e as atreladas ao real (BRLA, BRL1, WBRL…); 4) DEX & taxas — sub-abas 11) volume, 12) taxas, 13) receita por protocolo, filtro de rede; 5) Yields — pools com filtros (só stablecoins, rede, TVL mínimo, sem IL, ativo único) e APY base × recompensa; 6) Redes. 'DEFI <termo>' abre o detalhe de uma rede (DEFI ARBITRUM), protocolo (DEFI AAVE, DEFI AAVE-V3, DEFI LDO) ou stablecoin (DEFI USDC) com o histórico. Clique numa linha para o detalhe. Ressalvas: TVL é o valor de mercado dos depósitos e varia com o preço dos tokens; o total e as redes excluem staking líquido e dupla contagem, mas o TVL de cada protocolo não — a soma dos protocolos passa do total. CEX ficam fora. APY é anualizado do último dia e recompensas em token mudam. Pontes (bridges) não estão disponíveis (API paga). Medo & Ganância mede o sentimento do cripto em geral (liderado pelo BTC), não só DeFi. Cache de 30–60 min.",
    "Keyless DeFi monitor (DefiLlama and alternative.me). Pages: 1) Overview — total DeFi TVL (mountain, 1D/7D/30D/1Y), chains by TVL, crypto Fear & Greed index (dial and 1-year history), stablecoin supply, DEX volume, fees and revenue; 2) Protocols — TVL ranking with category and chain filters, Mcap/TVL and TVL by category; 3) Stablecoins — supply by coin, by peg (USD, EUR, BRL…) and by chain, peg deviation, history, and the real-pegged coins (BRLA, BRL1, WBRL…); 4) DEX & fees — sub-tabs 11) volume, 12) fees, 13) revenue by protocol, chain filter; 5) Yields — pools with filters (stablecoins only, chain, minimum TVL, no IL, single asset) and base × reward APY; 6) Chains. 'DEFI <term>' opens a chain (DEFI ARBITRUM), protocol (DEFI AAVE, DEFI AAVE-V3, DEFI LDO) or stablecoin (DEFI USDC) detail with its history. Click a row for its detail. Caveats: TVL is the market value of deposits and moves with token prices; the total and the chains exclude liquid staking and double counting, but each protocol's TVL does not — protocols sum to more than the total. CEXs are left out. APY is annualised from the last day and token rewards change. Bridges are unavailable (paid API). Fear & Greed gauges crypto sentiment at large (BTC-led), not DeFi only. 30–60 min cache.",
  ],
  async render(v) {
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const free = tails.filter((x) => !(x in PAGE_ALIASES) && !FLAGS.has(x));
    if (free.length) return renderDetail(v, free.length === 1 ? free[0] : free.join(" "));
    const pageTail = tails.find((x) => x in PAGE_ALIASES);
    const ov = api(`/api/defi/overview?${qs({ chains: 15 })}`, { signal: v.signal, timeoutMs: 90_000 });
    ov.catch(() => undefined);  // each page reports its own failure
    const exporters: (() => ExportData | null)[] = [];
    const ctx: Ctx = { v, ov, exporters, stable: tails.includes("STBL"), fees: tails.includes("FEES") || tails.includes("TAXAS"), detail: (tail) => v.retail([tail.replace(/ /g, "_").toUpperCase()]) };
    const reload = () => v.retail(v.ctx.tails);
    v.tool.replaceChildren(head(redBar({ acts: [
      menuAct(96, t("Ações", "Actions"), () => [
        { label: t("Atualizar", "Refresh"), run: reload },
        { label: t("Monitor cripto (CRYPTO)", "Crypto monitor (CRYPTO)"), run: () => v.run("CRYPTO") },
        { label: t("Perpétuos (PERP)", "Perpetuals (PERP)"), run: () => v.run("PERP CRYPTO") },
        { label: t("Painel global (GMM)", "Global markets (GMM)"), run: () => v.run("GMM") },
      ]),
    ], right: [t("DefiLlama · Monitor DeFi", "DefiLlama · DeFi Monitor")] })));
    const strip = el("div", { class: "defi-strip" });
    let tabs: ReturnType<typeof pageTabs> | null = null;
    tabs = pageTabs(v, [
      { label: t("Visão geral", "Overview"), build: () => pageOverview(ctx, () => tabs!) },
      { label: t("Protocolos", "Protocols"), build: () => pageProtocols(ctx) },
      { label: "Stablecoins", build: () => pageStable(ctx) },
      { label: t("DEX & taxas", "DEX & fees"), build: () => pageFlows(ctx, () => tabs?.current() === 3) },
      { label: "Yields", build: () => pageYields(ctx) },
      { label: t("Redes", "Chains"), build: () => pageChains(ctx) },
    ], { strip, key: "defi", ...(pageTail ? { start: PAGE_ALIASES[pageTail] } : {}) });
    v.setExport(() => exporters[tabs!.current()]?.() ?? { name: "defi", header: [], rows: [] });
    fill(v.body, tabs.el);
    try {
      const d = await ov;
      const tv = d.tvl ?? {}, f = d.fng?.current;
      fill(strip, kvStrip([[t("TVL DeFi", "DeFi TVL"), usd(tv.tvl)], ["1D", sg(tv.chg_1d), sgc(tv.chg_1d)], ["7D", sg(tv.chg_7d), sgc(tv.chg_7d)],
        ["30D", sg(tv.chg_30d), sgc(tv.chg_30d)], ["1A", sg(tv.chg_1y), sgc(tv.chg_1y)],
        ["Stablecoins", usd(d.stablecoins?.total_usd)], [t("DEX 24h", "DEX 24h"), usd(d.dexs?.total24h)],
        f ? [t("Medo & Ganância", "Fear & Greed"), `${f.value} ${t(f.label, f.label_en)}`, fngBand(f.value)] : null],
        t("TVL sem staking líquido nem dupla contagem (DefiLlama)", "TVL without liquid staking or double counting (DefiLlama)")));
      if (tabs.current() === 0) v.status({ source: SRC, ingested: d.ingested_at, event: tv.as_of, base: t("TVL em US$", "TVL in US$"), ...sourceBadge(SRC, d.ingested_at, 60, d.stale) });
    } catch (e) {
      if ((e as any)?.name !== "AbortError") fill(strip, el("div", { class: "scr-note defi-errs" }, e instanceof Error ? e.message : String(e)));
    }
  },
});
