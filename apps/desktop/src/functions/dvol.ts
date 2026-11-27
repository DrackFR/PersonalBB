// DVOL — Deribit crypto volatility, option term structure/smile, OI and futures basis (BTC & ETH).
// Data: /api/deribit/overview/<ccy> and /api/deribit/chain/<ccy> (deribit_api.py -> sources/deribit.py, keyless).
import { LineSeries, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, signClass, t } from "../format";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { cssVar, onThemeChange } from "../design/theme";
import { makeChart } from "./charts";

const CCYS = ["BTC", "ETH"] as const;
const PERIODS: [tail: string, days: number][] = [["30D", 30], ["90D", 90], ["180D", 180], ["1Y", 365]];
type TabKey = "vol" | "term" | "futures" | "chain";
const TABS: [TabKey, string, string][] = [
  ["vol", "DVOL & HV", "DVOL & HV"],
  ["term", "Termo & Sorriso", "Term & Smile"],
  ["futures", "Futuros & Basis", "Futures & Basis"],
  ["chain", "OI & Cadeia", "OI & Chain"],
];

function ensureStyle() {
  if (document.getElementById("dvol-style")) return;
  document.head.append(el("style", { id: "dvol-style" },
    ".dv-root { display: flex; flex-direction: column; gap: 10px; padding: 8px; }" +
    ".dv-chart { height: 260px; border: 1px solid var(--border); border-radius: var(--r-md); overflow: hidden; }" +
    ".dv-svg { width: 100%; height: 200px; display: block; }" +
    ".dv-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 10px; }" +
    ".dv-err { color: var(--down); font-size: var(--fs-sm); padding: 4px 8px; border: 1px solid var(--border); border-radius: var(--r-sm); }" +
    ".dv-leg { display: flex; gap: 14px; font-size: var(--fs-xs); color: var(--text-secondary); padding: 6px 10px 0; }"));
}

const pp = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : x < 0 ? "−" : ""}${num(Math.abs(x), d)} pp`);
const pctv = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${num(x, d)}%`);
const signedPct = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : x < 0 ? "−" : ""}${num(Math.abs(x), d)}%`);

function curveSvg(pts: { x: number; y: number; label: string }[], yUnit = "%"): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const w = 640, h = 190, pl = 46, pr = 18, pt = 14, pb = 28;
  const s = document.createElementNS(ns, "svg");
  s.setAttribute("viewBox", `0 0 ${w} ${h}`);
  s.setAttribute("class", "dv-svg");
  const add = (tag: string, attrs: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(ns, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
    if (text != null) e.textContent = text;
    s.append(e);
    return e;
  };
  if (pts.length < 2) {
    add("text", { x: w / 2, y: h / 2, "text-anchor": "middle", fill: "var(--text-muted)", "font-size": 12 }, t("Sem pontos suficientes", "Not enough points"));
    return s;
  }
  const xs = pts.map((p) => p.x), ys = pts.map((p) => p.y);
  const x0 = Math.min(...xs), x1 = Math.max(...xs) || x0 + 1;
  let y0 = Math.min(...ys), y1 = Math.max(...ys);
  if (y1 - y0 < 1) { y0 -= 1; y1 += 1; }
  const pad = (y1 - y0) * 0.1;
  y0 -= pad; y1 += pad;
  const sx = (x: number) => pl + ((x - x0) / Math.max(1e-9, x1 - x0)) * (w - pl - pr);
  const sy = (y: number) => pt + (1 - (y - y0) / Math.max(1e-9, y1 - y0)) * (h - pt - pb);
  for (let i = 0; i <= 3; i++) {
    const yv = y0 + ((y1 - y0) * i) / 3;
    const py = sy(yv);
    add("line", { x1: pl, y1: py, x2: w - pr, y2: py, stroke: "var(--border)", "stroke-dasharray": "2 3" });
    add("text", { x: pl - 6, y: py + 3, "text-anchor": "end", fill: "var(--text-muted)", "font-size": 10 }, `${num(yv, 1)}${yUnit}`);
  }
  const d = pts.map((p, i) => `${i === 0 ? "M" : "L"}${sx(p.x).toFixed(1)},${sy(p.y).toFixed(1)}`).join(" ");
  add("path", { d, fill: "none", stroke: "var(--series-1)", "stroke-width": 2 });
  const step = Math.max(1, Math.ceil(pts.length / 8));
  pts.forEach((p, i) => {
    const cx = sx(p.x), cy = sy(p.y);
    const dot = add("circle", { cx, cy, r: 3.5, fill: "var(--series-1)" });
    const title = document.createElementNS(ns, "title");
    title.textContent = `${p.label}: ${num(p.y, 2)}${yUnit}`;
    dot.append(title);
    if (i % step === 0 || i === pts.length - 1) {
      add("text", { x: cx, y: h - 8, "text-anchor": "middle", fill: "var(--text-muted)", "font-size": 10 }, p.label);
    }
  });
  return s;
}

register({
  name: "DVOL",
  title: ["Volatilidade cripto (Deribit)", "Crypto volatility (Deribit)"],
  aliases: ["DERIBIT", "CVOL"],
  tails: ["BTC", "ETH", "30D", "90D", "180D", "1Y"],
  usage: "DVOL [BTC|ETH] [30D|90D|180D|1Y]",
  examples: ["DVOL", "DVOL BTC 90D", "DVOL ETH 1Y"],
  help: [
    "Volatilidade implícita e derivativos cripto da Deribit (API pública, sem chave) para BTC e ETH: índice DVOL (vol implícita de 30 dias) contra volatilidade histórica/realizada, estrutura a termo da IV ATM com risk reversal e butterfly de 25Δ, sorriso por vencimento, curva de futuros com basis anualizado e funding 8h, e distribuição de contratos em aberto (OI) por strike com max pain. Use BTC IVS ou ETH IVS para a superfície 3D completa.",
    "Crypto implied volatility and derivatives from Deribit (public keyless API) for BTC and ETH: DVOL 30-day implied volatility index vs historical/realised volatility, ATM IV term structure with 25Δ risk reversal and butterfly, expiry smile, futures curve with annualised basis and 8h funding, and open interest by strike with max pain. Use BTC IVS or ETH IVS for the full 3D surface.",
  ],
  async render(v) {
    ensureStyle();
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const ccy = (CCYS.find((c) => tails.includes(c)) ?? (v.ctx.security?.toUpperCase().startsWith("ETH") ? "ETH" : "BTC")) as "BTC" | "ETH";
    const per = PERIODS.find(([k]) => tails.includes(k)) ?? PERIODS[1];
    let tab: TabKey = "vol";
    let data: any = null;
    let smileExp: string | null = null;
    let chainExp: string | null = null;

    const go = (nextCcy = ccy, nextPer = per[0]) => v.retail([nextCcy, ...(nextPer === "90D" ? [] : [nextPer])]);
    const tool = () => v.tool.replaceChildren(
      el("span", { class: "seg", role: "group", "aria-label": t("Moeda", "Currency") }, ...CCYS.map((c) =>
        el("button", { type: "button", class: c === ccy ? "on" : "", "aria-pressed": String(c === ccy), onclick: () => go(c, per[0]) }, c))),
      el("span", { class: "seg", role: "group", "aria-label": t("Janela", "Window") }, ...PERIODS.map(([k]) =>
        el("button", { type: "button", class: k === per[0] ? "on" : "", "aria-pressed": String(k === per[0]), onclick: () => go(ccy, k) }, k))),
      el("span", { class: "seg", role: "tablist" }, ...TABS.map(([k, pt, en]) =>
        el("button", { type: "button", role: "tab", class: tab === k ? "on" : "", "aria-selected": String(tab === k),
          onclick: () => { tab = k; tool(); if (data) draw(data); } }, t(pt, en)))),
      el("span", { class: "tb-spacer" }),
      el("button", { type: "button", class: "btn", onclick: () => v.run(`${ccy}-USD.CRYPTO IVS`), title: t("Abrir superfície 3D em IVS", "Open 3D surface in IVS") }, `${ccy} IVS`),
      el("button", { type: "button", class: "btn", onclick: () => v.run("PERP CRYPTO"), title: t("Monitor de perpétuos cripto", "Crypto perpetuals monitor") }, "PERP"),
      el("button", { type: "button", class: "ibtn", onclick: () => load(true), title: t("Atualizar", "Refresh"), "aria-label": t("Atualizar", "Refresh") }, "⟳"),
    );
    tool();

    async function load(refresh = false) {
      loading(v, `Deribit ${ccy}`);
      try {
        data = await api(`/api/deribit/overview/${ccy}?${qs({ days: per[1], refresh: refresh ? 1 : undefined })}`, { signal: v.signal });
        smileExp = data.term?.[0]?.expiry ?? null;
        chainExp = data.term?.[0]?.expiry ?? null;
        draw(data);
      } catch (e) {
        showError(v, e);
      }
    }

    function draw(d: any) {
      const frontFut = (d.futures ?? []).find((f: any) => !f.is_perp && f.basis_ann != null);
      const item = (k: string, val: string, cls = "", title?: string) =>
        el("span", { class: "scr-si", title }, el("span", { class: "scr-k" }, k), el("span", { class: `scr-v ${cls}`.trim() }, val));
      const strip = el("div", { class: "scr-strip" },
        item(`${d.currency} Spot`, d.spot != null ? `$${num(d.spot, d.currency === "BTC" ? 0 : 2)}` : "—"),
        item("DVOL 30d", pctv(d.dvol_now, 2)),
        item("Δ24h", pp(d.dvol_chg, 2), signClass(d.dvol_chg)),
        item(t("Percentil", "Pctile"), d.dvol_pctile != null ? `p${num(d.dvol_pctile, 0)}` : "—"),
        item(`HV (${d.hv_source})`, pctv(d.hv_now, 2)),
        item("DVOL − HV", pp(d.iv_hv_spread, 2), signClass(d.iv_hv_spread)),
        item("P/C OI", d.pc_ratio != null ? num(d.pc_ratio, 2) : "—"),
        item("OI Opções", d.oi_total ? `${big(d.oi_total)} ${d.currency}` : "—"),
        item("Max Pain", d.max_pain != null ? `$${num(d.max_pain, 0)}` : "—"),
        item(t("Basis frente", "Front basis"), frontFut ? signedPct(frontFut.basis_ann, 1) : "—", signClass(frontFut?.basis_ann)));

      const errs = (d.errors ?? []).map((e: string) => el("div", { class: "dv-err" }, e));
      const bodyHost = el("div", { class: "dv-root" }, strip, ...errs);
      fill(v.body, bodyHost);

      if (tab === "vol") {
        const chartEl = el("div", { class: "dv-chart" });
        const leg = el("div", { class: "dv-leg" },
          el("span", { style: { color: "var(--series-1)" } }, "■ DVOL 30d (%)"),
          el("span", { style: { color: "var(--series-2)" } }, `■ HV · ${d.hv_source} (%)`));
        bodyHost.append(el("section", { class: "card" }, el("div", { class: "card-h" }, el("span", {}, `${d.currency} DVOL × HV (${per[0]})`)), leg, chartEl));
        const chart = makeChart(v, chartEl);
        chart.applyOptions({ localization: { priceFormatter: (x: number) => `${num(x, 1)}%` } });
        const sDvol = chart.addSeries(LineSeries, { color: cssVar("--series-1"), lineWidth: 2, priceLineVisible: false, title: "DVOL" });
        sDvol.setData((d.dvol_series ?? []).map((r: any) => ({ time: r.date as Time, value: r.close })));
        const sHv = chart.addSeries(LineSeries, { color: cssVar("--series-2"), lineWidth: 1, lineStyle: 2, priceLineVisible: false, title: "HV" });
        sHv.setData((d.hv_series ?? []).map((r: any) => ({ time: r.date as Time, value: r.hv })));
        chart.timeScale().fitContent();
        v.onDispose(onThemeChange(() => {
          try { sDvol.applyOptions({ color: cssVar("--series-1") }); sHv.applyOptions({ color: cssVar("--series-2") }); } catch { /* disposed */ }
        }));
        const dvolCols: Col<any>[] = [
          { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
          { key: "open", label: t("Abertura", "Open"), num: true, fmt: (x) => pctv(x, 2) },
          { key: "high", label: t("Máx", "High"), num: true, fmt: (x) => pctv(x, 2) },
          { key: "low", label: t("Mín", "Low"), num: true, fmt: (x) => pctv(x, 2) },
          { key: "close", label: t("Fech.", "Close"), num: true, fmt: (x) => pctv(x, 2) },
        ];
        bodyHost.append(table([...(d.dvol_series ?? [])].reverse().slice(0, 30), dvolCols));
        v.setExport(() => tableExport(`dvol_${d.currency}_${per[0]}`, d.dvol_series ?? [], dvolCols));
      } else if (tab === "term") {
        const termRows = d.term ?? [];
        const termPts = termRows.filter((r: any) => r.atm_iv_pct != null).map((r: any) => ({ x: r.dte, y: r.atm_iv_pct, label: `${r.dte}d` }));
        const smileBox = el("div");
        const expSel = el("select", { class: "field sm", "aria-label": t("Vencimento do sorriso", "Smile expiry") },
          ...termRows.map((r: any) => el("option", { value: r.expiry, selected: r.expiry === smileExp }, `${date(r.expiry)} (${r.dte}d)`))) as HTMLSelectElement;
        const drawSmile = () => {
          const pts = (d.smiles?.[smileExp ?? ""] ?? []).map((p: any) => ({ x: p.strike, y: p.iv_pct, label: `$${num(p.strike, 0)}` }));
          fill(smileBox, curveSvg(pts, "%"));
        };
        expSel.addEventListener("change", () => { smileExp = expSel.value; drawSmile(); });
        drawSmile();
        bodyHost.append(el("div", { class: "dv-grid" },
          el("section", { class: "card" }, el("div", { class: "card-h" }, el("span", {}, t("Estrutura a termo · IV ATM", "Term structure · ATM IV"))), curveSvg(termPts, "%")),
          el("section", { class: "card" }, el("div", { class: "card-h" }, el("span", {}, t("Sorriso OTM (mark_iv)", "OTM Smile (mark_iv)")), expSel), smileBox)));
        const cols: Col<any>[] = [
          { key: "expiry", label: t("Vencimento", "Expiry"), fmt: (x) => date(x) },
          { key: "dte", label: "DTE", num: true },
          { key: "forward", label: "Forward", num: true, fmt: (x) => (x == null ? "—" : `$${num(x, d.currency === "BTC" ? 0 : 2)}`) },
          { key: "atm_iv_pct", label: "IV ATM", num: true, fmt: (x) => pctv(x, 2) },
          { key: "fwd_vol_pct", label: t("Vol termo", "Fwd vol"), num: true, fmt: (x) => pctv(x, 2) },
          { key: "rr25_pp", label: "RR 25Δ", num: true, fmt: (x) => pp(x, 2), cls: (x) => signClass(x) },
          { key: "bf25_pp", label: "BF 25Δ", num: true, fmt: (x) => pp(x, 2) },
          { key: "oi_calls", label: "OI Calls", num: true, fmt: (x) => big(x) },
          { key: "oi_puts", label: "OI Puts", num: true, fmt: (x) => big(x) },
          { key: "pc_ratio", label: "P/C", num: true, fmt: (x) => (x == null ? "—" : num(x, 2)) },
          { key: "volume_usd", label: "Vol 24h $", num: true, fmt: (x) => big(x) },
        ];
        bodyHost.append(table(termRows, cols, { sortable: true }));
        v.setExport(() => tableExport(`deribit_term_${d.currency}`, termRows, cols));
      } else if (tab === "futures") {
        const futs = d.futures ?? [];
        const datedPts = futs.filter((f: any) => !f.is_perp && f.dte > 0 && f.basis_ann != null)
          .map((f: any) => ({ x: f.dte, y: f.basis_ann, label: `${f.dte}d` }));
        bodyHost.append(el("section", { class: "card" }, el("div", { class: "card-h" }, el("span", {}, t("Curva de futuros · Basis anualizado (% a.a.)", "Futures curve · Annualised basis (% p.a.)"))), curveSvg(datedPts, "%")));
        const cols: Col<any>[] = [
          { key: "symbol", label: t("Contrato", "Instrument") },
          { key: "expiry", label: t("Vencimento", "Expiry"), fmt: (x, r) => (r.is_perp ? t("Perpétuo", "Perpetual") : date(x)) },
          { key: "dte", label: "DTE", num: true, fmt: (x) => (x == null ? "—" : String(x)) },
          { key: "mark", label: "Mark", num: true, fmt: (x) => (x == null ? "—" : `$${num(x, d.currency === "BTC" ? 1 : 2)}`) },
          { key: "spot", label: "Spot/Idx", num: true, fmt: (x) => (x == null ? "—" : `$${num(x, d.currency === "BTC" ? 1 : 2)}`) },
          { key: "basis_pct", label: "Basis %", num: true, fmt: (x) => signedPct(x, 2), cls: (x) => signClass(x) },
          { key: "basis_ann", label: t("Basis a.a.", "Ann. basis"), num: true, fmt: (x) => signedPct(x, 2), cls: (x) => signClass(x) },
          { key: "funding_8h", label: "Fund 8h", num: true, fmt: (x) => (x == null ? "—" : signedPct(x * 100, 4)), cls: (x) => signClass(x) },
          { key: "open_interest", label: "OI $", num: true, fmt: (x) => big(x) },
          { key: "volume_usd", label: "Vol 24h $", num: true, fmt: (x) => big(x) },
        ];
        bodyHost.append(table(futs, cols, { sortable: true }));
        v.setExport(() => tableExport(`deribit_futures_${d.currency}`, futs, cols));
      } else {
        const oiCols: Col<any>[] = [
          { key: "strike", label: "Strike", num: true, fmt: (x) => `$${num(x, 0)}` },
          { key: "calls_oi", label: `Calls OI (${d.currency})`, num: true, fmt: (x) => num(x, 1) },
          { key: "puts_oi", label: `Puts OI (${d.currency})`, num: true, fmt: (x) => num(x, 1) },
          { key: "total_oi", label: `Total OI (${d.currency})`, num: true, fmt: (x) => num(x, 1) },
        ];
        const chainHost = el("div", { class: "muted" }, t("Carregando cadeia…", "Loading chain…"));
        const termRows = d.term ?? [];
        const expSel = el("select", { class: "field sm" },
          ...termRows.map((r: any) => el("option", { value: r.expiry, selected: r.expiry === chainExp }, `${date(r.expiry)} (${r.dte}d)`))) as HTMLSelectElement;
        const loadChain = async () => {
          if (!chainExp) return fill(chainHost, el("div", { class: "empty" }, t("Sem vencimentos", "No expiries")));
          try {
            const ch = await api(`/api/deribit/chain/${d.currency}?${qs({ expiry: chainExp })}`, { signal: v.signal });
            const cCols: Col<any>[] = [
              { key: "symbol", label: t("Série", "Contract") },
              { key: "side", label: t("Tipo", "Side") },
              { key: "strike", label: "Strike", num: true, fmt: (x) => `$${num(x, 0)}` },
              { key: "mark_iv_pct", label: "Mark IV", num: true, fmt: (x) => pctv(x, 1) },
              { key: "bid_usd", label: "Bid $", num: true, fmt: (x) => (x == null ? "—" : num(x, 2)) },
              { key: "ask_usd", label: "Ask $", num: true, fmt: (x) => (x == null ? "—" : num(x, 2)) },
              { key: "mark_usd", label: "Mark $", num: true, fmt: (x) => (x == null ? "—" : num(x, 2)) },
              { key: "open_interest", label: "OI", num: true, fmt: (x) => num(x, 1) },
              { key: "volume_usd", label: "Vol $", num: true, fmt: (x) => big(x) },
            ];
            fill(chainHost, table(ch.series ?? [], cCols, { sortable: true }));
          } catch (e) {
            fill(chainHost, el("div", { class: "dv-err" }, String((e as Error).message)));
          }
        };
        expSel.addEventListener("change", () => { chainExp = expSel.value; void loadChain(); });
        bodyHost.append(
          el("section", { class: "card" }, el("div", { class: "card-h" }, el("span", {}, t("Maiores strikes por OI (todos os vencimentos)", "Top strikes by OI (all expiries)")),
            el("span", {}, `Max Pain: ${d.max_pain != null ? `$${num(d.max_pain, 0)}` : "—"}`)), table(d.oi_by_strike ?? [], oiCols, { sortable: true })),
          el("section", { class: "card" }, el("div", { class: "card-h" }, el("span", {}, t("Cadeia de opções por vencimento", "Option chain by expiry")), expSel), chainHost));
        void loadChain();
        v.setExport(() => tableExport(`deribit_oi_${d.currency}`, d.oi_by_strike ?? [], oiCols));
      }

      v.subtitle(`${d.currency} · DVOL ${pctv(d.dvol_now, 1)}`);
      v.status({
        source: d.source || "Deribit",
        base: `${d.currency} · ${per[0]} · ${(d.term ?? []).length} ${t("vencimentos", "expiries")}`,
        ingested: d.ingested_at,
        ...sourceBadge(d.source || "Deribit", d.ingested_at, 15, d.stale),
      });
    }

    await load();
  },
});
