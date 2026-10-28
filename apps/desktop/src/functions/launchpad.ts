// Launchpad-style components: W (monitor/worksheet), GD (graphic dashboard),
// CN (security news) and NEWS (market-wide filings feed with alert rows).
import { api } from "../api";
import { register } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import { load, save } from "../state";
import { el, emptyState, fill, loading, showError, sparkline, table, tableExport, type Col } from "../ui";

const DEFAULT_WATCH = ["PETR4", "VALE3", "ITUB4", "MGLU3", "DEMO3"];

// ------------------------------------------------------------------ W (monitor)
register({
  name: "W",
  title: ["Monitor", "Monitor"],
  aliases: ["MON", "WATCH"],
  usage: "W [TICKER …]   ·   W + PETR4   ·   W - PETR4",
  help: [
    "Monitor de ativos: último preço, variação, %1D/%1M/%YTD em células coloridas, volume e minigráfico de 60 pregões. Clique (ou digite o número da linha + Enter) para carregar o ativo nos outros painéis do mesmo grupo. 'W + TICKER' adiciona, 'W - TICKER' remove. Atualiza a cada 60 s. Sem token brapi o histórico gratuito é de ~3 meses, então %YTD pode ficar vazio (importe COTAHIST).",
    "Security monitor: last price, change, %1D/%1M/%YTD as heat cells, volume and a 60-session sparkline. Click (or type the row number + Enter) to load the security into the other panels of the same group. 'W + TICKER' adds, 'W - TICKER' removes. Refreshes every 60 s. Without a brapi token free history is ~3 months, so %YTD can be blank (import COTAHIST).",
  ],
  async render(v) {
    let list: string[] = load("pbb.watch", DEFAULT_WATCH);
    const [op, ...rest] = v.ctx.tails;
    if (op === "+" && rest.length) list = [...new Set([...list, ...rest])];
    else if (op === "-" && rest.length) list = list.filter((x) => !rest.includes(x));
    else if (v.ctx.tails.length && op !== "+" && op !== "-") list = v.ctx.tails;
    save("pbb.watch", list);

    const add = el("input", { placeholder: t("<adicionar ticker>", "<add ticker>"), style: { width: "120px", textTransform: "uppercase" } }) as HTMLInputElement;
    add.addEventListener("keydown", (e) => { if (e.key === "Enter" && add.value.trim()) v.retail(["+", ...add.value.trim().toUpperCase().split(/[\s,]+/)]); });
    v.tool.replaceChildren(add, el("button", { class: "chip", onclick: () => v.retail([]) }, t("Atualizar", "Refresh")),
      el("span", { class: "muted", style: { marginLeft: "6px" } }, `${list.length} ${t("ativos", "securities")}`));
    v.subtitle(t("Monitor de ações", "Equity monitor"));

    const paint = async (first: boolean) => {
      if (first) loading(v, "brapi / COTAHIST");
      try {
        const d = await api(`/api/monitor?tickers=${encodeURIComponent(list.join(","))}`, { signal: v.signal });
        const cols: Col<any>[] = [
          { key: "ticker", label: "Ticker", fmt: (x) => el("span", {}, x, el("span", { class: "muted" }, " d")) },
          { key: "spark", label: "", fmt: (s) => (s?.length ? sparkline(s, 64, 14, "var(--chart-line)") : null), raw: () => null },
          { key: "last", label: t("Último", "Last Price"), num: true, fmt: (x) => num(x) },
          { key: "chg", label: "Chg", num: true, fmt: (x) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x)}`), cls: (x) => signClass(x) },
          { key: "r1d", label: "%1D", num: true, fmt: (x) => pctSigned(x), heat: true },
          { key: "r1m", label: "%1M", num: true, fmt: (x) => pctSigned(x), heat: true },
          { key: "rytd", label: "%YTD", num: true, fmt: (x) => pctSigned(x), heat: true },
          { key: "volume", label: "Volume", num: true, fmt: (x) => (x == null ? "—" : num(x, 0)) },
          { key: "date", label: t("Data", "Date"), fmt: date },
          { key: "name", label: t("Nome", "Name"), fmt: (x, r) => x ?? r.error ?? "", cls: (_, r) => (r.error ? "muted" : "") },
        ];
        fill(v.body, table(d.rows, cols, { sortable: true, numbered: true, onRow: (r) => v.link(r.ticker) }));
        v.setExport(() => tableExport("monitor", d.rows, cols.filter((c) => c.key !== "spark")));
        const srcs = [...new Set(d.rows.map((r: any) => r.source).filter(Boolean))].join(" · ");
        v.status({ source: srcs || "—", ingested: d.time, base: t("clique = carregar no grupo", "click = load into group"), badge: "fresh", badgeText: t("60 s", "60 s") });
      } catch (e) {
        if (first) showError(v, e);
      }
    };
    await paint(true);
    const timer = setInterval(() => paint(false), 60_000);
    v.onDispose(() => clearInterval(timer));
  },
});

const pctSigned = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, 2)}`);

// ------------------------------------------------------------------ GD (graphic dashboard)
function bars(values: number[], w = 120, h = 34, color = "var(--chart-volume)"): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("width", String(w));
  svg.setAttribute("height", String(h));
  const max = Math.max(...values, 1);
  const bw = w / Math.max(values.length, 1);
  values.forEach((v, i) => {
    const r = document.createElementNS(ns, "rect");
    const bh = (v / max) * (h - 2);
    r.setAttribute("x", (i * bw).toFixed(1));
    r.setAttribute("y", (h - bh).toFixed(1));
    r.setAttribute("width", Math.max(1, bw - 1).toFixed(1));
    r.setAttribute("height", bh.toFixed(1));
    r.setAttribute("fill", color);
    svg.append(r);
  });
  return svg;
}

function rangeBar(lo: number, hi: number, cur: number): HTMLElement {
  const p = hi > lo ? Math.min(1, Math.max(0, (cur - lo) / (hi - lo))) : 0.5;
  return el("div", { style: { position: "relative", height: "10px", margin: "8px 2px 2px", background: "#333" } },
    el("div", { style: { position: "absolute", left: `calc(${(p * 100).toFixed(1)}% - 4px)`, top: "-3px", width: "8px", height: "16px", background: "var(--label)" } }));
}

function tile(title: string, period: string, value: Node | string, cls = "", chart?: Node | null, sub?: string, onclick?: () => void) {
  return el("div", { class: "tile", onclick },
    el("div", { class: "t" }, el("span", {}, title), el("span", { class: "u" }, period)),
    el("div", { class: `v ${cls}` }, value),
    sub ? el("div", { class: "m" }, sub) : null,
    chart ?? null);
}

register({
  name: "GD",
  title: ["Painel gráfico", "Graphic dashboard"],
  needsSecurity: true,
  usage: "<TICKER> GD",
  help: [
    "Painel com blocos: preço, variação do dia, volume médio de 20 pregões, volatilidade de 30 dias anualizada, faixa de 52 semanas, proventos 12m e dividend yield, valor de mercado, último documento CVM. Clique num bloco para abrir a função correspondente.",
    "Tile dashboard: price, 1-day change, 20-session average volume, 30-day annualised volatility, 52-week range, trailing dividends and yield, market cap, latest CVM filing. Click a tile to open the related function.",
  ],
  async render(v) {
    const s = v.ctx.security!;
    loading(v, "brapi / CVM");
    try {
      const [p, sec, docs] = await Promise.all([
        api(`/api/prices/${s}`, { signal: v.signal }),
        api(`/api/security/${s}`, { signal: v.signal }).catch(() => null),
        api(`/api/docs/${s}`, { signal: v.signal }).catch(() => null),
      ]);
      const b = p.bars.filter((x: any) => x.close != null);
      if (b.length < 2) return emptyState(v, `Sem preços para ${s}`, `No prices for ${s}`, ["IMPORT"]);
      const last = b[b.length - 1], prev = b[b.length - 2];
      const chg = last.close / prev.close - 1;
      const vols = b.slice(-20).map((x: any) => x.volume ?? 0);
      const avat = vols.reduce((a: number, x: number) => a + x, 0) / vols.length;
      const rets = b.slice(-31).map((x: any, i: number, a: any[]) => (i ? Math.log(x.close / a[i - 1].close) : 0)).slice(1);
      const mean = rets.reduce((a: number, x: number) => a + x, 0) / rets.length;
      const vol30 = Math.sqrt(rets.reduce((a: number, x: number) => a + (x - mean) ** 2, 0) / (rets.length - 1)) * Math.sqrt(252);
      const q = sec?.quote ?? {};
      const hi52 = q.high52 ?? Math.max(...b.map((x: any) => x.high ?? x.close));
      const lo52 = q.low52 ?? Math.min(...b.map((x: any) => x.low ?? x.close));
      const yearAgo = new Date(Date.now() - 365 * 864e5).toISOString().slice(0, 10);
      const divs = (p.dividends ?? []).filter((d: any) => d.ex_date >= yearAgo);
      const dps = divs.reduce((a: number, d: any) => a + (d.rate ?? 0), 0);
      const lastDoc = docs?.items?.[0];
      const closes = b.slice(-60).map((x: any) => x.close);
      const dayRets = b.slice(-30).map((x: any, i: number, a: any[]) => (i ? x.close / a[i - 1].close - 1 : 0)).slice(1);
      const retBars = el("div", { style: { display: "flex", alignItems: "flex-end", height: "34px", gap: "1px" } },
        dayRets.map((r: number) => el("span", { style: { flex: "1", height: `${Math.min(100, Math.abs(r) * 1500)}%`, background: r >= 0 ? "var(--up)" : "var(--down)" } })));
      v.subtitle(sec?.security?.name ?? "");
      fill(v.body,
        el("div", { class: "sect", style: { color: "var(--accent)", background: "transparent" } }, `${sec?.security?.name ?? s} (${t("B3", "B3")})`),
        el("div", { class: "tiles", style: { gridTemplateColumns: "repeat(auto-fill, minmax(128px, 1fr))" } },
          tile(t("Preço", "Price"), "60D", num(last.close), "", sparkline(closes, 120, 34, "var(--chart-line)"), undefined, () => v.run(`${s} CHART`)),
          tile("1D %Chg", "30D", `${chg > 0 ? "+" : ""}${pct(chg, 2)}`, signClass(chg), retBars),
          tile("20D AVAT", "20D", big(avat), "", bars(vols)),
          tile(t("Volat. 30D", "30D Vol"), t("anual.", "ann."), pct(vol30, 1), "", sparkline(rets, 120, 34, "var(--label)")),
          tile(t("52s Máx/Mín", "52wk High/Low"), "52W", el("span", {}, el("span", { class: "up" }, num(hi52)), " / ", el("span", { class: "down" }, num(lo52))), "", rangeBar(lo52, hi52, last.close)),
          tile(t("Proventos 12m", "Dividends 12M"), "12M", `R$ ${num(dps, 2)}`, "", null, `DY ${pct(dps / last.close, 2)} · ${divs.length} ${t("eventos", "events")}`, () => v.run(`${s} DIV`)),
          tile(t("Valor de mercado", "Market cap"), "", q.market_cap ? `R$ ${big(q.market_cap)}` : "—", "", null, q.volume ? `Vol ${big(q.volume)}` : undefined, () => v.run(`${s} DESC`)),
          tile(t("Último documento", "Latest filing"), "CVM", lastDoc ? date(lastDoc.delivered) : "—", "", null, lastDoc ? `${lastDoc.category}: ${lastDoc.subject}`.slice(0, 70) : undefined, () => v.run(`${s} CN`)),
          tile(t("Demonstrações", "Financials"), "DFP", el("span", { class: "lbl" }, "FIN »"), "", null, t("DRE · Balanço · DFC", "IS · BS · CF"), () => v.run(`${s} FIN`)),
        ));
      v.status({ source: p.sources.join(" + ") + " · CVM", event: last.date, ingested: p.ingested_at, badge: "fresh", badgeText: t("calculado", "computed") });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ CN / NEWS
function newsTable(items: any[], withCompany: boolean) {
  const cols: Col<any>[] = [
    { key: "subject", label: t("Manchete", "Headline"), fmt: (x, r) => `${r.alert ? "*" : ""}${r.category}: ${x || ""}` },
    ...(withCompany ? [{ key: "ticker", label: "Ticker", fmt: (x: string, r: any) => x ?? (r.company ?? "").slice(0, 14) } as Col<any>] : []),
    { key: "src", label: t("Fonte", "Src"), raw: () => "CVM", fmt: () => "CVM" },
    { key: "delivered", label: t("Data", "Date"), num: true, fmt: date },
  ];
  return table(items, cols, {
    numbered: true,
    rowClass: (r) => (r.alert ? "alert" : ""),
    onRow: (r) => r.link && window.open(r.link, "_blank", "noopener"),
  });
}

register({
  name: "CN",
  title: ["Notícias da companhia", "Company news"],
  needsSecurity: true,
  usage: "<TICKER> CN",
  help: [
    "Manchetes da companhia a partir dos documentos IPE da CVM (fatos relevantes destacados em vermelho). Clique ou digite o número + Enter para abrir o documento.",
    "Company headlines from CVM IPE filings (material facts highlighted in red). Click or type the number + Enter to open the document.",
  ],
  async render(v) {
    loading(v, "CVM IPE");
    try {
      const d = await api(`/api/docs/${v.ctx.security}`, { signal: v.signal });
      const items = d.items.map((x: any) => ({ ...x, alert: x.category === "Fato Relevante" }));
      if (!items.length) return emptyState(v, "Sem notícias no período", "No news in this period");
      fill(v.body, newsTable(items, false));
      v.status({ source: "CVM IPE", ingested: d.meta?.fetched_at, badge: "fresh", badgeText: t("documentos", "filings") });
    } catch (e) {
      showError(v, e);
    }
  },
});

register({
  name: "NEWS",
  title: ["Notícias do mercado", "Market news"],
  aliases: ["TOP", "N"],
  usage: "NEWS [TICKER]",
  help: [
    "Fluxo de documentos de todas as companhias abertas (CVM IPE), mais recentes primeiro; fatos relevantes em vermelho. Não há agência de notícias licenciada — apenas documentos oficiais.",
    "Feed of filings from all listed companies (CVM IPE), newest first; material facts in red. No licensed newswire — official filings only.",
  ],
  async render(v) {
    loading(v, "CVM IPE");
    try {
      const d = await api("/api/news?limit=200", { signal: v.signal });
      const f = v.ctx.tails[0];
      const items = f ? d.items.filter((x: any) => x.ticker === f || (x.company ?? "").toUpperCase().includes(f)) : d.items;
      const only = el("button", { class: "chip", onclick: () => paint(true) }, t("Só fatos relevantes", "Material facts only"));
      const all = el("button", { class: "chip on", onclick: () => paint(false) }, t("Todos", "All"));
      v.tool.replaceChildren(all, only);
      const paint = (alerts: boolean) => {
        all.classList.toggle("on", !alerts);
        only.classList.toggle("on", alerts);
        fill(v.body, newsTable(alerts ? items.filter((x: any) => x.alert) : items, true));
      };
      paint(false);
      v.status({ source: "CVM IPE", ingested: d.meta?.fetched_at, badge: "fresh", badgeText: `${items.length}` });
    } catch (e) {
      showError(v, e);
    }
  },
});
