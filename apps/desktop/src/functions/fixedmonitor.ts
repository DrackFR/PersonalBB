import { api, qs } from "../api";
import { t } from "../format";
import type { View } from "../types";
import { el, sourceBadge } from "../ui";
import { n, tr } from "./ratesxkit";
import "./fixedmonitor.css";

type Value = number | null;
const button = (label: string, run: () => void, active = false) =>
  el("button", { type: "button", class: active ? "on" : "", onclick: run }, label);
function exportButton(v: View, ready: boolean) {
  const b = button(t("Exportar", "Export"), () => v.exportCsv?.());
  b.disabled = !ready || !v.exportCsv;
  return b;
}
const strip = (...nodes: (Node | string)[]) => el("div", { class: "fm-strip" }, ...nodes);
const caption = (text: string) => el("div", { class: "fm-caption" }, text);
const muted = (text: string) => el("div", { class: "fm-muted" }, text);
const change = (x: Value, digits = 1, inverse = true) =>
  el("span", { class: !x ? "" : (x < 0) === inverse ? "fm-pos" : "fm-neg" }, x && x > 0 ? "+" : "", n(x, digits));
const row = (...cells: (Node | string)[]) => el("tr", {}, cells.map(c => el("td", {}, c)));
const grid = (...labels: string[]) => el("table", { class: "fm-grid" },
  el("thead", {}, el("tr", {}, labels.map(l => el("th", {}, l)))));
const scroll = (node: Node) => el("div", { class: "fm-scroll" }, node);
const unavailable = () => t("Indisponível", "Unavailable");
const waiting = () => t("Carregando…", "Loading…");
const get = (v: View, path: string) => api(path, { signal: v.signal, timeoutMs: 90000 });

function range(low: Value, high: Value, last: Value, digits: number, avg?: number) {
  if (low == null || high == null || last == null || high < low) return "—";
  const mark = (x: number, cls: string) => el("i", { class: cls, title: n(x, digits),
    style: { left: (high === low ? 50 : Math.min(100, Math.max(0, (x - low) * 100 / (high - low)))) + "%" } });
  return el("div", { class: "fm-range" }, n(low, digits),
    el("div", {}, avg == null ? null : mark(avg, "avg"), mark(last, "last")), n(high, digits));
}

function news(v: View, q: string) {
  const list = muted(waiting());
  get(v, "/api/krns/news?" + qs({ q })).then(d => {
    const items = (d.items ?? []).slice(0, 6);
    list.replaceChildren(...items.map((item: any) => el("a", {
      href: /^https?:\/\//i.test(item.url) ? item.url : undefined, target: "_blank", rel: "noopener noreferrer",
    }, el("span", {}, item.title), el("small", {}, item.source, " ", item.published_at?.slice(0, 10)))));
    if (!items.length) list.textContent = t("Sem notícias", "No headlines");
  }).catch(() => { list.textContent = unavailable(); });
  return el("section", { class: "fm-news" }, caption(t("Notícias", "News Headlines") + "  /  " + q), list);
}

// Each point is an observed level or a reconstructed period endpoint. No interpolation of missing quotes.
function lines(series: number[][], compact = false) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const w = compact ? 58 : 450, h = compact ? 17 : 190;
  svg.setAttribute("viewBox", "0 0 " + w + " " + h);
  svg.setAttribute("class", compact ? "fm-mini" : "fm-plot");
  const values = series.flat().filter(Number.isFinite);
  const lo = Math.min(...values), hi = Math.max(...values);
  series.forEach((points, idx) => {
    const path = document.createElementNS(svg.namespaceURI, "path");
    let pen = "M", d = "";
    points.forEach((x, i) => {
      if (!Number.isFinite(x)) { pen = "M"; return; }
      const y = hi === lo ? h / 2 : 2 + (hi - x) * (h - 4) / (hi - lo);
      d += pen + (1 + i * (w - 2) / Math.max(points.length - 1, 1)) + "," + y;
      pen = "L";
    });
    path.setAttribute("d", d);
    path.setAttribute("stroke", idx ? "var(--bb-cyan)" : "currentColor");
    path.setAttribute("fill", "none");
    svg.append(path);
  });
  return svg;
}

function analysis(v: View, r: any) {
  const dialog = el("dialog", { class: "fm-dialog" });
  const cards = el("div", { class: "fm-cards" });
  const tile = (label: string, value: string, delta: Node) =>
    el("div", {}, label, el("strong", {}, value), delta);
  const cds = muted("CDS · " + waiting()), markets = muted(waiting());
  cards.append(tile(r.symbol + " · Δ bp", n(r.y, 3) + "%", change(r.d1_bp)), cds, markets);
  dialog.append(caption(t("Análise", "Security Analysis") + "   /   " + tr(r.name) + "   ·   " + r.symbol),
    news(v, r.name[1] + " government bonds"), caption(t("Outros mercados", "Other Markets") + " · TradingView / Yahoo / DTCC"),
    cards, strip(button(t("Curva", "Curve"), () => { dialog.close(); v.retail([r.code]); }),
      button(t("Fechar", "Close"), () => dialog.close())));
  dialog.addEventListener("close", () => dialog.remove(), { once: true });
  v.body.append(dialog);
  dialog.showModal();
  get(v, "/api/emmonitor?set=all").then(d => {
    const m = d.rows.find((x: any) => x.code === r.code);
    markets.remove();
    if (m?.equity) cards.append(tile(m.index + " · Δ %", n(m.equity.last), change(m.equity.d1_pct, 2, false)));
    if (m?.fx) cards.append(tile("USD/" + m.ccy + " · Δ " + m.ccy + " %", n(m.fx.last, 4), change(m.fx.d1_pct, 2, false)));
  }).catch(() => { markets.textContent = unavailable(); });
  get(v, "/api/sovcds?days=10").then(d => {
    const c = d.rows.find((x: any) => x.code === r.code);
    if (c?.spread_bp == null) { cds.textContent = "CDS 5Y · —"; return; }
    cds.replaceWith(tile("CDS 5Y · " + t("implícito", "implied") + " · " + c.date,
      n(c.spread_bp, 1) + " bp", el("span", {}, change(c.chg_bp), " bp · " + (c.since ?? "—"))));
  }).catch(() => { cds.textContent = "CDS · " + unavailable(); });
}

const regions = [
  [t("Américas", "Americas"), "US CA BR AR MX CL CO PE"],
  ["EMEA", "GB FR DE IT ES PT SE NL CH GR"],
  [t("Ásia/Pacífico", "Asia/Pacific"), "JP AU NZ KR CN HK TW IN MY ID TH SG PH VN PK BD"],
];
function region(code: string) {
  return regions[0][1].split(" ").includes(code) ? 0 : regions[2][1].split(" ").includes(code) ? 2 : 1;
}

export function worldBoard(v: View, set: string) {
  const root = el("div", { class: "fm" });
  v.body.replaceChildren(root);
  let tenor = "10Y", tab = 0, regional = true, seq = 0;
  let data: any;
  let precision = 3;
  const draw = () => {
    const pick = el("select", { onchange: () => { tenor = pick.value; void load(); } },
      ["02Y", "05Y", "10Y", "30Y"].map(x => el("option", { value: x, selected: tenor === x }, x.replace(/^0/, ""))));
    root.replaceChildren(strip(button(regional ? "Regional" : "Yield ↓", () => { regional = !regional; draw(); }, true),
      exportButton(v, !!data?.rows.length), t("Prazo", "Maturity"), pick,
      ...[t("Títulos", "Bonds"), "Spreads", t("Curvas", "Curves")].map((x, i) => button(x, () => { tab = i; draw(); }, i === tab)),
      button(t("Decimais", "Decimals") + " " + precision, () => { precision = precision === 3 ? 2 : 3; draw(); })));
    if (!data) { root.append(muted(waiting())); return; }
    const rows = [...data.rows];
    const rank = (r: any) => {
      const i = regions[region(r.code)][1].split(" ").indexOf(r.code);
      return region(r.code) * 100 + (i < 0 ? 99 : i);
    };
    if (regional) rows.sort((a, b) => rank(a) - rank(b));
    const labels = [t("País", "Country"), t("Referência", "Benchmark"), ...[
      [t("Preço", "Price"), "Δ", "Yld %", "Δ bp", "1M→0", "52W   Low • High"],
      ["Yld %", "vs US bp", "vs DE bp", "1D", "1W", "1M", "YTD", "1Y"],
      ["2Y %", "10Y %", "10−2 bp", tenor + " %", t("Curva", "Curve")],
    ][tab]];
    const table = grid(...labels);
    const body = table.createTBody();
    let previous = -1;
    for (const r of rows) {
      const group = region(r.code);
      if (regional && previous !== group) {
        body.append(el("tr", { class: "fm-group" }, el("td", { colspan: labels.length }, regions[group][0])));
        previous = group;
      }
      const trend = el("span", { title: "1M · 1W · 1D · " + t("Atual", "Now"), class: r.d1_bp > 0 ? "fm-neg" : "fm-pos" },
        lines([[r.m1_bp, r.w1_bp, r.d1_bp, 0].map(x => x == null ? NaN : r.y - x / 100)], true));
      const cells = tab === 0 ? [n(r.price, precision), change(r.price_change, precision, false), n(r.y, precision), change(r.d1_bp), trend, range(r.low, r.high, r.y, precision)]
        : tab === 1 ? [n(r.y, precision), n(r.vs_us_bp, 1), n(r.vs_de_bp, 1), ...[r.d1_bp, r.w1_bp, r.m1_bp, r.ytd_bp, r.y1_bp].map(x => change(x))]
        : [n(r.y2, precision), n(r.y10, precision), n(r.slope_bp, 1), n(r.y, precision), button(t("Abrir »", "Open »"), () => v.retail([r.code]))];
      const line = row(button(tr(r.name), () => analysis(v, r)), button(r.symbol.slice(4) + " ↗", () => v.retail([r.code])), ...cells);
      line.title = r.description ?? r.symbol;
      body.append(line);
    }
    const keys = ["code","symbol","price","price_change","y","d1_bp","low","high","vs_us_bp","vs_de_bp","w1_bp","m1_bp","ytd_bp","y1_bp","y2","y10","slope_bp"];
    v.setExport(() => ({ name: "WB_" + tenor, header: keys, rows: rows.map(r => keys.map(k => r[k])) }));
    root.append(muted(t("País → análise · Referência → curva · Atrasado", "Country → analysis · Benchmark → curve · Delayed") +
      " · " + data.source + " · " + (data.ingested_at ?? data.fetched_at)), rows.length ? scroll(table) : muted(unavailable()));
  };
  async function load() {
    const id = ++seq;
    data = null;
    draw();
    try {
      const result = await get(v, "/api/worldyields?" + qs({ set, tenor }));
      if (id !== seq || v.signal.aborted) return;
      data = result;
      v.status({ source: data.source, ...sourceBadge("WB", data.ingested_at ?? data.fetched_at, 30, !!data.stale) });
      draw();
    } catch (e) {
      if (id === seq) root.replaceChildren(muted(String(e)), button(t("Repetir", "Retry"), load));
    }
  }
  return load();
}

type History = [string, number][];
interface Spread { id: string; name: string[]; group: string; points: History }

function stats(points: History) {
  const values = points.map(p => p[1]);
  const last = values.at(-1) ?? null;
  const delta = (days: number) => {
    if (last == null) return null;
    const end = Date.parse(points.at(-1)![0]) - days * 86400000;
    for (let i = points.length - 2; i >= 0; i--) if (Date.parse(points[i][0]) <= end) return last - values[i];
    return null;
  };
  return { last, day: delta(1), week: delta(7), month: delta(30), low: last == null ? null : Math.min(...values),
    high: last == null ? null : Math.max(...values), avg: values.reduce((a, b) => a + b, 0) / values.length };
}

function chart(base: Spread, selected: Spread, days: number) {
  const box = el("section", { class: "fm-chart" });
  const cutoff = Date.parse(base.points.at(-1)?.[0] ?? "") - days * 86400000;
  const points = base.points.filter(p => Date.parse(p[0]) >= cutoff);
  const other = new Map(selected.points);
  const series = [points.map(p => p[1])];
  if (base !== selected) series.push(points.map(p => other.get(p[0]) ?? NaN));
  if (points.length < 2) return muted(unavailable());
  const values = series.flat().filter(Number.isFinite);
  const readout = muted("");
  const plot = lines(series);
  const read = (i: number) => {
    readout.textContent = points[i][0] + "   ·   " + series.map(s => n(s[i], 1)).join(" / ") + " bp";
  };
  read(points.length - 1);
  plot.addEventListener("pointermove", e => {
    const rect = plot.getBoundingClientRect();
    read(Math.max(0, Math.min(points.length - 1, Math.round((e.clientX - rect.left) / rect.width * (points.length - 1)))));
  });
  box.append(caption(t("Gráfico de spreads", "Spread Chart") + " · OAS bp"),
    el("div", { class: "fm-key" }, tr(base.name), base === selected ? null : el("span", {}, "  /  " + tr(selected.name))),
    readout, muted(n(Math.max(...values), 1)), plot, muted(n(Math.min(...values), 1)),
    strip(points[0][0], "→", points.at(-1)![0]));
  return box;
}

export function creditBoard(v: View) {
  const root = el("div", { class: "fm" });
  v.body.replaceChildren(root);
  const groups = ["ig", "hy", "em"];
  const names = [t("Grau de investimento", "Investment Grade"), "High Yield", t("Emergentes", "Emerging Markets")];
  let group = Math.max(0, groups.indexOf(v.ctx.tails[0]?.toLowerCase()));
  let days = 30, selected = 1;
  let spreads: Spread[] = [], etfs: any[] = [];
  let info = waiting(), etfInfo = waiting();
  const topics = ["investment grade corporate bonds", "high yield bonds", "emerging market debt"];
  let headlines = news(v, topics[group]);
  function draw() {
    const rows = spreads.filter(r => r.group === groups[group]);
    const base = rows[0], compare = rows[selected] ?? base;
    const ticker = ["LQD", "HYG", "EMB"][group];
    const etf = etfs.find(r => r.symbol.endsWith(":" + ticker));
    const summary = grid("USD · ICE BofA", "OAS bp", "Δ bp", "52W   Low ◆ Avg ● Now   High");
    if (base) {
      const s = stats(base.points);
      summary.createTBody().append(row(tr(base.name), n(s.last, 1), change(s.day), range(s.low, s.high, s.last, 1, s.avg)));
    }
    const fund = grid("ETF · " + etfInfo, t("Preço USD", "Price USD"), "Δ %", "52W   Low ● Now   High");
    fund.createTBody().append(row(ticker, n(etf?.last), change(etf?.d1_pct, 2, false), range(etf?.low, etf?.high, etf?.last, 2)));
    root.replaceChildren(strip("USD", ...names.map((name, i) => button(name, () => {
      group = i;
      selected = 1;
      headlines = news(v, topics[i]);
      draw();
    }, group === i)), exportButton(v, !!base)),
      muted(info + (base?.points.length ? " · OAS " + base.points.at(-1)![0] : "")), scroll(summary), scroll(fund));
    if (base) {
      const table = grid(group === 2 ? t("Segmento", "Segment") : "Rating", "OAS", "1D", "1W", "1M");
      const body = table.createTBody();
      rows.forEach((r, i) => {
        const s = stats(r.points);
        const line = row(button(i ? tr(r.name) : names[group], () => { selected = i; draw(); }),
          n(s.last, 1), change(s.day), change(s.week), change(s.month));
        line.title = r.id + " · " + (r.points.at(-1)?.[0] ?? "—");
        if (r === compare) line.className = "fm-picked";
        body.append(line);
      });
      root.append(el("div", { class: "fm-pair" }, el("section", {}, caption("OAS · bp"), scroll(table)),
        el("section", {}, strip(...[30, 90, 180, 365].map((d, i) =>
          button(["1M", "3M", "6M", "1Y"][i], () => { days = d; draw(); }, days === d))), chart(base, compare, days))));
      v.setExport(() => ({ name: "FICM_" + ticker, header: ["FRED", "Index", "Date", "OAS bp"],
        rows: rows.flatMap(r => r.points.map(([date, x]) => [r.id, tr(r.name), date, x])) }));
    }

    root.append(headlines);
  }
  draw();
  void get(v, "/api/bondindices?mode=ETF").then(d => {
    etfs = d.rows;
    etfInfo = d.source + (d.stale ? " · stale" : " · " + t("atrasado", "delayed"));
  }, () => { etfInfo = unavailable(); }).then(draw);
  return get(v, "/api/bondindices?mode=FICM").then(d => {
    spreads = d.rows;
    info = d.source + " · " + (d.ingested_at ?? d.fetched_at);
    v.status({ source: d.source, ...sourceBadge("FICM", d.ingested_at ?? d.fetched_at, 1440, !!d.stale) });
  }, e => { info = "FRED · " + String(e); }).then(draw);
}
