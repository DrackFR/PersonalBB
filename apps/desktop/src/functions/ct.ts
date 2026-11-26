// CT — futures contract table: every listed month contract of a commodity root (worker commcurve.py: Yahoo month contracts
// or ICE's public pages) with price, change, volume, open interest, expiry and the spread to the front. B3 roots open in FUT.
import { register, secLabel } from "../command";
import { big, date, dateTime, num, pct, signClass, t } from "../format";
import { actBtn, head, menuAct, numberKeys, redBar } from "../screen";
import { stillMatches } from "../shell/marks";
import { secBox } from "../shell/secbox";
import { securityHeader } from "../shell/sechead";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { rebuildOnTheme } from "./charts";
import { rootWord, slope, type Vertex } from "./commcore";
import { commCurve, commRoots, curveTime, rootCommands, rootName, unitText, type CurveData, type RootSpec } from "./commkit";
import "./commkit.css";

const B3_OTHER = new Set(["DI1", "DAP", "DDI", "DOL", "WDO", "IND", "WIN"]);
type Row = Vertex & { chg: number | null; pct: number | null; toFront: number | null; when: string | null; fresh: boolean };
const dg = (x: number) => (Math.abs(x) < 10 ? 4 : 2);

register({
  name: "CT",
  title: ["Tabela de contratos futuros", "Futures Contract Table"],
  tails: ["WTI", "BRENT", "NG", "TTF", "COPPER", "GOLD", "CORN", "SOYBEANS", "COFFEE", "DI1", "DOL", "BGI"],
  usage: "CT [WTI|NG|COPPER|…|DI1|BGI]",
  examples: ["CT WTI", "CT CORN", "CT TTF", "CT DI1"],
  help: ["Todos os vencimentos listados de um futuro: último (com atraso) ou ajuste, variação, compra/venda, volume, contratos em aberto, último dia e diferença para o primeiro vencimento. Raízes da B3 abrem no FUT. Clique num contrato para o gráfico.",
    "Every listed maturity of a future: last (delayed) or settlement, change, bid/ask, volume, open interest, last trading day and spread to the front. B3 roots open in FUT. Click a contract for its chart."],
  async render(v) {
    rebuildOnTheme(v);
    const asked = v.ctx.tails[0] ?? "WTI";
    const w = rootWord(asked);
    if (B3_OTHER.has(w)) return v.run(`FUT ${v.ctx.tails.map(rootWord).join(" ")}`);
    loading(v, "Yahoo · ICE");
    let roots: RootSpec[];
    try { roots = await commRoots(v.signal); } catch (e) { return showError(v, e); }
    const spec = roots.find((r) => r.root === w) ?? roots.find((r) => r.alias.includes(w));
    if (!spec) return emptyState(v, `${asked}: sem tabela de contratos nas fontes gratuitas`, `${asked}: no contract table in the free sources`, ["CT WTI", "CT CORN", "FUT DI1"]);
    if (spec.src === "b3") return v.run(`FUT ${spec.root}`);
    await renderTable(v, spec, roots);
  },
});

async function renderTable(v: View, spec: RootSpec, roots: RootSpec[]) {
  const hd = spec.sec ? securityHeader(v, { sec: spec.sec, own: false }) : null;
  let d: CurveData, rows: Row[] = [];
  const label = (r: RootSpec) => (r.sec && r.src !== "b3" ? secLabel(r.sec) : `${r.root} Comdty`);
  v.tool.replaceChildren(head(redBar({
    box: secBox({ sec: spec.sec ?? undefined, label: label(spec), pick: (id) => v.run(`CT ${id}`),
      choices: (typed) => roots.map((r) => ({ id: r.root, label: label(r), name: `${rootName(r)} (${unitText(r.unit)})` })).filter((c) => stillMatches(typed, { label: `${c.id} ${c.label}`, name: c.name })) }),
    acts: [actBtn(95, "CCRV", () => v.run(`CCRV ${spec.root}`), { title: t("Curva destes contratos", "Curve of these contracts") }),
      menuAct(96, t("Ações", "Actions"), () => [{ label: t("Exportar CSV", "Export CSV"), run: () => v.exportCsv?.() }, { label: t("Atualizar agora", "Refresh now"), run: () => void refresh(false) },
        ...rootCommands(v, { root: spec.root, sec: spec.sec, cot: spec.cot, family: spec.cls !== "FOREST" }).filter((m) => !/^(CT|CCRV) /.test(m.label)).map((m, i) => ({ ...m, sep: i === 0 }))])],
    right: [t("Tabela de contratos futuros", "Futures Contract Table")],
  })));
  numberKeys(v, (n) => {
    const b = n === 95 || n === 96 ? v.tool.querySelector<HTMLElement>(`.fa-bar [data-n="${n}"]`) : null;
    if (b) setTimeout(() => b.click());
    if (!b && n >= 1 && n <= rows.length) { const r = rows[n - 1]; if (r.sec) v.run(`${r.sec} GP`); return !!r.sec; }
    return !!b;
  });
  /** Today's trades show the time only, older ones the date: the long "date, time" pushed the table past the panel. */
  const shortWhen = (x: string | null | undefined) => {
    if (!x) return null;
    if (x.length <= 10) return date(x);
    const d = new Date(x);
    return d.toDateString() === new Date().toDateString() ? d.toLocaleTimeString(t("pt-BR", "en-US"), { hour: "2-digit", minute: "2-digit" }) : date(x.slice(0, 10));
  };
  const price = (x: number | null | undefined) => (x == null ? null : num(x, dg(x)));
  const cols: Col<Row>[] = [
    { key: "symbol", label: t("Contrato", "Contract"), cls: () => "comm-product" },
    { key: "month", label: t("Mês", "Month") },
    { key: "value", label: t("Último / ajuste", "Last / settle"), num: true, fmt: price, title: (r) => (r.kind === "last" ? t("Último negócio da sessão", "Last trade of the session") : t("Ajuste", "Settlement")) },
    { key: "kind", label: t("T", "K"), fmt: (x) => (x === "last" ? t("U", "L") : t("A", "S")), title: (r) => (r.kind === "last" ? t("Último negócio", "Last trade") : t("Ajuste", "Settlement")) },
    { key: "chg", label: t("Var.", "Chg"), num: true, fmt: (x) => (x == null ? null : `${x > 0 ? "+" : ""}${num(x, dg(x))}`), cls: signClass },
    { key: "pct", label: t("Var. %", "Chg %"), num: true, fmt: (x) => (x == null ? null : `${x > 0 ? "+" : ""}${pct(x, 2)}`), cls: signClass },
    { key: "bid", label: t("Compra", "Bid"), num: true, fmt: price }, { key: "ask", label: t("Venda", "Ask"), num: true, fmt: price },
    { key: "open", label: t("Abert.", "Open"), num: true, fmt: price }, { key: "high", label: t("Máx.", "High"), num: true, fmt: price }, { key: "low", label: t("Mín.", "Low"), num: true, fmt: price },
    { key: "prev", label: t("Ajuste ant.", "Prev settle"), num: true, fmt: price },
    { key: "volume", label: t("Volume", "Volume"), num: true, fmt: (x) => big(x, 0) }, { key: "oi", label: t("Em aberto", "Open int."), num: true, fmt: (x) => big(x, 0) },
    { key: "toFront", label: t("− 1º venc.", "− front"), num: true, fmt: (x) => (x == null ? null : `${x > 0 ? "+" : ""}${num(x, dg(x))}`), cls: signClass },
    { key: "expiry", label: t("Último dia", "Last day"), fmt: (x, r) => `${date(x)}${r.expiry_rule ? "*" : ""}` },
    { key: "when", label: t("Hora", "Time"), fmt: (x) => shortWhen(x), title: (r) => (r.when && r.when.length > 10 ? dateTime(r.when) : ""), cls: (_, r) => (r.fresh ? "" : "muted") },
  ];
  /** Columns that fit the panel: 17 do not fit below ~1650 px, so the least used go first (they stay in the CSV export). */
  const tierOf = (w: number) => (w <= 0 || w >= 1650 ? 0 : w >= 1250 ? 1 : w >= 1000 ? 2 : 3);
  const DROP: string[][] = [[], ["bid", "ask"], ["bid", "ask", "open", "high", "low"], ["bid", "ask", "open", "high", "low", "prev", "expiry", "toFront"]];
  let tier = tierOf(v.body.clientWidth);
  const shownCols = () => cols.filter((c) => !DROP[tier].includes(c.key));
  const ro = new ResizeObserver(() => { const n = tierOf(v.body.clientWidth); if (n !== tier && v.body.clientWidth > 0) { tier = n; void refresh(false); } });
  ro.observe(v.body);
  v.onDispose(() => ro.disconnect());
  async function refresh(first: boolean) {
    try { d = await commCurve(spec.root, null, v.signal); } catch (e) {
      if (first) { hd?.update(null); showError(v, e); }
      return;
    }
    if (v.signal.aborted) return;
    const front = d.points[0];
    const live = new Set(d.points.map((p) => p.symbol));
    rows = d.contracts.filter((c) => c.value != null).map((c) => ({ ...c, chg: c.prev == null ? null : c.value - c.prev, pct: c.prev ? c.value / c.prev - 1 : null,
      toFront: front && c.symbol !== front.symbol ? c.value - front.value : null, fresh: live.has(c.symbol),
      when: c.kind === "last" && c.epoch ? new Date(c.epoch * 1000).toISOString() : c.date }));
    if (!rows.length) return emptyState(v, `${rootName(spec)}: nenhum contrato com preço (${d.source})`, `${rootName(spec)}: no priced contract (${d.source})`, ["CT WTI"]);
    const vol = rows.reduce((s, r) => s + (r.volume ?? 0), 0), oi = rows.reduce((s, r) => s + (r.oi ?? 0), 0), sl = slope(d.points);
    fill(v.body,
      el("div", { class: "chips", style: { padding: "4px 8px" } },
        el("span", { class: "covchip" }, `${rootName(spec)} · ${spec.exchange} · ${unitText(spec.unit)}${spec.size ? ` · ${spec.size}` : ""}${spec.tick ? ` · tick ${spec.tick}` : ""}`),
        el("span", { class: "covchip" }, `${rows.length} ${t("contratos", "contracts")} · ${t("volume", "volume")} ${big(vol, 0)}${oi ? ` · ${t("em aberto", "open interest")} ${big(oi, 0)}` : ""}`),
        sl ? el("span", { class: "covchip" }, `${sl.value >= 0 ? "Contango" : "Backwardation"} ${sl.months}m ${sl.pct > 0 ? "+" : ""}${num(sl.pct * 100, 1)}%`) : null,
        ...d.errors.map((e) => el("span", { class: "covchip down" }, e))),
      table(rows, shownCols(), { numbered: true, onRow: (r) => { if (r.sec) v.run(`${r.sec} GP`); }, sec: (r) => r.sec, rowClass: (r) => (r.fresh ? "" : "muted") }),
      el("div", { class: "note" }, t(
        "Último = negócio da sessão corrente, com atraso; Ajuste = fechamento de ajuste mais recente da fonte. Linhas apagadas: sem preço há mais de 10 dias, fora da curva. * último dia pela regra da bolsa (a fonte não informa).",
        "Last = trade of the running session, delayed; Settle = the source's latest settlement. Dimmed rows: no price for over 10 days, left out of the curve. * last day from the exchange rule (not given by the source)."),
        spec.src === "ice" ? t(" ICE: só contratos negociados, sem contratos em aberto.", " ICE: traded contracts only, no open interest.") : ""));
    const f = rows[0];
    hd?.update({ last: f.value, chg: f.chg, pct: f.pct == null ? null : f.pct * 100, currency: spec.currency === "USX" ? null : spec.currency, date: f.when, source: d.source, ingested: d.ingested_at, stale: d.stale,
      open: f.open, high: f.high, low: f.low, bid: f.bid, ask: f.ask, volume: f.volume });
    v.setExport(() => tableExport(`contracts_${spec.root}_${d.asOf}`, rows, cols));
    v.subtitle(`${rootName(spec)} · ${curveTime(d)}`);
    v.status({ source: d.source, event: d.asOf, ingested: d.ingested_at, base: `${unitText(spec.unit)} · ${d.delay}`, ...sourceBadge(d.source, d.ingested_at, 15, d.stale) });
  }
  await refresh(true);
  const timer = setInterval(() => { if (!document.hidden) void refresh(false); }, 60_000);
  v.onDispose(() => clearInterval(timer));
}
