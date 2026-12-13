// ANR — Analyst Recommendations (worker: analyst.py, GET /api/analyst/<ticker>): Yahoo Finance's consensus for one
// name — the buy / hold / sell split now and in the three months before, the recommendation mean, the price-target
// range against the current price, the EPS / revenue consensus for the next quarters and fiscal years with their
// revisions, and the broker rating changes (firm, from → to, target).
// Tails: <TICKER> ANR
import "./anr.css";
import { api } from "../api";
import { register } from "../command";
import { big, date, num, pct, t } from "../format";
import { box, boxHead, actBtn, head, menuAct, numberKeys, redBar } from "../screen";
import type { View } from "../types";
import { el, fill, toast, toTsv, loading, showError, sourceBadge, tableExport, type Col } from "../ui";
import { securityHeader } from "../shell/sechead";
import { terminalChrome } from "../shell/bbterm";
import { loadHist, loadSubject } from "./chartdata";
import { back, byFirm, performance, position, type Point } from "./anr-core";
import { plot, type Month } from "./anr-chart";

type N = number | null;
interface Per {
  label: string;
  end: string;
  currency: string | null;
  eps: N;
  eps_low: N;
  eps_high: N;
  eps_n: N;
  eps_year_ago: N;
  eps_growth: N;
  up_30d: N;
  down_30d: N;
  eps_rev_30d: N;
  eps_rev_90d: N;
  revenue: N;
  revenue_n: N;
  revenue_growth: N;
}
interface Action {
  at?: number;
  analyst?: string;
  barr?: number;
  date: string;
  firm: string | null;
  from: string | null;
  to: string | null;
  action: string | null;
  target: N;
  prior_target: N;
  target_action: string | null;
}
interface Data {
  ticker: string;
  symbol: string;
  market: string;
  name: string | null;
  currency: string | null;
  price: N;
  rec: { mean: N; key: string | null; n: N; buy: N; hold: N; sell: N; buy_pct: N };
  trend: Month[];
  target: { mean: N; median: N; low: N; high: N; upside: N };
  periods: Record<"q1" | "q2" | "fy1" | "fy2", Per | null>;
  forward_pe: N;
  forward_eps: N;
  trailing_pe: N;
  ltg: N;
  actions: Action[];
  source: string;
  ingested_at: string;
  stale?: boolean;
}

const REC: Record<string, [string, string]> = {
  strong_buy: ["Compra forte", "Strong buy"],
  buy: ["Compra", "Buy"],
  hold: ["Neutro", "Hold"],
  underperform: ["Abaixo do mercado", "Underperform"],
  sell: ["Venda", "Sell"],
  strong_sell: ["Venda forte", "Strong sell"],
  none: ["—", "—"],
};
const ACT: Record<string, [string, string]> = {
  up: ["Elevação", "Upgrade"],
  down: ["Rebaixamento", "Downgrade"],
  init: ["Início", "Initiated"],
  main: ["Mantida", "Maintained"],
  reit: ["Reiterada", "Reiterated"],
};
const signed = (x: N, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const cls = (x: N) => (x == null ? "" : x > 0 ? "up" : x < 0 ? "down" : "");

register({
  name: "ANR",
  title: ["Recomendações de analistas", "Analyst Recommendations"],
  needsSecurity: true,
  usage: "<TICKER> ANR",
  examples: ["AAPL.US ANR", "PETR4 ANR", "SAP.DE.YF ANR"],
  help: [
    "Consenso de analistas de um ativo, do Yahoo Finance (não oficial, uso pessoal): a divisão compra / neutro / venda neste mês e " +
      "nos três anteriores, a recomendação média (1 = compra forte … 5 = venda), o intervalo de preços-alvo contra o preço atual, o " +
      "consenso de LPA e receita dos próximos trimestres e anos fiscais com as revisões de 30 e 90 dias, e as mudanças de " +
      "recomendação das corretoras (casa, de → para, alvo). Vale para B3, EUA e qualquer bolsa com cobertura no Yahoo.",
    "Analyst consensus for one name, from Yahoo Finance (unofficial, personal use): the buy / hold / sell split this month and the " +
      "three before, the recommendation mean (1 = strong buy … 5 = sell), the price-target range against the current price, the EPS " +
      "and revenue consensus for the next quarters and fiscal years with their 30- and 90-day revisions, and the brokers' rating " +
      "changes (firm, from → to, target). Works for B3, the US and any exchange Yahoo covers.",
  ],
  async render(v: View) {
    const sec = v.ctx.security!;
    const chrome = terminalChrome(v, { cls: "anr-term", key: "Equity" });
    securityHeader(v, { sec, terminal: true });
    loading(v, "Yahoo Finance");
    let d: Data;
    const get = (refresh: boolean) =>
      api<Data>(`/api/analyst/${encodeURIComponent(sec)}${refresh ? "?refresh=1" : ""}`, { signal: v.signal, timeoutMs: 60_000 });
    try {
      d = await get(false);
    } catch (e) {
      showError(v, e);
      return;
    }
    const cur = d.currency ?? "";
    const px = (x: N) => (x == null ? "—" : num(x, 2));
    if (v.signal.aborted) return;
    chrome.name(d.name ?? d.ticker);
    const today = d.ingested_at.slice(0, 10);
    let end = today,
      months = 24;
    let prices: Point[] = [],
      targets: Point[] = [];
    const summary = el("div", { class: "anr-summary" });
    const graph = el("div", { class: "anr-graph" });
    const rows = el("div", { class: "anr-rows" });
    const count = el("span");
    const dialog = el("dialog", { class: "anr-modal" });
    v.onDispose(() => dialog.close());
    const show = (title: string, content: HTMLElement) => {
      fill(
        dialog,
        el("header", {}, title, el("button", { type: "button", "aria-label": t("Fechar", "Close"), onclick: () => dialog.close() }, "×")),
        content,
      );
      dialog.showModal();
    };
    const asOf = el("input", {
      type: "date",
      value: today,
      max: today,
      min: "1900-01-01",
      required: true,
      title: t(
        "Até esta data · distribuição do último mês completo para datas anteriores",
        "Through this date · previous full month’s split for historical dates",
      ),
      onchange: () => {
        if (asOf.value && asOf.checkValidity()) {
          end = asOf.value;
          draw();
        } else asOf.value = end;
      },
    });
    const tabs = el(
      "div",
      { class: "anr-tabs" },
      ...[6, 12, 24, 60, 0].map((n, i) =>
        el(
          "button",
          {
            type: "button",
            onclick: () => {
              months = n;
              drawChart();
            },
          },
          ["6M", "1Y", "2Y", "5Y", "Max"][i],
        ),
      ),
    );
    function drawChart() {
      Array.from(tabs.children).forEach((b, i) => b.setAttribute("aria-pressed", String([6, 12, 24, 60, 0][i] === months)));
      fill(
        graph,
        plot(
          end,
          months,
          prices,
          targets,
          end === today ? d.trend : d.trend.filter((m) => m.month && m.month < end.slice(0, 7)),
          t("Alvo 12M", "12M Tgt Px"),
        ),
      );
    }
    const shortDate = (s: string) => t(s.slice(8) + "/" + s.slice(5, 7), s.slice(5, 7) + "/" + s.slice(8)) + "/" + s.slice(2, 4);
    const latest = (points: Point[], day: string) => {
      const p = points.filter((p) => p.date <= day).pop();
      return p && Date.parse(day) - Date.parse(p.date) <= 7 * 86400000 ? p.value : null;
    };
    function drawSummary() {
      const current = end === today;
      const m = d.trend.find((m) => m.month === back(end, 1).slice(0, 7));
      const rec = current ? d.rec : null;
      const split = current
        ? [d.rec.buy, d.rec.hold, d.rec.sell]
        : m
          ? [m.buy + m.strong_buy, m.hold, m.sell + m.strong_sell]
          : [null, null, null];
      const total = split.reduce<number>((n, x) => n + (x ?? 0), 0);
      const price = current ? d.price : latest(prices, end);
      const prior = latest(prices, back(end, 12));
      const target = current ? d.target.mean : (targets.filter((p) => p.date <= end && p.date >= back(end, 12)).pop()?.value ?? null);
      const item = (label: string, value: string, mid = "", color = "", title = "") =>
        el("div", { class: "anr-stat", title }, el("span", {}, label), el("span", { class: color }, mid), el("span", { class: color }, value));
      fill(
        summary,
        el("div", { class: "anr-company" }, d.name ?? sec),
        item(
          t("Consenso", "Consensus Rating"),
          rec?.mean == null ? "—" : num(rec.mean, 2),
          "",
          "",
          (rec?.key ? t(...(REC[rec.key] ?? [rec.key, rec.key])) + " · " : "") +
            t("1 = compra forte, 5 = venda forte", "1 = strong buy, 5 = strong sell"),
        ),
        ...split.map((n, i) =>
          item(
            [t("Compras", "Buys"), t("Neutras", "Holds"), t("Vendas", "Sells")][i],
            String(n ?? "—"),
            pct(n != null && total ? n / total : null),
            ["buy", "hold", "sell"][i],
          ),
        ),
        el("div", { class: "anr-gap" }),
        item(
          t("Alvo 12M", "12M Tgt Px"),
          px(target),
          current && rec?.n != null ? String(rec.n) : "",
          "",
          t("Número de opiniões · alvo médio", "Opinion count · mean price target"),
        ),
        item(t("Último preço", "Last Price"), px(price)),
        item(t("Moeda", "Pricing Currency"), cur || "—"),
        item(t("Potencial", "Return Potential"), pct(price && target != null ? target / price - 1 : null)),
        item(
          t("Retorno 12M", "LTM Return"),
          pct(prior && price != null ? price / prior - 1 : null),
          "",
          "",
          t("Variação de preço sem dividendos", "Price return excluding dividends"),
        ),
      );
    }
    const missing = t("Indisponível na fonte", "Unavailable from provider");
    const history = (group: Action[]) =>
      el(
        "table",
        {},
        el(
          "thead",
          {},
          el(
            "tr",
            {},
            ...[
              t("Data", "Date"),
              t("Casa", "Firm"),
              t("Ação", "Action"),
              t("De", "From"),
              t("Para", "To"),
              t("Anterior", "Prior Px"),
              t("Alvo", "Tgt Px"),
            ].map((s) => el("th", {}, s)),
          ),
        ),
        el(
          "tbody",
          {},
          ...group.map((a) =>
            el(
              "tr",
              {},
              ...[
                date(a.date),
                a.firm,
                a.action ? t(...(ACT[a.action] ?? [a.action, a.action])) : "—",
                a.from,
                a.to,
                px(a.prior_target),
                px(a.target),
              ].map((s) => el("td", {}, s ?? "—")),
            ),
          ),
        ),
      );
    const icon = (kind: string, label: string, run: () => void) => {
      const b = el("button", { type: "button", class: "anr-icon", title: label, "aria-label": label, onclick: run });
      const art: Record<string, string> = {
        doc: '<rect x="2" y="1" width="11" height="14" fill="#ccc"/><path stroke="#888" d="M4 4h7M4 6h7M4 8h7M4 10h7M4 12h7"/>',
        firm: '<path stroke="#ddd" fill="none" d="M1 15V3h8v3M3 6h1m1 0h1M3 9h1m1 0h1M3 12h1m1 0h1"/><path stroke="#61e675" d="M1 2h9"/><rect x="9" y="9" width="6" height="5" fill="#ccc"/><path stroke="#ccc" fill="none" d="M10 9V8a2 2 0 014 0v1"/>',
        chart: '<path stroke="#ddd" fill="none" d="M1 1v13h14"/><path stroke="#ffa72d" stroke-width="2" fill="none" d="M3 11l4-6 3 2 5-5"/>',
        news: '<path fill="#197bd1" d="M0 7L4 0l4 7H6v6H2V7Z"/><path fill="#ffac30" d="M7 3h4v6h2l-4 7-4-7h2Z"/>',
      };
      b.innerHTML = '<svg aria-hidden="true" viewBox="0 0 16 16">' + art[kind] + "</svg>";
      return b;
    };
    const recordTip = t(
      "Retorno de preço seguindo a casa por 12 meses, compra +1, neutra 0, venda −1, sem custos. Ranking local entre casas com cobertura.",
      "12-month price return following the firm, buy +1, hold 0, sell −1, before costs. Local rank among covered firms.",
    );
    const headers = [
      "",
      t("Casa", "Firm"),
      t("Analista", "Analyst"),
      t("Recomendação", "Recommendation"),
      t("Alvo", "Tgt Px"),
      t("Data", "Date"),
      t("Ret 1A", "1 Yr Rtn"),
      "BARR",
      t("Pos.", "Rank"),
      "",
    ];
    let sort = 5,
      dir = -1,
      all = false;
    type Row = Action & { rtn: N; rank: N };
    let visible: Row[] = [];
    function draw() {
      drawSummary();
      drawChart();
      const groups = byFirm(d.actions, end);
      const year = back(end, 12);
      const series = prices.filter((p) => p.date <= end && p.date >= year);
      const list = groups.map((group) => ({
        group,
        rtn:
          series.length && latest(series, end) && Date.parse(series[0].date) - Date.parse(year) <= 7 * 86400000
            ? performance(group, series, year)
            : null,
      }));
      const scores = list.flatMap((o) => (o.rtn == null ? [] : [o.rtn])).sort((a, b) => b - a);
      const entries = list.flatMap(({ group, rtn }) =>
        (all ? group : group.slice(0, 1)).map((a) => ({
          a,
          group,
          rtn,
          rank: rtn == null ? null : scores.indexOf(rtn) + 1,
        })),
      );
      const key = ({ a, rtn, rank }: (typeof entries)[number]) => [null, a.firm, a.analyst, a.to, a.target, a.date, rtn, a.barr, rank][sort];
      entries.sort((a, b) => {
        const x = key(a),
          y = key(b);
        return x == null
          ? y == null
            ? 0
            : 1
          : y == null
            ? -1
            : dir * (typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y)));
      });
      visible = entries.map(({ a, rtn, rank }) => ({ ...a, rtn, rank }));
      count.textContent = all
        ? t(`${entries.length} alterações`, `${entries.length} actions`)
        : t(
            `Exibindo ${groups.length} de ${byFirm(d.actions, today).length} fontes`,
            `Showing ${groups.length} of ${byFirm(d.actions, today).length} sources`,
          );
      const thead = el(
        "thead",
        {},
        el(
          "tr",
          {},
          ...headers.map((s, i) =>
            el(
              "th",
              { "aria-sort": sort === i ? (dir === 1 ? "ascending" : "descending") : undefined },
              s
                ? el(
                    "button",
                    {
                      type: "button",
                      title: i === 6 || i === 8 ? recordTip : i === 2 || i === 7 ? missing : s,
                      onclick: () => {
                        dir = sort === i ? -dir : i === 5 || i === 6 || i === 4 ? -1 : 1;
                        sort = i;
                        draw();
                      },
                    },
                    s,
                    sort === i ? (dir === 1 ? "↑" : "↓") : "",
                  )
                : null,
            ),
          ),
        ),
      );
      const tbody = el(
        "tbody",
        {},
        ...entries.map(({ a, group, rtn, rank }, i) => {
          const firm = a.firm ?? "—",
            pos = position(a.to);
          const open = () => show(firm, history(group));
          const chart = () =>
            show(
              firm,
              el(
                "div",
                { class: "anr-detail" },
                plot(
                  end,
                  0,
                  prices,
                  group.flatMap((c) => (c.target ? [{ date: c.date, value: c.target }] : [])).reverse(),
                  [],
                  t("Alvo da casa", "Firm target"),
                ),
                history(group),
              ),
            );
          return el(
            "tr",
            {},
            el(
              "td",
              {},
              i + 1 + ")",
              icon("doc", t("Ver recomendação", "View recommendation"), () => show(firm, history([a]))),
              icon("firm", t("Histórico da casa", "Firm history"), open),
            ),
            el("td", {}, el("button", { type: "button", title: firm, onclick: open }, firm)),
            el("td", { title: a.analyst ?? missing }, a.analyst ?? "—"),
            el(
              "td",
              { class: pos == null ? "" : pos > 0 ? "buy" : pos < 0 ? "sell" : "hold", title: [a.from, a.to].filter(Boolean).join(" → ") },
              a.to?.toLowerCase() ?? "—",
            ),
            el("td", { title: px(a.prior_target) + " → " + px(a.target) }, a.target ? px(a.target) : "—"),
            el("td", {}, shortDate(a.date)),
            el("td", { title: recordTip }, pct(rtn, 2)),
            el("td", { title: a.barr == null ? missing : "" }, a.barr ?? "—"),
            el("td", { title: recordTip }, rank ?? "—"),
            el("td", {}, icon("chart", t("Alvos e preço", "Targets and price"), chart)),
          );
        }),
      );
      fill(
        rows,
        el("table", {}, thead, tbody),
        !entries.length
          ? el("div", { class: "anr-empty" }, t("Sem alterações disponíveis até essa data.", "No rating actions available through this date."))
          : null,
      );
    }
    // ---- estimates
    const pers = (["q1", "q2", "fy1", "fy2"] as const).map((k) => d.periods[k]).filter((p): p is Per => !!p);
    const th = (s: string, n = true) => el("th", { class: n ? "n" : "" }, s);
    const td = (s: string, c = "") => el("td", { class: `n ${c}`.trim() }, s);
    const est = box(
      boxHead(null, t("Consenso de estimativas", "Consensus estimates"), { label: "EE", run: () => v.run(`${sec} EE`) }),
      pers.length
        ? el(
            "table",
            { class: "grid anr-grid" },
            el(
              "thead",
              {},
              el(
                "tr",
                {},
                th(t("Período", "Period"), false),
                th(t("LPA", "EPS")),
                th(t("Mín.", "Low")),
                th(t("Máx.", "High")),
                th("#"),
                th(t("Cresc.", "Growth")),
                th(t("Rev. 30d", "Rev. 30d")),
                th(t("Rev. 90d", "Rev. 90d")),
                th("↑/↓ 30d"),
                th(t("Receita", "Revenue")),
                th(t("Cresc.", "Growth")),
              ),
            ),
            el(
              "tbody",
              {},
              ...pers.map((p) =>
                el(
                  "tr",
                  {},
                  el(
                    "td",
                    {},
                    p.label,
                    p.currency && p.currency !== cur
                      ? el(
                          "span",
                          {
                            class: "anr-cur",
                            title: t("Consenso em outra moeda que a do preço", "Consensus in another currency than the price"),
                          },
                          ` ${p.currency}`,
                        )
                      : null,
                  ),
                  td(px(p.eps)),
                  td(px(p.eps_low)),
                  td(px(p.eps_high)),
                  td(p.eps_n == null ? "—" : String(p.eps_n)),
                  td(signed(p.eps_growth), cls(p.eps_growth)),
                  td(signed(p.eps_rev_30d), cls(p.eps_rev_30d)),
                  td(signed(p.eps_rev_90d), cls(p.eps_rev_90d)),
                  td(p.up_30d == null && p.down_30d == null ? "—" : `${p.up_30d ?? 0} / ${p.down_30d ?? 0}`),
                  td(p.revenue == null ? "—" : big(p.revenue, 2)),
                  td(signed(p.revenue_growth), cls(p.revenue_growth)),
                ),
              ),
            ),
          )
        : el("div", { class: "anr-empty" }, t("Sem consenso de estimativas no Yahoo.", "No consensus estimates on Yahoo.")),
      d.ltg != null
        ? el(
            "div",
            { class: "anr-foot" },
            `${t("Crescimento de LPA de longo prazo (5 anos)", "Long-term EPS growth (5 years)")}: ${pct(d.ltg, 1)}`,
          )
        : null,
    );

    v.subtitle(`${d.name ?? d.ticker} · ${d.symbol}`);
    const cols: Col<Row>[] = [
      { key: "date", label: t("Data", "Date") },
      { key: "firm", label: t("Casa", "Firm") },
      { key: "action", label: t("Ação", "Action") },
      { key: "from", label: t("De", "From") },
      { key: "to", label: t("Para", "To") },
      { key: "target", label: t("Alvo", "Target"), num: true },
      { key: "prior_target", label: t("Alvo anterior", "Prior target"), num: true },
      { key: "analyst", label: headers[2] },
      { key: "rtn", label: headers[6], num: true },
      { key: "barr", label: "BARR", num: true },
      { key: "rank", label: headers[8], num: true },
    ];
    const exportData = () => tableExport(`anr_${d.ticker}`, visible, cols);
    v.setExport(exportData);
    const news = () => v.run("NSE analyst|analista|upgrade|downgrade TK:" + sec + " F:NEWS,BI ORD:DATA U:" + end);
    const acts = [
      menuAct(96, t("Ações", "Actions"), () => [
        {
          label: t("Atualizar", "Refresh"),
          run: async () => {
            try {
              await get(true);
              if (!v.signal.aborted) v.retail(v.ctx.tails);
            } catch (e) {
              if (!v.signal.aborted) showError(v, e);
            }
          },
        },
        {
          label: t("Todas as alterações", "All rating actions"),
          checked: all,
          run: () => {
            all = !all;
            draw();
          },
        },
        {
          label: t("Estimativas atuais", "Current estimates"),
          run: () => {
            extra.open = true;
            extra.scrollIntoView({ block: "nearest" });
          },
        },
        ...[
          ["EE", t("Resultados e estimativas", "Earnings & estimates")],
          ["EEG", t("Gráfico de estimativas", "Estimates graph")],
          ["EST", t("Suas estimativas", "Your estimates")],
          ["COMP", t("Empresas comparáveis", "Comparable companies")],
          ["CN", t("Notícias da empresa", "Company news")],
        ].map(([cmd, label]) => ({ label: cmd + " · " + label, run: () => v.run(sec + " " + cmd) })),
      ]),
      actBtn(98, t("Alerta", "Alert"), () => v.run("SALT " + sec)),
      menuAct(
        97,
        t("Exportar", "Export"),
        () => [
          { label: "Excel (.csv)", disabled: !v.exportCsv, run: () => v.exportCsv?.() },
          {
            label: t("Copiar tabela", "Copy table"),
            run: async () => {
              try {
                await navigator.clipboard.writeText(toTsv(exportData()));
                toast(t("Copiado", "Copied"));
              } catch {
                toast(t("Falha ao copiar", "Copy failed"));
              }
            },
          },
        ],
        false,
      ),
    ];
    numberKeys(v, (n) => {
      const b = acts.find((b) => b.dataset.n === String(n));
      if (b) setTimeout(() => b.click());
      return !!b;
    });
    fill(v.tool, head(redBar({ sec, acts, right: [t("Recomendações de analistas", "Analyst Recommendations")] })));
    const toggle = () => {
      all = !all;
      draw();
    };
    const activity = el(
      "div",
      { class: "anr-activity" },
      el("button", { type: "button", onclick: toggle, title: t("Alternar casas e alterações", "Toggle firms and all actions") }, count),
      icon("news", t("Atividade dos analistas", "Analyst activity"), news),
      el("button", { type: "button", onclick: news }, t("Notícias sobre analistas", "Recent News on Analyst Activity"), "  │  NSE »"),
    );
    const extra = el(
      "details",
      {},
      el("summary", {}, t("Estimativas e alvos atuais", "Current estimates and targets")),
      el(
        "div",
        {},
        t("Mín. / mediana / máx.", "Low / median / high"),
        "  ",
        [d.target.low, d.target.median, d.target.high].map(px).join(" / "),
        " · ",
        t("P/L 12M", "Fwd P/E"),
        " ",
        px(d.forward_pe),
      ),
      est,
    );
    fill(
      v.body,
      el(
        "div",
        { class: "anr" },
        el(
          "div",
          { class: "anr-inner" },
          el("div", { class: "anr-top" }, summary, el("div", { class: "anr-right" }, el("label", {}, t("Em", "As of"), asOf), tabs, graph)),
          activity,
          rows,
          extra,
          dialog,
        ),
      ),
    );
    v.status({ source: d.source, ingested: d.ingested_at, base: cur, ...sourceBadge(d.source, d.ingested_at, 6 * 60, !!d.stale) });
    // Secondary requests must never delay or replace the broker table.
    targets = d.target.mean ? [{ date: today, value: d.target.mean }] : [];
    draw();
    void loadSubject(sec, v.signal)
      .then((h) => {
        if (v.signal.aborted || (cur && h.sec.currency && h.sec.currency !== cur)) return;
        prices = h.bars.flatMap((b) => (b.close > 0 ? [{ date: b.date, value: b.close / (b.split_adj || 1) }] : []));
        draw();
      })
      .catch(() => {
        graph.title = t("Histórico de preços indisponível", "Price history unavailable");
      });
    void loadHist(sec, "BE090", undefined, "1970-01-01", v.signal)
      .then((h) => {
        if (v.signal.aborted || (cur && h.currency && h.currency !== cur)) return;
        targets = [...h.points.filter((p) => p.date < today), ...targets];
        if (h.method) graph.title = t(...h.method);
        drawChart();
        drawSummary();
      })
      .catch(() => {
        graph.title = t("Histórico de alvos indisponível", "Target history unavailable");
      });
  },
});
