// CROSS (cross-rate matrix + PTAX/ECB fixings), FOCUS (BCB market expectations) and ECON (economic
// statistics by country + series browser). Every series they list opens in SERIES.
import { LineSeries, type Time } from "lightweight-charts";
import { api, apiContract, qs } from "../api";
import { register } from "../command";
import { date, num, signClass, t } from "../format";
import { openMenu } from "../menus";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { needsKeyCard } from "../needskey";
import { el, emptyState, fill, loading, showError, sourceBadge, sparkline, table, tableExport, type Col } from "../ui";
import { cutoff, makeChart } from "./charts";
import { CALC_PERIODS, splitCalcTails } from "./calcperiod";
import "./curvebr.css";
import "./macro.css";
import { seg, svgBox, swatch, tbGap, themeChart, tok } from "./macrokit";
import { yieldSpreads } from "./ratesplus";
import { flag, flagged } from "../design/marks";
import { withBar } from "./actbar";

const signed = (x: number | null | undefined, d = 2, suffix = "") => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, d)}${suffix}`);
const gap = tbGap;
const chip = (label: string, on: boolean, onclick: () => void, title?: string) =>
  el("button", { class: `chip ${on ? "on" : ""}`, onclick, title }, label);
/** Replace the tails of one group (e.g. the view or the base) and keep the others. */
const swap = (v: View, group: string[], next: string[]) => v.retail([...v.ctx.tails.filter((x) => !group.includes(x)), ...next]);

/** Number the rows of a hand-built table ("1)" cell first; the caller leaves an empty header cell for it)
 *  so they answer "<n> <GO>" like ui.table's numbered rows. */
function numbered(tbl: HTMLTableElement, rows: HTMLTableRowElement[], pick: (i: number) => void) {
  rows.forEach((tr, i) => tr.prepend(el("td", { class: "rn" }, `${i + 1})`)));
  tbl.dataset.numbered = "1";
  (tbl as any).pick = (n: number) => {
    const tr = rows[n - 1];
    if (!tr) return false;
    rows.forEach((r) => r.classList.remove("sel"));
    tr.classList.add("sel");
    pick(n - 1);
    return true;
  };
}

// ------------------------------------------------------------------ CROSS
const SIDE_TAILS: Record<string, string> = { ASK: "ask", VENDA: "ask", BID: "bid", COMPRA: "bid", MID: "mid", MEDIA: "mid" };
const CROSS_WORDS = new Set(["PTAX", "ECB", "BCE", "VAR", ...Object.keys(SIDE_TAILS)]);

/** About five significant digits, at least two decimals: 5,3346 · 29,586 · 0,033797. */
export const fxNum = (x: number | null | undefined) =>
  x == null ? "—" : num(x, Math.min(8, Math.max(2, 4 - Math.floor(Math.log10(Math.abs(x) || 1)))));

register({
  name: "CROSS",
  title: ["Câmbio cruzado e fixings", "Cross rates and fixings"],
  aliases: ["FXC"],
  usage: "CROSS [PTAX|ECB] [USD EUR JPY…] [VAR] [VENDA|COMPRA|MEDIA] [AAAA-MM-DD]",
  help: [
    "Matriz de câmbio cruzado de UMA fonte oficial por vez — PTAX do BCB (boletim de fechamento ≈13h10, R$ por unidade) ou taxas de referência do BCE (≈14h10 CET, por EUR) —, sem misturar horários de fixing. Cada célula = quantas unidades da moeda da coluna valem 1 unidade da moeda da linha; a cor indica a variação contra o fixing anterior (VAR mostra a variação em %). Abaixo, os fixings do dia (PTAX: abertura, intermediários e fechamento, compra/venda e paridade). Clique numa moeda para o histórico (SERIES PTAX:EUR, SERIES ECB:BRL). Data opcional para fixings passados. PTAX: USD EUR GBP JPY CHF CAD AUD DKK NOK SEK; BCE: ~30 moedas.",
    "Cross-rate matrix from ONE official source at a time — BCB PTAX (closing bulletin ≈13:10 BRT, BRL per unit) or ECB reference rates (≈14:10 CET, per EUR) — never mixing fixing times. Each cell = how many units of the column currency 1 unit of the row currency buys; colour = change against the previous fixing (VAR shows the % change). Below, the day's fixings (PTAX: opening, interim and closing bulletins, bid/ask and parity). Click a currency for its history (SERIES PTAX:EUR, SERIES ECB:BRL). Optional date for past fixings. PTAX: USD EUR GBP JPY CHF CAD AUD DKK NOK SEK; ECB: ~30 currencies.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const src = tails.includes("ECB") || tails.includes("BCE") ? "ECB" : "PTAX";
    const varMode = tails.includes("VAR");
    const sideTail = tails.find((x) => x in SIDE_TAILS) ?? "ASK";
    const side = SIDE_TAILS[sideTail];
    const day = tails.find((x) => /^\d{4}-\d{2}-\d{2}$/.test(x));
    const ccys = tails.filter((x) => /^[A-Z]{3}$/.test(x) && !CROSS_WORDS.has(x));
    const input = el("input", { class: "field mk-in", value: ccys.join(" "),
                                placeholder: t("moedas (vazio = padrão)", "currencies (empty = default)") }) as HTMLInputElement;
    input.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      swap(v, tails.filter((x) => /^[A-Z]{3}$/.test(x) && !CROSS_WORDS.has(x)), input.value.trim().toUpperCase().split(/[\s,]+/).filter(Boolean));
    });
    const dateIn = el("input", { type: "date", class: "date-in", value: day ?? "", title: t("Fixing de uma data passada", "Fixing of a past date") }) as HTMLInputElement;
    dateIn.addEventListener("change", () => swap(v, day ? [day] : [], dateIn.value ? [dateIn.value] : []));
    v.tool.replaceChildren(withBar(v, { title: t("Taxas cruzadas", "Cross Rates"), cmds: [["FXIP", t("Painel de câmbio", "FX Information Portal")], ["WCR", t("Moedas do mundo", "World currencies")], ["CURVE", t("Curvas de juros", "Yield curves")]] },
      seg([{ label: "PTAX", on: src === "PTAX", run: () => swap(v, ["ECB", "BCE", "PTAX"], ["PTAX"]), title: t("BCB, fechamento ≈13h10", "BCB, closing ≈13:10 BRT") },
           { label: t("BCE", "ECB"), on: src === "ECB", run: () => swap(v, ["ECB", "BCE", "PTAX"], ["ECB"]), title: t("Referência do BCE ≈14h10 CET", "ECB reference ≈14:10 CET") }]),
      ...(src === "PTAX" ? [gap(), seg([["ASK", t("Venda", "Ask")], ["BID", t("Compra", "Bid")], ["MID", t("Média", "Mid")]].map(([k, l]) =>
        ({ label: l, on: side === SIDE_TAILS[k], run: () => swap(v, Object.keys(SIDE_TAILS), [k]) })))] : []),
      gap(),
      seg([{ label: t("Nível", "Level"), on: !varMode, run: () => swap(v, ["VAR"], []) }, { label: "Var %", on: varMode, run: () => swap(v, ["VAR"], ["VAR"]) }]),
      gap(), input, dateIn));
    loading(v, src === "PTAX" ? "BCB PTAX" : "ECB");
    try {
      const d = await api(`/api/fx/cross?${qs({ source: src, ccys: ccys.join(","), side, date: day })}`, { signal: v.signal });
      const series = (c: string) => c !== d.pivot && v.run(`SERIES ${d.source}:${c}`);
      const head = el("tr", {}, el("th", { title: t("1 unidade da moeda da linha = x unidades da moeda da coluna", "1 unit of the row currency = x units of the column currency") }, "1 ↓ = x →"),
        ...d.ccys.map((c: string) => el("th", { class: "n", title: d.names[c] }, flagged(c, c, { after: true }))));
      // Reference 13: every cell filled by direction — the change against the previous fixing (VAR shows it in %).
      const heatCls = (chg: number | null) => (!chg ? "" : chg > 0 ? "heat-up" : "heat-down");
      const rows = d.ccys.map((a: string, i: number) => el("tr", {},
        el("td", { class: `lbl ${a === d.pivot ? "" : "go"}`, title: `${d.names[a]}${a === d.pivot ? "" : ` — ${t("clique: histórico", "click: history")}`}`,
                   onclick: () => series(a) }, flagged(a, a, { after: true })),
        ...d.ccys.map((b: string, j: number) => {
          if (i === j) return el("td", { class: "n diag" }, "—");
          const x = d.matrix[i][j], p = d.prev_matrix?.[i]?.[j] ?? null;
          if (x == null) return el("td", { class: "n missing", title: t("sem fixing nesta data", "no fixing on this date") }, "—");
          const chg = p ? x / p - 1 : null;
          const tip = `1 ${a} = ${fxNum(x)} ${b}` + (p ? ` · ${t("anterior", "previous")} ${fxNum(p)} (${date(d.prev_date)}) · ${signed(chg! * 100, 2, "%")}` : "");
          if (varMode) return el("td", { class: `n ${heatCls(chg)}`, title: tip }, chg == null ? "—" : signed(chg * 100, 2, "%"));
          return el("td", { class: `n ${heatCls(chg)}`, title: tip }, fxNum(x));
        })));
      const matrix = el("table", { class: "grid mx fxm" }, el("thead", {}, head), el("tbody", {}, ...rows));
      // Converter row (reference 13): amount × the matrix cell of (from, to); ⇅ swaps the pair.
      const ccySel = (cur: string) => el("select", { class: "field" }, ...d.ccys.map((c: string) => el("option", { value: c, selected: c === cur, title: d.names[c] }, c))) as HTMLSelectElement;
      const fromSel = ccySel(d.ccys.includes("USD") && d.pivot !== "USD" ? "USD" : d.ccys[0]);
      const toSel = ccySel(d.ccys.find((c: string) => c !== fromSel.value && c === d.pivot) ?? d.ccys.find((c: string) => c !== fromSel.value) ?? d.ccys[0]);
      const amount = el("input", { class: "field num", value: "100", inputmode: "decimal", "aria-label": t("Quantia", "Amount") }) as HTMLInputElement;
      const outEl = el("span", { class: "fx-out" });
      const fromFlag = el("span", { class: "fx-flag" }), toFlag = el("span", { class: "fx-flag" });
      const convert = () => {
        fromFlag.replaceChildren(flag(fromSel.value));
        toFlag.replaceChildren(flag(toSel.value));
        const i = d.ccys.indexOf(fromSel.value), j = d.ccys.indexOf(toSel.value);
        const q = Number(amount.value.replace(/\s/g, "").replace(",", "."));
        const x = i === j ? 1 : d.matrix[i]?.[j];
        outEl.replaceChildren(x == null || !Number.isFinite(q) ? "—" : fxNum(q * x), el("small", {}, toSel.value));
      };
      const invert = el("button", { class: "btn", title: t("Inverter o par", "Swap the pair"),
        onclick: () => { const a = fromSel.value; fromSel.value = toSel.value; toSel.value = a; convert(); } }, t("⇅ Inverter", "⇅ Invert"));
      for (const x of [fromSel, toSel]) x.addEventListener("change", convert);
      amount.addEventListener("input", convert);
      const conv = el("div", { class: "fx-conv" }, invert, fromFlag, fromSel, amount, el("span", { class: "fx-arrow" }, "→"), toFlag, toSel, outEl);
      convert();
      const fixRows = d.fixings;
      const ccyMark = (x: string) => flagged(x, x, { after: true });
      let fixCols: Col<any>[];
      if (d.source === "PTAX") {
        const bull = (r: any, i: number) => r.bulletins?.filter((b: any) => b.type !== "CLOSE")[i];
        const bcol = (i: number, label: string): Col<any> => ({ key: `b${i}`, label, num: true, raw: (r) => bull(r, i)?.[side === "bid" ? "bid" : "ask"],
          fmt: (_x, r) => (bull(r, i) ? fxNum(side === "mid" ? (bull(r, i).bid + bull(r, i).ask) / 2 : bull(r, i)[side]) : "—"),
          title: (r) => (bull(r, i) ? `${bull(r, i).time} · ${t("compra", "bid")} ${fxNum(bull(r, i).bid)} · ${t("venda", "ask")} ${fxNum(bull(r, i).ask)}` : undefined) });
        fixCols = [
          { key: "ccy", label: t("Moeda", "Ccy"), fmt: ccyMark }, { key: "name", label: t("Nome", "Name"), cls: () => "muted" },
          bcol(0, t("Abertura", "Open")), bcol(1, "11h"), bcol(2, "12h"), bcol(3, "13h"),
          { key: "bid", label: t("Fech. compra", "Close bid"), num: true, fmt: fxNum },
          { key: "ask", label: t("Fech. venda", "Close ask"), num: true, fmt: fxNum },
          { key: "chg", label: "Var %", num: true, fmt: (x) => (x == null ? "—" : signed(x * 100, 2, "%")), heat: true },
          { key: "par_ask", label: t("Paridade (USD)", "Parity (USD)"), num: true, fmt: fxNum, headTitle: t("Paridade de venda contra o dólar", "Ask parity against the US dollar") },
          { key: "time", label: t("Hora", "Time") },
        ];
      } else {
        fixCols = [
          { key: "ccy", label: t("Moeda", "Ccy"), fmt: ccyMark }, { key: "name", label: t("Nome", "Name"), cls: () => "muted" },
          { key: "rate", label: t("Por 1 EUR", "Per 1 EUR"), num: true, fmt: fxNum },
          { key: "rate_prev", label: t("Anterior", "Previous"), num: true, fmt: fxNum },
          { key: "value", label: t("EUR por unidade", "EUR per unit"), num: true, fmt: fxNum },
          { key: "chg", label: t("Var % (vs EUR)", "Chg % (vs EUR)"), num: true, fmt: (x) => (x == null ? "—" : signed(x * 100, 2, "%")), heat: true },
        ];
      }
      const errs = Object.entries(d.errors ?? {});
      fill(v.body,
        conv,
        el("div", { class: "mk-info" },
          el("span", { class: "covchip" }, d.fixing),
          el("span", { class: "covchip" }, `${date(d.date)}${d.prev_date ? ` vs ${date(d.prev_date)}` : ""}`),
          d.source === "PTAX" ? el("span", { class: "covchip" }, { ask: t("venda", "ask"), bid: t("compra", "bid"), mid: t("média compra/venda", "bid/ask mid") }[side as "ask"]) : null,
          el("span", { class: "covchip" }, t(`pivô ${d.pivot}: cruzamentos = razão das taxas contra o ${d.pivot}`, `pivot ${d.pivot}: crosses = ratio of the rates against ${d.pivot}`))),
        matrix,
        el("div", { class: "sect", style: { marginTop: "8px" } }, d.source === "PTAX" ? t("Fixings PTAX do dia — boletins (R$ por unidade)", "PTAX fixings of the day — bulletins (BRL per unit)") : t("Taxas de referência do BCE", "ECB reference rates")),
        table(fixRows, fixCols, { onRow: (r) => series(r.ccy), numbered: true }),
        d.missing?.length ? el("div", { class: "note" }, `${t("Sem fixing em", "No fixing on")} ${date(d.date)}: ${d.missing.join(", ")}`) : null,
        errs.length ? el("div", { class: "note" }, errs.map(([c, e]) => `${c}: ${e}`).join(" · ")) : null);
      v.setExport(() => ({ name: `cross_${d.source}_${d.date}`, header: ["1 ↓ = x →", ...d.ccys], rows: d.matrix.map((r: any[], i: number) => [d.ccys[i], ...r]) }));
      v.status({ source: d.source_label, event: d.date, ingested: d.ingested_at, base: d.fixing, ...sourceBadge(d.source_label, d.ingested_at, 60, d.stale) });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ FOCUS
let indicatorList: Promise<any[]> | null = null;
const focusIndicators = () => (indicatorList ??= api("/api/focus/indicators").then((d) => d.indicators as any[], (e) => { indicatorList = null; throw e; }));
const FOCUS_VIEWS = ["COPOM", "MENSAL"];
const streakText = (s: any) => (s?.dir == null ? "—" : `${s.dir > 0 ? "▲" : s.dir < 0 ? "▼" : "="} (${s.n}${s.capped ? "+" : ""})`);
const streakClass = (s: any) => (s?.dir > 0 ? "up" : s?.dir < 0 ? "down" : "");
/** Median minus 4 weeks ago, rounded so float noise (0,43 − 0,4300001) is not shown as a change. */
const d4 = (r: any) => (r.w4 == null ? null : Math.round((r.median - r.w4) * 1e4) / 1e4);
const baseText = (b: number) => (b ? t("respostas dos últimos 5 dias úteis", "answers of the last 5 business days") : t("respostas dos últimos 30 dias", "answers of the last 30 days"));

register({
  name: "FOCUS",
  title: ["Expectativas de mercado (Focus/BCB)", "Market expectations (BCB Focus)"],
  aliases: ["ECFC"],
  usage: "FOCUS [COPOM | MENSAL [IPCA|IGPM|CAMBIO…] | <INDICADOR> [ANO]] [5D] [TODOS]",
  help: [
    "Pesquisa Focus do BCB (mediana das projeções de ~150 instituições). Sem argumentos: a tabela do Relatório Focus — para o ano corrente e o seguinte, mediana há 4 semanas, há 1 semana e hoje, comportamento semanal (▲ ▼ = e há quantas semanas), respondentes e a mediana só dos últimos 5 dias úteis; anos seguintes resumidos. TODOS inclui componentes do IPCA e do PIB. COPOM: Selic esperada em cada reunião, hoje e há 4 semanas, contra a meta atual. MENSAL: inflação mês a mês e inflação 12 meses à frente. <INDICADOR> [ANO] (IPCA, PIB, CAMBIO, SELIC, IGPM, CC, BC, IDP, DLSP, PRIM, NOM…): histórico diário da mediana, média, mínimo e máximo. 5D usa só as respostas dos últimos 5 dias úteis. 'Hoje' é a data da pesquisa: o BCB publica às segundas com dados até a sexta anterior.",
    "BCB Focus survey (median of ~150 institutions' forecasts). No arguments: the Focus report table — for the current and next year, median 4 weeks ago, 1 week ago and today, weekly behaviour (▲ ▼ = and for how many weeks), respondents and the median of the last 5 business days only; later years summarised. TODOS adds IPCA and GDP components. COPOM: expected Selic at each meeting, today and 4 weeks ago, against the current target. MENSAL: month-by-month inflation and 12-month-ahead inflation. <INDICATOR> [YEAR] (IPCA, PIB, CAMBIO, SELIC, IGPM, CC, BC, IDP, DLSP, PRIM, NOM…): daily history of the median, mean, min and max. 5D uses only answers of the last 5 business days. 'Today' is the survey date: the BCB publishes on Mondays with data up to the previous Friday.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const base = tails.includes("5D") ? 1 : 0;
    loading(v, "BCB Focus");
    try {
      const inds = await focusIndicators();
      const keys = new Map(inds.map((i: any) => [i.key, i]));
      const key = tails.find((x) => keys.has(x));
      const view = tails.includes("COPOM") ? "COPOM" : tails.includes("MENSAL") ? "MENSAL" : key ? "HIST" : "REPORT";
      const allKeys = [...keys.keys()];
      const viewGroup = [...FOCUS_VIEWS, ...allKeys, "TODOS"].concat(tails.filter((x) => /^\d{4}$/.test(x)));
      v.tool.replaceChildren(withBar(v, { title: t("Pesquisa Focus", "Focus Survey"), cmds: [["WIRP", t("Juros implícitos", "Implied rates")], ["CURVE", t("Curva de juros", "Yield curve")], ["CAL", t("Calendário econômico", "Economic calendar")]] },
        seg([{ label: t("Relatório", "Report"), on: view === "REPORT", run: () => swap(v, viewGroup, []) },
             { label: "Copom", on: view === "COPOM", run: () => swap(v, viewGroup, ["COPOM"]) },
             { label: t("Mensal", "Monthly"), on: view === "MENSAL", run: () => swap(v, viewGroup, ["MENSAL"]) }]),
        el("select", { class: `dark-select ${view === "HIST" ? "on" : ""}`, title: t("Histórico de um indicador", "History of one indicator"), style: { maxWidth: "220px" },
                       onchange: (e: Event) => swap(v, viewGroup, [(e.target as HTMLSelectElement).value]) },
          el("option", { value: "", selected: view !== "HIST" }, t("Histórico…", "History…")),
          ...inds.map((i: any) => el("option", { value: i.key, selected: view === "HIST" && i.key === key }, t(i.label[0], i.label[1])))),
        gap(),
        seg([{ label: t("30 dias", "30 days"), on: !base, run: () => swap(v, ["5D"], []), title: baseText(0) },
             { label: t("5 dias úteis", "5 business days"), on: !!base, run: () => swap(v, ["5D"], ["5D"]), title: baseText(1) }])));
      if (view === "COPOM") return await renderCopom(v, base);
      if (view === "MENSAL") return await renderMonthly(v, base, key ?? "IPCA", inds);
      if (view === "HIST") return await renderHistory(v, base, keys.get(key!), tails.find((x) => /^\d{4}$/.test(x)));
      return await renderReport(v, base, tails.includes("TODOS"));
    } catch (e) {
      showError(v, e);
    }
  },
});

async function renderReport(v: View, base: number, all: boolean) {
  const d = await api("/api/focus/summary", { signal: v.signal });
  const years: string[] = d.years;
  const full = years.slice(0, 2), brief = years.slice(2);
  const rows = d.rows.filter((r: any) => all || r.main);
  const h1 = el("tr", {}, el("th", { rowspan: 2 }, ""), el("th", { rowspan: 2 }, t("Mediana — agregado", "Median — aggregate")),
    ...full.map((y) => el("th", { class: "grp", colspan: 7 }, y)), ...brief.map((y) => el("th", { class: "grp", colspan: 2 }, y)));
  const fullHead = [t("Há 4 sem.", "4 wks ago"), t("Há 1 sem.", "1 wk ago"), t("Hoje", "Today"), t("Comp. sem.", "Weekly"), "Resp.", t("5 dias", "5 days"), t("Resp. 5d", "Resp. 5d")];
  const h2 = el("tr", {}, ...full.flatMap(() => fullHead.map((x) => el("th", { class: "n" }, x))),
    ...brief.flatMap(() => [t("Hoje", "Today"), t("Comp.", "Weekly")].map((x) => el("th", { class: "n" }, x))));
  const open = (key: string, y: string) => v.run(`FOCUS ${key} ${y}${base ? " 5D" : ""}`);
  const cell = (key: string, y: string, text: string, cls = "", title?: string) =>
    el("td", { class: `n ${cls}`, title, onclick: (e: Event) => { e.stopPropagation(); open(key, y); } }, text);
  const trs = rows.map((r: any) => el("tr", { class: "go", onclick: () => open(r.key, years[0]) },
    el("td", { class: "lbl", title: `${r.key} — ${t("clique: histórico", "click: history")}` }, t(r.label[0], r.label[1])),
    ...full.flatMap((y) => {
      const c = r.cells[y];
      if (!c) return Array.from({ length: 7 }, () => el("td", { class: "n missing" }, "—"));
      const stats = `${t("média", "mean")} ${num(c.mean)} · ${t("desvio", "sd")} ${num(c.sd)} · min ${num(c.min)} · max ${num(c.max)}`;
      return [cell(r.key, y, num(c.w4)), cell(r.key, y, num(c.w1)), cell(r.key, y, num(c.now), "", stats),
              cell(r.key, y, streakText(c.streak), streakClass(c.streak)), cell(r.key, y, String(c.resp ?? "—"), "muted"),
              cell(r.key, y, num(c.now5)), cell(r.key, y, String(c.resp5 ?? "—"), "muted")];
    }),
    ...brief.flatMap((y) => {
      const c = r.cells[y];
      return c ? [cell(r.key, y, num(c.now)), cell(r.key, y, streakText(c.streak), streakClass(c.streak))]
               : [el("td", { class: "n missing" }, "—"), el("td", { class: "n missing" }, "—")];
    })));
  const tbl = el("table", { class: "grid mx" }, el("thead", {}, h1, h2), el("tbody", {}, ...trs));
  numbered(tbl, trs, (i) => open(rows[i].key, years[0]));
  fill(v.body, tbl,
    el("div", { class: "note" }, t(
      `Pesquisa de ${date(d.date)} (divulgada no 1º dia útil seguinte). Comp. sem.: ▲ alta, ▼ queda, = estável; entre parênteses, semanas consecutivas. Resp.: respondentes (30 dias); 5 dias: mediana só das respostas dos últimos 5 dias úteis. Clique numa linha para o histórico.${all ? "" : " TODOS mostra componentes do IPCA e do PIB."}`,
      `Survey of ${date(d.date)} (published the next business day). Weekly: ▲ up, ▼ down, = unchanged; in brackets, consecutive weeks. Resp.: respondents (30 days); 5 days: median of the last 5 business days' answers only. Click a row for its history.${all ? "" : " TODOS adds IPCA and GDP components."}`)),
    all ? null : el("div", { class: "mk-info" }, el("button", { class: "btn sm", onclick: () => swap(v, ["TODOS"], ["TODOS"]) }, t("Todos os indicadores", "All indicators"))));
  v.setExport(() => ({ name: `focus_${d.date}`, header: ["indicador", "ano", "ha_4_sem", "ha_1_sem", "hoje", "comp_dir", "comp_semanas", "resp", "hoje_5d", "resp_5d", "media", "dp", "min", "max"],
    rows: rows.flatMap((r: any) => years.filter((y) => r.cells[y]).map((y) => {
      const c = r.cells[y];
      return [r.label[0], y, c.w4, c.w1, c.now, c.streak?.dir, c.streak?.n, c.resp, c.now5, c.resp5, c.mean, c.sd, c.min, c.max];
    })) }));
  v.status({ source: d.source, event: d.date, ingested: d.ingested_at, base: baseText(0), ...sourceBadge(d.source, d.ingested_at, 60 * 24 * 8, d.stale) });
}

/** Two step lines over the meetings (today solid, 4 weeks ago dotted) and the current target (dashed). */
/** Line colours of the Copom path (tokens: they follow the theme without a repaint). */
const PATH_INK = { today: "var(--chart-line)", w4: "var(--text-muted)", target: "var(--series-2)" };

function pathChart(meetings: any[], selic: number | null, w = 560, h = 190): SVGSVGElement {
  const { s: svg, add } = svgBox(w, h, { cls: "mk-svg", fixed: true });
  const vals = meetings.flatMap((m) => [m.median, m.w4]).concat(selic ?? []).filter((x): x is number => x != null);
  if (!vals.length) return svg;
  const lo = Math.floor(Math.min(...vals) * 2) / 2 - 0.25, hi = Math.ceil(Math.max(...vals) * 2) / 2 + 0.25;
  const L = 40, R = 8, T = 10, B = 34;
  const X = (i: number) => L + (i + 0.5) * ((w - L - R) / meetings.length);
  const Y = (y: number) => T + ((hi - y) / (hi - lo || 1)) * (h - T - B);
  for (let y = Math.ceil(lo * 2) / 2; y <= hi; y += 0.5) {
    add("line", { x1: L, x2: w - R, y1: Y(y), y2: Y(y), stroke: "var(--chart-grid)" });
    if (Number.isInteger(y)) add("text", { x: L - 4, y: Y(y) + 3, fill: "var(--chart-axis)", "font-size": 10, "text-anchor": "end" }, num(y, 0));
  }
  if (selic != null) add("line", { x1: L, x2: w - R, y1: Y(selic), y2: Y(selic), stroke: PATH_INK.target, "stroke-dasharray": "4 3" });
  const line = (key: string, stroke: string, dash?: string) => {
    const pts = meetings.map((m, i) => (m[key] == null ? null : `${X(i)},${Y(m[key])}`)).filter(Boolean).join(" ");
    add("polyline", { points: pts, fill: "none", stroke, "stroke-width": key === "median" ? 2 : 1.2, ...(dash ? { "stroke-dasharray": dash } : {}) });
  };
  line("w4", PATH_INK.w4, "2 3");
  line("median", PATH_INK.today);
  meetings.forEach((m, i) => {
    if (m.median != null) add("circle", { cx: X(i), cy: Y(m.median), r: 2.5, fill: PATH_INK.today });
    add("text", { x: X(i), y: h - B + 14, fill: "var(--chart-axis)", "font-size": 9.5, "text-anchor": "middle" }, m.meeting.replace(/\/20/, "/"));
  });
  return svg as SVGSVGElement;
}

async function renderCopom(v: View, base: number) {
  const d = await api(`/api/focus/copom?${qs({ base })}`, { signal: v.signal });
  if (!d.meetings?.length) return emptyState(v, "Sem expectativas de Selic por reunião", "No Selic expectations by meeting");
  const cur = d.selic?.value ?? null;
  const cols: Col<any>[] = [
    { key: "meeting", label: t("Reunião", "Meeting") },
    { key: "median", label: t("Mediana", "Median"), num: true, fmt: (x) => num(x) },
    { key: "w4", label: t("Há 4 sem.", "4 wks ago"), num: true, fmt: (x) => num(x) },
    { key: "d4", label: t("Δ 4 sem.", "Δ 4 wks"), num: true, raw: d4, fmt: (_x, r) => (r.w4 == null ? "—" : signed(d4(r))), heat: true },
    { key: "vs", label: t("Δ vs meta atual", "Δ vs current target"), num: true, raw: (r) => (cur == null ? null : r.median - cur), fmt: (_x, r) => (cur == null ? "—" : signed(r.median - cur)) },
    { key: "mean", label: t("Média", "Mean"), num: true, fmt: (x) => num(x) },
    { key: "sd", label: t("Desvio", "SD"), num: true, fmt: (x) => num(x) },
    { key: "min", label: "Min", num: true, fmt: (x) => num(x) },
    { key: "max", label: "Max", num: true, fmt: (x) => num(x) },
    { key: "resp", label: "Resp.", num: true, cls: () => "muted" },
  ];
  fill(v.body,
    el("div", { class: "mk-info" },
      el("span", { class: "covchip" }, `${t("Meta Selic atual", "Current Selic target")}: ${cur == null ? "—" : num(cur) + "%"}${d.selic ? ` (${date(d.selic.date)})` : ""}`),
      el("span", { class: "covchip" }, `${t("Pesquisa", "Survey")} ${date(d.date)} · ${t("comparação", "compared with")} ${date(d.w4_date)}`)),
    pathChart(d.meetings, cur),
    el("div", { class: "mk-legend" },
      el("span", {}, swatch(PATH_INK.today), t("hoje", "today")), el("span", {}, swatch(PATH_INK.w4, "dotted"), t("há 4 semanas", "4 weeks ago")),
      el("span", {}, swatch(PATH_INK.target, "dashed"), t("meta atual", "current target"))),
    table(d.meetings, cols));
  v.setExport(() => tableExport(`focus_copom_${d.date}`, d.meetings, cols));
  v.status({ source: d.source, event: d.date, ingested: d.ingested_at, base: baseText(base), ...sourceBadge(d.source, d.ingested_at, 60 * 24 * 8, d.stale) });
}

async function renderMonthly(v: View, base: number, key: string, inds: any[]) {
  const monthly = inds.filter((i) => i.monthly);
  if (!monthly.some((i) => i.key === key)) key = "IPCA";
  const d = await api(`/api/focus/monthly?${qs({ ind: key, base })}`, { signal: v.signal });
  (v.tool.querySelector(".toolbar") ?? v.tool).append(gap(), seg(monthly.map((i) => ({ label: i.key, on: i.key === key, run: () => swap(v, monthly.map((m) => m.key), [i.key]), title: t(i.label[0], i.label[1]) }))));
  const fmt = (x: number | null) => num(x);
  const cols: Col<any>[] = [
    { key: "month", label: t("Mês", "Month") },
    { key: "median", label: t("Mediana", "Median"), num: true, fmt },
    { key: "w4", label: t("Há 4 sem.", "4 wks ago"), num: true, fmt },
    { key: "d4", label: t("Δ 4 sem.", "Δ 4 wks"), num: true, raw: d4, fmt: (_x, r) => (r.w4 == null ? "—" : signed(d4(r))), heat: true },
    { key: "mean", label: t("Média", "Mean"), num: true, fmt },
    { key: "sd", label: t("Desvio", "SD"), num: true, fmt },
    { key: "min", label: "Min", num: true, fmt },
    { key: "max", label: "Max", num: true, fmt },
    { key: "resp", label: "Resp.", num: true, cls: () => "muted" },
  ];
  const ahead = Object.entries(d.ahead12 ?? {}) as [string, any][];
  fill(v.body,
    el("div", { class: "mk-info" },
      el("span", { class: "covchip" }, `${t(d.label[0], d.label[1])} · ${t("pesquisa", "survey")} ${date(d.date)}`),
      ...ahead.map(([name, a]) => el("span", { class: "covchip", title: t("Inflação esperada para os próximos 12 meses (suavizada)", "Expected inflation over the next 12 months (smoothed)") },
        `${name} 12m ${t("à frente", "ahead")} ${num(a.median)}% (${t("há 4 sem.", "4 wks ago")} ${num(a.w4)}%)`))),
    d.months.length ? table(d.months, cols) : el("div", { class: "empty" }, t("Sem expectativas mensais", "No monthly expectations")));
  v.setExport(() => tableExport(`focus_mensal_${key}_${d.date}`, d.months, cols));
  v.status({ source: d.source, event: d.date, ingested: d.ingested_at, base: baseText(base), ...sourceBadge(d.source, d.ingested_at, 60 * 24 * 8, d.stale) });
}

async function renderHistory(v: View, base: number, ind: any, yearTail?: string) {
  const y0 = new Date().getFullYear();
  const ref = yearTail ?? String(y0);
  const years = [y0 - 1, y0, y0 + 1, y0 + 2, y0 + 3].map(String);
  (v.tool.querySelector(".toolbar") ?? v.tool).append(gap(), seg(years.map((y) => ({ label: y, on: y === ref, run: () => swap(v, v.ctx.tails.filter((x) => /^\d{4}$/.test(x)), [y]) }))));
  const d = await api(`/api/focus/history/${ind.key}?${qs({ ref, base })}`, { signal: v.signal });
  const obs = d.obs;
  const last = obs[obs.length - 1];
  v.subtitle(`${t(d.label[0], d.label[1])} · ${ref}`);
  const box = el("div", { class: "chart-box" });
  const ink = { median: "--chart-line", mean: "--series-1", range: "--text-faint" };
  v.body.replaceChildren(el("div", { class: "chart-wrap" },
    el("div", { class: "chart-legend" },
      `${t(d.label[0], d.label[1])} — ${ref} · ${t("mediana", "median")} ${num(last.median)} (${date(last.date)}, ${last.resp} resp.)`,
      el("div", { class: "muted" }, swatch(`var(${ink.median})`), t("mediana", "median"), " ", swatch(`var(${ink.mean})`), t("média", "mean"), " ",
        swatch(`var(${ink.range})`, "dotted"), "min / max", ` · ${baseText(base)}`)),
    box));
  const chart = makeChart(v, box);
  const line = (key: string, color: string, width: number, style = 0) => {
    const s = chart.addSeries(LineSeries, { color: tok(color), lineWidth: width as any, lineStyle: style, priceLineVisible: false, lastValueVisible: key === "median" });
    s.setData(obs.filter((o: any) => o[key] != null).map((o: any) => ({ time: o.date as Time, value: o[key] })));
    return [s, color] as [typeof s, string];
  };
  themeChart(v, chart, [line("max", ink.range, 1, 2), line("min", ink.range, 1, 2), line("mean", ink.mean, 1), line("median", ink.median, 2)]);
  chart.timeScale().fitContent();
  v.setExport(() => ({ name: `focus_${d.key}_${ref}`, header: ["data", "mediana", "media", "desvio", "min", "max", "respondentes"],
    rows: obs.map((o: any) => [o.date, o.median, o.mean, o.sd, o.min, o.max, o.resp]) }));
  v.status({ source: d.source, event: last.date, ingested: d.ingested_at, base: `${d.unit} · ${baseText(base)}`, ...sourceBadge(d.source, d.ingested_at, 60 * 24 * 8, d.stale) });
}

// ------------------------------------------------------------------ ECON
const PRESETS: [tail: string, pt: string, en: string][] = [["BR", "Brasil", "Brazil"], ["US", "EUA", "US"], ["MUNDO", "Mundo", "World"], ["EURO", "Zona do euro", "Euro area"]];

function period(d: string | undefined, freq: string): string {
  if (!d) return "—";
  if (freq === "A") return d.slice(0, 4);
  if (freq === "Q") return `T${Math.floor((Number(d.slice(5, 7)) - 1) / 3) + 1} ${d.slice(0, 4)}`;
  if (freq === "M") return `${d.slice(5, 7)}/${d.slice(0, 4)}`;
  return date(d);
}

const value = (x: number | null | undefined, unit: string) =>
  x == null ? "—" : Math.abs(x) >= 1000 ? num(x, 0) : unit.startsWith("R$/") ? num(x, 4) : num(x, 2);
const delta = (x: number | null | undefined, kind: string, unit: string) =>
  x == null ? "—" : kind === "pct" ? signed(x, 2, "%") : signed(x, Math.abs(x) >= 100 ? 0 : 2, unit.includes("%") ? " pp" : "");

register({
  name: "ECON",
  title: ["Estatísticas econômicas por país", "Economic statistics by country"],
  aliases: ["ECST"],
  usage: "ECON [BR|US|<país>|MUNDO|EURO] · ECON <termos de busca>",
  help: [
    "Estatísticas por país: Brasil (≈30 séries do SGS/BCB — atividade, preços, juros, crédito e emprego, setor externo, fiscal), EUA (FRED, chave gratuita) e, para qualquer país ou agregado (ARG, China, Mundo, Zona do euro…), a tabela anual do World Economic Outlook do FMI com as projeções em itálico. Cada linha mostra último valor, período, variação contra o anterior e em 12 meses, e abre no SERIES ao clicar. Com outras palavras, busca séries no catálogo de dados abertos do BCB (SGS), no Ipeadata (~4 000 séries), no FRED (com chave) e nas fontes globais: Banco Mundial, DBnomics, Eurostat, OCDE, BIS, BLS, BEA e EIA (com chave), Tesouro dos EUA, CFTC e Yahoo Finance — ex.: ECON IPCA serviços, ECON policy rate, ECON gdp growth. A primeira busca baixa os catálogos (até ~25 s); depois ficam guardados uma semana.",
    "Statistics by country: Brazil (≈30 BCB SGS series — activity, prices, rates, credit and labour, external, fiscal), the US (FRED, free key) and, for any country or aggregate (ARG, China, World, Euro area…), the IMF World Economic Outlook annual table with projections in italics. Each row shows the last value, period, change against the previous and over 12 months, and opens in SERIES when clicked. With other words it searches series in the BCB open-data catalogue (SGS), Ipeadata (~4,000 series), FRED (with a key) and the global sources: World Bank, DBnomics, Eurostat, OECD, BIS, BLS, BEA and EIA (with a key), US Treasury, CFTC and Yahoo Finance — e.g. ECON IPCA serviços, ECON policy rate, ECON gdp growth. The first search downloads the catalogues (up to ~25 s); they are then kept for a week.",
  ],
  async render(v) {
    const q = v.ctx.tails.join(" ");
    const input = el("input", { class: "field wide", value: q,
      placeholder: t("país (BR, US, ARG, China, Mundo…) ou busca (IPCA serviços, produção industrial…)", "country (BR, US, ARG, China, World…) or search (IPCA serviços, industrial production…)") }) as HTMLInputElement;
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") v.retail(input.value.trim().toUpperCase().split(/\s+/).filter(Boolean));
    });
    v.tool.replaceChildren(withBar(v, { title: t("Estatísticas econômicas", "Economic Statistics"), cmds: [["CAL", t("Calendário econômico", "Economic calendar")], ["MACRO", t("Painel macro", "Macro board")], ["CALC", t("Fórmulas", "Formulas")]] },
      seg(PRESETS.map(([tl, pt, en]) => ({ label: t(pt, en), on: q === tl || (!q && tl === "BR"), run: () => v.retail([tl]) }))), gap(), input));
    loading(v, t("BCB SGS / FRED / FMI / Ipeadata", "BCB SGS / FRED / IMF / Ipeadata"));
    try {
      const d = await api(`/api/econ?${qs({ q })}`, { signal: v.signal });
      if (d.kind === "search") return renderSearch(v, d);
      await renderCountry(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

async function renderCountry(v: View, d: any) {
  v.subtitle(d.name);
  const flat: any[] = d.groups.flatMap((g: any) => g.rows.map((r: any) => ({ ...r, group: g.name })));
  const trs: HTMLTableRowElement[] = [];
  const body: HTMLElement[] = [];
  for (const g of d.groups) {
    body.push(el("tr", { class: "gh" }, el("td", { colspan: 10 }, t(g.name[0], g.name[1]))));
    for (const r of g.rows) {
      const tr = el("tr", { class: "go", title: `${r.id}${r.ingested_at ? ` · ${t("ingerido", "ingested")} ${r.ingested_at}` : ""}`, onclick: () => v.run(`SERIES ${r.id}`) },
        el("td", { class: "lbl" }, t(r.label[0], r.label[1])),
        ...(r.error
          ? [el("td", { class: "missing", colspan: 8 }, r.error)]
          : [el("td", { class: "n" }, value(r.last?.value, r.unit)),
             el("td", { class: "muted" }, r.unit),
             el("td", {}, period(r.last?.date, r.freq)),
             el("td", { class: `n ${signClass(r.chg)}` }, delta(r.chg, r.kind, r.unit)),
             el("td", { class: `n ${signClass(r.yoy)}` }, delta(r.yoy, r.kind, r.unit)),
             el("td", {}, sparkline(r.spark, 70, 14)),
             el("td", { class: "muted" }, r.freq),
             el("td", { class: "muted" }, r.stale ? el("span", { class: "badge stale" }, t("desatualizado", "stale")) : r.id.split(":")[0])]));
      trs.push(tr);
      body.push(tr);
    }
  }
  const sections: (HTMLElement | null)[] = [];
  if (d.groups.length) {
    const head = el("tr", {}, el("th", { class: "rn" }, ""), ...[t("Indicador", "Indicator"), t("Último", "Last"), t("Unidade", "Unit"), t("Período", "Period"),
      t("Var.", "Chg"), "12 m", "", "Freq", t("Fonte", "Source")].map((x, i) => el("th", { class: [1, 4, 5].includes(i) ? "n" : "" }, x)));
    const tbl = el("table", { class: "grid mx" }, el("thead", {}, head), el("tbody", {}, ...body));
    numbered(tbl, trs, (i) => v.run(`SERIES ${flat[i].id}`));
    sections.push(tbl);
  }
  const weoBox = el("div", {}, el("div", { class: "sect" }, t("FMI — World Economic Outlook", "IMF — World Economic Outlook")), el("div", { class: "note" }, t("carregando…", "loading…")));
  sections.push(weoBox);
  fill(v.body, ...sections);
  const exportRows = () => flat.map((r) => [t(r.group[0], r.group[1]), r.id, t(r.label[0], r.label[1]), r.unit, r.last?.date, r.last?.value, r.chg, r.yoy, r.source]);
  v.setExport(() => ({ name: `econ_${d.iso3}`, header: ["grupo", "id", "indicador", "unidade", "data", "valor", "var", "var_12m", "fonte"], rows: exportRows() }));
  const stale = flat.some((r) => r.stale);
  if (d.source) v.status({ source: d.source, ingested: d.ingested_at, base: d.name, ...sourceBadge(d.source, d.ingested_at, 60 * 12, stale) });
  try {
    const w = await api(`/api/econ/weo/${d.iso3}`, { signal: v.signal });
    const proj = (y: string) => y >= w.first_projection;
    const head = el("tr", {}, el("th", {}, t("Indicador (anual)", "Indicator (annual)")),
      ...w.years.map((y: string) => el("th", { class: `n ${proj(y) ? "proj" : ""}`, title: proj(y) ? t("projeção do FMI", "IMF projection") : undefined }, proj(y) ? `${y}P` : y)));
    const rows = w.rows.map((r: any) => el("tr", { class: "go", title: `IMF:${r.key}.${d.iso3}`, onclick: () => v.run(`SERIES IMF:${r.key}.${d.iso3} MAX`) },
      el("td", { class: "lbl" }, t(r.label[0], r.label[1])),
      ...w.years.map((y: string) => {
        const x = r.values[y];
        return el("td", { class: `n ${proj(y) ? "proj" : ""} ${x == null ? "missing" : ""}` }, x == null ? "—" : num(x, Math.abs(x) >= 1000 ? 0 : 1));
      })));
    fill(weoBox,
      el("div", { class: "sect" }, `${t("FMI — World Economic Outlook", "IMF — World Economic Outlook")} · ${w.name}`),
      el("table", { class: "grid mx" }, el("thead", {}, head), el("tbody", {}, ...rows)),
      el("div", { class: "note" }, t(`${w.vintage ?? "WEO"}. Anos ≥ ${w.first_projection} (P, em itálico) são projeções do FMI; anos anteriores podem conter estimativas. Clique numa linha para o gráfico.`,
                                     `${w.vintage ?? "WEO"}. Years ≥ ${w.first_projection} (P, italics) are IMF projections; earlier years may contain estimates. Click a row to chart it.`)));
    if (!d.groups.length) {
      v.setExport(() => ({ name: `weo_${d.iso3}`, header: ["indicador", ...w.years], rows: w.rows.map((r: any) => [r.label[0], ...w.years.map((y: string) => r.values[y])]) }));
      v.status({ source: w.source, event: w.modified, ingested: w.ingested_at, base: w.name, ...sourceBadge(w.source, w.ingested_at, 60 * 24 * 8, w.stale) });
    }
  } catch (e) {
    if ((e as any)?.name === "AbortError") return;
    fill(weoBox, el("div", { class: "sect" }, t("FMI — World Economic Outlook", "IMF — World Economic Outlook")),
      el("div", { class: "note" }, `${t("Indisponível", "Unavailable")}: ${(e as Error).message}`));
  }
}

function renderSearch(v: View, d: any) {
  v.subtitle(`"${d.query}"`);
  if (!d.results.length) {
    return emptyState(v, `Nenhuma série para "${d.query}"`, `No series for "${d.query}"`, ["ECON IPCA", "ECON PRODUÇÃO INDUSTRIAL", "ECON BR"]);
  }
  // Frequency and unit right after the name: Ipeadata often has the same name at several frequencies.
  const cols: Col<any>[] = [
    { key: "name", label: t("Série", "Series"), title: (r) => r.id },
    { key: "freq", label: "Freq" },
    { key: "unit", label: t("Unidade", "Unit"), cls: () => "muted" },
    { key: "source", label: t("Fonte", "Source") },
    { key: "updated", label: t("Atualizada", "Updated"), fmt: (x) => (x ? date(x) : "—") },
    { key: "active", label: "", fmt: (x, r) => (r.curated ? t("painel", "panel") : x ? "" : t("inativa", "inactive")), cls: () => "muted" },
    { key: "id", label: "ID", cls: () => "muted" },
  ];
  const errs = Object.entries(d.errors ?? {});
  fill(v.body,
    table(d.results, cols, { numbered: true, onRow: (r) => v.run(`SERIES ${r.id}`), sortable: true }),
    errs.length ? el("div", { class: "note" }, errs.map(([s, e]) => `${s}: ${e}`).join(" · ")) : null,
    d.fred_key ? null : needsKeyCard("fred", "FRED", { run: (c) => v.run(c), why: t("FRED fora da busca: a chave é gratuita.", "FRED is not searched: the key is free.") }),
    d.fixture ? el("div", { class: "note" }, t("Modo FIXTURE: só o painel curado é pesquisado.", "FIXTURE mode: only the curated panel is searched.")) : null);
  v.setExport(() => tableExport(`econ_busca`, d.results, cols));
  v.status({ source: "BCB · Ipeadata · FRED", base: `${d.results.length} ${t("séries", "series")}`, badge: d.fixture ? "fixture" : "fresh", badgeText: d.fixture ? "FIXTURE" : t("busca", "search") });
}

// ------------------------------------------------------------------ CAL
const CAL_RANGES: [tail: string, pt: string, en: string, back: number, ahead: number][] = [
  ["SEMANA", "Semana", "Week", 1, 7], ["2SEM", "2 semanas", "2 weeks", 3, 14], ["MES", "Mês", "Month", 3, 31], ["PASSADO", "Últimos 30 dias", "Last 30 days", 30, 0]];
const CAL_IMP: [tail: string, pt: string, en: string, min: number][] = [["ALTA", "Alta", "High", 3], ["MEDIA", "Média+", "Medium+", 2], ["TODOS", "Todas", "All", 1]];
/** Calendar day of an event in the terminal time zone (events without a published time keep their date). */
const localDay = (e: any) => (e.at ? new Intl.DateTimeFormat("en-CA", { timeZone: settings.tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(e.at)) : e.date);
const localTime = (e: any) => (e.at ? new Intl.DateTimeFormat("pt-BR", { timeZone: settings.tz, hour: "2-digit", minute: "2-digit" }).format(new Date(e.at)) : "—");
const calVal = (x: any) => {
  if (!x || x.value == null) return "—";
  const a = Math.abs(x.value);
  const n = x.unit?.startsWith("Δ") ? signed(x.value, a >= 100 ? 0 : 1) : num(x.value, a >= 1000 ? 0 : 2);
  return `${n}${x.unit?.startsWith("%") ? "%" : x.scale ?? ""}`;
};
const calTip = (x: any, label: string) =>
  (x ? `${label}: ${x.unit ?? ""}${x.scale ? ` ${x.scale}` : ""}${x.period ? ` · ${t("referência", "reference")} ${date(x.period)}` : ""}${x.source ? ` · ${x.source}${x.resp ? ` (${x.resp} resp., ${date(x.date)})` : ""}` : ""}` : undefined);
const openEvent = (v: View, e: any) => (e.cmd ? v.run(e.cmd) : e.url ? window.open(e.url, "_blank", "noopener") : undefined);
/** Countries typed after CAL (worker: globalcal.countries_for): GLOBAL rows from TradingView, ForexFactory as fallback. */
const CAL_COUNTRIES = ["EU", "UK", "JP", "CN", "CA", "AU", "MX", "DE", "FR", "IT", "ES", "NL", "GB", "CH", "SE", "NO", "IN", "KR", "HK",
                       "SG", "NZ", "ZA", "TR", "AR", "CL", "CO"];
const CAL_CHIPS: [code: string, pt: string, en: string][] = [["EU", "Zona do euro", "Euro area"], ["UK", "Reino Unido", "UK"], ["JP", "Japão", "Japan"],
  ["CN", "China", "China"], ["CA", "Canadá", "Canada"], ["AU", "Austrália", "Australia"], ["MX", "México", "Mexico"]];
/** Importance toggles (reference 32): level, pt, en, ring class (red / orange / yellow). */
const CAL_LEVELS: [level: number, pt: string, en: string, cls: string][] = [[3, "Alta", "High", "hi"], [2, "Média", "Med", "md"], [1, "Baixa", "Low", "lo"]];
const isoToday = () => new Date().toISOString().slice(0, 10);
const addDays = (iso: string, n: number) => new Date(Date.parse(iso + "T12:00:00Z") + n * 86400000).toISOString().slice(0, 10);
const mondayOf = (iso: string) => addDays(iso, -((new Date(iso + "T12:00:00Z").getUTCDay() + 6) % 7));
/** [from, to, pager step in days] of the window: the anchor week, or the old ranges (2 weeks, a month, the last 30 days). */
function calWindow(range: string | undefined, base: string): [string, string, number] {
  if (range === "2SEM") return [base, addDays(base, 13), 14];
  if (range === "MES") return [base, addDays(base, 34), 35];
  if (range === "PASSADO") return [addDays(base, -28), addDays(base, 6), 35];
  return [base, addDays(base, 6), 7];
}
/** "2 – 6 November 2026" / "30 Nov – 4 Dec 2026" (the weekdays of the window). */
function rangeLabel(from: string, to: string): string {
  const end = new Date(to + "T12:00:00Z").getUTCDay() === 0 ? addDays(to, -2) : to;   // a Mon–Sun week reads Mon–Fri
  const loc = settings.lang === "en" ? "en-GB" : "pt-BR";
  const m = (iso: string, o: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat(loc, { ...o, timeZone: "UTC" }).format(new Date(iso + "T12:00:00Z"));
  const d1 = Number(from.slice(8)), d2 = Number(end.slice(8));
  if (from.slice(0, 7) === end.slice(0, 7)) return `${d1} – ${d2} ${m(end, { month: "long" })} ${end.slice(0, 4)}`;
  return `${d1} ${m(from, { month: "short" }).replace(".", "")} – ${d2} ${m(end, { month: "short" }).replace(".", "")} ${end.slice(0, 4)}`;
}
/** Short name of the terminal time zone ("GMT-3", "CET"). */
function tzShort(tz: string): string {
  try {
    return new Intl.DateTimeFormat("en-US", { timeZone: tz, timeZoneName: "short" }).formatToParts(new Date()).find((p) => p.type === "timeZoneName")?.value ?? tz;
  } catch { return tz; }
}

register({
  name: "CAL",
  title: ["Calendário econômico", "Economic calendar"],
  aliases: ["WECO", "ECO"],
  usage: "CAL [BR|US|GLOBAL|EU|UK|JP|CN|CA|AU|MX|…] [SEMANA|2SEM|MES|PASSADO] [@AAAA-MM-DD] [ALTA|MEDIA|TODOS] [OFICIAL]",
  examples: ["CAL GLOBAL", "CAL EU SEMANA", "CAL ALTA", "CAL US OFICIAL"],
  help: [
    "Agenda de divulgações e decisões, no fuso do terminal (:tz): Brasil — IBGE (calendário oficial: IPCA, IPCA-15, PIB, PNAD, PIM, PMC, PMS…), Copom (datas do comunicado anual do BCB; decisão a partir de 18h30, ata na terça seguinte às 8h) e Relatório Focus (1º dia útil da semana; horário não divulgado); EUA — BLS/BEA/Census/Fed pelas datas do FRED (chave gratuita) no horário padrão de cada órgão, e decisões do FOMC (14h ET). Anterior e atual vêm das séries SGS/FRED (pelo mês de referência no IBGE); consenso = mediana Focus (IPCA do mês, Selic da reunião) e, onde falta, a projeção do TradingView (calendário não oficial; ForexFactory como conferência e reserva — uso pessoal). As linhas oficiais prevalecem; o TradingView acrescenta as divulgações que as fontes oficiais não listam (ISM, núcleo do CPI…). CAL GLOBAL soma os demais países (zona do euro, Reino Unido, Japão, China…); CAL EU, CAL JP, CAL UK etc. filtram um país; OFICIAL desliga os calendários de mercado. « » mudam de semana (@AAAA-MM-DD = semana daquela data); Calendário mostra um dia por vez, Lista o período todo por dia. A coluna Fonte diz de onde veio cada linha. Clique num evento para o gráfico, a função relacionada ou a página da fonte.",
    "Releases and decisions in the terminal time zone (:tz): Brazil — IBGE (official calendar: IPCA, IPCA-15, GDP, PNAD, industry, retail, services…), Copom (dates from the BCB's yearly Comunicado; decision from 18:30, minutes the following Tuesday at 08:00) and the Focus report (first business day of the week; time not published); US — BLS/BEA/Census/Fed via FRED release dates (free key) at each agency's standard time, and FOMC decisions (14:00 ET). Prior and actual come from the SGS/FRED series (by reference month for IBGE); consensus = Focus median (IPCA of the month, Selic at the meeting) and, where missing, TradingView's forecast (unofficial calendar; ForexFactory as cross-check and fallback — personal use). Official rows prevail; TradingView adds the releases the official sources do not list (ISM, core CPI…). CAL GLOBAL adds every other country (euro area, UK, Japan, China…); CAL EU, CAL JP, CAL UK etc. pick one; OFICIAL turns the market calendars off. « » page through weeks (@YYYY-MM-DD = the week of that date); Calendar shows one day at a time, List the whole period by day. The Source column says where each row came from. Click an event for its chart, related function or source page.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const picked = tails.filter((x) => CAL_COUNTRIES.includes(x));
    const region = picked.length || tails.includes("GLOBAL") ? "GLOBAL" : tails.includes("BR") ? "BR" : tails.includes("US") ? "US" : "ALL";
    const official = tails.includes("OFICIAL") && region !== "GLOBAL";  // GLOBAL is the market calendars
    const countries = picked.length ? [...picked, ...tails.filter((x) => x === "BR" || x === "US")] : [];
    const placeGroup = ["BR", "US", "GLOBAL", ...CAL_COUNTRIES];
    // Window: the week of the anchor (@YYYY-MM-DD tail, default this week) or the longer ranges of the old toolbar.
    const range = CAL_RANGES.find((r) => tails.includes(r[0]));
    const anchorTail = tails.find((x) => /^@\d{4}-\d{2}-\d{2}$/.test(x));
    const base = mondayOf(anchorTail ? anchorTail.slice(1) : isoToday());
    const [from, to, step] = calWindow(range?.[0], base);
    const weekMode = !range || range[0] === "SEMANA";
    const imp0 = CAL_IMP.find((r) => tails.includes(r[0])) ?? CAL_IMP[1];
    const impOn = new Set<number>([1, 2, 3].filter((l) => l >= imp0[3]));
    let view: "calendar" | "list" = weekMode ? load<"calendar" | "list">("pbb.cal.view", "calendar") : "list";
    let day = "";
    const goWeek = (n: number) => swap(v, tails.filter((x) => /^@\d{4}-\d{2}-\d{2}$/.test(x)), [`@${addDays(base, n * step)}`]);

    // ---- row 1: week pager, weekday segments, time zone and the Calendar | List toggle
    const pager = el("span", { class: "cal-pager" },
      el("button", { class: "ibtn", title: t("Período anterior", "Previous period"), onclick: () => goWeek(-1) }, "«"),
      el("span", { class: "cal-range" }, rangeLabel(from, to)),
      el("button", { class: "ibtn", title: t("Próximo período", "Next period"), onclick: () => goWeek(1) }, "»"));
    const daysBox = el("span", { class: "cal-days" });
    const viewBox = el("span", { class: "cal-view" });
    const tz = el("span", { class: "cap cal-tz", title: settings.tz }, tzShort(settings.tz));
    // ---- row 2: countries, impact toggles, search, official-only and SURP
    const sel = new Set<string>(region === "ALL" ? ["BR", "US"] : region === "BR" ? ["BR"] : region === "US" ? ["US"] : countries.length ? countries : ["GLOBAL"]);
    const ctyBtn = el("button", { class: "btn cal-cty", title: t("Países do calendário", "Calendar countries") },
      `${t("Países", "Countries")} (${sel.has("GLOBAL") ? t("todos", "all") : sel.size})`, el("span", { class: "cal-caret" }, "▾"));
    const applyCountries = () => {
      const s = [...sel];
      if (s.includes("GLOBAL")) return swap(v, placeGroup, ["GLOBAL"]);
      if (!s.length || (s.length === 2 && sel.has("BR") && sel.has("US"))) return swap(v, placeGroup, []);
      if (s.length === 1 && (s[0] === "BR" || s[0] === "US")) return swap(v, placeGroup, s);
      swap(v, placeGroup, s.filter((c) => c !== "GLOBAL"));
    };
    const ctyMenu = () => openMenu(ctyBtn, [
      { label: t("Brasil + EUA (padrão)", "Brazil + US (default)"), run: () => swap(v, placeGroup, []) },
      { label: t("Global (todos os países)", "Global (every country)"), run: () => swap(v, placeGroup, ["GLOBAL"]), checked: sel.has("GLOBAL") },
      ...[["BR", "Brasil", "Brazil"], ["US", "EUA", "US"], ...CAL_CHIPS].map(([k, pt, en], i) => ({
        label: `${k} · ${t(pt, en)}`, checked: sel.has(k), head: i === 0 ? t("Países (marque vários)", "Countries (pick several)") : undefined, sep: i === 0,
        run: () => { sel.delete("GLOBAL"); if (sel.has(k)) sel.delete(k); else sel.add(k); ctyMenu(); } })),
      { label: t("Aplicar", "Apply"), sep: true, run: applyCountries },
    ], { plain: true });
    ctyBtn.addEventListener("click", ctyMenu);
    const impBtns = CAL_LEVELS.map(([lvl, pt, en, cls]) => {
      const b = el("button", { class: "btn ghost cal-impt", "aria-pressed": String(impOn.has(lvl)), title: t("Mostrar/ocultar por importância", "Show/hide by importance") },
        el("i", { class: `cal-ring ${cls}` }), t(pt, en));
      b.addEventListener("click", () => { if (impOn.has(lvl)) impOn.delete(lvl); else impOn.add(lvl); b.setAttribute("aria-pressed", String(impOn.has(lvl))); });
      return b;
    });
    const search = el("input", { class: "field cal-q", type: "search", placeholder: t("Buscar divulgações…", "Search releases…"), "aria-label": t("Buscar evento", "Search events") }) as HTMLInputElement;
    const rangeSel = el("select", { class: "field", title: t("Período da lista", "List period"),
        onchange: (e: Event) => { const k = (e.target as HTMLSelectElement).value; swap(v, [...CAL_RANGES.map((x) => x[0]), ...tails.filter((x) => x.startsWith("@"))], k === "SEMANA" ? [] : [k]); } },
      ...CAL_RANGES.map((r) => el("option", { value: r[0], selected: (range?.[0] ?? "SEMANA") === r[0] }, t(r[1], r[2]))));
    v.tool.replaceChildren(withBar(v, { title: t("Calendário econômico", "Economic Calendar"), cmds: [["ECON", t("Estatísticas", "Statistics")], ["SURP", t("Surpresas macro", "Macro surprises")], ["CENB", t("Bancos centrais", "Central banks")]] }, el("div", { class: "toolbar cal-tool" },
      el("div", { class: "cal-row" }, pager, el("span", { class: "tb-sep" }), daysBox, el("span", { class: "tb-spacer" }), tz, viewBox),
      el("div", { class: "cal-row" }, ctyBtn, ...impBtns, search, rangeSel, el("span", { class: "tb-spacer" }),
        ...(region === "GLOBAL" ? [] : [chip(t("Só oficiais", "Official only"), official, () => swap(v, ["OFICIAL"], official ? [] : ["OFICIAL"]),
          t("sem TradingView/ForexFactory: só IBGE, BCB, FRED e Fed", "without TradingView/ForexFactory: IBGE, BCB, FRED and Fed only"))]),
        chip("SURP", false, () => v.run("SURP"), t("surpresas macro: consenso capturado antes da divulgação, histórico e reação dos ativos",
          "macro surprises: consensus captured before the release, history and asset reaction"))))));
    loading(v, region === "GLOBAL" && picked.length && !countries.some((c) => c === "BR" || c === "US") ? "TradingView / ForexFactory"
      : official ? "IBGE / BCB / FRED / Fed" : "IBGE / BCB / FRED / Fed / TradingView / ForexFactory");
    try {
      const d = await api(`/api/calendar?${qs({ from, to, region: region === "ALL" ? undefined : region,
                                                countries: countries.join(",") || undefined, feeds: official ? undefined : "1" })}`, { signal: v.signal });
      const all: any[] = d.events;
      const now = Date.now();
      const today = localDay({ at: new Date().toISOString() });
      const nextId = all.find((e: any) => e.at && new Date(e.at).getTime() >= now)?.id;
      const wd = new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR", { weekday: "long", timeZone: "UTC" });
      const wdShort = new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR", { weekday: "short", timeZone: "UTC" });
      // Day buttons: the window's weekdays, plus a weekend day only when it has releases.
      const withEvents = new Set(all.map(localDay));
      const days = Array.from({ length: Math.round((Date.parse(to) - Date.parse(from)) / 86400000) + 1 }, (_, i) => addDays(from, i))
        .filter((x) => { const w = new Date(x + "T12:00:00Z").getUTCDay(); return (w !== 0 && w !== 6) || withEvents.has(x); });
      day = days.includes(today) ? today : days.find((x) => withEvents.has(x)) ?? days[0];
      const box = el("div", { class: "cal-body" });
      const notes = el("div", {});
      const shown = () => all.filter((e: any) => impOn.has(Math.max(1, Math.min(3, e.importance))));
      const drawDays = () => daysBox.replaceChildren(...(weekMode && view === "calendar"
        ? [seg(days.map((x) => ({ label: `${wdShort.format(new Date(x + "T12:00:00Z")).replace(".", "")} ${Number(x.slice(8))}`, on: x === day,
            title: date(x), run: () => { day = x; drawDays(); draw2(); } })))] : []));
      const drawView = () => viewBox.replaceChildren(seg([
        { label: t("Calendário", "Calendar"), on: view === "calendar", run: () => { if (!weekMode) return; view = "calendar"; save("pbb.cal.view", view); drawDays(); drawView(); draw2(); },
          title: weekMode ? t("Um dia por vez", "One day at a time") : t("Só na visão semanal", "Week view only") },
        { label: t("Lista", "List"), on: view === "list", run: () => { view = "list"; if (weekMode) save("pbb.cal.view", view); drawDays(); drawView(); draw2(); },
          title: t("O período todo, agrupado por dia", "The whole period, grouped by day") }], "cal-vseg"));
      const draw2 = () => {
        const q = search.value.trim().toLowerCase();
        const evs = shown().filter((e: any) => (view === "list" || localDay(e) === day)
          && (!q || `${e.title[0]} ${e.title[1]} ${e.country} ${e.source ?? ""}`.toLowerCase().includes(q)));
        const head = el("tr", {}, el("th", { class: "rn" }, ""), ...[t("Hora", "Time"), t("País", "Country"), t("Divulgação", "Release"), t("Período", "Period"),
          t("Atual", "Actual"), t("Consenso", "Consensus"), t("Anterior", "Previous"), t("Fonte", "Source")].map((x, i) => el("th", { class: i >= 4 && i <= 6 ? "n" : "" }, x)));
        const body: HTMLElement[] = [];
        const trs: HTMLTableRowElement[] = [];
        const perDay = new Map<string, number>();
        for (const e of evs) perDay.set(localDay(e), (perDay.get(localDay(e)) ?? 0) + 1);
        let lastDay = "";
        for (const e of evs) {
          const dd = localDay(e);
          if (view === "list" && dd !== lastDay) {
            lastDay = dd;
            const n = perDay.get(dd) ?? 0;
            body.push(el("tr", { class: `gh ${dd === today ? "cal-today" : ""}` }, el("td", { colspan: 9 },
              `${wd.format(new Date(dd + "T12:00:00Z"))}, ${date(dd)}${dd === today ? ` — ${t("hoje", "today")}` : ""}`,
              el("span", { class: "cal-n" }, `${n} ${n === 1 ? t("evento", "release") : t("eventos", "releases")}`))));
          }
          const atMs = e.at ? new Date(e.at).getTime() : null;
          const past = atMs != null ? atMs < now : dd < today;
          const live = atMs != null && atMs <= now && now - atMs < 60 * 60 * 1000;   // released within the last hour
          const surprise = e.actual && e.consensus ? e.actual.value - e.consensus.value : null;
          const lvl = Math.max(1, Math.min(3, e.importance));
          const tr = el("tr", { class: `${e.cmd || e.url ? "go" : ""} ${past && !live ? "past" : ""} ${e.id === nextId ? "next" : ""}`,
                                title: [e.detail, e.cmd ?? e.url].filter(Boolean).join(" · "), onclick: () => openEvent(v, e) },
            el("td", { class: `cal-t ${live ? "live" : ""}`, title: live ? t("divulgado há menos de 1 hora", "released within the last hour")
                : e.time_known ? undefined : t("horário não divulgado pela fonte", "time not published by the source") },
              el("span", {}, `${e.id === nextId ? "▶ " : ""}${localTime(e)}`)),
            el("td", { class: "cal-c" }, flagged(e.country)),
            el("td", { class: "cal-r", title: `${t("importância", "importance")} ${e.importance}/3` }, el("i", { class: `cal-ring ${CAL_LEVELS[3 - lvl][3]}` }), t(e.title[0], e.title[1])),
            el("td", { class: "muted" }, e.ref ?? ""),
            el("td", { class: `n cal-a ${signClass(surprise)}`, title: calTip(e.actual, t("atual", "actual")) }, calVal(e.actual)),
            el("td", { class: "n", title: [calTip(e.consensus, t("consenso", "consensus")), e.xcheck ? `ForexFactory: ${calVal(e.xcheck)}` : null].filter(Boolean).join(" · ") || undefined },
              calVal(e.consensus)),
            el("td", { class: "n cal-p", title: calTip(e.prior, t("anterior", "prior")) }, calVal(e.prior)),
            el("td", { class: "muted" }, e.source));
          trs.push(tr);
          body.push(tr);
        }
        const tbl = el("table", { class: "grid lined mx cal" }, el("thead", {}, head), el("tbody", {}, ...body));
        numbered(tbl, trs, (i) => openEvent(v, evs[i]));
        fill(box, evs.length ? tbl : el("div", { class: "empty" }, view === "calendar"
          ? t(`Nenhum evento em ${date(day)}`, `No events on ${date(day)}`) : t("Nenhum evento no período", "No events in this period")));
        // List: open on today (its day row right under the sticky header; earlier days one scroll up).
        const todayRow = tbl.querySelector<HTMLElement>("tr.cal-today");
        if (view === "list" && todayRow) requestAnimationFrame(() => { v.body.scrollTop = tbl.offsetTop + todayRow.offsetTop - head.offsetHeight; });
      };
      impBtns.forEach((b) => b.addEventListener("click", draw2));
      search.addEventListener("input", draw2);
      drawDays();
      drawView();
      const errs = Object.entries(d.sources as Record<string, any>).filter(([, s]) => s.error);
      fill(notes,
        errs.length ? el("div", { class: "note" }, errs.map(([n, s]) => `${n}: ${s.error}`).join(" · ")) : null,
        el("div", { class: "note" }, official
          ? t(`Horários no fuso ${settings.tz}. ◉ importância (vermelho alta, laranja média, amarelo baixa). Anterior/atual: séries SGS/FRED; consenso: mediana Focus. Cor do "atual" = acima/abaixo do consenso.`,
              `Times in ${settings.tz}. ◉ importance (red high, orange medium, yellow low). Prior/actual: SGS/FRED series; consensus: Focus median. "Actual" colour = above/below consensus.`)
          : t(`Horários no fuso ${settings.tz}. ◉ importância (vermelho alta, laranja média, amarelo baixa). Linhas oficiais: séries SGS/FRED e mediana Focus; "+ TradingView" = consenso (ou valor) completado pelo calendário do TradingView. Demais linhas: TradingView, conferido com o ForexFactory (passe o mouse no consenso). Calendários de mercado não oficiais — uso pessoal. Cor do "atual" = acima/abaixo do consenso.`,
              `Times in ${settings.tz}. ◉ importance (red high, orange medium, yellow low). Official rows: SGS/FRED series and Focus median; "+ TradingView" = consensus (or value) filled from TradingView's calendar. Other rows: TradingView, cross-checked with ForexFactory (hover the consensus). Unofficial market calendars — personal use. "Actual" colour = above/below consensus.`)));
      fill(v.body, box, notes);
      draw2();
      v.setExport(() => ({ name: `calendario_${d.from}_${d.to}`, header: ["data_hora_utc", "data", "pais", "evento", "ref", "importancia", "anterior", "consenso", "atual", "unidade", "fonte"],
        rows: shown().map((e: any) => [e.at, e.date, e.country, e.title[0], e.ref, e.importance, e.prior?.value, e.consensus?.value, e.actual?.value,
                                       (e.actual ?? e.prior ?? e.consensus)?.unit, e.source]) }));
      const srcs = Object.values(d.sources as Record<string, any>);
      const first = srcs.map((s) => s.ingested_at).filter(Boolean).sort()[0];
      v.status({ source: Object.keys(d.sources).join(" · "), ingested: first, base: `${shown().length} ${t("eventos", "events")} · ${settings.tz}`,
                 ...(d.fixture ? { badge: "fixture" as const, badgeText: "FIXTURE" } : sourceBadge("", first, 60 * 24, srcs.some((s) => s.stale))) });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ CURVE / YIELDS
interface CurveLine { label: string; color: string; dash?: string; width?: number; dots?: boolean; points: [number, number][] }
const UST_FRED: Record<string, string> = { "1 Mo": "DGS1MO", "3 Mo": "DGS3MO", "6 Mo": "DGS6MO", "1 Yr": "DGS1", "2 Yr": "DGS2", "3 Yr": "DGS3",
                                           "5 Yr": "DGS5", "7 Yr": "DGS7", "10 Yr": "DGS10", "20 Yr": "DGS20", "30 Yr": "DGS30" };
const bp = (x: number | null | undefined) => (x == null ? "—" : signed(Math.round(x * 10) / 10, Math.abs(x) >= 10 ? 0 : 1));
const pctOrDash = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${num(x, d)}%`);

/** Yield curves on a square-root maturity axis (spreads the short end), one polyline per line. */
function curveChart(lines: CurveLine[], w = 760, h = 250): SVGSVGElement {
  const { s: svg, add } = svgBox(w, h, { cls: "mk-svg", fixed: true });
  const pts = lines.flatMap((l) => l.points);
  if (!pts.length) return svg;
  const maxX = Math.max(...pts.map((p) => p[0]));
  const ys = pts.map((p) => p[1]);
  const step = Math.max(...ys) - Math.min(...ys) > 4 ? 1 : 0.25;
  const lo = Math.floor(Math.min(...ys) / step) * step - step / 2, hi = Math.ceil(Math.max(...ys) / step) * step + step / 2;
  const L = 44, R = 10, T = 8, B = 24;
  const X = (x: number) => L + Math.sqrt(Math.max(0, x) / maxX) * (w - L - R);
  const Y = (y: number) => T + ((hi - y) / (hi - lo || 1)) * (h - T - B);
  for (let y = Math.ceil(lo / step) * step; y <= hi; y += step) {
    add("line", { x1: L, x2: w - R, y1: Y(y), y2: Y(y), stroke: "var(--chart-grid)" });
    add("text", { x: L - 4, y: Y(y) + 3, fill: "var(--chart-axis)", "font-size": 10, "text-anchor": "end" }, num(y, step < 1 ? 2 : 0));
  }
  for (const tk of [0.25, 1, 2, 3, 5, 7, 10, 15, 20, 30, 40].filter((x) => x <= maxX * 1.001)) {
    add("line", { x1: X(tk), x2: X(tk), y1: T, y2: h - B, stroke: "var(--chart-grid)", "stroke-opacity": 0.6 });
    add("text", { x: X(tk), y: h - B + 14, fill: "var(--chart-axis)", "font-size": 10, "text-anchor": "middle" }, tk < 1 ? `${tk * 12}M` : `${tk}A`);
  }
  for (const l of lines) {
    const p = l.points.filter((q) => q[1] != null).sort((a, b) => a[0] - b[0]);
    if (!p.length) continue;
    add("polyline", { points: p.map((q) => `${X(q[0])},${Y(q[1])}`).join(" "), fill: "none", stroke: l.color, "stroke-width": l.width ?? 1.5,
                      ...(l.dash ? { "stroke-dasharray": l.dash } : {}) });
    if (l.dots) p.forEach((q) => add("circle", { cx: X(q[0]), cy: Y(q[1]), r: 2.4, fill: l.color }));
  }
  return svg;
}

const legend = (lines: CurveLine[]) => el("div", { class: "mk-legend" },
  ...lines.map((l) => el("span", {}, swatch(l.color, l.dash ? "dashed" : "solid"), l.label)));

register({
  name: "CURVE",
  title: ["Curvas de juros", "Yield curves"],
  aliases: ["GC", "YCRV", "IYC"],
  usage: "CURVE [BR|US|EU [ALL]]",
  help: [
    "Curvas de juros por data. BR: curva pré dos futuros DI1 (ajuste B3, Δ em bp contra o pregão anterior e forwards), taxas de compra do Tesouro Direto — prefixados (LTN/NTN-F, com spread sobre o DI1 no mesmo prazo) e IPCA+ (NTN-B/NTN-B Principal) — e a inflação implícita em cada vencimento de NTN-B contra o DI1 (interpolação flat-forward DU/252; vencimentos além do último DI1 ficam sem inflação implícita). US: Treasury par, nominal e real (TIPS), com breakeven e variações de 1 dia, 1 semana, 1 mês e 1 ano. EU: curva spot do BCE para governos AAA (ALL = todos os governos da zona do euro). YIELDS compara 2 e 10 anos entre países.",
    "Yield curves by date. BR: DI1 futures pré curve (B3 settlement, Δ bp vs the previous session and forwards), Tesouro Direto buy rates — prefixed (LTN/NTN-F, with the spread over DI1 at the same maturity) and IPCA+ (NTN-B / NTN-B Principal) — and implied inflation at each NTN-B maturity against DI1 (flat-forward DU/252; maturities beyond the last DI1 contract get none). US: Treasury par curves, nominal and real (TIPS), with breakevens and 1-day, 1-week, 1-month and 1-year changes. EU: ECB spot curve of AAA governments (ALL = every euro-area government). YIELDS compares 2- and 10-year yields across countries.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const region = tails.includes("US") ? "US" : tails.includes("EU") ? "EU" : "BR";
    const all = tails.includes("ALL");
    const regions: [string, string, string][] = [["BR", "Brasil", "Brazil"], ["US", "EUA", "US"], ["EU", "Zona do euro", "Euro area"]];
    v.tool.replaceChildren(withBar(v, { title: t("Curvas de juros", "Yield Curves"), cmds: [["YIELDS", t("2 e 10 anos por país", "2- and 10-year by country")], ["WIRP", t("Juros implícitos", "Implied rates")], ["SWAP", "Swaps"], ["BOND", t("Títulos", "Bonds")]] },
      seg(regions.map(([k, pt, en]) => ({ label: t(pt, en), on: region === k, run: () => v.retail([k]) }))),
      ...(region === "EU" ? [gap(), seg([{ label: "AAA", on: !all, run: () => v.retail(["EU"]) }, { label: t("Todos os governos", "All governments"), on: all, run: () => v.retail(["EU", "ALL"]) }])] : []),
      gap(), chip("YIELDS", false, () => v.run("YIELDS"), t("2 e 10 anos por país", "2- and 10-year by country"))));
    loading(v, region === "BR" ? "brapi Pro (DI1, Tesouro Direto)" : region === "US" ? "US Treasury" : "ECB");
    try {
      const d = await api(`/api/curve/${region}${region === "EU" && all ? "?issuers=C" : ""}`, { signal: v.signal });
      if (region === "BR") return renderCurveBR(v, d);
      const today = `${t("hoje", "today")} ${date(d.date)}`;
      const lines: CurveLine[] = [
        { label: `1A (${date(d.compare["1Y"])})`, color: "var(--text-faint)", dash: "2 3", points: d.tenors.filter((x: any) => x["1Y"] != null).map((x: any) => [x.years, x["1Y"]]) },
        { label: `1M (${date(d.compare["1M"])})`, color: "var(--text-muted)", dash: "5 3", points: d.tenors.filter((x: any) => x["1M"] != null).map((x: any) => [x.years, x["1M"]]) },
        { label: today, color: "var(--chart-line)", width: 2, dots: true, points: d.tenors.filter((x: any) => x.now != null).map((x: any) => [x.years, x.now]) },
      ];
      if (region === "US") {
        lines.push({ label: t("real (TIPS)", "real (TIPS)"), color: "var(--series-1)", dots: true, points: d.tenors.filter((x: any) => x.real != null).map((x: any) => [x.years, x.real]) },
                   { label: "breakeven", color: "var(--series-3)", dash: "4 3", points: d.tenors.filter((x: any) => x.bei != null).map((x: any) => [x.years, x.bei]) });
      }
      const cols: Col<any>[] = [
        { key: "tenor", label: t("Prazo", "Tenor") },
        { key: "now", label: today, num: true, fmt: (x) => pctOrDash(x, 3) },
        ...(["1D", "1W", "1M", "1Y"] as const).map((k): Col<any> => ({ key: `d${k}`, label: `Δ ${k} (bp)`, num: true, fmt: bp, heat: true,
          headTitle: d.compare[k] ? `${t("contra", "vs")} ${date(d.compare[k])}` : undefined })),
        ...(region === "US" ? [{ key: "real", label: t("Real", "Real"), num: true, fmt: (x: any) => pctOrDash(x) } as Col<any>,
                               { key: "bei", label: "Breakeven", num: true, fmt: (x: any) => pctOrDash(x) } as Col<any>] : []),
      ];
      fill(v.body,
        el("div", { class: "mk-info" }, d.note ? el("span", { class: "covchip" }, d.note) : null, el("span", { class: "covchip" }, `${d.source} · ${date(d.date)}`)),
        curveChart(lines), legend(lines),
        table(d.tenors, cols, { numbered: true, onRow: (r) => region === "US" && UST_FRED[r.tenor] ? v.run(`SERIES FRED:${UST_FRED[r.tenor]} 5Y`) : undefined }));
      v.setExport(() => tableExport(`curva_${region}_${d.date}`, d.tenors, cols));
      v.status({ source: d.source, event: d.date, ingested: d.ingested_at, base: t("% a.a.; Δ em pontos-base", "% p.a.; Δ in basis points"),
                 ...(d.fixture ? { badge: "fixture" as const, badgeText: "FIXTURE" } : sourceBadge(d.source, d.ingested_at, 60 * 24, d.stale)) });
    } catch (e) {
      showError(v, e);
    }
  },
});

function renderCurveBR(v: View, d: any) {
  const pre = d.titles.filter((x: any) => x.kind === "LTN" || x.kind === "NTN-F");
  const real = d.titles.filter((x: any) => x.kind === "NTN-B" || x.kind === "NTN-B-P");
  const lines: CurveLine[] = [
    { label: t("DI1 (pré, B3)", "DI1 (B3 futures)"), color: "var(--chart-line)", width: 2, points: d.di.map((x: any) => [x.years, x.rate]) },
    { label: t("Tesouro prefixado (compra)", "Tesouro prefixed (buy)"), color: "var(--series-2)", dots: true, points: pre.map((x: any) => [x.years, x.rate]) },
    { label: t("Tesouro IPCA+ (real)", "Tesouro IPCA+ (real)"), color: "var(--series-1)", dots: true, points: real.map((x: any) => [x.years, x.rate]) },
    { label: t("inflação implícita", "implied inflation"), color: "var(--series-3)", dash: "4 3", dots: true, points: real.filter((x: any) => x.bei != null).map((x: any) => [x.years, x.bei]) },
  ];
  const diCols: Col<any>[] = [
    { key: "symbol", label: t("Contrato", "Contract") },
    { key: "expiry", label: t("Vencimento", "Expiry"), fmt: date },
    { key: "du", label: "DU", num: true },
    { key: "rate", label: t("Taxa", "Rate"), num: true, fmt: (x) => pctOrDash(x, 3) },
    { key: "chg_bp", label: "Δ bp", num: true, fmt: bp, heat: true, headTitle: t("contra o pregão imediatamente anterior (em branco sem esse ajuste)", "vs the session right before (blank without that settlement)") },
    { key: "forward", label: "Forward", num: true, fmt: (x) => pctOrDash(x, 3), headTitle: t("taxa a termo desde o vértice anterior", "forward from the previous vertex") },
  ];
  const tdCols: Col<any>[] = [
    { key: "name", label: t("Título", "Title"), fmt: (x, r) => `${x} ${r.maturity.slice(0, 4)}` },
    { key: "kind", label: t("Tipo", "Type"), cls: () => "muted" },
    { key: "maturity", label: t("Vencimento", "Maturity"), fmt: date },
    { key: "du", label: "DU", num: true },
    { key: "rate", label: t("Taxa compra", "Buy rate"), num: true, fmt: (x) => pctOrDash(x) },
    { key: "di", label: t("DI1 no prazo", "DI1 at maturity"), num: true, fmt: (x, r) => (r.beyond_di ? t("além do DI1", "beyond DI1") : pctOrDash(x)) },
    { key: "spread_bp", label: t("Spread vs DI (bp)", "Spread vs DI (bp)"), num: true, fmt: bp },
    { key: "bei", label: t("Inflação implícita", "Implied inflation"), num: true, fmt: (x) => pctOrDash(x),
      headTitle: t("(1+DI1)/(1+real) − 1 no mesmo DU", "(1+DI1)/(1+real) − 1 at the same business-day count") },
  ];
  const s = d.sources;
  fill(v.body,
    el("div", { class: "mk-info" },
      el("span", { class: "covchip" }, `DI1 ${date(d.date)} · ${s.DI1.source}`),
      el("span", { class: "covchip" }, `Tesouro Direto ${date(d.td_date)} · ${s["Tesouro Direto"].source ?? ""}`)),
    el("div", { class: "cba-top" },
      el("div", { class: "cba-curve" }, curveChart(lines), legend(lines)),
      curveAnalytics(v)),
    el("div", { class: "cols" },
      el("div", {}, el("div", { class: "sect" }, t("Futuros DI1 — curva pré", "DI1 futures — pré curve")),
        table(d.di, diCols, { numbered: true, onRow: (r) => v.run(`FUT DI1 ${r.symbol}`) })),
      el("div", {}, el("div", { class: "sect" }, t("Tesouro Direto — prefixados e IPCA+", "Tesouro Direto — prefixed and IPCA+")),
        table(d.titles, tdCols, { onRow: () => v.run("TD") }))),
    s["Tesouro Direto"].error ? el("div", { class: "note" }, `Tesouro Direto: ${s["Tesouro Direto"].error}`) : null,
    d.chg_note ? el("div", { class: "note" }, t(d.chg_note.pt, d.chg_note.en)) : null,
    el("div", { class: "note" }, t("Taxas de compra do Tesouro Direto (não são as taxas indicativas da ANBIMA). Inflação implícita contra o DI1 interpolado (flat-forward) no mesmo número de dias úteis.",
                                   "Tesouro Direto buy rates (not ANBIMA indicative rates). Implied inflation against DI1 interpolated (flat-forward) at the same business-day count.")));
  v.setExport(() => tableExport(`curva_BR_${d.date}`, d.titles, tdCols));
  const ing = [s.DI1.ingested_at, s["Tesouro Direto"].ingested_at].filter(Boolean).sort()[0];
  v.status({ source: `${s.DI1.source} · ${s["Tesouro Direto"].source ?? "Tesouro Direto"}`, event: d.date, ingested: ing, base: "% a.a. (DU/252)",
             ...(d.fixture ? { badge: "fixture" as const, badgeText: "FIXTURE" } : sourceBadge("", ing, 60 * 24, s.DI1.stale || s["Tesouro Direto"].stale)) });
}

// ------------------------------------------------------------------ CURVE BR · ANALYTICS (Regime / Risco / PU / Modelo)
// Worker: curveanalytics.py (/api/curve/br/analytics). Rules (thresholds, interpolation, NS grid) come with the data.
type CbaTab = "regime" | "risk" | "pu" | "model";
const CBA_TABS: [CbaTab, string, string][] = [["regime", "Regime", "Regime"], ["risk", "Risco", "Risk"], ["pu", "PU", "PU"], ["model", "Modelo", "Model"]];
const pctTag = (p: number | null | undefined) => (p == null ? "" : ` · p${Math.round(p)}`);

/** The ANALYTICS card next to the DI curve; fills itself when /api/curve/br/analytics answers. */
function curveAnalytics(v: View): HTMLElement {
  const body = el("div", { class: "cba-body" }, el("div", { class: "muted", style: { padding: "8px" } }, t("Carregando análise da curva…", "Loading curve analytics…")));
  const card = el("div", { class: "cba" }, el("div", { class: "cba-title" }, "ANALYTICS"), body);
  const go = async (refresh: boolean) => {
    try {
      const d = await api(`/api/curve/br/analytics${refresh ? "?refresh=1" : ""}`, { signal: v.signal });
      renderAnalytics(v, card, body, d, go);
    } catch (e: any) {
      if (v.signal.aborted) return;
      fill(body, el("div", { class: "note" }, `${t("Análise indisponível", "Analytics unavailable")}: ${e?.message ?? e}`));
    }
  };
  void go(false);
  return card;
}

function renderAnalytics(v: View, card: HTMLElement, body: HTMLElement, d: any, reload: (refresh: boolean) => Promise<void>) {
  let tab = load<CbaTab>("pbb.curvebr.tab", "regime");
  const panes: Record<CbaTab, HTMLElement> = {
    regime: cbaRegime(v, d, reload), risk: cbaRisk(d), pu: cbaPu(v, d), model: cbaModel(d),
  };
  const bar = el("div", { class: "seg sm cba-tabs", role: "tablist" });
  const show = (k: CbaTab) => {
    tab = k;
    save("pbb.curvebr.tab", k);
    for (const [key, pane] of Object.entries(panes)) pane.hidden = key !== k;
    bar.querySelectorAll("button").forEach((b) => { b.classList.toggle("on", b.dataset.tab === k); b.setAttribute("aria-selected", String(b.dataset.tab === k)); });
  };
  bar.append(...CBA_TABS.map(([k, pt, en]) => el("button", { class: "cba-tab", role: "tab", "data-tab": k, onclick: () => show(k) }, t(pt, en))));
  card.querySelector(".cba-tabs")?.remove();
  card.insertBefore(bar, body);
  fill(body, ...Object.values(panes));
  show(tab in panes ? tab : "regime");
}

function cbaRegime(v: View, d: any, reload: (refresh: boolean) => Promise<void>): HTMLElement {
  const r = d.regime;
  const pane = el("div", { class: "cba-pane" });
  const bf = d.backfill;
  const fillBtn = bf.pending > 0
    ? el("button", { class: "btn sm", title: t(`Busca até ${bf.per_call} históricos de contratos DI1 (brapi Pro) para estender o histórico local`, `Fetches up to ${bf.per_call} DI1 contract histories (brapi Pro) to extend the local history`),
        onclick: (e: Event) => { (e.target as HTMLButtonElement).disabled = true; (e.target as HTMLButtonElement).textContent = t("Buscando…", "Fetching…"); void reload(true); } },
        t(`Completar histórico (${bf.pending} contratos)`, `Complete history (${bf.pending} contracts)`))
    : null;
  if (!r.now) {
    pane.append(el("div", { class: "note" }, t("Sem histórico de ajustes DI1 guardado para montar os vértices.", "No stored DI1 settlements to build the vertices.")), fillBtn ?? "");
    return pane;
  }
  const n = r.now;
  const lbl = r.label;
  const slopePct = n.pct.slope;
  pane.append(
    el("div", { class: "cba-sub" }, t("REGIME DA CURVA", "CURVE REGIME"), el("span", { class: "muted" }, ` · ${date(n.date)}`)),
    el("div", { class: "cba-regime" },
      el("span", { class: `cba-big cba-${lbl?.code ?? "na"}` }, lbl ? t(lbl.pt, lbl.en) : "—"),
      lbl?.shape ? el("span", { class: "cba-shape" }, t(lbl.shape.pt, lbl.shape.en)) : null),
    el("div", { class: "cba-pbar", title: t("Percentil da inclinação 5A − 1A no histórico guardado", "Percentile of the 5Y − 1Y slope in the stored history") },
      el("span", { class: "muted" }, t("Inclinação · percentil", "Slope · percentile")),
      el("div", { class: "cba-track" }, el("div", { class: "cba-fill", style: { width: `${slopePct ?? 0}%` } })),
      el("span", {}, slopePct == null ? "—" : `${Math.round(slopePct)}%`)),
    el("div", { class: "cba-kv" },
      ...([
        [t("Nível (1A·2A·5A)", "Level (1Y·2Y·5Y)"), n.level == null ? "—" : `${num(n.level, 2)}%`, n.pct.level],
        [t("Inclinação 5A−1A", "Slope 5Y−1Y"), n.slope == null ? "—" : `${bp(n.slope)} bp`, n.pct.slope],
        [t("Inclinação 10A−1A", "Slope 10Y−1Y"), n.slope10 == null ? "—" : `${bp(n.slope10)} bp`, null],
        [t("Barriga 2·2A−1A−5A", "Belly 2·2Y−1Y−5Y"), n.curvature == null ? "—" : `${bp(n.curvature)} bp`, n.pct.curvature],
      ] as [string, string, number | null][]).map(([k, val, p]) => el("div", {}, el("span", { class: "muted" }, k), el("b", {}, val), el("span", { class: "muted" }, pctTag(p))))),
    el("div", { class: "cba-sub" }, t("MOVIMENTO", "MOVE")),
    ...(["1D", "1S"] as const).map((k) => {
      const m = r.moves[k];
      const name = k === "1D" ? t("Último pregão", "Last session") : t("Última semana", "Last week");
      if (!m?.vs) {
        return el("div", { class: "cba-move" }, el("b", {}, name), el("span", { class: "muted" },
          k === "1D" ? t(` sem o ajuste de ${date(m?.target)} (pregão imediatamente anterior)`, ` no settlement for ${date(m?.target)} (the session right before)`)
                     : t(` sem curva guardada até ${date(m?.target)}`, ` no stored curve up to ${date(m?.target)}`)));
      }
      const c = m.class;
      return el("div", { class: "cba-move", title: t(m.rule.pt, m.rule.en) },
        el("b", {}, name), el("span", { class: "muted" }, ` ${t("vs", "vs")} ${date(m.vs)}: `),
        el("span", { class: "cba-movelbl" }, c ? t(c.pt, c.en) : "—"),
        c?.belly ? el("span", { class: "cba-belly" }, ` · ${t(c.belly.pt, c.belly.en)}`) : null,
        el("div", { class: "cba-deltas" }, ...d.vertices.map((vx: any, i: number) =>
          el("span", {}, el("span", { class: "muted" }, vx.label), " ", el("span", { class: signClass(m.d[i]) }, bp(m.d[i]))))));
    }),
    el("div", { class: "cba-sub" }, t("HISTÓRICO", "HISTORY"),
      el("span", { class: "muted" }, ` · ${date(n.range.from)} – ${date(n.range.to)} (${n.range.n} ${t("pregões", "sessions")})`)),
  );
  const box = el("div", { class: "cba-chart" });
  const lg = (c: string, txt: string) => el("span", {}, el("i", { style: { borderTopColor: `var(${c})` } }), txt);
  const colors = { level: "--chart-line", slope: "--series-2", curv: "--series-4" };
  pane.append(el("div", { class: "cba-legend" }, lg(colors.slope, t("inclinação 5A−1A (bp, dir.)", "slope 5Y−1Y (bp, right)")),
    lg(colors.curv, t("barriga (bp, dir.)", "belly (bp, right)")), lg(colors.level, t("nível (%, esq.)", "level (%, left)"))), box,
    el("div", { class: "note" }, t(r.rule.pt, r.rule.en)), el("div", { class: "note" }, t(d.history_note.pt, d.history_note.en)), fillBtn ?? "",
    d.backfill.last?.errors?.length ? el("div", { class: "note" }, d.backfill.last.errors.slice(0, 3).join("; ")) : "");
  requestAnimationFrame(() => {
    if (v.signal.aborted) return;
    const chart = makeChart(v, box);
    chart.applyOptions({ leftPriceScale: { visible: true, borderColor: tok("--border") } });
    const series = (key: string, color: string, scale: string, width = 1.5) => {
      const s = chart.addSeries(LineSeries, { color: tok(color), lineWidth: width as any, priceScaleId: scale, priceLineVisible: false, lastValueVisible: true });
      s.setData(r.history.filter((h: any) => h[key] != null).map((h: any) => ({ time: h.date as Time, value: h[key] })));
      return s;
    };
    const slope = series("slope", colors.slope, "right", 2);
    const zero = slope.createPriceLine({ price: 0, color: tok("--border-strong"), lineWidth: 1, lineStyle: 2, axisLabelVisible: false });
    themeChart(v, chart, [[slope, colors.slope], [zero, "--border-strong"], [series("curvature", colors.curv, "right"), colors.curv],
      [series("level", colors.level, "left", 1), colors.level]]);
    chart.timeScale().fitContent();
  });
  return pane;
}

const POS_KEY = "pbb.curvebr.positions";

function cbaRisk(d: any): HTMLElement {
  const pane = el("div", { class: "cba-pane" });
  let notional = load<number>("pbb.curvebr.notional", 1_000_000);
  const pos = load<Record<string, number>>(POS_KEY, {});
  const nIn = el("input", { class: "field sm num cba-in", type: "number", min: "0", step: "100000", value: String(notional),
    title: t("Valor presente (R$) aplicado em cada vértice / contrato", "Present value (BRL) placed at each vertex / contract") }) as HTMLInputElement;
  const krBody = el("tbody");
  const ctBody = el("tbody");
  const total = el("b");
  const qtyInputs: [any, HTMLInputElement, HTMLElement][] = [];
  const update = () => {
    notional = Math.max(0, Number(nIn.value) || 0);
    save("pbb.curvebr.notional", notional);
    const kr = new Array(d.key_rates.length).fill(0);
    let tot = 0;
    for (const [c, inp, cell] of qtyInputs) {
      const q = Number(inp.value) || 0;
      if (q) pos[c.symbol] = q; else delete pos[c.symbol];
      const pnl = -q * c.dv01;           // P&L of +1 bp: long PU loses when the rate rises
      cell.textContent = q ? num(pnl, 2) : "—";
      cell.className = `n ${signClass(pnl)}`;
      tot += pnl;
      for (const [i, w] of c.key_weights) kr[i] += pnl * w;
    }
    save(POS_KEY, pos);
    total.textContent = `${num(tot, 2)}`;
    total.className = signClass(tot);
    krBody.replaceChildren(...d.key_rates.map((k: any, i: number) => el("tr", {},
      el("td", {}, k.label), el("td", { class: "n" }, String(k.du)), el("td", { class: "n" }, pctOrDash(k.rate, 3)),
      el("td", { class: "n" }, k.mod_duration == null ? "—" : num(k.mod_duration, 3)),
      el("td", { class: "n" }, k.dv01_1mm == null ? "—" : num(k.dv01_1mm * notional / 1e6, 2)),
      el("td", { class: `n ${signClass(kr[i])}` }, kr[i] ? num(kr[i], 2) : "—"))));
    ctBody.querySelectorAll<HTMLElement>("[data-n]").forEach((td) => {
      const c = d.contracts[Number(td.dataset.n)];
      td.textContent = num(notional / c.pu, 2);
    });
  };
  ctBody.append(...d.contracts.map((c: any, i: number) => {
    const inp = el("input", { class: "field sm num cba-qty", type: "number", step: "1", value: pos[c.symbol] ? String(pos[c.symbol]) : "", placeholder: "0", oninput: update }) as HTMLInputElement;
    const cell = el("td", { class: "n" }, "—");
    qtyInputs.push([c, inp, cell]);
    return el("tr", {}, el("td", {}, c.symbol), el("td", { class: "n" }, String(c.du)), el("td", { class: "n" }, pctOrDash(c.rate, 3)),
      el("td", { class: "n" }, num(c.pu, 2)), el("td", { class: "n" }, num(c.dv01, 2)), el("td", { class: "n", "data-n": String(i) }, ""),
      el("td", { class: "n" }, inp), cell);
  }));
  nIn.addEventListener("input", update);
  const th = (txt: string, title?: string, n = true) => el("th", { class: n ? "n" : "", title }, txt);
  pane.append(
    el("div", { class: "cba-sub" }, t("DV01 POR VÉRTICE (KEY RATES)", "KEY-RATE DV01"),
      el("label", { class: "cba-nlabel" }, t("Valor presente R$ ", "Present value BRL "), nIn)),
    el("table", { class: "grid cba-grid" }, el("thead", {}, el("tr", {}, th(t("Vértice", "Vertex"), undefined, false), th("DU"), th(t("Taxa", "Rate")),
      th(t("Dur. mod.", "Mod. dur."), t("(DU/252)/(1+i), anos", "(DU/252)/(1+i), years")),
      th("DV01 R$", t("R$ por bp do valor presente acima no vértice", "BRL per bp of the present value above at the vertex")),
      th(t("Posição +1bp", "Position +1bp"), t("P&L (R$) da sua posição em DI1 para +1 bp no vértice (DV01 de cada contrato repartido linearmente entre os vértices vizinhos)",
                                              "P&L (BRL) of your DI1 position for +1 bp at the vertex (each contract's DV01 split linearly between the neighbouring vertices)")))), krBody),
    el("div", { class: "cba-total" }, t("P&L da posição para +1 bp paralelo: R$ ", "Position P&L for a +1 bp parallel move: BRL "), total),
    el("div", { class: "cba-sub" }, t("DV01 POR CONTRATO", "DV01 PER CONTRACT")),
    el("div", { class: "cba-scroll" }, el("table", { class: "grid cba-grid" }, el("thead", {}, el("tr", {}, th(t("Contrato", "Contract"), undefined, false), th("DU"), th(t("Taxa", "Rate")), th("PU"),
      th(t("DV01/contr.", "DV01/contr."), "PU·(DU/252)/(1+i)·0,0001"), th(t("Contr. p/ VP", "Contr. for PV"), t("valor presente ÷ PU", "present value ÷ PU")),
      th(t("Qtd", "Qty"), t("+ comprado em PU (aplicado em taxa) · − vendido em PU (tomado)", "+ long PU (receiving the rate) · − short PU (paying)")),
      th("P&L +1bp", t("−Qtd × DV01", "−Qty × DV01")))), ctBody)),
    el("div", { class: "note" }, t("DV01 em R$ por contrato (PU de vencimento 100.000) e por bp. Posições ficam só neste computador.",
                                   "DV01 in BRL per contract (100,000 at expiry) per bp. Positions stay on this computer only.")));
  update();
  return pane;
}

function cbaPu(v: View, d: any): HTMLElement {
  const cols: Col<any>[] = [
    { key: "symbol", label: t("Contrato", "Contract") },
    { key: "du", label: "DU", num: true },
    { key: "rate", label: t("Taxa", "Rate"), num: true, fmt: (x) => pctOrDash(x, 3) },
    { key: "pu", label: "PU", num: true, fmt: (x) => num(x, 2), headTitle: "100.000 / (1+i)^(DU/252)" },
    { key: "pu_b3", label: t("PU ajuste B3", "B3 settle PU"), num: true, fmt: (x) => (x == null ? "—" : num(x, 2)) },
    { key: "d_pu", label: "Δ PU", num: true, fmt: (x) => signed(x, 2), heat: true,
      headTitle: t("contra o ajuste do pregão imediatamente anterior (em branco sem ele)", "vs the settlement of the session right before (blank without it)") },
    { key: "carry", label: t("Carrego", "Carry"), num: true, fmt: (x) => signed(x, 2), headTitle: t("PU(taxa anterior, DU de hoje) − PU anterior", "PU(previous rate, today's DU) − previous PU") },
    { key: "rate_effect", label: t("Efeito taxa", "Rate effect"), num: true, fmt: (x) => signed(x, 2), headTitle: t("PU − PU(taxa anterior, DU de hoje)", "PU − PU(previous rate, today's DU)") },
    { key: "chg_bp", label: "Δ bp", num: true, fmt: bp, heat: true },
  ];
  return el("div", { class: "cba-pane" },
    el("div", { class: "cba-sub" }, t("PU POR CONTRATO DI1", "PU PER DI1 CONTRACT"), el("span", { class: "muted" }, ` · ${date(d.date)}`)),
    el("div", { class: "cba-scroll" }, table(d.contracts, cols, { onRow: (r) => v.run(`FUT DI1 ${r.symbol}`) })),
    el("div", { class: "note" }, t("PU = 100.000/(1+i)^(DU/252), DU do pregão ao vencimento. ΔPU = carrego (passagem do tempo à taxa anterior) + efeito da variação de taxa.",
                                   "PU = 100,000/(1+i)^(DU/252), DU from the session to expiry. ΔPU = carry (time passing at the previous rate) + effect of the rate change.")));
}

function residualBars(points: any[], w = 520, h = 120): SVGSVGElement {
  const { s: svg, add } = svgBox(w, h, { cls: "cba-svg" });
  const m = Math.max(5, ...points.map((p) => Math.abs(p.resid_bp)));
  const L = 30, B = 4, mid = (h - B) / 2;
  const bw = (w - L) / Math.max(1, points.length);
  add("line", { x1: L, x2: w, y1: mid, y2: mid, stroke: "var(--border-strong)" });
  add("text", { x: L - 4, y: 10, fill: "var(--chart-axis)", "font-size": 9, "text-anchor": "end" }, `+${Math.round(m)}`);
  add("text", { x: L - 4, y: h - B, fill: "var(--chart-axis)", "font-size": 9, "text-anchor": "end" }, `−${Math.round(m)}`);
  points.forEach((p, i) => {
    const y = (p.resid_bp / m) * (mid - 2);
    const r = add("rect", { x: L + i * bw + 1, width: Math.max(1, bw - 2), y: y > 0 ? mid - y : mid, height: Math.max(0.5, Math.abs(y)),
      fill: !p.in_fit ? "var(--text-faint)" : p.tag === "cheap" ? "var(--up)" : p.tag === "rich" ? "var(--down)" : "var(--text-muted)" });
    const tt = document.createElementNS("http://www.w3.org/2000/svg", "title");
    tt.textContent = `${p.symbol}: ${num(p.resid_bp, 1)} bp`;
    r.append(tt);
  });
  return svg;
}

function cbaModel(d: any): HTMLElement {
  const m = d.model;
  const pane = el("div", { class: "cba-pane" });
  if (!m) {
    pane.append(el("div", { class: "note" }, t("Contratos insuficientes para o ajuste.", "Not enough contracts to fit.")));
    return pane;
  }
  const lines: CurveLine[] = [
    { label: t("Nelson–Siegel", "Nelson–Siegel"), color: "var(--series-1)", width: 1.5, points: m.grid.map((g: any) => [g.years, g.rate]) },
    { label: t("DI1 mercado", "DI1 market"), color: "var(--chart-line)", width: 0.01, dots: true, points: m.points.map((p: any) => [p.years, p.rate]) },
  ];
  const svg = curveChart(lines, 520, 190);
  svg.setAttribute("class", "cba-svg");
  const tag = (x: string) => (x === "cheap" ? t("barato", "cheap") : x === "rich" ? t("caro", "rich") : t("justo", "fair"));
  const cols: Col<any>[] = [
    { key: "symbol", label: t("Contrato", "Contract") },
    { key: "du", label: "DU", num: true },
    { key: "rate", label: t("Mercado", "Market"), num: true, fmt: (x) => pctOrDash(x, 3) },
    { key: "model", label: t("Modelo", "Model"), num: true, fmt: (x) => pctOrDash(x, 3) },
    { key: "resid_bp", label: t("Resíduo bp", "Residual bp"), num: true, fmt: bp, heat: true, headTitle: t("mercado − modelo", "market − model") },
    { key: "tag", label: "", fmt: (x, r) => (r.in_fit ? tag(x) : t("fora do ajuste", "not fitted")), cls: (x) => (x === "cheap" ? "up" : x === "rich" ? "down" : "muted") },
  ];
  const f = (k: string, val: string, title: string) => el("div", { title }, el("span", { class: "muted" }, k), el("b", {}, val));
  pane.append(
    el("div", { class: "cba-sub" }, t("NELSON–SIEGEL · FATORES", "NELSON–SIEGEL · FACTORS")),
    el("div", { class: "cba-kv" },
      f("β0", `${num(m.b0, 2)}%`, t("nível de longo prazo", "long-run level")),
      f("β1", `${signed(m.b1 * 100, 0)} bp`, t("inclinação (curto − longo = β1)", "slope (short − long = β1)")),
      f("β2", `${signed(m.b2 * 100, 0)} bp`, t("curvatura (barriga)", "curvature (belly)")),
      f("τ", `${num(m.tau, 2)} ${t("anos", "yrs")}`, t("decaimento (λ = 1/τ)", "decay (λ = 1/τ)")),
      f(t("Curto β0+β1", "Short β0+β1"), `${num(m.short, 2)}%`, t("taxa do modelo no prazo zero", "model rate at zero maturity")),
      f("RMSE", `${num(m.rmse_bp, 1)} bp`, t(`${m.n} contratos no ajuste`, `${m.n} contracts in the fit`))),
    svg, legend(lines),
    el("div", { class: "cba-sub" }, t("RESÍDUO POR CONTRATO (MERCADO − MODELO)", "RESIDUAL PER CONTRACT (MARKET − MODEL)")),
    residualBars(m.points),
    el("div", { class: "cba-scroll" }, table(m.points, cols)),
    el("div", { class: "note" }, t(m.rule.pt, m.rule.en)));
  return pane;
}

register({
  name: "YIELDS",
  title: ["Juros soberanos por país", "Sovereign yields by country"],
  aliases: ["WB"],
  usage: "YIELDS",
  help: [
    "Juros de 2 e 10 anos por país, de arquivos oficiais diários: EUA (Treasury, par), zona do euro (BCE, spot AAA e todos os governos), Japão (MoF, par), Reino Unido (BoE, cupom zero; o curto é 5 anos) e Brasil (DI1 interpolado em 504 e 2520 dias úteis). Inclinação 2–10 anos e variações em pontos-base; a coluna Tipo diz o que cada número é — par, spot ou futuro DI. Clique para a curva completa. Abaixo: inclinações 2s10s e 3m10y dos EUA (FRED) e DI 5A−1A / 10A−2A do Brasil (histórico local de ajustes DI1), juros reais TIPS 5A/10A e breakevens 5A/10A/5A5A, com histórico, percentil e z-score na janela (5, 10 ou 20 anos).",
    "2- and 10-year yields by country from official daily files: US (Treasury, par), euro area (ECB, AAA and all-government spot), Japan (MoF, par), UK (BoE, zero-coupon; the short point is 5 years) and Brazil (DI1 interpolated at 504 and 2,520 business days). 2s10s slope and changes in basis points; the Type column says what each number is — par, spot or DI future. Click for the full curve. Below: US 2s10s and 3m10y slopes (FRED) and Brazil DI 5Y−1Y / 10Y−2Y (local history of DI1 settlements), TIPS 5Y/10Y real yields and 5Y/10Y/5Y5Y breakevens, with history, percentile and z-score over the window (5, 10 or 20 years).",
  ],
  async render(v) {
    v.tool.replaceChildren(withBar(v, { title: t("Juros por país", "Yields by Country"), cmds: [["CURVE", t("Curvas de juros", "Yield curves")], ["CENB", t("Bancos centrais", "Central banks")], ["CRPR", t("Ratings soberanos", "Sovereign ratings")]] }));
    loading(v, "Treasury / ECB / MoF / BoE / B3");
    try {
      const d = await api("/api/yields", { signal: v.signal });
      const cols: Col<any>[] = [
        { key: "name", label: t("País", "Country"), fmt: (x) => t(x[0], x[1]) },
        { key: "y2", label: t("2 anos", "2 years"), num: true, fmt: (x) => pctOrDash(x, 3) },
        { key: "y10", label: t("10 anos", "10 years"), num: true, fmt: (x) => pctOrDash(x, 3) },
        { key: "s2s10", label: "2s10s (bp)", num: true, fmt: bp, heat: true },
        { key: "d2_1d", label: "Δ 2A 1D", num: true, fmt: bp, heat: true },
        { key: "d10_1d", label: "Δ 10A 1D", num: true, fmt: bp, heat: true },
        { key: "d10_1m", label: "Δ 10A 1M", num: true, fmt: bp, heat: true },
        { key: "d10_1y", label: "Δ 10A 1A", num: true, fmt: bp, heat: true },
        { key: "date", label: t("Data", "Date"), fmt: date },
        { key: "kind", label: t("Tipo", "Type"), cls: () => "muted" },
        { key: "source", label: t("Fonte", "Source"), cls: () => "muted" },
        { key: "note", label: t("Nota", "Note"), cls: () => "muted" },
      ];
      const errs = Object.entries(d.errors ?? {});
      // Etapa 4: the spreads / real yields / breakevens block (ratesplus.ts) below the country table, one scroll.
      fill(v.body, el("div", { class: "rp-yields-root" },
        table(d.rows, cols, { numbered: true, onRow: (r) => r.cmd && v.run(r.cmd) }),
        errs.length ? el("div", { class: "note" }, errs.map(([k, e]) => `${k}: ${e}`).join(" · ")) : null,
        el("div", { class: "note" }, t("Datas diferem por país (fusos e calendários de cada fonte). Δ em pontos-base; 1D = pregão anterior da própria fonte.",
                                       "Dates differ by country (each source's time zone and calendar). Δ in basis points; 1D = the source's previous session.")),
        yieldSpreads(v)));
      v.setExport(() => tableExport("juros_soberanos", d.rows, cols));
      v.status({ source: "Treasury · ECB · MoF · BoE · B3", base: t("% a.a.", "% p.a."), ...(d.fixture ? { badge: "fixture" as const, badgeText: "FIXTURE" }
               : { badge: "fresh" as const, badgeText: t("oficial", "official") }) });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ CALC (macro workbench)
const CALC_PRESETS: [expr: string, pt: string, en: string][] = [
  ["SGS:432 - SGS:13522", "Juro real ex-post (Selic − IPCA 12m)", "Ex-post real rate (Selic − IPCA 12m)"],
  ["ACC(SGS:433, 12)", "IPCA 12 meses a partir do mensal", "12-month IPCA from the monthly series"],
  ["YOY(SGS:1)", "Dólar PTAX, variação em 12 meses", "USD/BRL PTAX, 12-month change"],
  ["SGS:432 - FRED:FEDFUNDS", "Diferencial Selic − Fed funds", "Selic − Fed funds differential"],
  ["FRED:DGS10 - FRED:DGS2", "Inclinação 10a − 2a dos EUA", "US 10y − 2y slope"],
  ["YOY(FRED:CPIAUCSL)", "CPI dos EUA em 12 meses", "US CPI, 12-month change"],
  ["MA(SGS:24364, 3)", "IBC-Br, média móvel de 3 meses", "IBC-Br, 3-month moving average"],
];
const yearsFor = (p: string) => (p === "MAX" ? 40 : p === "YTD" ? 1 : Math.max(1, Math.ceil(Number(p.slice(0, -1)) / (p.endsWith("M") ? 12 : 1)) || 1));

register({
  name: "CALC",
  title: ["Bancada macro (fórmulas sobre séries)", "Macro workbench (series formulas)"],
  aliases: ["ECWB"],
  usage: "CALC <expressão> [1Y…MAX]   ex.: CALC SGS:432 - SGS:13522",
  help: [
    "Fórmulas sobre qualquer série que o SERIES lê (SGS:, FRED:, IPEA:, IMF:, PTAX:, ECB:, WB:, DBN:, ESTAT:, OECD:, BIS:, BLS:, BEA:, EIA:, FISCAL:, CFTC:, YF:): + − × ÷ ^ e parênteses, com as funções YOY(x) variação em 12 meses, MOM(x) variação no período, DIFF(x[,n]), LAG(x[,n]), MA(x,n) média móvel, ACC(x,n) acumula n taxas periódicas (ACC(SGS:433,12) = IPCA 12m), ANN(x[,n]) anualiza uma taxa periódica, LOG(x), REBASE(x) = 100 no início. Séries de frequências diferentes são alinhadas pela mais baixa (último valor de cada mês/trimestre/ano). Ex.: CALC SGS:432 - SGS:13522 (juro real ex-post), CALC FRED:DGS10 - FRED:DGS2.",
    "Formulas over any series SERIES reads (SGS:, FRED:, IPEA:, IMF:, PTAX:, ECB:, WB:, DBN:, ESTAT:, OECD:, BIS:, BLS:, BEA:, EIA:, FISCAL:, CFTC:, YF:): + − × ÷ ^ and brackets, with YOY(x) 12-month change, MOM(x) period change, DIFF(x[,n]), LAG(x[,n]), MA(x,n) moving average, ACC(x,n) compounds n periodic rates (ACC(SGS:433,12) = 12-month IPCA), ANN(x[,n]) annualises a periodic rate, LOG(x), REBASE(x) = 100 at the start. Series of different frequencies are aligned on the lower one (last value of each month/quarter/year). E.g. CALC SGS:432 - SGS:13522 (ex-post real rate), CALC FRED:DGS10 - FRED:DGS2.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const { expr, period } = splitCalcTails(tails);
    const input = el("input", { class: "field wide", value: expr, placeholder: t("expressão, ex.: SGS:432 - SGS:13522", "expression, e.g. SGS:432 - SGS:13522") }) as HTMLInputElement;
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") v.retail([...input.value.trim().toUpperCase().split(/\s+/).filter(Boolean), period]);
    });
    v.tool.replaceChildren(withBar(v, { title: t("Bancada macro", "Macro Workbench"), cmds: [["ECON", t("Estatísticas", "Statistics")], ["MACRO", t("Painel macro", "Macro board")]] },
      input, gap(), seg(CALC_PERIODS.map((p) => ({ label: p, on: p === period, run: () => v.retail([...(expr ? expr.split(/\s+/) : []), p]) })))));
    if (!expr) {
      fill(v.body, el("div", { class: "help" },
        el("h3", {}, t("Fórmulas prontas", "Ready-made formulas")),
        ...CALC_PRESETS.map(([x, pt, en]) => el("p", {}, el("button", { class: "chip", onclick: () => v.retail([...x.split(" "), period]) }, x), "  ", t(pt, en))),
        el("h3", {}, t("Funções", "Functions")),
        el("p", {}, el("code", {}, "YOY(x)  MOM(x)  DIFF(x[,n])  LAG(x[,n])  MA(x,n)  ACC(x,n)  ANN(x[,n])  LOG(x)  REBASE(x)")),
        el("p", {}, t("Use ECON para achar IDs de séries (SGS, Ipeadata, FRED, Banco Mundial, DBnomics, Eurostat, OCDE, BIS…). IDs com hífen não entram em fórmulas: no Yahoo use IDX_ para ^ e _X/_F para =X/=F (YF:IDX_N225).", "Use ECON to find series ids (SGS, Ipeadata, FRED, World Bank, DBnomics, Eurostat, OECD, BIS…). Ids with a hyphen can't be used in formulas: for Yahoo use IDX_ for ^ and _X/_F for =X/=F (YF:IDX_N225)."))));
      return;
    }
    loading(v, t("séries de entrada", "input series"));
    try {
      const d = await apiContract("calc.v1", `/api/calc?${qs({ expr, years: yearsFor(period) })}`, { signal: v.signal });
      const from = period === "MAX" ? "0000" : cutoff(period);
      const obs = d.obs.filter((o: any) => o.date >= from);
      if (!obs.length) return emptyState(v, "Resultado vazio no período", "Empty result in this period");
      const last = obs[obs.length - 1];
      v.subtitle(expr);
      const box = el("div", { class: "chart-box", style: { position: "relative" } });
      const inCols: Col<any>[] = [
        { key: "id", label: "ID" },
        { key: "label", label: t("Série", "Series") },
        { key: "unit", label: t("Unidade", "Unit"), cls: () => "muted" },
        { key: "freq", label: "Freq" },
        { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => (x ? `${num(x.value, 2)} (${date(x.date)})` : "—") },
        { key: "source", label: t("Fonte", "Source"), cls: () => "muted" },
      ];
      fill(v.body, el("div", { style: { position: "absolute", inset: "0", display: "flex", flexDirection: "column" } },
        el("div", { style: { position: "relative", flex: "1", minHeight: "160px", display: "flex" } },
          el("div", { class: "chart-legend" }, `${expr} · ${num(last.value, 4)} · ${date(last.date)} · ${t("freq.", "freq.")} ${d.freq}`), box),
        el("div", { style: { flex: "none", maxHeight: "40%", overflow: "auto" } },
          el("div", { class: "sect" }, t("Séries de entrada (clique para abrir)", "Input series (click to open)")),
          table(d.inputs, inCols, { onRow: (r) => v.run(`SERIES ${r.id}`) }),
          // Contract calc.v1: mixed rate/index inputs, frequency alignment, stale inputs.
          d.metadata?.notes.length || d.metadata?.stale
            ? el("div", { class: "note" }, [...(d.metadata.notes ?? []), d.metadata.stale_reason ?? ""].filter(Boolean).join(" · ")) : null)));
      const chart = makeChart(v, box);
      const line = chart.addSeries(LineSeries, { color: tok("--chart-accent"), lineWidth: 2, priceFormat: { type: "price", precision: 2, minMove: 0.01 } });
      line.setData(obs.map((o: any) => ({ time: o.date as Time, value: o.value })));
      const vals = obs.map((o: any) => o.value);
      const zero = Math.min(...vals) < 0 && Math.max(...vals) > 0
        ? line.createPriceLine({ price: 0, color: tok("--text-faint"), lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: "" }) : null;
      themeChart(v, chart, [[line, "--chart-accent"], ...(zero ? [[zero, "--text-faint"] as [typeof zero, string]] : [])]);
      chart.timeScale().fitContent();
      if (d.metadata?.usage.export !== false) {
        v.setExport(() => ({ name: `calc_${expr.replace(/[^A-Za-z0-9]+/g, "_").slice(0, 40)}`, header: ["date", "value"], rows: obs.map((o: any) => [o.date, o.value]) }),
          { manifests: [d.manifest] });
      }
      v.status({ source: d.sources.join(" · "), event: last.date, ingested: d.ingested_at, base: t(`fórmula sobre ${d.inputs.length} série(s)`, `formula over ${d.inputs.length} series`),
                 ...sourceBadge(d.sources[0], d.ingested_at, 60 * 12, d.metadata?.stale ?? d.stale) });
    } catch (e) {
      showError(v, e);
    }
  },
});
