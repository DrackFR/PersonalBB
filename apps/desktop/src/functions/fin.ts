// FIN — financial analysis (reference: the "Financials" screen): the screen toolbar (Actions · Output · Settings, keys
// 96–98, "Financial Analysis" at the right), the company line with Periods / periodicity / Currency fields, the
// statement tabs as a segmented control (keys 1–5) with the unit note at the right, the sub-tabs (keys 11…), the
// statement table (period and date header rows, a chart icon on every line, hairlines between blocks, detail lines
// indented and muted), the key metrics under Key Stats, and the paging and zoom bar at the bottom. Figures are the
// as-filed CVM DFP/ITR (Brazil) or SEC XBRL (US) statements.
import { apiContract, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import { closeMenu, type MenuItem } from "../menus";
import { head, menuAct, pickField, redBar, subsRow, tabsRow } from "../screen";
import { securityHeader } from "../shell/sechead";
import type { ExportData } from "../types";
import { downloadCsv, el, emptyState, loading, showError, sourceBadge, toast, toTsv } from "../ui";
import "./fin.css";

type Tab = "KEY" | "DRE" | "BS" | "DFC" | "RAT";
const TABS: [Tab, string, string][] = [
  ["KEY", "Destaques", "Key Stats"], ["DRE", "DRE", "I/S"], ["BS", "Balanço", "B/S"], ["DFC", "DFC", "C/F"], ["RAT", "Indicadores", "Ratios"],
];
/** Ratio sub-tabs: row codes from the worker's ratio engine (m margins, r returns, d debt, l liquidity, v valuation). */
const RAT_GROUPS: [string, string, string, RegExp][] = [
  ["RENT", "Rentabilidade", "Profitability", /^[mr]/], ["CRED", "Crédito e liquidez", "Credit & liquidity", /^[dl]/],
  ["VALU", "Valuation", "Valuation", /^v/],
];
const ZOOM_KEY = "pbb.fin.zoom";

interface St {
  doc: "DFP" | "ITR"; tab: Tab; year?: string; n?: number; depth: number; filed: boolean; group: string;
  delta: boolean; codes: boolean; us: boolean;
}

function parse(tails: string[], us: boolean): St {
  const tab: Tab = tails.includes("KEY") ? "KEY" : tails.includes("DRE") ? "DRE" : tails.some((x) => x === "BS" || x === "BPA" || x === "BPP")
    ? "BS" : tails.includes("DFC") ? "DFC" : tails.includes("RAT") ? "RAT" : "KEY";
  const n = Number(tails.find((x) => /^N\d{1,2}$/.test(x))?.slice(1) ?? 0);
  return {
    doc: tails.includes("Q") ? "ITR" : "DFP", tab, year: tails.find((x) => /^\d{4}$/.test(x)), n: n > 0 ? n : undefined,
    depth: Number(tails.find((x) => /^D[1-4]$/.test(x))?.slice(1) ?? 3),
    // "As reported" is the filed document (current vs prior column); the US source has only the period series.
    filed: tails.includes("FILED") && !us && (tab === "DRE" || tab === "BS" || tab === "DFC"),
    group: RAT_GROUPS.find((g) => tails.includes(g[0]))?.[0] ?? "RENT",
    delta: tails.includes("DELTA"), codes: tails.includes("COD"), us,
  };
}

/** One line of the grid: a statement account, a section heading / total (balance sheet and cash flow put the total
 *  of each section under its lines, as the terminal does), or a blank line between groups. */
interface Line {
  key: string; code: string; label: string; level: number; kind: "row" | "sec" | "tot" | "sep";
  values: Record<string, number | null>; unit?: string; sub?: boolean; decimals?: number; plus?: boolean;
  kids: number; parent?: string;
}

const readZoom = () => { try { return Math.min(200, Math.max(50, Number(localStorage.getItem(ZOOM_KEY)) || 100)); } catch { return 100; } };
const saveZoom = (z: number) => { try { localStorage.setItem(ZOOM_KEY, String(z)); } catch { /* private window */ } };

const chartIcon = () => {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 12 11");
  svg.setAttribute("width", "12");
  svg.setAttribute("height", "11");
  svg.setAttribute("aria-hidden", "true");
  for (const [x, h] of [[1, 4], [4.5, 7], [8, 9.5]]) {
    const r = document.createElementNS(ns, "rect");
    r.setAttribute("x", String(x)); r.setAttribute("y", String(10 - h)); r.setAttribute("width", "2.6"); r.setAttribute("height", String(h));
    svg.append(r);
  }
  const base = document.createElementNS(ns, "rect");
  base.setAttribute("x", "0"); base.setAttribute("y", "10"); base.setAttribute("width", "12"); base.setAttribute("height", "1");
  svg.append(base);
  return svg;
};

/** Statement rows → grid lines. Levels count from the shallowest account shown; `sectioned` levels (balance sheet:
 *  the two top ones, cash flow: the top one) get a heading above their lines and the total below them. */
function lines(rows: any[], sectioned: number, plus: boolean): Line[] {
  if (!rows.length) return [];
  const min = Math.min(...rows.map((r) => r.depth ?? 1));
  const byParent = new Map<string, any[]>();
  const top: any[] = [];
  const codes = rows.map((r) => r.code as string);
  const parentOf = (code: string) => {
    let best: string | undefined;
    for (const c of codes) if (c !== code && code.startsWith(`${c}.`) && (!best || c.length > best.length)) best = c;
    return best;
  };
  for (const r of rows) {
    const p = parentOf(r.code);
    if (p) (byParent.get(p) ?? byParent.set(p, []).get(p)!).push(r); else top.push(r);
  }
  const out: Line[] = [];
  const walk = (r: any, parent?: string) => {
    const level = (r.depth ?? 1) - min;
    const kids = byParent.get(r.code) ?? [];
    const base = { code: r.code, label: r.label, level, values: r.values, unit: r.unit, sub: r.sub, decimals: r.decimals, parent };
    if (r.sep) return void out.push({ ...base, key: r.code, kind: "sep", values: {}, kids: 0 });
    if (kids.length && level < sectioned) {
      out.push({ ...base, key: `${r.code}#h`, kind: "sec", values: {}, kids: kids.length });
      kids.forEach((k) => walk(k, r.code));
      out.push({ ...base, key: `${r.code}#t`, kind: "tot", kids: 0 });
      return;
    }
    out.push({ ...base, key: r.code, kind: "row", kids: kids.length, plus: plus && level > 0 });
    kids.forEach((k) => walk(k, r.code));
  };
  top.forEach((r) => walk(r));
  return out;
}

/** The column one year before `col` by end date (330–400 days: 52/53-week fiscal years drift). */
function yearBefore(cols: string[], col: string) {
  // Same span too: an ITR as filed holds 3-month and year-to-date columns that end on the same day.
  const span = (k: string) => { const [, ini, fim] = k.split("|"); return ini ? Date.parse(fim) - Date.parse(ini) : 0; };
  const end = Date.parse(col.split("|")[2]);
  return cols.find((c) => {
    const d = (end - Date.parse(c.split("|")[2])) / 864e5;
    return d >= 330 && d <= 400 && Math.abs(span(c) - span(col)) < 20 * 864e5;
  });
}

/** The second header row's date: "31/12/2025", or "01/01/2026–30/06/2026" when the column says where it starts (the
 *  as-filed ITR has a 3-month and a year-to-date column ending on the same day). */
function colDate(key: string, cols: string[] = []) {
  const [, ini, fim] = key.split("|");
  const twin = cols.some((o) => o !== key && o.split("|")[2] === fim);
  return ini && twin ? `${date(ini)}–${date(fim)}` : date(fim);
}

function periodLabel(key: string) {
  const [ordem] = key.split("|");
  if (ordem === "ÚLTIMO") return t("Atual", "Current");
  if (ordem === "PENÚLTIMO") return t("Anterior", "Prior");
  return ordem;
}

/** "12 meses encerrados em" / "3 meses…" / "Posição em" for the label column of the second header row. CVM's
 *  multi-period columns carry no start date ("FY 2025||2025-12-31"): flows are then 12 months (DFP) or 3 (ITR), and
 *  only the balance sheet is a position. */
function endingLabel(cols: string[], tab: Tab, doc: "DFP" | "ITR") {
  const months = new Set(cols.map((c) => {
    const [, ini, fim] = c.split("|");
    return ini ? Math.round((Date.parse(fim) - Date.parse(ini)) / (30.44 * 864e5)) : tab === "BS" ? 0 : doc === "ITR" ? 3 : 12;
  }));
  if (months.size !== 1) return t("Período encerrado em", "Period Ending");
  const m = [...months][0];
  return m === 0 ? t("Posição em", "As of") : t(`${m} meses encerrados em`, `${m} Months Ending`);
}

register({
  name: "FIN",
  title: ["Análise financeira", "Financial analysis"],
  needsSecurity: true,
  tails: ["A", "Q", "KEY", "DRE", "BS", "BPA", "BPP", "DFC", "RAT", "RENT", "CRED", "VALU", "D1", "D2", "D3", "D4", "FILED", "DELTA", "COD"],
  aliases: ["FA"],
  usage: "<TICKER> FIN [A|Q] [KEY|DRE|BS|DFC|RAT] [FILED] [ano] [N<períodos>] [D1–D4]",
  help: [
    "Análise financeira no leiaute do terminal: 1) Destaques (valor da firma, receita, margens, LPA, fluxo de caixa livre), 2) DRE, 3) Balanço, 4) DFC e 5) Indicadores, com as demonstrações consolidadas como arquivadas na CVM (DFP anual = A, ITR trimestral = Q) ou na SEC. 11) Padronizado mostra vários períodos lado a lado; 12) Como arquivado mostra o documento (coluna atual × anterior). Períodos define quantas colunas; << < > >> percorrem os anos; o ícone de cada linha abre o gráfico dela. 96) Ações, 97) Saída e 98) Configurações (profundidade D1–D4, coluna Δ%, códigos das contas) também abrem digitando o número.",
    "Financial analysis in the terminal's layout: 1) Key Stats (enterprise value, revenue, margins, EPS, free cash flow), 2) I/S, 3) B/S, 4) C/F and 5) Ratios, from the consolidated statements as filed with CVM (DFP annual = A, ITR quarterly = Q) or the SEC. 11) Standardized shows several periods side by side; 12) As Reported shows the filed document (current vs prior column). Periods sets the column count; << < > >> page through the years; each line's icon charts it. 96) Actions, 97) Output and 98) Settings (depth D1–D4, Δ% column, account codes) also open by typing their number.",
  ],
  async render(v) {
    const sec = v.ctx.security ?? "";
    const us = /\.US$/.test(sec);
    const tails = v.ctx.tails;
    const st = parse(tails, us);
    const set = (drop: (x: string) => boolean, ...add: string[]) => v.retail([...tails.filter((x) => !drop(x)), ...add]);
    const toggle = (tok: string) => v.retail(tails.includes(tok) ? tails.filter((x) => x !== tok) : [...tails, tok]);
    const isTab = (x: string) => ["KEY", "DRE", "BS", "BPA", "BPP", "DFC", "RAT"].includes(x);
    const goTab = (tab: Tab) => set((x) => isTab(x) || x === "FILED" || RAT_GROUPS.some((g) => g[0] === x), tab);
    let exportData: (() => ExportData) | null = null;

    // ---- the shared security header (price, change, market state, freshness); FIN loads no price, so it uses the shared quote cache
    securityHeader(v, { sec });

    // ---- header: toolbar, company line, tabs, sub-tabs (fixed above the grid)
    const copy = () => {
      if (!exportData) return toast(t("Nada para copiar", "Nothing to copy"));
      navigator.clipboard?.writeText(toTsv(exportData())).then(() => toast(t("Tabela copiada (TSV)", "Table copied (TSV)")));
    };
    const actions = (): MenuItem[] => [
      { label: t("Copiar tabela", "Copy table"), run: copy },
      { label: t("Documentos arquivados (DOCS)", "Filed documents (DOCS)"), run: () => v.run(`${sec} DOCS`) },
      { label: t("Descrição do ativo (DESC)", "Security description (DESC)"), run: () => v.run(`${sec} DESC`) },
      { label: t("Proventos (DIV)", "Dividends (DIV)"), run: () => v.run(`${sec} DIV`) },
      { label: t("Estimativas (EST)", "Estimates (EST)"), run: () => v.run(`${sec} EST`) },
      { label: t("Scores Piotroski / Altman / Beneish (SCORE)", "Piotroski / Altman / Beneish scores (SCORE)"), run: () => v.run(`${sec} SCORE`) },
    ];
    const output = (): MenuItem[] => [
      { label: "Excel (.csv)", run: () => (exportData ? downloadCsv(exportData(), [`PersonalBB ${sec} FIN ${tails.join(" ")}`]) : toast(t("Nada para exportar", "Nothing to export"))) },
      { label: t("Área de transferência (TSV)", "Clipboard (TSV)"), run: copy },
    ];
    const settings = (): MenuItem[] => [
      ...[1, 2, 3, 4].map((d, i): MenuItem => ({ label: t(`Profundidade ${d}`, `Depth ${d}`), checked: d === st.depth, head: i === 0 ? t("Contas", "Accounts") : undefined,
        disabled: st.tab === "KEY" || st.tab === "RAT", run: () => set((x) => /^D[1-4]$/.test(x), `D${d}`) })),
      { label: t("Coluna Δ% a/a", "Δ% YoY column"), checked: st.delta, sep: true, run: () => toggle("DELTA") },
      { label: t("Códigos das contas", "Account codes"), checked: st.codes, disabled: st.tab === "KEY" || st.tab === "RAT", run: () => toggle("COD") },
    ];
    const docBox = el("span", { class: "fa-adj", title: t("Demonstrações como arquivadas (sem ajustes)", "Statements as filed (unadjusted)") },
      us ? (st.doc === "ITR" ? "10-Q" : "10-K") : st.doc);
    const nameEl = el("span", { class: "fa-name" });
    const noteEl = el("span", { class: "fa-note fin-flags" });
    const nInput = el("input", { class: "field sm fa-fld fa-num", value: st.n ? String(st.n) : "", inputmode: "numeric", maxlength: "2",
      "aria-label": t("Períodos", "Periods"), title: t("Número de colunas (Enter)", "Number of columns (Enter)") }) as HTMLInputElement;
    const applyN = () => {
      const k = Math.round(Number(nInput.value));
      if (k >= 1 && k <= 20 && k !== st.n) set((x) => /^N\d{1,2}$/.test(x), `N${k}`);
    };
    nInput.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); applyN(); } e.stopPropagation(); });
    nInput.addEventListener("change", applyN);
    const perField = pickField(st.doc === "ITR" ? t("Trimestral", "Quarterlies") : t("Anual", "Annuals"), () => [
      { label: t("Anual", "Annuals"), checked: st.doc === "DFP", run: () => set((x) => x === "A" || x === "Q" || /^\d{4}$/.test(x) || /^N\d{1,2}$/.test(x), "A") },
      { label: t("Trimestral", "Quarterlies"), checked: st.doc === "ITR", run: () => set((x) => x === "A" || x === "Q" || /^\d{4}$/.test(x) || /^N\d{1,2}$/.test(x), "Q") },
    ], "fa-per");
    const curField = pickField(us ? "USD" : "BRL", () =>
      [{ label: t(`${us ? "USD" : "BRL"} — moeda das demonstrações`, `${us ? "USD" : "BRL"} — reporting currency`), checked: true, run: () => {} }], "fa-cur");
    const curText = curField.querySelector<HTMLElement>(".fa-fld")!;

    const subs: [string, string, boolean, () => void][] = st.tab === "KEY" ? [[t("Destaques", "Highlights"), "", true, () => {}]]
      : st.tab === "RAT" ? RAT_GROUPS.map(([k, pt, en]) => [t(pt, en), k, k === st.group, () => set((x) => RAT_GROUPS.some((g) => g[0] === x), k)])
      : [[t("Padronizado", "Standardized"), "", !st.filed, () => set((x) => x === "FILED")],
         ...(us ? [] : [[t("Como arquivado", "As Reported"), "FILED", st.filed, () => set((x) => x === "FILED", "FILED")] as [string, string, boolean, () => void]])];
    const acts = [menuAct(96, t("Ações", "Actions"), actions), menuAct(97, t("Saída", "Output"), output), menuAct(98, t("Configurações", "Settings"), settings)];
    // "[In Millions of BRL]" at the right of the tabs: filled when the statement arrives.
    const unitEl = el("span", { class: "fin-unit" });
    // One toolbar row: the panel header already names the security, so the bar carries no second "PETR4 BZ Equity";
    // the menus, the filing and company name, and the periods / currency fields share this row.
    const bar = redBar({ acts });
    bar.querySelector(".fa-title")!.replaceWith(el("span", { class: "fin-ctl" }, docBox, nameEl, noteEl, el("span", { class: "fa-gap" }),
      el("label", { class: "fa-lbl" }, t("Períodos", "Periods")), nInput, perField,
      el("label", { class: "fa-lbl" }, t("Moeda", "Currency")), curField));
    v.tool.replaceChildren(head(
      bar,
      el("div", { class: "fin-tabs" },
        tabsRow(TABS.map(([k, pt, en], i) => ({ label: t(pt, en), n: i + 1, on: k === st.tab, run: () => goTab(k) }))), unitEl),
      subsRow(subs.map(([label, , on, run], i) => ({ label, on, run, n: 11 + i })))));
    v.tabMenu?.(() => [
      ...TABS.map(([k, pt, en]): MenuItem => ({ label: t(pt, en), checked: k === st.tab, run: () => goTab(k) })),
      { label: t("Anual", "Annuals"), sep: true, checked: st.doc === "DFP", run: () => set((x) => x === "A" || x === "Q" || /^\d{4}$/.test(x), "A") },
      { label: t("Trimestral", "Quarterlies"), checked: st.doc === "ITR", run: () => set((x) => x === "A" || x === "Q" || /^\d{4}$/.test(x), "Q") },
    ]);

    // "<n> <GO>" on this panel: 1–5 tabs, 11… sub-tabs, 96–98 the menus.
    const onNumber = (e: Event) => {
      const n = (e as CustomEvent<number>).detail;
      if (!v.tool.isConnected || !v.tool.closest(".panel.active")) return;
      if (n >= 1 && n <= TABS.length) { e.preventDefault(); return goTab(TABS[n - 1][0]); }
      if (n >= 11 && n < 11 + subs.length) { e.preventDefault(); return subs[n - 11][3](); }
      if (n >= 96 && n <= 98) { e.preventDefault(); closeMenu(); return acts[n - 96].click(); }
    };
    window.addEventListener("pbb:number", onNumber);
    v.onDispose(() => window.removeEventListener("pbb:number", onNumber));

    loading(v, t("CVM (arquivo anual pode ter dezenas de MB na 1ª vez)", "CVM (yearly file can be tens of MB the first time)"));
    try {
      const base = { doc: st.doc, year: st.year, n: st.n, depth: st.tab === "RAT" || st.tab === "KEY" ? undefined : st.depth,
                     view: st.filed ? "filed" : undefined };
      const get = (stmt: string): Promise<any> => apiContract("fin.v1", `/api/fin/${sec}?${qs({ ...base, stmt })}`, { signal: v.signal });
      let d: any;
      let manifests: unknown[];  // C12: the answer(s) the exported table comes from
      if (st.tab === "BS") {
        // The balance sheet is one page: assets, then liabilities & equity (same balance dates).
        const [a, p] = await Promise.all([get("BPA"), get("BPP")]);
        d = { ...a, rows: [...a.rows, ...p.rows], columns: a.columns.length ? a.columns : p.columns };
        manifests = [a.manifest, p.manifest];
      } else {
        d = await get(st.tab === "DFC" ? "DFC_MI" : st.tab);
        manifests = [d.manifest];
      }
      nameEl.textContent = d.security?.name ?? "";
      noteEl.replaceChildren(...[
        d.restated ? el("span", { class: "badge warn" }, t("Reapresentado", "Restated")) : d.fixture ? el("span", { class: "badge fixture" }, "FIXTURE") : null,
        d.metadata?.stale ? el("span", { class: "badge stale" }, t("Desatualizado", "Stale")) : null,
      ].filter((x): x is HTMLSpanElement => !!x));
      noteEl.title = d.metadata?.stale_reason ?? "";
      if (!st.n) nInput.value = String(d.columns.length || "");
      if (!us && d.moeda && d.moeda !== "REAL") curText.textContent = d.moeda;
      let rows: any[] = d.rows;
      if (st.tab === "RAT") rows = rows.filter((r) => RAT_GROUPS.find((g) => g[0] === st.group)![3].test(r.code));
      if (!rows.length) {
        return emptyState(v, `Sem dados para ${sec} neste período (${st.doc} ${d.year ?? ""})`,
          `No data for ${sec} in this period (${st.doc} ${d.year ?? ""})`, [`${sec} FIN ${st.doc === "DFP" ? "Q" : "A"}`]);
      }
      // Oldest on the left, newest on the right, as on the terminal; the newest column's header is marked.
      const cols: string[] = [...d.columns].reverse();
      const newest = cols[cols.length - 1];
      // Money in millions with one decimal ("In Millions of BRL"); per-share lines stay in currency units.
      const scaleOf = (escala: unknown) => (us ? 1 : escala === "MIL" ? 1e-3 : escala === "UNIDADE" ? 1e-6 : 1);
      const factor = scaleOf(d.escala);
      const cur = us ? "USD" : d.moeda && d.moeda !== "REAL" ? d.moeda : "BRL";
      const perShare = (r: Line) => r.unit === "eps" || r.decimals === 2 || /^3\.99/.test(r.code);
      const shown = (r: Line, c: string): string => {
        const x = r.values[c];
        if (x === null || x === undefined) return "—";
        if (r.unit === "pct") return num(x * 100, 1);
        if (r.unit === "x") return num(x, 2);
        if (perShare(r)) return num(x, 2);
        return num(x * factor, 1);
      };
      const value = (r: Line, c: string): number | null => {
        const x = r.values[c];
        if (x === null || x === undefined) return null;
        return r.unit === "pct" ? x * 100 : r.unit === "x" || perShare(r) ? x : x * factor;
      };
      const grid = lines(rows, st.tab === "BS" ? 2 : st.tab === "DFC" ? 1 : 0, st.tab === "DRE" || st.tab === "BS" || st.tab === "DFC");
      const hasEps = grid.some(perShare);
      // Δ%: against the same period a year earlier when there is one ("Δ% a/a"), else against the previous column.
      const yoyMatch = st.delta && cols.length >= 2 ? yearBefore(cols, newest) : undefined;
      const yoyOf = yoyMatch ?? (st.delta && cols.length >= 2 ? cols[cols.length - 2] : undefined);
      const label = (r: Line) => (r.unit || r.kind === "sep" ? t(r.label, (rows.find((x) => x.code === r.code)?.label_en) ?? r.label) : r.label);

      // ---- grid (the kit's statement table: table.grid.stmt; the fa-* classes are shared with the FH screen)
      const collapsed = new Set<string>();
      unitEl.textContent = `[${t(`Em milhões de ${cur}`, `In Millions of ${cur}`)}${hasEps ? t(" exceto por ação", " except Per Share") : ""}]`;
      const head1 = el("tr", {},
        el("th", { class: "fa-lc", colspan: "2" }),
        ...cols.map((c) => el("th", { class: c === newest ? "fa-cur" : "", title: d.col_meta?.[c]
          ? `PIT ${date(d.col_meta[c].available_at)} · v${d.col_meta[c].versao}${d.col_meta[c].derived ? t(" · derivado: ano − 9 meses", " · derived: full year − 9 months") : ""}` : undefined },
          periodLabel(c))),
        yoyOf ? el("th", { class: "fa-dl" }, yoyMatch ? t("Δ% a/a", "Δ% YoY") : "Δ%") : null);
      const head2 = el("tr", { class: "fin-dates" },
        el("th", { class: "fa-lc", colspan: "2" }, endingLabel(cols, st.tab, st.doc)),
        ...cols.map((c) => el("th", { class: c === newest ? "fa-cur" : "" }, colDate(c, cols))),
        yoyOf ? el("th", { class: "fa-dl" }) : null);
      // Lines the source writes as "- Cash & equivalents" / "+ Total debt" belong to the line above (no hairline).
      const isOp = (r: Line) => st.tab === "KEY" && /^[-+] /.test(r.label);
      const trs = grid.map((r) => {
        const detail = !!r.sub || (r.unit === "pct" && st.tab === "KEY");
        const kind = r.kind === "sec" ? "fa-s" : r.kind === "sep" ? "fa-sep" : r.kind === "tot" ? "fa-t" : detail ? "fa-g" : r.level >= 2 ? "fa-p" : "fa-a";
        const tr = el("tr", { class: `${kind}${r.level >= 1 && kind === "fa-a" ? " fin-l1" : ""}${isOp(r) ? " fin-op" : ""}`, "data-key": r.key, "data-parent": r.parent ?? "" });
        if (r.kind === "sep") {
          tr.append(el("td", { class: "fa-ic" }), el("td", { class: "fa-lb" }), ...cols.map((c) => el("td", { class: c === newest ? "fa-cur" : "" })), yoyOf ? el("td", { class: "fa-dl" }) : "");
          return tr;
        }
        const chartable = r.kind !== "sec" && cols.some((c) => r.values[c] != null);
        const icon = chartable ? el("button", { type: "button", class: "fa-chart", title: t("Gráfico desta linha", "Chart this line"), "aria-label": t("Gráfico desta linha", "Chart this line"),
          onclick: (e: Event) => { e.stopPropagation(); lineChart(e.currentTarget as HTMLElement, label(r), cols, cols.map((c) => value(r, c)), (x) => num(x, perShare(r) || r.unit === "x" ? 2 : 1)); } }, chartIcon()) : null;
        const tg = r.kids && r.kind !== "tot" ? el("button", { type: "button", class: "fa-tg", title: t("Recolher / expandir", "Collapse / expand"),
          onclick: (e: Event) => { e.stopPropagation(); fold(r, e.currentTarget as HTMLElement); } }, "−") : null;
        const indent = 8 + r.level * 14 + (detail || isOp(r) ? 16 : 0);
        tr.append(
          el("td", { class: "fa-ic" }, icon),
          el("td", { class: "fa-lb", title: r.unit ? undefined : `${r.code} ${r.label}`, style: { paddingLeft: `${indent}px` } },
            tg, r.plus && r.kind === "row" ? "+ " : "", detail && st.tab === "KEY" ? "- " : "", st.codes && !r.unit ? el("span", { class: "fa-code" }, `${r.code} `) : null, label(r)),
          ...cols.map((c) => {
            const miss = r.kind !== "sec" && r.values[c] == null;
            return el("td", { class: [c === newest ? "fa-cur" : "", miss ? "missing" : ""].filter(Boolean).join(" "),
              title: r.values[c] != null && d.rows.find((x: any) => x.code === r.code)?.split_adjusted?.[c]
                ? t("Ajustado por desdobramento posterior ao arquivamento", "Adjusted for a split after filing") : undefined }, r.kind === "sec" ? "" : shown(r, c));
          }),
          yoyOf ? el("td", { class: "fa-dl" }, (() => {
            const a = r.values[newest], b = r.values[yoyOf];
            return r.kind !== "sec" && r.unit !== "pct" && a != null && b ? num(((a - b) / Math.abs(b)) * 100, 1) : "";
          })()) : "");
        return tr;
      });
      const tbody = el("tbody", {}, ...trs);
      function fold(r: Line, btn: HTMLElement) {
        const open = !collapsed.has(r.code);
        if (open) collapsed.add(r.code); else collapsed.delete(r.code);
        btn.textContent = open ? "+" : "−";
        // Hide every line under r (heading/total of a sub-section included); a total of r itself stays.
        const under = (key: string): boolean => {
          const line = grid.find((g) => g.key === key);
          let p = line?.parent;
          while (p) { if (collapsed.has(p)) return true; p = grid.find((g) => g.code === p && g.kind !== "tot")?.parent; }
          return false;
        };
        tbody.querySelectorAll<HTMLElement>("tr[data-key]").forEach((tr) => { tr.hidden = under(tr.dataset.key!); });
      }
      const tbl = el("table", { class: "grid stmt fa-grid fin-grid" }, el("thead", {}, head1, head2), tbody);
      const zoomBox = el("div", { class: "fa-zoomed" }, tbl);
      let zoom = readZoom();
      const slider = el("input", { type: "range", min: "50", max: "200", step: "5", value: String(zoom), class: "fa-slider", "aria-label": "Zoom" }) as HTMLInputElement;
      const zoomPick = pickField(`${zoom}%`, () => [50, 75, 90, 100, 110, 125, 150, 175, 200].map((z) => ({ label: `${z}%`, checked: z === zoom, run: () => setZoom(z) })), "fa-zp");
      const zoomPct = zoomPick.querySelector<HTMLElement>(".fa-fld")!;
      const setZoom = (z: number) => {
        zoom = Math.min(200, Math.max(50, Math.round(z / 5) * 5));
        (zoomBox.style as any).zoom = String(zoom / 100);
        zoomPct.textContent = `${zoom}%`;
        slider.value = String(zoom);
        saveZoom(zoom);
      };
      slider.addEventListener("input", () => setZoom(Number(slider.value)));
      setZoom(zoom);
      // Paging: one year per step, a page (the columns shown) per double step; >> back to the latest.
      // US filers page by fiscal year ("FY27" can end in January 2027): read it from the column label.
      const fy = /FY ?(\d{2,4})/.exec(newest.split("|")[0])?.[1];
      const fyYear = fy ? Number(fy.length === 2 ? `20${fy}` : fy) : undefined;
      const shownYear = Number(st.year ?? d.year ?? (us ? fyYear : undefined) ?? newest.split("|")[2].slice(0, 4));
      const page = st.doc === "ITR" ? Math.max(1, Math.ceil(cols.length / 4)) : Math.max(1, cols.length);
      const maxYear = new Date().getFullYear() + (us ? 1 : 0);
      const goYear = (y: number | null) => set((x) => /^\d{4}$/.test(x), ...(y && y < maxYear ? [String(y)] : []));
      const pg = (text: string, title: string, run: () => void, disabled = false) =>
        el("button", { type: "button", class: "btn sm fa-pg", title, "aria-label": title, onclick: run, disabled }, text);
      const foot = el("div", { class: "fa-foot" },
        pg("<<", t("Página anterior", "Previous page"), () => goYear(shownYear - page)),
        pg("<", t("Ano anterior", "Previous year"), () => goYear(shownYear - 1)),
        pg(">", t("Ano seguinte", "Next year"), () => goYear(shownYear + 1), !st.year),
        pg(">>", t("Mais recente", "Latest"), () => goYear(null), !st.year),
        el("span", { class: "fa-gap" }),
        el("span", { class: "fa-zl" }, "Zoom"),
        el("button", { type: "button", class: "ibtn fa-zb", onclick: () => setZoom(zoom - 10), "aria-label": t("Diminuir", "Zoom out"), title: t("Diminuir", "Zoom out") }, "−"),
        slider,
        el("button", { type: "button", class: "ibtn fa-zb", onclick: () => setZoom(zoom + 10), "aria-label": t("Aumentar", "Zoom in"), title: t("Aumentar", "Zoom in") }, "+"),
        zoomPick);
      // Key Stats: the latest period's ratios (FIN RAT, same filing) as a grid of label/value pairs under the table.
      const kmGrid = el("div", { class: "fin-km" });
      const km = el("section", { class: "fin-kms", hidden: true }, el("div", { class: "sect" }, t("Indicadores-chave", "Key metrics")), kmGrid);
      v.body.replaceChildren(el("div", { class: "fa-wrap" }, el("div", { class: "fa-scroll" }, zoomBox, km), foot));
      // The body scrolls sideways when the table is wider than the panel: the bar keeps the panel's width and stays at the left edge.
      const fitFoot = () => { foot.style.width = `${v.body.clientWidth}px`; };
      fitFoot();
      const body = v.body as any;
      body.__faRo?.disconnect();
      if (typeof ResizeObserver !== "undefined") { body.__faRo = new ResizeObserver(fitFoot); body.__faRo.observe(v.body); }
      if (st.tab === "KEY") {
        get("RAT").then((r: any) => {
          const col = r.columns?.[0];
          if (!col || !v.body.contains(km)) return;
          const k = scaleOf(r.escala);
          const fmt = (unit: string | undefined, x: number) => (unit === "pct" ? `${num(x * 100, 1)}%` : unit === "x" || unit === "eps" ? num(x, 2) : num(x * k, 1));
          const pairs = (r.rows ?? []).filter((x: any) => x.values?.[col] != null).map((x: any) =>
            el("div", { class: "fin-kv", title: `${t(x.label, x.label_en ?? x.label)} · ${periodLabel(col)} ${colDate(col)}` },
              el("span", { class: "fin-kk" }, t(x.label, x.label_en ?? x.label)), el("span", { class: "fin-kvv" }, fmt(x.unit, x.values[col]))));
          if (!pairs.length) return;
          kmGrid.replaceChildren(...pairs);
          km.hidden = false;
        }).catch(() => { /* no ratios for this filing: the section stays hidden */ });
      }

      exportData = () => ({
        name: `${sec}_${st.doc}_${st.tab}${st.filed ? "_filed" : ""}_${d.dt_refer ?? ""}`,
        header: [`${t(`Em milhões de ${cur}`, `In Millions of ${cur}`)}`, ...cols.map((c) => `${periodLabel(c)} ${colDate(c, cols)}`)],
        rows: grid.filter((r) => r.kind !== "sep" && r.kind !== "sec").map((r) => [label(r), ...cols.map((c) => value(r, c))]),
      });
      v.setExport(exportData, { manifests });
      v.status({ source: d.fixture ? "FIXTURE" : us ? `SEC EDGAR ${d.doc ?? ""}` : `CVM ${st.doc} v${d.versao ?? ""}`, event: d.dt_refer, published: d.available_at,
                 ingested: d.meta?.fetched_at, base: t(`${cur} milhões`, `${cur} millions`), ...sourceBadge(d.fixture ? "FIXTURE" : "CVM", d.meta?.fetched_at, 60 * 24 * 7) });
    } catch (e) {
      showError(v, e);
    }
  },
});

/** The line's values as bars, oldest to newest (the terminal opens a graph from the same icon). */
function lineChart(anchor: HTMLElement, title: string, cols: string[], vals: (number | null)[], fmt: (x: number) => string) {
  document.querySelector(".fa-pop")?.remove();
  const ns = "http://www.w3.org/2000/svg";
  const W = 320, H = 150, pad = 18, bw = (W - pad * 2) / cols.length;
  const nums = vals.filter((x): x is number => x !== null);
  const hi = Math.max(0, ...nums), lo = Math.min(0, ...nums), span = hi - lo || 1;
  const y = (x: number) => pad + ((hi - x) / span) * (H - pad * 2 - 12);
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("width", String(W));
  svg.setAttribute("height", String(H));
  const zero = document.createElementNS(ns, "line");
  zero.setAttribute("x1", String(pad)); zero.setAttribute("x2", String(W - pad)); zero.setAttribute("y1", String(y(0))); zero.setAttribute("y2", String(y(0)));
  zero.setAttribute("class", "fa-pz");
  svg.append(zero);
  cols.forEach((c, i) => {
    const x = vals[i];
    const cx = pad + i * bw;
    if (x !== null) {
      const r = document.createElementNS(ns, "rect");
      r.setAttribute("x", String(cx + bw * 0.18)); r.setAttribute("width", String(bw * 0.64));
      r.setAttribute("y", String(Math.min(y(x), y(0)))); r.setAttribute("height", String(Math.max(1, Math.abs(y(x) - y(0)))));
      r.setAttribute("class", x < 0 ? "fa-pn" : "fa-pb");
      const tip = document.createElementNS(ns, "title");
      tip.textContent = `${periodLabel(c)}: ${fmt(x)}`;
      r.append(tip);
      svg.append(r);
    }
    const tx = document.createElementNS(ns, "text");
    tx.setAttribute("x", String(cx + bw / 2)); tx.setAttribute("y", String(H - 4)); tx.setAttribute("text-anchor", "middle");
    tx.textContent = periodLabel(c).replace(/^FY /, "");
    svg.append(tx);
  });
  const pop = el("div", { class: "fa-pop", role: "dialog", "aria-label": title },
    el("div", { class: "fa-pt" }, el("span", {}, title), el("button", { class: "fa-px", "aria-label": t("Fechar", "Close"), onclick: () => close() }, "×")),
    svg,
    el("div", { class: "fa-pl" }, nums.length ? `${t("Último", "Last")} ${fmt(vals[vals.length - 1] ?? nums[nums.length - 1])}` : ""));
  document.body.append(pop);
  const r = anchor.getBoundingClientRect();
  const w = pop.getBoundingClientRect();
  pop.style.left = `${Math.min(innerWidth - w.width - 6, r.right + 6)}px`;
  pop.style.top = `${Math.min(innerHeight - w.height - 6, Math.max(4, r.top - 10))}px`;
  const away = (e: Event) => { if (!pop.contains(e.target as Node) && e.target !== anchor && !anchor.contains(e.target as Node)) close(); };
  const esc = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
  function close() { pop.remove(); document.removeEventListener("mousedown", away, true); document.removeEventListener("keydown", esc, true); }
  setTimeout(() => { document.addEventListener("mousedown", away, true); document.addEventListener("keydown", esc, true); });
}
