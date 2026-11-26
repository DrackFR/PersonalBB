// GLCO (commodities monitor), WIRP (policy-rate path implied by DI1 / fed funds futures), SWAP (swap and par
// rates) and CENB (Copom / FOMC resource hub).
import { api } from "../api";
import { register, yahooEsc } from "../command";
import { flagged } from "../design/marks";
import { big, date, num, pct, signClass, t } from "../format";
import { openMenu } from "../menus";
import type { ExportData, View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, sparkline, table, tableExport, type Col } from "../ui";
import { rootCommands } from "./commcmds";
import { canView, openDoc } from "./docview";
import "./macro.css";
import { seg, svgBox, swatch, tbGap } from "./macrokit";

const signed = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const sNum = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, d)}`);
const rate = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${num(x, d)}%`);
const gap = tbGap;
const chip = (label: string, on: boolean, onclick: () => void, title?: string) =>
  el("button", { class: `chip ${on ? "on" : ""}`, onclick, title }, label);
const kv = (k: string, val: string, title?: string, cls = "") => el("span", { class: `covchip ${cls}`, title }, `${k} `, el("b", {}, val));
const MONTHS_PT = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"];
const MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
/** "2026-12" → "dez/26" / "Dec 26". */
const month = (ym?: string | null) => {
  if (!ym) return "—";
  const [y, m] = ym.split("-").map(Number);
  return t(`${MONTHS_PT[m - 1]}/${String(y).slice(2)}`, `${MONTHS_EN[m - 1]} ${String(y).slice(2)}`);
};
/** External document: in-terminal viewer for the hosts it supports (CVM/SEC), else the system browser. */
const openLink = (v: View, url: string, back: () => void) =>
  canView(url) ? openDoc(v, { link: url }, back) : window.open(url, "_blank", "noopener");

// Panel styles: functions/macro.css (m2-*).

// ------------------------------------------------------------------ GLCO
const GLCO_TAILS: Record<string, string> = {
  ENERGIA: "energy", ENERGY: "energy", METAIS: "metals", METALS: "metals", GRAOS: "grains", GRAINS: "grains", SOFTS: "softs",
  PECUARIA: "livestock", LIVESTOCK: "livestock", B3: "b3", EIA: "eia",
};
/** Continuous futures that also exist as chartable series (worker macroseries: 10 years of history); the rest chart from Yahoo. */
const GLCO_CHART: Record<string, string> = { "BZ=F": "BRENT.CMD", "CL=F": "WTI.CMD", "GC=F": "GOLD.CMD" };
const glcoSec = (r: { symbol: string; root?: string }) => (r.root ? null : GLCO_CHART[r.symbol] ?? yahooEsc(r.symbol));
const glcoGo = (v: View, r: { symbol: string; root?: string }) => v.run(r.root ? `FUT ${r.root}` : `${glcoSec(r)} GP`);
/** Right click on a row: the functions of the commodity. */
function glcoMenu(v: View, e: MouseEvent, r: { symbol: string; root?: string }) {
  const tr = (e.target as HTMLElement).closest("tr");
  if (!tr) return;
  e.preventDefault();
  e.stopPropagation();
  const root = r.root ?? r.symbol.replace(/=F$/, "");
  openMenu(tr as HTMLElement, rootCommands(v, { root, sec: glcoSec(r), b3: !!r.root, family: root !== "LBR" }), { plain: true, cls: "fa-menu" });
}
const GLCO_CHIPS: [string, string, string][] = [["energy", "Energia", "Energy"], ["metals", "Metais", "Metals"], ["grains", "Grãos", "Grains"],
  ["softs", "Softs", "Softs"], ["livestock", "Pecuária", "Livestock"], ["b3", "B3", "B3"], ["eia", "Estoques EIA", "EIA stocks"]];

register({
  name: "GLCO",
  title: ["Commodities", "Commodities monitor"],
  aliases: ["NRG", "CMDTY"],
  tails: Object.keys(GLCO_TAILS),
  usage: "GLCO [ENERGIA|METAIS|GRAOS|SOFTS|PECUARIA|B3|EIA]",
  help: [
    "Futuros de commodities: energia (WTI, Brent, gás natural, gasolina RBOB, diesel/heating oil), metais (ouro, prata, platina, paládio, cobre, alumínio), grãos e oleaginosas (milho, soja, farelo, óleo, trigo), softs (café, açúcar, cacau, algodão, suco de laranja) e pecuária (boi, bezerro, suíno) — último, variação, %1D, %1M, %YTD, %1A, minigráfico de 60 pregões, vencimento e unidade de cotação. Fonte brapi (token pago) ou, sem token, o Yahoo (não oficial): contratos contínuos, com atraso de minutos. O vencimento só aparece quando a fonte o informa no nome; clique = gráfico, botão direito = CCRV, CT, CFVL, SEAG; retornos e minigráfico usam a série contínua, sem ajuste nas rolagens. B3: boi gordo, milho, soja, café arábica e conilon, etanol — contrato mais próximo negociado no último pregão, ajuste de fim do dia (brapi Pro), variação contra o pregão anterior e retornos do próprio contrato (clique = FUT). Estoques semanais de petróleo e derivados da EIA (WPSR, sem chave; quartas 10h30 ET). Atualiza a cada 60 s.",
    "Commodity futures: energy (WTI, Brent, natural gas, RBOB gasoline, heating oil), metals (gold, silver, platinum, palladium, copper, aluminum), grains and oilseeds (corn, soybeans, meal, oil, wheat), softs (coffee, sugar, cocoa, cotton, orange juice) and livestock (live and feeder cattle, lean hogs) — last, change, %1D, %1M, %YTD, %1Y, a 60-session sparkline, contract month and quote unit. Source brapi (paid token) or, without one, Yahoo (unofficial): continuous contracts, minutes delayed. The contract month is shown only when the source states it in the name; click = chart, right click = CCRV, CT, CFVL, SEAG; returns and sparkline use the continuous series, not back-adjusted at rolls. B3: live cattle, corn, soybeans, arabica and conilon coffee, ethanol — nearest contract traded in the last session, end-of-day settlement (brapi Pro), change vs the previous session and returns of that contract itself (click = FUT). EIA weekly crude and product stocks (WPSR, no key; Wednesdays 10:30 ET). Refreshes every 60 s.",
  ],
  async render(v) {
    const sel = v.ctx.tails.map((x) => GLCO_TAILS[x]).filter(Boolean);
    const show = (id: string) => !sel.length || sel.includes(id);
    v.tool.replaceChildren(seg([{ label: t("Todos", "All"), on: !sel.length, run: () => v.retail([]) },
      ...GLCO_CHIPS.map(([id, pt, en]) => ({ label: t(pt, en), on: sel.includes(id), run: () => v.retail([Object.keys(GLCO_TAILS).find((k) => GLCO_TAILS[k] === id)!]) }))]),
      gap(), chip("WEI", false, () => v.run("WEI")), chip("COMM", false, () => v.run("COMM")), chip("FUT", false, () => v.run("FUT BGI")));
    const paint = async (first: boolean) => {
      if (first) loading(v, "Yahoo · brapi · EIA");
      try {
        const d = await api("/api/glco", { signal: v.signal });
        const groups = d.groups.filter((g: any) => show(g.id));
        if (!groups.length && !(show("eia") && d.eia)) {
          return emptyState(v, `Sem cotações: ${Object.values(d.errors ?? {}).join(" · ") || "as fontes não responderam"}`, `No quotes: ${Object.values(d.errors ?? {}).join(" · ") || "the sources did not answer"}`, ["SOURCES", "COMM"]);
        }
        const cols: Col<any>[] = [
          { key: "name", label: t("Commodity", "Commodity"), fmt: (x, r) => t(x, r.name_en),
            title: (r) => `${r.symbol}${r.source ? ` · ${r.source}` : ""} · ${t("clique: gráfico; botão direito: funções", "click: chart; right click: functions")}` },
          { key: "contract", label: t("Venc.", "Contract"), fmt: (x, r) => (r.root ? x : month(x)),
            title: (r) => (r.root ? `${t("vencimento", "expiry")} ${date(r.expiry)} · ${t("pregão", "session")} ${date(r.date)}` : r.contract ? undefined
              : t("A fonte não informa o vencimento deste contínuo", "The source does not state this continuous contract's month")) },
          { key: "spark", label: "60d", raw: () => null,
            fmt: (s, r) => (s?.length ? sparkline(s, 70, 14, (r.pct ?? 0) >= 0 ? "var(--up)" : "var(--down)") : null) },
          { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => (x == null ? "—" : num(x, Math.abs(x) < 10 ? 4 : 2)) },
          { key: "chg", label: "Var", num: true, fmt: (x) => (x == null ? "—" : sNum(x, Math.abs(x) < 1 ? 3 : 2)), cls: (x) => signClass(x) },
          { key: "pct", label: "%1D", num: true, heat: true, fmt: (x) => signed(x) },
          { key: "r1m", label: "%1M", num: true, heat: true, fmt: (x) => signed(x, 1) },
          { key: "rytd", label: "%YTD", num: true, heat: true, fmt: (x) => signed(x, 1) },
          { key: "r1y", label: t("%1A", "%1Y"), num: true, heat: true, fmt: (x) => signed(x, 1) },
          { key: "unit", label: t("Unidade", "Unit"), fmt: (x, r) => t(x, r.unit_en ?? x), cls: () => "muted" },
        ];
        const eiaCols: Col<any>[] = [
          { key: "name", label: t("Estoque", "Stocks"), fmt: (x, r) => t(x, r.name_en), title: (r) => r.key },
          { key: "now", label: d.eia ? date(d.eia.week) : t("Semana", "Week"), num: true, fmt: (x) => num(x, 1) },
          { key: "chg", label: t("Δ semana", "Δ week"), num: true, fmt: (x) => sNum(x, 1), cls: (x) => signClass(x),
            headTitle: d.eia ? `${t("contra", "vs")} ${date(d.eia.prev_week)}` : undefined },
          { key: "chg_pct", label: t("Δ% semana", "Δ% week"), num: true, fmt: (x) => signed(x, 1) },
          { key: "year_ago", label: d.eia ? date(d.eia.year_ago) : t("Há 1 ano", "Year ago"), num: true, fmt: (x) => num(x, 1) },
          { key: "yoy", label: t("Δ% 1 ano", "Δ% y/y"), num: true, heat: true, fmt: (x) => signed(x, 1) },
        ];
        const errs = Object.entries(d.errors ?? {});
        const withMenu = (rows: any[], tbl: HTMLTableElement) => {
          tbl.addEventListener("contextmenu", (e) => {
            const i = /(?:^| )glco-(\d+)/.exec((e.target as HTMLElement).closest("tbody tr")?.className ?? "")?.[1];
            if (i !== undefined && rows[+i]) glcoMenu(v, e as MouseEvent, rows[+i]);
          });
          return tbl;
        };
        fill(v.body,
          d.keyless ? el("div", { class: "note" }, d.limited ? t("Sem token brapi e sem resposta do Yahoo: só os estoques da EIA.", "No brapi token and no answer from Yahoo: EIA stocks only.")
            : t("Sem token brapi: cotações do Yahoo (não oficial, atraso de ~10-15 min); futuros da B3 exigem o token (SOURCES).", "No brapi token: Yahoo quotes (unofficial, ~10-15 min delay); B3 futures need the token (SOURCES).")) : null,
          ...groups.flatMap((g: any) => [el("div", { class: "sect" }, t(g.name, g.name_en)),
            withMenu(g.rows, table(g.rows, cols, { onRow: (r) => glcoGo(v, r), rowClass: (r) => `glco-${g.rows.indexOf(r)}` }))]),
          show("eia") && d.eia ? el("div", { class: "sect" }, t(`Estoques de petróleo e derivados nos EUA — EIA, semana até ${date(d.eia.week)} (milhões de barris)`,
            `US crude and product stocks — EIA, week ending ${date(d.eia.week)} (million barrels)`)) : null,
          show("eia") && d.eia ? table(d.eia.rows, eiaCols) : null,
          el("div", { class: "note" }, t(
            "Contínuos (=F) rolam pelo calendário do Yahoo, sem ajuste: %1M/%YTD/%1A atravessando uma rolagem misturam dois vencimentos. US¢ = centavos de dólar. B3: ajuste do último pregão; retornos só do contrato exibido (sem rolagem). EIA: WPSR tabela 4, divulgado às quartas 10h30 ET.",
            "Continuous (=F) contracts roll on Yahoo's schedule, unadjusted: %1M/%YTD/%1Y across a roll mix two contracts. US¢ = US cents. B3: last session's settlement; returns of the contract shown only (no roll). EIA: WPSR table 4, released Wednesdays 10:30 ET.")),
          errs.length ? el("div", { class: "note" }, errs.map(([k, e]) => `${k}: ${e}`).join(" · ")) : null);
        v.setExport(() => tableExport("commodities", groups.flatMap((g: any) => g.rows), cols.filter((c) => c.key !== "spark")));
        v.status({ source: d.source, ingested: d.fetched_at, base: t("atraso de minutos · B3 = ajuste EOD · clique = gráfico (B3 = FUT)", "minutes delay · B3 = EOD settlement · click = chart (B3 = FUT)"),
                   badge: "fresh", badgeText: "60 s" });
      } catch (e) {
        if (first) showError(v, e);
      }
    };
    await paint(true);
    const timer = setInterval(() => paint(false), 60_000);
    v.onDispose(() => clearInterval(timer));
  },
});

// ------------------------------------------------------------------ WIRP
const OUTCOME_COLOR = (bp: number) => (bp < 0 ? "var(--series-1)" : bp > 0 ? "var(--series-2)" : "var(--text-faint)");
const outcome = (bp: number) => (bp === 0 ? t("manter", "hold") : `${bp > 0 ? "+" : "−"}${Math.abs(bp)}`);

/** Two-outcome split as a bar plus "−25: 75% · 0: 25%" (most likely first). */
function probCell(p: any): Node | null {
  if (!p) return null;
  const parts: [number, number][] = [[p.lo, p.p_lo], [p.hi, p.p_hi]];
  const bar = el("span", { class: "m2-prob" }, ...parts.map(([bp, w]) => el("span", { style: { width: `${(w * 100).toFixed(1)}%`, background: OUTCOME_COLOR(bp) } })));
  const txt = [...parts].sort((a, b) => b[1] - a[1]).map(([bp, w]) => `${outcome(bp)}: ${num(w * 100, 0)}%`).join(" · ");
  return el("span", { title: t("Divisão linear entre os dois múltiplos de 25 bp vizinhos à variação implícita", "Linear split between the two 25 bp multiples around the implied change") }, bar, txt);
}

/** Implied path vs Focus (BR) or vs today's rate (US): step lines over the meetings. */
function stepChart(xs: string[], lines: { color: string; dash?: string; values: (number | null)[] }[], base: number | null, w = 620, h = 170): SVGSVGElement {
  const { s: svg, add } = svgBox(w, h, { cls: "mk-svg", fixed: true });
  const ys = [...lines.flatMap((l) => l.values), base].filter((y): y is number => y != null);
  if (!ys.length || !xs.length) return svg;
  const lo = Math.floor(Math.min(...ys) * 4) / 4 - 0.125, hi = Math.ceil(Math.max(...ys) * 4) / 4 + 0.125;
  const L = 44, R = 10, T = 8, B = 22;
  const X = (i: number) => L + ((i + 0.5) / xs.length) * (w - L - R);
  const Y = (y: number) => T + ((hi - y) / (hi - lo || 1)) * (h - T - B);
  const step = hi - lo > 3 ? 1 : hi - lo > 1 ? 0.5 : 0.25;
  for (let y = Math.ceil(lo / step) * step; y <= hi; y += step) {
    add("line", { x1: L, x2: w - R, y1: Y(y), y2: Y(y), stroke: "var(--chart-grid)" });
    add("text", { x: L - 4, y: Y(y) + 3, fill: "var(--chart-axis)", "font-size": 10, "text-anchor": "end" }, num(y, 2));
  }
  xs.forEach((x, i) => { if (xs.length <= 12 || i % 2 === 0) add("text", { x: X(i), y: h - 6, fill: "var(--chart-axis)", "font-size": 10, "text-anchor": "middle" }, x); });
  if (base != null) add("line", { x1: L, x2: w - R, y1: Y(base), y2: Y(base), stroke: "var(--text-faint)", "stroke-dasharray": "4 3" });
  for (const l of lines) {
    const pts = l.values.map((y, i) => (y == null ? null : `${X(i)},${Y(y)}`)).filter(Boolean);
    if (pts.length) add("polyline", { points: pts.join(" "), fill: "none", stroke: l.color, "stroke-width": 1.8, ...(l.dash ? { "stroke-dasharray": l.dash } : {}) });
    l.values.forEach((y, i) => { if (y != null) add("circle", { cx: X(i), cy: Y(y), r: 2.4, fill: l.color }); });
  }
  return svg;
}

const legend = (items: [string, string, string?][]) => el("div", { class: "mk-legend" },
  ...items.map(([label, color, dash]) => el("span", {}, swatch(color, dash ? "dashed" : "solid"), label)));
const INK = { line: "var(--chart-line)", focus: "var(--series-2)", base: "var(--text-faint)" };

register({
  name: "WIRP",
  title: ["Trajetória implícita dos juros", "Implied policy-rate path"],
  aliases: ["FFIP"],
  tails: ["BR", "US"],
  usage: "WIRP [BR|US]",
  help: [
    "Juros implícitos por reunião de política monetária. BR: Selic implícita em cada reunião do Copom, extraída da curva de DI1 (ajustes B3 via brapi Pro): o CDI é tratado como degraus que só mudam na data de efetivação de cada decisão (dia útil seguinte) e é resolvido reunião a reunião a partir do CDI de hoje (SGS 4389), usando o último vencimento líquido de DI1 antes da reunião seguinte (DU/252). Usa só vencimentos líquidos (volume ≥ 5% do mais negociado); quando duas ou mais reuniões caem entre vencimentos líquidos, supõe passos iguais (⊕). Selic implícita = CDI implícito + diferença Selic − CDI de hoje. Comparada com a mediana Focus por reunião. EUA: taxa efetiva (EFFR) implícita após cada reunião do FOMC nos futuros de fed funds de 30 dias (ZQ, CME via brapi, atraso de minutos), no método simplificado do FedWatch (média do mês = dias antes × taxa anterior + dias depois × nova taxa; mês seguinte quando a reunião cai nos últimos dias), ancorado na EFFR do FRED; faixa-alvo atual do FRED. Probabilidades: divisão linear entre os dois múltiplos de 25 bp vizinhos à variação implícita (ex.: −37 bp → 52% −25 / 48% −50) — atalho de mercado, sem prêmio de risco: a curva de DI embute prêmio a termo, então reuniões distantes tendem a parecer mais altas.",
    "Implied rates per policy meeting. BR: implied Selic at each Copom meeting from the DI1 curve (B3 settlements via brapi Pro): the CDI is a step function that moves only on each decision's effective date (next business day) and is solved meeting by meeting from today's CDI (SGS 4389), using the last liquid DI1 maturity before the following meeting (DU/252). Only liquid maturities are used (volume ≥ 5% of the most traded); when two or more meetings fall between liquid maturities, equal steps are assumed (⊕). Implied Selic = implied CDI + today's Selic − CDI gap. Compared with the Focus median per meeting. US: implied effective fed funds rate (EFFR) after each FOMC meeting from 30-day fed funds futures (ZQ, CME via brapi, minutes delayed), CME FedWatch's simplified method (month average = days before × old rate + days after × new rate; the next month when the meeting falls in the last days), anchored on FRED's EFFR; current target range from FRED. Probabilities: linear split between the two 25 bp multiples around the implied change (e.g. −37 bp → 52% −25 / 48% −50) — the market shorthand, no risk premium: the DI curve carries a term premium, so distant meetings tend to read high.",
  ],
  async render(v) {
    const region = v.ctx.tails.includes("US") ? "US" : "BR";
    v.tool.replaceChildren(seg([{ label: "Copom (BR)", on: region === "BR", run: () => v.retail(["BR"]) }, { label: "FOMC (US)", on: region === "US", run: () => v.retail(["US"]) }]), gap(),
      ...(region === "BR" ? [chip("FOCUS COPOM", false, () => v.run("FOCUS COPOM")), chip("FUT DI1", false, () => v.run("FUT DI1")), chip("CURVE BR", false, () => v.run("CURVE BR"))]
        : [chip("SERIES DFF", false, () => v.run("SERIES FRED:DFF 1Y"))]),
      chip("CENB", false, () => v.run("CENB")));
    loading(v, region === "BR" ? "brapi Pro (DI1) · BCB" : "brapi (CME ZQ) · FRED");
    try {
      const d = await api(`/api/wirp/${region}`, { signal: v.signal });
      if (region === "BR") renderWirpBR(v, d);
      else renderWirpUS(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

/** A DI1 contract as a link to its own screen (FUT: settlement history, PU, DV01). */
const futLink = (v: View, sym: string, suffix = "") =>
  el("a", { href: "#", title: t(`Abrir ${sym} (FUT: histórico do contrato)`, `Open ${sym} (FUT: contract history)`),
            onclick: (e: Event) => { e.preventDefault(); e.stopPropagation(); v.run(`FUT ${sym}`); } }, sym, suffix);

function renderWirpBR(v: View, d: any) {
  const ms = d.meetings;
  if (!ms.length) return emptyState(v, "Nenhuma reunião do Copom à frente no calendário publicado", "No upcoming Copom meeting in the published calendar", ["CAL BR"]);
  const cols: Col<any>[] = [
    { key: "key", label: t("Reunião", "Meeting"), title: (r) => `${date(r.start)} – ${date(r.decision)}` },
    { key: "decision", label: t("Decisão", "Decision"), fmt: (x, r) => `${date(x)}${r.decided ? " ✓" : ""}`,
      title: (r) => `${t("efetivação", "effective")} ${date(r.effective)} · ${r.du} DU${r.decided ? ` · ${t("já decidida", "already decided")}` : ""}` },
    { key: "selic", label: t("Selic implícita", "Implied Selic"), num: true, fmt: (x) => rate(x),
      title: (r) => (r.cdi == null ? undefined : `CDI ${t("implícito", "implied")} ${num(r.cdi, 3)}%`) },
    { key: "delta_bp", label: t("Δ reunião (bp)", "Δ meeting (bp)"), num: true, heat: true, fmt: (x) => sNum(x) },
    { key: "probs", label: t("Probabilidades (25 bp)", "Odds (25 bp)"), raw: (r) => r.probs?.p_hi, fmt: (p) => probCell(p) },
    { key: "cum_bp", label: t("Δ acum. (bp)", "Cum. Δ (bp)"), num: true, fmt: (x) => sNum(x), cls: (x) => signClass(x) },
    { key: "focus", label: t("Focus (mediana)", "Focus (median)"), num: true, fmt: (x) => rate(x), title: (r) => (r.focus_resp ? `${r.focus_resp} ${t("respondentes", "respondents")}` : undefined) },
    { key: "vs_focus_bp", label: t("Impl. − Focus (bp)", "Impl. − Focus (bp)"), num: true, fmt: (x) => sNum(x), cls: (x) => signClass(x) },
    { key: "vertex", label: "DI1", fmt: (x, r) => (x ? futLink(v, x, r.grouped ? " ⊕" : "") : null),
      title: (r) => (r.vertex ? `${r.span_du} DU ${t("entre a efetivação e o vencimento", "between the effective date and expiry")}${r.grouped
        ? ` · ${t("reuniões agrupadas: passos iguais até este vencimento", "grouped meetings: equal steps up to this maturity")}` : ""}` : undefined) },
  ];
  const vcols: Col<any>[] = [
    { key: "symbol", label: t("Contrato", "Contract"), fmt: (x) => (x ? futLink(v, x) : null) }, { key: "expiry", label: t("Vencimento", "Expiry"), fmt: (x) => date(x) },
    { key: "du", label: "DU", num: true }, { key: "rate", label: t("Taxa (ajuste)", "Rate (settle)"), num: true, fmt: (x) => rate(x, 3) },
    { key: "volume", label: t("Contratos", "Contracts"), num: true, fmt: (x) => (x == null ? "—" : big(x)) },
    { key: "used", label: t("Usado", "Used"), fmt: (x) => (x ? "✓" : t("não", "no")), cls: (x) => (x ? "" : "muted"),
      headTitle: t("Vencimento líquido usado no cálculo (volume ≥ 5% do mais negociado)", "Liquid maturity used in the bootstrap (volume ≥ 5% of the most traded)") },
  ];
  const xs = ms.map((m: any) => m.key.replace(/^R(\d)\/20(\d\d)$/, "R$1/$2"));
  fill(v.body,
    el("div", { class: "mk-info" },
      kv(t("Pregão DI1", "DI1 session"), date(d.session)), kv("CDI", rate(d.cdi), `SGS 4389 · ${date(d.cdi_date)}`),
      kv(t("Selic meta", "Selic target"), rate(d.selic), `${t("diferença Selic − CDI", "Selic − CDI gap")} ${num(d.spread, 2)} p.p.`),
      d.first_vertex ? kv(d.first_vertex.symbol, rate(d.first_vertex.rate, 3), t("1º vértice: deve ficar perto do CDI", "1st vertex: should sit near the CDI")) : null,
      kv("Focus", date(d.focus_date))),
    stepChart(xs, [
      { color: INK.line, values: ms.map((m: any) => m.selic) },
      { color: INK.focus, dash: "3 3", values: ms.map((m: any) => m.focus) }], d.selic),
    legend([[t("Selic implícita (DI1)", "Implied Selic (DI1)"), INK.line], [t("Focus (mediana)", "Focus (median)"), INK.focus, "3 3"], [t("Selic hoje", "Selic today"), INK.base, "4 3"]]),
    table(ms, cols, { numbered: true }),
    el("div", { class: "note" }, t(
      "Bootstrap do DI1 (DU/252): CDI em degraus nas datas de efetivação do Copom, a partir do CDI de hoje; cada reunião resolvida com o último vencimento líquido antes da seguinte (⊕ = reuniões entre vencimentos líquidos, passos iguais). Sem ajuste de prêmio a termo. Probabilidades: divisão linear entre os dois múltiplos de 25 bp vizinhos.",
      "DI1 bootstrap (DU/252): CDI steps on Copom effective dates from today's CDI; each meeting solved with the last liquid maturity before the next (⊕ = meetings between liquid maturities, equal steps). No term-premium adjustment. Odds: linear split between the two neighbouring 25 bp multiples.")),
    el("div", { class: "sect" }, t("Vértices DI1 (até 24)", "DI1 vertices (up to 24)")),
    table(d.vertices, vcols));
  v.setExport(() => tableExport(`wirp_br_${d.session}`, ms, cols.map((c) => (c.key === "probs" ? { ...c, raw: (r: any) => (r.probs ? `${r.probs.lo}:${r.probs.p_lo.toFixed(3)} ${r.probs.hi}:${r.probs.p_hi.toFixed(3)}` : null) } : c))));
  v.status({ source: d.source, event: d.session, ingested: d.ingested_at, base: t("Selic implícita % a.a.; Δ em bp", "implied Selic % p.a.; Δ in bp"),
             ...sourceBadge(d.source, d.ingested_at, 60 * 24, d.stale) });
}

function renderWirpUS(v: View, d: any) {
  const ms = d.meetings;
  const cols: Col<any>[] = [
    { key: "decision", label: t("Reunião (decisão)", "Meeting (decision)"), fmt: (x, r) => `${date(x)}${r.sep ? " *" : ""}${r.today ? ` · ${t("hoje", "today")}` : ""}`,
      title: (r) => (r.sep ? t("* com projeções econômicas (SEP)", "* with economic projections (SEP)") : undefined) },
    { key: "rate", label: t("EFFR implícita", "Implied EFFR"), num: true, fmt: (x) => rate(x, 3), title: (r) => `${t("antes", "before")} ${num(r.start_rate, 3)}%` },
    { key: "delta_bp", label: t("Δ reunião (bp)", "Δ meeting (bp)"), num: true, heat: true, fmt: (x) => sNum(x) },
    { key: "probs", label: t("Probabilidades (25 bp)", "Odds (25 bp)"), raw: (r) => r.probs?.p_hi, fmt: (p) => probCell(p) },
    { key: "cum_bp", label: t("Δ acum. (bp)", "Cum. Δ (bp)"), num: true, fmt: (x) => sNum(x), cls: (x) => signClass(x) },
    { key: "implied_mid", label: t("Meio da faixa impl.", "Implied range mid"), num: true, fmt: (x) => rate(x, 3),
      headTitle: t("Ponto médio da faixa-alvo atual + Δ acumulada", "Current target-range midpoint + cumulative Δ") },
    { key: "contract", label: t("Contrato", "Contract"), fmt: (x, r) => (x ? `${x.replace(".CBT", "")} (${r.method === "next" ? t("mês seguinte", "next month") : t("mesmo mês", "same month")})` : null) },
  ];
  const ccols: Col<any>[] = [
    { key: "month", label: t("Mês", "Month"), fmt: (x) => month(x) }, { key: "symbol", label: t("Contrato", "Contract") },
    { key: "price", label: t("Preço", "Price"), num: true, fmt: (x) => num(x, 3) },
    { key: "implied", label: t("EFFR média impl.", "Implied avg EFFR"), num: true, fmt: (x) => rate(x, 3) },
    { key: "chg_bp", label: t("Δ dia (bp)", "Δ day (bp)"), num: true, fmt: (x) => sNum(x), cls: (x) => signClass(x) },
    { key: "volume", label: t("Contratos", "Contracts"), num: true, fmt: (x) => (x == null ? "—" : big(x)) },
    { key: "meeting", label: "FOMC", fmt: (x) => (x ? date(x) : t("sem reunião", "no meeting")), cls: (x) => (x ? "" : "muted") },
  ];
  const errs = Object.entries(d.errors ?? {});
  const xs = ms.map((m: any) => month(m.decision.slice(0, 7)));
  fill(v.body,
    el("div", { class: "mk-info" },
      d.target ? kv(t("Faixa-alvo", "Target range"), `${num(d.target.lo, 2)}–${num(d.target.hi, 2)}%`, `FRED DFEDTARL/DFEDTARU · ${date(d.target.date)}`) : null,
      kv(t("Âncora", "Anchor"), `${num(d.r0, 2)}%`, d.anchor), d.effr ? kv("EFFR", rate(d.effr.value), `FRED DFF · ${date(d.effr.date)}`) : null),
    ms.length ? stepChart(xs, [{ color: INK.line, values: ms.map((m: any) => m.rate) }], d.r0) : null,
    ms.length ? legend([[t("EFFR implícita após a reunião", "Implied EFFR after the meeting"), INK.line], [t("âncora (hoje)", "anchor (today)"), INK.base, "4 3"]]) : null,
    ms.length ? table(ms, cols, { numbered: true }) : el("div", { class: "empty" }, t("Nenhuma reunião do FOMC coberta pelos contratos cotados", "No FOMC meeting covered by the quoted contracts")),
    el("div", { class: "note" }, t(
      "Futuros de fed funds de 30 dias liquidam em 100 − média da EFFR do mês. Mês com reunião no dia d de N: média = d/N × taxa anterior + (N−d)/N × nova taxa; mês sem reunião reancora a cadeia; reunião nos últimos 10 dias usa o mês seguinte (convenção do FedWatch). Preços com atraso de minutos (brapi). Probabilidades: divisão linear entre os dois múltiplos de 25 bp vizinhos.",
      "30-day fed funds futures settle at 100 − the month's average EFFR. Meeting on day d of N: average = d/N × old rate + (N−d)/N × new rate; a month without a meeting re-anchors the chain; a meeting in the last 10 days uses the next month (FedWatch convention). Prices minutes delayed (brapi). Odds: linear split between the two neighbouring 25 bp multiples.")),
    errs.length ? el("div", { class: "note" }, errs.map(([k, e]) => `${k}: ${e}`).join(" · ")) : null,
    el("div", { class: "sect" }, t("Contratos ZQ (CME)", "ZQ contracts (CME)")),
    table(d.contracts, ccols));
  v.setExport(() => tableExport("wirp_us", ms, cols.map((c) => (c.key === "probs" ? { ...c, raw: (r: any) => (r.probs ? `${r.probs.lo}:${r.probs.p_lo.toFixed(3)} ${r.probs.hi}:${r.probs.p_hi.toFixed(3)}` : null) } : c))));
  v.status({ source: d.source, ingested: d.ingested_at, base: t("EFFR implícita % a.a.; Δ em bp", "implied EFFR % p.a.; Δ in bp"), ...sourceBadge(d.source, d.ingested_at, 10, d.stale) });
}

// ------------------------------------------------------------------ SWAP
register({
  name: "SWAP",
  title: ["Taxas de swap", "Swap rates monitor"],
  aliases: ["USSW", "SWYC"],
  usage: "SWAP",
  help: [
    "Taxas de swap por prazo. Brasil: DI × pré e DI × IPCA (cupom real) das Taxas de Mercado para Swaps da B3 (arquivo diário TS da Pesquisa por Pregão), em prazos padrão de dias corridos (1M … 30A), com inflação implícita e variação em bp contra o pregão anterior, 1 semana e 1 mês antes (cada um do seu próprio arquivo). Prazos que não são vértices do arquivo são interpolados flat-forward em dias úteis (em itálico). Se nenhum arquivo da B3 puder ser lido, a curva pré é derivada dos ajustes de DI1 e rotulada assim (só Δ 1 dia). EUA: rendimentos par dos Treasuries (CSV oficial do Tesouro) com Δ 1D/1S/1M/1A — não há curva gratuita de swaps em dólar (SOFR OIS; as taxas ICE saíram do FRED em 2022), então a SOFR overnight (FRED) aparece como referência da ponta flutuante.",
    "Swap rates by tenor. Brazil: DI × pré and DI × IPCA (real coupon) from B3's Market Rates for Swaps (the daily TS file of the Pesquisa por Pregão), at standard calendar-day tenors (1M … 30Y), with implied inflation and bp changes vs the previous session, 1 week and 1 month earlier (each from its own file). Tenors that are not file vertices are interpolated flat-forward on business days (in italics). If no B3 file can be read, the pré curve is derived from DI1 settlements and labelled so (1-day Δ only). US: Treasury par yields (official Treasury CSV) with 1D/1W/1M/1Y Δ — there is no free USD swap curve (SOFR OIS; ICE swap rates left FRED in 2022), so SOFR overnight (FRED) is shown as the floating-leg reference.",
  ],
  async render(v) {
    v.tool.replaceChildren(chip("CURVE BR", false, () => v.run("CURVE BR")), chip("CURVE US", false, () => v.run("CURVE US")),
      chip("WIRP", false, () => v.run("WIRP")), chip("YIELDS", false, () => v.run("YIELDS")));
    loading(v, "B3 · US Treasury");
    try {
      const d = await api("/api/swap", { signal: v.signal });
      const br = d.br, us = d.us;
      const bpCol = (k: string, when?: string | null): Col<any> => ({ key: `d${k}`, label: `Δ ${k} (bp)`, num: true, heat: true, fmt: (x) => sNum(x),
        headTitle: when ? `${t("contra", "vs")} ${date(when)}` : t("sem sessão de comparação", "no comparison session") });
      const brCols: Col<any>[] = [
        { key: "tenor", label: t("Prazo", "Tenor"), fmt: (x, r) => t(x, r.tenor_en),
          title: (r) => `${r.dc} ${t("dias corridos", "calendar days")} · ${r.du ?? "—"} DU${r.interp ? ` · ${t("interpolado", "interpolated")}` : ""}` },
        { key: "pre", label: t("DI × pré", "DI × pré"), num: true, fmt: (x) => rate(x, 3), cls: (_, r) => (r.interp ? "m2-interp" : "") },
        ...(["1D", "1W", "1M"] as const).map((k) => bpCol(k, br?.compare?.[k])),
        { key: "real", label: t("DI × IPCA (real)", "DI × IPCA (real)"), num: true, fmt: (x) => rate(x, 2) },
        { key: "bei", label: t("Inflação implícita", "Breakeven"), num: true, fmt: (x) => rate(x, 2) },
      ];
      const usCols: Col<any>[] = [
        { key: "tenor", label: t("Prazo", "Tenor") },
        { key: "now", label: us ? date(us.date) : t("Hoje", "Today"), num: true, fmt: (x) => rate(x, 2) },
        ...(["1D", "1W", "1M", "1Y"] as const).map((k) => bpCol(k, us?.compare?.[k])),
      ];
      const errs = Object.entries(d.errors ?? {});
      fill(v.body,
        el("div", { class: "sect" }, br?.method === "di1"
          ? t("Brasil — curva pré derivada do DI1 (arquivo de swaps da B3 indisponível)", "Brazil — pré curve derived from DI1 (B3 swap file unavailable)")
          : t("Brasil — Taxas de Mercado para Swaps (B3)", "Brazil — Market Rates for Swaps (B3)")),
        br ? el("div", { class: "mk-info" },
          kv(t("Pregão", "Session"), date(br.date)), kv(t("Fonte", "Source"), br.source),
          kv(t("Base", "Basis"), t("% a.a., 252 dias úteis", "% p.a., 252 business days"))) : null,
        br ? table(br.tenors, brCols, { numbered: true }) : el("div", { class: "empty" }, t("Curva brasileira indisponível", "Brazilian curve unavailable")),
        el("div", { class: "sect" }, t("EUA — Treasuries, rendimento par", "US — Treasury par yields")),
        us ? el("div", { class: "mk-info" },
          kv(t("Data", "Date"), date(us.date)), kv(t("Fonte", "Source"), us.source ?? "—"),
          us.sofr ? kv("SOFR", rate(us.sofr.value), `FRED SOFR · ${date(us.sofr.date)} · Δ ${sNum(us.sofr.d1D)} bp`) : null) : null,
        us ? table(us.tenors, usCols, { numbered: true, onRow: () => v.run("CURVE US") }) : el("div", { class: "empty" }, t("Curva dos EUA indisponível", "US curve unavailable")),
        el("div", { class: "note" }, t(
          "B3: arquivo TaxaSwap (Pesquisa por Pregão), uma sessão por arquivo; prazos em dias corridos, taxa base 252; inflação implícita = (1 + pré)/(1 + real) − 1 (curta ponta do DI × IPCA distorcida pela sazonalidade do IPCA). Não há fonte gratuita de swaps em dólar (SOFR OIS): os Treasuries par são a curva de referência.",
          "B3: TaxaSwap file (Pesquisa por Pregão), one session per file; calendar-day tenors, 252-day basis; breakeven = (1 + pré)/(1 + real) − 1 (short-end DI × IPCA distorted by IPCA seasonality). There is no free USD swap source (SOFR OIS): Treasury par yields are the reference curve.")),
        Object.keys(br?.compare_errors ?? {}).length ? el("div", { class: "note" }, `${t("Sem comparação", "No comparison")}: ${Object.entries(br.compare_errors).map(([k, e]) => `${k} (${e})`).join(" · ")}`) : null,
        errs.length ? el("div", { class: "note" }, errs.map(([k, e]) => `${k}: ${e}`).join(" · ")) : null);
      v.setExport((): ExportData => ({ name: `swap_${br?.date ?? us?.date ?? "na"}`,
        header: ["regiao", "prazo", "dias_corridos", "du", "taxa", "d1D_bp", "d1W_bp", "d1M_bp", "d1Y_bp", "real", "inflacao_implicita"],
        rows: [...(br?.tenors ?? []).map((r: any) => ["BR", r.tenor, r.dc, r.du, r.pre, r.d1D, r.d1W, r.d1M, null, r.real, r.bei]),
               ...(us?.tenors ?? []).map((r: any) => ["US", r.tenor, null, null, r.now, r.d1D, r.d1W, r.d1M, r.d1Y, null, null])] }));
      v.status({ source: [br?.source, us?.source].filter(Boolean).join(" · "), event: br?.date ?? us?.date, ingested: br?.ingested_at ?? us?.ingested_at,
                 base: t("% a.a.; Δ em pontos-base", "% p.a.; Δ in basis points"), ...sourceBadge(br?.source, br?.ingested_at, 60 * 24 * 3, br?.stale || us?.stale) });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ CENB
register({
  name: "CENB",
  title: ["Bancos centrais — Copom e FOMC", "Central banks — Copom and FOMC"],
  aliases: ["FOMC", "FED", "COPOM"],
  usage: "CENB",
  help: [
    "Central de documentos de política monetária. Copom (BCB): Selic atual, próximas reuniões (número, datas, decisão às 18h30, ata prevista na terça seguinte às 8h, mediana Focus) e decisões recentes com o comunicado e a ata para ler aqui mesmo (texto do site do BCB) e o PDF da ata. FOMC (Fed): faixa-alvo atual (FRED), próximas reuniões (* = com projeções; ata prevista ≈ 3 semanas depois, estimativa) e reuniões recentes com links para comunicado (HTML/PDF), nota de implementação, coletiva, projeções e ata (com a data de divulgação), lidos da página de calendário do Fed. Links fixos para as páginas principais de cada banco. Documentos externos abrem no navegador do sistema (o visualizador interno só aceita CVM/SEC).",
    "Monetary-policy document hub. Copom (BCB): current Selic, upcoming meetings (number, dates, 18:30 decision, minutes due the following Tuesday at 08:00, Focus median) and recent decisions with the statement and minutes readable right here (BCB site text) plus the minutes PDF. FOMC (Fed): current target range (FRED), upcoming meetings (* = with projections; minutes due ≈ 3 weeks later, an estimate) and recent meetings with links to the statement (HTML/PDF), implementation note, press conference, projections and minutes (with release date), read from the Fed's calendar page. Fixed links to each bank's main pages. External documents open in the system browser (the internal viewer only takes CVM/SEC).",
  ],
  async render(v) {
    v.tool.replaceChildren(chip("CAL", false, () => v.run("CAL")), chip("FOCUS COPOM", false, () => v.run("FOCUS COPOM")),
      chip("WIRP BR", false, () => v.run("WIRP BR")), chip("WIRP US", false, () => v.run("WIRP US")),
      chip("SERIES SGS:432", false, () => v.run("SERIES SGS:432 5Y")));
    loading(v, "BCB · Federal Reserve");
    try {
      const d = await api("/api/cenb", { signal: v.signal });
      renderCenb(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

function renderCenb(v: View, d: any) {
  const back = () => renderCenb(v, d);
  const doc = (label: string, url: string | undefined, title?: string) => (url
    ? el("button", { class: "chip m2-doc", title: title ?? url, onclick: (e: Event) => { e.stopPropagation(); openLink(v, url, back); } }, label) : null);
  const read = (label: string, kind: string, n: number) => el("button", { class: "chip m2-doc", title: t("Ler aqui (texto do BCB)", "Read here (BCB text)"),
    onclick: (e: Event) => { e.stopPropagation(); readCopom(v, kind, n, back); } }, label);
  const links = (ls: any[]) => el("div", { class: "m2-links" }, ...ls.map((l) => doc(`${t(l.pt, l.en)} ↗`, l.url)));
  const c = d.copom, f = d.fomc;
  const cUp: Col<any>[] = [
    { key: "meeting", label: "Nº", fmt: (x, r) => (x ? `${x}ª` : r.key), title: (r) => r.key },
    { key: "start", label: t("Datas", "Dates"), fmt: (x, r) => `${date(x)} – ${date(r.decision)}` },
    { key: "minutes_due", label: t("Ata prevista", "Minutes due"), fmt: (x) => `${date(x)} 08:00` },
    { key: "focus", label: t("Focus (Selic)", "Focus (Selic)"), num: true, fmt: (x) => rate(x) },
  ];
  const cRec: Col<any>[] = [
    { key: "meeting", label: "Nº", fmt: (x) => (x ? `${x}ª` : "—") },
    { key: "date", label: t("Decisão", "Decision"), fmt: (x) => date(x) },
    { key: "selic", label: "Selic", num: true, fmt: (x) => rate(x), title: (r) => r.title },
    { key: "chg_bp", label: "Δ bp", num: true, fmt: (x) => sNum(x, 0), cls: (x) => signClass(x) },
    { key: "docs", label: t("Documentos", "Documents"), raw: () => null,
      fmt: (_x, r) => (r.meeting ? el("span", {}, read(t("Comunicado", "Statement"), "comunicado", r.meeting),
        r.has_minutes ? read(t("Ata", "Minutes"), "ata", r.meeting) : null) : null) },
    { key: "minutes_published", label: t("Ata publicada", "Minutes out"), fmt: (x) => (x ? date(x) : "—") },
  ];
  const fUp: Col<any>[] = [
    { key: "start", label: t("Datas", "Dates"), fmt: (x, r) => `${date(x)} – ${date(r.end)}${r.sep ? " *" : ""}`,
      title: (r) => (r.sep ? t("* com projeções econômicas (SEP)", "* with economic projections (SEP)") : undefined) },
    { key: "end", label: t("Decisão", "Decision"), fmt: (x) => `${date(x)} 14:00 ET` },
    { key: "minutes_due", label: t("Ata prevista", "Minutes due"), fmt: (x) => `≈ ${date(x)}`, headTitle: t("Estimativa: 3 semanas após a decisão", "Estimate: 3 weeks after the decision") },
  ];
  const fRec: Col<any>[] = [
    { key: "end", label: t("Decisão", "Decision"), fmt: (x, r) => `${date(x)}${r.sep ? " *" : ""}` },
    { key: "docs", label: t("Documentos", "Documents"), raw: () => null,
      fmt: (_x, r) => el("span", {}, doc(t("Comunicado", "Statement"), r.statement), doc("PDF", r.statement_pdf),
        doc(t("Implementação", "Implementation"), r.implementation), doc(t("Coletiva", "Press conf."), r.press),
        doc(t("Projeções", "Projections"), r.projections), doc(t("Ata", "Minutes"), r.minutes), doc(t("Ata PDF", "Minutes PDF"), r.minutes_pdf)) },
    { key: "minutes_released", label: t("Ata divulgada", "Minutes out"), fmt: (x) => (x ? date(x) : "—") },
  ];
  const nextC = c.upcoming[0], nextF = f.upcoming[0];
  const errs = Object.entries(d.errors ?? {});
  fill(v.body,
    el("div", { class: "cols" },
      el("div", {},
        el("div", { class: "sect" }, flagged("BR", t("Copom — Banco Central do Brasil", "Copom — Banco Central do Brasil"))),
        el("div", { class: "mk-info" },
          c.selic ? kv(t("Selic meta", "Selic target"), rate(c.selic.value), `SGS 432 · ${date(c.selic.date)}`) : null,
          nextC ? kv(t("Próxima decisão", "Next decision"), `${date(nextC.decision)} 18:30`) : null),
        el("div", { class: "sect" }, t("Próximas reuniões", "Upcoming meetings")),
        c.upcoming.length ? table(c.upcoming, cUp) : el("div", { class: "empty" }, t("Calendário indisponível", "Calendar unavailable")),
        el("div", { class: "sect" }, t("Decisões recentes", "Recent decisions")),
        c.recent.length ? table(c.recent, cRec) : el("div", { class: "empty" }, t("Comunicados indisponíveis", "Statements unavailable")),
        links(c.links)),
      el("div", {},
        el("div", { class: "sect" }, flagged("US", t("FOMC — Federal Reserve", "FOMC — Federal Reserve"))),
        el("div", { class: "mk-info" },
          f.target ? kv(t("Faixa-alvo", "Target range"), `${num(f.target.lo, 2)}–${num(f.target.hi, 2)}%`, `FRED · ${date(f.target.date)}`)
            : kv(t("Faixa-alvo", "Target range"), "—", t("Requer FRED_API_KEY (SOURCES)", "Needs FRED_API_KEY (SOURCES)")),
          nextF ? kv(t("Próxima decisão", "Next decision"), `${date(nextF.end)} 14:00 ET`) : null),
        el("div", { class: "sect" }, t("Próximas reuniões", "Upcoming meetings")),
        f.upcoming.length ? table(f.upcoming, fUp) : el("div", { class: "empty" }, t("Calendário indisponível", "Calendar unavailable")),
        el("div", { class: "sect" }, t("Reuniões recentes", "Recent meetings")),
        f.recent.length ? table(f.recent, fRec) : el("div", { class: "empty" }, t("Documentos indisponíveis", "Documents unavailable")),
        links(f.links))),
    el("div", { class: "note" }, t(
      "Comunicado e ata do Copom: texto do site do BCB exibido aqui; PDF da ata e documentos do Fed abrem no navegador do sistema. Ata do FOMC prevista ≈ 3 semanas após a decisão (estimativa).",
      "Copom statement and minutes: BCB site text shown here; the minutes PDF and Fed documents open in the system browser. FOMC minutes due ≈ 3 weeks after the decision (estimate).")),
    errs.length ? el("div", { class: "note" }, errs.map(([k, e]) => `${k}: ${e}`).join(" · ")) : null);
  v.subtitle("Copom · FOMC");
  v.setExport((): ExportData => ({ name: "bancos_centrais_reunioes", header: ["banco", "inicio", "decisao", "ata_prevista", "focus_selic"],
    rows: [...c.upcoming.map((r: any) => ["Copom", r.start, r.decision, r.minutes_due, r.focus]),
           ...f.upcoming.map((r: any) => ["FOMC", r.start, r.end, r.minutes_due, null])] }));
  v.status({ source: "BCB · Federal Reserve", ingested: c.ingested_at ?? f.ingested_at, base: t("clique = ler / abrir documento", "click = read / open document"),
             ...sourceBadge("BCB", c.ingested_at, 60 * 12, c.stale || f.stale) });
}

async function readCopom(v: View, kind: string, n: number, back: () => void) {
  loading(v, "BCB");
  try {
    const d = await api(`/api/cenb/copom/${kind}/${n}`, { signal: v.signal });
    const label = kind === "ata" ? t("Ata", "Minutes") : t("Comunicado", "Statement");
    fill(v.body,
      el("div", { class: "mk-info" },
        el("button", { class: "btn sm", onclick: back }, t("◂ Voltar", "◂ Back")),
        kv(label, `${n}ª ${t("reunião", "meeting")}`), kv(t("Decisão", "Decision"), date(d.date)),
        d.published ? kv(t("Publicada", "Published"), date(d.published)) : null,
        d.pdf ? el("button", { class: "btn sm", onclick: () => openLink(v, d.pdf, () => readCopom(v, kind, n, back)) }, "PDF ↗") : null,
        el("button", { class: "btn sm", onclick: () => window.open(d.url, "_blank", "noopener") }, t("Copom no BCB ↗", "Copom at BCB ↗"))),
      el("div", { class: "m2-reader" },
        el("h3", {}, d.title),
        ...d.blocks.map((b: any) => (b.h ? el("h3", {}, b.text) : el("p", {}, b.text))),
        d.blocks.length ? null : el("div", { class: "empty" }, t("Sem texto na fonte", "No text at the source"))));
    v.subtitle(`${label} ${n}ª`);
    v.setExport((): ExportData => ({ name: `copom_${kind}_${n}`, header: ["paragrafo"], rows: d.blocks.map((b: any) => [b.text]) }));
    v.status({ source: d.source, event: d.date, published: d.published, ingested: d.ingested_at, base: t("texto do site do BCB", "BCB site text"),
               ...sourceBadge(d.source, d.ingested_at, 60 * 24 * 30, d.stale) });
  } catch (e) {
    showError(v, e);
  }
}
