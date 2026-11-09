// FH: FactSet financial highlights — annual actuals and broker-majority consensus estimates, in the FA screen's layout:
// red bar (96 Actions, 98 Settings), a field line with the Actuals / Estimates pickers, numbered tabs (1–5) for the
// sections, blue sub-tabs (11 Values, 12 YoY %), a chart icon per line. Every choice is a tail token, so the panel
// keeps it: N<actual years>, E<estimate years>, INC|BS|CF|RAT, YOY.
// Display only (licence): no export, no SNAP, nothing saved; the worker keeps it in memory (factset.py).
import { register } from "../command";
import { big, num, t } from "../format";
import { type MenuItem } from "../menus";
import { head, menuAct, numberKeys, pickField, redBar, subsRow, tabsRow } from "../screen";
import { el, emptyState, loading, showError } from "../ui";
import { fsHighlights, fsNotice, fsSupported, type FsHighlights, type FsRow } from "./factsetkit";
import "./fin.css";
import "./factset.css";

const DEF_A = 5;
const DEF_E = 3;
const A_CHOICES = [3, 5, 8, 10, 15];
const E_CHOICES = [0, 1, 2, 3, 4, 5];

type Sec = "inc" | "bs" | "cf" | "rat";
const TABS: [tok: string, sec: Sec | null, pt: string, en: string][] = [
  ["", null, "Destaques", "Highlights"],
  ["INC", "inc", "Resultado", "Income"],
  ["BS", "bs", "Balanço", "Balance Sheet"],
  ["CF", "cf", "Fluxo de caixa", "Cash Flow"],
  ["RAT", "rat", "Indicadores", "Ratios"],
];
const SEC_LABEL: Record<Sec, [string, string]> = { inc: ["Resultado", "Income statement"], bs: ["Balanço", "Balance sheet"],
  cf: ["Fluxo de caixa", "Cash flow"], rat: ["Indicadores", "Ratios"] };

/** Section of each row, from FactSet's row order (company and bank layouts differ). */
function sections(rows: FsRow[]): Sec[] {
  let cur: Sec = "inc";
  return rows.map((r) => {
    if (cur === "inc" && (r.key === "cash_st_inv" || r.key === "total_assets")) cur = "bs";
    if ((cur === "inc" || cur === "bs") && r.key === "net_operating_cash_flow") cur = "cf";
    if (cur !== "inc" && cur !== "rat" && (r.unit === "pct" || r.unit === "x" || r.unit === "days")) cur = "rat";
    return cur;
  });
}

function shown(r: FsRow, x: number | null): string {
  if (x == null) return "";
  switch (r.unit) {
    case "money": return num(x / 1e6, 1);
    case "pct": return num(x * 100, 1);
    case "per_share": case "x": return num(x, 2);
    case "days": return num(x, 1);
    default: return big(x, 1);
  }
}
/** Year-over-year change of a value line (percentage points for % lines). */
function yoy(r: FsRow, i: number): number | null {
  const a = r.values[i], b = i > 0 ? r.values[i - 1] : null;
  if (a == null || b == null) return null;
  if (r.unit === "pct") return (a - b) * 100;
  return b ? ((a - b) / Math.abs(b)) * 100 : null;
}
const unitNote = (r: FsRow, cur: string) => r.unit === "pct" ? "%" : r.unit === "x" ? "x" : r.unit === "days" ? t("dias", "days")
  : r.unit === "per_share" ? `${cur}/${t("ação", "sh")}` : r.unit === "money_unit" ? cur : t(`${cur} milhões`, `${cur} millions`);

const chartIcon = () => {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 12 11"); svg.setAttribute("width", "12"); svg.setAttribute("height", "11"); svg.setAttribute("aria-hidden", "true");
  for (const [x, h] of [[1, 4], [4.5, 7], [8, 9.5], [0, 1]]) {
    const r = document.createElementNS(ns, "rect");
    r.setAttribute("x", String(x)); r.setAttribute("y", String(h === 1 ? 10 : 10 - h)); r.setAttribute("width", h === 1 ? "12" : "2.6"); r.setAttribute("height", String(h));
    svg.append(r);
  }
  return svg;
};

/** A line's values as bars (estimate years in the estimate colour), in FA's pop-up. */
function lineChart(anchor: HTMLElement, title: string, d: FsHighlights, r: FsRow) {
  document.querySelector(".fa-pop")?.remove();
  const ns = "http://www.w3.org/2000/svg";
  const n = d.periods.length, W = Math.max(240, 40 * n + 36), H = 150, pad = 18, bw = (W - pad * 2) / n;
  const vals = r.values.map((x) => (x == null ? null : r.unit === "money" ? x / 1e6 : r.unit === "pct" ? x * 100 : x));
  const nums = vals.filter((x): x is number => x !== null);
  const hi = Math.max(0, ...nums), lo = Math.min(0, ...nums), span = hi - lo || 1;
  const y = (x: number) => pad + ((hi - x) / span) * (H - pad * 2 - 12);
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("width", String(W)); svg.setAttribute("height", String(H));
  const zero = document.createElementNS(ns, "line");
  zero.setAttribute("x1", String(pad)); zero.setAttribute("x2", String(W - pad)); zero.setAttribute("y1", String(y(0))); zero.setAttribute("y2", String(y(0)));
  zero.setAttribute("class", "fa-pz");
  svg.append(zero);
  d.periods.forEach((p, i) => {
    const x = vals[i], cx = pad + i * bw;
    if (x !== null) {
      const b = document.createElementNS(ns, "rect");
      b.setAttribute("x", String(cx + bw * 0.18)); b.setAttribute("width", String(bw * 0.64));
      b.setAttribute("y", String(Math.min(y(x), y(0)))); b.setAttribute("height", String(Math.max(1, Math.abs(y(x) - y(0)))));
      b.setAttribute("class", x < 0 ? "fa-pn" : p.kind === "estimate" ? "fh-pe" : "fa-pb");
      const tip = document.createElementNS(ns, "title");
      tip.textContent = `${p.label}${p.kind === "estimate" ? " E" : ""}: ${num(x, r.unit === "money" || r.unit === "pct" ? 1 : 2)}`;
      b.append(tip);
      svg.append(b);
    }
    const tx = document.createElementNS(ns, "text");
    tx.setAttribute("x", String(cx + bw / 2)); tx.setAttribute("y", String(H - 4)); tx.setAttribute("text-anchor", "middle");
    tx.textContent = `${p.fy ?? p.label}${p.kind === "estimate" ? "E" : ""}`;
    svg.append(tx);
  });
  const pop = el("div", { class: "fa-pop", role: "dialog", "aria-label": title },
    el("div", { class: "fa-pt" }, el("span", {}, title), el("button", { class: "fa-px", "aria-label": t("Fechar", "Close"), onclick: () => close() }, "×")),
    svg, el("div", { class: "fa-pl" }, `${unitNote(r, d.currency ?? "")} · ${t("ciano = consenso", "cyan = consensus")}`));
  document.body.append(pop);
  const ar = anchor.getBoundingClientRect(), w = pop.getBoundingClientRect();
  pop.style.left = `${Math.min(innerWidth - w.width - 6, ar.right + 6)}px`;
  pop.style.top = `${Math.min(innerHeight - w.height - 6, Math.max(4, ar.top - 10))}px`;
  const away = (e: Event) => { if (!pop.contains(e.target as Node) && e.target !== anchor && !anchor.contains(e.target as Node)) close(); };
  const esc = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
  function close() { pop.remove(); document.removeEventListener("mousedown", away, true); document.removeEventListener("keydown", esc, true); }
  setTimeout(() => { document.addEventListener("mousedown", away, true); document.addEventListener("keydown", esc, true); });
}

register({
  name: "FH",
  title: ["FactSet: destaques financeiros e consenso", "FactSet: financial highlights & consensus"],
  needsSecurity: true,
  aliases: ["FSET"],
  tails: ["INC", "BS", "CF", "RAT", "YOY"],
  usage: "<TICKER> FH",
  examples: ["PETR4 FH", "BBAS3 FH", "AAPL.US FH"],
  help: [
    "Destaques financeiros da FactSet (Overview Report Builder, sua licença), no leiaute da análise financeira: abas 1) Destaques, 2) Resultado, 3) Balanço, 4) Fluxo de caixa e 5) Indicadores; sub-abas 11) Valores e 12) Variação a/a. Os campos Realizado e Estimativas escolhem quantos anos mostrar (até 15 realizados e 5 de CONSENSO, maioria dos analistas); o ícone de cada linha abre o gráfico dela, com os anos estimados em ciano. Padronizado em GAAP/IFRS pela FactSet, na moeda da empresa; leiaute próprio para bancos. Ações B3 (PETR4) e EUA (AAPL.US). Só exibição: nada é gravado, exportado, enviado ao SNAP ou ao ASK. Requer FACTSET_USERNAME_SERIAL e FACTSET_API_KEY em SOURCES.",
    "FactSet financial highlights (Overview Report Builder, your licence) in the financial-analysis layout: tabs 1) Highlights, 2) Income, 3) Balance Sheet, 4) Cash Flow and 5) Ratios; sub-tabs 11) Values and 12) YoY change. The Actuals and Estimates fields pick how many years to show (up to 15 actual and 5 CONSENSUS years, broker majority); each line's icon charts it, estimate years in cyan. Standardised to GAAP/IFRS by FactSet, in the company's currency; banks get their own layout. B3 (PETR4) and US (AAPL.US) stocks. Display only: nothing is stored, exported, sent to SNAP or to ASK. Needs FACTSET_USERNAME_SERIAL and FACTSET_API_KEY in SOURCES.",
  ],
  async render(v) {
    const sec = v.ctx.security ?? "";
    const tails = v.ctx.tails;
    const nA = Math.min(15, Math.max(1, Number(tails.find((x) => /^N\d{1,2}$/.test(x))?.slice(1) ?? DEF_A)));
    const nE = Math.min(5, Math.max(0, Number(tails.find((x) => /^E\d$/.test(x))?.slice(1) ?? DEF_E)));
    const tabIx = Math.max(0, TABS.findIndex(([tok]) => tok && tails.includes(tok)));
    const growth = tails.includes("YOY");
    const set = (drop: (x: string) => boolean, ...add: string[]) => v.retail([...tails.filter((x) => !drop(x)), ...add]);
    const isTab = (x: string) => TABS.some(([tok]) => tok && tok === x);
    const goTab = (i: number) => set(isTab, ...(TABS[i][0] ? [TABS[i][0]] : []));
    const setA = (n: number) => set((x) => /^N\d{1,2}$/.test(x), ...(n === DEF_A ? [] : [`N${n}`]));
    const setE = (n: number) => set((x) => /^E\d$/.test(x), ...(n === DEF_E ? [] : [`E${n}`]));
    const setGrowth = (on: boolean) => set((x) => x === "YOY", ...(on ? ["YOY"] : []));
    const go = (fn: string) => () => v.run(`${sec} ${fn}`);

    const actions = (): MenuItem[] => [
      { label: t("Análise financeira CVM/SEC (FA)", "Financial analysis CVM/SEC (FA)"), run: go("FA") },
      { label: t("Comparáveis com múltiplos futuros (COMP)", "Comparables with forward multiples (COMP)"), run: go("COMP") },
      { label: t("Suas estimativas vs consenso (EST)", "Your estimates vs consensus (EST)"), run: go("EST") },
      { label: t("DCF com semente do consenso (DCF)", "DCF seeded from consensus (DCF)"), run: go("DCF") },
      { label: t("Descrição do ativo (DES)", "Security description (DES)"), run: go("DES") },
    ];
    const aItems = (): MenuItem[] => A_CHOICES.map((n) => ({ label: t(`${n} anos`, `${n} years`), checked: n === nA, run: () => setA(n) }));
    const eItems = (): MenuItem[] => E_CHOICES.map((n) => ({ label: n ? t(`${n} ${n > 1 ? "anos" : "ano"}`, `${n} year${n > 1 ? "s" : ""}`) : t("Nenhuma", "None"),
      checked: n === nE, run: () => setE(n) }));
    const settings = (): MenuItem[] => [
      ...aItems().map((m, i) => ({ ...m, head: i === 0 ? t("Anos realizados", "Actual years") : undefined })),
      ...eItems().map((m, i) => ({ ...m, sep: i === 0, head: i === 0 ? t("Anos de consenso", "Consensus years") : undefined })),
      { label: t("Variação a/a em vez de valores", "YoY change instead of values"), checked: growth, sep: true, run: () => setGrowth(!growth) },
    ];
    const acts = [menuAct(96, t("Ações", "Actions"), actions), menuAct(98, t("Configurações", "Settings"), settings, false)];
    const subs = [
      { n: 11, label: t("Valores", "Values"), on: !growth, run: () => setGrowth(false) },
      { n: 12, label: t("Variação a/a %", "YoY change %"), on: growth, run: () => setGrowth(true) },
    ];
    numberKeys(v, (n) => {
      if (n >= 1 && n <= TABS.length) return goTab(n - 1), true;
      if (n === 11 || n === 12) return subs[n - 11].run(), true;
      if (n === 96 || n === 98) return acts[n === 96 ? 0 : 1].click(), true;
      return false;
    });
    v.tabMenu?.(() => TABS.map(([, , pt, en], i): MenuItem => ({ label: `${i + 1}) ${t(pt, en)}`, checked: i === tabIx, run: () => goTab(i) })));
    const nameEl = el("span", { class: "fa-name" });
    const curText = el("span", { class: "fa-fld" }, "—");
    v.tool.replaceChildren(head(
      redBar({ sec, acts, right: [t("FactSet · Destaques financeiros", "FactSet · Financial Highlights")] }),
      el("div", { class: "fa-line" }, el("span", { class: "fa-adj", title: fsNotice() }, "FactSet"), nameEl, el("span", { class: "fa-gap" }),
        el("label", { class: "fa-lbl" }, t("Realizado", "Actuals")), pickField(String(nA), aItems, "fh-pick"),
        el("label", { class: "fa-lbl" }, t("Estimativas", "Estimates")), pickField(String(nE), eItems, "fh-pick"),
        el("label", { class: "fa-lbl" }, t("Moeda", "Currency")), el("span", { class: "fa-pick fa-cur" }, curText)),
      tabsRow(TABS.map(([, , pt, en], i) => ({ n: i + 1, label: t(pt, en), on: i === tabIx, run: () => goTab(i) }))),
      subsRow(subs)));

    if (!fsSupported(sec)) {
      return emptyState(v, `FH aceita ações B3 (PETR4) e dos EUA (AAPL.US); ${sec} não é uma delas`,
        `FH takes B3 (PETR4) and US (AAPL.US) stocks; ${sec} is neither`, ["PETR4 FH", "AAPL.US FH"]);
    }
    loading(v, "FactSet");
    try {
      // Year-over-year needs the year before the first column shown.
      const d = await fsHighlights(sec, nA + (growth ? 1 : 0), nE, v.signal);
      if (d.no_coverage || !d.rows.length) {
        return emptyState(v, `FactSet sem dados para ${d.fs_id}${d.message ? ` (${d.message})` : ""}`,
          `FactSet has no data for ${d.fs_id}${d.message ? ` (${d.message})` : ""}`);
      }
      nameEl.textContent = [d.fs_id, d.industry ? `${t("setor", "industry")} ${d.industry}` : ""].filter(Boolean).join(" · ");
      const cur = d.currency ?? "";
      curText.textContent = cur || "—";
      const from = growth ? 1 : 0; // the extra leading year only feeds the first YoY column
      const idx = d.periods.map((_, i) => i).filter((i) => i >= from);
      const isEst = d.periods.map((p) => p.kind === "estimate");
      const firstEst = isEst.indexOf(true);
      const lastAct = firstEst < 0 ? d.periods.length - 1 : firstEst - 1;
      const cls = (i: number) => [isEst[i] ? "fh-est" : "", i === firstEst ? "fh-e1" : "", i === lastAct ? "fa-cur" : ""].filter(Boolean).join(" ");
      const secs = sections(d.rows);
      const want = TABS[tabIx][1];
      const lines = d.rows.map((r, i) => ({ r, s: secs[i] })).filter((x) => !want || x.s === want);
      const hdr = growth ? t("Variação a/a (%; p.p. nas margens)", "YoY change (%; pp for margins)")
        : t(`Em milhões de ${cur} exceto por ação, %, x e dias`, `In Millions of ${cur} except Per Share, %, x and days`);
      const head1 = el("tr", {}, el("th", { class: "fa-lc", colspan: "2" }, hdr),
        ...idx.map((i) => el("th", { class: cls(i) }, d.periods[i].fy ? `FY ${d.periods[i].fy}${isEst[i] ? "E" : ""}` : d.periods[i].label)));
      const head2 = el("tr", {}, el("th", { class: "fa-lc", colspan: "2" }, t("Exercício encerrado em", "12 Months Ending")),
        ...idx.map((i) => el("th", { class: cls(i), title: isEst[i] ? t("Consenso (maioria dos analistas)", "Consensus (broker majority)") : undefined },
          `${d.periods[i].label}${isEst[i] ? ` · ${t("est.", "est.")}` : ""}`)));
      const trs: HTMLElement[] = [];
      let lastSec: Sec | null = null;
      for (const { r, s } of lines) {
        if (s !== lastSec) {
          lastSec = s;
          trs.push(el("tr", { class: "fa-s" }, el("td", { class: "fa-ic" }), el("td", { class: "fa-lb" }, t(...SEC_LABEL[s])), ...idx.map((i) => el("td", { class: cls(i) }))));
        }
        const icon = r.values.some((x) => x != null) ? el("button", { class: "fa-chart", title: t("Gráfico desta linha", "Chart this line"),
          onclick: (e: Event) => { e.stopPropagation(); lineChart(e.currentTarget as HTMLElement, `${d.fs_id} · ${r.label}`, d, r); } }, chartIcon()) : null;
        trs.push(el("tr", { class: r.unit === "pct" ? "fa-g" : "fa-a" },
          el("td", { class: "fa-ic" }, icon),
          el("td", { class: "fa-lb", title: `${r.label} (${unitNote(r, cur)})` }, r.label),
          ...idx.map((i) => {
            if (!growth) return el("td", { class: cls(i) }, shown(r, r.values[i]));
            const g = yoy(r, i);
            return el("td", { class: `${cls(i)} ${g == null ? "" : g >= 0 ? "fh-up" : "fh-down"}` }, g == null ? "" : `${g > 0 ? "+" : ""}${num(g, 1)}`);
          })));
      }
      const tbl = el("table", { class: "fa-grid fh-grid" }, el("thead", {}, head1, head2), el("tbody", {}, ...trs));
      v.body.replaceChildren(el("div", { class: "fa-wrap" },
        el("div", { class: "fa-scroll" }, el("div", { class: "fa-zoomed" }, tbl)),
        el("div", { class: "fa-foot fh-foot" },
          el("span", { class: "fh-notice" }, fsNotice()), el("span", { class: "fa-gap" }),
          el("span", {}, [...(d.notes ?? []), (d.sources ?? []).join(", ")].filter(Boolean).join(" · ")))));
      v.subtitle(`${d.fs_id} · ${cur}`);
      // No v.setExport: FactSet data is display-only (no CSV/TSV/SNAP).
      v.status({ source: "FactSet", ingested: d.fetched_at, base: t(`${cur} milhões · anual · consenso = maioria`, `${cur} millions · annual · consensus = broker majority`),
                 badge: "fresh", badgeText: t("não gravado", "not stored") });
    } catch (e) {
      showError(v, e);
    }
  },
});
