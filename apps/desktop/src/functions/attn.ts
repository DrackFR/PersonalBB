// ATTN — Wikimedia Pageviews attention proxy per company (and ranking over a bellwether basket or @LIST).
// Data: /api/attn/<ticker> and /api/attn/rank (attention.py -> sources/wikimedia.py, keyless).
import { HistogramSeries, LineSeries, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, signClass, t } from "../format";
import { el, emptyState, fill, loading, showError, sourceBadge, sparkline, table, tableExport, type Col } from "../ui";
import { cssVar, onThemeChange, withAlpha } from "../design/theme";
import { makeChart } from "./charts";
import { mainListName, watchListTickers } from "./launchpad";

const PERIODS: [tail: string, days: number][] = [["30D", 30], ["90D", 90], ["180D", 180], ["1Y", 365]];
const PROJS: [tail: string, proj: string][] = [["EN", "en.wikipedia"], ["PT", "pt.wikipedia"]];
const isOpt = (x: string) => PERIODS.some(([k]) => k === x) || PROJS.some(([k]) => k === x);

function ensureStyle() {
  if (document.getElementById("attn-style")) return;
  document.head.append(el("style", { id: "attn-style" },
    ".at-root { display: flex; flex-direction: column; gap: 10px; padding: 8px; }" +
    ".at-chart { height: 280px; border: 1px solid var(--border); border-radius: var(--r-md); overflow: hidden; }" +
    ".at-leg { display: flex; gap: 14px; font-size: var(--fs-xs); color: var(--text-secondary); padding: 6px 10px 0; }" +
    ".at-hot { color: var(--accent); font-weight: 600; }" +
    ".at-in { width: 170px; }"));
}

register({
  name: "ATTN",
  title: ["Atenção pública (Wikipédia)", "Public attention (Wikipedia)"],
  aliases: ["WIKIVIEWS", "ATTENTION"],
  tails: [...PERIODS.map(([k]) => k), ...PROJS.map(([k]) => k)],
  usage: "ATTN [TICKER | @LISTA] [30D|90D|180D|1Y] [EN|PT]",
  examples: ["ATTN", "ATTN PETR4", "ATTN AAPL.US 180D", "ATTN @W"],
  help: [
    "Proxy de atenção pública por companhia usando visualizações diárias humanas (agent=user) na Wikipédia via Wikimedia Pageviews REST API (sem chave). Sem ticker: ranking de aceleração (z-score da média de 7 dias contra a base anterior) numa cesta padrão ou numa lista do W (@LISTA). Com ticker: gráfico de visualizações diárias + média móvel de 7 dias sobreposto ao preço de fechamento (quando disponível), estatísticas e link para o artigo mapeado explicitamente (tabela revisada + constituintes do S&P 500). Não é sinal causal.",
    "Public attention proxy per company using daily human pageviews (agent=user) on Wikipedia via the keyless Wikimedia Pageviews REST API. Without a ticker: ranking by 7-day acceleration z-score over a default bellwether basket or a W watch list (@LIST). With a ticker: daily pageviews histogram + 7-day moving average overlaid with closing price (when available), summary stats and link to the explicitly mapped article (reviewed table + S&P 500 constituents). Not a causal signal.",
  ],
  async render(v) {
    ensureStyle();
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const per = PERIODS.find(([k]) => tails.includes(k)) ?? PERIODS[1];
    const proj = PROJS.find(([k]) => tails.includes(k)) ?? PROJS[0];
    const opts = tails.filter(isOpt);
    const rest = tails.filter((x) => !isOpt(x));
    const at = rest.find((x) => x.startsWith("@"));
    const ticker = rest.find((x) => !x.startsWith("@") && /^[A-Z0-9._^=\-]{1,24}$/.test(x)) ?? (at ? undefined : v.ctx.security?.toUpperCase());

    const input = el("input", { class: "field sm at-in", value: ticker ?? at ?? "", spellcheck: "false",
      placeholder: t("ticker, @LISTA ou vazio", "ticker, @LIST or empty") }) as HTMLInputElement;
    input.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Enter") {
        const tok = input.value.trim().toUpperCase().split(/\s+/)[0];
        v.retail([...(tok ? [tok] : []), ...opts]);
      }
    });
    const artIn = el("input", { class: "field sm at-in", spellcheck: "false",
      placeholder: t("artigo Wiki (opcional)", "Wiki article (optional)") }) as HTMLInputElement;
    artIn.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Enter" && ticker) void loadTicker(ticker, artIn.value.trim() || undefined);
    });

    const optBtn = (group: string[], tok: string, cur: string, dflt: string) =>
      el("button", { type: "button", class: tok === cur ? "on" : "", "aria-pressed": String(tok === cur),
        onclick: () => v.retail([...tails.filter((x) => !group.includes(x)), ...(tok === dflt ? [] : [tok])]) }, tok);

    v.tool.replaceChildren(
      input,
      ticker || at ? el("button", { type: "button", class: "btn", onclick: () => v.run(`ATTN${opts.length ? " " + opts.join(" ") : ""}`) }, t("◂ ranking", "◂ ranking")) : el("span"),
      ticker ? artIn : el("span"),
      el("span", { class: "seg", role: "group" }, ...PERIODS.map(([k]) => optBtn(PERIODS.map((p) => p[0]), k, per[0], "90D"))),
      el("span", { class: "seg", role: "group" }, ...PROJS.map(([k]) => optBtn(PROJS.map((p) => p[0]), k, proj[0], "EN"))),
      el("span", { class: "tb-spacer" }),
      ticker ? el("button", { type: "button", class: "btn", onclick: () => v.run(`NSIG ${ticker}`) }, "NSIG") : el("span"),
      el("button", { type: "button", class: "ibtn", onclick: () => v.retail(v.ctx.tails), title: t("Atualizar", "Refresh"), "aria-label": t("Atualizar", "Refresh") }, "⟳"),
    );

    async function loadTicker(tk: string, explicitArt?: string) {
      loading(v, `Wikimedia · ${tk}`);
      try {
        const d = await api(`/api/attn/${encodeURIComponent(tk)}?${qs({ days: per[1], project: proj[1], article: explicitArt })}`, { signal: v.signal });
        paintTicker(d);
      } catch (e) {
        showError(v, e);
      }
    }

    function paintTicker(d: any) {
      const item = (k: string, val: string | HTMLElement, cls = "", title?: string) =>
        el("span", { class: "scr-si", title }, el("span", { class: "scr-k" }, k),
          typeof val === "string" ? el("span", { class: `scr-v ${cls}`.trim() }, val) : el("span", { class: `scr-v ${cls}`.trim() }, val));
      const strip = el("div", { class: "scr-strip" },
        item(t("Artigo", "Article"), el("a", { href: d.article_url, target: "_blank", rel: "noopener noreferrer" }, d.article.replace(/_/g, " "))),
        item(t("Mapeamento", "Mapping"), d.mapping_source ?? "—"),
        item(t("Último dia", "Last day"), d.last_views != null ? big(d.last_views) : "—", "", d.last_date ?? ""),
        item(t("Média 7d", "7d avg"), d.avg_7d != null ? big(d.avg_7d) : "—"),
        item(t("Média 30d", "30d avg"), d.avg_30d != null ? big(d.avg_30d) : "—"),
        item("z (7d)", d.z_7d != null ? num(d.z_7d, 2) : "—", d.spike ? "at-hot" : signClass(d.z_7d)),
        item(t("Razão", "Ratio"), d.ratio_7d != null ? `${num(d.ratio_7d, 2)}×` : "—"),
        item(t("Pico", "Peak"), d.peak_views != null ? `${big(d.peak_views)} (${date(d.peak_date)})` : "—"));

      const chartEl = el("div", { class: "at-chart" });
      const hasPx = (d.rows ?? []).some((r: any) => r.close != null);
      const leg = el("div", { class: "at-leg" },
        el("span", { style: { color: "var(--series-1)" } }, `■ ${t("Visualizações diárias", "Daily views")}`),
        el("span", { style: { color: "var(--series-2)" } }, `■ ${t("Média 7d", "7d MA")}`),
        hasPx ? el("span", { style: { color: "var(--chart-line)" } }, `■ ${t("Fechamento", "Close")}`) : null);

      const cols: Col<any>[] = [
        { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
        { key: "views", label: t("Views", "Views"), num: true, fmt: (x) => (x == null ? "—" : num(x, 0)) },
        { key: "ma7", label: "MA7", num: true, fmt: (x) => (x == null ? "—" : num(x, 0)) },
        { key: "ma30", label: "MA30", num: true, fmt: (x) => (x == null ? "—" : num(x, 0)) },
        ...(hasPx ? [{ key: "close", label: t("Fechamento", "Close"), num: true, fmt: (x: any) => (x == null ? "—" : num(x, 2)) }] : []),
      ];

      fill(v.body, el("div", { class: "at-root" },
        strip,
        el("section", { class: "card" }, el("div", { class: "card-h" }, el("span", {}, `${d.ticker} · ${d.project} (${per[0]})`)), leg, chartEl),
        table([...(d.rows ?? [])].reverse().slice(0, 45), cols),
        el("div", { class: "note" }, t(d.note?.pt ?? "", d.note?.en ?? ""))));

      const chart = makeChart(v, chartEl);
      const sViews = chart.addSeries(HistogramSeries, { color: withAlpha(cssVar("--series-1"), 0.55), priceLineVisible: false, title: "Views" }, 0);
      sViews.setData((d.rows ?? []).map((r: any) => ({ time: r.date as Time, value: r.views })));
      const sMa7 = chart.addSeries(LineSeries, { color: cssVar("--series-2"), lineWidth: 2, priceLineVisible: false, title: "MA7" }, 0);
      sMa7.setData((d.rows ?? []).filter((r: any) => r.ma7 != null).map((r: any) => ({ time: r.date as Time, value: r.ma7 })));
      let sPx: any = null;
      if (hasPx) {
        sPx = chart.addSeries(LineSeries, { color: cssVar("--chart-line"), lineWidth: 2, priceLineVisible: false, title: d.ticker }, 1);
        sPx.setData((d.rows ?? []).filter((r: any) => r.close != null).map((r: any) => ({ time: r.date as Time, value: r.close })));
      }
      chart.timeScale().fitContent();
      v.onDispose(onThemeChange(() => {
        try {
          sViews.applyOptions({ color: withAlpha(cssVar("--series-1"), 0.55) });
          sMa7.applyOptions({ color: cssVar("--series-2") });
          sPx?.applyOptions({ color: cssVar("--chart-line") });
        } catch { /* disposed */ }
      }));

      v.subtitle(`${d.ticker} · ${d.avg_7d != null ? `${big(d.avg_7d)}/d` : "—"}`);
      v.setExport(() => tableExport(`attn_${d.ticker}_${per[0]}`, d.rows ?? [], cols));
      v.status({ source: `${d.source}${d.price_source ? ` + ${d.price_source}` : ""}`, base: `${d.project} · ${d.article}`,
                 ingested: d.ingested_at, ...sourceBadge(d.source, d.ingested_at, 720, d.stale) });
    }

    if (ticker) return loadTicker(ticker);

    let tickers: string[] = [];
    if (at) {
      const name = at.slice(1) || mainListName();
      tickers = watchListTickers(name === "W" ? mainListName() : name);
      if (!tickers.length) return emptyState(v, `Lista ${at} vazia`, `List ${at} is empty`, ["ATTN"]);
    }
    loading(v, "Wikimedia Pageviews");
    try {
      const d = await api(`/api/attn/rank?${qs({ days: per[1], project: proj[1], tickers: tickers.join(",") || undefined })}`, { signal: v.signal });
      const cols: Col<any>[] = [
        { key: "ticker", label: "Ticker", fmt: (x) => el("b", {}, x) },
        { key: "article", label: t("Artigo", "Article"), fmt: (x, r) => (x ? el("a", { href: r.article_url, target: "_blank", rel: "noopener noreferrer", onclick: (e: Event) => e.stopPropagation() }, x.replace(/_/g, " ")) : el("span", { class: "muted", title: r.error }, "—")) },
        { key: "last_views", label: t("Último dia", "Last day"), num: true, fmt: (x) => (x == null ? "—" : big(x)) },
        { key: "avg_7d", label: t("Média 7d", "7d avg"), num: true, fmt: (x) => (x == null ? "—" : big(x)) },
        { key: "avg_base", label: t("Base", "Base"), num: true, fmt: (x) => (x == null ? "—" : big(x)) },
        { key: "z_7d", label: "z", num: true, fmt: (x, r) => (x == null ? "—" : el("span", { class: r.spike ? "at-hot" : "" }, num(x, 2))) },
        { key: "ratio_7d", label: t("Razão", "Ratio"), num: true, fmt: (x) => (x == null ? "—" : `${num(x, 2)}×`) },
        { key: "spark", label: "21d", fmt: (x) => (x?.length ? sparkline(x, 60, 16) : ""), raw: () => null },
      ];
      const rows = d.rows ?? [];
      fill(v.body, el("div", { class: "at-root" },
        table(rows, cols, { sortable: true, numbered: true, onRow: (r) => v.retail([r.ticker, ...opts]), sec: (r) => r.ticker }),
        el("div", { class: "note" }, t("Ranking de atenção pública (Wikimedia Pageviews, visualizações humanas diárias). Clique numa linha para ver a série e o preço.",
                                       "Public attention ranking (Wikimedia Pageviews, daily human views). Click a row for the full series and price overlay."))));
      v.subtitle(`${at ?? t("Cesta padrão", "Default basket")} · ${proj[0]}`);
      v.setExport(() => tableExport(`attn_rank_${proj[0]}`, rows, cols.filter((c) => c.key !== "spark")));
      v.status({ source: d.source, base: `${d.project} · ${rows.length} ${t("ativos", "securities")}`, ingested: d.as_of, badge: "fresh", badgeText: per[0] });
    } catch (e) {
      showError(v, e);
    }
  },
});
